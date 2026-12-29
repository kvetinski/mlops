"""Correlation, safe completion events and optional local OTLP/Prometheus export."""

import json
import os
import re
import sys
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Literal
from uuid import UUID, uuid4

from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from prometheus_client import CollectorRegistry, Gauge, pushadd_to_gateway

Fields = dict[str, str | int | float | bool]
Job = Literal["yellow-score", "yellow-verify", "green-training"]
_active: ContextVar[tuple[trace.Tracer, Fields] | None] = ContextVar(
    "taxi_operation", default=None
)
RUNBOOK = "docs/operations/runbooks/runtime.md"


def correlation_id(value: str | None) -> str:
    if value and len(value) == 36:
        try:
            return str(UUID(value))
        except ValueError:
            pass
    return str(uuid4())


def emit(fields: Fields) -> None:
    """Only explicitly selected fields. Never serialize arguments or exception text."""
    try:
        # Prefect redirects print() to its own log level and formatter.
        event = {"timestamp": datetime.now(UTC).isoformat(), **fields}
        sys.stderr.write(
            json.dumps(event, allow_nan=False, separators=(",", ":")) + "\n"
        )
        sys.stderr.flush()
    except (OSError, ValueError):
        pass


def export_error(signal: str, error: Exception) -> None:
    emit(
        {"event": "export_failed", "signal": signal, "error_type": type(error).__name__}
    )


class Telemetry:
    """Own the SDK provider so MLflow and Prefect keep their tracing configuration."""

    def __init__(self, service: str) -> None:
        self.service = service
        release = os.getenv("TAXI_RELEASE", "local")
        self.release = (
            release if re.fullmatch(r"[A-Za-z0-9_.:@/-]{1,160}", release) else "local"
        )
        self.provider = TracerProvider(
            resource=Resource(
                {"service.name": service, "service.version": self.release}
            ),
            shutdown_on_exit=False,
        )
        endpoint = os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT")
        if endpoint:
            try:
                exporter = OTLPSpanExporter(endpoint=endpoint, timeout=1)
                self.provider.add_span_processor(
                    BatchSpanProcessor(exporter, schedule_delay_millis=500)
                )
            except Exception as error:
                export_error("traces", error)
        self.tracer = self.provider.get_tracer("mlops_zoomcamp")

    def close(self) -> None:
        try:
            self.provider.shutdown()
        except Exception as error:
            export_error("traces", error)

    @contextmanager
    def operation(
        self,
        name: str,
        *,
        correlation: str | None = None,
        traceparent: str = "",
        kind: trace.SpanKind = trace.SpanKind.INTERNAL,
    ) -> Iterator[Fields]:
        parent = TraceContextTextMapPropagator().extract({"traceparent": traceparent})
        start = time.perf_counter()
        with self.tracer.start_as_current_span(
            name,
            context=parent,
            kind=kind,
            record_exception=False,
            set_status_on_exception=False,
        ) as span:
            ctx = span.get_span_context()
            fields: Fields = {
                "event": name,
                "service": self.service,
                "release": self.release,
                "runbook": RUNBOOK,
                "correlation_id": correlation_id(correlation),
                "trace_id": trace.format_trace_id(ctx.trace_id),
                "span_id": trace.format_span_id(ctx.span_id),
            }
            token = _active.set((self.tracer, fields))
            try:
                yield fields
            except BaseException as error:
                fields["error_type"] = type(error).__name__
                raise
            finally:
                _active.reset(token)
                failed = "error_type" in fields or int(fields.get("status", 200)) >= 400
                if failed:
                    span.set_status(trace.StatusCode.ERROR)
                fields["outcome"] = "failed" if failed else "succeeded"
                fields["duration_seconds"] = time.perf_counter() - start
                span.set_attributes(fields)
                emit(fields)


def annotate(**attributes: str | int | float | bool) -> None:
    active = _active.get()
    if active:
        active[1].update(attributes)


@contextmanager
def stage(name: str) -> Iterator[None]:
    active = _active.get()
    if not active:
        yield
        return
    tracer, fields = active
    with tracer.start_as_current_span(
        name, record_exception=False, set_status_on_exception=False
    ) as span:
        try:
            yield
        except BaseException as error:
            fields.setdefault("failed_stage", name)
            span.set_attribute("error_type", type(error).__name__)
            span.set_status(trace.StatusCode.ERROR)
            raise


def push_result(job: Job, fields: Fields) -> None:
    gateway = os.getenv("TAXI_PUSHGATEWAY")
    if not gateway:
        return
    registry = CollectorRegistry()
    success = fields["outcome"] == "succeeded"
    Gauge("taxi_job_success", "Latest attempt completed", registry=registry).set(
        int(success)
    )
    Gauge(
        "taxi_job_duration_seconds", "Latest attempt duration", registry=registry
    ).set(float(fields["duration_seconds"]))
    if success:
        Gauge(
            "taxi_job_last_success_timestamp_seconds",
            "Latest completion",
            registry=registry,
        ).set_to_current_time()
    if "scheduled_for" in fields and "input_lag_days" in fields:
        Gauge(
            "taxi_training_input_lag_days",
            "Worst missing days at month end in the last audited scheduled window",
            registry=registry,
        ).set(int(fields["input_lag_days"]))
    if "accepted" in fields:
        Gauge(
            "taxi_training_accepted",
            "Latest evaluated model passed the quality gate",
            registry=registry,
        ).set(int(fields["accepted"]))
    # POST leaves the previous last-success timestamp in place after a failure.
    group = f"{job}-drill" if os.getenv("TAXI_OBSERVATION_DRILL") == "1" else job
    pushadd_to_gateway(gateway, job=group, registry=registry, timeout=1)


@contextmanager
def observe_job(job: Job) -> Iterator[Fields]:
    telemetry = Telemetry(job)
    fields: Fields = {}
    try:
        with telemetry.operation(
            job,
            correlation=os.getenv("TAXI_CORRELATION_ID"),
            traceparent=os.getenv("TRACEPARENT", ""),
        ) as fields:
            yield fields
    finally:
        telemetry.close()
        if fields:
            try:
                push_result(job, fields)
            except Exception as error:
                export_error("metrics", error)
