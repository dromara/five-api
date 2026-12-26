"""Oversized bodies return 413 before the gateway holds the whole payload."""
import json

from app.config import settings
from app.middleware.body_limit import BodyLimitMiddleware

MB = 1024 * 1024


def test_default_limits_match_the_documented_policy():
    assert settings.BODY_MAX_JSON_MB == 32
    assert settings.BODY_MAX_UPLOAD_MB == 100


async def test_declared_length_is_rejected_without_reading_the_body():
    reads = {"n": 0}

    async def inner(scope, receive, send):
        raise AssertionError("the application must not see an oversized body")

    async def receive():
        reads["n"] += 1
        return {"type": "http.request", "body": b"{}", "more_body": False}

    sent = []

    async def send(message):
        sent.append(message)

    middleware = BodyLimitMiddleware(inner)
    limit = settings.BODY_MAX_JSON_MB * MB
    await middleware(
        {"type": "http", "path": "/api/login", "headers": [(b"content-length", str(limit + 1).encode())]},
        receive, send,
    )
    assert reads["n"] == 0
    start = next(message for message in sent if message["type"] == "http.response.start")
    assert start["status"] == 413


async def test_chunked_body_stops_once_the_limit_is_crossed():
    received = {"bytes": 0}
    limit = 1 * MB

    async def inner(scope, receive, send):
        while True:
            message = await receive()
            received["bytes"] += len(message.get("body", b""))
            if not message.get("more_body"):
                break
        raise AssertionError("the application must not finish reading an oversized chunked body")

    chunks = [b"x" * (64 * 1024)] * 20  # 1.25 MB
    index = {"i": 0}

    async def receive():
        i = index["i"]
        index["i"] += 1
        more = i + 1 < len(chunks)
        return {"type": "http.request", "body": chunks[i], "more_body": more}

    sent = []

    async def send(message):
        sent.append(message)

    from app.config import settings as live
    original = live.BODY_MAX_JSON_MB
    live.BODY_MAX_JSON_MB = 1
    try:
        middleware = BodyLimitMiddleware(inner)
        try:
            await middleware(
                {"type": "http", "path": "/v1/chat/completions", "headers": [(b"content-type", b"application/json")]},
                receive, send,
            )
        except Exception:
            # Starlette turns the middleware HTTPException into a response when
            # the call goes through the real app; here the exception is enough
            # if the inner app never finished reading.
            pass
    finally:
        live.BODY_MAX_JSON_MB = original
    assert received["bytes"] <= limit + 64 * 1024
    assert received["bytes"] < sum(len(chunk) for chunk in chunks)


async def test_normal_json_under_the_default_limit_still_reaches_auth(client):
    body = json.dumps({"model": "m", "messages": [{"role": "user", "content": "hi"}]}).encode()
    response = await client.post("/v1/chat/completions", content=body,
                                 headers={"content-type": "application/json", "Authorization": "Bearer sk-nope"})
    assert response.status_code == 401
