"""JWT, CORS and Content-Type checks that pin the current gateway policy."""
import base64
import json
from datetime import datetime, timedelta, timezone

import jwt
import pytest

from app.config import settings
from app.services.auth import create_access_token
from tests.conftest import auth_header


def _b64(data: dict) -> str:
    raw = json.dumps(data, separators=(",", ":")).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def _claims(admin_id: int) -> dict:
    return {
        "sub": str(admin_id),
        "aud": "five-api-management",
        "exp": int((datetime.now(timezone.utc) + timedelta(minutes=5)).timestamp()),
        "ver": 0,
    }


async def test_alg_none_and_wrong_algorithm_are_rejected(client, admin):
    none = f"{_b64({'alg': 'none', 'typ': 'JWT'})}.{_b64(_claims(admin.id))}."
    other = jwt.encode(_claims(admin.id), settings.SECRET_KEY + settings.SECRET_KEY, algorithm="HS512")
    for token in (none, other, "not-a-jwt", "a.b", ""):
        response = await client.get("/api/me", headers=auth_header(token) if token else {})
        assert response.status_code == 401


async def test_wrong_secret_and_missing_audience_are_rejected(client, admin):
    forged = jwt.encode(_claims(admin.id), "another-secret-key-that-is-long-enough", algorithm="HS256")
    no_aud = jwt.encode({"sub": str(admin.id), "exp": _claims(admin.id)["exp"]},
                        settings.SECRET_KEY, algorithm="HS256")
    for token in (forged, no_aud):
        assert (await client.get("/api/me", headers=auth_header(token))).status_code == 401


async def test_oversized_authorization_header_is_rejected(client):
    response = await client.get("/api/me", headers={"Authorization": "Bearer " + ("a" * 16000)})
    assert response.status_code == 401


async def test_valid_token_still_works(client, admin_token):
    assert (await client.get("/api/me", headers=auth_header(admin_token))).status_code == 200
    assert create_access_token({"sub": "1"})


@pytest.mark.parametrize("content_type", ["text/plain", "application/xml", ""])
async def test_login_rejects_a_non_json_content_type(client, content_type):
    headers = {"content-type": content_type} if content_type else {}
    response = await client.post("/api/login", content=b'{"username":"a","password":"b"}', headers=headers)
    assert response.status_code in {415, 422}


async def test_cors_preflight_follows_the_current_open_policy(client):
    response = await client.options("/api/login", headers={
        "Origin": "https://console.example",
        "Access-Control-Request-Method": "POST",
        "Access-Control-Request-Headers": "content-type,authorization",
    })
    assert response.status_code in {200, 204}
    assert response.headers["access-control-allow-origin"] == "*"
    assert "POST" in response.headers["access-control-allow-methods"]
    assert "access-control-allow-credentials" not in {k.lower() for k in response.headers}
