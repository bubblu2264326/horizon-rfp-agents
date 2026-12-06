#!/usr/bin/env bash
# Install pinned infrastructure tools into ${TOOLS_DIR:-.tools/bin}, verifying each download against
# a SHA-256 recorded here (taken from the projects' official GitHub release checksum files).
# A tampered or re-tagged release fails the build instead of running.
# Usage: scripts/ci/install-tools.sh [tool ...]   (default: all)   Linux x86_64 only.
set -euo pipefail

TOOLS_DIR="${TOOLS_DIR:-$(pwd)/.tools/bin}"
mkdir -p "$TOOLS_DIR"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT

# name | url | sha256 | path inside archive ("-" = the file itself is the binary)
TOOLS=(
  "actionlint|https://github.com/rhysd/actionlint/releases/download/v1.7.12/actionlint_1.7.12_linux_amd64.tar.gz|8aca8db96f1b94770f1b0d72b6dddcb1ebb8123cb3712530b08cc387b349a3d8|actionlint"
  "kubeconform|https://github.com/yannh/kubeconform/releases/download/v0.8.0/kubeconform-linux-amd64.tar.gz|9bc2bffbf71f261128533edaf912153948b7ff238f9a531ae6d34466ec287883|kubeconform"
  "kustomize|https://github.com/kubernetes-sigs/kustomize/releases/download/kustomize%2Fv5.8.3/kustomize_v5.8.3_linux_amd64.tar.gz|cb9e31198d3f63b44848bd0afc4c8efc56e6cfef9c93a4a39a211940e6decd61|kustomize"
  "hadolint|https://github.com/hadolint/hadolint/releases/download/v2.15.1/hadolint-linux-x86_64|c7187db94eeeeca956519a6af171adc31453941a1e777961f6e680f697c8c507|-"
  "caddy|https://github.com/caddyserver/caddy/releases/download/v2.11.9/caddy_2.11.9_linux_amd64.tar.gz|5b8cb7faf8726a2028ad96a66e54e6e81e8f361bc6175e5d22bbd997cc5177fb|caddy"
  "k6|https://github.com/grafana/k6/releases/download/v2.4.0/k6-v2.4.0-linux-amd64.tar.gz|5a5ecf23529ccf93135bc7e5b0c1cd5126ecf5f2672e22eed1556a0ab74abb87|k6-v2.4.0-linux-amd64/k6"
  "trivy|https://github.com/aquasecurity/trivy/releases/download/v0.77.0/trivy_0.77.0_Linux-64bit.tar.gz|c9504e6ff8184b91e8e7266c84ad8538f76347f1e5488e07cb083855883cd9a6|trivy"
)

want=("$@")
for entry in "${TOOLS[@]}"; do
  IFS='|' read -r name url sha inner <<<"$entry"
  if ((${#want[@]})) && [[ ! " ${want[*]} " == *" $name "* ]]; then continue; fi
  if [[ -x "$TOOLS_DIR/$name" ]]; then echo "ok   $name (cached)"; continue; fi
  file="$work/$(basename "$url")"
  curl -fsSL --retry 3 -o "$file" "$url"
  echo "$sha  $file" | sha256sum -c --quiet - || { echo "checksum mismatch for $name" >&2; exit 1; }
  if [[ "$inner" == "-" ]]; then
    install -m 0755 "$file" "$TOOLS_DIR/$name"
  else
    tar -xzf "$file" -C "$work" "$inner"
    install -m 0755 "$work/$inner" "$TOOLS_DIR/$name"
  fi
  echo "ok   $name"
done
echo "tools in $TOOLS_DIR"
