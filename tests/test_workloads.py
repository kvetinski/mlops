"""Run the same conformance checks on every submitted workload and both templates."""

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from ci import workload

ROOT = workload.ROOT
GREEN = ROOT / "workloads/green.json"
BATCH = ROOT / "workloads/templates/batch.json"
HELM = pytest.mark.skipif(shutil.which("helm") is None, reason="requires Helm")


def submitted():
    path = Path(os.environ.get("WORKLOAD_PATH", ROOT / "workloads"))
    if path.is_dir():
        return workload.check_catalog(path)
    return [workload.load(path)]


@pytest.mark.parametrize("spec", submitted(), ids=lambda spec: spec.name)
@HELM
def test_rendered_workload(spec):
    manifests = list(yaml.safe_load_all(workload.render(spec)))
    if isinstance(spec, workload.Batch):
        (job,) = manifests
        assert job["kind"] == "CronJob" and job["metadata"]["name"] == spec.name
        schedule = job["spec"]
        assert schedule["schedule"] == spec.schedule.cron
        assert schedule["timeZone"] == spec.schedule.timeZone
        assert schedule["suspend"] is spec.schedule.suspend
        assert schedule["concurrencyPolicy"] == "Forbid"
        task = schedule["jobTemplate"]["spec"]
        assert task["backoffLimit"] == spec.schedule.backoffLimit
        assert task["activeDeadlineSeconds"] == spec.schedule.activeDeadlineSeconds
        template = task["template"]
        assert template["spec"]["restartPolicy"] == "Never"
        assert template["spec"]["containers"][0]["args"] == spec.args
    else:
        rollout, hpa, analysis = (
            next(obj for obj in manifests if obj["kind"] == kind)
            for kind in ("Rollout", "HorizontalPodAutoscaler", "AnalysisTemplate")
        )
        assert len(manifests) == 6
        assert (
            rollout["metadata"]["name"]
            == hpa["spec"]["scaleTargetRef"]["name"]
            == spec.name
        )
        assert (
            hpa["spec"]["minReplicas"]
            == rollout["spec"]["replicas"]
            == spec.rollout.minReplicas
        )
        assert hpa["spec"]["maxReplicas"] == spec.rollout.maxReplicas
        assert (
            hpa["spec"]["metrics"][0]["resource"]["target"]["averageUtilization"]
            == spec.rollout.targetCPU
        )
        canary = rollout["spec"]["strategy"]["canary"]
        assert {
            obj["metadata"]["name"] for obj in manifests if obj["kind"] == "Service"
        } == {spec.name, canary["canaryService"], canary["stableService"]}
        weight, step = canary["steps"]
        assert weight["setWeight"] == spec.rollout.weightPercent
        assert (
            step["analysis"]["templates"][0]["templateName"]
            == analysis["metadata"]["name"]
        )
        metric = analysis["spec"]["metrics"][0]
        query = metric["provider"]["prometheus"]["query"]
        assert query.count('job="' + spec.name + '",revision="{{args.revision}}"') == 2
        assert f">= {spec.rollout.minRequests})" in query
        assert metric["successCondition"].endswith(
            f">= {spec.rollout.minGoodPercent / 100:g}"
        )
        template = rollout["spec"]["template"]
    meta = template["metadata"]
    assert meta["labels"]["app"] == spec.name
    assert meta["labels"]["taxi.local/role"] == spec.kind
    assert meta["labels"]["taxi.local/owner"] == spec.owner
    assert meta["labels"]["taxi.local/release"] == spec.release
    assert meta["annotations"]["taxi.local/runbook"] == spec.runbook
    assert (
        json.loads(meta["annotations"]["taxi.local/telemetry"])
        == spec.telemetry.model_dump()
    )
    assert meta["annotations"]["taxi.local/model-sha256"] == spec.model.sha256
    assert template["spec"]["automountServiceAccountToken"] is False
    assert template["spec"]["serviceAccountName"] == "taxi-runtime"
    assert template["spec"]["securityContext"] == {
        "runAsNonRoot": True,
        "runAsUser": 10001,
        "seccompProfile": {"type": "RuntimeDefault"},
    }
    (container,) = template["spec"]["containers"]
    assert container["securityContext"] == {
        "allowPrivilegeEscalation": False,
        "capabilities": {"drop": ["ALL"]},
    }
    assert container["image"] == f"{spec.repository}@{spec.digest}"
    env = {
        entry["name"]: entry["value"] for entry in container["env"] if "value" in entry
    }
    refs = [entry for entry in container["env"] if "valueFrom" in entry]
    assert refs == [
        {
            "name": key,
            "valueFrom": {"secretKeyRef": {**ref.model_dump(), "optional": False}},
        }
        for key, ref in sorted(spec.secretRefs.items())
    ]
    assert json.loads(env["TAXI_EXPECTED_MODEL"]) == spec.model.model_dump()
    assert env["TAXI_RELEASE"] == spec.digest
    for name, value in spec.resources.model_dump().items():
        assert container["resources"][name] == {
            "cpu": f"{value['cpuMillis']}m",
            "memory": f"{value['memoryMiB']}Mi",
        }


