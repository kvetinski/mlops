# System architecture

[Documentation](../README.md) / Architecture · [Follow an artifact](data-flow.md)

The system answers two operational questions. Can we reproduce a model's estimate for a completed Green Taxi trip? Can we score a month of Yellow Taxi trips consistently on a laptop and in a container? A third question, what we could offer at pickup, is still an [offline experiment](../experiments/pickup-time-feature-comparison.md).

## Green Taxi training and serving

```mermaid
flowchart TD
    Raw[Monthly Parquet] --> Prep[Validate and encode]
    Prep --> Tune[Hyperopt trials]
    Prep --> Flow[Prefect fixed parameters]
    Tune --> Select[Refit selected parameters]
    Select -->|Register| Registry[MLflow registry]
    Flow -->|Opt in and pass gate| Registry
    Registry -->|Version| Pack[Package model and encoder]
    Prep -->|Module 2 encoder on disk| Pack
    Pack --> Service[FastAPI process]
    Request[Completed trip] --> Service
    Service --> Minutes[Estimated minutes]
```

**Two training paths share preprocessing.** [Module 2](../../module02/README.md) tunes hyperparameters, evaluates the selected model against the March holdout and registers it. [Module 3](../../module03/README.md) runs preprocessing inside a Prefect flow with fixed model parameters. It logs the February metric and requires both `--register` and RMSE at or below 5.5 minutes to register. The threshold demonstrates control flow. It has no business validation.

**Packaging is an explicit handoff.** The [packager](../../module04/package_model.py) downloads a chosen model version and reads a separate encoder from `module02/output/dv.pkl`. The documented serving path uses a Module 2 run. A Prefect run writes its own encoder elsewhere. Check the [pairing procedure](data-flow.md#trace-a-served-model) before changing versions.

**Serving is local.** [FastAPI](../../module04/api.py) loads both files during startup. The image can keep serving during a tracking-server outage. Registration alone leaves a running process unchanged. To serve a different pair, package it and restart the process, or rebuild and replace the container.

## Independent workflows

| Workflow | Boundary | Consequence |
| --- | --- | --- |
| [Pickup comparison](../experiments/pickup-time-feature-comparison.md) | Reads Green Taxi files and fits three models in memory | The result is a report. No endpoint or registry version changes. |
| [Historical monitoring](../../module05/README.md) | Compares January 2023 with March 2024. Daily collectors write PostgreSQL tables for Grafana. | An outage in the dashboard leaves scoring available. A drift flag cannot establish an increase in model error. |
| [Yellow Taxi batch](../../module06/README.md) | Loads a pinned course model in a separate runtime and scores Parquet from disk or S3 | The job can run without Prefect, the Green Taxi registry or the API. The exploratory [linear regression](../../module01/README.md) is a separate model. |

## Limits of the local design

- The [registration lock](../../module03/reliability.py) coordinates processes sharing one host and lock directory. Distributed workers could register duplicates.
- The [integration fixture](../../module06/homework/integration_test.py) exercises loopback LocalStack. The standalone batch CLI can use the AWS SDK's configured endpoint and credentials. Keep the emulator endpoint explicit for local S3 work.
- Neither scoring path joins predictions to delayed outcomes. A pickup service would need its own request contract, evaluation criteria and monitoring. See [ADR 001](../decisions/001-prediction-time-contract.md).
