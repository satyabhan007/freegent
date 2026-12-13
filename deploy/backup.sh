#!/usr/bin/env bash
# backup.sh — encrypted PostgreSQL dump with rotation (age or gpg).
#
# Secrets/config come from env var NAMES only (see SECRETS.md):
#   PGHOST, PGPORT, PGDATABASE, PGUSER, PGPASSWORD   (libpq standard)
#   BACKUP_DIR                 (default /var/backups/freegent)
#   BACKUP_RETENTION_DAYS      (default 14)
#   BACKUP_ENC                 age | gpg        (default age)
#   BACKUP_AGE_RECIPIENT       age public key   (required for age)
#   BACKUP_GPG_RECIPIENT       gpg key id/email (required for gpg)
#
# Usage:
#   BACKUP_AGE_RECIPIENT=age1... bash deploy/backup.sh
#   BACKUP_ENC=gpg BACKUP_GPG_RECIPIENT=ops@example.com bash deploy/backup.sh
#
# The dump is streamed through the encryptor; plaintext never touches disk.
# Exit 0 on success, non-zero on any failure.

set -euo pipefail

PGHOST="${PGHOST:-postgres}"
PGPORT="${PGPORT:-5432}"
PGDATABASE="${PGDATABASE:-freegent}"
PGUSER="${PGUSER:-freegent}"
BACKUP_DIR="${BACKUP_DIR:-/var/backups/freegent}"
BACKUP_RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-14}"
BACKUP_ENC="${BACKUP_ENC:-age}"

umask 077
mkdir -p "$BACKUP_DIR"

STAMP="$(date -u +%Y%m%dT%H%M%SZ)"
BASE="$BACKUP_DIR/freegent-$STAMP.dump"

command -v pg_dump >/dev/null 2>&1 || { echo "backup: pg_dump not found" >&2; exit 1; }

tmp=""
cleanup() { [[ -n "$tmp" && -f "$tmp" ]] && rm -f "$tmp"; }
trap cleanup EXIT

dump_cmd=(pg_dump -h "$PGHOST" -p "$PGPORT" -U "$PGUSER" -d "$PGDATABASE" -Fc --no-owner --no-privileges)

case "$BACKUP_ENC" in
  age)
    : "${BACKUP_AGE_RECIPIENT:?set BACKUP_AGE_RECIPIENT}"
    command -v age >/dev/null 2>&1 || { echo "backup: age not found" >&2; exit 1; }
    out="$BASE.age"
    tmp="$out.partial"
    "${dump_cmd[@]}" | age -r "$BACKUP_AGE_RECIPIENT" -o "$tmp"
    ;;
  gpg)
    : "${BACKUP_GPG_RECIPIENT:?set BACKUP_GPG_RECIPIENT}"
    command -v gpg >/dev/null 2>&1 || { echo "backup: gpg not found" >&2; exit 1; }
    out="$BASE.gpg"
    tmp="$out.partial"
    "${dump_cmd[@]}" | gpg --batch --yes --trust-model always \
        --encrypt --recipient "$BACKUP_GPG_RECIPIENT" --output "$tmp"
    ;;
  *)
    echo "backup: BACKUP_ENC must be 'age' or 'gpg' (got '$BACKUP_ENC')" >&2
    exit 2
    ;;
esac

mv -f "$tmp" "$out"
tmp=""

# Verify the artifact is non-empty before declaring success.
[[ -s "$out" ]] || { echo "backup: empty output $out" >&2; exit 1; }

# Rotation: delete encrypted dumps older than the retention window.
find "$BACKUP_DIR" -maxdepth 1 -type f \
  \( -name 'freegent-*.dump.age' -o -name 'freegent-*.dump.gpg' \) \
  -mtime "+$BACKUP_RETENTION_DAYS" -print -delete

echo "backup: wrote $out ($(wc -c <"$out") bytes); retention ${BACKUP_RETENTION_DAYS}d"
