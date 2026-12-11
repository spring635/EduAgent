import httpx

from app.core.config import Settings, get_settings
from app.llm.base import (
    FALLBACK_UNKNOWN_ERROR,
    LLMClientError,
    LLMClientProtocol,
    NullLLMClient,
)
from app.llm.ollama_client import OllamaClient
from app.llm.openai_compatible_client import OpenAICompatibleClient


def get_llm_client(
    *,
    settings: Settings | None = None,
    http_client: httpx.Client | None = None,
    async_http_client: httpx.AsyncClient | None = None,
) -> LLMClientProtocol:
    resolved_settings = settings or get_settings()
    provider = resolved_settings.llm_provider

    if provider in {"", "none"}:
        return NullLLMClient(settings=resolved_settings)

    if provider == "ollama":
        return OllamaClient(
            settings=resolved_settings,
            http_client=http_client,
            async_http_client=async_http_client,
        )

    if provider in {"openai_compatible", "openai-compatible"}:
        return OpenAICompatibleClient(
            settings=resolved_settings,
            http_client=http_client,
            async_http_client=async_http_client,
        )

    raise LLMClientError(
        "Unsupported LLM_PROVIDER",
        fallback_reason=FALLBACK_UNKNOWN_ERROR,
    )
