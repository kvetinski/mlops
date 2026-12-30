# Documentation

[Project home](../README.md) · [Quick start](../README.md#quick-start) · [Contributing](../CONTRIBUTING.md) · [Implementation guides](#implementation-guides)

Start with the [system architecture](architecture/overview.md) to see what runs together, or [follow a prediction](architecture/data-flow.md) from its source file to the deployed model. The [rollback postmortem](operations/incidents/unseen-route-regression.md) shows how lower overall error hid worse predictions on unfamiliar routes.

## Models and data

| Question | Where to look |
| --- | --- |
| What can a model know at pickup? | [Feature comparison](experiments/pickup-time-feature-comparison.md) · [Prediction-time decision](decisions/001-prediction-time-contract.md) |
| Which trips qualify and how are fields validated? | [Data and HTTP contracts](governance/data-contracts.md) · [Green data card](governance/green-data-card.md) |
| How well does the model handle unfamiliar routes? | [Model selection results](experiments/model-selection.md) · [Green model card](governance/green-model-card.md) |
| What travels with a model version? | [Pipeline packaging](decisions/003-model-packaging.md) · [Runtime isolation](decisions/002-environment-isolation.md) |
| How does request concurrency affect latency? | [Inference benchmarks and limitations](experiments/inference-benchmarks.md) |

## Run and troubleshoot

| Task | Procedure |
| --- | --- |
| Schedule training or recover an interrupted window | [Schedule](../module03/README.md#schedule-monthly-training) · [Backfill](../module03/README.md#backfill-a-range) · [Pipeline recovery](operations/runbooks/pipeline-failure.md) |
| Compare, promote or roll back a registered model | [Model release](operations/runbooks/model-rollback.md) · [Verify the serving API](../module04/README.md#testing) |
| Retry a request or validate a batch result | [Replay API](../module04/README.md#api-contract) · [Batch verification](../module06/README.md#verify-a-batch-output) |
| Diagnose slow requests, failed jobs or stale training | [Logs, metrics and traces](operations/runbooks/runtime.md) · [Service and freshness budgets](operations/runbooks/reliability.md) |
| Investigate drift or delayed labels | [Replay quality](operations/runbooks/replay-quality.md) · [Seasonal and segment results](../module05/README.md#replay-results) |
| Check a batch image before publication | [Inventory, integration tests and approval](operations/runbooks/batch-release.md) |

## Local Kubernetes platform

| Task | Procedure |
| --- | --- |
| Start, verify or remove the cluster | [Platform runbook](operations/runbooks/local-platform.md) · [Capacity and measurements](experiments/platform-recovery.md#capacity-model) · [Calculator](../infrastructure/platform/capacity.py) |
| Add a workload or change its contract | [Onboarding](operations/workload-onboarding.md) · [Conformance tests](../tests/test_workloads.py) · [Reader compatibility](operations/runbooks/yellow-batch.md#check-a-contract-migration) |
| Investigate denied access or a rejected image | [Security checks and audit records](operations/runbooks/workload-security.md) · [Threat model](governance/threat-model.md) |
| Deploy and verify a release | [Green API canary](operations/runbooks/green-rollout.md) · [Yellow batch replay](operations/runbooks/yellow-batch.md) |
| Recover tracking data after a failure | [Restore drill](operations/runbooks/tracker-recovery.md) · [Recovery results](experiments/platform-recovery.md) · [Migration proposal](rfcs/001-tracker-recovery.md) |

## Implementation guides

The six modules follow the original course. Shared logic lives in [`src/mlops_zoomcamp`](../src/mlops_zoomcamp). [CI scripts](../ci), [workload declarations](../workloads), [infrastructure](../infrastructure) and [cross-module tests](../tests) live at the repository root.

| Module | What to run | Entry point |
| --- | --- | --- |
| [01 · Baseline](../module01/README.md) | Fit the exploratory Yellow Taxi regression | [Notebook](../module01/notebooks/01_exploration.ipynb) |
| [02 · Model registry](../module02/README.md) | Prepare Green Taxi data, tune a forest and verify a model version | [Preprocessing](../module02/preprocess_data.py) · [Registration](../module02/register_model.py) |
| [03 · Orchestration](../module03/README.md) | Train with fixed parameters and inspect the MLflow manifest | [Prefect flow](../module03/pipeline.py) |
| [04 · Inference](../module04/README.md) | Package and serve Green Taxi replay or run the separate Yellow Taxi exercise | [FastAPI](../module04/api.py) · [Yellow scorer](../module04/homework/score.py) |
| [05 · Monitoring](../module05/README.md) | Compare feature drift with delayed replay error | [Scorer](../module05/src/replay.py) · [Seasonal references](../module05/src/seasonal.py) · [Dashboard](../module05/dashboards/green_replay_v1.json) |
| [06 · Delivery](../module06/README.md) | Score a batch on disk or test the image against local S3 storage | [Batch CLI](../module06/homework/batch.py) · [Integration workflow](../.github/workflows/module06-ci.yml) |
