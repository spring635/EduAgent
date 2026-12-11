import asyncio
import hashlib
import json
import logging
import random
import re
from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextvars import ContextVar, Token
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal
from urllib.parse import urlparse

import httpx
from pydantic import ValidationError

from app.core.config import Settings, get_settings
from app.llm.base import (
    FALLBACK_LLM_INVALID_JSON,
    FALLBACK_LLM_EMPTY_RESPONSE,
    FALLBACK_LLM_TIMEOUT,
    FALLBACK_LLM_UNAVAILABLE,
    FALLBACK_PROVIDER_DISABLED,
    FALLBACK_SCHEMA_VALIDATION_FAILED,
    FALLBACK_UNKNOWN_ERROR,
    LLMClientError,
    LLMEmptyResponseError,
    LLMProviderDisabledError,
    LLMTimeoutError,
)
from app.services.generation_budget import (
    GenerationBudgetExceeded,
    GenerationCancelled,
    ProviderDispatchClassificationError,
    ProviderDispatchScope,
    activate_provider_dispatch_scope,
    get_active_provider_dispatch_scope,
    get_active_generation_budget,
    reset_provider_dispatch_scope,
)
from app.services.grounding_transport_service import (
    capture_final_provider_request,
    complete_final_provider_request,
    get_active_grounding_invocation,
)
from app.services.planning_diagnostic_observability import (
    PlanningDiagnosticContext,
    PlanningDiagnosticError,
)


logger = logging.getLogger(__name__)
_LAST_LLM_TRACE: ContextVar[dict[str, Any]] = ContextVar(
    "last_llm_trace",
    default={},
)
_LLM_TRACE_COLLECTION: ContextVar[list[dict[str, Any]] | None] = ContextVar(
    "llm_trace_collection",
    default=None,
)
_LLM_CALL_KIND: ContextVar[str] = ContextVar("llm_call_kind", default="generation")
_LAST_MODEL_REPAIR_STATUS: ContextVar[dict[str, Any]] = ContextVar(
    "last_model_repair_status",
    default={},
)
ThinkingMode = Literal["provider_default", "disabled_if_supported"]
_DEEPSEEK_V4_THINKING_MODELS = frozenset(
    {"deepseek-v4-flash", "deepseek-v4-pro"}
)

JSON_CODE_FENCE_PATTERN = re.compile(
    r"```(?:json)?\s*(.*?)```",
    re.IGNORECASE | re.DOTALL,
)


@dataclass(frozen=True)
class StructuredOutputIssue:
    field_path: tuple[str | int, ...]
    error_type: str


@dataclass(frozen=True)
class StructuredOutputFailure:
    classification: Literal[
        "json_syntax_error",
        "schema_validation_error",
        "truncation",
    ]
    error_count: int = 0
    issues: tuple[StructuredOutputIssue, ...] = ()


@dataclass(frozen=True)
class StructuredOutputResult:
    value: dict[str, Any] | None
    retry_count: int = 0
    local_repair_count: int = 0
    model_repair_count: int = 0
    partial_output: bool = False
    partial_recovered: bool = False
    output_complete: bool = False
    fallback_reason: str | None = None
    failure: StructuredOutputFailure | None = None

    @property
    def repair_count(self) -> int:
        return self.local_repair_count + self.model_repair_count


