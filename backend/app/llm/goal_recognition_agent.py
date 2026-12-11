import asyncio
import math
import re
import threading
from collections.abc import Awaitable, Callable
from typing import Any

from pydantic import BaseModel, ValidationError, field_validator, model_validator

from app.core.config import get_settings
from app.llm.base import (
    FALLBACK_LLM_INVALID_JSON,
    FALLBACK_LLM_EMPTY_RESPONSE,
    FALLBACK_SCHEMA_VALIDATION_FAILED,
)
from app.services.llm_service import build_json_prompt, chat, safe_json_loads


THINK_BLOCK_PATTERN = re.compile(r"<think\b[^>]*>.*?</think>", re.IGNORECASE | re.DOTALL)
OPEN_THINK_PATTERN = re.compile(r"<think\b[^>]*>.*", re.IGNORECASE | re.DOTALL)
GOAL_RECOGNITION_SYSTEM_PROMPT = build_json_prompt(
    """你是学习目标识别 Agent。
请从用户输入中提取学习领域、主题、目标深度、意图类型、是否需要追问。
只输出 JSON，不要输出 markdown，不要输出解释文字。

JSON 必须包含以下字段：
{
  "domain": "",
  "topic": "",
  "target_depth": "",
  "intent_type": "",
  "clarification_questions": [],
  "confidence": 0.0
}
字段说明：
- domain: 学习领域，例如 AI应用开发、前端开发、后端开发、数据分析、软件测试。
- topic: 更具体的主题，例如 RAG应用开发、FastAPI后端开发、Vue 3。
- target_depth: 用户期望达到的深度，例如 理解核心概念、完成一个可运行Demo、深入理解与独立设计、掌握考试重点。
- intent_type: 用户意图，例如 理论理解、项目实操、进阶提升、考试准备。
- clarification_questions: 需要用户补充的问题列表。
- confidence: 0 到 1 之间的数字。
如果无法判断某个字符串字段，使用空字符串并至少提供一个明确的 clarification_questions；如果所有字段明确且不需要澄清，clarification_questions 使用空数组。不要依赖后端补写字段或问题。"""
)

LLMChat = Callable[..., Awaitable[str | None]]


class GoalRecognitionSchema(BaseModel):
    domain: str
    topic: str
    target_depth: str
    intent_type: str
    clarification_questions: list[str]
    confidence: float

    @field_validator("domain", "topic", "target_depth", "intent_type", mode="before")
    @classmethod
    def normalize_text_field(cls, value: Any) -> str:
        if not isinstance(value, str):
            raise ValueError("goal recognition text fields must be strings")
        return strip_think_blocks(value).strip()

    @field_validator("clarification_questions", mode="before")
    @classmethod
    def normalize_questions(cls, value: Any) -> list[str]:
        if not isinstance(value, list):
            raise ValueError("clarification_questions must be a list")

        questions: list[str] = []
        for item in value:
            if not isinstance(item, str):
                raise ValueError("clarification question must be a string")
            question = strip_think_blocks(item).strip()
            if not question:
                raise ValueError("clarification question cannot be blank")
            questions.append(question)
        return questions

    @field_validator("confidence", mode="before")
    @classmethod
    def clamp_confidence(cls, value: Any) -> float:
        return _validate_confidence(value)

    @model_validator(mode="after")
    def require_question_for_unknown_fields(self) -> "GoalRecognitionSchema":
        if (
            not all(
                (self.domain, self.topic, self.target_depth, self.intent_type)
            )
            and not self.clarification_questions
        ):
            raise ValueError(
                "unknown goal fields require at least one clarification question"
            )
        return self

    def to_result(self) -> dict[str, Any]:
        return {
            "domain": self.domain,
            "topic": self.topic,
            "target_depth": self.target_depth,
            "intent_type": self.intent_type,
            "clarification_needed": bool(self.clarification_questions),
            "clarification_questions": self.clarification_questions,
            "confidence": self.confidence,
        }


class GoalRecognitionError(Exception):
    """Raised when LLM goal recognition output cannot be trusted."""

    fallback_reason = FALLBACK_SCHEMA_VALIDATION_FAILED

    def __init__(
        self,
        message: str,
        *,
        fallback_reason: str = FALLBACK_SCHEMA_VALIDATION_FAILED,
    ) -> None:
        super().__init__(message)
        self.fallback_reason = fallback_reason


class GoalRecognitionAgent:
    def __init__(
        self,
        *,
        llm_chat: LLMChat | None = None,
    ) -> None:
        self.llm_chat = llm_chat or chat

    def recognize(self, raw_input: str) -> dict[str, Any]:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(self.recognize_async(raw_input))

        result: dict[str, Any] | None = None
        error: BaseException | None = None

        def runner() -> None:
            nonlocal result, error
            try:
                result = asyncio.run(self.recognize_async(raw_input))
            except BaseException as exc:
                error = exc

        thread = threading.Thread(target=runner, daemon=True)
        thread.start()
        thread.join()
        if error is not None:
            raise error  # type: ignore[misc]
        assert result is not None  # noqa: S101
        return result

    async def recognize_async(self, raw_input: str) -> dict[str, Any]:
        settings = get_settings()
        response_text = await self.llm_chat(
            messages=[
                {"role": "system", "content": GOAL_RECOGNITION_SYSTEM_PROMPT},
                {
                    "role": "user",
                    "content": f"请识别以下学习目标，并只返回 JSON：{raw_input}",
                },
            ],
            max_tokens=min(settings.llm_max_tokens, 1024),
            temperature=settings.llm_temperature,
            response_format="json_object",
            raise_on_error=True,
        )
        if response_text is None:
            raise GoalRecognitionError(
                "goal recognition LLM service returned no content",
                fallback_reason=FALLBACK_LLM_EMPTY_RESPONSE,
            )
        return parse_goal_recognition_response(response_text)


def parse_goal_recognition_response(response_text: str | None) -> dict[str, Any]:
    if not response_text or not response_text.strip():
        raise GoalRecognitionError(
            "goal recognition output is empty",
            fallback_reason=FALLBACK_LLM_EMPTY_RESPONSE,
        )
    cleaned_text = strip_think_blocks(response_text)
    parsed = safe_json_loads(cleaned_text)
    if not isinstance(parsed, dict):
        raise GoalRecognitionError(
            "goal recognition output is not a JSON object",
            fallback_reason=FALLBACK_LLM_INVALID_JSON,
        )
    return _normalize_recognition(parsed)


def strip_think_blocks(text: str) -> str:
    without_closed_blocks = THINK_BLOCK_PATTERN.sub("", text)
    return OPEN_THINK_PATTERN.sub("", without_closed_blocks).strip()


def _normalize_recognition(parsed: dict[str, Any]) -> dict[str, Any]:
    try:
        return GoalRecognitionSchema.model_validate(parsed).to_result()
    except ValidationError as exc:
        raise GoalRecognitionError(
            "goal recognition output failed schema validation",
            fallback_reason=FALLBACK_SCHEMA_VALIDATION_FAILED,
        ) from exc


def _validate_confidence(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise ValueError("confidence must be a number")
    confidence = float(value)
    if not math.isfinite(confidence) or not 0 <= confidence <= 1:
        raise ValueError("confidence must be between 0 and 1")
    return round(confidence, 4)
