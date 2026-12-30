"""Build a disposable replay package from synthetic trips in a private registry."""

import json
import os
import sys
from pathlib import Path

import mlflow
import pandas as pd
from sklearn.ensemble import RandomForestRegressor

from mlops_zoomcamp.config import MODEL_NAME
from mlops_zoomcamp.green_data import SPLITS
from mlops_zoomcamp.registry import log_replay
from module02 import release
from module02.preprocess_data import prepare_replay
from module02.study import checked_audit, load_pickle
from module04 import api, package_model


def write_months(directory: Path):
    for month in SPLITS.values():
        start = pd.Timestamp(month + "-01")
        pd.DataFrame(
            {
                "lpep_pickup_datetime": [start, start],
                "lpep_dropoff_datetime": start + pd.to_timedelta([10, 15], unit="m"),
                "PULocationID": [161, 162 if month == SPLITS["train"] else 1],
                "DOLocationID": [141, 142],
                "trip_distance": [3.5, 1.2],
            }
        ).to_parquet(directory / f"green_tripdata_{month}.parquet")


def main(work: Path):
    # Keep even MLflow's default relative artifact paths inside the temporary tree.
    os.chdir(work)
    db = f"sqlite:///{work}/fixture.db"
    mlflow.set_tracking_uri(db)
    mlflow.set_registry_uri(db)
    write_months(work)
    output = work / "prepared"
    prepare_replay(work, output)
    audit = checked_audit(output)
    encoder = load_pickle("dv.pkl", output)
    features, labels = load_pickle("train.pkl", output)
    model = RandomForestRegressor(n_estimators=2, random_state=42).fit(features, labels)
    with mlflow.start_run(experiment_id=mlflow.create_experiment("synthetic")) as run:
        source = log_replay(encoder, model, audit)
        version = mlflow.register_model(source, MODEL_NAME).version
    report = release.compare({"candidate": version}, work)
    if report["rejections"]:
        raise ValueError(report["rejections"])
    artifacts = work / "context/module04/artifacts"
    package_model.install(version, artifacts)
    _, metadata, _ = api.load_package_with_details(artifacts)
    if metadata.run_id != run.info.run_id:
        raise ValueError("Packaged model belongs to a different training run")
    # Row 0 is the reference request used by the HTTP regression tests.
    (work / "expected.json").write_text(
        json.dumps(
            {
                "minutes": model.predict(features)[0],
                "run": run.info.run_id,
                "model": metadata.model_dump(
                    include={"name", "version", "sha256", "contract"}
                ),
            }
        )
    )


if __name__ == "__main__":
    main(Path(sys.argv[1]).resolve())
