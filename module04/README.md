# Module 4 — Model Deployment: NYC Green Taxi Trip Duration

[Documentation](../docs/README.md) · [HTTP contract](../docs/governance/data-contracts.md#green-taxi-http-replay) · [Benchmark results](../docs/experiments/inference-benchmarks.md)

A local **FastAPI service** for replaying completed NYC Green Taxi trips. It loads a registered Random Forest and its matching `DictVectorizer` on startup and runs inside a Docker image **without requiring a live MLflow server**. See the [pickup-time experiment](../docs/experiments/pickup-time-feature-comparison.md) for a forecast using only information available when the meter starts.

The [batch exercise](#yellow-taxi-batch-exercise) uses a separate Yellow Taxi model. [Module 6](../module06/README.md) tests that scorer with local S3 storage.

## Status

| Component                                 | Status                                                 |
| ----------------------------------------- | ------------------------------------------------------ |
| Load registered model and encode raw trip | Verified locally                                       |
| Package model and fitted vectorizer       | Verified without a live tracking server                  |
| FastAPI `/health` and `/predict`          | Implemented; smoke test passed                         |
| Docker image (single Uvicorn worker)      | Built and smoke-tested on Ubuntu using host networking |
| Benchmark runs at concurrency 1, 4, 16    | [Recorded results](../docs/experiments/inference-benchmarks.md)                           |
| API integration test suite                | 13 HTTP tests passed against the retrained model in Uvicorn |
| Official course batch deployment exercise | [Notebook and CLI](homework)                           |

## Architecture

[Training](../module02/README.md) and [Prefect](../module03/README.md) register a single [scikit-learn pipeline](../docs/decisions/003-model-packaging.md). The packager downloads one version to `module04/artifacts/bundle/`. The Docker build copies this directory, and FastAPI loads it once at startup. Each validated request becomes a one-row DataFrame. The pipeline constructs the route, encodes it with metered distance and predicts minutes.

A local checkout with only the original trusted `artifacts/model/` and `artifacts/dv.pkl` can still run the API. This legacy pair lacks the bundle's compatibility checks. An invalid bundle fails startup even if the pair exists. New packages and Docker builds require a bundled version.

## API contract

### `GET /health`

Returns HTTP 200 when the application has completed startup and is serving requests:

```json
{"status": "ok", "model": "models:/nyc-green-taxi-rf/2"}
```

The `model` field comes from `registered_model_meta` in the local model package. The API does not contact the registry at runtime.

### `POST /predict`

Example:

```bash
curl --noproxy '*' -X POST http://127.0.0.1:8001/predict \
  -H 'Content-Type: application/json' \
  -d '{"PULocationID":161,"DOLocationID":141,"trip_distance":3.5}'
```

Example response for the 15-trial replay candidate

```json
{"duration_minutes": 18.56}
```

Use positive signed 64-bit integer location IDs and a finite numeric distance in miles, strictly above zero and at most 100. Booleans, numeric strings, missing fields and values outside these bounds return HTTP 422.

## Reproduce locally

Start at the repository root. Register a version using [Module 2](../module02/README.md#tune-and-register) or [Module 3](../module03/README.md). Use the same tracking URI and model name. Keep MLflow running for packaging.

### 1. Package one version

For a [configured champion](../docs/operations/runbooks/model-rollback.md), run the following. To pin a version, replace the `unset` line with, for example, `export TAXI_MODEL_VERSION=2`.

```bash
source .venvs/green/bin/activate
unset TAXI_MODEL_VERSION
python module04/check_inference.py
python module04/package_model.py
```

Check the printed version and reference prediction from both commands. They each resolve the alias independently. The packager validates the staged pipeline before replacing the local bundle. No training directory is required. **Only load artifacts from trusted sources.**

### 2. Start the API without MLflow

Stop the MLflow server to verify runtime independence:

```bash
uvicorn module04.api:app --host 127.0.0.1 --port 8001
```

Open `http://127.0.0.1:8001/docs` for interactive API documentation.

### 3. Docker deployment

```bash
docker build -f module04/Dockerfile -t taxi-duration-api:local .

# Verified development workaround for this Ubuntu/VPN network setup:
docker run --rm --name taxi-duration-host --network host --no-healthcheck \
  taxi-duration-api:local \
  python -m uvicorn module04.api:app \
    --host 127.0.0.1 --port 8001
```

In a second terminal, run the [HTTP checks](#testing).

The host example changes the application port and disables the image’s port 8000 health check. Use `make live-api` to test port 8001. Add `--network host` to the build command if the Docker bridge cannot resolve package hosts.

**Networking note:** the initial Docker bridge deployment exposed `127.0.0.1:8001:8000`, but host-to-container requests timed out while the internal Docker health check returned HTTP 200. Using `--network host` fixed connectivity and the smoke test passed. This is a **development-specific workaround**, not evidence that the underlying Docker/VPN routing issue is resolved. Host networking also reduces network isolation; investigate bridge networking before production deployment.

On a working bridge network, the ordinary alternative is:

```bash
docker run --rm --name taxi-duration \
  -p 127.0.0.1:8001:8000 taxi-duration-api:local
```

The image runs a single Uvicorn worker by default and uses a non-root user.

## Testing

Set the expected value from `check_inference.py` before testing the service. The fresh `green-v1` tuning run returned 18.56 minutes. The default for the original v2 model is 18.61.

```bash
export TAXI_EXPECTED_MINUTES=18.56
python module04/smoke_test.py --expected "$TAXI_EXPECTED_MINUTES"
TAXI_API_URL=http://127.0.0.1:8001 make live-api
```

The 13 cases cover health metadata, the reference prediction, repeatability, invalid and missing fields, and 24 concurrent requests.

## HTTP performance benchmark

The [benchmark report](../docs/experiments/inference-benchmarks.md) covers the request mix, latency percentiles, throughput, plots and reproduction commands. The recorded runs used one worker on one host and predate the bundled pipeline.

## Yellow Taxi batch exercise

The [notebook](homework/batch_scoring.ipynb) and [CLI](homework/score.py) use a course model trained with scikit-learn 1.5.0. From the repository root, verify the model before loading it and download the March 2023 file if needed.

```bash
make setup-batch model
mkdir -p module04/homework/data
curl -fL -o module04/homework/data/yellow_tripdata_2023-03.parquet \
  https://d37ci6vzurychx.cloudfront.net/trip-data/yellow_tripdata_2023-03.parquet
.venvs/batch/bin/python module04/homework/score.py 2023 3
```

The CLI writes to `module04/homework/output/`. For the notebook, run `make notebook-batch` and launch `.venvs/notebook-batch/bin/jupyter lab --notebook-dir=module04/homework`. The homework Dockerfile is the separate course exercise with a prebuilt model. Use [Module 6](../module06/README.md) for the Python 3.12 image tested against S3.

## Next improvements

- Repeat the benchmark with multiple trials and CPU and memory measurements.
- Add request metrics, tracing and readiness checks.

Keep local models, raw data and new benchmark reports in their ignored directories.
