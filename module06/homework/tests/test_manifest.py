"""Real Parquet and a tiny local estimator. No course artifacts or AWS access."""

import json
import pickle
from hashlib import sha256
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pandas as pd
import pytest
from sklearn.dummy import DummyRegressor
from sklearn.feature_extraction import DictVectorizer

from mlops_zoomcamp import yellow_batch
from module04.homework import score
from module06.homework import batch


@pytest.fixture
def partition(tmp_path, monkeypatch):
    source = tmp_path / "data/yellow_tripdata_2023-01.parquet"
    source.parent.mkdir()
    output = tmp_path / "output/yellow_tripdata_2023-01_predictions.parquet"
    model = tmp_path / "model.bin"
    records = [{"PULocationID": "161", "DOLocationID": "141"}]
    encoder = DictVectorizer()
    forest = DummyRegressor().fit(encoder.fit_transform(records), [9.0])
    model.write_bytes(pickle.dumps((encoder, forest)))
    start = pd.Timestamp("2023-01-01")
    rows = pd.DataFrame(
        {
            "tpep_pickup_datetime": [start] * 3,
            "tpep_dropoff_datetime": start + pd.to_timedelta([9, 61, 1], unit="m"),
            "PULocationID": [161, None, 1],
            "DOLocationID": [141, 2, None],
        },
        index=[4, 10, 22],
    )
    rows.to_parquet(source)
    monkeypatch.setenv("INPUT_FILE_PATTERN", str(source))
    monkeypatch.setenv("OUTPUT_FILE_PATTERN", str(output))
    monkeypatch.setenv("MODEL_PATH", str(model))
    monkeypatch.setattr(score, "BASE_DIR", tmp_path)
    return SimpleNamespace(
        source=source,
        output=output,
        model=model,
        report=Path(str(output) + ".manifest.json"),
        rows=rows,
    )


def test_scoring_events_link_attempts_without_logging_paths(
    partition, monkeypatch, capsys
):
    correlation = "e90b89bf-3425-4aec-a0ae-4450a66422d8"
    monkeypatch.setenv("TAXI_CORRELATION_ID", correlation)
    batch.main(2023, 1)
    partition.source.unlink()
    with pytest.raises(FileNotFoundError):
        batch.main(2023, 1)

    logs = capsys.readouterr().err
    assert str(partition.source.parent) not in logs
    success, failure = map(json.loads, logs.splitlines())
    for event in (success, failure):
        assert event["correlation_id"] == correlation
        assert event["event"] == "yellow-score" and event["partition"] == "2023-01"
        assert event["release"] == "test-release"
    assert success["trace_id"] != failure["trace_id"]
    assert success["outcome"] == "succeeded" and success["rows"] == 2
    assert success["model_sha256"] == sha256(partition.model.read_bytes()).hexdigest()
    assert failure["outcome"] == "failed" and failure["failed_stage"] == "read_input"
    assert failure["error_type"] == "FileNotFoundError"


def test_repeat_and_verify_across_both_clis(partition):
    p = partition
    score.main(2023, 1)
    first = p.report.read_bytes(), p.output.read_bytes()
    batch.main(2023, 1)
    assert first == (p.report.read_bytes(), p.output.read_bytes())
    manifest = json.loads(first[0])
    assert manifest["partition"] == "2023-01"
    assert manifest["input"]["rows"] == 3
    assert manifest["excluded_rows"] == 1
    assert manifest["output"]["rows"] == 2
    assert manifest["mean_minutes"] == 9 and manifest["std_minutes"] == 0
    assert manifest["runtime"]["pyarrow"]
    for key, path in (("input", p.source), ("model", p.model), ("output", p.output)):
        assert manifest[key]["sha256"] == sha256(path.read_bytes()).hexdigest()
    assert pd.read_parquet(p.output)["ride_id"].tolist() == ["2023/01_4", "2023/01_22"]
    p.model.unlink()
    batch.main(2023, 1, verify=True)
    with pytest.raises(ValueError, match="different partition"):
        batch.main(2023, 2, verify=True)


