"""Long-context tiers and time-window multipliers."""
from decimal import Decimal

import pytest

from app.models import ModelPrice
from app.routers.anthropic_proxy import _extract_anthropic_usage
from app.services import price_calc
from app.services.billing_quotes import pick_quote, quote_cost, selling_quote
from tests.conftest import auth_header

pytestmark = pytest.mark.asyncio


def _quote(**extra) -> dict:
    quote = {
        "model": "m", "source": "global", "multiplier": "1",
        "prices": {"input": "2", "output": "8", "cache_read": "0.5", "cache_write": "2.5",
                   "request": "0"},
        "tiers": None, "time_multiplier": "1",
    }
    quote.update(extra)
    return quote


def _lines(result: dict) -> dict[str, Decimal]:
    return {key: Decimal(value) for key, value in result["detail"]["lines"].items()}


TIERS = {
    "mode": "jump",
    "bands": [
        {"above_tokens": 100_000, "input": "7", "output": "35"},
        {"above_tokens": 200_000, "input": "10", "output": "45", "cache_read": "0.5"},
    ],
}

TIERS_SINGLE = {
    "mode": "jump",
    "bands": [{"above_tokens": 200_000, "input": "10", "output": "45"}],
}


# ── long-context tiers ─────────────────────────────────────


async def test_tier_boundary_is_strict_and_jumps_the_whole_order():
    quote = _quote(tiers=TIERS_SINGLE)
    base = quote_cost(quote, 200_000, 1_000, 0, 0, 0)
    assert base["detail"]["tier"] is None
    assert _lines(base)["input"] == Decimal("0.4") and _lines(base)["output"] == Decimal("0.008")

    over = quote_cost(quote, 200_001, 1_000, 0, 0, 0)
    assert over["detail"]["tier"] == 200_000
    # The whole order uses the top band's rates, not only the excess.
    assert _lines(over)["input"] == Decimal("2.00001") and _lines(over)["output"] == Decimal("0.045")
    assert over["cost"] == sum(value.quantize(price_calc.USD_STEP) for value in _lines(over).values())


async def test_multiple_bands_pick_the_highest_match_and_fill_missing_keys_from_base():
    quote = _quote(tiers=TIERS)
    mid = quote_cost(quote, 150_000, 0, 0, 0, 0)
    assert mid["detail"]["tier"] == 100_000 and _lines(mid)["input"] == Decimal("1.05")
    # Band 100k sets no cache_read, so the base cache_read price applies.
    assert _lines(quote_cost(quote, 150_000, 0, 100_000, 0, 0))["cache_read"] == Decimal("0.05")
    top = quote_cost(quote, 200_001, 0, 200_000, 0, 0)
    assert top["detail"]["tier"] == 200_000


async def test_total_input_includes_cache_read_and_write():
    quote = _quote(tiers=TIERS_SINGLE)
    # 150k fresh + 50k cache read = 200k total: still the base band.
    at = quote_cost(quote, 200_000, 0, 50_000, 0, 0)
    assert at["detail"]["tier"] is None
    # One more fresh token crosses the threshold.
    above = quote_cost(quote, 200_001, 0, 50_000, 0, 0)
    assert above["detail"]["tier"] == 200_000


async def test_anthropic_input_basis_matches_openai_for_the_threshold():
    usage = _extract_anthropic_usage({"usage": {
        "input_tokens": 100_000, "cache_read_input_tokens": 100_000, "output_tokens": 1}})
    assert usage["prompt_tokens"] == 200_000
    quote = _quote(tiers=TIERS_SINGLE)
    assert quote_cost(quote, usage["prompt_tokens"], 1, usage["cached_tokens"], 0, 0)["detail"]["tier"] is None
    usage = _extract_anthropic_usage({"usage": {
        "input_tokens": 100_001, "cache_read_input_tokens": 100_000, "output_tokens": 1}})
    assert usage["prompt_tokens"] == 200_001
    assert quote_cost(quote, usage["prompt_tokens"], 1, usage["cached_tokens"], 0, 0)["detail"]["tier"] == 200_000


