#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
root=$PWD
base=$root/infrastructure/platform
state=$root/build/platform
mkdir -p "$state"
export PATH="$state/bin:$PATH"
fail() { echo "$*" >&2; exit 1; }
exec 9>"$state/lock"
flock -n 9 || fail 'Another platform operation is running.'
source "$base/cluster.sh"
source "$base/images.sh"
preflight

ensure_secret() {
    local ns=$1 name=$2 existing volumes
    existing=$(kube -n "$ns" get secret "$name" --ignore-not-found -o name)
    if [[ -z "$existing" ]]; then
        volumes=$(kube -n "$ns" get pvc -o name)
        if [[ "$ns" == taxi-platform && -n "$volumes" ]]; then
            fail "Missing $name credentials with retained volumes. Restore the original Secret."
        fi
        python3.12 -c 'import secrets; print(secrets.token_hex(24), end="")' |
            kube -n "$ns" create secret generic "$name" --from-file=password=/dev/stdin
    fi
}

wait_for_services() {
    local service
    kube get namespaces taxi-platform taxi-observability taxi-green taxi-yellow
    for service in postgres minio mlflow; do
        kube -n taxi-platform rollout status deployment/"$service" --timeout=180s
    done
    for service in blackbox prometheus grafana; do
        kube -n taxi-observability rollout status deployment/"$service" --timeout=180s
    done
}

check_job() (
    local image result previous="" current
    if [[ -f "$state/last-run" ]]; then
        previous=$(cat "$state/last-run")
        [[ "$previous" =~ ^[0-9a-f]{32}$ ]] || fail 'Invalid saved verification run ID'
    fi
    image=$(kube -n taxi-platform get deploy mlflow -o jsonpath='{.spec.template.spec.containers[0].image}')
    kube -n taxi-platform delete job platform-check --ignore-not-found --wait --timeout=45s
    kube -n taxi-platform create configmap platform-check --from-file="$base/verify.py" \
        --dry-run=client -o yaml | kube apply -f -
    trap 'kube -n taxi-platform delete job platform-check --ignore-not-found --timeout=45s' EXIT
    kubectl set image --local -f "$base/verify.yaml" "check=$image" -o yaml |
        kubectl set env --local -f - "PREVIOUS_RUN=$previous" -o yaml | kube create -f -
    for _ in {1..85}; do
        result=$(kube -n taxi-platform get job platform-check -o jsonpath='{.status.conditions[?(@.status=="True")].type}')
        case "$result" in
            *Complete*|*Failed*) break ;;
        esac
        sleep 2
    done
    kube -n taxi-platform logs job/platform-check --pod-running-timeout=5s | tee "$state/verify.log"
    [[ "$result" == *Complete* ]] || fail 'Platform verification Job failed'
    current=$(kube -n taxi-platform get pod -l job-name=platform-check \
        -o jsonpath='{.items[0].status.containerStatuses[0].state.terminated.message}')
    [[ "$current" =~ ^[0-9a-f]{32}$ ]] || fail 'Missing verification run ID'
    echo "$current" > "$state/last-run.tmp"
    mv "$state/last-run.tmp" "$state/last-run"
)

verify_platform() {
    local ns
    wait_for_services
    for ns in taxi-platform taxi-observability; do
        kube -n "$ns" get deployments -o json | jq -e '
            all(.items[]; .status.readyReplicas == 1 and .spec.replicas == 1) and
            all(.items[].spec.template.spec | (.containers + .initContainers)[] | .image;
                startswith("localhost:5001/taxi/") and test("@sha256:[0-9a-f]{64}$"))' >/dev/null ||
            { kube -n "$ns" get deployments; fail "Expected one ready replica per deployment and digest-pinned local images in $ns"; }
    done
    kube -n taxi-platform wait --for=jsonpath='{.status.phase}'=Bound pvc/minio pvc/postgres --timeout=30s
    curl -fsS --max-time 5 http://127.0.0.1:5001/v2/taxi/mlflow/tags/list |
        jq -e '.tags | index("3.17.2") != null' >/dev/null
    check_job
}

case "${1:-}" in
    up)
        create_cluster
        overlay=$(mktemp -d "$state/render.XXXXXXXX")
        trap 'rm -rf "$overlay"' EXIT
        publish_images
        cp -r "$base/manifests" "$overlay/manifests"
        kubectl kustomize "$overlay" > "$state/platform.yaml"
        kube apply -f "$base/manifests/namespaces.yaml"
        for ns in taxi-green taxi-yellow; do
            kube -n "$ns" apply -f "$base/policy/workload.yaml"
        done
        kube apply -f "$base/policy/images.yaml"
        ensure_secret taxi-platform database
        ensure_secret taxi-platform objects
        ensure_secret taxi-observability grafana-admin
        kube apply -f "$state/platform.yaml"
        wait_for_services
        ;;
    verify) attach_cluster; verify_platform ;;
    controllers|green|drill|scale|security|recovery)
        attach_cluster
        source "$root/infrastructure/delivery/delivery.sh"
        delivery "$1"
        ;;
    down) delete_cluster ;;
    *) fail 'Expected up, verify, controllers, green, drill, scale, security, recovery or down' ;;
esac
