"""Rehearse a release incident with synthetic trips and a disposable local registry."""

import json
import os
import socket
import subprocess
import time
from collections import Counter
from contextlib import chdir, contextmanager, redirect_stderr
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory, mkdtemp
from threading import Thread
from unittest.mock import patch

import httpx
import mlflow
import pandas as pd
import requests
import uvicorn
from prometheus_client.parser import text_string_to_metric_families
from sklearn.ensemble import RandomForestRegressor

from mlops_zoomcamp.green_data import DISTANCE, DO, DROPOFF, PICKUP, PU, SPLITS
from mlops_zoomcamp.registry import log_replay
from module02 import release
from module02.preprocess_data import prepare_replay
from module02.study import checked_audit, load_pickle
from module03 import pipeline, reliability
from module04 import api, package_model
from module05.src import replay
from module05.src.objectives import evaluate, read_events, service_budget
from module05.src.segment_guard import compare_pairs

ROOT = Path(__file__).resolve().parents[2]


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def trips(month, *, shifted=False, stale=False):
    # Distance predicts the training labels. Later, unseen routes take 20 minutes.
    day = pd.Period(month).end_time.normalize() - pd.Timedelta(days=int(stale))
    distances = [1, 2, 3, 4] * 10
    if shifted:
        distances = [1, 2] * 40 + [3, 4] * 10
    durations = [8, 12, 18, 22] if not shifted else [8, 12, 20, 20]
    return pd.DataFrame(
        {
            PICKUP: day,
            DROPOFF: day
            + pd.to_timedelta([durations[i - 1] for i in distances], unit="m"),
            PU: [1 if month == SPLITS["train"] or i < 3 else 7 for i in distances],
            DO: 2,
            DISTANCE: [float(i) for i in distances],
        }
    )


def prepare(work, record):
    output = work / "prepared"
    for month in SPLITS.values():
        trips(month).to_parquet(work / f"green_tripdata_{month}.parquet")
    source = work / "green_tripdata_2023-03.parquet"
    trips("2023-03").drop(columns=DISTANCE).to_parquet(source)
    try:
        prepare_replay(work, output)
    except ValueError as exc:
        require(
            "Missing required columns: trip_distance" in str(exc),
            "Unexpected schema failure",
        )
        require(not output.exists(), "Broken schema published a partition")
        record("schema_blocked", missing=DISTANCE)
    else:
        raise RuntimeError("Schema failure went undetected")

    trips("2023-03", stale=True).to_parquet(source)
    prepare_replay(work, output)
    fields = {}
    try:
        reliability.check_freshness(SPLITS, checked_audit(output)["splits"], fields)
    except ValueError:
        require(fields.get("input_lag_days") == 1, "Wrong stale partition")
        record("stale_input_blocked", **fields)
    else:
        raise RuntimeError("Stale input accepted")

    trips("2023-03").to_parquet(source)
    prepare_replay(work, output)
    audit = checked_audit(output)
    reliability.check_freshness(SPLITS, audit["splits"], fields)
    record("inputs_restored", **fields)
    return output, audit


def register(output, audit, depth):
    features, labels = load_pickle("train.pkl", output)
    forest = RandomForestRegressor(
        max_depth=depth, n_estimators=5, bootstrap=False, random_state=42
    ).fit(features, labels)
    with mlflow.start_run():
        source = log_replay(load_pickle("dv.pkl", output), forest, audit)
        return str(mlflow.register_model(source, release.MODEL_NAME).version)


@contextmanager
def serve(directory):
    # Bind before startup so parallel drills cannot accidentally contact a different API.
    with socket.socket() as sock, patch.object(api, "ARTIFACTS_DIR", directory):
        sock.bind(("127.0.0.1", 0))
        server = uvicorn.Server(
            uvicorn.Config(api.app, log_level="warning", access_log=False)
        )
        thread = Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 30
            while not server.started:
                require(
                    thread.is_alive() and time.monotonic() < deadline,
                    "API startup failed",
                )
                time.sleep(0.02)
            with httpx.Client(
                base_url=f"http://127.0.0.1:{sock.getsockname()[1]}",
                trust_env=False,
                timeout=5,
            ) as client:
                require(client.get("/readyz").status_code == 200, "Unready API")
                yield client
        finally:
            server.should_exit = True
            thread.join(timeout=10)
            require(not thread.is_alive(), "API did not stop")


