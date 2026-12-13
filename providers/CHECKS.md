# Freegent Provider Verification & Re-Verification Runbook

Spec basis: `docs/plan.md` Sections 2, 4, 5, 6, 8, 12, 15, 16.
Registry file: `providers/registry.yaml` (validated by `providers/validate.py` against `providers/schema.json`).

---

## 1. Global Pre-Approval Gate (All Providers)

Before changing any provider from `status: draft` to `status: approved` (and `enabled: true`):

1. **Zero-cost hard lock**: Confirm official pricing is ₹0 / $0 for the selected tier/models and that paid overage / auto-upgrade is disabled on the account.
2. **Credential isolation**: Store API credentials only in the secret manager or protected environment variables (`OLLAMA_API_KEY`, `GEMINI_API_KEY`, `GROQ_API_KEY`, `MISTRAL_API_KEY`, `OPENROUTER_API_KEY`, `CLOUDFLARE_API_TOKEN`, `CEREBRAS_API_KEY`). Never write key values into `registry.yaml`, policy YAML, code, or logs.
3. **Single minimal probe (out-of-band / manual)**: Only in a controlled operator session outside this offline repo, confirm auth and rate-limit headers with a minimal request, then record exact observed numbers.
4. **Explicit sign-off fields**: Populate `reviewer`, `terms_reviewed_at`, `pricing_verified_at`, `reset_tz`, `free_quota.verified: true`, `free_quota.dimensions`, and `data_retention` in `providers/registry.yaml`.
5. **Offline gate check**: Run:
   ```bash
   python providers/validate.py
   python providers/verify.py --dry-run
   ```

---

## 2. Per-Provider Human Verification Checklists

### 2.1 `ollama_local` (Local Ollama — currently `approved`)
- **Access type**: Self-hosted inference (`auth_env_var: null`).
- **Docs**: `https://ollama.com/`
- **Checklist**:
  - [ ] Daemon bound to loopback (`127.0.0.1`) or private network only; unauthenticated port blocked from public access.
  - [ ] Available host CPU/GPU RAM verified; concurrency and `max_context_tokens` capped to avoid OOM.
  - [ ] Pinned local model aliases (`local-small`, `local-code`) pulled and model licenses reviewed for commercial/ERP usage.
  - [ ] Confirm zero external network egress for `sensitive-local` tasks.

### 2.2 `ollama_cloud` (Ollama Cloud — currently `draft`)
- **Access type**: Hosted cloud API (`auth_env_var: OLLAMA_API_KEY`).
- **Docs**: `https://ollama.com/pricing`, `https://ollama.com/settings/usage`, `https://github.com/NStambovsky/OmniRoute`
- **Checklist**:
  - [ ] Official Ollama account created via supported flow; check `https://ollama.com/settings/usage` for current free allowance.
  - [ ] Confirm no payment method / paid overage is active on the account.
  - [ ] Discover active cloud model IDs dynamically (do not assume catalog examples are active or free).
  - [ ] Record cloud `rpm`, `tpm`, `rpd`, `tpd`, and `cloud_credits` separately from `ollama_local`.
  - [ ] Confirm data retention / prompt training terms; keep `allows_restricted_erp: false` unless contractually cleared.

### 2.3 `gemini` (Google Gemini — currently `draft`)
- **Access type**: Model-specific free API tier (`auth_env_var: GEMINI_API_KEY`).
- **Docs**: `https://ai.google.dev/gemini-api/docs/rate-limits`, `https://omniroute.hagicode.com/en-US/getting-started/free-tiers-guide/`
- **Checklist**:
  - [ ] Verify deployment account region supports the Gemini free API tier.
  - [ ] Confirm project is NOT linked to a paid Cloud Billing account (or hard budget/tier lock prevents pay-as-you-go fallback).
  - [ ] Record exact per-model `rpm`, `tpm`, `rpd`, and reset timezone (`reset_tz`) from AI Studio / Google docs.
  - [ ] Review Google Gemini free-tier data usage / human review / model improvement terms; keep `allows_restricted_erp: false`.

### 2.4 `groq` (Groq — currently `draft`)
- **Access type**: Free developer quotas (`auth_env_var: GROQ_API_KEY`).
- **Docs**: `https://console.groq.com/docs/rate-limits`, `https://omniroute.hagicode.com/en-US/getting-started/free-tiers-guide/`
- **Checklist**:
  - [ ] Verify Groq developer account is on the free plan with no paid billing enabled.
  - [ ] Confirm eligible free-tier model IDs in Groq Console.
  - [ ] Record actual `rpm`, `tpm`, `rpd`, and `tpd` limits and reset timezone.
  - [ ] Review Groq data retention / zero-data-retention settings before enabling non-public workloads.

### 2.5 `mistral` (Mistral — currently `draft`)
- **Access type**: Eligibility-dependent developer/free access (`auth_env_var: MISTRAL_API_KEY`).
- **Docs**: `https://omniroute.hagicode.com/en-US/getting-started/free-tiers-guide/`, `https://github.com/NStambovsky/OmniRoute`
- **Checklist**:
  - [ ] Confirm account eligibility and active free/experiment plan balance in Mistral console.
  - [ ] Confirm paid billing / auto-top-up is disabled.
  - [ ] Record active free model IDs, `rpm`/`tpm`/`rpd`/`tpd`/`cloud_credits`, and `reset_tz`.
  - [ ] Review Mistral free/experiment tier prompt retention and training policy.

