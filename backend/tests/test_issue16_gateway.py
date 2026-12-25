"""Idempotency keys, per-model budgets, request IDs, key reset and probes."""
from decimal import Decimal
from unittest.mock import AsyncMock

import httpx
import pytest

from app.models import APIKey, Tenant
from app.providers.base import _send_request_id
from app.services import fast_billing
from app.services.request_context import gateway_request_id
from tests.conftest import auth_header
from tests.test_fast_billing import CHARGE, RAW_KEY, _call, setup  # noqa: F401

pytestmark = pytest.mark.queued_billing
BODY = {"model": "gpt-4o", "max_tokens": 300, "messages": [{"role": "user", "content": "hello"}]}


async def _post(client, key="op-1", body=BODY, path="/v1/chat/completions"):
    return await client.post(path, json=body, headers={**auth_header(RAW_KEY), "Idempotency-Key": key})


async def test_retry_with_the_same_key_is_not_executed_or_charged_again(client, setup):
    _, key, provider = setup
    assert (await _post(client)).status_code == 200
    again = await _post(client)
    assert again.status_code == 409 and again.json()["error"]["code"] == "duplicate_request"
    assert again.headers["x-should-retry"] == "false"
    assert provider.send_request.await_count == 1
    assert await fast_billing.pending("key", key.id) == CHARGE
    assert (await _post(client, key="op-2")).status_code == 200


async def test_requests_without_the_header_are_unchanged(client, setup):
    _, _, provider = setup
    assert (await _call(client)).status_code == 200
    assert (await _call(client)).status_code == 200
    assert provider.send_request.await_count == 2


async def test_a_request_that_cost_nothing_can_be_retried(client, setup):
    _, key, _ = setup
    await APIKey.filter(id=key.id).update(allowed_models=["other"])
    assert (await _post(client)).status_code == 403
    await APIKey.filter(id=key.id).update(allowed_models=[])
    assert (await _post(client)).status_code == 200


async def test_an_unknown_outcome_keeps_the_claim(client, setup):
    _, _, provider = setup
    provider.send_request = AsyncMock(side_effect=httpx.ReadTimeout("slow"))
    assert (await _post(client)).status_code >= 500
    assert (await _post(client)).status_code == 409


async def test_overlong_key_and_anthropic_error_shape(client, setup):
    assert (await _post(client, key="x" * 256)).status_code == 400
    refused = await _post(client, key="x" * 256, path="/v1/messages")
    assert refused.status_code == 400 and refused.json()["type"] == "error"


@pytest.mark.parametrize("scope", ["key", "tenant"])
async def test_model_budget_counts_queued_and_written_spend(client, setup, scope):
    tenant, key, _ = setup
    model, owner = (APIKey, key) if scope == "key" else (Tenant, tenant)
    await model.filter(id=owner.id).update(model_budgets={"gpt-4o": float(CHARGE * 2)})
    assert (await _call(client)).status_code == 200  # queued: 1 charge
    assert (await _call(client)).status_code == 200  # queued: 2 charges, budget reached
    code = "model_budget_exceeded" if scope == "key" else "tenant_model_budget_exceeded"
    refused = await _call(client)
    assert refused.status_code == 429 and refused.json()["error"]["code"] == code
    await fast_billing.flush_once()
    assert await fast_billing.pending(scope, owner.id) == 0
    assert (await _call(client)).status_code == 429  # now from usage_daily


async def test_budget_of_another_model_does_not_apply(client, setup):
    _, key, _ = setup
    await APIKey.filter(id=key.id).update(model_budgets={"claude-opus": 0})
    assert (await _call(client)).status_code == 200


async def test_model_budgets_are_edited_and_reported(client, setup, admin_token):
    tenant, key, _ = setup
    admin = auth_header(admin_token)
    assert (await _call(client)).status_code == 200
    updated = await client.put(f"/api/keys/{key.id}", json={"model_budgets": {"gpt-4o": 5}}, headers=admin)
    assert updated.status_code == 200, updated.text
    assert updated.json()["model_budgets"] == {"gpt-4o": 5}
    assert Decimal(str(updated.json()["model_spend"]["gpt-4o"])) == CHARGE
    shown = await client.put(f"/api/tenants/{tenant.id}", json={"model_budgets": {"gpt-4o": 9}}, headers=admin)
    assert shown.json()["model_budgets"] == {"gpt-4o": 9}
    cleared = await client.put(f"/api/keys/{key.id}", json={"model_budgets": {}}, headers=admin)
    assert cleared.json()["model_budgets"] == {}
    for bad in ({"gpt-4o": -1}, {"": 1}, None):
        response = await client.put(f"/api/keys/{key.id}", json={"model_budgets": bad}, headers=admin)
        assert response.status_code == 422, bad


