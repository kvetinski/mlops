"""Train a recoverable Green Taxi window. See python -m module03.pipeline --help."""

import json
import pickle
import shutil
import subprocess
import sys
from importlib.metadata import version
from pathlib import Path

import mlflow
import requests
from mlflow import MlflowClient
from prefect import flow, task
from prefect.cache_policies import NO_CACHE
from prefect.runtime import flow_run
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import root_mean_squared_error

from mlops_zoomcamp.config import (
    GREEN_RF_PARAMS,
    MODEL_NAME,
    PIPELINE_EXPERIMENT,
    TRACKING_URI,
)
from mlops_zoomcamp.green_data import (
    CONTRACT_VERSION,
    DEFAULT_TRAIN_MONTH,
    shift_month,
    window,
)
from mlops_zoomcamp.provenance import digest, file_digest, green_provenance
from mlops_zoomcamp.registry import log_replay
from mlops_zoomcamp.telemetry import observe_job, stage

if __package__:
    from . import reliability
else:  # Also support running python module03/pipeline.py directly.
    import reliability

PROJECT_DIR = Path(__file__).resolve().parent.parent
RAW_DATA_DIR = PROJECT_DIR / "module02" / "data"
OUTPUT_ROOT = PROJECT_DIR / "module03" / "output"
LOCK_DIR = PROJECT_DIR / "module03" / ".locks"
PREPROCESS_SCRIPT = PROJECT_DIR / "module02" / "preprocess_data.py"

THRESHOLD = 5.5  # Learning exercise, NOT a production model-promotion standard
MODEL_PARAMS = GREEN_RF_PARAMS
EXPECTED_OUTPUTS = ("train.pkl", "val.pkl", "test.pkl", "dv.pkl", "data_audit.json")


def git_revision() -> str | None:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=PROJECT_DIR,
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
    except (FileNotFoundError, subprocess.CalledProcessError):
        return None


def should_retry_health_check(_task, _task_run, state) -> bool:
    """Retry only connection/timeouts or selected transient HTTP codes."""
    try:
        state.result()
    except Exception as exc:
        return reliability.is_retryable_health_error(exc)
    return False


@task(
    name="preprocess-data",
    retries=0,
    cache_policy=NO_CACHE,
    persist_result=False,
    log_prints=True,
)
def preprocess_data(
    output_dir: str, train_month: str, timeout: int, lock_fd: int
) -> None:
    # Keep the partition lock in the subprocess if its parent is killed mid-write.
    subprocess.run(
        [
            sys.executable,
            str(PREPROCESS_SCRIPT),
            "--raw_data_path",
            str(RAW_DATA_DIR),
            "--dest_path",
            output_dir,
            "--train-month",
            train_month,
        ],
        cwd=PROJECT_DIR,
        check=True,
        timeout=timeout,
        pass_fds=(lock_fd,),
    )


def file_info(path: Path) -> dict:
    if not path.is_file():
        raise FileNotFoundError(path)
    if path.stat().st_size == 0:
        raise ValueError(f"Empty file: {path}")
    return {"sha256": file_digest(path), "size_bytes": path.stat().st_size}


def input_manifest(train_month: str) -> dict:
    periods = window(train_month)
    provenance = green_provenance(PROJECT_DIR)
    paths = [
        RAW_DATA_DIR / f"green_tripdata_{month}.parquet" for month in periods.values()
    ]
    paths += [
        PREPROCESS_SCRIPT,
        Path(__file__).resolve(),
        Path(__file__).with_name("reliability.py"),
    ]
    manifest = {
        "schema_version": 4,
        "periods": periods,
        "git_revision": git_revision(),
        "model_params": MODEL_PARAMS,
        "environment": {
            "source_sha256": provenance["source_sha256"],
            "environment_sha256": provenance["environment_sha256"],
            "uv_lock_sha256": provenance["environment"]["uv_lock_sha256"],
            "python": sys.version.split()[0],
            "scikit-learn": version("scikit-learn"),
            "mlflow": version("mlflow"),
            "prefect": version("prefect"),
        },
        "files": {
            path.relative_to(PROJECT_DIR).as_posix(): file_info(path) for path in paths
        },
    }
    manifest["pipeline_fingerprint"] = reliability.fingerprint_from_manifest(manifest)
    return manifest