def counters(client):
    metrics = client.get("/metrics").raise_for_status().text
    return Counter(
        {
            s.labels["outcome"]: int(s.value)
            for family in text_string_to_metric_families(metrics)
            for s in family.samples
            if s.name == "taxi_prediction_slo_total"
        }
    )


def sample(client, frame, version):
    meta = api.ModelMetadata(**client.get("/v1/model").raise_for_status().json())
    require(meta.version == version, "Registry and served version differ")
    inputs, keys = replay.events(frame, "2024-03", "incident-fixture")
    predictions = {}
    for key, row in zip(keys, inputs.to_dict("records"), strict=True):
        response = client.post(
            "/v1/predict", json=row, headers={"Idempotency-Key": str(key)}
        )
        result = api.ReplayPrediction(**response.raise_for_status().json())
        require(result.model == meta, "Model changed within the cohort")
        require(
            result.prediction_id
            == api.keyed_prediction_id(key, api.ReplayTrip(**row), meta),
            "Unexpected prediction identity",
        )
        predictions[key] = result.duration_minutes
    return meta, predictions


def dependency_failure(client, record):
    class Unavailable(BaseHTTPRequestHandler):
        def do_GET(self):
            self.send_error(503)

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Unavailable) as endpoint:
        thread = Thread(target=endpoint.serve_forever, daemon=True)
        thread.start()
        try:
            with patch.object(
                pipeline, "TRACKING_URI", f"http://127.0.0.1:{endpoint.server_port}"
            ):
                try:
                    pipeline.check_mlflow_availability.fn(2)
                except requests.HTTPError as exc:
                    require(
                        reliability.is_retryable_health_error(exc),
                        "Expected transient outage",
                    )
                else:
                    raise RuntimeError("Missing dependency failure")
                result = client.post("/v1/predict", json={PU: 1, DO: 2, DISTANCE: 1.0})
                result.raise_for_status()
                record(
                    "tracking_probe_failed",
                    status=503,
                    serving_status=result.status_code,
                )
        finally:
            endpoint.shutdown()
            thread.join()


def service_failure(client, record):
    before = counters(client)
    body = {PU: 1, DO: 2, DISTANCE: 1.0}
    # Faults are scoped to the temporary in-process worker. No HTTP injection controls.
    with patch.object(api.app.state, "model", None):
        failed = client.post("/v1/predict", json=body)
        require(failed.status_code == 503, "Missing availability failure")
    model = api.app.state.model
    predict = model.predict

    def slow(frame):
        time.sleep(0.15)
        return predict(frame)

    with patch.object(model, "predict", slow):
        for _ in range(5):
            delayed = client.post("/v1/predict", json=body)
            delayed.raise_for_status()
    for _ in range(94):
        client.post("/v1/predict", json=body).raise_for_status()
    counts = counters(client) - before
    result = service_budget(counts)
    require(
        counts["slow"] >= 5
        and counts["error"] == 1
        and result["total"] == 100
        and result["status"] == "breach",
        "Failed to detect service degradation",
    )
    record(
        "service_budget_breached",
        sample=result,
        counts=dict(counts),
        error_trace=failed.headers["x-trace-id"],
        slow_trace=delayed.headers["x-trace-id"],
    )


