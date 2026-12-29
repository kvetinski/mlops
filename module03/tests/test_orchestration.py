"""Exercise partition recovery without starting Prefect or using a live registry."""

import json
import shutil
import subprocess
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import mlflow
import pandas as pd
import pytest

from mlops_zoomcamp.green_data import window
from module02 import release
from module02.preprocess_data import prepare_replay
from module02.study import checked_audit
from module03 import orchestration, pipeline, reliability


def test_months_and_backfill_rollover():
    assert window("2023-12") == {
        "train": "2023-12",
        "val": "2024-01",
        "test": "2024-02",
    }
    assert orchestration.months_between("2023-11", "2024-01") == [
        "2023-11",
        "2023-12",
        "2024-01",
    ]
    assert orchestration.months_between("2023-12", "2023-12") == ["2023-12"]
    with pytest.raises(ValueError, match="precedes"):
        orchestration.months_between("2024-01", "2023-12")
    for invalid in ("2024-1", "2024-00", "2024-13", "../2024-01"):
        with pytest.raises(ValueError):
            window(invalid)


def test_schedule_uses_planned_time_and_delivery_lag(monkeypatch, capsys):
    serve = Mock()
    monkeypatch.setattr(pipeline.training_pipeline, "serve", serve)
    orchestration.main(
        pipeline.training_pipeline,
        ["--serve", "--lag-months", "2", "--concurrency", "3"],
    )
    config = serve.call_args.kwargs
    assert config["limit"] == config["global_limit"] == 3
    assert config["schedule"].cron == "0 6 1 * *"
    assert config["schedule"].timezone == "UTC"
    monkeypatch.setattr(
        pipeline,
        "flow_run",
        SimpleNamespace(
            id="test", scheduled_start_time=datetime(2024, 3, 1, tzinfo=UTC)
        ),
    )
    probe = Mock(side_effect=FileNotFoundError)
    monkeypatch.setattr(pipeline, "input_manifest", probe)
    with pytest.raises(FileNotFoundError):
        pipeline.training_pipeline.fn(**config["parameters"])
    probe.assert_called_once_with("2023-10")
    event = json.loads(capsys.readouterr().err)
    assert event["event"] == "green-training" and event["outcome"] == "failed"
    assert event["prefect_flow_id"] == "test" and event["partition"] == "2023-10"
    assert event["failed_stage"] == "training_inputs"
    assert event["error_type"] == "FileNotFoundError"


def test_stale_schedule_blocks_training_even_on_reuse(tmp_path, monkeypatch, capsys):
    slot = datetime(2024, 3, 1, 6, tzinfo=UTC)
    inputs = {"periods": window("2023-12"), "pipeline_fingerprint": "test"}
    splits = {
        "train": {"latest_replay_date": "2023-12-31"},
        "val": {"latest_replay_date": "2024-01-31"},
        "test": {"latest_replay_date": "2024-02-28"},
    }
    prepare = Mock(return_value={"data_audit": {"splits": splits}})
    run = Mock(
        return_value={"run_id": "reuse", "accepted": False, "reused_model": True}
    )
    monkeypatch.setattr(
        pipeline, "flow_run", SimpleNamespace(id="test", scheduled_start_time=slot)
    )
    monkeypatch.setattr(pipeline, "LOCK_DIR", tmp_path)
    monkeypatch.setattr(pipeline, "OUTPUT_ROOT", tmp_path)
    monkeypatch.setattr(pipeline, "input_manifest", Mock(return_value=inputs))
    monkeypatch.setattr(pipeline, "check_mlflow_availability", Mock())
    monkeypatch.setattr(pipeline, "prepare_partition", prepare)
    monkeypatch.setattr(pipeline, "run_partition", run)

    with pytest.raises(ValueError, match="Stale"):
        pipeline.training_pipeline.fn(train_month=None, register=True)
    run.assert_not_called()
    event = json.loads(capsys.readouterr().err)
    assert event["failed_stage"] == "input_freshness"
    assert event["scheduled_for"] == slot.isoformat()
    assert event["input_lag_days"] == 1 and event["lag_months"] == 0

    pipeline.training_pipeline.fn(train_month="2023-12")
    assert "scheduled_for" not in json.loads(capsys.readouterr().err)
    splits["test"]["latest_replay_date"] = "2024-02-29"
    pipeline.training_pipeline.fn(train_month=None)
    event = json.loads(capsys.readouterr().err)
    assert event["input_lag_days"] == 0 and event["outcome"] == "succeeded"
    assert run.call_count == 2


