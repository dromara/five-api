"""Channel plan for one proxied request: which channels may serve the requested model, and its session binding."""

from collections.abc import Mapping
from dataclasses import dataclass

from app.models import APIKey
from app.services.auth import key_tenant
from app.providers.registry import resolve_candidates
from app.services.sticky_session import get_sticky_channel, make_session_key, session_log_id


async def effective_channel_ids(api_key: APIKey) -> list[int] | None:
    """Channels this key may be routed to: the key's own selection within the tenant's allowlist.

    None means unrestricted. An empty list is a real empty set (fail closed), not "no limit".
    """
    tenant = await key_tenant(api_key)
    tenant_ids = (tenant.allowed_channel_ids or None) if tenant is not None else None
    key_ids = api_key.channel_ids or None
    if tenant_ids is None and key_ids is None:
        return None
    if tenant_ids is None:
        return list(key_ids)
    if key_ids is None:
        return list(tenant_ids)
    return [cid for cid in key_ids if cid in set(tenant_ids)]


@dataclass
class RoutePlan:
    candidates: list
    session_key: str | None
    session_id: str


async def plan_route(
    api_key: APIKey, model: str, protocol: str, headers: Mapping[str, str], body: dict,
) -> RoutePlan:
    session_key = await make_session_key(api_key.id, headers, body)
    # Only channels that serve the requested model are candidates. A request is never moved to a different model:
    # the customer asked for one, is priced for one, and is billed for the one that answered.
    candidates = await resolve_candidates(
        model, preferred_protocol=protocol,
        sticky_channel_id=await get_sticky_channel(session_key),
        channel_ids=await effective_channel_ids(api_key),
    )
    return RoutePlan(
        candidates=candidates,
        session_key=session_key,
        session_id=session_log_id(api_key.id, headers, body),
    )
