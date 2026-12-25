

async def test_concurrent_guesses_cannot_all_pass_the_limit(client, admin, mock_redis):
    import asyncio
    responses = await asyncio.gather(*[
        client.post("/api/login", json={"username": "admin", "password": "wrong-password"}) for _ in range(25)])
    assert sum(r.status_code == 401 for r in responses) == 10
    assert sum(r.status_code == 429 for r in responses) == 15
