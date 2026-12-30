#!/usr/bin/env bash
# Loaded under the platform lock. Keep all traffic and failure injection inside kind.
green() { kube -n taxi-green "$@"; }
repo=localhost:5001/taxi/green

start_green() {
    local digest release=baseline stable
    digest=$(jq -r .digest "$lab/fixture.json" 2>/dev/null || true)
    if [[ ! "$digest" =~ ^sha256:[a-f0-9]{64}$ ]] ||
        ! curl -fsI --max-time 5 -H 'Accept: application/vnd.docker.distribution.manifest.v2+json, application/vnd.oci.image.manifest.v1+json' \
            "http://127.0.0.1:5001/v2/taxi/green/manifests/$digest" >/dev/null; then
        bash "$delivery_dir/build.sh" "$lab"
        digest=$(jq -r .digest "$lab/fixture.json")
        sign_build "$digest" baseline
    fi
    # An interrupted drill may have a rejected candidate in Git. Republish the stable template.
    stable=$(green get rollout green --ignore-not-found -o jsonpath='{.status.stableRS}')
    if [[ -n "$stable" ]]; then
        release=$(green get rs "green-$stable" -o json | jq -er --arg image "$repo@$digest" '
            select(.spec.template.spec.containers[0].image==$image) |
            .spec.template.metadata.labels["taxi.local/release"]') ||
            fail "Stable image differs from the fixture. Check build/delivery/fixture.json."
    fi
    publish_release "$digest" "$release"
    healthy
    green get rollout,hpa
}

healthy() {
    green wait --for=jsonpath='{.status.phase}'=Healthy rollout/green --timeout=180s
    kube -n argocd wait --for=jsonpath='{.status.sync.status}'=Synced application/green --timeout=120s
    kube -n argocd wait --for=jsonpath='{.status.health.status}'=Healthy application/green --timeout=120s
    green wait --for=jsonpath='{.status.currentMetrics[*].resource.current.averageUtilization}' hpa/green --timeout=120s
    green get rollout green -o json | jq -e --arg image "$repo@$digest" '
        .status.currentPodHash == .status.stableRS and .status.readyReplicas >= 2 and
        .spec.template.spec.containers[0].image == $image' >/dev/null || fail "Unexpected baseline"
}

traffic() {
    local service=$1 count=$2 code=$3 file=$4
    green exec -i green-check -- python - "$service" "$count" "${5:-0}" \
        < "$delivery_dir/drill/traffic.py" | tee "$report/$file.json"
    jq -e --arg code "$code" --argjson n "$count" --slurpfile f "$lab/fixture.json" --arg sha "$sha" '
        .counts == {($code):$n} and
        .predictions == (if $code=="200" then [[$sha,$f[0].run,$f[0].minutes]] else [] end)
    ' "$report/$file.json" >/dev/null || fail "Unexpected response from $service"
}

check_routes() {
    local hash=$1 file=$2
    # Wait for stale backends to drain, including pods with a deletion timestamp.
    green wait --for=delete pod -l "app=green,rollouts-pod-template-hash!=$hash" --timeout=60s
    green get pods -l app=green -o json > "$report/$file-pods.json"
    green get endpointslices -l kubernetes.io/service-name=green -o json > "$report/$file-routes.json"
    jq -e --arg hash "$hash" --arg image "$repo@$digest" --slurpfile pods "$report/$file-pods.json" '
        [$pods[0].items[] | select(.metadata.labels["rollouts-pod-template-hash"]==$hash and
          .spec.containers[0].image==$image) | .metadata.name] as $good |
        [.items[].endpoints[] | select(.conditions.ready) | .targetRef.name] as $ready |
        ($ready|length)>=2 and ($ready-$good)==[]' "$report/$file-routes.json" >/dev/null ||
        fail "Green has unexpected ready endpoints"
    traffic green 100 200 "$file"
    date +%s > "$report/$file.verified"
}

candidate() {
    local label=$1 image=$2 expected=$3 outcome=$4 phase=$5 run="" hash
    publish_release "$image" "$label"
    for _ in {1..60}; do
        hash=$(green get rollout green -o json | jq -r --arg image "$repo@$image" --arg release "$label" '
            select(.spec.template.metadata.labels["taxi.local/release"]==$release and
                .spec.template.spec.containers[0].image==$image) | .status.currentPodHash // empty')
        if [[ -n "$hash" && "$hash" != "$stable" ]]; then
            run=$(green get analysisruns -o json | jq -r --arg hash "$hash" '
                [.items[] | select(any(.spec.args[]?; .name=="revision" and .value==$hash))]
                | last | .metadata.name // empty')
            [[ -n "$run" ]] && break
        fi
        sleep 2
    done
    [[ -n "$run" ]] || fail "No analysis for $label"
    echo "Analyzing $hash with $run"
    green wait --for="jsonpath={.spec.selector.rollouts-pod-template-hash}=$hash" svc/green-canary --timeout=10s
    green wait --for="jsonpath={.spec.selector.rollouts-pod-template-hash}=$stable" svc/green-stable --timeout=10s
    traffic green-stable 10 200 "$label-stable"
    sleep 6  # Give Prometheus one full scrape interval to record the initial counters.
    traffic green-canary 280 "$expected" "$label" 0.035
    sleep 6
    kube get --raw '/api/v1/namespaces/taxi-observability/services/prometheus:9090/proxy/api/v1/query?query=taxi_prediction_slo_total' |
        jq --arg hash "$hash" '[.data.result[] | select(.metric.job=="green" and .metric.revision==$hash)]' \
        > "$report/$label-counters.json"
    jq -e --arg outcome "$outcome" '[.[]|select(.metric.outcome==$outcome)|.value[1]|tonumber] | add >= 100' \
        "$report/$label-counters.json" >/dev/null || fail "No evidence of sufficient $outcome traffic"
    for _ in {1..45}; do
        case "$(green get analysisrun "$run" -o jsonpath='{.status.phase}')" in
            Successful|Failed|Error|Inconclusive) break ;;
        esac
        sleep 2
    done
    green get analysisrun "$run" -o json > "$report/$label-analysis.json"
    jq '.status.metricResults[].measurements[] | {phase,value}' "$report/$label-analysis.json"
    jq -e --arg phase "$phase" '.status.phase==$phase and
        any(.status.metricResults[]; .name=="good-fraction" and .phase==$phase)' \
        "$report/$label-analysis.json" >/dev/null || fail "Expected analysis $run to be $phase"
    candidate_hash=$hash
}

broken_image() {
    docker build --network none --build-arg "BASE=$repo@$digest" -t "$repo:rejected" "$delivery_dir/drill"
    docker push "$repo:rejected" > "$report/push.log"
    rejected=$(awk '/digest: sha256:/ {print $3}' "$report/push.log")
    [[ "$rejected" =~ ^sha256:[0-9a-f]{64}$ && "$rejected" != "$digest" ]] || fail "Invalid fault image"
    sign_build "$rejected" fault-drill
}

with_client() (
    local report digest sha stable
    report=$(mktemp -d "$lab/run.XXXXXXXX")
    echo "Evidence in $report"
    [[ -s "$lab/fixture.json" ]] || fail "Run make green-up before testing"
    cp "$lab/fixture.json" "$report/"
    digest=$(jq -er .digest "$lab/fixture.json")
    healthy
    stable=$(green get rollout green -o jsonpath='{.status.stableRS}')
    sha=$(kube get --raw /api/v1/namespaces/taxi-green/services/green:80/proxy/v1/model |
        jq -er --slurpfile f "$report/fixture.json" '
            select(.run_id==$f[0].run and ({name,version,contract,sha256}==$f[0].model)) | .sha256')
    [[ "$sha" =~ ^[a-f0-9]{64}$ ]] || fail "Missing baseline model fingerprint"
    green delete pod green-check --ignore-not-found --timeout=45s
    trap 'green delete pod green-check --ignore-not-found --wait=false' EXIT
    kubectl set image --local -f "$delivery_dir/client.yaml" "client=$repo@$digest" -o yaml | kube create -f -
    green wait --for=condition=Ready pod/green-check --timeout=120s
    check_routes "$stable" baseline
    "$1"
)

scale_check() {
    # Bound the load, even if CPU metrics never cross the threshold.
    local started
    green wait --for=jsonpath='{.status.readyReplicas}'=2 rollout/green --timeout=180s
    started=$SECONDS
    while (( SECONDS - started < 90 )); do
        traffic green 600 200 "load-$SECONDS"
        green get hpa green -o json > "$report/hpa.json"
        if jq -e '.status.desiredReplicas > 2' "$report/hpa.json" >/dev/null; then
            break
        fi
    done
    jq -e '.status.desiredReplicas > 2 and .status.desiredReplicas <= 4' "$report/hpa.json" >/dev/null ||
        fail "HPA never requested scale-out under load"
    for _ in {1..45}; do
        green get rollout green -o json > "$report/scaled.json"
        if jq -e '.status.readyReplicas > 2' "$report/scaled.json" >/dev/null; then break; fi
        sleep 2
    done
    jq -e '.status.readyReplicas > 2' "$report/scaled.json" >/dev/null || fail "Scale-out did not complete"
    green wait --for=jsonpath='{.spec.replicas}'=2 rollout/green --timeout=180s
    green wait --for=jsonpath='{.status.readyReplicas}'=2 rollout/green --timeout=60s
    green wait --for=jsonpath='{.status.currentReplicas}'=2 hpa/green --timeout=60s
    healthy
    green get hpa green -o json > "$report/idle-hpa.json"
    check_routes "$stable" idle
    echo "Verified scale-out and return to two ready replicas on $stable"
}

drill() {
    local rejected candidate_hash id
    broken_image
    id=$(date +%s)
    candidate "good-$id" "$digest" 200 good Successful
    healthy
    stable=$candidate_hash
    check_routes "$stable" promoted
    candidate "bad-$id" "$rejected" 503 error Failed
    # The controller must restore service before the operator repairs desired state.
    green wait --for=jsonpath='{.status.abort}'=true rollout/green --timeout=90s
    green wait --for=jsonpath='{.status.phase}'=Degraded rollout/green --timeout=90s
    green wait --for=jsonpath='{.status.replicas}'=0 "rs/green-$candidate_hash" --timeout=90s
    green get rs "green-$candidate_hash" -o json > "$report/rejected.json"
    jq -e '.spec.replicas==0 and .status.replicas==0' "$report/rejected.json" >/dev/null ||
        fail "Rejected ReplicaSet still active"
    green get rollout green -o json > "$report/aborted.json"
    jq -e --arg stable "$stable" --arg bad "$candidate_hash" '
        .status.abort and .status.phase=="Degraded" and .status.stableRS==$stable and
        .status.currentPodHash==$bad' "$report/aborted.json" >/dev/null || fail "Abort not confirmed"
    check_routes "$stable" restored
    publish_release "$digest" "good-$id"
    healthy
    check_routes "$stable" reconciled
    revoke_drill_image "bad-$id"
    python3.12 "$delivery_dir/measure.py" "$report" | tee "$report/metrics.json"
    echo "Promoted $stable, rejected $candidate_hash and verified recovery before and after Git reconciliation"
}
