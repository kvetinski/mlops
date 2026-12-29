"""Compare the historical replay with a forecast at meter start."""

import argparse
from pathlib import Path

from sklearn.ensemble import RandomForestRegressor
from sklearn.feature_extraction import DictVectorizer
from sklearn.metrics import root_mean_squared_error

from mlops_zoomcamp.config import GREEN_RF_PARAMS
from mlops_zoomcamp.features import pickup_features
from mlops_zoomcamp.green_data import PICKUP, PU
from module02.preprocess_data import check_splits, load_splits, preprocess, write_report

HERE = Path(__file__).resolve().parent


def pickup_records(frame):
    for zone, started_at in frame[[PU, PICKUP]].itertuples(index=False, name=None):
        yield pickup_features(zone, started_at)


def compare(raw_data_path: Path) -> dict:
    months, report = load_splits(raw_data_path, comparison=True)
    check_splits(months)
    train = months["train"]
    replay_encoder = DictVectorizer()
    X, _ = preprocess(train.replay, replay_encoder, fit_dv=True)
    replay_model = RandomForestRegressor(**GREEN_RF_PARAMS).fit(
        X, train.replay["duration"]
    )

    # Train a pickup model on exactly the same rides for a paired comparison,
    # and a second one without conditioning eligibility on post-trip fields.
    pickup_models = {}
    for name, frame in (("paired", train.replay), ("all_pickups", train.pickup)):
        encoder = DictVectorizer()
        X = encoder.fit_transform(pickup_records(frame))
        model = RandomForestRegressor(**GREEN_RF_PARAMS).fit(X, frame["duration"])
        pickup_models[name] = (encoder, model)

    metrics = {}
    for split in ("val", "test"):
        data = months[split]
        X, _ = preprocess(data.replay, replay_encoder)
        scores = {
            "replay_paired": float(
                root_mean_squared_error(
                    data.replay["duration"], replay_model.predict(X)
                )
            )
        }
        for name, frame in (("paired", data.replay), ("all_pickups", data.pickup)):
            encoder, model = pickup_models[name]
            predictions = model.predict(encoder.transform(pickup_records(frame)))
            scores[f"pickup_{name}"] = float(
                root_mean_squared_error(frame["duration"], predictions)
            )
        metrics[split] = scores
    return {
        **report,
        "model": {"type": "RandomForestRegressor", "params": GREEN_RF_PARAMS},
        "rmse_minutes": metrics,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data-dir", type=Path, default=HERE / "data")
    parser.add_argument(
        "--output", type=Path, default=HERE / "output" / "feature-comparison.json"
    )
    args = parser.parse_args()
    report = compare(args.data_dir)
    write_report(args.output, report)
    for split, stats in report["splits"].items():
        print(
            f"{split}: {stats['rows']:,} raw, {stats['pickup_rows']:,} pickup, {stats['replay_rows']:,} replay"
        )
        print(
            "  Violations (may overlap):",
            {k: v for k, v in stats["violations"].items() if v},
        )
    for split, scores in report["rmse_minutes"].items():
        print(f"{split} RMSE (minutes):", {k: round(v, 4) for k, v in scores.items()})
    print("Full report:", args.output)


if __name__ == "__main__":
    main()
