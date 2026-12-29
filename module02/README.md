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
5. Model selection — rank candidates by validation RMSE.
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

Start MLflow from the repository root in a second terminal. For an isolated experiment use a fresh tracking database. The selection scripts currently rank all trials in the experiment, so older trials may have used different filters.

```bash
source .venvs/green/bin/activate
cd module02
mlflow server \
  --backend-store-uri sqlite:///mlflow.db \
  --artifacts-destination ./artifacts \
  --host 127.0.0.1 \
  --port 5000
```

In the first terminal, set `MLFLOW_TRACKING_URI` and `TAXI_MODEL_NAME` if you need to override the [defaults](../src/mlops_zoomcamp/config.py) of `http://127.0.0.1:5000` and `nyc-green-taxi-rf`. Run the experiment and inspect the registered version.

```bash
python module02/train.py
python module02/hpo.py
python module02/select_model.py
python module02/register_model.py
```

Set `TAXI_MODEL_VERSION` to the version assigned by your registry. The example assumes a first registration in an empty registry. The default version 2 refers to the original experiment. Verification checks the March RMSE against `test_rmse` logged by that Module 2 run. Use its matching test matrix. The Prefect flow only evaluates February.

```bash
export TAXI_MODEL_VERSION=1
python module02/verify_model.py
```

## Handoff to serving

Keep the encoder, matrices and audit from the same preprocessing run. Both the local output files and the MLflow model must come from trusted sources. Use the [pairing check](../docs/architecture/data-flow.md#trace-a-served-model) and [packaging instructions](../module04/README.md#reproduce-locally) before serving.

The [Prefect flow](../module03/README.md) is a separate training path using fixed hyperparameters. It does not run Hyperopt. The two paths share the [replay contract](../docs/governance/data-contracts.md#green-taxi-training-data).
