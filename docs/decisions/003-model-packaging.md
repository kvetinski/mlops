# ADR 003 · Register a complete replay pipeline

[Documentation](../README.md) / Decisions · **Accepted** for Green Taxi replay

## Context

The original deployment copied a forest from MLflow and a fitted encoder from the latest local preprocessing run. Reprocessing replaced the encoder. Two encoders can have the same width and assign different routes to the same column. A dimension check alone could allow a plausible prediction for the wrong route.

## Decision

Register one [scikit-learn pipeline](../../src/mlops_zoomcamp/replay.py) per version. Both training paths use the [same MLflow logger](../../src/mlops_zoomcamp/registry.py). The pipeline builds a route key from two location IDs, applies its fitted `DictVectorizer` and scores the resulting sparse matrix with a forest.

The `green-replay-v1` format carries the `green-v1` [data contract](../governance/data-contracts.md), input file hashes, feature code, pinned model dependencies and an MLflow signature. A batch contains two required `long` columns, `PULocationID` and `DOLocationID`, and a required `double`, `trip_distance`. The output is one float64 value in minutes per row. The saved example uses zones 161 and 141 and 3.5 miles. HTTP validation enforces the field bounds.

The packager resolves a numeric version once. It checks the signature, presence of the example, feature code hash, ordered encoder vocabulary and estimator width, then scores the reference trip. Startup repeats those checks locally. Only load trusted packages. These checks detect accidental incompatibility and do not authenticate the source.

## Consequences

- Retraining can replace local matrices without affecting a packaged model. A registry outage can block a new package while the running API continues scoring.
- The serving process may have already imported feature code when MLflow loads the model. A change to `features.py` or `replay.py` requires a compatible checkout or a new model. Keep the last working image for [rollback](../operations/runbooks/model-rollback.md).
- Existing matrix-only versions require retraining before promotion. The API can still load an existing local course package if no bundle exists. Docker builds include only the bundle.
- A DataFrame per request changes inference overhead. Repeat the [benchmark](../experiments/inference-benchmarks.md) before sizing a service.

## When to revisit

Revisit the format if multiple feature versions must coexist in one process, the serving runtime changes, or profiling shows that per-request conversion is a bottleneck.