def exercise(work, record):
    uri = f"sqlite:///{work}/registry.db"
    mlflow.set_tracking_uri(uri)
    mlflow.set_registry_uri(uri)
    mlflow.set_experiment("rehearsal")
    registry = mlflow.MlflowClient()
    release.LOCK_DIR = work / "locks"
    output, audit = prepare(work, record)
    previous = register(output, audit, 1)
    candidate = register(output, audit, 4)
    require(
        not release.compare({"candidate": previous}, work)["rejections"],
        "Bootstrap rejected",
    )
    release.switch(registry, None, previous)
    directory = work / "api"
    package_model.install(previous, directory)
    frame = trips("2024-03", shifted=True)
    with serve(directory) as client:
        original, baseline = sample(client, frame, previous)
        vocabulary = api.app.state.model.named_steps["encoder"].vocabulary_
        record("baseline", model=original.model_dump())
        dependency_failure(client, record)

    comparison = release.compare({"candidate": candidate, "champion": previous}, work)
    require(not comparison["rejections"], "Candidate failed validation")
    record("validated", scores=comparison["scores"][SPLITS["val"]])
    release.switch(registry, previous, candidate)
    package_model.install(candidate, directory)
    with serve(directory) as client:
        current, predicted = sample(client, frame, candidate)
        require(current.sha256 != original.sha256, "Model did not change")
        record("candidate_serving", model=current.model_dump())
        service_failure(client, record)
        inputs, keys = replay.events(frame, "2024-03", "incident-fixture")
        labels = {
            key: y
            for key, _, y in replay.outcomes(
                frame, "2024-03", "incident-fixture", datetime(2024, 4, 3)
            )
        }
        report = compare_pairs(
            (
                f"PU_DO={pu}_{do}" in vocabulary,
                baseline[key],
                predicted[key],
                key in labels,
                labels.get(key),
            )
            for key, pu, do in zip(keys, inputs[PU], inputs[DO], strict=True)
        )
        require(
            report["regressions"] == ["unseen"],
            "Expected only unseen routes to regress",
        )
        record("segment_regression", **report)
        require(
            release.aliases(registry).get("previous") == previous,
            "Rollback target changed",
        )
        release.switch(registry, candidate, previous, rollback=True)
        require(
            release.aliases(registry) == {"champion": previous},
            "Unexpected rollback aliases",
        )
        served = client.get("/v1/model").raise_for_status().json()
        require(
            served["sha256"] == current.sha256,
            "Alias edit unexpectedly changed serving",
        )
        record("alias_rolled_back", champion=previous, still_serving=served["version"])
    package_model.install(previous, directory)
    with serve(directory) as client:
        restored, results = sample(client, frame, previous)
        require(
            restored == original and results == baseline,
            "Recovery did not reproduce the previous release",
        )
        record("recovery_verified", model=restored.model_dump(), matched=len(results))


def main():
    output = ROOT / "build"
    output.mkdir(exist_ok=True)
    report = Path(mkdtemp(prefix="incident.", dir=output))
    print(f"Incident evidence: {report}", flush=True)
    start = time.monotonic()

    def record(event, **values):
        entry = dict(
            event=event,
            timestamp=datetime.now(UTC).isoformat(),
            elapsed_seconds=round(time.monotonic() - start, 3),
            **values,
        )
        with (report / "timeline.jsonl").open("a") as stream:
            stream.write(json.dumps(entry, allow_nan=False) + "\n")
        print(event, flush=True)

    revision = subprocess.check_output(
        ["git", "rev-parse", "HEAD"], cwd=ROOT, text=True
    ).strip()
    if subprocess.check_output(["git", "status", "--porcelain"], cwd=ROOT):
        revision += "-dirty"
    os.environ["TAXI_RELEASE"] = revision
    record("started", revision=revision, synthetic=True)
    logs = report / "worker.log"
    try:
        with (
            TemporaryDirectory() as temp,
            chdir(temp),
            logs.open("w") as stream,
            redirect_stderr(stream),
        ):
            exercise(Path(temp), record)
        summary = evaluate(read_events([logs]), datetime.now(UTC), 0)["service"]
        require(
            summary["total"] == 401 and summary["status"] == "breach",
            "Unexpected drill budget",
        )
        record("service_window", **summary)
    except Exception as exc:
        record("drill_failed", error_type=type(exc).__name__)
        raise


if __name__ == "__main__":
    main()
