#!/usr/bin/env bash
# Build the same disposable model and API for HTTP regression tests and kind.
set -euo pipefail
cd "$(dirname "$0")/.."
work=$1
tag=$2
# The parent creates a private work directory. Files copied into the image
# must remain readable by the API's unprivileged user under the lab's umask.
umask 022
export MLFLOW_DISABLE_TELEMETRY=true MLFLOW_DISABLE_AGENT_HINT=1
export MLFLOW_ENABLE_ARTIFACTS_PROGRESS_BAR=false TAXI_MODEL_NAME=green-ci-fixture
unset MLFLOW_TRACKING_URI MLFLOW_REGISTRY_URI MLFLOW_RUN_ID MLFLOW_EXPERIMENT_ID MLFLOW_EXPERIMENT_NAME
.venvs/green/bin/python -m ci.green_fixture "$work"
ctx=$work/context
cp pyproject.toml uv.lock "$ctx/"
mkdir -p "$ctx/src/mlops_zoomcamp"
cp src/mlops_zoomcamp/*.py "$ctx/src/mlops_zoomcamp/"
cp module04/api.py "$ctx/module04/"
release=$(git rev-parse HEAD)
if [[ -n $(git status --porcelain) ]]; then release="$release-dirty"; fi
docker build --network="${DOCKER_BUILD_NETWORK:-default}" --build-arg "TAXI_RELEASE=$release" \
    -f module04/Dockerfile -t "$tag" "$ctx"
echo "$release" > "$work/revision"
