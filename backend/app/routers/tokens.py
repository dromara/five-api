import ipaddress
import secrets
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field, field_validator
from tortoise.transactions import in_transaction

from app.models import ManagementToken, User
from app.services.auth import (
    TOKEN_PREFIX, hash_api_key, require_platform_admin, require_session, verify_password,
)
from app.services.management_events import record_event

router = APIRouter(prefix="/api/tokens", tags=["management tokens"], dependencies=[Depends(require_session)])

DEFAULT_DAYS = 90
MAX_DAYS = 365
MAX_ACTIVE = 20


class TokenCreate(BaseModel):
    name: str = Field(min_length=1, max_length=64)
    expires_in_days: int = Field(DEFAULT_DAYS, ge=1, le=MAX_DAYS)
    allowed_ips: list[str] = Field(default_factory=list, max_length=20)
    password: str = Field(max_length=256)

    @field_validator("allowed_ips")
    @classmethod
    def validate_ips(cls, value):
        for entry in value:
            ipaddress.ip_network(entry, strict=False)
        return value


class TokenInfo(BaseModel):
    id: int
    name: str
    prefix: str
    allowed_ips: list[str]
    expires_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None
    created_at: datetime


class TokenCreated(TokenInfo):
    token: str


def _info(token: ManagementToken) -> dict:
    return TokenInfo.model_validate(token, from_attributes=True).model_dump()


@router.get("")
async def list_tokens(actor: User = Depends(require_platform_admin)):
    """The signed-in administrator's own tokens, newest first."""
    tokens = await ManagementToken.filter(user_id=actor.id).order_by("-id")
    return {"items": [_info(token) for token in tokens]}


@router.post("", response_model=TokenCreated, status_code=201)
async def create_token(body: TokenCreate, response: Response, actor: User = Depends(require_platform_admin)):
    if not verify_password(body.password, actor.hashed_password):
        raise HTTPException(400, "Wrong password")
    raw = TOKEN_PREFIX + secrets.token_urlsafe(48).replace("-", "").replace("_", "")[:48]
    async with in_transaction():
        now = datetime.now(timezone.utc)
        active = await ManagementToken.filter(user_id=actor.id, revoked_at=None, expires_at__gt=now).count()
        if active >= MAX_ACTIVE:
            raise HTTPException(409, "Too many active tokens; revoke unused ones first")
        token = await ManagementToken.create(
            user_id=actor.id, name=body.name, token_hash=hash_api_key(raw), prefix=raw[:12],
            user_token_version=actor.token_version, allowed_ips=body.allowed_ips,
            expires_at=now + timedelta(days=body.expires_in_days),
        )
        await record_event(actor, "token.create", token.id, detail={
            "name": token.name, "prefix": token.prefix, "expires_in_days": body.expires_in_days,
            "allowed_ips": body.allowed_ips})
    response.headers["Cache-Control"] = "no-store"
    response.headers["Pragma"] = "no-cache"
    return {**_info(token), "token": raw}


@router.delete("/{token_id}")
async def revoke_token(token_id: int, actor: User = Depends(require_platform_admin)):
    async with in_transaction():
        token = await ManagementToken.filter(id=token_id, user_id=actor.id).first()
        if token is None:
            raise HTTPException(404, "Token not found")
        if token.revoked_at is None:
            await ManagementToken.filter(id=token.id).update(revoked_at=datetime.now(timezone.utc))
            await record_event(actor, "token.revoke", token.id, detail={"name": token.name, "prefix": token.prefix})
    return {"message": "Token revoked"}
