"""Check the local platform contract without downloading tools or contacting Docker."""

import json
import re
import subprocess
from pathlib import Path

import pytest
import yaml

LAB = Path(__file__).resolve().parents[1] / "infrastructure/platform"
BASE = LAB / "manifests"


def resources(kind):
    files = yaml.safe_load((BASE / "kustomization.yaml").read_text())["resources"]
    return {
        obj["metadata"]["name"]: obj
        for path in files
        for obj in yaml.safe_load_all((BASE / path).read_text())
        if obj["kind"] == kind
    }


def test_platform_services_and_images():
    services = resources("Service")
    deployments = resources("Deployment")
    namespaces = resources("Namespace")
    assert set(namespaces) == {
        "taxi-platform",
        "taxi-observability",
        "taxi-green",
        "taxi-yellow",
    }
    assert not resources("Secret")
    mirrors = dict(
        row.split()
        for row in (LAB / "images.lock").read_text().splitlines()
        if row and not row.startswith("#")
    )
    assert services.keys() == deployments.keys() == mirrors.keys() | {"mlflow"}
    assert all(re.fullmatch(r".+@sha256:[a-f0-9]{64}", ref) for ref in mirrors.values())
    for name, deploy in deployments.items():
        service = services[name]
        ns = deploy["metadata"]["namespace"]
        assert ns == service["metadata"]["namespace"]
        assert namespaces[ns]["metadata"]["labels"]["taxi.local/role"] == "shared"
        template = deploy["spec"]["template"]
        assert service["spec"]["selector"] == template["metadata"]["labels"]
        assert service["spec"].get("type", "ClusterIP") == "ClusterIP"
        pod = template["spec"]
        assert pod["automountServiceAccountToken"] is (name == "prometheus")
        if name == "prometheus":
            assert pod["serviceAccountName"] == "green-discovery"
        (container,) = pod["containers"]
        assert container["image"] == "localhost:5001/taxi/" + name
        assert container["readinessProbe"]
        assert (
            container["ports"][0]["containerPort"]
            == service["spec"]["ports"][0]["targetPort"]
        )
        for item in pod.get("initContainers", []) + [container]:
            for key in ("requests", "limits"):
                assert set(item["resources"][key]) >= {"cpu", "memory"}


def test_platform_persistence_and_probes():
    volumes = resources("PersistentVolumeClaim")
    assert set(volumes) == {"postgres", "minio"}
    services = resources("Service")
    for name in volumes:
        spec = resources("Deployment")[name]["spec"]
        assert spec["strategy"]["type"] == "Recreate"
        (volume,) = spec["template"]["spec"]["volumes"]
        assert volume["persistentVolumeClaim"]["claimName"] == name
    scrape = yaml.safe_load((BASE / "prometheus.yml").read_text())["scrape_configs"]
    targets = next(
        item["static_configs"] for item in scrape if item["job_name"] == "platform"
    )
    assert {item["labels"]["service"] for item in targets} == {
        "minio",
        "postgres",
        "grafana",
        "mlflow",
    }
    for item in targets:
        name = item["labels"]["service"]
        port = services[name]["spec"]["ports"][0]["port"]
        assert f":{port}" in item["targets"][0]
    dashboard = json.loads((BASE / "platform.json").read_text())
    assert {panel["targets"][0]["expr"] for panel in dashboard["panels"]} == {
        'probe_success{job="platform"}',
        'probe_duration_seconds{job="platform"}',
    }


def test_canary_scrape_is_limited_to_ready_green_api_pods():
    (role,) = resources("Role").values()
    assert role["metadata"]["namespace"] == "taxi-green"
    assert role["rules"] == [
        {"apiGroups": [""], "resources": ["pods"], "verbs": ["get", "list", "watch"]}
    ]
    (binding,) = resources("RoleBinding").values()
    assert binding["metadata"]["namespace"] == "taxi-green"
    assert binding["roleRef"]["name"] == role["metadata"]["name"]
    assert binding["subjects"] == [
        {
            "kind": "ServiceAccount",
            "namespace": "taxi-observability",
            "name": "green-discovery",
        }
    ]
    scrape = yaml.safe_load((BASE / "prometheus.yml").read_text())["scrape_configs"]
    api = next(job for job in scrape if job["job_name"] == "green")
    (source,) = api["kubernetes_sd_configs"]
    assert source["namespaces"]["names"] == ["taxi-green"]
    assert source["selectors"] == [{"role": "pod", "label": "app=green"}]
    ready, revision = api["relabel_configs"]
    assert ready["action"] == "keep" and ready["regex"] == "true;http"
    assert revision["target_label"] == "revision"
    assert revision["source_labels"] == [
        "__meta_kubernetes_pod_label_rollouts_pod_template_hash"
    ]


@pytest.mark.parametrize("saved", ["", "unrelated-container"])
def test_teardown_rejects_unowned_containers(tmp_path, saved):
    # A name match alone must never authorize removal of a pre-existing resource.
    if saved:
        (tmp_path / "taxi-lab-control-plane.id").write_text(saved)
    result = subprocess.run(
        [
            "bash",
            "-ec",
            """
        state=$1
        source "$2"
        fail() { echo "$*" >&2; exit 1; }
        docker() {
            case "$1 $2" in
                'info --format'|'container inspect') return 0 ;;
                'inspect -f') echo different-id ;;
                *) echo "unexpected docker call" >&2; exit 5 ;;
            esac
        }
        unset DOCKER_CONTEXT
        export DOCKER_HOST=unix:///var/run/docker.sock
        preflight
        delete_cluster
        """,
            "test",
            str(tmp_path),
            str(LAB / "cluster.sh"),
        ],
        text=True,
        capture_output=True,
    )
    assert result.returncode == 1
    assert "Unmanaged taxi-lab-control-plane" in result.stderr


def test_platform_shell_syntax():
    for script in LAB.glob("*.sh"):
        subprocess.run(["bash", "-n", script], check=True)


def test_verification_job_exercises_the_proxy_and_has_a_deadline():
    job = yaml.safe_load((LAB / "verify.yaml").read_text())
    spec = job["spec"]
    assert spec["activeDeadlineSeconds"] <= 180 and spec["backoffLimit"] == 0
    pod = spec["template"]["spec"]
    assert pod["automountServiceAccountToken"] is False
    (check,) = pod["containers"]
    assert check["imagePullPolicy"] == "Always"
    env = {entry["name"]: entry for entry in check["env"]}
    for operation in ("UPLOAD", "DOWNLOAD"):
        assert env[f"MLFLOW_ENABLE_PROXY_MULTIPART_{operation}"]["value"] == "false"
    for key in ("AWS_SECRET_ACCESS_KEY", "DATABASE_PASSWORD"):
        assert "secretKeyRef" in env[key]["valueFrom"]
