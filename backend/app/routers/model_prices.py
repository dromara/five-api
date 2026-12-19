from decimal import Decimal

from app.services.management_events import audit_mutation
from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.models import User, Channel, ModelPrice
from app.schemas.model_price import ModelPriceCreate, ModelPriceResponse, ModelPriceUpdate
from app.services.auth import require_platform_admin

router = APIRouter(prefix="/api/model-prices", tags=["model-prices"])


def _to_response(mp: ModelPrice) -> ModelPriceResponse:
    return ModelPriceResponse(
        id=mp.id,
        model=mp.model,
        prompt_price=float(mp.prompt_price),
        completion_price=float(mp.completion_price),
        cached_price=float(mp.cached_price),
        cache_write_price=float(mp.cache_write_price),
        request_price=float(mp.request_price),
        tiers=mp.tiers,
        time_windows=mp.time_windows,
        currency=mp.currency,
        is_active=mp.is_active,
        created_at=mp.created_at,
        updated_at=mp.updated_at,
    )


@router.get("")
async def list_model_prices(
    page: int = Query(1, ge=1),
    size: int = Query(50, ge=1, le=200),
    q: str | None = Query(None, max_length=100),
    is_active: bool | None = Query(None),
    _: User = Depends(require_platform_admin),
):
    qs = ModelPrice.all()
    if q and q.strip():
        qs = qs.filter(model__icontains=q.strip())
    if is_active is not None:
        qs = qs.filter(is_active=is_active)
    total = await qs.count()
    items = await qs.order_by("model").offset((page - 1) * size).limit(size)
    return {"total": total, "items": [_to_response(mp) for mp in items]}


@router.get("/unpriced")
async def get_unpriced_models(_: User = Depends(require_platform_admin)):
    """Coverage report: models with an active channel but no selling price set."""
    from datetime import datetime, timedelta, timezone

    from tortoise.functions import Sum

    from app.models import RequestLog, UsageDaily

    since = datetime.now(timezone.utc) - timedelta(days=7)
    channels = await Channel.all().values("id", "name", "models", "model_mapping", "price_overrides")
    rows = {row.model: row for row in await ModelPrice.all()}

    def missing_buckets(names: list[str], fixed: dict | None) -> list[str]:
        """Return ["price"] when no selling price exists for any name in this list."""
        if fixed is not None:
            return []
        row = next((rows[name] for name in names if name in rows), None)
        if row is not None:
            return [] if row.is_active else ["price"]
        return ["price"]

    incomplete: dict[str, dict] = {}
    all_models: set[str] = set()
    model_channels: dict[str, list[str]] = {}
    for ch in channels:
        mapping = ch["model_mapping"] or {}
        fixed_prices = ch["price_overrides"] or {}
        for model in (ch["models"] or []):
            all_models.add(model)
            model_channels.setdefault(model, []).append(ch["name"])
            actual = mapping.get(model, model)
            names = [name for name in dict.fromkeys([model, actual]) if name]
            fixed = next((fixed_prices[name] for name in names if name in fixed_prices), None)
            missing = missing_buckets(names, fixed)
            if not missing:
                continue
            entry = incomplete.setdefault(model, {
                "model": model, "channels": [], "missing": missing,
                "unpriced_requests_7d": 0, "unpriced_cost_7d": 0.0,
            })
            if ch["name"] not in entry["channels"]:
                entry["channels"].append(ch["name"])

    # Requests whose cost breakdown hit an unpriced bucket in the last 7 days.
    unpriced_usage: dict[str, dict] = {}
    last_id = 0
    scanned = 0
    while scanned < 200_000:
        chunk = await RequestLog.filter(created_at__gte=since, id__gt=last_id).order_by("id").limit(2000).values(
            "id", "model_requested", "cost", "cost_detail")
        if not chunk:
            break
        scanned += len(chunk)
        last_id = chunk[-1]["id"]
        for log in chunk:
            detail = log["cost_detail"]
            if isinstance(detail, dict) and detail.get("unpriced"):
                entry = unpriced_usage.setdefault(log["model_requested"],
                                                  {"requests": 0, "cost": 0.0, "buckets": set()})
                entry["requests"] += 1
                entry["cost"] += float(log["cost"] or 0)
                for bucket in detail["unpriced"]:
                    entry["buckets"].add(bucket)

    for model, usage in unpriced_usage.items():
        buckets = sorted(usage["buckets"])
        if model not in incomplete:
            incomplete[model] = {
                "model": model, "channels": list(model_channels.get(model, [])),
                "missing": buckets, "unpriced_requests_7d": 0, "unpriced_cost_7d": 0.0,
            }
        elif not incomplete[model]["missing"]:
            incomplete[model]["missing"] = buckets
        incomplete[model]["unpriced_requests_7d"] = usage["requests"]
        incomplete[model]["unpriced_cost_7d"] = round(usage["cost"], 6)

    spend_rows = await UsageDaily.filter(day__gte=since.date()).group_by("model").annotate(
        spend=Sum("cost")).values("model", "spend")
    total_spend = sum((float(row["spend"] or 0) for row in spend_rows), 0.0)
    unpriced_models = set(incomplete) | set(unpriced_usage)
    complete_spend = sum((float(row["spend"] or 0) for row in spend_rows if row["model"] not in unpriced_models), 0.0)
    complete_models = len(all_models - unpriced_models)
    return {
        "items": sorted(incomplete.values(), key=lambda item: item["model"]),
        "totals": {
            "models_total": len(all_models),
            "models_complete": complete_models,
            "complete_ratio": round(complete_models / len(all_models), 4) if all_models else 1.0,
            "spend_total_7d": round(total_spend, 6),
            "spend_complete_ratio": round(complete_spend / total_spend, 4) if total_spend else 1.0,
        },
    }


