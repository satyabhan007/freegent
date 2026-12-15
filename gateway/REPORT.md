# Gateway API - Implementation Report

## Overview

This is the gateway track implementation for the Freegent Zero-Cost AI Gateway. It provides an OpenAI-compatible API service built with FastAPI, featuring streaming support, provider abstraction, and zero-cost enforcement guards.

**Phase 2 Integration:** Registry loading from YAML, policy package integration, ledger-based quota, and approved-only enforcement with response headers.

## What Was Built

### Project Structure

```
gateway/
├── app/
│   ├── __init__.py
│   ├── main.py          # FastAPI application with all endpoints
│   ├── schemas.py       # Pydantic v2 models for request/response
│   ├── upstream.py      # Upstream provider abstraction
│   └── registry.py      # Provider registry loader from YAML
├── tests/
│   ├── __init__.py
│   └── test_main.py     # Offline pytest tests
├── Dockerfile           # Container build definition
├── requirements.txt     # Pinned Python dependencies
└── pytest.ini           # Test configuration
```

### Core Components

#### 1. Schemas (`app/schemas.py`)

Pydantic v2 models defining the core contracts:
- `ChatRequest`: OpenAI-compatible chat request with `model`, `messages`, `max_tokens`, `temperature`, `stream`, `response_format`, `request_id`, `task_profile`
- `ChatResponse` / `ChatChunk`: Response shapes for non-streaming and streaming modes
- `ModelsResponse` / `ModelInfo`: Model listing with capabilities block
- `ProviderInfo`: Provider registry fields (id, access_type, status, terms_reviewed_at, pricing_verified_at, free_quota, reset_tz, data_retention, capabilities)
- `QuotaView`: Quota dimensions (rpm, tpm, rpd, tpd, cloud_credits, neurons)
- `UsageView`: Usage tracking (requests, input_tokens, output_tokens, total_tokens)
- `TaskProfile`: Enum (fast, balanced, coding, reasoning, long-context, sensitive-local)
- Error response types matching OpenAI error format

#### 2. Upstream Abstraction (`app/upstream.py`)

Protocol-based provider interface:
- `Upstream` protocol with `chat()` and `stream()` methods
- `NullUpstream`: Default stub returning placeholder responses
- `LocalOllamaUpstream`: Talks to http://127.0.0.1:11434 via httpx (disabled by default via `LOCAL_OLLAMA_ENABLED=false`)
- `parse_chat_completion_path()`: Regex helper for parsing chat completion paths (`/v1/chat/completions` or `/v1/chat/completions/{model_id}`)

#### 3. Registry Loader (`app/registry.py`)

Loads provider registry from YAML:
- Reads from `../providers/registry.yaml` by default
- Override path via `FREEGENT_REGISTRY` environment variable
- Fail-closed: raises `RegistryLoadError` if file missing or invalid
- Validates YAML structure and provider fields
- Converts YAML to `ProviderInfo` objects with proper status enum

#### 4. FastAPI Application (`app/main.py`)

**Endpoints:**
- `POST /v1/chat/completions` - OpenAI-compatible chat completions with SSE streaming
- `GET /v1/models` - Lists task profile aliases with capabilities
- `GET /health` - Health check
- `GET /quota` - Quota status (ledger snapshot if available, else registry free_quota)
- `GET /usage` - Usage statistics
- `POST /admin/providers/{id}/approve` - Check provider status (auth required, read-only)
- `POST /admin/providers/{id}/block` - Check provider status (auth required, read-only)

**Middleware:**
- Request-ID injection (from header or auto-generated)
- Structured JSON logging with secret redaction (Authorization, api-key headers)
- Consistent error envelope with OpenAI-style error objects
- Process time tracking
- **X-Freegent-Provider header**: Added to responses when provider is selected

**Zero-Cost Guard:**
- `ZeroCostGuard` takes registry in constructor (loaded at startup)
- `preflight()` checks: provider exists, status==approved, pricing_verified_at set
- Returns error with code `zero_cost_violation` for any violation
- Registry is loaded from YAML at startup (fail-closed on missing/invalid)

**Policy Integration:**
- Attempts to import `policy` package from `../policy` at startup
- If available, stores `policy.Ledger()` instance in app state
- Uses ledger snapshot for `/quota` when ledger is available
- Falls back to registry `free_quota` when ledger unavailable
- Policy routing decision is stubbed (registry-only for now)

**Authentication:**
- Admin endpoints require Bearer token from `ADMIN_TOKEN` env var
- HTTPBearer security scheme

### Environment Variables

| Variable | Description | Default |
|----------|-------------|---------|
| `ADMIN_TOKEN` | Bearer token for admin endpoints | `dev-admin-token` |
| `LOCAL_OLLAMA_ENABLED` | Enable LocalOllamaUpstream | `false` |
| `FREEGENT_REGISTRY` | Path to provider registry YAML | `../providers/registry.yaml` |

