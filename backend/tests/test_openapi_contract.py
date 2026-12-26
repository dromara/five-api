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


def test_kubernetes_manifests_parse_and_pin_the_expected_workload_shape():
    import pathlib
    import yaml

    root = pathlib.Path(__file__).resolve().parents[2] / "deploy" / "k8s"
    files = sorted(root.glob("*.yaml"))
    assert [f.name for f in files] == [
        "00-namespace.yaml", "01-gateway-config.yaml", "02-gateway-secret.example.yaml",
        "03-gateway-migrate-job.yaml", "04-gateway-deployment.yaml", "05-gateway-service.yaml",
        "06-gateway-ingress.yaml",
    ]
    by_kind = {}
    for path in files:
        doc = yaml.safe_load(path.read_text())
        assert isinstance(doc, dict) and "kind" in doc
        by_kind[doc["kind"]] = doc
    assert set(by_kind) == {"Namespace", "ConfigMap", "Secret", "Job", "Deployment", "Service", "Ingress"}
    deployment = by_kind["Deployment"]
    pod = deployment["spec"]["template"]["spec"]
    container = pod["containers"][0]
    env = {item["name"]: item.get("value") for item in container["env"]}
    assert env["WORKERS"] == "1" and env["RUN_MIGRATIONS"] == "0"
    assert container["readinessProbe"]["httpGet"]["path"] == "/readyz"
    assert container["livenessProbe"]["httpGet"]["path"] == "/livez"
    assert deployment["spec"]["template"]["spec"]["securityContext"]["runAsNonRoot"] is True
    job = by_kind["Job"]
    assert "aerich upgrade" in job["spec"]["template"]["spec"]["containers"][0]["command"][2]
    assert not any(claim["mountPath"] in {"/data", "/var/lib/mysql", "/data/redis"} for claim in container["volumeMounts"])