@task(name="capture-lineage", retries=0, cache_policy=NO_CACHE, persist_result=False)
def capture_lineage(output_dir: str, train_month: str = DEFAULT_TRAIN_MONTH) -> dict:
    manifest = input_manifest(train_month)
    outputs = {name: file_info(Path(output_dir) / name) for name in EXPECTED_OUTPUTS}
    audit = json.loads((Path(output_dir) / "data_audit.json").read_text())
    if audit["contract"] != CONTRACT_VERSION:
        raise ValueError("Unexpected Green Taxi contract")
    if any(audit.get(k) != v for k, v in green_provenance(PROJECT_DIR).items()):
        raise ValueError("Preprocessing source or environment changed")
    for split, month in manifest["periods"].items():
        key = f"module02/data/green_tripdata_{month}.parquet"
        row = audit["splits"][split]
        if row["month"] != month or manifest["files"][key]["sha256"] != row["sha256"]:
            raise ValueError(f"{split} input changed after preprocessing")
    for name, info in outputs.items():
        if name.endswith(".pkl") and info["sha256"] != audit["artifacts"][name]:
            raise ValueError(f"{name} changed after preprocessing")
    return {**manifest, "data_audit": audit, "outputs": outputs}


def prepare_partition(target: Path, inputs: dict, timeout: int, lock_fd: int) -> dict:
    """Called while holding the fingerprint lock. Publish only a validated directory."""
    month = inputs["periods"]["train"]
    key = inputs["pipeline_fingerprint"]
    if target.exists():
        saved = json.loads((target / "manifest.json").read_text())
        current = capture_lineage(str(target), month)
        if (
            saved["pipeline_fingerprint"] != key
            or current["pipeline_fingerprint"] != key
        ):
            raise ValueError("Partition inputs changed while waiting for the lock")
        if reliability.fingerprint_from_manifest(saved) != key or any(
            saved[k] != current[k] for k in ("outputs", "data_audit")
        ):
            raise ValueError(f"Published partition failed integrity checks: {target}")
        print(f"Reusing verified partition {target}")
        return saved

    stage = target.with_name(f".{key}.partial")
    if stage.exists():
        shutil.rmtree(stage)
    stage.mkdir(parents=True)
    preprocess_data(str(stage), month, timeout, lock_fd)
    manifest = capture_lineage(str(stage), month)
    if manifest["pipeline_fingerprint"] != key:
        raise ValueError("Inputs changed during preprocessing. Rerun the window.")
    (stage / "manifest.json").write_text(
        json.dumps(manifest, indent=2, sort_keys=True) + "\n"
    )
    stage.rename(target)
    print(f"Published partition {target}")
    return manifest


@task(
    name="train-model",
    retries=0,
    cache_policy=NO_CACHE,
    persist_result=False,
    log_prints=True,
)
def train_model(output_dir: str) -> RandomForestRegressor:
    with (Path(output_dir) / "train.pkl").open("rb") as f:
        X_train, y_train = pickle.load(f)
    model = RandomForestRegressor(**MODEL_PARAMS)
    model.fit(X_train, y_train)
    print(f"Trained on {X_train.shape[0]:,} trips")
    return model


@task(name="evaluate-model", retries=0, cache_policy=NO_CACHE, log_prints=True)
def evaluate_model(model: RandomForestRegressor, output_dir: str) -> float:
    with (Path(output_dir) / "val.pkl").open("rb") as f:
        X_val, y_val = pickle.load(f)
    rmse = float(root_mean_squared_error(y_val, model.predict(X_val)))
    print(f"Validation RMSE: {rmse:.4f}")
    return rmse


@task(name="quality-gate", retries=0, cache_policy=NO_CACHE)
def quality_gate(rmse: float) -> bool:
    return reliability.quality_decision(rmse, THRESHOLD)


@task(
    name="check-mlflow-availability",
    retries=2,
    retry_delay_seconds=[2, 5],
    retry_condition_fn=should_retry_health_check,
    cache_policy=NO_CACHE,
    log_prints=True,
)
def check_mlflow_availability(request_timeout: int = 5) -> None:
    # Read-only check; safe to retry. Registration itself is never auto-retried.
    response = requests.get(f"{TRACKING_URI}/health", timeout=request_timeout)
    response.raise_for_status()
    print("MLflow tracking server is reachable")


