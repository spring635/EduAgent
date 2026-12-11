import asyncio
import hashlib
import json
import logging
import re
from itertools import cycle
import threading
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from pydantic import ValidationError

from app.llm.base import FALLBACK_LLM_EMPTY_RESPONSE
from app.core.config import get_settings
from app.schemas.assessment import (
    AssessmentOption,
    AssessmentRequest,
    AssessmentResponse,
    ChapterQuiz,
    PracticeTask,
    RagAssessmentAgentResponse,
    RagAssessmentOption,
    RagPracticeTask,
    RagQuizQuestion,
    RagReferenceAnswer,
    RagRubric,
    RagRubricCriterion,
    RagShortAnswerQuestion,
    QuizQuestion,
    ReferenceAnswer,
    Rubric,
    RubricCriterion,
    ShortAnswerQuestion,
    TieredPractices,
)
from app.services.personalized_rag_resource_service import (
    build_rule_rag_package,
    is_rag_topic,
)
from app.services.llm_service import (
    call_model_repair,
    chat,
    fallback_reason_from_exception,
    get_last_model_repair_status,
    is_fail_closed_provider_observer_error,
    llm_finish_reason_for_content,
    mark_partial_output_recovered,
    parse_and_validate_structured_output,
    record_structured_output_failure,
    record_structured_output_metadata,
    record_structured_output_result,
)
from app.services.generation_budget import (
    GenerationBudgetExceeded,
    GenerationCancelled,
    ProviderDispatchClassificationError,
    get_active_provider_dispatch_scope,
)
from app.services.grounding_transport_service import GroundingTransportError
from app.schemas.personalized_rag import COMMON_RAG_TAGS


logger = logging.getLogger(__name__)

LLMChat = Callable[..., Awaitable[str | None]]

CORE_ASSESSMENT_FIELDS = (
    "quiz_questions",
    "short_answer_questions",
    "practice_tasks",
    "estimated_minutes",
    "difficulty",
    "confidence",
)
REQUIRED_ASSESSMENT_FIELDS = (
    *CORE_ASSESSMENT_FIELDS,
    "reference_answers",
    "rubrics",
)

QUIZ_FIELD_ALIASES = (
    "multiple_choice",
    "multiple_choice_questions",
    "choice_questions",
    "single_choice_questions",
    "mcq",
    "mcqs",
    "quizzes",
    "quiz",
    "选择题",
)
SHORT_ANSWER_FIELD_ALIASES = (
    "short_questions",
    "short_answer",
    "short_answers",
    "open_questions",
    "open_ended_questions",
    "essay_questions",
    "written_questions",
    "shortAnswerQuestions",
    "简答题",
)
PRACTICE_FIELD_ALIASES = (
    "exercises",
    "exercise_tasks",
    "practice",
    "tasks",
    "projects",
    "project_tasks",
    "practice_task",
    "hands_on_tasks",
    "handsOnTasks",
    "实操任务",
    "实践任务",
)
ASSESSMENT_WRAPPER_KEYS = (
    "data",
    "result",
    "output",
    "assessment",
    "exam",
    "practice_guide",
    "tests",
    "test",
)

THINK_BLOCK_PATTERN = re.compile(r"<think\b[^>]*>.*?</think>", re.IGNORECASE | re.DOTALL)
OPEN_THINK_PATTERN = re.compile(r"<think\b[^>]*>.*", re.IGNORECASE | re.DOTALL)
PRIVACY_CANARY_PATTERN = re.compile(
    r"(FULL_LIVE_[A-Z_]*PRIVACY_CANARY_[0-9a-f]+|FullLive-[^\s\"']+-Only!)",
    re.IGNORECASE,
)

ASSESSMENT_SYSTEM_PROMPT = """你是智学工坊的练习与测评 Agent。你的任务是根据单个章节内容生成 MVP 阶段的练习与测评包。
只允许输出一个 JSON 对象，不要输出 Markdown、代码块、解释或推理过程。
JSON 必须包含以下字段：
{
  "quiz_questions": [
    {
      "question_id": "quiz-1",
      "question": "",
      "options": [{"label": "A", "text": ""}],
      "answer": "A",
      "explanation": "",
      "related_knowledge_points": [],
      "related_chapter_goal": "",
      "difficulty": "",
      "score": 10
    }
  ],
  "short_answer_questions": [
    {
      "question_id": "short-1",
      "question": "",
      "reference_answer": "",
      "related_knowledge_points": [],
      "related_chapter_goal": "",
      "difficulty": "",
      "score": 15
    }
  ],
  "practice_tasks": [
    {
      "task_id": "practice-1",
      "title": "",
      "description": "",
      "steps": [],
      "deliverables": [],
      "reference_answer": "",
      "related_knowledge_points": [],
      "related_chapter_goal": "",
      "estimated_minutes": 35,
      "difficulty": "",
      "score": 40
    }
  ],
  "reference_answers": [
    {"item_id": "quiz-1", "item_type": "quiz", "answer": ""}
  ],
  "rubrics": [
    {
      "item_id": "quiz-1",
      "item_type": "quiz",
      "criteria": [{"criterion": "", "points": 10}],
      "total_score": 10
    }
  ],
  "estimated_minutes": 60,
  "difficulty": "",
  "confidence": 0.0
}
约束：
- quiz_questions 必须是 3 到 5 道选择题。
- short_answer_questions 必须是 1 到 3 道简答题。
- practice_tasks 必须只有 1 个实操任务。
- 每道题必须有答案或参考答案。
- 每道题必须能追溯到章节目标或知识点。
- 不要做复杂自动评分系统。
- 不要分析学生作答记录。
- 不要生成学习推荐 Agent 内容。
- 不要接入或声称使用 RAG。
"""


STRICT_ASSESSMENT_SYSTEM_PROMPT = """你是智学工坊的练习与测评 Agent。
只返回一个合法 JSON 对象，不要输出 Markdown、代码块、注释、解释、推理过程或 JSON 外文本。
所有用户可见内容必须使用中文。

JSON 必须包含以下必填顶层字段：
- quiz_questions: 3 到 5 道选择题。
- short_answer_questions: 1 到 3 道简答题。
- practice_tasks: 只能有 1 个综合实操任务。
- estimated_minutes: 10 到 240 的整数。
- difficulty: 非空字符串。
- confidence: 0 到 1 的数字。

quiz_questions 每项必须包含：
question_id、question、options、answer、explanation、related_knowledge_points、
related_chapter_goal、difficulty、score。options 为 2 到 5 个 {label, text}，
answer 必须匹配某个选项 label 或 text。

short_answer_questions 每项必须包含：
question_id、question、reference_answer、related_knowledge_points、
related_chapter_goal、difficulty、score。

practice_tasks 每项必须包含：
task_id、title、description、steps、deliverables、reference_answer、
related_knowledge_points、related_chapter_goal、estimated_minutes、difficulty、score。

reference_answers 必须覆盖每一个 quiz、short_answer 和 practice_task。
rubrics 必须覆盖每一个 quiz、short_answer 和 practice_task，并由模型给出评分标准。
reference_answers 必须是 JSON 对象数组，每个元素形如 {"item_id": "q1", "item_type": "quiz", "answer": "参考答案"}，其中 item_id 必须与对应题目的 question_id 或 task_id 完全一致；绝不能是单个对象、字符串或用分号拼接的文本。
rubrics 必须是 JSON 对象数组，每个元素形如 {"item_id": "q1", "item_type": "quiz", "criteria": [{"criterion": "评分点", "points": 10}], "total_score": 100}；绝不能是单个对象或字符串。每个 rubric 的 criteria 必须是 1 到 5 个评分点，绝不能超过 5 个。
reference_answers 与 rubrics 中每一项的 item_type 字段必须是三个固定枚举值之一："quiz"、"short_answer" 或 "practice_task"，与对应题目的类型完全一致；绝不能写成其他拼写（如 short、sa、practice、测验、简答等）。
后端不会补写简答题、实操任务、参考答案或评分标准；任何缺失都会触发模型修复或规则回退。
不要生成学习路径、课程讲义、PPT 课件或课程内容正文。
"""


class AssessmentError(Exception):
    """Raised when assessment output cannot be trusted."""


PHASE4_RAG_ASSESSMENT_VALIDATION_CONTRACT_VERSION = (
    "phase4.rag.assessment.validation.v2"
)
_PHASE4_RAG_ASSESSMENT_SAFE_ERROR_CODES = frozenset(
    {
        "empty_assistant_content",
        "invalid_json",
        "schema_validation_error",
        "missing_required_field",
        "type_mismatch",
        "count_mismatch",
        "value_range",
        "string_length",
        "forbidden_field",
        "learner_segment_mismatch",
        "reference_answer_missing",
        "competition_knowledge_tags_missing",
        "competition_knowledge_tags_out_of_scope",
        "competition_item_id_duplicate",
        "repair_empty_response",
        "repair_dispatch_failed",
        "unknown_validation_error",
    }
)


PHASE4_RAG_ASSESSMENT_PROMPT = """
Phase 4 RAG assessment rules for EduAGent:
- Copy learner_segment to the response, every question, and the practice task.
- Every question requires fixed knowledge_tags, assessment_dimension, and expected_capability.
- Across quiz_questions and short_answer_questions cover exactly these four dimensions:
  concept_understanding, implementation_configuration, troubleshooting, effect_evaluation.
- The practice task requires at least 3 steps plus matching expected_observations,
  prerequisites, deliverables, validation_criteria, common_errors, and troubleshooting.
- beginner uses foundational concepts and guided observation; backend_developer uses APIs,
  implementation, debugging, and engineering trade-offs; knowledge_operator uses governance,
  quality evaluation, operating workflow, and permission boundaries.
- knowledge_tags are course-structure labels only, not evidence.
- Allowed knowledge_tags: rag_overview, document_loading, text_chunking, vector_embedding,
  retrieval, prompt_assembly, answer_generation, source_attribution_display,
  effect_evaluation, service_deployment, knowledge_operations, permission_boundaries.
- Do not create chunk_id, citation, retrieval evidence, or knowledge_insufficient fields.
- Do not create or modify a PPT schema.
"""

PHASE4_RAG_ASSESSMENT_COMPACT_PROMPT = """
Formal Phase 4 RAG evidence-unit compact contract:
- Return one minified target-envelope JSON object only, not the full
  RagAssessmentAgentResponse arrays.
- The final assistant content must contain that JSON object and must not be
  empty or placed only in reasoning.
- Required top-level keys: learner_segment, difficulty, confidence, item,
  reference_answer, rubric.
- For assessment item units, item is the single target quiz or short-answer
  object named by the current artifact_selector dimension.
- For the practice guide unit, item is the single target practice_task object.
- reference_answer and rubric must describe only that target item.
- Use exactly 2 options for a quiz target.
- Use exactly 3 steps, exactly 3 expected_observations, exactly 1 prerequisite,
  exactly 1 deliverable, exactly 1 validation_criterion, exactly 1 common_error,
  and exactly 1 troubleshooting item for a practice target. Each step must have
  at least 10 characters and each expected_observation at least 8 characters.
- Keep quiz/short questions under 46 Chinese characters; option text under 16;
  explanations, reference_answers, and rubric criteria under 52;
  expected_capability under 56; related_chapter_goal under 80.
- Keep practice title under 28, description/reference_answer under 70, and each
  step, observation, prerequisite, deliverable, validation_criterion,
  common_error, and troubleshooting field under 28 Chinese characters.
- Companion items must be valid but one-line and minimal.
- Do not repeat the chapter_content, grounding, or source text verbatim.
"""

PHASE4_RAG_ASSESSMENT_FULL_PACKAGE_COMPACT_PROMPT = """
Phase 4 RAG compact full-package contract:
- Return one minified full assessment package JSON object only.
- The final assistant content must contain that JSON object and must not be
  empty or placed only in reasoning.
- Include exactly 3 quiz_questions, exactly 1 short_answer item inside
  short_answer_questions, exactly 1 practice_task inside practice_tasks,
  exactly 5 reference_answers, and exactly 5 rubrics.
- Required top-level keys: quiz_questions, short_answer_questions,
  practice_tasks, reference_answers, rubrics, estimated_minutes, difficulty,
  confidence, learner_segment.
- Use ids q1, q2, q3, sa1, and pt1. Each reference_answer and rubric must map
  to one of those five ids.
- Use exactly 2 options for each quiz. The practice task must use exactly 3
  steps and 3 matching expected_observations plus compact prerequisites,
  deliverables, validation_criteria, common_errors, and troubleshooting. Each
  step must have at least 10 characters and each expected_observation at least
  8 characters.
- Keep every string short and do not repeat chapter_content, grounding, or
  source text verbatim.
"""

PHASE4_RAG_ASSESSMENT_MAX_TOKENS = 4096
DEFAULT_ASSESSMENT_MAX_TOKENS = 3600
COMPETITION_ALLOWED_KNOWLEDGE_TAGS_KEY = "competition_allowed_knowledge_tags"

PHASE4_RAG_ASSESSMENT_DIMENSIONS = {
    "phase4.assessment.item.01.v1": "concept_understanding",
    "phase4.assessment.item.02.v1": "implementation_configuration",
    "phase4.assessment.item.03.v1": "troubleshooting",
    "phase4.assessment.item.04.v1": "effect_evaluation",
}

PHASE4_RAG_ASSESSMENT_DIMENSION_ORDER = (
    "concept_understanding",
    "implementation_configuration",
    "troubleshooting",
    "effect_evaluation",
)
PHASE4_RAG_PACKAGE_REFERENCE_ANSWER_MIN_LENGTH = 4
PHASE4_RAG_REFERENCE_ANSWER_PLACEHOLDERS = frozenset(
    {
        "略",
        "无",
        "无可用答案",
        "无答案",
        "暂无",
        "暂无答案",
        "参考答案",
        "参考答案应说明评估指标、引用依据和改进方向",
        "待提供",
        "待补充",
        "n/a",
        "na",
        "none",
        "not available",
        "not provided",
        "unknown",
    }
)

PHASE4_RAG_FORBIDDEN_RESPONSE_KEYS = {
    "canonical_chunks",
    "chunk_id",
    "citation",
    "citations",
    "evidence_generation",
    "knowledge_insufficient",
    "metadata",
    "retrieval_evidence",
    "source_locator",
    "used_chunk_ids",
}

PHASE4_RAG_DIFFICULTY_ALIASES = {
    "beginner": "foundational",
    "basic": "foundational",
    "easy": "foundational",
    "foundation": "foundational",
    "foundational": "foundational",
    "入门": "foundational",
    "基础": "foundational",
    "零基础": "foundational",
    "intermediate": "intermediate",
    "medium": "intermediate",
    "moderate": "intermediate",
    "入门到中级": "intermediate",
    "中级": "intermediate",
    "进阶": "intermediate",
    "advanced": "advanced",
    "hard": "advanced",
    "challenge": "advanced",
    "高级": "advanced",
    "高阶": "advanced",
    "挑战": "advanced",
}

PHASE4_RAG_TAG_ALIASES = {
    "answer_generation": ("answer", "generation", "生成", "回答", "答案"),
    "document_loading": ("document", "load", "loader", "文档", "加载"),
    "effect_evaluation": ("evaluation", "evaluate", "metric", "评估", "效果"),
    "knowledge_operations": ("operation", "governance", "知识库", "运营", "治理"),
    "permission_boundaries": ("permission", "auth", "access", "权限", "访问"),
    "prompt_assembly": ("prompt", "提示词", "提示", "上下文"),
    "rag_overview": ("rag", "overview", "概览", "原理", "流程"),
    "retrieval": ("retrieval", "retrieve", "search", "检索", "召回"),
    "service_deployment": ("deploy", "service", "api", "服务", "部署"),
    "source_attribution_display": ("source", "citation", "attribution", "引用", "来源"),
    "text_chunking": ("chunk", "split", "切片", "分块"),
    "vector_embedding": ("vector", "embedding", "向量", "嵌入"),
}

PHASE4_RAG_DEFAULT_TAGS_BY_DIMENSION = {
    "concept_understanding": ("rag_overview", "retrieval"),
    "implementation_configuration": ("document_loading", "text_chunking", "vector_embedding"),
    "troubleshooting": ("retrieval", "prompt_assembly", "answer_generation"),
    "effect_evaluation": ("effect_evaluation", "source_attribution_display"),
    "practice_task": ("document_loading", "retrieval", "prompt_assembly"),
}


