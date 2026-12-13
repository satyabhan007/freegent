import os
import sys
import time
import uuid
import json
from typing import Optional, Dict, Any, AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request, Response, status, Depends
from fastapi.responses import StreamingResponse
from fastapi.security import HTTPBearer, HTTPAuthorizationCredentials

from app.schemas import (
    ChatRequest, ChatResponse, ChatChunk, ModelsResponse, ModelInfo,
    ModelCapabilities, TaskProfile, ProviderStatus, ProviderInfo,
    QuotaView, UsageView, HealthResponse, ErrorResponse, ErrorDetail
)
from app.upstream import Upstream, NullUpstream, LocalOllamaUpstream
from app.registry import load_registry, RegistryLoadError


security = HTTPBearer()
ADMIN_TOKEN = os.getenv("ADMIN_TOKEN", "dev-admin-token")

# Try to import policy package from ../policy
_policy_module = None
_ledger_instance = None
try:
    policy_path = Path(__file__).parent.parent.parent / "policy"
    if policy_path.exists():
        sys.path.insert(0, str(policy_path.parent))
        import policy
        _policy_module = policy
        _ledger_instance = policy.Ledger()
except ImportError:
    pass


@asynccontextmanager
async def lifespan(app: FastAPI):
    app.state.upstream: Upstream = NullUpstream()
    
    if os.getenv("LOCAL_OLLAMA_ENABLED", "false").lower() == "true":
        app.state.upstream = LocalOllamaUpstream()
    
    # Load provider registry at startup (fail-closed)
    try:
        registry = load_registry()
        app.state.registry = registry
        app.state.ledger = _ledger_instance
        app.state.policy = _policy_module
    except RegistryLoadError as e:
        print(f"FATAL: {e}")
        raise
    
    yield


app = FastAPI(
    title="Freegent Gateway",
    description="Zero-cost AI Gateway with OpenAI-compatible API",
    version="1.0.0",
    lifespan=lifespan
)


class ZeroCostGuard:
    def __init__(self, registry: Dict[str, ProviderInfo]):
        self.registry = registry

    async def preflight(self, provider_id: str) -> Optional[ErrorResponse]:
        provider = self.registry.get(provider_id)
        
        if not provider:
            return ErrorResponse(
                error=ErrorDetail(
                    message=f"Provider '{provider_id}' not found in registry",
                    type="provider_not_found",
                    code="provider_not_found"
                )
            )
        
        if provider.status != ProviderStatus.APPROVED:
            return ErrorResponse(
                error=ErrorDetail(
                    message=f"Provider '{provider_id}' is not approved. Status: {provider.status}",
                    type="zero_cost_violation",
                    code="zero_cost_violation"
                )
            )
        
        if not provider.pricing_verified_at:
            return ErrorResponse(
                error=ErrorDetail(
                    message=f"Provider '{provider_id}' pricing has not been verified",
                    type="zero_cost_violation",
                    code="zero_cost_violation"
                )
            )
        
        return None


@app.middleware("http")
async def middleware(request: Request, call_next):
    request_id = request.headers.get("x-request-id") or str(uuid.uuid4())
    request.state.request_id = request_id
    
    start_time = time.time()
    
    log_data = {
        "request_id": request_id,
        "method": request.method,
        "path": request.url.path,
        "client_host": request.client.host if request.client else None,
    }
    
    try:
        response = await call_next(request)
        
        process_time = time.time() - start_time
        log_data.update({
            "status_code": response.status_code,
            "process_time_ms": round(process_time * 1000, 2)
        })
        
        response.headers["x-request-id"] = request_id
        
        # Add X-Freegent-Provider header if provider was selected
        if hasattr(request.state, "provider_id") and request.state.provider_id:
            response.headers["X-Freegent-Provider"] = request.state.provider_id
        
        return response
    
    except Exception as e:
        process_time = time.time() - start_time
        log_data.update({
            "error": str(e),
            "process_time_ms": round(process_time * 1000, 2)
        })
        raise
    
    finally:
        log_data_safe = _redact_secrets(log_data)
        print(json.dumps(log_data_safe))


def _redact_secrets(data: Dict[str, Any]) -> Dict[str, Any]:
    redacted = data.copy()
    sensitive_keys = ["authorization", "api-key", "x-api-key", "token"]
    
    for key in list(redacted.keys()):
        if any(sensitive in key.lower() for sensitive in sensitive_keys):
            redacted[key] = "[REDACTED]"
    
    return redacted


def verify_admin(credentials: HTTPAuthorizationCredentials = Depends(security)) -> bool:
    if credentials.credentials != ADMIN_TOKEN:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid admin token"
        )
    return True


@app.get("/health", response_model=HealthResponse)
async def health():
    return HealthResponse(status="healthy", version="1.0.0")