async def test_tiers_unset_leave_price_unchanged_and_invalid_tiers_rejected(client, admin_token):
    await ModelPrice.create(model="plain", prompt_price=Decimal("2"), completion_price=Decimal("8"))
    assert quote_cost(await selling_quote("plain"), 300_000, 0, 0, 0, 0)["cost"] == Decimal("0.6")
    headers = auth_header(admin_token)
    bad_order = await client.post("/api/model-prices", headers=headers,
                                  json={"model": "bad1", "tiers": {"bands": [{"above_tokens": 10}, {"above_tokens": 10}]}})
    bad_mode = await client.post("/api/model-prices", headers=headers,
                                 json={"model": "bad2", "tiers": {"mode": "graduated", "bands": []}})
    assert bad_order.status_code == 422 and bad_mode.status_code == 422


# ── cache read/write fallback ───────────────────────────────

async def test_unused_fallback_buckets_are_not_reported_unpriced():
    no_read = _quote(prices={**_quote()["prices"], "cache_read": None})
    assert quote_cost(no_read, 1_000, 0, 0, 0, 0)["detail"]["unpriced"] == []
    with_read = quote_cost(no_read, 1_000, 0, 100, 0, 0)
    assert with_read["detail"]["unpriced"] == ["cache_read"]

    no_write = _quote(prices={**_quote()["prices"], "cache_write": None})
    assert quote_cost(no_write, 1_000, 0, 0, 0, 0)["detail"]["unpriced"] == []
    with_write = quote_cost(no_write, 1_000, 0, 0, 100, 0)
    assert with_write["detail"]["unpriced"] == ["cache_write"]


def test_anthropic_billing_usage_converts_to_openai_basis():
    usage = _extract_anthropic_usage({"usage": {
        "input_tokens": 100_000, "cache_read_input_tokens": 100_000,
        "cache_creation_input_tokens": 500, "output_tokens": 1}})
    # prompt_tokens = input + cache_read + cache_creation = 200_500
    assert usage["prompt_tokens"] == 200_500
    assert usage["cached_tokens"] == 100_000
    assert usage["cache_write_tokens"] == 500


async def test_unpriced_report_lists_incomplete_models_and_spend_ratio(client, admin_token):
    from datetime import date

    from app.models import Channel, RequestLog, UsageDaily

    await Channel.create(name="cover", provider="openai", base_url="https://cover.example.com", api_key="k",
                         models=["complete-m", "fixed-m", "disabled-m", "legacy-m", "no-row-m", "openai-plain"],
                         price_overrides={"fixed-m": {"prompt": 1, "completion": 2}})
    await ModelPrice.create(model="complete-m", prompt_price=2, completion_price=8)
    await ModelPrice.create(model="openai-plain", prompt_price=2, completion_price=8)
    await ModelPrice.create(model="disabled-m", prompt_price=2, completion_price=8, is_active=False)
    await ModelPrice.create(model="legacy-m", prompt_price=2, completion_price=8)
    await RequestLog.create(request_id="u1", api_key_id=1, model_requested="legacy-m", cost=Decimal("1.5"),
                            cost_detail={"unpriced": ["cache_read"]})
    await RequestLog.create(request_id="u2", api_key_id=1, model_requested="legacy-m", cost=Decimal("0.5"),
                            cost_detail={"unpriced": ["cache_read"]})
    today = date.today()
    await UsageDaily.create(day=today, api_key_id=1, model="complete-m", cost=Decimal("6"))
    await UsageDaily.create(day=today, api_key_id=1, model="fixed-m", cost=Decimal("2"))
    await UsageDaily.create(day=today, api_key_id=1, model="legacy-m", cost=Decimal("2"))

    report = await client.get("/api/model-prices/unpriced", headers=auth_header(admin_token))
    assert report.status_code == 200
    body = report.json()
    items = {item["model"]: item for item in body["items"]}
    assert "complete-m" not in items and "fixed-m" not in items and "openai-plain" not in items
    assert items["disabled-m"]["missing"] == ["price"]
    assert items["no-row-m"]["missing"] == ["price"]
    # legacy-m has a complete row, but its 7-day requests hit a fallback bucket.
    assert items["legacy-m"]["missing"] == ["cache_read"]
    assert items["legacy-m"]["unpriced_requests_7d"] == 2
    assert items["legacy-m"]["unpriced_cost_7d"] == 2.0
    assert body["totals"]["models_total"] == 6
    # Complete: complete-m, fixed-m, openai-plain. disabled/no-row are missing price; legacy had unpriced use.
    assert body["totals"]["models_complete"] == 3
    assert body["totals"]["complete_ratio"] == round(3 / 6, 4)
    assert body["totals"]["spend_total_7d"] == 10.0
    assert body["totals"]["spend_complete_ratio"] == 0.8


