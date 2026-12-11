"""Strict, privacy-safe Tutor Provider adapter.

The adapter is deliberately dormant unless a Tutor Provider is explicitly
configured.  Task7 development exercises it only through injected test doubles;
it never turns the application's general LLM switch into an implicit Tutor call.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
import json
from time import monotonic
from typing import Protocol

from pydantic import ValidationError

from app.core.config import Settings
from app.llm.base import LLMClientError, LLMTimeoutError
from app.llm.factory import get_llm_client
from app.schemas.task7 import FrozenTask7Model, TutorAnswerBlock, TutorAnswerType


class TutorProviderOutput(FrozenTask7Model):
    """The only semantic material accepted from a Provider response."""

    answer_blocks: tuple[TutorAnswerBlock, ...]
    answer_type: TutorAnswerType
    missing_points: tuple[str, ...] = ()


class TutorProviderResult(FrozenTask7Model):
    """Per-attempt result; raw request/response text is intentionally not retained."""

    output: TutorProviderOutput | None = None
    input_tokens: int | None = None
    output_tokens: int | None = None
    usage_complete: bool
    finish_reason: str | None = None
    latency_ms: int | None = None
    error_code: str | None = None
    retryable_transport: bool = False


class TutorProvider(Protocol):
    def generate(
        self,
        *,
        provider_payload: dict[str, object],
        allowed_citation_ids: tuple[str, ...],
        settings: Settings,
    ) -> TutorProviderResult:
        ...


@dataclass(frozen=True)
class ConfiguredTutorProvider:
    """Uses the configured existing client only after the caller's ledger gate."""

    def generate(
        self,
        *,
        provider_payload: dict[str, object],
        allowed_citation_ids: tuple[str, ...],
        settings: Settings,
    ) -> TutorProviderResult:
        client_settings = settings.model_copy(
            update={
                "llm_provider": settings.tutor_provider,
                "llm_model": settings.tutor_model,
                "llm_timeout_seconds": settings.tutor_timeout_seconds,
                "llm_max_tokens": settings.tutor_answer_max_tokens,
                "llm_max_attempts": 1,
                "llm_stream": False,
            }
        )
        system = (
            "你是课程内 AI 导师。只能基于 supplied canonical chunks 回答，"
            "不得编造 chunks 之外的事实。chunks 的标题与摘录都可作为依据。"
            "输出裸 JSON，禁止 markdown 代码块、禁止任何解释文字。"
            "JSON 形如 {answer_blocks:[{block_id,block_type,text,citation_ids}],"
            "answer_type,missing_points}。约束："
            "block_type 只能是 factual|instruction|meta|question；"
            "answer_type 只能是 direct_answer|concept_explanation|guided_question|"
            "remedial_hint|insufficiency_notice|safety_refusal；"
            "citation_ids 只能从 allowed_citation_ids 原样逐字符复制（截断或改写一律无效）；"
            "factual 块必须带 citation_ids。"
            "若 chunks 足以回答：用自然语言讲解，全部用 factual 块并引用，"
            "missing_points 留空数组。"
            "若 chunks 确实无法回答：不要输出 factual 块，answer_type 用 "
            "insufficiency_notice，并在 missing_points 里写清缺什么。"
        )
        user = json.dumps(
            {
                "context": provider_payload,
                "allowed_citation_ids": list(allowed_citation_ids),
            },
            ensure_ascii=False,
            separators=(",", ":"),
        )
        started = monotonic()
        try:
            response = get_llm_client(settings=client_settings).chat(
                [{"role": "system", "content": system}, {"role": "user", "content": user}],
                max_tokens=settings.tutor_answer_max_tokens,
                temperature=0,
            )
        except LLMTimeoutError:
            return TutorProviderResult(
                usage_complete=False,
                finish_reason="timeout",
                latency_ms=_elapsed_ms(started),
                error_code="tutor_timeout",
            )
        except LLMClientError:
            return TutorProviderResult(
                usage_complete=False,
                finish_reason="provider_error",
                latency_ms=_elapsed_ms(started),
                error_code="tutor_generation_failed",
                retryable_transport=True,
            )
        except Exception:
            return TutorProviderResult(
                usage_complete=False,
                finish_reason="provider_error",
                latency_ms=_elapsed_ms(started),
                error_code="tutor_generation_failed",
                retryable_transport=True,
            )

        input_tokens, output_tokens = _usage_tokens(response.usage)
        try:
            parsed = TutorProviderOutput.model_validate(_extract_json_object(response.content))
        except (TypeError, ValueError, ValidationError):
            return TutorProviderResult(
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                usage_complete=input_tokens is not None and output_tokens is not None,
                finish_reason=response.finish_reason or "schema_invalid",
                latency_ms=_elapsed_ms(started, response.ended_at),
                error_code="tutor_schema_invalid",
            )
        return TutorProviderResult(
            output=parsed,
            input_tokens=input_tokens,
            output_tokens=output_tokens,
            usage_complete=input_tokens is not None and output_tokens is not None,
            finish_reason=response.finish_reason or "stop",
            latency_ms=_elapsed_ms(started, response.ended_at),
        )

    def repair(
        self,
        *,
        provider_payload: dict[str, object],
        allowed_citation_ids: tuple[str, ...],
        settings: Settings,
    ) -> TutorProviderResult:
        """Make one fresh, schema-constrained repair pass without persisting raw output."""

        return self.generate(
            provider_payload=provider_payload,
            allowed_citation_ids=allowed_citation_ids,
            settings=settings,
        )


def _extract_json_object(text: str) -> dict[str, object]:
    """Parse a JSON object out of a model response.

    Models routinely wrap JSON in markdown fences (```json ... ```) or add
    stray prose; the schema gate below must see the object itself, not the
    wrapper. Raises ValueError when no object can be recovered.
    """

    stripped = text.strip()
    try:
        return json.loads(stripped)
    except ValueError:
        pass
    start = stripped.find("{")
    end = stripped.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object in provider response")
    return json.loads(stripped[start : end + 1])


def _usage_tokens(usage: dict[str, object] | None) -> tuple[int | None, int | None]:
    if not isinstance(usage, dict):
        return None, None
    input_tokens = usage.get("prompt_tokens")
    output_tokens = usage.get("completion_tokens")
    if not isinstance(input_tokens, int) or input_tokens < 0:
        input_tokens = None
    if not isinstance(output_tokens, int) or output_tokens < 0:
        output_tokens = None
    return input_tokens, output_tokens


def _elapsed_ms(started: float, ended_at: datetime | None = None) -> int:
    # Existing clients expose an optional wall-clock end timestamp, but a monotonic
    # measurement is safer and sufficient for the public, privacy-safe ledger.
    del ended_at
    return max(0, round((monotonic() - started) * 1000))
