# Module 01 — NYC Taxi Duration Prediction

[Documentation](../docs/README.md) · [Data flow](../docs/architecture/data-flow.md#yellow-taxi-batch) · [Notebook environments](../CONTRIBUTING.md#choose-a-working-environment)

**Objective:** Predict taxi trip duration from pickup and dropoff locations using a linear regression model.

## Dataset

- Source: [NYC Taxi & Limousine Commission](https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page)
- Training: January 2023 Yellow Taxi trips
- Validation: February 2023 Yellow Taxi trips
- Target: Trip duration in minutes

## Approach

1. Load Parquet data with Pandas.
2. Calculate trip duration from pickup and dropoff timestamps.
3. Filter trips to durations between 1 and 60 minutes.
4. Encode pickup and dropoff location IDs using `DictVectorizer`.
5. Train a sparse-feature linear regression model with scikit-learn.
6. Evaluate on a separate month's data without refitting the vectorizer.

The notebook uses [shared duration and location helpers](../src/mlops_zoomcamp/trips.py). This baseline assumes the observed drop-off zone is available. The [Green Taxi comparison](../docs/experiments/pickup-time-feature-comparison.md) explores what can be estimated when the meter starts.

## Results

| Metric             |         Result |
| ------------------ | -------------: |
| Training samples   |      3,009,173 |
| Validation samples |      2,855,951 |
| Encoded features   |            515 |
| Training RMSE      | 7.6493 minutes |
| Validation RMSE    | 7.8118 minutes |
| Training wall time |    ~61 seconds |

Validation RMSE is approximately 2.13% higher than training RMSE, indicating relatively stable performance across these two months.

The model uses only pickup and dropoff locations. It does not account for traffic, departure time, route characteristics, or location-pair interactions.

## Reproduce Locally

Run from the repository root with Python 3.12 and Make.

```bash
make notebook-green

mkdir -p module01/data

curl -fL -o module01/data/yellow_tripdata_2023-01.parquet \
  https://d37ci6vzurychx.cloudfront.net/trip-data/yellow_tripdata_2023-01.parquet

curl -fL -o module01/data/yellow_tripdata_2023-02.parquet \
  https://d37ci6vzurychx.cloudfront.net/trip-data/yellow_tripdata_2023-02.parquet

.venvs/notebook-green/bin/jupyter lab --notebook-dir=module01/notebooks
```

Open `01_exploration.ipynb` and execute all cells.

The raw datasets are excluded from Git. This notebook fits its own model. The batch job uses a [separate pretrained artifact](../module06/README.md#prerequisites).
