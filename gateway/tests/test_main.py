import pytest
import os
import tempfile
from pathlib import Path
from httpx import AsyncClient, ASGITransport

os.environ["ADMIN_TOKEN"] = "test-admin-token"
os.environ["LOCAL_OLLAMA_ENABLED"] = "false"

from app.main import app
from app.schemas import ChatRequest, Message, TaskProfile, ProviderStatus, ProviderInfo
from app.upstream import NullUpstream
from app.registry import load_registry, RegistryLoadError


@pytest.fixture
async def client():
    from app.main import app
    # Initialize app state with mock registry for tests
    app.state.upstream = NullUpstream()
    app.state.registry = {
        "ollama_local": ProviderInfo(
            id="ollama_local",
            access_type="self_hosted",
            status=ProviderStatus.APPROVED,
            terms_reviewed_at="2026-12-13T00:00:00Z",
            pricing_verified_at="2026-12-13T00:00:00Z",
            free_quota={"rpm": None, "tpm": None, "rpd": None, "tpd": None, "cloud_credits": 0, "neurons": 0},
            reset_tz="local",
            data_retention="local_only_no_egress",
            capabilities={"task_profiles": ["fast", "balanced"], "streaming": True}
        ),
        "gemini": ProviderInfo(
            id="gemini",
            access_type="free_api_tier",
            status=ProviderStatus.DRAFT,
            terms_reviewed_at=None,
            pricing_verified_at=None,
            free_quota=None,
            reset_tz=None,
            data_retention=None,
            capabilities=None
        )
    }
    app.state.ledger = None
    app.state.policy = None
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as ac:
        yield ac


@pytest.mark.asyncio
async def test_health_endpoint(client):
    response = await client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "healthy"
    assert "version" in data


@pytest.mark.asyncio
async def test_quota_endpoint(client):
    response = await client.get("/quota")
    assert response.status_code == 200
    data = response.json()
    assert "provider_id" in data
    assert "rpm" in data
    assert "tpm" in data


@pytest.mark.asyncio
async def test_usage_endpoint(client):
    response = await client.get("/usage")
    assert response.status_code == 200
    data = response.json()
    assert "provider_id" in data
    assert "requests" in data
    assert "total_tokens" in data


@pytest.mark.asyncio
async def test_list_models(client):
    response = await client.get("/v1/models")
    assert response.status_code == 200
    data = response.json()
    assert data["object"] == "list"
    assert "data" in data
    assert len(data["data"]) > 0
    
    model_ids = [m["id"] for m in data["data"]]
    for profile in TaskProfile:
        assert profile.value in model_ids


@pytest.mark.asyncio
async def test_chat_completions_non_streaming(client):
    request = {
        "model": "balanced",
        "messages": [
            {"role": "user", "content": "Hello"}
        ],
        "stream": False
    }
    response = await client.post("/v1/chat/completions", json=request)
    assert response.status_code == 200
    data = response.json()
    assert data["object"] == "chat.completion"
    assert "id" in data
    assert "choices" in data
    assert len(data["choices"]) > 0
    assert "usage" in data


@pytest.mark.asyncio
async def test_chat_completions_streaming(client):
    request = {
        "model": "fast",
        "messages": [
            {"role": "user", "content": "Hello"}
        ],
        "stream": True
    }
    response = await client.post("/v1/chat/completions", json=request)
    assert response.status_code == 200
    assert response.headers["content-type"] == "text/event-stream; charset=utf-8"
    
    content = response.text
    assert "data: " in content
    assert "[DONE]" in content


@pytest.mark.asyncio
async def test_chat_completions_with_task_profile(client):
    request = {
        "model": "coding",
        "messages": [
            {"role": "user", "content": "Write a function"}
        ],
        "stream": False,
        "task_profile": "coding"
    }
    response = await client.post("/v1/chat/completions", json=request)
    assert response.status_code == 200
    data = response.json()
    assert data["object"] == "chat.completion"


