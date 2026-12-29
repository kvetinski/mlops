# Module 02 — Experiment Tracking and Model Management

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

In the first terminal, run the experiment and inspect the registered version.

```bash
python module02/train.py
python module02/hpo.py
python module02/select_model.py
python module02/register_model.py
```

Use the version assigned by your registry. The example assumes the first registration in an empty registry. Verification checks the March RMSE against `test_rmse` logged by that Module 2 run. Use its matching test matrix. The Prefect flow only evaluates February.

```bash
export TAXI_MODEL_VERSION=1
python module02/verify_model.py
```

## Engineering considerations

- Training, validation, and test datasets are separated chronologically.
- MLflow records parameters, training metrics, validation metrics, and model lineage.
- The held-out test dataset is evaluated after selecting the best model.
- Serialized models and training datasets are excluded from Git.
- Loading serialized Python objects requires trusting their source.
- The current model expects preprocessed feature matrices; preprocessing and inference are not yet packaged into a single serving pipeline.

## Future improvements

- Automated retraining orchestration.
- Deployment-ready preprocessing and inference pipeline.
- Model promotion using MLflow aliases.
- CI/CD and automated model evaluation.
- Drift detection and monitoring.
