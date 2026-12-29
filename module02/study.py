"""Bind trial selection to a finished parent run and the exact preprocessing outputs."""

import json
import math
import pickle
import re
from pathlib import Path

from mlops_zoomcamp.config import HPO_EXPERIMENT
from mlops_zoomcamp.green_data import CONTRACT_VERSION, SPLITS
from mlops_zoomcamp.provenance import digest, file_digest, green_provenance

HERE = Path(__file__).resolve().parent
DATA_DIR = HERE / "output"
RF_PARAMS = (
    "max_depth",
    "n_estimators",
    "min_samples_split",
    "min_samples_leaf",
    "random_state",
)


def checked_audit(directory=DATA_DIR):
    path = directory / "data_audit.json"
    if not path.is_file():
        raise ValueError("Run module02/preprocess_data.py before tuning")
    audit = json.loads(path.read_text())
    if {k: v["month"] for k, v in audit.get("splits", {}).items()} != SPLITS:
        raise ValueError("The tuning study requires the January–March 2023 window")
    if audit.get("contract") != CONTRACT_VERSION or any(
        audit.get(key) != value for key, value in green_provenance(HERE.parent).items()
    ):
        raise ValueError(
            "Contract, preprocessing code or runtime changed. Regenerate data."
        )
    for name in ("dv.pkl", "train.pkl", "val.pkl", "test.pkl"):
        if file_digest(directory / name) != audit.get("artifacts", {}).get(name):
            raise ValueError(f"{name} differs from the audit. Regenerate data.")
    return audit


def load_pickle(name, directory=DATA_DIR):
    with (directory / name).open("rb") as stream:
        return pickle.load(stream)


def study_tags(audit):
    return {"data_contract": CONTRACT_VERSION, "audit_sha256": digest(audit)}


def ranked_trials(client, study_id, audit):
    if not re.fullmatch("[a-f0-9]{32}", study_id):
        raise ValueError("Supply the MLflow parent run ID printed by hpo.py")
    study = client.get_run(study_id)
    experiment = client.get_experiment_by_name(HPO_EXPERIMENT)
    expected = {"purpose": "tuning", **study_tags(audit)}
    if (
        experiment is None
        or study.info.experiment_id != experiment.experiment_id
        or study.info.status != "FINISHED"
        or any(study.data.tags.get(k) != v for k, v in expected.items())
    ):
        raise ValueError("Expected a completed tuning study for this data audit")
    runs = client.search_runs(
        experiment_ids=[experiment.experiment_id],
        filter_string=(
            f"tags.mlflow.parentRunId = '{study_id}' AND attributes.status = 'FINISHED' "
            f"AND tags.data_contract = '{CONTRACT_VERSION}' AND tags.audit_sha256 = '{digest(audit)}' "
            "AND metrics.rmse >= 0"
        ),
        order_by=["metrics.rmse ASC", "attributes.start_time ASC"],
        max_results=5,
    )
    valid = [r for r in runs if math.isfinite(r.data.metrics["rmse"])]
    if not valid:
        raise ValueError("No eligible trials in this study")
    return valid


def parameters(run):
    return {key: int(run.data.params[key]) for key in RF_PARAMS}