async def test_reset_replaces_the_secret_and_keeps_the_key(client, setup, admin_token):
    _, key, _ = setup
    await APIKey.filter(id=key.id).update(quota_used=Decimal("1.5"))
    response = await client.post(f"/api/keys/{key.id}/reset", headers=auth_header(admin_token))
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "no-store"
    fresh = response.json()["key"]
    assert fresh != RAW_KEY and response.json()["quota_used"] == 1.5
    assert (await _call(client)).status_code == 401
    ok = await client.post("/v1/chat/completions", json=BODY, headers=auth_header(fresh))
    assert ok.status_code == 200


async def test_grace_keeps_the_old_secret_until_a_later_reset_ends_it(client, setup, admin_token):
    _, key, _ = setup
    admin = auth_header(admin_token)
    await client.post(f"/api/keys/{key.id}/reset", json={"grace_seconds": 600}, headers=admin)
    assert (await _call(client)).status_code == 200
    await client.post(f"/api/keys/{key.id}/reset", json={"grace_seconds": 0}, headers=admin)
    assert (await _call(client)).status_code == 401


async def test_revoked_keys_cannot_be_reset(client, setup, admin_token):
    _, key, _ = setup
    await APIKey.filter(id=key.id).update(is_revoked=True, is_enabled=False)
    response = await client.post(f"/api/keys/{key.id}/reset", headers=auth_header(admin_token))
    assert response.status_code == 409


async def test_request_id_is_sent_upstream_and_the_upstream_id_is_logged(client, setup):
    _, _, provider = setup
    request = httpx.Request("POST", "https://upstream.example.com/v1/chat/completions")
    token = gateway_request_id.set("our-id")
    try:
        await _send_request_id(request)
    finally:
        gateway_request_id.reset(token)
    assert request.headers["x-request-id"] == "our-id"

    provider.response_headers = {"x-upstream-request-id": "vendor-123"}
    assert (await _call(client)).status_code == 200
    await fast_billing.flush_once()
    from app.models import RequestLog
    assert (await RequestLog.get()).upstream_request_id == "vendor-123"


async def test_probes(client, monkeypatch, mock_redis):
    assert (await client.get("/livez")).status_code == 200
    assert (await client.get("/readyz")).status_code == 200

    async def down():
        raise ConnectionError("redis down")

    monkeypatch.setattr(mock_redis, "ping", down)
    assert (await client.get("/livez")).status_code == 200
    assert (await client.get("/readyz")).status_code == 503
    assert (await client.get("/healthz")).status_code == 503


async def test_streaming_requests_are_deduplicated_and_failures_release(client, setup):
    _, _, provider = setup

    async def broken(body, endpoint):
        raise httpx.ConnectError("refused")
        yield ""

    async def answered(body, endpoint):
        yield 'data: {"choices":[{"delta":{"content":"hi"}}]}\n\n'
        yield "data: [DONE]\n\n"

    body = {**BODY, "stream": True}
    provider.send_stream = broken
    assert (await _post(client, body=body)).status_code >= 500  # never reached the upstream
    provider.send_stream = answered
    first = await _post(client, body=body)
    assert first.status_code == 200 and "[DONE]" in first.text
    assert (await _post(client, body=body)).status_code == 409
    await fast_billing.flush_once()
    from app.models import RequestLog
    assert (await RequestLog.filter(status_code=200).get()).first_token_ms >= 1


async def test_log_list_pages_by_cursor_and_filters_by_channel(client, admin_token):
    from app.models import RequestLog
    for index in range(5):
        await RequestLog.create(request_id=f"log-{index}", api_key_id=1, model_requested="m",
                                channel_id=1 if index % 2 else 2)
    admin = auth_header(admin_token)
    first = (await client.get("/api/logs?size=2", headers=admin)).json()
    assert [row["request_id"] for row in first["items"]] == ["log-4", "log-3"]
    cursor = first["items"][-1]["id"]
    second = (await client.get(f"/api/logs?size=2&before_id={cursor}", headers=admin)).json()
    assert [row["request_id"] for row in second["items"]] == ["log-2", "log-1"] and second["total"] == 5
    only = (await client.get("/api/logs?channel_id=1", headers=admin)).json()
    assert [row["request_id"] for row in only["items"]] == ["log-3", "log-1"]


@pytest.mark.parametrize("count", [1, 19, 20, 101, 250])
async def test_latency_percentiles_from_sql_match_a_full_sort(client, admin_token, count):
    from app.models import RequestLog
    values = [(index * 7919) % 1000 for index in range(count)]
    for index, value in enumerate(values):
        await RequestLog.create(request_id=f"lat-{index}", api_key_id=1, model_requested="m",
                                status_code=200, latency_ms=value)
    body = (await client.get("/api/stats/latency", headers=auth_header(admin_token))).json()
    ordered = sorted(values)
    expected = (
        ordered[int(count * 0.50)],
        ordered[int(count * 0.95)] if count >= 20 else ordered[-1],
        ordered[int(count * 0.99)] if count >= 100 else ordered[-1],
    )
    assert (body["p50"], body["p95"], body["p99"]) == expected
    assert [(p["p50"], p["p95"], p["p99"]) for p in body["trend"]] == [expected]