class LLMService:
    def __init__(self, *, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()

    async def chat(
        self,
        messages: list[dict],
        temperature: float = 0.2,
        max_tokens: int = 1024,
        response_format: str | None = None,
        raise_on_error: bool = False,
        diagnostic_context: PlanningDiagnosticContext | None = None,
        diagnostic_invocation_kind: str = "initial",
        thinking_mode: ThinkingMode = "provider_default",
    ) -> str | None:
        return await chat(
            messages=messages,
            temperature=temperature,
            max_tokens=max_tokens,
            response_format=response_format,
            thinking_mode=thinking_mode,
            settings=self.settings,
            raise_on_error=raise_on_error,
            diagnostic_context=diagnostic_context,
            diagnostic_invocation_kind=diagnostic_invocation_kind,
        )

    def chat_text(
        self,
        messages: list[dict],
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> str:
        response = asyncio.run(
            self.chat(
                messages=messages,
                temperature=(
                    self.settings.llm_temperature
                    if temperature is None
                    else temperature
                ),
                max_tokens=max_tokens or self.settings.llm_max_tokens,
            )
        )
        return response or ""

    async def achat_text(
        self,
        messages: list[dict],
        *,
        max_tokens: int | None = None,
        temperature: float | None = None,
    ) -> str:
        response = await self.chat(
            messages=messages,
            temperature=(
                self.settings.llm_temperature
                if temperature is None
                else temperature
            ),
            max_tokens=max_tokens or self.settings.llm_max_tokens,
        )
        return response or ""


async def chat(
    messages: list[dict],
    temperature: float = 0.2,
    max_tokens: int = 1024,
    response_format: str | None = None,
    *,
    settings: Settings | None = None,
    thinking_mode: ThinkingMode = "provider_default",
    raise_on_error: bool = False,
    diagnostic_context: PlanningDiagnosticContext | None = None,
    diagnostic_invocation_kind: str = "initial",
) -> str | None:
    resolved_settings = settings or get_settings()
    provider = resolved_settings.llm_provider
    privacy_sensitive = (
        diagnostic_context is not None or get_active_grounding_invocation() is not None
    )

    if provider == "none":
        if raise_on_error:
            raise LLMProviderDisabledError("LLM provider is disabled")
        return None

    provider_config = _resolve_provider_config(resolved_settings)
    if provider_config is None:
        logger.warning(
            "LLM provider configuration is incomplete",
            extra={"provider": provider},
        )
        if raise_on_error:
            raise LLMClientError(
                "LLM provider configuration is incomplete",
                fallback_reason=FALLBACK_LLM_UNAVAILABLE,
            )
        return None

    normalized_messages = _normalize_messages(messages)
    if not normalized_messages:
        logger.warning(
            "LLM service received no valid messages",
            extra={"provider": provider},
        )
        if raise_on_error:
            raise LLMClientError(
                "LLM service received no valid messages",
                fallback_reason=FALLBACK_SCHEMA_VALIDATION_FAILED,
            )
        return None

    base_url, model, api_key = provider_config
    timeout_seconds = float(resolved_settings.llm_timeout_seconds)
    resolved_max_tokens = max_tokens
    if _supports_thinking_control(provider=provider, base_url=base_url, model=model):
        # DeepSeek V4 models: callers pass conservative caps designed for
        # non-reasoning outputs; raise to the configured ceiling so long
        # Chinese JSON payloads are not truncated mid-document.
        resolved_max_tokens = max(max_tokens, int(resolved_settings.llm_max_tokens))
    payload: dict[str, Any] = {
        "model": model,
        "messages": normalized_messages,
        "temperature": temperature,
        "max_tokens": resolved_max_tokens,
        "stream": False,
    }
    if response_format:
        payload["response_format"] = {"type": response_format}
    if thinking_mode not in {"provider_default", "disabled_if_supported"}:
        raise ValueError("unsupported thinking mode")
    if thinking_mode == "provider_default" and _supports_thinking_control(
        provider=provider,
        base_url=base_url,
        model=model,
    ):
        thinking_mode = "disabled_if_supported"
    if thinking_mode == "disabled_if_supported":
        # For Ollama/Qwen3, append a short instruction to skip reasoning.
        # The standard thinking param is not supported by Ollama, but
        # prepending a system-level constraint achieves the same effect.
        if _supports_thinking_control(
            provider=provider,
            base_url=base_url,
            model=model,
        ):
            payload["thinking"] = {"type": "disabled"}
        elif provider == "ollama":
            # Qwen3 via Ollama: force immediate JSON / answer output by
            # prepending a "no-reasoning" instruction to every message.
            # This avoids hidden <thinking> blocks that waste tokens.
            normalized_messages.insert(
                0,
                {
                    "role": "system",
                    "content": (
                        "你必须直接输出最终答案。不要包含任何推理过程、"
                        "思考步骤或<thinking>标签。不要输出除最终答案之外的任何内容。"
                    ),
                },
            )
            payload["messages"] = normalized_messages

    capture_final_provider_request(
        payload,
        invocation_kind=_LLM_CALL_KIND.get(),
    )

    headers = {"Content-Type": "application/json"}
    if provider == "openai_compatible" and api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    response: httpx.Response | None = None
    attempt_count = 0
    retry_count = 0
    started_at = datetime.now(timezone.utc)
    budget = get_active_generation_budget()
    max_provider_attempts = (
        1
        if diagnostic_context is not None
        else min(3, resolved_settings.llm_max_attempts)
        if get_active_grounding_invocation() is not None
        else resolved_settings.llm_max_attempts
    )
    try:
        async with httpx.AsyncClient(
            timeout=_build_timeout(resolved_settings),
            trust_env=False,
        ) as client:
            while attempt_count < max_provider_attempts:
                diagnostic_handle = None
                if diagnostic_context is not None:
                    diagnostic_handle = diagnostic_context.reserve_provider_dispatch(
                        payload=payload,
                        invocation_kind=diagnostic_invocation_kind,
                        provider=provider,
                        budget_before_dispatch=(
                            budget.before_provider_request if budget is not None else None
                        ),
                    )
                elif budget is not None:
                    budget.before_provider_request()
                attempt_count += 1
                retry_count = max(0, attempt_count - 1)
                try:
                    if diagnostic_context is not None and diagnostic_handle is not None:
                        diagnostic_context.mark_transport_dispatched(diagnostic_handle)
                    response = await client.post(
                        _chat_completions_url(base_url),
                        json=payload,
                        headers=headers,
                    )
                    response.raise_for_status()
                    body = response.json()
                    if diagnostic_context is not None and diagnostic_handle is not None:
                        diagnostic_context.record_provider_response(
                            diagnostic_handle,
                            content=_raw_message_content(body) or "",
                            finish_reason=_finish_reason(body),
                            usage=(body.get("usage") if isinstance(body, dict) else None),
                        )
                    break
                except (httpx.TimeoutException, httpx.HTTPError) as exc:
                    if not _should_retry_provider_error(
                        exc,
                        attempt_count=attempt_count,
                        max_attempts=max_provider_attempts,
                    ):
                        raise
                    await _provider_retry_backoff(
                        settings=resolved_settings,
                        attempt_count=attempt_count,
                        response=(
                            exc.response
                            if isinstance(exc, httpx.HTTPStatusError)
                            else None
                        ),
                        budget=budget,
                    )
    except (
        GenerationBudgetExceeded,
        GenerationCancelled,
        ProviderDispatchClassificationError,
    ) as exc:
        if attempt_count > 0:
            error_code = str(exc).strip()
            if error_code not in {
                "generation_cancelled",
                "model_repairs_budget_exceeded",
                "provider_requests_budget_exceeded",
                "runtime_budget_exceeded",
            }:
                error_code = (
                    "generation_cancelled"
                    if isinstance(exc, GenerationCancelled)
                    else "runtime_budget_exceeded"
                )
            _record_llm_trace(
                provider=provider,
                model=model,
                attempt_count=attempt_count,
                retry_count=retry_count,
                started_at=started_at,
                status_code=response.status_code if response is not None else None,
                finish_reason=None,
                partial_output=False,
                output_complete=False,
                error_code=error_code,
            )
        raise
    except PlanningDiagnosticError:
        raise
    except httpx.TimeoutException as exc:
        _record_llm_trace(
            provider=provider,
            model=model,
            attempt_count=attempt_count,
            retry_count=retry_count,
            started_at=started_at,
            status_code=None,
            finish_reason=None,
            partial_output=False,
            output_complete=False,
            error_code=FALLBACK_LLM_TIMEOUT,
        )
        logger.warning(
            "LLM service chat call timed out",
            extra={
                **_llm_log_context(
                    provider=provider,
                    model=model,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    timeout=timeout_seconds,
                    response_format=response_format,
                ),
                "error_type": exc.__class__.__name__,
                "error_code": FALLBACK_LLM_TIMEOUT,
            },
        )
        if raise_on_error:
            error = LLMTimeoutError(
                "LLM service request timed out",
                attempt_count=attempt_count,
                retry_count=retry_count,
                provider=provider,
                model=model,
            )
            setattr(error, "raw_response_excerpt", "")
            raise error from exc
        return None
    except httpx.HTTPError as exc:
        status_code = (
            exc.response.status_code
            if isinstance(exc, httpx.HTTPStatusError)
            else None
        )
        _record_llm_trace(
            provider=provider,
            model=model,
            attempt_count=attempt_count,
            retry_count=retry_count,
            started_at=started_at,
            status_code=status_code,
            finish_reason=None,
            partial_output=False,
            output_complete=False,
            error_code=FALLBACK_LLM_UNAVAILABLE,
        )
        logger.warning(
            "LLM service chat call failed",
            extra={
                **_llm_log_context(
                    provider=provider,
                    model=model,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    timeout=timeout_seconds,
                    response_format=response_format,
                ),
                "error_type": exc.__class__.__name__,
                "error_code": FALLBACK_LLM_UNAVAILABLE,
            },
        )
        if raise_on_error:
            error = LLMClientError(
                "LLM service is unavailable",
                fallback_reason=FALLBACK_LLM_UNAVAILABLE,
                attempt_count=attempt_count,
                retry_count=retry_count,
                provider=provider,
                model=model,
                last_status_code=status_code,
            )
            setattr(
                error,
                "raw_response_excerpt",
                "",
            )
            raise error from exc
        return None
    except ValueError as exc:
        _record_llm_trace(
            provider=provider,
            model=model,
            attempt_count=attempt_count,
            retry_count=retry_count,
            started_at=started_at,
            status_code=response.status_code if response is not None else None,
            finish_reason=None,
            partial_output=False,
            output_complete=False,
            error_code=FALLBACK_LLM_INVALID_JSON,
        )
        logger.warning(
            "LLM service response JSON is invalid",
            extra={
                **_llm_log_context(
                    provider=provider,
                    model=model,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    timeout=timeout_seconds,
                    response_format=response_format,
                ),
                "error_type": exc.__class__.__name__,
                "error_code": FALLBACK_LLM_INVALID_JSON,
            },
        )
        if raise_on_error:
            error = LLMClientError(
                "LLM service response JSON is invalid",
                fallback_reason=FALLBACK_LLM_INVALID_JSON,
                attempt_count=attempt_count,
                retry_count=retry_count,
                provider=provider,
                model=model,
            )
            setattr(
                error,
                "raw_response_excerpt",
                "",
            )
            raise error from exc
        return None
    except Exception as exc:
        if is_fail_closed_provider_observer_error(exc):
            _record_llm_trace(
                provider=provider,
                model=model,
                attempt_count=attempt_count,
                retry_count=retry_count,
                started_at=started_at,
                status_code=response.status_code if response is not None else None,
                finish_reason=None,
                partial_output=False,
                output_complete=False,
                error_code=_fail_closed_provider_observer_code(exc),
            )
            raise
        _record_llm_trace(
            provider=provider,
            model=model,
            attempt_count=attempt_count,
            retry_count=retry_count,
            started_at=started_at,
            status_code=None,
            finish_reason=None,
            partial_output=False,
            output_complete=False,
            error_code=FALLBACK_LLM_UNAVAILABLE,
        )
        logger.warning(
            "LLM service chat call failed",
            extra={
                **_llm_log_context(
                    provider=provider,
                    model=model,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    timeout=timeout_seconds,
                    response_format=response_format,
                ),
                "error_type": exc.__class__.__name__,
                "error_code": FALLBACK_LLM_UNAVAILABLE,
            },
        )
        if raise_on_error:
            error = LLMClientError(
                "LLM service call failed",
                fallback_reason=FALLBACK_LLM_UNAVAILABLE,
                attempt_count=attempt_count,
                retry_count=retry_count,
                provider=provider,
                model=model,
            )
            setattr(error, "raw_response_excerpt", "")
            raise error from exc
        return None

    finish_reason = _finish_reason(body)
    content = _extract_message_content(
        body,
        provider=provider,
        model=model,
        max_tokens=max_tokens,
        temperature=temperature,
        timeout=timeout_seconds,
        response_format=response_format,
    )
    partial_output = (
        finish_reason in {"length", "max_tokens"} or content is None
    )
    _record_llm_trace(
        provider=provider,
        model=model,
        attempt_count=attempt_count,
        retry_count=retry_count,
        started_at=started_at,
        status_code=response.status_code if response is not None else None,
        finish_reason=finish_reason,
        partial_output=partial_output,
        output_complete=content is not None and not partial_output,
        error_code=None if content is not None else FALLBACK_LLM_EMPTY_RESPONSE,
        content=content,
        usage=(body.get("usage") if isinstance(body, dict) else None),
    )
    if content is None and raise_on_error:
        error = LLMEmptyResponseError(
            "LLM service returned empty content",
            attempt_count=attempt_count,
            retry_count=retry_count,
            provider=provider,
            model=model,
            finish_reason=finish_reason,
            partial_output=partial_output,
        )
        setattr(
            error,
            "raw_response_excerpt",
            "",
        )
        raise error
    return content


def build_json_prompt(task_prompt: str) -> str:
    return (
        f"{task_prompt}\n\n"
        "【输出格式要求（必须遵守）】\n"
        "请只输出一个合法 JSON 对象。\n"
        "不要输出 markdown。\n"
        "不要输出 ```json 代码块标记。\n"
        "不要输出解释文字、推理过程或额外前后缀。\n"
        "JSON 语法要求：\n"
        "- 必须使用双引号 (\"\") 包裹所有键名和字符串值，不得使用单引号。\n"
        "- 每个字段末尾必须加逗号，最后一个字段末尾不加逗号。\n"
        "- 不要使用尾随逗号。\n"
        "- 数组和对象中如有空值，使用空数组 [] 或空字符串 \"\"，不要使用 null。\n"
        "- 布尔值使用小写 true/false，不要加引号。\n"
        "- 数字不要加引号。\n"
        "- 如果某个字段的内容不确定，也要输出该字段并用空值填充。"
    )


def fallback_reason_from_exception(exc: BaseException) -> str:
    reason = getattr(exc, "fallback_reason", None)
    if isinstance(reason, str) and reason:
        return reason

    name = exc.__class__.__name__
    message = str(exc).lower()
    if isinstance(exc, LLMProviderDisabledError) or name == "LLMProviderDisabledError":
        return FALLBACK_PROVIDER_DISABLED
    if isinstance(exc, LLMTimeoutError) or "timeout" in message or "timed out" in message:
        return FALLBACK_LLM_TIMEOUT
    if isinstance(exc, LLMEmptyResponseError) or "empty" in message or "no content" in message:
        return FALLBACK_LLM_EMPTY_RESPONSE
    if "json" in message or name == "JSONDecodeError":
        return FALLBACK_LLM_INVALID_JSON
    schema_markers = (
        "schema",
        "validation",
        "missing fields",
        "must include",
        "must be",
        "must match",
        "cannot be empty",
        "reference_answers must cover",
        "rubrics must cover",
    )
    if any(marker in message for marker in schema_markers) or name == "ValidationError":
        return FALLBACK_SCHEMA_VALIDATION_FAILED
    if isinstance(exc, LLMClientError):
        return FALLBACK_LLM_UNAVAILABLE
    return FALLBACK_UNKNOWN_ERROR


def is_fail_closed_provider_observer_error(exc: BaseException) -> bool:
    """Return true for acceptance-runner safety gates that must not fallback."""

    return _fail_closed_provider_observer_code(exc) is not None


def _fail_closed_provider_observer_code(exc: BaseException) -> str | None:
    for candidate in _exception_chain(exc):
        name = candidate.__class__.__name__
        message = str(candidate).strip()
        if name == "FullLiveSafeError" and message.startswith("full_live_"):
            return message
        if message.startswith("full_live_response_"):
            return message
        if message.startswith("full_live_fixture_"):
            return message
        if message.startswith("full_live_audit_"):
            return message
    return None


def _exception_chain(exc: BaseException) -> list[BaseException]:
    chain: list[BaseException] = []
    current: BaseException | None = exc
    seen: set[int] = set()
    while current is not None and id(current) not in seen:
        chain.append(current)
        seen.add(id(current))
        current = current.__cause__ or current.__context__
    return chain


def safe_json_loads(text: str | None) -> Any | None:
    if not text or not text.strip():
        return None

    for candidate in _json_candidates(text):
        try:
            return json.loads(candidate)
        except json.JSONDecodeError:
            continue
    return None


def parse_and_validate_structured_output(
    text: str | None,
    *,
    schema: type[Any],
    finish_reason: str | None = None,
    allow_model_repair: bool = False,
    model_repair: Callable[[str], str | None] | None = None,
    normalizer: Callable[[Any], Any] | None = None,
    raw_contract_validator: (
        Callable[[Any], Sequence[StructuredOutputIssue]] | None
    ) = None,
    settings: Settings | None = None,
    diagnostic_context: PlanningDiagnosticContext | None = None,
    diagnostic_invocation_kind: str = "initial",
) -> StructuredOutputResult:
    """Parse and validate without inventing missing substantive content locally."""
    resolved_settings = settings or get_settings()
    raw_text = text or ""
    transport_partial = finish_reason in {"length", "max_tokens"}
    parsed, local_repair_count, extracted_text = _parse_with_structural_repair(
        raw_text,
        max_repairs=resolved_settings.llm_structured_max_local_repairs,
    )
    validated, validation_error, normalized_value = _validate_structured_value(
        parsed,
        schema=schema,
        normalizer=normalizer,
    )
    contract_issues = _raw_contract_validation_issues(
        parsed,
        validator=raw_contract_validator,
    )
    accepted_value = validated if not contract_issues else None
    parser_unclosed_json = _looks_like_truncated_json(raw_text, parsed=parsed)
    failure = _structured_output_failure(
        transport_partial=transport_partial,
        parser_unclosed_json=parser_unclosed_json,
        parsed=parsed,
        validated=accepted_value,
        validation_error=validation_error,
        validation_issues=contract_issues,
    )
    if diagnostic_context is not None:
        diagnostic_context.record_structured_result(
            invocation_kind=diagnostic_invocation_kind,
            raw_text=raw_text,
            extracted_text=extracted_text,
            parsed_value=parsed,
            normalized_value=normalized_value,
            validation_error=validation_error,
            validation_issues=tuple(
                (issue.field_path, issue.error_type) for issue in contract_issues
            ),
            parser_unclosed_json=parser_unclosed_json,
            json_syntax_error=parsed is None,
            schema_valid=accepted_value is not None,
        )
    partial_output = (
        transport_partial
        or not raw_text.strip()
        or (parsed is not None and accepted_value is None)
        or parser_unclosed_json
    )
    if accepted_value is not None and not partial_output:
        return StructuredOutputResult(
            value=accepted_value,
            local_repair_count=local_repair_count,
            output_complete=True,
        )

    initial_failure = (
        FALLBACK_LLM_INVALID_JSON
        if parsed is None
        else (
            FALLBACK_SCHEMA_VALIDATION_FAILED
            if accepted_value is None
            else "partial_output_incomplete"
        )
    )
    if (
        not allow_model_repair
        or model_repair is None
        or resolved_settings.llm_structured_max_model_repairs < 1
    ):
        return StructuredOutputResult(
            value=None,
            local_repair_count=local_repair_count,
            partial_output=partial_output,
            output_complete=False,
            fallback_reason=initial_failure,
            failure=failure,
        )

    budget = get_active_generation_budget()
    if budget is not None:
        budget.before_model_repair()
    try:
        repaired_text = model_repair(raw_text)
    except (
        GenerationBudgetExceeded,
        GenerationCancelled,
        ProviderDispatchClassificationError,
    ):
        raise
    except Exception:
        return StructuredOutputResult(
            value=None,
            local_repair_count=local_repair_count,
            model_repair_count=1,
            partial_output=partial_output,
            output_complete=False,
            fallback_reason="model_repair_failed",
            failure=failure,
        )

    repaired_value = _parse_json_exact(repaired_text)
    repaired_validated, repaired_validation_error, _ = _validate_structured_value(
        repaired_value,
        schema=schema,
        normalizer=normalizer,
    )
    repaired_contract_issues = _raw_contract_validation_issues(
        repaired_value,
        validator=raw_contract_validator,
    )
    repaired_accepted_value = (
        repaired_validated if not repaired_contract_issues else None
    )
    if repaired_accepted_value is None:
        repaired_failure = _structured_output_failure(
            transport_partial=False,
            parser_unclosed_json=_looks_like_truncated_json(
                repaired_text or "",
                parsed=repaired_value,
            ),
            parsed=repaired_value,
            validated=repaired_accepted_value,
            validation_error=repaired_validation_error,
            validation_issues=repaired_contract_issues,
        )
        return StructuredOutputResult(
            value=None,
            local_repair_count=local_repair_count,
            model_repair_count=1,
            partial_output=partial_output,
            output_complete=False,
            fallback_reason=(
                FALLBACK_LLM_INVALID_JSON
                if repaired_value is None
                else FALLBACK_SCHEMA_VALIDATION_FAILED
            ),
            failure=repaired_failure,
        )

    return StructuredOutputResult(
        value=repaired_accepted_value,
        local_repair_count=local_repair_count,
        model_repair_count=1,
        partial_output=partial_output,
        partial_recovered=partial_output,
        output_complete=True,
    )


def _parse_with_structural_repair(
    text: str,
    *,
    max_repairs: int,
) -> tuple[Any | None, int, str | None]:
    direct = _parse_json_exact(text)
    if direct is not None:
        return direct, 0, text.strip()
    if max_repairs < 1:
        return None, 0, None
    stripped = text.strip()
    for candidate in _json_candidates(text):
        if candidate == stripped:
            continue
        repaired = _parse_json_exact(candidate)
        if repaired is not None:
            return repaired, 1, candidate
    return None, 0, None


def _parse_json_exact(text: str | None) -> Any | None:
    if not text or not text.strip():
        return None
    try:
        return json.loads(text.strip())
    except json.JSONDecodeError:
        return None


def _looks_like_truncated_json(text: str, *, parsed: Any | None) -> bool:
    if parsed is not None:
        return False
    stripped = text.strip()
    if not stripped:
        return False
    if stripped.startswith("{"):
        return not stripped.endswith("}")
    if stripped.startswith("["):
        return not stripped.endswith("]")
    return False


def _validate_structured_value(
    value: Any | None,
    *,
    schema: type[Any],
    normalizer: Callable[[Any], Any] | None = None,
) -> tuple[dict[str, Any] | None, ValidationError | None, Any | None]:
    if value is None:
        return None, None, None
    candidate: Any | None = None
    try:
        candidate = normalizer(value) if normalizer is not None else value
        validated = schema.model_validate(candidate)
    except ValidationError as exc:
        return None, exc, candidate
    except (KeyError, TypeError, ValueError):
        return None, None, candidate
    dumped = validated.model_dump()
    if not isinstance(dumped, dict):
        return None, None, candidate
    if normalizer is not None and isinstance(candidate, dict):
        extras = {key: item for key, item in candidate.items() if key not in dumped}
        return {**dumped, **extras}, None, candidate
    return dumped, None, candidate


def _structured_output_failure(
    *,
    transport_partial: bool,
    parser_unclosed_json: bool,
    parsed: Any | None,
    validated: dict[str, Any] | None,
    validation_error: ValidationError | None,
    validation_issues: Sequence[StructuredOutputIssue] = (),
) -> StructuredOutputFailure | None:
    if validated is not None and not transport_partial and not parser_unclosed_json:
        return None
    if transport_partial or parser_unclosed_json:
        classification: Literal[
            "json_syntax_error", "schema_validation_error", "truncation"
        ] = "truncation"
    elif parsed is None:
        classification = "json_syntax_error"
    else:
        classification = "schema_validation_error"
    safe_issues: list[StructuredOutputIssue] = []
    if validation_error is not None:
        for item in validation_error.errors(
            include_url=False,
            include_context=False,
            include_input=False,
        ):
            error_type = _safe_validation_error_type(item.get("type"))
            raw_location = item.get("loc")
            location = (
                tuple(
                    _safe_validation_field_path_part(
                        part,
                        error_type=error_type,
                        is_last=index == len(raw_location) - 1,
                    )
                    for index, part in enumerate(raw_location)
                    if not isinstance(part, bool)
                )
                if isinstance(raw_location, tuple | list)
                else ()
            )
            safe_issues.append(
                StructuredOutputIssue(
                    field_path=location,
                    error_type=error_type,
                )
            )
    for issue in validation_issues:
        if issue not in safe_issues:
            safe_issues.append(issue)
    issues = tuple(safe_issues)
    return StructuredOutputFailure(
        classification=classification,
        error_count=len(issues),
        issues=issues,
    )


def _raw_contract_validation_issues(
    value: Any | None,
    *,
    validator: Callable[[Any], Sequence[StructuredOutputIssue]] | None,
) -> tuple[StructuredOutputIssue, ...]:
    if value is None or validator is None:
        return ()
    try:
        raw_issues = validator(value)
    except Exception:
        return (
            StructuredOutputIssue(
                field_path=(),
                error_type="contract_validation_error",
            ),
        )
    safe_issues: list[StructuredOutputIssue] = []
    for issue in raw_issues:
        if not isinstance(issue, StructuredOutputIssue):
            continue
        error_type = _safe_validation_error_type(issue.error_type)
        location = tuple(
            _safe_validation_field_path_part(
                part,
                error_type=error_type,
                is_last=index == len(issue.field_path) - 1,
            )
            for index, part in enumerate(issue.field_path)
            if not isinstance(part, bool)
        )
        safe_issue = StructuredOutputIssue(
            field_path=location,
            error_type=error_type,
        )
        if safe_issue not in safe_issues:
            safe_issues.append(safe_issue)
    return tuple(safe_issues)


def _safe_validation_error_type(value: object) -> str:
    token = str(value or "validation_error")
    if re.fullmatch(r"[a-z][a-z0-9_]{0,63}", token):
        return token
    return "validation_error"


def _safe_validation_field_path_part(
    value: object,
    *,
    error_type: str,
    is_last: bool,
) -> str | int:
    if isinstance(value, int) and value >= 0:
        return value
    if error_type == "extra_forbidden" and is_last:
        return "<extra>"
    token = str(value)
    if re.fullmatch(r"[a-z][a-z0-9_]{0,63}", token):
        return token
    return "<field>"


def get_last_llm_trace() -> dict[str, Any]:
    return dict(_LAST_LLM_TRACE.get())


def llm_finish_reason_for_content(content: str | None) -> str | None:
    if content is None:
        return None
    trace = _LAST_LLM_TRACE.get()
    expected_hash = trace.get("output_sha256")
    actual_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
    if not expected_hash or expected_hash != actual_hash:
        return None
    finish_reason = trace.get("finish_reason")
    return finish_reason if isinstance(finish_reason, str) else None


def activate_llm_trace_collection(
    collection: list[dict[str, Any]],
) -> Token:
    return _LLM_TRACE_COLLECTION.set(collection)


def reset_llm_trace_collection(token: Token) -> None:
    _LLM_TRACE_COLLECTION.reset(token)


async def call_model_repair(
    llm_chat: Callable[..., Awaitable[str | None]],
    **kwargs: Any,
) -> str | None:
    status: dict[str, Any] = {
        "repair_requested": True,
        "repair_budget_authorized": False,
        "repair_dispatch_attempted": False,
        "repair_dispatch_observed": False,
        "repair_response_received": False,
        "repair_decision_reason": "unknown",
    }
    _LAST_MODEL_REPAIR_STATUS.set(dict(status))
    budget = get_active_generation_budget()
    before_repair_logical_calls: int | None = None
    if budget is not None:
        try:
            budget.before_model_repair()
        except GenerationBudgetExceeded as exc:
            if str(exc).strip() == "model_repairs_budget_exceeded":
                status["repair_decision_reason"] = "skipped_budget"
                _LAST_MODEL_REPAIR_STATUS.set(dict(status))
                return None
            status["repair_decision_reason"] = _model_repair_exception_reason(exc)
            _LAST_MODEL_REPAIR_STATUS.set(dict(status))
            raise
        status["repair_budget_authorized"] = True
        before_repair_logical_calls = (
            budget.dispatch_ledger_snapshot().repair_logical_call_count
        )
    parent_scope = get_active_provider_dispatch_scope()
    dispatch_scope_token = None
    if parent_scope is not None:
        dispatch_scope_token = activate_provider_dispatch_scope(
            ProviderDispatchScope(
                classification=parent_scope.classification,
                agent_key=parent_scope.agent_key,
                logical_call_id=f"{parent_scope.logical_call_id}:repair",
                generation_unit_id=parent_scope.generation_unit_id,
                logical_call_kind="repair",
                artifact_correction=parent_scope.artifact_correction,
            )
        )
    token = _LLM_CALL_KIND.set("model_repair")
    try:
        status["repair_dispatch_attempted"] = True
        _LAST_MODEL_REPAIR_STATUS.set(dict(status))
        try:
            response = await llm_chat(**kwargs)
        except (
            GenerationBudgetExceeded,
            GenerationCancelled,
            ProviderDispatchClassificationError,
        ) as exc:
            if budget is not None and before_repair_logical_calls is not None:
                status["repair_dispatch_observed"] = (
                    budget.dispatch_ledger_snapshot().repair_logical_call_count
                    > before_repair_logical_calls
                )
            status["repair_decision_reason"] = _model_repair_exception_reason(exc)
            _LAST_MODEL_REPAIR_STATUS.set(dict(status))
            raise
        except Exception:
            if budget is not None and before_repair_logical_calls is not None:
                status["repair_dispatch_observed"] = (
                    budget.dispatch_ledger_snapshot().repair_logical_call_count
                    > before_repair_logical_calls
                )
            status["repair_decision_reason"] = (
                "dispatch_rejected"
                if status["repair_dispatch_observed"]
                else "dispatch_exception_before_http"
            )
            _LAST_MODEL_REPAIR_STATUS.set(dict(status))
            raise
        if budget is not None and before_repair_logical_calls is not None:
            status["repair_dispatch_observed"] = (
                budget.dispatch_ledger_snapshot().repair_logical_call_count
                > before_repair_logical_calls
            )
        status["repair_response_received"] = response is not None
        status["repair_decision_reason"] = (
            "invoked"
            if status["repair_dispatch_observed"] and response is not None
            else "repair_dispatch_failed"
            if status["repair_dispatch_observed"]
            else "unknown"
        )
        _LAST_MODEL_REPAIR_STATUS.set(dict(status))
        return response
    finally:
        _LLM_CALL_KIND.reset(token)
        if dispatch_scope_token is not None:
            reset_provider_dispatch_scope(dispatch_scope_token)


def get_last_model_repair_status() -> dict[str, Any]:
    return dict(_LAST_MODEL_REPAIR_STATUS.get())


def _model_repair_exception_reason(exc: BaseException) -> str:
    code = str(exc).strip()
    if isinstance(exc, GenerationBudgetExceeded):
        if code in {
            "model_repairs_budget_exceeded",
            "provider_requests_budget_exceeded",
            "repair_logical_calls_budget_exceeded",
        }:
            return "skipped_budget"
        return "dispatch_rejected"
    if isinstance(exc, ProviderDispatchClassificationError):
        if code == "provider_dispatch_generation_unit_invalid":
            return "skipped_generation_unit_policy"
        return "dispatch_rejected"
    if isinstance(exc, GenerationCancelled):
        return "dispatch_rejected"
    return "dispatch_exception_before_http"


def record_structured_output_result(result: StructuredOutputResult) -> None:
    collection = _LLM_TRACE_COLLECTION.get()
    if collection is None:
        return
    provider_traces = [
        trace
        for trace in collection
        if int(trace.get("attempt_count") or 0) > 0
    ]
    origin_trace = next(
        (
            trace
            for trace in reversed(provider_traces)
            if int(trace.get("repair_count") or 0) == 0
        ),
        provider_traces[-1] if provider_traces else None,
    )
    if result.partial_output and origin_trace is not None:
        origin_trace["partial_output"] = True
        origin_trace["output_complete"] = False
        origin_trace["error_code"] = (
            result.fallback_reason or "partial_output_incomplete"
        )
    if not result.output_complete and provider_traces:
        final_trace = provider_traces[-1]
        final_trace["output_complete"] = False
        final_trace["partial_output"] = (
            bool(final_trace.get("partial_output")) or result.partial_output
        )
        final_trace["error_code"] = (
            result.fallback_reason or "schema_validation_failed"
        )
        if result.failure is not None:
            final_trace["structured_output_metadata"] = (
                _safe_structured_output_failure_metadata(
                    result,
                    trace=final_trace,
                )
            )
    if result.partial_recovered:
        mark_partial_output_recovered()
    if result.local_repair_count < 1:
        return
    collection.append(
        {
            "provider": "",
            "model": "",
            "attempt_count": 0,
            "retry_count": 0,
            # AgentLog repair_count is a Provider/model-repair dispatch count.
            # JSON candidate extraction is local parsing work and must remain
            # independently observable without inflating that transport fact.
            "repair_count": 0,
            "local_repair_count": result.local_repair_count,
            "partial_output": False,
            "partial_recovered": False,
            "output_complete": True,
            "finish_reason": None,
            "last_status_code": None,
            "sdk_retry_disabled": True,
            "started_at": None,
            "ended_at": None,
            "error_code": None,
            "output_sha256": None,
            "output_bytes": None,
        }
    )


def _safe_structured_output_failure_metadata(
    result: StructuredOutputResult,
    *,
    trace: Mapping[str, Any],
) -> dict[str, Any]:
    failure = result.failure
    if failure is None:  # pragma: no cover - guarded by caller
        return {}
    error_types: dict[str, int] = {}
    field_paths: list[str] = []
    for issue in failure.issues:
        error_types[issue.error_type] = error_types.get(issue.error_type, 0) + 1
        path = ".".join(str(part) for part in issue.field_path)
        if path and path not in field_paths:
            field_paths.append(path)
    return {
        "contract_version": "structured.output.validation.v1",
        "assistant_content_bytes": _safe_trace_nonnegative_int(
            trace.get("output_bytes")
        ),
        "assistant_content_sha256": _safe_trace_sha256(
            trace.get("output_sha256")
        ),
        "finish_reason": _safe_trace_token(trace.get("finish_reason")),
        "validation_status": "failed",
        "failure_classification": failure.classification,
        "validation_error_count": max(0, int(failure.error_count)),
        "validation_error_types": dict(sorted(error_types.items())),
        "validation_field_paths": field_paths,
        "fallback_reason": _safe_trace_token(result.fallback_reason),
        "local_repair_count": max(0, int(result.local_repair_count)),
    }


def _safe_trace_nonnegative_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        resolved = int(value)
    except (TypeError, ValueError):
        return None
    return resolved if resolved >= 0 else None


def _safe_trace_sha256(value: Any) -> str | None:
    normalized = str(value or "").strip().lower()
    if len(normalized) != 64 or any(
        character not in "0123456789abcdef" for character in normalized
    ):
        return None
    return normalized


def _safe_trace_token(value: Any) -> str | None:
    normalized = str(value or "").strip()
    if not normalized or not re.fullmatch(r"[a-z0-9_]{1,64}", normalized):
        return None
    return normalized


def record_structured_output_metadata(metadata: Mapping[str, Any]) -> None:
    collection = _LLM_TRACE_COLLECTION.get()
    if collection is None:
        return
    provider_traces = [
        trace
        for trace in collection
        if int(trace.get("attempt_count") or 0) > 0
    ]
    if not provider_traces:
        return
    try:
        safe_metadata = json.loads(
            json.dumps(
                dict(metadata),
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
        )
    except (TypeError, ValueError):
        return
    provider_traces[-1]["structured_output_metadata"] = safe_metadata


def record_structured_output_failure(
    *,
    fallback_reason: str,
    partial_output: bool,
) -> None:
    record_structured_output_result(
        StructuredOutputResult(
            value=None,
            partial_output=partial_output,
            output_complete=False,
            fallback_reason=fallback_reason,
        )
    )


def mark_partial_output_recovered() -> None:
    collection = _LLM_TRACE_COLLECTION.get()
    if collection is None:
        return
    for trace in reversed(collection):
        if trace.get("partial_output") and not trace.get("output_complete"):
            trace["partial_recovered"] = True
            trace["output_complete"] = True
            return


def _should_retry_provider_error(
    exc: httpx.HTTPError,
    *,
    attempt_count: int,
    max_attempts: int,
) -> bool:
    if attempt_count >= max_attempts:
        return False
    if isinstance(exc, httpx.HTTPStatusError):
        return exc.response.status_code in {402, 408, 429, 500, 502, 503, 504}
    return isinstance(exc, (httpx.TimeoutException, httpx.RequestError))


async def _provider_retry_backoff(
    *,
    settings: Settings,
    attempt_count: int,
    response: httpx.Response | None,
    budget: Any | None,
) -> None:
    retry_after = _numeric_retry_after(response)
    if retry_after is not None:
        delay = min(retry_after, settings.llm_retry_after_max_seconds)
    else:
        exponential = min(
            settings.llm_retry_base_seconds * (2 ** max(0, attempt_count - 1)),
            settings.llm_retry_max_seconds,
        )
        jitter = (
            random.uniform(0, settings.llm_retry_jitter_seconds)
            if settings.llm_retry_jitter_seconds > 0
            else 0.0
        )
        delay = min(exponential + jitter, settings.llm_retry_max_seconds)
    if budget is not None:
        budget.checkpoint("before_backoff")
    await asyncio.sleep(delay)
    if budget is not None:
        budget.checkpoint("after_backoff")
        budget.checkpoint("before_retry")


def _numeric_retry_after(response: httpx.Response | None) -> float | None:
    if response is None:
        return None
    raw = response.headers.get("Retry-After")
    if raw is None:
        return None
    try:
        return max(0.0, float(raw.strip()))
    except (TypeError, ValueError):
        return None


def _finish_reason(body: Any) -> str | None:
    if not isinstance(body, dict):
        return None
    choices = body.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return None
    value = choices[0].get("finish_reason")
    return value if isinstance(value, str) else None


def _record_llm_trace(
    *,
    provider: str,
    model: str,
    attempt_count: int,
    retry_count: int,
    started_at: datetime,
    status_code: int | None,
    finish_reason: str | None,
    partial_output: bool,
    output_complete: bool,
    error_code: str | None,
    content: str | None = None,
    usage: Any = None,
) -> None:
    safe_usage = _safe_provider_usage(usage)
    trace = {
        "provider": provider,
        "model": model,
        "attempt_count": max(0, attempt_count),
        "retry_count": max(0, retry_count),
        "repair_count": 1 if _LLM_CALL_KIND.get() == "model_repair" else 0,
        "local_repair_count": 0,
        "partial_output": partial_output,
        "partial_recovered": False,
        "output_complete": output_complete,
        "finish_reason": finish_reason,
        "last_status_code": status_code,
        "sdk_retry_disabled": True,
        "started_at": started_at.isoformat(),
        "ended_at": datetime.now(timezone.utc).isoformat(),
        "error_code": error_code,
        # Formal accounting is deliberately limited to provider-reported token
        # counts.  Do not retain raw usage payloads, prompts, responses, or
        # cost values supplied by a Provider.
        **safe_usage,
        "output_sha256": (
            hashlib.sha256(content.encode("utf-8")).hexdigest()
            if content is not None
            else None
        ),
        "output_bytes": len(content.encode("utf-8")) if content is not None else None,
    }
    _LAST_LLM_TRACE.set(trace)
    complete_final_provider_request(trace)
    collection = _LLM_TRACE_COLLECTION.get()
    if collection is not None:
        collection.append(dict(trace))


def _safe_provider_usage(value: Any) -> dict[str, int | bool | None]:
    """Project an OpenAI-compatible usage envelope without retaining it raw.

    Formal execution accepts only explicit prompt/input and completion/output
    counts.  Missing, malformed, negative, or internally inconsistent usage
    remains visible as ``usage_complete=False`` so the formal gateway can
    fail closed before publishing artifacts.
    """

    if not isinstance(value, Mapping):
        return {
            "usage_complete": False,
            "input_tokens": None,
            "output_tokens": None,
            "total_tokens": None,
        }

    input_tokens = _safe_usage_integer(
        value.get("prompt_tokens", value.get("input_tokens"))
    )
    output_tokens = _safe_usage_integer(
        value.get("completion_tokens", value.get("output_tokens"))
    )
    total_tokens = _safe_usage_integer(value.get("total_tokens"))
    usage_complete = (
        input_tokens is not None
        and output_tokens is not None
        and total_tokens is not None
        and total_tokens == input_tokens + output_tokens
    )
    return {
        "usage_complete": usage_complete,
        "input_tokens": input_tokens if usage_complete else None,
        "output_tokens": output_tokens if usage_complete else None,
        "total_tokens": total_tokens if usage_complete else None,
    }


def _safe_usage_integer(value: Any) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _resolve_provider_config(settings: Settings) -> tuple[str, str, str] | None:
    if settings.llm_provider == "ollama":
        if not settings.ollama_base_url or not settings.ollama_model:
            return None
        return settings.ollama_base_url, settings.ollama_model, settings.ollama_api_key

    if settings.llm_provider in {"openai_compatible", "openai-compatible"}:
        if not settings.openai_compatible_base_url or not settings.openai_compatible_model:
            return None
        return (
            settings.openai_compatible_base_url,
            settings.openai_compatible_model,
            settings.openai_compatible_api_key,
        )

    return None


def _normalize_messages(messages: list[dict]) -> list[dict[str, str]]:
    normalized: list[dict[str, str]] = []
    for message in messages:
        role = str(message.get("role", "")).strip()
        content = str(message.get("content", "")).strip()
        if not role or not content:
            continue
        normalized.append({"role": role, "content": content})
    return normalized


def _build_timeout(settings: Settings) -> httpx.Timeout:
    total = float(settings.llm_timeout_seconds)
    return httpx.Timeout(
        connect=min(5.0, total),
        read=total,
        write=min(10.0, total),
        pool=min(5.0, total),
    )


def _chat_completions_url(base_url: str) -> str:
    normalized = base_url.strip().rstrip("/")
    parsed = urlparse(normalized)
    if normalized.endswith("/chat/completions"):
        return normalized
    if parsed.netloc == "api.deepseek.com" and parsed.path in {"", "/"}:
        return f"{normalized}/chat/completions"
    if normalized.endswith("/v1"):
        return f"{normalized}/chat/completions"
    return f"{normalized}/v1/chat/completions"


def _supports_thinking_control(*, provider: str, base_url: str, model: str) -> bool:
    parsed = urlparse(base_url.strip())
    return (
        provider == "openai_compatible"
        and parsed.scheme.lower() == "https"
        and (parsed.hostname or "").lower() == "api.deepseek.com"
        and parsed.port is None
        and model.strip().lower() in _DEEPSEEK_V4_THINKING_MODELS
    )


def _extract_message_content(
    body: Any,
    *,
    provider: str,
    model: str,
    max_tokens: int,
    temperature: float,
    timeout: float,
    response_format: str | None,
) -> str | None:
    try:
        choices = body.get("choices")
        message = choices[0].get("message") if isinstance(choices, list) and choices else None
        content = message.get("content") if isinstance(message, dict) else None
    except Exception as exc:
        logger.warning(
            "LLM service response shape is invalid",
            extra={
                **_llm_log_context(
                    provider=provider,
                    model=model,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    timeout=timeout,
                    response_format=response_format,
                ),
                "error_type": exc.__class__.__name__,
                "error_code": FALLBACK_SCHEMA_VALIDATION_FAILED,
            },
        )
        return None

    if not isinstance(content, str) or not content.strip():
        logger.warning(
            "LLM service response content is empty",
            extra={
                **_llm_log_context(
                    provider=provider,
                    model=model,
                    max_tokens=max_tokens,
                    temperature=temperature,
                    timeout=timeout,
                    response_format=response_format,
                ),
                "error_code": FALLBACK_LLM_EMPTY_RESPONSE,
            },
        )
        return None
    return content.strip()


def _raw_message_content(body: Any) -> str | None:
    if not isinstance(body, dict):
        return None
    choices = body.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return None
    message = choices[0].get("message")
    if not isinstance(message, dict):
        return None
    content = message.get("content")
    return content if isinstance(content, str) else None


def _llm_log_context(
    *,
    provider: str,
    model: str,
    max_tokens: int,
    temperature: float,
    timeout: float,
    response_format: str | None,
) -> dict[str, Any]:
    return {
        "provider": provider,
        "model": model,
        "max_tokens": max_tokens,
        "temperature": temperature,
        "timeout": int(timeout) if timeout.is_integer() else timeout,
        "response_format": response_format or "",
    }


def _json_candidates(text: str) -> list[str]:
    stripped = text.strip()
    candidates = [
        match.group(1).strip()
        for match in JSON_CODE_FENCE_PATTERN.finditer(stripped)
        if match.group(1).strip()
    ]
    candidates.append(stripped)

    decoder = json.JSONDecoder()
    for index, char in enumerate(stripped):
        if char not in "{[":
            continue
        try:
            _, end_index = decoder.raw_decode(stripped[index:])
        except json.JSONDecodeError:
            continue
        candidates.append(stripped[index : index + end_index].strip())
        break

    return candidates