No AI provider API keys are hardcoded. Secrets are referenced as env var names only:
- `OLLAMA_API_KEY`
- `GEMINI_API_KEY`
- `GROQ_API_KEY`
- `OPENROUTER_API_KEY`
- `MISTRAL_API_KEY`
- `CLOUDFLARE_API_TOKEN`

### Tests (`tests/test_main.py`)

Offline pytest tests using httpx AsyncClient (no network calls):
- Schema validation tests
- Health, quota, usage endpoints
- Models listing with task profiles
- Chat completions (non-streaming and streaming)
- Chat with optional parameters (task_profile, request_id, temperature, max_tokens, response_format)
- Admin endpoints (approve/block with and without token)
- Zero-cost guard path (approved provider, unapproved provider, provider not found, pricing not verified)
- Request-ID middleware
- Secret redaction test
- **Registry load fail-closed tests** (missing file, invalid YAML)
- **X-Freegent-Provider header test**
- **Approved-only allow/deny tests**

All 28 tests pass offline.

### Dockerfile

Multi-stage build based on `python:3.11-slim`:
- **Builder stage**: Installs dependencies to `/root/.local`
- **Runtime stage**: Copies dependencies and application code
- Security: Runs as non-root `appuser` user
- Environment: `PYTHONUNBUFFERED=1`, `LOCAL_OLLAMA_ENABLED=false`, `PYTHONDONTWRITEBYTECODE=1`
- Exposes port 8000
- Runs uvicorn with `app.main:app`

## How to Run

### Local Development

```bash
cd /home/satya/freegent/gateway

# Create virtual environment
python3 -m venv venv
source venv/bin/activate  # On Windows: venv\Scripts\activate

# Install dependencies
pip install -r requirements.txt

# Run tests
python -m pytest -q

# Run server (will load registry from ../providers/registry.yaml)
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

### Docker

```bash
cd /home/satya/freegent/gateway

# Build image
docker build -t freegent-gateway .

# Run container
docker run -p 8000:8000 \
  -e ADMIN_TOKEN=your-secret-token \
  -e LOCAL_OLLAMA_ENABLED=false \
  -e FREEGENT_REGISTRY=/path/to/registry.yaml \
  -v /path/to/registry.yaml:/path/to/registry.yaml:ro \
  freegent-gateway
```

## API Usage Examples

### List Models

```bash
curl http://localhost:8000/v1/models
```

### Chat Completion (Non-Streaming)

```bash
curl -X POST http://localhost:8000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "balanced",
    "messages": [{"role": "user", "content": "Hello"}],
    "stream": false
  }'
```

Response includes `X-Freegent-Provider: ollama_local` header for approved providers.

### Chat Completion (Streaming)

```bash
curl -X POST http://localhost:8000/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{
    "model": "fast",
    "messages": [{"role": "user", "content": "Hello"}],
    "stream": true
  }'
```

### Quota Status

```bash
curl http://localhost:8000/quota
```

Returns quota from ledger snapshot if policy ledger is available, otherwise from registry `free_quota`.

### Admin: Check Provider Status

```bash
curl -X POST http://localhost:8000/admin/providers/ollama_local/approve \
  -H "Authorization: Bearer your-admin-token"
