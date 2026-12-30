# Run the local Kubernetes platform

[Documentation](../../README.md) / Operations · [Architecture](../../architecture/overview.md#local-kubernetes-platform) · [Manifests](../../../infrastructure/platform/manifests)

Use this disposable, single-node environment to test tracking, storage and monitoring together. The Green API and Yellow batch scorer still run through their module commands. No taxi files, model versions, cloud accounts or registry login are required.

## Start and verify

Use Linux amd64, a local Docker Engine with a Unix socket and permission to run kind, Bash, GNU Make, Python 3.12, curl, jq, sha256sum and flock. Leave host port 5001 free. Allow network access on the first run for the clients, images and locked Python packages. Run from the repository root.

```bash
make platform-up
make platform-verify
```

The [client installer](../../../infrastructure/platform/tools.sh) verifies kind 0.33.0 and kubectl 1.36.4 by SHA-256 under `build/platform/bin`. The [node image](../../../infrastructure/platform/kind.yaml) matches the [kind release](https://github.com/kubernetes-sigs/kind/releases/tag/v0.33.0). The lab uses a dedicated Docker network, a private kubeconfig and the context `kind-taxi-lab`. Your normal kubeconfig stays unchanged. Keep `build/platform/` intact while the lab exists. It contains the cluster credentials, ownership records, rendered manifests and last verified run ID. Leave these files out of Git.

The host builds [MLflow](../../../infrastructure/platform/Dockerfile) from the `platform` dependency group and mirrors [five pinned images](../../../infrastructure/platform/images.lock). Docker publishes to `localhost:5001/taxi/` on loopback. Inside the node, containerd resolves that address to the registry container. Kustomize pins the deployed images to the digests returned by this registry. Repeating startup reuses the cluster, credentials and volumes and reapplies the desired replica counts.

| Namespace | Expected resources |
| --- | --- |
| `taxi-platform` | PostgreSQL 16 for MLflow metadata, MinIO for S3 objects and MLflow 3.17.2 for tracking and artifact transfers |
| `taxi-observability` | Prometheus, Blackbox exporter and Grafana with the Taxi platform health dashboard |
| `taxi-green` | Read-only pod discovery for Prometheus and the optional [Green rollout](green-rollout.md) |
| `taxi-yellow` | Optional [Yellow replay](yellow-batch.md) with a suspended CronJob and 128 MiB local claim |

The [verification Job](../../../infrastructure/platform/verify.yaml) pulls the MLflow image through the registry. The [check](../../../infrastructure/platform/verify.py) loads the provisioned dashboard, executes its queries, checks four healthy probes and verifies the last saved marker if one exists. It creates a run in `taxi-platform-check`, writes `marker.txt` through MLflow, reads the PostgreSQL row and compares the bytes independently through MinIO and MLflow. Each successful invocation leaves one additional small run. The Job is removed after logging. Look for `Verified run` in `build/platform/verify.log`.

## Connect from the host

Start one forward per terminal. Stop each with Ctrl+C. Use the private kubeconfig on every invocation.

```bash
build/platform/bin/kubectl --kubeconfig build/platform/kubeconfig \
  -n taxi-platform port-forward --address 127.0.0.1 svc/mlflow 15000:5000
```

```bash
build/platform/bin/kubectl --kubeconfig build/platform/kubeconfig \
  -n taxi-observability port-forward --address 127.0.0.1 svc/grafana 13000:3000
```

Open [MLflow](http://127.0.0.1:15000) or [Taxi platform health](http://127.0.0.1:13000/d/taxi-platform). The dashboard shows HTTP readiness for MLflow, MinIO and Grafana and TCP connectivity for PostgreSQL. The verification Job separately exercises SQL and artifact storage. The existing [Compose dashboard](runtime.md) tracks requests and jobs in the module environment.

For a Green client, use a new terminal and set the following variables before starting Python. The pinned MLflow client can otherwise request presigned URLs pointing at the cluster-only MinIO address. Keep transfers on the forwarded MLflow connection. The client needs no S3 credentials.

```bash
make setup-green
export MLFLOW_TRACKING_URI=http://127.0.0.1:15000
export MLFLOW_ENABLE_PROXY_MULTIPART_DOWNLOAD=false
export MLFLOW_ENABLE_PROXY_MULTIPART_UPLOAD=false
.venvs/green/bin/python - <<'PY'
from pathlib import Path
from tempfile import TemporaryDirectory
from mlflow import MlflowClient

run = Path("build/platform/last-run").read_text().strip()
with TemporaryDirectory() as directory:
    path = MlflowClient().download_artifacts(run, "marker.txt", directory)
    assert Path(path).read_text() == f"taxi-lab/{run}"
    print("Verified", run)
PY
```

The generated service passwords are stored in namespace-local Secrets. The check and MLflow share the local database and object-store credentials. The registry uses plain HTTP and Grafana allows anonymous viewing. Workload namespaces have [restricted Pod admission, quotas, RBAC and network policies](../../governance/threat-model.md). Shared services and the host remain trusted. Use only disposable data. Run the [live security checks](workload-security.md) after deploying Green.

## Size and operating limits

Use the [capacity model](../../experiments/platform-recovery.md#capacity-model) to budget for Green, Yellow and a second set of tracking volumes during a restore. The [recovery exercise](tracker-recovery.md) adds an isolated restore and a measured dependency outage to the manual service checks below.

Allow **4 CPU cores, 6 GiB of available memory and 12 GiB of free disk** as a starting estimate. Leave additional room for your other workloads and data. The six service containers request a combined 675 millicores and 1,184 MiB of memory. The temporary verifier requests another 100 millicores and 256 MiB. These figures exclude the Kubernetes control plane and image builds.

| Local measurement | Result |
| --- | --- |
| Fresh node and registry with host images and build layers cached | 134 seconds to ready, then 12 seconds to verify |
| Reapply unchanged manifests and verify again | 4 seconds to reapply and 12 seconds to verify |
| Idle sample from `docker stats --no-stream` after verification | About 2 GiB for the node and 44–58 MiB for the registry |
| Disk used inside Docker | About 3.3 GiB in node containerd and 747 MiB in the registry, plus the host image cache |

These samples came from one Linux workstation. First downloads, uncached builds and slow disks can add substantial time. PostgreSQL and MinIO request 1 GiB and 2 GiB respectively on kind's local storage. This storage shares the host disk. Both claims survive pod replacement. Prometheus uses temporary storage with six-hour and 256 MB retention settings. MLflow uses one worker with background job execution disabled. The platform has no high availability or off-node backups.

## Exercise a storage failure

Only use an idle, disposable lab. The following interrupts artifact access. The first verification should fail even if Kubernetes considers the zero-replica rollout complete. The MinIO probe should fall to zero after the next scrape.

```bash
build/platform/bin/kubectl --kubeconfig build/platform/kubeconfig \
  -n taxi-platform scale deployment/minio --replicas=0
make platform-verify
```

Recover and confirm the previous marker is still readable. A second run ID should appear in the new verification log.

```bash
make platform-up
make platform-verify
```

| Symptom | Check |
| --- | --- |
| Client checksum mismatch or image build failed | Check download access and disk space. If Docker's build network lacks DNS on Linux, try `DOCKER_BUILD_NETWORK=host make platform-up` on a trusted host. |
| Cluster name, network or registry collision | Use the checkout that created the lab. Check Docker and the saved container IDs before making changes. The scripts refuse to adopt unfamiliar resources. The custom Docker network triggers an experimental kind warning. |
| Image pull or readiness timeout | Inspect the pods and recent events below. Check `curl -fsS http://127.0.0.1:5001/v2/`, the storage class and available memory. Retry startup after correcting the cause. |
| Missing credentials or previous marker | Preserve the volumes. Check the original Secrets, database, bucket and saved run ID. Replacing credentials while keeping an initialized database can lock out the tracker. |
| Verification failed | Check the service probes, Job output and the rollout statuses. If MLflow reports a download failure from the host, check both multipart settings and restart the forward after a pod replacement. |

```bash
build/platform/bin/kubectl --kubeconfig build/platform/kubeconfig get pods -A
build/platform/bin/kubectl --kubeconfig build/platform/kubeconfig -n taxi-platform get pvc
build/platform/bin/kubectl --kubeconfig build/platform/kubeconfig -n taxi-platform get events --sort-by=.lastTimestamp
build/platform/bin/kubectl --kubeconfig build/platform/kubeconfig -n taxi-platform logs deploy/mlflow -c mlflow --tail=30
```

## Tear down

**This deletes the lab's runs, artifacts, volumes, credentials and registry contents.** Export anything you need first. Stop port forwards, then run the following in the original checkout.

```bash
make platform-down
```

The command checks ownership, removes the dedicated node, registry container and lab network, and clears the generated kubeconfig, private image signing key and active run pointer. Repeating it after teardown is safe. Cached client binaries, the last verification log, public audit evidence, private recovery snapshots, Docker images and build layers remain.
