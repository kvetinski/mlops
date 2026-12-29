"""Content-based provenance for local Green Taxi runs."""

import hashlib
import json
import platform
from importlib.metadata import version
from pathlib import Path


def file_digest(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def digest(value: object) -> str:
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(encoded.encode("utf-8")).hexdigest()


def green_provenance(root: Path, *, comparison: bool = False) -> dict[str, object]:
    files = [
        "src/mlops_zoomcamp/config.py",
        "src/mlops_zoomcamp/features.py",
        "src/mlops_zoomcamp/replay.py",
        "src/mlops_zoomcamp/registry.py",
        "src/mlops_zoomcamp/green_data.py",
        "src/mlops_zoomcamp/trips.py",
        "src/mlops_zoomcamp/provenance.py",
        "module02/preprocess_data.py",
    ]
    if comparison:
        files.append("module02/compare_features.py")
    sources = {name: file_digest(root / name) for name in files}
    environment = {
        "python": platform.python_version(),
        "platform": platform.system(),
        "machine": platform.machine(),
        "uv_lock_sha256": file_digest(root / "uv.lock"),
        "packages": {
            name: version(name)
            for name in ("numpy", "pandas", "pyarrow", "scipy", "scikit-learn")
        },
    }
    return {
        "sources": sources,
        "source_sha256": digest(sources),
        "environment": environment,
        "environment_sha256": digest(environment),
    }
