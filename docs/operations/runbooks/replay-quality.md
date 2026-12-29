# Investigate drift and replay error

[Documentation](../../README.md) / Operations · [Data contract](../../governance/data-contracts.md#delayed-replay-outcomes) · [Dashboard source](../../../module05/dashboards/green_replay_v1.json)

Use this historical replay to ask whether an input shift coincides with a change in error. The API stays stateless. The replay scores completed trips locally using the same packaged model, encoder and keyed prediction IDs. It does not sample HTTP traffic.

## Run a complete replay

From the repository root, use Python 3.12, GNU Make and Docker Compose. Supply the [January and March 2023 files](../../../module02/README.md#running-locally) in `module02/data/` and [March 2024](../../../module05/README.md#setup-and-execution) in `module05/data/`. All three use the name `green_tripdata_YYYY-MM.parquet`. Use a trusted [packaged model](../../../module04/README.md#reproduce-locally) fitted on January 2023 with March 2023 held out.

The [scorer](../../../module05/src/replay.py) checks the registered period and the training and holdout file hashes for versioned packages. For the legacy course package, confirm the training window separately. Its metadata lacks those hashes. No running MLflow server or API is needed.

```bash
docker compose -f module05/compose.yaml up -d --wait db grafana
export MONITORING_DATABASE_URL='postgresql://monitoring:local_only_password@127.0.0.1:5433/monitoring'
make replay-monitoring
```

The command computes three PSI references, scores both March files, delivers outcomes through April 3, 2024 at midnight and verifies the result. The first writer creates the [replay_v1 schema](../../../module05/sql/replay_v1.sql) alongside the course tables. Rerunning the command against the same inputs retains prediction and label identities. Keep the printed replay run ID.

Open [Green Taxi · Replay quality v1](http://127.0.0.1:3001/d/green-replay-v1) with the local Grafana account described in the [Compose file](../../../module05/compose.yaml). Select the model URI, fingerprint and dataset. The default UTC range displays March 2024 pickup dates. Select a PSI reference to change the feature panel only.

## Interpret a spike

1. Check **Outcomes** and **Sample size**. Pending means the label has yet to arrive. Excluded means the delivered duration failed the contract. The dashboard leaves a segment's error blank while labels are pending or no valid durations exist.
2. Check **Coverage**. A known route is a pickup and drop-off pair in the fitted encoder. Coverage weights each prediction equally. Inspect the unseen-route counts before interpreting a large change.
3. Compare **RMSE** and **MAE** in minutes. RMSE gives larger errors more weight. **RMSE change** subtracts the same model's March 2023 reference for the segment and day type. The reference pools squared errors across rides. Positive values mean higher error. A missing or incomplete reference leaves a gap.
4. Inspect **Drift** independently. PSI at or above 0.2 flags an input distribution for review. Compare the original January file (`jan-all`) with in-month January (`jan-matched`) and March (`mar-matched`) 2023 references. Matched references pair weekdays with weekdays and weekends with weekends. Holidays, weather and sample size can still affect the comparison. Fare provides context only.
5. If error increases persist, verify the [model identity](../../architecture/data-flow.md#trace-a-served-model), input hashes, route mix and residuals before a [release decision](model-rollback.md). PSI alone supplies no evidence of worse predictions. The [observed results](../../../module05/README.md#replay-results) illustrate why.

## Exercise delayed labels

Use a fresh database or a new model and dataset pair **before** running the complete replay. The cutoff controls label delivery only. The prediction population already contains the full two months. Run the following after starting the services and exporting the connection string above.

```bash
make setup-green setup-monitoring
.venvs/monitoring/bin/python -m module05.src.seasonal
export REPLAY_RUN_ID=$(.venvs/green/bin/python -m module05.src.replay score)
.venvs/green/bin/python -m module05.src.replay labels --run "$REPLAY_RUN_ID" --as-of 2024-04-01
```

Inspect pending outcomes at month end. Repeat the last command to check that it adds zero rows. A completed replay check should fail while labels are pending. Then advance the cutoff and run the read-only reconciliation against the same files.

```bash
.venvs/green/bin/python -m module05.src.replay labels --run "$REPLAY_RUN_ID" --as-of 2024-04-03
make live-replay
```

## Recover a failed run

| Symptom | Action |
| --- | --- |
| Missing days, labels or drift rows | Check the three raw files and the cutoff. Repeat the failed stage. Each stage commits as one transaction. Other completed stages remain available. |
| Files changed between scoring and delivery | Restore the original files or score a new snapshot. The dataset digest binds all three inputs. A new snapshot gets its own run. |
| Multiple matching models | Set `REPLAY_RUN_ID` to the full printed ID before `make live-replay`. The verifier refuses to choose between models. |
| Cutoff would move backwards | Reuse the same or a later time. To repeat the partial-delivery exercise, start an isolated database. |
| Estimates, outcomes or drift changed under an existing identity | Compare the package, file digests and code, then restore the matching inputs. The collector preserves the original PSI when rounding differs by at most `1e-12` and the flag agrees. Version incompatible semantics in a new schema and dashboard. |
| Query returns no rows | Check the Grafana time range, selected run, data source and table population. The original course dashboard uses separate tables. |

Stop the services with `docker compose -f module05/compose.yaml down` when finished. The PostgreSQL volume preserves the measurements. Keep the database and sample credentials local.
