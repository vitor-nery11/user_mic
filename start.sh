#!/usr/bin/env bash
set -e

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

if [ ! -d "$ROOT_DIR/frontend/dist" ]; then
  echo "Compilando frontend React..."
  (cd "$ROOT_DIR/frontend" && npm install && npm run build)
fi

cd "$ROOT_DIR/backend"
if [ ! -d ".venv" ]; then
  echo "Criando ambiente virtual Python..."
  python3 -m venv .venv
  .venv/bin/pip install -r requirements.txt
fi

(sleep 2 && xdg-open "https://127.0.0.1:8443/pc" >/dev/null 2>&1 || true) &
PYTHONPATH=src .venv/bin/python -u -m celular_mic.main "$@"
