"""Checks for a checkout with no model, datasets or running services."""

import json
import runpy
from pathlib import Path

import pytest


def test_imports_do_not_require_active_services(monkeypatch):
    from mlflow.tracking import MlflowClient

    def unexpected_query(*args, **kwargs):
        pytest.fail("Importing the selection CLI queried MLflow")

    monkeypatch.setattr(MlflowClient, "get_experiment_by_name", unexpected_query)
    from module02 import hpo, select_model
    from module03 import pipeline

    assert callable(hpo.main)
    assert callable(select_model.main)
    assert callable(pipeline.training_pipeline)


def test_environment_overrides(monkeypatch):
    from mlops_zoomcamp import config

    monkeypatch.setenv("MLFLOW_TRACKING_URI", "http://localhost:5300/")
    monkeypatch.setenv("TAXI_MODEL_NAME", "demo")
    monkeypatch.setenv("TAXI_MODEL_VERSION", "1")
    settings = runpy.run_path(config.__file__)
    assert settings["TRACKING_URI"] == "http://localhost:5300"
    assert settings["MODEL_URI"] == "models:/demo/1"


@pytest.mark.parametrize(
    "notebook",
    [
        "module01/notebooks/01_exploration.ipynb",
        "module04/homework/starter.ipynb",
        "module04/homework/batch_scoring.ipynb",
    ],
)
def test_notebook_code_is_valid_python(notebook):
    cells = json.loads(Path(notebook).read_text())["cells"]
    for cell in cells:
        if cell["cell_type"] == "code":
            source = "".join(cell["source"]).removeprefix("%%time\n")
            compile(source, notebook, "exec")


def test_yellow_notebook_rules_preserve_ride_ids_and_duration_boundaries():
    import pandas as pd

    from mlops_zoomcamp.trips import yellow_batch_trips, yellow_locations

    start = pd.Timestamp("2023-03-01 09:00")
    trips = pd.DataFrame(
        {
            "tpep_pickup_datetime": start,
            "tpep_dropoff_datetime": start
            + pd.to_timedelta([59, 60, 3600, 3601, None], unit="s"),
            "PULocationID": [1, None, 161, 1, 1],
            "DOLocationID": [1, 141, None, 1, 1],
        },
        index=[10, 20, 30, 40, 50],
    )
    valid = yellow_batch_trips(trips)
    assert valid["duration"].to_dict() == {20: 1.0, 30: 60.0}
    assert list(yellow_locations(valid)) == [
        {"PULocationID": "-1", "DOLocationID": "141"},
        {"PULocationID": "161", "DOLocationID": "-1"},
    ]
    assert "duration" not in trips
