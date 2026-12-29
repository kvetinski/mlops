# Module 4 — Model Deployment: NYC Green Taxi Trip Duration

A locally deployable **FastAPI inference service** for predicting NYC green taxi trip duration. The service serves a Random Forest model trained and registered in Modules 2–3, loads a matching `DictVectorizer` on startup, and runs inside a Docker image **without requiring a live MLflow server**.

The [batch exercise](#yellow-taxi-batch-exercise) uses a separate Yellow Taxi model. [Module 6](../module06/README.md) tests that scorer with local S3 storage.

## Status

| Component                                 | Status                                                 |
| ----------------------------------------- | ------------------------------------------------------ |
| Load registered model and encode raw trip | Verified locally                                       |
| Package model and fitted vectorizer       | Completed; offline inference verified                  |
| FastAPI `/health` and `/predict`          | Implemented; smoke test passed                         |
| Docker image (single Uvicorn worker)      | Built and smoke-tested on Ubuntu using host networking |
| Benchmark runs at concurrency 1, 4, 16    | Completed; plots shown below                           |
| API integration test suite                | 12 HTTP tests passed against the local image           |
| Official course batch deployment exercise | [Notebook and CLI](homework)                           |

## Architecture

```text
                 BUILD / PACKAGING (requires MLflow)

    MLflow Model Registry                 Training artifacts
    nyc-green-taxi-rf / 2                 module02/output/dv.pkl
              |                                    |
              v                                    v
         module04/artifacts/model/     module04/artifacts/dv.pkl
                        \                 /
                         \               /
                          Docker image
                               |
                 RUNTIME (no MLflow server)
                               |
 Client --> POST /predict --> FastAPI --> feature engineering
                                      --> DictVectorizer.transform()
                                      --> RandomForest.predict()
                                      --> JSON duration_minutes

                   GET /health --> readiness response
```

At runtime, the model and vectorizer are loaded **once at application startup**, not once per request. The Docker image includes the MLflow Python package for local model deserialization, but does not need network access to the MLflow tracking server.

## Model and features

| Property                     | Value                                                                      |
| ---------------------------- | -------------------------------------------------------------------------- |
| Problem                      | Regression: trip duration in minutes                                       |
| Dataset                      | NYC Green Taxi, January–March 2023                                         |
| Training / validation / test | January / February / March 2023                                            |
| Estimator                    | `RandomForestRegressor`                                                    |
| MLflow registry reference    | `models:/nyc-green-taxi-rf/2`                                              |
| Feature encoder              | `DictVectorizer`                                                           |
| Input fields                 | `PULocationID`, `DOLocationID`, `trip_distance`                            |
| Encoded features             | **5,702** (5,701 observed route categories + 1 numerical distance feature) |
| Validation RMSE              | **5.3354 min** (previous model-selection result)                           |
| Test RMSE                    | **5.5674 min** (previous Module 2 evaluation)                              |

Feature engineering combines pickup and dropoff IDs into a categorical route identifier:

```python
features = {
    "PU_DO": f"{trip['PULocationID']}_{trip['DOLocationID']}",
    "trip_distance": trip["trip_distance"],
}
X = vectorizer.transform([features])
result = model.predict(X)[0]
```

**Compatibility requirement:** the model and vectorizer must come from the same training configuration. Matching 5,702 dimensions is a necessary check, but **not proof** that column meanings or feature order match. The most robust future improvement is to log the preprocessing transformer together with the estimator as one versioned inference pipeline.

## Repository layout

```text
module04/
├── api.py                         # FastAPI application
├── check_inference.py             # One-off prediction via MLflow registry
├── package_model.py               # Copy registered model + vectorizer locally
├── Dockerfile                     # Uses the root .dockerignore and uv.lock
├── homework/                      # Yellow Taxi batch scorer
├── smoke_test.py                   # HTTP smoke check
├── benchmark_api.py               # HTTP load generator; JSON reports
├── plot_benchmarks.py             # Plot latency, throughput, failure rate
├── tests/
│   └── test_api.py                # HTTP integration tests
├── docs/benchmark_plots/         # Benchmark figures committed to Git
│   ├── latency_vs_concurrency.png
│   ├── throughput_vs_concurrency.png
│   └── error_rate_vs_concurrency.png
└── artifacts/                     # Local model assets; ignored by Git
    ├── model/
    └── dv.pkl
```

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

Approximate response for the tested artifacts:

```json
{"duration_minutes": 18.61}
```

Location IDs must be positive integers. Distance must be finite and positive. Invalid requests return HTTP 422. A duration estimate using actual metered distance is suitable for historical replay. A pickup-time service would need a distance estimate available before the trip.

## Reproduce locally

Run from the repository root. Complete [Module 2](../module02/README.md) first.

### 1. Package the model (one-time step)

With the MLflow server available at `http://127.0.0.1:5000` and the original `module02/output/dv.pkl` present:

```bash
make setup-green
source .venvs/green/bin/activate
# Use the version assigned by your registry. The original experiment used 2.
export TAXI_MODEL_VERSION=2
python module04/package_model.py
```

This downloads the selected registered model, copies the fitted vectorizer, and verifies feature dimensions. **Only load the pickle and serialized model from trusted sources.**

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

In a second terminal:

```bash
python module04/smoke_test.py
```

The host example changes the application port and disables the image’s port 8000 health check. Use `make live-api` to test port 8001. Add `--network host` to the build command if the Docker bridge cannot resolve package hosts.

**Networking note:** the initial Docker bridge deployment exposed `127.0.0.1:8001:8000`, but host-to-container requests timed out while the internal Docker health check returned HTTP 200. Using `--network host` fixed connectivity and the smoke test passed. This is a **development-specific workaround**, not evidence that the underlying Docker/VPN routing issue is resolved. Host networking also reduces network isolation; investigate bridge networking before production deployment.

On a working bridge network, the ordinary alternative is:

```bash
docker run --rm --name taxi-duration \
  -p 127.0.0.1:8001:8000 taxi-duration-api:local
```

The image runs a single Uvicorn worker by default and uses a non-root user.

## Testing

Smoke test (verified with host networking):

```bash
python module04/smoke_test.py
```

The test checks `GET /health`, a known prediction (~18.61 min), and rejection of a negative distance (HTTP 422).

Run the integration tests against the live service.

```bash
TAXI_API_URL=http://127.0.0.1:8001 make live-api
```

All 12 cases passed locally with the packaged version 2 model. They cover health metadata, the reference prediction, repeatability, invalid and missing fields, and 24 concurrent requests. The recorded prediction is specific to the original model.

## HTTP performance benchmark

Three local runs used **200 measured requests each**, with 10 warmup requests by default, at concurrency levels **1, 4, and 16**. The same example trip was submitted repeatedly. The benchmark uses a Python thread pool and opens a new HTTP connection per request; results include network, HTTP handling, validation, vectorization, and model prediction.

Run and reproduce the reports:

```bash
python module04/benchmark_api.py --requests 200 --concurrency 1  --output module04/reports/c1.json
python module04/benchmark_api.py --requests 200 --concurrency 4  --output module04/reports/c4.json
python module04/benchmark_api.py --requests 200 --concurrency 16 --output module04/reports/c16.json
python module04/plot_benchmarks.py
```

### Observed results

The table and plots show the original measurements from the local JSON reports, rounded to two decimal places.

| Concurrency | Throughput (requests/s) | p50 (ms) | p95 (ms) | p99 (ms) | HTTP failures |
| ----------: | ----------------------: | -------: | -------: | -------: | ------------: |
| 1 | 460.80 | 2.00 | 3.13 | 3.35 | 0% |
| 4 | 468.78 | 8.46 | 10.34 | 11.66 | 0% |
| 16 | 478.59 | 33.10 | 39.19 | 43.60 | 0% |

![HTTP latency percentiles vs concurrency](docs/benchmark_plots/latency_vs_concurrency.png)

![HTTP throughput vs concurrency](docs/benchmark_plots/throughput_vs_concurrency.png)

![HTTP failure rate vs concurrency](docs/benchmark_plots/error_rate_vs_concurrency.png)

### Interpretation

- **Throughput was nearly flat:** increasing concurrency from 1 to 16 improved measured throughput by only about **4%** (~461 → ~479 requests/s).
- **Latency increased sharply:** p50 rose from about **2 ms to 33 ms**, while p99 rose from about **3–4 ms to 44 ms**. The service handled more outstanding requests without a corresponding increase in processing capacity.
- **No failures were observed** in these short runs. That does not establish availability under long-duration load, resource exhaustion, or higher concurrency.
- The throughput chart's vertical axis starts near **460**, rather than zero, making the small relative gain look larger visually.

These observations are **consistent with an early throughput bottleneck or load-generator limit**; the plots alone do not prove CPU saturation or identify the bottleneck. Collect container CPU/memory metrics, repeat trials with more requests, compare connection reuse and a stronger load generator, and profile preprocessing versus prediction before drawing capacity conclusions.

### Benchmark limitations

- Single local machine and one Uvicorn worker, with no independent load-generator host.
- Only 200 requests per concurrency level; particularly noisy for p99 estimates.
- One repeated route and distance, so no distribution of real-world inputs.
- Percentiles are computed from **successful HTTP requests only**; failure rate is reported separately.
- The benchmark throughput is **all completed requests / wall-clock duration**, rather than successful-only throughput.
- No sustained soak test, memory-leak analysis, or cold-start measurement.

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

- Bundle the encoder and estimator in one versioned model and verify their compatibility.
- Repeat the benchmark with multiple trials and CPU and memory measurements.
- Add request metrics, tracing and readiness checks.

Keep local models, raw data and new benchmark reports in their ignored directories. The three historical plots live under `docs/benchmark_plots/`.
