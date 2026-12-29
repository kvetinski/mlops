"""Green Taxi replay model shared by training, registration and serving."""

from pathlib import Path
from typing import Any

import pandas as pd
from sklearn.pipeline import Pipeline  # type: ignore[import-untyped]
from sklearn.preprocessing import FunctionTransformer  # type: ignore[import-untyped]

from mlops_zoomcamp.features import GreenFeatures, green_features
from mlops_zoomcamp.green_data import CONTRACT_VERSION, DISTANCE, DO, PU
from mlops_zoomcamp.provenance import digest, file_digest

INPUTS = [PU, DO, DISTANCE]
EXAMPLE = pd.DataFrame([{PU: 161, DO: 141, DISTANCE: 3.5}])
FORMAT = "green-replay-v1"


def feature_code_digest() -> str:
    # MLflow adds bundled code to sys.path, but an API worker may already have
    # imported this package. Reject a mismatched local transformation.
    return digest(
        {
            name: file_digest(Path(__file__).with_name(name))
            for name in ("features.py", "replay.py")
        }
    )


def replay_records(frame: pd.DataFrame) -> list[GreenFeatures]:
    """Transform the three API columns, ignoring any label or extra fields."""
    return [
        green_features(*row) for row in frame[INPUTS].itertuples(index=False, name=None)
    ]


def encoder_digest(encoder: Any) -> str:
    names = encoder.get_feature_names_out().tolist()
    if encoder.vocabulary_ != {name: i for i, name in enumerate(names)}:
        raise ValueError("Inconsistent encoder vocabulary")
    return digest(names)


def bundle(encoder: Any, forest: Any) -> Pipeline:
    if len(encoder.vocabulary_) != forest.n_features_in_:
        raise ValueError("Feature dimension mismatch")
    return Pipeline(
        [
            ("features", FunctionTransformer(replay_records, validate=False)),
            ("encoder", encoder),
            ("forest", forest),
        ]
    )


def validate_bundle(model: Any, metadata: dict[str, Any]) -> None:
    if metadata.get("format") != FORMAT or metadata.get("contract") != CONTRACT_VERSION:
        raise ValueError("Expected a versioned Green Taxi replay pipeline")
    if metadata.get("feature_code_sha256") != feature_code_digest():
        raise ValueError("Feature code differs from the registered model")
    if not isinstance(model, Pipeline) or list(model.named_steps) != [
        "features",
        "encoder",
        "forest",
    ]:
        raise ValueError("Missing replay preprocessing or estimator")
    encoder = model.named_steps["encoder"]
    if len(encoder.vocabulary_) != model.named_steps["forest"].n_features_in_:
        raise ValueError("Feature dimension mismatch")
    if encoder_digest(encoder) != metadata.get("encoder_sha256"):
        raise ValueError("Encoder mapping differs from the trained model")
