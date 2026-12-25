"""Oversized bodies are refused with 413 in each protocol's error shape."""
import json

import pytest

from app.config import settings

MB = 1024 * 1024


@pytest.fixture(autouse=True)
def small_limits(monkeypatch):
    monkeypatch.setattr(settings, "BODY_MAX_JSON_MB", 1)
    monkeypatch.setattr(settings, "BODY_MAX_UPLOAD_MB", 2)


def _big_json(size: int) -> bytes:
    return json.dumps({"model": "m", "messages": [{"role": "user", "content": "x" * size}]}).encode()


@pytest.mark.parametrize("path,headers", [
    ("/v1/chat/completions", {"Authorization": "Bearer sk-nope"}),
    ("/v1/messages", {"x-api-key": "sk-nope"}),
    ("/api/login", {}),
])
async def test_declared_length_over_the_limit_is_rejected_before_auth(client, path, headers):
    response = await client.post(path, content=_big_json(MB + 1), headers={**headers, "content-type": "application/json"})
    assert response.status_code == 413
    assert "1 MB" in response.text
    assert response.headers["x-request-id"]


@pytest.mark.parametrize("path", ["/v1/chat/completions", "/v1/messages", "/api/login"])
async def test_chunked_body_is_counted_while_it_arrives(client, path):
    async def chunks():
        body = _big_json(MB + 1)
        for start in range(0, len(body), 64 * 1024):
            yield body[start:start + 64 * 1024]

    response = await client.post(path, content=chunks(), headers={"content-type": "application/json"})
    assert response.status_code == 413, response.text


async def test_uploads_get_the_larger_limit_only_on_upload_routes(client):
    files = {"file": ("a.wav", b"\0" * (MB + MB // 2), "audio/wav")}
    accepted = await client.post("/v1/audio/transcriptions", files=files, data={"model": "m"},
                                 headers={"Authorization": "Bearer sk-nope"})
    assert accepted.status_code == 401
    elsewhere = await client.post("/v1/chat/completions", files=files, headers={"Authorization": "Bearer sk-nope"})
    assert elsewhere.status_code == 413
    too_big = {"file": ("a.wav", b"\0" * (2 * MB + 1), "audio/wav")}
    assert (await client.post("/v1/audio/transcriptions", files=too_big)).status_code == 413


async def test_normal_sized_requests_are_untouched(client):
    response = await client.post("/v1/chat/completions", content=_big_json(MB // 2),
                                 headers={"content-type": "application/json", "Authorization": "Bearer sk-nope"})
    assert response.status_code == 401


async def test_responses_carry_security_headers(client):
    response = await client.get("/livez-does-not-exist")
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["x-content-type-options"] == "nosniff"


async def test_api_docs_are_off_unless_enabled(client, monkeypatch):
    assert (await client.get("/openapi.json")).status_code == 404
    assert (await client.get("/docs")).status_code == 404
    from app.main import create_app
    monkeypatch.setattr(settings, "API_DOCS", True)
    assert {"/docs", "/openapi.json"} <= {getattr(route, "path", "") for route in create_app().routes}
