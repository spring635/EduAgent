from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Protocol

from app.core.config import Settings

FALLBACK_PROVIDER_DISABLED = "provider_disabled"
FALLBACK_LLM_UNAVAILABLE = "llm_unavailable"
FALLBACK_LLM_TIMEOUT = "llm_timeout"
FALLBACK_LLM_EMPTY_RESPONSE = "llm_empty_response"
FALLBACK_LLM_INVALID_JSON = "llm_invalid_json"
FALLBACK_SCHEMA_VALIDATION_FAILED = "schema_validation_failed"
FALLBACK_JSON_PARSE_FAILED = "json_parse_failed"
FALLBACK_INVALID_SCHEMA = "invalid_schema"
FALLBACK_UNKNOWN_ERROR = "unknown_error"

SUPPORTED_OPENAI_COMPATIBLE_PROVIDERS = {
    "ollama",
    "openai-compatible",
    "openai_compatible",
}


@dataclass(frozen=True)
class LLMResponse:
    content: str
    model: str | None = None
    finish_reason: str | None = None
    usage: dict[str, Any] | None = None
    provider: str | None = None
    attempt_count: int = 1
    retry_count: int = 0
    repair_count: int = 0
    partial_output: bool = False
    partial_recovered: bool = False
    output_complete: bool = True
    sdk_retry_disabled: bool = True
    started_at: datetime | None = None
    ended_at: datetime | None = None
    last_status_code: int | None = None


class LLMClientError(Exception):
    """Base exception for text LLM client failures."""

    fallback_reason = FALLBACK_LLM_UNAVAILABLE

    def __init__(
        self,
        message: str,
        *,
        fallback_reason: str | None = None,
        attempt_count: int = 0,
        retry_count: int = 0,
        repair_count: int = 0,
        provider: str | None = None,
        model: str | None = None,
        last_status_code: int | None = None,
        sdk_retry_disabled: bool = True,
    ) -> None:
        super().__init__(message)
        self.attempt_count = max(0, int(attempt_count))
        self.retry_count = max(0, int(retry_count))
        self.repair_count = max(0, int(repair_count))
        self.provider = provider
        self.model = model
        self.last_status_code = last_status_code
        self.sdk_retry_disabled = sdk_retry_disabled
        if fallback_reason is not None:
            self.fallback_reason = fallback_reason


class LLMProviderDisabledError(LLMClientError):
    fallback_reason = FALLBACK_PROVIDER_DISABLED


class LLMTimeoutError(LLMClientError):
    """Raised when an LLM request exceeds the configured timeout."""

    fallback_reason = FALLBACK_LLM_TIMEOUT


class LLMEmptyResponseError(LLMClientError):
    fallback_reason = FALLBACK_LLM_EMPTY_RESPONSE

    def __init__(
        self,
        message: str,
        *,
        finish_reason: str | None = None,
        partial_output: bool = False,
        **kwargs: Any,
    ) -> None:
        super().__init__(message, **kwargs)
        self.finish_reason = (
            finish_reason
            if finish_reason
            in {"stop", "length", "max_tokens", "content_filter", "tool_calls"}
            else None
        )
        self.partial_output = bool(partial_output)


class LLMClientProtocol(Protocol):
    settings: Settings

    def chat(
        self,
        messages: Sequence[Mapping[str, str]],
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> LLMResponse:
        ...

    async def achat(
        self,
        messages: Sequence[Mapping[str, str]],
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> LLMResponse:
        ...

    def chat_text(
        self,
        messages: Sequence[Mapping[str, str]],
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> str:
        ...

    async def achat_text(
        self,
        messages: Sequence[Mapping[str, str]],
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> str:
        ...


class NullLLMClient:
    def __init__(self, *, settings: Settings) -> None:
        self.settings = settings

    def chat(
        self,
        messages: Sequence[Mapping[str, str]],
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> LLMResponse:
        raise LLMProviderDisabledError("LLM provider is disabled")

    async def achat(
        self,
        messages: Sequence[Mapping[str, str]],
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> LLMResponse:
        raise LLMProviderDisabledError("LLM provider is disabled")

    def chat_text(
        self,
        messages: Sequence[Mapping[str, str]],
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> str:
        return self.chat(
            messages,
            max_tokens=max_tokens,
            temperature=temperature,
        ).content

    async def achat_text(
        self,
        messages: Sequence[Mapping[str, str]],
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> str:
        return (
            await self.achat(
                messages,
                max_tokens=max_tokens,
                temperature=temperature,
            )
        ).content
