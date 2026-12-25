import ipaddress
import logging
import os
import secrets

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import JSONResponse, PlainTextResponse
from prometheus_client import CONTENT_TYPE_LATEST, CollectorRegistry, generate_latest
from prometheus_client.multiprocess import MultiProcessCollector
from tortoise import connections

from app import dependencies
from app.models import Channel
from app.services import fast_billing
from app.services.channel_health import get_health_status
from app.services.channel_stats import inflight_total
from app.services.metrics import BILLING_QUEUE, CHANNEL_STATE, INFLIGHT
from app.services.settings_service import metrics_token
from app.utils.ip_check import get_client_ip

router = APIRouter(tags=["metrics"])
logger = logging.getLogger(__name__)


def _is_loopback(ip: str) -> bool:
    try:
        return ipaddress.ip_address(ip).is_loopback
    except ValueError:
        return False


@router.get("/livez")
async def livez():
    """存活探针：进程能响应就返回 200。依赖故障重启进程没有用，还会中断正在进行的流。"""
    return {"status": "ok"}


@router.get("/healthz")
@router.get("/readyz")
async def readyz():
    """就绪探针：MySQL 与 Redis 都能用才返回 200。/healthz 是旧名字，行为相同。"""
    checks = {}
    try:
        await connections.get("default").execute_query("SELECT 1")
        checks["mysql"] = "ok"
    except Exception:
        checks["mysql"] = "error"
    try:
        await (await dependencies.get_redis()).ping()
        checks["redis"] = "ok"
    except Exception:
        checks["redis"] = "error"
    healthy = all(value == "ok" for value in checks.values())
    return JSONResponse(
        status_code=200 if healthy else 503,
        content={"status": "ok" if healthy else "error", **checks},
    )


async def _refresh_gauges() -> None:
    """State read at scrape time, so it is current whichever worker answers."""
    try:
        channels = await Channel.all()
        health = await get_health_status([channel.id for channel in channels])
        CHANNEL_STATE.clear()
        for channel in channels:
            status = health[channel.id]
            if not channel.is_enabled or status["disabled_at"] is not None:
                state = 0
            else:
                state = 2 if status["cooldown_seconds"] or status["recovering"] else 1
            CHANNEL_STATE.labels(channel_id=str(channel.id), channel_name=channel.name).set(state)
        INFLIGHT.set(await inflight_total([channel.id for channel in channels]))
        BILLING_QUEUE.set(await fast_billing.backlog())
    except Exception:
        logger.exception("Metrics state unavailable")


@router.get("/metrics", response_class=PlainTextResponse)
async def metrics(request: Request):
    """Prometheus 指标。本机直接访问，远程凭「系统设置」里的令牌以 Bearer 访问。

    渠道名和费用不能公开。反向代理和 Docker 端口转发会让外部请求看起来来自
    私网地址，所以不按私网放行。
    """
    supplied = request.headers.get("authorization", "")
    if supplied:
        expected = f"Bearer {await metrics_token()}"
        if not secrets.compare_digest(supplied.encode(), expected.encode()):
            raise HTTPException(status_code=401, detail="Invalid metrics token")
    elif not _is_loopback(get_client_ip(request)):
        raise HTTPException(
            status_code=403, detail="Use the metrics token from System Settings to scrape remotely"
        )
    await _refresh_gauges()
    if os.environ.get("PROMETHEUS_MULTIPROC_DIR"):
        # Each worker writes its own files; aggregate them so one scrape covers every worker.
        registry = CollectorRegistry()
        MultiProcessCollector(registry)
        return PlainTextResponse(generate_latest(registry), media_type=CONTENT_TYPE_LATEST)
    return PlainTextResponse(generate_latest(), media_type=CONTENT_TYPE_LATEST)