def test_backfill_reports_failed_month_and_finishes_others(monkeypatch):
    seen = []

    def run(command, **kwargs):
        assert command[1:4] == ["-m", "module03.pipeline", "--train-month"]
        assert command[5:] == [
            "--health-retries",
            "0",
            "--request-timeout",
            "7",
            "--timeout-seconds",
            "10",
            "--register",
        ]
        seen.append(command[4])
        return SimpleNamespace(returncode=int(command[4] == "2023-12"))

    monkeypatch.setattr(orchestration.subprocess, "run", run)
    with pytest.raises(SystemExit, match="Failed training months: 2023-12"):
        orchestration.main(
            None,
            [
                "--backfill",
                "2023-12",
                "2024-01",
                "--register",
                "--health-retries",
                "0",
                "--request-timeout",
                "7",
                "--timeout-seconds",
                "10",
            ],
        )
    assert seen == ["2023-12", "2024-01"]


@pytest.mark.parametrize(
    "options",
    [
        ["--timeout-seconds", "0"],
        ["--health-retries", "-1"],
        ["--lag-months", "2"],
        ["--backfill", "2023-01", "2023-03", "--concurrency", "0"],
        ["--serve", "--train-month", "2023-01"],
    ],
)
def test_invalid_cli_stops_before_submitting(options):
    with pytest.raises(SystemExit) as exc:
        orchestration.main(None, options)
    assert exc.value.code == 2


@pytest.fixture
def partition(tmp_path, monkeypatch):
    # Keep input paths relative to the project, like the full pipeline.
    from module02 import preprocess_data

    raw = tmp_path / "module02/data"
    raw.mkdir(parents=True)
    for month in window("2023-12").values():
        start = pd.Timestamp(month + "-01")
        pd.DataFrame(
            {
                "lpep_pickup_datetime": [start, start],
                "lpep_dropoff_datetime": start + pd.to_timedelta([9, 11], unit="m"),
                "PULocationID": [1, 2 if month == "2023-12" else 3],
                "DOLocationID": [3, 4],
                "trip_distance": [1.2, 2.0],
            }
        ).to_parquet(raw / f"green_tripdata_{month}.parquet")
    for name in (
        "uv.lock",
        "module02/preprocess_data.py",
        "module03/pipeline.py",
        "module03/reliability.py",
        "src",
    ):
        target = tmp_path / name
        target.parent.mkdir(parents=True, exist_ok=True)
        if name == "src":
            target.symlink_to(pipeline.PROJECT_DIR / name)
        else:
            shutil.copyfile(pipeline.PROJECT_DIR / name, target)
    monkeypatch.setattr(pipeline, "PROJECT_DIR", tmp_path)
    monkeypatch.setattr(pipeline, "RAW_DATA_DIR", raw)
    monkeypatch.setattr(
        pipeline, "PREPROCESS_SCRIPT", tmp_path / "module02/preprocess_data.py"
    )
    monkeypatch.setattr(pipeline, "__file__", str(tmp_path / "module03/pipeline.py"))
    monkeypatch.setattr(pipeline, "LOCK_DIR", tmp_path / "locks")
    monkeypatch.setattr(preprocess_data, "ROOT", tmp_path)
    monkeypatch.setattr(pipeline, "capture_lineage", pipeline.capture_lineage.fn)
    inputs = pipeline.input_manifest("2023-12")
    target = tmp_path / "output" / inputs["pipeline_fingerprint"]
    return target, inputs


def test_partial_output_is_rebuilt_and_damaged_final_output_is_rejected(
    partition, monkeypatch
):
    target, inputs = partition

    def interrupt(stage, month, timeout, fd):
        (Path(stage) / "train.pkl").write_bytes(b"partial")
        raise subprocess.TimeoutExpired("preprocess", timeout)

    def finish(stage, month, timeout, fd):
        assert not (Path(stage) / "train.pkl").exists()
        prepare_replay(pipeline.RAW_DATA_DIR, Path(stage), month)

    monkeypatch.setattr(pipeline, "preprocess_data", interrupt)
    with pytest.raises(subprocess.TimeoutExpired):
        pipeline.prepare_partition(target, inputs, 3, 0)
    assert not target.exists()
    monkeypatch.setattr(pipeline, "preprocess_data", finish)
    manifest = pipeline.prepare_partition(target, inputs, 3, 0)
    assert manifest["periods"] == window("2023-12")
    assert json.loads((target / "manifest.json").read_text()) == manifest
    with pytest.raises(ValueError, match="tuning study"):
        checked_audit(target)
    monkeypatch.setattr(pipeline, "preprocess_data", interrupt)
    assert pipeline.prepare_partition(target, inputs, 3, 0) == manifest
    (target / "dv.pkl").write_bytes(b"changed")
    with pytest.raises(ValueError, match="dv.pkl changed"):
        pipeline.prepare_partition(target, inputs, 3, 0)


