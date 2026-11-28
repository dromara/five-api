"""One channel, two wire protocols: an OpenAI channel with an Anthropic address (or the reverse).

The channel is one upstream account, so the keys, models, prices, priority and health are shared; only the address
differs per protocol. Requests are still passed through natively: an Anthropic request goes to the Anthropic
address, an OpenAI request to the OpenAI address, and nothing is translated between them.
"""
from decimal import Decimal
from unittest.mock import AsyncMock, patch

import httpx
import pytest

from app.models import APIKey, Channel, ModelPrice, RequestLog
from app.providers.registry import ChannelView, channel_for, channel_protocols, clear_channel_cache, resolve_candidates
from app.services.auth import hash_api_key
from tests.conftest import auth_header, create_test_tenant
from tests.test_proxy import _Upstream

pytestmark = pytest.mark.asyncio

OPENAI_URL = "https://api.deepseek.test"
ANTHROPIC_URL = "https://api.deepseek.test/anthropic"
RAW = "sk-dual-protocol-key"
CHAT_OK = {"choices": [{"message": {"content": "hi"}}], "usage": {"prompt_tokens": 10, "completion_tokens": 5}}
MESSAGE_OK = {"content": [{"type": "text", "text": "hi"}], "stop_reason": "end_turn",
              "usage": {"input_tokens": 10, "output_tokens": 5}}


async def dual_channel(**fields):
    defaults = dict(name="deepseek", provider="openai", base_url=OPENAI_URL, other_base_url=ANTHROPIC_URL,
                    api_key="sk-upstream", models=["deepseek-chat"])
    channel = await Channel.create(**{**defaults, **fields})
    clear_channel_cache()
    return channel


async def key_and_price(model="deepseek-chat"):
    await ModelPrice.create(model=model, prompt_price=Decimal("1"), completion_price=Decimal("2"))
    return await APIKey.create(tenant_id=(await create_test_tenant()).id, name="dual", key_hash=hash_api_key(RAW),
                               key_prefix=RAW[:8], quota_total=Decimal("100"))


def recording_http(payload):
    """A fake upstream that remembers which address each client was built for."""
    seen = []

    def client_for(channel):
        seen.append(channel.base_url)
        http = AsyncMock()
        http.is_closed = False
        http.post = AsyncMock(return_value=_Upstream(payload))
        return http

    return seen, client_for


# --------------------------------------------------------------------------- the channel and its views

async def test_a_channel_serves_its_own_protocol_and_the_other_one_when_it_has_an_address():
    both = await dual_channel()
    one = await Channel.create(name="plain", provider="openai", base_url="https://plain.test", api_key="k", models=["m"])
    anthropic_first = await Channel.create(name="reverse", provider="anthropic", base_url="https://a.test",
                                           other_base_url="https://o.test", api_key="k", models=["m"])
    assert channel_protocols(both) == ["openai", "anthropic"]
    assert channel_protocols(one) == ["openai"]
    assert channel_protocols(anthropic_first) == ["anthropic", "openai"]
    assert channel_for(both, "openai") is both and channel_for(one, "anthropic") is None


async def test_the_view_uses_the_other_address_but_is_the_same_channel_for_everything_else():
    channel = await dual_channel(price_multiplier=Decimal("1.5"), priority=7, weight=3)
    view = channel_for(channel, "anthropic")
    assert isinstance(view, ChannelView)
    assert (view.provider, view.base_url) == ("anthropic", ANTHROPIC_URL)
    assert (view.id, view.name, view.api_key, view.models, view.priority, view.weight, view.price_multiplier) == (
        channel.id, "deepseek", "sk-upstream", ["deepseek-chat"], 7, 3, Decimal("1.5"))
    # The real channel is untouched, and saving through the view writes the real values.
    assert (channel.provider, channel.base_url) == ("openai", OPENAI_URL)
    await view.save()
    stored = await Channel.get(id=channel.id)
    assert (stored.provider, stored.base_url, stored.other_base_url) == ("openai", OPENAI_URL, ANTHROPIC_URL)


