"""Rehearse an isolated restore and a MinIO outage in the owned kind lab."""

import hashlib
import json
import math
import os
import re
import secrets
import signal
import subprocess
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from urllib.parse import urlencode

import yaml

BASE = Path(__file__).resolve().parent
ROOT = BASE.parents[1]
STATE = ROOT / "build/platform"
SOURCE = "taxi-platform"
PROBES = {"minio", "postgres", "mlflow", "grafana"}
TARGETS = {
    "restore_seconds": 240,
    "snapshot_age_seconds": 60,
    "lost_markers": 1,
    "dependency_seconds": 120,
}
FILES = ("mlflow.dump", "objects.json", "point.json")


def kube(ns, *args, data=None):
    return subprocess.run(
        [
            STATE / "bin/kubectl",
            "--kubeconfig",
            STATE / "kubeconfig",
            "--context",
            "kind-taxi-lab",
            *(["-n", ns] if ns else []),
            *args,
        ],
        input=data,
        stdout=subprocess.PIPE,
        check=True,
        timeout=150,
    ).stdout


def create(ns, obj):
    return json.loads(
        kube(ns, "create", "-f", "-", "-o", "json", data=json.dumps(obj).encode())
    )


def get(ns, resource):
    return json.loads(kube(ns, "get", resource, "-o", "json"))


def save(path, data):
    path.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n")


def checksums(folder):
    return {
        name: hashlib.sha256((folder / name).read_bytes()).hexdigest() for name in FILES
    }


def checked_snapshot(folder):
    if checksums(folder) != json.loads((folder / "checksums.json").read_text()):
        raise ValueError("Snapshot checksum mismatch")
    return json.loads((folder / "point.json").read_text())


def ready(ns, service):
    kube(ns, "rollout", "status", f"deploy/{service}", "--timeout=120s")
    if get(ns, f"deploy/{service}")["status"].get("readyReplicas") != 1:
        raise RuntimeError(f"Expected one ready {ns}/{service}")


@contextmanager
def stopped(service):
    if service not in ("mlflow", "minio"):
        raise ValueError("Unsupported fault")
    ready(SOURCE, service)
    try:
        kube(
            SOURCE, "scale", f"deploy/{service}", "--current-replicas=1", "--replicas=0"
        )
        kube(
            SOURCE,
            "wait",
            "--for=delete",
            "pod",
            "-l",
            f"app={service}",
            "--timeout=60s",
        )
        yield
    finally:
        kube(SOURCE, "scale", f"deploy/{service}", "--replicas=1")
        ready(SOURCE, service)


@contextmanager
def verifier(ns, name):
    pod = yaml.safe_load((BASE / "verify.yaml").read_text())["spec"]["template"]
    pod.update(apiVersion="v1", kind="Pod", metadata={"name": name})
    spec = pod["spec"]
    spec["terminationGracePeriodSeconds"] = 1
    spec["activeDeadlineSeconds"] = 780
    spec["volumes"][0]["configMap"]["name"] = name
    image = get(SOURCE, "deploy/mlflow")["spec"]["template"]["spec"]["containers"][0][
        "image"
    ]
    if not re.fullmatch(r"localhost:5001/taxi/mlflow@sha256:[0-9a-f]{64}", image):
        raise ValueError("Unexpected verifier image")
    spec["containers"][0].update(
        image=image, command=["sleep", "780"], workingDir="/check"
    )
    kube(
        ns,
        "create",
        "configmap",
        name,
        "--from-file=" + str(BASE / "markers.py"),
        "--from-file=" + str(BASE / "verify.py"),
    )
    try:
        create(ns, pod)
        try:
            kube(ns, "wait", "--for=condition=Ready", "pod/" + name, "--timeout=90s")
            yield
        finally:
            kube(ns, "delete", "pod", name, "--ignore-not-found", "--wait=false")
    finally:
        kube(ns, "delete", "configmap", name, "--ignore-not-found")


def helper(ns, name, *args, data=None):
    return kube(ns, "exec", "-i", name, "--", "python", *args, data=data or b"")


def write_run(ns, name, previous):
    raw = helper(
        ns,
        name,
        "-c",
        "import sys, verify; print(verify.check_tracking(sys.argv[1]))",
        previous,
    )
    print(raw.decode().strip(), flush=True)
    run = raw.decode().splitlines()[-1]
    if not re.fullmatch("[0-9a-f]{32}", run) or run == previous:
        raise ValueError("Expected a fresh verified run")
    return run


