#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
if [[ ! -x .venv/bin/python ]]; then
  uv venv --python 3.13
  uv pip install -r requirements.txt
fi
if [[ "${1:-}" == "--offline" ]]; then
  shift
else
  .venv/bin/python scripts/fetch.py
fi
.venv/bin/python scripts/build_map.py "$@"
