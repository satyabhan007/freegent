# Restore — Freegent PostgreSQL from encrypted backup

Artifacts are produced by `backup.sh` as `freegent-<UTCSTAMP>.dump.age` (age) or
`freegent-<UTCSTAMP>.dump.gpg` (gpg). Dumps are `pg_dump -Fc` custom-format.

Secrets stay in env vars; never paste keys into a shell history on a shared box
(use a sourced `EnvironmentFile` or `PGPASSFILE`).

## 1. Pick the artifact

    ls -lt "${BACKUP_DIR:-/var/backups/freegent}" | head

## 2. Decrypt to a temp file (mode 0600)

age:

    age -d -i /path/to/age-identity.txt \
        -o /tmp/freegent-restore.dump \
        freegent-<STAMP>.dump.age

gpg:

    gpg --decrypt --output /tmp/freegent-restore.dump \
        freegent-<STAMP>.dump.gpg

    chmod 600 /tmp/freegent-restore.dump

## 3. Restore

Into a fresh/empty database (recommended):

    # stop the gateway so it cannot write during restore
    docker compose -f deploy/docker-compose.yml stop gateway

    PGPASSWORD="$(cat /run/secrets/pg_password)" \
      pg_restore -h "$PGHOST" -p "${PGPORT:-5432}" -U "$PGUSER" \
        -d "$PGDATABASE" --clean --if-exists --no-owner --no-privileges \
        /tmp/freegent-restore.dump

## 4. Verify, then resume

    PGPASSWORD=... psql -h "$PGHOST" -U "$PGUSER" -d "$PGDATABASE" -c '\dt'
    docker compose -f deploy/docker-compose.yml start gateway
    curl -fsS https://"$DOMAIN"/health

## 5. Cleanup

    shred -u /tmp/freegent-restore.dump 2>/dev/null || rm -f /tmp/freegent-restore.dump

## Notes

- `--clean --if-exists` drops existing objects; do not run against a database
  with data you still need unless you have another backup.
- Restore to a scratch database first when validating a backup drill.
- The age identity / gpg private key is the single most sensitive artifact in
  this system: store it offline, separate from the backups it decrypts.
- Test a restore quarterly; an untested backup is not a backup.
