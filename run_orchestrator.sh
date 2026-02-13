#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

VENV_PY="./.venv/bin/python"
PY="$VENV_PY"

if [[ ! -x "$VENV_PY" ]]; then
  PY="python3"
  echo "[AI-Orchestrator] No venv detected. Running setup..."
  "$PY" setup.py --skip-key-setup --system-deps --ui-deps --yes
  if [[ -x "$VENV_PY" ]]; then
    PY="$VENV_PY"
  fi
fi

echo "[AI-Orchestrator] Launching orchestrator..."
exec "$PY" orchestrator.py "$@"
