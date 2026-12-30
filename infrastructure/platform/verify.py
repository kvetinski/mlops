"""Check the lab from a disposable pod without exporting credentials to the host."""

import json
import os
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.parse import urlencode
from urllib.request import urlopen

import boto3
import psycopg
from mlflow import MlflowClient

# Resolve all three services inside the caller's namespace, including a restore.
TRACKING = "http://mlflow:5000"
GRAFANA = "http://grafana.taxi-observability.svc:3000"
PROMETHEUS = "http://prometheus.taxi-observability.svc:9090"
SERVICES = {"grafana", "minio", "mlflow", "postgres"}


def require(ok, message):
    if not ok:
        raise RuntimeError(message)


def get_json(url):
    with urlopen(url, timeout=5) as response:
        return json.load(response)


def verify_monitoring():
    dashboard = get_json(GRAFANA + "/api/dashboards/uid/taxi-platform")["dashboard"]
    require(len(dashboard["panels"]) == 2, "Platform dashboard missing panels")
    for panel in dashboard["panels"]:
        uid = panel["datasource"]["uid"]
        source = get_json(GRAFANA + "/api/datasources/uid/" + uid)
        require(source["url"] == "http://prometheus:9090", "Wrong dashboard source")
        for target in panel["targets"]:
            query = urlencode({"query": target["expr"]})
            for attempt in range(18):
                result = get_json(PROMETHEUS + "/api/v1/query?" + query)["data"][
                    "result"
                ]
                values = {
                    row["metric"]["service"]: float(row["value"][1]) for row in result
                }
                if set(values) == SERVICES and (
                    not target["expr"].startswith("probe_success")
                    or all(v == 1 for v in values.values())
                ):
                    break
                if attempt == 17:
                    raise RuntimeError(
                        f"Unhealthy or missing platform probes: {values}"
                    )
                time.sleep(3)
            print(panel["title"], values)


def verify_artifact(client, run):
    run_id = run.info.run_id
    expected = f"taxi-lab/{run_id}".encode()
    require(run.info.status == "FINISHED", f"Unfinished verification run {run_id}")
    require(
        run.info.artifact_uri.startswith("mlflow-artifacts:/"), "Expected proxy URI"
    )
    with psycopg.connect(
        host="postgres",
        dbname="mlflow",
        user="mlflow",
        password=os.environ["DATABASE_PASSWORD"],
        connect_timeout=5,
    ) as conn:
        result = conn.execute(
            "SELECT status FROM runs WHERE run_uuid = %s", (run_id,)
        ).fetchone()
        require(result == ("FINISHED",), "Run missing from PostgreSQL")
    s3 = boto3.client("s3", endpoint_url=os.environ["MLFLOW_S3_ENDPOINT_URL"])
    path = run.info.artifact_uri.removeprefix("mlflow-artifacts:/")
    obj = s3.get_object(Bucket="taxi-artifacts", Key=f"tracking/{path}/marker.txt")
    require(obj["Body"].read() == expected, "MinIO artifact mismatch")
    with TemporaryDirectory() as dest:
        local = client.download_artifacts(run_id, "marker.txt", dest)
        require(Path(local).read_bytes() == expected, "MLflow artifact mismatch")
    print(f"Verified run {run_id} in PostgreSQL, MinIO and MLflow")


def check_tracking(previous):
    client = MlflowClient(tracking_uri=TRACKING)
    if previous:
        verify_artifact(client, client.get_run(previous))
    name = "taxi-platform-check"
    experiment = client.get_experiment_by_name(name)
    exp_id = experiment.experiment_id if experiment else client.create_experiment(name)
    run_id = client.create_run(exp_id).info.run_id
    try:
        client.log_text(run_id, f"taxi-lab/{run_id}", "marker.txt")
    except Exception:
        client.set_terminated(run_id, status="FAILED")
        raise
    client.set_terminated(run_id)
    verify_artifact(client, client.get_run(run_id))
    return run_id


if __name__ == "__main__":
    verify_monitoring()
    Path("/dev/termination-log").write_text(check_tracking(os.getenv("PREVIOUS_RUN")))
