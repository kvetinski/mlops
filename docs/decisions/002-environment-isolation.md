# ADR 002 · Isolate runtimes under one dependency lock

[Documentation](../README.md) / Decisions · **Accepted** for Python 3.12

## Context

The Green Taxi estimator was trained with scikit-learn 1.6.1. The supplied Yellow Taxi batch artifact uses 1.5.0. Installing the second version into the training environment changes how the first artifact is loaded. The monitoring stack also brings a separate set of dependencies.

## Decision

Define dependency groups and incompatible combinations in [pyproject.toml](../../pyproject.toml). Commit the resolved versions together in [uv.lock](../../uv.lock). The [Makefile](../../Makefile) synchronizes each workload into its own virtual environment with `uv sync --locked`.

| Boundary | Runtime choice | Why |
| --- | --- | --- |
| Green training and API | `green` includes `api`. The [service image](../../module04/Dockerfile) installs only `api`. | Keep training and serving on scikit-learn 1.6.1 without installing Prefect in the serving image. |
| Yellow batch | `batch` pins 1.5.0 and includes boto3 in the [image](../../module06/Dockerfile.batch). | Reproduce the supplied model and exercise S3 I/O inside the container. |
| Monitoring | `monitoring` includes Evidently and the PostgreSQL driver. | Run drift analysis independently of the model runtimes. |
| Local platform | The [tracking image](../../infrastructure/platform/Dockerfile) installs only `platform` with MLflow, psycopg and boto3. | Keep server dependencies inside the lab while reusing the project lock. |

The Yellow Taxi baseline notebook fits a new learner in `notebook-green`. The batch notebook loads a saved model in `notebook-batch`. The artifact being loaded determines compatibility.

## Trade-offs

One shared environment cannot satisfy both exact estimator versions. Independent lockfiles would let workloads upgrade separately but would require coordinating changes to shared packages across several manifests. One lock and separate installs use more local disk than a single environment and can make one dependency update affect multiple workloads.

A lock records the dependency resolution. It cannot verify model bytes, column order or numerical equivalence. Keep [artifact verification](../../module06/scripts/fetch_model.sh) and model regression tests alongside [dependency checks](../../CONTRIBUTING.md#change-a-dependency).

## When to revisit

Consider independent projects if release schedules or Python versions diverge. Consider merging runtimes only after retraining or migrating the affected artifact and comparing its predictions on the same inputs, including unseen categories.
