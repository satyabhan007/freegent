# Deploy track — report (owner: hermes)

Scope: `/home/satya/freegent/deploy` only. Built against plan §9, §11, §12, §13
and the README hand-off contract. No provider/network calls were made; no secret
values were written to disk.

## What was built

| File | Purpose |
|------|---------|
| `docker-compose.yml` | gateway (build `../gateway`), omniroute (pinned placeholder), redis 7.4 (password from env, internal only), postgres 16 (internal only), ollama (profile `local-llm`, loopback-only, GPU reservation), caddy. Healthchecks + `restart: unless-stopped` on every service, named volumes, backend (egress-less) + edge networks. |
| `Caddyfile` | TLS termination, security headers, 8 MB body cap, reverse proxy to `gateway:8000`, public `/admin/*`,`/v1/admin/*`,`/internal/*` blocked, admin listener on loopback-only `:8081` (not published). |
| `policy.yaml` | Plan §9 blueprint, fully commented, with `enforce_zero_cost: true`, `unknown_price_action: deny`, `allow_paid_fallback: false`. Includes retry, quota-dimension, registry-field and task-profile contracts. |
| `SECRETS.md` | Where each key lives, rotation procedure, never-in-YAML rule, log-redaction requirements, checklist. |
| `check-no-secrets.sh` | Greps the repo for key-shaped patterns (Google/Groq/OpenRouter/OpenAI/AWS/private keys/generic assignments); exits 1 on hits, 0 when clean. Placeholder values only are allow-listed. |
| `monitoring/prometheus.yml` | Scrape config for gateway + omniroute + prometheus, rule file wired. |
| `monitoring/alerts.yml` | 80%/95% quota, quota overspend, stale pricing, provider down, 402/429/5xx spikes, abnormal traffic, secret-leak and 401-spike alerts. |
| `monitoring/grafana-dashboard.json` | 8 panels: requests by provider, tokens, 429/402/5xx, p50/p95 latency, cache hit rate, quota remaining, quota used ratio, rejected billable requests. |
| `backup.sh` | Streams `pg_dump -Fc` through `age` or `gpg` (plaintext never hits disk), atomic `mv`, size check, retention-based rotation. |
| `smoke.sh` | Brings up `gateway` + `redis` (postgres as dependency), waits for `/health`, checks `/health`, `/v1/models`, `/quota` for HTTP 200, prints PASS/FAIL; `--down` tears down afterwards. |
| `docker-compose.admin.yml` | Opt-in override that publishes the Caddy admin listener on host loopback `127.0.0.1:8081` only. Not used by default. |
| `RESTORE.md` | Age/gpg decrypt, stop-gateway, `pg_restore --clean`, verify, shred, drill guidance. |
| `ci.yml` | GitHub Actions sketch: ruff/black, offline pytest (gateway+policy), `check-no-secrets.sh`, `docker compose config -q`, hadolint, trivy placeholder. |
| `.env.example` | Env **names only**, no values. |
| `.gitignore` | Ignores `.env`, backups and encrypted dumps. |

## Image pins

Base images are digest-pinned in `docker-compose.yml` and verified offline
against the local image store with `docker images --digests` (no registry
contact; the images were already present):

| Service | Pinned reference |
|---------|------------------|
| redis | `redis:7.4-alpine@sha256:7f7d30b7fdd09467bac58198a1f166dd69789d348d4fe859cccb20e0cf287fbe` |
| postgres | `postgres:16-alpine@sha256:38fc304aa5b136f221507ef048367b45c83eb46f171b72bb944de128966a79d6` |
| ollama | `ollama/ollama:0.5.4@sha256:18bfb1d605604fd53dcad20d0556df4c781e560ebebcd923454d627c994a0e37` |

Each is overridable via `REDIS_IMAGE` / `POSTGRES_IMAGE` / `OLLAMA_IMAGE`, but
override only after re-verifying the new digest. The digests above are local
manifest digests; re-check against the upstream registry before a production
pull. `omniroute` remains a tag-only placeholder (see follow-ups). The gateway
image is built locally from `../gateway`.

## Admin listener (`:8081`)

The Caddy admin listener is bound to `:8081` inside the container and declared
with `expose`, but **not published** in `docker-compose.yml` — it is unreachable
from the host by default. The public vhost also returns 404 for `/admin/*`,
`/v1/admin/*` and `/internal/*`.

To opt in for a host-local admin tool, layer the override (host loopback only):

```
docker compose -f deploy/docker-compose.yml -f deploy/docker-compose.admin.yml up -d
curl -H "Authorization: Bearer $ADMIN_TOKEN" http://127.0.0.1:8081/admin/...
```

