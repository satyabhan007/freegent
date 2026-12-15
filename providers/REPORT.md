# Provider Registry & Verification Gates — Track Report

Owner: `agy` (`providers/`)  
Specification: `docs/plan.md` (Sections 2, 4, 5, 8, 9, 13, 15, 16) and `README.md`.

---

## 1. Deliverables Built

All artifacts were created strictly inside `/home/satya/freegent/providers`:

1. [`providers/registry.yaml`](registry.yaml) — Authoritative provider inventory covering all 9 plan entries (`ollama_local`, `ollama_cloud`, `gemini`, `groq`, `mistral`, `openrouter`, `cloudflare`, `cerebras`, `others`) with explicit `zero_cost_policy`, `pricing`, `free_quota.dimensions` (`rpm`, `tpm`, `rpd`, `tpd`, `cloud_credits`, `neurons`), `reset_tz`, `data_retention`, `capabilities`, `base_url`, `models`, `auth_env_var` names (no secret values), and Section 16 `docs` links.
2. [`providers/schema.json`](schema.json) — JSON Schema (Draft 2020-12) defining required fields, enums, optional `base_url`/`models`, quota dimension types, and strict `additionalProperties: false` boundaries.
3. [`providers/validate.py`](validate.py) — Python stdlib-only validator (`load_yaml_stdlib` + `validate_against_schema` + domain/security checks):
   - Secret scan (blocks hardcoded API keys, tokens, private keys while allowing bare env var names)
   - Schema shape, duplicate ID, and 9-provider inventory check
   - Zero-cost policy check (unknown/`null`/missing/non-zero price => error; `budget_limit == 0`; `paid_fallback_allowed == false`)
   - Approval gate (`status: approved` requires non-empty `terms_reviewed_at`, `pricing_verified_at`, and `reviewer`; `enabled: true` requires `status: approved`)
   - OpenRouter lock (`free_models_only: true` and `model_filter: ":free"` required)
   - Documented exit codes: `0` (valid), `1` (IO/parse), `2` (schema/inventory), `3` (pricing/unknown-price), `4` (approval/OpenRouter gate), `5` (secret detected).
4. [`providers/verify.py`](verify.py) — Offline-by-default verification gate runner:
   - `--dry-run` (default) validates the registry and prints the per-provider human checklist (balance, model IDs, limits, region, data terms, docs links).
   - `--live` refuses with exit code `2` unless `ALLOW_LIVE_PROVIDER_PROBES=1`, and even then invokes only a single minimal probe stub that raises `NotImplementedError` (no network imports or API calls).
5. [`providers/export_catalog.py`](export_catalog.py) & [`providers/catalog.json`](catalog.json) — Phase 2 stdlib-only deterministic catalog exporter:
   - Validates `registry.yaml` against `schema.json` (plus all zero-cost, approval, OpenRouter, and secret-scan gates) before exporting.
   - Fails closed on any validation error: exits non-zero and never creates or overwrites `catalog.json`.
   - Writes `catalog.json` atomically with sorted keys, providers sorted by `id`, sorted `models`/`task_profiles`, and zero timestamps (`id`, `status`, `access_type`, `base_url`, `models`, `capabilities`, `free_quota` per provider).
6. [`providers/CHECKS.md`](CHECKS.md) — Human pre-approval checklist per provider, weekly re-verification procedure, and HTTP `402`/`429`/`401`/`403` and price-change auto-block runbook.
7. [`providers/acceptance.md`](acceptance.md) — Section 13 test matrix expanded into 22 concrete acceptance cases (`ACC-01`–`ACC-22`) with pass criteria and a fill-in results table.
8. [`providers/test_validate.py`](test_validate.py) — Offline pytest suite (21 test cases) verifying shipped registry validity, PyYAML/`jsonschema` equivalence, every validation/exit-code rule, `verify.py` offline/stub guards, deterministic `export_catalog.py` output (no timestamps, order-independent), fail-closed export behavior, and stdlib-only/network-free AST checks.

---

## 2. Provider Readiness Summary

### Safely Enabled Now (1 of 9)
- **`ollama_local`** (`status: approved`, `enabled: true`, `priority: 1`): Self-hosted local runtime bound to loopback/private network with zero external API billing (`input_per_1m_tokens: 0`, `output_per_1m_tokens: 0`, `allows_restricted_erp: true`). Hardware RAM/GPU concurrency caps and pulled model licenses must still be confirmed on the target deployment host.

