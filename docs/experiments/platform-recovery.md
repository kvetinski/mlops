# Platform recovery, release timing and capacity

[Documentation](../README.md) · [Recovery runbook](../operations/runbooks/tracker-recovery.md) · [RFC 001](../rfcs/001-tracker-recovery.md) · [Green rollout](../operations/runbooks/green-rollout.md)

**Finding.** The warm lab restored a tracker in about 45 seconds twice. Taking a consistent copy interrupted tracking for about 21 seconds in the second exercise. Green served all 100 checked predictions during each MinIO outage. For an idle learning environment the pause is workable. Before sharing the tracker with concurrent writers, establish an agreed maintenance window or test a different backup method.

## Recovery results

Measured on 2026-12-30 using one Linux amd64 Docker host, one kind node, a loopback registry, cached images, two ready Green replicas and a suspended Yellow CronJob. The source tracker held only synthetic marker runs. Each exercise used fresh PostgreSQL and MinIO claims and fresh credentials. The source remained intact.

| Measure | Proposed lab target | First exercise | Repeat |
| --- | ---: | ---: | ---: |
| Restore through verified read and write | ≤240 s | 44.54 s | 44.53 s |
| Checkpoint age when restore started | ≤60 s | 27.80 s | 27.38 s |
| Markers restored from the checkpoint | All | 1/1 | 3/3 |
| Later writes missing from the restored copy | ≤1 | 1 | 1 |
| MinIO failure through verified recovery | ≤120 s | 22.04 s | 22.28 s |
| Correct Green responses during failure | 100/100 | 100/100 | 100/100 |
| Host snapshot including manifest files | Recorded | 141,667 bytes | 142,065 bytes |

The recovery time objective (RTO) covers provisioning in an existing cluster, checksum validation, database and artifact import, tracker startup and client verification. The recovery point objective (RPO) uses the time between the quiesced checkpoint and simulated loss. The deliberate later write tests the boundary. There was **zero loss from the checkpoint**. Replacing the source with that copy would have lost the single subsequent write. No client traffic was redirected.

The repeat measured 21.48 seconds around the writer pause, including the readiness checks and restart. This time is separate from restore. The operator verified the original marker after both exercises. Six distinct finished runs remained in the source. Neither independent restore write appeared there.

## Platform reliability during faults

The [five-second probes](../../infrastructure/platform/manifests/prometheus.yml) cover the original services. These fractions include planned downtime. They describe two short windows of 105.9 and 109.5 seconds and cannot establish monthly uptime.

| Probe | First exercise | Repeat | Interpretation |
| --- | ---: | ---: | --- |
| MLflow HTTP health | 16/21 (76.2%) | 18/22 (81.8%) | Failed during the backup pause. Health alone missed the loss of artifact access. |
| MinIO readiness | 19/21 (90.5%) | 20/22 (90.9%) | Two failed samples in each deliberate outage. S3 access also failed. |
| PostgreSQL TCP | 21/21 | 22/22 | The verifier also read the run inventory during each outage. |
| Grafana HTTP health | 21/21 | 22/22 | Dashboard reachability remained intact. |

The [drill](../../infrastructure/platform/recovery.py) verifies each restored marker body against the corresponding database run, then downloads the saved marker and writes a new one through MLflow. A gap above eight seconds or a missing series invalidates the measurement. The Green checks compare the model fingerprint, training run and predicted minutes. They sample the service and leave gaps between requests.

## Release timing

In a separate `make green-drill` on the same cluster, the healthy canary returned 280 HTTP 200 responses. The injected fault returned 280 HTTP 503 responses. Argo Rollouts rejected that revision. Of two candidate changes, **one failed (50%)** by construction. The repair commit is recorded separately. This sample cannot estimate the failure rate of normal releases.

| Interval | Observed | Start and end |
| --- | ---: | --- |
| Deployment lead time | 68 s | Healthy candidate commit in the lab release repository to validated routing and 100 correct predictions |
| Rejection | 45 s | Fault candidate commit to failed analysis |
| Automatic rollback verification | 12 s | Failed analysis to removal of the failed replicas, stable endpoints and 100 correct predictions |
| Reconciliation | 17 s | Same failed analysis to healthy Git state and another 100 correct predictions |

The [calculator](../../infrastructure/delivery/measure.py) uses Git commit times, AnalysisRun completion times and host verification timestamps at one-second resolution. The lead time excludes source review, training and the image build. The two recovery durations share a starting point. Adding them would double-count the rollback.

## Capacity model

Calculate the requested resources locally after `make setup-green`.

```bash
.venvs/green/bin/python infrastructure/platform/capacity.py
```

The [calculator](../../infrastructure/platform/capacity.py) reads the shared manifests, workload specifications and client and verifier Pod templates. Each row is a separate operating scenario. It accounts for regular containers and the larger of application or sequential init requests. The service totals exclude Argo, Git, Metrics Server, system Pods, the registry, the host, Docker builds and ephemeral storage.

| Scenario | Requested CPU (cores) | Requested memory (MiB) | Claims (MiB) |
| --- | ---: | ---: | ---: |
| Six shared services | 0.675 | 1,184 | 3,072 |
| Steady state with two Green replicas and Yellow claim | 1.175 | 1,952 | 3,200 |
| Yellow scorer and transfer Pod alongside steady state | 1.675 | 2,464 | 3,200 |
| Four Green replicas, one surge replica and test client | 1.950 | 3,136 | 3,200 |
| Restore alongside steady state, two verifier Pods and test client | 1.850 | 3,392 | 6,272 |

For additional Green replicas add 250 millicores and 384 MiB each. A second tracking stack adds 450 millicores, 896 MiB and 3 GiB of claims before verifier Pods. During the repeat, the two stacks had four distinct volume IDs. Size for the largest simultaneous scenario, then include controller and host overhead. The lab lock serializes these drills.

### Observed local cost

| Docker sample | Before snapshot | While both trackers were live |
| --- | ---: | ---: |
| First node memory | 3.037 GiB | 3.587 GiB |
| Repeat node memory | 3.075 GiB | 3.674 GiB |
| Repeat node CPU as reported by Docker | 11.78% | 16.86% |
| Repeat registry memory | 22.73 MiB | 22.85 MiB |

These are point samples from `docker stats --no-stream`. They include the control plane in the node container. They cannot establish a peak or sustained throughput. After recovery, `du -sk` reported 5,728,796 KiB for node containerd and 1,509,876 KiB for registry storage. The host image cache, worktree, claims and logs need separate room.

For a first full exercise, reserve **4 cores, 8 GiB of available RAM and 24 GiB of free disk** as a planning estimate. The disk estimate allows about 6.9 GiB for the observed node and registry paths, up to 6.125 GiB of requested claims, and roughly 11 GiB for layers, logs and working space. Inspect host space before builds. The measurements used a 15 GiB Docker memory budget. Smaller hosts, cold downloads, host loss, large artifacts, concurrent clients and external backup storage remain untested.

## Reproduce

Follow the [Green prerequisites](../operations/runbooks/green-rollout.md#start-the-lab) and use only a fresh disposable lab. Hold all other writers. Keep the printed evidence directories before teardown.

```bash
make green-up
make platform-verify
make green-drill
make yellow-check
make recovery-drill
make recovery-drill
make platform-verify
make platform-down
```

The release drill produces `metrics.json`. Each recovery directory contains `recovery.json`, raw probes, Docker samples, prediction checks and a private snapshot. The current drill also records the source and restore volume names and writer pause. Review the [retention and migration plan](../rfcs/001-tracker-recovery.md#migration-and-deprecation) before retaining copies.
