"""OpenAPI builds, operationIds are unique, and console fields stay put."""
from app.main import create_app

KEY_FIELDS = {
    "id", "name", "key_prefix", "quota_total", "quota_used", "quota_remaining",
    "concurrent_limit", "rpm_limit", "tpm_limit", "allowed_models", "allowed_ips",
    "channel_ids", "tenant_id", "is_enabled", "expires_at", "created_at", "updated_at",
}
TENANT_LOG_FIELDS = {
    "request_id", "client_request_id", "created_at", "api_key_id", "api_key_name",
    "model_requested", "endpoint", "is_stream", "status_code", "latency_ms",
    "prompt_tokens", "completion_tokens", "total_tokens", "cached_tokens",
    "cost", "usage_source", "error_origin",
}
PLATFORM_LOG_FIELDS = {
    "id", "request_id", "api_key_id", "api_key_name", "channel_id", "channel_name",
    "model_requested", "model_actual", "cost", "status_code", "created_at",
    "upstream_request_id", "first_token_ms",
}


def _schema():
    return create_app().openapi()


def _props(schema: dict, name: str) -> set[str]:
    return set(schema["components"]["schemas"][name]["properties"])


def test_openapi_builds_and_operation_ids_are_unique():
    schema = _schema()
    ids = []
    for path in schema["paths"].values():
        for method, operation in path.items():
            if method.startswith("x-") or not isinstance(operation, dict):
                continue
            ids.append(operation["operationId"])
    assert ids
    assert len(ids) == len(set(ids))


def test_console_key_and_log_fields_are_in_the_schema():
    schema = _schema()
    assert KEY_FIELDS <= _props(schema, "APIKeyResponse")
    assert TENANT_LOG_FIELDS <= _props(schema, "TenantLogItem")
    assert PLATFORM_LOG_FIELDS <= _props(schema, "LogResponse")
    assert {"total", "items"} <= _props(schema, "TenantLogList")
    assert {"total", "items"} <= _props(schema, "LogListResponse")
