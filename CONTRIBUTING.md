# Contributing

[Project home](README.md) · [Documentation index](docs/README.md) · [Runtime decision](docs/decisions/002-environment-isolation.md)

## First checkout

Use Linux, GNU Make and Python 3.12 with `venv`. Run commands from the repository root. Setup installs the pinned uv tool in `.venvs/tools` and creates three environments. The first sync needs network access.

```bash
make setup
UV_OFFLINE=1 make check
```

The [repository workflow](.github/workflows/checks.yml) runs the same commands. `make check` verifies the lock, installed dependencies, Ruff lint and formatting, strict typing of [shared code](src/mlops_zoomcamp), and the repository and module test suites. Unit tests use fixtures and run without a model download or a live server. `make test` runs just the test suites after syncing.

## Choose a working environment

| Change | Setup | Focused check after setup |
| --- | --- | --- |
| Green data, training, Prefect or HTTP service | `make setup-green` | `.venvs/green/bin/python -m pytest -q tests module02/tests module03/tests module04/tests` |
| Drift or data quality | `make setup-monitoring` | `.venvs/monitoring/bin/python -m pytest -q module05/tests` |
| Yellow Taxi delivery | `make setup-batch` | `make -f module06/Makefile check` |

Use `make notebook-green` for the [baseline](module01/README.md) and `make notebook-batch` for the [saved Yellow Taxi model](module04/README.md#yellow-taxi-batch-exercise). Both notebook environments are separate from the three test environments.

## Change a dependency

Edit the relevant group in [pyproject.toml](pyproject.toml). After setup, regenerate [uv.lock](uv.lock) and review both files together.

```bash
UV_CACHE_DIR="$PWD/.venvs/uv-cache" .venvs/tools/bin/uv lock --python 3.12
git diff -- pyproject.toml uv.lock
make check
```

If the change affects a serialized model, verify the artifact and compare predictions in its target runtime. Use `make model` for the pinned Yellow Taxi binary. The [Green workflow](module02/README.md#running-locally) creates its own registered model. Only load trusted serialized artifacts.

## Check a workload

Follow the [onboarding guide](docs/operations/workload-onboarding.md) to add a release under `workloads/`. `make check-workloads` checks the catalog without a cluster or Helm and runs as part of `make check`. With Helm installed, `make test-workloads` also verifies rendered resources. Set `WORKLOAD_PATH` to test a single file or directory. The [reusable workflow](.github/workflows/workloads.yml) checks the full catalog before publication.

## Live checks

Choose the check that matches your change. The [Makefile](Makefile) keeps these separate from the offline suites. For a self-contained example, [rehearse a model rollback](README.md#try-a-model-rollback) with synthetic data.

### Data, training and inference

| Command | Prerequisites and effects |
| --- | --- |
| `make compare-features` | [Three Green files](module02/README.md#running-locally). Writes a local JSON report. Requires no server. |
| `make live-pipeline` | [Prefect and MLflow](module03/README.md#first-time-local-setup) with an existing pipeline run. Inspects the latest run without training or registration. |
| `make live-api` | [Packaged service](module04/README.md#testing) on loopback port 8001 or `TAXI_API_URL`. Set `TAXI_EXPECTED_MINUTES` from the selected model's direct prediction. |
| `make live-batch` | [LocalStack](module06/README.md#localstack-s3-integration) on loopback. Verifies or retrieves the model, writes an S3 fixture and scores it. |

### Monitoring and incident response

| Command | Prerequisites and effects |
| --- | --- |
| `make live-monitoring` | [Populated PostgreSQL tables](module05/README.md#tests-and-verification) and `MONITORING_DATABASE_URL`. Performs a read-only check. |
| `make replay-monitoring` | [Green package, three raw files and PostgreSQL](docs/operations/runbooks/replay-quality.md). Scores both March files, joins labels, stores seasonal drift and checks the results. |
| `make live-replay` | Reconciles the stored replay and drift counts against the same files in a read-only transaction. Set `REPLAY_RUN_ID` when several models share the files. |
| `make test-replay-db` | Set `REPLAY_TEST_DATABASE_URL` to a disposable PostgreSQL 16 database. Exercises the schema, dashboard queries and retry behavior with synthetic trips and rolls back. |
| `make test-alerts` | Docker runs the [Prometheus rule tests](infrastructure/observability/objectives.test.yml) without starting the monitoring stack. |
| `make incident-drill` | Runs a [synthetic rollback](docs/operations/runbooks/reliability.md#rehearse-recovery) with a temporary MLflow registry and loopback API. Keeps logs in `build/incident.*/`. |
| `make live-observability` | [Local telemetry services and API](docs/operations/runbooks/runtime.md#start-the-local-lab) with a release ID. Traces a prediction and an intentional batch failure, then checks the dashboard queries. |

### Workload checks without a cluster

| Command | Prerequisites and effects |
| --- | --- |
| `make test-canary` | Helm and Docker. Runs the rendered canary query against synthetic Prometheus series without a cluster. |
| `make yellow-migration` | Git history including `058a35d`, Helm, jq and the pinned course model. [Compare old and new readers](docs/operations/runbooks/yellow-batch.md#check-a-contract-migration) without a cluster. |

### Disposable Kubernetes lab

| Command | Prerequisites and effects |
| --- | --- |
| `make platform-up` | [Linux amd64 and local Docker](docs/operations/runbooks/local-platform.md). Downloads pinned clients, starts a private kind lab and pushes six images to its local registry. |
| `make platform-verify` | Checks deployment health, the dashboard queries, the prior verification run and a new MLflow artifact in PostgreSQL and MinIO. |
| `make green-up` | [Green rollout prerequisites](docs/operations/runbooks/green-rollout.md). Starts the platform, installs controllers and deploys a synthetic Green API. |
| `make security-check` | Requires `green-up`. [Checks access and image approvals](docs/operations/runbooks/workload-security.md) with namespace permission checks, server dry runs and temporary Pods and a Secret. |
| `make green-drill` | Requires `green-up`. Intentionally sends failing predictions to a canary and checks automatic recovery before reconciling Git. Use only in the disposable lab. |
| `make green-scale` | Requires `green-up`. Generates prediction load and verifies autoscaling in both directions. |
| `make yellow-check` | Requires `green-up`. [Deploy the suspended Yellow CronJob](docs/operations/runbooks/yellow-batch.md), score a synthetic partition, retry, reject a wrong model and verify the retained result. |
| `make recovery-drill` | Requires `green-up` and `platform-verify`. [Recovery exercise](docs/operations/runbooks/tracker-recovery.md) for an idle, synthetic lab. Stops MLflow and MinIO at different times, restores into a temporary namespace and retains a private snapshot on the host. |
| `make platform-down` | Deletes the lab cluster, its volumes, generated credentials and the local registry. Cached clients and Docker images remain. |

## Test the delivery workflow

The [delivery workflow](.github/workflows/module06-ci.yml) runs the [shared checks](.github/workflows/checks.yml) and the batch job on pull requests and pushes to `main`. These commands start and remove their own test services. Use Linux, Docker, curl and jq. Batch checks also need Docker Compose, Terraform 1.6–1.x and Skopeo. The first run needs network access for downloads. No registry login or cloud credentials are required.

```bash
make ci-api
make ci-batch
```

`ci-api` uses synthetic trips, a temporary MLflow registry and loopback port 18001. `ci-batch` uses a separate LocalStack instance on port 14566 and a temporary Terraform directory. Set `API_TEST_PORT` or `LOCALSTACK_PORT` to use another free port. Both scripts support `DOCKER_BUILD_NETWORK=host` for the [local build workaround](module04/README.md#reproduce-locally).

The batch command prints the path to an ignored `build/batch.*` directory. It contains the archive, inventory, integration results and provenance. Follow the [release runbook](docs/operations/runbooks/batch-release.md) to review them or reproduce a failed gate.

## Prepare a change for review

- Include a passing case and a failure case for changed behavior. If eligibility changes, show which rows moved and evaluate competing models on the same rides.
- Describe the affected workload, how you verified the change and what would restore the previous behavior. Distinguish measurements from assumptions.
- Keep executable setup in the module guide. Update the [data contracts](docs/governance/data-contracts.md) for schema changes, a decision record for a lasting trade-off, or the [runbook](docs/operations/runbooks/pipeline-failure.md) for a changed recovery procedure. Link new pages from the [index](docs/README.md).
- Check `git diff --check` and review the staged files. Keep credentials, datasets, generated runs, model binaries and local infrastructure state out of Git.
