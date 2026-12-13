# Freegent Acceptance Test Matrix (Expanded from Plan Section 13)

Source specification: `docs/plan.md` Section 13 (Test and acceptance plan) and Section 2 (Non-negotiable requirements).
Scope note: Cases tagged `Registry / Offline` can be verified directly inside `providers/` right now; cases tagged `Gateway / Staging` require the integrated `gateway/`, `policy/`, and `deploy/` stack (using mocked upstreams — zero live provider spend).

---

## 1. Expanded Test Cases & Pass Criteria

| Test ID | Section 13 Category | Test Case | Preconditions | Input / Action | Pass Criteria | Verification Layer |
|---|---|---|---|---|---|---|
| `ACC-01` | Zero-cost guard | Reject missing or `null` pricing metadata | Registry contains a provider with `pricing: null` or `input_per_1m_tokens: null` | Run `python providers/validate.py` | Validation fails with exit code `3` (unknown price => error) | Registry / Offline |
| `ACC-02` | Zero-cost guard | Reject non-zero token price or nonzero budget limit | Registry contains a provider with `input_per_1m_tokens: 0.01` or `budget_limit > 0` | Run `python providers/validate.py` | Validation fails with exit code `3`; paid route never enters approved state | Registry / Offline |
| `ACC-03` | Zero-cost guard | Reject `allow_paid_fallback: true` or `paid_fallback_allowed: true` | Policy or provider sets paid fallback enabled | Run `python providers/validate.py` | Validation fails with exit code `3` | Registry / Offline |
| `ACC-04` | Zero-cost guard | Enforce OpenRouter `:free` tag lock | `openrouter` omits `free_models_only: true` or `model_filter: ":free"` | Run `python providers/validate.py` | Validation fails with exit code `4`; runtime router rejects non-`:free` OpenRouter models | Registry / Offline + Gateway |
| `ACC-05` | Zero-cost guard | Reject unapproved (`draft`/`blocked`) provider activation | Provider has `status: draft` or `status: blocked` and `enabled: true` | Run `python providers/validate.py` | Validation fails with exit code `4` | Registry / Offline |
| `ACC-06` | Zero-cost guard | Reject `status: approved` without explicit review dates & reviewer | Provider sets `status: approved` with missing `terms_reviewed_at`, `pricing_verified_at`, or `reviewer` | Run `python providers/validate.py` | Validation fails with exit code `4` | Registry / Offline |
| `ACC-07` | Zero-cost guard | Reject hardcoded secrets in registry | Registry contains secret-looking token (e.g., `sk-...`, `AIza...`, `gsk_...`) | Run `python providers/validate.py` | Validation fails with exit code `5` before deployment | Registry / Offline |
| `ACC-08` | Zero-cost guard | Reject unknown/paid model at runtime `/v1/chat/completions` | Gateway running with policy enforcement | Request paid model ID or model with unknown price | HTTP 400/403 returned; 0 upstream requests issued; ₹0 billed | Gateway / Staging |
| `ACC-09` | Provider outage | Bounded retries on 5xx / timeout | Mock upstream returns HTTP 500 or times out | Send single chat completion request | At most 2 retries per provider with exponential backoff + jitter; no infinite retry loop | Gateway / Staging |
| `ACC-10` | Provider outage | Permitted fallback or queue when primary fails | Two approved providers (or `ollama_local` fallback) | Primary returns 503/timeout | Falls back to distinct approved zero-cost candidate or queues/returns clear capacity-exhausted error | Gateway / Staging |
| `ACC-11` | Provider outage | Immediate auto-block on HTTP 402 / 401 / 403 | Mock upstream returns HTTP 402 or 401 | Send request to mock cloud provider | Credential/provider immediately blocked (`status: blocked`); alert raised; 0 further calls | Gateway / Staging |
| `ACC-12` | Quota exhaustion | Atomic quota reservation across concurrent requests | Redis quota ledger initialized with `rpm=2` (or `rpd=2`) | Send 5 concurrent requests | Exactly 2 allowed; 3 rejected/rerouted before upstream dispatch; remaining counter never < 0 | Gateway / Staging |
| `ACC-13` | Quota exhaustion | Multi-dimension isolation (`rpm`, `tpm`, `rpd`, `tpd`, `cloud_credits`, `neurons`) | Provider nears `neurons` or `rpd` limit while `rpm` has headroom | Send request exceeding remaining `neurons`/`rpd` | Limiter blocks on exhausted dimension; reconciles actual usage post-response | Gateway / Staging |
| `ACC-14` | Quota exhaustion | HTTP 429 honors `Retry-After` and `reset_tz` | Mock upstream returns HTTP 429 with `Retry-After: 60` | Send follow-up requests within 60s | Provider placed in cooldown for 60s; traffic routed to distinct approved provider or `ollama_local` | Gateway / Staging |
| `ACC-15` | Privacy | Restricted ERP data never sent to unapproved/cloud providers | Request tagged `privacy=restricted` (candidate/medical/fee data) | Submit via `/v1/chat/completions` | Routed exclusively to `ollama_local` (`allows_restricted_erp: true`) or denied if unavailable; never sent to external cloud | Registry / Offline + Gateway |
| `ACC-16` | Privacy | Log and prompt redaction | Request contains pseudonymous/sensitive fields | Inspect gateway logs and audit trail | No raw secrets, API keys, or unredacted sensitive payload fields appear in logs | Gateway / Staging |
| `ACC-17` | Cache correctness | Exact cache respects privacy scope and user/policy key | Same prompt sent by User A (`restricted`) and User B (`public`) | Replay identical prompt across contexts | Cache key includes normalized prompt + model version + system policy + privacy scope; zero cross-user leakage | Gateway / Staging |
| `ACC-18` | Cache correctness | Semantic cache disabled for sensitive/legal/medical/financial tasks | Semantic cache enabled only for `public_general_qa` | Send financial/medical ERP query | Semantic cache bypassed; no unsafe stale reuse | Gateway / Staging |
| `ACC-19` | Ollama Cloud | Free allowance verified and metered separately from Local Ollama | `ollama_cloud` mocked with finite `cloud_credits` | Exhaust `ollama_cloud` free allowance | Cloud routing blocks immediately at 0 remaining credits; `ollama_local` remains unaffected; no auto-upgrade | Gateway / Staging |
| `ACC-20` | Ollama Cloud | Live probe gate refuses unflagged runs offline | `ALLOW_LIVE_PROVIDER_PROBES` unset | Run `python providers/verify.py --live` | Exits non-zero (`2`) with refusal message; 0 network calls | Registry / Offline |
| `ACC-21` | Local Ollama | Health checks, concurrency caps, and private routing | Local Ollama mock/container running on loopback | Query `/health` and send `sensitive-local` task | `/health` reports healthy; concurrency/context caps enforced; request served locally | Gateway / Staging |
| `ACC-22` | Observability | Full attribution & daily ₹0 report fields | Completed/rejected requests across providers | Query `/usage`, `/quota`, and metrics | Every request records `request_id`, `task_type`, `provider_id`, `model_id`, `input_tokens`, `output_tokens`, `cost=0`, `latency_ms` | Gateway / Staging |