class AssessmentAgent:
    def __init__(
        self,
        *,
        llm_chat: LLMChat | None = None,
        llm_client: Any | None = None,
        disable_thinking: bool = False,
        competition_mode: bool = False,
    ) -> None:
        self.llm_chat = llm_chat or _chat_from_legacy_client(llm_client) or chat
        self.disable_thinking = disable_thinking
        self.competition_mode = competition_mode

    def generate(
        self,
        payload: AssessmentRequest | dict[str, Any],
    ) -> dict[str, Any]:
        request = AssessmentRequest.model_validate(payload)
        if self.competition_mode:
            # This is a server-owned admission contract, not model output.  Do
            # not dispatch a competition request when its planning allowlist is
            # missing or malformed.
            _competition_allowed_knowledge_tags(request)
        fallback_exc: BaseException | None = None
        try:
            return _run_async_from_sync(self._generate_with_llm(request))
        except (
            GenerationBudgetExceeded,
            GenerationCancelled,
            ProviderDispatchClassificationError,
            GroundingTransportError,
        ):
            raise
        except (AssessmentError, ValidationError) as exc:
            fallback_exc = exc
            logger.warning(
                "Assessment LLM agent failed; falling back to rules",
                extra={"error_type": exc.__class__.__name__},
            )
        except Exception as exc:
            if is_fail_closed_provider_observer_error(exc):
                raise
            fallback_exc = exc
            logger.warning(
                "Unexpected assessment LLM agent failure; falling back to rules",
                extra={"error_type": exc.__class__.__name__},
            )
        fallback = generate_assessment_by_rules(request)
        if fallback_exc is not None:
            fallback["fallback_reason"] = fallback_reason_from_exception(fallback_exc)
            # Provider output, Pydantic value renderings, and repair prompts are never
            # copied into fallback payloads.  Fallback output can become AgentLog and
            # audit-fixture material, so it must carry a stable code only.
            fallback["error_message"] = _safe_assessment_failure_code(fallback_exc)
        return fallback

    async def _generate_with_llm(self, request: AssessmentRequest) -> dict[str, Any]:
        if not self.competition_mode and not _is_phase4_rag_request(request):
            # Phase 1.2b: whole-chapter assessment JSON repeatedly failed
            # schema validation on V3.2; three small validated parts with
            # per-part rule fallback assemble instead (see
            # assessment_page_gen for evidence and strategy).
            # Phase4 RAG requests keep the strict grounded whole-package
            # contract (RagAssessmentAgentResponse) and are excluded.
            from app.agents.assessment_page_gen import generate_part_level

            return await generate_part_level(self, request)
        settings = get_settings()
        request_json = json.dumps(_assessment_request_payload(request), ensure_ascii=False)
        max_tokens = _assessment_max_tokens(request, settings)
        response_text = await self.llm_chat(
            messages=[
                {
                    "role": "system",
                    "content": _assessment_prompt_for(
                        request,
                        competition_mode=self.competition_mode,
                    ),
                },
                {
                    "role": "user",
                    "content": _assessment_user_prompt(request, request_json),
                },
            ],
            max_tokens=max_tokens,
            temperature=settings.llm_temperature,
            response_format="json_object",
            raise_on_error=True,
            thinking_mode=_assessment_thinking_mode(
                disable_thinking=self.disable_thinking,
            ),
        )
        if response_text is None:
            raise AssessmentError("assessment LLM service returned no content")
        try:
            return _parse_assessment_for_request(
                response_text,
                request,
                competition_mode=self.competition_mode,
                validation_phase="primary",
            )
        except (AssessmentError, ValidationError) as exc:
            return await self._repair_assessment_response(
                request=request,
                original_response=response_text,
                original_error=exc,
                settings=settings,
            )

    async def _repair_assessment_response(
        self,
        *,
        request: AssessmentRequest,
        original_response: str,
        original_error: BaseException,
        settings: Any,
    ) -> dict[str, Any]:
        original_finish_reason = llm_finish_reason_for_content(original_response)
        validation_metadata = getattr(original_error, "validation_metadata", None)
        if _is_phase4_rag_request(request):
            if not isinstance(validation_metadata, dict):
                validation_metadata = _phase4_rag_assessment_validation_metadata(
                    fallback_reason=fallback_reason_from_exception(original_error),
                    field_paths=_assessment_error_field_paths(original_error),
                    error_types=_assessment_error_types(original_error),
                    error_count=1,
                    response_text=original_response,
                    request=request,
                    finish_reason=original_finish_reason,
                )
            validation_metadata = _phase4_rag_update_assessment_repair_metadata(
                validation_metadata,
                repair_eligible=True,
                repair_requested=True,
                repair_decision_reason="requested",
            )
            setattr(original_error, "validation_metadata", validation_metadata)
            record_structured_output_metadata(validation_metadata)
            logger.warning(
                "Assessment LLM response failed schema validation",
                extra=_assessment_safe_log_context(validation_metadata),
            )
        else:
            logger.warning(
                "Assessment LLM response failed schema validation",
                extra={
                    "agent_name": "assessment_agent",
                    "fallback_reason": "schema_validation_failed",
                    "error_type": original_error.__class__.__name__,
                },
            )
        repair_prompt = _build_assessment_repair_prompt(
            request=request,
            validation_error=_assessment_safe_repair_summary(
                validation_metadata,
                fallback_error=original_error,
            ),
            invalid_response=original_response,
            competition_mode=self.competition_mode,
        )
        try:
            repair_response = await call_model_repair(
                self.llm_chat,
                messages=[
                    {
                        "role": "system",
                        "content": _assessment_prompt_for(
                            request,
                            competition_mode=self.competition_mode,
                        ),
                    },
                    {"role": "user", "content": repair_prompt},
                ],
                max_tokens=_assessment_max_tokens(request, settings),
                temperature=0,
                response_format="json_object",
                raise_on_error=True,
                thinking_mode=_assessment_thinking_mode(
                    disable_thinking=self.disable_thinking,
                ),
            )
        except Exception as repair_exc:
            repair_status = get_last_model_repair_status()
            if isinstance(validation_metadata, dict):
                repair_metadata = _phase4_rag_assessment_validation_metadata(
                    fallback_reason="schema_validation_failed",
                    field_paths=_assessment_error_field_paths(repair_exc),
                    error_types=["repair_dispatch_failed"],
                    error_count=1,
                    response_text="",
                    request=request,
                    finish_reason=None,
                    validation_phase="repair",
                )
                validation_metadata = _phase4_rag_merge_assessment_validation_metadata(
                    primary=validation_metadata,
                    repair=repair_metadata,
                )
                validation_metadata = _phase4_rag_update_assessment_repair_metadata(
                    validation_metadata,
                    repair_eligible=True,
                    repair_invoked=bool(repair_status.get("repair_dispatch_observed")),
                    repair_decision_reason=str(
                        repair_status.get("repair_decision_reason")
                        or "dispatch_exception_before_http"
                    ),
                    repair_requested=bool(repair_status.get("repair_requested")),
                    repair_budget_authorized=bool(
                        repair_status.get("repair_budget_authorized")
                    ),
                    repair_dispatch_attempted=bool(
                        repair_status.get("repair_dispatch_attempted")
                    ),
                    repair_dispatch_observed=bool(
                        repair_status.get("repair_dispatch_observed")
                    ),
                    repair_response_received=False,
                    repair_response_valid=False,
                    repair_applied=False,
                )
                setattr(repair_exc, "validation_metadata", validation_metadata)
                record_structured_output_metadata(validation_metadata)
                logger.warning(
                    "Assessment LLM schema repair dispatch failed",
                    extra=_assessment_safe_log_context(validation_metadata),
                )
            raise repair_exc from original_error
        repair_status = get_last_model_repair_status()
        if repair_response is None:
            repair_error = AssessmentError("assessment repair returned no content")
            if isinstance(validation_metadata, dict):
                repair_metadata = _phase4_rag_assessment_validation_metadata(
                    fallback_reason=FALLBACK_LLM_EMPTY_RESPONSE,
                    field_paths=[],
                    error_types=["repair_empty_response"],
                    error_count=1,
                    response_text="",
                    request=request,
                    finish_reason=None,
                    validation_phase="repair",
                )
                validation_metadata = _phase4_rag_merge_assessment_validation_metadata(
                    primary=validation_metadata,
                    repair=repair_metadata,
                )
                validation_metadata = _phase4_rag_update_assessment_repair_metadata(
                    validation_metadata,
                    repair_eligible=True,
                    repair_invoked=bool(repair_status.get("repair_dispatch_observed")),
                    repair_decision_reason=str(
                        repair_status.get("repair_decision_reason")
                        or "repair_dispatch_failed"
                    ),
                    repair_requested=bool(repair_status.get("repair_requested")),
                    repair_budget_authorized=bool(
                        repair_status.get("repair_budget_authorized")
                    ),
                    repair_dispatch_attempted=bool(
                        repair_status.get("repair_dispatch_attempted")
                    ),
                    repair_dispatch_observed=bool(
                        repair_status.get("repair_dispatch_observed")
                    ),
                    repair_response_received=False,
                    repair_response_valid=False,
                    repair_applied=False,
                )
                setattr(repair_error, "validation_metadata", validation_metadata)
                record_structured_output_metadata(validation_metadata)
                logger.warning(
                    "Assessment LLM schema repair returned no content",
                    extra=_assessment_safe_log_context(validation_metadata),
                )
            raise repair_error from original_error
        try:
            repaired = _parse_assessment_for_request(
                repair_response,
                request,
                competition_mode=self.competition_mode,
                validation_phase="repair",
            )
        except (AssessmentError, ValidationError) as repair_exc:
            if isinstance(validation_metadata, dict):
                repair_metadata = getattr(repair_exc, "validation_metadata", None)
                if not isinstance(repair_metadata, dict):
                    repair_metadata = _phase4_rag_assessment_validation_metadata(
                        fallback_reason=fallback_reason_from_exception(repair_exc),
                        field_paths=_assessment_error_field_paths(repair_exc),
                        error_types=_assessment_error_types(repair_exc),
                        error_count=1,
                        response_text=repair_response,
                        request=request,
                        finish_reason=llm_finish_reason_for_content(repair_response),
                        validation_phase="repair",
                    )
                validation_metadata = _phase4_rag_merge_assessment_validation_metadata(
                    primary=validation_metadata,
                    repair=repair_metadata,
                )
                repair_metadata = _phase4_rag_update_assessment_repair_metadata(
                    validation_metadata,
                    repair_eligible=True,
                    repair_invoked=bool(repair_status.get("repair_dispatch_observed")),
                    repair_decision_reason="repair_response_invalid",
                    repair_requested=bool(repair_status.get("repair_requested")),
                    repair_budget_authorized=bool(
                        repair_status.get("repair_budget_authorized")
                    ),
                    repair_dispatch_attempted=bool(
                        repair_status.get("repair_dispatch_attempted")
                    ),
                    repair_dispatch_observed=bool(
                        repair_status.get("repair_dispatch_observed")
                    ),
                    repair_response_received=True,
                    repair_response_valid=False,
                    repair_applied=False,
                )
                setattr(repair_exc, "validation_metadata", repair_metadata)
                record_structured_output_metadata(repair_metadata)
            logger.warning(
                "Assessment LLM schema repair failed; falling back to rules",
                extra=(
                    _assessment_safe_log_context(repair_metadata)
                    if isinstance(validation_metadata, dict)
                    else {
                        "agent_name": "assessment_agent",
                        "fallback_reason": "schema_validation_failed",
                        "error_type": repair_exc.__class__.__name__,
                    }
                ),
            )
            if not getattr(repair_exc, "_assessment_repair_retried", False):
                # One more repair round with the newest error output; V4-class
                # models are probabilistic and a second pass usually fixes the
                # remaining constraint violation.
                retry_exc = repair_exc
                setattr(retry_exc, "_assessment_repair_retried", True)
                try:
                    return await self._repair_assessment_response(
                        request=request,
                        original_response=repair_response,
                        original_error=retry_exc,
                        settings=settings,
                    )
                except Exception:
                    pass  # second repair failed too; fall through to the raise below
            raise repair_exc from original_error

        logger.info(
            "Assessment LLM schema repair success",
            extra={
                "agent_name": "assessment_agent",
                "event": "llm_schema_repair_success",
            },
        )
        repaired["source"] = "llm"
        repaired["fallback_used"] = False
        if isinstance(validation_metadata, dict):
            repair_metadata = _phase4_rag_assessment_validation_metadata(
                fallback_reason="",
                field_paths=[],
                error_types=[],
                error_count=0,
                response_text=repair_response,
                request=request,
                finish_reason=llm_finish_reason_for_content(repair_response),
                validation_status="passed",
                validation_phase="repair",
            )
            repair_metadata = _phase4_rag_merge_assessment_validation_metadata(
                primary=validation_metadata,
                repair=repair_metadata,
            )
            repair_metadata = _phase4_rag_update_assessment_repair_metadata(
                repair_metadata,
                repair_eligible=False,
                repair_invoked=bool(repair_status.get("repair_dispatch_observed")),
                repair_decision_reason="repair_applied",
                repair_requested=bool(repair_status.get("repair_requested")),
                repair_budget_authorized=bool(
                    repair_status.get("repair_budget_authorized")
                ),
                repair_dispatch_attempted=bool(
                    repair_status.get("repair_dispatch_attempted")
                ),
                repair_dispatch_observed=bool(
                    repair_status.get("repair_dispatch_observed")
                ),
                repair_response_received=True,
                repair_response_valid=True,
                repair_applied=True,
            )
            record_structured_output_metadata(repair_metadata)
        if (
            original_finish_reason in {"length", "max_tokens"}
            or getattr(original_error, "partial_output", False)
        ):
            mark_partial_output_recovered()
        schema = (
            RagAssessmentAgentResponse
            if _is_phase4_rag_request(request)
            else AssessmentResponse
        )
        return schema.model_validate(repaired).model_dump()


def _assessment_max_tokens(request: AssessmentRequest, settings: Any) -> int:
    try:
        configured = int(
            getattr(settings, "llm_max_tokens", DEFAULT_ASSESSMENT_MAX_TOKENS)
            or DEFAULT_ASSESSMENT_MAX_TOKENS
        )
    except (TypeError, ValueError):
        configured = DEFAULT_ASSESSMENT_MAX_TOKENS
    if _is_phase4_rag_request(request):
        return min(configured, PHASE4_RAG_ASSESSMENT_MAX_TOKENS)
    return min(configured, DEFAULT_ASSESSMENT_MAX_TOKENS)


def _assessment_thinking_mode(*, disable_thinking: bool = False) -> str:
    scope = get_active_provider_dispatch_scope()
    if (
        disable_thinking
        or (
            scope is not None
            and scope.agent_key == "quality_correction"
            and scope.artifact_correction
        )
    ):
        return "disabled_if_supported"
    return "provider_default"


def _assessment_user_prompt(request: AssessmentRequest, request_json: str) -> str:
    if _is_phase4_rag_request(request):
        if _is_phase4_rag_formal_assessment_unit(request):
            return f"Generate compact Chinese JSON for this single formal unit: {request_json}"
        return (
            "Generate one compact Chinese full assessment package with exactly "
            "3 quiz_questions, 1 short_answer, 1 practice_task, "
            f"5 reference_answers, and 5 rubrics: {request_json}"
        )
    return f"请根据以下单个章节输入生成中文练习与测评 JSON：{request_json}"


def parse_assessment_response(
    response_text: str,
    request: AssessmentRequest | dict[str, Any],
    *,
    finish_reason: str | None = None,
) -> dict[str, Any]:
    assessment_request = AssessmentRequest.model_validate(request)
    cleaned_text = strip_think_blocks(response_text)
    def normalize(parsed: Any) -> dict[str, Any]:
        if isinstance(parsed, list):
            parsed = {"questions": parsed}
        if not isinstance(parsed, dict):
            raise AssessmentError("assessment output is not a JSON object")
        return _normalize_assessment(
            parsed,
            request=assessment_request,
            source="llm",
            fallback_used=False,
        )

    try:
        result = parse_and_validate_structured_output(
            cleaned_text,
            schema=AssessmentResponse,
            finish_reason=finish_reason,
            normalizer=normalize,
        )
    except AssessmentError as error:
        error.fallback_reason = "schema_validation_failed"
        error.partial_output = True
        record_structured_output_failure(
            fallback_reason="schema_validation_failed",
            partial_output=True,
        )
        raise
    record_structured_output_result(result)
    if result.value is None:
        error = AssessmentError(
            f"assessment output rejected: {result.fallback_reason}"
        )
        error.fallback_reason = result.fallback_reason
        error.partial_output = result.partial_output
        raise error
    return result.value


def derive_tiered_practices_from_practice_task(
    practice_task: dict[str, Any] | PracticeTask,
    *,
    request: AssessmentRequest | dict[str, Any],
    value: Any = None,
) -> dict[str, Any]:
    assessment_request = AssessmentRequest.model_validate(request)
    task_dict = (
        practice_task.model_dump()
        if isinstance(practice_task, PracticeTask)
        else practice_task
    )
    return _normalize_tiered_practices(
        value,
        request=assessment_request,
        practice_tasks=[task_dict],
    )


def derive_chapter_quiz_from_questions(
    *,
    quiz_questions: list[dict[str, Any]],
    short_answer_questions: list[dict[str, Any]],
    estimated_minutes: int,
    value: Any = None,
) -> dict[str, Any]:
    return _normalize_chapter_quiz(
        value,
        quiz_questions=quiz_questions,
        short_answer_questions=short_answer_questions,
        estimated_minutes=estimated_minutes,
    )


