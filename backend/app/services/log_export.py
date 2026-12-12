"""Request-log queries and CSV export shared by the tenant (/api/keys/logs) and platform (/api/logs.csv) routes.

Only request metadata leaves through here: no bodies, scan results or upstream error text.
"""
import csv
import io
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import AsyncIterator, Literal

from fastapi import HTTPException
from tortoise.queryset import QuerySet

from app.config import settings
from app.services.tenant_bill import _cell

MAX_DAYS = 31
MAX_ROWS = 100_000
DEFAULT_DAYS = 7
CHUNK = 2000

# What a tenant may see of its own request. Channel, upstream status and text, mapped model,
# cost breakdown, security and audit flags, client IP and session stay platform-only.
TENANT_FIELDS = (
    "request_id", "client_request_id", "created_at", "api_key_id", "api_key_name", "model_requested",
    "endpoint", "is_stream", "status_code", "latency_ms", "prompt_tokens", "completion_tokens",
    "total_tokens", "cached_tokens", "cost", "usage_source", "error_origin",
)
PLATFORM_FIELDS = (
    "created_at", "request_id", "client_request_id", "tenant_id", "api_key_name", "model_requested",
    "model_actual", "channel_name", "status_code", "latency_ms", "prompt_tokens", "completion_tokens",
    "total_tokens", "cached_tokens", "cost", "usage_source", "error_origin",
)
NOTICE = {
    "zh": ("日期按 UTC 计算。", "请求日志默认保留 {days} 天，更早的记录无法导出。"),
    "en": ("Dates are UTC.", "Request logs are kept for {days} days by default; older rows cannot be exported."),
}
FOREVER = {"zh": "请求日志不自动清理。", "en": "Request logs are not purged automatically."}


def utc(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def filtered(qs: QuerySet, *, key_id: int | None = None, model: str | None = None,
             result: Literal["success", "error"] | None = None, start: datetime | None = None,
             end: datetime | None = None, request_id: str | None = None,
             client_request_id: str | None = None, before_id: int | None = None) -> QuerySet:
    if key_id is not None:
        qs = qs.filter(api_key_id=key_id)
    if model:
        qs = qs.filter(model_requested=model)
    if result == "success":
        qs = qs.filter(status_code__lt=400)
    elif result == "error":
        qs = qs.filter(status_code__gte=400)
    if start:
        qs = qs.filter(created_at__gte=utc(start))
    if end:
        qs = qs.filter(created_at__lte=utc(end))
    if request_id:
        qs = qs.filter(request_id=request_id)
    if client_request_id:
        qs = qs.filter(client_request_id=client_request_id)
    if before_id is not None:
        qs = qs.filter(id__lt=before_id)
    return qs


def export_range(start: datetime | None, end: datetime | None) -> tuple[datetime, datetime]:
    """Default to the last week; reject anything wider than MAX_DAYS before a byte is sent."""
    end = utc(end) if end else datetime.now(timezone.utc)
    start = utc(start) if start else end - timedelta(days=DEFAULT_DAYS)
    if start > end or end - start > timedelta(days=MAX_DAYS):
        raise HTTPException(422, f"Choose a range of at most {MAX_DAYS} days")
    return start, end


async def check_row_limit(qs: QuerySet) -> int:
    total = await qs.count()
    if total > MAX_ROWS:
        raise HTTPException(422, f"{total} rows match; narrow the filters to at most {MAX_ROWS}")
    return total


def _value(value):
    if isinstance(value, datetime):
        return utc(value).isoformat()
    if isinstance(value, Decimal):
        return format(value, "f")
    return value


def _line(values) -> str:
    out = io.StringIO()
    csv.writer(out).writerow(values)
    return out.getvalue()


def header_lines(title: str, start: datetime, end: datetime, lang: str) -> list[str]:
    now = datetime.now(timezone.utc).isoformat()
    notices = [NOTICE[lang][0], NOTICE[lang][1].format(days=settings.LOG_RETENTION_DAYS)
               if settings.LOG_RETENTION_DAYS else FOREVER[lang]]
    return [f"# {title} {start.isoformat()} ~ {end.isoformat()} ({now})", *("# " + n for n in notices)]


async def stream_csv(qs: QuerySet, fields: tuple[str, ...], columns: tuple[str, ...], preamble: list[str],
                     extra: dict[int, str] | None = None) -> AsyncIterator[str]:
    """Newest first, in id-keyed chunks so memory stays flat however many rows match.

    `extra` maps api_key_id to a key prefix, appended as the last column when given.
    """
    yield "﻿"
    for line in preamble:
        yield _line([line])
    yield _line([*columns, *(["key_prefix"] if extra is not None else [])])
    last_id = None
    while True:
        page = qs if last_id is None else qs.filter(id__lt=last_id)
        rows = await page.order_by("-id").limit(CHUNK).values("id", *fields)
        if not rows:
            return
        out = io.StringIO()
        writer = csv.writer(out)
        for row in rows:
            cells = [_cell(_value(row[name])) for name in fields]
            if extra is not None:
                cells.append(extra.get(row["api_key_id"], ""))
            writer.writerow(cells)
        yield out.getvalue()
        last_id = rows[-1]["id"]
        if len(rows) < CHUNK:
            return


def tenant_item(row: dict) -> dict:
    return {**{name: row[name] for name in TENANT_FIELDS}, "cost": float(row["cost"])}


def day(value: datetime) -> date:
    return utc(value).date()

