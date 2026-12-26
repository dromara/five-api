"""A tenant token plus another tenant's resource id is 404 on every key route."""
from decimal import Decimal
from uuid import uuid4

import pytest

from app.models import APIKey
from app.services.auth import hash_api_key
from tests.conftest import create_tenant_account

pytestmark = pytest.mark.asyncio


async def _owned_key(tenant):
    raw = "sk-" + uuid4().hex
    key = await APIKey.create(tenant_id=tenant.id, name="owned", key_hash=hash_api_key(raw),
                              key_prefix=raw[:8], quota_total=Decimal("-1"))
    return key, raw


@pytest.mark.parametrize("method,suffix,body", [
    ("GET", "", None),
    ("PUT", "", {"name": "stolen"}),
    ("DELETE", "", None),
    ("POST", "/reset", {"grace_seconds": 0}),
    ("GET", "/usage", None),
])
async def test_other_tenant_cannot_touch_a_key(client, method, suffix, body):
    tenant_a, _, _ = await create_tenant_account()
    _, _, headers_b = await create_tenant_account()
    key, _ = await _owned_key(tenant_a)
    kwargs = {"headers": headers_b}
    if body is not None:
        kwargs["json"] = body
    response = await client.request(method, f"/api/keys/{key.id}{suffix}", **kwargs)
    assert response.status_code == 404


async def test_other_tenant_cannot_filter_logs_or_models_by_foreign_key(client):
    tenant_a, _, _ = await create_tenant_account()
    _, _, headers_b = await create_tenant_account()
    key, _ = await _owned_key(tenant_a)
    logs = await client.get("/api/keys/logs", params={"key_id": key.id}, headers=headers_b)
    assert logs.status_code == 200
    assert logs.json() == {"total": 0, "items": []}
    models = await client.get("/api/keys/models", params={"key_id": key.id}, headers=headers_b)
    assert models.status_code == 404


async def test_tenant_cannot_open_platform_log_or_audit_ids(client):
    _, _, headers = await create_tenant_account()
    for path in ("/api/logs", "/api/logs/missing", "/api/audit/keys", "/api/tenants/1"):
        assert (await client.get(path, headers=headers)).status_code in {403, 404}
