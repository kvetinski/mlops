"""Yellow Taxi scoring and a deterministic manifest for local and S3 writers."""

from __future__ import annotations

import hashlib
import io
import json
import math
import os
import pickle
import platform
import re
import tempfile
from collections.abc import Callable
from importlib.metadata import version
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from mlops_zoomcamp import trips

LOCATIONS = ["PULocationID", "DOLocationID"]
REQUIRED = [*LOCATIONS, "tpep_pickup_datetime", "tpep_dropoff_datetime"]
CONTRACT = "yellow-duration-v1"
MODEL_NAME = "yellow-course"
MODEL_VERSION = "1"
RUNTIME_PACKAGES = ("numpy", "scipy", "pandas", "pyarrow")


def sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def prepare_data(df: pd.DataFrame, categorical: list[str]) -> pd.DataFrame:
    if categorical != LOCATIONS:
        raise ValueError("Expected pickup and drop-off location columns")
    missing = sorted(set(REQUIRED) - set(df.columns))
    if missing:
        raise ValueError(f"Missing required columns: {missing}")
    if df.empty:
        # Even a valid empty Parquet file can have Arrow null-typed columns.
        return df.assign(duration=pd.Series(dtype="float64"))
    return trips.yellow_batch_trips(df)


def predict(
    df: pd.DataFrame, categorical: list[str], vectorizer: Any, model: Any
) -> np.ndarray[Any, np.dtype[np.float64]]:
    if df.empty:
        return np.empty(0, dtype=np.float64)
    if categorical != LOCATIONS:
        raise ValueError("Expected pickup and drop-off location columns")
    features = vectorizer.transform(trips.yellow_locations(df))
    predictions = np.asarray(model.predict(features), dtype=np.float64)
    if predictions.shape != (len(df),) or not np.isfinite(predictions).all():
        raise ValueError("Expected one finite prediction per eligible trip")
    return predictions


def make_predictions(
    df: pd.DataFrame, predictions: Any, year: int, month: int
) -> pd.DataFrame:
    ids = f"{year:04d}/{month:02d}_" + df.index.astype(str)
    if not ids.is_unique:
        raise ValueError("Duplicate ride IDs in partition")
    return pd.DataFrame(
        {
            "ride_id": pd.Series(ids, dtype="string"),
            "predicted_duration": np.asarray(predictions, dtype=np.float64),
        }
    )


def write_local(location: str, data: bytes) -> None:
    """A reader sees either the old file or the entire replacement."""
    path = Path(location)
    path.parent.mkdir(parents=True, exist_ok=True)
    stage = tempfile.NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with stage:
            stage.write(data)
        os.replace(stage.name, path)
    finally:
        Path(stage.name).unlink(missing_ok=True)


def check_model(expected: str, digest: str) -> None:
    """Check the packaged identity before loading the exact bytes being scored."""
    identity = {
        "name": MODEL_NAME,
        "version": MODEL_VERSION,
        "contract": CONTRACT,
        "sha256": digest,
    }
    if json.loads(expected) != identity:
        raise ValueError("Yellow model differs from the expected release")


def score_partition(
    year: int,
    month: int,
    input_path: str,
    output_path: str,
    model_path: Path,
    *,
    read: Callable[[str], bytes],
    write: Callable[[str, bytes], None],
    expected_model: str | None = None,
    image_digest: str | None = None,
) -> dict[str, Any]:
    if not 1 <= year <= 9999 or not 1 <= month <= 12:
        raise ValueError("Expected a year from 1 to 9999 and a month from 1 to 12")
    manifest_path = output_path + ".manifest.json"
    for destination in (output_path, manifest_path):
        if destination == input_path or (
            not destination.startswith("s3://")
            and Path(destination).resolve()
            in (Path(input_path).resolve(), model_path.resolve())
        ):
            raise ValueError("Output would overwrite the input or model")

    raw = read(input_path)
    input_hash = sha256(raw)
    frame = pd.read_parquet(io.BytesIO(raw), engine="pyarrow", columns=REQUIRED)
    del raw
    total = len(frame)
    eligible = prepare_data(frame, LOCATIONS)
    del frame
    # Only load a verified, trusted model. Pickle can execute Python code.
    model_bytes = model_path.read_bytes()
    model_hash = sha256(model_bytes)
    if expected_model is not None:
        check_model(expected_model, model_hash)
        if not image_digest or not re.fullmatch(r"sha256:[a-f0-9]{64}", image_digest):
            raise ValueError("Expected a pinned Yellow release digest")
    if eligible.empty:
        predictions = np.empty(0, dtype=np.float64)
    else:
        encoder, model = pickle.loads(model_bytes)
        predictions = predict(eligible, LOCATIONS, encoder, model)
    result = make_predictions(eligible, predictions, year, month)
    output = result.to_parquet(engine="pyarrow", compression=None, index=False)
    manifest = {
        "schema_version": 1,
        "contract": CONTRACT,
        "partition": f"{year:04d}-{month:02d}",
        "input": {"path": input_path, "sha256": input_hash, "rows": total},
        "model": {
            "sha256": model_hash,
            "scikit_learn": version("scikit-learn"),
        },
        "runtime": {
            "python": platform.python_version(),
            **{name: version(name) for name in RUNTIME_PACKAGES},
        },
        "sources": {
            p.name: sha256(p.read_bytes())
            for p in (Path(__file__), Path(trips.__file__))
        },
        "output": {
            "path": output_path,
            "sha256": sha256(output),
            "rows": len(result),
            "bytes": len(output),
            "columns": list(result.columns),
        },
        "excluded_rows": total - len(result),
        "mean_minutes": float(predictions.mean()) if len(result) else None,
        "std_minutes": float(predictions.std()) if len(result) else None,
    }
    if expected_model is not None:
        manifest["producer"] = {
            "image_digest": image_digest,
            "model_name": MODEL_NAME,
            "model_version": MODEL_VERSION,
        }
    encoded = (
        json.dumps(manifest, sort_keys=True, indent=2, allow_nan=False).encode() + b"\n"
    )
    # Publish the manifest last. Consumers check its hash against the bytes they read.
    write(output_path, output)
    write(manifest_path, encoded)
    return manifest


