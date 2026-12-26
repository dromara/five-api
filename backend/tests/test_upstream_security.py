"""Pin the current upstream URL policy. DNS is not resolved."""
import pytest

from app.config import settings
from app.utils.upstream_security import validate_upstream_base_url


@pytest.mark.parametrize("url", [
    "https://api.openai.com",
    "https://api.openai.com/v1",
    "https://api.openai.com/v1/",
    "https://vendor.example:8443/path",
])
def test_public_https_is_accepted_and_trailing_slash_is_stripped(url):
    assert validate_upstream_base_url(url) == url.rstrip("/")


@pytest.mark.parametrize("url", [
    "http://api.openai.com",
    "http://8.8.8.8",
])
def test_public_http_is_rejected_unless_explicitly_allowed(url, monkeypatch):
    with pytest.raises(ValueError, match="HTTPS"):
        validate_upstream_base_url(url)
    monkeypatch.setattr(settings, "ALLOW_INSECURE_UPSTREAMS", True)
    assert validate_upstream_base_url(url) == url


@pytest.mark.parametrize("url", [
    "http://localhost:8000",
    "http://127.0.0.1:8000",
    "http://10.0.0.8:8000",
    "http://172.16.1.2:8000",
    "http://192.168.1.9:8000",
    "http://vllm.internal:8000",
    "http://models.local:8000",
    "http://gpu.lan:8000",
    "http://upstream.test:8000",
    "http://[::1]:8000",
    "http://[2001:db8::1]",  # Python classifies the documentation prefix as private
    "https://localhost",
])
def test_loopback_private_and_internal_names_may_use_http(url):
    assert validate_upstream_base_url(url) == url.rstrip("/")


@pytest.mark.parametrize("url,match", [
    ("https://user:secret@vendor.com", "credentials"),
    ("https://vendor.com?api_key=secret", "credentials"),
    ("https://vendor.com#frag", "credentials"),
    ("https://vendor.com:0", "absolute"),
    ("vendor.com/v1", "absolute"),
    ("https://", "absolute"),
    ("ftp://vendor.com", "absolute"),
    ("", "absolute"),
    ("not a url", "absolute"),
])
def test_credentials_query_fragment_and_malformed_urls_are_rejected(url, match):
    with pytest.raises(ValueError, match=match):
        validate_upstream_base_url(url)


def test_non_string_is_rejected():
    with pytest.raises(ValueError, match="HTTP"):
        validate_upstream_base_url(None)  # type: ignore[arg-type]


def test_hostname_is_not_resolved():
    # Link-local metadata addresses are not classified as private by ipaddress,
    # so HTTPS is accepted. DNS rebinding is a separate decision.
    assert validate_upstream_base_url("https://metadata.google.internal") == "https://metadata.google.internal"
    assert validate_upstream_base_url("https://169.254.169.254") == "https://169.254.169.254"
