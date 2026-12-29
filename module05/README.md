# Module 5 — Model monitoring for NYC Green Taxi

[Documentation](../docs/README.md) · [Monitoring population](../docs/governance/data-contracts.md#monitoring-population) · [Data flow](../docs/architecture/data-flow.md#historical-monitoring)

Reproducible, local monitoring of NYC Green Taxi trip data using **Evidently**, **PostgreSQL**, **Grafana**, and Docker Compose. Built as part of the DataTalksClub MLOps Zoomcamp 2025 and extended with feature-level drift diagnostics, idempotent database writes, and automated verification.

> These checks use historical taxi files. Fare amount provides context for data quality and stays out of the model inputs. For API latency, traces and job completion, use the separate [runtime dashboard and live check](../docs/operations/runbooks/runtime.md).

## Replay quality

Follow the [replay quality runbook](../docs/operations/runbooks/replay-quality.md) to run `make replay-monitoring`. The [Green scorer](src/replay.py) scores completed trips with the packaged pipeline. The [seasonal collector](src/seasonal.py) computes daily PSI in the monitoring environment. A separate [Grafana dashboard](dashboards/green_replay_v1.json) reads the [versioned PostgreSQL schema](sql/replay_v1.sql). `make live-replay` checks existing measurements without changing them.

To compare two releases on identical trips, use the [segment comparison](../docs/operations/runbooks/reliability.md#compare-two-models). The [incident drill](../docs/operations/incidents/unseen-route-regression.md) demonstrates a regression that an overall score hides.

### Replay results

The local course model `models:/nyc-green-taxi-rf/2`, fingerprint `a0ccad772c49…`, scored 54,410 March 2024 rides. **96.76%** used a route in the fitted encoder. With simulated delivery 24 hours after drop-off, 1,424 outcomes were still pending at midnight on April 1. By April 3, 53,258 outcomes had valid durations and 1,152 fell outside the [duration contract](../docs/governance/data-contracts.md#delayed-replay-outcomes).

| Segment | March 2023 labeled | March 2023 RMSE (min) | March 2024 labeled | March 2024 RMSE (min) | March 2024 MAE (min) |
| --- | ---: | ---: | ---: | ---: | ---: |
| Overall | 67,183 | 5.0497 | 53,258 | 4.8622 | 3.1582 |
| Seen route | 64,538 | 4.7586 | 51,644 | 4.6671 | 3.0395 |
| Unseen route | 2,645 | 9.7549 | 1,614 | 9.1174 | 6.9572 |

The same 57,447 March 2024 pickup records produced different numbers of drift flags as the reference changed. Each cell counts days with PSI ≥ 0.2 out of 31.

| 2023 reference | Pickup zone | Drop-off zone | Distance | Fare |
| --- | ---: | ---: | ---: | ---: |
| Full January file | 12 | 10 | 0 | 0 |
| January, matched day type | 10 | 8 | 0 | 0 |
| March, matched day type | 9 | 8 | 0 | 0 |

Both locations crossed the full January threshold on all ten weekend days. Overall RMSE exceeded the March 2023 weekend reference on **four** of them. Pooling all weekend rides, overall RMSE fell from 4.6831 to 4.6441 minutes, while unseen-route RMSE rose from 8.0896 to 8.2418. Check the error and sample size for each segment before acting on a drift flag. These are descriptive comparisons of historical trips with a legacy model. A newly packaged model can yield different results.

## Architecture

The original course workflow below remains available independently of the model package.

```text
Jan 2023 Green Taxi parquet ─> prepare_data.py ─> reference.parquet ───┐
                                                                        │
Mar 2024 Green Taxi parquet ─> prepare_data.py ─> current.parquet ──────┤
                                                                        ├─> monitor.py
                                                                        │   Evidently HTML + JSON
                                                                        │
                                                                        ├─> collect_drift.py
                                                                        │   daily PSI by feature
                                                                        │
                                                                        └─> collect_metrics.py
                                                                            daily quality metrics
                                                                                   │
                                                                                   v
                                                                              PostgreSQL
                                                                                   │
                                                                                   v
                                                                           Grafana dashboard
```

Daily collection is a batch replay over March 2024, not a continuously scheduled or streaming system.

## Datasets and baseline

| Dataset | Period | Rows |
|---|---|---:|
| Reference | January 2023 | 68,211 |
| Current | March 2024 (raw file) | 57,457 |
| Daily monitoring | March 1–31, 2024 pickup dates | 57,447 |

Ten raw-file trips have pickup dates outside March (seven in February 2024, two on 2008-12-31, one on 2024-04-01). They are preserved in `current.parquet` but excluded from March daily aggregates.

The aggregate report uses Evidently’s default drift methods. The daily collector uses PSI for pickup and drop-off IDs (categorical), trip distance and fare amount (numerical). A PSI of **0.2** flags a feature for investigation. Measuring accuracy requires observed trip durations. The project also tracks negative fares and trips over 100 miles as data-quality indicators.

## Course workflow files

```text
module05/
├── README.md
├── compose.yaml
├── config/
│   ├── grafana_datasources.yaml
│   └── grafana_dashboards.yaml
├── dashboards/
│   └── green_taxi_monitoring.json
├── src/
│   ├── prepare_data.py
│   ├── monitor.py
│   ├── collect_metrics.py
│   ├── collect_drift.py
│   ├── check_runtime.py
│   └── check_monitoring.py
├── tests/
│   ├── test_drift.py
│   └── test_monitoring_checks.py
├── run_checks.sh
├── data/                 # local inputs and prepared datasets
└── reports/              # archived HTML and JSON from the original run
```

## Setup and execution

**Prerequisites:** Python 3.12, Docker with Compose, and the existing Jan 2023 Green Taxi parquet from Module 2.

1. Place March 2024 Green Taxi parquet at `module05/data/green_tripdata_2024-03.parquet` (available from the NYC TLC public trip-data source). The January 2023 file is `module02/data/green_tripdata_2023-01.parquet`.
2. From the repository root, prepare the isolated monitoring environment. The lock pins Evidently 0.7.23. New reports go into the ignored `module05/reports/local/` directory to preserve the original snapshots.

```bash
make setup-monitoring
.venvs/monitoring/bin/python module05/src/prepare_data.py
.venvs/monitoring/bin/python module05/src/monitor.py
xdg-open module05/reports/local/data_drift.html

docker compose -f module05/compose.yaml up -d
export MONITORING_DATABASE_URL='postgresql://monitoring:local_only_password@127.0.0.1:5433/monitoring'
.venvs/monitoring/bin/python module05/src/collect_metrics.py
.venvs/monitoring/bin/python module05/src/collect_drift.py
```

The sample password is **for local development only**. Use secrets/environment management for actual deployments, not committed credentials. The collector uses `ON CONFLICT ... DO UPDATE` on its day/feature/reference key to avoid duplicate records on rerun.

### Grafana

- Local UI: `http://127.0.0.1:3001`; datasource: `Monitoring PostgreSQL`.
- Dashboard is file-provisioned via `config/grafana_dashboards.yaml` and `dashboards/green_taxi_monitoring.json`.
- Set the time range to **March 1 through April 1, 2024** to see the historical data.
- Panels: daily median fare, negative-fare percentage, daily median distance, feature PSI, and number of drifted features.
- After UI edits, export **classic dashboard JSON** back into the repository: the provisioning system does not write edits into source files.

## Verified results (March 2024)

### Quality metrics

- Raw rows: **57,457**, rows with March pickup dates: **57,447** across **31 days**.
- Current vs reference median fare: **$13.50 vs $13.50**.
- Maximum of daily median fares: **$14.20 on March 3, 2024**.
- Reference vs current trips over 100 miles: **37 vs 20** (raw dataset counts).
- Reference vs current negative fares: **176 vs 196** (raw dataset counts).

### Evidently drift (daily PSI; baseline is all January 2023)

| Feature | Mean PSI | Maximum PSI | Days PSI ≥ 0.2 |
|---|---:|---:|---:|
| `PULocationID` | 0.2162 | 0.4096 | 12 / 31 |
| `DOLocationID` | 0.1924 | 0.2911 | 10 / 31 |
| `trip_distance` | 0.0245 | 0.0380 | 0 / 31 |
| `fare_amount` | 0.0122 | 0.0314 | 0 / 31 |

Total persisted: **124 feature/day measurements** across **31 days**.

### Weekday and weekend analysis

| Feature | Weekday mean PSI (21 days) | Weekend mean PSI (10 days) | Weekday drift | Weekend drift |
|---|---:|---:|---:|---:|
| `PULocationID` | 0.1540 | 0.3466 | 2 / 21 | 10 / 10 |
| `DOLocationID` | 0.1621 | 0.2559 | 0 / 21 | 10 / 10 |

Every weekend day triggered drift for both location features against the mixed-day baseline. The [matched-day analysis](#replay-results) checks how the flags change when each day is compared with weekdays or weekends separately.

## Tests and verification

The tests validate day/feature completeness, source-count consistency, uniqueness, threshold/flag agreement, and failure on corrupted data. The database verification is read-only.

```bash
make setup-monitoring
bash module05/run_checks.sh
```

After populating the database, include the live read-only check.

```bash
export MONITORING_DATABASE_URL='postgresql://monitoring:local_only_password@127.0.0.1:5433/monitoring'
make live-monitoring
```

The read-only check expects March 2024, **31 days of data quality**, **57,447 trips**, and **124 PSI metrics**. If data or parameters are deliberately changed, update the expected values and record the new experiment version instead of silently changing historic results.

## Course homework

The 2025 Module 5 exercises were completed through dataset inspection (Q1), the median-fare metric in Evidently (Q2), maximum daily median fare (Q3), and the exported Grafana dashboard (Q4). See the official [course homework](https://github.com/DataTalksClub/mlops-zoomcamp/blob/main/cohorts/2025/05-monitoring/homework.md).
