import json
import re
import xml.etree.ElementTree as ET
from pathlib import Path

import httpx
from unittest.mock import patch

import pytest
from httpx import Request, Response

from app.models import Channel, ModelProbe
from app.services import svg_check
from app.services.model_checks import KEEP_ARTIFACTS, run_probe
from tests.conftest import auth_header, create_tenant_account
from tests.test_billing_reliability import upstream

pytestmark = pytest.mark.asyncio
FIXTURES = Path(__file__).parent / "data"
# Drawings a model really produced (DeepSeek V4 flash and pro). The first two are for the plain sentence the probe used
# before "animated" was added to it (still images); the rest are for the sentence it sends now.
STILL = (FIXTURES / "pelican_flash.svg").read_text()
STILL_B = (FIXTURES / "pelican_pro.svg").read_text()
GOOD = (FIXTURES / "pelican_animated.svg").read_text()
OTHER = (FIXTURES / "pelican_animated_b.svg").read_text()
BIRD_FLIES_OFF = (FIXTURES / "pelican_bird_flies_off.svg").read_text()      # a transform animation replaced the bird's position
WHEELS_FLY_OFF = (FIXTURES / "pelican_wheels_fly_off.svg").read_text()      # both wheels leave the bicycle while they spin
SPOKES_FLY_OFF = (FIXTURES / "pelican_spokes_fly_off.svg").read_text()      # the tires stay but the spokes orbit the picture


def checks_of(svg):
    return {check["name"]: check for check in svg_check.score_svg(svg)}


def caps_of(svg):
    return {name[4:]: check["cap"] for name, check in checks_of(svg).items() if check.get("cap") is not None}


def lost(svg):
    """Names of the checks that did not earn full marks."""
    return {name for name, check in checks_of(svg).items() if check["max"] and not check["passed"]}


def without(svg, pattern):
    cleaned, count = re.subn(pattern, "", svg)
    assert count, pattern
    return cleaned


def around_bird(svg, transform):
    """The drawing with every element after the first bird comment moved by `transform`."""
    i = svg.index("鹈鹕")
    j = svg[:i].rfind("<!--")
    return svg[:j] + f'<g transform="{transform}">' + svg[j:].replace("</svg>", "</g></svg>")


def test_the_prompt_is_one_plain_sentence_asking_for_an_animation_and_nothing_else():
    assert svg_check.build_prompt() == "请生成一个动画 SVG：一只鹈鹕正在骑自行车"
    for hint in ("id", "wheel", "轮", "color", "颜色", "脚", "车架", "踏板"):
        assert hint not in svg_check.build_prompt().lower()


@pytest.mark.parametrize("svg", [GOOD, OTHER], ids=["flash-3", "flash-2"])
def test_real_animated_drawings_with_no_ids_are_understood_and_pass(svg):
    checks = svg_check.score_svg(svg)
    assert sum(check["max"] for check in checks) == 100
    assert svg_check.score(checks) >= 85 and svg_check.passed(checks), lost(svg)
    assert caps_of(svg) == {}
    assert set(svg_check.categories(checks)) == set(svg_check.CATEGORIES)
    by = {name: check["points"] for name, check in checks_of(svg).items()}
    assert by["two_wheels"] == 5 and by["frame"] >= 4 and by["sitting_on_it"] == 10 and by["wheels_turn"] >= 3.9


def test_a_still_image_cannot_pass_because_an_animation_was_asked_for():
    for svg in (STILL, STILL_B):
        checks = svg_check.score_svg(svg)
        assert caps_of(svg).get("not_animated") == 60 and svg_check.score(checks) <= 60 and not svg_check.passed(checks)
        assert sum(c["max"] for c in checks) == 100  # motion is part of the score for everyone, not only for drawings that move


def test_a_real_drawing_whose_bird_jumps_out_of_place_when_it_animates_is_caught():
    # DeepSeek V4 pro drew a bird inside a <g transform="translate(...)"> and then animated it with CSS transforms. A transform
    # animation REPLACES the transform attribute, so in a browser the bird jumps to the corner of the picture.
    assert caps_of(BIRD_FLIES_OFF).get("part_flies_off") == 50
    assert svg_check.score(svg_check.score_svg(BIRD_FLIES_OFF)) <= 50 and not svg_check.passed(svg_check.score_svg(BIRD_FLIES_OFF))


