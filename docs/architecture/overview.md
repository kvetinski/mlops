# System architecture

[Documentation](../README.md) / Architecture · [Follow an artifact](data-flow.md)

The system answers two operational questions. Can we reproduce a model's estimate for a completed Green Taxi trip? Can we score a month of Yellow Taxi trips consistently on a laptop and in a container? A third question, what we could offer at pickup, is still an [offline experiment](../experiments/pickup-time-feature-comparison.md).

## Green Taxi training and serving

```mermaid
flowchart TD
    Raw[Monthly Parquet] --> Prep[Validate and encode]
    Prep --> Tune[Hyperopt trials]
    Prep --> Flow[Prefect fixed parameters]
    Tune --> Select[Refit selected parameters]
    Select -->|Register| Registry[MLflow registry]
    Flow -->|Opt in and pass gate| Registry
    Registry -->|Champion or pinned version| Pack[Validate and package pipeline]
    Pack --> Service[FastAPI process]
    Request[Completed trip] --> Service
    Service --> Minutes[Estimated minutes]
```

**Two training paths share preprocessing.** [Module 2](../../module02/README.md) tunes hyperparameters, evaluates the selected model against the March holdout and registers it. [Module 3](../../module03/README.md) uses fixed model parameters and supports [scheduled windows and backfills](../../module03/README.md#backfill-a-range). It measures the second month of each window and requires both `--register` and RMSE at or below 5.5 minutes to register. The threshold demonstrates control flow. It has no business validation.

**A version contains the whole [replay pipeline](../decisions/003-model-packaging.md).** Both training paths log the raw input signature, feature transformation, fitted route encoder and forest together. Registration leaves the champion unchanged. The [release command](../operations/runbooks/model-rollback.md) compares the candidate and champion on identical validation trips from a matching window before promotion.

**Serving is local.** The [packager](../../module04/package_model.py) resolves the champion or an explicit version and validates the download. [FastAPI](../../module04/api.py) loads it once at startup. The image can keep serving during a tracking-server outage. After an alias change, repackage and restart the process or rebuild and replace the container.

## Runtime observability

The API, Prefect training flow and Yellow scoring and verification jobs emit [JSON completion events](../../src/mlops_zoomcamp/telemetry.py). Prometheus scrapes the API directly and collects the last reported result of each short-lived job from Pushgateway. Jaeger receives OpenTelemetry traces over HTTP. Grafana queries both services. The [runtime runbook](../operations/runbooks/runtime.md) explains how to identify the release behind an event and check for missing reports. Trace and job metric exports are optional.

## Local Kubernetes platform

The optional [kind lab](../operations/runbooks/local-platform.md) provides shared tracking and monitoring services. Existing course workflows use their original endpoints unless you explicitly select the lab. The kind node pulls digest-pinned images through a loopback registry. The [registry setup](../../infrastructure/platform/cluster.sh) follows the [kind local registry pattern](https://kind.sigs.k8s.io/docs/user/local-registry/).

```mermaid
flowchart LR
    Build[Docker on host] --> Images[Local image registry]
    Images --> Node[kind node]
    subgraph taxi-platform
        Check[Verification Job] --> Tracker[MLflow]
        Tracker --> DB[(PostgreSQL)]
        Tracker --> Store[(MinIO)]
        Check -->|Check metadata| DB
        Check -->|Compare bytes| Store
    end
    subgraph taxi-observability
        Grafana --> Prometheus
        Prometheus --> Probes[Blackbox exporter]
    end
    Probes --> Tracker
    Probes --> Store
    Probes --> DB
    Probes --> Grafana
    Check --> Grafana
    Check --> Prometheus
```

MLflow proxies artifact transfers so a client using the tracking URI can upload and retrieve artifacts without MinIO credentials. The verification Job also checks database rows and object bytes independently. The two stateful services have separate persistent volumes and use single replicas with replacement updates. Deleting the node destroys both volumes. Dashboard configuration comes from Git and metrics history is temporary.

The [recovery drill](../operations/runbooks/tracker-recovery.md) pauses the tracker, copies synthetic state to the host and restores PostgreSQL, MinIO and MLflow on new claims in a temporary namespace. The verifier uses short Service names so the same checks run against each copy. [RFC 001](../rfcs/001-tracker-recovery.md) describes the remaining work for a shared deployment.

The optional [Green rollout](../operations/runbooks/green-rollout.md) runs in `taxi-green` and the [Yellow batch workload](../operations/runbooks/yellow-batch.md) in `taxi-yellow`. Both use the same [workload controls](../../infrastructure/platform/policy/workload.yaml). Each has a read-only observer, a runtime account without a mounted token, a quota and default-deny networking with exceptions for DNS, probes and monitoring. Prometheus uses a [namespaced role](../../infrastructure/platform/manifests/discovery.yaml) to discover Green pods. The [threat model](../governance/threat-model.md) explains the trust placed in the developer, node and controllers.

### Workload contract

The [release contract](../../ci/workload.py) describes the operational requirements shared by online and batch workloads. The [chart](../../infrastructure/delivery/chart) projects those settings into the pod template. A service gets a Rollout, analysis, autoscaler and Services. A scheduled job gets a CronJob. Each workload owns its feature definitions, model fingerprint and prediction semantics. The [onboarding guide](../operations/workload-onboarding.md) describes the checks and the boundary between rendering and deployment.

### Green release control

The host signs a statement about each local build. Publication requires a valid signature for the exact workload, namespace, image and model. A [Kubernetes admission policy](../../infrastructure/platform/policy/images.yaml) checks each workload Pod against approved namespace and digest pairs. The [security runbook](../operations/runbooks/workload-security.md) covers negative tests and the audit trail.

The [publisher](../../infrastructure/delivery/publish.sh) commits the Helm chart and release values to a temporary Git service in the cluster. Argo CD renders that chart and reconciles the declared resources. The autoscaler owns the replica count. Argo Rollouts owns the stable and canary selectors and decides whether to promote the candidate. The [Application](../../infrastructure/delivery/application.yaml) excludes just those fields from reconciliation.

Prometheus tags measurements with the pod template hash. The [analysis](../../infrastructure/delivery/chart/templates/analysis.yaml) evaluates prediction errors and latency for the new revision alone. After a failed analysis, Rollouts can restore traffic while Git still requests the failed image. The drill verifies live recovery first, then commits the stable values back to the local release repository. The model registry and its aliases remain unchanged.

### Yellow batch execution

The [Module 6 drill](../../module06/scripts/check_cluster.sh) signs the local Yellow build, verifies the namespace grant and applies a suspended CronJob directly. It launches sequential Jobs from the live template. They share a namespace-local claim for inputs, outputs and manifests. The claim survives Job replacement and disappears with the node. Only the drill queries Green to check coexistence. Yellow scoring itself has no dependency on the Green service.

## Independent workflows

| Workflow | Boundary | Consequence |
| --- | --- | --- |
| [Pickup comparison](../experiments/pickup-time-feature-comparison.md) | Reads Green Taxi files and fits three models in memory | The result is a report. No endpoint or registry version changes. |
| [Historical monitoring](../../module05/README.md) | The original collectors track data quality and drift. [Replay monitoring](../operations/runbooks/replay-quality.md) scores two March files with a local model and joins delayed outcomes in PostgreSQL. | The API has no database dependency. Grafana reports error and drift separately. |
| [Yellow Taxi batch](../../module06/README.md) | Loads a pinned course model in a separate runtime and scores Parquet from disk or S3 | The job can run without Prefect, the Green Taxi registry or the API. The exploratory [linear regression](../../module01/README.md) is a separate model. |

## Limits of the local design

- The [registration lock](../../module03/reliability.py) coordinates processes sharing one host and lock directory. Distributed workers could register duplicates.
- The [integration fixture](../../module06/homework/integration_test.py) exercises loopback LocalStack. The standalone batch CLI can use the AWS SDK's configured endpoint and credentials. Keep the emulator endpoint explicit for local S3 work.
- The offline replay simulates label delivery. Live HTTP requests and Yellow Taxi jobs have no outcome feed. A pickup service would need its own request contract, evaluation criteria and monitoring. See [ADR 001](../decisions/001-prediction-time-contract.md).
