# Release and recover the Green API

[Documentation](../../README.md) / Operations · [Architecture](../../architecture/overview.md#green-release-control) · [Helm chart](../../../infrastructure/delivery/chart) · [Drill](../../../infrastructure/delivery/rollout.sh)

Use this lab to answer two questions. Does the new revision serve valid requests within budget? If it fails, which image and model answer requests after recovery?

**Use a disposable cluster with no real clients.** During the drill, a candidate passes its probes but returns HTTP 503 on `POST /v1/predict`. Requests to the main Service can encounter that candidate. Run one operation at a time.

## Start the lab

Meet the [platform prerequisites](local-platform.md#start-and-verify) and install Git, Helm (tested with 3.20.0), tar and OpenSSL. Allow extra disk and memory for the controllers, Green images and surge replicas. Use a trusted Linux Docker host. The first run needs access to GitHub, the upstream image registries and package indexes.

```bash
make test-canary
make green-up
make platform-verify
make security-check
```

The first command tests the rendered Prometheus query without a cluster. `green-up` includes `platform-up`. It verifies the [controller manifests](../../../infrastructure/delivery/controllers.lock), mirrors [pinned images](../../../infrastructure/delivery/images.lock), and installs [Argo CD Core](https://argo-cd.readthedocs.io/en/stable/operator-manual/core/), Argo Rollouts and Metrics Server. Use kubectl to inspect the controllers. There is no public Git endpoint or dashboard for Argo CD.

The [shared API build](../../../ci/build_api.sh) trains on synthetic trips in a temporary SQLite MLflow registry. The API image contains a validated bundle. This process leaves your module artifacts, shared registry and model aliases alone. `build/delivery/fixture.json` records the expected prediction, training run, source revision and local image digest. Startup reuses that fixture while its digest exists in the lab registry. Recreate the disposable lab to rebuild it after API or training changes.

The [Green specification](../../../workloads/green.json) sets the reviewed deployment policy. For each release the publisher binds the local image digest, release label and packaged model fingerprint, then checks the [workload contract](../workload-onboarding.md), image signature and Pod admission. Green verifies the expected model name, version, contract and fingerprint before becoming ready. A mismatch stops startup. Recreate labs that predate signing after preserving needed data. See the [security runbook](workload-security.md) for access checks and the local release audit.

Only the chart and release values enter the in-cluster [Git repository](../../../infrastructure/delivery/git.yaml). Argo CD fetches its main branch over read-only, unauthenticated Git. The publisher uses pod exec to write a commit. This design keeps the drill independent of external accounts. Git history disappears when the releases pod is replaced. It cannot serve as a durable audit log.

## Rehearse promotion and recovery

```bash
make green-drill
```

After both paths pass, inspect `metrics.json` in the printed evidence directory. The [calculator](../../../infrastructure/delivery/measure.py) compares the release repository commit time with verified prediction timestamps and the controller's analysis completion time. The [experiment](../../experiments/platform-recovery.md#release-timing) defines the two candidate attempts and the separate repair commit. It assumes the lab clocks agree to one second.

Expect the initial deployment to establish two ready pods. The drill exercises both branches of the [inline analysis](https://argo-rollouts.readthedocs.io/en/stable/features/analysis/).

| Phase | Required evidence |
| --- | --- |
| Baseline | At least two ready endpoints on the stable image. All 100 predictions match the fixture and the model fingerprint reported by `/v1/model`. |
| Promotion | A fresh release label on the same image creates a new revision. The client sends 280 requests to `green-canary`. Two passing measurements are required. The main Service must move to the promoted revision. |
| Failure | A [separate test image](../../../infrastructure/delivery/drill/broken.py) serves 503s on validated prediction requests. The drill verifies HTTP responses, Prometheus error counters and a failed AnalysisRun. |
| Automatic recovery | The Rollout aborts. The failed ReplicaSet reaches zero and its pods drain. Every ready `green` endpoint must use the promoted revision and image. All 100 predictions must match the original model fingerprint, training run and duration while Git still requests the bad revision. |
| Reconciliation | The drill commits the promoted values again. Argo CD must report the expected commit as synced and the app as healthy. Another 100 predictions verify the restored state. |
| Revocation | The operator script removes the faulty image from the namespace approval list and verifies a new Pod using that digest would be denied. |

The drill prints a directory under `build/delivery/run.*/`. Match Git commits to image digests in `releases.jsonl`. Compare `*-analysis.json` with `*-counters.json`, inspect `aborted.json`, `rejected.json` and `restored-routes.json`, then compare `restored.json` and `reconciled.json`. Keep the evidence with the matching fixture. HTTP checks sample distinct phases and do not establish uninterrupted availability.

### How the decision works

The [Rollout](../../../infrastructure/delivery/chart/templates/rollout.yaml) allows one surge pod and zero unavailable replicas. Startup and readiness check `/readyz`. Liveness checks `/livez`. The main Service selects all ready Green pods. A 50% canary weight targets a replica ratio, so the exact fraction of requests varies. The drill uses revision-specific Services for deterministic test traffic.

[Prometheus](../../../infrastructure/platform/manifests/prometheus.yml) scrapes ready API pods every five seconds. It copies the Rollouts pod template hash into the revision label. The [query](../../../infrastructure/delivery/chart/templates/analysis.yaml) restricts both sides of the ratio to the candidate. A good request returns 200 within 100 ms. Slow responses and server errors consume budget. The API excludes 4xx responses.

The first measurement runs after 35 seconds and the second ten seconds later. Each requires an estimated increase of at least 100 eligible requests over 45 seconds and a good fraction of at least 99%. A missing series or insufficient volume produces zero and fails the check. One failed measurement aborts the release. These short windows exercise release behavior with synthetic traffic. Review [longer-term service objectives](reliability.md) and [model quality](replay-quality.md) separately.

## Verify scaling

```bash
make green-scale
```

The [autoscaler](../../../infrastructure/delivery/chart/templates/autoscaling.yaml) targets 65% of requested CPU on the Rollout, with two to four replicas and a 60-second scale-down stabilization window. Each pod requests 250 millicores and 384 MiB and has limits of one CPU and 768 MiB. Two replicas request 500 millicores and 768 MiB. Four plus one surge pod request 1.25 CPUs and 1,920 MiB. One local sample during analysis used about 3.34 GiB for the entire kind node and 170–175 MiB per API pod.

The client sends batches of valid predictions until the autoscaler requests more replicas or the load deadline expires. Inspect `hpa.json`, `scaled.json` and `idle-hpa.json` in the printed run directory. Results depend on the host and the available CPU. The test checks the scaling loop on one node. It does not measure production capacity or node failover.

## Inspect and recover

```bash
taxi_kubectl() {
  build/platform/bin/kubectl --kubeconfig build/platform/kubeconfig --context kind-taxi-lab "$@"
}
taxi_kubectl -n argocd get application green
taxi_kubectl -n taxi-green get rollout,analysisruns,rs,hpa
taxi_kubectl -n taxi-green get endpointslices -l kubernetes.io/service-name=green
taxi_kubectl -n taxi-green top pods
taxi_kubectl -n taxi-green describe rollout green
```

| Symptom | Next action |
| --- | --- |
| Synced application with a degraded Rollout | Inspect the failed AnalysisRun, stable hash and ready endpoints before changing Git. A successful sync can still refer to a failed image. After an interrupted drill, run `make green-up` to republish the stable template, then rerun the drill. |
| Good candidate rejected | Check ready pods, scrape discovery, the resolved revision, traffic volume and slow counters. The expected signal is 280 eligible requests on the candidate. Check controller logs if the provider could not reach Prometheus. |
| Unknown HPA utilization | Wait for fresh metrics. Check the Metrics Server deployment and `top pods`. The installer trusts the lab kubelet certificate chain and uses the node hostname. |
| Missing release history | If the Git pod was replaced, use `make green-up` to republish the current stable values. Verify the local image digest and fixture before proceeding. |

[Teardown](local-platform.md#tear-down) destroys **all** lab runs, stateful volumes, Git history and the registry. Export anything needed first. Local evidence under `build/delivery/` remains.

```bash
make platform-down
```
