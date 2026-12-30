"""Check the copied partition independently of the cluster and its producer."""

import json
import pickle
import re
import sys
from hashlib import sha256
from pathlib import Path

import numpy as np
import pandas as pd

from mlops_zoomcamp.yellow_batch import verify_output
from module06.homework.integration_test import MODEL


def check(report: Path) -> None:
    spec = json.loads((report / "yellow.json").read_text())
    output = "/data/out/2023-01.parquet"
    files = {
        output: report / "output.parquet",
        output + ".manifest.json": report / "manifest.json",
    }
    manifest = verify_output(output, lambda key: files[key].read_bytes())
    model = MODEL.read_bytes()
    pinned = Path("module06/homework/model.sha256").read_text().split()[0]
    if (
        sha256(model).hexdigest() != pinned
        or manifest["model"]["sha256"] != pinned
        or spec["model"]["sha256"] != pinned
        or manifest["contract"] != spec["model"]["contract"]
        or manifest["partition"] != "2023-01"
        or manifest["input"]["sha256"]
        != sha256((report / "input.parquet").read_bytes()).hexdigest()
        or manifest["input"]["rows"] != 4
        or manifest["excluded_rows"] != 2
        or manifest["producer"]
        != {
            "image_digest": spec["digest"],
            "model_name": spec["model"]["name"],
            "model_version": spec["model"]["version"],
        }
    ):
        raise ValueError("Unexpected Yellow release or partition")
    # The reference records encode the two retained rows independently of preprocessing.
    vectorizer, estimator = pickle.loads(model)
    records = [{"PULocationID": zone, "DOLocationID": zone} for zone in ("-1", "1")]
    expected = estimator.predict(vectorizer.transform(records))
    frame = pd.read_parquet(files[output])
    if frame["ride_id"].tolist() != ["2023/01_0", "2023/01_1"]:
        raise ValueError("Unexpected ride IDs")
    np.testing.assert_allclose(frame["predicted_duration"], expected, rtol=1e-10)
    traces = set()
    for step in ("score", "retry", "mismatch", "verify"):
        event = json.loads((report / f"{step}-event.json").read_text())
        if (
            event["partition"] != manifest["partition"]
            or event["release"] != spec["digest"]
            or event["event"]
            != ("yellow-verify" if step == "verify" else "yellow-score")
            or not re.fullmatch("[0-9a-f]{32}", event["trace_id"])
            or event["trace_id"] in traces
        ):
            raise ValueError(f"Unexpected completion event for {step}")
        traces.add(event["trace_id"])
        if step == "mismatch":
            if (
                event["outcome"] != "failed"
                or event["failed_stage"] != "score"
                or "Yellow model differs from the expected release"
                not in (report / "mismatch.log").read_text()
            ):
                raise ValueError("Expected a model identity failure")
        elif (
            event["outcome"] != "succeeded"
            or event["rows"] != 2
            or event["output_sha256"] != manifest["output"]["sha256"]
            or event["model_sha256"] != pinned
        ):
            raise ValueError(f"Wrong result in {step} event")
    print(
        f"Verified two rides, sum {expected.sum():.4f} minutes and four completion events"
    )


if __name__ == "__main__":
    check(Path(sys.argv[1]))
