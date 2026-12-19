#!/usr/bin/env bash
# Live smart-glasses demo: bubble tea rush with bots on the other stations.
# Usage: scripts/demo-glass.sh [human_worker=w2] [scale=2] [scenario=boba_rush]
# Then open http://localhost:8000/#/glass/<human_worker>
set -euo pipefail
cd "$(dirname "$0")/.."
HUMAN=${1:-w2}; SCALE=${2:-2}; SCENARIO=${3:-boba_rush}
scripts/dev-sil.sh stop >/dev/null 2>&1 || true
GLASS_BOTS=${GLASS_BOTS:-w1} scripts/dev-sil.sh start >/dev/null
sleep 4
j() { curl -s -XPOST "localhost:$1$2" -H 'content-type: application/json' -d "$3" >/dev/null; }
j 8001 /clock/reset "{\"start\":0,\"scale\":$SCALE,\"paused\":true}"
sleep 1.5
j 8000 /admin/reset "{\"scenario\":\"$SCENARIO\",\"policy\":\"hub\",\"humans\":[\"$HUMAN\"]}"
j 8002 /sim/reset '{}'; j 8003 /sim/reset '{}'
sleep 2
j 8004 /run "{\"scenario\":\"$SCENARIO\",\"seed\":1004}"
j 8001 /clock/resume '{}'
echo "Demo running ($SCENARIO at ${SCALE}x). Glasses: http://localhost:8000/#/glass/$HUMAN   Manager: http://localhost:8000/#/manager"
