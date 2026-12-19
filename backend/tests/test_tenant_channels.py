"""A tenant's channel allowlist bounds every key of that tenant and is invisible to tenants."""
from decimal import Decimal
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app.models import APIKey, Channel, ModelPrice, RequestLog, Tenant
from app.services.auth import hash_api_key
from tests.conftest import auth_header, create_tenant_account

pytestmark = pytest.mark.asyncio
RAW_KEY = "sk-tenant-channel-key"
CHAT = {"model": "gpt-4o", "max_tokens": 10, "messages": [{"role": "user", "content": "hi"}]}


async def _channel(name, **extra):
    return await Channel.create(name=name, provider="openai", base_url=f"https://{name}.example.com",
                                api_key=f"{name}-upstream-secret", models=["gpt-4o"], timeout=30, **extra)


def _served_by(kwargs) -> str:
    return kwargs["headers"]["Authorization"].removeprefix("Bearer ").removesuffix("-upstream-secret")


def _upstream():
    def reply(url, **kwargs):
        return httpx.Response(200, json={
            "choices": [{"message": {"role": "assistant", "content": "ok"}}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5}}, request=httpx.Request("POST", url))
    http = AsyncMock()
    http.is_closed = False
    http.post = AsyncMock(side_effect=reply)
    return http


async def _tenant(tenant_id):
    tenant = await Tenant.get(id=tenant_id)
    return tenant


async def test_admin_sets_and_reads_tenant_channel_allowlist(client, admin_token):
    tenant, _, headers = await create_tenant_account()
    one, two = await _channel("one"), await _channel("two")
    admin = auth_header(admin_token)
    updated = await client.put(f"/api/tenants/{tenant.id}", json={"allowed_channel_ids": [one.id, one.id]}, headers=admin)
    assert updated.status_code == 200 and updated.json()["allowed_channel_ids"] == [one.id]
    assert (await client.get(f"/api/tenants/{tenant.id}", headers=admin)).json()["allowed_channel_ids"] == [one.id]
    missing = await client.put(f"/api/tenants/{tenant.id}", json={"allowed_channel_ids": [99999]}, headers=admin)
    assert missing.status_code == 422
    created = await client.post("/api/tenants", json={"username": "chan-tenant", "allowed_channel_ids": [two.id]}, headers=admin)
    assert created.status_code == 201 and created.json()["allowed_channel_ids"] == [two.id]
    cleared = await client.put(f"/api/tenants/{tenant.id}", json={"allowed_channel_ids": []}, headers=admin)
    assert cleared.json()["allowed_channel_ids"] == []
    # Cross-tenant reads are tenant-admin only; a tenant account is refused entirely.
    assert (await client.get(f"/api/tenants/{tenant.id}", headers=headers)).status_code == 403


async def test_tenant_cannot_see_or_change_its_channel_allowlist(client, admin_token):
    tenant, _, headers = await create_tenant_account()
    one = await _channel("one")
    await Tenant.filter(id=tenant.id).update(allowed_channel_ids=[one.id])
    summary = await client.get("/api/keys/summary", headers=headers)
    assert summary.status_code == 200 and "allowed_channel_ids" not in summary.text
    assert (await client.put(f"/api/tenants/{tenant.id}", json={"allowed_channel_ids": []}, headers=headers)).status_code == 403
    # The tenant's own key listing must not carry the field either.
    await client.post("/api/keys", json={"name": "mine"}, headers=headers)
    assert "allowed_channel_ids" not in (await client.get("/api/keys", headers=headers)).text


async def test_key_creation_is_checked_against_tenant_allowlist(client, admin_token):
    tenant, _, headers = await create_tenant_account()
    one, two = await _channel("one"), await _channel("two")
    await Tenant.filter(id=tenant.id).update(allowed_channel_ids=[one.id])
    beyond = await client.post("/api/keys", json={"name": "bad", "channel_ids": [one.id, two.id]}, headers=headers)
    assert beyond.status_code == 403 and "tenant allowance" in beyond.json()["detail"]
    ok = await client.post("/api/keys", json={"name": "good", "channel_ids": [one.id]}, headers=headers)
    assert ok.status_code == 201
    # An unbound key is allowed; routing still stays inside the tenant's allowlist.
    any_channel = await client.post("/api/keys", json={"name": "any"}, headers=headers)
    assert any_channel.status_code == 201
    moved = await client.put(f"/api/keys/{ok.json()['id']}", json={"channel_ids": [two.id]}, headers=headers)
    assert moved.status_code == 403


async def test_routing_stays_inside_tenant_allowlist_even_for_unbound_keys(client, admin_token):
    tenant, _, _ = await create_tenant_account()
    allowed = await _channel("allowed", priority=1)
    await _channel("blocked", priority=99)
    await ModelPrice.create(model="gpt-4o", prompt_price=2, completion_price=8)
    await Tenant.filter(id=tenant.id).update(allowed_channel_ids=[allowed.id])
    key = await APIKey.create(tenant_id=tenant.id, name="k", key_hash=hash_api_key(RAW_KEY),
                              key_prefix=RAW_KEY[:8], quota_total=Decimal("-1"))
    assert key.channel_ids == []
    http = _upstream()
    with patch("app.providers.base._shared_http_client", return_value=http):
        result = await client.post("/v1/chat/completions", json=CHAT, headers=auth_header(RAW_KEY))
    assert result.status_code == 200
    assert {_served_by(call.kwargs) for call in http.post.await_args_list} == {"allowed"}
    assert (await RequestLog.filter(status_code=200).get()).channel_id == allowed.id
    assert [m["id"] for m in (await client.get("/v1/models", headers=auth_header(RAW_KEY))).json()["data"]] == ["gpt-4o"]


async def test_empty_intersection_fails_closed(client, admin_token):
    tenant, _, _ = await create_tenant_account()
    one, two = await _channel("one"), await _channel("two")
    await ModelPrice.create(model="gpt-4o", prompt_price=2, completion_price=8)
    key = await APIKey.create(tenant_id=tenant.id, name="k", key_hash=hash_api_key(RAW_KEY),
                              key_prefix=RAW_KEY[:8], quota_total=Decimal("-1"), channel_ids=[two.id])
    await Tenant.filter(id=tenant.id).update(allowed_channel_ids=[one.id])
    http = _upstream()
    with patch("app.providers.base._shared_http_client", return_value=http):
        result = await client.post("/v1/chat/completions", json=CHAT, headers=auth_header(RAW_KEY))
    assert result.status_code == 503 and result.json()["error"]["code"] == "no_available_channel"
    http.post.assert_not_awaited()
    assert key.id


async def test_unset_allowlist_keeps_previous_behaviour(client):
    tenant, _, _ = await create_tenant_account()
    one, two = await _channel("one", priority=1), await _channel("two", priority=2)
    await ModelPrice.create(model="gpt-4o", prompt_price=2, completion_price=8)
    await APIKey.create(tenant_id=tenant.id, name="k", key_hash=hash_api_key(RAW_KEY),
                        key_prefix=RAW_KEY[:8], quota_total=Decimal("-1"))
    http = _upstream()
    with patch("app.providers.base._shared_http_client", return_value=http):
        assert (await client.post("/v1/chat/completions", json=CHAT, headers=auth_header(RAW_KEY))).status_code == 200
    assert {_served_by(call.kwargs) for call in http.post.await_args_list} == {"two"}
    assert one.id
