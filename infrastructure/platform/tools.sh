#!/usr/bin/env bash
# Install the Linux amd64 clients locally without changing PATH or ~/.kube.
set -euo pipefail
umask 077
cd "$(dirname "$0")/../.."
[[ $(uname -sm) == 'Linux x86_64' ]] || { echo 'This lab requires Linux amd64.' >&2; exit 1; }
mkdir -p build/platform/bin
cd build/platform/bin

install_client() (
    name=$1 url=$2 digest=$3
    if [[ -x "$name" ]] && echo "$digest  $name" | sha256sum --check --status; then
        return
    fi
    tmp=$(mktemp "./$name.XXXXXXXX")
    trap 'rm -f "$tmp"' EXIT
    curl --fail --silent --show-error --location --retry 3 --max-time 180 "$url" -o "$tmp"
    echo "$digest  $tmp" | sha256sum --check -
    chmod 700 "$tmp"
    mv -f "$tmp" "$name"
)

install_client kind https://github.com/kubernetes-sigs/kind/releases/download/v0.33.0/kind-linux-amd64 \
    aee6151561422756b764a4ae28e7f44cda5af5a9eead3cc9985112b1de8d8e0d
install_client kubectl https://dl.k8s.io/release/v1.36.4/bin/linux/amd64/kubectl \
    8b8f088da2dab964f853b38464033b1be15ede2839eca751482357c45abdd05a
