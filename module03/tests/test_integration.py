"""Read-only live integration test (no retraining or registration).

Enable with make live-pipeline.
Requires the local Prefect and MLflow servers and a completed training run.
"""

import json
import os
from pathlib import Path

import pytest

from mlops_zoomcamp.config import PIPELINE_EXPERIMENT, TRACKING_URI


@pytest.mark.integration
def test_latest_pipeline_run_has_artifacts_and_prefect_available():
    import requests
    from mlflow import MlflowClient

    prefect_url = os.getenv("PREFECT_API_URL", "http://127.0.0.1:4200/api").rstrip("/")
    assert requests.get(f"{prefect_url}/health", timeout=5).ok
    assert requests.get(f"{TRACKING_URI}/health", timeout=5).ok

    client = MlflowClient(tracking_uri=TRACKING_URI)
    experiment = client.get_experiment_by_name(PIPELINE_EXPERIMENT)
    assert experiment is not None
    runs = client.search_runs(
        [experiment.experiment_id],
        order_by=["attributes.start_time DESC"],
        max_results=1,
    )
    assert runs
    latest = runs[0]
    assert latest.info.status == "FINISHED"
    assert "val_rmse" in latest.data.metrics
    lineage_items = client.list_artifacts(latest.info.run_id, "lineage")
    assert any(x.path == "lineage/manifest.json" for x in lineage_items)
    manifest_path = client.download_artifacts(
        latest.info.run_id, "lineage/manifest.json"
    )
    manifest = json.loads(Path(manifest_path).read_text())
    assert manifest["schema_version"] in {2, 3, 4}
    assert len(manifest["pipeline_fingerprint"]) == 64
    if manifest["schema_version"] >= 3:
        audit = manifest["data_audit"]
        assert set(audit["splits"]) == {"train", "val", "test"}
        assert all(data["replay_rows"] > 0 for data in audit["splits"].values())
        for key in ("source_sha256", "environment_sha256"):
            assert len(audit[key]) == 64
            assert audit[key] == manifest["environment"][key]
        if manifest["schema_version"] == 4:
            from mlops_zoomcamp.provenance import digest
            from module03.reliability import fingerprint_from_manifest

            assert manifest["pipeline_fingerprint"] == fingerprint_from_manifest(
                manifest
            )
            assert latest.data.tags["outputs_sha256"] == digest(manifest["outputs"])
            assert (
                manifest["environment"]["uv_lock_sha256"]
                == audit["environment"]["uv_lock_sha256"]
            )
            assert len(manifest["outputs"]) == 5
            for split, period in manifest["periods"].items():
                assert audit["splits"][split]["month"] == period
        else:
            assert len(manifest["files"]) == 11
    else:
        assert len(manifest["files"]) == 10