async def test_list_model_prices_filters_by_search_and_status(client, admin_token):
    await ModelPrice.create(model="search-gpt", prompt_price=1, completion_price=2)
    await ModelPrice.create(model="search-other", prompt_price=1, completion_price=2, is_active=False)
    h = auth_header(admin_token)
    found = await client.get("/api/model-prices", params={"q": "search-gpt"}, headers=h)
    assert [item["model"] for item in found.json()["items"]] == ["search-gpt"]
    inactive = await client.get("/api/model-prices", params={"q": "search-", "is_active": "false"}, headers=h)
    body = inactive.json()
    assert [item["model"] for item in body["items"]] == ["search-other"] and body["total"] == 1
    active = await client.get("/api/model-prices", params={"q": "search-", "is_active": "true"}, headers=h)
    assert [item["model"] for item in active.json()["items"]] == ["search-gpt"]


# ── time windows ────────────────────────────────────────────

WINDOWS = [{"start": 990, "end": 1439, "multiplier": 0.5}, {"start": 0, "end": 30, "multiplier": 0.5}]


@pytest.mark.parametrize("minute,expected", [(989, 1), (990, 0.5), (1439, 0.5), (0, 0.5), (30, 0.5), (31, 1)])
async def test_time_window_boundaries_and_cross_midnight(minute, expected):
    assert price_calc.time_multiplier(WINDOWS, minute) == Decimal(str(expected))
    quote = _quote(time_multiplier=str(price_calc.time_multiplier(WINDOWS, minute)))
    assert quote_cost(quote, 1_000_000, 0, 0, 0, 0)["cost"] == Decimal("2") * Decimal(str(expected))


async def test_selling_quote_applies_time_window_facts():
    await ModelPrice.create(model="windowed", prompt_price=Decimal("2"), completion_price=Decimal("8"),
                            time_windows=WINDOWS)
    cheap = await selling_quote("windowed", facts={"utc_minute": 990})
    assert cheap["time_multiplier"] == "0.5"
    assert quote_cost(cheap, 1_000_000, 0, 0, 0, 0)["cost"] == Decimal("1")
    normal = await selling_quote("windowed", facts={"utc_minute": 600})
    assert normal["time_multiplier"] == "1"


async def test_window_and_tier_validation(client, admin_token):
    headers = auth_header(admin_token)
    overlap = await client.post("/api/model-prices", headers=headers, json={
        "model": "ov", "time_windows": [{"start": 0, "end": 100, "multiplier": 1},
                                         {"start": 100, "end": 200, "multiplier": 0.5}]})
    reverse = await client.post("/api/model-prices", headers=headers, json={
        "model": "rv", "time_windows": [{"start": 100, "end": 50, "multiplier": 0.5}]})
    assert overlap.status_code == 422 and reverse.status_code == 422
