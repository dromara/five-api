"""Price evaluation for one request: token buckets, long-context tiers and time windows.

One pure function computes every customer charge; quote snapshots, settlement and previews
all go through it, so there is no second pricing path.
"""
from decimal import Decimal, ROUND_CEILING

from app.services.pricing import USD_STEP

TOKEN_BUCKETS = ("input", "output", "cache_read", "cache_write")
REQUIRED_RATES = ("input", "output")
# Optional token buckets fall back to another rate when the price does not set them.
# An explicit zero is free and never falls back.
FALLBACK_CHAIN = {
    "cache_read": ("input",),
    "cache_write": ("input",),
}
_MILLION = Decimal(1_000_000)


def dec(value) -> Decimal | None:
    if value is None:
        return None
    return value if isinstance(value, Decimal) else Decimal(str(value))


def time_multiplier(time_windows, utc_minute) -> Decimal:
    """Multiplier of the window containing the UTC minute, or 1 outside every window."""
    if not time_windows or utc_minute is None:
        return Decimal(1)
    minute = int(utc_minute) % 1440
    for window in time_windows:
        if int(window["start"]) <= minute <= int(window["end"]):
            return Decimal(str(window["multiplier"]))
    return Decimal(1)


def _resolve_rates(prices: dict, tier: dict | None,
                   used: set[str] | None = None) -> tuple[dict[str, Decimal | None], list[str]]:
    """Resolve base and tier rates; `used` limits fallback reporting to buckets the request used."""
    unpriced: list[str] = []
    rates: dict[str, Decimal | None] = {}
    for key in TOKEN_BUCKETS:
        override = dec(tier.get(key)) if tier and tier.get(key) is not None else None
        rates[key] = override if override is not None else dec(prices.get(key))
    for key in ("cache_read", "cache_write"):
        if rates[key] is None:
            for fallback in FALLBACK_CHAIN[key]:
                if rates.get(fallback) is not None:
                    rates[key] = rates[fallback]
                    if used is None or key in used:
                        unpriced.append(key)
                    break
    return rates, unpriced


def _tier_for(bands: list[dict], total_input: int) -> dict | None:
    """The highest band strictly below total_input; jump mode bills the whole order at it."""
    matched = None
    for band in bands:
        if total_input > int(band["above_tokens"]):
            if matched is None or int(band["above_tokens"]) > int(matched["above_tokens"]):
                matched = band
    return matched


def compute_lines(price_row: dict, usage: dict, facts: dict | None = None):
    """Lines, total cost, matched tier id and unpriced buckets for one request.

    price_row is a selling-price snapshot: token `prices`, `multiplier` (channel), and optional
    `tiers` and peak/off-peak `time_windows`. usage holds token counts with `input` meaning
    fresh input, plus `request_units` for per-request media pricing.
    """
    facts = facts or {}
    prices = price_row.get("prices") or {}
    counts = {key: int(usage.get(key, 0) or 0) for key in TOKEN_BUCKETS}
    request_units = int(usage.get("request_units", 0) or 0)
    if min([*counts.values(), request_units]) < 0:
        raise ValueError("Invalid upstream token usage")

    total_input = counts["input"] + counts["cache_read"] + counts["cache_write"]
    bands = (price_row.get("tiers") or {}).get("bands") or []
    tier = _tier_for(bands, total_input)
    # Only buckets that actually carried tokens count as fallback-priced; an unused bucket
    # inheriting another rate is not a pricing gap for this request.
    used_fallbacks = {key for key in ("cache_read", "cache_write") if counts[key] > 0}
    rates, unpriced = _resolve_rates(prices, tier, used_fallbacks)
    for key in REQUIRED_RATES:
        if rates.get(key) is None:
            raise ValueError(f"Missing required price: {key}")

    channel_raw = dec(price_row.get("multiplier"))
    channel = channel_raw if channel_raw is not None else Decimal(1)
    time_mult = dec(price_row.get("time_multiplier"))
    time_mult = time_multiplier(price_row.get("time_windows"), facts.get("utc_minute")) \
        if time_mult is None else time_mult
    token_mult = channel * time_mult

    lines: dict[str, Decimal] = {}
    for key in TOKEN_BUCKETS:
        lines[key] = counts[key] * rates[key] * token_mult / _MILLION
    request_price = dec(prices.get("request"))
    lines["request"] = Decimal(request_units) * (request_price or Decimal(0)) * channel

    cost = sum(lines.values(), Decimal(0)).quantize(USD_STEP)
    input_rate = rates["input"]
    savings = (
        counts["cache_read"] * (input_rate - rates["cache_read"])
        - counts["cache_write"] * (rates["cache_write"] - input_rate)
    ) * token_mult / _MILLION
    tier_id = int(tier["above_tokens"]) if tier is not None else None
    return {
        "lines": lines,
        "cost": cost,
        "tier": tier_id,
        "unpriced": unpriced,
        "cache_savings": savings.quantize(USD_STEP),
    }


def estimate_cost(price_row: dict, input_tokens: int, output_tokens: int, request_units: int,
                  facts: dict | None = None) -> Decimal:
    """Upper bound of a request's cost, used to hold unknown outcomes.

    The tier is bounded by the estimated input cap; token rates take the highest of the base
    and every tier the cap could reach.
    """
    facts = facts or {}
    prices = price_row.get("prices") or {}
    bands = (price_row.get("tiers") or {}).get("bands") or []
    reachable = [None] + [band for band in bands if input_tokens > int(band["above_tokens"])]
    input_rates = []
    output_rates = []
    for tier in reachable:
        resolved, _ = _resolve_rates(prices, tier)
        input_rates.extend(rate for key in ("input", "cache_read", "cache_write")
                           if (rate := resolved.get(key)) is not None)
        if resolved.get("output") is not None:
            output_rates.append(resolved["output"])
    channel_raw = dec(price_row.get("multiplier"))
    channel = channel_raw if channel_raw is not None else Decimal(1)
    time_mult = dec(price_row.get("time_multiplier"))
    time_mult = time_multiplier(price_row.get("time_windows"), facts.get("utc_minute")) \
        if time_mult is None else time_mult
    token_mult = channel * time_mult
    max_input = max(input_rates, default=Decimal(0))
    max_output = max(output_rates, default=Decimal(0))
    request_price = dec(prices.get("request")) or Decimal(0)
    cost = (
        Decimal(input_tokens) * max_input * token_mult
        + Decimal(output_tokens) * max_output * token_mult
    ) / _MILLION + Decimal(request_units) * request_price * channel
    return cost.quantize(USD_STEP, rounding=ROUND_CEILING)
