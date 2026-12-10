#!/usr/bin/env bash
# One-command demo: canned gold-set answers with charts. No Ollama, no BigQuery, no credentials.
#   bash scripts/demo.sh [role] [port]      role: exec | analyst (default) ; vendor_manager needs --scope
set -euo pipefail
cd "$(dirname "$0")/.."
ROLE="${1:-analyst}"; PORT="${2:-8000}"
[ -f .venv/bin/activate ] || python3 -m venv .venv
# shellcheck disable=SC1091
source .venv/bin/activate
python -c "import fastapi, uvicorn, sqlglot, yaml" 2>/dev/null || pip install -q -r requirements.txt
echo "Demo (replay mode, synthetic data) at http://127.0.0.1:${PORT}  role=${ROLE}  (Ctrl-C to stop)"
exec python -m app --replay --role "$ROLE" --port "$PORT"
