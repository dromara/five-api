from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from httpx import Request, Response

from app.models import APIKey, Channel, ModelProbe, Tenant
from app.services.model_monitor import run_due_once
from app.services.settings_service import gateway_config, patch_gateway_config
from tests.conftest import auth_header, create_tenant_account
from tests.test_billing_reliability import upstream
from tests.test_model_hub import fixed_questions, synthetic_response

pytestmark = pytest.mark.asyncio


async def test_platform_key_creation_is_separate_from_customer_tenants(client, admin_token):
    customer, _, _ = await create_tenant_account()
    headers = auth_header(admin_token)
    created = await client.post("/api/keys", json={"name": "internal"}, headers=headers)
    assert created.status_code == 201 and created.json()["tenant_is_system"]
    platform = await Tenant.get(id=created.json()["tenant_id"])
    assert platform.is_system and platform.quota_total == -1
    assert created.json()["tenant_id"] != customer.id
    listed = await client.get("/api/tenants", headers=headers)
    assert all(row["id"] != platform.id for row in listed.json()["items"])
    assert (await client.post("/api/keys", json={"name": "impersonate", "tenant_id": customer.id}, headers=headers)).status_code == 422


async def test_only_the_availability_check_is_on_by_default(client, admin_token):
    response = await client.get("/api/models/check-settings", headers=auth_header(admin_token))
    assert response.json()["config"] == {"health_enabled": True, "health_interval_seconds": 900,
                                        "capability_enabled": False, "capability_interval_seconds": 86400,
                                        "svg_enabled": False, "svg_interval_seconds": 3600}


def reply(url, **kwargs):
    return Response(200, json=synthetic_response(kwargs["json"]), request=Request("POST", url))


async def test_by_default_the_scheduler_runs_availability_only_and_never_spends_on_degradation_checks():
    await Channel.create(name="scheduled", provider="openai", models=["gpt-4o"], api_key="", base_url="https://scheduled.test")
    with patch("app.providers.base._shared_http_client", return_value=upstream(reply)):
        assert await run_due_once() == 1
        assert await run_due_once() == 0
        # No process-local schedule cache is required to avoid duplicate probes.
        assert await run_due_once(now=datetime.now(timezone.utc) + timedelta(minutes=16)) == 1
    records = await ModelProbe.all()
    assert len(records) == 2 and {row.kind for row in records} == {"health"}
    assert all(row.run_source == "scheduled" and row.actor_id == 0 for row in records)


async def test_each_degradation_check_runs_only_after_it_is_switched_on_and_at_its_own_pace():
    await Channel.create(name="both", provider="openai", models=["qwen-max"], api_key="", base_url="https://both.test")
    await patch_gateway_config({"model_checks": {"degradation_v2": True, 
        "health_enabled": False, "capability_enabled": True, "capability_interval_seconds": 7200,
        "svg_enabled": True, "svg_interval_seconds": 3600}})
    now = datetime.now(timezone.utc)
    with patch("app.providers.base._shared_http_client", return_value=upstream(reply)), fixed_questions():
        assert await run_due_once() == 2                                           # both are due at first
        assert await run_due_once(now=now + timedelta(minutes=30)) == 0
        assert await run_due_once(now=now + timedelta(minutes=61)) == 1            # the drawing, hourly
        assert await run_due_once(now=now + timedelta(minutes=121)) == 2           # drawing again + questions, two-hourly
    kinds = sorted(row.kind for row in await ModelProbe.all())
    assert kinds == ["capability", "capability", "svg", "svg", "svg"]


async def test_the_question_test_runs_for_every_text_model_not_only_gpt_and_claude():
    await Channel.create(name="plain", provider="openai", models=["qwen-max", "deepseek-v4-flash"], api_key="", base_url="https://plain.test")
    await patch_gateway_config({"model_checks": {"degradation_v2": True, "health_enabled": False, "capability_enabled": True, "svg_enabled": False}})
    with patch("app.providers.base._shared_http_client", return_value=upstream(reply)), fixed_questions():
        assert await run_due_once() == 2
    rows = await ModelProbe.all()
    assert {(row.model, row.kind) for row in rows} == {("qwen-max", "capability"), ("deepseek-v4-flash", "capability")}
    assert all(row.score == 100 and row.suite_version == "questions-v3" for row in rows)


async def test_scheduler_skips_disabled_channels_and_non_text_models():
    await Channel.create(name="off", provider="openai", models=["gpt-4o"], api_key="", base_url="https://off.test", is_enabled=False)
    await Channel.create(name="other", provider="openai", models=["deepseek-v4-flash", "text-embedding-3-small"], api_key="", base_url="https://other.test")
    await patch_gateway_config({"model_checks": {"degradation_v2": True, "capability_enabled": True, "svg_enabled": True}})
    with patch("app.providers.base._shared_http_client", return_value=upstream(reply)), fixed_questions():
        assert await run_due_once() == 3
    assert {(row.model, row.kind) for row in await ModelProbe.all()} == {
        ("deepseek-v4-flash", "health"), ("deepseek-v4-flash", "capability"), ("deepseek-v4-flash", "svg")}


