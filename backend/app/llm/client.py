from app.llm.base import (
    LLMClientError,
    LLMEmptyResponseError,
    LLMProviderDisabledError,
    LLMResponse,
    LLMTimeoutError,
    SUPPORTED_OPENAI_COMPATIBLE_PROVIDERS,
)
from app.llm.openai_compatible_client import OpenAICompatibleClient


class LLMClient(OpenAICompatibleClient):
    """Backward-compatible OpenAI-compatible LLM client import path."""


__all__ = [
    "LLMClient",
    "LLMClientError",
    "LLMEmptyResponseError",
    "LLMProviderDisabledError",
    "LLMResponse",
    "LLMTimeoutError",
    "SUPPORTED_OPENAI_COMPATIBLE_PROVIDERS",
]