Do not change the host binding to `0.0.0.0`. The gateway still enforces
`ADMIN_TOKEN` on `/admin/*`.

## Validation actually run

- `bash -n backup.sh check-no-secrets.sh smoke.sh` (individually) → **PASS**.
- `docker compose -f deploy/docker-compose.yml config -q` → **PASS** with
  `REDIS_PASSWORD`/`POSTGRES_PASSWORD` set.
- `docker compose -f deploy/docker-compose.yml -f deploy/docker-compose.admin.yml config -q`
  → **PASS**; rendered admin port is `127.0.0.1:8081 -> 8081`.
- `bash deploy/check-no-secrets.sh` → **PASS** ("no obvious secrets detected").
- Negative test: a temp file containing a `gsk_...` key → scanner exits **1**.
- `python3 -c json.load(...)` on the dashboard → valid.
- `bash deploy/smoke.sh --down` → **PASS, exit 0**. Real run brought up
  `gateway`, `redis` and `postgres` (dependency), all reached `healthy`, then:
  * `GET /health` → 200 PASS
  * `GET /v1/models` → 200 PASS
  * `GET /quota` → 200 PASS
  and teardown removed the containers/networks. No provider keys were used and
  no AI-provider network calls were made.

The smoke script logic:

1. Copies `deploy/.env.example` → `deploy/.env` if needed, filling only the two
   mandatory passwords with local throwaway values.
2. `docker compose up -d --wait gateway redis` (postgres starts as a dependency;
   caddy/omniroute are not started).
3. Waits for `http://localhost:8000/health` to answer 200.
4. Curls `/health`, `/v1/models`, `/quota`, printing PASS/FAIL per endpoint.
5. Prints `=== PASS ===` / `=== FAIL ===`; `--down` tears the stack down first.



## Required env vars

Required before `up`:
- `REDIS_PASSWORD` — redis + gateway
- `POSTGRES_PASSWORD` — postgres + gateway

Recommended/optional:
- `POSTGRES_USER` (default `freegent`), `POSTGRES_DB` (default `freegent`)
- `DOMAIN` (default `localhost`), `ACME_EMAIL`
- `LOG_LEVEL`, `GATEWAY_IMAGE`, `OMNIROUTE_IMAGE`
- Provider keys (only if that provider is enabled): `OLLAMA_API_KEY`,
  `GEMINI_API_KEY`, `GROQ_API_KEY`, `OPENROUTER_API_KEY`, `MISTRAL_API_KEY`,
  `CLOUDFLARE_API_TOKEN`
- Backup: `BACKUP_DIR`, `BACKUP_RETENTION_DAYS`, `BACKUP_ENC`,
  `BACKUP_AGE_RECIPIENT` or `BACKUP_GPG_RECIPIENT`, plus `PGHOST/PGPORT/PGDATABASE/PGUSER/PGPASSWORD`

## First-boot steps

1. `cp deploy/.env.example deploy/.env`; fill non-secret values; pull the two
   passwords and any provider keys from the secret store into the environment
   (do not commit `.env`).
2. Verify the pinned `OMNIROUTE_IMAGE` tag and the gateway `../gateway/Dockerfile`
   exist before building (gateway is owned by another track).
3. `docker compose -f deploy/docker-compose.yml config -q` to confirm interpolation.
4. `docker compose -f deploy/docker-compose.yml up -d` (add `--profile local-llm`
   when Ollama hardware is available).
5. Check `docker compose ps` health, then `curl -fsS https://$DOMAIN/health`.
6. Confirm hosted providers remain `enabled: false` in `policy.yaml` until their
   free balance/quota and pricing are verified (zero-cost invariant).

## Open questions / follow-ups

- **OmniRoute image** is tag-only (`omniroute/omniroute:0.4.2`) — verify the
  release tag and pin a digest before activation.
- **Gateway Dockerfile** exists and `freegent/gateway:local` built successfully;
  rebuild with `--build` after gateway code changes.
- **Ollama pin** is digest-pinned at `0.5.4`; re-check the upstream digest before
  a production pull (local digest shown above).
- **Metric names** in alerts/dashboard (`freegent_http_requests_total`, etc.) are a
  proposed contract; reconcile with the gateway track's actual `/metrics`.
- **Admin API binding**: unpublished by default; opt in with
  `docker-compose.admin.yml` (host loopback only). See the section above.
- **Monitoring stack** (Prometheus/Grafana containers) is provided as config only;
  add them to compose (or a separate stack) once retention/storage is decided.
- **Backup** needs an `age` identity or gpg key managed offline; rotate/test quarterly.
