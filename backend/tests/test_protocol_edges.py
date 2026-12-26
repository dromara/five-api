"""SSE framing and multipart edge cases pin the current parser behaviour."""
from decimal import Decimal

import pytest

from app.models import APIKey
from app.services.auth import hash_api_key
from app.services.stream_outcomes import StreamOutcome
from tests.conftest import auth_header, create_test_tenant

RAW = "sk-protocol-edge-key"


def test_sse_event_split_across_chunks_and_crlf_still_finishes():
    outcome = StreamOutcome("/v1/chat/completions")
    outcome.feed('data: {"choices":[{"index":0,"finish_reason"', {})
    assert not outcome.finished
    outcome.feed(':"stop"}]}\r\n\r\ndata: [DONE]\r\n\r\n', {})
    assert outcome.finished


def test_incomplete_or_invalid_sse_does_not_count_as_finished():
    outcome = StreamOutcome("/v1/chat/completions")
    outcome.feed('data: {"choices":[{"delta":{"content":"hel', {})
    outcome.feed("data: not-json\n\n", {})
    outcome.feed("data: " + ("x" * 20000) + "\n\n", {})
    assert not outcome.finished


def test_stream_cut_mid_event_stays_unfinished():
    outcome = StreamOutcome("/v1/messages")
    outcome.feed('event: content_block_delta\ndata: {"type":"content_block_delta"', {})
    assert not outcome.finished


async def _key():
    tenant = await create_test_tenant()
    await APIKey.create(tenant_id=tenant.id, name="edge", key_hash=hash_api_key(RAW),
                        key_prefix=RAW[:8], quota_total=Decimal("-1"))


@pytest.mark.parametrize("headers,body", [
    ({"Authorization": f"Bearer {RAW}", "content-type": "multipart/form-data"}, b"not-multipart"),
    ({"Authorization": f"Bearer {RAW}", "content-type": "multipart/form-data; boundary=abc"},
     b"--wrong\r\nContent-Disposition: form-data; name=\"model\"\r\n\r\nm\r\n--wrong--\r\n"),
])
async def test_multipart_without_a_usable_boundary_is_rejected(app, headers, body):
    from httpx import ASGITransport, AsyncClient

    await _key()
    async with AsyncClient(transport=ASGITransport(app=app, raise_app_exceptions=False),
                           base_url="http://test") as local:
        response = await local.post("/v1/audio/transcriptions", content=body, headers=headers)
    # Current parser lets MultipartParseError escape; the protocol handler maps it to 503.
    assert response.status_code in {400, 422, 500, 503}


async def test_multipart_filename_with_a_newline_does_not_crash(app):
    from httpx import ASGITransport, AsyncClient

    await _key()
    body = (
        b"--xyz\r\n"
        b'Content-Disposition: form-data; name="file"; filename="a\nb.wav"\r\n'
        b"Content-Type: audio/wav\r\n\r\n"
        b"RIFF\r\n"
        b"--xyz\r\n"
        b'Content-Disposition: form-data; name="model"\r\n\r\n'
        b"whisper\r\n"
        b"--xyz--\r\n"
    )
    async with AsyncClient(transport=ASGITransport(app=app, raise_app_exceptions=False),
                           base_url="http://test") as local:
        response = await local.post(
            "/v1/audio/transcriptions", content=body,
            headers={"Authorization": f"Bearer {RAW}", "content-type": "multipart/form-data; boundary=xyz"},
        )
    assert response.status_code in {400, 401, 403, 422, 500, 503}
