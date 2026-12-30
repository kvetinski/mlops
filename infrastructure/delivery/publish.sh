#!/usr/bin/env bash
image_policy() {
    local revision
    revision=$(jq -er .revision "$lab/fixture.json")
    .venvs/green/bin/python -m ci.image_policy "$1" "$state" taxi-green "$2" "$revision" "${3:-}"
}

# Called only for the two images built and pushed by this lab.
sign_build() (
    local spec
    spec=$(mktemp "$lab/build-spec.XXXXXXXX")
    trap 'rm -f "$spec"' EXIT
    .venvs/green/bin/python -m ci.workload bind-green "$lab/fixture.json" "$1" "$2" > "$spec"
    image_policy sign "$spec"
)

admission_probe() {
    kubectl set image --local -f "$delivery_dir/client.yaml" "client=$1" -o json |
        jq '.metadata.name="image-policy-check"' |
        kube create --dry-run=server -f -
}

approve_release() {
    local patch error image
    patch=$(image_policy verify "$1")
    if error=$(admission_probe "$repo@sha256:$(printf '%064d' 0)" 2>&1) ||
        [[ "$error" != *"Image lacks a verified platform signature"* ]]; then
        fail "Expected unsigned image denial, got $error"
    fi
    kube -n taxi-platform patch configmap approved-images --type=merge -p "$patch"
    image=$(jq -er '.repository + "@" + .digest' "$1")
    # Wait for admission's parameter cache before giving this revision to Argo CD.
    for _ in {1..10}; do
        if admission_probe "$image"; then return 0; fi
        sleep 1
    done
    fail "Verified image was not admitted"
}

# A failed synthetic candidate must no longer be runnable after recovery.
revoke_drill_image() {
    local spec=$report/revoke.json patch error
    .venvs/green/bin/python -m ci.workload bind-green "$lab/fixture.json" "$rejected" "$1" > "$spec"
    patch=$(kube -n taxi-platform get configmap approved-images -o json |
        jq -ec --arg image "taxi-green/$repo@$rejected" \
            '{data:(.data | with_entries(select(.value==$image)) | map_values(null))}')
    kube -n taxi-platform patch configmap approved-images --type=merge -p "$patch"
    for _ in {1..10}; do
        if ! error=$(admission_probe "$repo@$rejected" 2>&1) &&
            [[ "$error" == *"Image lacks a verified platform signature"* ]]; then
            image_policy revoked "$spec"
            echo "Revoked the fault image and confirmed admission denial"
            return 0
        fi
        sleep 1
    done
    fail "Could not confirm fault image revocation"
}

# Send only the chart and release values into a private, read-only Git service.
publish_release() (
    local digest=$1 release=$2 work dest
    work=$(mktemp -d "$lab/release.XXXXXXXX")
    trap 'rm -rf "$work"' EXIT
    dest=$work/chart
    mkdir -p "$dest"
    cp -r "$delivery_dir/chart/." "$dest/"
    .venvs/green/bin/python -m ci.workload bind-green "$lab/fixture.json" "$digest" "$release" > "$dest/release.json"
    helm lint "$dest" -f "$dest/release.json"
    helm template green "$dest" -f "$dest/release.json" |
        kube -n taxi-green apply --dry-run=server -f - >/dev/null
    approve_release "$dest/release.json"
    tar -C "$dest/.." -cf - chart | kube -n argocd exec -i deploy/releases -- sh -ec '
        dir=$(mktemp -d)
        tar -xf - -C "$dir"
        export GIT_DIR=/repo/green.git GIT_WORK_TREE=$dir
        git add -A
        if ! git diff --cached --quiet; then
            git -c user.name=Taxi -c user.email=taxi@localhost commit -q -m "Deploy $1"
        fi
        git rev-parse HEAD
        rm -rf "$dir"
    ' sh "$release" > "$lab/commit"
    local commit
    commit=$(cat "$lab/commit")
    [[ "$commit" =~ ^[0-9a-f]{40}$ ]] || fail "Invalid release commit"
    image_policy published "$dest/release.json" "$commit"
    echo "Release $release at $commit"
    if [[ -n "${report:-}" ]]; then
        local committed
        committed=$(kube -n argocd exec deploy/releases -- git --git-dir=/repo/green.git show -s --format=%ct "$commit")
        jq -c --arg commit "$commit" --argjson committed "$committed" \
            '. + {commit:$commit, committedAt:$committed}' "$dest/release.json" >> "$report/releases.jsonl"
    fi
    kube apply -f "$delivery_dir/application.yaml"
    kube -n argocd annotate application green argocd.argoproj.io/refresh=hard --overwrite
    kube -n argocd wait --for="jsonpath={.status.sync.revision}=$commit" application/green --timeout=120s
    kube -n argocd wait --for=jsonpath='{.status.sync.status}'=Synced application/green --timeout=120s
)
