"""Reproduce a registered Module 2 result from the matching raw March partition."""

import math
from pathlib import Path

import mlflow
from sklearn.metrics import root_mean_squared_error

from mlops_zoomcamp.config import MODEL_NAME, TRACKING_URI
from mlops_zoomcamp.green_data import SPLITS, load_month
from mlops_zoomcamp.provenance import file_digest
from mlops_zoomcamp.registry import load_replay, selected_version, uri
from mlops_zoomcamp.replay import INPUTS


def main():
    mlflow.set_tracking_uri(TRACKING_URI)
    client = mlflow.MlflowClient()
    version = selected_version(client)
    model, metadata = load_replay(uri(version))
    path = (
        Path(__file__).resolve().parent
        / "data"
        / f"green_tripdata_{SPLITS['test']}.parquet"
    )
    if file_digest(path) != metadata["inputs"]["test"]:
        raise ValueError("Test partition differs from the registered run")
    frame = load_month(path, "test").replay
    predictions = model.predict(frame[INPUTS])
    rmse = root_mean_squared_error(frame["duration"], predictions)
    source = client.get_model_version(MODEL_NAME, version)
    expected = client.get_run(source.run_id).data.metrics.get("test_rmse")
    if expected is None:
        raise ValueError("Use a Module 2 version with a recorded test_rmse")
    if not math.isclose(rmse, expected, rel_tol=0, abs_tol=1e-6):
        raise ValueError(f"Test RMSE differs from the registered run ({expected:.6f})")
    print(f"Verified {uri(version)} on {len(frame):,} rides. Test RMSE: {rmse:.4f}")


if __name__ == "__main__":
    main()