@router.post("", response_model=ModelPriceResponse, status_code=status.HTTP_201_CREATED)
@audit_mutation("price.create")
async def create_model_price(body: ModelPriceCreate, _: User = Depends(require_platform_admin)):
    existing = await ModelPrice.get_or_none(model=body.model)
    if existing:
        raise HTTPException(status_code=409, detail=f"Price for model '{body.model}' already exists")
    data = body.model_dump()
    if data["cache_write_price"] is None:
        data["cache_write_price"] = data["prompt_price"]
    mp = await ModelPrice.create(**data)
    return _to_response(mp)


@router.get("/{price_id}", response_model=ModelPriceResponse)
async def get_model_price(price_id: int, _: User = Depends(require_platform_admin)):
    mp = await ModelPrice.get_or_none(id=price_id)
    if mp is None:
        raise HTTPException(status_code=404, detail="Model price not found")
    return _to_response(mp)


@router.put("/{price_id}", response_model=ModelPriceResponse)
@audit_mutation("price.update")
async def update_model_price(price_id: int, body: ModelPriceUpdate, _: User = Depends(require_platform_admin)):
    mp = await ModelPrice.get_or_none(id=price_id)
    if mp is None:
        raise HTTPException(status_code=404, detail="Model price not found")
    update_data = body.model_dump(exclude_unset=True)
    nullable = {"tiers", "time_windows"}
    update_data = {key: value for key, value in update_data.items() if value is not None or key in nullable}
    if update_data:
        await ModelPrice.filter(id=price_id).update(**update_data)
        mp = await ModelPrice.get(id=price_id)
    return _to_response(mp)


@router.delete("/{price_id}")
@audit_mutation("price.delete")
async def delete_model_price(price_id: int, _: User = Depends(require_platform_admin)):
    deleted = await ModelPrice.filter(id=price_id).delete()
    if not deleted:
        raise HTTPException(status_code=404, detail="Model price not found")
    return {"message": "Deleted"}
