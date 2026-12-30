# Module 03 — Green Taxi training with Prefect

[Documentation](../docs/README.md) · [Pipeline failure runbook](../docs/operations/runbooks/pipeline-failure.md) · [Fingerprint and lineage](../docs/architecture/data-flow.md#how-the-prefect-fingerprint-works)

Train a Green Taxi replay model for one three-month window, backfill a range of windows or run the flow on a schedule. All three use the same [Prefect flow](pipeline.py), local files and MLflow registry. Logging is the default. `--register` allows registration when validation RMSE is at most 5.5 minutes. Changing the champion requires a [separate release decision](../docs/operations/runbooks/model-rollback.md).

Use the [runtime runbook](../docs/operations/runbooks/runtime.md#diagnose-a-failed-job) to match a training attempt to its Prefect flow ID, partition and MLflow run. The dashboard distinguishes job completion from model acceptance.

## How a window works

The training month identifies three consecutive source files. The [replay contract](../docs/governance/data-contracts.md#green-taxi-training-data) determines which rows qualify. The forest uses [fixed parameters](../src/mlops_zoomcamp/config.py) with 11 trees, maximum depth 19 and seed 42.

| Training month | Validation | Reserved holdout | Validation rides | RMSE in minutes |
| --- | --- | --- | ---: | ---: |
| January 2023 (default) | February 2023 | March 2023 | 60,782 | 4.8783 |
| February 2023 | March 2023 | April 2023 | 67,168 | 5.0293 |

These windows overlap. March serves different roles and has different label cutoffs in each. The scores describe separate training runs. Use identical evaluation rows to [compare models](../docs/experiments/model-selection.md).

A first run validates the inputs, builds and publishes the matrices, trains the forest, evaluates it and logs a [complete replay pipeline](../docs/decisions/003-model-packaging.md). A repeat checks the input fingerprint and output hashes, then resumes incomplete work or reuses the ready model. Each attempt gets a Prefect flow ID. Matching runs share the MLflow run and output directory.

## First-time local setup

Start each terminal at the repository root with Python 3.12.

```bash
make setup-green

mkdir -p module02/data
for month in 01 02 03; do
  curl -fL --retry 3 \
    -o "module02/data/green_tripdata_2023-${month}.parquet" \
    "https://d37ci6vzurychx.cloudfront.net/trip-data/green_tripdata_2023-${month}.parquet"
done
```

**Terminal A — MLflow:**

```bash
source .venvs/green/bin/activate
cd module02
mkdir -p artifacts
mlflow server --backend-store-uri sqlite:///mlflow.db \
  --artifacts-destination ./artifacts --host 127.0.0.1 --port 5000
```

**Terminal B — Prefect:**

```bash
source .venvs/green/bin/activate
prefect server start
```

**Terminal C — pipeline / tests:**

```bash
source .venvs/green/bin/activate
export PREFECT_API_URL=http://127.0.0.1:4200/api
python -m module03.pipeline                # train or reuse the default window
python module03/verify_artifacts.py        # inspect manifest in latest run
```

Dashboards: Prefect <http://127.0.0.1:4200>, MLflow <http://127.0.0.1:5000>.

To explicitly request registration:

```bash
python -m module03.pipeline --register
```

Use `python -m module03.pipeline --help` for [CLI options](orchestration.py). Set `MLFLOW_TRACKING_URI` and `TAXI_MODEL_NAME` consistently across retries. The defaults are `http://127.0.0.1:5000` and `nyc-green-taxi-rf`.

## Backfill a range

Run from Terminal C. For the second window, add April to the three setup files. A range specifies the first and last **training** months, inclusive. The last window needs two additional months of data.

```bash
file=green_tripdata_2023-04.parquet
curl -fL --retry 3 -o "module02/data/$file" "https://d37ci6vzurychx.cloudfront.net/trip-data/$file"
python -m module03.pipeline --train-month 2023-02
python -m module03.pipeline --backfill 2023-01 2023-02 --concurrency 2
```

Each month runs in its own process. A backfill attempts the remaining months after a failure and exits nonzero listing failed months. Rerun the range after fixing the cause. Matching published outputs and ready models are reused. Add `--register` to request registration for every passing month.

## Schedule monthly training

Start this optional local runner from Terminal C with Prefect and MLflow running. The runner needs read access to every required Parquet file. Provision the data separately.

```bash
python -m module03.pipeline --serve --cron '0 6 1 * *' --lag-months 2 --concurrency 1
```

This creates or updates the Prefect deployment `green-taxi-training-pipeline/monthly-replay`. The default cron runs at 06:00 UTC on the first day of each month. With zero lag it uses the three months before the scheduled start month. For a June 1 run, zero lag selects March–May. The example skips two more months for delivery time and selects January–March. A late start preserves the planned window. Stop the foreground runner with Ctrl+C to pause its schedule.

Scheduled runs check that each of the three months has an eligible replay pickup on its final day before training or reusing a model. A gap stops the flow at `input_freshness`. Check the [monthly error budget](../docs/operations/runbooks/reliability.md) using the same delivery lag as the deployment. Explicit training months and backfills keep the historical data checks and cannot satisfy a scheduled slot.

| Option | Default | Scope |
| --- | ---: | --- |
| `--concurrency` | 1 | Maximum simultaneous child processes per backfill or simultaneous runs for this Prefect deployment |
| `--lag-months` | 0 | Additional closed months to skip in scheduled mode |
| `--health-retries` | 2 | Extra attempts for transient MLflow health errors, delayed 2 and 5 seconds by default |
| `--request-timeout` | 5 | Seconds per MLflow health request |
| `--timeout-seconds` | 300 | Seconds for each lock wait, preprocessing subprocess, training, evaluation, logging or registration task |

Task timeouts do not bound the entire flow. Prefect may wait for blocking operations to return. A registration timeout can leave a version in MLflow. See the [recovery procedure](../docs/operations/runbooks/pipeline-failure.md) before retrying. Locks coordinate processes on one host sharing `module03/.locks/`. Independently launched backfills have separate concurrency limits.

## Validation and release checks

```bash
# Offline dependency and reliability checks
bash module03/run_checks.sh

# With BOTH local servers running, verify existing experiment artifacts
make live-pipeline
```

For a failed flow or an unexpected registry result, follow the [recovery runbook](../docs/operations/runbooks/pipeline-failure.md). Its [practice cases](../docs/operations/runbooks/pipeline-failure.md#practice-without-training) exercise a transient outage, a permanent input failure and a quality rejection without training a model.

The live check reads the latest MLflow run by creation time. It supports historical schema 2 and 3 manifests. For schema 4 it also checks the input fingerprint, window dates, lock digest and separate output hashes. Use `python module03/verify_artifacts.py --run-id "$RUN_ID"` for a reused run.
