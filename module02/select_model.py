import argparse

from mlflow.tracking import MlflowClient

from mlops_zoomcamp.config import TRACKING_URI

if __package__:
    from .study import checked_audit, parameters, ranked_trials
else:
    from study import checked_audit, parameters, ranked_trials


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--study-id", required=True)
    args = parser.parse_args()
    client = MlflowClient(tracking_uri=TRACKING_URI)
    runs = ranked_trials(client, args.study_id, checked_audit())
    for rank, run in enumerate(runs, start=1):
        print(
            f"#{rank} {run.info.run_id} RMSE {run.data.metrics['rmse']:.4f}",
            parameters(run),
        )


if __name__ == "__main__":
    main()
