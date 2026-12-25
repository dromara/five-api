from fastapi import APIRouter, Depends, HTTPException
from tortoise.functions import Max

from app.models import User, Channel, ModelProbe
from app.providers.registry import channel_protocols
from app.services.auth import require_platform_admin
from app.services.billing_quotes import quote_names, pick_quote, price_rows, effective_prices
from app.services.model_checks import SUITE_VERSIONS, supports_capability, supports_svg
from app.services.model_monitor import latest_probes, next_check, supports_health
from app.services.settings_service import gateway_config

router = APIRouter(prefix="/api/models", tags=["models"])


def brief_probe(record):
    if not record:
        return None
    brief = {key: getattr(record, key) for key in ("id", "status", "latency_ms", "score", "created_at", "run_source", "suite_version")}
    # What the run spent (an estimate at selling prices), and whether its score is on an older, different scale
    # than the suite that runs today, so the console does not set the two next to each other.
    brief["cost"] = float(record.cost) if record.cost is not None else None
    brief["stale"] = record.suite_version != SUITE_VERSIONS.get(record.kind, record.suite_version)
    # Shown beside an inconclusive result so the reason is visible without opening the history.
    brief["error"] = record.error or ""
    return brief


@router.get("")
async def list_models(_: User = Depends(require_platform_admin)):
    channels = await Channel.filter(is_enabled=True)
    probes = await latest_probes()
    schedule = (await gateway_config())["model_checks"]
    rows = await price_rows({
        name for channel in channels for model in channel.models or []
        for name in (model, (channel.model_mapping or {}).get(model, model))
    })
    result = {}
    for channel in channels:
        mapping = channel.model_mapping or {}
        for model in channel.models or []:
            actual = mapping.get(model, model)
            try:
                quote = pick_quote(actual, quote_names(actual, model), rows, channel)
            except HTTPException:
                quote = None
            pricing = effective_prices(quote) if quote else None
            health_record = probes.get((channel.id, model, actual, "health"))
            capability_record = probes.get((channel.id, model, actual, "capability"))
            svg_record = probes.get((channel.id, model, actual, "svg"))
            health = brief_probe(health_record)
            capability = brief_probe(capability_record)
            entry = result.setdefault(model, {"model": model, "channels": [], "providers": set()})
            entry["providers"].update(channel_protocols(channel))
            entry["channels"].append({
                "id": channel.id, "name": channel.name, "provider": channel.provider, "protocols": channel_protocols(channel),
                "actual_model": actual,
                "pricing": pricing, "pricing_source": quote["source"] if quote else "unpriced",
                "price_multiplier": float(channel.price_multiplier),
                "health": health, "capability": capability, "capability_supported": supports_health(actual) and supports_capability(actual),
                "health_supported": supports_health(actual),
                "svg": brief_probe(svg_record), "svg_supported": supports_health(actual) and supports_svg(actual),
                "next_svg_at": next_check(svg_record, schedule["svg_interval_seconds"]) if schedule["svg_enabled"] and supports_health(actual) else None,
                "next_health_at": next_check(health_record, schedule["health_interval_seconds"]) if schedule["health_enabled"] else None,
                "next_capability_at": next_check(capability_record, schedule["capability_interval_seconds"]) if schedule["capability_enabled"] and supports_health(actual) and supports_capability(actual) else None,
            })
    items = []
    for model in sorted(result):
        entry = result[model]
        variants = {tuple(sorted(channel["pricing"].items())) if channel["pricing"] else None for channel in entry["channels"]}
        pricing = dict(next(iter(variants))) if len(variants) == 1 and None not in variants else None
        states = [channel["health"]["status"] for channel in entry["channels"] if channel["health"]]
        health = "healthy" if "healthy" in states else "unavailable" if len(states) == len(entry["channels"]) else "unknown"
        items.append({
            **entry, "providers": sorted(entry["providers"]), "channel_count": len(entry["channels"]),
            "pricing": pricing, "pricing_varies": len(variants) > 1,
            "has_pricing": all(channel["pricing"] is not None for channel in entry["channels"]),
            "health": health,
        })
    return {"total": len(items), "items": items}
