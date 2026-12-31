# MLOps for NYC taxi trip duration

[Quick start](#quick-start) · [Architecture](docs/architecture/overview.md) · [Results](#measured-results) · [Documentation](docs/README.md) · [Six modules](docs/README.md#implementation-guides) · [Contributing](CONTRIBUTING.md)

This project trains, serves and monitors taxi duration models locally. **Green Taxi** serves predictions for completed trips through FastAPI. **Yellow Taxi** scores monthly Parquet files with a pinned model and writes a manifest so consumers can verify the output.

**Why replay completed trips?** The Green API needs the final drop-off zone and metered distance. On the same 67,183 rides in March 2023, root mean squared error (RMSE) was **5.05 minutes** with those inputs and **8.96 minutes** using only pickup zone, hour and weekday. The [pickup experiment](docs/experiments/pickup-time-feature-comparison.md) explains why the broader pickup benchmark is 9.23 minutes.

## Quick start

From the root of a Git checkout on Linux, use GNU Make and Python 3.12 with `venv`. Setup downloads [locked dependencies](docs/decisions/002-environment-isolation.md). The checks use fixtures and need no taxi files, model downloads, Docker or cloud credentials.

```bash
make setup
UV_OFFLINE=1 make check
```

### Try a model rollback

```bash
make incident-drill
```

The [drill](module05/src/incident.py) trains two models on synthetic trips, starts a local API and promotes a candidate that improves overall error but performs worse on unseen routes. It uses a temporary MLflow registry and loopback ports.

Look for `segment_regression`, `alias_rolled_back` and `recovery_verified` in the terminal. The drill checks all 100 original predictions after replacing the worker. The [postmortem](docs/operations/incidents/unseen-route-regression.md) explains why changing the registry alias alone leaves the candidate serving traffic.

To try real trip data, download the [three Green Taxi files](module02/README.md#running-locally) and run `make compare-features`. The experiment writes `module02/output/feature-comparison.json` without changing the registry.

## Follow a workload

| Workload | Implementation | What to inspect |
| --- | --- | --- |
| Green Taxi | [Tune and register](module02/README.md) or [schedule with Prefect](module03/README.md) → [package and serve](module04/README.md) → [monitor replay](module05/README.md) | [Trace a prediction](docs/architecture/data-flow.md#trace-a-served-model) to its model, training run and input files. |
| Yellow Taxi | [Score and verify a partition](module06/README.md#verify-a-batch-output) → [test on local S3](module06/README.md#localstack-s3-integration) → [release the image](docs/operations/runbooks/batch-release.md) | [Check the manifest](docs/architecture/data-flow.md#yellow-taxi-batch) against the intended input, model and output. |

Both workloads use the [shared Python package](src/mlops_zoomcamp) and one [deployment contract](docs/operations/workload-onboarding.md). In the optional [Kubernetes lab](docs/operations/runbooks/local-platform.md), you can [roll out Green with Argo CD](docs/operations/runbooks/green-rollout.md) and [replay a Yellow partition](docs/operations/runbooks/yellow-batch.md) on the same node.

## Measured results

- **Model quality.** Tuning reduced overall March 2023 RMSE by 0.011 minutes, but RMSE rose by 0.012 minutes for the [2,828 trips on unseen routes](docs/experiments/model-selection.md).
- **Monitoring.** Both location features drifted against the January 2023 baseline on all ten weekend days in March 2024. Error exceeded the [weekend reference](module05/README.md#replay-results) on four.
- **Batch consistency.** Two March 2023 runs produced identical files for [3,316,216 predictions](module06/README.md#quality-and-regression-testing).
- **Recovery.** In local fault drills, Green served 100 correct predictions [12 seconds after canary rejection](docs/experiments/platform-recovery.md#release-timing). Two isolated [tracker restores](docs/experiments/platform-recovery.md#recovery-results) each took about 45 seconds on a warm cluster.

## Background

The six modules build on [DataTalks.Club MLOps Zoomcamp](https://github.com/DataTalksClub/mlops-zoomcamp) and [NYC TLC trip records](https://www.nyc.gov/site/tlc/about/tlc-trip-record-data.page). The [Yellow Taxi baseline notebook](module01/README.md) fits a separate model.

Related project · [FraudWatch](https://github.com/kvetinski/fraudwatch) explores [historical replay](https://github.com/kvetinski/fraudwatch#historical-replay-and-evaluation) and [recovery after message redelivery](https://github.com/kvetinski/fraudwatch/blob/master/tests/test_scoring_recovery.py) for streaming fraud detection.

## License

The [MIT License](LICENSE) covers the original code and documentation in this repository.

Third-party code, MLOps Zoomcamp course materials, NYC TLC trip records, and the [pretrained Yellow Taxi model](module06/scripts/fetch_model.sh) remain subject to their respective terms.
