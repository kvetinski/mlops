import pickle
from contextlib import asynccontextmanager
from pathlib import Path

import mlflow
import mlflow.sklearn
import yaml
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from mlops_zoomcamp.features import MAX_DISTANCE_MILES, green_features

ARTIFACTS_DIR = Path(__file__).resolve().parent / "artifacts"
MODEL_DIR = ARTIFACTS_DIR / "model"
VECTORIZER_PATH = ARTIFACTS_DIR / "dv.pkl"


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
    metadata = yaml.safe_load((MODEL_DIR / "registered_model_meta").read_text())
    app.state.model_uri = (
        f"models:/{metadata['model_name']}/{metadata['model_version']}"
    )
    app.state.model = mlflow.sklearn.load_model(str(MODEL_DIR))

    with VECTORIZER_PATH.open("rb") as f:
        app.state.dv = pickle.load(f)

    expected = app.state.model.n_features_in_
    actual = len(app.state.dv.get_feature_names_out())

    if expected != actual:
        raise RuntimeError("Feature dimension mismatch")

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
    features = green_features(trip.PULocationID, trip.DOLocationID, trip.trip_distance)

    X = app.state.dv.transform([features])
    prediction = app.state.model.predict(X)[0]

    return PredictionResponse(duration_minutes=float(prediction))
