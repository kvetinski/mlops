#!/usr/bin/env bash
# Exercise the production Dockerfile without reading or replacing developer models.
set -euo pipefail
cd "$(dirname "$0")/.."
work=$(mktemp -d)
name="taxi-api-ci-${work##*.}"
name="${name,,}"
container=
cleanup() {
  if [[ -n "$container" ]]; then
    docker rm -f "$container" >/dev/null || true
  fi
  docker image rm "$name" >/dev/null 2>&1 || true
  rm -rf "$work"
}
trap cleanup EXIT

python=.venvs/green/bin/python
unset MLFLOW_RUN_ID MLFLOW_EXPERIMENT_ID MLFLOW_EXPERIMENT_NAME
export MLFLOW_DISABLE_TELEMETRY=true MLFLOW_DISABLE_AGENT_HINT=1
export TAXI_MODEL_NAME=green-ci-fixture
"$python" -m ci.green_fixture "$work"
ctx="$work/context"
cp pyproject.toml uv.lock "$ctx/"
mkdir -p "$ctx/src/mlops_zoomcamp"
cp src/mlops_zoomcamp/*.py "$ctx/src/mlops_zoomcamp/"
cp module04/api.py "$ctx/module04/"
release=$(git rev-parse HEAD)
if [[ -n $(git status --porcelain) ]]; then release="$release-dirty"; fi
docker build --network="${DOCKER_BUILD_NETWORK:-default}" --build-arg "TAXI_RELEASE=$release" \
  -f module04/Dockerfile -t "$name" "$ctx"

# Use loopback on Linux so hosts with a VPN can run the same suite.
port=${API_TEST_PORT:-18001}
export TAXI_API_URL="http://127.0.0.1:$port"
export TAXI_EXPECTED_MINUTES
TAXI_EXPECTED_MINUTES=$(jq -er .minutes "$work/expected.json")
container=$(docker run -d --network host --no-healthcheck "$name" \
  python -m uvicorn module04.api:app --host 127.0.0.1 --port "$port")
for _ in {1..90}; do
  if curl --max-time 2 --noproxy '*' -fs "$TAXI_API_URL/readyz" >/dev/null; then
    curl --max-time 5 --noproxy '*' -fsS "$TAXI_API_URL/v1/model" |
      jq -e --arg run "$(jq -er .run "$work/expected.json")" \
        '.run_id == $run and .name == "green-ci-fixture" and .contract == "green-v1"'
    "$python" -m pytest -q -m integration module04/tests
    docker logs "$container" 2>&1 | jq -Rse --arg release "$release" '
      split("\n") | any(.[] | fromjson?; .event == "http /v1/predict"
        and .release == $release and .status == 200 and .prediction_id != null
        and .trace_id != null and .correlation_id != null)'
    exit 0
  fi
  [[ $(docker inspect -f '{{.State.Running}}' "$container") == true ]] || break
  sleep 1
done
docker logs "$container" >&2
echo "Replay API did not become ready" >&2
exit 1
