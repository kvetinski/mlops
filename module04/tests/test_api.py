"""Black-box integration tests for the running taxi-duration inference API.

Start the container first. These tests do not download model artifacts or
interact with MLflow; they exercise the real HTTP server.
"""

import json
import math
import os
from concurrent.futures import ThreadPoolExecutor
from urllib.error import HTTPError
from urllib.request import ProxyHandler, Request, build_opener
from uuid import UUID, uuid4

import pytest

pytestmark = pytest.mark.integration

BASE_URL = os.environ.get("TAXI_API_URL", "http://127.0.0.1:8001").rstrip("/")
EXPECTED_MINUTES = float(os.environ.get("TAXI_EXPECTED_MINUTES", "18.61"))
TIMEOUT_SECONDS = 10
VALID_TRIP = {
    "PULocationID": 161,
    "DOLocationID": 141,
    "trip_distance": 3.5,
}

# Disable environment-based proxies for localhost/container tests.
_OPENER = build_opener(ProxyHandler({}))


def request_json(
    path: str, payload: dict | None = None, *, key: str | None = None
) -> tuple[int, dict]:
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    request = Request(
        f"{BASE_URL}{path}",
        data=data,
        headers={"Content-Type": "application/json"} if data is not None else {},
        method="POST" if data is not None else "GET",
    )
    if key:
        request.add_header("Idempotency-Key", key)
    try:
        with _OPENER.open(request, timeout=TIMEOUT_SECONDS) as response:
            return response.status, json.load(response)
    except HTTPError as exc:
        with exc:
            return exc.code, json.load(exc)


def test_health_check():
    status, result = request_json("/health")
    assert status == 200
    assert result["status"] == "ok"
    assert result["model"].startswith("models:/")
    assert result["model"].rsplit("/", 1)[-1].isdigit()


def test_trace_headers_and_prediction_metrics():
    trace_id = uuid4().hex
    correlation = str(uuid4())
    request = Request(
        BASE_URL + "/v1/predict",
        data=json.dumps(VALID_TRIP).encode(),
        headers={
            "Content-Type": "application/json",
            "X-Correlation-ID": correlation,
            "traceparent": f"00-{trace_id}-0123456789abcdef-01",
        },
    )
    with _OPENER.open(request, timeout=TIMEOUT_SECONDS) as response:
        assert response.headers["x-trace-id"] == trace_id
        assert response.headers["x-correlation-id"] == correlation
        prediction_id = json.load(response)["prediction_id"]
    with _OPENER.open(BASE_URL + "/metrics", timeout=TIMEOUT_SECONDS) as response:
        metrics = response.read().decode()
    assert 'taxi_http_requests_total{route="/v1/predict",status="200"}' in metrics
    assert "taxi_http_request_duration_seconds_bucket{" in metrics
    for outcome in ("good", "slow", "error"):
        assert f'taxi_prediction_slo_total{{outcome="{outcome}"}}' in metrics
    assert "process_cpu_seconds_total" in metrics
    assert not any(value in metrics for value in (correlation, trace_id, prediction_id))


def test_probes_and_versioned_model_identity():
    assert request_json("/livez") == (200, {"status": "ok"})
    assert request_json("/readyz") == (200, {"status": "ready"})
    status, model = request_json("/v1/model")
    assert status == 200
    assert model["uri"] == request_json("/health")[1]["model"]
    assert model["uri"] == f"models:/{model['name']}/{model['version']}"
    assert len(bytes.fromhex(model["sha256"])) == 32
    first, second = [request_json("/v1/predict", VALID_TRIP) for _ in range(2)]
    for code, result in (first, second):
        assert code == 200
        assert UUID(result["prediction_id"]).version == 4
        assert result["model"] == model
        assert result["duration_minutes"] == pytest.approx(EXPECTED_MINUTES, abs=0.05)
    assert first[1]["prediction_id"] != second[1]["prediction_id"]


def test_concurrent_keyed_retries():
    key = str(uuid4())
    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(
            pool.map(
                lambda _: request_json("/v1/predict", VALID_TRIP, key=key), range(8)
            )
        )
    status, body = results[0]
    assert status == 200 and all(r == results[0] for r in results)
    updated = request_json("/v1/predict", {**VALID_TRIP, "trip_distance": 1}, key=key)
    assert updated[1]["prediction_id"] != body["prediction_id"]


def test_versioned_request_limits():
    assert request_json("/v1/predict", VALID_TRIP, key="invalid")[0] == 422
    assert request_json("/v1/predict", {**VALID_TRIP, "unexpected": True})[0] == 422
    assert (
        request_json("/v1/predict", {**VALID_TRIP, "unexpected": "x" * 4096})[0] == 413
    )


def test_known_prediction_regression():
    status, result = request_json("/predict", VALID_TRIP)
    assert status == 200
    predicted = result["duration_minutes"]
    assert isinstance(predicted, (float, int))
    assert math.isfinite(predicted)
    assert predicted == pytest.approx(EXPECTED_MINUTES, abs=0.05)


def test_prediction_is_deterministic():
    results = [request_json("/predict", VALID_TRIP) for _ in range(3)]
    assert all(status == 200 for status, _ in results)
    values = [result["duration_minutes"] for _, result in results]
    assert values[0] == pytest.approx(values[1], abs=1e-9)
    assert values[0] == pytest.approx(values[2], abs=1e-9)


@pytest.mark.parametrize(
    "updates",
    [
        {"trip_distance": 0},
        {"trip_distance": -1},
        {"trip_distance": 101},
        {"PULocationID": 0},
        {"DOLocationID": -1},
        {"trip_distance": "not-a-number"},
        {"trip_distance": "Infinity"},
        {"trip_distance": float("inf")},
    ],
)
def test_invalid_values_return_422(updates):
    status, body = request_json("/predict", {**VALID_TRIP, **updates})
    assert status == 422, body
    assert "detail" in body


def test_missing_field_returns_422():
    incomplete_trip = {
        key: value for key, value in VALID_TRIP.items() if key != "trip_distance"
    }
    status, body = request_json("/predict", incomplete_trip)
    assert status == 422, body


def test_concurrent_requests_return_consistent_predictions():
    with ThreadPoolExecutor(max_workers=8) as executor:
        results = list(
            executor.map(lambda _: request_json("/predict", VALID_TRIP), range(24))
        )
    assert all(status == 200 for status, _ in results), results
    values = [result["duration_minutes"] for _, result in results]
    assert all(math.isfinite(value) for value in values)
    assert max(values) - min(values) < 1e-9
