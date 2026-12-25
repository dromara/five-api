"""渠道健康监测：基于 Redis 记录连续失败次数，超阈值自动熔断，后台定期探测恢复。"""

import asyncio
import logging
import time

import httpx

from app.config import settings
from app.dependencies import get_redis
from app.services import alerts
from app.utils.secrets import channel_keys
from app.utils.upstream_url import upstream_url

logger = logging.getLogger(__name__)

FAIL_KEY_PREFIX = "five:health:fail:"
DISABLED_KEY_PREFIX = "five:health:disabled:"
COOLDOWN_KEY_PREFIX = "five:health:cooldown:"
FAIL_TTL = 3600
# After a circuit closes, the channel takes a growing share of requests until it has proven itself.
RECOVERING_KEY_PREFIX = "five:health:recovering:"
RECOVERY_SUCCESSES = 5
RECOVERY_TTL = 600


async def record_success(channel_id: int) -> None:
    """请求成功时重置失败计数并清除熔断标记。"""
    r = await get_redis()
    await r.delete(f"{FAIL_KEY_PREFIX}{channel_id}")
    was_open = await r.delete(f"{DISABLED_KEY_PREFIX}{channel_id}")
    await r.delete(f"{COOLDOWN_KEY_PREFIX}{channel_id}")
    recovering = f"{RECOVERING_KEY_PREFIX}{channel_id}"
    if was_open:
        await r.set(recovering, "0", ex=RECOVERY_TTL)
        await _alert(alerts.channel_recovered(channel_id))
    elif await r.get(recovering) is not None and await r.incr(recovering) >= RECOVERY_SUCCESSES:
        await r.delete(recovering)


async def record_failure(channel_id: int) -> None:
    """请求失败时累加计数，超阈值则熔断。"""
    r = await get_redis()
    fail_key = f"{FAIL_KEY_PREFIX}{channel_id}"
    count = await r.incr(fail_key)
    if count == 1:
        await r.expire(fail_key, FAIL_TTL)
    from app.services.settings_service import gateway_config

    threshold = (await gateway_config())["channel_health_threshold"]
    # A channel still recovering goes straight back to open on its first failure.
    relapsed = bool(await r.delete(f"{RECOVERING_KEY_PREFIX}{channel_id}"))
    if relapsed:
        count = max(count, threshold)
        await r.set(fail_key, str(count), ex=FAIL_TTL)
    if count >= threshold:
        await r.set(f"{DISABLED_KEY_PREFIX}{channel_id}", str(int(time.time())))
        logger.warning("Channel %d disabled after %d consecutive failures", channel_id, count)
        if count == threshold:
            await _alert(alerts.channel_opened(channel_id, count))


async def _alert(call) -> None:
    try:
        await call
    except Exception:
        logger.exception("channel alert failed")


async def is_channel_healthy(channel_id: int) -> bool:
    """检查渠道是否健康（未被熔断）。"""
    r = await get_redis()
    return not await r.exists(
        f"{DISABLED_KEY_PREFIX}{channel_id}", f"{COOLDOWN_KEY_PREFIX}{channel_id}"
    )


async def healthy_channels(channel_ids: list[int]) -> dict[int, float]:
    """Channels not tripped or cooling, with the share of requests each should be offered first.

    1.0 for a normal channel, less while it recovers. One round trip for the whole list.
    """
    if not channel_ids:
        return {}
    r = await get_redis()
    pipe = r.pipeline(transaction=False)
    for channel_id in channel_ids:
        pipe.exists(f"{DISABLED_KEY_PREFIX}{channel_id}", f"{COOLDOWN_KEY_PREFIX}{channel_id}")
        pipe.get(f"{RECOVERING_KEY_PREFIX}{channel_id}")
    replies = await pipe.execute()
    return {
        channel_id: 1.0 if successes is None else (int(successes) + 1) / (RECOVERY_SUCCESSES + 1)
        for channel_id, blocked, successes in zip(channel_ids, replies[::2], replies[1::2])
        if not blocked
    }


async def record_rate_limit(channel_id: int, seconds: int = 30) -> None:
    """Seconds usually come from the upstream Retry-After."""
    r = await get_redis()
    await r.set(f"{COOLDOWN_KEY_PREFIX}{channel_id}", "1", ex=max(1, seconds))


async def get_health_status(channel_ids: list[int]) -> dict[int, dict]:
    """批量获取渠道健康状态，返回 {channel_id: {healthy, fail_count, disabled_at}}。"""
    r = await get_redis()
    result = {}
    for cid in channel_ids:
        fail_count = await r.get(f"{FAIL_KEY_PREFIX}{cid}")
        disabled_at = await r.get(f"{DISABLED_KEY_PREFIX}{cid}")
        cooldown = await r.ttl(f"{COOLDOWN_KEY_PREFIX}{cid}")
        recovering = await r.get(f"{RECOVERING_KEY_PREFIX}{cid}")
        result[cid] = {
            "recovering": recovering is not None,
            "healthy": disabled_at is None and cooldown <= 0,
            "fail_count": int(fail_count) if fail_count else 0,
            "disabled_at": int(disabled_at) if disabled_at else None,
            "cooldown_seconds": max(cooldown, 0),
        }
    return result


async def force_recover(channel_id: int) -> None:
    """手动强制恢复渠道。"""
    await record_success(channel_id)
    # An operator asking for recovery gets full traffic at once.
    await (await get_redis()).delete(f"{RECOVERING_KEY_PREFIX}{channel_id}")
    logger.info("Channel %d force recovered", channel_id)


async def _probe_channel(channel) -> bool:
    """探测单个渠道是否可用，复用 test_channel 的逻辑。"""
    try:
        async with httpx.AsyncClient(timeout=10.0) as client:
            if channel.provider == "anthropic":
                url = upstream_url(channel.base_url, "/v1/messages")
                api_key = (channel_keys(channel.api_key) or [""])[0]
                headers = {
                    "anthropic-version": "2023-06-01",
                    "Content-Type": "application/json",
                }
                if api_key:
                    headers["x-api-key"] = api_key
                resp = await client.post(
                    url, headers=headers,
                    json={"model": channel.model_mapping.get(
                              (channel.models or [""])[0], (channel.models or [""])[0]
                          ), "max_tokens": 1,
                          "messages": [{"role": "user", "content": "hi"}]},
                )
            else:
                url = upstream_url(channel.base_url, "/v1/models")
                api_key = (channel_keys(channel.api_key) or [""])[0]
                headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
                resp = await client.get(url, headers=headers)
            return resp.status_code < 400
    except Exception:
        return False


async def health_check_loop() -> None:
    """后台循环：只探测已熔断/冷却的渠道，避免健康检查产生持续费用。

    每个渠道每个周期只由抢到令牌的一个 worker 探测，多个 worker 自然分摊。
    """
    from app.models import Channel
    from app.services.cluster import claim

    while True:
        try:
            from app.services.settings_service import gateway_config

            interval = (await gateway_config())["channel_health_check_interval"]
        except Exception:
            interval = settings.CHANNEL_HEALTH_CHECK_INTERVAL
        await asyncio.sleep(interval)
        try:
            channels = await Channel.filter(is_enabled=True)
            for channel in channels:
                if await is_channel_healthy(channel.id):
                    continue
                if not await claim(f"channel-probe:{channel.id}", interval * 0.9):
                    continue
                if await _probe_channel(channel):
                    await record_success(channel.id)
                else:
                    await record_failure(channel.id)
                    logger.warning("Channel %d (%s) failed health probe", channel.id, channel.name)
        except asyncio.CancelledError:
            return
        except Exception:
            logger.exception("Error in health check loop")
