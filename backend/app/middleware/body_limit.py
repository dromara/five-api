"""Refuse oversized request bodies before they are held in memory."""
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException
from starlette.types import ASGIApp, Receive, Scope, Send

from app.config import settings
from app.services.protocol_errors import protocol_body

# Only these accept file uploads; every other route takes JSON.
UPLOAD_PATHS = frozenset({
    "/v1/images/edits", "/v1/images/variations", "/v1/audio/transcriptions",
    "/v1/audio/translations", "/v1/videos",
})


class BodyLimitMiddleware:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        headers = dict(scope.get("headers", []))
        upload = (scope["path"] in UPLOAD_PATHS
                  and headers.get(b"content-type", b"").startswith(b"multipart/"))
        megabytes = settings.BODY_MAX_UPLOAD_MB if upload else settings.BODY_MAX_JSON_MB
        limit = megabytes * 1024 * 1024
        message_text = f"Request body exceeds the {megabytes} MB limit"
        detail = {"error": {"type": "invalid_request_error", "code": "request_too_large", "message": message_text}}

        length = headers.get(b"content-length", b"")
        if length.isdigit() and int(length) > limit:
            content = protocol_body(scope["path"], 413, detail) if scope["path"].startswith("/v1/") else {
                "detail": message_text}
            await JSONResponse(content, status_code=413)(scope, receive, send)
            return

        received = 0

        async def limited_receive():
            # Chunked bodies carry no length, so count what actually arrives.
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise HTTPException(413, detail if scope["path"].startswith("/v1/") else message_text)
            return message

        await self.app(scope, limited_receive, send)
