# Data flow and lineage

[Documentation](../README.md) / Architecture · [System overview](overview.md) · [Field rules](../governance/data-contracts.md)

## Green Taxi input to model

The default window starts in January 2023. January fits the encoder and estimator, February measures validation error, and March supplies held-out labels. [Preprocessing](../../module02/preprocess_data.py) fits the encoder on the first month and transforms the next two without learning new routes. [Prefect backfills](../../module03/README.md#backfill-a-range) slide that window by calendar month.

| Path | Where to look | What identifies the result |
| --- | --- | --- |
| Feature comparison | `module02/output/feature-comparison.json` | Split counts and hashes, feature code, environment, fixed parameters and RMSE. A rerun replaces this report. |
| Manual training | `module02/output/` | `train.pkl`, `val.pkl`, `test.pkl`, `dv.pkl` and `data_audit.json`. Preprocessing replaces these files. |
| Tuning | MLflow experiment `random-forest-hyperopt` | A parent run identifies one search. Its children record parameters, validation RMSE and the same audit digest. |
| Selected model | MLflow experiment `random-forest-best-models` | `study_id` and `source_hpo_run_id` link to the search and winning trial. The run stores `lineage/data_audit.json`, `val_rmse`, `test_rmse` and a pipeline. |
| Orchestrated training | `module03/output/<train-month>/<fingerprint>/` and MLflow experiment `taxi-training-pipeline` | The `pipeline_fingerprint` tag identifies the local partition. The run stores `lineage/manifest.json`, `val_rmse` and a pipeline. |
| Release evaluation | MLflow experiment `green-replay-evaluation` | `evaluation.json` records the compared versions, file hashes, row counts, segment RMSE, thresholds and reasons for rejection. |

[Selection](../../module02/study.py) requires a completed study for the current contract and audit. It checks the local matrices and encoder against their hashes and checks source and environment provenance. Only finished child trials with matching tags and finite nonnegative validation RMSE qualify. [Registration](../../module02/register_model.py) refits the winner and checks that it reproduces the validation score before recording holdout error.

### How the Prefect fingerprint works

The [schema 4 manifest](../../module03/pipeline.py) separates the identity of a training window from the integrity of its results.

| Field | What it establishes |
| --- | --- |
| `periods`, `files`, `model_params`, `environment` | Inputs to the fingerprint include the training, validation and test months, three Parquet hashes, three script hashes, model parameters, shared source and runtime digests, and the explicit `uv.lock` hash. |
| `outputs` | Sizes and SHA-256 hashes for the three matrices, encoder and data audit. The MLflow tag `outputs_sha256` covers this map. |
| `data_audit` | Per-split row counts and exclusions, source hashes, encoder mapping and [runtime details](../../src/mlops_zoomcamp/provenance.py). |
| `git_revision` | Checkout revision at publication when available. An unrelated commit leaves the fingerprint unchanged. |

The [partition lock](../../module03/reliability.py) covers the full attempt. A new window builds in a hidden staging directory and publishes by renaming the validated directory on the same filesystem. An interrupted staging directory can be rebuilt. A damaged published directory stops the flow.

Within the selected MLflow experiment, `partition_key` combines the model name with the fingerprint. The first attempt creates the run. A retry checks the output hashes against that run, resumes an incomplete model or reuses the ready model, and reconciles registration by fingerprint when requested. The tags `prefect_flow_run_id` and `latest_prefect_flow_run_id` identify the first and latest attempts. The local manifest and MLflow artifact share the same contents. See [recovery](../operations/runbooks/pipeline-failure.md) for ambiguous writes.

## Trace a served model

1. Keep `prediction_id` and `model` from the [replay response](../../module04/README.md#api-contract). To inspect a running instance, read `GET /v1/model`. Find the numeric URI's **source run** in MLflow using `run_id` when available. For a reused version, the newest flow can refer to an earlier source run.
2. Inspect the run's contract, parameters and audit. For a Prefect run, use the [runbook](../operations/runbooks/pipeline-failure.md) to download its manifest. For a Module 2 run, inspect the matched trial and March metric.
3. Inspect the version's `MLmodel` file. Its metadata records the contract, input hashes, feature code digest and hash of ordered encoder columns. Compare these with the audit and [replay implementation](../../src/mlops_zoomcamp/replay.py). The model contains the fitted encoder. The local preprocessing files can change independently after registration.
4. Use the numeric version from the response to reproduce a reference prediction from the same registry. For example, for version 2 in the configured model name, run the following in the Green environment.

```bash
TAXI_MODEL_VERSION=2 python module04/check_inference.py
```

5. Match the prediction to the [HTTP check](../../module04/README.md#testing). The API's `model.sha256` combines hashes of the serialized model, ordered encoder columns and replay feature code. Record the image digest separately to identify the runtime. A registry alias can move after a build.

6. Use the [runtime trace](../operations/runbooks/runtime.md#follow-a-replay-request) to connect the response to a particular HTTP attempt. The correlation ID can span retries. Compare the event's `release` with the deployment record and its `model_sha256` with the response.

## Historical monitoring

[Preparation](../../module05/src/prepare_data.py) reads the full January 2023 Green file and a separate March 2024 file. It preserves suspect rows for analysis. The aggregate Evidently report uses both files in full. Daily collectors restrict the current data to March pickup dates, leaving 57,447 of 57,457 rows.

- [Quality metrics](../../module05/src/collect_metrics.py) update `daily_data_quality` by day.
- [Feature drift](../../module05/src/collect_drift.py) updates `daily_feature_drift` by day, feature and reference period. Changing method or threshold under that same key replaces the previous measurement.
- [Grafana](../../module05/dashboards/green_taxi_monitoring.json) reads these tables. There is no prediction ID or deployed model version in this path.

### Replay quality

The [versioned schema](../../module05/sql/replay_v1.sql) isolates replay results from the original collectors. A dataset ID binds the January 2023, March 2023 and March 2024 Parquet hashes. Each replay run binds that ID to the package URI, model fingerprint and evaluation contract. A [prediction](../../module05/src/replay.py) belongs to one run and one source row. Its ride ID is the idempotency key for the same [HTTP request](../../module04/README.md#api-contract). A left join on run and ride keeps every prediction visible until the label arrives.

The [seasonal collector](../../module05/src/seasonal.py) keys PSI by dataset, day, reference, feature, method and threshold. Two models on the same files share the drift measurements. Their predictions, outcome cutoffs and error curves remain separate. Use the [runbook](../operations/runbooks/replay-quality.md) to check a model or repeat a delivery.

## Yellow Taxi batch

[Model retrieval](../../module06/scripts/fetch_model.sh) checks the [pinned digest](../../module06/homework/model.sha256). The [batch CLI](../../module06/homework/batch.py) reads the requested partition under `module04/homework/data/` by default, filters it, scores retained rows, and writes `module06/homework/output/yellow_tripdata_YYYY-MM_predictions.parquet`.

`INPUT_FILE_PATTERN` and `OUTPUT_FILE_PATTERN` can redirect the job to S3. The [shared scorer](../../src/mlops_zoomcamp/yellow_batch.py) writes [two columns](../governance/data-contracts.md#yellow-taxi-batch) and publishes `<output>.manifest.json` last. Schema version 1 records the contract and month, input and output paths, SHA-256 hashes of the input, model, scoring and trip code and output, runtime versions, row counts, output size and columns, mean minutes and population standard deviation.

Use [`--verify`](../../module06/README.md#verify-a-batch-output) before consuming the pair. A repeat run replaces both files. A matching pair can belong to an earlier run, so check the input and model hashes too.

The [cluster run](../operations/runbooks/yellow-batch.md) adds `producer.image_digest`, `producer.model_name` and `producer.model_version` to the same manifest. Join the digest to the signed image statement in the local [audit directory](../operations/runbooks/workload-security.md#trace-a-release). Match the partition and output hash to the completion event. A legacy manifest without `producer` provides no image identity.
