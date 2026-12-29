# MLOps for NYC taxi trip duration

I used NYC taxi data to explore how to train, serve, and monitor models. These six modules build on the DataTalks.Club MLOps Zoomcamp. Each module documents its own data, environment, and checks.

**Start with** [the pickup-time experiment](docs/experiments/pickup-time-feature-comparison.md), [the FastAPI service](module04), [drift monitoring](module05), or [the delivery workflow](module06).

## Run the checks

Run these commands from the repository root on Linux with GNU Make, Python 3.12 and its `venv` module. The first run downloads packages. No taxi data, model binary, cloud account or running server is required.

```bash
make setup
UV_OFFLINE=1 make check
```

`make check` also works on its own. It syncs the locked environments, checks dependencies, runs Ruff across the modules, type-checks [the shared package](src/mlops_zoomcamp), and runs the tests in the appropriate environments. The [CI workflow](.github/workflows/checks.yml) runs the same checks. Use `make test` for just the test suites after setup.

| Environment | Setup | Purpose |
| --- | --- | --- |
| `.venvs/green` | `make setup-green` | Training, Prefect and serving with scikit-learn 1.6.1 |
| `.venvs/monitoring` | `make setup-monitoring` | Evidently, PostgreSQL client and drift tests |
| `.venvs/batch` | `make setup-batch` | Yellow Taxi course model with scikit-learn 1.5.0 and boto3 |

[pyproject.toml](pyproject.toml) defines the groups. [uv.lock](uv.lock) pins them together while keeping incompatible model runtimes separate. Make installs uv in `.venvs/tools`. After editing dependencies, regenerate the lock with `.venvs/tools/bin/uv lock --python 3.12` and run `make check`.

### Can we estimate duration at pickup?

The Green Taxi API uses the final drop-off zone and metered distance. At meter start, those values are unknown. On the same 67,183 March trips, RMSE rose from **5.05 to 8.96 minutes** when the model used only pickup zone, local hour and weekday.

Download the three [Green Taxi files](module02/README.md#running-locally) and run `make compare-features` to reproduce the [comparison and data audit](docs/experiments/pickup-time-feature-comparison.md). This works without MLflow or Prefect and leaves existing model artifacts in place.

### Live checks

Start the services described in the relevant module before running these commands.

| Command | Prerequisite |
| --- | --- |
| `make live-pipeline` | [MLflow and Prefect](module03/README.md) with a completed pipeline run |
| `make live-api` | [Packaged Green Taxi API](module04/README.md) on `127.0.0.1:8001` or `TAXI_API_URL` |
| `make live-monitoring` | [Populated PostgreSQL tables](module05/README.md) and `MONITORING_DATABASE_URL` |
| `make live-batch` | [LocalStack](module06/README.md) on loopback. This writes a small S3 fixture and output. |

Use `make model` to fetch or verify the Yellow Taxi binary separately. The Green Taxi model comes from your own MLflow run. Set `MLFLOW_TRACKING_URI`, `TAXI_MODEL_NAME` and `TAXI_MODEL_VERSION` before verification or packaging to select your registered version. Defaults reproduce the original registry path `models:/nyc-green-taxi-rf/2` on `http://127.0.0.1:5000`.

## What to inspect

| Module | Engineering question | Implementation |
| --- | --- | --- |
| [01 · Baseline](module01) | How well can pickup and drop-off locations predict trip duration? | A linear regression baseline on NYC Yellow Taxi data, validated on a later month. |
| [02 · Model registry](module02) | How do I compare training runs and retrieve the selected model? | scikit-learn, Hyperopt, and MLflow for experiment tracking and model registration. |
| [03 · Orchestration](module03) | What happens when a training step fails or a candidate misses the quality threshold? | A [Prefect flow](module03/pipeline.py) with evaluation, artifact checks, and a [failure exercise](module03/failure_lab.py). |
| [04 · Inference](module04) | Can the service predict without a live MLflow server? | A packaged model and vectorizer, [FastAPI endpoints](module04/api.py), Docker, and a separate [batch exercise](module04/homework). |
| [05 · Monitoring](module05) | Which fields changed between two historical Green Taxi datasets? | Evidently drift checks, PostgreSQL metrics, and a Grafana dashboard. |
| [06 · Delivery](module06) | Can a batch scorer read and write the expected Parquet data in CI? | Regression and integration tests, a local S3 emulator, Terraform, Docker, and [GitHub Actions](https://github.com/kvetinski/mlops/actions). |

## How the modules fit together

- **Historical replay.** Modules 2–4 use a Green Taxi model. The API loads its fitted vectorizer and model together so training and serving use the same encoding.
- **Monitoring.** Module 5 compares historical records from January 2023 and March 2024. The drift reports describe changes in the input data. Live prediction quality would also require outcomes for the served trips.
- **Batch delivery.** Module 6 tests a separate Yellow Taxi batch scorer with local S3-compatible storage. A separate [integration workflow](.github/workflows/module06-ci.yml) scores a Parquet fixture inside the batch image.

## Related project

[FraudWatch](https://github.com/kvetinski/fraudwatch) applies these ideas to streaming fraud detection. Its Go ingestion service and Python workers track which model produced each decision, handle delayed labels, and recover from message redelivery. Start with the [recovery test](https://github.com/kvetinski/fraudwatch/blob/master/tests/test_scoring_recovery.py) or the [replay workflow](https://github.com/kvetinski/fraudwatch#historical-replay-and-evaluation).

[DataTalks.Club MLOps Zoomcamp](https://github.com/DataTalksClub/mlops-zoomcamp) · [NYC TLC Trip Record Data](https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page)
