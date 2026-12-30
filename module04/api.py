"""Serve a validated, local Green Taxi replay model."""

import json
import math
import os
import pickle
import time
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import mlflow.sklearn
import pandas as pd
import yaml
from fastapi import FastAPI, Header, HTTPException, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from opentelemetry.trace import SpanKind
from prometheus_client import (
    CONTENT_TYPE_LATEST,
    CollectorRegistry,
    Counter,
    Histogram,
    ProcessCollector,
    generate_latest,
)
from pydantic import BaseModel, ConfigDict, Field
from starlette.datastructures import Headers, MutableHeaders
from starlette.types import ASGIApp, Receive, Scope, Send

from mlops_zoomcamp.features import MAX_DISTANCE_MILES
from mlops_zoomcamp.provenance import digest, file_digest
from mlops_zoomcamp.registry import load_replay
from mlops_zoomcamp.replay import EXAMPLE, bundle, encoder_digest, feature_code_digest
from mlops_zoomcamp.telemetry import Telemetry, annotate, stage

ARTIFACTS_DIR = Path(__file__).resolve().parent / "artifacts"
MAX_BODY_BYTES = 4096
TRACKED_ROUTES = {
    "/livez",
    "/readyz",
    "/health",
    "/v1/model",
    "/predict",
    "/v1/predict",
}
METRICS = CollectorRegistry()
ProcessCollector(registry=METRICS)
PREDICTION_SLO = Counter(
    "taxi_prediction_slo",
    "Eligible POST prediction attempts by service outcome",
    ["outcome"],
    registry=METRICS,
)
for outcome in ("good", "slow", "error"):
    PREDICTION_SLO.labels(outcome)


def service_outcome(status: int, elapsed: float) -> str | None:
    if 400 <= status < 500:
        return None
    if status != 200:
        return "error"
    return "good" if elapsed <= 0.1 else "slow"


