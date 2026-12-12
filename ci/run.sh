#!/usr/bin/env bash
# shellcheck disable=SC2329  # stage_* functions are called indirectly
# gameday-in-a-box local CI. Usage: ci/run.sh [--fast]   (STAGES=a,b to pick stages)
#   fast : preflight, static, unit (replays recorded Prometheus/Alertmanager answers; no Docker)
#   full : fast + drill (one real drill on the overlay stack; skips without Docker or streamlab)
set -uo pipefail
cd "$(dirname "$0")/.." || exit 1
ROOT=$PWD
FAST=0
for a in "$@"; do
  case "$a" in
    --fast) FAST=1 ;;
    -h|--help) sed -n 3,5p "$0"; exit 0 ;;
    *) echo "unknown option: $a" >&2; exit 64 ;;
  esac
done
if [ -n "${STAGES:-}" ]; then
  IFS=',' read -r -a RUN_STAGES <<<"$STAGES"
elif [ "$FAST" = 1 ]; then
  RUN_STAGES=(preflight static unit)
else
  RUN_STAGES=(preflight static unit drill)
fi

RUN_ID="$(date +%Y%m%d-%H%M%S)"
OUT="$ROOT/.data/ci/$RUN_ID"
mkdir -p "$OUT"
PY="${GAMEDAY_PYTHON:-$ROOT/.venv/bin/python}"
BASE_PY="${GAMEDAY_BASE_PYTHON:-}"
if [ -z "$BASE_PY" ]; then
  for c in /usr/local/bin/python3.13 python3; do
    if command -v "$c" >/dev/null 2>&1; then BASE_PY=$c; break; fi
  done
fi
export PYTHONPYCACHEPREFIX="$ROOT/.data/pycache"
export PIP_CACHE_DIR="$ROOT/.data/pip-cache"
RESULTS=()
FAILED=0

stage_preflight() {
  if [ ! -x "$PY" ]; then
    echo "creating .venv from $BASE_PY"
    "$BASE_PY" -m venv "$ROOT/.venv" || return 1
    PY="$ROOT/.venv/bin/python"
  fi
  "$PY" -c 'import sys; assert sys.version_info >= (3, 10), sys.version; print(sys.version)' || return 1
  if ! "$PY" -c 'import gameday, pytest, yaml' 2>/dev/null || [ ! -x "$ROOT/.venv/bin/ruff" ]; then
    "$PY" -m pip install -q -e "${ROOT}[dev]" || return 1
  fi
}

stage_static() {
  "$PY" -m ruff check src tests || return 1
  "$PY" -m gameday validate scenarios/*.yaml || return 1
  "$PY" -m gameday rules --check || return 1
  local promtool=""
  if command -v promtool >/dev/null; then promtool=promtool; fi
  local d=$ROOT
  while [ -z "$promtool" ] && [ "$d" != / ]; do
    [ -x "$d/.local-ci/tools/bin/promtool" ] && promtool="$d/.local-ci/tools/bin/promtool"
    d=$(dirname "$d")
  done
  if [ -n "$promtool" ]; then
    "$promtool" check rules config/rules/drill/*.rules.yml config/rules/gameday.rules.yml || return 1
    "$promtool" check config config/prometheus.yml >/dev/null 2>&1 \
      || "$promtool" check config --syntax-only config/prometheus.yml || return 1
  else
    echo "promtool not found; rule syntax check skipped"
  fi
  if command -v shellcheck >/dev/null; then shellcheck ci/*.sh scripts/*.sh; else echo "shellcheck not installed; skipped"; fi
}

stage_unit() {
  "$PY" -m pytest -q -p no:cacheprovider
}

stage_drill() {
  "$ROOT/ci/drill.sh" "$PY" "$OUT"
}

for s in "${RUN_STAGES[@]}"; do
  if ! declare -F "stage_$s" >/dev/null; then echo "unknown stage: $s" >&2; exit 64; fi
  printf '== %s\n' "$s"
  start=$(date +%s)
  stage_"$s" >"$OUT/$s.log" 2>&1
  rc=$?
  dur=$(( $(date +%s) - start ))
  status=pass
  if [ $rc -eq 0 ] && grep -q '^SKIP:' "$OUT/$s.log"; then status=skip; fi
  if [ $rc -ne 0 ]; then status=fail; FAILED=1; fi
  tail -n 3 "$OUT/$s.log" | sed 's/^/   /'
  printf '   -> %s (%ss)\n' "$status" "$dur"
  RESULTS+=("$s|$status|$dur")
  [ $rc -ne 0 ] && break
done

{
  echo "# gameday-in-a-box CI $RUN_ID"
  echo
  echo "| stage | result | seconds |"
  echo "|---|---|---|"
  for r in "${RESULTS[@]}"; do IFS='|' read -r n st d <<<"$r"; echo "| $n | $st | $d |"; done
  if [ -f "$OUT/drill/report.md" ]; then echo; echo "Drill report: drill/report.md"; fi
} >"$OUT/report.md"
{
  printf '{"run":"%s","ok":%s,"stages":[' "$RUN_ID" "$([ $FAILED = 0 ] && echo true || echo false)"
  sep=""
  for r in "${RESULTS[@]}"; do IFS='|' read -r n st d <<<"$r"; printf '%s{"name":"%s","result":"%s","seconds":%s}' "$sep" "$n" "$st" "$d"; sep=","; done
  printf ']}\n'
} >"$OUT/report.json"
echo "report: $OUT/report.md"
exit $FAILED
