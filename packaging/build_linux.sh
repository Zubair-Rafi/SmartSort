#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

python3 -m pip install --disable-pip-version-check -r requirements-build.txt
python3 -m PyInstaller --noconfirm --clean packaging/smartsort_linux.spec

echo "Built: dist/SmartSort/SmartSort"