def _build_assessment_repair_prompt(
    *,
    request: AssessmentRequest,
    validation_error: str,
    invalid_response: str,
    competition_mode: bool = False,
) -> str:
    request_json = json.dumps(_assessment_request_payload(request), ensure_ascii=False)
    if _is_phase4_rag_request(request):
        target_prompt = _phase4_rag_assessment_target_prompt(request)
        competition_repair_contract = (
            _competition_allowed_knowledge_tags_prompt(request)
            if competition_mode
            else ""
        )
        if _is_phase4_rag_formal_assessment_unit(request):
            return (
                "The prior Phase 4 RAG target-envelope JSON failed schema validation.\n"
                f"Validation error: {validation_error}\n"
                f"Compact request: {request_json}\n"
                f"{target_prompt}\n"
                f"{competition_repair_contract}"
                "Return one corrected minified target-envelope JSON object only with "
                "top-level keys learner_segment, difficulty, confidence, item, "
                "reference_answer, and rubric. Preserve learner_segment. For quiz "
                "targets use exactly 2 options; for practice targets use exactly 3 "
                "steps and the compact companion lists requested by the system prompt. "
                "Do not return full quiz_questions, short_answer_questions, "
                "practice_tasks, reference_answers, or rubrics arrays; the backend will "
                "expand this one target envelope into the formal assessment skeleton. "
                "Keep every string short under the compact contract; remove examples "
                "and nonessential wording. "
                "Do not add chunk_id, citation, retrieval evidence, "
                "knowledge_insufficient, metadata, or any PPT schema."
            )
        invalid_response_context = (
            ""
            if competition_mode
            else (
                "Invalid response to correct (transient; do not repeat it outside "
                "the JSON):\n"
                f"{_assessment_repair_response_for_prompt(invalid_response)}\n"
            )
        )
        return (
            "The prior Phase 4 RAG assessment JSON failed schema validation.\n"
            f"Validation error: {validation_error}\n"
            f"{invalid_response_context}"
            f"Request: {request_json}\n"
            f"{target_prompt}\n"
            f"{competition_repair_contract}"
            "Return corrected minified JSON only. Preserve learner_segment. Use ids "
            "q1, q2, q3, sa1, pt1. Include exactly 3 quiz, 1 short_answer, 1 "
            "practice_task, 5 reference_answers, and 5 rubrics. Use 2 options per "
            "quiz and 1 rubric criterion per item. Cover concept_understanding, "
            "implementation_configuration, troubleshooting, and effect_evaluation. "
            "Keep every string short under the compact contract; remove all "
            "examples and nonessential wording. "
            "Do not add chunk_id, citation, retrieval evidence, "
            "knowledge_insufficient, metadata, or any PPT schema."
        )
    required_fields = ", ".join(REQUIRED_ASSESSMENT_FIELDS)
    return (
        "上一次练习测评 Agent 输出未通过后端 schema 校验。\n"
        f"校验错误：{validation_error}\n"
        f"必填顶层字段：{required_fields}\n"
        "以下原始输出仅用于本次修复，不要复述其内容：\n"
        f"{_assessment_repair_response_for_prompt(invalid_response)}\n"
        f"章节输入：{request_json}\n\n"
        "请只返回修正后的 JSON 对象，不输出 Markdown，不输出代码块，不输出解释文本。"
        "不要改变题目语义。顶层必须包含 quiz_questions、short_answer_questions、"
        "practice_tasks、estimated_minutes、difficulty、confidence。"
        "如果原始输出使用 choice_questions，请转换为 quiz_questions。"
        "每个 practice_tasks 项必须包含 title、description、steps、deliverables、"
        "reference_answer、related_knowledge_points、related_chapter_goal、"
        "estimated_minutes、difficulty、score。"
        "reference_answers 和 rubrics 必须覆盖每一道题和每一个实践任务，且必须由模型直接提供。"
        "reference_answers 必须是 JSON 对象数组，每项包含 item_id（必须与对应题目 question_id/task_id 一致）、"
        "item_type、answer；绝不能是单个对象或字符串。"
        "rubrics 必须是 JSON 对象数组，每项包含 item_id、item_type、criteria（数组，每项含 criterion 与 points）、"
        "total_score；绝不能是单个对象或字符串。每个 rubric 的 criteria 必须是 1 到 5 个评分点，绝不能超过 5 个。"
        "reference_answers 与 rubrics 中每一项的 item_type 字段必须是 'quiz'、"
        "'short_answer' 或 'practice_task' 三个固定枚举值之一，与对应题目类型一致；"
        "绝不能写其他拼写。"
        "后端不会补写题目、实践、答案或评分标准。"
        "所有用户可见内容必须使用中文。"
    )


def _is_phase4_rag_request(request: AssessmentRequest) -> bool:
    return request.learner_segment is not None and is_rag_topic(
        request.course_title,
        request.chapter_title,
        request.chapter_goal,
        request.chapter_content,
    )


def _assessment_request_payload(request: AssessmentRequest) -> dict[str, Any]:
    if _is_phase4_rag_request(request):
        return _phase4_rag_compact_request_payload(request)
    return request.model_dump(
        exclude={"course_title", "learner_segment", "evidence_generation"}
    )


def _assessment_prompt_for(
    request: AssessmentRequest,
    *,
    competition_mode: bool = False,
) -> str:
    if not _is_phase4_rag_request(request):
        return STRICT_ASSESSMENT_SYSTEM_PROMPT
    base_prompt = STRICT_ASSESSMENT_SYSTEM_PROMPT.replace(
        "你是智学工坊的练习与测评 Agent。",
        "你是 EduAGent 的练习与测评 Agent。",
    )
    competition_prompt = (
        _competition_allowed_knowledge_tags_prompt(request)
        if competition_mode
        else ""
    )
    if not _is_phase4_rag_formal_assessment_unit(request):
        return (
            f"{base_prompt}\n"
            f"{PHASE4_RAG_ASSESSMENT_PROMPT}"
            f"{PHASE4_RAG_ASSESSMENT_FULL_PACKAGE_COMPACT_PROMPT}"
            f"{competition_prompt}"
        )
    return (
        f"{base_prompt}\n"
        f"{PHASE4_RAG_ASSESSMENT_PROMPT}"
        f"{PHASE4_RAG_ASSESSMENT_COMPACT_PROMPT}"
        f"{_phase4_rag_assessment_target_prompt(request)}"
        f"{competition_prompt}"
    )


def _competition_allowed_knowledge_tags_prompt(request: AssessmentRequest) -> str:
    allowed = _competition_allowed_knowledge_tags(request)
    encoded = json.dumps(list(allowed), ensure_ascii=False, separators=(",", ":"))
    return (
        "\nCompetition request-scoped knowledge_tags contract:\n"
        "- The narrower server-owned list below overrides the general tag "
        "vocabulary for this request.\n"
        f"- Exact allowed knowledge_tags: {encoded}\n"
        "- Every quiz_question, short_answer_question, and practice_task must "
        "contain a non-empty knowledge_tags array using only exact values from "
        "that list.\n"
    )


def _competition_allowed_knowledge_tags(
    request: AssessmentRequest,
) -> tuple[str, ...]:
    evidence = (
        request.evidence_generation
        if isinstance(request.evidence_generation, dict)
        else {}
    )
    raw_allowed = evidence.get(COMPETITION_ALLOWED_KNOWLEDGE_TAGS_KEY)
    if not isinstance(raw_allowed, list) or not raw_allowed:
        raise AssessmentError(
            "competition assessment allowed knowledge tags are unavailable"
        )

    allowed: list[str] = []
    for raw_tag in raw_allowed:
        if not isinstance(raw_tag, str):
            raise AssessmentError(
                "competition assessment allowed knowledge tags are invalid"
            )
        tag = raw_tag.strip()
        if (
            not tag
            or tag != raw_tag
            or tag not in PHASE4_RAG_TAG_ALIASES
            or tag in allowed
        ):
            raise AssessmentError(
                "competition assessment allowed knowledge tags are invalid"
            )
        allowed.append(tag)
    return tuple(allowed)


def _phase4_rag_assessment_target_prompt(request: AssessmentRequest) -> str:
    unit_id = _phase4_rag_assessment_generation_unit_id(request)
    if unit_id in PHASE4_RAG_ASSESSMENT_DIMENSIONS:
        dimension = PHASE4_RAG_ASSESSMENT_DIMENSIONS[unit_id]
        return (
            "\nCurrent evidence_generation target:\n"
            f"- generation_unit_id: {unit_id}\n"
            f"- artifact_selector dimension: {dimension}\n"
            "- Make that one target item the most specific artifact. Keep all "
            "other required companion items valid but minimal.\n"
        )
    if unit_id == "phase4.practice.guide.01.v1":
        return (
            "\nCurrent evidence_generation target:\n"
            "- generation_unit_id: phase4.practice.guide.01.v1\n"
            "- artifact_selector: practice_guide:01\n"
            "- Make the single practice_task the most specific artifact. Keep "
            "all assessment questions valid but minimal.\n"
        )
    return ""


def _phase4_rag_assessment_generation_unit_id(request: AssessmentRequest) -> str:
    evidence = request.evidence_generation if isinstance(request.evidence_generation, dict) else {}
    unit_id = evidence.get("generation_unit_id")
    return str(unit_id or "").strip()


def _is_phase4_rag_formal_assessment_unit(request: AssessmentRequest) -> bool:
    unit_id = _phase4_rag_assessment_generation_unit_id(request)
    return (
        unit_id in PHASE4_RAG_ASSESSMENT_DIMENSIONS
        or unit_id == "phase4.practice.guide.01.v1"
    )


def _phase4_rag_compact_request_payload(request: AssessmentRequest) -> dict[str, Any]:
    payload = request.model_dump()
    payload["chapter_content"] = _compact_phase4_rag_chapter_content(
        request.chapter_content
    )
    diagnosis = payload.get("profile_diagnosis_result")
    if isinstance(diagnosis, dict):
        payload["profile_diagnosis_result"] = {
            "baseline_level": _limit_text(diagnosis.get("baseline_level"), 80) or "",
            "recommended_difficulty": _limit_text(
                diagnosis.get("recommended_difficulty"),
                80,
            )
            or "",
            "weaknesses": [
                value
                for item in diagnosis.get("weaknesses") or []
                if (value := _limit_text(item, 60))
            ][:2],
            "confidence": diagnosis.get("confidence"),
        }
    return _redact_privacy_canaries(payload)


def _compact_phase4_rag_chapter_content(value: str) -> dict[str, Any]:
    try:
        parsed = json.loads(value)
    except (TypeError, ValueError):
        parsed = None
    if not isinstance(parsed, dict):
        return {"content_excerpt": _limit_text(value, 1000) or ""}

    return {
        "chapter_id": _limit_text(parsed.get("chapter_id"), 80) or "",
        "chapter_title": _limit_text(parsed.get("chapter_title"), 120)
        or _limit_text(parsed.get("title"), 120)
        or "",
        "chapter_goal": _limit_text(parsed.get("chapter_goal"), 120) or "",
        "summary": _limit_text(parsed.get("summary"), 180)
        or _limit_text(parsed.get("intro"), 180)
        or "",
        "key_points": [
            point
            for item in parsed.get("key_points") or []
            if (point := _limit_text(item, 40))
        ][:4],
        "used_chunk_ids": [
            chunk_id
            for item in parsed.get("used_chunk_ids") or []
            if (chunk_id := _limit_text(item, 80))
        ][:4],
        "knowledge_reference_count": parsed.get("knowledge_reference_count") or 0,
    }


def _redact_privacy_canaries(value: Any) -> Any:
    if isinstance(value, str):
        return PRIVACY_CANARY_PATTERN.sub("[redacted]", value)
    if isinstance(value, dict):
        return {key: _redact_privacy_canaries(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_redact_privacy_canaries(item) for item in value]
    return value


def _parse_assessment_for_request(
    response_text: str,
    request: AssessmentRequest,
    *,
    competition_mode: bool = False,
    validation_phase: str = "primary",
) -> dict[str, Any]:
    if not _is_phase4_rag_request(request):
        return parse_assessment_response(
            response_text,
            request,
            finish_reason=llm_finish_reason_for_content(response_text),
        )
    cleaned = strip_think_blocks(response_text)

    def normalize(value: Any) -> dict[str, Any]:
        if not isinstance(value, dict):
            raise AssessmentError("RAG assessment output must be an object")
        return _normalize_phase4_rag_assessment(
            value,
            request=request,
            source="llm",
            fallback_used=False,
            competition_mode=competition_mode,
        )

    finish_reason = llm_finish_reason_for_content(response_text)
    try:
        result = parse_and_validate_structured_output(
            cleaned,
            schema=RagAssessmentAgentResponse,
            finish_reason=finish_reason,
            normalizer=normalize,
        )
    except AssessmentError as error:
        error.fallback_reason = (
            FALLBACK_LLM_EMPTY_RESPONSE if not cleaned.strip() else "schema_validation_failed"
        )
        error.partial_output = True
        metadata = _phase4_rag_assessment_validation_metadata(
            fallback_reason=error.fallback_reason,
            field_paths=_assessment_error_field_paths(error),
            error_types=(
                ["empty_assistant_content"]
                if not cleaned.strip()
                else _assessment_error_types(error)
            ),
            error_count=1,
            response_text=cleaned,
            request=request,
            finish_reason=finish_reason,
            validation_phase=validation_phase,
        )
        setattr(error, "validation_metadata", metadata)
        record_structured_output_failure(
            fallback_reason=error.fallback_reason,
            partial_output=True,
        )
        record_structured_output_metadata(metadata)
        raise
    record_structured_output_result(result)
    if result.value is None:
        fallback_reason = (
            FALLBACK_LLM_EMPTY_RESPONSE
            if not cleaned.strip()
            else result.fallback_reason
            or "schema_validation_failed"
        )
        error = AssessmentError(
            f"RAG assessment output rejected: {fallback_reason}"
        )
        error.fallback_reason = fallback_reason
        error.partial_output = result.partial_output
        metadata = _phase4_rag_assessment_validation_metadata_from_failure(
            result.failure,
            fallback_reason=fallback_reason,
            response_text=cleaned,
            request=request,
            finish_reason=finish_reason,
            validation_phase=validation_phase,
        )
        setattr(error, "validation_metadata", metadata)
        record_structured_output_metadata(metadata)
        raise error
    parsed = RagAssessmentAgentResponse.model_validate(result.value)
    if parsed.learner_segment != request.learner_segment:
        error = AssessmentError("RAG assessment learner segment does not match request")
        metadata = _phase4_rag_assessment_validation_metadata(
            fallback_reason="schema_validation_failed",
            field_paths=["learner_segment"],
            error_types=["learner_segment_mismatch"],
            error_count=1,
            response_text=cleaned,
            request=request,
            finish_reason=finish_reason,
            validation_phase=validation_phase,
        )
        setattr(error, "validation_metadata", metadata)
        record_structured_output_metadata(metadata)
        raise error
    return parsed.model_dump()


def _phase4_rag_assessment_validation_metadata_from_failure(
    failure: Any,
    *,
    fallback_reason: str,
    response_text: str,
    request: AssessmentRequest,
    finish_reason: str | None,
    validation_phase: str = "primary",
) -> dict[str, Any]:
    field_paths: list[str] = []
    error_types: list[str] = []
    issues = getattr(failure, "issues", ()) if failure is not None else ()
    for issue in issues or ():
        path = getattr(issue, "field_path", ())
        field_paths.append(_field_path_to_string(path))
        error_types.append(str(getattr(issue, "error_type", "") or "validation_error"))
    classification = str(getattr(failure, "classification", "") or "")
    if not error_types:
        error_types = [
            "empty_assistant_content"
            if not response_text.strip()
            else classification
            or "schema_validation_error"
        ]
    error_count = int(getattr(failure, "error_count", 0) or len(field_paths) or 1)
    metadata = _phase4_rag_assessment_validation_metadata(
        fallback_reason=fallback_reason,
        field_paths=field_paths,
        error_types=error_types,
        error_count=error_count,
        response_text=response_text,
        request=request,
        finish_reason=finish_reason,
        validation_phase=validation_phase,
    )
    return metadata


def _phase4_rag_assessment_validation_metadata(
    *,
    fallback_reason: str,
    field_paths: list[str],
    error_types: list[str],
    response_text: str,
    request: AssessmentRequest,
    finish_reason: str | None,
    error_count: int | None = None,
    validation_status: str = "failed",
    validation_phase: str = "primary",
) -> dict[str, Any]:
    phase = validation_phase if validation_phase in {"primary", "repair"} else "primary"
    record = _phase4_rag_assessment_validation_record(
        fallback_reason=fallback_reason,
        field_paths=field_paths,
        error_types=error_types,
        response_text=response_text,
        request=request,
        finish_reason=finish_reason,
        error_count=error_count,
        validation_status=validation_status,
        validation_phase=phase,
    )
    metadata = {
        "contract_version": PHASE4_RAG_ASSESSMENT_VALIDATION_CONTRACT_VERSION,
        **record,
        "primary": record if phase == "primary" else None,
        "repair": record if phase == "repair" else None,
    }
    return metadata


def _phase4_rag_assessment_validation_record(
    *,
    fallback_reason: str,
    field_paths: list[str],
    error_types: list[str],
    response_text: str,
    request: AssessmentRequest,
    finish_reason: str | None,
    error_count: int | None,
    validation_status: str,
    validation_phase: str,
) -> dict[str, Any]:
    bounded_paths = _bounded_assessment_field_paths(field_paths)
    safe_codes = [
        _assessment_safe_error_code(error_type, field_paths=bounded_paths)
        for error_type in error_types[:20]
        if str(error_type or "").strip()
    ]
    if not safe_codes and validation_status != "passed":
        safe_codes = [
            "empty_assistant_content"
            if not response_text.strip()
            else "schema_validation_error"
        ]
    error_code_counts: dict[str, int] = {}
    for error_code in safe_codes:
        error_code_counts[error_code] = error_code_counts.get(error_code, 0) + 1
    response_bytes = response_text.encode("utf-8")
    record: dict[str, Any] = {
        "validation_phase": validation_phase,
        "validation_status": validation_status,
        "fallback_reason": _safe_assessment_fallback_reason(fallback_reason),
        "error_count": _safe_nonnegative_int(
            error_count if error_count is not None else len(safe_codes)
        ),
        # Keep the legacy key for readers that have not moved to error_codes yet;
        # both keys are now a fixed allow-list rather than provider/Pydantic text.
        "error_codes": error_code_counts,
        "error_types": error_code_counts,
        "field_paths": bounded_paths,
        "constraints": _phase4_rag_assessment_constraints(
            bounded_paths,
            error_codes=tuple(error_code_counts),
        ),
        "generation_unit_id": _phase4_rag_assessment_generation_unit_id(request),
        "finish_reason": _safe_assessment_finish_reason(finish_reason),
        "assistant_content_bytes": len(response_bytes),
        "assistant_content_sha256": hashlib.sha256(response_bytes).hexdigest(),
    }
    if not response_text.strip():
        record["empty_assistant_content"] = True
    return record


def _phase4_rag_merge_assessment_validation_metadata(
    *,
    primary: Mapping[str, Any],
    repair: Mapping[str, Any],
) -> dict[str, Any]:
    primary_record = _phase4_rag_assessment_validation_record_from_metadata(
        primary,
        phase="primary",
    )
    repair_record = _phase4_rag_assessment_validation_record_from_metadata(
        repair,
        phase="repair",
    )
    active = repair_record or primary_record or {}
    merged = {
        "contract_version": PHASE4_RAG_ASSESSMENT_VALIDATION_CONTRACT_VERSION,
        **active,
        "primary": primary_record or None,
        "repair": repair_record or None,
    }
    for key, value in primary.items():
        if key.startswith("repair_"):
            merged[key] = value
    return merged


def _phase4_rag_assessment_validation_record_from_metadata(
    metadata: Mapping[str, Any],
    *,
    phase: str,
) -> dict[str, Any]:
    candidate = metadata.get(phase)
    if isinstance(candidate, Mapping):
        return dict(candidate)
    if metadata.get("validation_phase") == phase:
        return {
            key: value
            for key, value in metadata.items()
            if key
            in {
                "validation_phase",
                "validation_status",
                "fallback_reason",
                "error_count",
                "error_codes",
                "error_types",
                "field_paths",
                "constraints",
                "generation_unit_id",
                "finish_reason",
                "assistant_content_bytes",
                "assistant_content_sha256",
                "empty_assistant_content",
            }
        }
    return {}


def _bounded_assessment_field_paths(field_paths: list[str]) -> list[str]:
    result: list[str] = []
    for field_path in field_paths:
        sanitized = _sanitize_assessment_field_path(field_path)
        if sanitized and sanitized not in result:
            result.append(sanitized)
        if len(result) >= 20:
            break
    return result


def _sanitize_assessment_field_path(field_path: Any) -> str:
    if isinstance(field_path, tuple | list):
        raw_parts = list(field_path)
    else:
        raw_parts = str(field_path or "").split(".")
    safe_parts: list[str] = []
    for part in raw_parts:
        if isinstance(part, int) or (
            isinstance(part, str) and part.strip().isdigit()
        ):
            index = int(part)
            # Collection positions are bounded schema coordinates, not provider
            # content.  Retaining a small exact index makes a repair actionable
            # without persisting the rejected field value.
            safe_parts.append(str(index) if 0 <= index <= 99 else "*")
            continue
        text = str(part or "").strip()
        if text == "$":
            safe_parts.append(text)
        elif re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,79}", text):
            safe_parts.append(text)
        elif text:
            # A provider-controlled key or index is diagnostics-only data, not a
            # user-facing field name.  Keep its shape while removing its value.
            safe_parts.append("*")
    return ".".join(safe_parts[:12])


