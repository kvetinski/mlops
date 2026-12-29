# Module 02 — Experiment Tracking and Model Management

[Documentation](../docs/README.md) · [Training data contract](../docs/governance/data-contracts.md#green-taxi-training-data) · [Model lineage](../docs/architecture/data-flow.md)

## Objective

Build a reproducible machine learning experimentation workflow using MLflow, scikit-learn, and Hyperopt.

Part of the [DataTalks.Club MLOps Zoomcamp](https://github.com/DataTalksClub/mlops-zoomcamp).

## Architecture

The workflow consists of:

1. Data preprocessing — convert raw taxi records into training, validation, and test matrices.
2. Model training — fit a Random Forest regressor.
3. Experiment tracking — record parameters, metrics, and artifacts using MLflow.
4. Hyperparameter optimization — run 15 Hyperopt trials.
5. Model selection — rank eligible trials inside one study by validation RMSE.
6. Model registration — save and version the selected model.
7. Verification — reload the registered model and reproduce predictions.

## Dataset

NYC Green Taxi trip records, 2023.

| Dataset    | Period   |
| ---------- | -------- |
| Training   | January  |
| Validation | February |
| Testing    | March    |

Historical replay uses a pickup–dropoff pair and final metered distance. The [pickup-time comparison](../docs/experiments/pickup-time-feature-comparison.md) measures how much error changes with only the pickup zone, weekday and hour.

Target: trip duration in minutes.

See [model selection and segment results](../docs/experiments/model-selection.md) for the current evaluation on the `green-v1` population.

## Original results before the `green-v1` filters

| Metric                    |             Value |
| ------------------------- | ----------------: |
| Baseline validation RMSE  |          ~5.4 min |
| Optimized validation RMSE |        5.3354 min |
| Test RMSE                 |        5.5674 min |
| Hyperopt trials           |                15 |
| Registered model          | nyc-green-taxi-rf |
| Verified model version    |                 2 |

### Selected hyperparameters

```python
{
    "max_depth": 19,
    "n_estimators": 11,
    "min_samples_split": 2,
    "min_samples_leaf": 2,
    "random_state": 42,
}
```

## Running locally

From the repository root, create the Green Taxi environment and download the three training and evaluation files.

```bash
make setup-green
source .venvs/green/bin/activate
mkdir -p module02/data
for month in 01 02 03; do
  file="green_tripdata_2023-${month}.parquet"
  curl -fL --retry 3 -o "module02/data/$file" "https://d37ci6vzurychx.cloudfront.net/trip-data/$file"
done
```

Run `make compare-features` now for the standalone experiment. It writes the audit, hashes and scores to `module02/output/feature-comparison.json` and leaves previous models and matrices untouched.

For a **new training run**, the command below replaces the matrices and fitted encoder in `module02/output/` and writes `data_audit.json`. Keep the original files separately if you need to reproduce an older model. The current filters produced 5,044 features locally. The original encoder produced 5,702.

```bash
python module02/preprocess_data.py \
  --raw_data_path module02/data \
  --dest_path module02/output
```

Start MLflow from the repository root in a second terminal. Multiple studies can share a tracking database. Use trusted training files and a trusted registry.

```bash
source .venvs/green/bin/activate
cd module02
mlflow server \
  --backend-store-uri sqlite:///mlflow.db \
  --artifacts-destination ./artifacts \
  --host 127.0.0.1 \
  --port 5000
```

In the first terminal, set `MLFLOW_TRACKING_URI` and `TAXI_MODEL_NAME` if you need to override the [defaults](../src/mlops_zoomcamp/config.py) of `http://127.0.0.1:5000` and `nyc-green-taxi-rf`. Use the same settings in each subsequent shell.

### Tune and register

Run the search, then paste the printed **Study ID** when `read` waits for input. Use `--trials 1` for a quick first version or the default 15 trials for the full study. The optional `python module02/train.py` baseline logs a separate matrix-based experiment.

```bash
python module02/hpo.py
read -r STUDY_ID
python module02/select_model.py --study-id "$STUDY_ID"
python module02/register_model.py --study-id "$STUDY_ID"
```

Selection lists up to five eligible children of that study. Registration refits the best one, verifies the February score and logs March RMSE. If the audit, generated files, code or runtime changed, rerun preprocessing and tuning together. [Lineage](../docs/architecture/data-flow.md) explains the checks.

### Verify and release

Take the numeric version from the printed model URI. The example uses version 1 from an empty registry. Verification runs the registered pipeline on the original March Parquet and checks the result against the training run's `test_rmse`. The [Prefect flow](../module03/README.md) logs validation RMSE only. Its default validation period is February 2023.

```bash
TAXI_MODEL_VERSION=1 python module02/verify_model.py
python -m module02.release status
```

Only when no champion exists, evaluate and set the first version with the following command.

```bash
python -m module02.release bootstrap --candidate 1
```

For an existing champion follow the [comparison and rollback runbook](../docs/operations/runbooks/model-rollback.md). [Packaging](../module04/README.md#reproduce-locally) and verification use the champion unless `TAXI_MODEL_VERSION` pins a numeric version. Registration alone leaves aliases and the deployed API unchanged.
