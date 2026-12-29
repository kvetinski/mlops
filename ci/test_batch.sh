#!/usr/bin/env bash
# Build once, test by ID and prepare the exact archive for a separate approval.
set -euo pipefail
cd "$(dirname "$0")/.."
for tool in docker terraform skopeo jq; do command -v "$tool" >/dev/null; done
mkdir -p build
work=$(mktemp -d)
out=$(mktemp -d "$PWD/build/batch.XXXXXXXX")
id="taxi-ci-${out##*.}"
id="${id,,}"
image="$id:batch"
compose=(docker compose -p "$id" -f module06/homework/compose.localstack.yaml)
cleanup() {
  "${compose[@]}" down --volumes || true
  docker image rm "$image" >/dev/null 2>&1 || true
  rm -rf "$work"
}
trap cleanup EXIT

export LOCALSTACK_PORT=${LOCALSTACK_PORT:-14566}
export S3_ENDPOINT_URL="http://127.0.0.1:$LOCALSTACK_PORT" S3_BUCKET="$id"
export TF_VAR_s3_port="$LOCALSTACK_PORT" TF_VAR_bucket_name="$S3_BUCKET"
export AWS_EC2_METADATA_DISABLED=true CHECKPOINT_DISABLE=1
unset TF_DATA_DIR TF_WORKSPACE TF_CLI_ARGS TF_CLI_ARGS_init TF_CLI_ARGS_apply
tf=(terraform -chdir="$work")
cp module06/terraform/*.tf module06/terraform/.terraform.lock.hcl "$work/"
"${tf[@]}" fmt -check
init=(-input=false -lockfile=readonly)
# Reuse a local installation when available. The lock file still checks provider hashes.
providers="$PWD/module06/terraform/.terraform/providers"
if [[ -d "$providers" ]]; then init+=("-plugin-dir=$providers"); fi
"${tf[@]}" init "${init[@]}"
"${tf[@]}" validate
if "${tf[@]}" plan -input=false -var=bucket_name=INVALID >"$work/rejected" 2>&1; then
  echo "An invalid bucket was accepted" >&2
  exit 1
fi
grep -q 'Use a 3-63 character' "$work/rejected"

DOCKER_IMAGE="$image" bash module06/scripts/build_image.sh
tested=$(docker image inspect --format '{{.Id}}' "$image")
if curl --noproxy '*' --max-time 2 -s "$S3_ENDPOINT_URL" >/dev/null; then
  echo "Choose a free LOCALSTACK_PORT, $LOCALSTACK_PORT is in use" >&2
  exit 1
fi
"${compose[@]}" up -d
curl --noproxy '*' --retry 45 --retry-delay 2 --retry-connrefused --max-time 3 \
  -fs "$S3_ENDPOINT_URL/_localstack/health" >/dev/null || {
    "${compose[@]}" logs --tail=60 >&2
    exit 1
  }
"${tf[@]}" plan -input=false -out=fixture.tfplan
"${tf[@]}" apply -input=false fixture.tfplan
test "$("${tf[@]}" output -raw bucket_name)" = "$S3_BUCKET"
"${tf[@]}" plan -input=false -detailed-exitcode
BATCH_IMAGE="$tested" BATCH_EVIDENCE="$out/integration.json" \
  .venvs/batch/bin/python module06/homework/integration_test.py

# A Docker schema 2 manifest preserves the tested config ID during export.
skopeo copy --format v2s2 "docker-daemon:$image" "oci-archive:$out/image.tar"
mkdir "$work/cache"
docker run --rm --network none --user "$(id -u):$(id -g)" \
  -e SYFT_CHECK_FOR_APP_UPDATE=false -e HOME=/tmp -v "$work/cache:/tmp" \
  -v "$out/image.tar:/image.tar:ro" \
  anchore/syft@sha256:1288ea4c8b38767b4e620c1e312c8cb26b6e887a99b4f07ab6cd19fc6f225026 \
  scan oci-archive:/image.tar -o cyclonedx-json > "$out/sbom.cdx.json"
.venvs/tools/bin/uv export --locked --offline --only-group batch --no-emit-project \
  --no-hashes --no-header --no-annotate > "$work/requirements.txt"
.venvs/batch/bin/python -m ci.evidence create "$out" "$work/requirements.txt"
proof=$(sha256sum "$out/provenance.json" | cut -d' ' -f1)
.venvs/batch/bin/python -m ci.evidence verify "$out" "$proof"
echo "Batch evidence: $out"
if [[ -n "${GITHUB_OUTPUT:-}" ]]; then
  echo "directory=$out" >> "$GITHUB_OUTPUT"
  echo "proof=$proof" >> "$GITHUB_OUTPUT"
  jq -r '"Tested batch manifest: `" + .manifest + "`"' "$out/provenance.json" >> "$GITHUB_STEP_SUMMARY"
fi
