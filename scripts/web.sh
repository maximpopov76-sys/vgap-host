#!/usr/bin/env bash
# Start the local VGA Planets web control panel (FastAPI + Svelte).
#
#   ./scripts/web.sh              # http://127.0.0.1:8000
#   PORT=9000 ./scripts/web.sh    # another port
#
# The script is self-installing: it creates .venv, installs the optional web
# dependencies, installs the frontend packages and builds the SPA when needed.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

HOST="${HOST:-127.0.0.1}"
PORT="${PORT:-8000}"

if [ ! -x .venv/bin/python ]; then
  echo "==> creating .venv"
  uv venv .venv --python 3.12
fi

if ! .venv/bin/python -c 'import fastapi, multipart' >/dev/null 2>&1; then
  echo "==> installing web dependencies"
  uv pip install --python .venv/bin/python -e '.[web]' httpx2
fi

if [ ! -d web/frontend/node_modules ]; then
  echo "==> installing frontend packages"
  (cd web/frontend && npm install --no-audit --no-fund)
fi

echo "==> building frontend"
(cd web/frontend && npm run build >/dev/null)

echo "==> serving on http://$HOST:$PORT (Ctrl+C to stop)"
exec .venv/bin/python -m uvicorn web.backend.app:app --host "$HOST" --port "$PORT" "$@"
