"""Demo data for README screenshots, produced by the real gateway on an isolated database.

Start a second backend on :5012 against a throwaway MySQL database and Redis db 7 (never the dev ones):

    docker compose exec mysql mysql -uroot -proot_password -e "CREATE DATABASE five_demo; GRANT ALL ON five_demo.* TO 'five'@'%'"
    export MYSQL_DATABASE=five_demo REDIS_URL=redis://127.0.0.1:6379/7 SECRETS_FILE=/tmp/five_demo/secrets.json \
           SECRET_KEY=<32+ random chars> ENCRYPTION_KEY=<other 32+ random chars> ALLOW_INSECURE_UPSTREAMS=true
    cd backend && ../.venv/bin/aerich upgrade && ../.venv/bin/uvicorn app.main:app --port 5012 &
    ../.venv/bin/python -m scripts.demo_seed seed     # about 6 minutes; "clean" removes what it created

Accounts, channels, prices and keys go through the management API. About 330 requests go through
/v1/chat/completions and /v1/messages (streaming and not, cache hits, audit bodies, fake secrets) to a
local fake upstream, so logs, billing, cache figures and model probes come from the product itself.
Only the 29-day trend (usage_daily rows scaled from today's traffic), log timestamps and the AI review
verdicts are written directly. Logins: admin / FIVE_DEMO_ADMIN_PASSWORD, tenants / FIVE_DEMO_TENANT_PASSWORD
(demo defaults below). Refuses to run unless the database name contains "demo" and Redis is not db 0.
"""
import asyncio
from uuid import uuid4
import hashlib
import json
import math
import os
import random
import re
import sys
import threading
import time
import uuid
from datetime import date, timedelta
from decimal import Decimal
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import httpx
from tortoise import Tortoise
from tortoise.functions import Sum

from app.config import TORTOISE_ORM, settings
from app.models import (APIKey, Channel, ManagementEvent, ModelPrice, ModelProbe, RequestLog, Settlement,
                        Tenant, UsageDaily, User)
from app.services.auth import hash_password

BASE = os.environ.get("FIVE_DEMO_BASE", "http://127.0.0.1:5012")
UPSTREAM_PORT = int(os.environ.get("FIVE_DEMO_UPSTREAM_PORT", "5013"))
def _required(name: str) -> str:
    # No default on purpose: demo logins must never be a password committed to the repository.
    value = os.environ.get(name)
    if not value:
        raise SystemExit(f"Set {name} (12+ characters, three character classes) for the demo logins.")
    return value


ADMIN_PASSWORD = _required("FIVE_DEMO_ADMIN_PASSWORD")
TENANT_PASSWORD = _required("FIVE_DEMO_TENANT_PASSWORD")
HISTORY_DAYS = 29
# Previous days are scaled up per tenant from today's real traffic (a short real run under-represents them).
HISTORY_WEIGHT = {"rd-team": 1.0, "data-team": 6.0, "acme": 10.0, "globex": 12.0}
TOTALS = {"rd-team": 50, "data-team": 5, "acme": 15, "globex": 5}  # USD budget shown per tenant

