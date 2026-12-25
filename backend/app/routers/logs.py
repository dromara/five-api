from datetime import datetime
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from app.models import RequestLog, RequestLogAudit, Tenant, User
from app.services import log_export
from app.services.auth import require_audit_reader, require_session
from app.services.management_events import record_event
from app.services.management_events import record_view
from app.services.redaction import secret_findings
from app.utils.secrets import read_audit_body
from app.services.content_filter import keyword_was_hit

router = APIRouter(prefix="/api/logs", tags=["logs"])


class LogResponse(BaseModel):
    id: int
    request_id: str
    client_request_id: str = ""
    tenant_id: int = 0
    tenant_name: str = ""
    tenant_is_system: bool = False
    api_key_id: int
    api_key_name: str
    channel_id: int | None
    channel_name: str
    model_requested: str
    model_actual: str
    provider: str
    endpoint: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    cached_tokens: int
    cache_write_tokens: int
    cost: float
    usage_source: str = "legacy"
    is_stream: bool
    status_code: int
    latency_ms: int
    error_message: str
    error_origin: str
    upstream_status_code: int
    upstream_error: str
    ip_address: str
    failed_over: bool
    has_audit: bool
    ai_review: str
    keyword_hit: bool
    session_id: str = ""
    upstream_request_id: str = ""
    first_token_ms: int = 0
    cache_savings: float = 0
    cost_detail: dict | None = None
    created_at: datetime


class LogAuditResponse(BaseModel):
    request_id: str
    audit_request: str
    findings: list[dict] = []


class LogListResponse(BaseModel):
    total: int
    items: list[LogResponse]


def _to_log(r: RequestLog, tenant: Tenant | None = None) -> LogResponse:
    return LogResponse(
        id=r.id,
        tenant_id=r.tenant_id,
        tenant_name=tenant.name if tenant else "",
        tenant_is_system=bool(tenant and tenant.is_system),
        request_id=r.request_id,
        client_request_id=r.client_request_id,
        api_key_id=r.api_key_id,
        api_key_name=r.api_key_name,
        channel_id=r.channel_id,
        channel_name=r.channel_name,
        model_requested=r.model_requested,
        model_actual=r.model_actual,
        provider=r.provider,
        endpoint=r.endpoint,
        prompt_tokens=r.prompt_tokens,
        completion_tokens=r.completion_tokens,
        total_tokens=r.total_tokens,
        cached_tokens=r.cached_tokens,
        cache_write_tokens=r.cache_write_tokens,
        cost=float(r.cost),
        usage_source=r.usage_source,
        is_stream=r.is_stream,
        status_code=r.status_code,
        latency_ms=r.latency_ms,
        error_message=r.error_message,
        error_origin=r.error_origin,
        upstream_status_code=r.upstream_status_code,
        upstream_error=r.upstream_error,
        ip_address=r.ip_address,
        failed_over=r.failed_over,
        has_audit=r.has_audit,
        ai_review=r.ai_review,
        keyword_hit=keyword_was_hit(r.security_hit),
        session_id=r.session_id,
        upstream_request_id=r.upstream_request_id,
        first_token_ms=r.first_token_ms,
        cache_savings=float(r.cache_savings),
        created_at=r.created_at,
    )


@router.get("", response_model=LogListResponse)
async def list_logs(
    page: int = Query(1, ge=1),
    size: int = Query(20, ge=1, le=100),
    api_key_id: int | None = None,
    client_request_id: str | None = Query(None, max_length=128),
    api_key_name: str | None = Query(None, max_length=100),
    tenant_id: int | None = None,
    tenant_name: str | None = Query(None, max_length=100),
    model: str | None = None,
    result: Literal["success", "error"] | None = None,
    error_origin: str | None = None,
    start_date: datetime | None = None,
    end_date: datetime | None = None,
    channel_id: int | None = None,
    before_id: int | None = Query(None, ge=1),
    _: User = Depends(require_audit_reader),
):
    qs = RequestLog.all()
    if channel_id is not None:
        qs = qs.filter(channel_id=channel_id)
    if client_request_id:
        qs = qs.filter(client_request_id=client_request_id)
    if api_key_id is not None:
        qs = qs.filter(api_key_id=api_key_id)
    if api_key_name and (key_name := api_key_name.strip()):
        qs = qs.filter(api_key_name__icontains=key_name)
    if tenant_id is not None:
        qs = qs.filter(tenant_id=tenant_id)
    if tenant_name and (name := tenant_name.strip()):
        qs = qs.filter(tenant_id__in=await Tenant.filter(name__icontains=name).values_list("id", flat=True))
    if model:
        qs = qs.filter(model_requested=model)
    if result == "success":
        qs = qs.filter(status_code__lt=400)
    elif result == "error":
        qs = qs.filter(status_code__gte=400)
    if error_origin:
        qs = qs.filter(error_origin=error_origin)
    if start_date:
        qs = qs.filter(created_at__gte=start_date)
    if end_date:
        qs = qs.filter(created_at__lte=end_date)

    total = await qs.count()
    page_qs = qs.filter(id__lt=before_id) if before_id else qs
    items = await (
        page_qs.order_by("-id")
        .offset(0 if before_id else (page - 1) * size)
        .limit(size)
        .only(
            "id", "request_id", "tenant_id", "api_key_id", "api_key_name", "channel_id", "channel_name",
            "model_requested", "model_actual", "provider", "endpoint",
            "prompt_tokens", "completion_tokens", "total_tokens", "cached_tokens",
            "cache_write_tokens", "cost", "usage_source", "client_request_id",
            "is_stream", "status_code", "latency_ms", "error_message", "error_origin",
            "upstream_status_code", "upstream_error", "ip_address", "failed_over",
            "has_audit", "ai_review", "security_hit", "session_id", "cache_savings", "created_at",
            "upstream_request_id", "first_token_ms",
        )
    )
    tenants = {t.id: t for t in await Tenant.filter(id__in={r.tenant_id for r in items})}
    return LogListResponse(total=total, items=[_to_log(r, tenants.get(r.tenant_id)) for r in items])


