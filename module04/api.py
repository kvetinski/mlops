"""Serve a validated, local Green Taxi replay model."""

import math
import pickle
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated
from uuid import NAMESPACE_URL, UUID, uuid4, uuid5

import mlflow.sklearn
import pandas as pd
import yaml
from fastapi import FastAPI, Header, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from starlette.types import ASGIApp, Receive, Scope, Send

from mlops_zoomcamp.features import MAX_DISTANCE_MILES
from mlops_zoomcamp.provenance import digest, file_digest
from mlops_zoomcamp.registry import load_replay
from mlops_zoomcamp.replay import EXAMPLE, bundle, encoder_digest, feature_code_digest

ARTIFACTS_DIR = Path(__file__).resolve().parent / "artifacts"
MAX_BODY_BYTES = 4096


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


def load_package():
    directory = ARTIFACTS_DIR / "bundle"
    if directory.exists():
        model, details = load_replay(directory)
    else:
        # Existing trusted local course packages predate versioned bundles.
        directory = ARTIFACTS_DIR / "model"
        forest = mlflow.sklearn.load_model(str(directory))
        with (ARTIFACTS_DIR / "dv.pkl").open("rb") as stream:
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
    return model, metadata


@asynccontextmanager
async def lifespan(app: FastAPI):
    model, metadata = load_package()
    app.state.metadata = metadata
    app.state.model = model
    try:
        yield
    finally:
        app.state.model = None
        app.state.metadata = None


app = FastAPI(
    title="NYC Taxi Duration Prediction",
    version="1.0.0",
    lifespan=lifespan,
)
app.add_middleware(PredictionBodyLimit)


@app.exception_handler(RequestValidationError)
async def invalid_trip(_request: Request, exc: RequestValidationError):
    # Raw inputs such as 1e999 can overflow to infinity and break JSON encoding.
    detail = [
        {key: error[key] for key in ("type", "loc", "msg")} for error in exc.errors()
    ]
    return JSONResponse(status_code=422, content={"detail": detail})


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
    output = loaded_model().predict(pd.DataFrame([trip.model_dump()]))
    if len(output) != 1 or not math.isfinite(float(output[0])):
        raise HTTPException(503, "Invalid model output")
    return PredictionResponse(duration_minutes=float(output[0]))


@app.post("/v1/predict")
def predict_v1(
    trip: ReplayTrip, idempotency_key: Annotated[UUID | None, Header()] = None
) -> ReplayPrediction:
    result = predict(trip)
    metadata = model_metadata()
    # One ID per event, even for identical trips. A keyed retry is stateless.
    prediction_id = (
        uuid4()
        if idempotency_key is None
        else uuid5(
            NAMESPACE_URL,
            digest(
                [str(idempotency_key), trip.model_dump(), metadata.uri, metadata.sha256]
            ),
        )
    )
    return ReplayPrediction(
        prediction_id=prediction_id,
        model=metadata,
        duration_minutes=result.duration_minutes,
    )
