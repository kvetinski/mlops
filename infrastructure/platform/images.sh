#!/usr/bin/env bash
# Mirror images from the host so the node only needs the local registry.
publish_image() {
    local name=$1 source=$2 upstream=${3:-} tag digest ref
    tag=localhost:5001/taxi/$name
    ref=$tag:lab
    if [[ "$name" == mlflow ]]; then
        ref=$tag:3.17.2
        mkdir "$overlay/build"
        cp "$base/Dockerfile" "$root/pyproject.toml" "$root/uv.lock" "$overlay/build/"
        docker build --network "${DOCKER_BUILD_NETWORK:-default}" -t "$ref" "$overlay/build"
    else
        docker image inspect "$source" >/dev/null 2>&1 || docker pull "$source"
        docker tag "$source" "$ref"
    fi
    docker push "$ref" >"$state/push.log" || { cat "$state/push.log" >&2; fail "Push failed: $name"; }
    digest=$(awk '/digest: sha256:/ {print $3}' "$state/push.log")
    [[ "$digest" =~ ^sha256:[[:xdigit:]]{64}$ ]] || fail "Missing registry digest for $name"
    echo "$name -> $digest"
    if [[ -n "$upstream" ]]; then
        printf '  - name: %s\n    newName: %s\n    digest: %s\n' "$upstream" "$tag" "$digest" >> "$overlay/kustomization.yaml"
        return
    fi
    printf '  - name: %s\n    digest: %s\n' "$tag" "$digest" >> "$overlay/kustomization.yaml"
}

publish_images() {
    printf 'resources: [manifests]\nimages:\n' > "$overlay/kustomization.yaml"
    while read -r name source; do
        [[ -n "$name" && "$name" != \#* ]] || continue
        publish_image "$name" "$source"
    done < "$base/images.lock"
    publish_image mlflow local
}
