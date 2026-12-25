import random
import time

from fastapi import HTTPException
from tortoise.signals import post_delete, post_save

from app.models import Channel
from app.providers.base import BaseProvider
from app.providers.openai_provider import OpenAIProvider
from app.providers.anthropic_provider import AnthropicProvider

# 渠道只区分两种线协议：openai（含所有 OpenAI 兼容端点）与 anthropic
PROVIDER_MAP: dict[str, type[BaseProvider]] = {
    "openai": OpenAIProvider,
    "anthropic": AnthropicProvider,
}


def _weighted_shuffle(channels: list[Channel]) -> list[Channel]:
    """按 weight 加权随机排序，高权重的排在前面概率更大。"""
    remaining = list(channels)
    result = []
    while remaining:
        weights = [ch.weight for ch in remaining]
        total = sum(weights)
        if total == 0:
            idx = random.randrange(len(remaining))
        else:
            r = random.uniform(0, total)
            cumulative = 0
            idx = 0
            for i, w in enumerate(weights):
                cumulative += w
                if r <= cumulative:
                    idx = i
                    break
        result.append(remaining.pop(idx))
    return result


_CHANNEL_TTL = 2.0
_channel_cache: tuple[float, list[Channel]] | None = None


async def enabled_channels() -> list[Channel]:
    """Enabled channels, reloaded at most every two seconds instead of on every request.

    Admin writes clear the cache at once; the TTL only bounds edits made outside this process.
    """
    global _channel_cache
    now = time.monotonic()
    if _channel_cache is None or now - _channel_cache[0] >= _CHANNEL_TTL:
        _channel_cache = (now, await Channel.filter(is_enabled=True))
    return _channel_cache[1]


def clear_channel_cache() -> None:
    global _channel_cache
    _channel_cache = None


@post_save(Channel)
async def _channel_saved(*_args) -> None:
    clear_channel_cache()


@post_delete(Channel)
async def _channel_deleted(*_args) -> None:
    clear_channel_cache()


OTHER_PROTOCOL = {"openai": "anthropic", "anthropic": "openai"}


def channel_protocols(channel) -> list[str]:
    """The wire protocols a channel can serve, its own first. A channel with `other_base_url` serves both."""
    protocols = [channel.provider]
    if getattr(channel, "other_base_url", None) and channel.provider in OTHER_PROTOCOL:
        protocols.append(OTHER_PROTOCOL[channel.provider])
    return protocols


class ChannelView:
    """A channel as seen on one wire protocol: the same account, keys, models, prices and health, with that
    protocol's address and name. Providers read `provider` and `base_url` from the channel they are given, so this
    is all they need. It only reads: anything else, `save()` included, goes to the real channel, so the swapped
    address can never be written back."""

    def __init__(self, channel: Channel, protocol: str, base_url: str):
        self._channel = channel
        self.provider = protocol
        self.base_url = base_url

    def __getattr__(self, name):
        return getattr(self._channel, name)


def channel_for(channel: Channel, protocol: str):
    """The channel seen on `protocol`, or None when it has no endpoint for it."""
    if channel.provider == protocol:
        return channel
    if protocol in channel_protocols(channel):
        return ChannelView(channel, protocol, channel.other_base_url)
    return None


def _promote_sticky(
    result: list[tuple[Channel, type[BaseProvider]]],
    channel_id: int,
) -> list[tuple[Channel, type[BaseProvider]]]:
    """把粘性会话上次使用的渠道提到候选列表最前。

    仅当该渠道仍是健康候选时才提前；否则保持原序，让绑定自然回退到正常路由。
    """
    idx = next((i for i, (ch, _) in enumerate(result) if ch.id == channel_id), None)
    if idx:
        result.insert(0, result.pop(idx))
    return result