def find_run(client, experiment_id, key):
    runs = client.search_runs(
        [experiment_id], filter_string=f"tags.partition_key = '{key}'", max_results=2
    )
    if len(runs) > 1:
        raise RuntimeError(
            "Multiple runs for one partition. Inspect MLflow before retrying."
        )
    return runs[0] if runs else None


def logged_model(client, experiment_id, run_id):
    models = client.search_logged_models(
        experiment_ids=[experiment_id],
        filter_string=f"source_run_id = '{run_id}'",
        max_results=2,
    )
    if len(models) > 1:
        raise RuntimeError(
            "Multiple models for one run. Inspect MLflow before retrying."
        )
    return models[0] if models else None


@task(name="log-replay", retries=0, cache_policy=NO_CACHE, persist_result=False)
def record_experiment(model, rmse, accepted, lineage, output_dir, run_id, model_id):
    client = MlflowClient()
    run = client.get_run(run_id)
    with (Path(output_dir) / "dv.pkl").open("rb") as stream:
        encoder = pickle.load(stream)
    linked = run.outputs and any(
        item.model_id == model_id for item in run.outputs.model_outputs
    )
    if linked:
        # MLflow inserts the run-to-model link before uploading artifacts. Logging
        # inside this active run again would violate the link's unique constraint.
        model_uri = log_replay(encoder, model, lineage["data_audit"], model_id=model_id)
        client.set_tag(run_id, "logged_model_uri", model_uri)
        client.set_terminated(run_id, status="FINISHED")
    else:
        with mlflow.start_run(run_id=run_id):
            mlflow.log_params(MODEL_PARAMS)
            if "val_rmse" not in run.data.metrics:
                mlflow.log_metric("val_rmse", rmse)
            mlflow.set_tag("quality_gate_passed", str(accepted).lower())
            mlflow.log_dict(lineage, "lineage/manifest.json")
            model_uri = log_replay(
                encoder, model, lineage["data_audit"], model_id=model_id
            )
            mlflow.set_tag("logged_model_uri", model_uri)
    return model_uri


@task(name="register-model", retries=0, cache_policy=NO_CACHE)
def register_model(model_uri, fingerprint, run_id, flow_id, timeout):
    version_info, created = reliability.register_once(
        client=MlflowClient(tracking_uri=TRACKING_URI),
        register_fn=mlflow.register_model,
        model_name=MODEL_NAME,
        model_uri=model_uri,
        fingerprint=fingerprint,
        run_id=run_id,
        flow_id=flow_id,
        lock_dir=LOCK_DIR,
        timeout=timeout,
    )
    return str(version_info.version), created


