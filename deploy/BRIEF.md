# Track: Deployment, config, observability (owner: hermes)

Read /home/satya/freegent/docs/plan.md sections 9, 11, 12, 13 and /home/satya/freegent/README.md.

Build in /home/satya/freegent/deploy:

1. `deploy/docker-compose.yml` for: gateway (build ../gateway), omniroute (pinned image tag placeholder, documented), redis (7.x, password from env, no host port), postgres (16, only internal), ollama (optional profile `local-llm`, GPU-capable, loopback-only), caddy or nginx reverse proxy with TLS termination and security headers. Healthchecks everywhere, restart policies, named volumes, `.env.example` (names only, no values).
2. `deploy/Caddyfile` (or nginx conf) — TLS, request size limits, upstream to gateway, admin API restricted to localhost.
3. `deploy/policy.yaml` — the plan section 9 blueprint, fully commented, zero-cost invariants enforced (enforce_zero_cost true, unknown_price_action deny, allow_paid_fallback false).
4. Secrets hygiene: `deploy/SECRETS.md` — where each key lives (env/secret manager), rotation, never-in-YAML rule, log-redaction requirements, and a checklist script `deploy/check-no-secrets.sh` that greps the repo for obvious key patterns and fails non-zero.
5. Observability: `deploy/monitoring/` with prometheus.yml scrape config + alert rules (80%/95% quota, provider down, 402/429 spikes, secret leakage detection) and a Grafana dashboard JSON skeleton with panels: requests by provider, tokens, 429/402/5xx, p50/p95 latency, cache hit rate, quota remaining.
6. `deploy/backup.sh` — encrypted pg_dump rotation (age or gpg), plus RESTORE.md.
7. CI sketch `deploy/ci.yml` (GitHub Actions): ruff/black check, pytest for gateway+policy, `check-no-secrets.sh`, hadolint on Dockerfile, trivy scan placeholder.

Acceptance: `docker compose -f deploy/docker-compose.yml config -q` validates (if docker available; otherwise state so), `bash deploy/check-no-secrets.sh` passes on a clean repo, REPORT.md lists required env vars and first-boot steps.