### 2.6 `openrouter` (OpenRouter — currently `draft`)
- **Access type**: Free-tagged models (`auth_env_var: OPENROUTER_API_KEY`).
- **Docs**: `https://openrouter.ai/collections/free-models`, `https://omniroute.hagicode.com/en-US/getting-started/free-tiers-guide/`
- **Checklist**:
  - [ ] Confirm `free_models_only: true` and `model_filter: ":free"` remain locked in `registry.yaml` and router policy.
  - [ ] Confirm OpenRouter account credit balance / spending limit prevents paid model fallback.
  - [ ] Verify live `:free` model IDs and per-account `rpm` / `rpd` limits.
  - [ ] Verify upstream data-policy behavior for `:free` providers; forbid restricted ERP / personal / fee / medical payloads.

### 2.7 `cloudflare` (Cloudflare Workers AI — currently `draft`)
- **Access type**: Usage allowance measured in Neurons (`auth_env_var: CLOUDFLARE_API_TOKEN`).
- **Docs**: `https://developers.cloudflare.com/workers-ai/platform/pricing/`, `https://omniroute.hagicode.com/en-US/getting-started/free-tiers-guide/`
- **Checklist**:
  - [ ] Confirm free daily `neurons` allowance in Cloudflare dashboard and confirm paid Workers AI overage is disabled.
  - [ ] Confirm `CLOUDFLARE_API_TOKEN` uses least-privilege permissions scoped strictly to Workers AI.
  - [ ] Record daily `neurons` limit and `reset_tz` separately from token/request counters.
  - [ ] Confirm active free-allowance model IDs and data retention / regional processing terms.

### 2.8 `cerebras` (Cerebras — currently `draft`)
- **Access type**: Eligibility-dependent API access (`auth_env_var: CEREBRAS_API_KEY`).
- **Docs**: `https://omniroute.hagicode.com/en-US/getting-started/free-tiers-guide/`, `https://github.com/NStambovsky/OmniRoute`
- **Checklist**:
  - [ ] Confirm free developer tier eligibility in Cerebras console with paid overage disabled.
  - [ ] Record live `rpm`, `tpm`, `rpd`, `tpd`, and `reset_tz`.
  - [ ] Confirm supported model IDs and data retention terms.

### 2.9 `others` (Other OmniRoute Catalog Entries — currently `blocked`)
- **Access type**: Varied (keyless / OAuth / trial / paid).
- **Docs**: `https://github.com/NStambovsky/OmniRoute`, `https://omniroute.hagicode.com/en-US/getting-started/free-tiers-guide/`
- **Checklist**:
  - [ ] Keep `others` permanently `status: blocked` and `enabled: false`.
  - [ ] To onboard any specific OmniRoute catalog provider, create a dedicated provider entry in `registry.yaml` and complete the full Section 1 & Section 2 verification before approval.

---

## 3. Weekly Re-Verification Procedure

Run every 7 days (or before major releases), per `docs/plan.md` Section 4:

1. Run `python providers/verify.py --dry-run` to review all `approved` and `draft` entries.
2. For every `approved` cloud provider:
   - Check the provider's official pricing and rate-limits docs (links in `registry.yaml`).
   - Check account usage/billing dashboard for free-tier status, remaining balance/credits/neurons, and zero ₹/$ accrued charges.
   - Verify active free model IDs have not been deprecated or moved to paid tiers.
   - Confirm data retention / terms of service have not changed.
3. Update `pricing_verified_at` (and `terms_reviewed_at` if terms updated) plus `reviewer` in `providers/registry.yaml`.
4. If any check fails or pricing becomes ambiguous, immediately set `status: blocked` and `enabled: false`.
5. Run `python providers/validate.py` and the offline test suite (`python -m pytest -q` from `providers/`) and archive the result in weekly ops notes.

---

## 4. Incident Response: HTTP 402, HTTP 429, or Price Change (Auto-Block)

### 4.1 HTTP 402 (Payment Required) or Detected Price / Tier Change — **Immediate Auto-Block**
Trigger: Any upstream HTTP `402`, billing-exhausted error, non-zero unit cost in catalog discovery, or changed pricing page.
1. **Auto-block immediately**: Set `status: blocked` and `enabled: false` in the runtime provider control plane and `providers/registry.yaml`.
2. **Stop credential routing**: Halt all routing to the affected `provider_id` and credential; **never** retry on a paid fallback or attempt auto-upgrade.
3. **Fallback**: Route eligible non-restricted tasks to another `approved` free provider or `ollama_local` (or queue non-urgent tasks).
4. **Alert & audit**: Emit high-severity alert (`changed pricing` / `exhausted credit`) with request ID and provider response metadata (redacting secrets).
5. **Recovery gate**: Provider may return to `approved` only after a human completes Section 1 & Section 2 re-verification and updates `pricing_verified_at` and `reviewer`.

### 4.2 HTTP 429 (Rate Limit / Quota Exhausted)
Trigger: Upstream HTTP `429` or local quota ledger reaching 0 remaining on any dimension (`rpm`, `tpm`, `rpd`, `tpd`, `cloud_credits`, `neurons`).
1. **Honor `Retry-After` and `reset_tz`**: Stop sending requests to that provider/model until the indicated reset window; set local remaining quota for the exhausted dimension to `0`.
2. **Fallback**: Move to a distinct `approved` zero-cost provider (or `ollama_local`); do **not** spin in tight retry loops.
3. **Escalation to Auto-Block**: If `429` persists after the documented `reset_tz` window, or indicates free-tier revocation / account suspension / quota reduction, **auto-block** (`status: blocked`, `enabled: false`) and require manual re-verification per Section 3.

### 4.3 HTTP 401 / 403 (Auth / Authorization Failure)
1. **Auto-block credential/provider**: Stop using that credential immediately (`status: blocked`, `enabled: false`) and alert operators.
2. **Never circumvent**: Do not attempt multi-account evasion, proxy rotation, or unauthorized endpoints (`docs/plan.md` Section 2).