def test_a_real_drawing_whose_wheels_leave_the_bicycle_when_they_spin_is_caught():
    for svg in (WHEELS_FLY_OFF, SPOKES_FLY_OFF):
        checks = svg_check.score_svg(svg)
        assert caps_of(svg).get("wheel_flies_off") == 45 and svg_check.score(checks) <= 45 and not svg_check.passed(checks)
        assert "carried" in checks_of(svg)["wheels_turn"]["actual"]
    # The second drawing is the subtle one: its tires stay on the bicycle and only the spokes (an animated group whose CSS
    # pivots about the canvas centre) leave it. In Chromium a starburst of spokes crosses the sky while the bicycle rolls on.


def test_a_transform_animation_replaces_the_elements_own_transform():
    from app.services import svg_geometry as geo
    placed = ('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 300"><g transform="translate(200 150)">'
              '<circle r="30"/><animateTransform attributeName="transform" type="rotate" from="0" to="360" dur="1s" repeatCount="indefinite"/></g></svg>')
    root = ET.fromstring(placed)
    drawing = geo.analyze(root)
    motion = svg_check.Motion(root, placed, drawing)
    group = next(iter(motion.animated_elements()))
    assert motion.displacement(group, (200.0, 150.0)) > 150   # the circle's centre ends up far from where it is drawn
    kept = placed.replace('dur="1s"', 'dur="1s" additive="sum"').replace('from="0" to="360"', 'from="0" to="360"')
    root = ET.fromstring(kept)
    motion = svg_check.Motion(root, kept, geo.analyze(root))
    assert motion.displacement(next(iter(motion.animated_elements())), (200.0, 150.0)) < 1  # additive="sum" keeps it in place
    pivoted = placed.replace('from="0" to="360"', 'from="0 0 0" to="360 0 0"').replace('<g transform="translate(200 150)">', '<g>').replace('<circle r="30"/>', '<circle cx="200" cy="150" r="30"/>')
    root = ET.fromstring(pivoted)
    motion = svg_check.Motion(root, pivoted, geo.analyze(root))
    assert motion.displacement(next(iter(motion.animated_elements())), (200.0, 150.0)) > 150  # rotating about the corner swings it away


def test_every_logic_failure_puts_a_ceiling_on_the_score_whatever_else_is_drawn():
    cases = {
        "front wheel deleted": (without(without(STILL, r'<circle[^>]*cx="550"[^>]*cy="450"[^>]*/>'), r'<line[^>]*x1="550"[^>]*y1="370"[^>]*/>'), "no_bicycle", 30),
        "bird floating above the bike": (around_bird(STILL, "translate(0,-170)"), "not_riding", 50),
        "bird beside the bike": (around_bird(STILL, "translate(-330,0)"), "no_bird", 35),
        "frame deleted": (without(STILL, r'<line[^>]*stroke="#e74c3c"[^>]*/>'), "no_frame", 55),
        "legs deleted": (without(STILL, r'<(?:line|path)[^>]*stroke="#f4a460"[^>]*/>'), "legs_off", 65),
    }
    for name, (svg, cap, limit) in cases.items():
        checks = svg_check.score_svg(svg)
        assert caps_of(svg).get(cap) == limit or (cap == "legs_off" and svg_check.score(checks) <= 60), (name, caps_of(svg))
        assert svg_check.score(checks) <= limit and not svg_check.passed(checks), (name, svg_check.score(checks))


def test_a_cap_can_only_lower_the_score_and_the_raw_points_are_still_shown():
    broken = around_bird(STILL, "translate(0,-170)")
    checks = svg_check.score_svg(broken)
    raw = round(100 * sum(c["points"] for c in checks) / sum(c["max"] for c in checks))
    assert raw > svg_check.score(checks) == min(c["cap"] for c in checks if c.get("cap") is not None)
    cap = next(c for c in checks if c.get("cap") is not None)
    assert cap["max"] == 0 and cap["actual"]  # a reason, not points