REQUESTS = Counter(
    "taxi_http_requests",
    "Completed HTTP requests",
    ["route", "status"],
    registry=METRICS,
)
LATENCY = Histogram(
    "taxi_http_request_duration_seconds",
    "Time to complete an HTTP response",
    ["route"],
    registry=METRICS,
    buckets=(0.001, 0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)


class RequestTelemetry:
    """Wrap validation and the body limit as well as the prediction handler."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] != "http" or scope["path"] == "/metrics":
            return await self.app(scope, receive, send)
        state = scope["app"].state
        telemetry = getattr(state, "telemetry", None)
        if telemetry is None:
            return await self.app(scope, receive, send)
        path = scope["path"]
        route = path if path in TRACKED_ROUTES else "other"
        headers = Headers(scope=scope)
        start = time.perf_counter()
        status = 500
        with telemetry.operation(
            f"http {route}",
            kind=SpanKind.SERVER,
            correlation=headers.get("x-correlation-id"),
            traceparent=headers.get("traceparent", ""),
        ) as fields:
            scope["taxi_headers"] = {
                "X-Correlation-ID": fields["correlation_id"],
                "X-Trace-ID": fields["trace_id"],
            }
            metadata = getattr(state, "metadata", None)
            if metadata:
                fields.update(model_uri=metadata.uri, model_sha256=metadata.sha256)

            async def respond(message):
                nonlocal status
                if message["type"] == "http.response.start":
                    status = message["status"]
                    MutableHeaders(scope=message).update(scope["taxi_headers"])
                await send(message)

            try:
                await self.app(scope, receive, respond)
            except Exception:
                status = 500
                raise
            finally:
                fields.update(route=route, status=status)
                REQUESTS.labels(route, str(status)).inc()
                elapsed = time.perf_counter() - start
                LATENCY.labels(route).observe(elapsed)
                if scope["method"] == "POST" and route in ("/predict", "/v1/predict"):
                    result = service_outcome(status, elapsed)
                    if result:
                        PREDICTION_SLO.labels(result).inc()
                        fields["service_outcome"] = result


class PredictionBodyLimit:
    """Count actual body bytes before JSON parsing, including chunked requests."""

    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send):
        if scope["type"] != "http" or scope["method"] != "POST":
            return await self.app(scope, receive, send)
        size = 0

        async def limited_receive():
            nonlocal size
            message = await receive()
            size += len(message.get("body", b""))
            if size > MAX_BODY_BYTES:
                raise HTTPException(413, "Request body exceeds 4096 bytes")
            return message

        await self.app(scope, limited_receive, send)


class TaxiTrip(BaseModel):
    """Historical replay with the completed trip's metered distance in miles."""

    PULocationID: int = Field(gt=0, lt=2**63, strict=True)
    DOLocationID: int = Field(gt=0, lt=2**63, strict=True)
    trip_distance: float = Field(
        gt=0, le=MAX_DISTANCE_MILES, allow_inf_nan=False, strict=True
    )


class ReplayTrip(TaxiTrip):
    model_config = ConfigDict(extra="forbid")


class PredictionResponse(BaseModel):
    duration_minutes: float = Field(allow_inf_nan=False)


class ModelMetadata(BaseModel):
    name: str = Field(min_length=1)
    version: str = Field(pattern=r"^[1-9][0-9]*$")
    uri: str
    format: str
    contract: str | None
    run_id: str | None
    sha256: str


class ReplayPrediction(PredictionResponse):
    prediction_id: UUID
    model: ModelMetadata


def load_package_with_details(artifacts: Path | None = None):
    artifacts = artifacts or ARTIFACTS_DIR
    directory = artifacts / "bundle"
    if directory.exists():
        model, details = load_replay(directory)
    else:
        # Existing trusted local course packages predate versioned bundles.
        directory = artifacts / "model"
        forest = mlflow.sklearn.load_model(str(directory))
        with (artifacts / "dv.pkl").open("rb") as stream:
            model = bundle(pickle.load(stream), forest)
        details = {"format": "legacy"}
        if not math.isfinite(float(model.predict(EXAMPLE)[0])):
            raise ValueError("Invalid reference prediction")

    registered = yaml.safe_load((directory / "registered_model_meta").read_text())
    name, version = registered["model_name"], str(registered["model_version"])
    info = yaml.safe_load((directory / "MLmodel").read_text())
    artifact = directory / info["flavors"]["sklearn"]["pickled_model"]
    metadata = ModelMetadata(
        name=name,
        version=version,
        uri=f"models:/{name}/{version}",
        format=details["format"],
        contract=details.get("contract"),
        run_id=info.get("run_id"),
        sha256=digest(
            {
                "model": file_digest(artifact),
                "encoder": encoder_digest(model.named_steps["encoder"]),
                "features": feature_code_digest(),
            }
        ),
    )
    return model, metadata, details


def load_package():
    model, metadata, _ = load_package_with_details()
    return model, metadata


@asynccontextmanager
async def lifespan(app: FastAPI):
    model, metadata = load_package()
    expected = os.getenv("TAXI_EXPECTED_MODEL")
    if expected is not None and json.loads(expected) != metadata.model_dump(
        include={"name", "version", "sha256", "contract"}
    ):
        raise ValueError("Packaged model does not match the workload specification")
    app.state.telemetry = Telemetry("green-replay")
    app.state.metadata = metadata
    app.state.model = model
    try:
        yield
    finally:
        app.state.model = None
        app.state.metadata = None
        app.state.telemetry.close()
        app.state.telemetry = None


app = FastAPI(
    title="NYC Taxi Duration Prediction",
    version="1.0.0",
    lifespan=lifespan,
)
app.add_middleware(PredictionBodyLimit)
app.add_middleware(RequestTelemetry)


@app.get("/metrics", include_in_schema=False)
async def metrics():
    return Response(
        generate_latest(METRICS), headers={"Content-Type": CONTENT_TYPE_LATEST}
    )


@app.exception_handler(RequestValidationError)
async def invalid_trip(_request: Request, exc: RequestValidationError):
    # Raw inputs such as 1e999 can overflow to infinity and break JSON encoding.
    detail = [
        {key: error[key] for key in ("type", "loc", "msg")} for error in exc.errors()
    ]
    return JSONResponse(status_code=422, content={"detail": detail})


@app.exception_handler(Exception)
async def unexpected_failure(request: Request, _error: Exception):
    # Starlette sends unexpected 500s outside the ordinary middleware chain.
    return JSONResponse(
        status_code=500,
        content={"detail": "Internal server error"},
        headers=request.scope.get("taxi_headers", {}),
    )


def loaded_model():
    model = getattr(app.state, "model", None)
    if model is None:
        raise HTTPException(503, "Model unavailable")
    return model


@app.get("/livez")
async def live():
    return {"status": "ok"}


@app.get("/readyz")
async def ready():
    loaded_model()
    return {"status": "ready"}


@app.get("/v1/model")
def model_metadata() -> ModelMetadata:
    loaded_model()
    return app.state.metadata


@app.get("/health")
def health():
    return {"status": "ok", "model": model_metadata().uri}


@app.post("/predict", response_model=PredictionResponse)
def predict(trip: TaxiTrip):
    with stage("predict"):
        output = loaded_model().predict(pd.DataFrame([trip.model_dump()]))
        if len(output) != 1 or not math.isfinite(float(output[0])):
            raise HTTPException(503, "Invalid model output")
    return PredictionResponse(duration_minutes=float(output[0]))


def keyed_prediction_id(key: UUID, trip: ReplayTrip, metadata: ModelMetadata) -> UUID:
    """Keep the offline replay and HTTP retry identity identical."""
    return uuid5(
        NAMESPACE_URL,
        digest([str(key), trip.model_dump(), metadata.uri, metadata.sha256]),
    )


@app.post("/v1/predict")
def predict_v1(
    trip: ReplayTrip, idempotency_key: Annotated[UUID | None, Header()] = None
) -> ReplayPrediction:
    result = predict(trip)
    metadata = model_metadata()
    prediction_id = (
        uuid4()
        if idempotency_key is None
        else keyed_prediction_id(idempotency_key, trip, metadata)
    )
    annotate(prediction_id=str(prediction_id))
    return ReplayPrediction(
        prediction_id=prediction_id,
        model=metadata,
        duration_minutes=result.duration_minutes,
    )
