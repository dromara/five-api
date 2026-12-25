"""The console logs in with an HttpOnly cookie; scripts keep using Bearer tokens."""
from app.models import ManagementToken

CONSOLE = {"X-Five-Console": "1"}


async def _login(client, **headers):
    return await client.post("/api/login", json={"username": "testadmin", "password": "testpass123"}, headers=headers)


async def test_console_login_sets_an_httponly_cookie(client, admin):
    response = await _login(client, **CONSOLE)
    cookie = response.headers["set-cookie"].lower()
    assert all(part in cookie for part in ("five_session=", "httponly", "samesite=strict", "path=/api"))
    assert "secure" not in cookie
    assert (await client.get("/api/me")).json()["username"] == "testadmin"


async def test_cookie_is_secure_when_the_browser_used_https(client, admin):
    response = await _login(client, Origin="https://gateway.example.com", **CONSOLE)
    assert "secure" in response.headers["set-cookie"].lower()


async def test_scripts_get_a_token_and_no_cookie(client, admin):
    response = await _login(client)
    assert response.json()["access_token"] and "set-cookie" not in response.headers
    assert (await client.get("/api/me")).status_code == 401


async def test_cookie_writes_need_the_console_header(client, admin):
    await _login(client, **CONSOLE)
    body = {"old_password": "testpass123", "new_password": "another-pass-123"}
    assert (await client.put("/api/password", json=body)).status_code == 403
    changed = await client.put("/api/password", json=body, headers=CONSOLE)
    assert changed.status_code == 200 and "five_session=" in changed.headers["set-cookie"]
    assert (await client.get("/api/me")).status_code == 200


async def test_logout_clears_the_cookie(client, admin):
    await _login(client, **CONSOLE)
    assert (await client.post("/api/logout")).status_code == 204
    assert (await client.get("/api/me")).status_code == 200  # ignored without the console header
    assert (await client.post("/api/logout", headers=CONSOLE)).status_code == 204
    assert (await client.get("/api/me")).status_code == 401


async def test_cookie_never_carries_a_management_token(client, admin):
    client.cookies.set("five_session", "fmk_not-a-session")
    assert (await client.get("/api/me")).status_code == 401
    assert await ManagementToken.all().count() == 0
