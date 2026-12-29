"""Release policy tests use no service, provider, container or registry credentials."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml

from ci import evidence

MANIFEST = "sha256:" + "a" * 64
CONFIG = "sha256:" + "b" * 64


def inventory():
    return {
        "bomFormat": "CycloneDX",
        "metadata": {"component": {"version": MANIFEST}},
        "components": [
            {
                "name": "scikit-learn",
                "version": "1.5.0",
                "purl": "pkg:pypi/scikit-learn@1.5.0",
                "properties": [
                    {
                        "name": "syft:location:0:path",
                        "value": "/workspace/.venv/lib/python3.12/site-packages/sklearn",
                    }
                ],
            }
        ],
    }


def test_inventory_compares_the_target_environment_to_the_lock():
    bom = inventory()
    locked = "scikit_learn==1.5.0\ntzdata==1 ; sys_platform == 'win32'"
    assert evidence.inventory(bom, locked, MANIFEST) == ["scikit-learn==1.5.0"]
    with pytest.raises(ValueError, match="manifest"):
        evidence.inventory(bom, locked, CONFIG)
    with pytest.raises(ValueError, match="Missing"):
        evidence.inventory(bom, locked + "\nnumpy==2.0", MANIFEST)
    with pytest.raises(ValueError, match="unexpected"):
        evidence.inventory(bom, "scikit-learn==1.6.0", MANIFEST)
    bom["components"][0]["properties"][0]["value"] = "/usr/lib/python3/dist-packages"
    with pytest.raises(ValueError, match="Missing"):
        evidence.inventory(bom, locked, MANIFEST)


def review(
    state="approved", environment="batch-release", login="reviewer", kind="User"
):
    return {
        "state": state,
        "environments": [{"name": environment}],
        "user": {"login": login, "type": kind},
    }


def test_requires_independent_approval_for_this_environment():
    assert evidence.approved([review()], "author")
    for reviews in (
        [],
        [review(state="rejected")],
        [review(environment="other")],
        [review(login="Author")],
        [review(kind="Bot")],
    ):
        assert not evidence.approved(reviews, "author")


def test_workflow_dependencies_and_publish_permissions():
    workflow = yaml.safe_load(Path(".github/workflows/module06-ci.yml").read_text())
    jobs = workflow["jobs"]
    checks = yaml.safe_load(Path(".github/workflows/checks.yml").read_text())
    assert jobs["checks"]["uses"] == "./.github/workflows/checks.yml"
    assert {"offline", "replay"} <= set(checks["jobs"])
    assert workflow["permissions"] == checks["permissions"] == {"contents": "read"}
    for job in [jobs["checks"], jobs["batch"], *checks["jobs"].values()]:
        assert job.get("permissions", {}).get("packages") != "write"
    publish = jobs["publish"]
    assert set(publish["needs"]) == {"checks", "batch"}
    assert publish["environment"] == "batch-release"
    for clause in (
        "success()",
        "github.event_name == 'workflow_dispatch'",
        "inputs.publish_image",
        "github.ref == 'refs/heads/main'",
        "github.run_attempt == '1'",
    ):
        assert clause in publish["if"].split(" && ")
    steps = "\n".join(step.get("run", "") for step in publish["steps"])
    assert steps.index("--reviews") < steps.index("skopeo login")
    assert "--preserve-digests" in steps and "docker build" not in steps


@pytest.fixture
def archive(tmp_path, monkeypatch):
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    monkeypatch.setattr(evidence, "identity", lambda _: (MANIFEST, CONFIG))
    model = Path("module06/homework/model.sha256").read_text().split()[0]
    sample = {
        "model": {"sha256": model},
        "contract": "yellow-duration-v1",
        "sources": {
            path.name: evidence.sha(path)
            for path in map(Path, evidence.SOURCES)
            if path.name in ("trips.py", "yellow_batch.py")
        },
    }
    integration = {
        "image_id": CONFIG,
        "fixture": {**sample, "output": {"rows": 2}},
        "empty": {**sample, "output": {"rows": 0}},
    }
    (tmp_path / "integration.json").write_text(json.dumps(integration))
    (tmp_path / "sbom.cdx.json").write_text(json.dumps(inventory()))
    (tmp_path / "image.tar").write_bytes(b"archive")
    requirements = tmp_path / "requirements"
    requirements.write_text("scikit-learn==1.5.0")
    evidence.create(tmp_path, requirements)
    return tmp_path, evidence.sha(tmp_path / "provenance.json")


@pytest.mark.parametrize("file", [*evidence.FILES, "provenance.json"])
def test_changed_evidence_blocks_delivery(archive, file):
    directory, proof = archive
    evidence.verify(directory, proof)
    (directory / file).write_bytes(b"changed after testing")
    # The real CLI must exit unsuccessfully before the copy step.
    process = subprocess.run(
        [sys.executable, "-m", "ci.evidence", "verify", str(directory), proof],
        env={**os.environ, "GITHUB_ACTIONS": "false"},
        capture_output=True,
        text=True,
    )
    assert process.returncode != 0
    assert "differs from the build job" in process.stderr


def test_other_build_or_image_cannot_reuse_evidence(archive, monkeypatch):
    directory, proof = archive
    monkeypatch.setattr(evidence, "identity", lambda _: (MANIFEST, MANIFEST))
    with pytest.raises(ValueError, match="tested image"):
        evidence.create(directory, directory / "requirements")
    with pytest.raises(ValueError, match="identity changed"):
        evidence.verify(directory, proof)

    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_SHA", "0000000")
    monkeypatch.setenv("GITHUB_RUN_ID", "other-run")
    with pytest.raises(ValueError, match="workflow revision"):
        evidence.verify(directory, proof)


def test_ci_requires_clean_matching_run_and_source(archive, monkeypatch):
    directory, _ = archive
    path = directory / "provenance.json"
    record = json.loads(path.read_text())
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    monkeypatch.setenv("GITHUB_SHA", record["revision"])
    monkeypatch.setenv("GITHUB_RUN_ID", "123")
    record.update(run_id="123", dirty=False)
    path.write_text(json.dumps(record))
    proof = evidence.sha(path)
    evidence.verify(directory, proof)
    monkeypatch.setenv("GITHUB_RUN_ID", "124")
    with pytest.raises(ValueError, match="workflow revision"):
        evidence.verify(directory, proof)
    monkeypatch.setenv("GITHUB_RUN_ID", "123")
    record["dirty"] = True
    path.write_text(json.dumps(record))
    with pytest.raises(ValueError, match="clean checkout"):
        evidence.verify(directory, evidence.sha(path))
    monkeypatch.setattr(evidence, "inputs", lambda: {"uv.lock": "other"})
    with pytest.raises(ValueError, match="inputs changed"):
        evidence.verify(directory, evidence.sha(path))