@pytest.mark.asyncio
async def test_chat_completions_with_request_id(client):
    request = {
        "model": "balanced",
        "messages": [
            {"role": "user", "content": "Hello"}
        ],
        "stream": False,
        "request_id": "test-req-123"
    }
    response = await client.post("/v1/chat/completions", json=request)
    assert response.status_code == 200
    data = response.json()
    assert data["id"] == "test-req-123"


@pytest.mark.asyncio
async def test_chat_completions_with_temperature(client):
    request = {
        "model": "balanced",
        "messages": [
            {"role": "user", "content": "Hello"}
        ],
        "stream": False,
        "temperature": 0.5
    }
    response = await client.post("/v1/chat/completions", json=request)
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_chat_completions_with_max_tokens(client):
    request = {
        "model": "balanced",
        "messages": [
            {"role": "user", "content": "Hello"}
        ],
        "stream": False,
        "max_tokens": 100
    }
    response = await client.post("/v1/chat/completions", json=request)
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_chat_completions_with_response_format(client):
    request = {
        "model": "balanced",
        "messages": [
            {"role": "user", "content": "Hello"}
        ],
        "stream": False,
        "response_format": {"type": "json_object"}
    }
    response = await client.post("/v1/chat/completions", json=request)
    assert response.status_code == 200


@pytest.mark.asyncio
async def test_admin_approve_without_token(client):
    response = await client.post("/admin/providers/test-provider/approve")
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_admin_approve_with_valid_token(client):
    headers = {"Authorization": "Bearer test-admin-token"}
    response = await client.post("/admin/providers/ollama_local/approve", headers=headers)
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "already_in_registry"
    assert data["provider_id"] == "ollama_local"
    assert data["current_status"] == "approved"


@pytest.mark.asyncio
async def test_admin_block_without_token(client):
    response = await client.post("/admin/providers/test-provider/block")
    assert response.status_code == 403


@pytest.mark.asyncio
async def test_admin_block_with_valid_token(client):
    headers = {"Authorization": "Bearer test-admin-token"}
    response = await client.post("/admin/providers/ollama_local/block", headers=headers)
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "read_only_registry"
    assert data["provider_id"] == "ollama_local"


@pytest.mark.asyncio
async def test_zero_cost_guard_approved_provider():
    from app.main import ZeroCostGuard
    registry = {
        "test-approved": ProviderInfo(
            id="test-approved",
            access_type="local",
            status=ProviderStatus.APPROVED,
            terms_reviewed_at="2026-01-01T00:00:00Z",
            pricing_verified_at="2026-01-01T00:00:00Z",
            free_quota={"unlimited": True}
        )
    }
    guard = ZeroCostGuard(registry)
    error = await guard.preflight("test-approved")
    assert error is None


@pytest.mark.asyncio
async def test_zero_cost_guard_unapproved_provider():
    from app.main import ZeroCostGuard
    registry = {
        "test-draft": ProviderInfo(
            id="test-draft",
            access_type="api",
            status=ProviderStatus.DRAFT,
            terms_reviewed_at=None,
            pricing_verified_at=None
        )
    }
    guard = ZeroCostGuard(registry)
    error = await guard.preflight("test-draft")
    assert error is not None
    assert error.error.code == "zero_cost_violation"


@pytest.mark.asyncio
async def test_zero_cost_guard_provider_not_found():
    from app.main import ZeroCostGuard
    registry = {}
    guard = ZeroCostGuard(registry)
    error = await guard.preflight("non-existent-provider")
    assert error is not None
    assert error.error.code == "provider_not_found"


@pytest.mark.asyncio
async def test_zero_cost_guard_pricing_not_verified():
    from app.main import ZeroCostGuard
    registry = {
        "test-unverified": ProviderInfo(
            id="test-unverified",
            access_type="api",
            status=ProviderStatus.APPROVED,
            terms_reviewed_at="2026-01-01T00:00:00Z",
            pricing_verified_at=None
        )
    }
    guard = ZeroCostGuard(registry)
    error = await guard.preflight("test-unverified")
    assert error is not None
    assert error.error.code == "zero_cost_violation"


@pytest.mark.asyncio
async def test_request_id_middleware(client):
    response = await client.get("/health", headers={"X-Request-ID": "custom-123"})
    assert response.status_code == 200
    assert response.headers["x-request-id"] == "custom-123"


