# Taxi data contracts

[Documentation](../README.md) / Governance · [Data flow](../architecture/data-flow.md) · [Prediction-time decision](../decisions/001-prediction-time-contract.md)

## Green Taxi training data

The `green-v1` contract applies to [Green Taxi preprocessing](../../src/mlops_zoomcamp/green_data.py) and the [feature comparison](../../module02/compare_features.py). The source is `module02/data/green_tripdata_YYYY-MM.parquet`. Module 2 uses the window below. [Prefect](../../module03/README.md#how-a-window-works) accepts any starting month. The first two months each require labels strictly before the next month begins. The third reserves the holdout and permits later labels.

| Pickup month | Role | Drop-off cutoff for labels |
| --- | --- | --- |
| January 2023 | Fit encoder and estimator | Strictly before February 1 at midnight |
| February 2023 | Validate and select | Strictly before March 1 at midnight |
| March 2023 | Holdout | Evaluate once labels have arrived |

**File checks.** Column names must be unique. Both timestamps must be timezone-naive datetimes. Both zone columns and the distance column must be real numeric types. Boolean columns fail. Extra fields do not enter the feature vectors. Missing files, incompatible schemas or any split with zero eligible replay rows stop preprocessing before fitting.

**Scheduled coverage.** Each split records the latest eligible local pickup date in `latest_replay_date`. [Scheduled training](../../module03/README.md#schedule-monthly-training) requires the last calendar day of each month. This catches missing month ends. It cannot detect gaps earlier in the month or a partially delivered final day.

**Row checks.** A rejected row can fail several rules. Each rule counts violations on the raw partition. Use `excluded_from_pickup` or `excluded_from_replay` for distinct exclusion counts.

| Required column | Labeled pickup cohort | Additional replay requirements |
| --- | --- | --- |
| `lpep_pickup_datetime` | Present and within the assigned month, including its first instant and excluding the next month's start | Same |
| `lpep_dropoff_datetime` | Present, available by the cutoff and 1 through 60 minutes after pickup, inclusive | Same |
| `PULocationID` | Positive integer representable as signed 64-bit | Same |
| `DOLocationID` | Value may be missing or invalid | Positive integer representable as signed 64-bit |
| `trip_distance` | Value may be missing or invalid | Finite miles greater than 0 and at most 100 |

Duration uses the recorded local clock difference. This assumes drop-off immediately supplies a label and leaves ingestion delays and daylight-saving adjustments unmodeled. A ride starting January 31 at 23:55 and ending February 1 at 00:05 has a valid duration but no label at the January training cutoff.

**Feature boundary.** The [pickup function](../../src/mlops_zoomcamp/features.py) uses pickup zone, hour and weekday as categories. Replay encodes the observed route as `PU_DO` and uses metered miles. The vectorizer fitted on the training month ignores unknown categories. An unseen replay route still contributes its distance.

## Green Taxi HTTP replay

[The API](../../module04/api.py) accepts up to 4,096 bytes of JSON for `POST /v1/predict` and the original `POST /predict`. Larger bodies return HTTP 413. Both zone IDs must be positive signed 64-bit JSON integers. Distance accepts a finite JSON number in `(0, 100]` miles. Numeric strings, booleans, missing required fields and out-of-range values return HTTP 422. The versioned route also rejects unknown fields and invalid UUIDs in the optional `Idempotency-Key` header. The API receives no timestamps and cannot check elapsed duration or partition eligibility.

```json
{"PULocationID": 161, "DOLocationID": 141, "trip_distance": 3.5}
```

Both routes return a finite `duration_minutes` estimate. The versioned response also includes a UUID `prediction_id` and a `model` object with the registered name, numeric version as a string, URI, format, contract, source run ID and SHA-256 fingerprint. The contract is null for legacy packages and the run ID can be null if absent from the package. See [retry semantics and examples](../../module04/README.md#api-contract).

## Yellow Taxi batch

The [batch scorer](../../module06/homework/batch.py) and [notebook helpers](../../src/mlops_zoomcamp/trips.py) keep rides with elapsed time from 1 through 60 minutes, using `tpep_pickup_datetime` and `tpep_dropoff_datetime`. They encode `PULocationID` and `DOLocationID` as separate integer strings, filling missing IDs with `"-1"`. The year and month select paths and label ride IDs. The scorer does not validate the pickup month against those arguments.

| Output column | Meaning |
| --- | --- |
| `ride_id` | String with the requested `YYYY/MM` and original DataFrame index joined by an underscore, such as `2023/01_1`. Duplicate IDs fail scoring. Keep the index stable across runs. |
| `predicted_duration` | One finite float64 estimate in minutes per retained row |

Under `yellow-duration-v1`, all four source columns are required even for an empty file. Zero input rows or zero eligible rows produce an empty table with the same two column types. The [manifest](../../module06/README.md#verify-a-batch-output) records null mean and standard deviation for both cases. Its input and excluded counts distinguish the two. Missing or unreadable inputs fail the job.

Manifest schema 1 accepts an optional `producer` object. When present it requires a pinned `image_digest`, the `model_name` of `yellow-course` and a positive string `model_version`. A release-bound verifier checks that identity against its expected release and checks the model hash even for older manifests. The [migration drill](../operations/runbooks/yellow-batch.md#check-a-contract-migration) exercises both reader generations.

## Monitoring population

[Monitoring](../../module05/src/prepare_data.py) preserves rows that Green replay would exclude. For example, 101 miles triggers a quality flag in monitoring and disqualifies a replay request. The 100-mile limit is a project choice that can exclude genuine trips. `fare_amount` supports drift and quality analysis only.

## Delayed replay outcomes

The [historical replay](../operations/runbooks/replay-quality.md) scores completed March 2023 and March 2024 trips with valid input fields, a pickup in the assigned month and both timestamps. Its model receives only the zone IDs and distance. It computes route coverage against the fitted encoder before filtering durations. The raw drift population includes trips rejected by this contract.

The ride key is UUIDv5 in the URL namespace over `green/<file SHA-256>/<zero-based physical row position>`. The [API key algorithm](../../module04/api.py) then produces a prediction ID. A reordered file has a new identity. Labels use a simulated local delivery time of drop-off plus 24 hours, inclusive at the supplied cutoff. Times are timezone-naive and ignore daylight-saving adjustments. An absent outcome is pending. An arrived duration outside 1–60 minutes is excluded and contributes no error. Pending and excluded rows remain in the coverage denominator.

## Checks for contract changes

Run `make test` for the [Green fixtures](../../module02/tests/test_contract.py), [API validation](../../module04/tests/test_validation.py), [notebook rules](../../tests/test_project.py) and [Yellow scorer tests](../../module06/homework/tests/test_batch.py). When eligibility changes, version the contract, rerun the [comparison](../experiments/pickup-time-feature-comparison.md) and report the changed population before comparing scores.
