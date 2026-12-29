# Module 03 — ML Pipeline Orchestration

[Documentation](../docs/README.md) · [Pipeline failure runbook](../docs/operations/runbooks/pipeline-failure.md) · [Fingerprint and lineage](../docs/architecture/data-flow.md#how-the-prefect-fingerprint-works)

A **local-first, end-to-end training workflow** built for [DataTalks.Club MLOps Zoomcamp](https://github.com/DataTalksClub/mlops-zoomcamp). It orchestrates data preprocessing, Random Forest training, evaluation, experiment tracking, and *optional* model registration.

**Stack:** Python 3.12, Prefect 3, MLflow 3, scikit-learn, Pandas, NYC Green Taxi trip records. No cloud account is required.

## Architecture

```text
  NYC Green Taxi data, 2023-01/02/03 (local Parquet)
                         |
                         v
                  Prefect flow run
                         |
              +----------v------------+
              | preprocess and check  | -> private output/<flow-run-id>/
              +----------+------------+
                         |
                         v
                 lineage manifest
             (SHA-256 + environment)
                         |
                         v
                 train Random Forest
                         |
                         v
              evaluate on February data
                         |
                         v
              quality gate: RMSE <= 5.5
                         |
                         v
              MLflow run + model artifact
                         |
               --register requested?
                         |
             yes AND gate passed
                         |
                         v
       registration lock + fingerprint check
                         |
              create or reuse model version
```

Each run logs a [complete replay pipeline](../docs/decisions/003-model-packaging.md) with the same three input fields as the tuned model. Use `--register` to create or reuse a version when February RMSE is at most 5.5 minutes. This local threshold illustrates a quality check. Changing the champion requires a separate [release decision](../docs/operations/runbooks/model-rollback.md).

## Dataset, model, and reported results

| Part       | Source                   | Role                                 |
| ---------- | ------------------------ | ------------------------------------ |
| Train      | Green Taxi January 2023  | Fit model                            |
| Validation | Green Taxi February 2023 | Evaluation / quality gate            |
| Test       | Green Taxi March 2023    | Reserved final holdout from Module 2 |

Feature engineering creates a pickup/dropoff category and includes trip distance. The selected Random Forest uses 11 trees, depth 19, `min_samples_leaf=2`, `min_samples_split=2`, and `random_state=42`.

With the [green-v1 replay rules](../docs/experiments/pickup-time-feature-comparison.md), the local Prefect run scored **4.8783 minutes RMSE** on 60,782 February rides. The original Module 2 validation score of 5.3354 minutes used a different population.

Each output directory includes `data_audit.json`. The flow verifies the preprocessing code, runtime and raw data against the audit before training. It stores the audit inside the MLflow lineage manifest. The fingerprint includes the shared source and runtime digests, including the hash of `uv.lock`. Generated outputs have their own hashes and do not affect registration deduplication.

## Layout

```text
module03/
  pipeline.py               # Prefect flow: preprocessing -> model -> MLflow
  reliability.py            # fingerprint, quality gate, local registry lock
  verify_artifacts.py       # inspect run artifacts via MLflow API
  failure_lab.py            # transient/permanent/rejected simulations
  tests/
    test_reliability.py     # pure/offline tests
    test_integration.py     # read-only live service integration test
  run_checks.sh             # run preflight, tests, optional live verification
  output/                   # generated per-run artifacts (gitignored)
  .locks/                   # local registry coordination (gitignored)
```

The preprocessing implementation comes from `module02/preprocess_data.py`; it is executed as a subprocess with the active Python interpreter.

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
python -m module03.pipeline                # log a new run
python module03/verify_artifacts.py        # inspect manifest in latest run
```

Dashboards: Prefect <http://127.0.0.1:4200>, MLflow <http://127.0.0.1:5000>.

To explicitly request registration:

```bash
python -m module03.pipeline --register
```

When inputs, code, configuration and recorded environment match an earlier fingerprint, the local registry guard attempts to reuse the existing version instead of creating another. Every invocation still preprocesses and retrains; it does **not** cache the fitted model.

## Validation and release checks

```bash
# Offline dependency and reliability checks
bash module03/run_checks.sh

# With BOTH local servers running, verify existing experiment artifacts
make live-pipeline
```

For a failed flow or an unexpected registry result, follow the [recovery runbook](../docs/operations/runbooks/pipeline-failure.md). Its [practice cases](../docs/operations/runbooks/pipeline-failure.md#practice-without-training) exercise a transient outage, a permanent input failure and a quality rejection without training a model.

The live integration test reads the latest pipeline run without starting training or registering a version. It supports historical schema 2 manifests and checks audit counts and digests for schema 3.
