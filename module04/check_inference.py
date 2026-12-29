"""Score the reference request directly from the registry."""

import mlflow

from mlops_zoomcamp.config import TRACKING_URI
from mlops_zoomcamp.registry import load_replay, selected_version, uri
from mlops_zoomcamp.replay import EXAMPLE


def main():
    mlflow.set_tracking_uri(TRACKING_URI)
    source = uri(selected_version(mlflow.MlflowClient()))
    model, metadata = load_replay(source)
    print("Model:", source)
    print("Encoder SHA-256:", metadata["encoder_sha256"])
    print(f"Predicted duration: {model.predict(EXAMPLE)[0]:.2f} minutes")


if __name__ == "__main__":
    main()
