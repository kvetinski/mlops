"""Evaluate Green Taxi replay versions on identical rides and manage local aliases."""

import argparse
import json
import math
from pathlib import Path

import mlflow
import numpy as np
import pandas as pd
from sklearn.metrics import root_mean_squared_error

from mlops_zoomcamp.config import MODEL_NAME, TRACKING_URI
from mlops_zoomcamp.green_data import DO, PU, SPLITS, load_month, validate_month, window
from mlops_zoomcamp.provenance import file_digest
from mlops_zoomcamp.registry import load_replay, uri
from mlops_zoomcamp.replay import INPUTS
from module03.reliability import local_registry_lock, quality_decision

HERE = Path(__file__).resolve().parent
LOCK_DIR = HERE.parent / "module03" / ".locks"
MAX_RMSE = 5.5
MAX_SEGMENT_INCREASE = 0.10


def routes(frame):
    return pd.MultiIndex.from_frame(frame[[PU, DO]])


def segment_scores(model, frame, seen):
    predictions = np.asarray(model.predict(frame[INPUTS]))
    if predictions.shape != (len(frame),) or not np.isfinite(predictions).all():
        raise ValueError("Expected one finite prediction per trip")
    scores = {}
    for segment, mask in (
        ("overall", np.ones(len(frame), dtype=bool)),
        ("seen", seen),
        ("unseen", ~seen),
    ):
        count = int(mask.sum())
        if count == 0:
            raise ValueError(f"Cannot evaluate empty {segment} segment")
        rmse = float(
            root_mean_squared_error(
                frame["duration"].to_numpy()[mask], predictions[mask]
            )
        )
        if not math.isfinite(rmse):
            raise ValueError("Nonfinite RMSE")
        scores[segment] = {"rows": count, "rmse_minutes": rmse}
    return scores


def rejection_reasons(scores):
    candidate = scores["candidate"]
    reasons = []
    if not quality_decision(candidate["overall"]["rmse_minutes"], MAX_RMSE):
        reasons.append("validation RMSE exceeds the absolute limit")
    if "champion" in scores:
        for segment in ("overall", "seen", "unseen"):
            baseline = scores["champion"][segment]["rmse_minutes"]
            score = candidate[segment]["rmse_minutes"]
            if segment == "overall" and score >= baseline:
                reasons.append("overall validation RMSE did not improve")
            if segment != "overall" and score > baseline + MAX_SEGMENT_INCREASE:
                reasons.append(
                    f"{segment} validation RMSE regressed by {score - baseline:.4f} minutes"
                )
    return reasons


def compare(versions, data_dir, *, holdout=False, later=None):
    bundles = {name: load_replay(uri(version)) for name, version in versions.items()}
    # MLflow may reorder metadata keys. Present scores in calendar order.
    periods = window(bundles["candidate"][1].get("periods", SPLITS)["train"])
    if any(
        metadata.get("periods", SPLITS) != periods for _, metadata in bundles.values()
    ):
        raise ValueError("Compare versions trained on the same three-month window")
    if later and periods["test"] >= "2024-03":
        raise ValueError("The March 2024 sample must follow the holdout month")
    files = {
        split: data_dir / f"green_tripdata_{month}.parquet"
        for split, month in periods.items()
        if split != "test" or holdout
    }
    hashes = {split: file_digest(path) for split, path in files.items()}
    train = load_month(files["train"], "train", month=periods["train"]).replay
    known = routes(train).unique()
    expected_routes = {f"PU_DO={pickup}_{dropoff}" for pickup, dropoff in known}
    models = {}
    for name, (model, metadata) in bundles.items():
        for split, value in hashes.items():
            if metadata["inputs"][split] != value:
                raise ValueError(
                    f"{name} {split} data differs from the evaluation input"
                )
        if set(model.named_steps["encoder"].vocabulary_) != expected_routes | {
            "trip_distance"
        }:
            raise ValueError(f"{name} route vocabulary differs from the training month")
        models[name] = model

    report = {
        "model": MODEL_NAME,
        "versions": versions,
        "periods": periods,
        "sha256": hashes,
        "scores": {},
        "policy": {"max_rmse": MAX_RMSE, "max_segment_increase": MAX_SEGMENT_INCREASE},
    }
    frames = {
        periods[key]: load_month(path, key, month=periods[key]).replay
        for key, path in files.items()
        if key != "train"
    }
    if later:
        hashes["2024-03"] = file_digest(later)
        frames["2024-03"] = validate_month(pd.read_parquet(later), "2024-03").replay
    for month, frame in frames.items():
        seen = routes(frame).isin(known)
        report["scores"][month] = {
            name: segment_scores(model, frame, seen) for name, model in models.items()
        }
    report["rejections"] = rejection_reasons(report["scores"][periods["val"]])
    return report


