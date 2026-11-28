import anyio
from datetime import datetime, timedelta, timezone
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import Field
from tortoise.functions import Count, Sum

from app import dependencies
from app.models import Channel, ModelProbe, User
from app.schemas.user import StrictModel
from app.services.auth import require_platform_admin
from app.services.concurrency import ConcurrencyExceeded
from app.services.management_events import record_event
from app.services.model_checks import PROBE_FIELDS, run_probe, probe_response, supports_capability
from app.services.rate_limit import RPM_CHECK_SCRIPT
from app.services.model_monitor import probe_slot, scheduler_status, supports_health
from app.services.settings_service import gateway_config, patch_gateway_config

router = APIRouter(prefix="/api/models", tags=["model checks"])


class ProbeRequest(StrictModel):
    channel_id: int = Field(gt=0)
    model: str = Field(min_length=1, max_length=64)
    kind: Literal["health", "capability", "svg"] = "health"


@router.post("/probe")
async def check_model(body: ProbeRequest, actor: User = Depends(require_platform_admin)):
    channel = await Channel.get_or_none(id=body.channel_id)
    if channel is None or body.model not in (channel.models or []):
        raise HTTPException(404, "Channel model not found")
    actual = (channel.model_mapping or {}).get(body.model, body.model)
    if body.kind == "capability" and not supports_capability(actual):
        raise HTTPException(422, "Capability checks currently support GPT and Claude text models")
    if not supports_health(actual):
        raise HTTPException(422, "Synthetic probes currently support text generation models")
    redis = await dependencies.get_redis()
    if not await redis.eval(RPM_CHECK_SCRIPT, 1, f"five:model_probe:actor:{actor.id}", 6, 60):
        raise HTTPException(429, "Probe rate limit reached", headers={"Retry-After": "60"})
    try:
        async with probe_slot(channel.id, body.model, body.kind) as acquired:
            if not acquired:
                raise HTTPException(409, "This model check is already running")
            record = await run_probe(channel, body.model, body.kind, actor)
            await record_event(actor, "model.probe", record.id, 0,
                               {"channel_id": channel.id, "model": body.model, "kind": body.kind, "status": record.status})
            return probe_response(record)
    except ConcurrencyExceeded:
        raise HTTPException(429, "Two model checks are already running", headers={"Retry-After": "10"})


@router.get("/probes")
async def history(channel_id: int = Query(gt=0), model: str = Query(min_length=1, max_length=64),
                  kind: Literal["health", "capability", "svg"] | None = None,
                  group: Literal["health", "degradation"] | None = None,
                  page: int = Query(1, ge=1, le=1000), size: int = Query(10, ge=1, le=50),
                  _: User = Depends(require_platform_admin)):
    query = ModelProbe.filter(channel_id=channel_id, model=model)
    if kind:
        query = query.filter(kind=kind)
    elif group:
        # The console keeps availability and degradation history apart.
        query = query.filter(kind__in=("health",) if group == "health" else ("capability", "svg"))
    records = await query.order_by("-created_at", "-id").offset((page - 1) * size).limit(size).only(*PROBE_FIELDS)
    with_art = set(await ModelProbe.filter(id__in=[record.id for record in records], artifact__not_isnull=True)
                   .values_list("id", flat=True))
    return {"total": await query.count(), "items": [probe_response(record, record.id in with_art) for record in records]}


@router.get("/probes/{probe_id}/artifact")
async def probe_artifact(probe_id: int, _: User = Depends(require_platform_admin)):
    """The SVG of one pelican run, as JSON text. It is drawn through <img>, never served as an image
    from this origin, so a hostile drawing cannot run script here."""
    record = await ModelProbe.get_or_none(id=probe_id)
    if record is None or not record.artifact:
        raise HTTPException(404, "No drawing was kept for this check")
    return {"id": record.id, "svg": record.artifact}


class CheckSettings(StrictModel):
    health_enabled: bool = True
    health_interval_seconds: int = Field(900, ge=60, le=86400)
    capability_enabled: bool = False
    capability_interval_seconds: int = Field(86400, ge=1800, le=604800)
    svg_enabled: bool = False
    svg_interval_seconds: int = Field(3600, ge=1800, le=604800)


async def recent_cost(hours: int = 24) -> dict:
    """What the probes of the last `hours` used, by kind, at selling prices (an estimate, see ModelProbe.cost)."""
    since = datetime.now(timezone.utc) - timedelta(hours=hours)
    rows = await ModelProbe.filter(created_at__gte=since).annotate(runs=Count("id"), spent=Sum("cost")).group_by("kind").values("kind", "runs", "spent")
    by_kind = {row["kind"]: {"runs": row["runs"], "cost": float(row["spent"] or 0)} for row in rows}
    return {"hours": hours, "by_kind": by_kind, "runs": sum(v["runs"] for v in by_kind.values()),
            "cost": round(sum(v["cost"] for v in by_kind.values()), 6)}


def public_checks(config: dict) -> dict:
    # `degradation_v2` is bookkeeping for upgrades, not a setting; the console must not send it back.
    return {key: value for key, value in config["model_checks"].items() if key != "degradation_v2"}


@router.get("/check-settings")
async def check_settings(_: User = Depends(require_platform_admin)):
    return {"config": public_checks(await gateway_config()), "scheduler": await scheduler_status(),
            "cost_24h": await recent_cost()}


@router.put("/check-settings")
async def save_check_settings(body: CheckSettings, actor: User = Depends(require_platform_admin)):
    from tortoise.transactions import in_transaction
    async with in_transaction():
        config = await patch_gateway_config({"model_checks": {**body.model_dump(), "degradation_v2": True}})
        await record_event(actor, "model.check_settings", 0, 0, body.model_dump())
    return {"config": public_checks(config), "scheduler": await scheduler_status()}
