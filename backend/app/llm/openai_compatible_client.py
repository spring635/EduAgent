import asyncio
import random
import time
from collections.abc import Awaitable, Callable, Mapping, Sequence
from datetime import datetime, timezone
from typing import Any

import httpx

from app.core.config import Settings, get_settings
from app.llm.base import (
    FALLBACK_LLM_UNAVAILABLE,
    LLMClientError,
    LLMEmptyResponseError,
    LLMResponse,
    LLMTimeoutError,
    SUPPORTED_OPENAI_COMPATIBLE_PROVIDERS,
)


class OpenAICompatibleClient:
    def __init__(
        self,
        *,
        settings: Settings | None = None,
        http_client: httpx.Client | None = None,
        async_http_client: httpx.AsyncClient | None = None,
        sleep: Callable[[float], None] = time.sleep,
        async_sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        checkpoint: Callable[[str], None] | None = None,
        budget: Any | None = None,
    ) -> None:
        self.settings = settings or get_settings()
        self._http_client = http_client
        self._async_http_client = async_http_client
        self._owns_http_client = False
        self._owns_async_http_client = False
        self._sleep = sleep
        self._async_sleep = async_sleep
        self._checkpoint_callback = checkpoint
        self._budget = budget

    def chat(
        self,
        messages: Sequence[Mapping[str, str]],
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> LLMResponse:
        self._validate_settings()
        payload = self._build_chat_payload(
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
        )
        headers = self._build_headers()

        started_at = _now()
        max_attempts = self.settings.llm_max_attempts
        for attempt in range(1, max_attempts + 1):
            self._before_provider_request()
            try:
                response = self._sync_post(payload=payload, headers=headers)
            except httpx.TimeoutException as exc:
                if attempt < max_attempts:
                    self._sync_backoff(attempt=attempt, response=None)
                    continue
                raise self._timeout_error(attempt_count=attempt) from exc
            except httpx.RequestError as exc:
                if attempt < max_attempts:
                    self._sync_backoff(attempt=attempt, response=None)
                    continue
                raise self._client_error(
                    "LLM request failed",
                    attempt_count=attempt,
                ) from exc

            if response.status_code >= 400:
                if self._is_retryable_status(response.status_code) and attempt < max_attempts:
                    self._sync_backoff(attempt=attempt, response=response)
                    continue
                raise self._client_error(
                    f"LLM provider returned HTTP {response.status_code}",
                    attempt_count=attempt,
                    status_code=response.status_code,
                )

            try:
                return self._parse_chat_response(
                    response,
                    attempt_count=attempt,
                    started_at=started_at,
                    ended_at=_now(),
                )
            except LLMClientError as exc:
                raise self._attach_request_trace(
                    exc,
                    attempt_count=attempt,
                    status_code=response.status_code,
                ) from exc

        raise self._client_error("LLM request failed", attempt_count=max_attempts)

    async def achat(
        self,
        messages: Sequence[Mapping[str, str]],
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> LLMResponse:
        self._validate_settings()
        payload = self._build_chat_payload(
            messages=messages,
            max_tokens=max_tokens,
            temperature=temperature,
        )
        headers = self._build_headers()

        started_at = _now()
        max_attempts = self.settings.llm_max_attempts
        for attempt in range(1, max_attempts + 1):
            self._before_provider_request()
            try:
                response = await self._async_post(payload=payload, headers=headers)
            except httpx.TimeoutException as exc:
                if attempt < max_attempts:
                    await self._async_backoff(attempt=attempt, response=None)
                    continue
                raise self._timeout_error(attempt_count=attempt) from exc
            except httpx.RequestError as exc:
                if attempt < max_attempts:
                    await self._async_backoff(attempt=attempt, response=None)
                    continue
                raise self._client_error(
                    "LLM request failed",
                    attempt_count=attempt,
                ) from exc

            if response.status_code >= 400:
                if self._is_retryable_status(response.status_code) and attempt < max_attempts:
                    await self._async_backoff(attempt=attempt, response=response)
                    continue
                raise self._client_error(
                    f"LLM provider returned HTTP {response.status_code}",
                    attempt_count=attempt,
                    status_code=response.status_code,
                )

            try:
                return self._parse_chat_response(
                    response,
                    attempt_count=attempt,
                    started_at=started_at,
                    ended_at=_now(),
                )
            except LLMClientError as exc:
                raise self._attach_request_trace(
                    exc,
                    attempt_count=attempt,
                    status_code=response.status_code,
                ) from exc

        raise self._client_error("LLM request failed", attempt_count=max_attempts)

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

    def close(self) -> None:
        if self._owns_http_client:
            self._http_client.close()

    async def aclose(self) -> None:
        if self._owns_async_http_client and self._async_http_client is not None:
            await self._async_http_client.aclose()

    def __enter__(self) -> "OpenAICompatibleClient":
        return self

    def __exit__(self, exc_type: object, exc: object, traceback: object) -> None:
        self.close()

    async def __aenter__(self) -> "OpenAICompatibleClient":
        if self._async_http_client is None:
            self._async_http_client = httpx.AsyncClient(
                timeout=self._build_timeout(),
                trust_env=False,
            )
            self._owns_async_http_client = True
        return self

    async def __aexit__(self, exc_type: object, exc: object, traceback: object) -> None:
        await self.aclose()

    def _validate_settings(self) -> None:
        if self.settings.llm_provider not in SUPPORTED_OPENAI_COMPATIBLE_PROVIDERS:
            raise LLMClientError(
                "LLM_PROVIDER must be an OpenAI-compatible provider",
                fallback_reason=FALLBACK_LLM_UNAVAILABLE,
            )
        if not self.settings.llm_base_url:
            raise LLMClientError(
                "LLM_BASE_URL is not configured",
                fallback_reason=FALLBACK_LLM_UNAVAILABLE,
            )
        if not self.settings.llm_model:
            raise LLMClientError(
                "LLM_MODEL is not configured",
                fallback_reason=FALLBACK_LLM_UNAVAILABLE,
            )

    def _build_chat_payload(
        self,
        *,
        messages: Sequence[Mapping[str, str]],
        max_tokens: int | None,
        temperature: float | None,
    ) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "model": self.settings.llm_model,
            "messages": self._normalize_messages(messages),
            "stream": bool(self.settings.llm_stream),
            "max_tokens": max_tokens or self.settings.llm_max_tokens,
            "temperature": (
                self.settings.llm_temperature
                if temperature is None
                else temperature
            ),
        }

        if self.settings.llm_provider == "ollama":
            payload["num_ctx"] = self.settings.llm_num_ctx

        return payload

    def _normalize_messages(
        self,
        messages: Sequence[Mapping[str, str]],
    ) -> list[dict[str, str]]:
        if not messages:
            raise LLMClientError("messages cannot be empty")

        normalized: list[dict[str, str]] = []
        for message in messages:
            role = str(message.get("role", "")).strip()
            content = str(message.get("content", "")).strip()
            if not role or not content:
                raise LLMClientError("each message must include role and content")
            normalized.append({"role": role, "content": content})
        return normalized

    def _build_headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json"}
        if self.settings.llm_api_key:
            headers["Authorization"] = f"Bearer {self.settings.llm_api_key}"
        return headers

    def _build_timeout(self) -> httpx.Timeout:
        total = float(self.settings.llm_timeout_seconds)
        return httpx.Timeout(
            connect=min(5.0, total),
            read=total,
            write=min(10.0, total),
            pool=min(5.0, total),
        )

    def _chat_completions_url(self) -> str:
        return f"{self.settings.llm_base_url.rstrip('/')}/chat/completions"

    def _parse_chat_response(
        self,
        response: httpx.Response,
        *,
        attempt_count: int,
        started_at: datetime,
        ended_at: datetime,
    ) -> LLMResponse:
        try:
            body = response.json()
        except ValueError as exc:
            raise LLMClientError("LLM response is not valid JSON") from exc

        choices = body.get("choices")
        if not isinstance(choices, list) or not choices:
            raise LLMClientError("LLM response does not include choices")

        first_choice = choices[0]
        if not isinstance(first_choice, dict):
            raise LLMClientError("LLM response choice is invalid")

        message = first_choice.get("message")
        if not isinstance(message, dict):
            raise LLMClientError("LLM response choice does not include a message")

        content = message.get("content")
        if not isinstance(content, str):
            raise LLMClientError("LLM response message content is not text")

        cleaned_content = content.strip()
        if not cleaned_content:
            raise LLMEmptyResponseError("LLM response message content is empty")

        usage = body.get("usage")
        finish_reason = (
            first_choice.get("finish_reason")
            if isinstance(first_choice.get("finish_reason"), str)
            else None
        )
        partial_output = finish_reason in {"length", "max_tokens"}
        return LLMResponse(
            content=cleaned_content,
            model=(
                body.get("model")
                if isinstance(body.get("model"), str)
                else self.settings.llm_model
            ),
            finish_reason=finish_reason,
            usage=usage if isinstance(usage, dict) else None,
            provider=self.settings.llm_provider,
            attempt_count=attempt_count,
            retry_count=max(0, attempt_count - 1),
            repair_count=0,
            partial_output=partial_output,
            partial_recovered=False,
            output_complete=not partial_output,
            sdk_retry_disabled=True,
            started_at=started_at,
            ended_at=ended_at,
            last_status_code=response.status_code,
        )

    def _sync_post(
        self,
        *,
        payload: dict[str, Any],
        headers: dict[str, str],
    ) -> httpx.Response:
        if self._http_client is not None:
            return self._http_client.post(
                self._chat_completions_url(),
                json=payload,
                headers=headers,
                timeout=self._build_timeout(),
            )
        with httpx.Client(timeout=self._build_timeout(), trust_env=False) as client:
            return client.post(
                self._chat_completions_url(),
                json=payload,
                headers=headers,
            )

    async def _async_post(
        self,
        *,
        payload: dict[str, Any],
        headers: dict[str, str],
    ) -> httpx.Response:
        if self._async_http_client is not None:
            return await self._async_http_client.post(
                self._chat_completions_url(),
                json=payload,
                headers=headers,
                timeout=self._build_timeout(),
            )
        async with httpx.AsyncClient(
            timeout=self._build_timeout(),
            trust_env=False,
        ) as client:
            return await client.post(
                self._chat_completions_url(),
                json=payload,
                headers=headers,
            )

    def _before_provider_request(self) -> None:
        if self._budget is not None:
            self._budget.before_provider_request()
        self._checkpoint("before_provider_request")

    def _sync_backoff(
        self,
        *,
        attempt: int,
        response: httpx.Response | None,
    ) -> None:
        delay = self._retry_delay(attempt=attempt, response=response)
        self._checkpoint("before_backoff")
        self._sleep(delay)
        self._checkpoint("after_backoff")
        self._checkpoint("before_retry")

    async def _async_backoff(
        self,
        *,
        attempt: int,
        response: httpx.Response | None,
    ) -> None:
        delay = self._retry_delay(attempt=attempt, response=response)
        self._checkpoint("before_backoff")
        await self._async_sleep(delay)
        self._checkpoint("after_backoff")
        self._checkpoint("before_retry")

    def _checkpoint(self, label: str) -> None:
        if self._budget is not None:
            self._budget.checkpoint(label)
        if self._checkpoint_callback is not None:
            self._checkpoint_callback(label)

    def _retry_delay(
        self,
        *,
        attempt: int,
        response: httpx.Response | None,
    ) -> float:
        retry_after = _retry_after_seconds(response)
        if retry_after is not None:
            return min(retry_after, self.settings.llm_retry_after_max_seconds)
        exponential = min(
            self.settings.llm_retry_base_seconds * (2 ** max(0, attempt - 1)),
            self.settings.llm_retry_max_seconds,
        )
        jitter = (
            random.uniform(0, self.settings.llm_retry_jitter_seconds)
            if self.settings.llm_retry_jitter_seconds > 0
            else 0.0
        )
        return min(exponential + jitter, self.settings.llm_retry_max_seconds)

    @staticmethod
    def _is_retryable_status(status_code: int) -> bool:
        return status_code in {402, 408, 429, 500, 502, 503, 504}

    def _client_error(
        self,
        message: str,
        *,
        attempt_count: int,
        status_code: int | None = None,
    ) -> LLMClientError:
        return LLMClientError(
            message,
            attempt_count=attempt_count,
            retry_count=max(0, attempt_count - 1),
            provider=self.settings.llm_provider,
            model=self.settings.llm_model,
            last_status_code=status_code,
            sdk_retry_disabled=True,
        )

    def _timeout_error(self, *, attempt_count: int) -> LLMTimeoutError:
        return LLMTimeoutError(
            "LLM request timed out",
            attempt_count=attempt_count,
            retry_count=max(0, attempt_count - 1),
            provider=self.settings.llm_provider,
            model=self.settings.llm_model,
            sdk_retry_disabled=True,
        )

    def _attach_request_trace(
        self,
        error: LLMClientError,
        *,
        attempt_count: int,
        status_code: int | None,
    ) -> LLMClientError:
        error.attempt_count = max(0, attempt_count)
        error.retry_count = max(0, attempt_count - 1)
        error.provider = self.settings.llm_provider
        error.model = self.settings.llm_model
        error.last_status_code = status_code
        error.sdk_retry_disabled = True
        return error


def _retry_after_seconds(response: httpx.Response | None) -> float | None:
    if response is None:
        return None
    raw = response.headers.get("Retry-After")
    if raw is None:
        return None
    try:
        return max(0.0, float(raw.strip()))
    except (TypeError, ValueError):
        return None


def _now() -> datetime:
    return datetime.now(timezone.utc)
