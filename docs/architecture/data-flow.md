# Data flow and lineage

[Documentation](../README.md) / Architecture · [System overview](overview.md) · [Field rules](../governance/data-contracts.md)

## Green Taxi input to model

The three 2023 partitions have fixed roles. January fits the encoder and estimator, February measures validation error, and March supplies held-out labels. [Preprocessing](../../module02/preprocess_data.py) fits the encoder once per run, then transforms February and March without learning new routes.

| Path | Where to look | What identifies the result |
| --- | --- | --- |
| Feature comparison | `module02/output/feature-comparison.json` | Split counts and hashes, feature code, environment, fixed parameters and RMSE. A rerun replaces this report. |
| Manual training | `module02/output/` | `train.pkl`, `val.pkl`, `test.pkl`, `dv.pkl` and `data_audit.json`. Preprocessing replaces these files. |
| Selected model | MLflow experiment `random-forest-best-models` | `source_hpo_run_id` links to the winning trial. The run stores `lineage/data_audit.json`, `preprocessing/dv.pkl`, `val_rmse` and `test_rmse`. |
| Orchestrated training | `module03/output/<flow-id>/` and MLflow experiment `taxi-training-pipeline` | The `prefect_flow_run_id` tag links to local outputs. The run stores `lineage/manifest.json`, `preprocessing/dv.pkl` and `val_rmse`. |

The [selection script](../../module02/select_model.py) ranks runs across the entire tuning experiment. An older trial may reflect a different set of exclusions. Use a fresh tracking database for an isolated comparison and verify the selected trial before interpreting its score.

### How the Prefect fingerprint works

[Manifest schema 3](../../module03/pipeline.py) lists 11 files with sizes and SHA-256 hashes. These comprise three input partitions, three scripts and five generated artifacts. The embedded audit also records [shared source hashes and the runtime](../../src/mlops_zoomcamp/provenance.py), including the lockfile digest. A Git revision is recorded when available.

[Registration](../../module03/reliability.py) uses a fingerprint of the inputs, scripts, parameters and recorded environment, including the shared code digest. Different output directories and Git revisions alone do not change it. A rerun still trains and logs a new run. Reusing a version means the registry found matching inputs. Compare the output hashes separately when investigating reproducibility.

## Trace a served model

1. Read `GET /health` from the [API](../../module04/README.md#api-contract). The URI identifies the packaged model name and version. Find that version's **source run** in MLflow. For a reused version, the newest flow can refer to an earlier source run.
2. Inspect the run's contract, parameters and audit. For a Prefect run, use the [runbook](../operations/runbooks/pipeline-failure.md) to download its manifest. For a Module 2 run, inspect the matched trial and March metric.
3. Download the source run's `preprocessing/dv.pkl` to a separate location. From the root of the local build that supplied the running service, set `RUN_ENCODER` to the downloaded file path. The first two hashes should match. The third checks which encoder the next packaging command would use.

```bash
sha256sum "$RUN_ENCODER" module04/artifacts/dv.pkl module02/output/dv.pkl
```

4. If the packaged encoder differs from the source run, stop using that pair for evaluation. If only the third hash differs, the existing package can still be correct. Recover the selected version's encoder before [repackaging and testing](../../module04/README.md#reproduce-locally). The API exposes a registry URI but no encoder digest. Local files alone cannot prove what an independently built container loaded.

## Historical monitoring

[Preparation](../../module05/src/prepare_data.py) reads the full January 2023 Green file and a separate March 2024 file. It preserves suspect rows for analysis. The aggregate Evidently report uses both files in full. Daily collectors restrict the current data to March pickup dates, leaving 57,447 of 57,457 rows.

- [Quality metrics](../../module05/src/collect_metrics.py) update `daily_data_quality` by day.
- [Feature drift](../../module05/src/collect_drift.py) updates `daily_feature_drift` by day, feature and reference period. Changing method or threshold under that same key replaces the previous measurement.
- [Grafana](../../module05/dashboards/green_taxi_monitoring.json) reads these tables. There is no prediction ID or deployed model version in this path.

## Yellow Taxi batch

[Model retrieval](../../module06/scripts/fetch_model.sh) checks the [pinned digest](../../module06/homework/model.sha256). The [batch CLI](../../module06/homework/batch.py) reads the requested partition under `module04/homework/data/` by default, filters it, scores retained rows, and writes `module06/homework/output/yellow_tripdata_YYYY-MM_predictions.parquet`.

`INPUT_FILE_PATTERN` and `OUTPUT_FILE_PATTERN` can redirect the job to S3. The output key can be overwritten on rerun. For a reproducible comparison, retain the input and model digests, year, month and output key alongside the result. The output file itself contains just [two columns](../governance/data-contracts.md#yellow-taxi-batch).
