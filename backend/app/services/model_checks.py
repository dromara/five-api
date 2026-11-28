"""Small synthetic probes. Scores describe these checks, never model identity."""
import asyncio
import logging
import secrets
import time
from decimal import Decimal

import httpx
from fastapi import HTTPException

from app.models import Channel, ModelProbe, User
from app.providers.registry import channel_for
from app.providers.openai_provider import OpenAIProvider
from app.providers.anthropic_provider import AnthropicProvider
from app.services import question_check, svg_check
from app.services.billing_quotes import pick_quote, price_rows, quote_cost, quote_names
from app.services.redaction import redact

logger = logging.getLogger(__name__)
SUITE_VERSION = "mvp-v1"
SUITE_VERSIONS = {"health": SUITE_VERSION, "capability": question_check.SUITE_VERSION, "svg": svg_check.SUITE_VERSION}
KEEP_ARTIFACTS = 24


def supports_capability(model: str) -> bool:
    # The question test needs only a plain text reply, so any text model can take it; callers already skip
    # embedding, audio, image and rerank models. (Before questions-v1 it was limited to GPT and Claude.)
    return True


def supports_svg(model: str) -> bool:
    # Any text model can be asked to draw; callers already skip embedding, audio, image and rerank models.
    return True


class Usage:
    """Token usage of every upstream request a probe made, in the gateway's OpenAI-style accounting."""

    def __init__(self):
        self.prompt = self.completion = self.cached = self.cache_write = self.reasoning = self.requests = 0

    def add(self, data: dict, anthropic: bool):
        usage = (data or {}).get("usage") or {}
        self.requests += 1
        if anthropic:
            # Anthropic's input_tokens leaves cached tokens out; add them back so prompt is the whole input.
            read, write = usage.get("cache_read_input_tokens") or 0, usage.get("cache_creation_input_tokens") or 0
            self.prompt += (usage.get("input_tokens") or 0) + read + write
            self.completion += usage.get("output_tokens") or 0
            self.cached += read
            self.cache_write += write
            return
        details = usage.get("prompt_tokens_details") or {}
        self.prompt += usage.get("prompt_tokens") or 0
        self.completion += usage.get("completion_tokens") or 0
        self.cached += details.get("cached_tokens") or usage.get("prompt_cache_hit_tokens") or 0
        self.reasoning += (usage.get("completion_tokens_details") or {}).get("reasoning_tokens") or 0

    def as_dict(self) -> dict:
        return {"requests": self.requests, "prompt": self.prompt, "completion": self.completion,
                "cached": self.cached, "cache_write": self.cache_write, "reasoning": self.reasoning}


async def estimate_cost(channel: Channel, model: str, actual: str, usage: Usage) -> Decimal | None:
    """The probe's usage at this channel's selling price; None when the model has no selling price."""
    if not usage.requests:
        return None
    names = quote_names(actual, model)
    try:
        quote = pick_quote(actual, names, await price_rows(names), channel)
        return quote_cost(quote, usage.prompt, usage.completion, usage.cached, usage.cache_write, 0)["cost"]
    except (HTTPException, ValueError):
        return None


def _text(data, anthropic):
    if anthropic:
        return "".join(block.get("text", "") for block in data.get("content", []) if block.get("type") == "text")
    message = (data.get("choices") or [{}])[0].get("message", {})
    return message.get("content") or ""


# Reasoning models (DeepSeek V4, o-series, thinking Claude) think before they draw. Measured on DeepSeek V4:
# thinking on, 130-180 seconds and 16,000+ tokens, more than half of the runs never finished a drawing;
# thinking off, 6-20 seconds and about 2,000 tokens, every run finished. So the drawing is requested with
# thinking off, which also makes runs comparable with each other. Each attempt only follows an HTTP 400 on
# the one before it: first an upstream that does not know the `thinking` field gets a plain request with
# room to think, then a ceiling above the model's own limit is lowered.
SVG_ATTEMPTS = ((16384, True), (32768, False), (16384, False), (8192, False), (4096, False))
# The question test asks for one short answer, but a model that ignores `thinking: disabled` may still think first.
# Some questions (a 9x9 sudoku, a logic grid) take a long working-out before the answer line. The ceiling costs nothing
# unless it is used, and cutting a model off mid-working scores it zero for an answer it never got to write.
QUESTION_ATTEMPTS = ((12288, True), (8192, False), (4096, False))
QUESTION_TIME_LIMIT = 540  # seconds for the whole set; see PROBE_LOCK_SECONDS
QUESTION_PARALLEL = 4  # questions in flight at once: 20 one after another would keep a slow model busy for minutes
THINKING_OFF = "thinking disabled"
THINKING_DEFAULT = "model default thinking"