def _assessment_safe_error_code(value: Any, *, field_paths: list[str]) -> str:
    normalized = str(value or "").strip().lower()
    if normalized in _PHASE4_RAG_ASSESSMENT_SAFE_ERROR_CODES:
        return normalized
    if "empty" in normalized or "no content" in normalized:
        return "empty_assistant_content"
    if "json" in normalized:
        return "invalid_json"
    if "forbidden" in normalized:
        return "forbidden_field"
    if "learner segment" in normalized or "learner_segment" in normalized:
        return "learner_segment_mismatch"
    if "reference answer" in normalized:
        return "reference_answer_missing"
    if "too_long" in normalized or "too_short" in normalized or "length" in normalized:
        return "string_length"
    if "range" in normalized or "greater_than" in normalized or "less_than" in normalized:
        return "value_range"
    if "missing" in normalized or "required" in normalized:
        return "missing_required_field"
    if (
        "exactly" in normalized
        or "at least" in normalized
        or "list_empty" in normalized
        or "count" in normalized
        or any(path in {"quiz_questions", "short_answer_questions", "practice_tasks"} for path in field_paths)
    ):
        return "count_mismatch"
    if "type" in normalized or "must be an object" in normalized or "must be a list" in normalized:
        return "type_mismatch"
    if "repair" in normalized and "dispatch" in normalized:
        return "repair_dispatch_failed"
    return "schema_validation_error"


def _assessment_error_field_paths(error: BaseException) -> list[str]:
    metadata = getattr(error, "validation_metadata", None)
    if isinstance(metadata, Mapping):
        paths = metadata.get("field_paths")
        if isinstance(paths, list):
            return [str(path) for path in paths]
    safe_paths = getattr(error, "safe_field_paths", None)
    if isinstance(safe_paths, list):
        return [str(path) for path in safe_paths]
    message = str(error).lower()
    if "learner segment" in message:
        return ["learner_segment"]
    if "forbidden field" in message:
        return ["*"]
    if "quiz questions" in message or "quiz_questions" in message:
        return ["quiz_questions"]
    if "short answer" in message or "short_answer" in message:
        return ["short_answer_questions"]
    if "practice task" in message or "practice_tasks" in message:
        return ["practice_tasks"]
    if "reference answer" in message:
        return ["short_answer_questions.*.reference_answer"]
    if "option" in message:
        return ["quiz_questions.*.options"]
    if "json" in message or "object" in message:
        return ["$"]
    return []


def _assessment_error_types(error: BaseException) -> list[str]:
    metadata = getattr(error, "validation_metadata", None)
    if isinstance(metadata, Mapping):
        codes = metadata.get("error_codes") or metadata.get("error_types")
        if isinstance(codes, Mapping):
            return [str(code) for code in codes]
    safe_error_code = getattr(error, "safe_error_code", None)
    if safe_error_code in _PHASE4_RAG_ASSESSMENT_SAFE_ERROR_CODES:
        return [str(safe_error_code)]
    return [_assessment_safe_error_code(
        error.__class__.__name__ + " " + str(error),
        field_paths=_assessment_error_field_paths(error),
    )]


def _phase4_rag_assessment_constraints(
    field_paths: list[str],
    *,
    error_codes: tuple[str, ...],
) -> list[dict[str, Any]]:
    constraints: list[dict[str, Any]] = []
    for path in field_paths:
        constraint: dict[str, Any] = {"field_path": path}
        if path == "$":
            constraint["expected_type"] = "object"
        elif path == "quiz_questions":
            constraint.update({"expected_type": "list", "expected_count": 3})
        elif path == "short_answer_questions":
            constraint.update({"expected_type": "list", "expected_count": 1})
        elif path == "practice_tasks":
            constraint.update({"expected_type": "list", "expected_count": 1})
        elif path.endswith(".options"):
            constraint.update({"expected_type": "list", "min_items": 2})
        elif path.endswith(".steps"):
            constraint.update({"expected_type": "list", "min_items": 3})
        elif path.endswith(".reference_answer"):
            constraint.update({"expected_type": "string", "min_length": 1})
        elif path.endswith(".question") or path.endswith(".title"):
            constraint.update({"expected_type": "string", "min_length": 1})
        elif "type_mismatch" in error_codes:
            constraint["expected_type"] = "schema_value"
        elif "string_length" in error_codes:
            constraint.update({"expected_type": "string", "min_length": 1})
        else:
            constraint["expected_type"] = "schema_value"
        constraints.append(constraint)
    return constraints[:20]


def _safe_assessment_fallback_reason(value: Any) -> str:
    candidate = str(value or "").strip()
    allowed = {
        "llm_empty_response",
        "llm_invalid_json",
        "schema_validation_failed",
        "llm_timeout",
        "llm_unavailable",
        "provider_disabled",
        "unknown_error",
    }
    return candidate if candidate in allowed else "schema_validation_failed"


def _safe_assessment_finish_reason(value: Any) -> str:
    candidate = str(value or "").strip().lower()
    return candidate if candidate in {"", "stop", "length", "max_tokens", "content_filter"} else "unknown"


def _safe_assessment_failure_code(error: BaseException) -> str:
    return _safe_assessment_fallback_reason(fallback_reason_from_exception(error))


def _assessment_safe_log_context(metadata: Mapping[str, Any] | None) -> dict[str, Any]:
    active = metadata if isinstance(metadata, Mapping) else {}
    codes = active.get("error_codes")
    paths = active.get("field_paths")
    return {
        "agent_name": "assessment_agent",
        "validation_contract": PHASE4_RAG_ASSESSMENT_VALIDATION_CONTRACT_VERSION,
        "validation_phase": active.get("validation_phase")
        if active.get("validation_phase") in {"primary", "repair"}
        else "primary",
        "validation_status": active.get("validation_status")
        if active.get("validation_status") in {"failed", "passed"}
        else "failed",
        "error_codes": dict(codes) if isinstance(codes, Mapping) else {},
        "field_paths": list(paths)[:20] if isinstance(paths, list) else [],
        "assistant_content_bytes": _safe_nonnegative_int(
            active.get("assistant_content_bytes")
        ),
        "assistant_content_sha256": str(active.get("assistant_content_sha256") or "")
        if re.fullmatch(r"[0-9a-f]{64}", str(active.get("assistant_content_sha256") or ""))
        else "",
    }


def _assessment_safe_repair_summary(
    metadata: Mapping[str, Any] | None,
    *,
    fallback_error: BaseException,
) -> str:
    if isinstance(metadata, Mapping):
        codes = metadata.get("error_codes")
        paths = metadata.get("field_paths")
        code_names = ",".join(str(code) for code in codes) if isinstance(codes, Mapping) else ""
        path_names = ",".join(str(path) for path in paths[:6]) if isinstance(paths, list) else ""
        if code_names or path_names:
            return f"contract_errors={code_names or 'schema_validation_error'}; fields={path_names or '$'}"
    return f"contract_errors={_safe_assessment_failure_code(fallback_error)}"


def _assessment_repair_response_for_prompt(value: Any) -> str:
    # This string is intentionally transient: it is passed once to the repair
    # model and is never returned, logged, attached to an exception, or stored.
    return _redact_privacy_canaries(str(value or ""))[:8000]


def _safe_nonnegative_int(value: Any) -> int:
    try:
        return min(20, max(0, int(value or 0)))
    except (TypeError, ValueError):
        return 0


def _phase4_rag_update_assessment_repair_metadata(
    metadata: dict[str, Any],
    **updates: Any,
) -> dict[str, Any]:
    allowed = {
        "repair_eligible",
        "repair_requested",
        "repair_budget_authorized",
        "repair_dispatch_attempted",
        "repair_dispatch_observed",
        "repair_response_received",
        "repair_response_valid",
        "repair_applied",
        "repair_invoked",
        "repair_decision_reason",
    }
    merged = dict(metadata)
    for key, value in updates.items():
        if key in allowed:
            merged[key] = value
    return merged


def _field_path_to_string(path: Any) -> str:
    if isinstance(path, tuple):
        return ".".join(str(item) for item in path)
    if isinstance(path, list):
        return ".".join(str(item) for item in path)
    return str(path or "")


def _normalize_phase4_rag_assessment(
    parsed: dict[str, Any],
    *,
    request: AssessmentRequest,
    source: str,
    fallback_used: bool,
    competition_mode: bool = False,
) -> dict[str, Any]:
    _reject_phase4_rag_forbidden_response_keys(parsed)
    parsed = _expand_phase4_rag_target_envelope(parsed, request=request)
    parsed = _canonicalize_assessment_fields(parsed)
    allowed_knowledge_tags = (
        frozenset(_competition_allowed_knowledge_tags(request))
        if competition_mode
        else None
    )
    if allowed_knowledge_tags is not None:
        _validate_competition_assessment_knowledge_tags(
            parsed,
            allowed_knowledge_tags=allowed_knowledge_tags,
        )
    quiz_questions = [
        _normalize_phase4_rag_quiz_question(
            raw_item=item,
            request=request,
            index=index,
            force_contract_dimension=competition_mode,
            allowed_knowledge_tags=allowed_knowledge_tags,
        )
        for index, item in enumerate(
            _phase4_rag_list_items(parsed.get("quiz_questions")),
            start=1,
        )
    ][:3]
    short_answer_questions = [
        _normalize_phase4_rag_short_answer(
            raw_item=item,
            request=request,
            index=index,
            force_contract_dimension=competition_mode,
            allowed_knowledge_tags=allowed_knowledge_tags,
        )
        for index, item in enumerate(
            _phase4_rag_list_items(parsed.get("short_answer_questions")),
            start=1,
        )
    ][:1]
    practice_tasks = [
        _normalize_phase4_rag_practice_task(
            raw_item=item,
            request=request,
            index=index,
            competition_mode=competition_mode,
            allowed_knowledge_tags=allowed_knowledge_tags,
        )
        for index, item in enumerate(
            _phase4_rag_list_items(parsed.get("practice_tasks")),
            start=1,
        )
    ][:1]
    if len(quiz_questions) != 3:
        raise AssessmentError("RAG assessment must include exactly 3 quiz questions")
    if len(short_answer_questions) != 1:
        raise AssessmentError("RAG assessment must include exactly 1 short answer")
    if len(practice_tasks) != 1:
        raise AssessmentError("RAG assessment must include exactly 1 practice task")
    if competition_mode:
        _validate_competition_assessment_item_ids(
            quiz_questions=quiz_questions,
            short_answer_questions=short_answer_questions,
            practice_tasks=practice_tasks,
        )

    item_specs = _phase4_rag_item_specs(
        quiz_questions=quiz_questions,
        short_answer_questions=short_answer_questions,
        practice_tasks=practice_tasks,
    )
    result = {
        "quiz_questions": quiz_questions,
        "short_answer_questions": short_answer_questions,
        "practice_tasks": practice_tasks,
        "reference_answers": _normalize_phase4_rag_reference_answers(
            parsed.get("reference_answers"),
            item_specs=item_specs,
        ),
        "rubrics": _normalize_phase4_rag_rubrics(
            parsed.get("rubrics"),
            item_specs=item_specs,
        ),
        "estimated_minutes": _normalize_estimated_minutes(
            parsed.get("estimated_minutes"),
            quiz_count=len(quiz_questions),
            short_count=len(short_answer_questions),
            practice_minutes=int(practice_tasks[0].get("estimated_minutes") or 35),
        ),
        "difficulty": _phase4_rag_difficulty(
            parsed.get("difficulty"),
            request=request,
        ),
        "confidence": _clamp_confidence(
            parsed.get("confidence"),
            fallback_used=fallback_used,
        ),
        "learner_segment": request.learner_segment,
        "source": source,
        "fallback_used": fallback_used,
    }
    return RagAssessmentAgentResponse.model_validate(result).model_dump()


