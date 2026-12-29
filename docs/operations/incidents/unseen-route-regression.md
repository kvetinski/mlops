# A lower overall error hid worse predictions on unseen routes

[Documentation](../../README.md) / Operations · [Reproduce the drill](../runbooks/reliability.md#rehearse-recovery) · [Rollback procedure](../runbooks/model-rollback.md)

**Resolved in a local exercise on 2026-12-29 UTC.** The candidate halved overall replay RMSE yet increased error on all 20 trips on unseen routes. The operator procedure restored the original model fingerprint and all 100 baseline estimates. No customer traffic, shared registry or deployed model was involved.

## Impact and decision

Two small random forests used the same training inputs. On 40 synthetic validation trips, version 2 reduced RMSE from 2 to 0 minutes in both route groups and passed the existing promotion checks. The later synthetic cohort had a different relationship between distance and duration. The previous model's encoder defined both groups.

| Later cohort | Valid pairs | Version 1 RMSE (min) | Version 2 RMSE (min) | Change (min) |
| --- | ---: | ---: | ---: | ---: |
| Overall | 100 | 1.789 | 0.894 | −0.894 |
| Seen routes | 80 | 2.000 | 0.000 | −2.000 |
| Unseen routes | 20 | 0.000 | 2.000 | +2.000 |

The deeper forest learned 18 and 22 minutes for the longer distances. In the later fixture both took 20 minutes. The shallower model predicted 20 for both. The 80 shorter trips dominated the aggregate. With no pending or excluded labels, the unseen-route increase crossed the 0.10-minute threshold and triggered rollback. Restoring the baseline accepted higher overall error to protect that cohort.

The drill also injected five slow 200 responses and one HTTP 503 in a separate set of 100 attempts. Including baseline, candidate, recovery and a tracking-outage probe, 395 of 401 predictions met the service target. Six bad responses exceeded the allowance of four by two. These service faults were independent of the changed labels. A missing column, an incomplete month and a simulated tracking outage exercised separate failure paths before promotion.

## Timeline

The clock started at **22:06:05.986 UTC** on a local checkout based on `2f307ee` with the drill changes applied. Elapsed times come from the monotonic clock in `timeline.jsonl`. Label delivery used simulated time, with a cutoff of April 3, 2024.

| Seconds elapsed | Observation and action |
| ---: | --- |
| 1.684 | Preprocessing rejected a missing `trip_distance` column before publishing the matrices. |
| 1.728 | The March input ended one day early. The scheduled freshness check rejected it. |
| 1.768 | Restored data passed with zero missing days. |
| 7.310 | Baseline version 1 served the cohort. Its package fingerprint began `c97b32848e4e`. |
| 7.357 | The simulated tracking health probe returned 503. The packaged API returned 200. |
| 8.054 | Version 2 passed validation. |
| 12.673 | The API served version 2 with fingerprint prefix `728d2fea00b9`. |
| 17.979 | The worker counters showed six bad attempts in the fault sample. |
| 17.987 | Delayed outcomes isolated the regression to unseen routes. |
| 18.034 | The registry champion returned to version 1. The running API still reported version 2. |
| 22.793 | After repackaging and restarting, readiness, full model identity and all 100 predictions matched the baseline. |
| 22.986 | The completion log still showed a negative one-hour error budget. |

**Recovery took 4.806 seconds** from detecting the segment regression to verifying all restored predictions. The script made the decision immediately and used local artifacts. This interval excludes real label delivery, human investigation and image distribution. One run cannot establish a recovery guarantee.

## Corrective actions and evidence

| Failure mode | Change and verification |
| --- | --- |
| Incomplete input could reach model reuse | Check every month end before scheduled training or reuse. [Flow tests](../../../module03/tests/test_orchestration.py) cover leap day, failure before registration and recovery. |
| A job that never ran could disappear from the denominator | Count calendar deadlines independently of events. [Budget tests](../../../tests/test_objectives.py) cover missed, duplicated, late and manual attempts. |
| Aggregate accuracy could conceal harm | Compare paired, delivered outcomes against fixed route groups. [PostgreSQL tests](../../../tests/test_replay.py) cover changed encoder membership, mismatched predictions and conflicting labels. |
| A registry change could be mistaken for recovery | The [CI drill](../../../.github/workflows/checks.yml) verifies the old worker still serves the candidate after alias rollback, replaces it and checks the full baseline. |
| Service recovery could erase evidence of overspend | Retain completion events across restarts. [Rule tests](../../../infrastructure/observability/objectives.test.yml) cover low traffic, exact allowance, overspend, unreachable scrapes and stale inputs. |

The short drill used worker counters and completion logs for detection. The one-minute Prometheus warning was tested separately. A separate live check verified the stale-input alert fired and cleared. Keep routine releases on hold while the [budget](../runbooks/reliability.md) has no headroom. Before extending this exercise to a deployed service, establish a real label feed, independent availability checks and an operator notification path.
