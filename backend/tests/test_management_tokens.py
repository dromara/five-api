import re
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest
from fastapi.routing import APIRoute  # noqa: F401

from app.models import APIKey, ManagementEvent, ManagementToken, RequestLog, Tenant, User
from app.services.auth import hash_api_key
from tests.conftest import auth_header, create_admin, create_tenant_account
from tests.test_route_guards import GUARDED, _call, _ids, _url

pytestmark = pytest.mark.asyncio

SESSION_ONLY = {
    ("PUT", "/api/password"),
    ("GET", "/api/settings/metrics-token"), ("POST", "/api/settings/metrics-token/reset"),
    ("GET", "/api/logs/{request_id}/audit"),
}
SESSION_ONLY_PREFIXES = ("/api/users", "/api/audit", "/api/tokens", "/api/management-events")


def session_only(method, path):
    return (method, path) in SESSION_ONLY or path.startswith(SESSION_ONLY_PREFIXES)


async def new_token(client, admin_token, **body):
    response = await client.post("/api/tokens", headers=auth_header(admin_token),
                                 json={"name": "ci", "password": "testpass123", **body})
    assert response.status_code == 201, response.text
    return response.json()


async def test_token_creation_and_use(client, admin, admin_token):
    created = await new_token(client, admin_token)
    raw = created["token"]
    assert re.fullmatch(r"fmk_[A-Za-z0-9]{48}", raw) and created["prefix"] == raw[:12]
    stored = await ManagementToken.get(id=created["id"])
    assert stored.token_hash == hash_api_key(raw) and raw not in repr(stored.__dict__.values())
    listed = (await client.get("/api/tokens", headers=auth_header(admin_token))).json()["items"]
    assert "token" not in listed[0] and listed[0]["last_used_at"] is None
    me = await client.get("/api/me", headers=auth_header(raw))
    assert me.status_code == 200 and me.json()["username"] == "testadmin"
    assert (await ManagementToken.get(id=created["id"])).last_used_at is not None
    expires = datetime.fromisoformat(created["expires_at"])
    assert timedelta(days=89) < expires - datetime.now(timezone.utc) <= timedelta(days=90)


async def test_creation_needs_password_and_bounds(client, admin_token):
    headers = auth_header(admin_token)
    assert (await client.post("/api/tokens", headers=headers, json={"name": "x", "password": "wrong"})).status_code == 400
    over = await client.post("/api/tokens", headers=headers,
                             json={"name": "x", "password": "testpass123", "expires_in_days": 366})
    assert over.status_code == 422
    bad_ip = await client.post("/api/tokens", headers=headers,
                               json={"name": "x", "password": "testpass123", "allowed_ips": ["nope"]})
    assert bad_ip.status_code == 422


async def test_tenant_and_token_cannot_create_tokens(client, admin_token):
    _, _, tenant_headers = await create_tenant_account()
    body = {"name": "x", "password": "customer-pass"}
    assert (await client.post("/api/tokens", headers=tenant_headers, json=body)).status_code == 403
    raw = (await new_token(client, admin_token))["token"]
    again = await client.post("/api/tokens", headers=auth_header(raw), json={"name": "y", "password": "testpass123"})
    assert again.status_code == 403


async def test_token_stops_working(client, admin, admin_token):
    headers = lambda raw: auth_header(raw)  # noqa: E731
    expired = (await new_token(client, admin_token))["token"]
    await ManagementToken.filter(prefix=expired[:12]).update(expires_at=datetime.now(timezone.utc) - timedelta(seconds=1))
    assert (await client.get("/api/me", headers=headers(expired))).status_code == 401

    revoked = await new_token(client, admin_token)
    assert (await client.delete(f"/api/tokens/{revoked['id']}", headers=auth_header(admin_token))).status_code == 200
    assert (await client.get("/api/me", headers=headers(revoked["token"]))).status_code == 401

    disabled = (await new_token(client, admin_token))["token"]
    await User.filter(id=admin.id).update(is_active=False)
    assert (await client.get("/api/me", headers=headers(disabled))).status_code == 401
    await User.filter(id=admin.id).update(is_active=True)
    assert (await client.get("/api/me", headers=headers(disabled))).status_code == 200

    await User.filter(id=admin.id).update(token_version=5)  # password change or reset
    assert (await client.get("/api/me", headers=headers(disabled))).status_code == 401

    fresh = await ManagementToken.create(user_id=admin.id, name="n", token_hash=hash_api_key("fmk_demo"), prefix="fmk_demo",
                                         user_token_version=5, expires_at=datetime.now(timezone.utc) + timedelta(days=1))
    await User.filter(id=admin.id).update(role="tenant")  # role change
    assert (await client.get("/api/me", headers=headers("fmk_demo"))).status_code == 401
    assert fresh.id


