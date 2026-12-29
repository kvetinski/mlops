"""End-to-end S3 batch-scoring test against local LocalStack only.

Set BATCH_IMAGE to score inside a Linux container with host networking.
"""

import io
import json
import os
import pickle
import subprocess
import sys
from datetime import datetime
from hashlib import sha256
from pathlib import Path
from urllib.parse import urlparse

import boto3
import numpy as np
import pandas as pd
from botocore.config import Config
from botocore.exceptions import ClientError

ROOT = Path(__file__).resolve().parents[2]
BATCH = Path(__file__).resolve().parent / "batch.py"
MODEL = ROOT / "module04" / "homework" / "model.bin"
ENDPOINT = os.getenv("S3_ENDPOINT_URL", "http://127.0.0.1:4566")
BUCKET = os.getenv("S3_BUCKET", "nyc-duration")
YEAR, MONTH = 2023, 1
INPUT_KEY = "in/2023-01.parquet"
OUTPUT_KEY = "out/2023-01.parquet"


def dt(hour: int, minute: int, second: int = 0) -> datetime:
    return datetime(2023, 1, 1, hour, minute, second)


def fixture() -> pd.DataFrame:
    return pd.DataFrame(
        [
            (None, None, dt(1, 1), dt(1, 10)),
            (1, 1, dt(1, 2), dt(1, 10)),
            (1, None, dt(1, 2, 0), dt(1, 2, 59)),
            (3, 4, dt(1, 2, 0), dt(2, 2, 1)),
        ],
        columns=[
            "PULocationID",
            "DOLocationID",
            "tpep_pickup_datetime",
            "tpep_dropoff_datetime",
        ],
    )


def main() -> None:
    # Fail closed: integration test must never connect to real AWS by accident.
    hostname = urlparse(ENDPOINT).hostname
    if hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise RuntimeError("Integration test requires a loopback S3 endpoint")

    s3 = boto3.client(
        "s3",
        endpoint_url=ENDPOINT,
        aws_access_key_id="test",
        aws_secret_access_key="test",
        region_name="us-east-1",
        config=Config(s3={"addressing_style": "path"}),
    )
    evidence = os.getenv("BATCH_EVIDENCE")
    if evidence and not os.getenv("BATCH_IMAGE"):
        raise RuntimeError("Release evidence requires a tested image")
    try:
        s3.head_bucket(Bucket=BUCKET)
    except ClientError as exc:
        if not evidence and exc.response["ResponseMetadata"]["HTTPStatusCode"] == 404:
            s3.create_bucket(Bucket=BUCKET)
        else:
            raise

    source = fixture()
    buffer = io.BytesIO()
    source.to_parquet(buffer, engine="pyarrow", compression=None, index=False)
    raw = buffer.getvalue()
    s3.put_object(Bucket=BUCKET, Key=INPUT_KEY, Body=raw)
    assert s3.head_object(Bucket=BUCKET, Key=INPUT_KEY)["ContentLength"] == len(raw)
    print("Uploaded fixture bytes:", len(raw))

    settings = {
        "S3_ENDPOINT_URL": ENDPOINT,
        "AWS_ACCESS_KEY_ID": "test",
        "AWS_SECRET_ACCESS_KEY": "test",
        "AWS_DEFAULT_REGION": "us-east-1",
        "AWS_EC2_METADATA_DISABLED": "true",
        "INPUT_FILE_PATTERN": f"s3://{BUCKET}/in/{{year:04d}}-{{month:02d}}.parquet",
        "OUTPUT_FILE_PATTERN": f"s3://{BUCKET}/out/{{year:04d}}-{{month:02d}}.parquet",
    }
    image = os.getenv("BATCH_IMAGE")
    if image:
        print("Scoring inside", image, flush=True)
        command = ["docker", "run", "--rm", "--network", "host"]
        for key in settings:
            command.extend(["-e", key])
        command.append(image)
    else:
        command = [sys.executable, str(BATCH)]
        settings["MODEL_PATH"] = str(MODEL)

    def run(month, *args):
        subprocess.run(
            [*command, str(YEAR), str(month), *args],
            cwd=str(ROOT),
            env={**os.environ, **settings},
            check=True,
        )

    def fetch(key):
        stream = s3.get_object(Bucket=BUCKET, Key=key)["Body"]
        try:
            return stream.read()
        finally:
            stream.close()

    run(MONTH)
    parquet = fetch(OUTPUT_KEY)
    manifest = json.loads(fetch(OUTPUT_KEY + ".manifest.json"))
    assert manifest["input"]["sha256"] == sha256(raw).hexdigest()
    assert manifest["model"]["sha256"] == sha256(MODEL.read_bytes()).hexdigest()
    assert manifest["output"]["sha256"] == sha256(parquet).hexdigest()
    assert manifest["output"]["rows"] == manifest["excluded_rows"] == 2
    output = pd.read_parquet(io.BytesIO(parquet))
    run(MONTH, "--verify")

    assert output.columns.tolist() == ["ride_id", "predicted_duration"]
    assert output["ride_id"].tolist() == ["2023/01_0", "2023/01_1"]
    assert len(output) == 2
    assert np.isfinite(output["predicted_duration"].to_numpy()).all()

    # Independent oracle for exact predictions, based on fixture and course model.
    with MODEL.open("rb") as file:
        vectorizer, model = pickle.load(file)  # trusted course file
    features = [
        {"PULocationID": "-1", "DOLocationID": "-1"},
        {"PULocationID": "1", "DOLocationID": "1"},
    ]
    expected = model.predict(vectorizer.transform(features))
    np.testing.assert_allclose(
        output["predicted_duration"].to_numpy(), expected, rtol=1e-10
    )
    print("Prediction sum:", round(float(output["predicted_duration"].sum()), 4))
    empty = source.iloc[:0].to_parquet(index=False)
    s3.put_object(Bucket=BUCKET, Key="in/2023-02.parquet", Body=empty)
    run(2)
    key = "out/2023-02.parquet"
    empty_output = fetch(key)
    empty_report = json.loads(fetch(key + ".manifest.json"))
    assert empty_report["input"]["rows"] == empty_report["output"]["rows"] == 0
    assert empty_report["mean_minutes"] is None and empty_report["std_minutes"] is None
    assert empty_report["output"]["sha256"] == sha256(empty_output).hexdigest()
    assert pd.read_parquet(io.BytesIO(empty_output)).dtypes.equals(output.dtypes)
    run(2, "--verify")
    if evidence:
        Path(evidence).write_text(
            json.dumps(
                {
                    "image_id": image,
                    "fixture": manifest,
                    "prediction_sum": float(expected.sum()),
                    "empty": empty_report,
                },
                indent=2,
                sort_keys=True,
                allow_nan=False,
            )
            + "\n"
        )
    print("S3 INTEGRATION TEST PASSED")


if __name__ == "__main__":
    main()
