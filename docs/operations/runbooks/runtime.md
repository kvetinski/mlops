# Trace a request or failed job

[Documentation](../../README.md) / Operations · [Dashboard](../../../infrastructure/observability/runtime.json) · [Live check](../../../module05/src/check_runtime.py)

Use the **Taxi operations** dashboard for current service health and job completion. For a historical comparison of trip populations and model error, use the [replay quality runbook](replay-quality.md). Live HTTP requests have no outcome feed.

## Start the local lab

Use Linux, Docker Compose, Python 3.12 and GNU Make. Run commands from the repository root. The [Compose stack](../../../infrastructure/observability/compose.yaml) uses host networking with loopback listeners. Leave port 8001 available for the API. The Grafana viewer at port 3002 needs no sign-in.

```bash
make setup-green setup-batch model
make observability-up
```

Set these variables in each workload terminal. For a deployed image, supply the immutable [release digest](batch-release.md) at launch. For local source runs, record the revision and flag uncommitted edits.

```bash
export TAXI_RELEASE="$(git rev-parse HEAD)"
if [ -n "$(git status --porcelain)" ]; then export TAXI_RELEASE="$TAXI_RELEASE-dirty"; fi
export OTEL_EXPORTER_OTLP_TRACES_ENDPOINT=http://127.0.0.1:4318/v1/traces
export TAXI_PUSHGATEWAY=http://127.0.0.1:9091
export NO_PROXY=localhost,127.0.0.1
```

With a trusted [packaged Green model](../../../module04/README.md#reproduce-locally), start the API in the first terminal. One worker keeps the in-process counters and histograms together.

```bash
.venvs/green/bin/python -m uvicorn module04.api:app --host 127.0.0.1 --port 8001 --no-access-log
```

In the second terminal, use the same local `TAXI_RELEASE` as the API and run the drill after the services are ready. The drill checks both workloads against that revision.

```bash
make live-observability
```

The drill sends a valid and an invalid request. It runs the pinned Yellow model on a temporary four-row fixture and then a missing file. Expect a failed attempt in the separate `yellow-score-drill` group. The check requires that the last success timestamp survive the failure. It prints the two Jaeger trace URLs and runs every provisioned panel query. Real job outcomes stay in separate groups.

## Follow a replay request

1. Open [Grafana](http://127.0.0.1:3002/d/taxi-runtime) and check scrape health, prediction latency, HTTP statuses, CPU and resident memory. [Prometheus targets](http://127.0.0.1:9090/targets) show collection errors. The two-minute rate panels need multiple scrapes and live traffic.
2. Capture response headers with the example below. A UUID `X-Correlation-ID` can follow one business operation across attempts. The API generates a UUID if it is absent or invalid. A valid sampled W3C `traceparent` continues the caller's trace. `X-Trace-ID` identifies the trace. The [prediction ID](../../../module04/README.md#api-contract) has separate retry semantics.
3. Find the JSON completion event on stderr by correlation ID. Open the trace at `http://127.0.0.1:16686/trace/<trace_id>` or use the **Taxi Jaeger** data source in Grafana Explore. Match `prediction_id`, `model_uri`, `model_sha256` and `release` with the client response and deployment record. Inspect the child span `predict` for model time.
4. For 413 or 422, check [request limits](../../governance/data-contracts.md#green-taxi-http-replay). For 5xx, check readiness, resource pressure and the release fingerprint before [rolling back](model-rollback.md).

```bash
curl --noproxy '*' -i http://127.0.0.1:8001/v1/predict \
  -H 'Content-Type: application/json' \
  -d '{"PULocationID":161,"DOLocationID":141,"trip_distance":3.5}'
```

## Diagnose a failed job

The [scoring CLI](../../../module06/homework/batch.py) and [Prefect flow](../../../module03/pipeline.py) write JSON completion events to stderr. Set `TAXI_CORRELATION_ID` to a UUID or `TRACEPARENT` to a sampled W3C parent when launching a child process. Pass the export variables explicitly into any container. A local launch without a release identifier reports `local`.

| Symptom | Check and action |
| --- | --- |
| `yellow-score` failed | Find the event by partition and correlation ID. Open its trace and match the release. For `read_input`, check the requested source and credentials. For `score`, check the contract and trusted model. For `write_output` or `write_manifest`, stop consumption and follow [batch recovery](../../../module06/README.md#verify-a-batch-output). |
| `yellow-verify` failed | Compare the output and manifest with the intended partition. A successful verification never resets scoring freshness. |
| `green-training` failed | Follow the trace from input validation through MLflow health, partition preparation and execution. Match the Prefect flow ID to the [pipeline recovery runbook](pipeline-failure.md). |
| Training completed but quality failed | Check the latest `accepted` value and [validation policy](model-rollback.md). A completed run can reject a model. The previous champion remains available. |
| Job is stale or missing | Check the scheduler and Pushgateway. A crash before reporting can leave a previous success visible. Inspect Prefect or the CLI exit status before retrying. |

**Job age** measures time since the last successful completion, including reuse. **Scheduled input lag** measures the largest gap to month end across the most recently audited scheduled window. The [reliability runbook](reliability.md) explains both the prediction budget panel and how to find missed training deadlines.

Pushgateway retains the latest report for each metric per job. Concurrent backfills can overwrite each other's job metrics. Use traces and logs for individual attempts. No success sample exists until the first success. Restarting the gateway clears its in-memory values.

## Collection limits and cleanup

The [instrumentation](../../../src/mlops_zoomcamp/telemetry.py) only exports traces and job metrics when their respective endpoints are set. A failed export does not change a prediction or job result. An unsampled parent can leave a trace ID in the logs without a stored trace. JSON completion events and application spans exclude raw trip fields, paths and exception messages. Existing CLI output and framework logs may still include paths or tracebacks. Keep them local.

Prometheus scrapes every five seconds and retains up to 24 hours or 256 MB in its own volume. The API metrics use bounded route and status labels. Jaeger holds up to 5,000 traces in memory. Stop Uvicorn and run `make observability-down` to remove the test services while retaining Prometheus history.
