"""Exercise loopback observability. Only the separate drill job group is updated."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.error import HTTPError
from urllib.parse import urlencode
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4

from module06.homework.integration_test import fixture

HTTP = build_opener(ProxyHandler({}))
API = "http://127.0.0.1:8001"
GRAFANA = "http://127.0.0.1:3002"
PROMETHEUS = "http://127.0.0.1:9090"
JAEGER = "http://127.0.0.1:16686"
OTLP = "http://127.0.0.1:4318/v1/traces"
GATEWAY = "http://127.0.0.1:9091"
RUNBOOK = "docs/operations/runbooks/runtime.md"


def get(url):
    with HTTP.open(url, timeout=4) as response:
        return json.load(response)


def wait_for(call, description):
    for _ in range(30):
        try:
            result = call()
            if result:
                return result
        except HTTPError as exc:
            if exc.code != 404:
                raise
        time.sleep(1)
    raise RuntimeError(f"Timed out waiting for {description}. See {RUNBOOK}")


def query(expr):
    data = get(PROMETHEUS + "/api/v1/query?" + urlencode({"query": expr}))
    return data["data"]["result"]


def trace_event(trace_id, correlation, name, child):
    url = f"{JAEGER}/api/traces/{trace_id}"

    def complete_trace():
        traces = get(url)["data"]
        if traces:
            spans = {span["operationName"]: span for span in traces[0]["spans"]}
            if name in spans and child in spans:
                return spans

    by_name = wait_for(complete_trace, name)
    tags = {tag["key"]: tag["value"] for tag in by_name[name]["tags"]}
    assert tags["trace_id"] == trace_id and tags["correlation_id"] == correlation
    assert tags["release"] == os.environ["TAXI_RELEASE"], "Check workload TAXI_RELEASE"
    assert tags["runbook"] == RUNBOOK and Path(RUNBOOK).is_file()
    print(name, tags["release"], f"{JAEGER}/trace/{trace_id}", RUNBOOK)
    return tags


def api_check():
    correlation = str(uuid4())
    trace_id = uuid4().hex
    payload = {"PULocationID": 161, "DOLocationID": 141, "trip_distance": 3.5}
    request = Request(
        API + "/v1/predict",
        data=json.dumps(payload).encode(),
        headers={
            "Content-Type": "application/json",
            "X-Correlation-ID": correlation,
            "traceparent": f"00-{trace_id}-0123456789abcdef-01",
        },
    )
    with HTTP.open(request, timeout=10) as response:
        assert response.headers["x-correlation-id"] == correlation
        assert response.headers["x-trace-id"] == trace_id
        prediction = json.load(response)
    tags = trace_event(trace_id, correlation, "http /v1/predict", "predict")
    assert tags["prediction_id"] == prediction["prediction_id"]
    assert tags["model_sha256"] == prediction["model"]["sha256"]
    assert tags["status"] == 200 and tags["outcome"] == "succeeded"
    try:
        HTTP.open(
            Request(
                API + "/v1/predict",
                data=b"{}",
                headers={"Content-Type": "application/json"},
            ),
            timeout=4,
        )
    except HTTPError as exc:
        assert exc.code == 422
        exc.close()
    else:
        raise AssertionError("API accepted an incomplete request")


def batch_check(work):
    source = work / "input.parquet"
    fixture().to_parquet(source, index=False)
    release = os.environ["TAXI_RELEASE"]
    job = '{job="yellow-score-drill"}'
    last = "taxi_job_last_success_timestamp_seconds" + job
    status = "taxi_job_success" + job

    def run(path, success):
        correlation = str(uuid4())
        env = {
            **os.environ,
            "TAXI_CORRELATION_ID": correlation,
            "TRACEPARENT": "",
            "TAXI_OBSERVATION_DRILL": "1",
            "TAXI_PUSHGATEWAY": GATEWAY,
            "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT": OTLP,
            "INPUT_FILE_PATTERN": str(path),
            "OUTPUT_FILE_PATTERN": str(work / "predictions.parquet"),
            "MODEL_PATH": str(Path("module04/homework/model.bin").resolve()),
        }
        result = subprocess.run(
            [sys.executable, "-m", "module06.homework.batch", "2023", "1"],
            env=env,
            text=True,
            capture_output=True,
            timeout=45,
        )
        events = [
            json.loads(line)
            for line in result.stderr.splitlines()
            if line.startswith('{"timestamp"')
        ]
        assert len(events) == 1 and (result.returncode == 0) == success, result.stderr
        log = events[0]
        assert log["correlation_id"] == correlation and log["release"] == release
        assert log["outcome"] == ("succeeded" if success else "failed")
        if not success:
            tags = trace_event(
                log["trace_id"], correlation, "yellow-score", "read_input"
            )
            assert tags["outcome"] == "failed"
            assert tags["failed_stage"] == log["failed_stage"] == "read_input"
            assert tags["error_type"] == "FileNotFoundError"

    started = time.time()
    run(source, True)
    previous = wait_for(lambda: query(f"{last} >= {started}"), "fresh batch completion")
    assert query(status + " == 1")
    run(work / "missing.parquet", False)
    wait_for(lambda: query(status + " == 0"), "failed batch attempt")
    assert query(last)[0]["value"][1] == previous[0]["value"][1]


def main():
    if os.getenv("TAXI_RELEASE", "local") == "local":
        raise SystemExit("Set TAXI_RELEASE to the tested revision or image digest")
    dashboard = get(GRAFANA + "/api/dashboards/uid/taxi-runtime")["dashboard"]
    groups = get(PROMETHEUS + "/api/v1/rules")["data"]["groups"]
    rules = {
        r["name"] for g in groups if g["name"] == "taxi-reliability" for r in g["rules"]
    }
    assert {
        "taxi:prediction_budget:remaining",
        "TaxiPredictionBudgetExceeded",
        "TaxiApiUnavailable",
        "TaxiTrainingInputStale",
    } <= rules, "Check the Prometheus rule mount"
    for uid in ("taxi-prometheus", "taxi-jaeger"):
        assert get(f"{GRAFANA}/api/datasources/uid/{uid}/health")["status"] == "OK"
    api_check()
    with TemporaryDirectory() as directory:
        batch_check(Path(directory))

    for status in (200, 422):
        expr = f'taxi_http_requests_total{{route="/v1/predict",status="{status}"}} > 0'
        wait_for(lambda: query(expr), expr)
    wait_for(
        lambda: query('sum(taxi_prediction_slo_total{job="taxi-api"}) > 0'),
        "prediction attempts",
    )
    for metric in ("process_cpu_seconds_total", "process_resident_memory_bytes"):
        assert query(metric + '{job="taxi-api"}')
    assert dashboard["panels"], "No runtime panels found"
    for panel in dashboard["panels"]:
        assert panel["targets"], panel["title"]
        for target in panel["targets"]:
            query(target["expr"])
    print(f"Verified {len(dashboard['panels'])} panels and both traces")


if __name__ == "__main__":
    main()