def _validate_competition_assessment_knowledge_tags(
    parsed: dict[str, Any],
    *,
    allowed_knowledge_tags: frozenset[str],
) -> None:
    for collection_key in (
        "quiz_questions",
        "short_answer_questions",
        "practice_tasks",
    ):
        for index, raw_item in enumerate(
            _phase4_rag_list_items(parsed.get(collection_key))
        ):
            field_path = f"{collection_key}.{index}.knowledge_tags"
            raw_tags = raw_item.get("knowledge_tags")
            if not isinstance(raw_tags, list) or not raw_tags:
                raise _competition_assessment_contract_error(
                    message="competition assessment item knowledge_tags are required",
                    error_code="competition_knowledge_tags_missing",
                    field_path=field_path,
                )
            for raw_tag in raw_tags:
                if not isinstance(raw_tag, str) or not raw_tag.strip():
                    raise _competition_assessment_contract_error(
                        message="competition assessment item knowledge_tags are required",
                        error_code="competition_knowledge_tags_missing",
                        field_path=field_path,
                    )
                if raw_tag != raw_tag.strip() or raw_tag not in allowed_knowledge_tags:
                    raise _competition_assessment_contract_error(
                        message=(
                            "competition assessment item knowledge_tags exceed allowed scope"
                        ),
                        error_code="competition_knowledge_tags_out_of_scope",
                        field_path=field_path,
                    )


def _validate_competition_assessment_item_ids(
    *,
    quiz_questions: list[dict[str, Any]],
    short_answer_questions: list[dict[str, Any]],
    practice_tasks: list[dict[str, Any]],
) -> None:
    seen_ids: set[str] = set()
    collections = (
        ("quiz_questions", quiz_questions, "question_id"),
        ("short_answer_questions", short_answer_questions, "question_id"),
        ("practice_tasks", practice_tasks, "task_id"),
    )
    for collection_key, items, id_key in collections:
        for index, item in enumerate(items):
            item_id = str(item.get(id_key) or "")
            if item_id in seen_ids:
                raise _competition_assessment_contract_error(
                    message="competition assessment item ids must be unique",
                    error_code="competition_item_id_duplicate",
                    field_path=f"{collection_key}.{index}.{id_key}",
                )
            seen_ids.add(item_id)


def _competition_assessment_contract_error(
    *,
    message: str,
    error_code: str,
    field_path: str,
) -> AssessmentError:
    error = AssessmentError(message)
    error.safe_error_code = error_code
    error.safe_field_paths = [field_path]
    return error


def _expand_phase4_rag_target_envelope(
    parsed: dict[str, Any],
    *,
    request: AssessmentRequest,
) -> dict[str, Any]:
    unit_id = _phase4_rag_assessment_generation_unit_id(request)
    if (
        unit_id not in PHASE4_RAG_ASSESSMENT_DIMENSIONS
        and unit_id != "phase4.practice.guide.01.v1"
    ):
        return parsed
    if any(
        key in parsed
        for key in ("quiz_questions", "short_answer_questions", "practice_tasks")
    ):
        return parsed

    raw_item = _phase4_rag_target_envelope_item(parsed)
    if not raw_item:
        return parsed

    skeleton = generate_assessment_by_rules(request)
    skeleton.pop("fallback_reason", None)
    skeleton.pop("error_message", None)
    skeleton["difficulty"] = parsed.get("difficulty") or skeleton.get("difficulty")
    skeleton["confidence"] = parsed.get("confidence") or skeleton.get("confidence")

    if unit_id == "phase4.practice.guide.01.v1":
        target_item = _normalize_phase4_rag_practice_task(
            raw_item=raw_item,
            request=request,
            index=1,
        )
        skeleton["practice_tasks"] = [target_item]
        item_id = str(target_item["task_id"])
        item_type = "practice_task"
    else:
        dimension = PHASE4_RAG_ASSESSMENT_DIMENSIONS[unit_id]
        if dimension == "effect_evaluation":
            target_item = _normalize_phase4_rag_short_answer(
                raw_item=raw_item,
                request=request,
                index=1,
            )
            skeleton["short_answer_questions"] = [target_item]
            item_id = str(target_item["question_id"])
            item_type = "short_answer"
        else:
            quiz_index = PHASE4_RAG_ASSESSMENT_DIMENSION_ORDER.index(dimension) + 1
            target_item = _normalize_phase4_rag_quiz_question(
                raw_item=raw_item,
                request=request,
                index=quiz_index,
            )
            quiz_questions = list(skeleton.get("quiz_questions") or [])
            if len(quiz_questions) < 3:
                return parsed
            quiz_questions[quiz_index - 1] = target_item
            skeleton["quiz_questions"] = quiz_questions
            item_id = str(target_item["question_id"])
            item_type = "quiz"

    skeleton["reference_answers"] = [
        _phase4_rag_target_reference_answer(
            parsed.get("reference_answer"),
            item_id=item_id,
            item_type=item_type,
            default_answer=(
                target_item.get("reference_answer")
                or target_item.get("answer")
                or target_item.get("expected_capability")
                or ""
            ),
        )
    ]
    skeleton["rubrics"] = [
        _phase4_rag_target_rubric(
            parsed.get("rubric"),
            item_id=item_id,
            item_type=item_type,
            default_criterion=target_item.get("expected_capability") or "",
            default_score=int(target_item.get("score") or 10),
        )
    ]
    return skeleton


def _phase4_rag_target_envelope_item(parsed: dict[str, Any]) -> dict[str, Any]:
    for key in (
        "item",
        "target_item",
        "question",
        "quiz_question",
        "short_answer_question",
        "practice_task",
    ):
        value = parsed.get(key)
        if isinstance(value, dict):
            return dict(value)
    return {}


def _phase4_rag_target_reference_answer(
    value: Any,
    *,
    item_id: str,
    item_type: str,
    default_answer: str,
) -> dict[str, Any]:
    if isinstance(value, dict):
        raw = dict(value)
    else:
        raw = {"answer": value}
    raw["item_id"] = item_id
    raw["item_type"] = item_type
    raw.setdefault("answer", default_answer)
    return raw


def _phase4_rag_target_rubric(
    value: Any,
    *,
    item_id: str,
    item_type: str,
    default_criterion: str,
    default_score: int,
) -> dict[str, Any]:
    if isinstance(value, dict):
        raw = dict(value)
    else:
        raw = {"criterion": value}
    raw["item_id"] = item_id
    raw["item_type"] = item_type
    raw.setdefault(
        "criteria",
        [{"criterion": default_criterion, "points": default_score}],
    )
    raw.setdefault("total_score", default_score)
    return raw


def _reject_phase4_rag_forbidden_response_keys(value: Any) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            normalized = str(key).strip().lower()
            if normalized in PHASE4_RAG_FORBIDDEN_RESPONSE_KEYS:
                raise AssessmentError(
                    f"RAG assessment output contains forbidden field: {key}"
                )
            _reject_phase4_rag_forbidden_response_keys(item)
    elif isinstance(value, list):
        for item in value:
            _reject_phase4_rag_forbidden_response_keys(item)


def _phase4_rag_list_items(value: Any) -> list[dict[str, Any]]:
    if isinstance(value, dict):
        return [dict(value)]
    if not isinstance(value, list):
        return []
    return [dict(item) for item in value if isinstance(item, dict)]


def _normalize_phase4_rag_quiz_question(
    *,
    raw_item: dict[str, Any],
    request: AssessmentRequest,
    index: int,
    force_contract_dimension: bool = False,
    allowed_knowledge_tags: frozenset[str] | None = None,
) -> dict[str, Any]:
    default_dimension = PHASE4_RAG_ASSESSMENT_DIMENSION_ORDER[
        min(index - 1, 2)
    ]
    dimension = (
        default_dimension
        if force_contract_dimension
        else _phase4_rag_dimension(
            raw_item.get("assessment_dimension"),
            default=default_dimension,
        )
    )
    options = _normalize_options(
        raw_item.get("options")
        or raw_item.get("choices")
        or raw_item.get("选项")
    )
    options = _phase4_rag_compact_options(options)
    answer = (
        _limit_text(
            raw_item.get("answer")
            or raw_item.get("correct_answer")
            or raw_item.get("correct_option")
            or raw_item.get("correct"),
            120,
        )
        or options[0].label
    )
    if not _answer_matches_options(answer, options):
        answer = options[0].label
    return RagQuizQuestion(
        question_id=_phase4_rag_id(raw_item.get("question_id"), f"q{index}"),
        question=(
            _limit_text(
                raw_item.get("question")
                or raw_item.get("title")
                or raw_item.get("stem")
                or raw_item.get("题目"),
                46,
            )
            or f"请选择最符合{_limit_text(request.chapter_goal, 24) or '本章目标'}的说法。"
        ),
        options=[RagAssessmentOption.model_validate(item.model_dump()) for item in options],
        answer=answer,
        explanation=(
            _limit_text(raw_item.get("explanation") or raw_item.get("rationale"), 52)
            or "该选项最能对应章节目标和关键知识点。"
        ),
        related_knowledge_points=_phase4_rag_related_points(
            raw_item,
            request=request,
            dimension=dimension,
            index=index,
        ),
        related_chapter_goal=(
            _limit_text(raw_item.get("related_chapter_goal"), 80)
            or _limit_text(request.chapter_goal, 80)
        ),
        difficulty=_phase4_rag_difficulty(raw_item.get("difficulty"), request=request),
        score=_normalize_score(raw_item.get("score"), default=10),
        assessment_dimension=dimension,
        knowledge_tags=_phase4_rag_knowledge_tags(
            raw_item.get("knowledge_tags") or raw_item.get("related_knowledge_points"),
            request=request,
            dimension=dimension,
            allowed_knowledge_tags=allowed_knowledge_tags,
        ),
        learner_segment=request.learner_segment,
        expected_capability=(
            _limit_text(raw_item.get("expected_capability"), 56)
            or "能识别题目对应的 RAG 概念、流程或配置判断依据"
        ),
    ).model_dump()


def _normalize_phase4_rag_short_answer(
    *,
    raw_item: dict[str, Any],
    request: AssessmentRequest,
    index: int,
    force_contract_dimension: bool = False,
    allowed_knowledge_tags: frozenset[str] | None = None,
) -> dict[str, Any]:
    dimension = (
        "effect_evaluation"
        if force_contract_dimension
        else _phase4_rag_dimension(
            raw_item.get("assessment_dimension"),
            default="effect_evaluation",
        )
    )
    reference_answer = _phase4_rag_reference_answer_from_raw(
        raw_item,
        prompt=raw_item.get("question") or raw_item.get("prompt"),
    )
    return RagShortAnswerQuestion(
        question_id=_phase4_rag_id(raw_item.get("question_id"), f"sa{index}"),
        question=(
            _limit_text(raw_item.get("question") or raw_item.get("prompt"), 46)
            or "请说明如何评估 RAG 结果质量。"
        ),
        reference_answer=reference_answer,
        explanation=(
            _limit_text(raw_item.get("explanation") or raw_item.get("rationale"), 70)
            or reference_answer
        ),
        related_knowledge_points=_phase4_rag_related_points(
            raw_item,
            request=request,
            dimension=dimension,
            index=index,
        ),
        related_chapter_goal=(
            _limit_text(raw_item.get("related_chapter_goal"), 80)
            or _limit_text(request.chapter_goal, 80)
        ),
        difficulty=_phase4_rag_difficulty(raw_item.get("difficulty"), request=request),
        score=_normalize_score(raw_item.get("score"), default=20),
        assessment_dimension=dimension,
        knowledge_tags=_phase4_rag_knowledge_tags(
            raw_item.get("knowledge_tags") or raw_item.get("related_knowledge_points"),
            request=request,
            dimension=dimension,
            allowed_knowledge_tags=allowed_knowledge_tags,
        ),
        learner_segment=request.learner_segment,
        expected_capability=(
            _limit_text(raw_item.get("expected_capability"), 56)
            or "能解释 RAG 效果评估方式并提出改进判断"
        ),
    ).model_dump()


def _phase4_rag_reference_answer_from_raw(
    raw_item: dict[str, Any],
    *,
    prompt: Any,
) -> str:
    candidates = (
        raw_item.get("reference_answer"),
        raw_item.get("expected_answer"),
        raw_item.get("answer_explanation"),
        _phase4_rag_expected_points_answer(raw_item.get("expected_points")),
        raw_item.get("answer"),
        raw_item.get("correct_answer"),
    )
    for candidate in candidates:
        answer = _phase4_rag_valid_reference_answer(candidate, prompt=prompt)
        if answer is not None:
            return answer
    raise AssessmentError("short answer has no supported reference answer source")


def _phase4_rag_expected_points_answer(value: Any) -> str | None:
    if isinstance(value, str):
        return value
    if not isinstance(value, list):
        return None
    points: list[str] = []
    for item in value:
        if isinstance(item, str):
            text = item.strip()
        elif isinstance(item, dict):
            text = str(
                item.get("point")
                or item.get("text")
                or item.get("description")
                or item.get("expected_point")
                or ""
            ).strip()
        else:
            continue
        text = " ".join(text.split())
        if text and not _phase4_rag_is_reference_answer_placeholder(text):
            points.append(text)
    return "；".join(points) if points else None


def _phase4_rag_valid_reference_answer(value: Any, *, prompt: Any) -> str | None:
    text = _phase4_rag_bounded_answer_text(value, prompt=prompt)
    if (
        text is None
        or len(text) < PHASE4_RAG_PACKAGE_REFERENCE_ANSWER_MIN_LENGTH
    ):
        return None
    return text


