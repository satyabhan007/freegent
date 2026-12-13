# Secrets hygiene — Freegent deploy track

Hard rules (from README rule 4 and plan §2/§5/§9):

1. Never put a secret VALUE in YAML, Compose, Dockerfiles, Caddyfile, policy,
   code, frontend bundles, or Git history. Reference env var NAMES only.
2. Secrets live in a secret manager or protected environment variables, and are
   injected at deploy time (`docker compose --env-file`, systemd `EnvironmentFile=`,
   or your orchestrator's secret primitive).
3. `deploy/check-no-secrets.sh` must pass in CI. It greps the repo for obvious
   key patterns and exits non-zero on any hit.

## Where each secret lives

| Env var name            | Used by            | Recommended store                       |
|-------------------------|--------------------|-----------------------------------------|
| `REDIS_PASSWORD`        | redis, gateway     | secret manager -> compose env           |
| `POSTGRES_PASSWORD`     | postgres, gateway  | secret manager -> compose env           |
| `OLLAMA_API_KEY`        | gateway/omniroute  | secret manager (only if Ollama Cloud on)|
| `GEMINI_API_KEY`        | gateway/omniroute  | secret manager (only if enabled)        |
| `GROQ_API_KEY`          | gateway/omniroute  | secret manager (only if enabled)        |
| `OPENROUTER_API_KEY`    | gateway/omniroute  | secret manager (only if enabled)        |
| `MISTRAL_API_KEY`       | gateway/omniroute  | secret manager (only if enabled)        |
| `CLOUDFLARE_API_TOKEN`  | gateway/omniroute  | secret manager (only if enabled)        |
| `BACKUP_AGE_RECIPIENT`  | backup.sh          | public recipient, may live in config    |
| `BACKUP_GPG_RECIPIENT`  | backup.sh          | public recipient, may live in config    |
| `PGPASSWORD`            | backup.sh/restore  | secret manager -> one-shot env          |

Non-secret runtime config (`POSTGRES_USER`, `POSTGRES_DB`, `DOMAIN`, `ACME_EMAIL`,
`LOG_LEVEL`, image tags) may live in `.env`, which must be git-ignored.

## Rotation

- Redis / Postgres passwords: rotate on a schedule (e.g. 90 days) and after any
  suspected exposure. Sequence: create new credential -> deploy -> verify health
  -> revoke old. `POSTGRES_PASSWORD` rotation requires `ALTER ROLE`.
- Provider API keys: rotate in the provider console, update the secret store,
  redeploy, then delete the old key. Providers start `disabled` in policy; a
  newly rotated key does not auto-enable a provider.
- ACME account: rotate `ACME_EMAIL` only with a Caddy restart; certificates are
  reissued automatically.
- Any key committed by accident: treat as compromised. Revoke first, then rotate,
  then purge history. Deleting the commit is not enough.

## Log redaction requirements

- The gateway and OmniRoute MUST redact `Authorization`, `X-Api-Key`, cookie
  headers, and any field matching `*_KEY`, `*_TOKEN`, `*_SECRET`, `PASSWORD`.
- Never log full request/response bodies for `sensitive-local` / restricted data.
- Caddy access logs are JSON; ensure upstream logs do not echo credentials.
- `check-no-secrets.sh` is a safety net, not a substitute for redaction.

## Pre-commit / CI checklist

- [ ] `.env` is git-ignored and absent from the index.
- [ ] `bash deploy/check-no-secrets.sh` exits 0.
- [ ] No provider key appears in `docker-compose.yml`, `policy.yaml`, `Caddyfile`.
- [ ] Rotated credentials verified by a health check before old ones are revoked.
