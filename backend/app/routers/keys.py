from datetime import date, datetime, timezone
from decimal import Decimal
from json import JSONDecodeError
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from pydantic import ValidationError
from tortoise.transactions import in_transaction

from app.providers.registry import channel_protocols
from app.models import APIKey, Channel, ModelGroup, RequestLog, Settlement, Tenant, User
from app import dependencies
from app.schemas.api_key import (
    APIKeyCreateResponse, APIKeyResponse, APIKeyUpdate, KeyReset, TenantKeyCreate, TenantKeyUpdate,
)
from app.services.auth import PLATFORM_ADMIN, hash_api_key, require_account, set_key_grace
from app.services.billing_quotes import channel_override, public_selling_prices
from app.services.budget_usage import used_up
from app.services.model_budgets import month_spend
from app.services.channel_health import get_health_status
from app.services.management_events import record_event
from app.services.pre_checks import get_effective_allowed_models
from app.services.quota import occupied_quota
from app.services.rate_limit import allow_request
from app.services import log_export, tenant_bill
from app.services.spend_windows import normalize_limits, window_spend
from app.utils.key_generator import generate_api_key

router = APIRouter(prefix="/api", tags=["keys"])


def scoped_keys(actor: User):
    query = APIKey.all()
    return query if actor.role == PLATFORM_ADMIN else query.filter(tenant_id=actor.tenant_id)


async def find_key(key_id: int, actor: User) -> APIKey:
    key = await scoped_keys(actor).filter(id=key_id).first()
    if key is None:
        raise HTTPException(404, "Key not found")
    return key


async def _to_response(key: APIKey, actor: User) -> APIKeyResponse:
    occupied = await occupied_quota("key", key.id)
    remaining = -1 if key.quota_total == -1 else max(Decimal("0"), key.quota_total - key.quota_used - occupied)
    limits = normalize_limits(key.window_limits)
    spend = await window_spend("key", key.id) if limits else {}
    tenant = await Tenant.get_or_none(id=key.tenant_id)
    data = dict(
        id=key.id, name=key.name, key_prefix=key.key_prefix,
        quota_total=key.quota_total, quota_used=key.quota_used, quota_occupied=occupied,
        quota_remaining=remaining, concurrent_limit=key.concurrent_limit, rpm_limit=key.rpm_limit,
        tpm_limit=key.tpm_limit, allowed_models=key.allowed_models, allowed_ips=key.allowed_ips,
        channel_ids=key.channel_ids or [],
        tenant_id=key.tenant_id, tenant_name=tenant.name if tenant else None,
        tenant_is_system=tenant.is_system if tenant else False,
        is_enabled=key.is_enabled, is_revoked=key.is_revoked, expires_at=key.expires_at,
        created_at=key.created_at, updated_at=key.updated_at,
        exhausted=used_up(key.quota_total, key.quota_used, occupied, limits, spend),
        model_budgets=key.model_budgets or {},
        model_spend=await month_spend("key", key.id, key.tenant_id, list(key.model_budgets or {})),
    )
    if actor.role == PLATFORM_ADMIN:
        group = await ModelGroup.get_or_none(id=key.model_group_id) if key.model_group_id else None
        data.update(model_group_id=key.model_group_id, model_group_name=group.name if group else None,
                    audit_policy=key.audit_policy, quota_reset_day=key.quota_reset_day,
                    quota_last_reset_at=key.quota_last_reset_at,
                    window_limits=limits, window_spend=spend or await window_spend("key", key.id))
    return APIKeyResponse(**data)


async def validate_models(tenant: Tenant, data: dict):
    if data.get("model_group_id") is not None:
        group = await ModelGroup.get_or_none(id=data["model_group_id"])
        if group is None:
            raise HTTPException(404, "Model group not found")
    models = data.get("allowed_models", [])
    if tenant.allowed_models and not set(models).issubset(set(tenant.allowed_models)):
        raise HTTPException(403, "Models exceed tenant allowance")


async def selectable_channels(tenant: Tenant) -> list[tuple[Channel, list[str]]]:
    """Enabled channels serving at least one model the tenant may use, with those models."""
    allowed = set(tenant.allowed_models or [])
    allowed_channels = set(tenant.allowed_channel_ids or [])
    result = []
    for channel in await Channel.filter(is_enabled=True).order_by("id"):
        if allowed_channels and channel.id not in allowed_channels:
            continue
        models = [m for m in channel.models or [] if not allowed or m in allowed]
        if models:
            result.append((channel, models))
    return result


