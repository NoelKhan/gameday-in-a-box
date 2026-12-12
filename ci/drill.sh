#!/usr/bin/env bash
# Optional CI stage: one real drill (dependency-5xx) with every deadline doubled, on a fresh
# overlay stack that is always torn down. Prints SKIP: and exits 0 when it cannot run.
#   GAMEDAY_SKIP_DRILL=1  skip on purpose
set -uo pipefail
PY=$1
OUT=$2
cd "$(dirname "$0")/.." || exit 1
STREAMLAB_DIR=${STREAMLAB_DIR:-$PWD/../streamlab}
export STREAMLAB_DIR

if [ "${GAMEDAY_SKIP_DRILL:-0}" = 1 ]; then echo "SKIP: GAMEDAY_SKIP_DRILL=1"; exit 0; fi
if ! command -v docker >/dev/null || ! docker info >/dev/null 2>&1; then echo "SKIP: Docker not reachable"; exit 0; fi
if [ ! -f "$STREAMLAB_DIR/infra/compose.yaml" ]; then echo "SKIP: no streamlab checkout at $STREAMLAB_DIR"; exit 0; fi
mem=$(docker info --format '{{.MemTotal}}' 2>/dev/null || echo 0)
if [ "${mem:-0}" -lt 2000000000 ]; then echo "SKIP: Docker has under 2 GB of memory"; exit 0; fi
if docker ps --format '{{.Names}}' | grep -q '^gameday-'; then
  echo "SKIP: a gameday stack is already running (scripts/stack.sh down first)"; exit 0
fi

trap 'scripts/stack.sh down >/dev/null 2>&1' EXIT
scripts/stack.sh up || exit 1
"$PY" -m gameday run scenarios/dependency-5xx.yaml --timeout-scale 2 --record --out "$OUT/drill-runs"
rc=$?
run_dir=$(find "$OUT/drill-runs" -mindepth 1 -maxdepth 1 -type d | head -n 1)
if [ -n "$run_dir" ]; then
  mkdir -p "$OUT/drill" && cp "$run_dir"/* "$OUT/drill/"
  sed -n '1,25p' "$OUT/drill/report.md"
fi
exit $rc
