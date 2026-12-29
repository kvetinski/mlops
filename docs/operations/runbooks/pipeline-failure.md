# Recover a Green Taxi training run

[Documentation](../../README.md) / Operations · [Prefect setup](../../../module03/README.md#first-time-local-setup) · [Lineage](../../architecture/data-flow.md)

Use this runbook when the Prefect flow fails, a run finishes without a registered version, or a registration request times out. **Keep the current serving package in place.** Training and registration do not update the running API.

## 1. Identify the affected run

From the repository root, activate the Green environment. These URLs assume the [local setup](../../../module03/README.md#first-time-local-setup). Use the original run's endpoints if they differ.

```bash
source .venvs/green/bin/activate
export PREFECT_API_URL=http://127.0.0.1:4200/api
export MLFLOW_TRACKING_URI=http://127.0.0.1:5000
curl -fsS "$PREFECT_API_URL/health"
curl -fsS "$MLFLOW_TRACKING_URI/health"
```

Record the Prefect flow ID, training month, model name, first failed task, exception and whether registration was requested. For a [scheduled flow](../../../module03/README.md#schedule-monthly-training) use the planned time and configured delivery lag. Check `module03/output/<train-month>/<fingerprint>/` for `manifest.json`. A hidden directory ending in `.partial` is incomplete.

In the MLflow experiment `taxi-training-pipeline`, search by `pipeline_fingerprint` and `model_name`. The first and most recent flow IDs are logged as `prefect_flow_run_id` and `latest_prefect_flow_run_id`. Early failures may leave no run. If a run exists, set `RUN_ID` to its **MLflow run ID** and inspect it.

```bash
python module03/verify_artifacts.py --run-id "$RUN_ID"
```

## 2. Choose the recovery action

| Observation | Action |
| --- | --- |
| Prefect or MLflow is unavailable | Restore the original endpoint and storage path. MLflow health checks retry connection errors, timeouts and HTTP 429, 500, 502, 503 or 504. Default delays are 2 and 5 seconds. |
| Deployment exists but Prefect never creates scheduled runs | Check the server log for scheduler errors. With Prefect 3.8.8 and SQLAlchemy 2.1.10, scheduled inserts failed even though manual runs worked. Sync with `make setup-green`, restart the server and runner in that environment, then check upcoming run times. |
| Missing data or invalid rows | Check all three source files and [eligibility rules](../../governance/data-contracts.md#green-taxi-training-data). Restore the requested months and retry. Missing partitions are permanent errors for the current attempt. |
| `input_freshness` failed | Compare each `latest_replay_date` in `data_audit.json` to its month end. Check rejected rows and the delivery lag. Restore complete inputs and verify the [planned slot and deadline](reliability.md) when retrying. |
| Process died during preprocessing | Rerun the same window. Under its lock the flow discards the stale staging directory, builds all files and publishes them together. |
| Published output fails a hash check | Stop writers. Preserve the affected directory for investigation. Compare the local manifest with MLflow and restore a known-good copy or move the damaged directory aside before rebuilding from the original inputs. The flow checks rebuilt hashes against the logged run. |
| Timed out waiting for a lock | Check for another active flow for this fingerprint or model. Let it finish, then retry. Removing a live lock file can allow two writers. |
| Training or upload stopped | Retry the same window. The flow resumes the existing run and can refit the model if the upload was incomplete. A ready model skips retraining. Multiple matching runs or models require manual reconciliation. |
| Registration returned no version | Inspect `registration_requested`, `quality_gate_passed` and `val_rmse`. The default only logs. An RMSE above 5.5 minutes blocks registration. |
| Registration timed out or the process died just after creation | Find versions with the same fingerprint under the original model name. A retry with `--register` reuses the matching ready version. If a matching version is pending or failed, inspect it before another write. |

## 3. Verify recovery

After correcting the cause, repeat the original command. For example, use the following for a January 2023 training run that requested registration. Omit `--register` for a logging-only retry. A failed backfill can repeat the whole range or just the failed months.

```bash
python -m module03.pipeline --train-month 2023-01 --register
make live-pipeline
```

- Match the printed fingerprint directory to the intended training window. A new partition contains `train.pkl`, `val.pkl`, `test.pkl`, `dv.pkl`, `data_audit.json` and `manifest.json`. Check the six input hashes and five output hashes in the schema 4 manifest.
- Confirm the source run is `FINISHED`, the validation score is finite and exactly one model is ready. A repeat of a completed registration should report `reused_model=True`, the same version and `created_new_version=False`.
- `make live-pipeline` reads the latest run by creation time. A retry can reuse an older run. Check the specific ID from step 1 in that case.
- Each attempt creates a new Prefect run. An abruptly stopped attempt may still appear active until Prefect reconciles it. Check the process and the latest attempt before intervening. The local locks only coordinate processes sharing one lock directory.

## Practice without training

With Prefect running, execute each case separately. The [simulation](../../../module03/failure_lab.py) creates Prefect records and never calls the MLflow registry.

| Command | Expected outcome |
| --- | --- |
| `python module03/failure_lab.py --case transient` | Attempt 1 fails, attempt 2 succeeds and the flow completes. |
| `python module03/failure_lab.py --case permanent` | A simulated missing dataset raises `FileNotFoundError` with a nonzero exit and no retry. |
| `python module03/failure_lab.py --case rejected` | RMSE 6.20 skips registration and the flow completes. |

For the lost-response and concurrent registration cases, run `.venvs/green/bin/python -m pytest -q module03/tests/test_reliability.py`. Those tests use an in-memory registry.

## Practice recovery with fixtures

For a full local SQLite round trip, run `.venvs/green/bin/python -m pytest -q module03/tests/test_orchestration.py`. It trains on tiny fixtures, interrupts upload and registration, then asserts one run, one logged model and one registered version.
