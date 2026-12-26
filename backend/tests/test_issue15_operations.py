"""Alert channels, metrics state, management events, bulk prices and gradual recovery."""
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

from app.config import settings
from app.models import APIKey, Channel, ModelPrice, Tenant
from app.providers.registry import clear_channel_cache, resolve_candidates
from app.services import alerts, channel_health
from tests.conftest import auth_header


async def _save(client, admin_token, webhooks):
    response = await client.put("/api/settings/alerts", headers=auth_header(admin_token),
                                json={"enabled": True, "webhooks": webhooks})
    assert response.status_code == 200, response.text
    return response.json()["webhooks"]


async def test_slack_and_email_recipients_are_saved(client, admin_token):
    saved = await _save(client, admin_token, [
        {"type": "slack", "url": "https://hooks.slack.com/services/T0/B0/abcdefghijkl"},
        {"type": "email", "url": "ops@example.com, Owner@example.org"},
        {"type": "email", "url": "not-an-address"},
    ])
    assert [hook["type"] for hook in saved] == ["slack", "email"]
    assert saved[1]["url"] == "mailto:ops@example.com,Owner@example.org"
    stored = (await alerts.alert_config())["webhooks"]
    assert alerts.build_request(stored[0], "budget", "title", "body", {})[1] == {"text": "title\nbody"}
    again = await _save(client, admin_token, saved)
    assert [hook["url"] for hook in again] == [hook["url"] for hook in saved]


async def test_email_alert_uses_the_configured_server(client, admin_token, monkeypatch):
    await _save(client, admin_token, [{"type": "email", "url": "ops@example.com"}])
    hooks = (await alerts.alert_config())["webhooks"]
    assert (await alerts.deliver(hooks, "test", "t", "b", {}))[0]["error"] == "SMTP_HOST is not set"
    sent = []

    class Server:
        def __init__(self, host, port, timeout):
            sent.append((host, port))

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

        def starttls(self, context):
            sent.append("tls")

        def login(self, user, password):
            sent.append(user)

        def send_message(self, message):
            sent.append(message["To"])

    monkeypatch.setattr(settings, "SMTP_HOST", "smtp.example.com")
    monkeypatch.setattr(settings, "SMTP_USER", "alerts@example.com")
    with patch("smtplib.SMTP", Server):
        assert (await alerts.deliver(hooks, "test", "t", "b", {}))[0]["ok"]
    assert sent == [("smtp.example.com", 587), "tls", "alerts@example.com", "ops@example.com"]


async def test_expiring_keys_are_reported_once_a_day(client, admin_token):
    await _save(client, admin_token, [{"type": "generic", "url": "https://alerts.example.com/hook"}])
    tenant = await Tenant.create(name="expiry")
    now = datetime.now(timezone.utc)
    for name, expires in (("soon", now + timedelta(days=3)), ("later", now + timedelta(days=30)),
                          ("gone", now - timedelta(days=1))):
        await APIKey.create(tenant_id=tenant.id, name=name, key_hash=name, key_prefix=name, expires_at=expires)
    delivered = []

    async def record(hooks, event, title, text, data):
        delivered.append((event, data))
        return []

    with patch.object(alerts, "deliver", record):
        await alerts.expiring_keys()
        await alerts.expiring_keys()
        await alerts.drain_alerts()
    assert len(delivered) == 1 and delivered[0][0] == "key_expiry"
    assert [key["key"] for key in delivered[0][1]["keys"]] == ["soon"]


async def test_metrics_report_channel_state_queue_and_inflight(client, mock_redis):
    healthy = await Channel.create(name="up", provider="openai", base_url="https://a.example.com", api_key="k")
    broken = await Channel.create(name="down", provider="openai", base_url="https://b.example.com", api_key="k")
    await mock_redis.set(f"five:health:disabled:{broken.id}", "1")
    await mock_redis.set(f"five:ch_inflight:{healthy.id}", "3")
    text = (await client.get("/metrics")).text
    assert f'five_channel_state{{channel_id="{healthy.id}",channel_name="up"}} 1.0' in text
    assert f'five_channel_state{{channel_id="{broken.id}",channel_name="down"}} 0.0' in text
    assert "five_inflight_requests 3.0" in text and "five_billing_queue_depth 0.0" in text


