import csv
import io
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from uuid import uuid4

import pytest

from app.models import APIKey, ManagementEvent, RequestLog
from app.services import log_export
from app.services.auth import hash_api_key
from tests.conftest import auth_header, create_tenant_account

pytestmark = pytest.mark.asyncio


async def make_key(tenant, name="key"):
    raw = "sk-" + uuid4().hex
    return await APIKey.create(tenant_id=tenant.id, name=name, key_hash=hash_api_key(raw), key_prefix=raw[:8],
                               quota_total=Decimal("-1"))


async def make_log(tenant, key, **extra):
    data = dict(request_id=str(uuid4()), api_key_id=key.id, tenant_id=tenant.id, api_key_name=key.name,
                model_requested="gpt-x", endpoint="/v1/chat/completions", status_code=200, cost=Decimal("0.5"),
                total_tokens=10, channel_name="secret-channel", model_actual="upstream-model",
                upstream_error="https://upstream.example/org-123", ip_address="1.2.3.4")
    data.update(extra)
    return await RequestLog.create(**data)


def parse(text):
    rows = [r for r in csv.reader(io.StringIO(text.lstrip("﻿"))) if r and not r[0].startswith("#")]
    return rows[0], rows[1:]


async def test_tenant_sees_only_own_whitelisted_metadata(client):
    a, _, ha = await create_tenant_account()
    b, _, hb = await create_tenant_account()
    ka, kb = await make_key(a), await make_key(b)
    mine = await make_log(a, ka)
    theirs = await make_log(b, kb)
    body = (await client.get("/api/keys/logs", headers=ha)).json()
    assert body["total"] == 1 and body["items"][0]["request_id"] == mine.request_id
    assert set(body["items"][0]) == set(log_export.TENANT_FIELDS)
    text = (await client.get("/api/keys/logs", headers=ha)).text
    for hidden in ("secret-channel", "upstream-model", "org-123", "1.2.3.4"):
        assert hidden not in text
    other = await client.get("/api/keys/logs", params={"key_id": kb.id}, headers=ha)
    assert other.json() == {"total": 0, "items": []}
    other = await client.get("/api/keys/logs", params={"request_id": theirs.request_id}, headers=ha)
    assert other.json()["total"] == 0
    assert (await client.get("/api/keys/logs", params={"tenant_id": b.id}, headers=ha)).status_code == 404


async def test_filters_pagination_and_cursor(client):
    t, _, h = await create_tenant_account()
    k1, k2 = await make_key(t, "one"), await make_key(t, "two")
    logs = [await make_log(t, k1) for _ in range(3)]
    await make_log(t, k2, status_code=500, model_requested="other")
    assert (await client.get("/api/keys/logs", params={"result": "error"}, headers=h)).json()["total"] == 1
    assert (await client.get("/api/keys/logs", params={"model": "other"}, headers=h)).json()["total"] == 1
    assert (await client.get("/api/keys/logs", params={"key_id": k1.id}, headers=h)).json()["total"] == 3
    page = (await client.get("/api/keys/logs", params={"size": 2, "page": 2}, headers=h)).json()
    assert page["total"] == 4 and len(page["items"]) == 2
    cursor = await RequestLog.get(request_id=logs[2].request_id)
    older = (await client.get("/api/keys/logs", params={"before_id": cursor.id, "key_id": k1.id}, headers=h)).json()
    assert [i["request_id"] for i in older["items"]] == [logs[1].request_id, logs[0].request_id]
    assert (await client.get("/api/keys/logs", params={"size": 101}, headers=h)).status_code == 422


async def test_admin_needs_tenant_id(client, admin_token):
    t, _, _ = await create_tenant_account()
    k = await make_key(t)
    await make_log(t, k)
    headers = auth_header(admin_token)
    assert (await client.get("/api/keys/logs", headers=headers)).status_code == 400
    assert (await client.get("/api/keys/logs", params={"tenant_id": t.id}, headers=headers)).json()["total"] == 1


async def test_csv_export_matches_filters_escapes_and_records_event(client):
    t, _, h = await create_tenant_account()
    k = await make_key(t, "=cmd|calc")
    for _ in range(3):
        await make_log(t, k, api_key_name=k.name)
    await make_log(t, k, status_code=500)
    response = await client.get("/api/keys/logs.csv", params={"result": "success", "lang": "en"}, headers=h)
    assert response.status_code == 200
    assert response.text.startswith("﻿# ")
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["content-disposition"].startswith('attachment; filename="five-api-logs-')
    header, rows = parse(response.text)
    assert header == [*log_export.TENANT_FIELDS, "key_prefix"] and len(rows) == 3
    assert rows[0][header.index("api_key_name")] == "'=cmd|calc"
    assert rows[0][-1] == k.key_prefix
    event = await ManagementEvent.get(action="logs.export")
    assert event.tenant_id == t.id and event.detail["rows"] == 3
    other = await client.get("/api/keys/logs.csv", params={"tenant_id": t.id + 99}, headers=h)
    assert other.status_code == 404


