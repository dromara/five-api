"""Every Lua script the gateway runs is recognised by FakeRedis."""
import hashlib

from app.routers.auth import LOGIN_ATTEMPT_SCRIPT, LOGIN_SUCCESS_SCRIPT
from app.services.concurrency import ACQUIRE_SCRIPT, REFRESH_SCRIPT, RELEASE_SCRIPT
from app.services.fast_billing import ACK_SCRIPT, RETURN_SCRIPT, TAKE_SCRIPT
from app.services.rate_limit import RPM_CHECK_SCRIPT, TPM_ADJUST_SCRIPT, TPM_RESERVE_SCRIPT
from app.services.spend_windows import SETTLEMENT_SPEND_SCRIPT
from tests.conftest import FakeRedis

SCRIPTS = {
    "rpm": RPM_CHECK_SCRIPT,
    "tpm_reserve": TPM_RESERVE_SCRIPT,
    "tpm_adjust": TPM_ADJUST_SCRIPT,
    "login_attempt": LOGIN_ATTEMPT_SCRIPT,
    "login_success": LOGIN_SUCCESS_SCRIPT,
    "billing_take": TAKE_SCRIPT,
    "billing_return": RETURN_SCRIPT,
    "billing_ack": ACK_SCRIPT,
    "settlement": SETTLEMENT_SPEND_SCRIPT,
    "concurrency_acquire": ACQUIRE_SCRIPT,
    "concurrency_refresh": REFRESH_SCRIPT,
    "concurrency_release": RELEASE_SCRIPT,
}


def test_lua_script_fingerprints_are_unique():
    prints = {hashlib.sha256(script.encode()).hexdigest() for script in SCRIPTS.values()}
    assert len(prints) == len(SCRIPTS)


async def test_fake_redis_handles_every_known_script():
    redis = FakeRedis()
    # Each call uses the same argument shapes the services pass in production.
    assert await redis.eval(RPM_CHECK_SCRIPT, 1, "five:rpm:1:w", 10, 60, "m") in {0, 1}
    assert await redis.eval(TPM_RESERVE_SCRIPT, 1, "five:tpm:1", 100, 1, 60) in {0, 1}
    assert await redis.eval(TPM_ADJUST_SCRIPT, 1, "five:tpm:1", 0) == 1
    assert await redis.eval(LOGIN_ATTEMPT_SCRIPT, 1, "five:login_fail:ip", 10, 900) in {0, 1}
    assert await redis.eval(LOGIN_SUCCESS_SCRIPT, 2, "five:login_fail:ip", "five:login_fail:user") == 1
    await redis.rpush("five:billing:queue", "item")
    taken = await redis.eval(TAKE_SCRIPT, 2, "five:billing:queue", "five:billing:processing:w", 10)
    assert taken == ["item"]
    assert await redis.eval(RETURN_SCRIPT, 2, "five:billing:queue", "five:billing:processing:w") == 1
    await redis.eval(TAKE_SCRIPT, 2, "five:billing:queue", "five:billing:processing:w", 10)
    assert await redis.eval(ACK_SCRIPT, 2, "five:billing:processing:w", "five:billing:pending:key:1", 1) in {0, 1}
    assert await redis.eval(SETTLEMENT_SPEND_SCRIPT, 3, "five:settled:r", "a", "b", 1, 60) in {0, 1}
    assert await redis.eval(ACQUIRE_SCRIPT, 1, "five:concurrency:1", 2, 30, "lease", 1) in {0, 1}
    assert await redis.eval(REFRESH_SCRIPT, 1, "five:concurrency:1", 30, "lease", 2) in {0, 1}
    assert await redis.eval(RELEASE_SCRIPT, 1, "five:concurrency:1", "lease") in {0, 1}


async def test_fake_redis_rejects_an_unknown_script():
    redis = FakeRedis()
    try:
        await redis.eval("return 1", 0)
    except AssertionError as exc:
        assert "unknown Lua" in str(exc)
    else:
        raise AssertionError("unknown scripts must not succeed silently")
