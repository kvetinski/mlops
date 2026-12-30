# Check error budgets and respond to a regression

[Documentation](../../README.md) / Operations · [Runtime signals](runtime.md) · [Rollback drill results](../incidents/unseen-route-regression.md)

Use these local targets to decide when to pause a Green Taxi release. They assume a single API worker and the default monthly Prefect schedule. A release operator reviews the evidence and performs recovery. The Compose monitoring stack has no notification receiver or automatic rollback controller. The separate [Kubernetes rollout lab](green-rollout.md) tests automatic aborts on synthetic traffic.

## Objectives and error budgets

| Objective | What counts as good | Allowance |
| --- | --- | --- |
| Prediction service | At least 99% of eligible attempts in the trailing hour return HTTP 200 within 100 ms of server time | One slow or failed attempt per 100, rounded down. At 401 attempts the fifth bad response breaches the budget. |
| Training freshness | At least 11 of the last 12 monthly deadlines have a successful scheduled run with the expected three months and zero missing days at each month end | One missed deadline. The first of the month at 06:00 UTC is due by 12:00 UTC that day. |

The latency threshold matches a histogram boundary and makes injected delays visible on a laptop. The six-hour deadline leaves room for a same-morning retry. One miss in twelve makes a missed month visible without manufacturing daily runs. Revisit the targets with measured traffic, source delivery times and user requirements before deployment.

The [API](../../../module04/api.py) counts POST attempts to `/predict` and `/v1/predict`. It excludes 4xx, probes and unrelated routes. Each attempt has one outcome, even when a failure also takes over 100 ms. Retries count separately. Server timing includes request validation and response handling. Requests that never reach the worker and failures before logging need an independent availability probe.

The [scheduled flow](../../../module03/README.md#schedule-monthly-training) checks the last eligible pickup date in each audited month before model training, reuse or registration. For June 1 with a two-month delivery lag, the expected training month is January and the last input month is March. This check cannot detect gaps within a month. A completed evaluation that rejects the model still counts as fresh. Repeated successes for the same slot count once. Backfills, late completions and runs with a different delivery lag cannot cover a missing slot.

## Measure a window

Retain [JSON completion events](runtime.md) from API and scheduled worker stderr across restarts. From the repository root run `make setup-green`. Set `API_LOG` and `TRAINING_LOG` to local files for the same deployment. Include the whole hour and all twelve deadlines. Supply additional files as positional arguments for rotated logs. Use the deployment's `--lag-months`, which defaults to zero. Omit `--as-of` for the current UTC time.

```bash
.venvs/green/bin/python -m module05.src.objectives "$API_LOG" "$TRAINING_LOG" \
  --lag-months 2 --as-of 2026-06-01T12:00:00Z
```

The [evaluator](../../../module05/src/objectives.py) counts completions after the start of the hour through the cutoff, deduplicating identical trace and span IDs. It prints counts and missed slots. Exit zero requires both objectives to be met. Negative remaining allowance means a breach. Zero means the allowance is used up. No eligible requests gives `no_data`. Missing scheduled evidence counts as a miss, even before collection began. Check log coverage and the Prefect history before attributing misses to the pipeline. A custom cron needs a corresponding deadline calculation.

## Triage and recovery

[Start the local stack](runtime.md#start-the-local-lab) and open [Prometheus alerts](http://127.0.0.1:9090/alerts) and [Taxi operations](http://127.0.0.1:3002/d/taxi-runtime). The [rules](../../../infrastructure/observability/objectives.yml) evaluate every 15 seconds. Prometheus estimates increases between scrapes. The dashboard shows the fraction of the hourly allowance left. Use complete logs for exact counts, especially around restarts.

| Signal | First action | Evidence of recovery |
| --- | --- | --- |
| `TaxiApiUnavailable` after one minute without a healthy scrape | Check the target, listener, `/livez`, `/readyz` and a real prediction. Distinguish a scrape failure from an unavailable worker. | Healthy scrape and a successful reference request with the expected model fingerprint. |
| `TaxiPredictionBudgetExceeded` for one minute with at least 100 estimated requests | Split slow 200s from errors. Inspect a [request trace](runtime.md#follow-a-replay-request), CPU, memory and the release change. Check low traffic directly in logs. | New attempts meet the target and the rolling budget recovers as old failures leave the window. |
| `TaxiTrainingInputStale` or a missed deadline | Inspect the planned time, lag, each split's `latest_replay_date` and rejected rows. Repair truncated files and retry the [affected flow](pipeline-failure.md). The gauge only reflects the latest scheduled audit. Check missing slots separately after noon. | Zero lag on a verified run. Only an on-time completion for the original slot can prevent that miss. |
| Schema failure or MLflow health failure | Check the [data contract](../../governance/data-contracts.md#green-taxi-training-data), endpoint, retry history and failed stage. Keep the packaged API serving if healthy. | Restore the original inputs or dependency, verify the flow and check that registration did not duplicate a version. |
| Worse replay error | Compare matched labels below. Preserve both model identifiers, hashes, counts and trace IDs. | Verify the restored package and repeat the affected predictions against the previous baseline. |

At zero allowance pause discretionary changes. On a breach or confirmed model regression, preserve the timeline, repair the fault and [restore the previous version](model-rollback.md#restore-the-previous-champion) if the release is responsible. **Check the loaded version and fingerprint after replacing the worker.** An alias change alone leaves a running process unchanged. Resume routine releases when evidence is complete, the cause is addressed and budgets have headroom. Track exceptions and necessary recovery changes in the incident record.

## Compare two models

Run the [historical replay](replay-quality.md#run-a-complete-replay) for each package against the same files and database. Keep `MONITORING_DATABASE_URL` set. Use the printed replay run IDs, distinct from MLflow training IDs.

```bash
.venvs/green/bin/python -m module05.src.segment_guard \
  --previous "$PREVIOUS_REPLAY_RUN" --candidate "$CANDIDATE_REPLAY_RUN"
```

The [read-only comparison](../../../module05/src/segment_guard.py) matches March 2024 rides by day and ride ID on one dataset and contract. The previous encoder defines seen and unseen routes for both models. Predictions must pair exactly and delivered outcomes must agree. Pending labels block the comparison. Invalid durations count as excluded.

- A segment needs at least 20 valid pairs. A rise in RMSE **above 0.10 minutes** overall or in either route group yields `regression` and exit 1, even if another group is small. The tolerance follows the [release policy](../../../module02/release.py).
- With no confirmed regression, incomplete coverage yields `insufficient` and exit 2. Only `clear` exits zero. A command failure without a report requires investigation.
- The count floor is a lab safeguard. Inspect sample size, route mix and uncertainty before making a real release decision. Input drift alone cannot establish degradation. Live HTTP traffic has no label feed.

## Rehearse recovery

Run from the repository root with Linux, Python 3.12 and Make. Docker is needed for the rule tests. The [drill](../../../module05/src/incident.py) creates synthetic files, two fitted pipelines in a temporary SQLite registry and loopback Uvicorn workers on ephemeral ports. It leaves the usual model package and aliases untouched.

```bash
make test-alerts
make incident-drill
```

Keep `timeline.jsonl` and `worker.log` from the printed `build/incident.*/` directory together. Verify that `recovery_verified` matched 100 predictions and `service_window` recorded a breach. Exit zero means the drill detected the injected faults and reproduced the baseline. The [postmortem](../incidents/unseen-route-regression.md) explains why the error budget remains negative after recovery.
