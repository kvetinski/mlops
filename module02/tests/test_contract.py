"""Small Parquet fixtures exercise the same code path as make compare-features."""

import json
import pickle
import shutil
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from mlops_zoomcamp.green_data import (
    DISTANCE,
    DO,
    DROPOFF,
    PICKUP,
    PU,
    SPLITS,
    validate_month,
)
from mlops_zoomcamp.provenance import digest, file_digest
from module02.compare_features import compare, pickup_records
from module02.preprocess_data import prepare_replay


def rides(count=1, month="2023-01"):
    started = pd.date_range(f"{month}-01", periods=count, freq="h")
    return pd.DataFrame(
        {
            PICKUP: started,
            DROPOFF: started + pd.Timedelta(minutes=10),
            PU: [161] * count,
            DO: [141] * count,
            DISTANCE: [3.5] * count,
        }
    )


def test_pickup_window_is_half_open_and_handles_delayed_labels():
    raw = rides(4)
    raw[PICKUP] = pd.to_datetime(
        [
            "2022-12-31 23:59",
            "2023-01-01 00:00",
            "2023-01-31 23:50",
            "2023-02-01 00:00",
        ]
    )
    raw[DROPOFF] = raw[PICKUP] + pd.Timedelta(minutes=10)
    result = validate_month(raw, "2023-01", require_label_by_month_end=True)
    assert result.reasons["pickup_outside_month"] == 2
    assert result.pickup.index.tolist() == result.replay.index.tolist() == [1]
    mature = validate_month(raw, "2023-01")
    assert mature.replay.index.tolist() == [1, 2]


def test_distance_rules_have_separate_counts_and_preserve_pickup_rows():
    raw = rides(7)
    raw[DISTANCE] = pd.array(
        [None, np.inf, -np.inf, -1, 0, 100, 100.01], dtype="Float64"
    )
    before = raw.copy()
    result = validate_month(raw, "2023-01")
    assert result.replay.index.tolist() == [5]
    assert len(result.pickup) == len(raw)
    assert {k: v for k, v in result.reasons.items() if v} == {
        "missing_distance": 1,
        "nonfinite_distance": 2,
        "negative_distance": 1,
        "zero_distance": 1,
        "distance_over_limit": 1,
    }
    pd.testing.assert_frame_equal(before, raw)


def test_missing_and_invalid_fields_are_counted_before_filtering():
    raw = rides(6)
    raw.loc[0, PICKUP] = pd.NaT
    raw.loc[0, DISTANCE] = 0
    raw.loc[1, DROPOFF] = pd.NaT
    raw[PU] = pd.array([1, 1, None, 0, 1, 1], dtype="Int64")
    raw[DO] = [2, 2, 2, 2, np.nan, 2.5]
    result = validate_month(raw, "2023-01")
    assert result.pickup.index.tolist() == [4, 5]
    assert result.replay.empty
    assert result.counts()["excluded_from_replay"] == 6
    assert {k for k, v in result.reasons.items() if v} == {
        "missing_pickup_time",
        "missing_dropoff_time",
        "missing_pickup_zone",
        "invalid_pickup_zone",
        "missing_dropoff_zone",
        "invalid_dropoff_zone",
        "zero_distance",
    }
    assert sum(result.reasons.values()) == 7


def test_schema_fails_before_fit():
    frame = rides()
    with pytest.raises(ValueError, match="Missing required columns: trip_distance"):
        validate_month(frame.drop(columns=DISTANCE), "2023-01")
    with pytest.raises(ValueError, match="must be numeric"):
        validate_month(frame.assign(trip_distance="3.5"), "2023-01")
    with pytest.raises(ValueError, match="timezone-naive"):
        validate_month(
            frame.assign(lpep_pickup_datetime=frame[PICKUP].dt.tz_localize("UTC")),
            "2023-01",
        )


def test_pickup_records_do_not_depend_on_completed_trip_fields():
    frame = rides().assign(fare_amount=100, duration=3)
    expected = [{"pickup_zone": "161", "pickup_weekday": "6", "pickup_hour": "0"}]
    assert list(pickup_records(frame)) == expected
    assert list(pickup_records(frame[[PU, PICKUP]])) == expected


def write_splits(directory):
    for split, month in SPLITS.items():
        raw = rides(4, month)
        if split != "train":
            raw[PU] = 999
        raw.loc[0, DISTANCE] = 0
        raw.to_parquet(directory / f"green_tripdata_{month}.parquet")