PRICES = [  # USD per 1M tokens: prompt, completion, cached, cache write
    ("deepseek-v4-flash", 0.20, 0.40, 0.02, None),
    ("deepseek-v4-pro", 0.60, 1.80, 0.06, None),
    ("claude-sonnet-4", 3.00, 15.00, 0.30, 3.75),
    ("claude-haiku-4-5", 1.00, 5.00, 0.10, 1.25),
    ("gpt-4o-mini", 0.15, 0.60, 0.075, None),
]
CHANNELS = [  # name, provider, upstream path prefix, shown URL, models, multiplier, priority
    ("DeepSeek 官方", "openai", "ds-openai", "https://api.deepseek.com", ["deepseek-v4-flash", "deepseek-v4-pro"], 1.0, 10),
    ("Claude 中转", "anthropic", "claude-relay", "https://claude-relay.example.com",
     ["claude-sonnet-4", "claude-haiku-4-5"], 1.1, 5),
    ("OpenAI 中转", "openai", "openai-relay", "https://openai-relay.example.com", ["gpt-4o-mini"], 1.0, 5),
]
FAKE_AWS = "AKIAIOSFODNN7EXAMPLE"  # the example key from AWS documentation
FAKE_GITHUB = "ghp_" + "DemoDemoDemoDemoDemoDemoDemoDemo0000"
TENANTS = [
    dict(username="rd-team", description="研发部：Claude Code、Codex 团队账号", rpm=300, tpm=4_000_000, conc=20,
         models=[], ip="10.20.3", keys=[
             dict(name="claude-code-zhao", proto="anthropic", ctx=60_000, sessions=10, turns=(4, 9), audit=True,
                  models={"claude-sonnet-4": 5, "deepseek-v4-flash": 2, "claude-haiku-4-5": 2}),
             dict(name="claude-code-qian", proto="anthropic", ctx=45_000, sessions=7, turns=(3, 8), audit=True,
                  models={"claude-sonnet-4": 4, "deepseek-v4-pro": 2}),
             dict(name="codex-sun", proto="openai", ctx=30_000, sessions=6, turns=(3, 7), audit=True, secrets=True,
                  models={"deepseek-v4-pro": 3, "gpt-4o-mini": 2}),
             dict(name="ci-review-bot", proto="openai", ctx=12_000, sessions=14, turns=(1, 2), quota=20,
                  models={"deepseek-v4-flash": 1}),
         ]),
    dict(username="data-team", description="数据组：ETL 与报表 Agent", rpm=120, tpm=1_000_000, conc=10,
         models=["deepseek-v4-flash", "deepseek-v4-pro"], ip="10.20.8", keys=[
             dict(name="notebook-etl", proto="openai", ctx=8_000, sessions=12, turns=(1, 3),
                  models={"deepseek-v4-flash": 1}),
             dict(name="report-agent", proto="anthropic", ctx=20_000, sessions=6, turns=(2, 5), quota=60,
                  models={"deepseek-v4-flash": 2, "deepseek-v4-pro": 1}),
         ]),
    dict(username="acme", description="客户 Acme：线上应用", rpm=200, tpm=1_000_000, conc=10,
         models=["gpt-4o-mini", "claude-haiku-4-5", "deepseek-v4-flash"], ip="203.0.113", keys=[
             dict(name="prod-app", proto="openai", ctx=3_000, sessions=26, turns=(1, 2), stream=0.7, audit=True,
                  models={"gpt-4o-mini": 3, "deepseek-v4-flash": 1}),
             dict(name="support-bot", proto="anthropic", ctx=6_000, sessions=12, turns=(2, 4),
                  models={"claude-haiku-4-5": 1}),
             dict(name="staging-app", proto="openai", ctx=2_000, sessions=7, turns=(1, 2), quota=5,
                  models={"deepseek-v4-flash": 1}),
         ]),
    dict(username="globex", description="客户 Globex：网页对话与批量摘要", rpm=60, tpm=500_000, conc=5,
         models=["gpt-4o-mini", "deepseek-v4-flash"], ip="198.51.100", keys=[
             dict(name="web-chat", proto="openai", ctx=4_000, sessions=18, turns=(1, 3), stream=0.9,
                  models={"gpt-4o-mini": 1}),
             dict(name="batch-summarizer", proto="openai", ctx=15_000, sessions=9, turns=(1, 1),
                  models={"deepseek-v4-flash": 1}),
         ]),
]
ASKS = [
    "帮我看一下 flush_loop 的重试逻辑，有没有可能重复入库？",
    "给 UserRepository 补一组单元测试，覆盖空结果和并发更新。",
    "把这段 SQL 改成走联合索引的写法，并解释执行计划的变化。",
    "Review this diff for race conditions and missing error handling.",
    "这个接口偶发 502，帮我从日志里找可能的原因。",
    "把下面的函数拆成两个，保持对外行为不变。",
    "Explain why the cache hit rate dropped after the last deploy.",
    "为这个模块写一段迁移说明，列出兼容边界。",
    "总结一下这批工单的共同问题，按优先级列出。",
    "用 pandas 重写这段清洗逻辑，注意时区。",
]
REPLIES = [
    "我看了一下相关代码，问题出在重试之前没有先做幂等校验。建议先按 request_id 去重，再决定是否重新入库，"
    "这样即使进程在写库后、确认前退出，也只会记一次。下面是修改后的片段和对应的测试用例。",
    "这里有两处可以改进：第一，把 I/O 和纯计算分开，便于单测；第二，异常要带上下文再抛出，"
    "否则线上只能看到一个空的 KeyError。我已经把改动按文件列在下面。",
    "Here is a minimal fix: guard the shared counter with a lock, and make the retry path idempotent. "
    "I also added a regression test that reproduces the failure with two concurrent callers.",
    "执行计划显示走了全表扫描，原因是过滤条件里对列做了函数运算。改成范围查询后可以命中联合索引，"
    "预计扫描行数从百万级降到千级。",
]
OK_REPLIES = ["OK"]