async def resolve_candidates(
    model: str,
    preferred_protocol: str | None = None,
    sticky_channel_id: int | None = None,
    channel_ids: list[int] | None = None,
) -> list[tuple[Channel, type[BaseProvider]]]:
    """返回支持该模型、且协议匹配的候选渠道。

    channel_ids 为列表时只在这些渠道里选（空列表表示没有可用渠道），包括故障转移；None 表示不限制。

    只在同一种线协议内做故障转移。跨协议转换会丢掉 thinking、tool_use 和 Beta
    字段，不作为备选；同时带两个协议地址的渠道，按请求的协议用对应的地址，仍是原生透传。
    各组内按 priority 降序 + weight 加权随机。
    若传入 sticky_channel_id 且该渠道仍在候选里，则将其提到最前。
    """
    from app.services.channel_health import healthy_channels
    from app.services.channel_stats import load_scores
    from app.services.settings_service import gateway_config

    channels = await enabled_channels()
    if channel_ids is not None:
        channels = [ch for ch in channels if ch.id in channel_ids]
    candidates = [ch for ch in channels if model in (ch.models or [])]
    if preferred_protocol in OTHER_PROTOCOL:
        candidates = [ch for ch in candidates if preferred_protocol in channel_protocols(ch)]

    # 过滤掉被熔断的渠道
    healthy = await healthy_channels([ch.id for ch in candidates])
    healthy_candidates = [ch for ch in candidates if ch.id in healthy]
    # A recovering channel is tried first only for its share; otherwise it is kept as a last fallback.
    held_back = {cid for cid, share in healthy.items() if share < 1 and random.random() >= share}

    # 全部熔断时只半开一个最高优先级渠道，避免同时冲击所有故障上游。
    if not healthy_candidates and candidates:
        healthy_candidates = [max(candidates, key=lambda ch: (ch.priority, ch.weight))]

    if not healthy_candidates:
        raise HTTPException(
            status_code=503,
            detail={
                "error": {
                    "message": (
                        f"None of the channels selected for this API key serves model {model}" if channel_ids is not None
                        else f"No channel is available for model {model}; try again later or ask the platform administrator"
                    ),
                    "type": "api_error",
                    "code": "no_available_channel",
                }
            },
        )

    strategy = (await gateway_config()).get("routing_strategy", "weighted")
    scores: dict[int, float] = {}
    if strategy != "weighted" and len(healthy_candidates) > 1:
        scores = await load_scores([ch.id for ch in healthy_candidates], strategy)

    result: list[tuple[Channel, type[BaseProvider]]] = []
    tiers: dict[int, list[Channel]] = {}
    for ch in healthy_candidates:
        tiers.setdefault(ch.priority, []).append(ch)
    for priority in sorted(tiers.keys(), reverse=True):
        ordered = _weighted_shuffle(tiers[priority])
        if scores:
            # Stable sort: equal scores keep the weighted order.
            ordered.sort(key=lambda ch: scores.get(ch.id, 0.0))
        for ch in ordered:
            # With a protocol asked for, a channel that serves both is used at that protocol's address.
            seen = channel_for(ch, preferred_protocol) if preferred_protocol in OTHER_PROTOCOL else ch
            provider_cls = PROVIDER_MAP.get(seen.provider) if seen is not None else None
            if provider_cls is None:
                continue
            result.append((seen, provider_cls))

    if not result:
        raise HTTPException(
            status_code=500,
            detail={
                "error": {
                    "message": "No supported provider found for model",
                    "type": "server_error",
                    "code": "unsupported_provider",
                }
            },
        )

    if sticky_channel_id is not None:
        result = _promote_sticky(result, sticky_channel_id)
    if held_back:
        result.sort(key=lambda item: item[0].id in held_back)

    return result


async def resolve_channel(model: str) -> tuple[Channel, BaseProvider]:
    """返回第一个候选渠道（最高优先级、加权随机）。保持向后兼容。"""
    candidates = await resolve_candidates(model)
    channel, provider_cls = candidates[0]
    return channel, provider_cls(channel)


async def list_available_models(channel_ids: list[int] | None = None) -> list[dict]:
    channels = await enabled_channels()
    if channel_ids is not None:
        channels = [ch for ch in channels if ch.id in channel_ids]
    seen = set()
    models = []
    for ch in channels:
        for m in ch.models or []:
            if m not in seen:
                seen.add(m)
                models.append({"id": m, "object": "model", "owned_by": ch.provider})
    return models