async def test_recent_probe_cost_is_summed_by_kind_in_the_settings_response(client, admin_token):
    channel = await Channel.create(name="spend", provider="openai", models=["gpt-4o"], api_key="", base_url="https://spend.test")
    for kind, cost in (("svg", "0.004"), ("svg", "0.006"), ("capability", "0.001"), ("health", None)):
        await ModelProbe.create(channel_id=channel.id, model="gpt-4o", actual_model="gpt-4o", kind=kind, status="passed",
                                checks=[], actor_id=0, cost=cost)
    old = await ModelProbe.create(channel_id=channel.id, model="gpt-4o", actual_model="gpt-4o", kind="svg", status="passed",
                                  checks=[], actor_id=0, cost="9")
    await ModelProbe.filter(id=old.id).update(created_at=datetime.now(timezone.utc) - timedelta(hours=30))
    summary = (await client.get("/api/models/check-settings", headers=auth_header(admin_token))).json()["cost_24h"]
    assert summary["runs"] == 4 and summary["cost"] == 0.011
    assert summary["by_kind"]["svg"] == {"runs": 2, "cost": 0.01} and summary["by_kind"]["health"]["cost"] == 0


async def test_scheduler_can_be_disabled_without_changing_other_settings(client, admin_token):
    before = await gateway_config()
    headers = auth_header(admin_token)
    response = await client.put("/api/models/check-settings", json={
        "health_enabled": False, "health_interval_seconds": 1200,
        "capability_enabled": False, "capability_interval_seconds": 43200,
    }, headers=headers)
    assert response.status_code == 200
    after = await gateway_config()
    assert after["log_retention_days"] == before["log_retention_days"]
    assert after["routing_strategy"] == before["routing_strategy"]
    assert await run_due_once() == 0


async def test_tenant_cannot_read_or_change_schedule(client):
    _, _, headers = await create_tenant_account()
    assert (await client.get("/api/models/check-settings", headers=headers)).status_code == 403
    assert (await client.put("/api/models/check-settings", json={}, headers=headers)).status_code == 403


async def test_pelican_probe_can_be_scheduled_on_its_own(client, admin_token):
    headers = auth_header(admin_token)
    await Channel.create(name="solo", provider="openai", models=["qwen-max"], api_key="", base_url="https://solo.test")
    saved = await client.put("/api/models/check-settings", json={
        "health_enabled": False, "capability_enabled": False, "svg_enabled": True, "svg_interval_seconds": 7200,
    }, headers=headers)
    assert saved.status_code == 200 and saved.json()["config"]["svg_interval_seconds"] == 7200
    http = upstream(lambda url, **kwargs: Response(200, json=synthetic_response(kwargs["json"]), request=Request("POST", url)))
    with patch("app.providers.base._shared_http_client", return_value=http):
        assert await run_due_once() == 1
        assert await run_due_once(now=datetime.now(timezone.utc) + timedelta(minutes=119)) == 0
        assert await run_due_once(now=datetime.now(timezone.utc) + timedelta(minutes=121)) == 1
    assert {row.kind for row in await ModelProbe.all()} == {"svg"}


async def test_pelican_interval_cannot_be_shorter_than_thirty_minutes(client, admin_token):
    response = await client.put("/api/models/check-settings", json={"svg_interval_seconds": 600},
                                headers=auth_header(admin_token))
    assert response.status_code == 422


async def test_a_degradation_check_left_on_by_an_older_version_does_not_start_spending_until_the_settings_are_saved(client, admin_token):
    from app.models import SystemSetting
    channel = await Channel.create(name="legacy", provider="openai", models=["qwen-max"], api_key="", base_url="https://legacy.test")
    # What a 0.7.0 database holds after someone saved the settings page: the question check explicitly on.
    await SystemSetting.update_or_create(key="gateway", defaults={"value": {"model_checks": {
        "health_enabled": False, "capability_enabled": True, "capability_interval_seconds": 43200}}})
    from app.services.settings_service import clear_settings_cache
    clear_settings_cache()
    headers = auth_header(admin_token)
    shown = (await client.get("/api/models/check-settings", headers=headers)).json()["config"]
    assert shown["capability_enabled"] is False and shown["capability_interval_seconds"] == 43200  # the pace is kept
    assert "degradation_v2" not in shown
    with patch("app.providers.base._shared_http_client", return_value=upstream(reply)), fixed_questions():
        assert await run_due_once() == 0
        # Saving the settings page is the administrator confirming; the choice then holds.
        saved = await client.put("/api/models/check-settings", json={**shown, "capability_enabled": True}, headers=headers)
        assert saved.status_code == 200 and saved.json()["config"]["capability_enabled"] is True
        assert await run_due_once() == 1
    assert (await ModelProbe.get()).kind == "capability"
