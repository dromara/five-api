import os
import time
from decimal import Decimal
from uuid import uuid4
from unittest.mock import patch
from contextlib import ExitStack

os.environ.setdefault("SECRET_KEY", "test-secret-key-for-pytest-only-0123456789")
os.environ.setdefault("ENCRYPTION_KEY", "test-upstream-encryption-only-0123456789abcd")

import pytest
from httpx import ASGITransport, AsyncClient
from tortoise import Tortoise

from app.main import create_app
from app.models import APIKey, Channel, ModelPrice, Tenant, User
from app.services.auth import create_access_token, hash_api_key, hash_password

TEST_TORTOISE_ORM = {
    "connections": {"default": "sqlite://:memory:"},
    "apps": {"models": {"models": ["app.models"], "default_connection": "default"}},
}


async def create_admin(username: str, password: str = "pw") -> User:
    return await User.create(
        username=username, hashed_password=hash_password(password), role="platform_admin"
    )



async def create_test_tenant() -> Tenant:
    return await Tenant.create(name="test-" + uuid4().hex, quota_total=Decimal("-1"),
                               rpm_limit=-1, tpm_limit=-1, concurrent_limit=-1)


async def create_tenant_account():
    tenant = await create_test_tenant()
    user = await User.create(username="customer-" + uuid4().hex, hashed_password=hash_password("customer-pass"),
                             role="tenant", tenant_id=tenant.id)
    return tenant, user, auth_header(create_access_token({"sub": str(user.id)}))


