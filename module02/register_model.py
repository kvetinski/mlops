import argparse
import math

import mlflow
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import root_mean_squared_error

from mlops_zoomcamp.config import MODEL_NAME, TRACKING_URI
from mlops_zoomcamp.green_data import SPLITS
from mlops_zoomcamp.registry import log_replay

if __package__:
    from .study import checked_audit, load_pickle, parameters, ranked_trials, study_tags
else:
    from study import checked_audit, load_pickle, parameters, ranked_trials, study_tags


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--study-id", required=True)
    args = parser.parse_args()
    mlflow.set_tracking_uri(TRACKING_URI)
    audit = checked_audit()
    best = ranked_trials(mlflow.MlflowClient(), args.study_id, audit)[0]
    params = parameters(best)
    model = RandomForestRegressor(**params).fit(*load_pickle("train.pkl"))
    X, y = load_pickle("val.pkl")
    val_rmse = float(root_mean_squared_error(y, model.predict(X)))
    if not math.isclose(val_rmse, best.data.metrics["rmse"], abs_tol=1e-8):
        raise ValueError("Refit does not reproduce the selected trial")
    X, y = load_pickle("test.pkl")
    test_rmse = float(root_mean_squared_error(y, model.predict(X)))
    mlflow.set_experiment("random-forest-best-models")
    with mlflow.start_run(run_name="selected-model") as run:
        mlflow.log_params(params)
        mlflow.set_tags(
            {
                **study_tags(audit),
                "source_hpo_run_id": best.info.run_id,
                "study_id": args.study_id,
                "training_period": SPLITS["train"],
                "validation_period": SPLITS["val"],
                "test_period": SPLITS["test"],
            }
        )
        mlflow.log_metrics({"val_rmse": val_rmse, "test_rmse": test_rmse})
        mlflow.log_dict(audit, "lineage/data_audit.json")
        uri = log_replay(load_pickle("dv.pkl"), model, audit)
        version = mlflow.register_model(uri, MODEL_NAME)
        print(f"Validation RMSE: {val_rmse:.4f}")
        print(f"Test RMSE: {test_rmse:.4f}")
        print("Run ID:", run.info.run_id)
        print(f"Registered model: models:/{MODEL_NAME}/{version.version}")


if __name__ == "__main__":
    main()
