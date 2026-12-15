#!/usr/bin/env bash
# deploy/smoke.sh — start gateway + redis via compose, wait for /health, then
# curl /health, /v1/models and /quota expecting HTTP 200. Prints PASS/FAIL and
# exits 0/1. No provider keys are needed: the gateway uses NullUpstream and a
# local mock registry/ledger, so nothing leaves the host.
#
# Usage:
#   bash deploy/smoke.sh            # up + smoke, leave services running
#   bash deploy/smoke.sh --down     # up + smoke, then tear the stack down
#
# The script creates deploy/.env from .env.example if missing and fills only the
# two mandatory passwords with local throwaway values. Provider keys are never
# required or read.

set -uo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
COMPOSE_FILE="$SCRIPT_DIR/docker-compose.yml"
ENV_FILE="$SCRIPT_DIR/.env"
BASE_URL="http://localhost:8000"
PLACEHOLDER="throwaway_localhost_not_for_prod"

dc() {
  docker compose \
    --project-directory "$SCRIPT_DIR" \
    -f "$COMPOSE_FILE" \
    --env-file "$ENV_FILE" \
    "$@"
}

ensure_env() {
  if [[ ! -f "$ENV_FILE" ]]; then
    echo ">>> No .env found, copying .env.example"
    cp "$SCRIPT_DIR/.env.example" "$ENV_FILE"
  fi
  local var
  for var in REDIS_PASSWORD POSTGRES_PASSWORD; do
    if ! grep -Eq "^${var}=.+" "$ENV_FILE"; then
      sed -i "/^${var}=$/d" "$ENV_FILE"
      printf '%s=%s\n' "$var" "$PLACEHOLDER" >>"$ENV_FILE"
      echo ">>> Filled $var with a local throwaway placeholder"
    fi
  done
}

up() {
  echo ">>> Bringing up gateway + redis (postgres starts as a dependency)"
  dc up -d --wait gateway redis
}

down() {
  echo ">>> Tearing down"
  dc down --remove-orphans
}

wait_http() {
  local url="$1" tries="${2:-60}" i code
  echo ">>> Waiting for $url (max ${tries}s)"
  for ((i = 1; i <= tries; i++)); do
    code="$(curl -sS -o /dev/null -w '%{http_code}' --max-time 3 "$url" 2>/dev/null || true)"
    if [[ "$code" == "200" ]]; then
      echo ">>> $url is responding"
      return 0
    fi
    sleep 1
  done
  echo ">>> $url did not return 200 in ${tries}s"
  return 1
}

check_endpoint() {
  local path="$1" code
  code="$(curl -sS -o /dev/null -w '%{http_code}' --max-time 5 "${BASE_URL}${path}" 2>/dev/null || true)"
  if [[ "$code" == "200" ]]; then
    echo ">>> ${path}: PASS (200)"
    return 0
  fi
  echo ">>> ${path}: FAIL (HTTP ${code:-000})"
  return 1
}

main() {
  local tear_down=0
  case "${1:-}" in
    --down) tear_down=1 ;;
    "") ;;
    -h | --help)
      echo "Usage: bash $0 [--down]"
      exit 0
      ;;
    *)
      echo "Unknown argument: $1" >&2
      echo "Usage: bash $0 [--down]" >&2
      exit 2
      ;;
  esac

  ensure_env

  local rc=1 failed=0
  if up; then
    if wait_http "${BASE_URL}/health"; then
      check_endpoint "/health" || failed=1
      check_endpoint "/v1/models" || failed=1
      check_endpoint "/quota" || failed=1
      if [[ "$failed" -eq 0 ]]; then
        rc=0
      fi
    fi
  else
    echo ">>> compose up failed"
  fi

  if [[ "$tear_down" -eq 1 ]]; then
    down || true
  fi

  if [[ "$rc" -eq 0 ]]; then
    echo "=== PASS ==="
  else
    echo "=== FAIL ==="
  fi
  exit "$rc"
}

main "$@"
