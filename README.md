# MLOps for NYC taxi trip duration

[System design](docs/architecture/overview.md) · [Experiment results](docs/experiments/pickup-time-feature-comparison.md) · [Pipeline recovery](docs/operations/runbooks/pipeline-failure.md) · [Documentation](docs/README.md) · [Contributing](CONTRIBUTING.md)

How much can we tell a rider when the meter starts? On 67,183 Green Taxi rides in March 2023, a model using pickup zone, hour and weekday had **8.96 minutes** of root mean squared error (RMSE). On the same rides, a second model using the pickup and drop-off zones and final metered distance scored **5.05 minutes**. The actual drop-off and distance arrive too late for a pickup estimate.

This repository implements two ways to score completed NYC taxi trips and an offline experiment for a pickup forecast. All three run locally.

## System at a glance

```mermaid
flowchart LR
    G[Green Taxi records] --> T[Training and MLflow]
    T -->|Package a versioned pipeline| A[FastAPI replay]
    G --> F[Pickup experiment]
    G --> D[Historical drift checks]
    D --> P[PostgreSQL and Grafana]
    Y[Yellow Taxi records] --> B[Batch scorer]
    M[Pinned course model] --> B
    B --> O[Parquet and manifest on disk or S3]
```

| Workload | Inputs available at scoring | Output |
| --- | --- | --- |
| [Green Taxi replay](module04/README.md#api-contract) | Pickup and final drop-off zones, metered miles | `POST /v1/predict` returns predicted minutes, a prediction ID and the loaded model version and fingerprint |
| [Yellow Taxi batch](module06/README.md#verify-a-batch-output) | Completed trips with timestamps for filtering and zones for scoring | Parquet with ride IDs and predicted minutes, plus a manifest for verifying the partition |
| [Pickup experiment](docs/experiments/pickup-time-feature-comparison.md) | Pickup zone, local hour and weekday | Offline comparison of feature sets and eligible populations |

[Trace a request or failed job](docs/operations/runbooks/runtime.md) from its correlation ID to the running release. The operations dashboard tracks latency, HTTP errors, resource use and job completion. [Replay monitoring](docs/operations/runbooks/replay-quality.md) scores historical trips with a packaged model and joins delayed durations to measure error alongside seasonal input drift.

## Quick start

From the repository root on Linux, use GNU Make and Python 3.12 with `venv`. Setup downloads the locked dependencies. The offline checks need no taxi files, model binaries, services or cloud credentials.

```bash
make setup
UV_OFFLINE=1 make check
```

To reproduce the pickup experiment, download the [three Green Taxi files](module02/README.md#running-locally), then run `make compare-features`. It writes counts, provenance and scores to `module02/output/feature-comparison.json` without replacing any trained model.

## Measured results

| Question | Local evidence | Interpretation |
| --- | --- | --- |
| How accurate is a model trained and scored on the broader pickup population? | [9.23 minutes RMSE on 69,384 labeled March 2023 trips](docs/experiments/pickup-time-feature-comparison.md) | The larger population includes rides with unusable metered distance. Trips without valid labels remain unmeasured. |
| Did tuning help on routes absent from training? | [March replay error rose from 9.69 to 9.70 minutes on 2,828 trips on unseen routes](docs/experiments/model-selection.md) | Overall RMSE improved by 0.011 minutes. The average hides a small regression on those trips. |
| Did weekend drift always coincide with worse accuracy? | [Both location features drifted on all ten weekend days against the January reference. Error rose on four.](module05/README.md#replay-results) | The replay compares each day with the same model's March 2023 weekend RMSE. |
| Did more concurrency improve throughput? | [461 to 479 requests/s as concurrency rose from 1 to 16](docs/experiments/inference-benchmarks.md) | The 95th percentile latency rose from 3.13 to 39.19 ms in brief single-host tests. |
| Does the Yellow Taxi job reproduce the reference output? | [3,316,216 predictions averaging 14.2039 minutes](module06/README.md#quality-and-regression-testing) | This checks scoring consistency. Assessing accuracy also requires comparing predictions with actual durations. |

## Engineering decisions and operating limits

- [Run the local Kubernetes platform](docs/operations/runbooks/local-platform.md). Start a single-node kind cluster, verify MLflow metadata and artifacts, inspect service probes in Grafana and tear down the lab. The existing module commands still work independently.
- [Rehearse tracker recovery](docs/operations/runbooks/tracker-recovery.md). Restore a coordinated database and artifact backup into fresh volumes, interrupt storage and check Green predictions. Review the [measurements and capacity model](docs/experiments/platform-recovery.md) and [migration proposal](docs/rfcs/001-tracker-recovery.md).
- [Onboard an API or scheduled job](docs/operations/workload-onboarding.md). Validate a versioned release, render the Helm chart and check ownership, model identity, resources and delivery policy before deployment.
- [Run Yellow Taxi alongside Green](docs/operations/runbooks/yellow-batch.md). Reprocess a partition on a persistent volume, reject a mismatched model and check compatibility with the previous reader.
- [Verify workload access](docs/operations/runbooks/workload-security.md). Test signed image admission, permissions and network isolation. Review the [threat model](docs/governance/threat-model.md), [Green data card](docs/governance/green-data-card.md) and [model card](docs/governance/green-model-card.md).
- [Rehearse a Green canary release](docs/operations/runbooks/green-rollout.md). Deploy a packaged model through Helm and Argo CD, then watch Argo Rollouts restore the stable API when the candidate fails prediction requests.
- [Separate forecasts from replay](docs/decisions/001-prediction-time-contract.md). A release decision needs an evaluation population and features that match the intended request.
- [Isolate model runtimes](docs/decisions/002-environment-isolation.md). The training and batch models use different scikit-learn versions under one dependency lock.
- [Version the whole replay pipeline](docs/decisions/003-model-packaging.md). Each registered version carries its fitted encoder, estimator, feature logic and input contract.
- [Promote or roll back a model](docs/operations/runbooks/model-rollback.md). Compare versions on identical trips, update the registry alias, then package and restart the service.
- [Release a batch image](docs/operations/runbooks/batch-release.md). Run the API and LocalStack checks locally. Follow the tested image from its dependency inventory through approval and registry promotion.
- [Recover a failed pipeline](docs/operations/runbooks/pipeline-failure.md). Prefect [backfills monthly windows](module03/README.md#backfill-a-range) and reuses verified outputs, logged models and versions on one host.
- [Check service and freshness budgets](docs/operations/runbooks/reliability.md). Run `make incident-drill` to reproduce a [rollback after unseen-route error increased](docs/operations/incidents/unseen-route-regression.md) even as overall error fell. The objectives are local exercise targets.

## Documentation and background

Use the [documentation index](docs/README.md) to follow a dataset, inspect a decision, find a runbook or navigate the six original modules. The [contributor guide](CONTRIBUTING.md) covers dependency changes, CI and live integration checks.

This project builds on [DataTalks.Club MLOps Zoomcamp](https://github.com/DataTalksClub/mlops-zoomcamp) using [NYC TLC trip records](https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page).

## Related project

[FraudWatch](https://github.com/kvetinski/fraudwatch) applies these ideas to streaming fraud detection. Its Go ingestion service and Python workers track which model produced each decision, handle delayed labels, and recover from message redelivery. Start with the [recovery test](https://github.com/kvetinski/fraudwatch/blob/master/tests/test_scoring_recovery.py) or the [replay workflow](https://github.com/kvetinski/fraudwatch#historical-replay-and-evaluation).