def backup(folder, name, marker):
    folder.mkdir(mode=0o700)
    with stopped("mlflow"):
        point = {"at": time.time(), "marker": marker}
        (folder / "mlflow.dump").write_bytes(
            kube(
                SOURCE,
                "exec",
                "deploy/postgres",
                "--",
                "pg_dump",
                "-U",
                "mlflow",
                "-d",
                "mlflow",
                "--no-owner",
                "--no-acl",
                "-Fc",
            )
        )
        objects = json.loads(helper(SOURCE, name, "markers.py", "export"))
        if f"taxi-lab/{marker}" not in objects.values():
            raise ValueError("Missing snapshot marker")
        save(folder / "objects.json", objects)
        save(folder / "point.json", point)
        save(folder / "checksums.json", checksums(folder))
    print("Writer resumed after snapshot", marker, flush=True)


def restore_resources(namespace):
    if not re.fullmatch("taxi-restore-[a-f0-9]{12}", namespace):
        raise ValueError("Only a disposable restore namespace is allowed")
    manifests = yaml.safe_load_all((STATE / "platform.yaml").read_text())
    for obj in manifests:
        if (
            obj["metadata"].get("namespace") == SOURCE
            and obj["kind"] in {"Service", "PersistentVolumeClaim", "Deployment"}
            and obj["metadata"]["name"] in {"postgres", "minio", "mlflow"}
        ):
            obj["metadata"]["namespace"] = namespace
            yield obj


@contextmanager
def fresh_store(ns):
    manifests = list(restore_resources(ns))
    created = create(
        None, {"apiVersion": "v1", "kind": "Namespace", "metadata": {"name": ns}}
    )
    try:
        for key in ("objects", "database"):
            kube(
                ns,
                "create",
                "secret",
                "generic",
                key,
                "--from-file=password=/dev/stdin",
                data=secrets.token_hex(24).encode(),
            )
        for obj in manifests:
            if obj["metadata"]["name"] != "mlflow":
                create(ns, obj)
        for service in ("postgres", "minio"):
            ready(ns, service)
            if (
                get(ns, "pvc/" + service)["spec"]["volumeName"]
                == get(SOURCE, "pvc/" + service)["spec"]["volumeName"]
            ):
                raise RuntimeError("Restore must use independent storage")
        yield [obj for obj in manifests if obj["metadata"]["name"] == "mlflow"]
    finally:
        if (
            get(None, "namespace/" + ns)["metadata"]["uid"]
            != created["metadata"]["uid"]
        ):
            raise RuntimeError("Restore namespace was replaced, refusing cleanup")
        kube(None, "delete", "namespace", ns, "--wait=false")


def loss(saved, current, restored, later):
    expected = f"taxi-lab/{later}"
    if (
        restored != saved
        or len(current) != len(saved) + 1
        or not saved.items() <= current.items()
        or set(current.values()) - set(saved.values()) != {expected}
    ):
        raise ValueError("Unexpected loss or an unaccounted write")
    return len(current) - len(restored)


def recover(report, name, later):
    ns = "taxi-restore-" + secrets.token_hex(6)
    folder = report / "snapshot"
    started = time.time()
    point = checked_snapshot(folder)
    saved = json.loads((folder / "objects.json").read_text())
    with fresh_store(ns) as tracker, verifier(ns, name):
        save(
            report / "volumes.json",
            {
                namespace: {
                    svc: get(namespace, f"pvc/{svc}")["spec"]["volumeName"]
                    for svc in ("postgres", "minio")
                }
                for namespace in (SOURCE, ns)
            },
        )
        kube(
            ns,
            "exec",
            "-i",
            "deploy/postgres",
            "--",
            "pg_restore",
            "--exit-on-error",
            "--single-transaction",
            "--no-owner",
            "--no-acl",
            "-U",
            "mlflow",
            "-d",
            "mlflow",
            data=(folder / "mlflow.dump").read_bytes(),
        )
        helper(
            ns,
            name,
            "markers.py",
            "restore",
            data=(folder / "objects.json").read_bytes(),
        )
        restored = json.loads(helper(ns, name, "markers.py", "export"))
        current = json.loads(helper(SOURCE, name, "markers.py", "export"))
        missing = loss(saved, current, restored, later)
        for obj in tracker:
            create(ns, obj)
        ready(ns, "mlflow")
        new = write_run(ns, name, point["marker"])
        elapsed = time.time() - started
        if json.loads(helper(SOURCE, name, "markers.py", "export")) != current:
            raise ValueError("Original store changed during restore")
        stats(report, "overlap")
        print(f"Verified isolated restore in {ns}", flush=True)
        return {
            "restore_started": started,
            "snapshot_age_seconds": started - point["at"],
            "restore_seconds": elapsed,
            "lost_markers": missing,
            "restored_markers": len(saved),
            "restore_namespace": ns,
            "restored_write": new,
            "later_marker": later,
        }


