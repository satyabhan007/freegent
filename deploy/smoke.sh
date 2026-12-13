#!/usr/bin/env bash
# deploy/smoke.sh — start gateway+redis, hit /health, /v1/models, /quota,
# exit 0 on PASS, 1 on FAIL. No provider keys needed; uses null upstream and
# zero-cost guard that only checks its own mock registry.
#
# Usage:
#   bash deploy/smoke.sh               # up + smoke, leave running
#   bash deploy/smoke.sh --down        # up, smoke, then bring services down
#
# The script copies .env.example to .env if needed (filling in the mandatory
# REDIS_PASSWORD and POSTGRES_PASSWORD only; other values are placeholders).
# Gateway itself has a NullUpstream and a ZeroCostGuard with a mock registry
# that never requires external provider keys, so smoke works as long as the
# compose stack can bring up gateway + redis.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COMPOSE_FILE="$SCRIPT_DIR/docker-compose.yml"
ENV_FILE="$SCRIPT_DIR/.env"

# --- helpers ---------------------------------------------------------------

cmd_docker_compose() {
  # prefix compose with env vars when the CLI asks for them
  echo "docker compose -f "$COMPOSE_FILE""
}

up() {
  echo ">>> Bringing up gateway + redis (${COMPOSE_FILE})"
  # ensure mandatory env var
  if ! grep -q '^REDIS_PASSWORD=' "$ENV_FILE" 2>/dev/null || grep -q '^REDIS_PASSWORD=$' "$ENV_FILE" 2>/dev/null; then
    echo "REDIS_PASSWORD not set in $ENV_FILE — adding placeholder."
    REDIS_PASSWORD=throwaway_localhost_not_for_prod \
      POSTGRES_PASSWORD=throwaway_localhost_not_for_prod \
      "$(cmd_docker_compose)" up -d --wait
  else
    "$(cmd_docker_compose)" up -d --wait
  fi
}

down() {
  echo ">>> Tearing down"
  "$(cmd_docker_compose)" down
}

wait_healthy() {
  local svc="$1"
  local tries=0
  local max_tries=30
  echo ">>> Waiting for $svc to become healthy (max ${max_tries}s)"
  while [[ $tries -lt $max_tries ]]; do
    if "$(cmd_docker_compose)" ps --services --filter "health=healthy" "$svc" >/dev/null 2>&1; then
      echo ">>> $svc is healthy"
      return 0
    fi
    tries=$((tries + 1))
    sleep 2
  done
  echo ">>> WARNING: $svc did not become healthy within ${max_tries}s"
  return 1
}

run_health() {
  local base="http://localhost:8000"
  echo ">>> Checking /health"
  local code
  code="$(curl -fsS "${base}/health" -o /dev/null -w '%{http_code}')" || true
  if [[ "$code" == "200" ]]; then
    echo ">>> /health: PASS (200)"
  else
    echo ">>> /health: FAIL (HTTP $code)"
    return 1
  fi
}

run_models() {
  local base="http://localhost:8000"
  echo ">>> Checking /v1/models"
  local code
  code="$(curl -fsS "${base}/v1/models" -o /dev/null -w '%{http_code}')" || true
  if [[ "$code" == "200" ]]; then
    echo ">>> /v1/models: PASS (200)"
  else
    echo ">>> /v1/models: FAIL (HTTP $code)"
    return 1
  fi
}

run_quota() {
  local base="http://localhost:8000"
  echo ">>> Checking /quota"
  local code
  code="$(curl -fsS "${base}/quota" -o /dev/null -w '%{http_code}')" || true
  if [[ "$code" == "200" ]]; then
    echo ">>> /quota: PASS (200)"
  else
    echo ">>> /quota: FAIL (HTTP $code)"
    return 1
  fi
}

smoke_all() {
  run_health && run_models && run_quota
}

# --- main ------------------------------------------------------------------

# ensure .env exists with the two mandatory passwords
if [[ ! -f "$ENV_FILE" ]]; then
  echo ">>> No .env file found, copying from .env.example"
  cp "$SCRIPT_DIR/.env.example" "$ENV_FILE"
  # set mandatory placeholders if still empty
  REDIS_PASSWORD=throwaway_localhost_not_for_prod POSTGRES_PASSWORD=throwaway_localhost_not_for_prod \
    sed -i "s|^REDIS_PASSWORD=|REDIS_PASSWORD=throwaway_localhost_not_for_prod|;
            s|^POSTGRES_PASSWORD=|POSTGRES_PASSWORD=throwaway_localhost_not_for_prod|" "$ENV_FILE"
fi

# determine whether to tear down after smoke
keep_up=1
if [[ "${1:-}" == "--down" ]]; then
  keep_up=0
fi

up
wait_healthy gateway
smoke_all
exit_code=$?

if [[ $keep_up -eq 0 ]]; then
  down
fi

if [[ $exit_code -eq 0 ]]; then
  echo "=== PASS ==="
else
  echo "=== FAIL ==="
fi

exit $exit_code
