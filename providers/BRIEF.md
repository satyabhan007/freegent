# Track: Provider registry + verification gates (owner: agy)

Read /home/satya/freegent/docs/plan.md sections 4, 5, 13, 15 and /home/satya/freegent/README.md.

Build in /home/satya/freegent/providers:

1. `providers/registry.yaml` — every provider named in the plan (ollama_cloud, ollama_local, gemini, groq, mistral, openrouter, cloudflare, cerebras, others) with fields: id, display_name, access_type, status (draft by default; ollama_local may be approved with note), terms_reviewed_at, pricing_verified_at, free_quota {dimensions: rpm/tpm/rpd/tpd/credits/neurons}, reset_tz, data_retention, capabilities, docs links from plan section 16. Nothing gets status: approved without an explicit reviewer/date field.
2. `providers/schema.json` — JSON Schema for the registry file.
3. `providers/validate.py` — stdlib-only validator: schema shape, unknown price => error, status=approved requires terms_reviewed_at and pricing_verified_at and reviewer, openrouter requires free_models_only marker, no secret-looking strings in file. Exit codes documented.
4. `providers/verify.py` — offline-by-default gate runner: `--dry-run` prints the per-provider verification checklist (what a human must confirm: balance, model IDs, limits, region, data terms); `--live` refuses unless `ALLOW_LIVE_PROVIDER_PROBES=1` and even then only performs a single minimal request stub (raise NotImplementedError instead of actually calling APIs — this repo must not spend or hit providers).
5. `providers/CHECKS.md` — the human verification checklist per provider, weekly re-verification procedure, and what to do on 402/429 or price change (auto-block).
6. `providers/acceptance.md` — the section 13 test matrix expanded into concrete cases with pass criteria and a results table to fill.
7. Tests: `providers/test_validate.py` (pytest, offline) covering each rule; runnable via `cd providers && python -m pytest -q`.

Acceptance: `python providers/validate.py` passes on the shipped registry; tests pass; REPORT.md summarizes which providers are safely enabled (expected: ollama_local only) and which need live verification.
