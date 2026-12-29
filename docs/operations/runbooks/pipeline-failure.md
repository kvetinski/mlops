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

Record the Prefect flow ID, first failed task, exception and whether the command included `--register`. Keep `module03/output/<flow-id>/` for diagnosis. In the MLflow experiment `taxi-training-pipeline`, match the `prefect_flow_run_id` tag. Failures before logging can leave no MLflow run.

If a run exists, set `RUN_ID` to its **MLflow run ID** and inspect that specific run.

```bash
python module03/verify_artifacts.py --run-id "$RUN_ID"
```

Check the printed status and manifest details. The inspector can print a missing-manifest message and still exit successfully.

## 2. Choose the recovery action

| Observation | Action |
| --- | --- |
| Prefect or MLflow health check fails | Restore the original server and storage path. Verify the URL and access before restarting a run. The [MLflow health task](../../../module03/pipeline.py) allows two retries after 2 and 5 seconds for connection errors, timeouts and HTTP 429, 500, 502, 503 or 504. |
| `preprocess-data` or `validate-datasets` failed | Verify the three files, schema and [eligible rows](../../governance/data-contracts.md#green-taxi-training-data). Check the five expected outputs listed below. Correct the source or setup and start a fresh run. Never fill gaps with files from a different run. |
| `capture-lineage` detected changes | Compare file hashes and the source and environment digests in `data_audit.json`. Restore the intended inputs and locked environment or record a deliberate change as a new experiment. |
| Completed with `registered_version=none` | Inspect `registration_requested`, `quality_gate_passed` and `val_rmse`. Logging only is the default. A score above 5.5 minutes skips registration. Investigate the candidate's data and error before requesting registration again. |
| The registration response was lost | Search versions under the intended model name for the run's `pipeline_fingerprint` tag. A matching version can exist even if the caller failed. Record its version and source run before considering another write. |

## 3. Verify recovery

After fixing a data or service failure, run without registration first. This creates a new output directory and MLflow run. Each invocation retrains the estimator.

```bash
python -m module03.pipeline
make live-pipeline
```

- Confirm that Prefect completed and the expected output directory contains nonempty `train.pkl`, `val.pkl`, `test.pkl`, `dv.pkl` and `data_audit.json`.
- Confirm that the new MLflow run is `FINISHED`, has a finite validation RMSE, and provides a schema 3 manifest with 11 file hashes. Inspect the audit for eligible rows in every split.
- `make live-pipeline` reads the **latest** run. If another flow finished in the meantime, use the explicit run ID from step 1 to inspect your run.

If registration was intended, the gate passed and no matching version exists, use `python -m module03.pipeline --register` once. Check `registered_version` and `created_new_version` afterwards. The [registration guard](../../../module03/reliability.py) reuses a matching fingerprint on a shared local lock directory. It cannot coordinate separate hosts. If registry state is ambiguous, stop further writes and retain the run IDs, fingerprint and registry evidence.

## Practice without training

With Prefect running, execute each case separately. The [simulation](../../../module03/failure_lab.py) creates Prefect records and never calls the MLflow registry.

| Command | Expected outcome |
| --- | --- |
| `python module03/failure_lab.py --case transient` | Attempt 1 fails, attempt 2 succeeds and the flow completes. |
| `python module03/failure_lab.py --case permanent` | A simulated missing dataset raises `FileNotFoundError` with a nonzero exit and no retry. |
| `python module03/failure_lab.py --case rejected` | RMSE 6.20 skips registration and the flow completes. |

For the lost-response and concurrent registration cases, run `.venvs/green/bin/python -m pytest -q module03/tests/test_reliability.py`. Those tests use an in-memory registry.
