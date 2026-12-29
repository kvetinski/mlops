#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/.."
if [[ $# -gt 1 || ( $# -eq 1 && "$1" != "--live" ) ]]; then
    echo "Usage: bash module05/run_checks.sh [--live]" >&2
    exit 2
fi

python=.venvs/monitoring/bin/python
.venvs/tools/bin/uv pip check --no-cache --python "$python"
"$python" -m pytest -q module05/tests
if [[ $# -eq 1 ]]; then
    "$python" module05/src/check_monitoring.py
fi
