# Track: Policy engine, router, quota ledger (owner: opencode)

Read /home/satya/freegent/docs/plan.md sections 6, 7, 8, 9, 13, and /home/satya/freegent/README.md.

Build in /home/satya/freegent/policy:

1. Pure-Python policy engine (`policy/engine.py`, no network, no DB required for core logic):
   - `classify(privacy_level, task_type, tokens_estimate, needs)` → task profile (fast|balanced|coding|reasoning|long-context|sensitive-local).
   - `candidates = filter_candidates(registry, request)` applying hard filters first: data-policy permitted, zero-price verified, capability match, context window, health, quota headroom > 0. Unknown price or unverified terms => excluded.
   - `score(model, state)` implementing 0.35 task-quality + 0.25 quota-headroom + 0.20 reliability + 0.10 latency + 0.10 token-efficiency; deterministic in tests.
   - `decide()` returns ordered candidates or a typed `CapacityExhausted` / `ZeroCostViolation` error.
2. Quota ledger design + implementation:
   - `policy/ledger.py` with an in-memory atomic `Ledger` (thread-safe) exposing `reserve(quota_id, amount)` / `commit(reservation_id, actual)` / `release()` and per-dimension limits (rpm, tpm, rpd, tpd, cloud_credits, neurons), honoring `reset_at`.
   - `policy/sql/schema.sql` — PostgreSQL DDL for the schema in plan section 8 (providers, credentials, models, quotas, requests, reservations) with sensible indexes and FKs.
   - Redis reservation semantics documented in `policy/REDIS.md` (Lua script sketch for atomic reserve + TTL).
3. Retry/fallback planner (`policy/retry.py`): 429 honors Retry-After and moves provider; 5xx/timeouts exponential backoff with jitter, max 2 retries per provider; 401/403/402 blocks credential; no retry for non-idempotent tool calls; returns final action.
4. Cache keys (`policy/cache.py`): `exact_key(prompt, model_version, system_policy, privacy_scope)` normalization + hash; semantic-cache eligibility gate limited to public_general_qa.
5. Tests (pytest, offline): hard-filter precedence, unknown-price deny, scoring order, atomic reserve prevents overrun under threads, retry matrix, cache key isolation across privacy scopes.
6. `policy/policy.yaml` example mirroring plan section 9 with comments.

Acceptance: `cd policy && python -m pytest -q` passes; REPORT.md with design notes and integration points the gateway can import (`decide`, `reserve`, `commit`).
