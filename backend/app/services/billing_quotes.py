"""Immutable per-request customer prices: model selling price × channel price multiplier."""
from decimal import Decimal

from fastapi import HTTPException

from app.models import ModelPrice
from app.services import price_calc
from app.services.price_calc import time_multiplier

PUBLIC_PRICE_FIELDS = {"input": "prompt", "output": "completion", "cache_read": "cached",
                       "cache_write": "cache_write", "request": "request"}


def _not_priced(message: str) -> HTTPException:
    return HTTPException(400, {"error": {"type": "invalid_request_error", "code": "model_not_priced",
                                         "message": message}})


def quote_names(model: str, alias: str) -> list[str]:
    return [name for name in dict.fromkeys([alias, model]) if name]


async def price_rows(names) -> dict[str, ModelPrice]:
    names = list(names)
    return {row.model: row for row in await ModelPrice.filter(model__in=names)} if names else {}


def channel_override(channel, names: list[str]) -> dict | None:
    """A fixed customer price set on the channel, by public alias or upstream model name."""
    overrides = (getattr(channel, "price_overrides", None) or {}) if channel is not None else {}
    for name in names:
        raw = overrides.get(name)
        if raw is not None:
            prompt = raw.get("prompt", 0)
            return {
                "input": str(prompt), "output": str(raw.get("completion", 0)),
                "cache_read": str(raw.get("cached", 0)),
                "cache_write": str(raw.get("cache_write", prompt)),
                "request": str(raw.get("request", 0)),
            }
    return None


def _quote_from_prices(model: str, source: str, prices: dict, multiplier: Decimal, *,
                       tiers=None, time_windows=None, facts: dict | None = None) -> dict:
    facts = facts or {}
    utc_minute = facts.get("utc_minute")
    return {
        "model": model, "source": source, "prices": prices, "multiplier": str(multiplier),
        "tiers": tiers,
        "time_multiplier": str(time_multiplier(time_windows, utc_minute)),
    }


def pick_quote(model: str, names: list[str], rows: dict[str, ModelPrice], channel=None,
               facts: dict | None = None) -> dict:
    """The alias wins over the upstream name, so a mapped name can be sold at its own price.

    A disabled model price refuses the request even when the channel fixes a price.
    Only explicitly configured prices are used; there is no catalog fallback.
    """
    requested = names[0] if names else model
    row = next((rows[name] for name in names if name in rows), None)
    if row is not None and not row.is_active:
        raise _not_priced(f"Model {requested} is not on sale; ask the platform administrator to enable its price")
    override = channel_override(channel, names)
    multiplier = Decimal(str(channel.price_multiplier)) if channel is not None else Decimal(1)
    if override is not None:
        return _quote_from_prices(model, "channel", override, Decimal(1))
    if row is not None:
        prices = {
            "input": str(row.prompt_price), "output": str(row.completion_price),
            "cache_read": str(row.cached_price), "cache_write": str(row.cache_write_price),
            "request": str(row.request_price),
        }
        return _quote_from_prices(
            model, "global", prices, multiplier, tiers=row.tiers,
            time_windows=row.time_windows, facts=facts)
    raise _not_priced(f"Model {requested} has no selling price; ask the platform administrator to set one")


async def selling_quote(model: str, alias: str = "", channel=None, facts: dict | None = None) -> dict:
    """Customer price for an upstream model reached through a public alias on one channel."""
    names = quote_names(model, alias)
    return pick_quote(model, names, await price_rows(names), channel, facts=facts)


def effective_prices(quote: dict) -> dict[str, float]:
    factor = Decimal(quote.get("multiplier", "1"))
    return {PUBLIC_PRICE_FIELDS[field]: float(Decimal(value) * factor)
            for field, value in quote["prices"].items() if field in PUBLIC_PRICE_FIELDS and value is not None}


async def public_selling_prices(routes: dict[str, list[tuple]]) -> dict[str, dict]:
    """What a customer is billed per model on each channel, USD per 1M tokens or per request.

    routes maps each public model name to (channel, upstream model) pairs. A model with any
    unpriced route is left out because requests for it are refused.
    """
    rows = await price_rows({name for model, pairs in routes.items() for name in (model, *(a for _, a in pairs))})
    result = {}
    for model, pairs in routes.items():
        channels = []
        try:
            for channel, actual in pairs:
                quote = pick_quote(actual, quote_names(actual, model), rows, channel)
                prices = effective_prices(quote)
                channels.append({"channel_id": channel.id, "channel_name": channel.name, **prices})
        except HTTPException:
            continue
        if not channels:
            continue
        fields = PUBLIC_PRICE_FIELDS.values()
        prices = {field: max(entry[field] for entry in channels) for field in fields}
        prices["varies_by_route"] = any(
            any(entry[field] != channels[0][field] for field in fields) for entry in channels
        )
        result[model] = {**prices, "channels": channels}
    return result


async def snapshot_quotes(model: str, candidates: list | None, facts: dict | None = None) -> dict:
    if not candidates:
        return {"default": {"selling": await selling_quote(model, facts=facts)}}
    rows_by_names: dict[tuple[str, ...], dict] = {}
    snapshots = {}
    for channel, _provider_cls in candidates:
        actual = (channel.model_mapping or {}).get(model, model)
        names = tuple(quote_names(actual, model))
        if names not in rows_by_names:
            rows_by_names[names] = await price_rows(names)
        snapshots[f"{channel.id}:{actual}"] = {
            "selling": pick_quote(actual, list(names), rows_by_names[names], channel, facts=facts),
        }
    return snapshots


def estimate_quotes(quotes: dict, input_tokens: int, output_tokens: int, request_units: int) -> Decimal:
    values = [
        price_calc.estimate_cost(snapshot["selling"], input_tokens, output_tokens, request_units)
        for snapshot in quotes.values()
    ]
    return max(values, default=Decimal(0))


def quote_cost(quote: dict, prompt: int, output: int, cache_read: int, cache_write: int,
               request_units: int) -> dict:
    if min(prompt, output, cache_read, cache_write, request_units) < 0:
        raise ValueError("Invalid upstream token usage")
    fresh = max(prompt - cache_read - cache_write, 0)
    usage = {
        "input": fresh, "output": output, "cache_read": cache_read,
        "cache_write": cache_write, "request_units": request_units,
    }
    result = price_calc.compute_lines(quote, usage)
    multiplier = Decimal(quote.get("multiplier", "1"))
    detail = {
        "model": quote["model"], "price_source": quote["source"], "prices": quote["prices"],
        "tokens": {"input": fresh, "output": output, "cache_read": cache_read,
                   "cache_write": cache_write, "request_units": request_units},
        "lines": {key: str(value.quantize(price_calc.USD_STEP)) for key, value in result["lines"].items()},
        "multiplier": str(multiplier),
        "tier": result["tier"],
        "time_multiplier": quote.get("time_multiplier", "1"),
        "unpriced": result["unpriced"],
    }
    return {"cost": result["cost"], "cache_savings": result["cache_savings"], "detail": detail}
