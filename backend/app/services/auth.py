import hashlib
import logging
from datetime import datetime, timedelta, timezone

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
import jwt
from jwt.exceptions import InvalidTokenError
from passlib.context import CryptContext

from app import dependencies
from app.config import settings
from app.models import ManagementToken, User, APIKey, Tenant
from app.utils.ip_check import check_ip_allowed, get_client_ip
from app.services.request_context import remember_credential, token_prefix

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto", bcrypt__truncate_error=True)
bearer_scheme = HTTPBearer(auto_error=False)

PLATFORM_ADMIN = "platform_admin"
TENANT = "tenant"


DEFAULT_ADMIN_PASSWORD = "admin123"
PASSWORD_CHANGE_REQUIRED = "Password change required"
TOKEN_PREFIX = "fmk_"
TOKEN_RPM = 600
TOKEN_SEEN_SECONDS = 60
logger = logging.getLogger(__name__)
# The web console's login. HttpOnly, so scripts on the page cannot read it.
SESSION_COOKIE = "five_session"
# Only the console sends this. Another origin cannot add it without a CORS preflight that fails.
CONSOLE_HEADER = "x-five-console"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})


def verify_password(plain: str, hashed: str) -> bool:
    return pwd_context.verify(plain, hashed)


def hash_password(plain: str) -> str:
    return pwd_context.hash(plain)


def create_access_token(data: dict) -> str:
    to_encode = data.copy()
    expire = datetime.now(timezone.utc) + timedelta(minutes=settings.JWT_EXPIRE_MINUTES)
    to_encode["exp"] = expire
    to_encode["aud"] = "five-api-management"
    return jwt.encode(to_encode, settings.SECRET_KEY, algorithm=settings.JWT_ALGORITHM)


def _invalid_token() -> HTTPException:
    return HTTPException(status_code=401, detail="Invalid management token")


async def _token_admin(request: Request, raw: str) -> User:
    """Platform administrator behind a fmk_ token; it is their login, with exactly their permissions."""
    token = await ManagementToken.get_or_none(token_hash=hash_api_key(raw))
    now = datetime.now(timezone.utc)
    if token is None or token.revoked_at is not None or _aware(token.expires_at) <= now:
        raise _invalid_token()
    admin = await User.get_or_none(id=token.user_id, is_active=True)
    if (admin is None or admin.role != PLATFORM_ADMIN or admin.tenant_id is not None
            or admin.must_change_password or admin.token_version != token.user_token_version):
        raise HTTPException(status_code=401, detail="Token revoked or account unavailable")
    if not check_ip_allowed(token.allowed_ips, get_client_ip(request)):
        raise HTTPException(status_code=403, detail="IP address not allowed")
    redis = await dependencies.get_redis()
    from app.services.rate_limit import allow_request
    if not await allow_request(redis, f"five:management:token:{token.id}", TOKEN_RPM):
        raise HTTPException(429, "Management token rate limit exceeded", headers={"Retry-After": "60"})
    seen = _aware(token.last_used_at) if token.last_used_at else None
    if seen is None or (now - seen).total_seconds() >= TOKEN_SEEN_SECONDS:
        await ManagementToken.filter(id=token.id).update(last_used_at=now)
    token_prefix.set(token.prefix)
    request.state.auth_kind = "token"
    return admin


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=timezone.utc)


def _cookie_session(request: Request) -> str:
    raw = request.cookies.get(SESSION_COOKIE, "")
    if not raw:
        raise HTTPException(status_code=401, detail="Missing management token")
    if request.method not in SAFE_METHODS and CONSOLE_HEADER not in request.headers:
        raise HTTPException(status_code=403, detail="Cross-site request refused")
    return raw