async def test_candidates_are_chosen_per_protocol_and_each_candidate_carries_that_protocols_address():
    both = await dual_channel()
    await Channel.create(name="openai-only", provider="openai", base_url="https://oo.test", api_key="k", models=["deepseek-chat"])
    await Channel.create(name="anthropic-only", provider="anthropic", base_url="https://ao.test", api_key="k", models=["deepseek-chat"])
    clear_channel_cache()
    for protocol, expected in (("openai", {OPENAI_URL, "https://oo.test"}), ("anthropic", {ANTHROPIC_URL, "https://ao.test"})):
        seen = await resolve_candidates("deepseek-chat", preferred_protocol=protocol)
        assert {channel.base_url for channel, _ in seen} == expected
        assert all(channel.provider == protocol for channel, _ in seen)
    assert both.id in {channel.id for channel, _ in await resolve_candidates("deepseek-chat", preferred_protocol="anthropic")}
    # With no protocol asked for, a channel is its own self.
    assert next(c for c, _ in await resolve_candidates("deepseek-chat") if c.id == both.id) is not None


async def test_a_key_limited_to_one_dual_channel_can_use_both_protocols():
    channel = await dual_channel()
    other = await Channel.create(name="elsewhere", provider="anthropic", base_url="https://e.test", api_key="k", models=["deepseek-chat"])
    clear_channel_cache()
    for protocol in ("openai", "anthropic"):
        found = await resolve_candidates("deepseek-chat", preferred_protocol=protocol, channel_ids=[channel.id])
        assert [c.id for c, _ in found] == [channel.id]
    assert other.id not in {c.id for c, _ in await resolve_candidates("deepseek-chat", preferred_protocol="openai")}


# --------------------------------------------------------------------------- real requests, natively routed

async def test_an_anthropic_request_goes_to_the_anthropic_address_and_an_openai_request_to_the_openai_address(client):
    await dual_channel()
    api_key = await key_and_price()

    seen, client_for = recording_http(MESSAGE_OK)
    with patch("app.providers.base._shared_http_client", side_effect=client_for):
        reply = await client.post("/v1/messages", json={"model": "deepseek-chat", "max_tokens": 16,
                                                         "messages": [{"role": "user", "content": "hi"}]},
                                  headers=auth_header(RAW))
    assert reply.status_code == 200 and seen == [ANTHROPIC_URL]

    seen, client_for = recording_http(CHAT_OK)
    with patch("app.providers.base._shared_http_client", side_effect=client_for):
        reply = await client.post("/v1/chat/completions", json={"model": "deepseek-chat", "max_tokens": 16,
                                                                 "messages": [{"role": "user", "content": "hi"}]},
                                  headers=auth_header(RAW))
    assert reply.status_code == 200 and seen == [OPENAI_URL]

    # One channel, one price: both requests are billed at the channel's price and logged against it.
    logs = await RequestLog.filter(api_key_id=api_key.id).order_by("id")
    assert [log.provider for log in logs] == ["anthropic", "openai"]
    assert len({log.channel_id for log in logs}) == 1 and logs[0].cost == logs[1].cost == Decimal("0.000020")


async def test_a_dual_channel_gives_one_account_to_both_protocols_through_the_key_pool(client):
    await dual_channel(api_key="sk-one\nsk-two")
    await key_and_price()
    keys_used = []

    def client_for(view):
        http = AsyncMock()
        http.is_closed = False

        async def post(*args, **kwargs):
            keys_used.append((view.provider, kwargs.get("headers", {}).get("x-api-key") or kwargs.get("headers", {}).get("Authorization")))
            return _Upstream(MESSAGE_OK if view.provider == "anthropic" else CHAT_OK)

        http.post = post
        return http

    with patch("app.providers.base._shared_http_client", side_effect=client_for):
        for path, body in (("/v1/messages", {"model": "deepseek-chat", "max_tokens": 8, "messages": [{"role": "user", "content": "hi"}]}),
                           ("/v1/chat/completions", {"model": "deepseek-chat", "messages": [{"role": "user", "content": "hi"}]})):
            assert (await client.post(path, json=body, headers=auth_header(RAW))).status_code == 200
    # Both protocols drew on the one channel's key list, each sending the key in its own header format.
    assert {protocol for protocol, _ in keys_used} == {"anthropic", "openai"}
    assert {key for protocol, key in keys_used if protocol == "anthropic"} <= {"sk-one", "sk-two"}
    assert {key for protocol, key in keys_used if protocol == "openai"} <= {"Bearer sk-one", "Bearer sk-two"}


# --------------------------------------------------------------------------- admin API

