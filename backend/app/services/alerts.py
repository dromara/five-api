"""Alert webhooks for Feishu, DingTalk, WeCom and plain JSON receivers.

Events fire from the request path, so every check stays cheap when alerts are
off and delivery runs in background tasks. Redis SET NX keeps one message per
event subject until the dedupe window passes.
"""

import asyncio
import base64
import hashlib
import hmac
import logging
import re
import smtplib
import ssl
import time
import uuid
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from urllib.parse import quote_plus, urlsplit

import httpx

from app import dependencies
from app.config import settings
from app.models import APIKey, Channel, SystemSetting
from app.services.budget_usage import budget_usages
from app.utils.secrets import decrypt_secret, encrypt_secret

logger = logging.getLogger(__name__)

ALERTS_KEY = "alerts"
# "email" keeps its recipients where the others keep their URL, as mailto:a@b.com,c@d.com.
WEBHOOK_TYPES = ("feishu", "dingtalk", "wecom", "slack", "email", "generic")
EVENTS = ("budget", "channel", "errors", "key_expiry")
KEY_EXPIRY_DAYS = 7
EMAIL_ADDRESS = re.compile(r"[^@\s,;<>]+@[^@\s,;<>]+")
MAX_WEBHOOKS = 10
BUDGET_DEDUPE = 12 * 3600
CHANNEL_DEDUPE = 300
ERROR_DEDUPE = 600
_CACHE_TTL = 2.0
_cache: tuple[float, dict] | None = None
_tasks: set[asyncio.Task] = set()


def default_config() -> dict:
    return {
        "enabled": False,
        "webhooks": [],
        "events": {event: True for event in EVENTS},
        "budget_threshold": 0.9,
        "error_threshold": 0.5,
        "error_min_requests": 20,
    }


def _number(value, default: float, low: float, high: float) -> float:
    try:
        return min(max(float(value), low), high)
    except (TypeError, ValueError):
        return default


def _normalize(value) -> dict:
    raw = value if isinstance(value, dict) else {}
    defaults = default_config()
    events = raw.get("events") if isinstance(raw.get("events"), dict) else {}
    hooks = []
    for hook in (raw.get("webhooks") if isinstance(raw.get("webhooks"), list) else [])[:MAX_WEBHOOKS]:
        if not isinstance(hook, dict) or hook.get("type") not in WEBHOOK_TYPES or not hook.get("url"):
            continue
        hooks.append({
            "id": str(hook.get("id") or uuid.uuid4().hex[:8])[:16],
            "name": " ".join(str(hook.get("name") or "").split())[:64] or hook["type"],
            "type": hook["type"],
            "url": str(hook["url"]),
            "secret": str(hook.get("secret") or ""),
        })
    return {
        "enabled": bool(raw.get("enabled", defaults["enabled"])),
        "webhooks": hooks,
        "events": {event: bool(events.get(event, True)) for event in EVENTS},
        "budget_threshold": round(_number(raw.get("budget_threshold"), 0.9, 0.1, 1.0), 2),
        "error_threshold": round(_number(raw.get("error_threshold"), 0.5, 0.05, 1.0), 2),
        "error_min_requests": int(_number(raw.get("error_min_requests"), 20, 1, 10000)),
    }


async def alert_config() -> dict:
    global _cache
    now = time.monotonic()
    if _cache is not None and now - _cache[0] < _CACHE_TTL:
        return _cache[1]
    row = await SystemSetting.get_or_none(key=ALERTS_KEY)
    config = _normalize(row.value if row is not None else None)
    _cache = (now, config)
    return config


def clear_alert_cache() -> None:
    global _cache
    _cache = None


def mask_url(encrypted: str) -> str:
    plain = decrypt_secret(encrypted)
    if plain.startswith("mailto:"):
        return plain  # recipients are not a credential, and the operator needs to see them
    parts = urlsplit(plain)
    tail = plain[-4:] if len(plain) > 12 else ""
    return f"{parts.scheme}://{parts.netloc}/••••{tail}" if parts.netloc else "••••"


