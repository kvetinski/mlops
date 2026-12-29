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

[The API](../../module04/api.py) accepts a JSON body for `POST /predict`. Both zone IDs must be positive signed 64-bit JSON integers. Distance accepts a finite JSON number in `(0, 100]` miles. Numeric strings, booleans, missing required fields and out-of-range values return HTTP 422. The API receives no timestamps and cannot check elapsed duration or partition eligibility.

```json
{"PULocationID": 161, "DOLocationID": 141, "trip_distance": 3.5}
```

The response field `duration_minutes` is a number. Its value depends on the packaged model. See the [HTTP checks](../../module04/README.md#testing) for the reference request and version-specific expectation.

## Yellow Taxi batch

The [batch scorer](../../module06/homework/batch.py) and [notebook helpers](../../src/mlops_zoomcamp/trips.py) keep rides with elapsed time from 1 through 60 minutes, using `tpep_pickup_datetime` and `tpep_dropoff_datetime`. They encode `PULocationID` and `DOLocationID` as separate integer strings, filling missing IDs with `"-1"`. The year and month select paths and label ride IDs. The scorer does not validate the pickup month against those arguments.

| Output column | Meaning |
| --- | --- |
| `ride_id` | Requested `YYYY/MM` and original DataFrame index joined with an underscore, such as `2023/01_1`. Uniqueness depends on a stable, unique input index. |
| `predicted_duration` | Model estimate in minutes for the retained row |

## Monitoring population

[Monitoring](../../module05/src/prepare_data.py) preserves rows that Green replay would exclude. For example, 101 miles triggers a quality flag in monitoring and disqualifies a replay request. The 100-mile limit is a project choice that can exclude genuine trips. `fare_amount` supports drift and quality analysis only.

## Checks for contract changes

Run `make test` for the [Green fixtures](../../module02/tests/test_contract.py), [API validation](../../module04/tests/test_validation.py), [notebook rules](../../tests/test_project.py) and [Yellow scorer tests](../../module06/homework/tests/test_batch.py). When eligibility changes, version the contract, rerun the [comparison](../experiments/pickup-time-feature-comparison.md) and report the changed population before comparing scores.
