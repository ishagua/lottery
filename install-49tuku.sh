#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
python3 build.py
exec python3 49tuku-v2.0.zip