async def validate_channels(tenant: Tenant, data: dict):
    if not data.get("channel_ids"):
        return
    data["channel_ids"] = list(dict.fromkeys(data["channel_ids"]))
    allowed_channels = set(tenant.allowed_channel_ids or [])
    if allowed_channels:
        beyond = [cid for cid in data["channel_ids"] if cid not in allowed_channels]
        if beyond:
            raise HTTPException(403, f"Channels exceed the tenant allowance: {beyond}")
    visible = {channel.id for channel, _ in await selectable_channels(tenant)}
    unavailable = [cid for cid in data["channel_ids"] if cid not in visible]
    if unavailable:
        raise HTTPException(422, f"Channels unavailable for this tenant: {unavailable}")


async def _create(tenant_id: int, body: TenantKeyCreate, actor: User, response: Response):
    data = body.model_dump()
    redis = await dependencies.get_redis()
    if not await allow_request(redis, f"five:management:key_create:{tenant_id}", 20):
        raise HTTPException(429, "Key creation rate limit exceeded", headers={"Retry-After": "60"})
    async with in_transaction():
        tenant = await Tenant.filter(id=tenant_id).select_for_update().first()
        if tenant is None:
            raise HTTPException(404, "Tenant not found")
        if not tenant.is_enabled:
            raise HTTPException(403, "Tenant disabled")
        if await APIKey.filter(tenant_id=tenant_id, is_revoked=False).count() >= tenant.max_keys:
            raise HTTPException(409, "Tenant key limit reached; revoke unused keys first")
        await validate_models(tenant, data)
        await validate_channels(tenant, data)
        if data.get("quota_reset_day") is not None:
            data["quota_last_reset_at"] = datetime.now(timezone.utc)
        raw = generate_api_key()
        key = await APIKey.create(**data, tenant_id=tenant_id, key_hash=hash_api_key(raw), key_prefix=raw[:8])
        await record_event(actor, "key.create", key.id, tenant_id)
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return APIKeyCreateResponse(**(await _to_response(key, actor)).model_dump(), key=raw)


@router.get("/keys")
async def list_keys(page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=100),
                    tenant_id: int | None = None, actor: User = Depends(require_account)):
    if actor.role != PLATFORM_ADMIN and tenant_id is not None:
        raise HTTPException(403, "Tenant selection requires platform administrator")
    query = scoped_keys(actor)
    if tenant_id is not None:
        query = query.filter(tenant_id=tenant_id)
    keys = await query.order_by("-id").offset((page - 1) * size).limit(size)
    return {"total": await query.count(), "items": [await _to_response(k, actor) for k in keys]}


@router.get("/keys/summary")
async def tenant_summary(actor: User = Depends(require_account)):
    if actor.role == PLATFORM_ADMIN:
        raise HTTPException(400, "Use /api/tenants/{tenant_id}")
    from app.routers.tenants import tenant_response
    tenant = await Tenant.get(id=actor.tenant_id)
    data = (await tenant_response(tenant)).model_dump()
    # Platform-only configuration: a tenant never sees its channel allowlist.
    data.pop("allowed_channel_ids", None)
    return data


async def _price_tenant(actor: User, tenant_id: int | None) -> Tenant:
    if actor.role == PLATFORM_ADMIN:
        tenant = await Tenant.get_or_none(id=tenant_id) if tenant_id else Tenant(allowed_models=[])
    else:
        if tenant_id is not None and tenant_id != actor.tenant_id:
            raise HTTPException(403, "Tenant selection requires platform administrator")
        tenant = await Tenant.get_or_none(id=actor.tenant_id)
    if tenant is None:
        raise HTTPException(404, "Tenant not found")
    return tenant


def _routes(channels: list[tuple[Channel, list[str]]]) -> dict[str, list[tuple]]:
    routes: dict[str, list[tuple]] = {}
    for channel, models in channels:
        for model in models:
            routes.setdefault(model, []).append((channel, (channel.model_mapping or {}).get(model, model)))
    return routes


