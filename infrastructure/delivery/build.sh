#!/usr/bin/env bash
# Build the existing API from the CI registry fixture. No shared aliases or bundles.
set -euo pipefail
cd "$(dirname "$0")/../.."
out=$1
work=$(mktemp -d "$out/build.XXXXXXXX")
trap 'rm -rf "$work"' EXIT
tag=localhost:5001/taxi/green
bash ci/build_api.sh "$work" "$tag:fixture"
docker push "$tag:fixture" > "$work/push.log"
digest=$(awk '/digest: sha256:/ {print $3}' "$work/push.log")
[[ "$digest" =~ ^sha256:[0-9a-f]{64}$ ]]
jq --arg digest "$digest" --arg revision "$(cat "$work/revision")" \
    '. + {digest:$digest,revision:$revision}' "$work/expected.json" > "$work/fixture.json"
mv "$work/fixture.json" "$out/fixture.json"
cat "$out/fixture.json"
