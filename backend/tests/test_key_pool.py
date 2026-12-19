from tests.conftest import create_test_tenant
from decimal import Decimal
from unittest.mock import AsyncMock, patch

import httpx

from app.models import APIKey, Channel, ModelPrice
from app.services.auth import hash_api_key
from app.services.channel_health import is_channel_healthy
from app.services.key_pool import available_keys, retry_after_seconds
from app.utils.secrets import encrypt_secret, mask_secret, split_keys
from tests.conftest import auth_header


RAW_KEY = "sk-pool-client-key"


def _resp(status, payload, headers=None):
    return httpx.Response(
        status, json=payload, headers=headers or {},
        request=httpx.Request("POST", "https://api.openai.test/v1/chat/completions"),
    )


def _http(*responses):
    http = AsyncMock()
    http.is_closed = False
    http.post = AsyncMock(side_effect=list(responses))
    return http


async def _env(keys: str):
    ch = await Channel.create(
        name="pool", provider="openai", base_url="https://api.openai.test",
        api_key=encrypt_secret(keys), models=["gpt-4o"], timeout=60,
    )
    await ModelPrice.create(model="gpt-4o", prompt_price=Decimal("2.5"), completion_price=Decimal("10"))
    await APIKey.create(tenant_id=(await create_test_tenant()).id,
        name="pool-key", key_hash=hash_api_key(RAW_KEY), key_prefix=RAW_KEY[:8],
        quota_total=Decimal("-1"),
    )
    return ch


def _sent_keys(http):
    return [call.kwargs["headers"]["Authorization"] for call in http.post.await_args_list]


OK = {"choices": [{"message": {"content": "hi"}}], "usage": {"prompt_tokens": 1, "completion_tokens": 1}}


def test_split_and_mask():
    assert split_keys(" a1\n\nb2, a1\nc3 ") == ["a1", "b2", "c3"]
    assert mask_secret("sk-abcdefghijkl") == "sk-a••••••••ijkl"
    assert mask_secret("sk-abcdefghijkl\nsk-zzzzzzzzzzzz") == "sk-a••••••••ijkl (+1)"


def test_retry_after_parsing():
    def exc(headers):
        return httpx.HTTPStatusError("x", request=None, response=_resp(429, {}, headers))

    assert retry_after_seconds(exc({"retry-after": "12"})) == 13
    assert retry_after_seconds(exc({"retry-after-ms": "1500"})) == 2
    assert retry_after_seconds(exc({})) == 30
    assert retry_after_seconds(exc({"retry-after": "99999"})) == 3600


async def test_rate_limited_key_rotates_on_same_channel(client):
    ch = await _env("sk-first\nsk-second")
    http = _http(_resp(429, {"error": {"message": "slow"}}, {"retry-after": "120"}), _resp(200, OK))
    with patch("app.providers.base._shared_http_client", return_value=http):
        resp = await client.post(
            "/v1/chat/completions",
            json={"model": "gpt-4o", "messages": [{"role": "user", "content": "hi"}]},
            headers=auth_header(RAW_KEY),
        )
    assert resp.status_code == 200
    first, second = _sent_keys(http)
    assert first != second
    assert await is_channel_healthy(ch.id)
    ready = await available_keys(ch.id, ["sk-first", "sk-second"])
    assert ready == [second.removeprefix("Bearer ")]


async def test_all_keys_limited_cools_channel(client):
    ch = await _env("sk-first\nsk-second")
    limited = {"error": {"message": "slow"}}
    http = _http(_resp(429, limited, {"retry-after": "60"}), _resp(429, limited, {"retry-after": "60"}))
    with patch("app.providers.base._shared_http_client", return_value=http):
        resp = await client.post(
            "/v1/chat/completions",
            json={"model": "gpt-4o", "messages": [{"role": "user", "content": "hi"}]},
            headers=auth_header(RAW_KEY),
        )
    assert resp.status_code == 429
    assert http.post.await_count == 2
    assert not await is_channel_healthy(ch.id)


async def test_channel_response_reports_key_count(client, admin_token):
    created = await client.post(
        "/api/channels",
        json={
            "name": "multi", "provider": "openai", "base_url": "https://api.openai.test",
            "api_key": "sk-aaaaaaaaaaaa\nsk-bbbbbbbbbbbb\n", "models": ["gpt-4o"],
        },
        headers=auth_header(admin_token),
    )
    assert created.status_code in (200, 201)
    body = created.json()
    assert body["key_count"] == 2
    assert body["api_key"].endswith("(+1)")


async def test_a_failed_model_is_never_replaced_by_another_one(client, admin_token):
    """An older version could move a request to a different model once every channel of the requested one failed.
    That was removed: the customer asked for one model, is priced for one, and must not be silently served another.
    Rules left in a stored configuration are ignored."""
    from app.models import ModelPrice, RequestLog, SystemSetting
    from app.services.settings_service import clear_settings_cache
    await ModelPrice.create(model="big-model")
    await ModelPrice.create(model="small-model", prompt_price=Decimal("1000000"))
    await Channel.create(name="opus", provider="openai", base_url="https://api.openai.test",
                         api_key="sk-a", models=["big-model"], timeout=60, max_retries=0)
    await Channel.create(name="sonnet", provider="openai", base_url="https://api.openai.test",
                         api_key="sk-b", models=["small-model"], timeout=60)
    await APIKey.create(tenant_id=(await create_test_tenant()).id, name="fb-key", key_hash=hash_api_key(RAW_KEY),
                        key_prefix=RAW_KEY[:8], quota_total=Decimal("-1"))
    await SystemSetting.update_or_create(key="gateway", defaults={"value": {
        "model_fallbacks": {"big-model": ["small-model"]}}})
    clear_settings_cache()

    http = _http(_resp(503, {"error": {"message": "overloaded"}}))
    with patch("app.providers.base._shared_http_client", return_value=http):
        resp = await client.post("/v1/chat/completions",
                                 json={"model": "big-model", "messages": [{"role": "user", "content": "hi"}]},
                                 headers=auth_header(RAW_KEY))
    assert resp.status_code >= 500  # the request fails; it is not answered by another model
    assert [call.kwargs["json"]["model"] for call in http.post.await_args_list] == ["big-model"]
    assert not await RequestLog.filter(model_actual="small-model").exists()
    shown = (await client.get("/api/settings", headers=auth_header(admin_token))).json()
    assert "model_fallbacks" not in shown
    # Clients that still send the removed field are not rejected; it is just ignored.
    sent = await client.put("/api/settings", json={"log_retention_days": 30, "model_fallbacks": {"a": ["b"]}},
                            headers=auth_header(admin_token))
    assert sent.status_code == 200 and "model_fallbacks" not in sent.json()