# MLOps for NYC taxi trip duration

I used NYC taxi data to explore how to train, serve, and monitor models. These six modules build on the DataTalks.Club MLOps Zoomcamp. Each module documents its own data, environment, and checks.

**Start with** [the FastAPI service](https://github.com/kvetinski/mlops/tree/main/module04), [drift monitoring](https://github.com/kvetinski/mlops/tree/main/module05), or [the delivery workflow](https://github.com/kvetinski/mlops/tree/main/module06).

## What to inspect

| Module                                                                       | Engineering question                                                                 | Implementation                                                                                                                                                                                                               |
| ---------------------------------------------------------------------------- | ------------------------------------------------------------------------------------ | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------- |
| [01 · Baseline](https://github.com/kvetinski/mlops/tree/main/module01)       | How well can pickup and drop-off locations predict trip duration?                    | A linear regression baseline on NYC Yellow Taxi data, validated on a later month.                                                                                                                                            |
| [02 · Model registry](https://github.com/kvetinski/mlops/tree/main/module02) | How do I compare training runs and retrieve the selected model?                      | scikit-learn, Hyperopt, and MLflow for experiment tracking and model registration.                                                                                                                                           |
| [03 · Orchestration](https://github.com/kvetinski/mlops/tree/main/module03)  | What happens when a training step fails or a candidate misses the quality threshold? | A [Prefect flow](https://github.com/kvetinski/mlops/blob/main/module03/pipeline.py) with evaluation, artifact checks, and a [failure exercise](https://github.com/kvetinski/mlops/blob/main/module03/failure_lab.py).        |
| [04 · Inference](https://github.com/kvetinski/mlops/tree/main/module04)      | Can the service predict without a live MLflow server?                                | A packaged model and vectorizer, [FastAPI endpoints](https://github.com/kvetinski/mlops/blob/main/module04/api.py), Docker, and a separate [batch exercise](https://github.com/kvetinski/mlops/tree/main/module04/homework). |
| [05 · Monitoring](https://github.com/kvetinski/mlops/tree/main/module05)     | Which fields changed between two historical Green Taxi datasets?                     | Evidently drift checks, PostgreSQL metrics, and a Grafana dashboard.                                                                                                                                                         |
| [06 · Delivery](https://github.com/kvetinski/mlops/tree/main/module06)       | Can a batch scorer read and write the expected Parquet data in CI?                   | Regression and integration tests, a local S3 emulator, Terraform, Docker, and [GitHub Actions](https://github.com/kvetinski/mlops/actions).                                                                                  |

## How the modules fit together

- **Online inference.** Modules 2–4 use a Green Taxi model. The API loads its fitted vectorizer and model together so training and serving use the same encoding.
- **Monitoring.** Module 5 compares historical records from January 2023 and March 2024. The drift reports describe changes in the input data. Live prediction quality would also require outcomes for the served trips.
- **Batch delivery.** Module 6 tests a separate Yellow Taxi batch scorer with local S3-compatible storage. The GitHub Actions workflow is scoped to that scorer. The other modules have their own setup instructions.

## Related project

[FraudWatch](https://github.com/kvetinski/fraudwatch) applies these ideas to streaming fraud detection. Its Go ingestion service and Python workers track which model produced each decision, handle delayed labels, and recover from message redelivery. Start with the [recovery test](https://github.com/kvetinski/fraudwatch/blob/master/tests/test_scoring_recovery.py) or the [replay workflow](https://github.com/kvetinski/fraudwatch#historical-replay-and-evaluation).

[DataTalks.Club MLOps Zoomcamp](https://github.com/DataTalksClub/mlops-zoomcamp) · [NYC TLC Trip Record Data](https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page)
