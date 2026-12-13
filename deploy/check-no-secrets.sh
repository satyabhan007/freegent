#!/usr/bin/env bash
# check-no-secrets.sh — fail non-zero if obvious credentials are committed.
#
# Scans the repository for common API-key / private-key / password-assignment
# patterns. This is a safety net, not a guarantee: pair it with provider-side
# scanning and log redaction (see SECRETS.md).
#
# Usage:
#   bash deploy/check-no-secrets.sh            # scan repo root
#   bash deploy/check-no-secrets.sh <dir>      # scan a specific directory
#
# Exit codes: 0 = clean, 1 = potential secret found, 2 = bad usage.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGET="${1:-$(cd "$SCRIPT_DIR/.." && pwd)}"

if [[ ! -d "$TARGET" ]]; then
  echo "check-no-secrets: not a directory: $TARGET" >&2
  exit 2
fi

# Patterns intentionally avoid matching this script itself (excluded below) and
# the .env.example placeholders (which contain names, never key-shaped values).
patterns=(
  'AIza[0-9A-Za-z_-]{35}'                                   # Google API key
  'gsk_[0-9A-Za-z]{20,}'                                    # Groq
  'sk-or-v1-[0-9A-Za-z]{32,}'                               # OpenRouter
  'sk-[0-9A-Za-z]{32,}'                                     # OpenAI-style
  'AKIA[0-9A-Z]{16}'                                        # AWS access key id
  '-----BEGIN (RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----'    # private keys
  '(API_KEY|SECRET_KEY|ACCESS_TOKEN|AUTH_TOKEN)[[:space:]]*[:=][[:space:]]*["'"'"']?[A-Za-z0-9/+_-]{20,}'
  '(PASSWORD|PASSWD)[[:space:]]*[:=][[:space:]]*["'"'"']?[^"'"'"'$[:space:]]{8,}'
)

# Build a single extended-regex alternation.
joined="$(IFS='|'; echo "${patterns[*]}")"

hits=0
echo "check-no-secrets: scanning $TARGET"

# -I skip binaries, -n line numbers, -E extended regex, -r recursive.
# Exclusions: VCS, deps, this script, and the template file's empty assignments.
matches="$(grep -rInE \
      --exclude-dir=.git \
      --exclude-dir=node_modules \
      --exclude-dir=.venv \
      --exclude-dir=venv \
      --exclude-dir=.pytest_cache \
      --exclude-dir=__pycache__ \
      --exclude='check-no-secrets.sh' \
      --exclude='*.pyc' \
      --exclude='test_*.py' \
      --exclude='package-lock.json' \
      --exclude='poetry.lock' \
      -- "$joined" "$TARGET" || true)"

# Allow-list obvious placeholder VALUES (e.g. `=throwaway`, `: ci-throwaway`).
# Anchored to the value slot so a key that merely contains such a substring is
# still reported. This never suppresses a real key-shaped value.
filtered=""
if [[ -n "$matches" ]]; then
  filtered="$(printf '%s\n' "$matches" \
    | grep -viE '[:=][[:space:]]*["'"'"']?(throwaway|ci[-_][a-z]|change-?me|changeme|placeholder|example|dummy|redacted|x{6,}|<[a-z_]+>|your[-_ ])' || true)"
fi

if [[ -n "$filtered" ]]; then
  printf '%s\n' "$filtered"
  hits=1
fi

if [[ "$hits" -ne 0 ]]; then
  echo "" >&2
  echo "check-no-secrets: FAIL — potential secret(s) found above." >&2
  echo "Remove the value, move it to the secret store, and rotate the key." >&2
  exit 1
fi

echo "check-no-secrets: OK — no obvious secrets detected."
exit 0
