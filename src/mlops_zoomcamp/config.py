"""Green Taxi tracking and registry settings. Override before launch."""

import os

TRACKING_URI = os.getenv("MLFLOW_TRACKING_URI", "http://127.0.0.1:5000").rstrip("/")
MODEL_NAME = os.getenv("TAXI_MODEL_NAME", "nyc-green-taxi-rf")
MODEL_VERSION = os.getenv("TAXI_MODEL_VERSION", "")
MODEL_URI = (
    f"models:/{MODEL_NAME}/{MODEL_VERSION}"
    if MODEL_VERSION
    else f"models:/{MODEL_NAME}@champion"
)
PIPELINE_EXPERIMENT = "taxi-training-pipeline"
HPO_EXPERIMENT = "random-forest-hyperopt"

# Fixed for the pickup-time comparison and the Prefect flow.
GREEN_RF_PARAMS = {
    "max_depth": 19,
    "n_estimators": 11,
    "min_samples_split": 2,
    "min_samples_leaf": 2,
    "random_state": 42,
}
