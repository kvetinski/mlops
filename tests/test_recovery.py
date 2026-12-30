"""Exercise recovery failure paths without Docker or cluster credentials."""

import io
import json

import pytest
import yaml

from infrastructure.delivery.measure import measure
from infrastructure.platform import capacity, markers, recovery

RUN = "a" * 32
URI = f"mlflow-artifacts:/1/{RUN}/artifacts"
KEY = f"tracking/1/{RUN}/artifacts/marker.txt"
OBJECTS = {KEY: "taxi-lab/" + RUN}


def test_capacity_accounts_for_overlapping_restore_and_surge():
    assert capacity.scenarios() == {
        "shared": {"cpuMillis": 675, "memoryMiB": 1184, "storageMiB": 3072},
        "steady": {"cpuMillis": 1175, "memoryMiB": 1952, "storageMiB": 3200},
        "yellow_replay": {"cpuMillis": 1675, "memoryMiB": 2464, "storageMiB": 3200},
        "green_surge": {"cpuMillis": 1950, "memoryMiB": 3136, "storageMiB": 3200},
        "restore": {"cpuMillis": 1850, "memoryMiB": 3392, "storageMiB": 6272},
    }
    assert (
        "maxSurge: 1"
        in (capacity.DELIVERY / "chart/templates/rollout.yaml").read_text()
    )
    assert (
        "storage: 128Mi"
        in (recovery.ROOT / "module06/scripts/check_cluster.sh").read_text()
    )


def test_duplicate_or_replaced_namespace_is_never_removed(monkeypatch):
    calls = []
    monkeypatch.setattr(recovery, "kube", lambda *args, **kwargs: calls.append(args))
    monkeypatch.setattr(recovery, "restore_resources", lambda _: [])
    monkeypatch.setattr(recovery, "ready", lambda *_: None)
    monkeypatch.setattr(
        recovery,
        "get",
        lambda ns, obj: {"metadata": {"uid": "foreign"}, "spec": {"volumeName": ns}},
    )

    def collision(*_):
        raise RuntimeError("already exists")

    ns = "taxi-restore-123456abcdef"
    monkeypatch.setattr(recovery, "create", collision)
    with pytest.raises(RuntimeError, match="already exists"), recovery.fresh_store(ns):
        pytest.fail("adopted existing namespace")
    assert not calls
    monkeypatch.setattr(recovery, "create", lambda *_: {"metadata": {"uid": "created"}})
    with pytest.raises(RuntimeError, match="replaced"), recovery.fresh_store(ns):
        pass
    assert all("delete" not in args for args in calls)


class Bucket:
    def __init__(self):
        self.objects = {}
        self.buckets = []

    def list_buckets(self):
        return {"Buckets": self.buckets}

    def create_bucket(self, Bucket):
        self.buckets.append(Bucket)

    def put_object(self, Bucket, Key, Body):
        assert Bucket == markers.BUCKET
        self.objects[Key] = Body

    def list_objects_v2(self, Bucket):
        return {"Contents": [{"Key": k} for k in self.objects], "IsTruncated": False}

    def get_object(self, Bucket, Key):
        return {"Body": io.BytesIO(self.objects[Key])}


def test_copy_checks_database_and_reads_back_all_object_bytes():
    keys = markers.marker_keys([(RUN, "FINISHED", URI)])
    store = Bucket()
    with pytest.raises(ValueError, match="differ"):
        markers.restore(store, keys, {})
    assert not store.buckets
    markers.restore(store, keys, OBJECTS)
    assert markers.export(store, keys) == OBJECTS
    with pytest.raises(ValueError, match="empty"):
        markers.restore(store, keys, OBJECTS)
    store.objects[KEY] += b"changed"
    with pytest.raises(ValueError, match="content"):
        markers.export(store, keys)
    store.objects["another/project"] = b"unrelated"
    with pytest.raises(ValueError, match="extra"):
        markers.export(store, keys)


@pytest.mark.parametrize(
    "rows",
    [
        [],
        [(RUN, "RUNNING", URI)],
        [(RUN, "FINISHED", "s3://outside/")],
        [(RUN, "FINISHED", URI.replace(RUN, "b" * 32))],
    ],
)
def test_reject_non_fixture_runs(rows):
    with pytest.raises(ValueError):
        markers.marker_keys(rows)


@pytest.mark.parametrize("name", recovery.FILES)
def test_modified_snapshot_stops_before_creating_namespace(tmp_path, name, monkeypatch):
    folder = tmp_path / "snapshot"
    folder.mkdir()
    for file in recovery.FILES:
        recovery.save(folder / file, {})
    recovery.save(folder / "checksums.json", recovery.checksums(folder))
    (folder / name).write_bytes(b"tampered")
    monkeypatch.setattr(
        recovery, "fresh_store", lambda _: pytest.fail("touched cluster")
    )
    with pytest.raises(ValueError, match="checksum"):
        recovery.recover(tmp_path, "helper", RUN)


