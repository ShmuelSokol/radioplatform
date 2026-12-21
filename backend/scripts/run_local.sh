#!/bin/bash
# Run the backend locally in the background with a size-capped log.
# Output goes to <repo>/logs/backend.log, rotated at 100 MB, 4 old copies kept
# (about 500 MB at most). Never redirect uvicorn straight into a file: a local
# backend did that and wrote 45 GB in 35 days (2026-12-21).
#
#   backend/scripts/run_local.sh          # start on 127.0.0.1:8000
#   tail -f logs/backend.log
set -euo pipefail
BACKEND="$(cd "$(dirname "$0")/.." && pwd)"
LOG_DIR="${LOG_DIR:-$BACKEND/../logs}"
mkdir -p "$LOG_DIR"
cd "$BACKEND"
nohup bash -c 'uv run uvicorn app.main:app --host 127.0.0.1 --port "${PORT:-8000}" 2>&1 \
  | python3 scripts/capped_log.py "$0/backend.log"' "$LOG_DIR" >/dev/null 2>&1 &
echo "backend started; log: $(cd "$LOG_DIR" && pwd)/backend.log"
