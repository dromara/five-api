"""Optional Idempotency-Key on inference POSTs: the same key is not executed or charged twice.

The key is claimed before admission. Billing is the one place every request path ends, so it
decides there: a request that may have been charged keeps the claim for a few minutes, one that
certainly was not releases it, and the client can retry. Responses are not stored, so a duplicate
gets 409 instead of a replay.
"""
import hashlib
import logging
from contextlib import asynccontextmanager

from fastapi import HTTPException, Request

from app import dependencies
from app.models import APIKey
from app.services.request_context import idempotency_claim

logger = logging.getLogger(__name__)
HEADER = "idempotency-key"
PREFIX = "five:idem:"
MAX_LENGTH = 255
# Longer than any single request; only matters when a worker dies without settling.
INFLIGHT_TTL = 3600
DONE_TTL = 300


def _claim_key(api_key_id: int, value: str) -> str:
    return f"{PREFIX}{api_key_id}:{hashlib.sha256(value.encode()).hexdigest()}"


def _error(request: Request, code: str, message: str) -> dict:
    error = {"error": {"type": "invalid_request_error", "code": code, "message": message}}
    return {"type": "error", **error} if request.url.path.startswith("/v1/messages") else error


async def _claim(request: Request, api_key: APIKey) -> None:
    value = request.headers.get(HEADER)
    if value is None or request.method != "POST":
        return
    if not value or len(value) > MAX_LENGTH:
        raise HTTPException(400, _error(request, "invalid_idempotency_key",
                                        f"Idempotency-Key must be 1 to {MAX_LENGTH} characters"))
    key = _claim_key(api_key.id, value)
    r = await dependencies.get_redis()
    if not await r.set(key, "1", nx=True, ex=INFLIGHT_TTL):
        # The OpenAI and Anthropic SDKs retry 409 unless told not to.
        raise HTTPException(409, _error(request, "duplicate_request",
                                        "A request with this Idempotency-Key is in progress or was already executed"),
                            headers={"x-should-retry": "false"})
    idempotency_claim.set(key)


async def settle(charged: bool) -> None:
    """Keep the claim of a request that may have been charged; free it otherwise."""
    key = idempotency_claim.get()
    if not key:
        return
    idempotency_claim.set("")
    try:
        r = await dependencies.get_redis()
        if charged:
            await r.expire(key, DONE_TTL)
        else:
            await r.delete(key)
    except Exception:
        logger.exception("Idempotency claim kept until it expires")


@asynccontextmanager
async def idempotent_request(request: Request, api_key: APIKey):
    await _claim(request, api_key)
    try:
        yield
    except BaseException:
        # Failures that never reached billing; a settled claim is already cleared.
        await settle(charged=False)
        raise
