#!/usr/bin/env bash
# Run both CLIs on the same local bytes. The pinned baseline predates dataClaim and producer.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
base=058a35ded2d92251635e7407ded5cdc7dcf990be
git cat-file -e "$base^{commit}" || { echo "Compatibility check needs commit $base locally" >&2; exit 1; }
mkdir -p build
report=$(mktemp -d "$PWD/build/migration.XXXXXXXX")
echo "Evidence in $report"
old=$report/baseline
mkdir "$old"
git archive "$base" ci infrastructure/delivery/chart workloads docs/operations/runbooks \
    module06/homework/batch.py src/mlops_zoomcamp | tar -x -C "$old"
green=$PWD/.venvs/green/bin/python
batch=$PWD/.venvs/batch/bin/python
for spec in workloads/green.json workloads/templates/batch.json; do
    name=$(basename "$spec" .json)
    (cd "$old"; "$green" -m ci.workload render "$spec") > "$report/$name-old.yaml"
    "$green" -m ci.workload render "$spec" > "$report/$name-new.yaml"
    cmp "$report/$name-old.yaml" "$report/$name-new.yaml"
    echo "Unchanged $name rendering"
done
# A mixed environment must update its validator before accepting a new field.
cp docs/operations/runbooks/yellow-batch.md "$old/docs/operations/runbooks/"
cp workloads/yellow.json "$old/workloads/"
if (cd "$old"; "$green" -m ci.workload check workloads/yellow.json) >"$report/old-reader.log" 2>&1; then
    echo "Expected the previous workload reader to reject dataClaim" >&2
    exit 1
fi
grep -q dataClaim "$report/old-reader.log"
echo "Confirmed old validator requires rollback to an old declaration"

unset TAXI_EXPECTED_MODEL TAXI_RELEASE TAXI_PUSHGATEWAY OTEL_EXPORTER_OTLP_TRACES_ENDPOINT
export MODEL_PATH=$PWD/module04/homework/model.bin
export INPUT_FILE_PATTERN=$report/input.parquet OUTPUT_FILE_PATTERN=$report/output.parquet
"$batch" -c 'from module06.homework.integration_test import fixture
import sys
fixture().to_parquet(sys.argv[1], index=False, compression=None)' "$INPUT_FILE_PATTERN"
legacy() {
    PYTHONPATH="$old/src" "$batch" "$old/module06/homework/batch.py" 2023 1 "$@"
}
current() {
    PYTHONPATH="$PWD/src" "$batch" module06/homework/batch.py 2023 1 "$@"
}
legacy
cp "$OUTPUT_FILE_PATTERN" "$report/old.parquet"
cp "$OUTPUT_FILE_PATTERN.manifest.json" "$report/old.json"
check_source() {
    local hash
    hash=$(sha256sum "$1/src/mlops_zoomcamp/yellow_batch.py" | cut -d' ' -f1)
    jq -e --arg hash "$hash" '.sources["yellow_batch.py"] == $hash' "$2" >/dev/null ||
        { echo "Scorer source mismatch in $2" >&2; exit 1; }
}
check_source "$old" "$report/old.json"
jq -e 'has("producer")|not' "$report/old.json" >/dev/null
TAXI_EXPECTED_MODEL=$(jq -cer .model workloads/yellow.json)
TAXI_RELEASE=$(jq -er .digest workloads/yellow.json)
export TAXI_EXPECTED_MODEL TAXI_RELEASE
current --verify
echo "New reader accepted the old manifest"
current
cp "$OUTPUT_FILE_PATTERN.manifest.json" "$report/new.json"
check_source "$PWD" "$report/new.json"
jq -e --arg digest "$TAXI_RELEASE" '.producer.image_digest==$digest' "$report/new.json" >/dev/null
legacy --verify
cmp "$report/old.parquet" "$OUTPUT_FILE_PATTERN"
echo "Old reader accepted the extended manifest and predictions are byte-identical"
