"""Validate Green Taxi trips and prepare the historical replay matrices."""

import json
import pickle
from pathlib import Path

import click
import pandas as pd
from sklearn.feature_extraction import DictVectorizer

from mlops_zoomcamp.green_data import (
    CONTRACT_VERSION,
    SPLITS,
    GreenMonth,
    load_month,
)
from mlops_zoomcamp.provenance import file_digest, green_provenance
from mlops_zoomcamp.replay import encoder_digest, replay_records

ROOT = Path(__file__).resolve().parents[1]


def load_splits(raw_data_path: Path, *, comparison=False):
    months = {}
    audit = {
        "contract": CONTRACT_VERSION,
        **green_provenance(ROOT, comparison=comparison),
        "splits": {},
    }
    for split, month in SPLITS.items():
        path = raw_data_path / f"green_tripdata_{month}.parquet"
        data = load_month(path, split)
        months[split] = data
        audit["splits"][split] = {
            "month": month,
            "file": path.name,
            "sha256": file_digest(path),
            **data.counts(),
        }
    return months, audit


def check_splits(months: dict[str, GreenMonth]) -> None:
    for split, data in months.items():
        if data.replay.empty:
            raise ValueError(
                f"{split} ({SPLITS[split]}) has no eligible replay rows. "
                f"Violations: {data.reasons}"
            )


def preprocess(df: pd.DataFrame, dv: DictVectorizer, fit_dv: bool = False):
    records = replay_records(df)
    X = dv.fit_transform(records) if fit_dv else dv.transform(records)
    return X, dv


def write_report(path: Path, report: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(report, indent=2, sort_keys=True, allow_nan=False) + "\n"
    )


def prepare_replay(raw_data_path: Path, dest_path: Path) -> None:
    months, audit = load_splits(raw_data_path)
    check_splits(months)
    dest_path.mkdir(parents=True, exist_ok=True)
    dv = DictVectorizer()
    for split, data in months.items():
        frame = data.replay
        X, _ = preprocess(frame, dv, fit_dv=split == "train")
        with (dest_path / f"{split}.pkl").open("wb") as stream:
            pickle.dump((X, frame["duration"].to_numpy()), stream)
        click.echo(f"{split}: {len(frame):,}/{data.total:,} rows passed")
    with (dest_path / "dv.pkl").open("wb") as stream:
        pickle.dump(dv, stream)
    audit["encoder_sha256"] = encoder_digest(dv)
    audit["artifacts"] = {
        name: file_digest(dest_path / name)
        for name in ("dv.pkl", "train.pkl", "val.pkl", "test.pkl")
    }
    write_report(dest_path / "data_audit.json", audit)


@click.command()
@click.option("--raw_data_path", type=click.Path(path_type=Path), required=True)
@click.option("--dest_path", type=click.Path(path_type=Path), required=True)
def run_data_prep(raw_data_path: Path, dest_path: Path):
    """Fit the encoder on January and reuse it for February and March."""
    prepare_replay(raw_data_path, dest_path)


if __name__ == "__main__":
    run_data_prep()
