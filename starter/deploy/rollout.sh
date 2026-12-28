#!/bin/sh
# Xunlu release helper. Every step is one replica at a time so the other
# replica keeps serving traffic; health gates use each container's own readyz.
set -eu
ROOT=$(cd "$(dirname "$0")/.." && pwd)
cd "$ROOT"
mkdir -p .runtime

PROJECT=${XUNLU_PROJECT:-xunlu}
EDGE_PORT=${XUNLU_EDGE_PORT:-8080}
API_A_PORT=${XUNLU_API_A_PORT:-18081}
API_B_PORT=${XUNLU_API_B_PORT:-18082}
NATS_PORT=${XUNLU_NATS_PORT:-14222}

set_profile() {
  printf 'XUNLU_PROFILE=%s\nXUNLU_PROJECT=%s\nXUNLU_EDGE_PORT=%s\nXUNLU_API_A_PORT=%s\nXUNLU_API_B_PORT=%s\nXUNLU_NATS_PORT=%s\n' \
    "$1" "$PROJECT" "$EDGE_PORT" "$API_A_PORT" "$API_B_PORT" "$NATS_PORT" > .runtime/profile.env
  cp "deploy/nginx/nginx.$1.conf.template" .runtime/nginx.conf.template
}

compose() {
  docker compose --env-file .runtime/profile.env -f compose.yml "$@"
}

reload_edge() {
  compose exec -T edge sh -c '/docker-entrypoint.d/40-xunlu-config.sh && nginx -t && nginx -s reload'
  sleep 2
}

wait_healthy() {
  svc=$1
  limit=${2:-150}
  i=0
  while [ "$i" -lt "$limit" ]; do
    cid=$(compose ps -q "$svc" 2>/dev/null || true)
    if [ -n "$cid" ]; then
      st=$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' "$cid" 2>/dev/null || true)
      if [ "$st" = "healthy" ]; then
        echo "healthy: $svc"
        return 0
      fi
    fi
    i=$((i + 1))
    sleep 1
  done
  echo "timeout waiting for $svc" >&2
  compose logs --tail=40 "$svc" >&2 || true
  return 1
}

cmd_cold_up() {
  set_profile v332
  compose build
  compose up -d
  wait_healthy postgres 240
  wait_healthy api-a 180
  wait_healthy api-b 180
  wait_healthy edge 120
  echo "cold-up complete: v3.3.2 baseline is serving"
}

cmd_upgrade() {
  set_profile v340
  compose build api-a api-b ingest notify
  echo "rolling: api-a -> v3.4.0"
  compose up -d --no-deps api-a
  wait_healthy api-a 180
  echo "rolling: api-b -> v3.4.0"
  compose up -d --no-deps api-b
  wait_healthy api-b 180
  compose up -d --no-deps ingest notify
  reload_edge
  echo "upgrade complete: v3.4.0 is serving"
}

cmd_rollback() {
  set_profile v332
  compose build api-a api-b ingest notify
  echo "rollback: api-a -> v3.3.2"
  compose up -d --no-deps api-a
  wait_healthy api-a 180
  echo "rollback: api-b -> v3.3.2"
  compose up -d --no-deps api-b
  wait_healthy api-b 180
  compose up -d --no-deps ingest notify
  reload_edge
  echo "rollback complete: v3.3.2 is serving"
}

cmd_down() {
  set_profile v332
  compose down -v --remove-orphans
}

cmd_ps() {
  compose ps
}

case "${1:-}" in
  cold-up) cmd_cold_up ;;
  upgrade) cmd_upgrade ;;
  rollback) cmd_rollback ;;
  down) cmd_down ;;
  ps) cmd_ps ;;
  wait-healthy) wait_healthy "$2" "${3:-150}" ;;
  *) echo "usage: rollout.sh cold-up|upgrade|rollback|down|ps|wait-healthy <svc>" >&2; exit 2 ;;
esac