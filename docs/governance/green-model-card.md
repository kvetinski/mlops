# Model card for Green Taxi replay

[Documentation](../README.md) · [Data card](green-data-card.md) · [Prediction-time decision](../decisions/001-prediction-time-contract.md) · [Release runbook](../operations/runbooks/model-rollback.md)

**Intended use.** Estimate duration in minutes for a completed trip from the observed pickup zone, drop-off zone and metered distance. The [Green API](data-contracts.md#green-taxi-http-replay) implements historical replay. Using these features at pickup would leak information from the end of the ride. Exclude rider ETAs, dispatch, fares and individual driver decisions.

| Artifact | Purpose and evidence |
| --- | --- |
| Historical candidate | A random forest with 40 trees, maximum depth 15 and seed 42. The January route encoder and estimator ship together. The [selection experiment](../experiments/model-selection.md) used scikit-learn 1.6.1 and an isolated registry where this candidate was v2. |
| Deployed lab fixture | `green-ci-fixture` v1 is a separate two-tree forest trained on two synthetic trips. The reference request from zone 161 to 141 over 3.5 miles returns 12.5 minutes. The local registry, run ID and package fingerprint are specific to a build. Verify them against `build/delivery/fixture.json` and `GET /v1/model`. |

## Historical performance and gaps

The candidate ranked first by February validation RMSE across 15 trials. The untouched March 2023 evaluation used the [same eligible records](green-data-card.md) for both models. Lower RMSE is better. Values are in minutes.

| March population | Trips | One-trial baseline | Candidate |
| --- | ---: | ---: | ---: |
| All | 67,183 | 5.0665 | 5.0554 |
| Routes seen in January | 64,355 | 4.7617 | 4.7483 |
| New routes | 2,828 | 9.6866 | 9.6990 |

The overall gain hides worse error on unseen pairs. An unknown route leaves only distance active. Evaluate this segment separately even when the average improves. One seed and one holdout month give limited evidence about future performance. We have no demographic fairness evaluation, calibrated prediction intervals or evidence for trips outside the filters. The [pickup experiment](../experiments/pickup-time-feature-comparison.md) uses its own features and cohort.

## Release and recovery

The example owner `taxi-serving` reviews the input hashes, model identity and segment scores. Apply the [validation limits](../operations/runbooks/model-rollback.md#compare-and-promote), then compare the served fingerprint to the approved package. Use the [replay quality runbook](../operations/runbooks/replay-quality.md) for delayed outcomes. If a segment regresses, preserve both replay IDs and restore the previous model and image. Update this card when the prediction time, training population, feature contract or evaluation changes.

The [lab canary](../operations/runbooks/green-rollout.md) checks HTTP responses and latency. The [signed image policy](threat-model.md) verifies the build statement. Neither check evaluates trip accuracy.
