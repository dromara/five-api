"""Readiness fails closed when MySQL or Redis cannot be reached."""
from unittest.mock import AsyncMock

from tortoise import connections


async def test_healthz_and_readyz_are_ok_when_both_dependencies_answer(client, mock_redis):
    for path in ("/healthz", "/readyz"):
        response = await client.get(path)
        assert response.status_code == 200
        assert response.json() == {"status": "ok", "mysql": "ok", "redis": "ok"}
    assert (await client.get("/livez")).json() == {"status": "ok"}


async def test_healthz_is_503_when_redis_is_down(client, mock_redis, monkeypatch):
    monkeypatch.setattr(mock_redis, "ping", AsyncMock(side_effect=ConnectionError("redis down")))
    for path in ("/healthz", "/readyz"):
        response = await client.get(path)
        assert response.status_code == 503
        assert response.json()["redis"] == "error"
        assert response.json()["mysql"] == "ok"
    assert (await client.get("/livez")).status_code == 200


async def test_healthz_is_503_when_mysql_is_down(client, mock_redis, monkeypatch):
    monkeypatch.setattr(connections.get("default"), "execute_query",
                        AsyncMock(side_effect=ConnectionError("mysql down")))
    for path in ("/healthz", "/readyz"):
        response = await client.get(path)
        assert response.status_code == 503
        assert response.json()["mysql"] == "error"
        assert response.json()["redis"] == "ok"
    assert (await client.get("/livez")).status_code == 200
