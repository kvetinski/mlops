"""Stage a single validated model version without touching the legacy package."""

import shutil
import tempfile
from pathlib import Path

import mlflow
import mlflow.artifacts
import yaml

from mlops_zoomcamp.config import MODEL_NAME, TRACKING_URI
from mlops_zoomcamp.registry import load_replay, selected_version, uri
from mlops_zoomcamp.replay import EXAMPLE

ARTIFACTS_DIR = Path(__file__).resolve().parent / "artifacts"


def install(version: str, destination: Path):
    destination.mkdir(parents=True, exist_ok=True)
    target = destination / "bundle"
    with tempfile.TemporaryDirectory(dir=destination) as tmp:
        staging = Path(tmp)
        downloaded = mlflow.artifacts.download_artifacts(
            artifact_uri=uri(version), dst_path=tmp
        )
        candidate = staging / "candidate"
        shutil.copytree(downloaded, candidate)
        model, _ = load_replay(candidate)
        (candidate / "registered_model_meta").write_text(
            yaml.safe_dump(
                {
                    "model_name": MODEL_NAME,
                    "model_version": version,
                }
            )
        )
        previous = staging / "previous"
        if target.exists():
            target.rename(previous)
        try:
            candidate.rename(target)
        except OSError:
            if previous.exists():
                previous.rename(target)
            raise
        print(f"Packaged {uri(version)} in {target}")
        print(f"Reference prediction: {model.predict(EXAMPLE)[0]:.2f} minutes")


def main():
    mlflow.set_tracking_uri(TRACKING_URI)
    install(selected_version(mlflow.MlflowClient()), ARTIFACTS_DIR)


if __name__ == "__main__":
    main()