@pytest.mark.parametrize("empty", [True, False])
def test_empty_or_filtered_partition_skips_model_and_writes_typed_output(
    partition, empty, capsys
):
    p = partition
    if empty:
        pd.DataFrame(columns=p.rows.columns).to_parquet(p.source, index=False)
    else:
        p.rows.iloc[[1]].to_parquet(p.source)
    p.model.write_bytes(b"model must not be deserialized")
    batch.main(2023, 1)
    report = json.loads(p.report.read_text())
    assert report["input"]["rows"] == report["excluded_rows"] == (0 if empty else 1)
    assert report["mean_minutes"] is report["std_minutes"] is None
    assert report["output"]["rows"] == 0
    frame = pd.read_parquet(p.output)
    assert frame.empty and frame.columns.tolist() == ["ride_id", "predicted_duration"]
    assert pd.api.types.is_string_dtype(frame["ride_id"])
    assert frame["predicted_duration"].dtype == "float64"
    assert "Mean prediction: n/a" in capsys.readouterr().out
    batch.main(2023, 1, verify=True)


def test_failed_manifest_write_leaves_detectable_mismatch(partition, monkeypatch):
    p = partition
    batch.main(2023, 1)
    p.rows.iloc[:0].to_parquet(p.source)
    write = batch.write_bytes

    def interrupted(path, data):
        if path.endswith(".json"):
            raise TimeoutError("lost manifest")
        write(path, data)

    with monkeypatch.context() as patch:
        patch.setattr(batch, "write_bytes", interrupted)
        with pytest.raises(TimeoutError):
            batch.main(2023, 1)
    with pytest.raises(ValueError, match="differs from the manifest"):
        batch.main(2023, 1, verify=True)
    batch.main(2023, 1)
    batch.main(2023, 1, verify=True)


def test_bad_metadata_and_duplicate_ids_fail_before_replacing_good_files(partition):
    p = partition
    batch.main(2023, 1)
    original = p.output.read_bytes()
    report = json.loads(p.report.read_text())
    report["output"]["rows"] += 1
    p.report.write_text(json.dumps(report))
    with pytest.raises(ValueError, match="counts"):
        batch.main(2023, 1, verify=True)
    p.rows.set_axis([42, 9, 42]).to_parquet(p.source)
    with pytest.raises(ValueError, match="Duplicate"):
        batch.main(2023, 1)
    assert p.output.read_bytes() == original


@pytest.mark.parametrize("predictions", [[np.inf], [np.nan], [], [1.0, 1.0], [[9.0]]])
def test_invalid_model_output_is_rejected(partition, predictions):
    frame = batch.prepare_data(partition.rows.iloc[:1], yellow_batch.LOCATIONS)
    encoder = SimpleNamespace(transform=list)
    model = SimpleNamespace(predict=lambda _: predictions)
    with pytest.raises(ValueError, match="one finite prediction"):
        batch.predict(frame, yellow_batch.LOCATIONS, encoder, model)


def test_reject_output_collision(partition, monkeypatch):
    monkeypatch.setenv("OUTPUT_FILE_PATTERN", str(partition.source))
    with pytest.raises(ValueError, match="overwrite"):
        batch.main(2023, 1)


@pytest.mark.parametrize("key", ["model", "runtime", "sources", "mean_minutes"])
def test_verification_requires_complete_metadata(partition, key):
    batch.main(2023, 1)
    report = json.loads(partition.report.read_text())
    del report[key]
    partition.report.write_text(json.dumps(report))
    with pytest.raises(ValueError, match="Incomplete batch manifest"):
        batch.main(2023, 1, verify=True)


def test_verification_rejects_malformed_model_digest(partition):
    batch.main(2023, 1)
    report = json.loads(partition.report.read_text())
    report["model"]["sha256"] = "unknown"
    partition.report.write_text(json.dumps(report))
    with pytest.raises(ValueError, match="digest"):
        batch.main(2023, 1, verify=True)


def test_missing_input_is_not_an_empty_partition(partition):
    partition.source.unlink()
    with pytest.raises(FileNotFoundError):
        batch.main(2023, 1)
    assert not partition.output.exists() and not partition.report.exists()


