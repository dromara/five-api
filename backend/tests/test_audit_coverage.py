"""Every management write either records an event or is on the current whitelist.

A new POST/PUT/PATCH/DELETE under /api/ fails here until it is classified.
"""
import inspect

from fastapi.routing import APIRoute

from app.main import create_app

WRITE = {"POST", "PUT", "PATCH", "DELETE"}
# Login, logout and password change are the caller's own session, not platform mutations.
SESSION = {("POST", "/api/login"), ("POST", "/api/logout"), ("PUT", "/api/password")}
# These writes currently leave no management event. Keep the list explicit so a
# new unaudited route cannot hide among them.
UNAUDITED = {
    ("POST", "/api/channels/fetch-models-preview"),
    ("POST", "/api/channels/{channel_id}/test"),
    ("POST", "/api/channels/{channel_id}/recover"),
    ("POST", "/api/channels/{channel_id}/fetch-models"),
    ("POST", "/api/settings/alerts/test"),
    ("PUT", "/api/security/secret-scan"),
    ("PUT", "/api/security/inference-audit"),
    ("PUT", "/api/security/ai-audit"),
    ("PUT", "/api/security"),
    ("POST", "/api/security/keywords"),
    ("PUT", "/api/security/keywords/{keyword_id}"),
    ("DELETE", "/api/security/keywords/{keyword_id}"),
    ("POST", "/api/model-groups"),
    ("PUT", "/api/model-groups/{group_id}"),
    ("DELETE", "/api/model-groups/{group_id}"),
    ("POST", "/api/audit/review"),
}


def _flatten(routes, prefix=""):
    for route in routes:
        if hasattr(route, "original_router"):
            yield from _flatten(route.original_router.routes, prefix + route.include_context.prefix)
        elif isinstance(route, APIRoute):
            yield prefix + route.path, route


def _source(endpoint) -> str:
    chunks = []
    current = endpoint
    seen = set()
    while current is not None and id(current) not in seen:
        seen.add(id(current))
        try:
            chunks.append(inspect.getsource(current))
        except OSError:
            pass
        current = getattr(current, "__wrapped__", None)
    return "\n".join(chunks)


def _writes():
    rows = []
    for path, route in _flatten(create_app().routes):
        if not path.startswith("/api/"):
            continue
        for method in sorted(route.methods & WRITE):
            rows.append((method, path, route.endpoint))
    return rows


def test_every_management_write_is_audited_or_listed():
    missing = []
    classified = SESSION | UNAUDITED
    seen = set()
    for method, path, endpoint in _writes():
        key = (method, path)
        seen.add(key)
        source = _source(endpoint)
        module = inspect.getmodule(endpoint)
        for name in set(source.replace("(", " ").replace(")", " ").replace(",", " ").split()):
            helper = getattr(module, name, None)
            if callable(helper):
                source += "\n" + _source(helper)
        audited = "audit_mutation" in source or "record_event" in source or "record_view" in source
        if key in classified:
            continue
        if not audited:
            missing.append(f"{method} {path}")
    assert not missing, "Register audit for these writes or add them to the whitelist: " + ", ".join(missing)
    stale = classified - seen
    assert not stale, f"Whitelist entries that are no longer routes: {sorted(stale)}"
