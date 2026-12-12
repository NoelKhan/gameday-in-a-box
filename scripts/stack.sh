#!/usr/bin/env bash
# Bring the drill stack up or down: streamlab's compose file plus compose.gameday.yaml.
# Usage: scripts/stack.sh up|down|ps|logs|config
#   STREAMLAB_DIR   streamlab checkout (default: ../streamlab next to this folder)
#   GAMEDAY_PROFILES=logs   also start Loki
#   GAMEDAY_BUILD=1         rebuild the streamlab API image even if it exists
set -euo pipefail
cd "$(dirname "$0")/.."
GAMEDAY_DIR=$PWD
export GAMEDAY_DIR
STREAMLAB_DIR=${STREAMLAB_DIR:-$GAMEDAY_DIR/../streamlab}
if [ ! -f "$STREAMLAB_DIR/infra/compose.yaml" ]; then
  echo "streamlab not found at $STREAMLAB_DIR: clone https://github.com/NoelKhan/streamlab next to this folder or set STREAMLAB_DIR" >&2
  exit 2
fi
export COMPOSE_PROJECT_NAME=gameday
PROFILE_ARGS=()
GAMEDAY_PROFILES=${GAMEDAY_PROFILES:-}
for p in ${GAMEDAY_PROFILES//,/ }; do PROFILE_ARGS+=(--profile "$p"); done
compose() { docker compose -f "$STREAMLAB_DIR/infra/compose.yaml" -f "$GAMEDAY_DIR/compose.gameday.yaml" ${PROFILE_ARGS[@]+"${PROFILE_ARGS[@]}"} "$@"; }

OBS=(gd-prometheus gd-alertmanager gd-grafana)
[[ " ${GAMEDAY_PROFILES:-} " == *logs* ]] && OBS+=(gd-loki)

case "${1:-}" in
  up)
    compose up -d --wait postgres
    compose exec -T postgres psql -U streamlab -d streamlab -tAc "select 1 from pg_database where datname='streamlab_app'" | grep -q 1 \
      || compose exec -T postgres psql -U streamlab -d streamlab -c 'create database streamlab_app'
    if [ "${GAMEDAY_BUILD:-0}" = 1 ] || ! docker image inspect streamlab-backend:dev >/dev/null 2>&1; then
      compose build api
    fi
    compose up -d --no-deps toxiproxy
    compose up -d --no-deps --wait api "${OBS[@]}"
    echo "stack up: api http://127.0.0.1:18080  prometheus :19090  alertmanager :19093  grafana :13001  toxiproxy :18474"
    ;;
  down)
    compose --profile app --profile logs down -v --remove-orphans
    ;;
  ps) compose ps ;;
  logs) shift; compose logs "$@" ;;
  config) compose config ;;
  *) sed -n 2,6p "$0"; exit 64 ;;
esac