def public_config(config: dict) -> dict:
    return {
        **config,
        "webhooks": [
            {
                "id": hook["id"], "name": hook["name"], "type": hook["type"],
                "url": mask_url(hook["url"]), "has_secret": bool(hook["secret"]),
            }
            for hook in config["webhooks"]
        ],
    }


async def save_config(body: dict) -> dict:
    """Webhooks sent back with their masked URL or an empty secret keep the stored values."""
    current = {hook["id"]: hook for hook in (await alert_config())["webhooks"]}
    hooks = []
    for hook in body.get("webhooks") or []:
        stored = current.get(str(hook.get("id") or ""))
        url = str(hook.get("url") or "").strip()
        if stored is not None and (not url or url == mask_url(stored["url"])):
            encrypted_url = stored["url"]
        elif hook.get("type") == "email" and (recipients := email_recipients(url)):
            encrypted_url = encrypt_secret("mailto:" + ",".join(recipients))
        elif hook.get("type") != "email" and url.startswith(("https://", "http://")):
            encrypted_url = encrypt_secret(url)
        else:
            continue
        secret = str(hook.get("secret") or "").strip()
        if secret:
            encrypted_secret = encrypt_secret(secret)
        elif stored is not None and not hook.get("clear_secret"):
            encrypted_secret = stored["secret"]
        else:
            encrypted_secret = ""
        hooks.append({**hook, "url": encrypted_url, "secret": encrypted_secret})
    config = _normalize({**body, "webhooks": hooks})
    row = await SystemSetting.get_or_none(key=ALERTS_KEY)
    if row is None:
        await SystemSetting.create(key=ALERTS_KEY, value=config)
    else:
        row.value = config
        await row.save()
    clear_alert_cache()
    return config


def email_recipients(value: str) -> list[str]:
    """Addresses from "a@b.com, c@d.com", with or without mailto:. Anything malformed rejects the list."""
    parts = [part for part in re.split(r"[\s,;]+", value.removeprefix("mailto:")) if part]
    return parts if parts and all(EMAIL_ADDRESS.fullmatch(part) for part in parts) else []


def _send_mail(recipients: list[str], subject: str, text: str) -> None:
    message = EmailMessage()
    message["Subject"] = subject
    message["From"] = settings.SMTP_FROM or settings.SMTP_USER
    message["To"] = ", ".join(recipients)
    message.set_content(text)
    factory = smtplib.SMTP_SSL if settings.SMTP_SECURITY == "ssl" else smtplib.SMTP
    with factory(settings.SMTP_HOST, settings.SMTP_PORT, timeout=10) as server:
        if settings.SMTP_SECURITY == "starttls":
            server.starttls(context=ssl.create_default_context())
        if settings.SMTP_USER:
            server.login(settings.SMTP_USER, settings.SMTP_PASSWORD)
        server.send_message(message)


async def _email(hook: dict, title: str, text: str) -> dict:
    from app.services.redaction import redact
    error = ""
    if not settings.SMTP_HOST:
        error = "SMTP_HOST is not set"
    else:
        try:
            recipients = email_recipients(decrypt_secret(hook["url"]))
            await asyncio.to_thread(_send_mail, recipients, redact(title), redact(text))
        except Exception as exc:
            error = type(exc).__name__
    return {"id": hook["id"], "name": hook["name"], "ok": not error, "error": error}


def build_request(hook: dict, event: str, title: str, text: str, data: dict) -> tuple[str, dict]:
    from app.services.redaction import redact
    title, text, data = redact(title), redact(text), redact(data)
    url = decrypt_secret(hook["url"])
    secret = decrypt_secret(hook["secret"]) if hook["secret"] else ""
    content = f"{title}\n{text}"
    if hook["type"] == "feishu":
        payload: dict = {"msg_type": "text", "content": {"text": content}}
        if secret:
            timestamp = str(int(time.time()))
            digest = hmac.new(f"{timestamp}\n{secret}".encode(), b"", hashlib.sha256).digest()
            payload.update(timestamp=timestamp, sign=base64.b64encode(digest).decode())
        return url, payload
    if hook["type"] == "dingtalk":
        if secret:
            timestamp = str(int(time.time() * 1000))
            digest = hmac.new(secret.encode(), f"{timestamp}\n{secret}".encode(), hashlib.sha256).digest()
            sign = quote_plus(base64.b64encode(digest).decode())
            url += ("&" if "?" in url else "?") + f"timestamp={timestamp}&sign={sign}"
        return url, {"msgtype": "text", "text": {"content": content}}
    if hook["type"] == "slack":
        return url, {"text": content}
    if hook["type"] == "wecom":
        return url, {"msgtype": "text", "text": {"content": content}}
    return url, {
        "event": event,
        "title": title,
        "text": text,
        "data": data,
        "timestamp": datetime.now(timezone.utc).isoformat(),
    }


