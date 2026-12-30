#!/usr/bin/env bash
# Run only against the attached kind cluster, after the healthy baseline check.
check_access() {
    local expected=$1 ns=$2 account=$3 target=$4 verb=$5 resource=$6 actual
    actual=$(kube -n "$target" auth can-i "$verb" "$resource" \
        --as="system:serviceaccount:$ns:$account" --as-group=system:authenticated \
        --as-group=system:serviceaccounts --as-group="system:serviceaccounts:$ns") || [[ "$actual" == no ]]
    [[ "$actual" == "$expected" ]] || fail "Unexpected RBAC result: $actual"
    echo "RBAC $ns/$account $verb $target/$resource = $actual"
}

expect_denial() {
    local name=$1 pattern=$2 error
    shift 2
    if error=$("$@" 2>&1); then
        fail "Expected denial for $name"
    fi
    [[ "$error" == *"$pattern"* ]] || fail "Unexpected error for $name: $error"
    echo "Denied $name ($pattern)"
}

check_admission() {
    local pod=$report/probe.json unsigned message
    message="Image lacks a verified platform signature"
    unsigned="$repo@sha256:$(printf '%064d' 0)"
    kubectl set image --local -f "$delivery_dir/client.yaml" "client=$repo@$digest" -o json |
        jq '.metadata.name="policy-probe"' > "$pod"
    kube create --dry-run=server -f "$pod"
    expect_denial "mutable tag" "$message" admission_probe "$repo:fixture"
    expect_denial "unsigned digest" "$message" admission_probe "$unsigned"
    jq '.metadata.namespace="taxi-yellow"' "$pod" |
        expect_denial "Green image in Yellow" "$message" kube create --dry-run=server -f -
    jq --arg image "$unsigned" '.spec.initContainers=[.spec.containers[0] |
        .name="init" | .image=$image]' "$pod" |
        expect_denial "unsigned init container" "$message" kube create --dry-run=server -f -
    expect_denial "unsigned ephemeral container" "$message" green patch pod green-check \
        --subresource=ephemeralcontainers --type=merge --dry-run=server \
        -p "$(jq -c --arg image "$unsigned" '{spec:{ephemeralContainers:[{
            name:"debug",image:$image,securityContext:.spec.containers[0].securityContext}]}}' "$pod")"
    jq '.spec.containers[0].resources.requests.cpu="4" | .spec.containers[0].resources.limits.cpu="4"' "$pod" |
        expect_denial "excess CPU" "exceeded quota: workload-budget" kube create --dry-run=server -f -
    jq '.spec.containers[0].securityContext.allowPrivilegeEscalation=true' "$pod" |
        expect_denial "privilege escalation" "violates PodSecurity" kube create --dry-run=server -f -
    .venvs/green/bin/python -m ci.workload bind-green "$lab/fixture.json" "$digest" policy-probe |
        jq '.model.sha256=("0"*64)' > "$report/mismatch.json"
    expect_denial "altered model" "Missing or invalid image signature" image_policy verify "$report/mismatch.json"
}

check_secret() (
    local name="probe-$(date +%s)-$RANDOM"
    # Render the same required Secret reference that Helm gives a release.
    .venvs/green/bin/python -m ci.workload bind-green "$lab/fixture.json" "$digest" policy-probe |
        jq --arg name "$name" '.secretRefs={WORKLOAD_TOKEN:{name:$name,key:"token"}}' > "$report/secret-ref.json"
    .venvs/green/bin/python -m ci.workload render "$report/secret-ref.json" |
        .venvs/green/bin/python -c '
import json, sys, yaml
rollout = next(obj for obj in yaml.safe_load_all(sys.stdin) if obj["kind"] == "Rollout")
json.dump(rollout["spec"]["template"]["spec"]["containers"][0]["env"], sys.stdout)
' > "$report/env.json"
    python3.12 -c 'import secrets; print(secrets.token_hex(24), end="")' |
        green create secret generic "$name" --from-file=token=/dev/stdin
    trap 'green delete secret "$name" --ignore-not-found' EXIT
    jq --arg name "$name" --slurpfile env "$report/env.json" \
        '.metadata.name=$name | .spec.containers[0].env=$env[0]' "$report/probe.json" |
        green create -f -
    trap 'green delete pod "$name" --wait=false --ignore-not-found; green delete secret "$name" --ignore-not-found' EXIT
    green wait --for=condition=Ready "pod/$name" --timeout=60s
    green exec "$name" -- python -c '
import os, sys
sys.exit(len(os.environ["WORKLOAD_TOKEN"]) != 48 or
         os.path.exists("/var/run/secrets/kubernetes.io/serviceaccount/token"))'
    echo "Resolved a required Secret without a mounted API token"
)

check_network() {
    local health=/api/v1/namespaces/taxi-platform/services/mlflow:5000/proxy/health
    kube get --raw "$health" >/dev/null
    green exec -i green-check -- python - <<'PY'
import socket

with socket.create_connection(("green", 80), timeout=3):
    print("Allowed Green service via DNS")
address = socket.gethostbyname("mlflow.taxi-platform.svc")
try:
    with socket.create_connection((address, 5000), timeout=3):
        raise SystemExit("Unexpected access to shared MLflow")
except TimeoutError:
    print("Blocked workload access to healthy MLflow")
PY
    kube get --raw "$health" >/dev/null
}

security_check() {
    local ns
    {
        for ns in taxi-green taxi-yellow; do
            check_access yes "$ns" taxi-reader "$ns" list pods
            check_access no "$ns" taxi-reader "$ns" create pods
            check_access no "$ns" taxi-reader "$ns" get secrets
            check_access no "$ns" taxi-runtime "$ns" list pods
            check_access no "$ns" taxi-runtime "$ns" get secrets
            check_access no "$ns" taxi-runtime taxi-platform patch configmaps/approved-images
        done
        check_access no taxi-green taxi-reader taxi-yellow list pods
        check_access yes taxi-observability green-discovery taxi-green list pods
        check_access no taxi-observability green-discovery taxi-yellow list pods
        check_admission
        check_network
        check_secret
        echo "Verified workload security controls"
    } | tee "$report/security.log"
}
