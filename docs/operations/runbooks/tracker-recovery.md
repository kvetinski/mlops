# Restore a tracker and test loss of artifact storage

[Documentation](../../README.md) · [Recovery proposal](../../rfcs/001-tracker-recovery.md) · [Measurements and sizing](../../experiments/platform-recovery.md) · [Drill implementation](../../../infrastructure/platform/recovery.py)

Run this on a **disposable, idle kind cluster**. The operator stops MLflow to take a consistent copy, then later interrupts MinIO to test the serving path. Stop port forwards, flows and other writers first. The platform lock serializes lab commands. It cannot stop an independent SQL or S3 client. Use only the synthetic verification experiment.

## Rehearse recovery

Meet the [Green prerequisites](green-rollout.md#start-the-lab). Run from the repository root. Skip the first command if this checkout already owns a healthy Green deployment. The optional Yellow drill can run before recovery with its schedule suspended.

```bash
make green-up
make platform-verify
make recovery-drill
make platform-verify
```

The first verification saves a finished run ID in `build/platform/last-run`. The drill accepts 1–126 finished marker runs, leaving space for two new ones. It checks the run IDs, artifact paths and marker contents in the `taxi-artifacts` bucket. It refuses registered models, other experiments, missing objects or additional keys. Never point it at a shared tracker.

| Step | What to verify |
| --- | --- |
| Before backup | Green serves 100 correct responses. PostgreSQL, MinIO and MLflow each have one ready replica. |
| Snapshot | MLflow scales to zero. Once its Pod exits, the operator records the recovery point, takes a PostgreSQL custom dump and copies the exact marker objects through the S3 API. A checksum file covers both and the recovery point. MLflow resumes. |
| Deliberate gap | The original tracker reads the saved marker and commits one new run and object. This later write must be absent from the restored copy. |
| Restore | A newly created `taxi-restore-*` namespace receives new credentials and independent claims. PostgreSQL restores in one transaction. The [copy check](../../../infrastructure/platform/markers.py) matches metadata to every object before starting MLflow. The restored API reads the old marker and writes a new one. The drill checks the original store again before removing the temporary namespace. |
| Dependency outage | MinIO scales to zero. A fresh Prometheus sample and a failed S3 connection confirm the outage. PostgreSQL stays readable. Green must return the same 100 predictions as before. After MinIO returns, an independent probe, a read of the later marker and a fresh verified write must succeed. |
| Final verification | The original verification marker remains readable. `make platform-verify` checks the dashboards and services and advances the source pointer. The restored copy never takes traffic from the source. |

## Inspect evidence

Use the directory printed as `Evidence in` by the drill. Each invocation creates a separate directory under ignored `build/delivery/`. Set `REPORT` to that path in the same shell.

```bash
jq '{targets,within_targets,restore_seconds,snapshot_age_seconds,lost_markers,dependency_seconds,probes}' "$REPORT/recovery.json"
jq . "$REPORT/volumes.json"
jq . "$REPORT/baseline.json" "$REPORT/during-outage.json"
jq '.[] | {Name,CPUPerc,MemUsage}' "$REPORT/baseline-usage.json" "$REPORT/overlap-usage.json"
```

`within_targets` must be true. [The targets](../../rfcs/001-tracker-recovery.md#acceptance-criteria) apply to a running, cached lab. The drill fails on missing series, invalid samples or a gap over eight seconds in a five-second probe stream. Inspect `probes.json` for the timestamps. MLflow's health endpoint can return success while the artifact backend is unavailable. Use the recorded marker checks to judge end-to-end recovery.

The host retains `snapshot/mlflow.dump`, `objects.json`, `point.json` and `checksums.json`. They contain synthetic data and tracking metadata. Keep this private directory off Git. Checksums detect accidental changes. Someone with host write access can also replace the checksum file. The exercise consumes only the copy it just created. It does not accept arbitrary backup paths or restore over the original store.

## If a check fails

1. Stop writers and keep the evidence. An interrupted run can leave a replica count at zero. On ordinary exceptions the drill scales the service back up. Inspect the source before retrying.
2. If either source claim or Secret is missing, stop. Preserve remaining volumes and credentials. The exercise has no automated failover for a lost source. If both pairs are intact, use `make platform-up` to restore desired replicas, then `make platform-verify`.
3. For checksum or object mismatches, quarantine the copy. Compare the run ID, path and marker body. Investigate competing writers and never edit the checksum or drop a source row to make the drill pass.
4. For failed predictions, inspect [Green recovery](green-rollout.md#inspect-and-recover). For missing probes, check Prometheus and Blackbox. An incomplete window is insufficient evidence.
5. Check for remaining helpers and temporary namespaces. The drill checks the namespace UID before requesting deletion. Following a hard interruption, preserve the output and rebuild the disposable lab after exporting any needed data. Avoid deleting by prefix.

```bash
taxi_kubectl() {
  build/platform/bin/kubectl --kubeconfig build/platform/kubeconfig --context kind-taxi-lab "$@"
}
taxi_kubectl -n taxi-platform get deployment,pod,pvc
taxi_kubectl -n taxi-platform get secret database objects
taxi_kubectl get namespaces
taxi_kubectl -n taxi-green get rollout,pod
```

[Teardown](local-platform.md#tear-down) with `make platform-down` destroys all namespaces, volumes and registry contents in the lab. Host snapshots survive teardown. Remove them after review according to the [retention proposal](../../rfcs/001-tracker-recovery.md#migration-and-deprecation).
