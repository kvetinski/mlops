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