def test_cli_data_and_comparison_use_the_same_rows_and_frozen_encoder(tmp_path):
    write_splits(tmp_path)
    directory = tmp_path / "output"
    prepare_replay(tmp_path, directory)
    audit = json.loads((directory / "data_audit.json").read_text())
    report = compare(tmp_path)
    assert report["splits"] == audit["splits"]
    assert report["environment_sha256"] == digest(report["environment"])
    assert report["source_sha256"] == digest(report["sources"])
    assert report["source_sha256"] != audit["source_sha256"]
    assert report["environment"]["uv_lock_sha256"] == file_digest(Path("uv.lock"))
    for stats in audit["splits"].values():
        assert stats["sha256"] == file_digest(tmp_path / stats["file"])
        assert stats["replay_rows"] == 3
        assert stats["pickup_rows"] == 4
    for metrics in report["rmse_minutes"].values():
        assert metrics == {
            "replay_paired": 0,
            "pickup_paired": 0,
            "pickup_all_pickups": 0,
        }
    with (directory / "dv.pkl").open("rb") as stream:
        encoder = pickle.load(stream)
    assert encoder.feature_names_ == ["PU_DO=161_141", "trip_distance"]
    with (directory / "test.pkl").open("rb") as stream:
        matrix, target = pickle.load(stream)
    assert matrix.shape == (3, 2)
    assert matrix[:, 0].nnz == 0
    assert target.tolist() == [10, 10, 10]


def test_missing_partition_and_empty_cohort_block_generation(tmp_path):
    output = tmp_path / "out"
    with pytest.raises(FileNotFoundError, match="2023-01"):
        prepare_replay(tmp_path, output)
    write_splits(tmp_path)
    rides(month="2023-01").to_parquet(tmp_path / "green_tripdata_2023-02.parquet")
    with pytest.raises(ValueError, match="val .*pickup_outside_month"):
        prepare_replay(tmp_path, output)
    assert not output.exists()


def test_lineage_checks_inputs_and_fingerprints_the_lock(tmp_path, monkeypatch):
    from module02 import preprocess_data
    from module03 import pipeline

    raw = tmp_path / "module02/data"
    raw.mkdir(parents=True)
    write_splits(raw)
    output = tmp_path / "module03/output/run"
    for source in (
        Path("uv.lock"),
        Path("module02/preprocess_data.py"),
        Path("module03/pipeline.py"),
        Path("module03/reliability.py"),
        *Path("src/mlops_zoomcamp").glob("*.py"),
    ):
        (tmp_path / source).parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, tmp_path / source)
    monkeypatch.setattr(preprocess_data, "ROOT", tmp_path)
    monkeypatch.setattr(pipeline, "PROJECT_DIR", tmp_path)
    monkeypatch.setattr(pipeline, "RAW_DATA_DIR", raw)
    monkeypatch.setattr(
        pipeline, "PREPROCESS_SCRIPT", tmp_path / "module02/preprocess_data.py"
    )
    monkeypatch.setattr(pipeline, "__file__", str(tmp_path / "module03/pipeline.py"))
    prepare_replay(raw, output)
    before = pipeline.capture_lineage.fn(str(output))
    assert before["schema_version"] == 4
    assert before["environment"]["uv_lock_sha256"] == file_digest(tmp_path / "uv.lock")
    assert len(before["files"]) == 6 and len(before["outputs"]) == 5
    encoder = output / "dv.pkl"
    original = encoder.read_bytes()
    encoder.write_bytes(b"wrong encoder")
    with pytest.raises(ValueError, match="dv.pkl changed"):
        pipeline.capture_lineage.fn(str(output))
    encoder.write_bytes(original)
    (tmp_path / "uv.lock").write_text("changed lock")
    with pytest.raises(ValueError, match="environment changed"):
        pipeline.capture_lineage.fn(str(output))
    prepare_replay(raw, output)
    after = pipeline.capture_lineage.fn(str(output))
    assert before["pipeline_fingerprint"] != after["pipeline_fingerprint"]
    rides().to_parquet(raw / "green_tripdata_2023-01.parquet")
    with pytest.raises(ValueError, match="train input changed"):
        pipeline.capture_lineage.fn(str(output))