def test_wheels_of_different_sizes_are_an_illogical_bicycle():
    uneven = re.sub(r'(<circle[^>]*cx="550"[^>]*cy="450"[^>]*r=")(\d+)', lambda m: m.group(1) + str(int(m.group(2)) // 2), STILL)
    assert caps_of(uneven).get("wheels_uneven") == 55 and svg_check.score(svg_check.score_svg(uneven)) <= 55


def test_a_wheel_in_the_sky_is_not_taken_for_a_wheel():
    sun = STILL.replace("</svg>", '<circle cx="700" cy="60" r="70" fill="#ffd700"/></svg>')
    wheels = svg_check.find_wheels(__import__("app.services.svg_geometry", fromlist=["x"]).analyze(ET.fromstring(sun)))
    assert len(wheels) == 2 and all(w.box.cy > 300 for w in wheels)


def test_colour_scenery_and_decoration_are_not_scored():
    plain = re.sub(r'(fill|stroke)="#[0-9a-fA-F]{6}"', r'\1="#777777"', GOOD)
    # Same drawing in grey: only the beak's colour-based detection may differ, never the bicycle or the riding.
    assert svg_check.score(svg_check.score_svg(plain)) >= svg_check.score(svg_check.score_svg(GOOD)) - 12


def test_a_drawing_that_moves_but_whose_legs_stand_still_loses_the_pedalling_points():
    from app.services import svg_geometry as geo
    full = checks_of(GOOD)
    assert full["legs_pedal"]["points"] == full["legs_pedal"]["max"] > 0
    root = ET.fromstring(GOOD)
    drawing = geo.analyze(root)
    parts = svg_check.Parts(drawing, svg_check.find_wheels(drawing))
    keep = {e for shape in parts.wheel_shapes for e in shape.chain}  # only what turns the wheels keeps its animation
    for node in list(root.iter()):
        if node in keep:
            continue
        for child in list(node):
            if geo.local(child.tag) in svg_check.ANIMATIONS:
                node.remove(child)
    by = {c["name"]: c for c in svg_check.score_svg(ET.tostring(root, encoding="unicode"))}
    assert by["legs_pedal"]["points"] == 0 and by["wheels_turn"]["points"] >= 3.9


def test_unsafe_or_broken_svg_is_flagged_not_trusted():
    scripted = GOOD.replace(">", "><script>alert(1)</script>", 1)
    assert "self_contained" in lost(scripted) and not svg_check.passed(svg_check.score_svg(scripted))
    assert "self_contained" in lost(GOOD.replace("<rect", "<rect onload=\"x()\"", 1))
    assert "self_contained" in lost(GOOD.replace("<rect", "<image href=\"https://evil.test/a.png\"/><rect", 1))
    entity = svg_check.score_svg('<!DOCTYPE svg [<!ENTITY a "aaaa">]>' + GOOD)
    assert svg_check.score(entity) == 0 and "DOCTYPE or ENTITY" in entity[0]["actual"]
    assert svg_check.score(svg_check.score_svg("<svg><g></svg>")) == 0


def test_replies_without_a_complete_svg_score_zero():
    for reply in ("I cannot draw.", "<svg viewBox='0 0 1 1'><circle", ""):
        checks = svg_check.score_svg(svg_check.extract_svg(reply))
        assert svg_check.score(checks) == 0 and not svg_check.passed(checks)


def test_an_empty_or_unrelated_svg_scores_almost_nothing():
    assert svg_check.score(svg_check.score_svg('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 300"></svg>')) <= 10
    assert svg_check.score(svg_check.score_svg('<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 400 300"><circle cx="200" cy="150" r="40"/></svg>')) <= 10


def test_transforms_and_paths_are_measured_not_guessed():
    from app.services import svg_geometry as geo
    assert geo.apply(geo.parse_transform("translate(10 20) scale(2)"), 1, 1) == (12, 22)
    x, y = geo.apply(geo.parse_transform("rotate(90 10 10)"), 20, 10)
    assert round(x) == 10 and round(y) == 20
    xs = [p[0] for p in geo.path_points("M10 10 l20 0 v30 H5 z")]
    assert (min(xs), max(xs)) == (5, 30)


def svg_reply(text):
    return lambda url, **kwargs: Response(200, json={"choices": [{"message": {"content": text}}]}, request=Request("POST", url))


async def run_manual(client, admin_token, channel, model, reply):
    with patch("app.providers.base._shared_http_client", return_value=upstream(svg_reply(reply))):
        return await client.post("/api/models/probe", json={"channel_id": channel.id, "model": model, "kind": "svg"},
                                 headers=auth_header(admin_token))


async def test_pelican_probe_runs_for_any_text_model_and_keeps_the_drawing(client, admin_token):
    channel = await Channel.create(name="any", provider="openai", models=["deepseek-v4-flash"], api_key="", base_url="https://any.test")
    captured = {}

    def respond(url, **kwargs):
        captured["prompt"] = kwargs["json"]["messages"][0]["content"]
        return Response(200, json={"choices": [{"message": {"content": GOOD}}]}, request=Request("POST", url))

    with patch("app.providers.base._shared_http_client", return_value=upstream(respond)):
        response = await client.post("/api/models/probe", json={"channel_id": channel.id, "model": "deepseek-v4-flash", "kind": "svg"},
                                     headers=auth_header(admin_token))
    body = response.json()
    assert response.status_code == 200 and body["kind"] == "svg" and body["score"] >= 85 and body["status"] == "passed"
    assert body["suite_version"] == "pelican-v5" and sum(check["max"] for check in body["checks"]) == 100 and body["has_artifact"] and "svg" not in body
    # Every model, every run, gets exactly the same single sentence.
    assert captured["prompt"] == "请生成一个动画 SVG：一只鹈鹕正在骑自行车"

    history = (await client.get(f"/api/models/probes?channel_id={channel.id}&model=deepseek-v4-flash&kind=svg",
                                headers=auth_header(admin_token))).json()
    assert history["items"][0]["has_artifact"] and "artifact" not in history["items"][0]
    artifact = await client.get(f"/api/models/probes/{body['id']}/artifact", headers=auth_header(admin_token))
    assert artifact.status_code == 200 and artifact.json()["svg"].startswith("<svg")


async def test_a_bad_drawing_needs_review_and_never_disables_the_channel(client, admin_token):
    channel = await Channel.create(name="weak", provider="openai", models=["qwen-max"], api_key="", base_url="https://weak.test")
    response = await run_manual(client, admin_token, channel, "qwen-max", "Sorry, I can only describe it in words.")
    assert response.json()["status"] == "review" and response.json()["score"] == 0
    assert not response.json()["has_artifact"]
    assert (await Channel.get(id=channel.id)).is_enabled
    missing = await client.get(f"/api/models/probes/{response.json()['id']}/artifact", headers=auth_header(admin_token))
    assert missing.status_code == 404


async def test_non_text_models_are_refused_and_tenants_cannot_read_drawings(client, admin_token):
    channel = await Channel.create(name="emb", provider="openai", models=["text-embedding-3-small", "gpt-4o"], api_key="", base_url="https://emb.test")
    refused = await client.post("/api/models/probe", json={"channel_id": channel.id, "model": "text-embedding-3-small", "kind": "svg"},
                                headers=auth_header(admin_token))
    assert refused.status_code == 422
    record = await ModelProbe.create(channel_id=channel.id, model="gpt-4o", actual_model="gpt-4o", kind="svg", status="passed",
                                     checks=[], actor_id=0, artifact=GOOD)
    _, _, headers = await create_tenant_account()
    assert (await client.get(f"/api/models/probes/{record.id}/artifact", headers=headers)).status_code == 403


async def test_only_the_latest_drawings_are_kept_but_scores_stay():
    channel = await Channel.create(name="many", provider="openai", models=["gpt-4o"], api_key="", base_url="https://many.test")
    runs = KEEP_ARTIFACTS + 3
    with patch("app.providers.base._shared_http_client", return_value=upstream(svg_reply(GOOD))):
        for _ in range(runs):
            await run_probe(channel, "gpt-4o", "svg", None, source="scheduled")
    rows = await ModelProbe.filter(channel_id=channel.id, kind="svg").order_by("id")
    assert len(rows) == runs and all(row.score is not None for row in rows)
    kept = [row.id for row in rows if row.artifact]
    assert len(kept) == KEEP_ARTIFACTS and kept == [row.id for row in rows[-KEEP_ARTIFACTS:]]


async def test_history_can_be_split_into_availability_and_degradation(client, admin_token):
    channel = await Channel.create(name="split", provider="openai", models=["gpt-4o"], api_key="", base_url="https://split.test")
    for kind in ("health", "capability", "svg", "health"):
        await ModelProbe.create(channel_id=channel.id, model="gpt-4o", actual_model="gpt-4o", kind=kind, status="passed",
                                checks=[], actor_id=0)
    headers = auth_header(admin_token)

    async def kinds(query):
        response = await client.get(f"/api/models/probes?channel_id={channel.id}&model=gpt-4o{query}", headers=headers)
        return sorted(item["kind"] for item in response.json()["items"])

    assert await kinds("&group=health") == ["health", "health"]
    assert await kinds("&group=degradation") == ["capability", "svg"]
    assert await kinds("&group=degradation&kind=svg") == ["svg"]
    assert await kinds("") == ["capability", "health", "health", "svg"]


def reply_with(content, finish="stop", reasoning_tokens=0, tokens=10):
    return lambda url, **kwargs: Response(200, json={
        "choices": [{"message": {"content": content, "reasoning_content": "thinking…"}, "finish_reason": finish}],
        "usage": {"completion_tokens": tokens, "completion_tokens_details": {"reasoning_tokens": reasoning_tokens}},
    }, request=Request("POST", url))


async def test_a_model_that_ran_out_of_tokens_while_thinking_is_inconclusive_not_degraded(client, admin_token):
    channel = await Channel.create(name="thinker", provider="openai", models=["deepseek-v4-flash"], api_key="", base_url="https://thinker.test")
    with patch("app.providers.base._shared_http_client", return_value=upstream(reply_with("", "length", 4096, 4096))):
        record = await run_probe(channel, "deepseek-v4-flash", "svg", None)
    assert record.status == "inconclusive" and record.score is None and not record.artifact
    [check] = record.checks
    assert check["name"] == "output_complete" and "4096 of them thinking" in check["actual"]


async def test_a_reply_without_a_drawing_says_what_it_was(client, admin_token):
    channel = await Channel.create(name="chatty", provider="openai", models=["qwen-max"], api_key="", base_url="https://chatty.test")
    with patch("app.providers.base._shared_http_client", return_value=upstream(reply_with("I would rather not draw today.", "stop"))):
        record = await run_probe(channel, "qwen-max", "svg", None)
    assert record.status == "review" and record.score == 0 and sum(check["max"] for check in record.checks) == 100
    assert "finish=stop" in record.checks[0]["actual"] and "I would rather not draw" in record.checks[0]["actual"]


def drawing_reply(url):
    return Response(200, json={"choices": [{"message": {"content": GOOD}, "finish_reason": "stop"}]}, request=Request("POST", url))


async def test_the_drawing_is_requested_with_thinking_off_and_says_so():
    channel = await Channel.create(name="quiet", provider="openai", models=["deepseek-v4-pro"], api_key="", base_url="https://quiet.test")
    seen = []

    def respond(url, **kwargs):
        seen.append(kwargs["json"])
        return drawing_reply(url)

    with patch("app.providers.base._shared_http_client", return_value=upstream(respond)):
        record = await run_probe(channel, "deepseek-v4-pro", "svg", None)
    assert len(seen) == 1 and seen[0]["thinking"] == {"type": "disabled"} and seen[0]["max_tokens"] == 16384
    mode = next(check for check in record.checks if check["name"] == "mode")
    assert mode["actual"] == "thinking disabled" and mode["max"] == 0
    assert sum(check["max"] for check in record.checks) == 100 and record.status == "passed"


async def test_an_upstream_that_rejects_the_thinking_field_gets_a_plain_request_with_room_to_think():
    channel = await Channel.create(name="strict", provider="openai", models=["gpt-5"], api_key="", base_url="https://strict.test")
    seen = []

    def respond(url, **kwargs):
        seen.append(kwargs["json"])
        if "thinking" in kwargs["json"]:
            return Response(400, json={"error": {"message": "Unrecognized request argument: thinking"}}, request=Request("POST", url))
        return drawing_reply(url)

    with patch("app.providers.base._shared_http_client", return_value=upstream(respond)):
        record = await run_probe(channel, "gpt-5", "svg", None)
    assert ["thinking" in body for body in seen] == [True, False]
    assert seen[1].get("max_completion_tokens") == 32768
    assert next(check for check in record.checks if check["name"] == "mode")["actual"] == "model default thinking"
    assert record.status == "passed"


async def test_a_ceiling_above_the_models_limit_is_lowered_step_by_step():
    channel = await Channel.create(name="limited", provider="openai", models=["qwen-max"], api_key="", base_url="https://limited.test")
    asked = []

    def respond(url, **kwargs):
        body = kwargs["json"]
        asked.append(("thinking" in body, body["max_tokens"]))
        if "thinking" in body or body["max_tokens"] > 8192:
            return Response(400, json={"error": {"message": "max_tokens must be <= 4096"}}, request=Request("POST", url))
        return drawing_reply(url)

    with patch("app.providers.base._shared_http_client", return_value=upstream(respond)):
        record = await run_probe(channel, "qwen-max", "svg", None)
    assert asked == [(True, 16384), (False, 32768), (False, 16384), (False, 8192)] and record.status == "passed"
    assert record.score >= 80


async def test_other_upstream_errors_are_not_retried_with_a_smaller_budget():
    channel = await Channel.create(name="broken", provider="openai", models=["qwen-max"], api_key="", base_url="https://broken.test")
    asked = []

    def respond(url, **kwargs):
        asked.append(kwargs["json"].get("max_tokens"))
        return Response(500, json={}, request=Request("POST", url))

    with patch("app.providers.base._shared_http_client", return_value=upstream(respond)):
        record = await run_probe(channel, "qwen-max", "svg", None)
    assert asked == [16384] and record.status == "unavailable" and record.error == "Upstream HTTP 500"


async def test_a_slow_drawing_that_times_out_is_inconclusive_not_unavailable():
    channel = await Channel.create(name="slow", provider="openai", models=["deepseek-v4-pro"], api_key="", base_url="https://slow.test")

    def respond(url, **kwargs):
        raise httpx.ReadTimeout("slow", request=Request("POST", url))

    with patch("app.providers.base._shared_http_client", return_value=upstream(respond)):
        record = await run_probe(channel, "deepseek-v4-pro", "svg", None)
    assert record.status == "inconclusive" and record.score is None and record.error == ""
    assert "no reply within" in record.checks[0]["actual"]


async def test_a_question_set_that_is_too_slow_is_inconclusive_not_unavailable():
    channel = await Channel.create(name="slowq", provider="openai", models=["deepseek-v4-pro"], api_key="", base_url="https://slowq.test")

    def respond(url, **kwargs):
        raise httpx.ReadTimeout("slow", request=Request("POST", url))

    with patch("app.providers.base._shared_http_client", return_value=upstream(respond)):
        record = await run_probe(channel, "deepseek-v4-pro", "capability", None)
    assert record.status == "inconclusive" and record.score is None and record.error == ""
    assert "did not finish in time" in record.checks[0]["actual"]


async def test_a_scorer_fault_is_inconclusive_and_never_reported_as_downtime():
    channel = await Channel.create(name="buggy", provider="openai", models=["qwen-max"], api_key="", base_url="https://buggy.test")
    with patch("app.providers.base._shared_http_client", return_value=upstream(lambda url, **kw: drawing_reply(url))), \
            patch("app.services.svg_check.score_svg", side_effect=RuntimeError("boom")):
        record = await run_probe(channel, "qwen-max", "svg", None)
    assert record.status == "inconclusive" and record.error == "" and record.artifact
    assert record.checks[0]["name"] == "scoring_error" and "RuntimeError" in record.checks[0]["actual"]
