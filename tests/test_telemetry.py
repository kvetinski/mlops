"""Exercise the real OpenTelemetry SDK without network services."""

import asyncio
import json
from pathlib import Path
from types import SimpleNamespace
from uuid import UUID, uuid4

import httpx
import pytest
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from opentelemetry.trace import StatusCode

from mlops_zoomcamp import telemetry
from module04 import api


def test_trace_parent_stage_and_event_are_redacted(capsys):
    client = telemetry.Telemetry("yellow-score")
    memory = InMemorySpanExporter()
    client.provider.add_span_processor(SimpleSpanProcessor(memory))
    trace_id = uuid4().hex
    with pytest.raises(ValueError, match="private-path"):
        with client.operation(
            "score", traceparent=f"00-{trace_id}-0123456789abcdef-01"
        ):
            with telemetry.stage("score"):
                with telemetry.stage("read_input"):
                    raise ValueError("private-path")
    client.close()
    line = capsys.readouterr().err
    log = json.loads(line)
    assert log["trace_id"] == trace_id
    assert log["outcome"] == "failed"
    assert log["release"] == "test-release"
    assert log["failed_stage"] == "read_input"
    assert Path(log["runbook"]).is_file()
    assert UUID(log["correlation_id"]).version == 4
    read, score, root = memory.get_finished_spans()
    assert root.parent.span_id == int("0123456789abcdef", 16)
    assert read.parent == score.context and score.parent == root.context
    assert root.attributes["correlation_id"] == log["correlation_id"]
    assert root.attributes["error_type"] == "ValueError"
    assert "private-path" not in line
    for span in (read, score, root):
        assert span.status.status_code == StatusCode.ERROR
        assert "private-path" not in span.to_json()


def test_http_events_include_validation_and_limit_errors(monkeypatch, capsys):
    correlation = str(uuid4())
    trace_id = uuid4().hex
    metadata = SimpleNamespace(uri="models:/taxi/17", sha256="e" * 64)
    monkeypatch.setattr(api, "load_package", lambda: (object(), metadata))

    async def run():
        async with api.lifespan(api.app):
            transport = httpx.ASGITransport(app=api.app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                response = await client.post(
                    "/v1/predict",
                    json={"private-field": "not-for-logs"},
                    headers={
                        "X-Correlation-ID": correlation,
                        "traceparent": f"00-{trace_id}-0123456789abcdef-01",
                    },
                )
                assert response.status_code == 422
                assert response.headers["x-correlation-id"] == correlation
                assert response.headers["x-trace-id"] == trace_id
                response = await client.post(
                    "/predict", content=b"a" * 4097, headers={"x-correlation-id": "bad"}
                )
                assert response.status_code == 413
                assert UUID(response.headers["x-correlation-id"]).version == 4
                assert (await client.get("/private-route")).status_code == 404
                metrics = (await client.get("/metrics")).text
                assert 'route="other",status="404"' in metrics
                assert 'route="/v1/predict",status="422"' in metrics
                assert 'route="/predict",status="413"' in metrics
                assert (
                    'taxi_http_request_duration_seconds_count{route="/predict"}'
                    in metrics
                )
                assert "process_resident_memory_bytes" in metrics
                assert not any(
                    key in metrics
                    for key in (
                        trace_id,
                        correlation,
                        "private-route",
                        "models:/",
                        "/metrics",
                    )
                )

    asyncio.run(run())
    logs = capsys.readouterr().err
    assert "private-" not in logs and "not-for-logs" not in logs
    events = [json.loads(line) for line in logs.splitlines()]
    assert [event["status"] for event in events] == [422, 413, 404]
    assert events[0]["trace_id"] == trace_id
    assert events[0]["model_uri"] == metadata.uri
    assert events[0]["model_sha256"] == metadata.sha256


def test_unexpected_http_failure_has_trace_and_safe_response(monkeypatch, capsys):
    async def fail(_request, _error):
        raise RuntimeError("private failure")

    # Force a failure in the async validation handler, before inference.
    monkeypatch.setitem(api.app.exception_handlers, api.RequestValidationError, fail)
    monkeypatch.setattr(api.app, "middleware_stack", None)
    monkeypatch.setattr(api, "load_package", lambda: (object(), None))

    async def run():
        async with api.lifespan(api.app):
            transport = httpx.ASGITransport(app=api.app, raise_app_exceptions=False)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://test"
            ) as client:
                return await client.post("/predict", json={})

    response = asyncio.run(run())
    log = json.loads(capsys.readouterr().err)
    assert response.status_code == log["status"] == 500
    assert log["trace_id"] == response.headers["x-trace-id"]
    assert log["error_type"] == "RuntimeError"
    assert "private failure" not in response.text + str(log)


def test_job_post_preserves_last_success_and_separates_quality(monkeypatch):
    observed = []

    def receive(gateway, job, registry, timeout):
        assert gateway == "http://localhost:9091" and timeout == 1
        observed.append((job, {m.name: m.samples[0].value for m in registry.collect()}))

    monkeypatch.setenv("TAXI_PUSHGATEWAY", "http://localhost:9091")
    monkeypatch.setattr(telemetry, "pushadd_to_gateway", receive)
    with telemetry.observe_job("green-training") as event:
        event.update(
            accepted=False, scheduled_for="2024-03-01T06:00:00Z", input_lag_days=0
        )
    with pytest.raises(OSError):
        with telemetry.observe_job("green-training") as event:
            event.update(scheduled_for="2024-04-01T06:00:00Z", input_lag_days=1)
            raise OSError
    assert observed[0][0] == observed[1][0] == "green-training"
    success, failed = observed[0][1], observed[1][1]
    assert success["taxi_job_success"] == 1
    assert success["taxi_training_accepted"] == 0
    assert success["taxi_training_input_lag_days"] == 0
    assert failed["taxi_training_input_lag_days"] == 1
    assert success["taxi_job_last_success_timestamp_seconds"] > 0
    assert failed["taxi_job_success"] == 0
    assert "taxi_job_last_success_timestamp_seconds" not in failed


def test_unreachable_exporters_do_not_change_job_outcomes(monkeypatch, capsys):
    def offline(*args, **kwargs):
        raise OSError("private endpoint")

    monkeypatch.setenv("TAXI_PUSHGATEWAY", "unused")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT", "unused")
    monkeypatch.setattr(telemetry, "pushadd_to_gateway", offline)
    monkeypatch.setattr(telemetry, "OTLPSpanExporter", offline)
    with telemetry.observe_job("yellow-score"):
        pass
    with pytest.raises(FileNotFoundError):
        with telemetry.observe_job("yellow-score"):
            raise FileNotFoundError
    logs = capsys.readouterr().err
    assert "private endpoint" not in logs
    assert logs.count("export_failed") == 4
