#!/usr/bin/env bash
# Run the whole SIL restaurant locally without Docker (one uvicorn per service).
# Usage: scripts/dev-sil.sh start|stop
set -euo pipefail
cd "$(dirname "$0")/.."
PY=${PY:-.venv/bin/python}
mkdir -p .run data
export PYTHONPATH=. CLOCK_MODE=remote CLOCK_URL=http://localhost:8001 HUB_URL=http://localhost:8000 \
       GRAB_URL=http://localhost:8002 FOODPANDA_URL=http://localhost:8003 DATABASE_URL=${DATABASE_URL:-sqlite:///data/hub.db}
svc() { # name module port
  nohup $PY -m uvicorn "$2" --port "$3" --log-level warning > ".run/$1.log" 2>&1 &
  echo $! > ".run/$1.pid"; echo "started $1 on :$3"
}
case "${1:-start}" in
  start)
    svc clock sil.clock_service:app 8001
    svc hub hub.app:app 8000
    svc mock-grab sil.mock_grab:app 8002
    svc mock-foodpanda sil.mock_foodpanda:app 8003
    svc order-gen sil.order_gen:app 8004
    svc staff-sim sil.staff_sim:app 8005 ;;
  stop)
    for f in .run/*.pid; do kill "$(cat "$f")" 2>/dev/null || true; rm -f "$f"; done; echo stopped ;;
esac
