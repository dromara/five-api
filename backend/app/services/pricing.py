import re
from decimal import Decimal

USD_STEP = Decimal("0.000001")
# Upstreams bill an inline image, audio clip or file per item, so a base64
# payload counts as one large image instead of one token per four characters.
BLOB_TOKENS = 1600
_BLOB_MIN_CHARS = 1024
_BASE64 = re.compile(r"[A-Za-z0-9+/=_-]+")


def count_text_tokens(value) -> int:
    """Rough token count of every string inside value.

    CJK characters count as one token. Other text counts as four characters
    per token. Used when an upstream does not report usage.
    """
    cjk = 0
    other = 0
    blobs = 0
    explicit_tokens = 0

    def walk(item) -> None:
        nonlocal cjk, other, blobs, explicit_tokens
        if isinstance(item, str):
            if _is_blob(item):
                blobs += 1
                return
            for char in item:
                if "一" <= char <= "鿿":
                    cjk += 1
                else:
                    other += 1
            return
        if isinstance(item, dict):
            for child in item.values():
                walk(child)
            return
        if isinstance(item, (list, tuple)):
            if item and all(type(child) is int for child in item):
                explicit_tokens += len(item)
                return
            for child in item:
                walk(child)

    walk(value)
    return cjk + (other + 3) // 4 + blobs * BLOB_TOKENS + explicit_tokens


def _is_blob(text: str) -> bool:
    if len(text) < _BLOB_MIN_CHARS:
        return False
    head = text[:_BLOB_MIN_CHARS]
    return head.startswith("data:") or _BASE64.fullmatch(head) is not None


def estimate_request_tokens(
    body: dict | None, default_output: int | None = None,
) -> tuple[int, int]:
    """Upper-bound input tokens and the requested output cap.

    CJK characters count as one token. Other text counts as four characters
    per token. Output uses the request's cap. Without one, chat requests use
    4096 and the caller may pass its own default.
    """
    if not body:
        return 1, 0
    raw_out = next(
        (
            body[name] for name in ("max_tokens", "max_completion_tokens", "max_output_tokens")
            if body.get(name) is not None
        ),
        None,
    )
    if raw_out is None:
        if default_output is not None:
            output = default_output
        else:
            output = 4096 if body.get("messages") or body.get("system") else 0
    else:
        try:
            output = int(raw_out)
        except (TypeError, ValueError):
            output = 4096
    output = max(output, 0)
    text_parts = (
        body.get("messages"),
        body.get("system"),
        body.get("instructions"),
        body.get("prompt"),
        body.get("input"),
        body.get("query"),
        body.get("documents"),
        body.get("tools"),
    )
    input_tokens = max(1, count_text_tokens(text_parts))
    return input_tokens, output


def count_text_tokens(value) -> int:
    """Rough token count of every string inside value.

    CJK characters count as one token. Other text counts as four characters
    per token. Used when an upstream does not report usage.
    """
    cjk = 0
    other = 0
    blobs = 0
    explicit_tokens = 0

    def walk(item) -> None:
        nonlocal cjk, other, blobs, explicit_tokens
        if isinstance(item, str):
            if _is_blob(item):
                blobs += 1
                return
            for char in item:
                if "一" <= char <= "鿿":
                    cjk += 1
                else:
                    other += 1
            return
        if isinstance(item, dict):
            for child in item.values():
                walk(child)
            return
        if isinstance(item, (list, tuple)):
            if item and all(type(child) is int for child in item):
                explicit_tokens += len(item)
                return
            for child in item:
                walk(child)

    walk(value)
    return cjk + (other + 3) // 4 + blobs * BLOB_TOKENS + explicit_tokens


def _is_blob(text: str) -> bool:
    if len(text) < _BLOB_MIN_CHARS:
        return False
    head = text[:_BLOB_MIN_CHARS]
    return head.startswith("data:") or _BASE64.fullmatch(head) is not None
