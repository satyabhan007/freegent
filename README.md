# Freegent multi-agent build — ground rules

Source plan: `docs/plan.md` (from Freegent_Zero_Cost_AI_Gateway_Implementation_Plan.docx).
Repo root: /home/satya/freegent

Tracks (one directory each, never edit outside yours):
- gateway/   — devin
- policy/    — opencode
- deploy/    — hermes
- providers/ — agy

Rules for every agent:
1. Read docs/plan.md first. It is the spec of record.
2. Stay inside your directory. Do not touch other tracks' files.
3. NO network calls to AI providers. No inference requests, free or paid. Design + code + offline tests only.
4. Never hardcode secrets. Reference env var names only (OLLAMA_API_KEY, GEMINI_API_KEY, GROQ_API_KEY, OPENROUTER_API_KEY, MISTRAL_API_KEY, CLOUDFLARE_API_TOKEN).
5. Zero-cost is a hard invariant: unknown price => deny; no paid fallback.
6. Deliverables: working code/config where the brief says so, tests that run offline, plus REPORT.md in your directory (what you built, how to run/test it, open questions).
7. When done, print a one-paragraph summary in your terminal and stop.

Hand-off contract between tracks (keep names stable):
- OpenAI-compatible API: POST /v1/chat/completions, GET /v1/models, /health, /quota, /usage, admin provider control API.
- Task profiles: fast, balanced, coding, reasoning, long-context, sensitive-local.
- Quota dimensions: rpm, tpm, rpd, tpd, cloud_credits, neurons.
- Provider registry fields: id, access_type, status(draft|approved|blocked), terms_reviewed_at, pricing_verified_at, free_quota, reset_tz, data_retention, capabilities.