def test_deploy_only_tracker_components_in_fresh_namespace(tmp_path, monkeypatch):
    objects = []
    for name in ("postgres", "minio", "mlflow", "prometheus"):
        objects.extend(
            yaml.safe_load_all(
                (recovery.BASE / "manifests" / f"{name}.yaml").read_text()
            )
        )
    objects.append(
        {
            "kind": "Secret",
            "metadata": {"namespace": "taxi-platform", "name": "database"},
        }
    )
    (tmp_path / "platform.yaml").write_text(yaml.safe_dump_all(objects))
    monkeypatch.setattr(recovery, "STATE", tmp_path)
    ns = "taxi-restore-abcdef012345"
    result = list(recovery.restore_resources(ns))
    assert len(result) == 8
    assert {obj["metadata"]["namespace"] for obj in result} == {ns}
    assert {obj["metadata"]["name"] for obj in result} == {
        "postgres",
        "minio",
        "mlflow",
    }
    with pytest.raises(ValueError, match="disposable"):
        list(recovery.restore_resources("taxi-platform"))


@pytest.mark.parametrize("service", ["mlflow", "minio"])
def test_exception_restores_replica(monkeypatch, service):
    calls = []
    monkeypatch.setattr(recovery, "kube", lambda *args: calls.append(args))
    monkeypatch.setattr(recovery, "ready", lambda *args: calls.append(args))
    with pytest.raises(RuntimeError, match="simulated"):
        with recovery.stopped(service):
            raise RuntimeError("simulated error during fault")
    assert calls[1][-1] == "--replicas=0"
    assert calls[-2] == ("taxi-platform", "scale", f"deploy/{service}", "--replicas=1")
    assert calls[-1] == ("taxi-platform", service)


def test_only_confirmed_later_write_can_be_missing():
    current = {**OBJECTS, "new": "taxi-lab/new"}
    assert recovery.loss(OBJECTS, current, OBJECTS, "new") == 1
    for actual, restored in [
        (current, {}),
        (current, current),
        (OBJECTS, OBJECTS),
        ({**current, "other": "extra"}, OBJECTS),
    ]:
        with pytest.raises(ValueError, match="loss"):
            recovery.loss(OBJECTS, actual, restored, "new")


def test_sample_gaps_missing_services_and_outages():
    samples = {service: [[2, "1"], [7, "0"], [12, "1"]] for service in recovery.PROBES}
    assert recovery.summarize(samples, 0, 14)["minio"] == {"good": 2, "total": 3}
    for invalid in (
        [],
        [[2, "1"], [12, "1"]],
        [[2, "1"], [7, "2"]],
        [[7, "1"], [7, "0"]],
    ):
        with pytest.raises(ValueError):
            recovery.summarize({**samples, "minio": invalid}, 0, 14)
    samples.pop("minio")
    with pytest.raises(ValueError):
        recovery.summarize(samples, 0, 14)


@pytest.mark.parametrize("metric", recovery.TARGETS)
def test_recovery_budget_requires_every_target(metric):
    assert recovery.budget(recovery.TARGETS)
    for invalid in (-1, recovery.TARGETS[metric] + 1):
        assert not recovery.budget({**recovery.TARGETS, metric: invalid})


def test_measure_delivery_separates_candidates_and_remediation(tmp_path):
    records = [
        {"commit": str(at), "committedAt": at, "release": name, "digest": name}
        for at, name in [(1, "good"), (11, "bad"), (25, "good")]
    ]
    (tmp_path / "releases.jsonl").write_text(
        "".join(json.dumps(r) + "\n" for r in records)
    )
    for name, phase, second in [("good", "Successful", 8), ("bad", "Failed", 20)]:
        recovery.save(
            tmp_path / f"{name}-analysis.json",
            {
                "status": {
                    "phase": phase,
                    "completedAt": f"1970-01-01T00:00:{second:02d}Z",
                }
            },
        )
    for stage, second in [("promoted", 10), ("restored", 23), ("reconciled", 29)]:
        (tmp_path / f"{stage}.verified").write_text(str(second))
    result = measure(tmp_path)
    assert result["promotion_lead_seconds"] == 9
    assert result["rollback_seconds"] == 3
    assert result["reconciliation_from_failure_seconds"] == 9
    assert result["failed_changes"] == 1 and result["attempted_changes"] == 2
    (tmp_path / "restored.verified").write_text("15")
    with pytest.raises(ValueError, match="timeline"):
        measure(tmp_path)