def stats(report, phase):
    data = subprocess.check_output(
        [
            "docker",
            "stats",
            "--no-stream",
            "--format",
            "{{json .}}",
            "taxi-lab-control-plane",
            "taxi-lab-registry",
        ],
        timeout=30,
    )
    save(report / f"{phase}-usage.json", [json.loads(row) for row in data.splitlines()])


def probes(seconds):
    query = urlencode({"query": 'probe_success{job="platform"}[' + str(seconds) + "s]"})
    data = json.loads(
        kube(
            "taxi-observability",
            "get",
            "--raw",
            "/api/v1/namespaces/taxi-observability/services/prometheus:9090/proxy/api/v1/query?"
            + query,
        )
    )
    rows = data["data"]["result"]
    result = {row["metric"]["service"]: row["values"] for row in rows}
    if len(rows) != len(PROBES) or set(result) != PROBES:
        raise ValueError("Missing or duplicate probe series")
    return result


def await_probe(value, since):
    for _ in range(20):
        stamp, sample = probes(30)["minio"][-1]
        if stamp >= since and sample == value:
            return
        time.sleep(2)
    raise RuntimeError("Expected a fresh MinIO probe transition")


def outage(report, name, previous):
    await_probe("1", time.time())
    started = time.time()
    with stopped("minio"):
        await_probe("0", started)
        print(helper(SOURCE, name, "markers.py", "outage").decode(), flush=True)
        raw = kube(
            "taxi-green",
            "exec",
            "-i",
            "green-check",
            "--",
            "python",
            "-",
            "green",
            "100",
            "0",
            data=(BASE.parent / "delivery/drill/traffic.py").read_bytes(),
        )
        result = json.loads(raw)
        save(report / "during-outage.json", result)
        if result != json.loads((report / "baseline.json").read_text()):
            raise RuntimeError("Green predictions changed during dependency outage")
        down = time.time()
    await_probe("1", down)
    new = write_run(SOURCE, name, previous)
    return {
        "dependency_started": started,
        "dependency_seconds": time.time() - started,
        "recovered_write": new,
    }


def summarize(samples, started, ended):
    if set(samples) != PROBES or not started < ended:
        raise ValueError("Incomplete probe series")
    summary = {}
    for service, rows in samples.items():
        stamps = [t for t, _ in rows]
        counts = [int(v) for _, v in rows]
        if (
            not rows
            or not all(started <= t <= ended for t in stamps)
            or not set(counts) <= {0, 1}
            or stamps != sorted(set(stamps))
            or max(b - a for a, b in zip([started, *stamps], [*stamps, ended])) > 8
        ):
            raise ValueError("Missing, invalid or stale probe samples")
        summary[service] = {"good": sum(counts), "total": len(counts)}
    return summary


def budget(result):
    return all(0 <= result[k] <= target for k, target in TARGETS.items())


def main(report):
    name = "recovery-" + secrets.token_hex(6)
    started = time.time()
    marker = (STATE / "last-run").read_text().strip()
    if not re.fullmatch("[a-f0-9]{32}", marker):
        raise ValueError("Run make platform-verify first")
    for svc in ("mlflow", "minio", "postgres"):
        ready(SOURCE, svc)
    with verifier(SOURCE, name):
        initial = json.loads(helper(SOURCE, name, "markers.py", "export"))
        if len(initial) > 126 or f"taxi-lab/{marker}" not in initial.values():
            raise RuntimeError(
                "Need the saved marker and room for two verification writes"
            )
        stats(report, "baseline")
        paused = time.time()
        backup(report / "snapshot", name, marker)
        pause_seconds = time.time() - paused
        later = write_run(SOURCE, name, marker)
        result = recover(report, name, later)
        result["writer_pause_seconds"] = pause_seconds
        result.update(outage(report, name, later))
        ended = time.time()
        final = json.loads(helper(SOURCE, name, "markers.py", "export"))
        if not initial.items() <= final.items() or set(final.values()) != {
            *initial.values(),
            f"taxi-lab/{later}",
            f"taxi-lab/{result['recovered_write']}",
        }:
            raise RuntimeError("Unexpected changes in source after recovery")
        samples = {
            svc: [row for row in rows if started <= row[0] <= ended]
            for svc, rows in probes(math.ceil(ended - started) + 10).items()
        }
        save(report / "probes.json", samples)
        result.update(
            start=started,
            end=ended,
            probes=summarize(samples, started, ended),
            targets=TARGETS,
            within_targets=budget(result),
        )
        save(report / "recovery.json", result)
        print(json.dumps(result, indent=2))
        if not result["within_targets"]:
            raise SystemExit("Recovery objective missed")


if __name__ == "__main__":
    os.umask(0o077)
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(1))
    main(Path(sys.argv[1]))