### Needs Live Human Verification Before Enabling (7 of 9 — `status: draft`, `enabled: false`)
- **`ollama_cloud`** (`OLLAMA_API_KEY`): Confirm active free account allowance, dynamic cloud model IDs, separate cloud quota limits, data terms, and no paid overage.
- **`gemini`** (`GEMINI_API_KEY`): Confirm free-tier regional availability, absence of linked paid billing fallback, per-model `rpm`/`tpm`/`rpd`, `reset_tz`, and free-tier data retention terms.
- **`groq`** (`GROQ_API_KEY`): Confirm free developer plan limits (`rpm`/`tpm`/`rpd`/`tpd`), eligible model IDs, and data terms.
- **`mistral`** (`MISTRAL_API_KEY`): Confirm console eligibility/balance, free model IDs, rate limits, and prompt retention terms.
- **`openrouter`** (`OPENROUTER_API_KEY`): Confirm `free_models_only: true` and `:free` filter enforcement, zero spend limit, per-account `rpm`/`rpd`, and upstream `:free` provider privacy flags.
- **`cloudflare`** (`CLOUDFLARE_API_TOKEN`): Confirm daily free `neurons` allowance, `reset_tz`, active free models, and disabled pay-as-you-go Workers AI billing.
- **`cerebras`** (`CEREBRAS_API_KEY`): Confirm free-tier eligibility, active model IDs, live `rpm`/`tpm`/`rpd`/`tpd` caps, and data terms.

### Blocked by Default (1 of 9 — `status: blocked`, `enabled: false`)
- **`others`**: Catch-all for unverified OmniRoute catalog entries (keyless/OAuth/trial/paid). Remains blocked and disabled until split into individually verified entries.

---

## 3. How to Run and Test (Offline)

```bash
# Validate shipped registry (stdlib-only; works in minimal Python environments)
python providers/validate.py

# Export deterministic catalog.json (fail-closed on validation error)
python providers/export_catalog.py

# Print per-provider human verification checklist offline
python providers/verify.py --dry-run

# Verify live-probe safety guard (refuses without ALLOW_LIVE_PROVIDER_PROBES=1)
python providers/verify.py --live

# Run offline pytest suite (using Python environment with pytest installed)
cd providers && /usr/bin/python3 -m pytest -q
```

### Observed Verification Results
- `python providers/validate.py`: exited `0` (`OK: /home/satya/freegent/providers/registry.yaml valid (9 providers: approved=['ollama_local'], draft=['ollama_cloud', 'gemini', 'groq', 'mistral', 'openrouter', 'cloudflare', 'cerebras'], blocked=['others'])`).
- `python providers/export_catalog.py`: exited `0` (`OK: exported deterministic catalog to /home/satya/freegent/providers/catalog.json`).
- `python providers/verify.py --dry-run`: exited `0`, printed checklists for all 9 providers.
- `python providers/verify.py --live` (without env var): exited `2` (`REFUSED: --live requires ALLOW_LIVE_PROVIDER_PROBES=1...`).
- `ALLOW_LIVE_PROVIDER_PROBES=1 python providers/verify.py --live --provider gemini`: raised `NotImplementedError` from `run_minimal_probe_stub`.
- `cd /home/satya/freegent/providers && /usr/bin/python3 -m pytest -q`: **21 passed in 0.61s** (including `PyYAML` + `jsonschema` equivalence, deterministic `catalog.json` export, and fail-closed export checks).

---

## 4. Open Questions & Cross-Track Handoff Notes

1. **Deployment Hardware & Local Model Pinning** (`docs/plan.md` §15): Exact host CPU/GPU RAM, concurrency cap, and pinned model digests for `local-small` and `local-code` on `ollama_local` need confirmation during `deploy/` provisioning.
2. **Quota Dimension Naming**: `README.md` specifies `cloud_credits` while `providers/BRIEF.md` mentions `credits`; `registry.yaml` standardizes on `cloud_credits` per the `README.md` hand-off contract. `gateway/` and `policy/` should consume `free_quota.dimensions.cloud_credits`.
3. **Runtime Integration of `ACC-08`–`ACC-19`, `ACC-21`, `ACC-22`**: Offline registry/gate tests pass inside `providers/`; end-to-end mocked fault-injection, Redis atomic quota, cache isolation, and log redaction tests remain `PENDING` integration across `gateway/`, `policy/`, and `deploy/`.
4. **Test Runner Python Environment**: Default `python` in the shell PATH points to a minimal virtual environment without `pytest`, whereas `/usr/bin/python3` has `pytest 9.2.0`, `PyYAML`, and `jsonschema`. Both `validate.py` and `verify.py` run cleanly under the minimal stdlib-only `python`.

---

## 5. Phase 1 Completion Addendum (2026-12-14)

- **Model pinning:** `registry.yaml` now carries `model_pins` for `local-small` and `local-code`
  with `digest: null` + an explicit UNPINNED note. Procedure (run on the target host, then record
  `sha256:...`): `ollama pull <model> && ollama list --digest`. Pinning is mandatory before
  activation; validator enforces digest format `sha256:<64 hex>` or null.
- **Hardware assumptions:** `hardware_requirements` added for `ollama_local` — min 16 GB RAM,
  recommended 32 GB, GPU optional, max_concurrency 2, ~20 GB disk. Sized for q4_K_M 3B + 7B;
  re-measure on the ThinkPad T480 during deploy provisioning.
- **Schema:** `schema.json` extended with `model_pins` and `hardware_requirements`
  (additionalProperties: false maintained).
- **Verification:** `validate.py` OK (9 providers, approved=['ollama_local']),
  `pytest -q` 21 passed, `export_catalog.py` deterministic re-export (catalog.json byte-identical).
