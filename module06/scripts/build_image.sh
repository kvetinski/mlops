#!/usr/bin/env bash
set -euo pipefail
# Files staged under the lab's private umask must be readable by the image user.
umask 022

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
cd "$ROOT"

MODEL=module04/homework/model.bin
CHECKSUM=module06/homework/model.sha256
if [[ ! -s "$MODEL" || ! -s "$CHECKSUM" ]]; then
  echo "Missing trusted model or model checksum; see module06/README.md" >&2
  exit 1
fi
sha256sum --check "$CHECKSUM"

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
mkdir -p "$TMP/module04/homework" "$TMP/module06/homework" "$TMP/src/mlops_zoomcamp"
cp src/mlops_zoomcamp/{__init__,trips,yellow_batch,telemetry}.py "$TMP/src/mlops_zoomcamp/"
cp pyproject.toml uv.lock "$TMP/"
cp "$MODEL" "$TMP/module04/homework/model.bin"
cp module06/homework/batch.py "$TMP/module06/homework/batch.py"

# Minimal Docker build context: no large taxi datasets or virtual environments.
release=$(git rev-parse HEAD 2>/dev/null || echo local)
if [[ -n $(git status --porcelain 2>/dev/null) ]]; then release="$release-dirty"; fi
docker build \
  --network="${DOCKER_BUILD_NETWORK:-default}" \
  --build-arg "TAXI_RELEASE=$release" \
  --file "$ROOT/module06/Dockerfile.batch" \
  --tag "${DOCKER_IMAGE:-taxi-batch:module06}" \
  "$TMP"