```

## Phase 1 Completion Changes

### Route Parsing Helper
- Added `parse_chat_completion_path()` function to `app/upstream.py`
- Regex pattern: `^/v1/chat/completions(?:/([^/]+))?$`
- Returns tuple `(is_chat_completion, model_id)`
- Supports both `/v1/chat/completions` and `/v1/chat/completions/{model_id}` patterns

### Dockerfile Multi-Stage Build
- **Builder stage**: Uses `python:3.11-slim as builder` to install dependencies with `pip install --user`
- **Runtime stage**: Fresh `python:3.11-slim` image with only runtime files
- Dependencies copied from builder via `COPY --from=builder /root/.local /root/.local`
- **Security**: Creates non-root `appuser` user and group, changes ownership of `/app`, runs as `appuser`
- **Optimization**: `PYTHONDONTWRITEBYTECODE=1` to skip `.pyc` file generation
- **PATH**: Updated to include `/root/.local/bin` for installed scripts

### Quota Endpoint Verification
- Confirmed `/quota` endpoint correctly uses ledger snapshot when `policy.Ledger` is available
- Falls back to registry `free_quota` when ledger is unavailable
- Converts None quota values to 0 for Pydantic validation
- Returns first approved provider's quota from registry when ledger not present

### Test Results
- All 28 tests pass offline with `./venv/bin/python -m pytest -q`
- No network calls during test execution
- Tests cover: schema validation, endpoints, zero-cost guard, registry loading, headers

## Phase 2 Integration Changes

### Registry Loading
- Added `app/registry.py` with `load_registry()` function
- Loads from `../providers/registry.yaml` by default
- Override via `FREEGENT_REGISTRY` env var
- Fail-closed: raises `RegistryLoadError` on missing/invalid file
- Registry loaded at startup in `lifespan()` hook

### Zero-Cost Guard Enhancement
- `ZeroCostGuard` now takes registry in constructor
- `preflight()` enforces: provider exists, status==approved, pricing_verified_at set
- No longer uses in-memory mock registry
- Guard instance created per-request with current registry

### Response Header
- Middleware adds `X-Freegent-Provider` header when provider is selected
- Header value is the provider_id from the registry

### Policy Package Integration
- Attempts to import `policy` from `../policy` at startup
- Stores `policy.Ledger()` instance in app state if available
- Stores `policy` module for future routing integration
- Gracefully degrades if policy package not found

### Quota Endpoint Enhancement
- Returns ledger snapshot when ledger is available
- Falls back to registry `free_quota` when ledger unavailable
- Converts None quota values to 0 for validation

### Admin Endpoint Changes
- Changed from read-write to read-only status checks
- Registry is loaded from YAML, admin endpoints now report current status
- Returns `already_in_registry` with current status if provider exists
- Returns `not_found` if provider doesn't exist in registry

### Additional Tests
- `test_registry_load_fail_closed`: Tests missing registry file error
- `test_registry_load_invalid_yaml`: Tests invalid YAML error
- `test_freegent_provider_header`: Tests X-Freegent-Provider header presence
- `test_chat_denied_for_unapproved_provider`: Tests denial for unapproved provider
- `test_chat_allowed_for_approved_provider`: Tests allowance for approved provider
- Updated zero-cost guard tests to use new constructor pattern

## Open Questions

1. **Policy Routing Integration**: The policy package is imported but the routing decision logic (`policy.decide()`) is not yet integrated into the chat completions endpoint. Currently defaults to `ollama_local` provider.

2. **OmniRoute Integration**: The current upstream abstraction only has NullUpstream and LocalOllamaUpstream. Additional provider adapters (Gemini, Groq, OpenRouter, etc.) should be added through the provider discovery process.

3. **Cache Layer**: No caching implementation yet. The plan specifies exact-match, semantic, and RAG cache layers.

4. **Task Classification**: The `task_profile` field is passed through but not used for routing logic. Actual task classification and model selection logic needs to be implemented.

5. **Observability**: Structured logging is in place, but Prometheus metrics and Grafana dashboards are not yet implemented.

6. **Ledger Initialization**: When policy ledger is available, it needs to be initialized with quota limits from the registry. Currently the ledger is empty.

## Acceptance Criteria Met

- [x] Python 3.11+ FastAPI service skeleton
- [x] `POST /v1/chat/completions` with OpenAI-compatible shape, SSE streaming
- [x] `GET /v1/models` listing profile aliases with capabilities
- [x] `GET /health`, `GET /quota`, `GET /usage`
- [x] `POST /admin/providers/{id}/approve|block` with auth dependency
- [x] Core contracts in `app/schemas.py` (Pydantic v2)
- [x] Upstream abstraction with `Upstream` protocol, `NullUpstream`, `LocalOllamaUpstream`
- [x] Middleware: request-id injection, structured JSON logging with secret redaction, error envelope
- [x] Zero-cost guard hook (`preflight()`) refusing unapproved/unverified providers
- [x] Tests (pytest + httpx AsyncClient, no network) passing offline
- [x] `Dockerfile` and `requirements.txt` (pinned)
- [x] `python -m pytest -q` passes offline (28 tests)
- [x] **Phase 1:** Regex route parsing helper in `app/upstream.py` for chat completion path handling
- [x] **Phase 1:** Multi-stage Dockerfile (builder stage for deps, slim runtime, non-root USER)
- [x] **Phase 1:** Verified `/quota` ledger-snapshot path and registry `free_quota` fallback
- [x] **Phase 2:** Load provider registry from `../providers/registry.yaml` (env `FREEGENT_REGISTRY` override)
- [x] **Phase 2:** Fail-closed if registry missing/invalid
- [x] **Phase 2:** ZeroCostGuard.preflight allows only status==approved providers
- [x] **Phase 2:** ZeroCostGuard.preflight denies otherwise (HTTP 402)
- [x] **Phase 2:** Response header `X-Freegent-Provider` set on successful requests
- [x] **Phase 2:** Policy package integration (import from `../policy` when available)
- [x] **Phase 2:** `/quota` returns ledger snapshot when policy ledger importable
- [x] **Phase 2:** `/quota` falls back to registry `free_quota` when ledger unavailable
- [x] **Phase 2:** Tests for fail-closed registry load, approved-only allow/deny, header presence