class FakeRedis:
    def __init__(self):
        self.data = {}
        self.hashes: dict[str, dict[str, int]] = {}
        self.zsets = {}
        self.lists: dict[str, list] = {}

    async def hgetall(self, key):
        return self.hashes.get(key, {}).copy()

    async def ping(self):
        return True

    async def eval(self, script, numkeys, *keys_and_args):
        key = keys_and_args[0] if keys_and_args else ""
        args = keys_and_args[int(numkeys):]
        if "LPOP" in script and "RPUSH" in script:
            items = await self.lpop(key, int(args[0])) or []
            if items:
                await self.rpush(keys_and_args[1], *items)
            return items
        if "rpm_window_v1" in script:
            limit, window, member = int(args[0]), int(args[1]), args[2]
            now = time.time()
            bucket = self.zsets.setdefault(key, {})
            for name in [name for name, at in bucket.items() if at <= now - window]:
                del bucket[name]
            if len(bucket) >= limit:
                return 0
            bucket[member] = now
            return 1
        if "billing_ack_v1" in script:
            if key not in self.lists:
                return 0
            del self.lists[key]
            for counter, amount in zip(keys_and_args[1:int(numkeys)], args):
                if await self.decrby(counter, int(amount)) <= 0:
                    await self.delete(counter)
            return 1
        if "login_attempt_v1" in script:
            keys = keys_and_args[:int(numkeys)]
            if any(int(self.data.get(name, 0)) >= int(args[0]) for name in keys):
                return 0
            for name in keys:
                await self.incr(name)
            return 1
        if "login_success_v1" in script:
            if key in self.data:
                await self.decr(key)
            await self.delete(keys_and_args[1])
            return 1
        if "LRANGE" in script:
            items = self.lists.pop(keys_and_args[1], [])
            self.lists[key] = items + self.lists.get(key, [])
            return len(items)
        if "settlement_spend_v1" in script:
            if key in self.data:
                return 0
            self.data[key] = "1"
            for counter in keys_and_args[1:int(numkeys)]:
                await self.incrby(counter, int(args[0]))
            return 1
        if "ZREMRANGEBYSCORE" in script:
            limit, ttl, member, now = int(args[0]), int(args[1]), args[2], int(args[3])
            bucket = self.zsets.setdefault(key, {})
            for item, expiry in list(bucket.items()):
                if expiry <= now:
                    bucket.pop(item)
            if len(bucket) >= limit:
                return 0
            bucket[member] = now + ttl
            return 1
        if "ZSCORE" in script:
            bucket = self.zsets.get(key, {})
            if args[1] not in bucket:
                return 0
            bucket[args[1]] = int(args[2]) + int(args[0])
            return 1
        if "ZREM" in script:
            return int(self.zsets.get(key, {}).pop(args[0], None) is not None)
        if "HVALS" in script:
            return self._quota_reserve(key, args)
        if "HDEL" in script:
            return self._quota_release(key, args)
        if "EXISTS" in script and "INCRBY" in script:
            return self._tpm_adjust(key, args)
        if "INCRBY" in script:
            return self._tpm_reserve(key, args)
        if "INCR" in script:
            return self._rpm(key, args)
        raise AssertionError("FakeRedis has no handler for this unknown Lua script")

    def _quota_reserve(self, key, args):
        request_id, estimate, used, total, _ttl = args
        bucket = self.hashes.setdefault(key, {})
        if request_id in bucket:
            return 1
        held = sum(bucket.values())
        estimate, used, total = int(estimate), int(used), int(total)
        if used + held >= total:
            return 0
        bucket[request_id] = estimate
        return 1

    def _quota_release(self, key, args):
        bucket = self.hashes.get(key, {})
        bucket.pop(args[0], None)
        if not bucket:
            self.hashes.pop(key, None)
        return 1

    def _tpm_reserve(self, key, args):
        limit, amount, _window = (int(args[0]), int(args[1]), int(args[2]))
        current = int(self.data.get(key, 0))
        if current + amount > limit:
            return 0
        self.data[key] = str(current + amount)
        return 1

    def _tpm_adjust(self, key, args):
        delta = int(args[0])
        if key not in self.data or delta == 0:
            return 1
        nxt = int(self.data[key]) + delta
        if nxt <= 0:
            del self.data[key]
        else:
            self.data[key] = str(nxt)
        return 1

    def _rpm(self, key, args):
        limit = int(args[0])
        current = int(self.data.get(key, 0)) + 1
        if current > limit:
            return 0
        self.data[key] = str(current)
        return 1

    async def get(self, key):
        return self.data.get(key)

    async def set(self, key, value, ex=None, nx=False):
        if nx and key in self.data:
            return None
        self.data[key] = str(value)
        return True

    async def delete(self, *keys):
        return sum((self.data.pop(key, None) is not None) | (self.lists.pop(key, None) is not None) for key in keys)

    async def exists(self, *keys):
        return sum(key in self.data for key in keys)

    async def incr(self, key):
        self.data[key] = str(int(self.data.get(key, 0)) + 1)
        return int(self.data[key])

    async def incrby(self, key, amount):
        self.data[key] = str(int(self.data.get(key, 0)) + int(amount))
        return int(self.data[key])

    async def mget(self, keys):
        return [self.data.get(key) for key in keys]

    async def decr(self, key):
        self.data[key] = str(int(self.data.get(key, 0)) - 1)
        return int(self.data[key])

    async def expire(self, *_):
        return True

    async def ttl(self, key):
        return 30 if key in self.data else -2

    async def decrby(self, key, amount):
        return await self.incrby(key, -int(amount))

    async def rpush(self, key, *values):
        self.lists.setdefault(key, []).extend(values)
        return len(self.lists[key])

    async def lpush(self, key, *values):
        items = self.lists.setdefault(key, [])
        for value in values:
            items.insert(0, value)
        return len(items)

    async def lpop(self, key, count=None):
        items = self.lists.get(key, [])
        if not items:
            return None
        if count is None:
            return items.pop(0)
        popped, self.lists[key] = items[:count], items[count:]
        return popped

    async def llen(self, key):
        return len(self.lists.get(key, []))

    async def scan_iter(self, match="*"):
        import fnmatch
        for key in list(self.data) + list(self.lists):
            if fnmatch.fnmatchcase(key, match):
                yield key

    def pipeline(self, transaction=True):
        return FakePipeline(self)