async def test_the_admin_api_creates_shows_and_clears_the_second_address(client, admin_token):
    headers = auth_header(admin_token)
    made = await client.post("/api/channels", json={
        "name": "ds", "provider": "openai", "base_url": OPENAI_URL, "other_base_url": ANTHROPIC_URL + "/",
        "api_key": "sk-x", "models": ["deepseek-chat"]}, headers=headers)
    assert made.status_code == 201
    body = made.json()
    assert body["other_base_url"] == ANTHROPIC_URL and body["protocols"] == ["openai", "anthropic"]

    one = await client.post("/api/channels", json={"name": "solo", "provider": "anthropic", "base_url": "https://s.test",
                                                    "other_base_url": "  ", "api_key": "k"}, headers=headers)
    assert one.json()["other_base_url"] is None and one.json()["protocols"] == ["anthropic"]

    cleared = await client.put(f"/api/channels/{body['id']}", json={"other_base_url": ""}, headers=headers)
    assert cleared.status_code == 200 and cleared.json()["other_base_url"] is None and cleared.json()["protocols"] == ["openai"]
    added = await client.put(f"/api/channels/{body['id']}", json={"other_base_url": ANTHROPIC_URL}, headers=headers)
    assert added.json()["protocols"] == ["openai", "anthropic"]
    untouched = await client.put(f"/api/channels/{body['id']}", json={"name": "renamed"}, headers=headers)
    assert untouched.json()["other_base_url"] == ANTHROPIC_URL  # other edits leave the address alone


@pytest.mark.parametrize("bad", ["ftp://x.test", "https://user:pw@x.test", "http://public.example.com", "not a url"])
async def test_the_second_address_is_checked_like_the_first_one(client, admin_token, bad):
    refused = await client.post("/api/channels", json={"name": "bad", "provider": "openai", "base_url": OPENAI_URL,
                                                        "other_base_url": bad, "api_key": "k"}, headers=auth_header(admin_token))
    assert refused.status_code == 422


async def test_the_model_hub_and_the_tenant_channel_list_show_every_protocol(client, admin_token):
    from tests.conftest import create_tenant_account
    channel = await dual_channel()
    hub = (await client.get("/api/models", headers=auth_header(admin_token))).json()["items"]
    model = next(item for item in hub if item["model"] == "deepseek-chat")
    assert model["providers"] == ["anthropic", "openai"] and model["channel_count"] == 1
    assert model["channels"][0]["protocols"] == ["openai", "anthropic"]
    _, _, headers = await create_tenant_account()
    listed = (await client.get("/api/keys/channels", headers=headers)).json()
    assert next(entry for entry in listed if entry["id"] == channel.id)["protocols"] == ["openai", "anthropic"]
    # The tenant's view still carries no upstream address.
    assert OPENAI_URL not in str(listed) and ANTHROPIC_URL not in str(listed)


async def test_listing_models_from_a_dual_channel_uses_the_openai_address(client, admin_token):
    channel = await dual_channel(provider="anthropic", base_url=ANTHROPIC_URL, other_base_url=OPENAI_URL)
    called = []

    async def fake_fetch(provider, base_url, api_key):
        called.append((provider, base_url))
        return {"models": ["deepseek-chat"]}

    with patch("app.routers.channels._fetch_models_from_upstream", side_effect=fake_fetch):
        result = await client.post(f"/api/channels/{channel.id}/fetch-models", headers=auth_header(admin_token))
    assert result.status_code == 200 and called == [("openai", OPENAI_URL)]


# --------------------------------------------------------------------------- connection checks

async def test_connection_checks_cover_both_addresses_and_say_which_is_which():
    from app.services.channel_checks import run_channel_checks
    channel = await dual_channel()
    addresses = []

    def client_for(view):
        addresses.append((view.provider, view.base_url))
        http = AsyncMock()
        http.is_closed = False
        http.send = AsyncMock(side_effect=httpx.ConnectError("refused"))
        return http

    with patch("app.providers.base._shared_http_client", side_effect=client_for):
        results = await run_channel_checks(channel, "deepseek-chat")
    assert {(r.protocol, r.kind) for r in results} == (
        {("openai", k) for k in ("models", "chat", "chat_stream", "responses", "responses_stream")}
        | {("anthropic", k) for k in ("models", "messages", "messages_stream")})
    assert ("openai", OPENAI_URL) in addresses and ("anthropic", ANTHROPIC_URL) in addresses
    assert [r.protocol for r in results][:5] == ["openai"] * 5  # the channel's own protocol comes first


