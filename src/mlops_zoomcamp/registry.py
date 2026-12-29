"""Resolve aliases once and check a local or registered replay bundle."""

import math
from importlib.metadata import version
from pathlib import Path
from typing import Any

import mlflow
import mlflow.sklearn
import numpy as np
from mlflow import MlflowClient
from mlflow.models import ModelSignature
from mlflow.types import ColSpec, Schema, TensorSpec

from mlops_zoomcamp.config import MODEL_NAME, MODEL_VERSION
from mlops_zoomcamp.replay import (
    EXAMPLE,
    FORMAT,
    INPUTS,
    bundle,
    feature_code_digest,
    validate_bundle,
)


def uri(version: str | int) -> str:
    version = str(version)
    if not version.isascii() or not version.isdecimal() or version.startswith("0"):
        raise ValueError("Expected a positive model version")
    return f"models:/{MODEL_NAME}/{version}"


def selected_version(client: MlflowClient) -> str:
    if MODEL_VERSION:
        return MODEL_VERSION
    return str(client.get_model_version_by_alias(MODEL_NAME, "champion").version)


def signature() -> ModelSignature:
    return ModelSignature(
        inputs=Schema(
            [
                ColSpec(kind, name)
                for kind, name in zip(("long", "long", "double"), INPUTS, strict=True)
            ]
        ),
        outputs=Schema([TensorSpec(np.dtype("float64"), (-1,))]),
    )


def load_replay(source: str | Path) -> tuple[Any, dict[str, Any]]:
    # get_model_info() also looks up the logged model, even for a local directory.
    info = mlflow.models.Model.load(str(source))
    if info.signature != signature() or not info.saved_input_example_info:
        raise ValueError(
            "Missing replay signature or example. Re-register the bundled pipeline."
        )
    if isinstance(source, Path) and not (source / "input_example.json").is_file():
        raise ValueError("Missing input example")
    model = mlflow.sklearn.load_model(str(source))
    metadata = info.metadata or {}
    validate_bundle(model, metadata)
    if not math.isfinite(float(model.predict(EXAMPLE)[0])):
        raise ValueError("Invalid reference prediction")
    return model, metadata


def log_replay(
    encoder: Any, forest: Any, audit: dict[str, Any], *, model_id: str | None = None
) -> str:
    pipeline = bundle(encoder, forest)
    metadata = {
        "format": FORMAT,
        "feature_code_sha256": feature_code_digest(),
        "contract": audit["contract"],
        "encoder_sha256": audit["encoder_sha256"],
        "inputs": {key: value["sha256"] for key, value in audit["splits"].items()},
        "periods": {key: value["month"] for key, value in audit["splits"].items()},
    }
    validate_bundle(pipeline, metadata)
    info = mlflow.sklearn.log_model(
        sk_model=pipeline,
        model_id=model_id,
        name="green-replay",
        input_example=EXAMPLE,
        signature=signature(),
        pip_requirements=[
            f"{name}=={version(name)}"
            for name in ("mlflow", "numpy", "scipy", "pandas", "scikit-learn", "skops")
        ],
        metadata=metadata,
        code_paths=[str(Path(__file__).resolve().parent)],
        serialization_format="skops",
        skops_trusted_types=[
            "sklearn.tree._tree.Tree",
            "mlops_zoomcamp.replay.replay_records",
        ],
    )
    return str(info.model_uri)