async def get_current_admin(
    request: Request,
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> User:
    raw = credentials.credentials if credentials else _cookie_session(request)
    remember_credential(raw)
    request.state.auth_kind = "session"
    token_prefix.set("")
    if credentials and raw.startswith(TOKEN_PREFIX):
        admin = await _token_admin(request, raw)
    else:
        admin = await _session_admin(raw)
    return await _check_role(admin)


async def _session_admin(raw: str) -> User:
    try:
        payload = jwt.decode(
            raw, settings.SECRET_KEY,
            algorithms=[settings.JWT_ALGORITHM], audience="five-api-management",
            options={"require": ["exp", "sub", "aud"]},
        )
        admin_id = int(payload["sub"])
        version = int(payload.get("ver", 0))
    except (InvalidTokenError, ValueError, TypeError, KeyError):
        raise _invalid_token()
    admin = await User.get_or_none(id=admin_id, is_active=True)
    if admin is None or version != admin.token_version:
        raise HTTPException(status_code=401, detail="Token revoked or account unavailable")
    return admin


async def _check_role(admin: User) -> User:
    if admin.role not in {PLATFORM_ADMIN, TENANT}:
        raise HTTPException(status_code=403, detail="Account has no assigned role")
    if admin.role == TENANT:
        tenant = await Tenant.get_or_none(id=admin.tenant_id, is_enabled=True)
        if tenant is None:
            raise HTTPException(status_code=403, detail="Tenant unavailable")
    elif admin.tenant_id is not None:
        raise HTTPException(status_code=403, detail="Invalid administrator binding")
    return admin


async def require_session(request: Request, _: User = Depends(get_current_admin)) -> None:
    """Endpoints that must not be reachable with a management token: accounts, secrets, request bodies."""
    if getattr(request.state, "auth_kind", "") == "token":
        raise HTTPException(status_code=403, detail="Not available to management tokens; sign in with a password")


async def require_account(admin: User = Depends(get_current_admin)) -> User:
    if admin.must_change_password:
        raise HTTPException(status_code=403, detail=PASSWORD_CHANGE_REQUIRED)
    return admin


async def require_platform_admin(admin: User = Depends(require_account)) -> User:
    if admin.role != PLATFORM_ADMIN:
        raise HTTPException(status_code=403, detail="Platform administrator required")
    return admin


async def require_audit_reader(account: User = Depends(require_account)) -> User:
    """Request bodies, scan results and reports do not exist for tenants, so they get 404."""
    if account.role != PLATFORM_ADMIN:
        raise HTTPException(status_code=404, detail="Not found")
    return account


async def check_key_tenant(api_key: APIKey) -> Tenant:
    tenant = await Tenant.get_or_none(id=api_key.tenant_id, is_enabled=True)
    if tenant is None:
        raise HTTPException(status_code=403, detail={"error": {
            "message": "Tenant unavailable", "type": "permission_error", "code": "tenant_disabled",
        }})
    from app.services.rate_limit import rate_limiter, RPMExceeded
    try:
        await rate_limiter.check_rpm(api_key.id, api_key.rpm_limit)
        await rate_limiter.check_rpm(tenant.id, tenant.rpm_limit, scope="tenant")
    except RPMExceeded as exc:
        raise HTTPException(429, {"error": {"message": "Requests per minute limit exceeded",
            "type": "rate_limit_error", "code": "tenant_rpm_limit" if exc.scope == "tenant" else "rpm_limit"}})
    return tenant


def cached_tenant(api_key: APIKey) -> Tenant | None:
    """Tenant loaded when this request's key was authenticated.

    Admission reuses it, so disabling a tenant applies from the next authenticated request.
    """
    return getattr(api_key, "_request_tenant", None)


async def key_tenant(api_key: APIKey) -> Tenant | None:
    return cached_tenant(api_key) or await Tenant.get_or_none(id=api_key.tenant_id, is_enabled=True)


def hash_api_key(raw_key: str) -> str:
    return hashlib.sha256(raw_key.encode()).hexdigest()


# A reset key can keep its previous secret working while applications are updated.
GRACE_BY_KEY = "five:key_grace:key:"
GRACE_BY_HASH = "five:key_grace:hash:"


async def set_key_grace(key_id: int, old_hash: str, seconds: int) -> None:
    """Accept old_hash for this long. Zero also ends any grace left by an earlier reset."""
    r = await dependencies.get_redis()
    if seconds <= 0:
        await r.delete(f"{GRACE_BY_KEY}{key_id}")
        return
    await r.set(f"{GRACE_BY_KEY}{key_id}", old_hash, ex=seconds)
    await r.set(f"{GRACE_BY_HASH}{old_hash}", str(key_id), ex=seconds)


async def _key_in_grace(digest: str) -> APIKey | None:
    try:
        r = await dependencies.get_redis()
        key_id = await r.get(f"{GRACE_BY_HASH}{digest}")
        if key_id is None or await r.get(f"{GRACE_BY_KEY}{int(key_id)}") != digest:
            return None
    except Exception:
        logger.exception("Key grace lookup unavailable")
        return None
    return await APIKey.get_or_none(id=int(key_id))


def _key_rejected(status_code: int, code: str, message: str) -> HTTPException:
    # protocol_errors renders this OpenAI shape as an Anthropic error under /v1/messages.
    return HTTPException(status_code=status_code, detail={"error": {
        "message": message, "type": "authentication_error", "code": code,
    }})


async def authenticate_api_key(request: Request, raw_key: str | None) -> APIKey:
    if not raw_key:
        raise _key_rejected(status.HTTP_401_UNAUTHORIZED, "invalid_api_key", "Missing API key")
    remember_credential(raw_key)
    digest = hash_api_key(raw_key)
    api_key = await APIKey.get_or_none(key_hash=digest) or await _key_in_grace(digest)
    if api_key is None:
        raise _key_rejected(status.HTTP_401_UNAUTHORIZED, "invalid_api_key", "Invalid API key")
    if not api_key.is_enabled or api_key.is_revoked:
        raise _key_rejected(status.HTTP_401_UNAUTHORIZED, "key_disabled", "API key is disabled")
    if api_key.expires_at:
        exp = api_key.expires_at
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        if exp < datetime.now(timezone.utc):
            raise _key_rejected(status.HTTP_401_UNAUTHORIZED, "key_expired", "API key has expired")
    if not check_ip_allowed(api_key.allowed_ips, get_client_ip(request)):
        raise _key_rejected(status.HTTP_403_FORBIDDEN, "ip_not_allowed", "IP address not allowed")
    api_key._request_tenant = await check_key_tenant(api_key)
    return api_key


async def verify_api_key(
    request: Request,
    credentials: HTTPAuthorizationCredentials = Depends(bearer_scheme),
) -> APIKey:
    return await authenticate_api_key(request, credentials.credentials if credentials else None)


async def verify_api_key_anthropic(request: Request) -> APIKey:
    raw_key = request.headers.get("x-api-key")
    if not raw_key:
        auth_header = request.headers.get("authorization", "")
        if auth_header.lower().startswith("bearer "):
            raw_key = auth_header[7:].strip()
    return await authenticate_api_key(request, raw_key)
