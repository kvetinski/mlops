# Promote or roll back a Green Taxi model

[Documentation](../../README.md) / Operations · [Training](../../../module02/README.md#tune-and-register) · [Release CLI](../../../module02/release.py) · [Serving](../../../module04/README.md#reproduce-locally)

Use this procedure for [bundled replay models](../../decisions/003-model-packaging.md) from either training path. **An alias change leaves running processes and existing images untouched.** Keep the previous working image or package until you verify the replacement.

## Inspect the current state

Run from the repository root with the same `MLFLOW_TRACKING_URI` and `TAXI_MODEL_NAME` used at registration. The examples assume version 1 is the current champion and 2 is the proposed replacement. Substitute the numeric versions in your registry.

```bash
source .venvs/green/bin/activate
unset TAXI_MODEL_VERSION
python -m module02.release status
```

If the API is running, also record its actual version and retain the image tag or digest.

```bash
curl --noproxy '*' -fsS http://127.0.0.1:8001/readyz
curl --noproxy '*' -fsS http://127.0.0.1:8001/v1/model
```

On a new registry, [register a version](../../../module02/README.md#tune-and-register) first. Only if `champion` is absent, initialize it with `python -m module02.release bootstrap --candidate 1`. Bootstrap checks the validation limit and requires both route segments. There is no rollback target yet.

## Compare and promote

Keep all three matching Parquet files in `module02/data/`. The comparison reads the window from model metadata and logs scores without changing any aliases. Earlier bundled models without period metadata use January–March 2023. Both versions must use the same window and matching hashes for the splits under evaluation. Cross-window promotion needs a separate evaluation design.

```bash
python -m module02.release compare --candidate 2
```

Inspect `evaluation.json` in the printed MLflow run under `green-replay-evaluation`. Check input hashes, numeric versions, segment sizes and [measured error](../../experiments/model-selection.md). The candidate must satisfy all of these local exercise rules.

- Both versions must accept the replay contract, match the input files for the evaluated splits and use the training month's route vocabulary. Each trip needs one finite prediction. Both seen and unseen routes must occur.
- Overall validation RMSE must be at most **5.5 minutes** and strictly lower than the champion's.
- Neither validation segment may regress by more than **0.10 minutes**. This illustrative tolerance allows up to six seconds of extra RMSE per segment. A production limit needs a decision about the cost of errors.

Holdout results are diagnostic. Promotion reruns validation and checks the expected champion under a local lock. A rejected score exits nonzero and leaves aliases unchanged. For an eligible candidate, run the following.

```bash
python -m module02.release promote --candidate 2 --expect 1
python -m module02.release status
```

Confirm `champion=2` and `previous=1`. Record the evaluation run ID, then complete the rollout below.

## Restore the previous champion

For a quality incident, [compare paired replay outcomes by route](reliability.md#compare-two-models). Save the served version, fingerprint, impacted segment and both replay IDs. The [rollback drill](../incidents/unseen-route-regression.md) shows how to verify recovery after the alias changes.

If the promoted version fails, inspect status first. With `champion=2` and `previous=1`, restore the prior version with these commands.

```bash
python -m module02.release rollback --expect 2
python -m module02.release status
```

Rollback validates the previous bundle, restores version 1 without rerunning evaluation and clears `previous`. This supports one step back. If the service still reports version 1, verify it before taking any further action. If it serves version 2, restore the retained image or complete the rollout with version 1.

## Roll out and verify

1. With `TAXI_MODEL_VERSION` unset, run `python module04/check_inference.py` and `python module04/package_model.py`. Check both printed versions against the intended champion. For an explicit pin, set the variable to the reviewed numeric version for both commands.
2. [Restart Uvicorn or build and replace the container](../../../module04/README.md#reproduce-locally). A running worker keeps the pipeline it loaded at startup.
3. Wait for `GET /readyz` to return 200. Check the numeric version in `GET /v1/model` against the intended version. For rollback, compare its `sha256` with the previous release record. Use the reference prediction from packaging for [the smoke and HTTP tests](../../../module04/README.md#testing). Save the model response and image digest with the release record.

## If an operation fails

- **Rejected or incompatible candidate** — Keep the working version. Check the recorded reasons, contract, feature code, encoder and input hashes. Retrain older matrix-only entries with the current code.
- **Stale expectation or timeout** — Inspect both aliases before retrying. A timed-out write may have succeeded. The two alias writes are separate operations. The file lock only coordinates cooperating writers sharing the lock directory on one host. Stop other writers and reconcile unexpected state with the last recorded versions before another release.
- **Missing rollback target or unavailable registry** — Restore the retained working image directly, verify health and prediction, then reconcile the registry once available. If the previous version requires older feature code, use its matching image or checkout.
