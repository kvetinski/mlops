"""Defaults reproduce the recorded Green Taxi experiment. Override before launch."""

import os

TRACKING_URI = os.getenv("MLFLOW_TRACKING_URI", "http://127.0.0.1:5000").rstrip("/")
MODEL_NAME = os.getenv("TAXI_MODEL_NAME", "nyc-green-taxi-rf")
MODEL_VERSION = os.getenv("TAXI_MODEL_VERSION", "2")
MODEL_URI = f"models:/{MODEL_NAME}/{MODEL_VERSION}"
PIPELINE_EXPERIMENT = "taxi-training-pipeline"
HPO_EXPERIMENT = "random-forest-hyperopt"