@router.get(".csv")
async def export_logs(
    tenant_id: int | None = None, tenant_name: str | None = Query(None, max_length=100),
    api_key_id: int | None = None, api_key_name: str | None = Query(None, max_length=100),
    model: str | None = Query(None, max_length=64), error_origin: str | None = None,
    result: Literal["success", "error"] | None = None, start: datetime | None = None, end: datetime | None = None,
    lang: Literal["zh", "en"] = "zh", channel_id: int | None = None, actor: User = Depends(require_audit_reader),
):
    start, end = log_export.export_range(start, end)
    qs = log_export.filtered(
        RequestLog.filter(tenant_id=tenant_id) if tenant_id is not None else RequestLog.all(),
        key_id=api_key_id, model=model, result=result, start=start, end=end)
    if channel_id is not None:
        qs = qs.filter(channel_id=channel_id)
    if tenant_name and (name := tenant_name.strip()):
        qs = qs.filter(tenant_id__in=await Tenant.filter(name__icontains=name).values_list("id", flat=True))
    if api_key_name and (key_name := api_key_name.strip()):
        qs = qs.filter(api_key_name__icontains=key_name)
    if error_origin:
        qs = qs.filter(error_origin=error_origin)
    rows = await log_export.check_row_limit(qs)
    await record_event(actor, "logs.export", api_key_id or 0, tenant_id or 0, {
        "from": start.isoformat(), "to": end.isoformat(), "rows": rows, "key_id": api_key_id,
        "model": model or "", "result": result or ""})
    stream = log_export.stream_csv(qs, log_export.PLATFORM_FIELDS, log_export.PLATFORM_FIELDS,
                                   log_export.header_lines("Five API logs", start, end, lang))
    name = f"five-api-logs-{log_export.day(start)}-{log_export.day(end)}.csv"
    return StreamingResponse(stream, media_type="text/csv; charset=utf-8", headers={
        "Content-Disposition": f'attachment; filename="{name}"', "Cache-Control": "no-store"})


@router.get("/{request_id}", response_model=LogResponse)
async def get_log(request_id: str, _: User = Depends(require_audit_reader)):
    r = await RequestLog.get_or_none(request_id=request_id)
    if r is None:
        raise HTTPException(status_code=404, detail="Log not found")
    return _to_log(r, await Tenant.get_or_none(id=r.tenant_id)).model_copy(update={"cost_detail": r.cost_detail})


@router.get("/{request_id}/audit", response_model=LogAuditResponse, dependencies=[Depends(require_session)])
async def get_log_audit(request_id: str, actor: User = Depends(require_audit_reader)):
    """请求正文单独取。打开日志详情不读这段，避免每次点开都拉一大片内容。"""
    r = await RequestLog.get_or_none(request_id=request_id)
    if r is None or not r.has_audit:
        raise HTTPException(status_code=404, detail="Audit not found")
    audit = await RequestLogAudit.get_or_none(request_log_id=r.id)
    if audit is None or not audit.audit_request:
        raise HTTPException(status_code=404, detail="Audit not found")
    await record_view(actor, "audit.view", r.api_key_id, r.tenant_id, [r])
    body = read_audit_body(audit.audit_request)
    return LogAuditResponse(request_id=r.request_id, audit_request=body, findings=secret_findings(body))
