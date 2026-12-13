
Freegent — Unified Zero-Cost AI Gateway
Complete implementation plan | Version 1.0 | 15 November 2026
Status: implementation-ready architecture; provider quotas, model IDs and billing behavior require live verification before activation.
1. Executive decision and scope
Build one OpenAI-compatible gateway for Freegent applications, coding agents, ERP workflows and research. OmniRoute is the primary upstream router; a lightweight Freegent control plane enforces zero-spend policy, routing, observability and privacy. Integrate Ollama Cloud as a separately metered hosted provider and Local Ollama as the hardware-limited offline fallback.
Primary KPI: successful quality-acceptable tasks per day at ₹0 API spend. Secondary KPIs: provider availability, p95 latency, tokens per successful task, cache hit rate, and rejected billable requests.
2. Non-negotiable requirements
Hard spending cap of ₹0 for provider APIs; fail closed when pricing or remaining credits are unknown.
Use only accounts, keys, endpoints and quotas authorized by their providers; no multi-account evasion, proxy abuse or unauthorized scraping.
Encrypt secrets; never expose keys in clients, logs or repositories.
Do not route personal candidate, medical or fee data to unapproved public services.
Allow manual model overrides only if they pass cost, privacy and capability gates.
Treat published aggregate token totals as estimates, not per-user entitlements.
3. Reference architecture
Clients (ERP, agents, web apps, CLI) → authentication/rate limiting → Freegent gateway → cache and context optimizer → task classifier → policy engine + quota ledger → OmniRoute and direct approved adapters → provider APIs / Ollama Cloud / Local Ollama. Responses flow through quality checks, token accounting and audit logging.
Core components
Service
Responsibility
Recommended implementation
Gateway API
OpenAI-compatible /v1/chat/completions and /v1/models; streaming
FastAPI or Node.js, containerized
OmniRoute
Provider discovery and model dispatch
Pinned release, configuration in Git
Quota ledger
RPM/TPM/RPD, billing periods, remaining credits
PostgreSQL + Redis
Router
Task classification, model selection, fallback
Policy rules + benchmark scores
Cache
Exact-match, safe semantic and RAG cache
Redis; vector index optional
Observability
Token/cost metrics, traces, alerts
Prometheus/Grafana or equivalent
Local runtime
Offline/private tasks
Ollama, pinned models
4. Provider inventory and onboarding
Provider
Access type
Verification gate
Ollama Cloud
Hosted cloud API; free allowance only if shown in account
Confirm current free balance, model IDs, API auth and no paid overage
Local Ollama
Self-hosted inference
Confirm CPU/GPU RAM, context and model license
Google Gemini
Model-specific free API tier
Check account region, RPM/TPM/RPD and data terms
Groq
Free developer quotas for eligible models
Check actual limits and model availability
Mistral
Eligibility-dependent developer/free access
Confirm console balance and limits
OpenRouter
Free-tagged models; request/day limits
Filter :free models; reject paid fallbacks
Cloudflare Workers AI
Usage allowance measured in neurons
Track neuron consumption separately
Cerebras
Eligibility-dependent API access
Verify live limits
Other OmniRoute catalog entries
Varied; keyless/OAuth/trial/paid
Disable until verified and compliant
Provider discovery process: inspect official pricing and limits pages; test a single minimal request; record account-specific quota, reset timezone, model capabilities, data retention, and fallback behavior; approve provider in a registry. Reverify weekly and after HTTP 402/429 or price changes.
5. Ollama Cloud and Local Ollama integration
Ollama Cloud
Create an official Ollama account and API credential only through supported account flows.
Use OmniRoute’s supported Ollama Cloud adapter if available; otherwise a direct official API adapter.
Discover current cloud models dynamically; do not hardcode catalog examples as guaranteed active/free.
Record cloud request and token limits separately from local usage.
If free allowance is exhausted or unknown, disable cloud routing; never auto-upgrade.
Local Ollama
Install Ollama on a controlled machine; bind to loopback/private network; do not expose unauthenticated port publicly.
Pull license-compatible models sized to available memory; maintain small/medium coding and general-purpose profiles.
Use local models for sensitive records, classification, extraction and cache misses when quality is sufficient.
Set CPU/GPU concurrency and context caps to prevent memory exhaustion.
Model names and cloud access should be discovered at deployment; aliases such as local-small, local-code and cloud-reasoning remain stable even when upstream models change.
6. Routing algorithm
For each request: (1) authenticate and classify privacy level; (2) estimate tokens and task complexity; (3) check exact cache; (4) shortlist locally capable models; (5) filter all candidates by permitted data policy, verified zero-price status, supported features, quota, health and context; (6) score quality, capacity, reliability and latency; (7) reserve quota atomically; (8) execute with bounded retries; (9) reconcile actual usage; (10) record metrics and cache eligible results.
Suggested initial score = 0.35 task-quality + 0.25 quota-headroom + 0.20 reliability + 0.10 latency + 0.10 token-efficiency. Tune with benchmark data; hard filters always precede scoring.
Fallback and retry
On 429 honor Retry-After and quota reset; move to a distinct permitted provider if available.
On 5xx/timeouts use exponential backoff with jitter; maximum 2 retries per provider.
On 401/403/402 stop that credential and alert; never try to circumvent authorization or billing.
Use idempotency keys and request IDs; avoid retrying non-idempotent agent tool calls.
If no free candidate remains, queue nonurgent tasks or return a clear capacity-exhausted error.
7. Token-efficiency design
Exact cache: hash normalized prompt, model version, system policy and privacy scope; TTL by data freshness.
Semantic cache: only for low-risk informational tasks, similarity threshold calibrated on false-hit rate.
RAG: chunk and retrieve relevant passages rather than resend entire documents.
Conversation memory: summarize stale turns with provenance and preserve essential constraints.
Cap max_output_tokens by task; use structured JSON output where supported.
Batch requests only where officially supported and without worsening latency or data exposure.
Do not compress legal, medical, numerical or financial details without validation.
Track quality-adjusted tokens saved, not just raw compression percentage.
8. Quota and cost control
Ledger schema: providers(id, status, terms_reviewed_at); credentials(id, provider_id, secret_ref, owner); models(id, provider_id, upstream_id, capabilities, pricing_verified_at); quotas(provider_id, account_id, unit, limit, period, reset_at, remaining); requests(id, task_type, provider_id, model_id, input_tokens, output_tokens, status, cost, latency_ms); reservations(id, quota_id, amount, expires_at).
Maintain independent limit dimensions: requests/minute, tokens/minute, requests/day, tokens/day, cloud credits, and Cloudflare neurons. Use Redis atomic reservations and reconcile against provider responses. Treat missing or stale price metadata as blocked; require explicit approval to enable a provider. Set provider budget limit to zero and disable paid model IDs.
9. Configuration blueprint
Example policy (illustrative, not a vendor-specific OmniRoute configuration):
gateway:
  enforce_zero_cost: true
  unknown_price_action: deny
  allow_paid_fallback: false
  require_provider_approval: true
  privacy_default: restricted
  retries_per_provider: 2
  cache:
    exact_enabled: true
    semantic_enabled_for: [public_general_qa]
