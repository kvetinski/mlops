"""Pure helpers for the local, Linux-only MLOps Zoomcamp pipeline.

Registration de-duplication is coordinated with a POSIX file lock.
This coordinates processes on ONE host sharing the same lock directory,
not distributed workers on independent machines.
"""

import fcntl
import hashlib
import json
import math
import time
from calendar import monthrange
from contextlib import contextmanager
from datetime import date
from pathlib import Path

import requests

FINGERPRINT_TAG = "pipeline_fingerprint"


def input_lag_days(periods: dict[str, str], splits: dict) -> int:
    """Worst gap between the last eligible pickup date and its expected month end."""
    gaps = []
    for split in ("train", "val", "test"):
        month = periods[split]
        start = date.fromisoformat(month + "-01")
        last = date.fromisoformat(splits[split]["latest_replay_date"])
        if last.replace(day=1) != start:
            raise ValueError(f"Unexpected {split} pickup date for {month}")
        gaps.append(monthrange(start.year, start.month)[1] - last.day)
    return max(gaps)


def check_freshness(periods, splits, fields):
    gap = input_lag_days(periods, splits)
    fields["input_lag_days"] = gap
    if gap:
        raise ValueError(f"Stale scheduled input, maximum gap {gap} day(s)")


def is_retryable_health_error(exc: Exception) -> bool:
    """Limit automatic Prefect retries to transient HTTP/network errors."""
    if isinstance(
        exc, (requests.exceptions.ConnectionError, requests.exceptions.Timeout)
    ):
        return True
    if isinstance(exc, requests.exceptions.HTTPError):
        return exc.response is not None and exc.response.status_code in {
            429,
            500,
            502,
            503,
            504,
        }
    return False


def quality_decision(rmse: float, threshold: float = 5.5) -> bool:
    if not math.isfinite(rmse) or rmse < 0:
        raise ValueError(f"Invalid RMSE: {rmse}")
    return rmse <= threshold


def fingerprint_from_manifest(manifest: dict) -> str:
    """Only input identity affects reuse. Output integrity is checked separately."""
    files = manifest["files"]
    if (
        len(files) != 6
        or len([p for p in files if p.startswith("module02/data/")]) != 3
    ):
        raise ValueError("Fingerprint requires 3 raw datasets and 3 code files")
    payload = {
        "periods": manifest["periods"],
        "model_params": manifest["model_params"],
        "environment": manifest["environment"],
        "files": {path: value["sha256"] for path, value in files.items()},
    }
    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(serialized.encode("utf-8")).hexdigest()


@contextmanager
def local_registry_lock(lock_dir: Path, model_name: str, timeout: float = 300):
    """Bound local lock waits. A dead process automatically releases its lock."""
    lock_dir = Path(lock_dir)
    lock_dir.mkdir(parents=True, exist_ok=True)
    safe_name = hashlib.sha256(model_name.encode()).hexdigest()[:24]
    deadline = time.monotonic() + timeout
    with (lock_dir / f"{safe_name}.lock").open("a+b") as handle:
        while True:
            try:
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise TimeoutError(
                        f"Timed out waiting for local lock {safe_name}"
                    ) from None
                time.sleep(0.1)
        try:
            yield handle.fileno()
        finally:
            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)


def register_once(
    *,
    client,
    register_fn,
    model_name: str,
    model_uri: str,
    fingerprint: str,
    run_id: str,
    flow_id: str,
    lock_dir: Path,
    timeout: int = 300,
):
    """Reuse a registered version with the same fingerprint if it exists.

    register_fn must accept keyword args: model_uri, name, tags.
    For MLflow 3 pass mlflow.register_model. The tags are supplied IN the
    create call, not written afterward, to aid recovery from lost responses.
    """
    with local_registry_lock(lock_dir, model_name, timeout):
        query = f"name='{model_name}'"
        versions = client.search_model_versions(query)
        while True:
            for version in versions:
                if version.tags.get(FINGERPRINT_TAG) == fingerprint:
                    if getattr(version, "status", "READY") != "READY":
                        raise RuntimeError(
                            f"Matching version {version.version} is {version.status}"
                        )
                    return version, False
            if not getattr(versions, "token", None):
                break
            versions = client.search_model_versions(query, page_token=versions.token)

        version = register_fn(
            model_uri=model_uri,
            name=model_name,
            tags={
                FINGERPRINT_TAG: fingerprint,
                "source_mlflow_run_id": run_id,
                "source_prefect_flow_run_id": flow_id,
            },
        )
        return version, True
