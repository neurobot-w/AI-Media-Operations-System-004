#!/usr/bin/env bash
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"
PYTHON="${PYTHON:-$ROOT/.venv/bin/python}"
if [[ ! -x "$PYTHON" ]]; then
  echo "Missing .venv; create it and install apps/api/requirements-dev.lock first." >&2
  exit 1
fi

"$PYTHON" -m ruff check apps/api/app apps/api/tests
"$PYTHON" -m ruff format --check apps/api/app apps/api/tests
"$PYTHON" -m mypy apps/api/app
"$PYTHON" -m pytest -q

cd "$ROOT/apps/web"
npm run typecheck
npm run lint
npm test
npm run build