@pytest.mark.asyncio
async def test_schema_validation_chat_request():
    from pydantic import ValidationError
    
    with pytest.raises(ValidationError):
        ChatRequest(
            model="test",
            messages=[{"role": "user", "content": "Hello"}],
            temperature=3.0
        )


@pytest.mark.asyncio
async def test_schema_validation_message_role():
    from pydantic import ValidationError
    
    with pytest.raises(ValidationError):
        Message(role="invalid", content="Hello")


@pytest.mark.asyncio
async def test_redaction_of_secrets():
    from app.main import _redact_secrets
    
    data = {
        "request_id": "123",
        "authorization": "Bearer secret-token",
        "api-key": "secret-key",
        "normal_field": "value"
    }
    
    redacted = _redact_secrets(data)
    assert redacted["authorization"] == "[REDACTED]"
    assert redacted["api-key"] == "[REDACTED]"
    assert redacted["normal_field"] == "value"


@pytest.mark.asyncio
async def test_registry_load_fail_closed():
    """Test that registry load fails when file is missing."""
    # Temporarily unset FREEGENT_REGISTRY to trigger default path
    original_env = os.environ.get("FREEGENT_REGISTRY")
    os.environ["FREEGENT_REGISTRY"] = "/nonexistent/path/registry.yaml"
    
    try:
        with pytest.raises(RegistryLoadError, match="Registry file not found"):
            load_registry()
    finally:
        if original_env is not None:
            os.environ["FREEGENT_REGISTRY"] = original_env
        else:
            os.environ.pop("FREEGENT_REGISTRY", None)


@pytest.mark.asyncio
async def test_registry_load_invalid_yaml():
    """Test that registry load fails with invalid YAML."""
    with tempfile.NamedTemporaryFile(mode="w", suffix=".yaml", delete=False) as f:
        f.write("invalid: yaml: content: [unclosed")
        f.flush()
        temp_path = f.name
    
    try:
        os.environ["FREEGENT_REGISTRY"] = temp_path
        with pytest.raises(RegistryLoadError, match="Invalid YAML"):
            load_registry()
    finally:
        os.environ.pop("FREEGENT_REGISTRY", None)
        Path(temp_path).unlink()


@pytest.mark.asyncio
async def test_freegent_provider_header(client):
    """Test that X-Freegent-Provider header is set on successful chat completion."""
    request = {
        "model": "balanced",
        "messages": [{"role": "user", "content": "Hello"}],
        "stream": False
    }
    response = await client.post("/v1/chat/completions", json=request)
    assert response.status_code == 200
    assert "X-Freegent-Provider" in response.headers
    assert response.headers["X-Freegent-Provider"] == "ollama_local"


@pytest.mark.asyncio
async def test_chat_denied_for_unapproved_provider(client):
    """Test that chat completion is denied for unapproved provider."""
    from app.main import ZeroCostGuard
    
    # Temporarily modify registry to have only unapproved provider
    original_registry = app.state.registry
    app.state.registry = {
        "gemini": ProviderInfo(
            id="gemini",
            access_type="free_api_tier",
            status=ProviderStatus.DRAFT,
            terms_reviewed_at=None,
            pricing_verified_at=None,
            free_quota=None
        )
    }
    
    try:
        request = {
            "model": "balanced",
            "messages": [{"role": "user", "content": "Hello"}],
            "stream": False
        }
        response = await client.post("/v1/chat/completions", json=request)
        assert response.status_code == 402
        data = response.json()
        assert "error" in data
        # The default provider "ollama_local" doesn't exist in the modified registry
        assert data["error"]["code"] == "provider_not_found"
    finally:
        app.state.registry = original_registry


@pytest.mark.asyncio
async def test_chat_allowed_for_approved_provider(client):
    """Test that chat completion is allowed for approved provider."""
    request = {
        "model": "balanced",
        "messages": [{"role": "user", "content": "Hello"}],
        "stream": False
    }
    response = await client.post("/v1/chat/completions", json=request)
    assert response.status_code == 200
    assert "X-Freegent-Provider" in response.headers