providers:
  ollama_local: {enabled: true, priority: 1}
  ollama_cloud: {enabled: false, require_verified_free_balance: true}
  gemini: {enabled: false, require_quota_check: true}
  groq: {enabled: false, require_quota_check: true}
  openrouter: {enabled: false, free_models_only: true}
  mistral: {enabled: false, require_quota_check: true}
  cloudflare: {enabled: false, quota_unit: neurons}
  others: {enabled: false}
Secrets: OLLAMA_API_KEY, GEMINI_API_KEY, GROQ_API_KEY, OPENROUTER_API_KEY and other credentials live only in a secret manager or protected environment variables. Never put them in policy YAML or frontend bundles.
10. API and application integration
Expose POST /v1/chat/completions, GET /v1/models, GET /health, GET /quota, GET /usage and an administrator-only provider control API.
Support streaming, JSON schema outputs where upstream permits, cancellation, timeouts and request IDs.
Provide task profiles: fast, balanced, coding, reasoning, long-context, sensitive-local.
ERP: keep candidate identifiers pseudonymous where feasible; send fee/medical data only to approved local or contractually compliant endpoints.
Agent tooling: separate model inference from tool execution, require authorization for destructive actions.
11. Deployment and security
Initial deployment: Docker Compose with gateway, OmniRoute, Redis, PostgreSQL, Ollama (where hardware permits), reverse proxy and monitoring. Use TLS, firewall, least-privilege service accounts, encrypted backups, log redaction, patching, pinned images and network egress controls. Production high availability can be added later.
CI/CD: static checks, unit tests, secret scanning, dependency vulnerability checks, staging quota simulation, signed release artifacts and rollback procedure. Record provider terms and licensing decisions.
12. Monitoring dashboard and alerts
By provider: requests, successful requests, token counts, free allowance consumed, resets, HTTP 429/402/5xx, p50/p95 latency.
By task: success, human/automatic quality score, cache hits, estimated tokens avoided, queue wait time.
Alerts: 80% and 95% quota consumption, changed pricing, exhausted credit, failed provider, secret leakage, abnormal traffic.
Daily report: ₹0 API charges verified, blocked paid requests, remaining quota and expected next reset.
13. Test and acceptance plan
Test
Pass criterion
Zero-cost guard
Unknown/paid models rejected, no billable calls in test cases
Provider outage
Permitted fallback or queue; no infinite retries
Quota exhaustion
Atomic limiter prevents exceeding locally tracked quota
Privacy
Restricted ERP data never sent to unapproved providers
Cache correctness
No cross-user cache leakage or unsafe stale reuse
Ollama Cloud
Free allowance verified; exhausted balance blocks cloud calls
Local Ollama
Health checks, resource limits and private routing work
Observability
Every request attributable to task/provider/model and token usage
14. Delivery plan, owners and milestones
Days
Deliverable
Exit gate
1–2
Provider and legal inventory; architecture
Approved free-only provider registry
3–4
Gateway, auth, secret storage, OmniRoute
End-to-end basic inference
5–6
Ollama local/cloud and initial provider adapters
Cloud allowance verification; local fallback
7–8
Quota ledger and zero-cost hard guard
Paid-route rejection tests pass
9–10
Task routing, retries, queues, cache
Fault-injection tests pass
11–12
Metrics, alerts, dashboards
Token reconciliation validated
13–14
Security, privacy, load testing, documentation
Production readiness checklist signed
Suggested responsibilities: technical lead owns architecture; backend engineer owns gateway and routing; infrastructure engineer owns deployment and monitoring; security/privacy reviewer approves data destinations; QA owner validates zero-spend and reliability.
15. Risks, assumptions and decisions
Free tiers, available models and pricing can change without notice; use automated discovery plus manual approval.
Cloud-free access may be absent or insufficient in the user’s region/account; local Ollama is the guaranteed API-billing fallback, not a guarantee of zero electricity cost.
OmniRoute capabilities and config names must be checked against the exact pinned release.
Model quality varies; do not sacrifice accuracy solely to maximize token counts.
Shared infrastructure and provider fair-use policies may restrict aggregate throughput.
Decisions required: deployment hardware, accepted data classes, expected daily requests, concurrency target and minimum task quality.
16. Reference links
https://github.com/NStambovsky/OmniRoute
https://omniroute.hagicode.com/en-US/getting-started/free-tiers-guide/
https://ollama.com/pricing
https://ollama.com/settings/usage
https://ai.google.dev/gemini-api/docs/rate-limits
https://console.groq.com/docs/rate-limits
https://openrouter.ai/collections/free-models
https://developers.cloudflare.com/workers-ai/platform/pricing/
https://ollama.com/
Final delivery criterion: one stable gateway endpoint serves approved applications, chooses suitable free/local models, never initiates an unapproved paid call, protects sensitive data, and produces auditable usage records.
