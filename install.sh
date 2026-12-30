#!/bin/sh
# Installs kubesuture to /usr/local/bin, owned by root. Uses sudo when needed.
set -eu

url=https://raw.githubusercontent.com/vikozs/kubesuture/main/kubesuture.py
target=/usr/local/bin/kubesuture

if ! python3 -c 'import yaml' 2>/dev/null; then
    echo "KubeSuture needs Python 3 with PyYAML. Install it first, for example:" >&2
    echo "  python3 -m pip install pyyaml     (or the package python3-yaml)" >&2
    exit 1
fi

tmp=$(mktemp)
trap 'rm -f "$tmp"' EXIT

echo "Downloading KubeSuture..."
curl -fsSL "$url" -o "$tmp"
# An error page or a cut download must not replace a working copy.
python3 "$tmp" --help >/dev/null

if [ "$(id -u)" -eq 0 ]; then
    install -o 0 -g 0 -m 0755 "$tmp" "$target"
else
    sudo install -o 0 -g 0 -m 0755 "$tmp" "$target"
fi
echo "KubeSuture is installed in $target"
