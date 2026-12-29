import argparse

import mlflow
import numpy as np
from hyperopt import STATUS_OK, Trials, fmin, hp, tpe
from hyperopt.pyll import scope
from sklearn.ensemble import RandomForestRegressor
from sklearn.metrics import root_mean_squared_error

from mlops_zoomcamp.config import HPO_EXPERIMENT, TRACKING_URI

if __package__:
    from .study import checked_audit, load_pickle, study_tags
else:
    from study import checked_audit, load_pickle, study_tags


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--trials", type=int, default=15)
    args = parser.parse_args()
    if args.trials < 1:
        parser.error("--trials must be positive")
    tags = study_tags(checked_audit())
    X_train, y_train = load_pickle("train.pkl")
    X_val, y_val = load_pickle("val.pkl")

    mlflow.set_tracking_uri(TRACKING_URI)
    mlflow.set_experiment(HPO_EXPERIMENT)

    def objective(params):
        # One MLflow run per trial
        with mlflow.start_run(nested=True, tags=tags):
            mlflow.log_params(params)

            model = RandomForestRegressor(**params)
            model.fit(X_train, y_train)

            predictions = model.predict(X_val)
            rmse = root_mean_squared_error(y_val, predictions)

            mlflow.log_metric("rmse", float(rmse))

            print(f"Validation RMSE: {rmse:.4f}")

            return {
                "loss": rmse,
                "status": STATUS_OK,
            }

    search_space = {
        "max_depth": scope.int(hp.quniform("max_depth", 1, 20, 1)),
        "n_estimators": scope.int(hp.quniform("n_estimators", 10, 50, 1)),
        "min_samples_split": scope.int(hp.quniform("min_samples_split", 2, 10, 1)),
        "min_samples_leaf": scope.int(hp.quniform("min_samples_leaf", 1, 4, 1)),
        "random_state": 42,
    }

    trials = Trials()
    with mlflow.start_run(
        run_name="green-tuning", tags={"purpose": "tuning", **tags}
    ) as study:
        mlflow.log_param("trial_count", args.trials)
        best = fmin(
            fn=objective,
            space=search_space,
            algo=tpe.suggest,
            max_evals=args.trials,
            trials=trials,
            rstate=np.random.default_rng(42),
        )
        print("Best hyperparameters:", best)
        print("Best validation RMSE:", trials.best_trial["result"]["loss"])
    print("Study ID:", study.info.run_id)


if __name__ == "__main__":
    main()