def run_partition(lineage, target, flow_id, register, timeout):
    mlflow.set_tracking_uri(TRACKING_URI)
    client = MlflowClient()
    with reliability.local_registry_lock(
        LOCK_DIR, "experiment:" + PIPELINE_EXPERIMENT, timeout
    ):
        experiment = mlflow.set_experiment(PIPELINE_EXPERIMENT)
    fingerprint = lineage["pipeline_fingerprint"]
    key = digest([MODEL_NAME, fingerprint])
    existing = find_run(client, experiment.experiment_id, key)
    outputs_hash = digest(lineage["outputs"])
    if existing and existing.data.tags.get("outputs_sha256") != outputs_hash:
        raise ValueError("Generated outputs differ from the recorded MLflow run")
    run = existing or client.create_run(
        experiment.experiment_id,
        run_name=f"green-{lineage['periods']['train']}-{fingerprint[:8]}",
        tags={
            "partition_key": key,
            "pipeline_fingerprint": fingerprint,
            "outputs_sha256": outputs_hash,
            "prefect_flow_run_id": flow_id,
            "orchestrator": "prefect",
            "model_name": MODEL_NAME,
            "data_contract": CONTRACT_VERSION,
            "training_period": lineage["periods"]["train"],
            "validation_period": lineage["periods"]["val"],
            "test_period": lineage["periods"]["test"],
            "registration_requested": str(register).lower(),
            "registered_version": "none",
            "created_new_version": "false",
        },
    )
    run_id = run.info.run_id
    client.set_tag(run_id, "latest_prefect_flow_run_id", flow_id)
    logged = (
        logged_model(client, experiment.experiment_id, run_id) if existing else None
    )
    reused = logged is not None and logged.status == "READY"
    if reused:
        rmse = run.data.metrics["val_rmse"]
        accepted = quality_gate(rmse)
        model_uri = f"models:/{logged.model_id}"
        if run.info.status != "FINISHED" or "logged_model_uri" not in run.data.tags:
            client.set_tag(run_id, "logged_model_uri", model_uri)
            client.set_terminated(run_id, status="FINISHED")
        print(f"Reusing logged model {model_uri}")
    else:
        if run.info.status == "FINISHED":
            raise RuntimeError(
                "Completed run lacks a ready model. Inspect MLflow before retrying."
            )
        try:
            model = train_model.with_options(timeout_seconds=timeout)(str(target))
            rmse = evaluate_model.with_options(timeout_seconds=timeout)(
                model, str(target)
            )
            accepted = quality_gate(rmse)
        except Exception:
            client.set_terminated(run_id, status="FAILED")
            raise
        model_uri = record_experiment.with_options(timeout_seconds=timeout)(
            model,
            rmse,
            accepted,
            lineage,
            str(target),
            run_id,
            logged.model_id if logged else None,
        )
    registered, created = None, False
    if register:
        client.set_tag(run_id, "registration_requested", "true")
        if accepted:
            registered, created = register_model.with_options(timeout_seconds=timeout)(
                model_uri, fingerprint, run_id, flow_id, timeout
            )
            client.set_tag(run_id, "registered_version", registered)
            client.set_tag(run_id, "created_new_version", str(created).lower())
    result = {
        "rmse": rmse,
        "accepted": accepted,
        "output_dir": str(target),
        "run_id": run_id,
        "model_uri": model_uri,
        "reused_model": reused,
        "registered_version": registered,
        "created_new_version": created,
    }
    print(result)
    return result


@flow(name="green-taxi-training-pipeline", log_prints=True, retries=0)
def training_pipeline(
    register: bool = False,
    train_month: str | None = DEFAULT_TRAIN_MONTH,
    lag_months: int = 0,
    health_retries: int = 2,
    request_timeout: int = 5,
    timeout_seconds: int = 300,
) -> dict:
    flow_id = str(flow_run.id)
    with observe_job("green-training") as fields:
        fields["prefect_flow_id"] = flow_id
        with stage("training_inputs"):
            if (
                min(request_timeout, timeout_seconds) <= 0
                or lag_months < 0
                or not 0 <= health_retries <= 50
            ):
                raise ValueError(
                    "Expected positive timeouts, nonnegative lag and 0 to 50 retries"
                )
            if train_month is None:
                fields["scheduled_for"] = flow_run.scheduled_start_time.isoformat()
                fields["lag_months"] = lag_months
                train_month = shift_month(
                    flow_run.scheduled_start_time.strftime("%Y-%m"), -3 - lag_months
                )
            fields["partition"] = window(train_month)["train"]
            inputs = input_manifest(train_month)
            fingerprint = inputs["pipeline_fingerprint"]
            fields["fingerprint"] = fingerprint
            target = OUTPUT_ROOT / train_month / fingerprint
        with stage("mlflow_health"):
            delays = [min(2 + 3 * attempt, 30) for attempt in range(health_retries)]
            check_mlflow_availability.with_options(
                retries=health_retries, retry_delay_seconds=delays or 0
            )(request_timeout)
        with reliability.local_registry_lock(
            LOCK_DIR, "partition:" + fingerprint, timeout_seconds
        ) as fd:
            with stage("prepare_partition"):
                lineage = prepare_partition(target, inputs, timeout_seconds, fd)
            if "scheduled_for" in fields:
                with stage("input_freshness"):
                    reliability.check_freshness(
                        inputs["periods"], lineage["data_audit"]["splits"], fields
                    )
            with stage("run_partition"):
                result = run_partition(
                    lineage, target, flow_id, register, timeout_seconds
                )
        fields.update(
            mlflow_run_id=result["run_id"],
            accepted=bool(result["accepted"]),
            reused=bool(result["reused_model"]),
        )
        return result


if __name__ == "__main__":
    if __package__:
        from .orchestration import main
    else:
        from orchestration import main
    main(training_pipeline)