@pytest.mark.parametrize("path", [GREEN, BATCH])
@pytest.mark.parametrize(
    "field,value",
    [
        ("apiVersion", "taxi.local/v2"),
        ("kind", "other"),
        ("owner", " "),
        ("runbook", "docs/operations/runbooks/missing.md"),
        ("runbook", "../README.md"),
        ("name", "bad.name"),
        ("repository", "example.org/api:latest"),
        ("repository", "localhost:99999/repo"),
        ("digest", "sha256:abc"),
        ("digest", "latest"),
        ("release", ""),
        ("model.name", ""),
        ("model.version", "champion"),
        ("model.version", 1),
        ("model.sha256", "Z" * 64),
        ("model.contract", "unversioned"),
        ("resources.requests.memoryMiB", 0),
        ("resources.limits.cpuMillis", True),
        ("resources.requests.cpuMillis", 100000),
        ("resources.limits.memoryMiB", 1),
        ("telemetry.logs", "text"),
        ("telemetry.traces", None),
        ("telemetry.metrics", "disabled"),
        ("secretRefs", {"WORKLOAD_TEST": "literal"}),
        ("secretRefs", {"TAXI_RELEASE": {"name": "storage", "key": "token"}}),
        (
            "secretRefs",
            {"WORKLOAD_TEST": {"name": "storage", "key": "token", "value": "literal"}},
        ),
        ("secretRefs", {"WORKLOAD_TEST": {"name": "foreign/storage", "key": "token"}}),
        ("secretRefs", {"WORKLOAD_TEST": {"name": "storage", "key": ""}}),
        ("extra", "silently ignored?"),
    ],
)
def test_common_contract_rejects_invalid_specification(path, field, value):
    reject(path, field, value)


@pytest.mark.parametrize(
    "field,value",
    [
        ("schedule", {}),
        ("rollout.strategy", "replace"),
        ("rollout.weightPercent", 100),
        ("rollout.weightPercent", 10),
        ("rollout.minReplicas", 1),
        ("rollout.maxReplicas", 1),
        ("rollout.minReplicas", 5),
        ("rollout.targetCPU", 101),
        ("rollout.minRequests", 0),
        ("rollout.minGoodPercent", 98),
        ("telemetry.metrics", "completion-event"),
    ],
)
def test_online_policy(field, value):
    reject(GREEN, field, value)


@pytest.mark.parametrize(
    "field,value",
    [
        ("rollout", {}),
        ("schedule.cron", "0 0 31 2 *"),
        ("schedule.cron", "* * * * * *"),
        ("schedule.cron", "0 24 * * *"),
        ("schedule.cron", "*/0 * * * *"),
        ("schedule.cron", "0 6 * * 7"),
        ("schedule.timeZone", "local"),
        ("schedule.suspend", "false"),
        ("schedule.concurrencyPolicy", "Allow"),
        ("schedule.backoffLimit", 4),
        ("schedule.activeDeadlineSeconds", 0),
        ("telemetry.metrics", "prometheus"),
    ],
)
def test_batch_policy(field, value):
    reject(BATCH, field, value)


