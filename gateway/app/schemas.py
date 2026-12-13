from pydantic import BaseModel, Field
from typing import Optional, List, Any, Dict, Literal
from enum import Enum


class TaskProfile(str, Enum):
    FAST = "fast"
    BALANCED = "balanced"
    CODING = "coding"
    REASONING = "reasoning"
    LONG_CONTEXT = "long-context"
    SENSITIVE_LOCAL = "sensitive-local"


class Message(BaseModel):
    role: Literal["system", "user", "assistant"]
    content: str


class ChatRequest(BaseModel):
    model: str
    messages: List[Message]
    max_tokens: Optional[int] = None
    temperature: Optional[float] = Field(default=1.0, ge=0.0, le=2.0)
    stream: bool = False
    response_format: Optional[Dict[str, Any]] = None
    request_id: Optional[str] = None
    task_profile: Optional[TaskProfile] = None


class Usage(BaseModel):
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int


class Choice(BaseModel):
    index: int
    message: Optional[Message] = None
    delta: Optional[Dict[str, Any]] = None
    finish_reason: Optional[str] = None


class ChatResponse(BaseModel):
    id: str
    object: Literal["chat.completion"] = "chat.completion"
    created: int
    model: str
    choices: List[Choice]
    usage: Optional[Usage] = None


class ChatChunk(BaseModel):
    id: str
    object: Literal["chat.completion.chunk"] = "chat.completion.chunk"
    created: int
    model: str
    choices: List[Choice]


class ModelCapabilities(BaseModel):
    max_context: Optional[int] = None
    supports_streaming: bool = True
    supports_json_schema: bool = False
    supports_function_calling: bool = False


class ModelInfo(BaseModel):
    id: str
    object: Literal["model"] = "model"
    created: Optional[int] = None
    owned_by: str = "freegent"
    capabilities: Optional[ModelCapabilities] = None


class ModelsResponse(BaseModel):
    object: Literal["list"] = "list"
    data: List[ModelInfo]


class ProviderStatus(str, Enum):
    DRAFT = "draft"
    APPROVED = "approved"
    BLOCKED = "blocked"


class ProviderInfo(BaseModel):
    id: str
    access_type: str
    status: ProviderStatus
    terms_reviewed_at: Optional[str] = None
    pricing_verified_at: Optional[str] = None
    free_quota: Optional[Dict[str, Any]] = None
    reset_tz: Optional[str] = None
    data_retention: Optional[str] = None
    capabilities: Optional[Dict[str, Any]] = None


class QuotaView(BaseModel):
    provider_id: str
    rpm: Optional[Dict[str, int]] = None
    tpm: Optional[Dict[str, int]] = None
    rpd: Optional[Dict[str, int]] = None
    tpd: Optional[Dict[str, int]] = None
    cloud_credits: Optional[Dict[str, Any]] = None
    neurons: Optional[Dict[str, int]] = None


class UsageView(BaseModel):
    provider_id: str
    requests: int
    input_tokens: int
    output_tokens: int
    total_tokens: int


class HealthResponse(BaseModel):
    status: Literal["healthy", "unhealthy"] = "healthy"
    version: str = "1.0.0"


class ErrorDetail(BaseModel):
    message: str
    type: str
    param: Optional[str] = None
    code: Optional[str] = None


class ErrorResponse(BaseModel):
    error: ErrorDetail