async def _send_svg(provider, model, prompt, usage):
    """The reply and how it was requested."""
    for index, (budget, quiet) in enumerate(SVG_ATTEMPTS):
        try:
            data = await _send(provider, model, prompt, svg=True, budget=budget, quiet=quiet, usage=usage)
            return data, THINKING_OFF if quiet else THINKING_DEFAULT
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 400 or index == len(SVG_ATTEMPTS) - 1:
                raise


async def _gather(coroutines):
    """Run coroutines together, in order; the first failure cancels the rest and is raised as itself."""
    try:
        async with asyncio.TaskGroup() as group:
            tasks = [group.create_task(coroutine) for coroutine in coroutines]
    except ExceptionGroup as failure:
        raise failure.exceptions[0] from None
    return [task.result() for task in tasks]


async def _ask(provider, model, prompt, usage):
    """One short question. Falls back like the drawing does, and also when a thinking model used up the
    whole budget before it wrote an answer."""
    for index, (budget, quiet) in enumerate(QUESTION_ATTEMPTS):
        last = index == len(QUESTION_ATTEMPTS) - 1
        try:
            data = await _send(provider, model, prompt, budget=budget, quiet=quiet, usage=usage, question=True)
        except httpx.HTTPStatusError as exc:
            if exc.response.status_code != 400 or last:
                raise
            continue
        reason = _finish(data, provider.channel.provider == "anthropic")[0]
        if not last and reason in ("length", "max_tokens") and not _text(data, provider.channel.provider == "anthropic").strip():
            continue
        return data


async def _send(provider, model, prompt, *, health=False, svg=False, budget=0, quiet=False, usage=None,
                question=False):
    anthropic = provider.channel.provider == "anthropic"
    body = {"model": model, "messages": [{"role": "user", "content": prompt}], "stream": False}
    limit = budget or 1024
    if quiet:
        body["thinking"] = {"type": "disabled"}
    if anthropic:
        body["max_tokens"] = 64 if health else limit
    elif provider.apply_model_mapping(model).lower().startswith(("gpt-5", "gpt-6", "o1", "o3", "o4")):
        body["max_completion_tokens"] = 256 if health else limit
    else:
        body["max_tokens"] = 64 if health else limit
    # Drawing (and thinking first) takes far longer than a one-line answer; see PROBE_LOCK_SECONDS.
    async with asyncio.timeout(min(provider.channel.timeout, 240 if svg else 120 if question else 20)):
        if anthropic:
            data = await provider.send_anthropic_passthrough(body)
        else:
            data = await provider.send_request(body, "/v1/chat/completions")
    if usage is not None:
        usage.add(data, anthropic)
    return data


def _finish(data, anthropic):
    """Why the model stopped and how its output tokens were spent: (reason, output tokens, reasoning tokens)."""
    usage = data.get("usage") or {}
    if anthropic:
        return data.get("stop_reason") or "", usage.get("output_tokens") or 0, 0
    choice = (data.get("choices") or [{}])[0]
    details = usage.get("completion_tokens_details") or {}
    return choice.get("finish_reason") or "", usage.get("completion_tokens") or 0, details.get("reasoning_tokens") or 0


def _failure(exc):
    if isinstance(exc, httpx.HTTPStatusError):
        return f"Upstream HTTP {exc.response.status_code}"
    if isinstance(exc, (httpx.TimeoutException, TimeoutError)):
        return "Upstream timeout"
    if isinstance(exc, httpx.RequestError):
        return "Upstream connection unavailable"
    return type(exc).__name__