def _phase4_rag_bounded_answer_text(value: Any, *, prompt: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = " ".join(value.strip().split())[:70]
    if not text:
        return None
    normalized = text.casefold().strip(" .。:：;；")
    if _phase4_rag_is_reference_answer_placeholder(normalized):
        return None
    prompt_text = " ".join(str(prompt or "").strip().split()).casefold()
    if prompt_text and normalized == prompt_text.strip(" .。:：;；"):
        return None
    return text


def _phase4_rag_is_reference_answer_placeholder(value: str) -> bool:
    normalized = " ".join(value.strip().split()).casefold()
    normalized = normalized.strip(" .。:：;；")
    if normalized in PHASE4_RAG_REFERENCE_ANSWER_PLACEHOLDERS:
        return True
    remainder = normalized
    for placeholder in sorted(
        PHASE4_RAG_REFERENCE_ANSWER_PLACEHOLDERS,
        key=len,
        reverse=True,
    ):
        remainder = remainder.replace(placeholder, "")
    return not re.sub(r"[\W_]+", "", remainder, flags=re.UNICODE)


def _normalize_phase4_rag_practice_task(
    *,
    raw_item: dict[str, Any],
    request: AssessmentRequest,
    index: int,
    competition_mode: bool = False,
    allowed_knowledge_tags: frozenset[str] | None = None,
) -> dict[str, Any]:
    dimension = _phase4_rag_dimension(
        raw_item.get("assessment_dimension"),
        default="implementation_configuration",
    )
    steps = _phase4_rag_short_string_list(
        raw_item.get("steps"),
        max_items=3,
        max_length=28,
    )
    if competition_mode:
        steps = [
            _phase4_rag_competition_minimum_text(
                value,
                min_length=10,
                prefix="按要求执行并记录：",
            )
            for value in steps
        ]
    if len(steps) < 3:
        steps = [
            "整理输入文档和切片方式",
            "配置检索与提示词组装流程",
            "运行问答并记录引用与评估结果",
        ]
    expected_observations = _phase4_rag_string_list(
        raw_item.get("expected_observations"),
        max_items=3,
    )
    expected_observations = [
        value[:28]
        for value in expected_observations
        if value
    ][:3]
    if competition_mode:
        expected_observations = [
            _phase4_rag_competition_minimum_text(
                value,
                min_length=8,
                prefix="可检查的结果为：",
            )
            for value in expected_observations
        ]
    if len(expected_observations) != len(steps):
        expected_observations = [
            f"步骤{step_index}有可检查记录"
            for step_index, _ in enumerate(steps, start=1)
        ]
    validation_criteria = _phase4_rag_string_list(
        raw_item.get("validation_criteria")
        or raw_item.get("validation_criterion")
        or raw_item.get("acceptance_criteria"),
        max_items=1,
    ) or ["能提交可复查的 RAG 配置、运行结果和引用检查记录"]
    validation_criteria = [item[:28] for item in validation_criteria][:1]
    reference_answer = (
        _limit_text(raw_item.get("reference_answer"), 70)
        or _limit_text(raw_item.get("answer"), 70)
        or "；".join(validation_criteria)
    )
    return RagPracticeTask(
        task_id=_phase4_rag_id(raw_item.get("task_id"), f"pt{index}"),
        title=(
            _limit_text(raw_item.get("title") or raw_item.get("name"), 28)
            or "完成 RAG 最小实践任务"
        ),
        description=(
            _limit_text(raw_item.get("description") or raw_item.get("task_goal"), 70)
            or "围绕本章目标完成一个可检查的 RAG 实践任务。"
        ),
        steps=steps,
        expected_observations=expected_observations,
        deliverables=(
            _phase4_rag_short_string_list(
                raw_item.get("deliverables"),
                max_items=1,
                max_length=28,
            )
            or ["RAG 配置记录"]
        ),
        reference_answer=reference_answer,
        related_knowledge_points=_phase4_rag_related_points(
            raw_item,
            request=request,
            dimension=dimension,
            index=index,
            max_items=6,
        ),
        related_chapter_goal=(
            _limit_text(raw_item.get("related_chapter_goal"), 80)
            or _limit_text(request.chapter_goal, 80)
        ),
        estimated_minutes=_normalize_int(raw_item.get("estimated_minutes"), default=45),
        difficulty=_phase4_rag_difficulty(raw_item.get("difficulty"), request=request),
        score=_normalize_score(raw_item.get("score"), default=40),
        prerequisites=(
            _phase4_rag_short_string_list(
                raw_item.get("prerequisites"),
                max_items=1,
                max_length=28,
            )
            or ["已理解本章 RAG 关键流程"]
        ),
        validation_criteria=validation_criteria,
        common_errors=_phase4_rag_common_errors(raw_item.get("common_errors")),
        troubleshooting=_phase4_rag_troubleshooting(raw_item.get("troubleshooting")),
        assessment_dimension=dimension,
        knowledge_tags=_phase4_rag_knowledge_tags(
            raw_item.get("knowledge_tags") or raw_item.get("related_knowledge_points"),
            request=request,
            dimension="practice_task",
            allowed_knowledge_tags=allowed_knowledge_tags,
        ),
        learner_segment=request.learner_segment,
        expected_capability=(
            _limit_text(raw_item.get("expected_capability"), 56)
            or "能按步骤完成 RAG 最小实践并用引用和评估结果验证输出"
        ),
    ).model_dump()


def _phase4_rag_competition_minimum_text(
    value: str,
    *,
    min_length: int,
    prefix: str,
) -> str:
    text = value.strip()
    if len(text) >= min_length:
        return text
    return f"{prefix}{text}"[:28]


def _phase4_rag_item_specs(
    *,
    quiz_questions: list[dict[str, Any]],
    short_answer_questions: list[dict[str, Any]],
    practice_tasks: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    specs: list[dict[str, Any]] = []
    for item in quiz_questions:
        specs.append(
            {
                "item_id": item["question_id"],
                "item_type": "quiz",
                "answer": item["answer"],
                "score": item["score"],
                "criterion": item["expected_capability"],
            }
        )
    for item in short_answer_questions:
        specs.append(
            {
                "item_id": item["question_id"],
                "item_type": "short_answer",
                "answer": item["reference_answer"],
                "score": item["score"],
                "criterion": item["expected_capability"],
            }
        )
    for item in practice_tasks:
        specs.append(
            {
                "item_id": item["task_id"],
                "item_type": "practice_task",
                "answer": item["reference_answer"],
                "score": item["score"],
                "criterion": item["expected_capability"],
            }
        )
    return specs


def _normalize_phase4_rag_reference_answers(
    value: Any,
    *,
    item_specs: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    raw_items = _phase4_rag_companion_items(value)
    answers: list[dict[str, Any]] = []
    for index, spec in enumerate(item_specs):
        raw_item = _phase4_rag_matching_companion(raw_items, spec, index)
        companion_answer = _phase4_rag_companion_text(
            raw_item,
            keys=("answer", "reference_answer", "sample_answer", "value"),
        )
        if (
            spec["item_type"] == "short_answer"
            and (
                companion_answer is None
                or len(companion_answer.strip())
                < PHASE4_RAG_PACKAGE_REFERENCE_ANSWER_MIN_LENGTH
            )
        ):
            answer = str(spec["answer"])
        else:
            answer = companion_answer or str(spec["answer"])
        answer = _limit_text(answer, 52) or str(spec["answer"])[:52]
        answers.append(
            RagReferenceAnswer(
                item_id=str(spec["item_id"]),
                item_type=spec["item_type"],
                answer=answer,
            ).model_dump()
        )
    return answers


def _normalize_phase4_rag_rubrics(
    value: Any,
    *,
    item_specs: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    raw_items = _phase4_rag_companion_items(value)
    rubrics: list[dict[str, Any]] = []
    for index, spec in enumerate(item_specs):
        raw_item = _phase4_rag_matching_companion(raw_items, spec, index)
        criterion_text = _phase4_rag_companion_text(
            raw_item,
            keys=("criterion", "criteria", "rubric", "description", "value"),
        ) or str(spec["criterion"])
        criterion_text = _limit_text(criterion_text, 52) or str(spec["criterion"])[:52]
        points = _normalize_score(
            raw_item.get("points")
            if isinstance(raw_item, dict)
            else None,
            default=int(spec["score"]),
        )
        max_score = _normalize_score(
            raw_item.get("total_score") or raw_item.get("max_score")
            if isinstance(raw_item, dict)
            else None,
            default=points,
        )
        rubrics.append(
            RagRubric(
                item_id=str(spec["item_id"]),
                item_type=spec["item_type"],
                criteria=[
                    RagRubricCriterion(
                        criterion=criterion_text,
                        points=min(points, max_score),
                    )
                ],
                total_score=max_score,
            ).model_dump()
        )
    return rubrics


def _phase4_rag_companion_items(value: Any) -> list[Any]:
    if isinstance(value, dict):
        return [{"item_id": key, "value": item} for key, item in value.items()]
    if isinstance(value, list):
        return value
    return []


def _phase4_rag_matching_companion(
    raw_items: list[Any],
    spec: dict[str, Any],
    index: int,
) -> Any:
    expected_id = str(spec["item_id"])
    for item in raw_items:
        if not isinstance(item, dict):
            continue
        raw_id = _limit_text(
            item.get("item_id") or item.get("question_id") or item.get("task_id"),
            64,
        )
        if raw_id == expected_id:
            return item
    return raw_items[index] if index < len(raw_items) else {}


def _phase4_rag_companion_text(value: Any, *, keys: tuple[str, ...]) -> str | None:
    if isinstance(value, str):
        return _limit_text(value, 1200)
    if not isinstance(value, dict):
        return None
    for key in keys:
        item = value.get(key)
        if isinstance(item, list):
            parts = [
                _limit_text(part.get("criterion") if isinstance(part, dict) else part, 240)
                for part in item
            ]
            text = "；".join(part for part in parts if part)
            if text:
                return text[:1200]
        elif isinstance(item, dict):
            text = _limit_text(item.get("criterion") or item.get("text"), 1200)
            if text:
                return text
        else:
            text = _limit_text(item, 1200)
            if text:
                return text
    return None


def _phase4_rag_id(value: Any, default: str) -> str:
    return _limit_text(value, 64) or default


def _phase4_rag_dimension(value: Any, *, default: str) -> str:
    text = _normalize_text(value)
    if text in PHASE4_RAG_ASSESSMENT_DIMENSION_ORDER:
        return text
    return default


def _phase4_rag_difficulty(value: Any, *, request: AssessmentRequest) -> str:
    text = (_normalize_text(value) or "").strip().lower()
    if text in PHASE4_RAG_DIFFICULTY_ALIASES:
        return PHASE4_RAG_DIFFICULTY_ALIASES[text]
    request_text = (_normalize_text(request.difficulty) or "").strip().lower()
    return PHASE4_RAG_DIFFICULTY_ALIASES.get(request_text, "intermediate")


def _phase4_rag_related_points(
    raw_item: dict[str, Any],
    *,
    request: AssessmentRequest,
    dimension: str,
    index: int,
    max_items: int = 5,
) -> list[str]:
    points = _related_points(raw_item, request=request, index=index)
    if points:
        return [
            limited
            for item in points
            if (limited := _limit_text(item, 32))
        ][:max_items]
    return list(PHASE4_RAG_DEFAULT_TAGS_BY_DIMENSION.get(dimension, ("rag_overview",)))[:max_items]


def _phase4_rag_knowledge_tags(
    value: Any,
    *,
    request: AssessmentRequest,
    dimension: str,
    allowed_knowledge_tags: frozenset[str] | None = None,
) -> list[str]:
    tags: list[str] = []
    for raw in _phase4_rag_string_list(value, max_items=12):
        tag = _phase4_rag_tag(raw)
        if tag and tag not in tags:
            tags.append(tag)
    if allowed_knowledge_tags is not None:
        if not tags:
            raise AssessmentError(
                "competition assessment item knowledge_tags are required"
            )
        if any(tag not in allowed_knowledge_tags for tag in tags):
            raise AssessmentError(
                "competition assessment item knowledge_tags exceed allowed scope"
            )
        return tags[:6]
    for raw in request.key_points:
        tag = _phase4_rag_tag(raw)
        if tag and tag not in tags:
            tags.append(tag)
    defaults = PHASE4_RAG_DEFAULT_TAGS_BY_DIMENSION.get(
        dimension,
        ("rag_overview",),
    )
    for tag in defaults:
        if tag not in tags:
            tags.append(tag)
    return tags[:6]


def _phase4_rag_tag(value: Any) -> str | None:
    text = (_normalize_text(value) or "").strip().lower()
    if text in COMMON_RAG_TAGS:
        return text
    for tag, aliases in PHASE4_RAG_TAG_ALIASES.items():
        if any(alias in text for alias in aliases):
            return tag
    return None


def _phase4_rag_string_list(value: Any, *, max_items: int) -> list[str]:
    if isinstance(value, dict):
        candidates = [
            value.get(key)
            for key in (
                "items",
                "values",
                "steps",
                "criteria",
                "text",
                "value",
                "description",
                "criterion",
            )
            if key in value
        ]
        if candidates:
            return _phase4_rag_string_list(candidates, max_items=max_items)
    if isinstance(value, list):
        values: list[str] = []
        for item in value:
            if isinstance(item, list | tuple | set):
                values.extend(_phase4_rag_string_list(list(item), max_items=max_items))
                continue
            if isinstance(item, dict):
                text = _limit_text(
                    item.get("text")
                    or item.get("value")
                    or item.get("description")
                    or item.get("criterion")
                    or item.get("instruction")
                    or item.get("symptom")
                    or item.get("check"),
                    240,
                )
            else:
                text = _limit_text(item, 240)
            if text:
                values.append(text)
        return _dedupe(values)[:max_items]
    text = _limit_text(value, 240)
    return [text] if text else []


def _phase4_rag_short_string_list(
    value: Any,
    *,
    max_items: int,
    max_length: int,
) -> list[str]:
    return [
        shortened
        for item in _phase4_rag_string_list(value, max_items=max_items)
        if (shortened := _limit_text(item, max_length))
    ][:max_items]


def _phase4_rag_common_errors(value: Any) -> list[dict[str, Any]]:
    items = value if isinstance(value, list) else [value]
    result: list[dict[str, Any]] = []
    for item in items:
        if isinstance(item, dict):
            symptom = _limit_text(item.get("symptom") or item.get("error"), 28)
            likely_cause = _limit_text(
                item.get("likely_cause") or item.get("cause"),
                28,
            )
        else:
            symptom = _limit_text(item, 28)
            likely_cause = None
        if symptom:
            result.append(
                {
                    "symptom": symptom,
                    "likely_cause": likely_cause or "步骤、配置或验证记录不完整",
                }
            )
    return result[:1] or [
        {
            "symptom": "检索或引用结果无法复现",
            "likely_cause": "切片、检索参数或提示词组装记录不完整",
        }
    ]


def _phase4_rag_troubleshooting(value: Any) -> list[dict[str, Any]]:
    items = value if isinstance(value, list) else [value]
    result: list[dict[str, Any]] = []
    for item in items:
        if isinstance(item, dict):
            check = _limit_text(item.get("check") or item.get("symptom"), 28)
            action = _limit_text(item.get("action") or item.get("fix"), 28)
            expected_result = _limit_text(
                item.get("expected_result") or item.get("result"),
                28,
            )
        else:
            check = _limit_text(item, 28)
            action = None
            expected_result = None
        if check:
            result.append(
                {
                    "check": check,
                    "action": action or "回到对应步骤检查配置、输入和输出记录",
                    "expected_result": expected_result or "能够定位问题并重新得到可检查结果",
                }
            )
    return result[:1] or [
        {
            "check": "输出缺少来源或评估记录",
            "action": "检查检索结果、提示词引用和评估标准",
            "expected_result": "回答能展示来源并通过基本质量检查",
        }
    ]


def _generate_phase4_rag_assessment(request: AssessmentRequest) -> dict[str, Any]:
    segment = request.learner_segment
    if segment is None:
        raise AssessmentError("RAG assessment requires learner_segment")
    package = build_rule_rag_package(segment)
    canonical_items = package.assessment.items
    quiz_questions: list[dict[str, Any]] = []
    for index, item in enumerate(canonical_items[:3], start=1):
        quiz_questions.append(
            RagQuizQuestion(
                question_id=item.item_id,
                question=item.prompt,
                options=[
                    RagAssessmentOption(label="A", text=item.reference_answer),
                    RagAssessmentOption(label="B", text="只复述术语，不说明判断或操作依据"),
                    RagAssessmentOption(label="C", text="跳过输入与过程检查，直接接受最终结果"),
                ],
                answer="A",
                explanation=item.explanation,
                related_knowledge_points=item.knowledge_tags,
                related_chapter_goal=request.chapter_goal,
                difficulty=item.difficulty,
                score=item.score,
                assessment_dimension=item.assessment_dimension,
                knowledge_tags=item.knowledge_tags,
                learner_segment=segment,
                expected_capability=item.expected_capability,
            ).model_dump()
        )
    item = canonical_items[3]
    short_answer = RagShortAnswerQuestion(
        question_id=item.item_id,
        question=item.prompt,
        reference_answer=item.reference_answer,
        explanation=item.explanation,
        related_knowledge_points=item.knowledge_tags,
        related_chapter_goal=request.chapter_goal,
        difficulty=item.difficulty,
        score=item.score,
        assessment_dimension=item.assessment_dimension,
        knowledge_tags=item.knowledge_tags,
        learner_segment=segment,
        expected_capability=item.expected_capability,
    ).model_dump()
    guide = package.practice_guides[0]
    practice = RagPracticeTask(
        task_id=f"{segment}-practice",
        title=guide.title,
        description=guide.objective,
        steps=[step.instruction for step in guide.steps],
        expected_observations=[step.expected_observation for step in guide.steps],
        deliverables=guide.expected_deliverables,
        prerequisites=guide.prerequisites,
        validation_criteria=guide.validation_criteria,
        common_errors=[item.model_dump(exclude={"contract_version"}) for item in guide.common_errors],
        troubleshooting=[item.model_dump(exclude={"contract_version"}) for item in guide.troubleshooting],
        reference_answer="；".join(guide.validation_criteria),
        related_knowledge_points=guide.knowledge_tags[:6],
        related_chapter_goal=request.chapter_goal,
        estimated_minutes=min(
            180,
            sum(node.recommended_minutes for node in package.learning_path.nodes),
        ),
        difficulty=canonical_items[1].difficulty,
        score=40,
        assessment_dimension="implementation_configuration",
        knowledge_tags=guide.knowledge_tags[:6],
        learner_segment=segment,
        expected_capability=guide.objective,
    ).model_dump()
    question_items = [*quiz_questions, short_answer]
    reference_answers = [
        {
            "item_id": item["question_id"],
            "item_type": "quiz" if "options" in item else "short_answer",
            "answer": item["answer"] if "options" in item else item["reference_answer"],
        }
        for item in question_items
    ]
    reference_answers.append(
        {
            "item_id": practice["task_id"],
            "item_type": "practice_task",
            "answer": practice["reference_answer"],
        }
    )
    rubrics = [
        {
            "item_id": item["question_id"],
            "item_type": "quiz" if "options" in item else "short_answer",
            "criteria": [
                {
                    "criterion": item["expected_capability"],
                    "points": item["score"],
                }
            ],
            "total_score": item["score"],
        }
        for item in question_items
    ]
    rubrics.append(
        {
            "item_id": practice["task_id"],
            "item_type": "practice_task",
            "criteria": [{"criterion": criterion, "points": 10} for criterion in guide.validation_criteria[:4]],
            "total_score": min(100, len(guide.validation_criteria[:4]) * 10),
        }
    )
    result = {
        "quiz_questions": quiz_questions,
        "short_answer_questions": [short_answer],
        "practice_tasks": [practice],
        "reference_answers": reference_answers,
        "rubrics": rubrics,
        "estimated_minutes": min(240, 30 + practice["estimated_minutes"]),
        "difficulty": canonical_items[0].difficulty,
        "confidence": 0.9,
        "learner_segment": segment,
        "source": "fallback",
        "fallback_used": True,
    }
    return RagAssessmentAgentResponse.model_validate(result).model_dump()


def generate_assessment_by_rules(
    payload: AssessmentRequest | dict[str, Any],
) -> dict[str, Any]:
    request = AssessmentRequest.model_validate(payload)
    if _is_phase4_rag_request(request):
        return _generate_phase4_rag_assessment(request)
    points = _assessment_points(request)
    title = request.chapter_title or points[0]
    weaknesses = (
        request.profile_diagnosis_result.weaknesses
        if request.profile_diagnosis_result is not None
        else []
    )
    weakness_hint = f"，同时避开常见薄弱点：{weaknesses[0]}" if weaknesses else ""

    quiz_questions: list[dict[str, Any]] = []
    for index, point in zip(
        range(1, request.quiz_question_count + 1),
        cycle(points),
        strict=False,
    ):
        question_id = f"quiz-{index}"
        quiz_questions.append(
            QuizQuestion(
                question_id=question_id,
                question=f"关于“{point}”，以下哪一项最符合本章目标？",
                options=[
                    AssessmentOption(
                        label="A",
                        text=f"能够说明{point}与“{request.chapter_goal}”之间的关系",
                    ),
                    AssessmentOption(label="B", text=f"只记住{point}的名称即可"),
                    AssessmentOption(label="C", text="跳过本章目标，直接进入无关内容"),
                    AssessmentOption(label="D", text="只关注工具界面，不解释核心概念"),
                ],
                answer="A",
                explanation=f"本章测评重点是确认学习者能把{point}和章节目标连接起来。",
                related_knowledge_points=[point],
                related_chapter_goal=request.chapter_goal,
                difficulty=request.difficulty,
                score=10,
            ).model_dump()
        )

    short_answer_questions: list[dict[str, Any]] = []
    for index, point in zip(
        range(1, request.short_answer_question_count + 1),
        cycle(points),
        strict=False,
    ):
        question_id = f"short-{index}"
        short_answer_questions.append(
            ShortAnswerQuestion(
                question_id=question_id,
                question=f"请用 2-3 句话说明“{point}”如何帮助完成本章目标。",
                reference_answer=(
                    f"参考答案应说明{point}的含义、它在“{request.chapter_goal}”中的作用，"
                    f"并给出一个可观察的应用或判断方式{weakness_hint}。"
                ),
                related_knowledge_points=[point],
                related_chapter_goal=request.chapter_goal,
                difficulty=request.difficulty,
                score=15,
            ).model_dump()
        )

    practice_task = PracticeTask(
        task_id="practice-1",
        title=f"完成“{title}”的最小实践任务",
        description=(
            f"围绕章节目标“{request.chapter_goal}”，选择一个小场景，把{points[0]}等关键点转化为"
            "可检查的操作步骤和交付物。"
        ),
        steps=[
            "复述本章目标，并圈出最需要验证的知识点",
            f"用一个具体场景说明{points[0]}的输入、处理和输出",
            "完成一个最小成果，并记录验证结果",
        ],
        deliverables=[
            "一段任务说明或实现说明",
            "关键步骤记录",
            "对照验收标准的自检结论",
        ],
        reference_answer=(
            f"参考成果应覆盖章节目标“{request.chapter_goal}”，至少解释{points[0]}，"
            "并能用清晰步骤证明任务已经完成。"
        ),
        related_knowledge_points=points[:6],
        related_chapter_goal=request.chapter_goal,
        estimated_minutes=35,
        difficulty=request.difficulty,
        score=40,
    ).model_dump()

    normalized = {
        "quiz_questions": quiz_questions,
        "short_answer_questions": short_answer_questions,
        "practice_tasks": [practice_task],
        "estimated_minutes": _estimate_minutes(
            quiz_count=len(quiz_questions),
            short_count=len(short_answer_questions),
            practice_minutes=35,
        ),
        "difficulty": request.difficulty,
        "confidence": _fallback_confidence(request),
    }
    return _normalize_assessment(
        normalized,
        request=request,
        source="fallback",
        fallback_used=True,
    )


def strip_think_blocks(text: str) -> str:
    without_closed_blocks = THINK_BLOCK_PATTERN.sub("", text)
    return OPEN_THINK_PATTERN.sub("", without_closed_blocks).strip()


def _extract_json_object(text: str) -> Any:
    without_fences = _strip_code_fences(text)
    decoder = json.JSONDecoder()
    for index, char in enumerate(without_fences):
        if char not in "{[":
            continue
        try:
            parsed, _ = decoder.raw_decode(without_fences[index:])
        except json.JSONDecodeError:
            continue
        return parsed
    raise AssessmentError("assessment output is not valid JSON")


def _strip_code_fences(text: str) -> str:
    stripped = text.strip()
    stripped = re.sub(r"^```(?:json)?\s*", "", stripped, flags=re.IGNORECASE)
    stripped = re.sub(r"\s*```$", "", stripped)
    return stripped.strip()


def _chat_from_legacy_client(llm_client: Any | None) -> LLMChat | None:
    if llm_client is None:
        return None

    async def legacy_chat(
        *,
        messages: list[dict[str, str]],
        max_tokens: int | None = None,
        temperature: float | None = None,
        **_: Any,
    ) -> str | None:
        return llm_client.chat_text(
            messages,
            max_tokens=max_tokens,
            temperature=temperature,
        )

    return legacy_chat


def _run_async_from_sync(coro: Awaitable[dict[str, Any]]) -> dict[str, Any]:
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    result: dict[str, Any] | None = None
    error: BaseException | None = None

    def runner() -> None:
        nonlocal result, error
        try:
            result = asyncio.run(coro)
        except BaseException as exc:
            error = exc

    thread = threading.Thread(target=runner, daemon=True)
    thread.start()
    thread.join()

    if error is not None:
        raise error
    if result is None:
        raise AssessmentError("assessment async runner returned no result")
    return result


def _normalize_assessment(
    parsed: dict[str, Any],
    *,
    request: AssessmentRequest,
    source: str,
    fallback_used: bool,
) -> dict[str, Any]:
    parsed = _canonicalize_assessment_fields(parsed)
    if source == "llm":
        missing_fields = [
            field for field in REQUIRED_ASSESSMENT_FIELDS if field not in parsed
        ]
        if missing_fields:
            raise AssessmentError(
                f"assessment output missing fields: {', '.join(missing_fields)}"
            )
        candidate = dict(parsed)
        candidate["source"] = "llm"
        candidate["fallback_used"] = False
        validated = AssessmentResponse.model_validate(candidate).model_dump()
        if _contains_blank_assessment_string(validated):
            raise AssessmentError("assessment model content cannot contain blank strings")
        return validated

    missing_fields = [
        field for field in CORE_ASSESSMENT_FIELDS if field not in parsed
    ]
    if missing_fields:
        raise AssessmentError(
            f"assessment output missing fields: {', '.join(missing_fields)}"
        )

    quiz_questions = _normalize_quiz_questions(parsed["quiz_questions"], request=request)
    short_answer_questions = _normalize_short_answer_questions(
        parsed["short_answer_questions"],
        request=request,
    )
    practice_tasks = _normalize_practice_tasks(parsed["practice_tasks"], request=request)
    reference_answers = _build_reference_answers(
        quiz_questions=quiz_questions,
        short_answer_questions=short_answer_questions,
        practice_tasks=practice_tasks,
    )
    rubrics = _build_rubrics(
        quiz_questions=quiz_questions,
        short_answer_questions=short_answer_questions,
        practice_tasks=practice_tasks,
    )
    estimated_minutes = _normalize_estimated_minutes(
        parsed.get("estimated_minutes"),
        quiz_count=len(quiz_questions),
        short_count=len(short_answer_questions),
        practice_minutes=practice_tasks[0]["estimated_minutes"],
    )
    tiered_practices = derive_tiered_practices_from_practice_task(
        practice_tasks[0],
        value=parsed.get("tiered_practices"),
        request=request,
    )
    chapter_quiz = derive_chapter_quiz_from_questions(
        value=parsed.get("chapter_quiz"),
        quiz_questions=quiz_questions,
        short_answer_questions=short_answer_questions,
        estimated_minutes=estimated_minutes,
    )

    result = {
        "quiz_questions": quiz_questions,
        "short_answer_questions": short_answer_questions,
        "practice_tasks": practice_tasks,
        "reference_answers": reference_answers,
        "rubrics": rubrics,
        "estimated_minutes": estimated_minutes,
        "difficulty": _limit_text(parsed.get("difficulty"), 64) or request.difficulty,
        "confidence": _clamp_confidence(parsed.get("confidence"), fallback_used=fallback_used),
        "tiered_practices": tiered_practices,
        "chapter_quiz": chapter_quiz,
        "source": source,
        "fallback_used": fallback_used,
    }
    return AssessmentResponse.model_validate(result).model_dump()


def _canonicalize_assessment_fields(parsed: dict[str, Any]) -> dict[str, Any]:
    parsed = _unwrap_assessment_payload(parsed)
    normalized = dict(parsed)

    questions_alias = parsed.get("questions") or parsed.get("items") or parsed.get("题目")
    (
        quiz_from_questions,
        short_from_questions,
        practice_from_questions,
    ) = _split_questions_alias(questions_alias)

    if _needs_field_recovery(normalized.get("quiz_questions")):
        alias_value = _first_alias_list(parsed, QUIZ_FIELD_ALIASES)
        if alias_value is not None:
            normalized["quiz_questions"] = alias_value
        elif quiz_from_questions:
            normalized["quiz_questions"] = quiz_from_questions

    if _needs_field_recovery(normalized.get("short_answer_questions")):
        alias_value = _first_alias_list(parsed, SHORT_ANSWER_FIELD_ALIASES)
        if alias_value is not None:
            normalized["short_answer_questions"] = alias_value
        elif short_from_questions:
            normalized["short_answer_questions"] = short_from_questions

    if _needs_field_recovery(normalized.get("practice_tasks")):
        alias_value = _first_alias_list(parsed, PRACTICE_FIELD_ALIASES)
        if alias_value is not None:
            normalized["practice_tasks"] = alias_value
        elif practice_from_questions:
            normalized["practice_tasks"] = practice_from_questions

    return normalized


def _contains_blank_assessment_string(value: Any) -> bool:
    if isinstance(value, str):
        return not value.strip()
    if isinstance(value, dict):
        return any(_contains_blank_assessment_string(item) for item in value.values())
    if isinstance(value, list):
        return any(_contains_blank_assessment_string(item) for item in value)
    return False


def _unwrap_assessment_payload(parsed: dict[str, Any]) -> dict[str, Any]:
    if _looks_like_assessment_payload(parsed):
        return parsed

    candidates: list[dict[str, Any]] = []
    for key in ASSESSMENT_WRAPPER_KEYS:
        value = parsed.get(key)
        if isinstance(value, dict):
            candidates.append(value)
        elif isinstance(value, list) and value and key in {"tests", "test"}:
            candidates.append({"questions": value})

    for candidate in candidates:
        unwrapped = _unwrap_assessment_payload(candidate)
        if _looks_like_assessment_payload(unwrapped):
            merged = dict(parsed)
            merged.update(unwrapped)
            return merged

    return parsed


def _looks_like_assessment_payload(value: dict[str, Any]) -> bool:
    candidate_keys = {
        *REQUIRED_ASSESSMENT_FIELDS,
        *QUIZ_FIELD_ALIASES,
        *SHORT_ANSWER_FIELD_ALIASES,
        *PRACTICE_FIELD_ALIASES,
        "questions",
        "题目",
        "tiered_practices",
        "chapter_quiz",
    }
    return any(key in value for key in candidate_keys)


def _needs_field_recovery(value: Any) -> bool:
    return value is None or (isinstance(value, list) and not value)


def _missing_assessment_value(value: Any) -> bool:
    return value is None or value == "" or value == []


def _derive_short_answers_from_quizzes(quiz_questions: list[Any]) -> list[dict[str, Any]]:
    source = next((item for item in quiz_questions if isinstance(item, dict)), {})
    question = _limit_text(
        source.get("question") or source.get("title") or "请说明本章核心知识点的应用方式。",
        300,
    )
    explanation = (
        _limit_text(source.get("explanation"), 800)
        or _limit_text(source.get("answer"), 800)
        or "参考答案应说明核心概念、适用场景以及与章节目标的关系。"
    )
    return [
        {
            "question_id": "short-1",
            "question": f"请用自己的话解释：{question}",
            "reference_answer": explanation,
            "related_knowledge_points": source.get("related_knowledge_points")
            or source.get("knowledge_tags")
            or [],
            "related_chapter_goal": source.get("related_chapter_goal") or "",
            "difficulty": source.get("difficulty") or "beginner",
            "score": 15,
        }
    ]


def _derive_practice_tasks_from_quizzes(quiz_questions: list[Any]) -> list[dict[str, Any]]:
    source = next((item for item in quiz_questions if isinstance(item, dict)), {})
    points = source.get("related_knowledge_points") or source.get("knowledge_tags") or []
    if not isinstance(points, list):
        points = [points]
    return [
        {
            "task_id": "practice-1",
            "title": "完成本章最小实践任务",
            "description": "围绕选择题覆盖的知识点，完成一个可检查的小任务并记录结果。",
            "steps": [
                "列出本章核心知识点",
                "选择一个知识点设计最小应用场景",
                "记录操作步骤、输出结果和自检结论",
            ],
            "deliverables": ["任务说明", "操作记录", "自检结论"],
            "reference_answer": "参考成果应覆盖章节目标，并能说明关键知识点如何支撑实践任务。",
            "related_knowledge_points": points,
            "related_chapter_goal": source.get("related_chapter_goal") or "",
            "estimated_minutes": 35,
            "difficulty": source.get("difficulty") or "beginner",
            "score": 40,
        }
    ]


def _first_alias_list(
    parsed: dict[str, Any],
    aliases: tuple[str, ...],
) -> list[Any] | None:
    for alias in aliases:
        if alias not in parsed:
            continue
        value = parsed.get(alias)
        if isinstance(value, list):
            return value
        if isinstance(value, dict) and value:
            return [value]
    return None


def _split_questions_alias(value: Any) -> tuple[list[Any], list[Any], list[Any]]:
    if not isinstance(value, list) or not value:
        return [], [], []

    quiz_questions: list[Any] = []
    short_answer_questions: list[Any] = []
    practice_tasks: list[Any] = []
    for raw_item in value:
        if not isinstance(raw_item, dict):
            continue
        item_type = str(
            raw_item.get("type")
            or raw_item.get("question_type")
            or raw_item.get("item_type")
            or raw_item.get("题型")
            or ""
        ).lower()
        if (
            "practice" in item_type
            or "project" in item_type
            or "task" in item_type
            or raw_item.get("task_id")
            or raw_item.get("deliverables")
            or raw_item.get("产出物")
        ):
            practice_tasks.append(raw_item)
        elif raw_item.get("options") or raw_item.get("choices") or raw_item.get("选项"):
            quiz_questions.append(raw_item)
        else:
            short_answer_questions.append(raw_item)
    return quiz_questions, short_answer_questions, practice_tasks


def _normalize_quiz_questions(
    value: Any,
    *,
    request: AssessmentRequest,
) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise AssessmentError("quiz_questions must be a list")
    if len(value) < 3:
        raise AssessmentError("quiz_questions must include at least 3 items")

    questions: list[dict[str, Any]] = []
    for index, raw_item in enumerate(value[: request.quiz_question_count], start=1):
        if not isinstance(raw_item, dict):
            raise AssessmentError("quiz question must be an object")
        question = _limit_text(
            raw_item.get("question")
            or raw_item.get("title")
            or raw_item.get("stem")
            or raw_item.get("题干")
            or raw_item.get("题目"),
            500,
        )
        answer = _limit_text(
            raw_item.get("answer")
            or raw_item.get("correct_answer")
            or raw_item.get("correct_option")
            or raw_item.get("correct")
            or raw_item.get("correct_option_label")
            or raw_item.get("答案"),
            120,
        )
        explanation = _limit_text(
            raw_item.get("explanation")
            or raw_item.get("rationale")
            or raw_item.get("analysis")
            or raw_item.get("解析"),
            500,
        )
        options = _normalize_options(
            raw_item.get("options")
            or raw_item.get("choices")
            or raw_item.get("选项")
        )
        if not question or not answer or not explanation:
            raise AssessmentError("quiz question must include question, answer, and explanation")
        if not _answer_matches_options(answer, options):
            raise AssessmentError("quiz answer must match one of the options")

        points = _related_points(raw_item, request=request, index=index)
        questions.append(
            QuizQuestion(
                question_id=_limit_text(raw_item.get("question_id"), 64) or f"quiz-{index}",
                question=question,
                options=options,
                answer=answer,
                explanation=explanation,
                related_knowledge_points=points,
                related_chapter_goal=(
                    _limit_text(raw_item.get("related_chapter_goal"), 1000)
                    or request.chapter_goal
                ),
                difficulty=_limit_text(raw_item.get("difficulty"), 64) or request.difficulty,
                score=_normalize_score(raw_item.get("score"), default=10),
            ).model_dump()
        )
    return questions


def _normalize_short_answer_questions(
    value: Any,
    *,
    request: AssessmentRequest,
) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise AssessmentError("short_answer_questions must be a list")
    if len(value) < 1:
        raise AssessmentError("short_answer_questions must include at least 1 item")

    questions: list[dict[str, Any]] = []
    for index, raw_item in enumerate(
        value[: request.short_answer_question_count],
        start=1,
    ):
        if not isinstance(raw_item, dict):
            raise AssessmentError("short answer question must be an object")
        question = _limit_text(
            raw_item.get("question")
            or raw_item.get("title")
            or raw_item.get("prompt")
            or raw_item.get("题目"),
            500,
        )
        reference_answer = (
            _limit_text(raw_item.get("reference_answer"), 1000)
            or _limit_text(raw_item.get("reference"), 1000)
            or _limit_text(raw_item.get("sample_answer"), 1000)
            or _limit_text(raw_item.get("answer"), 1000)
            or _limit_text(raw_item.get("参考答案"), 1000)
        )
        if not question or not reference_answer:
            raise AssessmentError("short answer question must include question and reference answer")

        points = _related_points(raw_item, request=request, index=index)
        questions.append(
            ShortAnswerQuestion(
                question_id=_limit_text(raw_item.get("question_id"), 64)
                or f"short-{index}",
                question=question,
                reference_answer=reference_answer,
                related_knowledge_points=points,
                related_chapter_goal=(
                    _limit_text(raw_item.get("related_chapter_goal"), 1000)
                    or request.chapter_goal
                ),
                difficulty=_limit_text(raw_item.get("difficulty"), 64) or request.difficulty,
                score=_normalize_score(raw_item.get("score"), default=15),
            ).model_dump()
        )
    return questions


def _normalize_practice_tasks(
    value: Any,
    *,
    request: AssessmentRequest,
) -> list[dict[str, Any]]:
    if not isinstance(value, list) or not value:
        raise AssessmentError("practice_tasks must include one item")
    raw_item = value[0]
    if not isinstance(raw_item, dict):
        raise AssessmentError("practice task must be an object")

    title = _limit_text(
        raw_item.get("title") or raw_item.get("name") or raw_item.get("任务名称"),
        120,
    )
    description = _limit_text(
        raw_item.get("description")
        or raw_item.get("task_goal")
        or raw_item.get("goal")
        or raw_item.get("desc")
        or raw_item.get("任务描述"),
        800,
    )
    reference_answer = (
        _limit_text(raw_item.get("reference_answer"), 1200)
        or _limit_text(raw_item.get("reference"), 1200)
        or _limit_text(raw_item.get("sample_answer"), 1200)
        or _limit_text(raw_item.get("answer"), 1200)
        or _limit_text(raw_item.get("参考答案"), 1200)
        or _practice_reference_from_aliases(raw_item)
    )
    steps = _normalize_list(
        raw_item.get("steps")
        or raw_item.get("operation_steps")
        or raw_item.get("操作步骤"),
        max_items=6,
    )
    deliverables = _normalize_list(
        raw_item.get("deliverables")
        or raw_item.get("outputs")
        or raw_item.get("产出物"),
        max_items=5,
    )
    if not title or not description or not reference_answer:
        raise AssessmentError("practice task must include title, description, and reference answer")
    if len(steps) < 2 or not deliverables:
        raise AssessmentError("practice task must include steps and deliverables")

    task = PracticeTask(
        task_id=_limit_text(raw_item.get("task_id"), 64) or "practice-1",
        title=title,
        description=description,
        steps=steps,
        deliverables=deliverables,
        reference_answer=reference_answer,
        related_knowledge_points=_related_points(raw_item, request=request, index=1),
        related_chapter_goal=(
            _limit_text(raw_item.get("related_chapter_goal"), 1000)
            or request.chapter_goal
        ),
        estimated_minutes=_normalize_int(raw_item.get("estimated_minutes"), default=35),
        difficulty=_limit_text(raw_item.get("difficulty"), 64) or request.difficulty,
        score=_normalize_score(raw_item.get("score"), default=40),
    )
    return [task.model_dump()]


def _normalize_tiered_practices(
    value: Any,
    *,
    request: AssessmentRequest,
    practice_tasks: list[dict[str, Any]],
) -> dict[str, Any]:
    raw_tiers = value if isinstance(value, dict) else {}
    base_task = practice_tasks[0] if practice_tasks else {}
    tiers: dict[str, list[dict[str, Any]]] = {}
    tier_specs = {
        "basic": ("概念识别", "基础", 15, 20),
        "advanced": ("步骤应用", request.difficulty, 25, 30),
        "challenge": ("综合交付", "挑战", 40, 50),
    }
    for tier_key, (focus, default_difficulty, default_minutes, default_score) in tier_specs.items():
        raw_items = raw_tiers.get(tier_key)
        if isinstance(raw_items, dict):
            raw_items = [raw_items]
        if not isinstance(raw_items, list) or not raw_items:
            raw_items = [
                _derived_tiered_practice(
                    tier_key=tier_key,
                    focus=focus,
                    request=request,
                    base_task=base_task,
                    default_minutes=default_minutes,
                    default_score=default_score,
                )
            ]
        tiers[tier_key] = [
            _normalize_tiered_practice_item(
                raw_item=item if isinstance(item, dict) else {},
                request=request,
                tier_key=tier_key,
                focus=focus,
                default_difficulty=default_difficulty,
                default_minutes=default_minutes,
                default_score=default_score,
                index=index,
            )
            for index, item in enumerate(raw_items[:3], start=1)
        ]
    return TieredPractices.model_validate(tiers).model_dump()


def _derived_tiered_practice(
    *,
    tier_key: str,
    focus: str,
    request: AssessmentRequest,
    base_task: dict[str, Any],
    default_minutes: int,
    default_score: int,
) -> dict[str, Any]:
    title = request.chapter_title or "本章"
    base_deliverables = _normalize_list(base_task.get("deliverables"), max_items=3)
    if tier_key == "basic":
        steps = ["识别本章核心概念", "写出概念与章节目标的关系"]
        deliverables = ["概念识别清单"]
        description = f"围绕“{title}”完成概念识别，说明关键知识点如何支撑章节目标。"
    elif tier_key == "advanced":
        steps = ["选择一个小场景", "按章节步骤完成应用", "记录输入、处理和输出"]
        deliverables = ["步骤应用记录"]
        description = f"围绕“{request.chapter_goal}”完成一次步骤应用练习。"
    else:
        steps = ["整合本章关键点", "完成可检查成果", "按验收标准复盘"]
        deliverables = base_deliverables or ["综合交付成果", "验收复盘记录"]
        description = f"整合本章内容完成综合交付，证明已经达成“{request.chapter_goal}”。"
    return {
        "task_id": f"tiered-{tier_key}-1",
        "title": f"{title}{focus}练习",
        "description": description,
        "steps": steps,
        "deliverables": deliverables,
        "reference_answer": (
            f"参考成果应体现{focus}，并明确对应章节目标：{request.chapter_goal}。"
        ),
        "related_knowledge_points": _assessment_points(request)[:6],
        "related_chapter_goal": request.chapter_goal,
        "estimated_minutes": default_minutes,
        "difficulty": request.difficulty,
        "score": default_score,
    }


def _normalize_tiered_practice_item(
    *,
    raw_item: dict[str, Any],
    request: AssessmentRequest,
    tier_key: str,
    focus: str,
    default_difficulty: str,
    default_minutes: int,
    default_score: int,
    index: int,
) -> dict[str, Any]:
    derived = _derived_tiered_practice(
        tier_key=tier_key,
        focus=focus,
        request=request,
        base_task={},
        default_minutes=default_minutes,
        default_score=default_score,
    )
    task = PracticeTask(
        task_id=_limit_text(raw_item.get("task_id"), 64) or f"tiered-{tier_key}-{index}",
        title=_limit_text(raw_item.get("title") or raw_item.get("name"), 120)
        or derived["title"],
        description=_limit_text(
            raw_item.get("description")
            or raw_item.get("task_goal")
            or raw_item.get("goal"),
            800,
        )
        or derived["description"],
        steps=_normalize_list(raw_item.get("steps") or raw_item.get("operation_steps"), max_items=6)
        or derived["steps"],
        deliverables=_normalize_list(raw_item.get("deliverables") or raw_item.get("outputs"), max_items=5)
        or derived["deliverables"],
        reference_answer=(
            _limit_text(raw_item.get("reference_answer"), 1200)
            or _limit_text(raw_item.get("answer"), 1200)
            or derived["reference_answer"]
        ),
        related_knowledge_points=_related_points(raw_item, request=request, index=index),
        related_chapter_goal=(
            _limit_text(raw_item.get("related_chapter_goal"), 1000)
            or request.chapter_goal
        ),
        estimated_minutes=_normalize_int(raw_item.get("estimated_minutes"), default=default_minutes),
        difficulty=_limit_text(raw_item.get("difficulty"), 64) or default_difficulty,
        score=_normalize_score(raw_item.get("score"), default=default_score),
    )
    return task.model_dump()


def _normalize_chapter_quiz(
    value: Any,
    *,
    quiz_questions: list[dict[str, Any]],
    short_answer_questions: list[dict[str, Any]],
    estimated_minutes: int,
) -> dict[str, Any]:
    raw_quiz = value if isinstance(value, dict) else {}
    total_score = sum(int(item.get("score") or 0) for item in quiz_questions)
    total_score += sum(int(item.get("score") or 0) for item in short_answer_questions)
    quiz = {
        "quiz_questions": quiz_questions,
        "short_answer_questions": short_answer_questions,
        "estimated_minutes": _normalize_int(
            raw_quiz.get("estimated_minutes"),
            default=min(max(estimated_minutes - 20, 10), 120),
        ),
        "total_score": _normalize_score(raw_quiz.get("total_score"), default=total_score),
    }
    return ChapterQuiz.model_validate(quiz).model_dump()


def _normalize_options(value: Any) -> list[AssessmentOption]:
    if not isinstance(value, list) or len(value) < 2:
        raise AssessmentError("quiz options must include at least two items")

    options: list[AssessmentOption] = []
    for index, raw_option in enumerate(value[:5]):
        default_label = chr(ord("A") + index)
        if isinstance(raw_option, dict):
            label = _limit_text(raw_option.get("label"), 8) or default_label
            text = _limit_text(raw_option.get("text") or raw_option.get("value"), 240)
        else:
            label = default_label
            text = _limit_text(raw_option, 240)
        if not text:
            raise AssessmentError("quiz option text cannot be empty")
        options.append(AssessmentOption(label=label, text=text))
    return options


def _phase4_rag_compact_options(options: list[AssessmentOption]) -> list[AssessmentOption]:
    compacted: list[AssessmentOption] = []
    for index, option in enumerate(options[:2]):
        compacted.append(
            AssessmentOption(
                label=_limit_text(option.label, 8) or chr(ord("A") + index),
                text=_limit_text(option.text, 16) or f"选项{index + 1}",
            )
        )
    if len(compacted) < 2:
        raise AssessmentError("quiz options must include at least two items")
    return compacted


def _practice_reference_from_aliases(raw_item: dict[str, Any]) -> str | None:
    parts: list[str] = []
    acceptance = _normalize_list(
        raw_item.get("acceptance_criteria") or raw_item.get("验收标准"),
        max_items=5,
    )
    common_errors = _normalize_list(
        raw_item.get("common_errors") or raw_item.get("常见错误"),
        max_items=5,
    )
    if acceptance:
        parts.append("验收标准：" + "；".join(acceptance))
    if common_errors:
        parts.append("常见错误：" + "；".join(common_errors))
    text = "\n".join(parts).strip()
    return text[:1200] or None


def _answer_matches_options(answer: str, options: list[AssessmentOption]) -> bool:
    normalized_answer = _normalize_answer(answer)
    for option in options:
        if normalized_answer in {
            _normalize_answer(option.label),
            _normalize_answer(option.text),
            _normalize_answer(f"{option.label}. {option.text}"),
        }:
            return True
    return False


def _build_reference_answers(
    *,
    quiz_questions: list[dict[str, Any]],
    short_answer_questions: list[dict[str, Any]],
    practice_tasks: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    answers: list[dict[str, Any]] = []
    for item in quiz_questions:
        answers.append(
            ReferenceAnswer(
                item_id=item["question_id"],
                item_type="quiz",
                answer=item["answer"],
            ).model_dump()
        )
    for item in short_answer_questions:
        answers.append(
            ReferenceAnswer(
                item_id=item["question_id"],
                item_type="short_answer",
                answer=item["reference_answer"],
            ).model_dump()
        )
    for item in practice_tasks:
        answers.append(
            ReferenceAnswer(
                item_id=item["task_id"],
                item_type="practice_task",
                answer=item["reference_answer"],
            ).model_dump()
        )
    return answers


def _build_rubrics(
    *,
    quiz_questions: list[dict[str, Any]],
    short_answer_questions: list[dict[str, Any]],
    practice_tasks: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    rubrics: list[dict[str, Any]] = []
    for item in quiz_questions:
        score = int(item["score"])
        rubrics.append(
            Rubric(
                item_id=item["question_id"],
                item_type="quiz",
                criteria=[
                    RubricCriterion(
                        criterion="选择正确答案，并能对应到章节目标或知识点",
                        points=score,
                    )
                ],
                total_score=score,
            ).model_dump()
        )
    for item in short_answer_questions:
        score = int(item["score"])
        concept_points = max(1, score // 3)
        application_points = max(1, score // 3)
        clarity_points = max(1, score - concept_points - application_points)
        rubrics.append(
            Rubric(
                item_id=item["question_id"],
                item_type="short_answer",
                criteria=[
                    RubricCriterion(criterion="解释核心概念准确", points=concept_points),
                    RubricCriterion(
                        criterion="能关联章节目标或知识点",
                        points=application_points,
                    ),
                    RubricCriterion(criterion="表达清晰、结构完整", points=clarity_points),
                ],
                total_score=score,
            ).model_dump()
        )
    for item in practice_tasks:
        score = int(item["score"])
        rubrics.append(
            Rubric(
                item_id=item["task_id"],
                item_type="practice_task",
                criteria=[
                    RubricCriterion(criterion="任务步骤完整可执行", points=max(1, score // 3)),
                    RubricCriterion(criterion="交付物覆盖章节目标", points=max(1, score // 3)),
                    RubricCriterion(
                        criterion="能说明验证结果和改进点",
                        points=max(1, score - (score // 3) * 2),
                    ),
                ],
                total_score=score,
            ).model_dump()
        )
    return rubrics


def _assessment_points(request: AssessmentRequest) -> list[str]:
    points = _dedupe(request.key_points)
    if not points:
        points = _extract_points_from_content(request.chapter_content)
    if not points:
        title = request.chapter_title or "章节核心概念"
        points = [title, "关键流程", "应用边界"]
    while len(points) < 3:
        points.append(f"{points[0]}延伸点{len(points) + 1}")
    return points[:10]


def _extract_points_from_content(content: str) -> list[str]:
    candidates: list[str] = []
    for raw_part in re.split(r"[，。；、,.!?;:\n]", content):
        part = raw_part.strip()
        if 2 <= len(part) <= 18 and part not in candidates:
            candidates.append(part)
        if len(candidates) >= 5:
            break
    return candidates


def _related_points(
    raw_item: dict[str, Any],
    *,
    request: AssessmentRequest,
    index: int,
) -> list[str]:
    values = (
        raw_item.get("related_knowledge_points")
        or raw_item.get("knowledge_tags")
        or raw_item.get("key_points")
        or raw_item.get("知识点")
        or raw_item.get("related_points")
    )
    points = _normalize_list(values, max_items=5)
    if not points:
        base_points = _assessment_points(request)
        points = [base_points[(index - 1) % len(base_points)]]
    return points[:5]


def _normalize_list(value: Any, *, max_items: int) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        values = [value]
    elif isinstance(value, list):
        values = [str(item) for item in value if item is not None]
    elif isinstance(value, tuple | set):
        values = [str(item) for item in value if item is not None]
    else:
        values = [str(value)]
    return _dedupe(
        [
            normalized
            for item in values
            if (normalized := _normalize_text(item)) is not None
        ]
    )[:max_items]


def _dedupe(values: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        normalized = value.strip()
        if not normalized or normalized in seen:
            continue
        result.append(normalized)
        seen.add(normalized)
    return result


def _normalize_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        stripped = strip_think_blocks(value).strip()
        return stripped or None
    return str(value).strip() or None


def _limit_text(value: Any, max_length: int) -> str | None:
    text = _normalize_text(value)
    if text is None:
        return None
    return text[:max_length]


def _normalize_answer(value: str) -> str:
    return value.strip().lower()


def _normalize_int(value: Any, *, default: int) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return default
    return max(1, parsed)


def _normalize_score(value: Any, *, default: int) -> int:
    parsed = _normalize_int(value, default=default)
    return min(max(parsed, 1), 100)


def _normalize_estimated_minutes(
    value: Any,
    *,
    quiz_count: int,
    short_count: int,
    practice_minutes: int,
) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        parsed = _estimate_minutes(
            quiz_count=quiz_count,
            short_count=short_count,
            practice_minutes=practice_minutes,
        )
    return min(max(parsed, 10), 240)


def _estimate_minutes(
    *,
    quiz_count: int,
    short_count: int,
    practice_minutes: int,
) -> int:
    return quiz_count * 3 + short_count * 8 + practice_minutes


def _clamp_confidence(value: Any, *, fallback_used: bool) -> float:
    try:
        confidence = float(value)
    except (TypeError, ValueError):
        confidence = 0.45 if fallback_used else 0.7
    return round(max(0.0, min(confidence, 1.0)), 4)


def _fallback_confidence(request: AssessmentRequest) -> float:
    confidence = 0.45
    if request.chapter_title:
        confidence += 0.05
    if request.key_points:
        confidence += 0.12
    if request.profile_diagnosis_result is not None:
        confidence += 0.08
    if len(request.chapter_content) > 200:
        confidence += 0.05
    return round(min(confidence, 0.75), 4)
