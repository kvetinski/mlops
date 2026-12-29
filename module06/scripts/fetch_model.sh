#!/usr/bin/env bash
# Only install the course model after verifying its pinned digest.
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../.."

model=module04/homework/model.bin
checksum=module06/homework/model.sha256
revision=1cf2248a803bf8a2685f87941a679eca2712516d
url="https://raw.githubusercontent.com/DataTalksClub/mlops-zoomcamp/$revision/cohorts/2025/04-deployment/homework/model.bin"

if [[ ! -e "$model" ]]; then
    tmp="$(mktemp "$model.XXXXXXXX")"
    trap 'rm -f "$tmp"' EXIT
    curl --fail --location --silent --show-error --retry 3 "$url" --output "$tmp"
    read -r expected _ < "$checksum"
    printf '%s  %s\n' "$expected" "$tmp" | sha256sum --check -
    chmod 644 "$tmp"
    ln "$tmp" "$model"
fi
sha256sum --check "$checksum"
