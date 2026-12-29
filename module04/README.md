# Module 4 — Model Deployment: NYC Green Taxi Trip Duration

[Documentation](../docs/README.md) · [HTTP contract](../docs/governance/data-contracts.md#green-taxi-http-replay) · [Benchmark results](../docs/experiments/inference-benchmarks.md)

A local **FastAPI service** for replaying completed NYC Green Taxi trips. It loads a registered Random Forest and its matching `DictVectorizer` on startup and runs inside a Docker image **without requiring a live MLflow server**. See the [pickup-time experiment](../docs/experiments/pickup-time-feature-comparison.md) for a forecast using only information available when the meter starts.

The [batch exercise](#yellow-taxi-batch-exercise) uses a separate Yellow Taxi model. [Module 6](../module06/README.md) tests that scorer with local S3 storage.

## Architecture

[Training](../module02/README.md) and [Prefect](../module03/README.md) register a single [scikit-learn pipeline](../docs/decisions/003-model-packaging.md). The packager downloads one version to `module04/artifacts/bundle/`. The Docker build copies this directory, and FastAPI loads it once at startup. Each validated request becomes a one-row DataFrame. The pipeline constructs the route, encodes it with metered distance and predicts minutes.

A local checkout with only the original trusted `artifacts/model/` and `artifacts/dv.pkl` can still run the API. This legacy pair lacks the bundle's compatibility checks. An invalid bundle fails startup even if the pair exists. New packages and Docker builds require a bundled version.

## API contract

| Endpoint | When to use it |
| --- | --- |
| `GET /livez` | Check that the HTTP process responds. Returns `{"status":"ok"}` without calling the model. |
| `GET /readyz` | Check that the model has loaded. Returns `{"status":"ready"}` or HTTP 503 if unavailable. Docker uses this probe. |
| `GET /metrics` | Scrape Prometheus request counts, latency histograms and process metrics. Keep access local. |
| `GET /v1/model` | Read the loaded version, run and model fingerprint without contacting MLflow. |
| `POST /v1/predict` | Replay one completed trip. Returns minutes, a prediction ID and the same metadata as `/v1/model`. |
| `GET /health` and `POST /predict` | Existing clients can keep reading the status and model URI or the duration alone. |

Prediction responses include `X-Correlation-ID` and `X-Trace-ID`, including on validation errors. Supply the same UUID in `X-Correlation-ID` to group retries. See the [runtime runbook](../docs/operations/runbooks/runtime.md#follow-a-replay-request) for trace propagation and the dashboard.

An invalid package stops startup. In that case there is no HTTP listener to answer probes. Readiness checks in-memory state. Use the [smoke test](#testing) to exercise inference.

```bash
curl --noproxy '*' -fsS http://127.0.0.1:8001/v1/predict \
  -H 'Content-Type: application/json' \
  -d '{"PULocationID":161,"DOLocationID":141,"trip_distance":3.5}'
```

A local training run produced this response. Your version, prediction and IDs will vary.

```json
{
  "duration_minutes": 18.61610428922181,
  "prediction_id": "77c6a8e0-32c4-4715-9bce-6b58963f99ab",
  "model": {
    "name": "green-inference-check",
    "version": "1",
    "uri": "models:/green-inference-check/1",
    "format": "green-replay-v1",
    "contract": "green-v1",
    "run_id": "572726ceb70948d89e2763536151b83a",
    "sha256": "cf8e90db432da312d105192f874544061dda4eedacb9fe9da3fc56eeac198c71"
  }
}
```

**Retries.** Each request gets a fresh UUID unless you supply a UUID header such as `-H 'Idempotency-Key: 3bb7e414-d213-49c4-aa4a-e9a79a43bb4e'`. Reuse the key only for retries of one event. The same key, validated trip, model URI and fingerprint give the same prediction ID, even across workers. Changing any of them changes the ID. The service recomputes the prediction on every call and stores no retry history.

**Limits.** Send exactly the three [replay fields](../docs/governance/data-contracts.md#green-taxi-http-replay). Both routes cap request bodies at 4,096 bytes (HTTP 413). Invalid fields and malformed UUIDs return 422. The versioned route rejects extra fields. A missing model or a non-finite prediction returns 503.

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
release=$(git rev-parse HEAD)
if [ -n "$(git status --porcelain)" ]; then release="$release-dirty"; fi
docker build --build-arg "TAXI_RELEASE=$release" -f module04/Dockerfile -t taxi-duration-api:local .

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

The [HTTP tests](tests/test_api.py) cover both client contracts, probes, model identity, reference predictions, concurrent retries, validation and request size. The [offline tests](tests/test_validation.py) also exercise unavailable models and chunked bodies.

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

The CLI writes Parquet and a [verification manifest](../module06/README.md#verify-a-batch-output) to `module04/homework/output/`. For the notebook, run `make notebook-batch` and launch `.venvs/notebook-batch/bin/jupyter lab --notebook-dir=module04/homework`.

Build the homework image from the **repository root** so it can copy the shared scoring code.

```bash
docker build -f module04/homework/Dockerfile -t taxi-batch-homework:local .
```

The course base image bundles a different model from the one fetched by `make model`. Compare the manifest's `model.sha256` before comparing predictions. Use the [Module 6 image](../module06/README.md#container-packaging) to reproduce the pinned local model on S3.

## Next improvements

- Repeat the benchmark with multiple trials and CPU and memory measurements.

Keep local models, raw data and new benchmark reports in their ignored directories.