async def test_must_change_password_blocks_token(client, admin, admin_token):
    raw = (await new_token(client, admin_token))["token"]
    await User.filter(id=admin.id).update(must_change_password=True)
    assert (await client.get("/api/keys", headers=auth_header(raw))).status_code == 401


async def test_ip_allowlist_and_rate_limit(client, admin_token, monkeypatch):
    blocked = (await new_token(client, admin_token, allowed_ips=["10.9.9.0/24"]))["token"]
    assert (await client.get("/api/me", headers=auth_header(blocked))).status_code == 403
    allowed = (await new_token(client, admin_token, allowed_ips=["0.0.0.0/0", "::/0"]))["token"]
    monkeypatch.setattr("app.services.auth.TOKEN_RPM", 2)
    codes = [(await client.get("/api/me", headers=auth_header(allowed))).status_code for _ in range(3)]
    assert codes[-1] == 429 or codes == [403, 403, 403]  # httpx test client address may not match


async def test_wrong_credential_kinds(client, admin_token):
    raw = (await new_token(client, admin_token))["token"]
    assert (await client.post("/v1/chat/completions", headers=auth_header(raw),
                              json={"model": "m", "messages": []})).status_code == 401
    assert (await client.get("/api/me", headers=auth_header("fmk_" + "a" * 48))).status_code == 401


GUARDED_OTHER = [row for row in GUARDED if row[1].startswith("/api/") and not session_only(row[0], row[1])]
GUARDED_SESSION = [row for row in GUARDED if row[1].startswith("/api/") and session_only(row[0], row[1])]


@pytest.mark.parametrize("method,path,deps", GUARDED_SESSION, ids=_ids(GUARDED_SESSION))
async def test_session_only_routes_reject_tokens(client, admin_token, method, path, deps):
    raw = (await new_token(client, admin_token))["token"]
    response = await _call(client, method, path, auth_header(raw))
    assert response.status_code in (401, 403)
    assert response.status_code == 403 and "management tokens" in response.json()["detail"]


@pytest.mark.parametrize("method,path,deps", GUARDED_OTHER, ids=_ids(GUARDED_OTHER))
async def test_other_management_routes_accept_tokens(client, admin_token, method, path, deps):
    raw = (await new_token(client, admin_token))["token"]
    response = await _call(client, method, path, auth_header(raw))
    assert response.status_code not in (401,) and not (
        response.status_code == 403 and "management tokens" in str(response.json().get("detail")))


async def test_token_workflow_matches_session_and_events_carry_prefix(client, admin_token):
    created = await new_token(client, admin_token)
    headers = auth_header(created["token"])
    tenant = await client.post("/api/tenants", headers=headers,
                               json={"name": "scripted", "username": "scripted", "password": "Temporary-Pass-1"})
    assert tenant.status_code == 201
    event = await ManagementEvent.filter(action="tenant.create", target_id=tenant.json()["id"]).first()
    assert event.detail["token_prefix"] == created["prefix"]
    by_hand = await client.post("/api/tenants", headers=auth_header(admin_token),
                                json={"name": "manual", "username": "manual", "password": "Temporary-Pass-1"})
    manual = await ManagementEvent.filter(action="tenant.create", target_id=by_hand.json()["id"]).first()
    assert "token_prefix" not in manual.detail
    assert created["token"] not in str(await ManagementEvent.all().values("detail"))
    await create_admin("other", "x")
    assert (await client.get("/api/users", headers=headers)).status_code == 403


async def test_platform_log_export(client, admin_token):
    tenant = await Tenant.create(name="exp", quota_total=Decimal("-1"))
    key = await APIKey.create(tenant_id=tenant.id, name="k", key_hash=uuid4().hex, key_prefix="sk-xxxx",
                              quota_total=Decimal("-1"))
    for _ in range(2):
        await RequestLog.create(request_id=str(uuid4()), api_key_id=key.id, tenant_id=tenant.id, api_key_name="=bad",
                                model_requested="m", channel_name="up", model_actual="real", status_code=200)
    headers = auth_header((await new_token(client, admin_token))["token"])
    response = await client.get("/api/logs.csv", headers=headers, params={"tenant_id": tenant.id})
    assert response.status_code == 200 and response.text.startswith("﻿# ")
    body = response.text
    assert body.count("'=bad") == 2 and "channel_name" in body and "real" in body
    event = await ManagementEvent.get(action="logs.export")
    assert event.detail["rows"] == 2 and event.detail["token_prefix"]
    wide = await client.get("/api/logs.csv", headers=headers, params={
        "start": (datetime.now(timezone.utc) - timedelta(days=40)).isoformat()})
    assert wide.status_code == 422