def validate_manifest(manifest: dict[str, Any]) -> None:
    """Validate recorded provenance without depending on the producer's runtime."""
    if (
        not isinstance(manifest, dict)
        or manifest.get("schema_version") != 1
        or manifest.get("contract") != CONTRACT
    ):
        raise ValueError("Unexpected batch manifest contract")
    try:
        if "producer" in manifest:
            producer = manifest["producer"]
            if (
                not isinstance(producer, dict)
                or not re.fullmatch(r"sha256:[a-f0-9]{64}", producer["image_digest"])
                or producer["model_name"] != MODEL_NAME
                or not re.fullmatch("[1-9][0-9]*", producer["model_version"])
            ):
                raise ValueError("Invalid batch producer")
        hashes = (
            manifest["input"]["sha256"],
            manifest["model"]["sha256"],
            manifest["output"]["sha256"],
            manifest["sources"]["trips.py"],
            manifest["sources"]["yellow_batch.py"],
        )
        labels = (
            manifest["input"]["path"],
            manifest["output"]["path"],
            manifest["model"]["scikit_learn"],
            manifest["runtime"]["python"],
            *(manifest["runtime"][name] for name in RUNTIME_PACKAGES),
        )
        counts = (
            manifest["input"]["rows"],
            manifest["excluded_rows"],
            manifest["output"]["rows"],
        )
        if not all(re.fullmatch(r"[0-9a-f]{64}", value) for value in hashes):
            raise ValueError("Invalid provenance digest")
        if not all(isinstance(value, str) and value.strip() for value in labels):
            raise ValueError("Invalid path or runtime metadata")
        if not all(type(value) is int and value >= 0 for value in counts):
            raise ValueError("Invalid row counts")
        if any(
            manifest[key] is not None and type(manifest[key]) not in (int, float)
            for key in ("mean_minutes", "std_minutes")
        ):
            raise ValueError("Invalid prediction statistics")
        if not re.fullmatch(r"[0-9]{4}-(0[1-9]|1[0-2])", manifest["partition"]):
            raise ValueError("Invalid partition")
    except (KeyError, TypeError) as error:
        raise ValueError("Incomplete batch manifest") from error


def verify_output(output_path: str, read: Callable[[str], bytes]) -> dict[str, Any]:
    manifest: dict[str, Any] = json.loads(read(output_path + ".manifest.json"))
    validate_manifest(manifest)
    output = manifest["output"]
    data = read(output_path)
    if (
        output["path"] != output_path
        or output["sha256"] != sha256(data)
        or output.get("bytes") != len(data)
    ):
        raise ValueError("Parquet output differs from the manifest")
    frame = pd.read_parquet(io.BytesIO(data), engine="pyarrow")
    if (
        len(frame) != output["rows"]
        or list(frame.columns) != output.get("columns")
        or output["columns"] != ["ride_id", "predicted_duration"]
        or not pd.api.types.is_string_dtype(frame["ride_id"])
        or frame["predicted_duration"].dtype != np.dtype("float64")
        or manifest["input"]["rows"] != len(frame) + manifest["excluded_rows"]
    ):
        raise ValueError("Output schema or counts differ from the manifest")
    ids = frame["ride_id"]
    values = frame["predicted_duration"].to_numpy()
    prefix = manifest["partition"].replace("-", "/") + "_"
    if (
        ids.isna().any()
        or not ids.is_unique
        or not ids.str.startswith(prefix).all()
        or not np.isfinite(values).all()
    ):
        raise ValueError("Invalid ride IDs or predictions")
    for key, statistic in (("mean_minutes", values.mean), ("std_minutes", values.std)):
        expected = manifest[key]
        if len(values):
            if expected is None or not math.isclose(
                float(statistic()), expected, abs_tol=1e-12
            ):
                raise ValueError(f"Invalid {key}")
        elif expected is not None:
            raise ValueError(f"Expected null {key} for an empty partition")
    return manifest


def print_summary(manifest: dict[str, Any]) -> None:
    print("Rows:", manifest["output"]["rows"])
    for key, label in (("mean_minutes", "Mean"), ("std_minutes", "Std")):
        value = manifest[key]
        print(f"{label} prediction:", "n/a" if value is None else f"{value:.4f}")
    print("Input:", manifest["input"]["path"])
    print("Output:", manifest["output"]["path"])
    print("Manifest:", manifest["output"]["path"] + ".manifest.json")
