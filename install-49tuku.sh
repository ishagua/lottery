#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
if [[ ${CHECK_ONLY:-0} != 1 && $EUID -ne 0 ]]; then echo '请使用 root 安装'; exit 1; fi
if [[ -f build.py && -f deploy49.py && -f server.py ]]; then
    python3 build.py
    exec python3 49tuku-v2.4.zip
fi
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
cd "$work"
base=https://raw.githubusercontent.com/ishagua/lottery/v2.4/dist/v2.4
curl -fsSL --retry 3 "$base/49tuku-v2.4.zip" -o 49tuku-v2.4.zip
curl -fsSL --retry 3 "$base/SHA256SUMS" -o SHA256SUMS
sha256sum -c SHA256SUMS
python3 49tuku-v2.4.zip
