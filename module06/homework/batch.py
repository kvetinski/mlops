"""NYC Yellow Taxi batch scoring with local filesystem or S3 storage.

Module 6 refactor: separate pure transformations, model inference, and I/O.
The CLI retains Module 4's local defaults; env templates override for integration tests.
"""

import argparse
import os
from pathlib import Path
from urllib.parse import urlparse

from mlops_zoomcamp.yellow_batch import make_predictions as make_predictions
from mlops_zoomcamp.yellow_batch import predict as predict
from mlops_zoomcamp.yellow_batch import prepare_data as prepare_data
from mlops_zoomcamp.yellow_batch import (
    print_summary,
    score_partition,
    verify_output,
    write_local,
)

PROJECT_ROOT = Path(__file__).resolve().parents[2]
HOMEWORK_DIR = Path(__file__).resolve().parent
DEFAULT_MODEL = PROJECT_ROOT / "module04" / "homework" / "model.bin"


def get_input_path(year: int, month: int) -> str:
    default_pattern = str(
        PROJECT_ROOT
        / "module04"
        / "homework"
        / "data"
        / "yellow_tripdata_{year:04d}-{month:02d}.parquet"
    )
    return os.getenv("INPUT_FILE_PATTERN", default_pattern).format(
        year=year, month=month
    )


def get_output_path(year: int, month: int) -> str:
    default_pattern = str(
        HOMEWORK_DIR
        / "output"
        / "yellow_tripdata_{year:04d}-{month:02d}_predictions.parquet"
    )
    return os.getenv("OUTPUT_FILE_PATTERN", default_pattern).format(
        year=year, month=month
    )


def parse_s3_uri(uri: str) -> tuple[str, str]:
    parsed = urlparse(uri)
    if (
        parsed.scheme != "s3"
        or not parsed.netloc
        or not parsed.path.lstrip("/")
        or parsed.query
        or parsed.fragment
        or parsed.path.startswith("//")
    ):
        raise ValueError(f"Expected s3://bucket/key, got: {uri!r}")
    return parsed.netloc, parsed.path.lstrip("/")


def s3_client():
    """Use an explicit emulator endpoint when configured, else AWS SDK defaults."""
    import boto3
    from botocore.config import Config

    endpoint = os.getenv("S3_ENDPOINT_URL")
    return boto3.client(
        "s3",
        endpoint_url=endpoint or None,
        config=Config(s3={"addressing_style": "path"}) if endpoint else None,
    )


def read_bytes(location: str) -> bytes:
    if location.startswith("s3://"):
        bucket, key = parse_s3_uri(location)
        body = s3_client().get_object(Bucket=bucket, Key=key)["Body"]
        try:
            return body.read()
        finally:
            body.close()
    return Path(location).read_bytes()


def write_bytes(location: str, data: bytes) -> None:
    if location.startswith("s3://"):
        bucket, key = parse_s3_uri(location)
        s3_client().put_object(Bucket=bucket, Key=key, Body=data)
    else:
        write_local(location, data)


def main(year: int, month: int, *, verify: bool = False) -> None:
    if not 1 <= year <= 9999 or not 1 <= month <= 12:
        raise ValueError("Expected a year from 1 to 9999 and a month from 1 to 12")
    output = get_output_path(year, month)
    if verify:
        manifest = verify_output(output, read_bytes)
        if manifest["partition"] != f"{year:04d}-{month:02d}":
            raise ValueError("Manifest is for a different partition")
        print("Verified output:", output)
    else:
        source = get_input_path(year, month)
        if output.startswith("s3://"):
            parse_s3_uri(output)
        manifest = score_partition(
            year,
            month,
            source,
            output,
            Path(os.getenv("MODEL_PATH", str(DEFAULT_MODEL))),
            read=read_bytes,
            write=write_bytes,
        )
    print_summary(manifest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Yellow Taxi batch inference")
    parser.add_argument("year", type=int)
    parser.add_argument("month", type=int)
    parser.add_argument(
        "--verify",
        action="store_true",
        help="Validate the output and manifest without scoring",
    )
    args = parser.parse_args()
    main(args.year, args.month, verify=args.verify)
