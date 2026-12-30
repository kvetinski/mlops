#!/usr/bin/env bash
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
    echo "Release $release at $commit"
    if [[ -n "${report:-}" ]]; then
        jq -c --arg commit "$commit" '. + {commit:$commit}' "$dest/release.json" >> "$report/releases.jsonl"
    fi
    kube apply -f "$delivery_dir/application.yaml"
    kube -n argocd annotate application green argocd.argoproj.io/refresh=hard --overwrite
    kube -n argocd wait --for="jsonpath={.status.sync.revision}=$commit" application/green --timeout=120s
    kube -n argocd wait --for=jsonpath='{.status.sync.status}'=Synced application/green --timeout=120s
)
