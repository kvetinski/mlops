"""Run inside a short-lived verifier Pod. Restrict the drill to synthetic markers."""

import json
import os
import re
import sys

BUCKET = "taxi-artifacts"


def marker_keys(rows):
    keys = {}
    for run, status, uri in rows:
        if not (
            status == "FINISHED"
            and re.fullmatch("[a-f0-9]{32}", run)
            and re.fullmatch(rf"mlflow-artifacts:/[0-9]+/{run}/artifacts", uri)
        ):
            raise ValueError("Expected only finished platform verification runs")
        keys["tracking/" + uri.removeprefix("mlflow-artifacts:/") + "/marker.txt"] = run
    if not keys or len(keys) > 128:
        raise ValueError("Use a fresh lab with 1 to 128 markers")
    return keys


def export(s3, keys):
    listed = s3.list_objects_v2(Bucket=BUCKET)
    if (
        listed["IsTruncated"]
        or {v["Key"] for v in listed.get("Contents", [])} != keys.keys()
    ):
        raise ValueError("Unexpected, missing or extra artifact")
    objects = {}
    for key, run in keys.items():
        body = s3.get_object(Bucket=BUCKET, Key=key)["Body"].read(128)
        if body != f"taxi-lab/{run}".encode():
            raise ValueError("Unexpected marker content")
        objects[key] = body.decode()
    return objects


def restore(s3, keys, objects):
    if objects != {k: f"taxi-lab/{run}" for k, run in keys.items()}:
        raise ValueError("Database and artifact backup differ")
    if s3.list_buckets()["Buckets"]:
        raise ValueError("Expected a new empty object store")
    s3.create_bucket(Bucket=BUCKET)
    for key, body in objects.items():
        s3.put_object(Bucket=BUCKET, Key=key, Body=body.encode())
    if export(s3, keys) != objects:
        raise ValueError("Restored objects differ")


def main(action):
    import boto3
    import psycopg
    from botocore.config import Config

    s3 = boto3.client(
        "s3",
        endpoint_url="http://minio:9000",
        config=Config(connect_timeout=2, read_timeout=3, retries={"max_attempts": 0}),
    )
    with psycopg.connect(
        host="postgres",
        dbname="mlflow",
        user="mlflow",
        password=os.environ["DATABASE_PASSWORD"],
        connect_timeout=5,
    ) as conn:
        other = conn.execute(
            "SELECT EXISTS (SELECT FROM experiments WHERE name NOT IN "
            "('Default', 'taxi-platform-check')) OR EXISTS (SELECT FROM registered_models)"
        ).fetchone()
        if other != (False,):
            raise ValueError(
                "Expected a disposable tracker without other experiments or models"
            )
        rows = conn.execute(
            "SELECT run_uuid, status, artifact_uri FROM runs JOIN experiments USING (experiment_id) "
            "WHERE experiments.name = 'taxi-platform-check' ORDER BY run_uuid LIMIT 129"
        ).fetchall()
        if conn.execute("SELECT count(*) FROM runs").fetchone() != (len(rows),):
            raise ValueError(
                "Unexpected runs outside the marker fixture or too many runs"
            )
    keys = marker_keys(rows)
    if action == "restore":
        restore(s3, keys, json.load(sys.stdin))
    elif action == "export":
        print(json.dumps(export(s3, keys), sort_keys=True))
    elif action == "outage":
        from botocore.exceptions import EndpointConnectionError

        try:
            s3.head_bucket(Bucket=BUCKET)
        except EndpointConnectionError:
            print("MinIO connection failed while PostgreSQL remained readable")
            return
        raise RuntimeError("Expected an unavailable MinIO endpoint")
    else:
        raise ValueError("Unknown marker operation")


if __name__ == "__main__":
    main(sys.argv[1])
