#!/usr/bin/env bash
# Source only from platform.sh. All operations use a private context and Docker network.
cluster=taxi-lab
node=$cluster-control-plane
registry=$cluster-registry
owner=mlops.zoomcamp.platform
export KIND_EXPERIMENTAL_PROVIDER=docker KIND_EXPERIMENTAL_DOCKER_NETWORK=$cluster
export KUBECONFIG="$state/kubeconfig"
export NO_PROXY="localhost,127.0.0.1,${NO_PROXY:-}"
export no_proxy="$NO_PROXY"

kube() {
    kubectl --kubeconfig "$KUBECONFIG" --context "kind-$cluster" "$@"
}

# Refuse to adopt, reconfigure or delete containers created outside this checkout.
check_owner() {
    local name=$1 id
    if docker container inspect "$name" >/dev/null 2>&1; then
        id=$(docker inspect -f '{{.Id}}' "$name")
        [[ -s "$state/$name.id" && $(cat "$state/$name.id") == "$id" ]] ||
            fail "Unmanaged $name exists. Check build/platform and Docker before retrying."
    fi
}

preflight() {
    local endpoint
    if [[ -n "${DOCKER_CONTEXT:-}" || -z "${DOCKER_HOST:-}" ]]; then
        endpoint=$(docker context inspect --format '{{.Endpoints.docker.Host}}')
    else
        endpoint=$DOCKER_HOST
    fi
    [[ "$endpoint" == unix://* ]] || fail "Use a local Docker Unix socket for the lab."
    docker info --format '{{.ServerVersion}}' >/dev/null
    check_owner "$node"
    check_owner "$registry"
    if docker network inspect "$cluster" >/dev/null 2>&1; then
        [[ $(docker network inspect --format "{{index .Labels \"$owner\"}}" "$cluster") == "$root" ]] ||
            fail "Network $cluster belongs to another project."
    fi
    local member members
    members=$(docker ps -a --filter "label=io.x-k8s.kind.cluster=$cluster" --format '{{.Names}}')
    for member in $members; do
        [[ "$member" == "$node" ]] || fail "Unknown member of $cluster: $member"
    done
}

attach_cluster() {
    check_owner "$node"
    kind get kubeconfig --name "$cluster" > "$KUBECONFIG.tmp"
    mv "$KUBECONFIG.tmp" "$KUBECONFIG"
    kube wait --for=condition=Ready node/"$node" --timeout=120s
}

create_cluster() {
    if ! docker network inspect "$cluster" >/dev/null 2>&1; then
        docker network create --label "$owner=$root" "$cluster" >/dev/null
    fi
    if ! docker container inspect "$node" >/dev/null 2>&1; then
        kind create cluster --name "$cluster" --config "$base/kind.yaml" --wait 120s
        docker inspect -f '{{.Id}}' "$node" > "$state/$node.id"
    fi
    attach_cluster
    if ! docker container inspect "$registry" >/dev/null 2>&1; then
        docker run -d --name "$registry" --network "$cluster" --publish 127.0.0.1:5001:5000 \
            registry@sha256:6c5666b861f3505b116bb9aa9b25175e71210414bd010d92035ff64018f9457e > "$state/$registry.id"
    else
        docker start "$registry" >/dev/null
    fi
    local attempt
    for attempt in {1..15}; do
        curl -fs --max-time 3 http://127.0.0.1:5001/v2/ >/dev/null && break
        [[ $attempt != 15 ]] || fail 'Registry failed to start on 127.0.0.1:5001'
        sleep 1
    done
    local directory=/etc/containerd/certs.d/localhost:5001
    docker exec "$node" mkdir -p "$directory"
    printf '[host."http://%s:5000"]\n' "$registry" | docker exec -i "$node" cp /dev/stdin "$directory/hosts.toml"
    kube create configmap local-registry-hosting -n kube-public \
        --from-literal=localRegistryHosting.v1='host: "localhost:5001"' \
        --dry-run=client -o yaml | kube apply -f -
}

delete_cluster() {
    if docker container inspect "$node" >/dev/null 2>&1; then
        kind delete cluster --name "$cluster" --kubeconfig "$KUBECONFIG"
    fi
    if docker container inspect "$registry" >/dev/null 2>&1; then
        docker rm -fv "$registry" >/dev/null
    fi
    if docker network inspect "$cluster" >/dev/null 2>&1; then
        docker network rm "$cluster"
    fi
    rm -f "$KUBECONFIG" "$KUBECONFIG.tmp" "$state/$node.id" "$state/$registry.id" \
        "$state/platform.yaml" "$state/push.log" "$state/last-run" "$state/last-run.tmp" \
        "$state/image-signing.key"
}
