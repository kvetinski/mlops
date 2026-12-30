#!/usr/bin/env bash
# Exercise the Module 6 image through the shared contract on the disposable lab only.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
root=$PWD
state=$root/build/platform
export PATH="$state/bin:$PATH"
fail() { echo "$*" >&2; exit 1; }
exec 9>"$state/lock"
flock -n 9 || fail "Another platform operation is running"
source infrastructure/platform/cluster.sh
preflight
[[ -s "$state/$node.id" && -s "$state/$registry.id" ]] || fail "Run make green-up first"
attach_cluster
yellow() { kube -n taxi-yellow "$@"; }
green_model() {
    kube get --raw /api/v1/namespaces/taxi-green/services/green:80/proxy/v1/model |
        jq -eS '{name,version,contract,sha256,run_id} | select(.sha256 and .run_id)'
}
report=$(mktemp -d "$root/build/yellow.XXXXXXXX")
echo "Evidence in $report"
green_model > "$report/green-before.json"
repo=localhost:5001/taxi/yellow
release=$report/yellow.json
claim=yellow-lab-data
pinned=$(cut -d' ' -f1 module06/homework/model.sha256)
.venvs/green/bin/python -m ci.workload check workloads/yellow.json
jq -e --arg repo "$repo" --arg sha "$pinned" --arg claim "$claim" '
    .name=="yellow" and .kind=="batch" and .repository==$repo and
    .model=={name:"yellow-course",version:"1",contract:"yellow-duration-v1",sha256:$sha} and
    .dataClaim==$claim and .args==["2023","1","--data-dir","/data"] and
    .schedule.suspend and .schedule.backoffLimit==0 and ((.secretRefs // {}) == {})
' workloads/yellow.json >/dev/null || fail "Expected the suspended, pinned Yellow lab release"

# Reject unfamiliar objects or an interrupted run with a writer still active.
for resource in "pvc/$claim" cronjob/yellow; do
    managed=$(yellow get "$resource" --ignore-not-found -o json | jq -r '.metadata.labels["taxi.local/lab"] // "unknown"')
    [[ -z "$managed" || "$managed" == yellow ]] || fail "Refusing to adopt $resource"
done
yellow get jobs -l app=yellow -o json | jq -e 'all(.items[];
    any(.status.conditions[]?; (.type=="Complete" or .type=="Failed") and .status=="True"))' >/dev/null ||
    fail "A Yellow Job is still running"

# Keep the reviewed release immutable. Only the build's digest varies by checkout.
DOCKER_IMAGE="$repo:fixture" bash module06/scripts/build_image.sh > "$report/build.log" ||
    { tail -20 "$report/build.log"; fail "Batch image build failed"; }
revision=$(docker image inspect "$repo:fixture" -f '{{json .Config.Env}}' |
    jq -er '.[] | select(startswith("TAXI_RELEASE=")) | split("=")[1]')
docker push "$repo:fixture" > "$report/push.log"
digest=$(awk '/digest: sha256:/ {print $3}' "$report/push.log")
jq --arg digest "$digest" '.digest=$digest' workloads/yellow.json > "$release"
.venvs/green/bin/python -m ci.workload render "$release" > "$report/cron.yaml"
yellow apply --dry-run=server -f "$report/cron.yaml"
id="yellow-${report##*.}"
id=${id,,}
helper=$id-files
# Derive a restricted transfer Pod from this release. Check admission in both namespaces.
kubectl create --dry-run=client -f "$report/cron.yaml" -o json |
    jq --arg name "$helper" '.spec.jobTemplate.spec.template |
        .apiVersion="v1" | .kind="Pod" | .metadata.name=$name |
        .spec.activeDeadlineSeconds=600 | .spec.terminationGracePeriodSeconds=1 |
        .spec.containers[0].command=["sleep","600"] | del(.spec.containers[0].args)' > "$report/transfer.json"
policy=(.venvs/green/bin/python -m ci.image_policy)
"${policy[@]}" sign "$state" taxi-yellow "$release" "$revision"
patch=$("${policy[@]}" verify "$state" taxi-yellow "$release" "$revision")
kube -n taxi-platform patch configmap approved-images --type=merge -p "$patch"

# The API server may briefly serve the previous image approval list.
for attempt in {1..10}; do
    if yellow create --dry-run=server -f "$report/transfer.json"; then break; fi
    [[ "$attempt" != 10 ]] || fail "Verified Yellow image was not admitted"
    sleep 1
done
if error=$(kube -n taxi-green create --dry-run=server -f "$report/transfer.json" 2>&1) ||
    [[ "$error" != *"Image lacks a verified platform signature"* ]]; then
    fail "Expected Green to deny Yellow's image, got $error"
fi
echo "Green denied the Yellow image"
yellow apply -f - <<EOF
apiVersion: v1
kind: PersistentVolumeClaim
metadata:
  name: $claim
  labels: {taxi.local/lab: yellow}
spec:
  accessModes: [ReadWriteOnce]
  resources:
    requests: {storage: 128Mi}
EOF
kubectl label --local -f "$report/cron.yaml" taxi.local/lab=yellow -o yaml | yellow apply -f -
yellow get cronjob yellow -o json > "$report/cron.json"
jq -e --arg image "$repo@$digest" '.spec.suspend and
    .spec.jobTemplate.spec.template.spec.containers[0].image==$image' "$report/cron.json" >/dev/null
yellow get pvc "$claim" -o jsonpath='{.metadata.uid}' > "$report/claim-id"
yellow create -f "$report/transfer.json"
trap 'yellow delete pod "$helper" --ignore-not-found --wait=false' EXIT
yellow wait --for=condition=Ready "pod/$helper" --timeout=150s
.venvs/batch/bin/python -c 'from module06.homework.integration_test import fixture
import sys
fixture().to_parquet(sys.argv[1], index=False, compression=None)' "$report/input.parquet"
yellow exec -i "$helper" -- python -c '
from pathlib import Path
import sys
p = Path("/data/in/2023-01.parquet")
p.parent.mkdir(exist_ok=True)
data = sys.stdin.buffer.read()
if p.exists():
    if p.read_bytes() != data:
        raise SystemExit("Fixture changed. Preserve the old claim and recreate the lab.")
else:
    p.write_bytes(data)' < "$report/input.parquet"

run_job() {
    local step=$1 name=$id-$1 phase="" expected=Complete
    if [[ "$step" == mismatch ]]; then expected=Failed; fi
    # Clone the live Job template without claiming that the scheduler launched it.
    jq --arg name "$name" --arg step "$step" '
        .spec.jobTemplate | .apiVersion="batch/v1" | .kind="Job" |
        .metadata.name=$name | .metadata.labels=.spec.template.metadata.labels |
        if $step=="verify" then .spec.template.spec.containers[0].args+=["--verify"]
        elif $step=="mismatch" then
            (.spec.template.spec.containers[0].env[] | select(.name=="TAXI_EXPECTED_MODEL").value) |=
                (fromjson | .version="999" | tojson)
        else . end' "$report/cron.json" | yellow create -f -
    for _ in {1..75}; do
        phase=$(yellow get job "$name" -o json | jq -r '
            .status.conditions[]? | select(.status=="True" and (.type=="Complete" or .type=="Failed")) | .type')
        [[ -z "$phase" ]] || break
        sleep 2
    done
    yellow get job "$name" -o json > "$report/$step-job.json"
    yellow logs "job/$name" --pod-running-timeout=10s > "$report/$step.log"
    [[ "$phase" == "$expected" ]] || fail "Unexpected Job status for $step"
    jq -Rnce '[inputs | fromjson? | select(.event)] | select(length==1) | .[0]' \
        < "$report/$step.log" > "$report/$step-event.json"
    jq -c '{event,outcome,rows,failed_stage,trace_id}' "$report/$step-event.json"
    yellow delete job "$name" --wait=false
}

output=/data/out/2023-01.parquet
run_job score
yellow exec "$helper" -- cat "$output" > "$report/output.parquet"
yellow exec "$helper" -- cat "$output.manifest.json" > "$report/manifest.json"
for step in retry mismatch; do
    run_job "$step"
    yellow exec "$helper" -- cat "$output" | cmp - "$report/output.parquet"
    yellow exec "$helper" -- cat "$output.manifest.json" | cmp - "$report/manifest.json"
done
run_job verify
.venvs/batch/bin/python -m module06.scripts.check_output "$report"
green_model > "$report/green-after.json"
cmp "$report/green-before.json" "$report/green-after.json"
echo "Verified Yellow replay, retry, rejection and Green identity in ${SECONDS}s"