---

## 2. Acceptance Results Table

| Test ID | Status (`PASS` / `FAIL` / `PENDING`) | Evidence / Command or Run ID | Run Date | Verified By | Notes |
|---|---|---|---|---|---|
| `ACC-01` | `PENDING` | `cd providers && python -m pytest -q` | | | Covered by `test_validate.py` (`test_unknown_or_null_price_rejected`) |
| `ACC-02` | `PENDING` | `cd providers && python -m pytest -q` | | | Covered by `test_validate.py` (`test_nonzero_price_and_budget_rejected`) |
| `ACC-03` | `PENDING` | `cd providers && python -m pytest -q` | | | Covered by `test_validate.py` (`test_paid_fallback_rejected`) |
| `ACC-04` | `PENDING` | `cd providers && python -m pytest -q` | | | Registry rule covered in `test_validate.py`; runtime `:free` filter pending gateway integration |
| `ACC-05` | `PENDING` | `cd providers && python -m pytest -q` | | | Covered by `test_validate.py` (`test_enabled_requires_approved_status`) |
| `ACC-06` | `PENDING` | `cd providers && python -m pytest -q` | | | Covered by `test_validate.py` (`test_approved_requires_review_metadata`) |
| `ACC-07` | `PENDING` | `cd providers && python -m pytest -q` | | | Covered by `test_validate.py` (`test_secret_strings_rejected`) |
| `ACC-08` | `PENDING` | | | | Requires `gateway/` + `policy/` runtime test |
| `ACC-09` | `PENDING` | | | | Requires `gateway/` fault-injection test |
| `ACC-10` | `PENDING` | | | | Requires `gateway/` fault-injection test |
| `ACC-11` | `PENDING` | | | | Requires `gateway/` + `policy/` mock 402/401 test |
| `ACC-12` | `PENDING` | | | | Requires `gateway/` + Redis quota ledger test |
| `ACC-13` | `PENDING` | | | | Requires `gateway/` + Redis quota ledger test |
| `ACC-14` | `PENDING` | | | | Requires `gateway/` + mock 429 test |
| `ACC-15` | `PENDING` | `python providers/validate.py` | | | Registry `allows_restricted_erp=true` only on `ollama_local`; runtime routing check pending `gateway/` |
| `ACC-16` | `PENDING` | | | | Requires `gateway/` log redaction test |
| `ACC-17` | `PENDING` | | | | Requires `gateway/` + Redis cache test |
| `ACC-18` | `PENDING` | | | | Requires `gateway/` + `policy/` cache test |
| `ACC-19` | `PENDING` | | | | Requires `gateway/` + mocked Ollama Cloud adapter |
| `ACC-20` | `PENDING` | `cd providers && python -m pytest -q` | | | Covered by `test_validate.py` (`test_verify_live_refuses_without_env_and_stubs_with_env`) |
| `ACC-21` | `PENDING` | | | | Requires `deploy/` + `gateway/` + Ollama daemon |
| `ACC-22` | `PENDING` | | | | Requires `gateway/` observability test |
