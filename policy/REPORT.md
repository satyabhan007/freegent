# Policy track — report

Owner: opencode. Scope: policy engine, router, quota ledger (`docs/plan.md`
sections 6–9 and 13). No network calls were made; everything is design + code +
offline tests.

## What was built

| File | Purpose |
| --- | --- |
| `engine.py` | Pure-Python routing engine: `classify`, hard `filter_candidates`, deterministic `score`, `evaluate`/`decide` with typed `ZeroCostViolation` / `CapacityExhausted` errors, plus `state_from_ledger`. |
| `ledger.py` | Thread-safe in-memory `Ledger` (RLock) with `reserve` / `commit` / `release`, per-dimension limits (`rpm,tpm,rpd,tpd,cloud_credits,neurons`), lazy `reset_at` rolling, and TTL-expired reservation sweeps. |
| `sql/schema.sql` | PostgreSQL DDL for providers, credentials, models, quotas, requests, reservations with FKs, CHECK constraints, indexes and `updated_at` triggers. `requests.api_cost` is constrained to `0`. |
| `REDIS.md` | Redis key layout + atomic reserve/commit/release Lua sketch, expiry-zset sweeper, and `reset_tz` clock notes. |
| `retry.py` | `plan_retry` + stateful `RetryPlanner`: 429 honors `Retry-After` and moves provider, 5xx/timeout backoff+jitter with max 2 retries/provider, 401/402/403 blocks credential, non-idempotent calls never retried, typed final action. |
| `cache.py` | `exact_key` (NFKC + whitespace normalization, SHA-256 over prompt/model_version/system_policy/privacy_scope) and semantic-cache gate limited to `public_general_qa`. |
| `policy.yaml` | Commented example mirroring plan section 9; secrets referenced by env-var **name** only. |
| `tests/` | 60 offline pytest cases (engine, ledger, retry, cache). |
| `__init__.py`, `conftest.py` | Package exports and test path bootstrap. |

## How to run / test

```bash
cd /home/satya/freegent/policy
/usr/bin/python3 -m pytest -q
```

The ambient `python`/venv on this host has no pytest, so `/usr/bin/python3` is
used. If `pytest` is on your `PATH`, the brief's literal command also works:
`cd policy && python -m pytest -q`. Expected: **60 passed**. No network, no DB,
no provider access is required.

Smoke check from repo root:

```python
from policy.engine import decide, state_from_ledger
from policy.ledger import Ledger
```

## Integration points for the gateway

```python
from policy.engine import decide, state_from_ledger, RouteRequest
from policy.ledger import Ledger, QuotaExceeded

ledger = Ledger()
state = state_from_ledger(registry, ledger)      # builds health/quota view
try:
    ordered = decide(registry, RouteRequest(...), state)   # ordered Model list
except ZeroCostViolation:   # fail closed, never try a paid route
    ...
except CapacityExhausted:   # queue or return capacity error
    ...

rid = ledger.reserve(model.quota_id, {"rpm": 1, "tpm": est, "rpd": 1, "tpd": est},
                     ttl=30.0)
# ... execute request (use retry.plan_retry on failures) ...
ledger.commit(rid, {"rpm": 1, "tpm": actual, "rpd": 1, "tpd": actual})
# or ledger.release(rid) if the attempt never ran
```

Also importable: `policy.retry.plan_retry` / `RetryPlanner`,
`policy.cache.exact_key` / `semantic_cache_eligible`.

## Design notes

- **Hard filters precede scoring.** Filter order is fixed and first-failure
  wins: data policy → zero-cost/terms/approval → capability → context window →
  health → quota. A perfect-quality model with an unknown price is still
  rejected.
- **Zero-cost gate (fail closed).** A model is eligible only if it is
  `approved`, `access_type` is in `{local, free_api, free_tier}`, terms were
  reviewed within 30 days, pricing was verified within 7 days, and both
  per-1k prices are exactly `0.0`. `None` (unknown) or stale metadata => deny.
  If the empty result is caused by any zero-cost/terms exclusion, `decide`
  raises `ZeroCostViolation`; otherwise `CapacityExhausted`.
- **Scoring.** `0.35 task-quality + 0.25 quota-headroom + 0.20 reliability +
  0.10 latency + 0.10 token-efficiency`; latency uses `1/(1+ms/1000)`. Pure and
  deterministic; ties break by model id for stable tests.
- **Ledger atomicity.** Reserve validates every dimension then decrements all
  under one lock, so concurrent callers cannot overrun a limit (tested with 32
  threads against an rpm=10 quota → exactly 10 succeed). Commit refunds unused
  reservation and reports negative remainders (overspend). Release returns the
  full reservation. `reset_at` is rolled lazily on every operation; optional
  reservation TTL mirrors the Redis expiry sweeper.
- **Retry matrix** is a pure function so the gateway owns execution/backoff.
  Jitter is injectable for deterministic tests.
- **Cache isolation.** The exact key binds privacy scope *and* model version and
  system policy, so answers cannot leak across scopes or survive a model bump.
  Case is preserved (lowercasing code/identifiers would corrupt semantics).
- **Semantic-cache threshold calibration.** Default remains `0.95`.
  `tests/test_cache.py::test_semantic_cache_threshold_tradeoff_false_hit_vs_miss`
  shows the tradeoff: a loose `0.90` admits a borderline paraphrase (`0.92`,
  false-hit risk / wrong cached answer served), a tighter `0.98` drops a safe
  near-duplicate (`0.97`, miss/lost savings), and `0.95` keeps the near-duplicate
  while rejecting the borderline case. Keep semantic cache gated to
  `public_general_qa` only.
- **Quota dimension naming.** `cloud_credits` is used consistently across
  engine/ledger/schema/policy and matches
  `providers/registry.yaml` (`free_quota.dimensions.cloud_credits`).

## Acceptance mapping (plan section 13)

| Test | Covered by |
| --- | --- |
| Zero-cost guard | `test_unknown_price_is_denied`, `test_stale_price_is_denied`, `test_paid_model_is_denied_no_fallback`, `test_unapproved_or_blocked_model_is_denied` |
| Provider outage | `test_retry.py` matrix + planner fallback |
| Quota exhaustion | `test_concurrent_reservations_never_overrun`, `test_overrun_raises_and_does_not_mutate`, `test_reset_at_is_honored` |
| Privacy | `test_data_policy_is_checked_before_price`, `test_unknown_data_retention_is_denied`, cache scope isolation tests |
| Cache correctness | `test_exact_key_isolated_across_privacy_scopes`, `test_semantic_cache_gate_limited_to_public_general_qa` |

## Open questions

1. **Ledger vs gateway ownership of health.** The engine trusts
   `RoutingState.health`/`quota_available`; the gateway must refresh these from
   probes and the ledger. Confirm who owns the periodic health/TTL sweeper.
2. **Commit overspend policy.** The in-memory ledger allows `remaining` to go
   negative and reports it. Should the gateway hard-block the credential at that
   point, or only alert (plan says alert on 402/exhaustion)?
3. **Registry transport.** `Model`/`Capabilities` are defined here for a pure
   engine; the providers track may define its own registry. Agree on one
   serialized shape (the README hand-off fields map 1:1 to `Model`).
4. **Persistent ledger.** `sql/schema.sql` + `REDIS.md` are provided; the
   Postgres/Redis-backed `Ledger` implementation is out of this track's scope
   and should back the same `reserve`/`commit`/`release` signatures.
5. **Semantic-cache threshold** (default `0.95`) is calibrated by the offline
   tradeoff test in `test_cache.py`; production should recheck it against real
   false-hit/miss rates before enabling.
