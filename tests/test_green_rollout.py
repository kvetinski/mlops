"""Offline checks for the optional Green delivery lab."""

import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

LAB = Path(__file__).resolve().parents[1] / "infrastructure/delivery"
CHART = LAB / "chart"
DIGEST = "sha256:" + "a" * 64
requires_helm = pytest.mark.skipif(shutil.which("helm") is None, reason="requires Helm")


def render(digest, release):
    return subprocess.run(
        [
            "helm",
            "template",
            "green",
            str(CHART),
            "-f",
            str(LAB.parents[1] / "workloads/green.json"),
            "--set-string",
            f"digest={digest},release={release}",
        ],
        capture_output=True,
        text=True,
    )


@requires_helm
@pytest.mark.parametrize(
    "digest,release",
    [("latest", "good"), (DIGEST, ""), (DIGEST, "invalid/id"), (DIGEST, "-bad")],
)
def test_invalid_release_rejected(digest, release):
    result = render(digest, release)
    assert result.returncode != 0 and "Supply" in result.stderr


@requires_helm
def test_chart_matches_artifact_health_and_scaling_contract():
    result = render(DIGEST, "good-1")
    assert result.returncode == 0, result.stderr
    manifests = list(yaml.safe_load_all(result.stdout))
    rollout, hpa, template = (
        next(obj["spec"] for obj in manifests if obj["kind"] == kind)
        for kind in ("Rollout", "HorizontalPodAutoscaler", "AnalysisTemplate")
    )
    services = {
        obj["metadata"]["name"]: obj["spec"]
        for obj in manifests
        if obj["kind"] == "Service"
    }
    pod = rollout["template"]["spec"]
    assert pod["automountServiceAccountToken"] is False
    (api,) = pod["containers"]
    assert api["image"] == f"localhost:5001/taxi/green@{DIGEST}"
    for key in ("requests", "limits"):
        assert set(api["resources"][key]) == {"cpu", "memory"}
    for probe, path in (
        ("startup", "/readyz"),
        ("readiness", "/readyz"),
        ("liveness", "/livez"),
    ):
        assert api[probe + "Probe"]["httpGet"] == {"path": path, "port": "http"}
    assert hpa["scaleTargetRef"] == {
        "name": "green",
        "kind": "Rollout",
        "apiVersion": "argoproj.io/v1alpha1",
    }
    assert rollout["replicas"] == hpa["minReplicas"] == 2 < hpa["maxReplicas"]
    assert hpa["metrics"][0]["resource"]["target"]["averageUtilization"] == 65
    canary = rollout["strategy"]["canary"]
    assert canary["maxUnavailable"] == 0 and rollout["progressDeadlineAbort"]
    assert set(services) == {"green", canary["stableService"], canary["canaryService"]}
    assert all(
        s["selector"] == rollout["selector"]["matchLabels"] for s in services.values()
    )
    weight, gate = canary["steps"]
    assert weight["setWeight"] == 50
    assert gate["analysis"]["templates"] == [
        {"templateName": "green-prediction-budget"}
    ]
    assert gate["analysis"]["args"] == [
        {"name": "revision", "valueFrom": {"podTemplateHashValue": "Latest"}}
    ]
    (metric,) = template["metrics"]
    assert metric["count"] == 2 and metric["failureLimit"] == 0
    assert ">= 0.99" in metric["successCondition"]
    query = metric["provider"]["prometheus"]["query"]
    assert query.count('job="green",revision="{{args.revision}}"') == 2
    assert 'outcome="good"' in query and ">= 100" in query and "or vector(0)" in query


def test_release_source_and_controller_ownership():
    project, app = yaml.safe_load_all((LAB / "application.yaml").read_text())
    spec = app["spec"]
    assert spec["project"] == project["metadata"]["name"]
    assert project["spec"]["destinations"] == [spec["destination"]]
    assert spec["destination"]["namespace"] == "taxi-green"
    assert {obj["kind"] for obj in project["spec"]["namespaceResourceWhitelist"]} == {
        "Service",
        "Rollout",
        "AnalysisTemplate",
        "HorizontalPodAutoscaler",
    }
    assert project["spec"]["sourceRepos"] == [spec["source"]["repoURL"]]
    assert spec["source"]["repoURL"] == "git://releases.argocd.svc:9418/green.git"
    assert spec["syncPolicy"]["automated"] == {"prune": True, "selfHeal": True}
    assert "RespectIgnoreDifferences=true" in spec["syncPolicy"]["syncOptions"]
    assert {
        item["name"]: item["jsonPointers"] for item in spec["ignoreDifferences"]
    } == {
        "green": ["/spec/replicas"],
        "green-canary": ["/spec/selector/rollouts-pod-template-hash"],
        "green-stable": ["/spec/selector/rollouts-pod-template-hash"],
    }


def test_controller_pins_and_scripts():
    for line in (LAB / "controllers.lock").read_text().splitlines():
        _, checksum, url = line.split()
        assert re.fullmatch("[a-f0-9]{64}", checksum)
        assert url.startswith("https://") and re.search(r"/v\d+\.\d+\.\d+/", url)
    for line in (LAB / "images.lock").read_text().splitlines():
        assert re.fullmatch(r"\S+ \S+@sha256:[a-f0-9]{64}", line)
    for script in [*LAB.glob("*.sh"), LAB.parents[1] / "ci/build_api.sh"]:
        subprocess.run(["bash", "-n", script], check=True)