def test_release_stops_before_scoring_mixed_windows(monkeypatch, tmp_path):
    def read(source):
        periods = window("2024-01" if source.endswith("/1") else "2023-12")
        return None, {"periods": periods}

    monkeypatch.setattr(release, "load_replay", read)
    with pytest.raises(ValueError, match="same three-month window"):
        release.compare({"champion": "1", "candidate": "2"}, tmp_path)


def test_recovery_reuses_run_model_and_version_after_lost_response(
    partition, monkeypatch, tmp_path
):
    target, inputs = partition
    prepare_replay(pipeline.RAW_DATA_DIR, target, "2023-12")
    lineage = pipeline.capture_lineage(str(target), "2023-12")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("MLFLOW_DISABLE_TELEMETRY", "true")
    for name in ("MLFLOW_RUN_ID", "MLFLOW_EXPERIMENT_ID", "MLFLOW_EXPERIMENT_NAME"):
        monkeypatch.delenv(name, raising=False)
    original_tracking, original_registry = (
        mlflow.get_tracking_uri(),
        mlflow.get_registry_uri(),
    )
    database = f"sqlite:///{tmp_path}/test.db"
    monkeypatch.setattr(pipeline, "TRACKING_URI", database)
    # Run real task bodies in process, skipping the Prefect engine and its server.
    for name in (
        "train_model",
        "evaluate_model",
        "record_experiment",
        "register_model",
    ):
        fn = getattr(pipeline, name).fn
        monkeypatch.setattr(
            pipeline, name, SimpleNamespace(with_options=Mock(return_value=fn))
        )
    monkeypatch.setattr(pipeline, "quality_gate", reliability.quality_decision)
    register = mlflow.register_model

    def lost(**kwargs):
        register(**kwargs)
        raise TimeoutError("response lost")

    try:
        mlflow.set_tracking_uri(database)
        mlflow.set_registry_uri(database)
        # MLflow links a model to the run before the first upload. A retry
        # must fill that model without duplicating either the link or the ID.
        interrupted = []

        def fail_upload(self, model_id, *args, **kwargs):
            interrupted.append(model_id)
            raise TimeoutError("upload interrupted")

        with monkeypatch.context() as patch:
            patch.setattr(mlflow.MlflowClient, "log_model_artifacts", fail_upload)
            with pytest.raises(TimeoutError, match="upload interrupted"):
                pipeline.run_partition(lineage, target, "upload", False, 10)
        first = pipeline.run_partition(lineage, target, "log-only", False, 10)
        assert first["model_uri"] == f"models:/{interrupted[0]}"
        assert first["registered_version"] is None
        monkeypatch.setattr(pipeline, "train_model", None)
        monkeypatch.setattr(mlflow, "register_model", lost)
        with pytest.raises(TimeoutError, match="response lost"):
            pipeline.run_partition(lineage, target, "lost", True, 10)
        final = pipeline.run_partition(lineage, target, "resumed", True, 10)
        assert final["registered_version"] == "1"
        assert final["reused_model"] and not final["created_new_version"]
        for name in ("run_id", "model_uri", "rmse", "output_dir"):
            assert final[name] == first[name]
        client = mlflow.MlflowClient()
        exp = client.get_experiment_by_name(pipeline.PIPELINE_EXPERIMENT)
        assert len(client.search_runs([exp.experiment_id])) == 1
        assert len(client.search_logged_models([exp.experiment_id])) == 1
        assert len(client.search_model_versions()) == 1
        assert (
            client.get_run(final["run_id"]).data.tags["latest_prefect_flow_run_id"]
            == "resumed"
        )
        result = release.compare(
            {"candidate": "1"}, pipeline.RAW_DATA_DIR, holdout=True
        )
        assert list(result["scores"]) == ["2024-01", "2024-02"]
    finally:
        mlflow.set_registry_uri(original_registry)
        mlflow.set_tracking_uri(original_tracking)