class FakePipeline:
    def __init__(self, redis: FakeRedis):
        self.redis, self.calls = redis, []

    def __getattr__(self, name):
        def queue(*args, **kwargs):
            self.calls.append((name, args, kwargs))
            return self
        return queue

    async def execute(self):
        calls, self.calls = self.calls, []
        return [await getattr(self.redis, name)(*args, **kwargs) for name, args, kwargs in calls]


@pytest.fixture(autouse=True)
def flush_charges(request):
    """Write each queued charge as soon as it is queued, so tests can assert the result directly.

    Tests marked queued_billing keep charges in the queue and flush them explicitly.
    A failed flush leaves the batch queued, as the background loop would.
    """
    if request.node.get_closest_marker("queued_billing"):
        yield
        return
    import asyncio
    from app.services import fast_billing, proxy
    queue = proxy._queue_charge
    one_flusher = asyncio.Lock()

    async def queue_and_flush(*args, **kwargs):
        queued = await queue(*args, **kwargs)
        if queued:
            async with one_flusher:
                try:
                    await fast_billing.flush_once()
                except Exception:
                    pass
        return queued

    with patch.object(proxy, "_queue_charge", queue_and_flush):
        yield


@pytest.fixture(autouse=True)
async def setup_db():
    from app.services.alerts import clear_alert_cache
    from app.services.content_filter import clear_filter_cache
    from app.services.settings_service import clear_settings_cache

    from app.providers.registry import clear_channel_cache

    clear_settings_cache()
    clear_filter_cache()
    clear_channel_cache()
    clear_alert_cache()
    from app.services.settlements import _unsaved
    _unsaved.clear()
    await Tortoise.init(config=TEST_TORTOISE_ORM)
    await Tortoise.generate_schemas()
    yield
    from app.providers.base import close_http_clients

    await close_http_clients()
    await Tortoise._drop_databases()


@pytest.fixture
async def admin():
    return await create_admin("testadmin", "testpass123")


@pytest.fixture
def admin_token(admin):
    return create_access_token({"sub": str(admin.id)})


@pytest.fixture
async def channel():
    return await Channel.create(
        name="test-openai",
        provider="openai",
        base_url="https://api.openai.com",
        api_key="sk-upstream-key",
        models=["gpt-4o", "gpt-4o-mini"],
        model_mapping={"gpt-4": "gpt-4o"},
        priority=10,
        timeout=60,
    )


@pytest.fixture
async def api_key():
    tenant = await Tenant.create(name="fixture-tenant", quota_total=Decimal("100"))
    raw_key = "sk-testkey1234567890abcdef"
    return await APIKey.create(
        tenant_id=tenant.id,
        name="test-key",
        key_hash=hash_api_key(raw_key),
        key_prefix=raw_key[:8],
        quota_total=Decimal("10"),
        concurrent_limit=5,
    ), raw_key


@pytest.fixture
async def model_price():
    return await ModelPrice.create(
        model="gpt-4o",
        prompt_price=Decimal("2.5"),
        completion_price=Decimal("10"),
    )


@pytest.fixture(autouse=True)
def mock_redis():
    fake = FakeRedis()
    targets = [
        "app.dependencies.get_redis",
        "app.services.concurrency.get_redis",
        "app.services.rate_limit.get_redis",
        "app.services.sticky_session.get_redis",
        "app.services.channel_health.get_redis",
    ]
    with ExitStack() as stack:
        for target in targets:
            stack.enter_context(patch(target, return_value=fake))
        yield fake



@pytest.fixture
def app(tmp_path):
    # A locally built UI in backend/static adds a catch-all GET route; CI has none.
    with patch("app.main._frontend_dir", return_value=tmp_path):
        yield create_app()


@pytest.fixture
async def client(app):
    async with AsyncClient(
        transport=ASGITransport(app=app), base_url="http://test"
    ) as ac:
        yield ac


def auth_header(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}