@router.get("/keys/models")
async def key_models(key_id: int | None = None, tenant_id: int | None = None,
                     actor: User = Depends(require_account)):
    """Models callable now, at the customer price of the channels that would serve them.

    Scoped by the tenant model range and, with key_id, by that key's model whitelist and channels.
    Prices are USD per 1M tokens, and per request for `request`; with several channels the
    highest is shown and each call is billed at the channel that served it.
    """
    tenant = await _price_tenant(actor, tenant_id)
    channels = await selectable_channels(tenant)
    allowed = None
    if key_id is not None:
        key = await scoped_keys(actor).filter(id=key_id, is_revoked=False).first()
        if key is None or (tenant.id is not None and key.tenant_id != tenant.id):
            raise HTTPException(404, "Key not found")
        allowed = await get_effective_allowed_models(key)
        if key.channel_ids:
            channels = [(channel, models) for channel, models in channels if channel.id in key.channel_ids]
    routes = _routes(channels)
    if allowed is not None:
        routes = {model: pairs for model, pairs in routes.items() if model in allowed}
    prices = await public_selling_prices(routes)
    return [
        {"model": model, **{field: value for field, value in entry.items() if field != "channels"}}
        for model, entry in sorted(prices.items())
    ]


@router.get("/keys/channels")
async def key_channels(tenant_id: int | None = None, actor: User = Depends(require_account)):
    """Channels a key may be bound to, with customer prices. Upstream URLs and secrets stay hidden."""
    tenant = await _price_tenant(actor, tenant_id)
    channels = await selectable_channels(tenant)
    prices = await public_selling_prices(_routes(channels))
    health = await get_health_status([channel.id for channel, _ in channels])

    def model_entry(channel: Channel, model: str) -> dict:
        actual = (channel.model_mapping or {}).get(model, model)
        channel_price = next((entry for entry in prices.get(model, {}).get("channels", [])
                              if entry["channel_id"] == channel.id), None)
        return {
            "model": model,
            "fixed_price": channel_override(channel, [model, actual]) is not None,
            "prices": {k: v for k, v in channel_price.items() if k not in ("channel_id", "channel_name")}
            if channel_price else None,
        }

    return [
        {
            "id": channel.id, "name": channel.name, "provider": channel.provider, "protocols": channel_protocols(channel),
            "price_multiplier": float(channel.price_multiplier),
            "healthy": health[channel.id]["healthy"],
            "models": [model_entry(channel, model) for model in models],
        }
        for channel, models in channels
    ]


async def _bill(actor: User, tenant_id: int | None, start: date | None, end: date | None) -> dict:
    if actor.role == PLATFORM_ADMIN:
        if tenant_id is None:
            raise HTTPException(400, "tenant_id is required")
        tenant = await Tenant.get_or_none(id=tenant_id)
    else:
        tenant = await Tenant.get_or_none(id=actor.tenant_id) if tenant_id in (None, actor.tenant_id) else None
    if tenant is None:
        raise HTTPException(404, "Tenant not found")
    today = datetime.now(timezone.utc).date()
    end = end or today
    start = start or end.replace(day=1)
    if start > end or (end - start).days >= tenant_bill.MAX_DAYS:
        raise HTTPException(422, f"Choose a range of at most {tenant_bill.MAX_DAYS} days")
    return await tenant_bill.build(tenant, start, end)


@router.get("/keys/bill")
async def key_bill(tenant_id: int | None = None, start: date | None = None, end: date | None = None,
                   actor: User = Depends(require_account)):
    """Requests and spend per key for a UTC date range, plus spend still queued in Redis now."""
    return await _bill(actor, tenant_id, start, end)


@router.get("/keys/bill.csv")
async def key_bill_csv(tenant_id: int | None = None, start: date | None = None, end: date | None = None,
                       lang: Literal["zh", "en"] = "zh", actor: User = Depends(require_account)):
    bill = await _bill(actor, tenant_id, start, end)
    return Response(tenant_bill.to_csv(bill, lang), media_type="text/csv; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="five-api-bill-{bill["start"]}-{bill["end"]}.csv"',
        "Cache-Control": "no-store",
    })


class TenantLogItem(BaseModel):
    request_id: str
    client_request_id: str
    created_at: datetime
    api_key_id: int
    api_key_name: str
    model_requested: str
    endpoint: str
    is_stream: bool
    status_code: int
    latency_ms: int
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    cached_tokens: int
    cost: float
    usage_source: str
    error_origin: str


class TenantLogList(BaseModel):
    total: int
    items: list[TenantLogItem]


async def _log_owner(actor: User, tenant_id: int | None) -> Tenant:
    """The tenant whose requests are read: a tenant's own, or the one an administrator names."""
    if actor.role == PLATFORM_ADMIN:
        if tenant_id is None:
            raise HTTPException(400, "tenant_id is required")
        tenant = await Tenant.get_or_none(id=tenant_id)
    else:
        tenant = await Tenant.get_or_none(id=actor.tenant_id) if tenant_id in (None, actor.tenant_id) else None
    if tenant is None:
        raise HTTPException(404, "Tenant not found")
    return tenant