@app.get("/quota", response_model=QuotaView)
async def get_quota(request: Request):
    ledger = request.app.state.ledger
    registry = request.app.state.registry
    
    if ledger is not None:
        # Use ledger snapshot for all registered providers
        # For now, return the first approved provider's quota
        for provider_id, provider in registry.items():
            if provider.status == ProviderStatus.APPROVED:
                try:
                    snapshot = ledger.snapshot(provider_id)
                    return QuotaView(
                        provider_id=provider_id,
                        rpm={"limit": ledger.limits(provider_id).get("rpm", 0), "remaining": snapshot.get("rpm", 0)},
                        tpm={"limit": ledger.limits(provider_id).get("tpm", 0), "remaining": snapshot.get("tpm", 0)},
                        rpd={"limit": ledger.limits(provider_id).get("rpd", 0), "remaining": snapshot.get("rpd", 0)},
                        tpd={"limit": ledger.limits(provider_id).get("tpd", 0), "remaining": snapshot.get("tpd", 0)},
                        cloud_credits={"limit": ledger.limits(provider_id).get("cloud_credits", 0), "remaining": snapshot.get("cloud_credits", 0)},
                        neurons={"limit": ledger.limits(provider_id).get("neurons", 0), "remaining": snapshot.get("neurons", 0)}
                    )
                except Exception:
                    pass
    
    # Fallback to registry free_quota
    for provider_id, provider in registry.items():
        if provider.status == ProviderStatus.APPROVED:
            if provider.free_quota:
                # Convert None values to 0 for quota dimensions
                quota = provider.free_quota
                return QuotaView(
                    provider_id=provider_id,
                    rpm={"limit": quota.get("rpm") or 0, "remaining": quota.get("rpm") or 0},
                    tpm={"limit": quota.get("tpm") or 0, "remaining": quota.get("tpm") or 0},
                    rpd={"limit": quota.get("rpd") or 0, "remaining": quota.get("rpd") or 0},
                    tpd={"limit": quota.get("tpd") or 0, "remaining": quota.get("tpd") or 0},
                    cloud_credits={"limit": quota.get("cloud_credits") or 0, "remaining": quota.get("cloud_credits") or 0},
                    neurons={"limit": quota.get("neurons") or 0, "remaining": quota.get("neurons") or 0}
                )
            else:
                # Approved provider but no quota info
                return QuotaView(provider_id=provider_id)
    
    # Fallback to empty quota
    return QuotaView(provider_id="none")


@app.get("/usage", response_model=UsageView)
async def get_usage():
    return UsageView(
        provider_id="null",
        requests=0,
        input_tokens=0,
        output_tokens=0,
        total_tokens=0
    )


@app.get("/v1/models", response_model=ModelsResponse)
async def list_models():
    models = []
    
    for profile in TaskProfile:
        capabilities = ModelCapabilities(
            max_context=4096,
            supports_streaming=True,
            supports_json_schema=False,
            supports_function_calling=False
        )
        
        models.append(ModelInfo(
            id=profile.value,
            capabilities=capabilities
        ))
    
    return ModelsResponse(data=models)


@app.post("/v1/chat/completions")
async def chat_completions(request: ChatRequest, http_request: Request):
    request_id = request.request_id or http_request.state.request_id
    
    registry = http_request.app.state.registry
    policy_module = http_request.app.state.policy
    
    # Determine provider_id
    provider_id = "ollama_local"  # Default to local for now
    
    # If policy module is available, use routing decision
    if policy_module is not None:
        try:
            # Use policy engine to select provider
            # For now, fallback to registry-only approach
            pass
        except Exception:
            # Fall back to registry-only
            pass
    
    # Create guard with current registry
    guard = ZeroCostGuard(registry)
    
    guard_error = await guard.preflight(provider_id)
    if guard_error:
        raise HTTPException(
            status_code=status.HTTP_402_PAYMENT_REQUIRED,
            detail=guard_error.error.model_dump()
        )
    
    # Set provider_id in request state for middleware to add header
    http_request.state.provider_id = provider_id
    
    upstream = http_request.app.state.upstream
    
    if request.stream:
        return StreamingResponse(
            _stream_response(upstream, request, request_id),
            media_type="text/event-stream"
        )
    else:
        response = await upstream.chat(request)
        response.id = request_id
        return response


async def _stream_response(
    upstream: Upstream,
    request: ChatRequest,
    request_id: str
) -> AsyncGenerator[str, None]:
    async for chunk in upstream.stream(request):
        chunk.id = request_id
        yield f"data: {chunk.model_dump_json()}\n\n"
    
    yield "data: [DONE]\n\n"


@app.post("/admin/providers/{provider_id}/approve")
async def approve_provider(provider_id: str, request: Request, admin_verified: bool = Depends(verify_admin)):
    # Registry is loaded from YAML, admin endpoints are now read-only for status checks
    registry = request.app.state.registry
    if provider_id in registry:
        return {"status": "already_in_registry", "provider_id": provider_id, "current_status": registry[provider_id].status}
    return {"status": "not_found", "provider_id": provider_id}


@app.post("/admin/providers/{provider_id}/block")
async def block_provider(provider_id: str, request: Request, admin_verified: bool = Depends(verify_admin)):
    # Registry is loaded from YAML, admin endpoints are now read-only for status checks
    registry = request.app.state.registry
    if provider_id in registry:
        return {"status": "read_only_registry", "provider_id": provider_id, "current_status": registry[provider_id].status}
    return {"status": "not_found", "provider_id": provider_id}


@app.exception_handler(HTTPException)
async def http_exception_handler(request: Request, exc: HTTPException):
    # Handle both string and dict detail
    detail = exc.detail
    if isinstance(detail, dict):
        # Already an error dict, pass through
        error_dict = detail
    else:
        error_dict = {
            "message": str(detail),
            "type": "http_error",
            "code": str(exc.status_code)
        }
    
    return Response(
        content=json.dumps({"error": error_dict}),
        status_code=exc.status_code,
        media_type="application/json"
    )


@app.exception_handler(Exception)
async def general_exception_handler(request: Request, exc: Exception):
    return Response(
        content=ErrorResponse(
            error=ErrorDetail(
                message=str(exc),
                type="internal_error",
                code="internal_error"
            )
        ).model_dump_json(),
        status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
        media_type="application/json"
    )
