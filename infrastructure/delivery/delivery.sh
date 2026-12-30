#!/usr/bin/env bash
# Loaded by the platform lifecycle, under its lock and private kubeconfig.
delivery_dir=$root/infrastructure/delivery
lab=$root/build/delivery
mkdir -p "$state/downloads" "$lab"
source "$delivery_dir/publish.sh"
source "$delivery_dir/rollout.sh"

download_manifests() {
    local name hash url file
    while read -r name hash url; do
        file=$state/downloads/$name.yaml
        if ! echo "$hash  $file" | sha256sum -c --status 2>/dev/null; then
            curl -fsSL --max-time 120 --retry 3 "$url" -o "$file.tmp"
            echo "$hash  $file.tmp" | sha256sum -c -
            mv "$file.tmp" "$file"
        fi
        cp "$file" "$overlay/$name.yaml"
    done < "$delivery_dir/controllers.lock"
}

install_controllers() (
    local overlay name source
    command -v helm >/dev/null || fail 'Helm is required for the Green rollout lab'
    overlay=$(mktemp -d "$lab/controllers.XXXXXXXX")
    trap 'rm -rf "$overlay"' EXIT
    download_manifests
    cp "$delivery_dir/git.yaml" "$overlay/"
    echo "images:" > "$overlay/kustomization.yaml"
    while read -r name source; do
        publish_image "$name" "$source" "${source%@*}"
    done < "$delivery_dir/images.lock"
    cp "$overlay/kustomization.yaml" "$overlay/mirrors"
    for name in argocd argo-rollouts; do
        kube create namespace "$name" --dry-run=client -o yaml | kube apply -f -
    done
    printf 'resources: [argocd.yaml, git.yaml]\n' >> "$overlay/kustomization.yaml"
    kubectl kustomize "$overlay" | kube -n argocd apply --server-side -f -
    cp "$overlay/mirrors" "$overlay/kustomization.yaml"
    printf 'resources: [rollouts.yaml]\n' >> "$overlay/kustomization.yaml"
    kubectl kustomize "$overlay" | kube -n argo-rollouts apply --server-side -f -
    configure_metrics
    kube -n argo-rollouts rollout status deploy/argo-rollouts --timeout=180s
    kube -n argocd rollout status statefulset/argocd-application-controller --timeout=180s
    for name in releases argocd-redis argocd-repo-server; do
        kube -n argocd rollout status deployment/"$name" --timeout=180s
    done
    kube -n kube-system rollout status deployment/metrics-server --timeout=180s
    kube wait --for=condition=Available apiservice/v1beta1.metrics.k8s.io --timeout=120s
)

configure_metrics() {
    # kind's kubelet certificate covers its DNS name. Trust its public CA only.
    local ip
    ip=$(kube get node "$node" -o jsonpath='{.status.addresses[?(@.type=="InternalIP")].address}')
    docker exec "$node" cat /var/lib/kubelet/pki/kubelet.crt |
        awk '/BEGIN CERTIFICATE/{n++} n==2' | openssl x509 -out "$overlay/ca.crt"
    cp "$overlay/mirrors" "$overlay/kustomization.yaml"
    cat >> "$overlay/kustomization.yaml" <<EOF
resources: [metrics.yaml]
configMapGenerator:
  - name: taxi-kubelet-ca
    namespace: kube-system
    files: [ca.crt]
patches:
  - target: {kind: Deployment, name: metrics-server}
    patch: |-
      - op: add
        path: /spec/template/spec/hostAliases
        value: [{ip: "$ip", hostnames: ["$node"]}]
      - op: replace
        path: /spec/template/spec/containers/0/args/2
        value: --kubelet-preferred-address-types=Hostname
      - op: add
        path: /spec/template/spec/containers/0/args/-
        value: --kubelet-certificate-authority=/kubelet/ca.crt
      - op: add
        path: /spec/template/spec/volumes/-
        value: {name: ca, configMap: {name: taxi-kubelet-ca}}
      - op: add
        path: /spec/template/spec/containers/0/volumeMounts/-
        value: {name: ca, mountPath: /kubelet, readOnly: true}
EOF
    kubectl kustomize "$overlay" | kube apply --server-side -f -
}

delivery() {
    case "$1" in
        controllers) install_controllers ;;
        green) start_green ;;
        drill) with_client drill ;;
        scale) with_client scale_check ;;
        security) source "$delivery_dir/security.sh"; with_client security_check ;;
        recovery) with_client recovery_check ;;
    esac
}

recovery_check() {
    .venvs/green/bin/python "$base/recovery.py" "$report"
}
