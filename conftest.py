"""Keep offline tests from exporting data to a running observability stack."""

import pytest


@pytest.fixture(autouse=True)
def isolate_telemetry(request, monkeypatch):
    if request.node.get_closest_marker("integration"):
        return
    for name in (
        "OTEL_EXPORTER_OTLP_TRACES_ENDPOINT",
        "TAXI_PUSHGATEWAY",
        "TAXI_EXPECTED_MODEL",
        "TAXI_OBSERVATION_DRILL",
        "TAXI_CORRELATION_ID",
        "TRACEPARENT",
    ):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("TAXI_RELEASE", "test-release")