async def _post(client: httpx.AsyncClient, hook: dict, event: str, title: str, text: str, data: dict) -> dict:
    """IM bots answer HTTP 200 with an error code in the body, so both are checked."""
    if hook["type"] == "email":
        return await _email(hook, title, text)
    try:
        url, payload = build_request(hook, event, title, text, data)
        resp = await client.post(url, json=payload)
        error = ""
        try:
            body = resp.json()
        except ValueError:
            body = {}
        if isinstance(body, dict):
            code = body.get("code", body.get("errcode", body.get("StatusCode", 0)))
            if code not in (0, None):
                error = str(body.get("msg") or body.get("errmsg") or code)[:200]
        if resp.status_code >= 400 and not error:
            error = f"HTTP {resp.status_code}"
        return {"id": hook["id"], "name": hook["name"], "ok": not error, "error": error}
    except Exception as exc:
        return {"id": hook["id"], "name": hook["name"], "ok": False, "error": type(exc).__name__}


async def deliver(hooks: list[dict], event: str, title: str, text: str, data: dict) -> list[dict]:
    async with httpx.AsyncClient(timeout=5.0) as client:
        results = await asyncio.gather(*(_post(client, hook, event, title, text, data) for hook in hooks))
    for result in results:
        if not result["ok"]:
            logger.warning("alert webhook %s failed: %s", result["name"], result["error"])
    return list(results)


def _active(config: dict, event: str) -> bool:
    return bool(config["enabled"] and config["webhooks"] and config["events"].get(event))


async def notify(event: str, subject: str, title: str, text: str, data: dict, dedupe_seconds: int) -> bool:
    config = await alert_config()
    if not _active(config, event):
        return False
    redis = await dependencies.get_redis()
    if not await redis.set(f"five:alert:{event}:{subject}", "1", ex=dedupe_seconds, nx=True):
        return False
    task = asyncio.create_task(deliver(config["webhooks"], event, f"[Five API] {title}", text, data))
    _tasks.add(task)
    task.add_done_callback(_tasks.discard)
    return True


async def drain_alerts() -> None:
    if _tasks:
        await asyncio.gather(*list(_tasks))


async def _channel_name(channel_id: int) -> str:
    channel = await Channel.get_or_none(id=channel_id)
    return channel.name if channel else f"#{channel_id}"


async def channel_opened(channel_id: int, failures: int) -> None:
    if not _active(await alert_config(), "channel"):
        return
    name = await _channel_name(channel_id)
    await notify(
        "channel", f"open:{channel_id}", f"渠道熔断 {name}",
        f"渠道 {name} 连续失败 {failures} 次，已暂停分配请求，后台探测恢复后自动启用。",
        {"channel_id": channel_id, "channel": name, "failures": failures, "state": "open"},
        CHANNEL_DEDUPE,
    )


async def channel_recovered(channel_id: int) -> None:
    if not _active(await alert_config(), "channel"):
        return
    name = await _channel_name(channel_id)
    redis = await dependencies.get_redis()
    await redis.delete(f"five:alert:channel:open:{channel_id}")
    await notify(
        "channel", f"recover:{channel_id}", f"渠道恢复 {name}",
        f"渠道 {name} 已恢复，重新参与路由。",
        {"channel_id": channel_id, "channel": name, "state": "recovered"},
        CHANNEL_DEDUPE,
    )