async def test_a_single_protocol_channel_is_still_checked_only_at_its_own_address():
    from app.services.channel_checks import run_channel_checks
    channel = await Channel.create(name="solo", provider="anthropic", base_url="https://solo.test", api_key="k", models=["m"])
    http = AsyncMock()
    http.is_closed = False
    http.send = AsyncMock(side_effect=httpx.ConnectError("refused"))
    with patch("app.providers.base._shared_http_client", return_value=http):
        results = await run_channel_checks(channel, "m")
    assert {r.protocol for r in results} == {"anthropic"} and len(results) == 3


# --------------------------------------------------------------------------- video follow-ups

async def test_video_follow_ups_use_the_openai_address_of_a_channel_whose_own_protocol_is_anthropic():
    from app.routers.openai_proxy import PROVIDER_MAP, _unbilled_video_upstream
    channel = await dual_channel(provider="anthropic", base_url=ANTHROPIC_URL, other_base_url=OPENAI_URL)
    built = []
    real = PROVIDER_MAP["openai"]

    class Spy(real):
        def __init__(self, ch):
            built.append((ch.provider, ch.base_url))
            super().__init__(ch)

        async def send_raw(self, *args, **kwargs):
            return httpx.Response(200, json={"status": "completed"}, request=httpx.Request("GET", "https://x.test"))

    with patch.dict(PROVIDER_MAP, {"openai": Spy}):
        response = await _unbilled_video_upstream({"channel_id": channel.id, "key": "sk-upstream"}, "GET", "/v1/videos/1")
    assert response.status_code == 200 and built == [("openai", OPENAI_URL)]


async def test_the_model_hub_marks_scores_from_an_older_suite_and_shows_what_each_check_cost(client, admin_token):
    from app.models import ModelProbe
    channel = await dual_channel()
    await ModelProbe.create(channel_id=channel.id, model="deepseek-chat", actual_model="deepseek-chat", kind="svg",
                            status="passed", suite_version="pelican-v2", score=94, checks=[], actor_id=0, cost="0.0021")
    await ModelProbe.create(channel_id=channel.id, model="deepseek-chat", actual_model="deepseek-chat", kind="capability",
                            status="passed", suite_version="questions-v3", score=80, checks=[], actor_id=0, cost="0.013")
    hub = (await client.get("/api/models", headers=auth_header(admin_token))).json()["items"]
    entry = next(item for item in hub if item["model"] == "deepseek-chat")["channels"][0]
    assert entry["svg"]["stale"] is True and entry["svg"]["cost"] == pytest.approx(0.0021)
    assert entry["capability"]["stale"] is False and entry["capability"]["cost"] == pytest.approx(0.013)


# --------------------------------------------------------------------------- probes prefer the OpenAI protocol

async def probe_on(channel, kind="health"):
    from app.services.model_checks import run_probe
    seen = []

    def client_for(view):
        seen.append((view.provider, view.base_url))
        http = AsyncMock()
        http.is_closed = False
        http.post = AsyncMock(return_value=_Upstream(MESSAGE_OK if view.provider == "anthropic" else CHAT_OK))
        return http

    with patch("app.providers.base._shared_http_client", side_effect=client_for):
        record = await run_probe(channel, "deepseek-chat", kind, None)
    return record, seen


@pytest.mark.parametrize("own", ["openai", "anthropic"])
async def test_a_probe_uses_the_openai_address_of_a_channel_that_serves_both_whichever_is_its_own(own):
    channel = await dual_channel(provider=own, base_url=OPENAI_URL if own == "openai" else ANTHROPIC_URL,
                                 other_base_url=ANTHROPIC_URL if own == "openai" else OPENAI_URL)
    record, seen = await probe_on(channel)
    assert seen == [("openai", OPENAI_URL)] and record.status == "healthy"
    assert record.usage["protocol"] == "openai" and record.channel_id == channel.id


async def test_the_question_test_and_the_drawing_also_run_on_openai():
    channel = await dual_channel(provider="anthropic", base_url=ANTHROPIC_URL, other_base_url=OPENAI_URL)
    for kind in ("capability", "svg"):
        record, seen = await probe_on(channel, kind)
        assert {entry for entry in seen} == {("openai", OPENAI_URL)} and record.usage["protocol"] == "openai"


async def test_a_channel_with_only_the_anthropic_protocol_is_still_probed_on_anthropic():
    channel = await Channel.create(name="claude", provider="anthropic", base_url="https://claude.test", api_key="k", models=["deepseek-chat"])
    record, seen = await probe_on(channel)
    assert seen == [("anthropic", "https://claude.test")] and record.usage["protocol"] == "anthropic"