@router.get("/keys/logs", response_model=TenantLogList)
async def key_logs(
    tenant_id: int | None = None, key_id: int | None = None, model: str | None = Query(None, max_length=64),
    result: Literal["success", "error"] | None = None, start: datetime | None = None, end: datetime | None = None,
    request_id: str | None = Query(None, max_length=36), client_request_id: str | None = Query(None, max_length=128),
    before_id: int | None = Query(None, ge=1), page: int = Query(1, ge=1), size: int = Query(20, ge=1, le=100),
    actor: User = Depends(require_account),
):
    """A tenant's request metadata across keys. Never bodies, channels or upstream error text."""
    tenant = await _log_owner(actor, tenant_id)
    qs = log_export.filtered(
        RequestLog.filter(tenant_id=tenant.id), key_id=key_id, model=model, result=result, start=start,
        end=end, request_id=request_id, client_request_id=client_request_id,
    )
    page_qs = qs.filter(id__lt=before_id) if before_id else qs
    rows = await page_qs.order_by("-id").offset(0 if before_id else (page - 1) * size).limit(size).values(
        *log_export.TENANT_FIELDS)
    return {"total": await qs.count(), "items": [log_export.tenant_item(row) for row in rows]}


@router.get("/keys/logs.csv")
async def key_logs_csv(
    tenant_id: int | None = None, key_id: int | None = None, model: str | None = Query(None, max_length=64),
    result: Literal["success", "error"] | None = None, start: datetime | None = None, end: datetime | None = None,
    request_id: str | None = Query(None, max_length=36), client_request_id: str | None = Query(None, max_length=128),
    lang: Literal["zh", "en"] = "zh", actor: User = Depends(require_account),
):
    tenant = await _log_owner(actor, tenant_id)
    start, end = log_export.export_range(start, end)
    qs = log_export.filtered(
        RequestLog.filter(tenant_id=tenant.id), key_id=key_id, model=model, result=result, start=start,
        end=end, request_id=request_id, client_request_id=client_request_id,
    )
    rows = await log_export.check_row_limit(qs)
    prefixes = {key.id: key.key_prefix for key in await APIKey.filter(tenant_id=tenant.id)}
    await record_event(actor, "logs.export", key_id or 0, tenant.id, {
        "from": start.isoformat(), "to": end.isoformat(), "rows": rows, "key_id": key_id,
        "model": model or "", "result": result or "",
    })
    stream = log_export.stream_csv(
        qs, log_export.TENANT_FIELDS, log_export.TENANT_FIELDS,
        log_export.header_lines(f"Five API {tenant.name}", start, end, lang), extra=prefixes)
    name = f"five-api-logs-{log_export.day(start)}-{log_export.day(end)}.csv"
    return StreamingResponse(stream, media_type="text/csv; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})


@router.post("/keys", response_model=APIKeyCreateResponse, status_code=201)
async def create_key(body: TenantKeyCreate, response: Response, actor: User = Depends(require_account)):
    if actor.role == PLATFORM_ADMIN:
        tenant, _ = await Tenant.get_or_create(name="__platform_internal__", defaults={
            "is_system": True, "quota_total": -1, "max_keys": 1000,
            "rpm_limit": -1, "tpm_limit": -1, "concurrent_limit": -1,
        })
        if not tenant.is_system:
            raise HTTPException(409, "Platform key namespace is unavailable")
        return await _create(tenant.id, body, actor, response)
    return await _create(actor.tenant_id, body, actor, response)


@router.get("/keys/{key_id}", response_model=APIKeyResponse)
async def get_key(key_id: int, actor: User = Depends(require_account)):
    return await _to_response(await find_key(key_id, actor), actor)


@router.put("/keys/{key_id}", response_model=APIKeyResponse, openapi_extra={
    "requestBody": {"required": True, "content": {"application/json": {
        "schema": {"anyOf": [TenantKeyUpdate.model_json_schema(), APIKeyUpdate.model_json_schema()]},
    }}},
})
async def update_key(key_id: int, request: Request, actor: User = Depends(require_account)):
    # Different allowlists avoid parsing tenant writes through the platform's schema.
    try:
        payload = await request.json()
    except JSONDecodeError:
        raise HTTPException(400, "Invalid JSON body")
    schema = APIKeyUpdate if actor.role == PLATFORM_ADMIN else TenantKeyUpdate
    try:
        body = schema.model_validate(payload)
    except ValidationError as exc:
        raise HTTPException(422, exc.errors(include_input=False, include_context=False))
    data = body.model_dump(exclude_unset=True)
    existing = await find_key(key_id, actor)
    async with in_transaction():
        # Same lock order as creation and quota adjustments: tenant, then key.
        tenant = await Tenant.filter(id=existing.tenant_id).select_for_update().first()
        key = await scoped_keys(actor).filter(id=key_id).select_for_update().first()
        if key is None or tenant is None:
            raise HTTPException(404, "Key not found")
        if key.is_revoked:
            raise HTTPException(409, "Revoked key cannot be modified")
        await validate_models(tenant, data)
        await validate_channels(tenant, data)
        if data.get("quota_total", -1) != -1:
            occupied = await occupied_quota("key", key_id)
            if data["quota_total"] < key.quota_used + occupied:
                raise HTTPException(409, "Quota cannot be below used plus occupied")
        if "quota_reset_day" in data:
            data["quota_last_reset_at"] = datetime.now(timezone.utc) if data["quota_reset_day"] else None
        if data:
            await APIKey.filter(id=key_id).update(**data)
            await record_event(actor, "key.update", key_id, key.tenant_id,
                               {"fields": sorted(data)})
        await key.refresh_from_db()
    return await _to_response(key, actor)


@router.delete("/keys/{key_id}")
async def revoke_key(key_id: int, permanent: bool = False, actor: User = Depends(require_account)):
    """Revoke a key (kept in the list, spend history stays), or with permanent=true remove it.

    Removing a key never gives its spend back to the tenant: quota_used lives on the tenant, and
    request logs and daily usage keep the key's id and name.
    """
    async with in_transaction():
        existing = await find_key(key_id, actor)
        # Same lock order as everywhere else: tenant, then key.
        await Tenant.filter(id=existing.tenant_id).select_for_update().first()
        key = await scoped_keys(actor).filter(id=key_id).select_for_update().first()
        if key is None:
            raise HTTPException(404, "Key not found")
        if not permanent:
            await APIKey.filter(id=key.id).update(is_enabled=False, is_revoked=True)
            await record_event(actor, "key.revoke", key.id, key.tenant_id)
            return {"message": "Key revoked"}
        if await Settlement.filter(api_key_id=key.id, state__in=("reserved", "uncertain", "pending", "failed")).exists():
            raise HTTPException(409, "Key has unfinished settlements; resolve them before deleting")
        await APIKey.filter(id=key.id).delete()
        await record_event(actor, "key.delete", key.id, key.tenant_id,
                           {"name": key.name, "prefix": key.key_prefix, "was_revoked": key.is_revoked})
    return {"message": "Key deleted"}


@router.post("/keys/{key_id}/reset", response_model=APIKeyCreateResponse)
async def reset_key(key_id: int, response: Response, body: KeyReset | None = None,
                    actor: User = Depends(require_account)):
    """Replace the secret. Quota, spend, limits and history stay with the key."""
    grace = body.grace_seconds if body else 0
    async with in_transaction():
        existing = await find_key(key_id, actor)
        # Same lock order as everywhere else: tenant, then key.
        await Tenant.filter(id=existing.tenant_id).select_for_update().first()
        key = await scoped_keys(actor).filter(id=key_id).select_for_update().first()
        if key is None:
            raise HTTPException(404, "Key not found")
        if key.is_revoked:
            raise HTTPException(409, "Revoked key cannot be reset")
        raw = generate_api_key()
        old_hash, old_prefix = key.key_hash, key.key_prefix
        await APIKey.filter(id=key.id).update(key_hash=hash_api_key(raw), key_prefix=raw[:8])
        await record_event(actor, "key.reset", key.id, key.tenant_id,
                           {"old_prefix": old_prefix, "new_prefix": raw[:8], "grace_seconds": grace})
        # Inside the transaction: if the old secret cannot be ended, the key is not reset.
        await set_key_grace(key.id, old_hash, grace)
        await key.refresh_from_db()
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return APIKeyCreateResponse(**(await _to_response(key, actor)).model_dump(), key=raw)


@router.get("/keys/{key_id}/usage")
async def key_usage(key_id: int, actor: User = Depends(require_account)):
    key = await find_key(key_id, actor)
    query = RequestLog.filter(api_key_id=key.id, tenant_id=key.tenant_id)
    rows = await query.order_by("-id").limit(50).values(
        "request_id", "created_at", "model_requested", "endpoint", "status_code",
        "total_tokens", "cost", "latency_ms",
    )
    return {"items": rows}
