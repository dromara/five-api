from contextvars import ContextVar

client_request_id: ContextVar[str] = ContextVar("client_request_id", default="")
# The gateway's own ID for this request, sent upstream so both sides can name the same call.
gateway_request_id: ContextVar[str] = ContextVar("gateway_request_id", default="")
# Prefix of the management token that signed this request in; empty for a password session.
token_prefix: ContextVar[str] = ContextVar("management_token_prefix", default="")
# Redis key this request claimed for its Idempotency-Key; empty once billing has decided on it.
idempotency_claim: ContextVar[str] = ContextVar("idempotency_claim", default="")
credentials: ContextVar[tuple[str, ...]] = ContextVar("request_credentials", default=())


def remember_credential(value: str) -> None:
    if value and len(value) >= 4 and value not in credentials.get():
        credentials.set((*credentials.get(), value))
