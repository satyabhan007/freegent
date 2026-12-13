# Track: Gateway API (owner: devin)

Read /home/satya/freegent/docs/plan.md sections 3, 10, 13, and /home/satya/freegent/README.md.

Build in /home/satya/freegent/gateway:

1. Python 3.11+ FastAPI service skeleton, packaged for Docker later:
   - `POST /v1/chat/completions` — OpenAI-compatible request/response shape, streaming via SSE (text/event-stream), supports `model`, `messages`, `max_tokens`, `temperature`, `stream`, optional `response_format` json_schema passthrough, `request_id`, `task_profile`.
   - `GET /v1/models` — lists profile aliases (fast, balanced, coding, reasoning, long-context, sensitive-local) plus a `capabilities` block.
   - `GET /health`, `GET /quota`, `GET /usage`.
   - `POST /admin/providers/{id}/approve|block` stub with auth dependency (bearer token from env ADMIN_TOKEN; 401 otherwise).
2. Core contracts in `gateway/app/schemas.py` (pydantic v2): ChatRequest, ChatResponse, Choice, Usage, ProviderInfo, QuotaView.
3. Upstream abstraction `gateway/app/upstream.py`: `Upstream` protocol with `chat()` and `stream()`; a `NullUpstream` and a `LocalOllamaUpstream` that talks to http://127.0.0.1:11434 via httpx (disabled by default through env LOCAL_OLLAMA_ENABLED=false). No other provider adapters.
4. Middleware: request-id injection, structured JSON logging with secret redaction (never log Authorization or api-key headers), consistent error envelope with OpenAI-style error objects.
5. Zero-cost guard hook: a `preflight()` call that refuses (HTTP 402-style error code `zero_cost_violation`) when the target provider is not marked approved+verified, with a pluggable interface the policy track can implement.
6. Tests (pytest + httpx AsyncClient, no network): schema validation, streaming format, 401 on admin without token, zero-cost refusal path, redaction test.
7. `gateway/Dockerfile` and `gateway/requirements.txt` (pinned).

Acceptance: `cd gateway && python -m pytest -q` passes offline; README-style REPORT.md documents endpoints and env vars.
