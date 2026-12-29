# ADR 001 · Separate pickup forecasts from completed-trip replay

[Documentation](../README.md) / Decisions · **Accepted** for the Green Taxi workload

## Context

The API accepts an observed destination and metered distance. They are natural inputs when reviewing a completed ride. A rider asking for an estimate at meter start has a different question. The historical files provide no evidence of which destination or distance estimate a caller would have supplied then.

## Decision

Use [`POST /v1/predict`](../../module04/README.md#api-contract) for replay and retain `POST /predict` for existing clients. Evaluate the pickup forecast separately with pickup zone, local hour and weekday. Use the completed ride to compute the label. For the broader pickup evaluation, retain labeled rides even when distance or drop-off zone is invalid.

Fit only on January. At the January and February cutoffs, exclude rides whose labels would still be unavailable. The [data contract](../governance/data-contracts.md#green-taxi-training-data) defines the exact boundaries.

## Alternatives and evidence

| Approach | Benefit | Limitation |
| --- | --- | --- |
| Report replay error as pickup performance | Uses the existing model and retrospective records | Leaks the outcome of the route choice and distance traveled. |
| Supply a proposed destination and a routing estimate | Could include useful information available before departure | Requires timestamped estimates and evidence that a real caller can supply them. Substituting the final readings would invalidate the test. |
| Measure a pickup-only model | Uses fields available at the chosen decision time | Loses information about route length and destination. |

The [paired experiment](../experiments/pickup-time-feature-comparison.md) found a 3.91-minute increase in March RMSE when switching to pickup inputs. The broader pickup benchmark is 9.23 minutes. These measurements justify keeping the two evaluations separate. Neither score sets a threshold for rider-facing use.

## When to revisit

Collect timestamped pickup requests, proposed destinations, routing estimates and eventual durations. Verify feature availability at request time and measure coverage, error by segment and missing outcomes. Agree on an acceptable error with the intended user before exposing a forecast endpoint.
