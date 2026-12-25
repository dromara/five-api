import uuid

from app.dependencies import get_redis

RPM_KEY = "five:rpm:"
WINDOW = 60

# A sorted set of the accepted requests of the last window, so a burst cannot double the
# limit across a minute boundary. Redis supplies the clock every worker shares.
RPM_CHECK_SCRIPT = """
-- rpm_window_v1
local clock = redis.call('TIME')
local now = clock[1] * 1000000 + clock[2]
redis.call('ZREMRANGEBYSCORE', KEYS[1], '-inf', now - tonumber(ARGV[2]) * 1000000)
if redis.call('ZCARD', KEYS[1]) >= tonumber(ARGV[1]) then return 0 end
redis.call('ZADD', KEYS[1], now, ARGV[3])
redis.call('EXPIRE', KEYS[1], tonumber(ARGV[2]))
return 1
"""


async def allow_request(redis, key: str, limit: int, window: int = WINDOW) -> bool:
    """Count one request against `limit` per sliding window; refused requests are not counted."""
    # ":w" keeps these sorted sets apart from the counters older releases left under `key`.
    return bool(await redis.eval(RPM_CHECK_SCRIPT, 1, f"{key}:w", limit, window, uuid.uuid4().hex))


class RPMExceeded(Exception):
    def __init__(self, key_id: int, limit: int, scope: str = "key"):
        self.key_id = key_id
        self.scope = scope
        self.limit = limit
        super().__init__(f"RPM limit {limit} exceeded for key {key_id}")


class TPMExceeded(Exception):
    def __init__(self, key_id: int, limit: int, scope: str = "key"):
        self.key_id = key_id
        self.scope = scope
        self.limit = limit
        super().__init__(f"TPM limit {limit} exceeded for key {key_id}")


TPM_KEY = "five:tpm:"

TPM_RESERVE_SCRIPT = """
local key = KEYS[1]
local limit = tonumber(ARGV[1])
local amount = tonumber(ARGV[2])
local window = tonumber(ARGV[3])
local next = redis.call('INCRBY', key, amount)
if next == amount then
    redis.call('EXPIRE', key, window)
end
if next > limit then
    redis.call('DECRBY', key, amount)
    return 0
end
return 1
"""

TPM_ADJUST_SCRIPT = """
local key = KEYS[1]
local delta = tonumber(ARGV[1])
if redis.call('EXISTS', key) == 0 or delta == 0 then
    return 1
end
local next = redis.call('INCRBY', key, delta)
if next <= 0 then
    redis.call('DEL', key)
end
return 1
"""


class RateLimiter:
    async def check_rpm(self, key_id: int, limit: int, scope: str = "key") -> None:
        if limit == -1:
            return
        r = await get_redis()
        if not await allow_request(r, f"{RPM_KEY}{'tenant:' if scope == 'tenant' else ''}{key_id}", limit):
            raise RPMExceeded(key_id, limit, scope)

    async def reserve_tpm(self, key_id: int, limit: int, tokens: int, scope: str = "key") -> None:
        if limit == -1 or tokens <= 0:
            return
        r = await get_redis()
        result = await r.eval(
            TPM_RESERVE_SCRIPT, 1, f"{TPM_KEY}{'tenant:' if scope == 'tenant' else ''}{key_id}", limit, tokens, WINDOW
        )
        if result == 0:
            raise TPMExceeded(key_id, limit, scope)

    async def adjust_tpm(self, key_id: int, limit: int, delta: int, scope: str = "key") -> None:
        if limit == -1 or delta == 0:
            return
        r = await get_redis()
        await r.eval(TPM_ADJUST_SCRIPT, 1, f"{TPM_KEY}{'tenant:' if scope == 'tenant' else ''}{key_id}", delta)


rate_limiter = RateLimiter()
