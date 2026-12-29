import math
import pickle
from pathlib import Path

import mlflow
import mlflow.sklearn
from sklearn.metrics import root_mean_squared_error

from mlops_zoomcamp.config import MODEL_NAME, MODEL_URI, MODEL_VERSION, TRACKING_URI

DATA_DIR = Path(__file__).resolve().parent / "output"


def main():
    mlflow.set_tracking_uri(TRACKING_URI)

    # Load the registered model, without training
    model = mlflow.sklearn.load_model(MODEL_URI)

    # Load our trusted, locally generated test dataset
    with open(DATA_DIR / "test.pkl", "rb") as f:
        X_test, y_test = pickle.load(f)

    # Generate predictions
    predictions = model.predict(X_test)

    # Verify the saved model reproduces our result
    rmse = root_mean_squared_error(y_test, predictions)

    print(f"Loaded model: {MODEL_URI}")
    print(f"Test RMSE: {rmse:.4f}")

    client = mlflow.MlflowClient()
    version = client.get_model_version(MODEL_NAME, MODEL_VERSION)
    expected = client.get_run(version.run_id).data.metrics.get("test_rmse")
    if expected is None:
        raise ValueError("Use a Module 2 version with a recorded test_rmse")
    if not math.isclose(rmse, expected, rel_tol=0, abs_tol=1e-6):
        raise ValueError(f"Test RMSE differs from the registered run ({expected:.6f})")

    print("\nFirst 5 predictions:")
    for actual, predicted in zip(y_test[:5], predictions[:5]):
        print(f"Actual: {actual:.2f} | Predicted: {predicted:.2f}")

    print("\nModel verification passed!")


if __name__ == "__main__":
    main()
