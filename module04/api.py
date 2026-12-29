import pickle
from contextlib import asynccontextmanager
from pathlib import Path

import mlflow
import mlflow.sklearn
import pandas as pd
import yaml
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from mlops_zoomcamp.features import MAX_DISTANCE_MILES
from mlops_zoomcamp.registry import load_replay
from mlops_zoomcamp.replay import bundle

ARTIFACTS_DIR = Path(__file__).resolve().parent / "artifacts"


class TaxiTrip(BaseModel):
    """Historical replay with the completed trip's metered distance in miles."""

    PULocationID: int = Field(gt=0, lt=2**63, strict=True)
    DOLocationID: int = Field(gt=0, lt=2**63, strict=True)
    trip_distance: float = Field(
        gt=0, le=MAX_DISTANCE_MILES, allow_inf_nan=False, strict=True
    )


class PredictionResponse(BaseModel):
    duration_minutes: float


@asynccontextmanager
async def lifespan(app: FastAPI):
    directory = ARTIFACTS_DIR / "bundle"
    if directory.exists():
        app.state.model, _ = load_replay(directory)
    else:
        # Existing local course packages predate versioned bundles.
        directory = ARTIFACTS_DIR / "model"
        forest = mlflow.sklearn.load_model(str(directory))
        with (ARTIFACTS_DIR / "dv.pkl").open("rb") as stream:
            app.state.model = bundle(pickle.load(stream), forest)
    metadata = yaml.safe_load((directory / "registered_model_meta").read_text())
    app.state.model_uri = (
        f"models:/{metadata['model_name']}/{metadata['model_version']}"
    )
    yield


app = FastAPI(
    title="NYC Taxi Duration Prediction",
    version="0.1.0",
    lifespan=lifespan,
)


@app.exception_handler(RequestValidationError)
async def invalid_trip(_request: Request, exc: RequestValidationError):
    # Raw inputs such as 1e999 can overflow to infinity and break JSON encoding.
    detail = [
        {key: error[key] for key in ("type", "loc", "msg")} for error in exc.errors()
    ]
    return JSONResponse(status_code=422, content={"detail": detail})


@app.get("/health")
def health():
    return {"status": "ok", "model": app.state.model_uri}


@app.post("/predict", response_model=PredictionResponse)
def predict(trip: TaxiTrip):
    prediction = app.state.model.predict(pd.DataFrame([trip.model_dump()]))[0]
    return PredictionResponse(duration_minutes=float(prediction))
