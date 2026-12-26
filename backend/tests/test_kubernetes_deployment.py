"""Kubernetes manifests stay plain YAML with external MySQL/Redis and a single migration Job."""
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2] / "deploy" / "k8s"
NAMESPACE = "five-api"


def _docs():
    return {path.name: yaml.safe_load(path.read_text()) for path in sorted(ROOT.glob("*.yaml"))}


def test_manifest_files_are_ordered_single_document_yaml():
    docs = _docs()
    assert list(docs) == [
        "00-namespace.yaml", "01-gateway-config.yaml", "02-gateway-secret.example.yaml",
        "03-gateway-migrate-job.yaml", "04-gateway-deployment.yaml", "05-gateway-service.yaml",
        "06-gateway-ingress.yaml",
    ]
    assert all(isinstance(doc, dict) and "kind" in doc and "apiVersion" in doc for doc in docs.values())


def test_gateway_uses_external_services_and_no_migration_at_pod_start():
    container = _docs()["04-gateway-deployment.yaml"]["spec"]["template"]["spec"]["containers"][0]
    env = {item["name"]: item for item in container["env"]}
    assert env["WORKERS"]["value"] == "1"
    assert env["RUN_MIGRATIONS"]["value"] == "0"
    for name in ("MYSQL_HOST", "MYSQL_USER", "MYSQL_DATABASE", "MYSQL_PASSWORD", "REDIS_URL"):
        assert name in env
    mounts = {mount["mountPath"] for mount in container["volumeMounts"]}
    assert mounts == {"/tmp"}
    assert container["readinessProbe"]["httpGet"]["path"] == "/readyz"
    assert container["livenessProbe"]["httpGet"]["path"] == "/livez"


def test_migration_job_runs_aerich_once():
    job = _docs()["03-gateway-migrate-job.yaml"]
    assert job["kind"] == "Job" and job["metadata"]["namespace"] == NAMESPACE
    pod = job["spec"]["template"]["spec"]
    assert pod["restartPolicy"] == "OnFailure"
    assert "aerich upgrade" in pod["containers"][0]["command"][2]