def test_empty_input_still_requires_columns(partition):
    partition.rows.iloc[:0].drop(columns="DOLocationID").to_parquet(partition.source)
    with pytest.raises(ValueError, match="DOLocationID"):
        batch.main(2023, 1)
    assert not partition.output.exists() and not partition.report.exists()


def bind_release(partition, monkeypatch, **changes):
    identity = {
        "name": "yellow-course",
        "version": "1",
        "contract": "yellow-duration-v1",
        "sha256": sha256(partition.model.read_bytes()).hexdigest(),
        **changes,
    }
    monkeypatch.setenv("TAXI_EXPECTED_MODEL", json.dumps(identity))
    monkeypatch.setenv("TAXI_RELEASE", "sha256:" + "e" * 64)


def test_mounted_data_and_manifest_migration(partition, tmp_path, monkeypatch):
    data = tmp_path / "volume"
    (data / "in").mkdir(parents=True)
    (data / "in/2023-01.parquet").write_bytes(partition.source.read_bytes())
    output = data / "out/2023-01.parquet"
    manifest = output.with_suffix(".parquet.manifest.json")
    batch.main(2023, 1, data_dir=data)
    original = output.read_bytes()
    old = json.loads(manifest.read_text())
    assert "producer" not in old
    assert not partition.output.exists()
    bind_release(partition, monkeypatch, sha256="0" * 64)
    with pytest.raises(ValueError, match="expected release"):
        batch.main(2023, 1, data_dir=data, verify=True)
    bind_release(partition, monkeypatch)
    batch.main(2023, 1, data_dir=data, verify=True)
    batch.main(2023, 1, data_dir=data)
    new = json.loads(manifest.read_text())
    assert new.pop("producer") == {
        "image_digest": "sha256:" + "e" * 64,
        "model_name": "yellow-course",
        "model_version": "1",
    }
    assert old == new and output.read_bytes() == original
    partition.model.unlink()
    batch.main(2023, 1, data_dir=data, verify=True)
    monkeypatch.setenv("TAXI_RELEASE", "sha256:" + "b" * 64)
    with pytest.raises(ValueError, match="another Yellow release"):
        batch.main(2023, 1, data_dir=data, verify=True)


@pytest.mark.parametrize(
    "changes",
    [
        {"name": "green-ci-fixture"},
        {"version": "2"},
        {"contract": "yellow-duration-v2"},
        {"sha256": "f" * 64},
        {"extra": "unchecked"},
    ],
)
def test_wrong_model_fails_before_pickle_and_publication(
    partition, monkeypatch, changes
):
    batch.main(2023, 1)
    original = partition.report.read_bytes(), partition.output.read_bytes()
    bind_release(partition, monkeypatch, **changes)
    monkeypatch.setattr(
        pickle, "loads", lambda _: pytest.fail("Unexpected pickle load")
    )
    with pytest.raises(ValueError, match="expected release"):
        batch.main(2023, 1)
    assert original == (partition.report.read_bytes(), partition.output.read_bytes())


@pytest.mark.parametrize("release", ["latest", "sha256:abc", ""])
def test_expected_model_requires_a_pinned_release_even_if_empty(
    partition, monkeypatch, release
):
    partition.rows.iloc[:0].to_parquet(partition.source)
    bind_release(partition, monkeypatch)
    monkeypatch.setenv("TAXI_RELEASE", release)
    with pytest.raises(ValueError, match="pinned Yellow release"):
        batch.main(2023, 1)
    assert not partition.report.exists() and not partition.output.exists()


@pytest.mark.parametrize("producer", [None, {}, "unknown", {"image_digest": "latest"}])
def test_extended_manifest_rejects_incomplete_producer(partition, producer):
    batch.main(2023, 1)
    report = json.loads(partition.report.read_text())
    report["producer"] = producer
    partition.report.write_text(json.dumps(report))
    with pytest.raises(ValueError, match="producer|Incomplete batch manifest"):
        batch.main(2023, 1, verify=True)
