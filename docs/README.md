# Documentation

[Project home](../README.md) · [Set up a development environment](../CONTRIBUTING.md) · [Recover a failed flow](operations/runbooks/pipeline-failure.md)

## Find an answer

| I need to… | Start here |
| --- | --- |
| Understand which components run together and what can fail independently | [Architecture overview](architecture/overview.md) |
| Trace a prediction from an input file to a model version or batch output | [Data flow and lineage](architecture/data-flow.md) |
| Check a field, a cutoff, a missing value or an HTTP response | [Data contracts](governance/data-contracts.md) |
| Review Green Taxi coverage, intended use and performance gaps | [Data card](governance/green-data-card.md) · [Model card](governance/green-model-card.md) |
| Verify workload access or investigate an image denial | [Security checks and audit records](operations/runbooks/workload-security.md) · [Threat model](governance/threat-model.md) |
| Retry a prediction or verify a completed partition | [Replay API](../module04/README.md#api-contract) · [Batch verification](../module06/README.md#verify-a-batch-output) |
| Decide which fields are safe to use at pickup | [ADR 001 · Prediction time](decisions/001-prediction-time-contract.md) |
| Change a dependency without breaking a saved model | [ADR 002 · Runtime isolation](decisions/002-environment-isolation.md) |
| Understand which artifacts form one deployable model | [ADR 003 · Model packaging](decisions/003-model-packaging.md) |
| Compare forecast and replay error on the same trips | [Pickup-time feature comparison](experiments/pickup-time-feature-comparison.md) |
| Check whether tuning improved accuracy on unseen routes | [Model selection and segment results](experiments/model-selection.md) |
| Interpret the latency and throughput measurements | [HTTP inference benchmarks](experiments/inference-benchmarks.md) |
| Run an inclusive backfill or schedule a rolling window | [Backfill](../module03/README.md#backfill-a-range) · [Scheduling](../module03/README.md#schedule-monthly-training) |
| Diagnose a failed run or a missing registry version | [Pipeline failure runbook](operations/runbooks/pipeline-failure.md) |
| Bootstrap, size or tear down the local Kubernetes platform | [Platform runbook](operations/runbooks/local-platform.md) · [Cluster boundaries](architecture/overview.md#local-kubernetes-platform) |
| Recover tracking data and test dependency loss | [Tracker recovery runbook](operations/runbooks/tracker-recovery.md) · [RFC 001 · Migration and deprecation](rfcs/001-tracker-recovery.md) |
| Compare recovery targets, release timings and capacity | [Platform measurements](experiments/platform-recovery.md) · [Capacity calculator](../infrastructure/platform/capacity.py) |
| Add an API or scheduled job and check its release policy | [Workload onboarding](operations/workload-onboarding.md) · [Conformance tests](../tests/test_workloads.py) |
| Run a Yellow Taxi Job or check reader compatibility | [Yellow batch runbook](operations/runbooks/yellow-batch.md) · [Migration drill](operations/runbooks/yellow-batch.md#check-a-contract-migration) |
| Promote an API revision or verify recovery after a failed canary | [Green rollout runbook](operations/runbooks/green-rollout.md) |
| Compare, promote or roll back a registered model | [Model release runbook](operations/runbooks/model-rollback.md) |
| Inspect a software bill of materials, diagnose a failed check or release a batch image | [Batch image release runbook](operations/runbooks/batch-release.md) |
| Trace a slow request or a failed job to its release | [Runtime dashboard, logs and traces](operations/runbooks/runtime.md) |
| Check error budgets or investigate a regression | [Reliability runbook](operations/runbooks/reliability.md) · [Incident timeline and postmortem](operations/incidents/unseen-route-regression.md) |
| Investigate a drift flag or missing labels | [Replay quality runbook](operations/runbooks/replay-quality.md) · [Seasonal comparisons and segment error](../module05/README.md#replay-results) |

An architecture decision record (ADR) explains a choice and when to reconsider it. Experiments preserve measurements and their limits. The module guides below contain the commands for each workload.

## Implementation guides

| Module | What to run | Entry point |
| --- | --- | --- |
| [01 · Baseline](../module01/README.md) | Fit the exploratory Yellow Taxi regression | [Notebook](../module01/notebooks/01_exploration.ipynb) |
| [02 · Model registry](../module02/README.md) | Prepare Green Taxi data, tune a forest and verify a model version | [Preprocessing](../module02/preprocess_data.py) · [Registration](../module02/register_model.py) |
| [03 · Orchestration](../module03/README.md) | Train with fixed parameters and inspect the MLflow manifest | [Prefect flow](../module03/pipeline.py) |
| [04 · Inference](../module04/README.md) | Package and serve Green Taxi replay or run the separate Yellow Taxi exercise | [FastAPI](../module04/api.py) · [Yellow scorer](../module04/homework/score.py) |
| [05 · Monitoring](../module05/README.md) | Compare feature drift with delayed replay error | [Scorer](../module05/src/replay.py) · [Seasonal references](../module05/src/seasonal.py) · [Dashboard](../module05/dashboards/green_replay_v1.json) |
| [06 · Delivery](../module06/README.md) | Score a batch on disk or test the image against local S3 storage | [Batch CLI](../module06/homework/batch.py) · [Integration workflow](../.github/workflows/module06-ci.yml) |
