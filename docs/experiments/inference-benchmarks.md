# How does concurrency affect Green Taxi inference?

[Documentation](../README.md) / Experiments · [Serve the API](../../module04/README.md#reproduce-locally) · [Load generator](../../module04/benchmark_api.py)

Increasing concurrency from 1 to 16 on the same host raised throughput by **3.9%** while p95 latency rose from **3.13 to 39.19 ms**. These measurements give little reason to increase concurrency for a latency-sensitive client on this setup.

## Recorded results

These runs predate the [bundled pipeline](../decisions/003-model-packaging.md). Remeasure the current DataFrame-based prediction path before using these numbers for capacity planning.

Each local run on 2026-10-29 used one Uvicorn worker, 10 warmup requests and 200 measured requests. The client repeatedly sent the same trip to `POST /predict` on loopback, from zone 161 to 141 with 3.5 metered miles. The saved reports do not record the model digest or host resource utilization.

| Concurrency | Requests/s | p50 ms | p95 ms | p99 ms | Failures |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 460.80 | 2.00 | 3.13 | 3.35 | 0/200 |
| 4 | 468.78 | 8.46 | 10.34 | 11.66 | 0/200 |
| 16 | 478.59 | 33.10 | 39.19 | 43.60 | 0/200 |

![Median latency grows from 2 to 33 ms as concurrency rises from 1 to 16](figures/latency_vs_concurrency.png)

The [throughput plot](figures/throughput_vs_concurrency.png) starts near 460 requests/s, which magnifies a small difference. The [failure plot](figures/error_rate_vs_concurrency.png) covers only 600 measured requests. Every run lasted less than half a second.

## What the test measures

The load generator uses a thread pool and opens a new HTTP connection for each request. The timer covers the HTTP round trip, validation, vectorization, prediction and response parsing. Latency percentiles use the nearest rank among successful requests. Throughput counts all completed requests divided by elapsed wall time, including any failed requests.

The client and server shared one host. Either could have limited throughput. The short duration and single trip make the tail estimates noisy and leave cold starts, rare routes and sustained load untested.

## Repeat the measurement

Start the [packaged service](../../module04/README.md#reproduce-locally) on port 8001. From a second terminal at the repository root, record the model URI from health and use a fresh directory for the reports.

```bash
make setup-green
mkdir -p module04/reports
reports=$(mktemp -d module04/reports/benchmark.XXXXXXXX)
curl --noproxy '*' -fsS http://127.0.0.1:8001/health -o "$reports/health.json"
for clients in 1 4 16; do
  .venvs/green/bin/python module04/benchmark_api.py \
    --requests 200 --warmup 10 --concurrency "$clients" \
    --output "$reports/c$clients.json" || break
done
.venvs/green/bin/python module04/plot_benchmarks.py --reports-dir "$reports"
```

Check that all three JSON reports exist and inspect `failed_requests` before comparing latency. The script exits nonzero on measured failures and stops early on a failed warmup. The plotting command reads whatever reports exist in that directory.

For a capacity decision, repeat sustained trials with a separate load generator, representative trip mixes and CPU and memory measurements on both machines. Record the image digest, model version, worker count and host configuration with the results.