# ---------------------------------------------------------------- fake upstream

_seen_prefixes: set[str] = set()
_lock = threading.Lock()


def _flatten(content) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "".join(part.get("text", "") for part in content if isinstance(part, dict))
    return ""


class Upstream(BaseHTTPRequestHandler):
    """OpenAI chat and Anthropic messages, streaming or not, with cache-aware usage."""

    def log_message(self, *_):
        pass

    def _send_json(self, status, payload):
        data = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        self._send_json(200, {"object": "list", "data": [{"id": "demo-model", "object": "model"}]})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))))
        parts = self.path.strip("/").split("/", 1)
        prefix, route = parts[0], "/" + (parts[1] if len(parts) > 1 else "")
        anthropic = route.endswith("/messages")
        system = _flatten(body.get("system")) if anthropic else ""
        texts = [_flatten(m.get("content")) for m in body.get("messages", [])]
        if not anthropic:
            system = "".join(t for m, t in zip(body.get("messages", []), texts) if m.get("role") == "system")
        chars = len(system) + sum(len(t) for t in texts)
        prompt = texts[-1] if texts else ""
        if prefix == "ds-openai" and random.random() < 0.02:
            return self._send_json(500, {"error": {"message": "upstream overloaded, please retry", "type": "server_error"}})
        time.sleep(random.uniform(0.15, 0.9) * (1.6 if "pro" in str(body.get("model")) else 1))
        # Synthetic capability checks need exact answers.
        nonce = re.search(r"FIVE_[a-z0-9]+", prompt)
        nums = re.search(r"(\d+) \* (\d+) \+ (\d+)", prompt)
        tool = None
        if body.get("tools") and nums:
            a, b, c = map(int, nums.groups())
            tool = {"answer": a * b + c}
            text = ""
        elif nonce and "JSON object" in prompt and nums:
            a, b, c = map(int, nums.groups())
            text = json.dumps({"answer": a * b + c, "marker": nonce.group()})
        elif nonce:
            text = nonce.group()
        elif prompt.strip() == "Reply with OK.":
            text = "OK"
        else:
            text = " ".join(random.choice(REPLIES) for _ in range(random.randint(1, 3)))
        total_prompt = max(8, chars // 4)
        out_tokens = max(2, len(text) // 3) if text else 14
        fingerprint = hashlib.sha1((system + (texts[0] if texts else ""))[:4000].encode()).hexdigest()
        with _lock:
            seen = fingerprint in _seen_prefixes
            _seen_prefixes.add(fingerprint)
        cacheable = total_prompt > 1024
        cached = int(total_prompt * 0.8) if cacheable and seen else 0
        written = int(total_prompt * 0.8) if cacheable and not seen and anthropic else 0
        stream = bool(body.get("stream"))
        if anthropic:
            usage = {"input_tokens": total_prompt - cached - written, "cache_read_input_tokens": cached,
                     "cache_creation_input_tokens": written, "output_tokens": out_tokens}
            content = ([{"type": "tool_use", "id": "toolu_demo", "name": "report_result", "input": tool}] if tool
                       else [{"type": "text", "text": text}])
            if stream:
                return self._anthropic_stream(body, text, usage)
            return self._send_json(200, {"id": "msg_" + uuid.uuid4().hex[:20], "type": "message", "role": "assistant",
                                         "model": body.get("model"), "content": content,
                                         "stop_reason": "tool_use" if tool else "end_turn", "usage": usage})
        usage = {"prompt_tokens": total_prompt, "completion_tokens": out_tokens,
                 "total_tokens": total_prompt + out_tokens, "prompt_tokens_details": {"cached_tokens": cached}}
        message = {"role": "assistant", "content": text or None}
        if tool:
            message["tool_calls"] = [{"id": "call_demo", "type": "function",
                                      "function": {"name": "report_result", "arguments": json.dumps(tool)}}]
        if stream:
            return self._openai_stream(body, text, usage)
        self._send_json(200, {"id": "chatcmpl-" + uuid.uuid4().hex[:20], "object": "chat.completion",
                              "model": body.get("model"), "usage": usage,
                              "choices": [{"index": 0, "message": message,
                                           "finish_reason": "tool_calls" if tool else "stop"}]})

    def _stream_headers(self):
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-cache")
        self.end_headers()

    def _emit(self, data: str):
        self.wfile.write(data.encode())
        self.wfile.flush()
        time.sleep(0.004)

    def _openai_stream(self, body, text, usage):
        self._stream_headers()
        cid = "chatcmpl-" + uuid.uuid4().hex[:20]
        base = {"id": cid, "object": "chat.completion.chunk", "model": body.get("model")}
        for word in re.findall(r"\S+\s*", text):
            self._emit("data: " + json.dumps({**base, "choices": [{"index": 0, "delta": {"content": word}}]}) + "\n\n")
        self._emit("data: " + json.dumps({**base, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}) + "\n\n")
        self._emit("data: " + json.dumps({**base, "choices": [], "usage": usage}) + "\n\n")
        self._emit("data: [DONE]\n\n")

    def _anthropic_stream(self, body, text, usage):
        self._stream_headers()

        def event(name, payload):
            self._emit(f"event: {name}\ndata: {json.dumps(payload)}\n\n")

        start = {**usage, "output_tokens": 1}
        event("message_start", {"type": "message_start", "message": {
            "id": "msg_" + uuid.uuid4().hex[:20], "type": "message", "role": "assistant",
            "model": body.get("model"), "content": [], "usage": start}})
        event("content_block_start", {"type": "content_block_start", "index": 0,
                                      "content_block": {"type": "text", "text": ""}})
        for word in re.findall(r"\S+\s*", text):
            event("content_block_delta", {"type": "content_block_delta", "index": 0,
                                          "delta": {"type": "text_delta", "text": word}})
        event("content_block_stop", {"type": "content_block_stop", "index": 0})
        event("message_delta", {"type": "message_delta", "delta": {"stop_reason": "end_turn"},
                                "usage": {"output_tokens": usage["output_tokens"]}})
        event("message_stop", {"type": "message_stop"})


def start_upstream() -> ThreadingHTTPServer:
    server = ThreadingHTTPServer(("127.0.0.1", UPSTREAM_PORT), Upstream)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


# ---------------------------------------------------------------- traffic

def code_context(seed: str, chars: int) -> str:
    rng = random.Random(seed)
    lines = []
    size = 0
    while size < chars:
        name = rng.choice(["handler", "service", "repo", "worker", "client"]) + "_" + str(rng.randint(1, 999))
        line = (f"def {name}(ctx, payload, retries={rng.randint(1, 5)}):  # {rng.choice(['billing', 'quota', 'audit', 'routing'])}\n"
                f"    result = ctx.{rng.choice(['fetch', 'store', 'check', 'emit'])}(payload['id'], timeout={rng.randint(1, 30)})\n"
                f"    return result if result else None\n")
        lines.append(line)
        size += len(line)
    return "".join(lines)


def conversation(key: dict, session: int, turns: int, secrets_turn: bool):
    """Yield the growing message list for each turn; the prefix stays identical so the upstream caches it."""
    system = ("You are a careful coding agent working inside the user's repository. "
              "Repository context follows.\n" + code_context(f"{key['name']}-sys", key["ctx"]))
    messages = []
    for turn in range(turns):
        ask = random.choice(ASKS)
        if secrets_turn and session == 0 and turn == 0:
            ask = ("部署脚本报权限错误，我的环境变量如下，帮我看看哪里配错了：\n"
                   f"AWS_ACCESS_KEY_ID={FAKE_AWS}\nGITHUB_TOKEN={FAKE_GITHUB}\n"
                   "-----BEGIN RSA " + "PRIVATE KEY-----\nMIIDemoDemoDemoDemo\n-----END RSA " + "PRIVATE KEY-----")
        elif secrets_turn and session == 1 and turn == 0:
            ask = f"用 gh 登录失败了，我用的是 {FAKE_GITHUB}，帮我排查。"
        snippet = code_context(f"{key['name']}-{session}-{turn}", random.randint(500, 4000))
        messages.append({"role": "user", "content": f"{ask}\n\n```python\n{snippet}```"})
        yield system, list(messages)
        messages.append({"role": "assistant", "content": random.choice(REPLIES)})


async def run_session(client, tenant, key, raw, session, results):
    models = list(key["models"])
    model = random.choices(models, [key["models"][m] for m in models])[0]
    turns = random.randint(*key.get("turns", (1, 1)))
    session_id = uuid.uuid4().hex
    stream = random.random() < key.get("stream", 0.5)
    ip = f"{tenant['ip']}.{random.randint(10, 200)}"
    for system, messages in conversation(key, session, turns, key.get("secrets", False)):
        headers = {"X-Forwarded-For": ip, "x-session-id": session_id}
        if key["proto"] == "anthropic":
            path = "/v1/messages"
            headers.update({"x-api-key": raw, "anthropic-version": "2023-06-01"})
            body = {"model": model, "max_tokens": 1024, "stream": stream, "messages": messages,
                    "system": [{"type": "text", "text": system}],
                    "metadata": {"user_id": f"user_demo_account__session_{session_id}"}}
        else:
            path = "/v1/chat/completions"
            headers["Authorization"] = "Bearer " + raw
            body = {"model": model, "stream": stream, "max_tokens": 1024,
                    "messages": [{"role": "system", "content": system}] + messages}
            if stream:
                body["stream_options"] = {"include_usage": True}
        try:
            response = await client.post(path, headers=headers, json=body)
            results.append(response.status_code)
        except httpx.HTTPError:
            results.append(0)
        await asyncio.sleep(random.uniform(0.1, 0.5))


async def run_traffic(client, raw_keys, results, workers=6):
    """Shuffled sessions through a small worker pool, so every key and model shows up all through the logs."""
    queue = [(tenant, key, session) for tenant in TENANTS for key in tenant["keys"] for session in range(key["sessions"])]
    # Long sessions first, short ones last: the newest log rows then mix keys, models and protocols.
    queue.sort(key=lambda task: task[1].get("turns", (1, 1))[1] + random.uniform(0, 6))

    async def worker():
        while queue:
            tenant, key, session = queue.pop()
            await run_session(client, tenant, key, raw_keys[key["name"]], session, results)

    await asyncio.gather(*[worker() for _ in range(workers)])


# ---------------------------------------------------------------- seed

def guard():
    if "demo" not in settings.MYSQL_DATABASE or settings.REDIS_URL.rstrip("/").endswith("/0"):
        sys.exit("Refusing to run: use an isolated database (name contains 'demo') and Redis db other than 0.")


async def api_login(client, username, password):
    response = await client.post("/api/login", json={"username": username, "password": password})
    response.raise_for_status()
    return {"Authorization": "Bearer " + response.json()["access_token"]}


async def seed():
    guard()
    await Tortoise.init(config=TORTOISE_ORM)
    server = start_upstream()
    random.seed(20261128)
    async with httpx.AsyncClient(base_url=BASE, timeout=120, trust_env=False) as client:
        admin = await User.get(username="admin")
        admin.hashed_password = hash_password(ADMIN_PASSWORD)
        admin.must_change_password = False
        await admin.save()
        platform = await api_login(client, "admin", ADMIN_PASSWORD)
        for path in ("/api/security/inference-audit", "/api/security/secret-scan"):
            (await client.put(path, headers=platform, json={"enabled": True})).raise_for_status()
        for model, prompt, completion, cached, write in PRICES:
            body = {"model": model, "prompt_price": prompt, "completion_price": completion, "cached_price": cached}
            if write is not None:
                body["cache_write_price"] = write
            (await client.post("/api/model-prices", headers=platform, json=body)).raise_for_status()
        channel_ids = {}
        for name, provider, prefix, _, models, multiplier, priority in CHANNELS:
            created = await client.post("/api/channels", headers=platform, json={
                "name": name, "provider": provider, "base_url": f"http://127.0.0.1:{UPSTREAM_PORT}/{prefix}",
                "api_key": "sk-demo-" + uuid4().hex, "models": models, "price_multiplier": multiplier,
                "priority": priority, "weight": 1, "max_retries": 1,
                **({"other_base_url": f"http://127.0.0.1:{UPSTREAM_PORT}/ds-anthropic"} if prefix == "ds-openai" else {})})
            created.raise_for_status()
            channel_ids[name] = created.json()["id"]

        raw_keys, key_rows = {}, {}
        for tenant in TENANTS:
            created = await client.post("/api/tenants", headers=platform, json={
                "username": tenant["username"], "description": tenant["description"], "quota_total": 1000,
                "allowed_models": tenant["models"], "rpm_limit": tenant["rpm"], "tpm_limit": tenant["tpm"],
                "concurrent_limit": tenant["conc"]})
            created.raise_for_status()
            tenant["id"] = created.json()["id"]
            temporary = created.json()["temporary_password"]
            headers = await api_login(client, tenant["username"], temporary)
            changed = await client.put("/api/password", headers=headers,
                                       json={"old_password": temporary, "new_password": TENANT_PASSWORD})
            changed.raise_for_status()
            headers = {"Authorization": "Bearer " + changed.json()["access_token"]}
            for key in tenant["keys"]:
                made = await client.post("/api/keys", headers=headers, json={
                    "name": key["name"], "quota_total": key.get("quota", -1), "allowed_models": list(key["models"])})
                made.raise_for_status()
                raw_keys[key["name"]] = made.json()["key"]
                key_rows[key["name"]] = made.json()["id"]
                policy = "on" if key.get("audit") else "off"
                await APIKey.filter(id=made.json()["id"]).update(audit_policy=policy)

        results: list[int] = []
        await run_traffic(client, raw_keys, results)
        print(f"traffic: {len(results)} requests, {sum(1 for r in results if r == 200)} ok")
        for _ in range(120):  # the spend queue flushes about every half second
            if await RequestLog.all().count() >= sum(1 for r in results if r):
                break
            await asyncio.sleep(0.5)
        await asyncio.sleep(2)

        await spread_logs()
        await history(key_rows)
        await totals(client, platform)
        await probes(client, platform, channel_ids)
        await verdicts()
        for name, _, _, shown, *_ in CHANNELS:  # show public-looking addresses once all traffic is done
            await Channel.filter(name=name).update(base_url=shown)
        await Channel.filter(name="DeepSeek 官方").update(other_base_url="https://api.deepseek.com/anthropic")
    server.shutdown()
    await Tortoise.close_connections()
    print("seed done")


async def spread_logs():
    """The run takes minutes; stretch it over the earlier hours of today. The logs page sorts by id, so times
    follow id order; sessions interleave a few at a time and last tens of minutes."""
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    window = max(30, int((now - now.replace(hour=0, minute=0, second=0, microsecond=0)).total_seconds() // 60) - 10)
    logs = await RequestLog.all().order_by("id")
    rng = random.Random(11)
    start = now - timedelta(minutes=window)
    count = max(1, len(logs) - 1)
    for index, log in enumerate(logs):
        moment = start + timedelta(seconds=window * 60 * (index / count) + rng.uniform(-6, 6))
        await RequestLog.filter(id=log.id).update(created_at=min(moment, now - timedelta(seconds=30)))
    print(f"logs spread over {window} minutes")


async def history(key_rows):
    """Scale today's real per-key, per-model rows into the previous 29 days, with a weekday pattern."""
    today = date.today()
    rows = await UsageDaily.filter(day=today)
    owner = {key["name"]: tenant["username"] for tenant in TENANTS for key in tenant["keys"]}
    rng = random.Random(7)
    created = 0
    for back in range(1, HISTORY_DAYS + 1):
        day = today - timedelta(days=back)
        weekend = 0.3 if day.weekday() >= 5 else 1.0
        trend = 0.6 + 0.4 * (1 - back / HISTORY_DAYS)  # usage grew over the month
        for row in rows:
            factor = weekend * trend * rng.uniform(0.6, 1.5) * HISTORY_WEIGHT[owner[row.api_key_name]]
            requests = max(1, round(row.request_count * factor))
            scale = requests / max(1, row.request_count) * rng.uniform(0.92, 1.08)
            await UsageDaily.create(
                day=day, api_key_id=row.api_key_id, api_key_name=row.api_key_name, tenant_id=row.tenant_id,
                model=row.model, channel_id=row.channel_id, channel_name=row.channel_name,
                request_count=requests, error_count=1 if rng.random() < 0.15 else 0,
                prompt_tokens=int(row.prompt_tokens * scale), completion_tokens=int(row.completion_tokens * scale),
                total_tokens=int(row.total_tokens * scale), cached_tokens=int(row.cached_tokens * scale),
                cache_write_tokens=int(row.cache_write_tokens * scale),
                cache_savings=(row.cache_savings * Decimal(str(scale))).quantize(Decimal("0.000001")),
                cost=(row.cost * Decimal(str(scale))).quantize(Decimal("0.000001")))
            created += 1
    print(f"history: {created} usage_daily rows")


async def totals(client, platform):
    """Make used figures match usage_daily, then size each tenant's total so the usage looks realistic."""
    for tenant in TENANTS:
        keys = await APIKey.filter(tenant_id=tenant["id"])
        tenant_total = Decimal(0)
        for key in keys:
            spent = (await UsageDaily.filter(api_key_id=key.id).annotate(s=Sum("cost")).values("s"))[0]["s"] or 0
            await APIKey.filter(id=key.id).update(quota_used=spent)
            tenant_total += Decimal(str(spent))
        await Tenant.filter(id=tenant["id"]).update(quota_used=tenant_total)
        total = max(TOTALS[tenant["username"]], math.ceil(float(tenant_total) * 1.1))
        done = await client.put(f"/api/tenants/{tenant['id']}/quota", headers=platform, json={
            "quota_total": f"{total:.6f}", "reason": "demo budget", "operation_id": str(uuid.uuid4())})
        done.raise_for_status()
    print("tenant totals set")


async def probes(client, platform, channel_ids):
    calls = []
    for name, provider, _, _, models, *_ in CHANNELS:
        for model in models:
            calls.append((channel_ids[name], model, "health"))
    for index, (channel_id, model, kind) in enumerate(calls):
        if index and index % 6 == 0:
            await asyncio.sleep(62)  # the probe endpoint allows 6 calls a minute per admin
        response = await client.post("/api/models/probe", headers=platform,
                                     json={"channel_id": channel_id, "model": model, "kind": kind})
        if response.status_code != 200:
            print("probe failed", model, kind, response.status_code)
    print(f"probes: {len(calls)} runs")
    (await client.put("/api/models/check-settings", headers=platform, json={
        "health_enabled": True, "health_interval_seconds": 900, "capability_enabled": True,
        "capability_interval_seconds": 86400, "svg_enabled": True, "svg_interval_seconds": 21600})).raise_for_status()
    await quality_runs(channel_ids)


async def quality_runs(channel_ids):
    """Model-quality history for the screenshots. The fake upstream cannot draw or solve, so these rows are written
    directly: the drawings are real SVG files scored by the real scorer, the question results are scripted."""
    import random
    from datetime import datetime, timedelta, timezone
    from decimal import Decimal
    from pathlib import Path
    from app.services import question_check, svg_check
    drawings = sorted((Path(__file__).resolve().parent.parent / "tests" / "data").glob("pelican_animated*.svg"))
    rng = random.Random(7)
    plan = {"deepseek-v4-flash": (0.78, 0), "deepseek-v4-pro": (0.92, 1)}
    channel_id = channel_ids["DeepSeek 官方"]
    now = datetime.now(timezone.utc)
    for model, (skill, offset) in plan.items():
        for run in range(8):
            when = now - timedelta(hours=6 * (7 - run))
            svg = drawings[(run + offset) % len(drawings)].read_text()
            checks = svg_check.score_svg(svg)
            score = svg_check.score(checks)
            record = await ModelProbe.create(
                channel_id=channel_id, model=model, actual_model=model, kind="svg", status="passed" if svg_check.passed(checks) else "review",
                suite_version=svg_check.SUITE_VERSION, latency_ms=rng.randint(26000, 61000), score=score, checks=checks, actor_id=0,
                run_source="scheduled", artifact=svg, cost=Decimal("0.004") + Decimal(rng.randint(0, 900)) / Decimal(100000),
                usage={"prompt_tokens": 38, "completion_tokens": rng.randint(3500, 7200), "protocol": "openai"})
            await ModelProbe.filter(id=record.id).update(created_at=when)
            questions = question_check.build(random.Random(run * 3 + offset))
            results = []
            for question in questions:
                credit = 1.0 if rng.random() < skill - 0.12 * (question.weight - 2) / 2 else rng.choice([0.0, 0.0, 0.5])
                results.append({"name": question.name, "category": question.category, "weight": question.weight, "credit": credit,
                                "passed": credit >= 0.999, "expected": question.expected[:120], "actual": "…"})
            total = question_check.score(results)
            record = await ModelProbe.create(
                channel_id=channel_id, model=model, actual_model=model, kind="capability",
                status="passed" if total >= question_check.PASS_SCORE else "review", suite_version=question_check.SUITE_VERSION,
                latency_ms=rng.randint(60000, 150000), score=total, checks=results, actor_id=0, run_source="scheduled",
                cost=Decimal("0.011") + Decimal(rng.randint(0, 400)) / Decimal(100000),
                usage={"prompt_tokens": 5200, "completion_tokens": rng.randint(14000, 30000), "protocol": "openai"})
            await ModelProbe.filter(id=record.id).update(created_at=when + timedelta(minutes=20))
    print("quality runs written")


async def verdicts():
    """AI review needs a reviewing model; write plausible verdicts for the saved audit bodies."""
    flagged = await RequestLog.filter(has_audit=True, security_hit__not="").all()
    audited = await RequestLog.filter(has_audit=True).order_by("id")
    for index, log in enumerate(audited):
        if index % 3 == 0:
            await RequestLog.filter(id=log.id).update(ai_review="clear")
    print(f"audit rows: {len(audited)}, with scanner hits: {len(flagged)}")


# ---------------------------------------------------------------- clean

async def clean():
    guard()
    await Tortoise.init(config=TORTOISE_ORM)
    tenants = await Tenant.filter(name__in=[t["username"] for t in TENANTS])
    tenant_ids = [t.id for t in tenants]
    key_ids = list(await APIKey.filter(tenant_id__in=tenant_ids).values_list("id", flat=True))
    await RequestLog.filter(api_key_id__in=key_ids).delete()
    await UsageDaily.filter(api_key_id__in=key_ids).delete()
    await Settlement.filter(api_key_id__in=key_ids).delete()
    await APIKey.filter(id__in=key_ids).delete()
    await User.filter(tenant_id__in=tenant_ids).delete()
    await ManagementEvent.filter(tenant_id__in=tenant_ids).delete()
    await Tenant.filter(id__in=tenant_ids).delete()
    channels = await Channel.filter(name__in=[c[0] for c in CHANNELS])
    await ModelProbe.filter(channel_id__in=[c.id for c in channels]).delete()
    await Channel.filter(id__in=[c.id for c in channels]).delete()
    await ModelPrice.filter(model__in=[p[0] for p in PRICES]).delete()
    await ManagementEvent.all().delete()  # the guard above guarantees this is the isolated demo database
    await Tortoise.close_connections()
    print("clean done")


if __name__ == "__main__":
    command = sys.argv[1] if len(sys.argv) > 1 else ""
    if command not in ("seed", "clean"):
        sys.exit("usage: python -m scripts.demo_seed seed|clean")
    asyncio.run(seed() if command == "seed" else clean())
