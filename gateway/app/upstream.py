from abc import ABC, abstractmethod
from typing import AsyncGenerator, Optional, Tuple
import httpx
import os
import re

from app.schemas import ChatRequest, ChatResponse, ChatChunk


def parse_chat_completion_path(path: str) -> Tuple[bool, Optional[str]]:
    """Parse a request path to determine if it's a chat completion request.
    
    Args:
        path: The request path (e.g., "/v1/chat/completions")
    
    Returns:
        Tuple of (is_chat_completion, model_id) where:
        - is_chat_completion: True if path matches chat completion pattern
        - model_id: Extracted model ID if present in path, None otherwise
    
    Chat completion path patterns:
    - /v1/chat/completions
    - /v1/chat/completions/{model_id}
    """
    # Match /v1/chat/completions or /v1/chat/completions/{model_id}
    pattern = r'^/v1/chat/completions(?:/([^/]+))?$'
    match = re.match(pattern, path)
    
    if match:
        model_id = match.group(1) if match.group(1) else None
        return (True, model_id)
    
    return (False, None)


class Upstream(ABC):
    @abstractmethod
    async def chat(self, request: ChatRequest) -> ChatResponse:
        pass

    @abstractmethod
    async def stream(self, request: ChatRequest) -> AsyncGenerator[ChatChunk, None]:
        pass


class NullUpstream(Upstream):
    async def chat(self, request: ChatRequest) -> ChatResponse:
        from app.schemas import Message, Choice, Usage
        import time
        
        return ChatResponse(
            id=f"null-{int(time.time())}",
            created=int(time.time()),
            model=request.model,
            choices=[
                Choice(
                    index=0,
                    message=Message(role="assistant", content="[NullUpstream] No upstream configured"),
                    finish_reason="stop"
                )
            ],
            usage=Usage(prompt_tokens=0, completion_tokens=0, total_tokens=0)
        )

    async def stream(self, request: ChatRequest) -> AsyncGenerator[ChatChunk, None]:
        from app.schemas import Choice
        import time
        
        chunk = ChatChunk(
            id=f"null-{int(time.time())}",
            created=int(time.time()),
            model=request.model,
            choices=[
                Choice(
                    index=0,
                    delta={"content": "[NullUpstream] No upstream configured"},
                    finish_reason="stop"
                )
            ]
        )
        yield chunk


class LocalOllamaUpstream(Upstream):
    def __init__(self, base_url: str = "http://127.0.0.1:11434"):
        self.base_url = base_url
        self.enabled = os.getenv("LOCAL_OLLAMA_ENABLED", "false").lower() == "true"

    async def chat(self, request: ChatRequest) -> ChatResponse:
        if not self.enabled:
            raise RuntimeError("Local Ollama is not enabled")

        from app.schemas import Message, Choice, Usage
        import time
        
        ollama_request = {
            "model": request.model,
            "messages": [{"role": m.role, "content": m.content} for m in request.messages],
            "stream": False,
            "options": {
                "num_predict": request.max_tokens,
                "temperature": request.temperature,
            }
        }

        async with httpx.AsyncClient(timeout=60.0) as client:
            response = await client.post(
                f"{self.base_url}/api/chat",
                json=ollama_request
            )
            response.raise_for_status()
            data = response.json()

        message = Message(role="assistant", content=data.get("message", {}).get("content", ""))
        
        return ChatResponse(
            id=data.get("id", f"ollama-{int(time.time())}"),
            created=int(time.time()),
            model=request.model,
            choices=[
                Choice(
                    index=0,
                    message=message,
                    finish_reason="stop"
                )
            ],
            usage=Usage(
                prompt_tokens=data.get("prompt_eval_count", 0),
                completion_tokens=data.get("eval_count", 0),
                total_tokens=data.get("prompt_eval_count", 0) + data.get("eval_count", 0)
            )
        )

    async def stream(self, request: ChatRequest) -> AsyncGenerator[ChatChunk, None]:
        if not self.enabled:
            raise RuntimeError("Local Ollama is not enabled")

        from app.schemas import Choice
        import time
        
        ollama_request = {
            "model": request.model,
            "messages": [{"role": m.role, "content": m.content} for m in request.messages],
            "stream": True,
            "options": {
                "num_predict": request.max_tokens,
                "temperature": request.temperature,
            }
        }

        async with httpx.AsyncClient(timeout=60.0) as client:
            async with client.stream(
                "POST",
                f"{self.base_url}/api/chat",
                json=ollama_request
            ) as response:
                response.raise_for_status()
                async for line in response.aiter_lines():
                    if line.strip():
                        import json
                        data = json.loads(line)
                        
                        chunk = ChatChunk(
                            id=data.get("id", f"ollama-{int(time.time())}"),
                            created=int(time.time()),
                            model=request.model,
                            choices=[
                                Choice(
                                    index=0,
                                    delta={"content": data.get("message", {}).get("content", "")},
                                    finish_reason="stop" if data.get("done") else None
                                )
                            ]
                        )
                        yield chunk