def reject(path, field, value):
    data = json.loads(path.read_text())
    target = data
    *parents, key = field.split(".")
    for parent in parents:
        target = target[parent]
    target[key] = value
    with pytest.raises(ValidationError) as error:
        workload.V1.validate_python(data)
    assert any(
        item["type"] == "union_tag_invalid"
        or key in item["loc"]
        or item["loc"][-1] in parents
        for item in error.value.errors()
    )


def test_catalog_requires_unique_names_and_nonempty_input(tmp_path):
    with pytest.raises(ValueError, match="No workload"):
        workload.check_catalog(tmp_path)
    shutil.copy(GREEN, tmp_path / "other.json")
    with pytest.raises(ValueError, match="file stem"):
        workload.check_catalog(tmp_path)
    (tmp_path / "other.json").rename(tmp_path / GREEN.name)
    (tmp_path / "more").mkdir()
    shutil.copy(GREEN, tmp_path / "more/green.json")
    with pytest.raises(ValueError, match="unique"):
        workload.check_catalog(tmp_path)


def test_cli_rejects_duplicate_fields_before_rendering(tmp_path):
    spec = tmp_path / "ambiguous.json"
    spec.write_text(GREEN.read_text().replace('"owner":', '"owner":"other", "owner":'))
    result = subprocess.run(
        [sys.executable, "-m", "ci.workload", "render", spec],
        text=True,
        capture_output=True,
    )
    assert result.returncode != 0 and not result.stdout
    assert "Duplicate field 'owner'" in result.stderr


def test_invalid_secret_value_is_not_printed_by_the_cli(tmp_path):
    path = tmp_path / "batch.json"
    data = json.loads(BATCH.read_text())
    data["secretRefs"] = {"WORKLOAD_TEST": "accidental-literal"}
    path.write_text(json.dumps(data))
    result = subprocess.run(
        [sys.executable, "-m", "ci.workload", "render", path],
        text=True,
        capture_output=True,
    )
    assert result.returncode != 0 and not result.stdout
    assert "secretRefs" in result.stderr and "accidental-literal" not in result.stderr


def test_fixture_binding_preserves_reviewed_policy(tmp_path):
    fixture = tmp_path / "fixture.json"
    green = workload.load(GREEN)
    expected = green.model.model_copy(update={"sha256": "f" * 64})
    fixture.write_text(json.dumps({"model": expected.model_dump()}))
    result = workload.bind_green(fixture, "sha256:" + "e" * 64, "promotion")
    assert result.model == expected
    assert result.digest == "sha256:" + "e" * 64 and result.release == "promotion"
    assert result.rollout == green.rollout and result.resources == green.resources
    with pytest.raises(ValueError, match="digest"):
        workload.bind_green(fixture, "latest", "promotion")
    fixture.write_text(
        json.dumps({"model": {**expected.model_dump(), "name": "wrong"}})
    )
    with pytest.raises(ValueError, match="differs"):
        workload.bind_green(fixture, green.digest, "promotion")


@HELM
def test_second_online_service_does_not_inherit_green_identity():
    data = json.loads(GREEN.read_text())
    data.update(name="alternate", repository="registry.example.org/demos/alternate")
    data["rollout"].update(
        minReplicas=4, weightPercent=25, minRequests=250, minGoodPercent=100
    )
    test_rendered_workload(workload.V1.validate_python(data))


def test_workload_gate_is_reusable_and_read_only():
    workflows = ROOT / ".github/workflows"
    checks = yaml.safe_load((workflows / "checks.yml").read_text())
    gate = yaml.load((workflows / "workloads.yml").read_text(), Loader=yaml.BaseLoader)
    assert checks["jobs"]["workloads"]["uses"] == "./.github/workflows/workloads.yml"
    assert gate["on"]["workflow_call"]["inputs"]["path"]["default"] == "workloads"
    assert gate["permissions"] == {"contents": "read"}
    assert gate["jobs"]["validate"]["steps"][-1]["run"] == "make test-workloads"