async def record_outcome(status_code: int) -> None:
    """Counts requests per minute and alerts once the share of 5xx crosses the threshold."""
    config = await alert_config()
    if not _active(config, "errors"):
        return
    redis = await dependencies.get_redis()
    minute = int(time.time() // 60)
    total_key, error_key = f"five:alert:req:{minute}", f"five:alert:err:{minute}"
    total = await redis.incr(total_key)
    if total == 1:
        await redis.expire(total_key, 180)
    if status_code < 500:
        return
    errors = await redis.incr(error_key)
    if errors == 1:
        await redis.expire(error_key, 180)
    if total < config["error_min_requests"] or errors / total < config["error_threshold"]:
        return
    await notify(
        "errors", "spike", "错误率告警",
        f"最近一分钟 {total} 个请求里 {errors} 个返回 5xx（{errors / total:.0%}）。",
        {"requests": total, "errors": errors, "rate": round(errors / total, 4)},
        ERROR_DEDUPE,
    )


async def expiring_keys() -> None:
    """One digest a day of enabled keys that expire within a week."""
    if not _active(await alert_config(), "key_expiry"):
        return
    now = datetime.now(timezone.utc)
    keys = await APIKey.filter(is_revoked=False, is_enabled=True, expires_at__gte=now,
                               expires_at__lte=now + timedelta(days=KEY_EXPIRY_DAYS)).order_by("expires_at")
    if not keys:
        return
    listed = keys[:20]
    lines = [f"{key.name}（{key.key_prefix}…）{key.expires_at:%Y-%m-%d %H:%M} UTC" for key in listed]
    if len(keys) > len(listed):
        lines.append(f"另有 {len(keys) - len(listed)} 把未列出。")
    await notify(
        "key_expiry", "daily", f"{len(keys)} 把 Key 将在 {KEY_EXPIRY_DAYS} 天内过期", "\n".join(lines),
        {"keys": [{"key_id": key.id, "key": key.name, "tenant_id": key.tenant_id,
                   "expires_at": key.expires_at.isoformat()} for key in listed], "total": len(keys)},
        86400,
    )


_SCOPE_LABELS = {"key": "Key", "team": "团队"}
_BUDGET_LABELS = {"quota": "总额度"}
_EXHAUSTED_LABELS = {"key": "Key 总额度", "tenant": "租户总额度",
                     "key_window": "Key {window} 滚动限额", "tenant_window": "租户 {window} 滚动限额",
                     "key_model": "Key 模型 {window} 本月额度", "tenant_model": "租户模型 {window} 本月额度"}


async def quota_exhausted(api_key: APIKey, tenant_name: str, scope: str, window: str = "") -> None:
    """A request was refused because a budget is used up; tell the platform once per budget and window."""
    budget = _EXHAUSTED_LABELS[scope].format(window=window)
    owner_id = api_key.tenant_id if scope.startswith("tenant") else api_key.id
    await notify(
        "budget", f"exhausted:{scope}:{owner_id}:{window}", f"额度用尽 {tenant_name}",
        f"租户 {tenant_name} 的 Key {api_key.name}（{api_key.key_prefix}…）：{budget}已用尽，新请求被拒绝。",
        {"tenant_id": api_key.tenant_id, "tenant": tenant_name, "key_id": api_key.id, "key": api_key.name,
         "budget": scope, "window": window},
        BUDGET_DEDUPE,
    )


async def check_budget(api_key_id: int) -> None:
    config = await alert_config()
    if not _active(config, "budget"):
        return
    key = await APIKey.get_or_none(id=api_key_id)
    if key is None:
        return
    for usage in await budget_usages(key):
        if usage.limit <= 0 or usage.share < config["budget_threshold"]:
            continue
        owner = f"{_SCOPE_LABELS[usage.scope]} {usage.owner_name}"
        budget = _BUDGET_LABELS.get(usage.budget, f"{usage.budget} 滚动限额")
        await notify(
            "budget", f"{usage.scope}:{usage.owner_id}:{usage.budget}", f"预算预警 {owner}",
            f"{owner} 的{budget}已用 ${usage.used:.4f} / ${usage.limit:.4f}（{usage.share:.0%}）。",
            {
                "scope": usage.scope, "id": usage.owner_id, "budget": usage.budget,
                "used": round(usage.used, 6), "limit": usage.limit,
            },
            BUDGET_DEDUPE,
        )