def aliases(client):
    return {
        key: str(value)
        for key, value in client.get_registered_model(MODEL_NAME).aliases.items()
    }


def switch(client, expected, target, *, rollback=False):
    """All local writers share the Prefect registration lock. Check again under lock."""
    with local_registry_lock(LOCK_DIR, MODEL_NAME):
        current = aliases(client)
        if current.get("champion") != expected or (
            rollback and current.get("previous") != target
        ):
            raise ValueError(
                "Registry aliases changed. Inspect status and re-evaluate."
            )
        if target == expected:
            raise ValueError("Target is already champion")
        if rollback:
            load_replay(uri(target))
        if expected is not None and not rollback:
            client.set_registered_model_alias(MODEL_NAME, "previous", expected)
        try:
            client.set_registered_model_alias(MODEL_NAME, "champion", target)
        except Exception:
            # A timeout may occur after the server committed the write.
            if (
                expected
                and not rollback
                and aliases(client).get("champion") == expected
            ):
                if "previous" in current:
                    client.set_registered_model_alias(
                        MODEL_NAME, "previous", current["previous"]
                    )
                else:
                    client.delete_registered_model_alias(MODEL_NAME, "previous")
            raise
        if aliases(client).get("champion") != target:
            raise RuntimeError(
                "Champion update unconfirmed. Inspect registry before retrying."
            )
        if rollback:
            client.delete_registered_model_alias(MODEL_NAME, "previous")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    commands.add_parser("status")
    rollback = commands.add_parser("rollback")
    rollback.add_argument("--expect", required=True, help="Current champion version")
    for name in ("bootstrap", "compare", "promote"):
        sub = commands.add_parser(name)
        sub.add_argument("--candidate", required=True, help="Numeric registry version")
        if name == "promote":
            sub.add_argument(
                "--expect", required=True, help="Champion version reviewed"
            )
        if name == "compare":
            sub.add_argument("--march-2024", type=Path)
    args = parser.parse_args()
    mlflow.set_tracking_uri(TRACKING_URI)
    client = mlflow.MlflowClient()
    current = aliases(client)
    champion = current.get("champion")
    if args.action == "rollback":
        if not current.get("previous"):
            parser.error("No previous champion recorded")
        switch(client, args.expect, current["previous"], rollback=True)
    elif args.action != "status":
        if (args.action == "bootstrap") != (champion is None):
            parser.error(
                "Bootstrap requires an empty champion alias. Compare and promote require a champion."
            )
        if args.action == "promote" and args.expect != champion:
            parser.error("Champion changed. Inspect status and re-evaluate.")
        versions = {"candidate": args.candidate}
        if champion:
            versions["champion"] = champion
        report = compare(
            versions,
            HERE / "data",
            holdout=args.action == "compare",
            later=getattr(args, "march_2024", None),
        )
        mlflow.set_experiment("green-replay-evaluation")
        with mlflow.start_run(run_name=args.action) as run:
            mlflow.log_params(versions)
            mlflow.log_dict(report, "evaluation.json")
            mlflow.set_tag("eligible", str(not report["rejections"]).lower())
            print("Evaluation run:", run.info.run_id)
            print(json.dumps(report, indent=2, allow_nan=False))
            if not report["rejections"] and args.action != "compare":
                switch(client, champion, args.candidate)
        if report["rejections"]:
            raise SystemExit("Rejected: " + ", ".join(report["rejections"]))
    print("Aliases:", aliases(client))


if __name__ == "__main__":
    main()