async def run_probe(channel: Channel, model: str, kind: str, actor: User | None, source="manual") -> ModelProbe:
    # A channel that serves both protocols is probed on OpenAI: every kind of check runs there, it is the most widely
    # implemented, and using one protocol every time keeps a channel's scores comparable from run to run.
    channel = channel_for(channel, "openai") or channel
    actual = (channel.model_mapping or {}).get(model, model)
    provider = AnthropicProvider(channel) if channel.provider == "anthropic" else OpenAIProvider(channel)
    checks = []
    failure = ""
    artifact = None
    inconclusive = False
    usage = Usage()
    started = time.monotonic()
    anthropic = channel.provider == "anthropic"
    try:
        await provider.select_key()
        if kind == "health":
            data = await _send(provider, model, "Reply with OK.", health=True, usage=usage)
            # A successful HTTP response must contain the native message shape.
            ok = isinstance(data.get("content" if anthropic else "choices"), list) and bool(
                data.get("content" if anthropic else "choices"))
            checks.append({"name": "inference", "passed": ok, "expected": "valid message response",
                           "actual": redact(_text(data, anthropic))[:160]})
        elif kind == "svg":
            data, mode = await _send_svg(provider, model, svg_check.build_prompt(), usage)
            text = _text(data, anthropic)
            artifact = svg_check.extract_svg(text)
            reason, produced, thinking = _finish(data, anthropic)
            if artifact is None and reason in ("length", "max_tokens"):
                # Not a bad drawing: the model ran out of room before it wrote one, so say that instead
                # of scoring it as if it had answered.
                inconclusive = True
                checks = [{"name": "output_complete", "passed": False, "expected": "an SVG before the token limit",
                           "actual": f"stopped at the output limit after {produced} tokens"
                                     + (f", {thinking} of them thinking" if thinking else "") + f"; no drawing written ({mode})"}]
            else:
                note = f"finish={reason or 'unknown'}, {len(text)} chars" + (f": {redact(text[:80])!r}" if text else "")
                try:
                    checks = svg_check.score_svg(artifact, note)
                except Exception as exc:  # a scorer fault says nothing about the channel; never report it as downtime
                    logger.exception("pelican scoring failed")
                    inconclusive = True
                    checks = [{"name": "scoring_error", "passed": False, "expected": "a scored drawing",
                               "actual": f"the scorer failed ({type(exc).__name__}); the drawing was kept"}]
                # Not scored: just says under which conditions this run was made, so runs stay comparable.
                checks.append({"name": "mode", "category": "follow", "passed": True, "points": 0, "max": 0,
                               "expected": "same request mode as other runs", "actual": mode})
            if artifact is not None and len(artifact) > svg_check.MAX_STORED_CHARS:
                artifact = None
        else:
            gate = asyncio.Semaphore(QUESTION_PARALLEL)

            async def answer(question):
                async with gate:
                    data = await _ask(provider, model, question.prompt, usage)
                text = _text(data, anthropic)
                credit = question.credit(text)
                return {"name": question.name, "category": question.category, "weight": question.weight,
                        "credit": round(credit, 2), "passed": credit >= 0.999, "expected": question.expected[:120],
                        "actual": redact(text.strip())[-160:]}

            async with asyncio.timeout(QUESTION_TIME_LIMIT):
                checks = await _gather([answer(question) for question in question_check.build()])
    except Exception as exc:
        if kind in ("svg", "capability") and isinstance(exc, (httpx.TimeoutException, TimeoutError)):
            # A model that takes minutes is slow, not down: availability is the health check's job.
            inconclusive = True
            what = ("an SVG", f"no reply within {min(channel.timeout, 240)} seconds (the channel timeout or the probe limit)") if kind == "svg" \
                else ("every question answered", "the question set did not finish in time (a slow channel or a slow model)")
            checks = [{"name": "output_complete", "passed": False, "expected": what[0], "actual": what[1]}]
        else:
            failure = _failure(exc)
    finally:
        await provider.close()
    if kind == "svg" and checks and not failure and not inconclusive:
        score = svg_check.score(checks)
    elif kind == "capability" and checks and not failure and not inconclusive:
        score = question_check.score(checks)
    else:
        score = None
    if failure:
        status = "unavailable"
    elif inconclusive:
        status = "inconclusive"
    elif kind == "health":
        status = "healthy" if checks[0]["passed"] else "unavailable"
    elif kind == "svg":
        status = "passed" if svg_check.passed(checks) else "review"
    else:
        status = "passed" if score >= question_check.PASS_SCORE else "review"
    cost = await estimate_cost(channel, model, actual, usage)
    record = await ModelProbe.create(
        channel_id=channel.id, model=model, actual_model=actual, kind=kind, status=status,
        suite_version=SUITE_VERSIONS[kind], latency_ms=round((time.monotonic()-started)*1000), score=score,
        checks=checks, error=failure, actor_id=actor.id if actor else 0, run_source=source, artifact=artifact,
        usage={**usage.as_dict(), "protocol": channel.provider}, cost=cost,
    )
    if kind == "svg":
        await prune_artifacts(channel.id, model)
    return record


async def prune_artifacts(channel_id: int, model: str):
    """Scores stay for the trend; the drawings of older runs are dropped to bound storage."""
    recent = await ModelProbe.filter(channel_id=channel_id, model=model, kind="svg").order_by("-id").limit(KEEP_ARTIFACTS).values_list("id", flat=True)
    if len(recent) == KEEP_ARTIFACTS:
        await ModelProbe.filter(channel_id=channel_id, model=model, kind="svg", id__lt=recent[-1], artifact__not_isnull=True).update(artifact=None)


PROBE_FIELDS = ("id", "channel_id", "model", "actual_model", "kind", "status", "suite_version", "run_source",
                "latency_ms", "score", "checks", "error", "created_at", "usage", "cost")


def probe_response(record, has_artifact: bool | None = None):
    # History pages load rows without the SVG body, so they pass `has_artifact` from a separate id query.
    if has_artifact is None:
        has_artifact = bool(record.artifact)
    return {field: getattr(record, field) for field in PROBE_FIELDS} | {
        "has_artifact": has_artifact, "usage": record.usage or {},
        "cost": float(record.cost) if record.cost is not None else None}