async def test_management_events_are_listed_for_password_sessions_only(client, admin_token):
    admin = auth_header(admin_token)
    for index in range(3):
        await client.post("/api/model-prices", headers=admin, json={"model": f"m{index}", "prompt_price": 1})
    first = (await client.get("/api/management-events?size=2&action=price.", headers=admin)).json()
    assert first["total"] == 3 and len(first["items"]) == 2 and first["items"][0]["actor"] == "testadmin"
    rest = (await client.get(f"/api/management-events?before_id={first['items'][-1]['id']}&action=price.",
                             headers=admin)).json()
    assert len(rest["items"]) == 1
    token = await client.post("/api/tokens", headers=admin, json={"name": "script", "password": "testpass123"})
    assert token.status_code in (200, 201), token.text
    refused = await client.get("/api/management-events", headers=auth_header(token.json()["token"]))
    assert refused.status_code == 403


async def test_bulk_prices_upsert_and_export_round_trip(client, admin_token):
    admin = auth_header(admin_token)
    await ModelPrice.create(model="old", prompt_price=1, completion_price=2, is_active=False)
    body = {"items": [{"model": "old", "prompt_price": 3}, {"model": "new", "prompt_price": 4}]}
    first = await client.post("/api/model-prices/bulk", headers=admin, json=body)
    assert first.json() == {"created": 1, "updated": 1, "skipped": 0}, first.text
    old = await ModelPrice.get(model="old")
    assert (float(old.prompt_price), float(old.completion_price), old.is_active) == (3, 2, False)
    assert float((await ModelPrice.get(model="new")).cache_write_price) == 4
    exported = (await client.get("/api/model-prices/export", headers=admin)).json()
    again = await client.post("/api/model-prices/bulk", headers=admin, json={"items": exported})
    assert again.json() == {"created": 0, "updated": 0, "skipped": 2}, again.text
    duplicate = {"items": [{"model": "x"}, {"model": "x"}]}
    assert (await client.post("/api/model-prices/bulk", headers=admin, json=duplicate)).status_code == 422


async def test_recovered_channel_returns_gradually_and_relapses_at_once(client, mock_redis):
    first = await Channel.create(name="first", provider="openai", base_url="https://a.example.com",
                                 api_key="k", models=["m"], priority=10)
    await Channel.create(name="second", provider="openai", base_url="https://b.example.com",
                         api_key="k", models=["m"], priority=1)
    clear_channel_cache()
    await mock_redis.set(f"five:health:disabled:{first.id}", "1")
    await channel_health.record_success(first.id)
    assert (await channel_health.healthy_channels([first.id]))[first.id] == 1 / 6

    async def order(draw):
        with patch("app.providers.registry.random.random", return_value=draw):
            return [channel.name for channel, _ in await resolve_candidates("m")]

    assert await order(0.0) == ["first", "second"]
    assert await order(0.99) == ["second", "first"]  # held back, still a fallback

    for _ in range(channel_health.RECOVERY_SUCCESSES):
        await channel_health.record_success(first.id)
    assert await order(0.99) == ["first", "second"]

    await mock_redis.set(f"five:health:disabled:{first.id}", "1")
    await channel_health.record_success(first.id)
    await channel_health.record_failure(first.id)
    assert not await channel_health.is_channel_healthy(first.id)
    await channel_health.force_recover(first.id)
    assert (await channel_health.healthy_channels([first.id]))[first.id] == 1.0


async def test_rejected_requests_do_not_create_model_label_series():
    from prometheus_client import generate_latest
    from app.models import RequestLog
    from app.services.logging_service import _record_metrics

    _record_metrics(RequestLog(request_id="rejected-label", api_key_id=1, tenant_id=1,
                               model_requested="attacker-supplied-model", channel_id=None,
                               status_code=400, endpoint="/v1/chat/completions", latency_ms=2))
    text = generate_latest().decode()
    assert 'model="attacker-supplied-model"' not in text
    assert 'five_requests_total{channel="",endpoint="/v1/chat/completions",model="unknown"' in text

    _record_metrics(RequestLog(request_id="served-label", api_key_id=1, tenant_id=1,
                               model_requested="gpt-4o", model_actual="gpt-4o", channel_id=1,
                               channel_name="up", provider="openai", status_code=200,
                               endpoint="/v1/chat/completions", latency_ms=5))
    assert 'five_requests_total{channel="up",endpoint="/v1/chat/completions",model="gpt-4o"' in generate_latest().decode()