async def test_csv_export_range_and_row_limits(client, monkeypatch):
    t, _, h = await create_tenant_account()
    k = await make_key(t)
    for _ in range(3):
        await make_log(t, k)
    now = datetime.now(timezone.utc)
    wide = await client.get("/api/keys/logs.csv", headers=h, params={
        "start": (now - timedelta(days=40)).isoformat(), "end": now.isoformat()})
    assert wide.status_code == 422
    monkeypatch.setattr(log_export, "MAX_ROWS", 2)
    big = await client.get("/api/keys/logs.csv", headers=h)
    assert big.status_code == 422 and not big.text.startswith("﻿")
    assert not await ManagementEvent.filter(action="logs.export").exists()


async def test_csv_streams_in_chunks(client, monkeypatch):
    t, _, h = await create_tenant_account()
    k = await make_key(t)
    for _ in range(5):
        await make_log(t, k)
    monkeypatch.setattr(log_export, "CHUNK", 2)
    _, rows = parse((await client.get("/api/keys/logs.csv", headers=h)).text)
    assert len({r[0] for r in rows}) == 5


async def test_tenant_still_gets_404_for_platform_logs(client):
    _, _, h = await create_tenant_account()
    assert (await client.get("/api/logs", headers=h)).status_code == 404
    assert (await client.get("/api/audit/keys", headers=h)).status_code == 404


async def test_key_can_be_deleted_and_bill_keeps_its_spend(client):
    from datetime import date
    from app.models import Settlement, UsageDaily
    t, _, h = await create_tenant_account()
    gone, kept = await make_key(t, "gone"), await make_key(t, "kept")
    await UsageDaily.create(day=date.today(), tenant_id=t.id, api_key_id=gone.id, model="m", channel_id=0,
                            request_count=2, cost=Decimal("1.5"))
    await make_log(t, gone)
    await Settlement.create(request_id=str(uuid4()), tenant_id=t.id, api_key_id=kept.id, state="uncertain")
    assert (await client.delete(f"/api/keys/{kept.id}", params={"permanent": "true"}, headers=h)).status_code == 409
    assert (await client.delete(f"/api/keys/{gone.id}", params={"permanent": "true"}, headers=h)).status_code == 200
    assert not await APIKey.exists(id=gone.id)
    assert await RequestLog.exists(api_key_id=gone.id)
    event = await ManagementEvent.get(action="key.delete")
    assert event.detail["name"] == "gone"
    bill = (await client.get("/api/keys/bill", headers=h)).json()
    assert any(i["api_key_name"] == f"(deleted #{gone.id})" and float(i["written"]) == 1.5 for i in bill["items"])
    _, _, other = await create_tenant_account()
    stray = await make_key(t, "stray")
    assert (await client.delete(f"/api/keys/{stray.id}", params={"permanent": "true"}, headers=other)).status_code == 404


async def test_admin_logs_show_and_filter_tenant(client, admin_token):
    t, _, _ = await create_tenant_account()
    k = await make_key(t)
    await make_log(t, k)
    headers = auth_header(admin_token)
    body = (await client.get("/api/logs", headers=headers)).json()
    assert body["items"][0]["tenant_name"] == t.name and body["items"][0]["tenant_id"] == t.id
    assert (await client.get("/api/logs", params={"tenant_name": t.name[:8]}, headers=headers)).json()["total"] == 1
    assert (await client.get("/api/logs", params={"tenant_name": "nomatch-zzz"}, headers=headers)).json()["total"] == 0


async def test_admin_export_filters_by_tenant_and_key_name(client, admin_token):
    t, _, _ = await create_tenant_account()
    other, _, _ = await create_tenant_account()
    await make_log(t, await make_key(t, "alpha-key"))
    await make_log(other, await make_key(other, "beta-key"))
    headers = auth_header(admin_token)
    body = (await client.get("/api/logs.csv", params={"tenant_name": t.name}, headers=headers)).text
    assert "alpha-key" in body and "beta-key" not in body
    body = (await client.get("/api/logs.csv", params={"api_key_name": "beta"}, headers=headers)).text
    assert "beta-key" in body and "alpha-key" not in body
