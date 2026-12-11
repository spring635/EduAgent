import asyncio
import hashlib
import json
import logging
import re
import threading
from collections import Counter
from collections.abc import Awaitable, Callable, Mapping, Sequence
from typing import Any

from pydantic import ValidationError

from app.core.config import get_settings
from app.schemas.course_content import (
    ChapterApplicationPart,
    ChapterFramingPart,
    ChapterPageSectionPart,
    CourseContentCaseStudy,
    CourseContentExample,
    CourseContentHandsOnGuide,
    CourseContentHandsOnTask,
    CourseContentLectureNotes,
    CourseContentRequest,
    CourseContentResponse,
    RagCourseContentResponse,
    CourseContentSection,
    CourseContentSlideOutlineItem,
)
from app.agents.course_content_page_parts import (
    build_application_user_prompt,
    build_framing_user_prompt,
    build_page_user_prompt,
    chapter_application_by_rules,
    chapter_framing_by_rules,
    page_section_by_rules,
    system_prompt as page_system_prompt,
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
)
from app.services.grounding_transport_service import GroundingTransportError


logger = logging.getLogger(__name__)

LLMChat = Callable[..., Awaitable[str | None]]
_PHASE4_RAG_CONTENT_GENERATION_UNIT_RE = re.compile(
    r"^phase4\.content\.chapter\.\d{2}\.v1$"
)

REQUIRED_CONTENT_FIELDS = (
    "chapter_title",
    "content_type",
    "learning_objectives",
    "intro",
    "sections",
    "case_study",
    "hands_on_task",
    "check_questions",
    "summary",
    "common_misunderstandings",
    "next_step_suggestion",
)
REQUIRED_LLM_CONTENT_FIELDS = (
    *REQUIRED_CONTENT_FIELDS,
    "lecture_notes",
    "slide_outline",
    "hands_on_guide",
)

CONTENT_WRAPPER_KEYS = (
    "chapter",
    "content",
    "data",
    "result",
    "output",
    "chapter_content",
    "course_content",
    "chapterContent",
)

CONTENT_FIELD_ALIASES: dict[str, tuple[str, ...]] = {
    "chapter_title": ("title", "name", "heading", "章节标题"),
    "learning_objectives": ("objectives", "learning_goals", "goals", "学习目标"),
    "intro": ("overview", "description", "introduction", "preface", "导言", "简介"),
    "sections": (
        "body",
        "knowledge_points",
        "key_points",
        "details",
        "points",
        "content_sections",
        "小节",
        "知识点",
    ),
    "summary": ("conclusion", "recap", "小结", "总结"),
    "next_step_suggestion": ("next_steps", "next_step", "next_actions", "下一步"),
}

THINK_BLOCK_PATTERN = re.compile(r"<think\b[^>]*>.*?</think>", re.IGNORECASE | re.DOTALL)
OPEN_THINK_PATTERN = re.compile(r"<think\b[^>]*>.*", re.IGNORECASE | re.DOTALL)
RAG_VALIDATION_ISSUE_LIMIT = 40
RAG_VALIDATION_SUMMARY_BYTE_LIMIT = 6000
RAG_INVALID_JSON_BYTE_LIMIT = 12000
RAG_VALIDATION_METADATA_ISSUE_LIMIT = 20
RAG_VALIDATION_METADATA_BYTE_LIMIT = 6000
RAG_REPAIR_DECISION_REASONS = frozenset(
    {
        "not_needed",
        "eligible",
        "invoked",
        "requested",
        "repair_applied",
        "skipped_non_repairable",
        "skipped_no_repair_callback",
        "skipped_grounding_policy",
        "skipped_budget",
        "skipped_generation_unit_policy",
        "skipped_exception_before_decision",
        "dispatch_exception_before_http",
        "dispatch_rejected",
        "repair_dispatch_failed",
        "repair_response_invalid",
        "unknown",
    }
)

_SAFE_COURSE_CONTENT_FAILURE_CODES = frozenset(
    {
        "llm_empty_response",
        "llm_invalid_json",
        "schema_validation_failed",
        "llm_timeout",
        "llm_unavailable",
        "provider_disabled",
        "unknown_error",
    }
)

COURSE_CONTENT_SYSTEM_PROMPT = """你是智学工坊的课程内容生成 Agent。
你的任务是根据课程规划中的一个章节，生成该章节的正式学习内容。
只允许输出一个 JSON 对象，不要输出 Markdown、代码块、解释或推理过程。
JSON 只需要包含以下旧 schema 必填字段：
{
  "chapter_title": "",
  "content_type": "full",
  "learning_objectives": [],
  "intro": "",
  "sections": [
    {
      "section_title": "",
      "explanation": "",
      "why_it_matters": "",
      "usage_scenario": "",
      "example": "",
      "common_mistakes": [],
      "key_terms": []
    }
  ],
  "case_study": {
    "title": "",
    "description": "",
    "steps": [],
    "expected_result": ""
  },
  "hands_on_task": {
    "title": "",
    "description": "",
    "steps": [],
    "deliverables": [],
    "acceptance_criteria": []
  },
  "check_questions": [],
  "summary": "",
  "common_misunderstandings": [],
  "next_step_suggestion": "",
  "lecture_notes": {
    "title": "",
    "body": "",
    "key_points": [],
    "examples": []
  },
  "slide_outline": [
    {
      "slide_index": 1,
      "title": "",
      "layout": "content",
      "bullet_points": [],
      "visual_hint": "",
      "speaker_notes": ""
    }
  ],
  "hands_on_guide": {
    "scenario": "",
    "steps": [],
    "deliverables": [],
    "acceptance_criteria": []
  }
}
约束：
- 一次只生成一个章节内容。
- content_type 根据输入保持为 full 或 summary；full 代表完整正文，summary 代表摘要章节。
- learning_objectives 输出 2 到 5 条，必须可检查、能支撑章节目标。
- sections 至少 3 个，每个 section 都要包含讲解、价值、使用场景、例子和常见错误。
- full 章节要写成可学习正文，不要只写“目标拆解、核心概念、关键流程、复盘”等泛化模板。
- 技术类课程可以包含短小、可运行、与本章目标相关的代码示例，放在 section.example 中。
- 每章必须包含 case_study、hands_on_task、check_questions、summary。
- 每章必须由模型直接生成 lecture_notes、至少 4 页 slide_outline 和 hands_on_guide。
- 后端不会补写正文、案例、实操、讲义、课件、讲者备注或实操指南；字段缺失会触发模型修复或规则回退。
- 不要生成测验题、选择题、问答题或标准答案。
- 不要开发 TTS。
- 不要开发 RAG，也不要声称已经检索知识库。
- 如果依据不足，保守生成概念讲解，并在 next_step_suggestion 中建议继续学习下一章。"""


class CourseContentError(Exception):
    """Raised when course content output cannot be trusted."""


PHASE4_RAG_RECOMMENDED_LIST_COUNTS: dict[str, int] = {
    "learning_objectives": 1,
    "sections": 2,
    "sections[].common_mistakes": 1,
    "examples": 1,
    "examples.steps": 2,
    "case_study.steps": 2,
    "hands_on_task.steps": 2,
    "hands_on_task.deliverables": 1,
    "hands_on_task.acceptance_criteria": 1,
    "check_questions": 1,
    "common_misunderstandings": 1,
    "lecture_notes.key_points": 1,
    "lecture_notes.examples": 1,
    "slide_outline": 0,
    "hands_on_guide.steps": 2,
    "hands_on_guide.deliverables": 1,
    "hands_on_guide.acceptance_criteria": 1,
}
PHASE4_RAG_TEXT_BUDGETS: dict[str, int] = {
    "title_or_term_chars": 60,
    "short_list_item_chars": 70,
    "intro_chars": 140,
    "section_explanation_chars": 200,
    "example_or_case_description_chars": 140,
    "scenario_or_example_chars": 120,
    "summary_chars": 130,
    "next_step_chars": 100,
    "lecture_notes_body_chars": 280,
}
PHASE4_RAG_GENERATION_TARGETS: dict[str, int] = {
    "intro_chars": 120,
    "section_explanation_chars": 170,
    "why_it_matters_chars": 100,
    "code_chars": 200,
    "example_step_chars": 60,
    "summary_chars": 90,
}
PHASE4_RAG_REPAIR_COMPACTION_MAX_OVERRUN_CHARS = 40
PHASE4_RAG_PRIMARY_COMPACTION_MAX_OVERRUN_BY_FIELD: dict[str, int] = {
    "lecture_notes.body": 180,
}
PHASE4_RAG_COMPETITION_PRIMARY_COMPACTION_MAX_OVERRUN_BY_FIELD: dict[str, int] = {
    # Competition-local has no model-repair allowance. This remains prose-only:
    # code fields still have no compaction path and the final schema is unchanged.
    "summary": 60,
}
PHASE4_RAG_REPAIR_COMPACTION_MAX_OVERRUN_BY_FIELD: dict[str, int] = {
    "sections.[].explanation": 120,
    "lecture_notes.body": 180,
}
PHASE4_RAG_MAX_ESTIMATED_PAYLOAD_TOKENS = 2800

PHASE4_RAG_CONTENT_PROMPT = f"""You are EduAGent's Phase 4 RAG course content Agent.
Return exactly one compact, complete, single-chapter JSON object. No Markdown,
code fences, prose, explanations, multiple chapters, wrapper objects, or extra
fields.

Top-level field order:
"chapter_title","content_type","learning_objectives","intro","sections",
"examples","case_study","hands_on_task","check_questions","summary",
"common_misunderstandings","next_step_suggestion","lecture_notes",
"slide_outline","hands_on_guide","learner_segment","knowledge_tags","source",
"fallback_used","used_chunk_ids".

Nested required fields:
sections[]: "section_title","explanation","why_it_matters","usage_scenario",
"example","common_mistakes","key_terms".
examples[]: "example_type","title","description","steps","code".
examples[].code may be null for case examples.
examples[].example_type must be exactly "case" or "code" in English lowercase;
never output "example", "demo", "practice", Chinese labels, or any other value.
case_study: "title","description","steps","expected_result".
hands_on_task: "title","description","steps","deliverables","acceptance_criteria".
lecture_notes: "title","body","key_points","examples".
lecture_notes.examples must be a JSON string array with exactly 1 non-empty
string item, max 160 chars. Do not output an object, do not output
{{"title":...,"description":...}}, and do not output a nested array.
Compact valid shape: {{"lecture_notes":{{"examples":["一个简短的课堂示例"]}}}}.
hands_on_guide: "scenario","steps","deliverables","acceptance_criteria".

List counts, use exactly these targets:
learning_objectives={PHASE4_RAG_RECOMMENDED_LIST_COUNTS["learning_objectives"]};
sections={PHASE4_RAG_RECOMMENDED_LIST_COUNTS["sections"]};
examples={PHASE4_RAG_RECOMMENDED_LIST_COUNTS["examples"]};
examples.steps={PHASE4_RAG_RECOMMENDED_LIST_COUNTS["examples.steps"]};
sections[].common_mistakes={PHASE4_RAG_RECOMMENDED_LIST_COUNTS["sections[].common_mistakes"]};
case_study.steps={PHASE4_RAG_RECOMMENDED_LIST_COUNTS["case_study.steps"]};
hands_on_task.steps={PHASE4_RAG_RECOMMENDED_LIST_COUNTS["hands_on_task.steps"]};
hands_on_task.deliverables={PHASE4_RAG_RECOMMENDED_LIST_COUNTS["hands_on_task.deliverables"]};
hands_on_task.acceptance_criteria={PHASE4_RAG_RECOMMENDED_LIST_COUNTS["hands_on_task.acceptance_criteria"]};
check_questions={PHASE4_RAG_RECOMMENDED_LIST_COUNTS["check_questions"]};
common_misunderstandings={PHASE4_RAG_RECOMMENDED_LIST_COUNTS["common_misunderstandings"]};
lecture_notes.key_points={PHASE4_RAG_RECOMMENDED_LIST_COUNTS["lecture_notes.key_points"]};
lecture_notes.examples={PHASE4_RAG_RECOMMENDED_LIST_COUNTS["lecture_notes.examples"]};
slide_outline={PHASE4_RAG_RECOMMENDED_LIST_COUNTS["slide_outline"]};
hands_on_guide.steps={PHASE4_RAG_RECOMMENDED_LIST_COUNTS["hands_on_guide.steps"]};
hands_on_guide.deliverables={PHASE4_RAG_RECOMMENDED_LIST_COUNTS["hands_on_guide.deliverables"]};
hands_on_guide.acceptance_criteria={PHASE4_RAG_RECOMMENDED_LIST_COUNTS["hands_on_guide.acceptance_criteria"]}.

Text budgets are character targets, not token counts:
titles/terms <= {PHASE4_RAG_TEXT_BUDGETS["title_or_term_chars"]};
list items/steps/questions <= {PHASE4_RAG_TEXT_BUDGETS["short_list_item_chars"]};
intro <= {PHASE4_RAG_TEXT_BUDGETS["intro_chars"]};
sections[].why_it_matters <= 140;
section.explanation <= {PHASE4_RAG_TEXT_BUDGETS["section_explanation_chars"]};
descriptions <= {PHASE4_RAG_TEXT_BUDGETS["example_or_case_description_chars"]};
scenarios/examples <= {PHASE4_RAG_TEXT_BUDGETS["scenario_or_example_chars"]};
summary <= {PHASE4_RAG_TEXT_BUDGETS["summary_chars"]};
next_step_suggestion <= {PHASE4_RAG_TEXT_BUDGETS["next_step_chars"]};
lecture_notes.body <= {PHASE4_RAG_TEXT_BUDGETS["lecture_notes_body_chars"]}.
examples[].code <= 300 chars, target <= {PHASE4_RAG_GENERATION_TARGETS["code_chars"]};
use one minimal runnable or pseudocode snippet only, not a full service,
project, multi-class implementation, or alternatives. If a compact snippet is
not essential or cannot fit, use example_type "case" and code null.
Safer generation targets: intro <= {PHASE4_RAG_GENERATION_TARGETS["intro_chars"]};
sections[].explanation <= {PHASE4_RAG_GENERATION_TARGETS["section_explanation_chars"]};
sections[].why_it_matters <= {PHASE4_RAG_GENERATION_TARGETS["why_it_matters_chars"]};
examples[].steps[] <= {PHASE4_RAG_GENERATION_TARGETS["example_step_chars"]};
summary <= {PHASE4_RAG_GENERATION_TARGETS["summary_chars"]}. If near budget,
compress sentences instead of omitting any trailing required field.
Summary priority: use one short paragraph, target <= {PHASE4_RAG_GENERATION_TARGETS["summary_chars"]},
never exceed {PHASE4_RAG_TEXT_BUDGETS["summary_chars"]}. When close to the
budget, compress summary first; never omit later required fields.

Single-item arrays must use JSON arrays exactly:
{{"deliverables":["一个交付物"],"acceptance_criteria":["一个可验证验收条件"]}}.
Apply that shape to hands_on_task and hands_on_guide. Do not output a scalar
string, object, or multiple items for those fields.

Content rules:
- Schema validity includes field completeness, exact list counts, and every
  max-length budget. 不得因篇幅省略后部必填字段，也不得超出字段长度预算.
- Keep every text short but meaningful; do not repeat learning objectives.
- Do not add sections, examples, steps, questions, or misunderstandings beyond
  the target counts.
- Keep explanations in description fields; do not put long comments or
  explanations inside examples[].code.
- Do not split one concept into near-duplicate sections.
- Keep sections[].key_terms as compact terms from the request knowledge_tags.
- If output feels long, shorten explanations before any trailing required field.
- Copy learner_segment and knowledge_tags exactly from the request; source is
  "llm" and fallback_used is false.
- beginner: intuitive concepts and step-by-step operation.
- backend_developer: implementation, APIs, debugging, engineering trade-offs.
- knowledge_operator: document governance, quality workflow, evaluation, and
  permission boundaries.
- knowledge_tags are course-structure labels only, never evidence.
- MUST include used_chunk_ids: a JSON string array of chunk IDs that your
  content actually references. Pick 2-4 chunk IDs from the evidence_generation
  block in the request payload that best support this chapter's content.
- Do NOT include chunk_id inside sections, examples, case_study, or any other
  nested field — only include used_chunk_ids at the top level.
- Do not create PPT schema or metadata; slide_outline must be [].
"""


# __PAGE_LEVEL_HELPERS_ANCHOR__


class CourseContentAgent:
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
        payload: CourseContentRequest | dict[str, Any],
    ) -> dict[str, Any]:
        request = CourseContentRequest.model_validate(payload)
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
        except (CourseContentError, ValidationError) as exc:
            fallback_exc = exc
            logger.warning(
                "Course content LLM agent failed; falling back to rules",
                extra={
                    "error_type": exc.__class__.__name__,
                    "error_code": _safe_course_content_failure_code(exc),
                },
            )
        except Exception as exc:
            if is_fail_closed_provider_observer_error(exc):
                raise
            fallback_exc = exc
            logger.warning(
                "Unexpected course content LLM agent failure; falling back to rules",
                extra={
                    "error_type": exc.__class__.__name__,
                    "error_code": _safe_course_content_failure_code(exc),
                },
            )
        fallback = generate_course_content_by_rules(request)
        if fallback_exc is not None:
            safe_code = _safe_course_content_failure_code(fallback_exc)
            fallback["fallback_reason"] = safe_code
            # Fallback payloads can become AgentLog records.  Keep a stable code
            # only; provider bodies and Pydantic renderings must never be stored.
            fallback["error_message"] = safe_code
        return fallback

    def generate_page_level(
        self,
        payload: CourseContentRequest | dict[str, Any],
    ) -> dict[str, Any]:
        """Assemble one chapter from several small page-level LLM calls.

        Whole-chapter non-streaming calls hang on SiliconFlow; see
        course_content_page_gen for the part-wise strategy and evidence.
        """
        from app.agents.course_content_page_gen import (
            generate_page_level as _page_level_driver,
        )

        return _page_level_driver(self, payload)

    async def _generate_with_llm(self, request: CourseContentRequest) -> dict[str, Any]:
        settings = get_settings()
        request_json = json.dumps(_content_request_payload(request), ensure_ascii=False)
        thinking_kwargs = _course_content_thinking_kwargs(
            request,
            disable_thinking=self.disable_thinking,
        )
        response_text = await self.llm_chat(
            messages=[
                {"role": "system", "content": _content_prompt_for(request)},
                {
                    "role": "user",
                    "content": f"请生成以下单个章节内容，并只返回 JSON：{request_json}",
                },
            ],
            max_tokens=min(settings.llm_max_tokens, 8192),
            temperature=settings.llm_temperature,
            response_format="json_object",
            raise_on_error=True,
            **thinking_kwargs,
        )
        if response_text is None:
            raise CourseContentError("course content LLM service returned no content")
        try:
            parsed = _parse_content_for_request(response_text, request)
        except (CourseContentError, ValidationError) as exc:
            compacted = _try_parse_phase4_rag_primary_residual_lengths(
                response_text,
                request,
                exc,
                competition_mode=self.competition_mode,
            )
            if compacted is not None:
                parsed = compacted
            else:
                return await self._repair_course_content_response(
                    request=request,
                    original_response=response_text,
                    original_error=exc,
                    settings=settings,
                )
        parsed["source"] = "llm"
        parsed["fallback_used"] = False
        schema = (
            RagCourseContentResponse
            if _is_phase4_rag_request(request)
            else CourseContentResponse
        )
        return schema.model_validate(parsed).model_dump()

    async def _repair_course_content_response(
        self,
        *,
        request: CourseContentRequest,
        original_response: str,
        original_error: BaseException,
        settings: Any,
    ) -> dict[str, Any]:
        # This excerpt is intentionally transient: it is supplied to at most one
        # repair request below and is never attached to an exception, log, or
        # returned fallback payload.
        original_excerpt = _safe_response_excerpt(original_response)
        logger.warning(
            "Course content LLM response failed schema validation",
            extra=_course_content_safe_log_context(
                original_error,
                validation_metadata=getattr(original_error, "validation_metadata", None),
            ),
        )

        original_finish_reason = llm_finish_reason_for_content(original_response)
        generation_unit_id = _phase4_rag_generation_unit_id(request)
        validation_metadata = getattr(original_error, "validation_metadata", None)
        if not isinstance(validation_metadata, dict) and _is_phase4_rag_request(request):
            validation_metadata = _phase4_rag_content_validation_metadata(
                original_response,
                finish_reason=original_finish_reason,
                repair_eligible=True,
                repair_invoked=False,
                repair_decision_reason="eligible",
                generation_unit_id=generation_unit_id,
            )
        if isinstance(validation_metadata, dict):
            validation_metadata = _phase4_rag_update_repair_decision_metadata(
                validation_metadata,
                repair_eligible=True,
                repair_invoked=False,
                repair_decision_reason="requested",
                repair_requested=True,
            )
            setattr(original_error, "validation_metadata", validation_metadata)
            record_structured_output_metadata(validation_metadata)
        repair_prompt = _build_course_content_repair_prompt(
            request=request,
            validation_error=(
                _phase4_rag_repair_validation_summary(
                    validation_metadata,
                    fallback=_safe_course_content_failure_code(original_error),
                )
                if _is_phase4_rag_request(request)
                else _safe_course_content_failure_code(original_error)
            ),
            raw_response_excerpt=(
                _phase4_rag_invalid_output_summary(
                    original_response,
                    validation_metadata=validation_metadata,
                )
                if _is_phase4_rag_request(request)
                else original_excerpt
            ),
            length_instructions=(
                _phase4_rag_string_length_repair_instructions(validation_metadata)
                if _is_phase4_rag_request(request)
                else ""
            ),
            list_count_instructions=(
                _phase4_rag_list_count_repair_instructions(validation_metadata)
                if _is_phase4_rag_request(request)
                else ""
            ),
        )
        try:
            repair_response = await call_model_repair(
                self.llm_chat,
                messages=[
                    {"role": "system", "content": _content_prompt_for(request)},
                    {"role": "user", "content": repair_prompt},
                ],
                max_tokens=min(settings.llm_max_tokens, 8192),
                temperature=0,
                response_format="json_object",
                raise_on_error=True,
                **_course_content_thinking_kwargs(
                    request,
                    disable_thinking=self.disable_thinking,
                ),
            )
        except Exception as repair_exc:
            repair_status = get_last_model_repair_status()
            if isinstance(validation_metadata, dict):
                validation_metadata = _phase4_rag_update_repair_decision_metadata(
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
                    pre_http_exception=repair_exc,
                )
                setattr(original_error, "validation_metadata", validation_metadata)
                record_structured_output_metadata(validation_metadata)
            raise
        repair_status = get_last_model_repair_status()
        if repair_response is None:
            repair_error = CourseContentError("course content repair returned no content")
            if isinstance(validation_metadata, dict):
                validation_metadata = _phase4_rag_update_repair_decision_metadata(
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
            raise repair_error from original_error
        try:
            repaired = _parse_content_for_request(
                repair_response,
                request,
                allow_string_compaction=True,
                repair_string_compaction=True,
                competition_mode=self.competition_mode,
            )
        except (CourseContentError, ValidationError) as repair_exc:
            if isinstance(validation_metadata, dict):
                repair_metadata = _phase4_rag_content_validation_metadata(
                    repair_response,
                    finish_reason=llm_finish_reason_for_content(repair_response),
                    allow_string_compaction=True,
                    repair_string_compaction=True,
                    repair_eligible=True,
                    repair_invoked=bool(repair_status.get("repair_dispatch_observed")),
                    repair_decision_reason="repair_response_invalid",
                    generation_unit_id=generation_unit_id,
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
                repair_metadata["repair_error_delta"] = (
                    _phase4_rag_repair_error_delta(
                        validation_metadata,
                        repair_metadata,
                    )
                )
                repair_metadata = _limit_phase4_rag_validation_metadata(
                    repair_metadata
                )
                setattr(repair_exc, "validation_metadata", repair_metadata)
                record_structured_output_metadata(repair_metadata)
            logger.warning(
                "Course content LLM schema repair failed; falling back to rules",
                extra=_course_content_safe_log_context(
                    repair_exc,
                    validation_metadata=getattr(repair_exc, "validation_metadata", None),
                ),
            )
            if not getattr(repair_exc, "_course_content_repair_retried", False):
                # One more repair round with the newest error output; V4-class
                # models are probabilistic and a second pass usually fixes the
                # remaining constraint violation.
                retry_exc = repair_exc
                setattr(retry_exc, "_course_content_repair_retried", True)
                try:
                    return await self._repair_course_content_response(
                        request=request,
                        original_response=repair_response,
                        original_error=retry_exc,
                        settings=settings,
                    )
                except Exception:
                    pass  # second repair failed too; fall through to the raise below
            raise repair_exc from original_error

        logger.info(
            "Course content LLM schema repair success",
            extra={
                "agent_name": "course_content_agent",
                "event": "llm_schema_repair_success",
            },
        )
        repaired["source"] = "llm"
        repaired["fallback_used"] = False
        if isinstance(validation_metadata, dict):
            repair_metadata = _phase4_rag_content_validation_metadata(
                repair_response,
                finish_reason=llm_finish_reason_for_content(repair_response),
                allow_string_compaction=True,
                repair_string_compaction=True,
                repair_eligible=False,
                repair_invoked=bool(repair_status.get("repair_dispatch_observed")),
                repair_decision_reason="repair_applied",
                generation_unit_id=generation_unit_id,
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
            repair_metadata["repair_error_delta"] = _phase4_rag_repair_error_delta(
                validation_metadata,
                repair_metadata,
            )
            repair_metadata = _limit_phase4_rag_validation_metadata(repair_metadata)
            record_structured_output_metadata(repair_metadata)
        if (
            original_finish_reason in {"length", "max_tokens"}
            or getattr(original_error, "partial_output", False)
        ):
            mark_partial_output_recovered()
        schema = (
            RagCourseContentResponse
            if _is_phase4_rag_request(request)
            else CourseContentResponse
        )
        return schema.model_validate(repaired).model_dump()


def parse_course_content_response(
    response_text: str,
    *,
    finish_reason: str | None = None,
) -> dict[str, Any]:
    cleaned_text = strip_think_blocks(response_text)
    try:
        result = parse_and_validate_structured_output(
            cleaned_text,
            schema=CourseContentResponse,
            finish_reason=finish_reason,
            normalizer=lambda parsed: _normalize_content(
                parsed,
                source="llm",
                fallback_used=False,
            ),
        )
    except CourseContentError as error:
        error.fallback_reason = "schema_validation_failed"
        error.partial_output = True
        record_structured_output_failure(
            fallback_reason="schema_validation_failed",
            partial_output=True,
        )
        raise
    record_structured_output_result(result)
    if result.value is None:
        error = CourseContentError(
            f"course content output rejected: {result.fallback_reason}"
        )
        error.fallback_reason = result.fallback_reason
        error.partial_output = result.partial_output
        raise error
    return result.value


def _build_course_content_repair_prompt(
    *,
    request: CourseContentRequest,
    validation_error: str,
    raw_response_excerpt: str,
    length_instructions: str = "",
    list_count_instructions: str = "",
) -> str:
    request_json = json.dumps(_content_request_payload(request), ensure_ascii=False)
    if _is_phase4_rag_request(request):
        request_summary = _phase4_rag_repair_request_summary(request)
        list_count_block = (
            f"List count repair instructions:\n{list_count_instructions}\n"
            if list_count_instructions
            else ""
        )
        length_block = (
            f"String length repair instructions:\n{length_instructions}\n"
            if length_instructions
            else ""
        )
        return (
            "The prior Phase 4 RAG content JSON failed schema validation.\n"
            "Canonical request JSON (contains exactly one evidence_generation "
            f"block):\n{request_json}\n"
            "Repair instruction block:\n"
            f"Validation summary: {validation_error}\n"
            f"{length_block}"
            f"{list_count_block}"
            f"Invalid JSON summary: {raw_response_excerpt}\n"
            f"Safe request summary without grounding: {request_summary}\n"
            "Return one complete valid JSON object only. Only modify the listed "
            "failed fields, except an over-budget examples.N.code repair may also "
            "set the sibling examples.N.example_type to \"case\" when code is "
            "set to null; preserve every other valid field value and structure. "
            "For any field with observed_length and max_length, rewrite that "
            "specific field to target length or less; do not copy the original "
            "over-budget wording verbatim. The target length is binding: count "
            "characters before returning and shorten again if a listed field is "
            "above target. If the Invalid JSON summary shows null for a listed "
            "over-budget non-code string field, that previous value was redacted "
            "for repair safety; return a concise non-empty JSON string for that "
            "field, not null. For code fields, keep a compact JSON string "
            "snippet instead of prose or a full application; "
            "if a compact code value cannot be guaranteed, set that code field "
            "to null. "
            "For any field with observed_count, min_count, and max_count, "
            "reorganize that failing list to exactly max_count complete items. "
            "Preserve all substantive workflow content, but do not output more "
            "than max_count list items; combine tightly related actions inside "
            "one step string when needed. "
            "Do not rewrite or expand the whole chapter, do not omit trailing "
            "fields, and do not add extra fields. summary must be one short "
            f"paragraph, <= {PHASE4_RAG_TEXT_BUDGETS['summary_chars']} chars, "
            f"prefer <= {PHASE4_RAG_GENERATION_TARGETS['summary_chars']} chars. "
            "lecture_notes.examples must be a JSON array containing exactly one "
            "non-empty string, max 160 chars; do not return an object, "
            "{\"title\":...,\"description\":...}, or a nested array. "
            "Preserve learner_segment and fixed knowledge_tags exactly. "
            "Use section_title/explanation, "
            "examples.description, check_questions as strings, required "
            "case_study.expected_result, lecture_notes object, empty "
            "slide_outline, and hands_on_guide object; slide_outline must be empty. "
            "Do not add chunk_id, citation, "
            "retrieval evidence, knowledge_insufficient, metadata, wrapper objects, "
            "extra fields, or any PPT schema."
        )
    required_fields = ", ".join(REQUIRED_LLM_CONTENT_FIELDS)
    return (
        "上一次课程内容 Agent 输出未通过后端 schema 校验。\n"
        f"校验错误：{validation_error}\n"
        f"必填顶层字段：{required_fields}\n"
        f"原始输出摘要（已截断）：{raw_response_excerpt}\n"
        f"章节输入：{request_json}\n\n"
        "请只返回修正后的 JSON 对象，不输出 Markdown，不输出代码块，不输出解释文本。"
        "只补齐旧 schema 必填字段，不要改变章节语义，不要生成测验题。"
        "sections 必须是数组，且每项包含 section_title、explanation、why_it_matters、"
        "usage_scenario、example、common_mistakes、key_terms。"
        "lecture_notes、至少 4 页 slide_outline 和 hands_on_guide 必须由模型直接提供。"
        "后端不会补写正文、讲义、课件、讲者备注或实操指南。"
    )


def _phase4_rag_invalid_output_summary(
    response_text: str,
    *,
    validation_metadata: Mapping[str, Any] | None = None,
) -> str:
    try:
        parsed = _extract_json_object(strip_think_blocks(response_text))
    except CourseContentError:
        return f"invalid_output_excerpt={_safe_response_excerpt(response_text)}"
    try:
        parsed = _strip_runtime_grounding_blocks_for_repair_summary(parsed)
        _phase4_rag_sanitize_invalid_output_for_repair_summary(
            parsed,
            validation_metadata=validation_metadata,
        )
        canonical = json.dumps(
            parsed,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    except TypeError:
        return f"invalid_output_excerpt={_safe_response_excerpt(response_text)}"
    if len(canonical.encode("utf-8")) <= RAG_INVALID_JSON_BYTE_LIMIT:
        return f"complete_canonical_invalid_json={canonical}"
    return f"invalid_output_excerpt={_safe_response_excerpt(canonical)}"


def _phase4_rag_sanitize_invalid_output_for_repair_summary(
    value: Any,
    *,
    validation_metadata: Mapping[str, Any] | None,
) -> None:
    for field_path in _phase4_rag_string_length_field_paths(validation_metadata):
        _phase4_rag_set_path_value(value, field_path, None)
        example_type_path = _phase4_rag_example_type_path_for_code_path(field_path)
        if example_type_path:
            _phase4_rag_set_path_value(value, example_type_path, "case")


def _phase4_rag_string_length_field_paths(
    metadata: Mapping[str, Any] | None,
) -> tuple[str, ...]:
    if not isinstance(metadata, Mapping):
        return ()
    errors = metadata.get("validation_errors")
    if not _is_non_string_sequence(errors):
        return ()
    paths: list[str] = []
    for item in errors:
        if not isinstance(item, Mapping):
            continue
        field_path = _safe_field_path_for_summary(item.get("field_path"))
        if _safe_error_token(item.get("error_type")) == "string_too_long":
            paths.append(field_path)
    return tuple(dict.fromkeys(paths))


def _phase4_rag_set_path_value(value: Any, field_path: str, replacement: Any) -> None:
    current = value
    parts = [part for part in field_path.split(".") if part]
    for part in parts[:-1]:
        if isinstance(current, Mapping):
            current = current.get(part)
        elif isinstance(current, list) and part.isdigit():
            index = int(part)
            if not 0 <= index < len(current):
                return
            current = current[index]
        else:
            return
    if not parts:
        return
    leaf = parts[-1]
    if isinstance(current, dict):
        current[leaf] = replacement
    elif isinstance(current, list) and leaf.isdigit():
        index = int(leaf)
        if 0 <= index < len(current):
            current[index] = replacement


def _phase4_rag_example_type_path_for_code_path(field_path: str) -> str:
    parts = [part for part in field_path.split(".") if part]
    if (
        len(parts) >= 3
        and parts[-1] == "code"
        and parts[-3] == "examples"
        and parts[-2].isdigit()
    ):
        return ".".join([*parts[:-1], "example_type"])
    return ""


def _strip_runtime_grounding_blocks_for_repair_summary(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            key: _strip_runtime_grounding_blocks_for_repair_summary(item)
            for key, item in value.items()
            if key != "evidence_generation"
        }
    if _is_non_string_sequence(value):
        return [
            _strip_runtime_grounding_blocks_for_repair_summary(item)
            for item in value
        ]
    return value


def _phase4_rag_repair_request_summary(request: CourseContentRequest) -> str:
    summary = request.model_dump(
        include={
            "course_title",
            "module_title",
            "chapter_title",
            "chapter_goal",
            "content_type",
            "difficulty",
            "learner_segment",
            "knowledge_tags",
        }
    )
    return json.dumps(summary, ensure_ascii=False, sort_keys=True)


def _phase4_rag_list_count_repair_instructions(
    metadata: Mapping[str, Any] | None,
) -> str:
    if not isinstance(metadata, Mapping):
        return ""
    errors = metadata.get("validation_errors")
    if not _is_non_string_sequence(errors):
        return ""
    instructions: list[str] = []
    for item in errors:
        if not isinstance(item, Mapping):
            continue
        observed_count = item.get("observed_count")
        max_count = item.get("max_count")
        field_path = _safe_field_path_for_summary(item.get("field_path"))
        if not (
            isinstance(observed_count, int)
            and not isinstance(observed_count, bool)
            and isinstance(max_count, int)
            and not isinstance(max_count, bool)
        ):
            continue
        instructions.append(
            f"{field_path}必须恰好{max_count}项，当前为{observed_count}项。"
        )
        if len(instructions) >= RAG_VALIDATION_ISSUE_LIMIT:
            break
    return "\n".join(instructions)


def _phase4_rag_string_length_repair_instructions(
    metadata: Mapping[str, Any] | None,
) -> str:
    if not isinstance(metadata, Mapping):
        return ""
    errors = metadata.get("validation_errors")
    if not _is_non_string_sequence(errors):
        return ""
    instructions: list[str] = []
    for item in errors:
        if not isinstance(item, Mapping):
            continue
        if _safe_error_token(item.get("error_type")) != "string_too_long":
            continue
        observed_length = item.get("observed_length")
        max_length = item.get("max_length")
        field_path = _safe_field_path_for_summary(item.get("field_path"))
        if not (
            isinstance(observed_length, int)
            and not isinstance(observed_length, bool)
            and isinstance(max_length, int)
            and not isinstance(max_length, bool)
            and max_length > 0
        ):
            continue
        target_length = _phase4_rag_repair_target_length(field_path, max_length)
        normalized = _phase4_rag_normalized_field_path(field_path)
        if normalized == "examples.[].code":
            example_type_path = _phase4_rag_example_type_path_for_code_path(field_path)
            case_suffix = (
                f" and set {example_type_path} to \"case\""
                if example_type_path
                else ""
            )
            instructions.append(
                f"{field_path} must be <= {max_length} chars; "
                f"current={observed_length}; target<={target_length}. "
                f"Default safe repair: set {field_path} to null{case_suffix}. "
                "Keep code only if you can count and guarantee the final JSON "
                "string is at or below target length. If keeping code, use one "
                "compact code or pseudocode snippet; prefer 2-4 short lines, "
                "drop comments, logging, full app bootstrap, alternatives, "
                "imports when not essential, and Markdown fences. Do not copy "
                "the previous code."
            )
        elif normalized == "summary":
            instructions.append(
                f"{field_path} must be <= {max_length} chars; "
                f"current={observed_length}; target<={target_length}. "
                "Rewrite summary as one concise sentence, no list, at most two "
                "core ideas, and count characters before returning. If the "
                "invalid JSON summary shows null here, treat it as a redacted "
                "over-budget value."
            )
        elif normalized == "sections.[].explanation":
            instructions.append(
                f"{field_path} must be <= {max_length} chars; "
                f"current={observed_length}; target<={target_length}. "
                "Rewrite this explanation as 1-2 concise sentences with one "
                "concrete teaching point; avoid background expansion, step "
                "lists, and repeated examples. Count characters before "
                "returning. If the invalid JSON summary shows null here, treat "
                "it as a redacted over-budget value."
            )
        else:
            instructions.append(
                f"{field_path} must be <= {max_length} chars; "
                f"current={observed_length}; target<={target_length}. "
                "Rewrite only this field as a shorter complete non-empty string; "
                "if the invalid JSON summary shows null here, treat it as a "
                "redacted over-budget value."
            )
        if len(instructions) >= RAG_VALIDATION_ISSUE_LIMIT:
            break
    return "\n".join(instructions)


def _phase4_rag_repair_target_length(field_path: str, max_length: int) -> int:
    normalized = _phase4_rag_normalized_field_path(field_path)
    targets = {
        "intro": PHASE4_RAG_GENERATION_TARGETS["intro_chars"],
        "sections.[].explanation": PHASE4_RAG_GENERATION_TARGETS[
            "section_explanation_chars"
        ],
        "sections.[].why_it_matters": PHASE4_RAG_GENERATION_TARGETS[
            "why_it_matters_chars"
        ],
        "examples.[].code": PHASE4_RAG_GENERATION_TARGETS["code_chars"],
        "summary": PHASE4_RAG_GENERATION_TARGETS["summary_chars"],
        "lecture_notes.body": max(1, max_length - 40),
        "common_misunderstandings.[]": max(1, (max_length * 9) // 10),
    }
    return min(max_length, int(targets.get(normalized, max(1, (max_length * 9) // 10))))


def _phase4_rag_normalized_field_path(field_path: str) -> str:
    return re.sub(r"\.\d+(\.|$)", r".[].", field_path).replace("..", ".").strip(".")


def _phase4_rag_generation_unit_id(request: CourseContentRequest) -> str | None:
    evidence_generation = request.evidence_generation
    if not isinstance(evidence_generation, Mapping):
        return None
    return _safe_generation_unit_id(evidence_generation.get("generation_unit_id"))


def _is_phase4_rag_request(request: CourseContentRequest) -> bool:
    return request.learner_segment is not None and is_rag_topic(
        request.course_title,
        request.module_title,
        request.chapter_title,
        request.chapter_goal,
    )


def _is_phase4_rag_content_generation_unit(request: CourseContentRequest) -> bool:
    if not _is_phase4_rag_request(request):
        return False
    return _phase4_rag_generation_unit_id(request) is not None


def _course_content_thinking_kwargs(
    request: CourseContentRequest,
    *,
    disable_thinking: bool = False,
) -> dict[str, str]:
    if disable_thinking or _is_phase4_rag_content_generation_unit(request):
        return {"thinking_mode": "disabled_if_supported"}
    return {}


def _content_request_payload(request: CourseContentRequest) -> dict[str, Any]:
    if _is_phase4_rag_request(request):
        return request.model_dump()
    return request.model_dump(
        exclude={"learner_segment", "knowledge_tags", "evidence_generation"}
    )


def _content_prompt_for(request: CourseContentRequest) -> str:
    if not _is_phase4_rag_request(request):
        return COURSE_CONTENT_SYSTEM_PROMPT
    return PHASE4_RAG_CONTENT_PROMPT


def _normalize_phase4_rag_content(
    value: Any,
    *,
    allow_string_compaction: bool = False,
    repair_string_compaction: bool = False,
    competition_mode: bool = False,
) -> dict[str, Any]:
    normalized, _ = _normalize_phase4_rag_content_with_markers(
        value,
        allow_string_compaction=allow_string_compaction,
        repair_string_compaction=repair_string_compaction,
        competition_mode=competition_mode,
    )
    return normalized


def _normalize_phase4_rag_content_with_markers(
    value: Any,
    *,
    allow_string_compaction: bool = False,
    repair_string_compaction: bool = False,
    competition_mode: bool = False,
) -> tuple[dict[str, Any], list[str]]:
    if not isinstance(value, dict):
        raise CourseContentError("RAG content output must be an object")
    normalized = dict(value)
    conversions: list[str] = []
    _normalize_phase4_rag_section_aliases(normalized, conversions=conversions)
    _normalize_phase4_rag_example_aliases(normalized, conversions=conversions)
    _normalize_phase4_rag_check_questions(normalized, conversions=conversions)
    _normalize_phase4_rag_common_misunderstanding_items(
        normalized,
        conversions=conversions,
    )
    _normalize_phase4_rag_singleton_list_aliases(normalized, conversions=conversions)
    _normalize_phase4_rag_slide_outline_alias(normalized, conversions=conversions)
    if allow_string_compaction:
        _compact_phase4_rag_overlength_strings(
            normalized,
            conversions=conversions,
            repair_string_compaction=repair_string_compaction,
            competition_mode=competition_mode,
        )
    normalized["source"] = "llm"
    normalized["fallback_used"] = False
    if conversions:
        logger.info(
            "Phase 4 RAG content aliases normalized",
            extra={
                "agent_name": "course_content_agent",
                "event": "phase4_rag_content_alias_normalized",
                "conversions": conversions,
            },
        )
    return normalized, conversions


def _normalize_phase4_rag_section_aliases(
    normalized: dict[str, Any],
    *,
    conversions: list[str],
) -> None:
    sections = normalized.get("sections")
    if not isinstance(sections, list):
        return
    for index, section in enumerate(sections):
        if not isinstance(section, dict):
            continue
        _apply_missing_target_alias(
            section,
            target="section_title",
            alias="title",
            path=f"sections.{index}",
            conversions=conversions,
        )
        _apply_missing_target_alias(
            section,
            target="explanation",
            alias="content",
            path=f"sections.{index}",
            conversions=conversions,
        )


def _normalize_phase4_rag_example_aliases(
    normalized: dict[str, Any],
    *,
    conversions: list[str],
) -> None:
    examples = normalized.get("examples")
    if not isinstance(examples, list):
        return
    for index, example in enumerate(examples):
        if not isinstance(example, dict):
            continue
        _apply_missing_target_alias(
            example,
            target="description",
            alias="content",
            path=f"examples.{index}",
            conversions=conversions,
        )


def _normalize_phase4_rag_check_questions(
    normalized: dict[str, Any],
    *,
    conversions: list[str],
) -> None:
    questions = normalized.get("check_questions")
    if not isinstance(questions, list):
        return
    converted: list[Any] = []
    changed = False
    for index, item in enumerate(questions):
        if isinstance(item, str):
            converted.append(item)
            continue
        if isinstance(item, dict):
            text = _unique_question_text(item)
            if text is not None:
                converted.append(text)
                changed = True
                conversions.append(f"check_questions.{index}.object->check_questions.{index}")
                continue
        converted.append(item)
    if changed:
        normalized["check_questions"] = converted


def _normalize_phase4_rag_common_misunderstanding_items(
    normalized: dict[str, Any],
    *,
    conversions: list[str],
) -> None:
    items = normalized.get("common_misunderstandings")
    if not isinstance(items, list):
        return
    converted: list[Any] = []
    changed = False
    for index, item in enumerate(items):
        if not isinstance(item, dict):
            converted.append(item)
            continue
        extracted = _phase4_rag_string_from_common_misunderstanding(item)
        if extracted is None:
            converted.append(item)
            continue
        text, source_key = extracted
        converted.append(text)
        changed = True
        conversions.append(
            "object_text_extracted:common_misunderstandings."
            f"{index}:{source_key}"
        )
    if changed:
        normalized["common_misunderstandings"] = converted


def _phase4_rag_string_from_common_misunderstanding(
    item: Mapping[str, Any],
) -> tuple[str, str] | None:
    for key in (
        "misunderstanding",
        "misunderstanding_text",
        "mistake",
        "pitfall",
        "text",
        "title",
        "description",
        "content",
    ):
        value = item.get(key)
        if not isinstance(value, str):
            continue
        text = " ".join(value.strip().split())
        if text:
            return text, key
    return None


def _normalize_phase4_rag_slide_outline_alias(
    normalized: dict[str, Any],
    *,
    conversions: list[str],
) -> None:
    if "slides" not in normalized or normalized.get("slides") != []:
        return
    if "slide_outline" not in normalized:
        normalized["slide_outline"] = []
        conversions.append("slides->slide_outline")
    elif normalized.get("slide_outline") != []:
        return
    normalized.pop("slides", None)


_PHASE4_RAG_SINGLETON_LIST_FIELDS: tuple[tuple[str, str], ...] = (
    ("hands_on_task", "deliverables"),
    ("hands_on_task", "acceptance_criteria"),
    ("hands_on_guide", "deliverables"),
    ("hands_on_guide", "acceptance_criteria"),
)


def _normalize_phase4_rag_singleton_list_aliases(
    normalized: dict[str, Any],
    *,
    conversions: list[str],
) -> None:
    for container_key, field_key in _PHASE4_RAG_SINGLETON_LIST_FIELDS:
        container = normalized.get(container_key)
        if not isinstance(container, dict):
            continue
        value = container.get(field_key)
        if not isinstance(value, str):
            continue
        text = value.strip()
        if not text or len(text) > PHASE4_RAG_TEXT_BUDGETS["short_list_item_chars"]:
            continue
        container[field_key] = [text]
        conversions.append(
            f"scalar_string_to_singleton_list:{container_key}.{field_key}"
        )


def _apply_missing_target_alias(
    container: dict[str, Any],
    *,
    target: str,
    alias: str,
    path: str,
    conversions: list[str],
) -> None:
    if alias not in container:
        return
    alias_value = container[alias]
    if target not in container:
        container[target] = alias_value
        container.pop(alias, None)
        conversions.append(f"{path}.{alias}->{path}.{target}")
        return
    if _semantically_equal(container[target], alias_value):
        container.pop(alias, None)
        conversions.append(f"{path}.{alias}->removed_duplicate_alias")


def _compact_phase4_rag_overlength_strings(
    normalized: dict[str, Any],
    *,
    conversions: list[str],
    repair_string_compaction: bool = False,
    competition_mode: bool = False,
) -> None:
    _compact_phase4_rag_value(
        normalized,
        path="",
        conversions=conversions,
        repair_string_compaction=repair_string_compaction,
        competition_mode=competition_mode,
    )


def _compact_phase4_rag_value(
    value: Any,
    *,
    path: str,
    conversions: list[str],
    repair_string_compaction: bool = False,
    competition_mode: bool = False,
) -> None:
    if isinstance(value, dict):
        for key, child in list(value.items()):
            child_path = f"{path}.{key}" if path else str(key)
            if isinstance(child, str):
                limit = _phase4_max_length_for_path(child_path)
                original_length = len(child.strip())
                if not _phase4_rag_can_compact_length(
                    original_length,
                    limit,
                    field_path=child_path,
                    repair_string_compaction=repair_string_compaction,
                    competition_mode=competition_mode,
                ):
                    continue
                compacted = _compact_phase4_rag_text(child, limit)
                if compacted:
                    value[key] = compacted
                    conversions.append(
                        f"length_compacted:{child_path}:{original_length}->{len(compacted)}"
                    )
                continue
            _compact_phase4_rag_value(
                child,
                path=child_path,
                conversions=conversions,
                repair_string_compaction=repair_string_compaction,
                competition_mode=competition_mode,
            )
        return
    if isinstance(value, list):
        for index, child in enumerate(list(value)):
            child_path = f"{path}.{index}" if path else str(index)
            if isinstance(child, str):
                limit = _phase4_max_length_for_path(child_path)
                original_length = len(child.strip())
                if not _phase4_rag_can_compact_length(
                    original_length,
                    limit,
                    field_path=child_path,
                    repair_string_compaction=repair_string_compaction,
                    competition_mode=competition_mode,
                ):
                    continue
                compacted = _compact_phase4_rag_text(child, limit)
                if compacted:
                    value[index] = compacted
                    conversions.append(
                        f"length_compacted:{child_path}:{original_length}->{len(compacted)}"
                    )
                continue
            _compact_phase4_rag_value(
                child,
                path=child_path,
                conversions=conversions,
                repair_string_compaction=repair_string_compaction,
                competition_mode=competition_mode,
            )


def _phase4_rag_can_compact_length(
    observed_length: int,
    max_length: int | None,
    *,
    field_path: str | None = None,
    repair_string_compaction: bool = False,
    competition_mode: bool = False,
) -> bool:
    if max_length is None or max_length <= 0:
        return False
    overrun = observed_length - max_length
    max_overrun = PHASE4_RAG_REPAIR_COMPACTION_MAX_OVERRUN_CHARS
    if field_path:
        normalized = _phase4_rag_normalized_field_path(field_path)
        max_overrun = max(
            max_overrun,
            PHASE4_RAG_PRIMARY_COMPACTION_MAX_OVERRUN_BY_FIELD.get(
                normalized,
                max_overrun,
            ),
        )
        if competition_mode:
            max_overrun = max(
                max_overrun,
                PHASE4_RAG_COMPETITION_PRIMARY_COMPACTION_MAX_OVERRUN_BY_FIELD.get(
                    normalized,
                    max_overrun,
                ),
            )
    if repair_string_compaction and field_path:
        normalized = _phase4_rag_normalized_field_path(field_path)
        max_overrun = max(
            max_overrun,
            PHASE4_RAG_REPAIR_COMPACTION_MAX_OVERRUN_BY_FIELD.get(
                normalized,
                max_overrun,
            ),
        )
    return 0 < overrun <= max_overrun


def _try_parse_phase4_rag_primary_residual_lengths(
    response_text: str,
    request: CourseContentRequest,
    error: BaseException,
    *,
    competition_mode: bool = False,
) -> dict[str, Any] | None:
    if not _is_phase4_rag_request(request):
        return None
    metadata = getattr(error, "validation_metadata", None)
    if not _phase4_rag_all_errors_are_compactable_lengths(
        metadata,
        competition_mode=competition_mode,
    ):
        return None
    try:
        return _parse_content_for_request(
            response_text,
            request,
            allow_string_compaction=True,
            competition_mode=competition_mode,
        )
    except (CourseContentError, ValidationError):
        return None


def _phase4_rag_all_errors_are_compactable_lengths(
    metadata: Mapping[str, Any] | None,
    *,
    competition_mode: bool = False,
) -> bool:
    if not isinstance(metadata, Mapping):
        return False
    errors = metadata.get("validation_errors")
    if not _is_non_string_sequence(errors):
        return False
    saw_error = False
    for item in errors:
        if not isinstance(item, Mapping):
            return False
        saw_error = True
        if _safe_error_token(item.get("error_type")) != "string_too_long":
            return False
        observed_length = item.get("observed_length")
        max_length = item.get("max_length")
        if not (
            isinstance(observed_length, int)
            and not isinstance(observed_length, bool)
            and isinstance(max_length, int)
            and not isinstance(max_length, bool)
            and _phase4_rag_can_compact_length(
                observed_length,
                max_length,
                field_path=str(item.get("field_path") or ""),
                competition_mode=competition_mode,
            )
        ):
            return False
    return saw_error


def _compact_phase4_rag_text(value: str, max_length: int) -> str:
    text = " ".join(value.strip().split())
    if len(text) <= max_length:
        return text
    sentence = _first_sentence_excerpt(text, max_length=max_length)
    if sentence and len(sentence) <= max_length:
        return sentence
    return text[:max_length].rstrip()


def _semantically_equal(left: Any, right: Any) -> bool:
    try:
        return json.dumps(left, ensure_ascii=False, sort_keys=True) == json.dumps(
            right,
            ensure_ascii=False,
            sort_keys=True,
        )
    except TypeError:
        return left == right


def _unique_question_text(value: dict[str, Any]) -> str | None:
    candidates: list[str] = []
    for key in ("question", "text", "prompt", "content"):
        candidate = value.get(key)
        if isinstance(candidate, str) and candidate.strip():
            normalized = " ".join(candidate.strip().split())
            if normalized not in candidates:
                candidates.append(normalized)
    if len(candidates) == 1:
        return candidates[0]
    return None


def _phase4_rag_validation_summary(failure: Any | None) -> str:
    if failure is None:
        return "classification=unknown; error_count=0; field_errors=[]"
    entries: list[str] = []
    for issue in sorted(
        getattr(failure, "issues", ()),
        key=lambda item: (_field_path_text(getattr(item, "field_path", ())), getattr(item, "error_type", "")),
    ):
        field_path = _field_path_text(getattr(issue, "field_path", ()))
        error_type = _safe_error_token(getattr(issue, "error_type", "unknown"))
        expected = _phase4_expected_shape_for_path(field_path)
        entry = (
            f"field_path={field_path or '<root>'}; "
            f"error_type={error_type}; "
            f"expected={expected}"
        )
        if entry not in entries:
            entries.append(entry)
        if len(entries) >= RAG_VALIDATION_ISSUE_LIMIT:
            break
    summary = (
        f"classification={_safe_error_token(getattr(failure, 'classification', 'unknown'))}; "
        f"error_count={int(getattr(failure, 'error_count', len(entries)) or 0)}; "
        f"field_errors=[{'; '.join(entries)}]"
    )
    return _limit_utf8_bytes(summary, RAG_VALIDATION_SUMMARY_BYTE_LIMIT)


def _phase4_rag_repair_validation_summary(
    metadata: Mapping[str, Any] | None,
    *,
    fallback: str,
) -> str:
    if not isinstance(metadata, Mapping):
        return _limit_utf8_bytes(fallback, RAG_VALIDATION_SUMMARY_BYTE_LIMIT)
    entries: list[str] = []
    errors = metadata.get("validation_errors")
    if isinstance(errors, Sequence) and not isinstance(
        errors, str | bytes | bytearray
    ):
        for item in errors:
            if not isinstance(item, Mapping):
                continue
            field_path = _safe_field_path_for_summary(item.get("field_path"))
            error_type = _safe_error_token(item.get("error_type"))
            parts = [
                f"field_path={field_path}",
                f"error_type={error_type}",
            ]
            for key in (
                "observed_length",
                "max_length",
                "observed_count",
                "min_count",
                "max_count",
                "expected_type",
                "actual_type",
            ):
                value = item.get(key)
                if isinstance(value, int) and not isinstance(value, bool):
                    parts.append(f"{key}={value}")
                elif isinstance(value, str) and _safe_error_token(value) == value:
                    parts.append(f"{key}={value}")
            expected_literals = item.get("expected_literals")
            if isinstance(expected_literals, Sequence) and not isinstance(
                expected_literals, str | bytes | bytearray
            ):
                literals = [
                    _safe_error_token(value)
                    for value in expected_literals
                    if isinstance(value, str)
                ]
                if literals:
                    parts.append(f"expected_literals={'|'.join(literals)}")
            entries.append("; ".join(parts))
            if len(entries) >= RAG_VALIDATION_ISSUE_LIMIT:
                break
    if not entries:
        return _limit_utf8_bytes(fallback, RAG_VALIDATION_SUMMARY_BYTE_LIMIT)
    summary = (
        f"classification=schema_validation_error; "
        f"error_count={int(metadata.get('validation_error_count') or len(entries))}; "
        f"field_errors=[{'; '.join(entries)}]"
    )
    return _limit_utf8_bytes(summary, RAG_VALIDATION_SUMMARY_BYTE_LIMIT)


def _safe_field_path_for_summary(value: Any) -> str:
    text = str(value or "<root>").strip()
    if text == "<root>":
        return text
    parts = []
    for part in text.split("."):
        if part.isdigit():
            parts.append(part)
        else:
            parts.append(_safe_error_token(part))
    return ".".join(parts) or "<root>"


def _field_path_text(path: Any) -> str:
    if not isinstance(path, Sequence) or isinstance(path, str | bytes | bytearray):
        return ""
    return ".".join(str(part) for part in path if part is not None)


def _is_non_string_sequence(value: Any) -> bool:
    return isinstance(value, Sequence) and not isinstance(
        value, str | bytes | bytearray
    )


def _safe_error_token(value: Any) -> str:
    text = re.sub(r"[^a-zA-Z0-9_.-]+", "_", str(value).strip())
    return text[:80] or "unknown"


def _phase4_expected_shape_for_path(field_path: str) -> str:
    normalized = re.sub(r"\.\d+(\.|$)", r".[].", field_path).replace("..", ".").strip(".")
    exact = {
        "chapter_title": "non-empty string",
        "content_type": "full or summary",
        "learning_objectives": "2-5 non-empty strings",
        "intro": "non-empty string",
        "sections": "array with 3-6 section objects",
        "examples": "array of example objects",
        "case_study": "object with title, description, steps, expected_result",
        "case_study.expected_result": "required non-empty string",
        "hands_on_task": "object with title, description, steps, deliverables, acceptance_criteria",
        "check_questions": "array with 2-6 non-empty strings",
        "lecture_notes": "object with title, body, key_points, examples",
        "slide_outline": "empty list []",
        "hands_on_guide": "object with scenario, steps, deliverables, acceptance_criteria",
        "learner_segment": "request learner segment",
        "knowledge_tags": "request knowledge_tags",
    }
    if normalized in exact:
        return exact[normalized]
    if normalized.startswith("sections.[]."):
        leaf = normalized.removeprefix("sections.[].")
        section_shapes = {
            "section_title": "non-empty string; use section_title not title",
            "explanation": "non-empty string; use explanation not content",
            "title": "extra field forbidden; use section_title",
            "content": "extra field forbidden; use explanation",
            "why_it_matters": "string",
            "usage_scenario": "string",
            "example": "string",
            "common_mistakes": "array of strings",
            "key_terms": "array of strings",
        }
        return section_shapes.get(leaf, "no extra fields")
    if normalized.startswith("examples.[]."):
        leaf = normalized.removeprefix("examples.[].")
        example_shapes = {
            "description": "non-empty string; use description not content",
            "content": "extra field forbidden; use description",
            "title": "non-empty string",
            "steps": "array of strings",
            "code": "string or null",
        }
        return example_shapes.get(leaf, "no extra fields")
    if normalized.startswith("check_questions.[]"):
        return "string item"
    if normalized.startswith("hands_on_guide."):
        return "no extra fields beyond scenario, steps, deliverables, acceptance_criteria"
    return "strict Phase 4 RAG single-chapter contract"


def _phase4_rag_content_validation_metadata(
    response_text: str,
    *,
    finish_reason: str | None = None,
    allow_string_compaction: bool = False,
    repair_string_compaction: bool = False,
    competition_mode: bool = False,
    repair_eligible: bool,
    repair_invoked: bool,
    repair_decision_reason: str,
    generation_unit_id: str | None = None,
    repair_requested: bool = False,
    repair_budget_authorized: bool = False,
    repair_dispatch_attempted: bool = False,
    repair_dispatch_observed: bool = False,
    repair_response_received: bool = False,
    repair_response_valid: bool = False,
    repair_applied: bool = False,
) -> dict[str, Any]:
    assistant_bytes = len((response_text or "").encode("utf-8"))
    metadata: dict[str, Any] = {
        "contract_version": "phase4.rag.course_content.validation.v1",
        "generation_unit_id": _safe_generation_unit_id(generation_unit_id),
        "validation_status": "failed",
        "validation_error_count": 0,
        "validation_error_types": {},
        "validation_field_paths": [],
        "validation_errors": [],
        "validation_observed_sizes": [],
        "validation_contract_limits": [],
        "normalizer_transformations": [],
        "finish_reason": finish_reason,
        "assistant_content_bytes": assistant_bytes,
        "assistant_content_sha256": hashlib.sha256(
            (response_text or "").encode("utf-8")
        ).hexdigest(),
        "repair_eligible": bool(repair_eligible),
        "repair_invoked": bool(repair_invoked),
        "repair_requested": bool(repair_requested),
        "repair_budget_authorized": bool(repair_budget_authorized),
        "repair_dispatch_attempted": bool(repair_dispatch_attempted),
        "repair_dispatch_observed": bool(repair_dispatch_observed),
        "repair_response_received": bool(repair_response_received),
        "repair_response_valid": bool(repair_response_valid),
        "repair_applied": bool(repair_applied),
        "repair_decision_reason": _safe_repair_decision_reason(
            repair_decision_reason
        ),
        "metadata_issue_limit": RAG_VALIDATION_METADATA_ISSUE_LIMIT,
        "metadata_byte_limit": RAG_VALIDATION_METADATA_BYTE_LIMIT,
        "metadata_truncated": False,
    }
    try:
        parsed = _extract_json_object(strip_think_blocks(response_text))
        normalized, conversions = _normalize_phase4_rag_content_with_markers(
            parsed,
            allow_string_compaction=allow_string_compaction,
            repair_string_compaction=repair_string_compaction,
            competition_mode=competition_mode,
        )
        metadata["normalizer_transformations"] = conversions[
            :RAG_VALIDATION_METADATA_ISSUE_LIMIT
        ]
        metadata["normalizer_transformations_truncated"] = (
            len(conversions) > RAG_VALIDATION_METADATA_ISSUE_LIMIT
        )
    except CourseContentError:
        metadata["validation_error_count"] = 1
        metadata["validation_error_types"] = {"json_syntax_error": 1}
        metadata["validation_errors"] = [
            {"field_path": "<root>", "error_type": "json_syntax_error"}
        ]
        metadata["validation_field_paths"] = ["<root>"]
        return _limit_phase4_rag_validation_metadata(metadata)

    try:
        RagCourseContentResponse.model_validate(normalized)
    except ValidationError as exc:
        safe_errors = _phase4_rag_safe_validation_errors(exc)
        included_errors = safe_errors[:RAG_VALIDATION_METADATA_ISSUE_LIMIT]
        metadata["validation_error_count"] = len(safe_errors)
        metadata["validation_error_types"] = dict(
            sorted(Counter(item["error_type"] for item in safe_errors).items())
        )
        metadata["validation_field_paths"] = [
            str(item["field_path"]) for item in included_errors
        ]
        metadata["validation_errors"] = included_errors
        metadata["validation_observed_sizes"] = [
            {
                "field_path": item["field_path"],
                "observed_length": item["observed_length"],
            }
            for item in included_errors
            if "observed_length" in item
        ] + [
            {
                "field_path": item["field_path"],
                "observed_count": item["observed_count"],
            }
            for item in included_errors
            if "observed_count" in item
        ]
        metadata["validation_contract_limits"] = [
            {
                "field_path": item["field_path"],
                "max_length": item["max_length"],
            }
            for item in included_errors
            if "max_length" in item
        ] + [
            {
                "field_path": item["field_path"],
                **(
                    {"min_count": item["min_count"]}
                    if "min_count" in item
                    else {}
                ),
                **(
                    {"max_count": item["max_count"]}
                    if "max_count" in item
                    else {}
                ),
            }
            for item in included_errors
            if "min_count" in item or "max_count" in item
        ]
        metadata["validation_error_entries_truncated"] = (
            len(safe_errors) > len(included_errors)
        )
        if metadata["validation_error_entries_truncated"]:
            metadata["metadata_truncated"] = True
        return _limit_phase4_rag_validation_metadata(metadata)

    metadata["validation_status"] = "passed"
    if not (
        metadata["repair_requested"]
        or metadata["repair_invoked"]
        or metadata["repair_response_received"]
        or metadata["repair_applied"]
    ):
        metadata["repair_eligible"] = False
        metadata["repair_invoked"] = False
        metadata["repair_requested"] = False
        metadata["repair_budget_authorized"] = False
        metadata["repair_dispatch_attempted"] = False
        metadata["repair_dispatch_observed"] = False
        metadata["repair_response_received"] = False
        metadata["repair_response_valid"] = False
        metadata["repair_applied"] = False
        metadata["repair_decision_reason"] = "not_needed"
    return _limit_phase4_rag_validation_metadata(metadata)


def _phase4_rag_safe_validation_errors(
    validation_error: ValidationError,
) -> list[dict[str, Any]]:
    safe_errors: list[dict[str, Any]] = []
    for item in validation_error.errors(
        include_url=False,
        include_context=True,
        include_input=True,
    ):
        error_type = _safe_error_token(item.get("type"))
        field_path = _field_path_text(item.get("loc"))
        safe_item: dict[str, Any] = {
            "field_path": field_path or "<root>",
            "error_type": error_type,
        }
        raw_input = item.get("input")
        expected_type = _phase4_expected_type_for_path(field_path)
        if expected_type:
            safe_item["expected_type"] = expected_type
        max_length = _phase4_max_length_for_path(field_path)
        if max_length is not None:
            safe_item["max_length"] = max_length
        if error_type in {"too_long", "too_short"} and _is_non_string_sequence(
            raw_input
        ):
            safe_item["expected_type"] = "list"
            safe_item["observed_count"] = _safe_pydantic_actual_length(
                item,
                fallback=len(raw_input),
            )
            min_count, max_count = _phase4_count_limits_for_path(field_path)
            pydantic_min_count = _safe_pydantic_length_limit(item, "min_length")
            pydantic_max_count = _safe_pydantic_length_limit(item, "max_length")
            if pydantic_min_count is not None:
                min_count = pydantic_min_count
            if pydantic_max_count is not None:
                max_count = pydantic_max_count
            if min_count is not None:
                safe_item["min_count"] = min_count
            if max_count is not None:
                safe_item["max_count"] = max_count
        elif error_type == "string_too_long" and isinstance(raw_input, str):
            safe_item["observed_length"] = len(raw_input)
            safe_item["observed_utf8_bytes"] = len(raw_input.encode("utf-8"))
            pydantic_max_length = _safe_pydantic_length_limit(item, "max_length")
            if pydantic_max_length is not None:
                safe_item["max_length"] = pydantic_max_length
        elif error_type == "literal_error":
            expected = _phase4_literal_expected_for_path(field_path)
            if expected:
                safe_item["expected_literals"] = list(expected)
            safe_item["actual_type"] = _safe_json_type_name(raw_input)
        elif error_type.endswith("_type") or error_type in {"model_attributes_type"}:
            safe_item["actual_type"] = _safe_json_type_name(raw_input)
        safe_errors.append(safe_item)
    return safe_errors


def _safe_pydantic_length_limit(item: dict[str, Any], key: str) -> int | None:
    context = item.get("ctx")
    if not isinstance(context, dict):
        return None
    value = context.get(key)
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return None


def _safe_pydantic_actual_length(
    item: dict[str, Any],
    *,
    fallback: int,
) -> int:
    context = item.get("ctx")
    if isinstance(context, dict):
        value = context.get("actual_length")
        if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
            return value
    return max(0, int(fallback))


def _phase4_expected_type_for_path(field_path: str) -> str | None:
    normalized = _phase4_normalized_contract_path(field_path)
    exact = {
        "chapter_title": "string",
        "content_type": "string",
        "learning_objectives": "array",
        "intro": "string",
        "sections": "array",
        "examples": "array",
        "examples.[].example_type": "string",
        "examples.[].title": "string",
        "examples.[].description": "string",
        "examples.[].steps": "array",
        "examples.[].code": "string",
        "case_study": "object",
        "case_study.title": "string",
        "case_study.description": "string",
        "case_study.steps": "array",
        "case_study.expected_result": "string",
        "hands_on_task": "object",
        "hands_on_task.title": "string",
        "hands_on_task.description": "string",
        "hands_on_task.steps": "array",
        "hands_on_task.deliverables": "array",
        "hands_on_task.acceptance_criteria": "array",
        "check_questions": "array",
        "summary": "string",
        "common_misunderstandings": "array",
        "next_step_suggestion": "string",
        "lecture_notes": "object",
        "lecture_notes.title": "string",
        "lecture_notes.body": "string",
        "lecture_notes.key_points": "array",
        "lecture_notes.examples": "array",
        "slide_outline": "array",
        "hands_on_guide": "object",
        "hands_on_guide.scenario": "string",
        "hands_on_guide.steps": "array",
        "hands_on_guide.deliverables": "array",
        "hands_on_guide.acceptance_criteria": "array",
        "learner_segment": "string",
        "knowledge_tags": "array",
    }
    if normalized in exact:
        return exact[normalized]
    if normalized in {
        "learning_objectives.[]",
        "check_questions.[]",
        "common_misunderstandings.[]",
        "knowledge_tags.[]",
        "lecture_notes.key_points.[]",
        "lecture_notes.examples.[]",
        "sections.[].common_mistakes.[]",
        "sections.[].key_terms.[]",
        "examples.[].steps.[]",
        "case_study.steps.[]",
        "hands_on_task.steps.[]",
        "hands_on_task.deliverables.[]",
        "hands_on_task.acceptance_criteria.[]",
        "hands_on_guide.steps.[]",
        "hands_on_guide.deliverables.[]",
        "hands_on_guide.acceptance_criteria.[]",
    }:
        return "string"
    if normalized.startswith("sections.[]") or normalized.startswith("examples.[]"):
        return "object" if normalized.count(".") == 1 else "string"
    return None


def _phase4_count_limits_for_path(field_path: str) -> tuple[int | None, int | None]:
    normalized = _phase4_normalized_contract_path(field_path)
    exact_counts = {
        "examples.[].steps": PHASE4_RAG_RECOMMENDED_LIST_COUNTS["examples.steps"],
        "case_study.steps": PHASE4_RAG_RECOMMENDED_LIST_COUNTS["case_study.steps"],
        "hands_on_task.steps": PHASE4_RAG_RECOMMENDED_LIST_COUNTS[
            "hands_on_task.steps"
        ],
        "hands_on_guide.steps": PHASE4_RAG_RECOMMENDED_LIST_COUNTS[
            "hands_on_guide.steps"
        ],
        "lecture_notes.examples": PHASE4_RAG_RECOMMENDED_LIST_COUNTS[
            "lecture_notes.examples"
        ],
        "slide_outline": PHASE4_RAG_RECOMMENDED_LIST_COUNTS["slide_outline"],
    }
    if normalized in exact_counts:
        count = exact_counts[normalized]
        return count, count
    return None, None


def _phase4_max_length_for_path(field_path: str) -> int | None:
    normalized = _phase4_normalized_contract_path(field_path)
    limits = {
        "learning_objectives.[]": PHASE4_RAG_TEXT_BUDGETS["short_list_item_chars"],
        "intro": PHASE4_RAG_TEXT_BUDGETS["intro_chars"],
        "summary": PHASE4_RAG_TEXT_BUDGETS["summary_chars"],
        "next_step_suggestion": PHASE4_RAG_TEXT_BUDGETS["next_step_chars"],
        "common_misunderstandings.[]": PHASE4_RAG_TEXT_BUDGETS[
            "short_list_item_chars"
        ],
        "sections.[].section_title": PHASE4_RAG_TEXT_BUDGETS[
            "title_or_term_chars"
        ],
        "lecture_notes.body": PHASE4_RAG_TEXT_BUDGETS["lecture_notes_body_chars"],
        "lecture_notes.title": PHASE4_RAG_TEXT_BUDGETS["title_or_term_chars"],
        "lecture_notes.examples.[]": PHASE4_RAG_TEXT_BUDGETS[
            "scenario_or_example_chars"
        ],
        "lecture_notes.key_points.[]": PHASE4_RAG_TEXT_BUDGETS[
            "short_list_item_chars"
        ],
        "check_questions.[]": PHASE4_RAG_TEXT_BUDGETS["short_list_item_chars"],
        "examples.[].steps.[]": PHASE4_RAG_TEXT_BUDGETS["short_list_item_chars"],
        "sections.[].why_it_matters": 140,
        "sections.[].explanation": PHASE4_RAG_TEXT_BUDGETS[
            "section_explanation_chars"
        ],
        "sections.[].usage_scenario": PHASE4_RAG_TEXT_BUDGETS[
            "scenario_or_example_chars"
        ],
        "sections.[].example": PHASE4_RAG_TEXT_BUDGETS[
            "scenario_or_example_chars"
        ],
        "sections.[].common_mistakes.[]": PHASE4_RAG_TEXT_BUDGETS[
            "short_list_item_chars"
        ],
        "sections.[].key_terms.[]": 60,
        "examples.[].title": PHASE4_RAG_TEXT_BUDGETS["title_or_term_chars"],
        "examples.[].description": PHASE4_RAG_TEXT_BUDGETS[
            "example_or_case_description_chars"
        ],
        "case_study.title": PHASE4_RAG_TEXT_BUDGETS["title_or_term_chars"],
        "case_study.description": PHASE4_RAG_TEXT_BUDGETS[
            "example_or_case_description_chars"
        ],
        "case_study.steps.[]": PHASE4_RAG_TEXT_BUDGETS["short_list_item_chars"],
        "case_study.expected_result": 140,
        "hands_on_task.title": PHASE4_RAG_TEXT_BUDGETS["title_or_term_chars"],
        "hands_on_task.description": PHASE4_RAG_TEXT_BUDGETS[
            "example_or_case_description_chars"
        ],
        "hands_on_task.steps.[]": PHASE4_RAG_TEXT_BUDGETS["short_list_item_chars"],
        "hands_on_task.deliverables.[]": PHASE4_RAG_TEXT_BUDGETS[
            "short_list_item_chars"
        ],
        "hands_on_task.acceptance_criteria.[]": PHASE4_RAG_TEXT_BUDGETS[
            "short_list_item_chars"
        ],
        "hands_on_guide.scenario": PHASE4_RAG_TEXT_BUDGETS[
            "scenario_or_example_chars"
        ],
        "hands_on_guide.steps.[]": PHASE4_RAG_TEXT_BUDGETS[
            "short_list_item_chars"
        ],
        "hands_on_guide.deliverables.[]": PHASE4_RAG_TEXT_BUDGETS[
            "short_list_item_chars"
        ],
        "hands_on_guide.acceptance_criteria.[]": PHASE4_RAG_TEXT_BUDGETS[
            "short_list_item_chars"
        ],
    }
    return limits.get(normalized)


def _phase4_normalized_contract_path(field_path: str) -> str:
    parts = []
    for part in str(field_path or "").split("."):
        if not part:
            continue
        parts.append("[]" if part.isdigit() else _safe_error_token(part))
    return ".".join(parts)


def _safe_json_type_name(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, str):
        return "string"
    if isinstance(value, Mapping):
        return "object"
    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        return "array"
    if isinstance(value, int | float) and not isinstance(value, bool):
        return "number"
    return "unknown"


def _phase4_literal_expected_for_path(field_path: str) -> tuple[str, ...]:
    parts = [
        "[]"
        if part.isdigit()
        else _safe_error_token(part)
        for part in str(field_path or "").split(".")
        if part
    ]
    normalized = ".".join(parts)
    if normalized == "examples.[].example_type":
        return ("case", "code")
    return ()


def _safe_repair_decision_reason(value: Any) -> str:
    reason = _safe_error_token(value)
    return reason if reason in RAG_REPAIR_DECISION_REASONS else "unknown"


_PRE_HTTP_EXCEPTION_CATEGORIES = frozenset(
    {
        "grounding_transport_canonical_identity_mismatch",
        "grounding_transport_canonical_block_count_invalid",
        "grounding_invocation_prefix_cannot_be_empty",
        "provider_dispatch_generation_unit_invalid",
        "provider_dispatch_zero_stage",
        "provider_dispatch_classification_invalid",
        "provider_dispatch_scope_required",
        "repair_logical_calls_budget_exceeded",
        "provider_requests_budget_exceeded",
        "model_repairs_budget_exceeded",
    }
)


def _phase4_rag_safe_pre_http_exception_metadata(
    exc: BaseException,
) -> dict[str, str]:
    category = _safe_pre_http_exception_category(exc)
    return {
        "pre_http_exception_class": _safe_error_token(exc.__class__.__name__),
        "pre_http_exception_category": category,
        "pre_http_exception_location": _safe_pre_http_exception_location(exc),
        "pre_http_exception_message_sha256": hashlib.sha256(
            str(exc).encode("utf-8")
        ).hexdigest(),
        "last_successful_dispatch_step": (
            "repair_budget_authorized_and_llm_chat_entered"
        ),
        "first_failed_dispatch_step": _safe_pre_http_first_failed_step(category),
    }


def _safe_pre_http_exception_category(exc: BaseException) -> str:
    code = str(exc).strip()
    if code in _PRE_HTTP_EXCEPTION_CATEGORIES:
        return code
    if isinstance(exc, GroundingTransportError):
        return "grounding_transport_error"
    if isinstance(exc, ProviderDispatchClassificationError):
        return "provider_dispatch_classification_error"
    if isinstance(exc, GenerationBudgetExceeded):
        return "generation_budget_exceeded"
    if isinstance(exc, GenerationCancelled):
        return "generation_cancelled"
    return "unknown"


def _safe_pre_http_exception_location(exc: BaseException) -> str:
    traceback = exc.__traceback__
    fallback = "unknown"
    while traceback is not None:
        code = traceback.tb_frame.f_code
        filename = code.co_filename.replace("\\", "/")
        function_name = _safe_error_token(code.co_name)
        if filename.endswith("/grounding_transport_service.py"):
            fallback = f"grounding_transport_service.{function_name}"
        elif filename.endswith("/llm_service.py") and not fallback.startswith(
            "grounding_transport_service."
        ):
            fallback = f"llm_service.{function_name}"
        elif (
            filename.endswith("/generation_budget.py")
            and fallback == "unknown"
        ):
            fallback = f"generation_budget.{function_name}"
        traceback = traceback.tb_next
    return fallback


def _safe_pre_http_first_failed_step(category: str) -> str:
    if category.startswith("grounding_transport_"):
        return "canonical_grounding_identity_comparison"
    if category.startswith("provider_dispatch_"):
        return "provider_dispatch_scope_validation"
    if category in {
        "generation_budget_exceeded",
        "generation_cancelled",
        "model_repairs_budget_exceeded",
        "provider_requests_budget_exceeded",
        "repair_logical_calls_budget_exceeded",
    }:
        return "generation_budget_validation"
    return "pre_http_dispatch"


def _phase4_rag_repair_error_delta(
    primary_metadata: Mapping[str, Any] | None,
    repair_metadata: Mapping[str, Any] | None,
) -> dict[str, list[str]]:
    primary_paths = _phase4_rag_validation_error_paths(primary_metadata)
    repair_paths = _phase4_rag_validation_error_paths(repair_metadata)
    primary_set = set(primary_paths)
    repair_set = set(repair_paths)
    return {
        "fixed": [path for path in primary_paths if path not in repair_set],
        "persisted": [path for path in primary_paths if path in repair_set],
        "introduced": [path for path in repair_paths if path not in primary_set],
    }


def _phase4_rag_validation_error_paths(
    metadata: Mapping[str, Any] | None,
) -> list[str]:
    if not isinstance(metadata, Mapping):
        return []
    errors = metadata.get("validation_errors")
    if not _is_non_string_sequence(errors):
        return []
    paths: list[str] = []
    seen: set[str] = set()
    for item in errors:
        if not isinstance(item, Mapping):
            continue
        path = _safe_field_path_for_summary(item.get("field_path"))
        if path in seen:
            continue
        seen.add(path)
        paths.append(path)
        if len(paths) >= RAG_VALIDATION_METADATA_ISSUE_LIMIT:
            break
    return paths


def _safe_generation_unit_id(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    if _PHASE4_RAG_CONTENT_GENERATION_UNIT_RE.fullmatch(text):
        return text
    if re.fullmatch(r"phase4\.planning\.(structure|node\.\d{2})\.v1", text):
        return text
    return None


def _phase4_rag_update_repair_decision_metadata(
    metadata: dict[str, Any],
    *,
    repair_eligible: bool,
    repair_invoked: bool,
    repair_decision_reason: str,
    repair_requested: bool | None = None,
    repair_budget_authorized: bool | None = None,
    repair_dispatch_attempted: bool | None = None,
    repair_dispatch_observed: bool | None = None,
    repair_response_received: bool | None = None,
    repair_response_valid: bool | None = None,
    repair_applied: bool | None = None,
    pre_http_exception: BaseException | None = None,
) -> dict[str, Any]:
    updated = dict(metadata)
    updated["repair_eligible"] = bool(repair_eligible)
    updated["repair_invoked"] = bool(repair_invoked)
    updated["repair_decision_reason"] = _safe_repair_decision_reason(
        repair_decision_reason
    )
    optional = {
        "repair_requested": repair_requested,
        "repair_budget_authorized": repair_budget_authorized,
        "repair_dispatch_attempted": repair_dispatch_attempted,
        "repair_dispatch_observed": repair_dispatch_observed,
        "repair_response_received": repair_response_received,
        "repair_response_valid": repair_response_valid,
        "repair_applied": repair_applied,
    }
    for key, value in optional.items():
        if value is not None:
            updated[key] = bool(value)
    if (
        pre_http_exception is not None
        and updated.get("repair_dispatch_attempted") is True
        and updated.get("repair_dispatch_observed") is False
    ):
        updated["repair_validation"] = None
        updated["repair_error_delta"] = None
        updated.update(_phase4_rag_safe_pre_http_exception_metadata(pre_http_exception))
    return _limit_phase4_rag_validation_metadata(updated)


def _limit_phase4_rag_validation_metadata(metadata: dict[str, Any]) -> dict[str, Any]:
    limited = dict(metadata)
    for key in (
        "validation_errors",
        "validation_field_paths",
        "validation_observed_sizes",
        "validation_contract_limits",
        "normalizer_transformations",
    ):
        value = limited.get(key)
        if isinstance(value, list) and len(value) > RAG_VALIDATION_METADATA_ISSUE_LIMIT:
            limited[key] = value[:RAG_VALIDATION_METADATA_ISSUE_LIMIT]
            limited["metadata_truncated"] = True
    while (
        len(
            json.dumps(
                limited,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        )
        > RAG_VALIDATION_METADATA_BYTE_LIMIT
        and limited.get("validation_errors")
    ):
        errors = list(limited.get("validation_errors") or [])
        errors.pop()
        limited["validation_errors"] = errors
        limited["validation_field_paths"] = [
            str(item.get("field_path") or "")
            for item in errors
            if isinstance(item, dict)
        ]
        limited["validation_observed_sizes"] = [
            {
                "field_path": item["field_path"],
                "observed_length": item["observed_length"],
            }
            for item in errors
            if isinstance(item, dict) and "observed_length" in item
        ] + [
            {
                "field_path": item["field_path"],
                "observed_count": item["observed_count"],
            }
            for item in errors
            if isinstance(item, dict) and "observed_count" in item
        ]
        limited["validation_contract_limits"] = [
            {
                "field_path": item["field_path"],
                "max_length": item["max_length"],
            }
            for item in errors
            if isinstance(item, dict) and "max_length" in item
        ] + [
            {
                "field_path": item["field_path"],
                **(
                    {"min_count": item["min_count"]}
                    if "min_count" in item
                    else {}
                ),
                **(
                    {"max_count": item["max_count"]}
                    if "max_count" in item
                    else {}
                ),
            }
            for item in errors
            if (
                isinstance(item, dict)
                and ("min_count" in item or "max_count" in item)
            )
        ]
        limited["metadata_truncated"] = True
    return limited


def _limit_utf8_bytes(value: str, max_bytes: int) -> str:
    encoded = value.encode("utf-8")
    if len(encoded) <= max_bytes:
        return value
    return encoded[:max_bytes].decode("utf-8", errors="ignore").rstrip() + "..."


def _parse_content_for_request(
    response_text: str,
    request: CourseContentRequest,
    *,
    allow_string_compaction: bool = False,
    repair_string_compaction: bool = False,
    competition_mode: bool = False,
) -> dict[str, Any]:
    if not _is_phase4_rag_request(request):
        return parse_course_content_response(
            response_text,
            finish_reason=llm_finish_reason_for_content(response_text),
        )
    cleaned = strip_think_blocks(response_text)
    finish_reason = llm_finish_reason_for_content(response_text)
    generation_unit_id = _phase4_rag_generation_unit_id(request)

    result = parse_and_validate_structured_output(
        cleaned,
        schema=RagCourseContentResponse,
        finish_reason=finish_reason,
        normalizer=lambda parsed: _normalize_phase4_rag_content(
            parsed,
            allow_string_compaction=allow_string_compaction,
            repair_string_compaction=repair_string_compaction,
            competition_mode=competition_mode,
        ),
    )
    if result.value is None:
        validation_metadata = _phase4_rag_content_validation_metadata(
            response_text,
            finish_reason=finish_reason,
            allow_string_compaction=allow_string_compaction,
            repair_string_compaction=repair_string_compaction,
            competition_mode=competition_mode,
            repair_eligible=True,
            repair_invoked=False,
            repair_decision_reason="eligible",
            generation_unit_id=generation_unit_id,
        )
        record_structured_output_metadata(validation_metadata)
        detail = _phase4_rag_validation_summary(result.failure)
        error = CourseContentError(
            f"RAG content output failed schema validation: {detail}"
        )
        setattr(error, "schema_error_summary", detail)
        setattr(error, "validation_metadata", validation_metadata)
        raise error
    validation_metadata = _phase4_rag_content_validation_metadata(
        response_text,
        finish_reason=finish_reason,
        allow_string_compaction=allow_string_compaction,
        repair_string_compaction=repair_string_compaction,
        competition_mode=competition_mode,
        repair_eligible=False,
        repair_invoked=False,
        repair_decision_reason="not_needed",
        generation_unit_id=generation_unit_id,
    )
    record_structured_output_metadata(validation_metadata)
    parsed = RagCourseContentResponse.model_validate(result.value)
    if parsed.learner_segment != request.learner_segment:
        raise CourseContentError("RAG content learner segment does not match request")
    if parsed.knowledge_tags != request.knowledge_tags:
        raise CourseContentError("RAG content knowledge tags do not match request")
    return parsed.model_dump()


def _generate_phase4_rag_content(request: CourseContentRequest) -> dict[str, Any]:
    segment = request.learner_segment
    if segment is None:
        raise CourseContentError("RAG content requires learner_segment")
    package = build_rule_rag_package(segment)
    chapter = next(
        (
            item
            for item in package.handout.chapters
            if item.title == request.chapter_title
        ),
        None,
    )
    if chapter is None:
        raise CourseContentError("RAG chapter is not present in the Phase 4 catalog")
    if request.knowledge_tags and request.knowledge_tags != chapter.knowledge_tags:
        raise CourseContentError("RAG chapter knowledge tags do not match catalog")
    practice = package.practice_guides[0]
    task_steps = [step.instruction for step in practice.steps[:3]]
    result = {
        "chapter_title": chapter.title,
        "content_type": request.content_type,
        "learning_objectives": chapter.learning_objectives,
        "intro": package.handout.summary,
        "sections": [
            {
                "section_title": "核心讲解",
                "explanation": chapter.explanation,
                "why_it_matters": chapter.learning_objectives[0],
                "usage_scenario": chapter.worked_example,
                "example": chapter.worked_example,
                "common_mistakes": chapter.common_misunderstandings,
                "key_terms": chapter.knowledge_tags,
            },
            {
                "section_title": "画像化案例",
                "explanation": chapter.worked_example,
                "why_it_matters": chapter.checkpoint,
                "usage_scenario": package.practice_guides[0].objective,
                "example": chapter.worked_example,
                "common_mistakes": chapter.common_misunderstandings,
                "key_terms": chapter.knowledge_tags,
            },
            {
                "section_title": "检查与纠偏",
                "explanation": "；".join(chapter.common_misunderstandings),
                "why_it_matters": chapter.checkpoint,
                "usage_scenario": package.learning_path.next_recommendation,
                "example": chapter.checkpoint,
                "common_mistakes": chapter.common_misunderstandings,
                "key_terms": chapter.knowledge_tags,
            },
        ],
        "examples": [
            {
                "example_type": "case",
                "title": f"{chapter.title}示例",
                "description": chapter.worked_example,
                "steps": task_steps,
            }
        ],
        "case_study": {
            "title": f"{chapter.title}案例复盘",
            "description": chapter.worked_example,
            "steps": task_steps,
            "expected_result": chapter.checkpoint,
        },
        "hands_on_task": {
            "title": f"完成{chapter.title}检查点",
            "description": chapter.checkpoint,
            "steps": task_steps,
            "deliverables": [chapter.checkpoint],
            "acceptance_criteria": [chapter.checkpoint],
        },
        "check_questions": [
            chapter.checkpoint,
            f"如何用本章的{chapter.knowledge_tags[0]}标签说明学习重点？",
        ],
        "summary": chapter.learning_objectives[0],
        "common_misunderstandings": chapter.common_misunderstandings,
        "next_step_suggestion": package.learning_path.next_recommendation,
        "lecture_notes": {
            "title": chapter.title,
            "body": chapter.explanation,
            "key_points": chapter.learning_objectives,
            "examples": [chapter.worked_example],
        },
        "slide_outline": [],
        "hands_on_guide": {
            "scenario": practice.objective,
            "steps": task_steps,
            "deliverables": [chapter.checkpoint],
            "acceptance_criteria": [chapter.checkpoint],
        },
        "learner_segment": segment,
        "knowledge_tags": chapter.knowledge_tags,
        "source": "fallback",
        "fallback_used": True,
    }
    return RagCourseContentResponse.model_validate(result).model_dump()


def generate_course_content_by_rules(
    payload: CourseContentRequest | dict[str, Any],
) -> dict[str, Any]:
    request = CourseContentRequest.model_validate(payload)
    if _is_phase4_rag_request(request):
        return _generate_phase4_rag_content(request)
    profile = request.profile_diagnosis_result
    key_points = request.key_points or ["核心概念", "关键流程", "应用边界"]
    while len(key_points) < 3:
        key_points.append(f"{request.chapter_title}关键点{len(key_points) + 1}")
    primary_point = key_points[0]
    secondary_point = key_points[1]
    third_point = key_points[2]
    weaknesses = profile.weaknesses if profile is not None else []
    weakness_hint = f"，尤其留意{weaknesses[0]}" if weaknesses else ""
    is_summary = request.content_type == "summary"
    content_type = "summary" if is_summary else "full"

    sections = [
        CourseContentSection(
            section_title=f"{primary_point}是什么",
            explanation=(
                f"{primary_point}是理解“{request.chapter_title}”的入口。学习时先抓住它解决什么问题、"
                f"与课程目标“{request.chapter_goal}”有什么关系，再逐步补充操作细节。"
                f"在《{request.course_title}》里，这个知识点不是孤立概念，而是后续完成交付物的前置步骤。"
            ),
            why_it_matters=(
                f"如果没有先理解{primary_point}，后续学习容易只记步骤而不知道为什么这样做，"
                "项目验收时也很难定位问题。"
            ),
            usage_scenario=f"当你开始处理“{request.chapter_goal}”相关任务时，先用它判断输入、输出和边界。",
            example=_section_example(request, primary_point),
            common_mistakes=[
                f"只背{primary_point}的名称，没有说明它解决的问题。",
                "跳过输入和输出边界，直接进入不稳定的操作。",
            ],
            key_terms=_dedupe([primary_point, request.chapter_title, request.difficulty])[:6],
        ),
        CourseContentSection(
            section_title=f"{secondary_point}如何落地",
            explanation=(
                f"围绕“{request.chapter_goal}”，可以把{secondary_point}拆成输入、处理、输出三个环节。"
                "先确认输入来自哪里，再确认处理动作和结果形态，最后用一个可观察的结果验证是否完成。"
                "这种拆法能避免课程停留在口号，也方便在实操任务里逐项检查。"
            ),
            why_it_matters=(
                f"{secondary_point}决定本章从“知道”走向“会做”的路径，"
                "也是判断学习成果是否可交付的依据。"
            ),
            usage_scenario=f"适合在完成本章实操前，用来列出任务清单和验收标准。",
            example=_section_example(request, secondary_point),
            common_mistakes=[
                "把多个步骤混在一起，导致无法复盘哪一步出错。",
                "只描述过程，没有保留可提交的成果。",
            ],
            key_terms=_dedupe([secondary_point, "输入", "处理", "输出"])[:6],
        ),
        CourseContentSection(
            section_title=f"{third_point}与验收",
            explanation=(
                f"{third_point}用于把本章学习结果收束成可检查的产出。学习时可以先写下“完成后我应该看到什么”，"
                "再反推需要准备哪些材料、执行哪些步骤、记录哪些结果。"
                "如果验收标准含糊，课程内容再多也容易变成看过但没有学会。"
            ),
            why_it_matters="清晰验收能让学习者知道自己是否真的完成了本章，而不是只停留在阅读状态。",
            usage_scenario="适合在章节末尾复盘、提交作业或进入下一章前自检。",
            example=_section_example(request, third_point),
            common_mistakes=[
                "没有定义交付物，导致学习成果不可见。",
                "验收标准只写“理解”“掌握”，没有具体行为或结果。",
            ],
            key_terms=_dedupe([third_point, "交付物", "验收标准"])[:6],
        ),
    ]

    if len(key_points) > 3 and not is_summary:
        sections.append(
            CourseContentSection(
                section_title="关键点之间的关系",
                explanation=(
                    f"本章的关键点包括{'、'.join(key_points[:4])}。建议按“概念含义、使用场景、"
                    "常见限制、交付物”的顺序理解，形成一张小型学习地图。这样进入项目实践时，"
                    "每个知识点都能对应到一个步骤或检查项。"
                ),
                why_it_matters="关键点之间的顺序清楚，后续实操就不容易出现先后颠倒或重复返工。",
                usage_scenario="适合在开始本章任务前，把关键点整理成待办清单。",
                example=f"可以把{'、'.join(key_points[:3])}依次写成“准备、执行、检查”三类动作。",
                common_mistakes=["只罗列关键词，没有说明它们之间的先后关系。"],
                key_terms=key_points[:6],
            )
        )

    examples = [
        CourseContentExample(
            example_type="case",
            title=f"{request.chapter_title}的学习场景",
            description=(
                f"假设你正在学习《{request.course_title}》，本章可以作为“{request.module_title}”模块中的"
                f"基础步骤：先理解{primary_point}，再用一个小任务验证{secondary_point}，最后用{third_point}检查结果。"
            ),
            steps=[
                "读完章节目标并圈出不熟悉的关键词",
                f"用自己的话解释{primary_point}",
                f"把{secondary_point}对应到一个具体操作或场景",
                f"用{third_point}写出本章验收标准",
            ],
        )
    ]
    if _is_programming_content(request):
        examples.append(
            CourseContentExample(
                example_type="code",
                title="最小代码示例",
                description="用一个占位函数表达本章的输入、处理与输出关系，后续可替换为真实项目代码。",
                steps=["准备输入", "执行处理", "检查输出"],
                code=(
                    "def run_chapter_step(input_data):\n"
                    f"    topic = {request.chapter_title!r}\n"
                    "    result = {\n"
                    "        \"topic\": topic,\n"
                    "        \"input\": input_data,\n"
                    "        \"status\": \"ready\",\n"
                    "    }\n"
                    "    return result\n"
                ),
            )
        )

    case_study = CourseContentCaseStudy(
        title=f"{request.chapter_title}的章节案例",
        description=(
            f"围绕课程目标“{request.course_title}”，本案例把“{request.chapter_goal}”拆成一个可完成的小场景。"
            f"学习者需要先识别{primary_point}，再按{secondary_point}执行，最后用{third_point}检查结果。"
        ),
        steps=[
            f"确认本章要解决的问题：{request.chapter_goal}",
            f"列出本章使用到的关键点：{'、'.join(key_points[:4])}",
            "完成一个最小版本，并记录输入、处理过程和输出结果",
            "对照验收标准复盘是否需要修正",
        ],
        expected_result=(
            f"形成一份能说明{request.chapter_title}学习成果的记录，包含关键点、操作步骤和自检结论。"
        ),
    )
    hands_on_task = CourseContentHandsOnTask(
        title=f"完成{request.chapter_title}最小实操",
        description=(
            f"用 20-40 分钟完成一个与“{request.chapter_goal}”直接相关的小任务，"
            "要求产出可以被他人检查，而不只是阅读笔记。"
        ),
        steps=[
            f"写下本章目标：{request.chapter_goal}",
            f"选择一个最小场景验证{primary_point}",
            f"按步骤应用{secondary_point}",
            f"用{third_point}整理结果和问题",
        ],
        deliverables=[
            "本章关键点笔记",
            "最小任务步骤记录",
            request.expected_deliverable or "一份对照验收标准的自检结论",
        ],
        acceptance_criteria=(request.acceptance_criteria[:6] or [
            f"能解释{primary_point}与章节目标的关系",
            f"能展示{secondary_point}对应的操作或判断过程",
            "能说明最终产出是否达成本章目标",
        ]),
    )
    check_questions = [
        f"{primary_point}解决了本章中的什么问题？",
        f"如果要完成“{request.chapter_goal}”，{secondary_point}应该先做哪一步？",
        f"你准备如何用{third_point}判断本章学习已经完成？",
    ]
    section_dicts = [section.model_dump() for section in sections]
    intro = (
        f"本章属于“{request.module_title}”模块，重点帮助你围绕{request.chapter_goal}"
        f"建立清晰认知，并把关键点转化为可提交的学习产出{weakness_hint}。"
    )
    summary = (
        (
            f"当前章节为摘要内容，完整正文尚未生成。你应先知道本章会围绕{primary_point}、"
            f"{secondary_point}和{third_point}展开，后续需要补齐完整讲解与实操细节。"
        )
        if is_summary
        else (
            f"完成本章后，你应能说清{primary_point}的含义，理解{secondary_point}的使用方式，"
            f"并用{third_point}完成一次可检查的学习闭环。"
        )
    )
    hands_on_task_dict = hands_on_task.model_dump()
    result = {
        "chapter_title": request.chapter_title,
        "content_type": content_type,
        "learning_objectives": [
            f"理解{request.chapter_title}在课程《{request.course_title}》中的作用",
            f"掌握{primary_point}、{secondary_point}等核心知识点",
            f"能围绕“{request.chapter_goal}”完成一次可检查的小任务",
        ],
        "intro": intro,
        "sections": section_dicts,
        "examples": [example.model_dump() for example in examples],
        "case_study": case_study.model_dump(),
        "hands_on_task": hands_on_task_dict,
        "check_questions": check_questions,
        "summary": summary,
        "common_misunderstandings": [
            f"只记住{primary_point}的名称，却没有理解它解决的问题。",
            "把章节目标当成要背诵的结论，而不是可应用的学习任务。",
            "忽略关键点之间的先后关系，导致后续实操时步骤混乱。",
        ],
        "next_step_suggestion": (
            f"下一步建议用 5 分钟整理{request.chapter_title}的关键词和交付物，再进入后续章节或配套实操。"
        ),
        "lecture_notes": derive_lecture_notes_from_content(
            chapter_title=request.chapter_title,
            intro=intro,
            sections=section_dicts,
            summary=summary,
        ),
        "slide_outline": derive_slide_outline_from_content(
            chapter_title=request.chapter_title,
            intro=intro,
            sections=section_dicts,
            summary=summary,
            content_type=content_type,
        ),
        "hands_on_guide": derive_hands_on_guide_from_task(hands_on_task_dict),
        "source": "fallback",
        "fallback_used": True,
    }
    validated = CourseContentResponse.model_validate(result).model_dump()
    validated["generation_events"] = [
        "fallback_content",
        "derived_lecture_notes",
        "derived_slide_outline",
        "derived_hands_on_guide",
    ]
    validated["derived_fields"] = {
        "lecture_notes": True,
        "slide_outline": True,
        "hands_on_guide": True,
    }
    return validated


def derive_lecture_notes_from_content(
    *,
    chapter_title: str,
    intro: str,
    sections: list[dict[str, Any]],
    summary: str,
    value: Any = None,
) -> dict[str, Any]:
    return _normalize_lecture_notes(
        value,
        chapter_title=chapter_title,
        intro=intro,
        sections=sections,
        summary=summary,
    )


def derive_slide_outline_from_content(
    *,
    chapter_title: str,
    intro: str,
    sections: list[dict[str, Any]],
    summary: str,
    content_type: str,
    value: Any = None,
) -> list[dict[str, Any]]:
    return _normalize_slide_outline(
        value,
        chapter_title=chapter_title,
        intro=intro,
        sections=sections,
        summary=summary,
        content_type=content_type,
    )


def derive_hands_on_guide_from_task(
    hands_on_task: dict[str, Any] | CourseContentHandsOnTask,
    *,
    value: Any = None,
) -> dict[str, Any]:
    task_dict = (
        hands_on_task.model_dump()
        if isinstance(hands_on_task, CourseContentHandsOnTask)
        else hands_on_task
    )
    return _normalize_hands_on_guide(value, hands_on_task=task_dict)


def strip_think_blocks(text: str) -> str:
    without_closed_blocks = THINK_BLOCK_PATTERN.sub("", text)
    return OPEN_THINK_PATTERN.sub("", without_closed_blocks).strip()


def _extract_json_object(text: str) -> Any:
    without_fences = _strip_code_fences(text)
    decoder = json.JSONDecoder()
    for index, char in enumerate(without_fences):
        if char != "{":
            continue
        try:
            parsed, _ = decoder.raw_decode(without_fences[index:])
        except json.JSONDecodeError:
            continue
        return parsed
    raise CourseContentError("course content output is not valid JSON")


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
        raise CourseContentError("course content async runner returned no result")
    return result


def _normalize_content(
    parsed: dict[str, Any],
    *,
    source: str,
    fallback_used: bool,
) -> dict[str, Any]:
    parsed = _canonicalize_content_fields(parsed)
    missing_fields = [
        field for field in REQUIRED_CONTENT_FIELDS if field not in parsed
    ]
    if missing_fields:
        raise CourseContentError(
            f"course content output missing fields: {', '.join(missing_fields)}"
        )

    if source == "llm":
        llm_missing_fields = [
            field for field in REQUIRED_LLM_CONTENT_FIELDS if field not in parsed
        ]
        if llm_missing_fields:
            raise CourseContentError(
                f"course content output missing fields: {', '.join(llm_missing_fields)}"
            )
        _validate_llm_content_contract(parsed)
        candidate = dict(parsed)
        candidate["source"] = "llm"
        candidate["fallback_used"] = False
        validated = CourseContentResponse.model_validate(candidate).model_dump()
        validated["generation_events"] = ["llm_generated_content"]
        validated["derived_fields"] = {
            "lecture_notes": False,
            "slide_outline": False,
            "hands_on_guide": False,
        }
        return validated

    sections = _normalize_sections(parsed["sections"])
    examples = _normalize_examples(parsed.get("examples"), parsed=parsed)
    case_study = _normalize_case_study(parsed.get("case_study"), parsed=parsed)
    hands_on_task = _normalize_hands_on_task(parsed.get("hands_on_task"), parsed=parsed)
    check_questions = _normalize_check_questions(
        parsed.get("check_questions") or parsed.get("questions"),
        sections=sections,
        chapter_title=_limit_text(parsed.get("chapter_title"), 255) or "章节内容",
    )
    common_misunderstandings = _normalize_list(
        parsed.get("common_misunderstandings") or parsed.get("common_mistakes")
    )[:5]
    if not common_misunderstandings:
        for section in sections:
            common_misunderstandings.extend(
                _normalize_list(section.get("common_mistakes"))
            )
        common_misunderstandings = _dedupe(common_misunderstandings)[:5]
    content_type = str(parsed.get("content_type") or "full").strip().lower()
    if content_type not in {"full", "summary"}:
        content_type = "full"
    chapter_title = _limit_text(parsed["chapter_title"], 255) or "章节内容"
    intro = _limit_text(parsed["intro"], 1000) or "本章将围绕课程目标展开学习。"
    summary = _limit_text(parsed["summary"], 1000) or "本章内容已完成。"
    next_step = (
        _limit_text(parsed["next_step_suggestion"], 500) or "继续学习下一章。"
    )
    raw_lecture_notes = parsed.get("lecture_notes")
    raw_slide_outline = parsed.get("slide_outline") or parsed.get("slides")
    raw_hands_on_guide = parsed.get("hands_on_guide")
    derived_fields = {
        "lecture_notes": _missing_content_value(raw_lecture_notes),
        "slide_outline": _missing_content_value(raw_slide_outline),
        "hands_on_guide": _missing_content_value(raw_hands_on_guide),
    }
    lecture_notes = derive_lecture_notes_from_content(
        value=raw_lecture_notes,
        chapter_title=chapter_title,
        intro=intro,
        sections=sections,
        summary=summary,
    )
    slide_outline = derive_slide_outline_from_content(
        value=raw_slide_outline,
        chapter_title=chapter_title,
        intro=intro,
        sections=sections,
        summary=summary,
        content_type=content_type,
    )
    hands_on_guide = derive_hands_on_guide_from_task(
        hands_on_task,
        value=raw_hands_on_guide,
    )
    result = {
        "chapter_title": chapter_title,
        "content_type": content_type,
        "learning_objectives": _normalize_objectives(
            parsed["learning_objectives"],
            chapter_title=chapter_title,
        ),
        "intro": intro,
        "sections": sections,
        "examples": examples,
        "case_study": case_study,
        "hands_on_task": hands_on_task,
        "check_questions": check_questions,
        "summary": summary,
        "common_misunderstandings": common_misunderstandings,
        "next_step_suggestion": next_step,
        "lecture_notes": lecture_notes,
        "slide_outline": slide_outline,
        "hands_on_guide": hands_on_guide,
        "source": source,
        "fallback_used": fallback_used,
    }
    validated = CourseContentResponse.model_validate(result).model_dump()
    generation_events = ["fallback_content" if fallback_used else "llm_generated_content"]
    if derived_fields["lecture_notes"]:
        generation_events.append("derived_lecture_notes")
    if derived_fields["slide_outline"]:
        generation_events.append("derived_slide_outline")
    if derived_fields["hands_on_guide"]:
        generation_events.append("derived_hands_on_guide")
    validated["generation_events"] = generation_events
    validated["derived_fields"] = derived_fields
    logger.info(
        "Course content normalized",
        extra={
            "agent_name": "course_content_agent",
            "events": generation_events,
            "chapter_title": chapter_title,
            "source": source,
            "fallback_used": fallback_used,
        },
    )
    return validated


def _canonicalize_content_fields(parsed: dict[str, Any]) -> dict[str, Any]:
    unwrapped = _unwrap_content_payload(parsed)
    normalized = dict(unwrapped)
    for canonical_field, aliases in CONTENT_FIELD_ALIASES.items():
        if canonical_field in normalized and normalized[canonical_field] not in (None, "", []):
            continue
        for alias in aliases:
            if alias in normalized and normalized[alias] not in (None, "", []):
                normalized[canonical_field] = normalized[alias]
                break
    return normalized


def _validate_llm_content_contract(parsed: dict[str, Any]) -> None:
    if any(
        not isinstance(parsed.get(field), str) or not parsed[field].strip()
        for field in ("chapter_title", "intro", "summary", "next_step_suggestion")
    ):
        raise CourseContentError("course content narrative fields must be model supplied")
    objectives = parsed.get("learning_objectives")
    if not _nonblank_string_list(objectives, min_items=2):
        raise CourseContentError("learning_objectives must include at least 2 model items")

    sections = parsed.get("sections")
    section_fields = {
        "section_title",
        "explanation",
        "why_it_matters",
        "usage_scenario",
        "example",
        "common_mistakes",
        "key_terms",
    }
    if not isinstance(sections, list) or len(sections) < 3:
        raise CourseContentError("sections must include at least 3 model items")
    for section in sections:
        if not isinstance(section, dict) or not section_fields <= set(section):
            raise CourseContentError("each section must include the complete model contract")
        if any(
            not isinstance(section.get(field), str) or not section[field].strip()
            for field in (
                "section_title",
                "explanation",
                "why_it_matters",
                "usage_scenario",
                "example",
            )
        ):
            raise CourseContentError("section narrative fields must be model supplied")
        if any(
            not _nonblank_string_list(section.get(field), allow_empty=True)
            for field in ("common_mistakes", "key_terms")
        ):
            raise CourseContentError("section list items must be nonblank model content")

    case_study = parsed.get("case_study")
    if not isinstance(case_study, dict) or not {
        "title",
        "description",
        "steps",
        "expected_result",
    } <= set(case_study):
        raise CourseContentError("case_study must include the complete model contract")
    if any(
        not str(case_study.get(field) or "").strip()
        for field in ("title", "description", "expected_result")
    ) or not _nonblank_string_list(case_study.get("steps")):
        raise CourseContentError("case_study content must be model supplied")

    hands_on_task = parsed.get("hands_on_task")
    task_fields = {
        "title",
        "description",
        "steps",
        "deliverables",
        "acceptance_criteria",
    }
    if not isinstance(hands_on_task, dict) or not task_fields <= set(hands_on_task):
        raise CourseContentError("hands_on_task must include the complete model contract")
    if any(
        not str(hands_on_task.get(field) or "").strip()
        for field in ("title", "description")
    ) or any(
        not _nonblank_string_list(hands_on_task.get(field))
        for field in ("steps", "deliverables", "acceptance_criteria")
    ):
        raise CourseContentError("hands_on_task content must be model supplied")

    check_questions = parsed.get("check_questions")
    if not _nonblank_string_list(check_questions, min_items=2):
        raise CourseContentError("check_questions must include at least 2 model items")
    if not _nonblank_string_list(
        parsed.get("common_misunderstandings"),
        allow_empty=True,
    ):
        raise CourseContentError("common_misunderstandings cannot contain blank items")

    examples = parsed.get("examples", [])
    if not isinstance(examples, list):
        raise CourseContentError("examples must be a list")
    for example in examples:
        if not isinstance(example, dict) or any(
            not isinstance(example.get(field), str) or not example[field].strip()
            for field in ("title", "description")
        ):
            raise CourseContentError("example content must be model supplied")
        if "steps" in example and not _nonblank_string_list(
            example.get("steps"),
            allow_empty=True,
        ):
            raise CourseContentError("example steps cannot contain blank items")

    lecture_notes = parsed.get("lecture_notes")
    if not isinstance(lecture_notes, dict) or not {
        "title",
        "body",
        "key_points",
        "examples",
    } <= set(lecture_notes):
        raise CourseContentError("lecture_notes must include the complete model contract")
    if not str(lecture_notes.get("title") or "").strip() or not str(
        lecture_notes.get("body") or ""
    ).strip():
        raise CourseContentError("lecture_notes title and body must be model supplied")

    slide_outline = parsed.get("slide_outline")
    slide_fields = {
        "slide_index",
        "title",
        "layout",
        "bullet_points",
        "visual_hint",
        "speaker_notes",
    }
    if not isinstance(slide_outline, list) or len(slide_outline) < 4:
        raise CourseContentError("slide_outline must include at least 4 model slides")
    for slide in slide_outline:
        if not isinstance(slide, dict) or not slide_fields <= set(slide):
            raise CourseContentError("each slide must include the complete model contract")
        if not _nonblank_string_list(slide.get("bullet_points")):
            raise CourseContentError("each slide must include model bullet_points")
        if any(
            not str(slide.get(field) or "").strip()
            for field in ("title", "layout", "visual_hint", "speaker_notes")
        ):
            raise CourseContentError("slide narrative fields must be model supplied")

    hands_on_guide = parsed.get("hands_on_guide")
    guide_fields = {"scenario", "steps", "deliverables", "acceptance_criteria"}
    if not isinstance(hands_on_guide, dict) or not guide_fields <= set(hands_on_guide):
        raise CourseContentError("hands_on_guide must include the complete model contract")
    if not str(hands_on_guide.get("scenario") or "").strip() or any(
        not _nonblank_string_list(hands_on_guide.get(field))
        for field in ("steps", "deliverables", "acceptance_criteria")
    ):
        raise CourseContentError("hands_on_guide content must be model supplied")


def _nonblank_string_list(
    value: Any,
    *,
    min_items: int = 1,
    allow_empty: bool = False,
) -> bool:
    if not isinstance(value, list):
        return False
    if not value:
        return allow_empty and min_items == 1
    if len(value) < min_items:
        return False
    return all(isinstance(item, str) and bool(item.strip()) for item in value)


def _unwrap_content_payload(parsed: dict[str, Any]) -> dict[str, Any]:
    if _looks_like_content_payload(parsed):
        return parsed

    for key in CONTENT_WRAPPER_KEYS:
        value = parsed.get(key)
        if isinstance(value, dict):
            unwrapped = _unwrap_content_payload(value)
            if _looks_like_content_payload(unwrapped):
                merged = dict(parsed)
                merged.update(unwrapped)
                return merged
    return parsed


def _looks_like_content_payload(value: dict[str, Any]) -> bool:
    candidate_keys = set(REQUIRED_CONTENT_FIELDS)
    for aliases in CONTENT_FIELD_ALIASES.values():
        candidate_keys.update(aliases)
    candidate_keys.update({"body", "lecture_notes"})
    return any(key in value for key in candidate_keys)


def _missing_content_value(value: Any) -> bool:
    return value is None or value == "" or value == []


def _content_body_text(parsed: dict[str, Any]) -> str:
    for key in ("body", "text", "markdown", "raw_content"):
        value = _normalize_text(parsed.get(key))
        if value:
            return value
    lecture_notes = parsed.get("lecture_notes")
    if isinstance(lecture_notes, dict):
        for key in ("body", "content", "text"):
            value = _normalize_text(lecture_notes.get(key))
            if value:
                return value
    value = _normalize_text(lecture_notes)
    return value or ""


def _title_from_notes(parsed: dict[str, Any]) -> str | None:
    lecture_notes = parsed.get("lecture_notes")
    if isinstance(lecture_notes, dict):
        return _limit_text(lecture_notes.get("title"), 120)
    return None


def _first_sentence_excerpt(text: str, *, max_length: int) -> str:
    parts = [part.strip() for part in re.split(r"(?<=[。.!?])\s+", text) if part.strip()]
    return _limit_text(parts[0] if parts else text, max_length) or text[:max_length]


def _last_sentence_excerpt(text: str, *, max_length: int) -> str:
    parts = [part.strip() for part in re.split(r"(?<=[。.!?])\s+", text) if part.strip()]
    return _limit_text(parts[-1] if parts else text, max_length) or text[:max_length]


def _canonicalize_sections_value(value: Any, *, chapter_title: str) -> Any:
    if isinstance(value, list):
        if all(isinstance(item, str) for item in value):
            return [
                {
                    "section_title": _limit_text(item, 120) or f"{chapter_title}要点",
                    "explanation": f"{item}是本章需要掌握的关键内容，需要结合案例和实操检查理解。",
                    "why_it_matters": "它直接影响本章任务能否完成。",
                    "usage_scenario": "适合在完成章节实操前作为检查项。",
                    "example": f"围绕“{item}”写出一个输入、处理、输出示例。",
                }
                for item in value
            ]
        return value
    if isinstance(value, dict):
        return [
            {
                "section_title": _limit_text(
                    value.get("section_title") or value.get("title") or chapter_title,
                    120,
                )
                or chapter_title,
                "explanation": _limit_text(
                    value.get("explanation")
                    or value.get("content")
                    or value.get("body")
                    or value.get("description"),
                    1600,
                )
                or "本小节用于解释章节中的一个关键概念。",
                "why_it_matters": value.get("why_it_matters") or value.get("why"),
                "usage_scenario": value.get("usage_scenario") or value.get("scenario"),
                "example": value.get("example"),
                "common_mistakes": value.get("common_mistakes") or value.get("pitfalls"),
                "key_terms": value.get("key_terms") or value.get("terms"),
            }
        ]
    if isinstance(value, str):
        return [
            {
                "section_title": chapter_title,
                "explanation": value,
                "why_it_matters": "这是本章正文的核心内容，需要结合任务完成情况检查。",
                "usage_scenario": "适合在章节学习和实操复盘时使用。",
                "example": f"围绕“{chapter_title}”完成一个最小案例并记录结果。",
            }
        ]
    return value


def _normalize_objectives(value: Any, *, chapter_title: str) -> list[str]:
    objectives = _normalize_list(value)[:5]
    while len(objectives) < 2:
        objectives.append(f"能说明{chapter_title}的核心概念和应用场景")
        if len(objectives) < 2:
            objectives.append(f"能围绕{chapter_title}完成一个可检查的小任务")
    return _dedupe(objectives)[:5]


def _normalize_sections(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise CourseContentError("course content sections must be a list")

    sections: list[dict[str, Any]] = []
    for raw_section in value[:6]:
        if not isinstance(raw_section, dict):
            raise CourseContentError("course content section must be an object")
        section = {
            "section_title": _limit_text(
                raw_section.get("section_title") or raw_section.get("title"),
                120,
            )
            or "小节",
            "explanation": _limit_text(
                raw_section.get("explanation")
                or raw_section.get("content")
                or raw_section.get("body")
                or raw_section.get("description"),
                1600,
            )
            or "本小节用于解释章节中的一个关键概念。",
            "why_it_matters": _limit_text(
                raw_section.get("why_it_matters") or raw_section.get("why"),
                800,
            )
            or "",
            "usage_scenario": _limit_text(
                raw_section.get("usage_scenario") or raw_section.get("scenario"),
                800,
            )
            or "",
            "example": _limit_text(raw_section.get("example"), 1200) or "",
            "common_mistakes": _normalize_list(
                raw_section.get("common_mistakes") or raw_section.get("pitfalls")
            )[:5],
            "key_terms": _normalize_list(raw_section.get("key_terms") or raw_section.get("terms"))[:6],
        }
        sections.append(CourseContentSection.model_validate(section).model_dump())
    while sections and len(sections) < 3:
        base = sections[-1]
        sections.append(
            CourseContentSection(
                section_title=f"{base['section_title']}的应用检查",
                explanation=(
                    f"在完成“{base['section_title']}”学习后，需要把它对应到一个具体操作、"
                    "一个可观察结果和一个自检标准，避免只停留在概念阅读。"
                ),
                why_it_matters="应用检查能帮助学习者确认自己是否真正掌握本章内容。",
                usage_scenario="适合在进入实操任务前使用。",
                example="写下本小节的输入、处理动作和预期输出。",
                common_mistakes=["只记录概念，没有留下可检查的学习成果。"],
                key_terms=_normalize_list(base.get("key_terms"))[:6],
            ).model_dump()
        )
    if not sections:
        raise CourseContentError("course content sections must include at least one item")
    return sections


def _normalize_examples(value: Any, *, parsed: dict[str, Any]) -> list[dict[str, Any]]:
    if value is None:
        case_study = parsed.get("case_study") if isinstance(parsed.get("case_study"), dict) else {}
        value = [case_study] if case_study else []
    if not isinstance(value, list):
        value = [value] if isinstance(value, dict) else []

    examples: list[dict[str, Any]] = []
    for raw_example in value[:3]:
        if not isinstance(raw_example, dict):
            raise CourseContentError("course content example must be an object")
        example_type = str(raw_example.get("example_type") or "case")
        if example_type not in {"case", "code"}:
            example_type = "case"
        code = raw_example.get("code")
        example = {
            "example_type": example_type,
            "title": _limit_text(raw_example.get("title"), 120) or "示例",
            "description": _limit_text(raw_example.get("description"), 1000)
            or "通过一个简短示例帮助理解本章内容。",
            "steps": _normalize_list(raw_example.get("steps"))[:5],
            "code": _limit_text(code, 800) if code is not None else None,
        }
        examples.append(CourseContentExample.model_validate(example).model_dump())
    return examples


def _normalize_case_study(value: Any, *, parsed: dict[str, Any]) -> dict[str, Any]:
    raw_case = value if isinstance(value, dict) else {}
    if not raw_case:
        examples = parsed.get("examples")
        if isinstance(examples, list) and examples and isinstance(examples[0], dict):
            raw_case = examples[0]
    case_study = {
        "title": _limit_text(raw_case.get("title"), 120)
        or f"{_limit_text(parsed.get('chapter_title'), 80) or '本章'}案例",
        "description": _limit_text(raw_case.get("description"), 1200)
        or _limit_text(parsed.get("intro"), 1000)
        or "通过一个小案例把本章知识点连接成可理解的学习场景。",
        "steps": _normalize_list(raw_case.get("steps"))[:8]
        or ["确认场景", "应用关键知识点", "记录结果"],
        "expected_result": _limit_text(raw_case.get("expected_result"), 800)
        or _limit_text(parsed.get("summary"), 800)
        or "能够说明案例如何支撑本章目标。",
    }
    return CourseContentCaseStudy.model_validate(case_study).model_dump()


def _normalize_hands_on_task(value: Any, *, parsed: dict[str, Any]) -> dict[str, Any]:
    raw_task = value if isinstance(value, dict) else {}
    chapter_title = _limit_text(parsed.get("chapter_title"), 120) or "本章"
    task = {
        "title": _limit_text(raw_task.get("title"), 120) or f"完成{chapter_title}实操",
        "description": _limit_text(raw_task.get("description"), 1200)
        or f"围绕{chapter_title}完成一个可检查的小任务。",
        "steps": _normalize_list(raw_task.get("steps"))[:8]
        or ["复述章节目标", "完成最小任务", "记录验证结果"],
        "deliverables": _normalize_list(raw_task.get("deliverables"))[:6]
        or ["任务记录", "自检结论"],
        "acceptance_criteria": _normalize_list(raw_task.get("acceptance_criteria"))[:6]
        or ["成果能对应章节目标", "步骤记录清晰可复盘"],
    }
    return CourseContentHandsOnTask.model_validate(task).model_dump()


def _normalize_lecture_notes(
    value: Any,
    *,
    chapter_title: str,
    intro: str,
    sections: list[dict[str, Any]],
    summary: str,
) -> dict[str, Any]:
    raw_notes = value if isinstance(value, dict) else {}
    section_lines: list[str] = []
    key_points: list[str] = []
    examples: list[str] = []
    for section in sections:
        title = str(section.get("section_title") or "")
        explanation = str(section.get("explanation") or "")
        why = str(section.get("why_it_matters") or "")
        scenario = str(section.get("usage_scenario") or "")
        example = str(section.get("example") or "")
        if title or explanation:
            section_lines.append(
                "\n".join(
                    part
                    for part in (
                        f"【{title}】" if title else "",
                        explanation,
                        f"价值：{why}" if why else "",
                        f"使用场景：{scenario}" if scenario else "",
                        f"示例：{example}" if example else "",
                    )
                    if part
                )
            )
        key_points.extend(_normalize_list(section.get("key_terms")))
        if example:
            examples.append(example)

    body = (
        _limit_text(raw_notes.get("body"), 4000)
        or _limit_text(raw_notes.get("content"), 4000)
        or _limit_text("\n\n".join([intro, *section_lines, summary]), 4000)
        or intro
    )
    notes = {
        "title": _limit_text(raw_notes.get("title"), 120) or f"{chapter_title}讲义",
        "body": body,
        "key_points": _normalize_list(raw_notes.get("key_points"))[:8]
        or _dedupe(key_points)[:8]
        or [chapter_title],
        "examples": _normalize_list(raw_notes.get("examples"))[:5]
        or _dedupe(examples)[:5],
    }
    return CourseContentLectureNotes.model_validate(notes).model_dump()


def _normalize_slide_outline(
    value: Any,
    *,
    chapter_title: str,
    intro: str,
    sections: list[dict[str, Any]],
    summary: str,
    content_type: str,
) -> list[dict[str, Any]]:
    raw_slides = value if isinstance(value, list) else []
    slides: list[dict[str, Any]] = []
    for index, raw_slide in enumerate(raw_slides[:8], start=1):
        if not isinstance(raw_slide, dict):
            continue
        bullet_points = _normalize_list(
            raw_slide.get("bullet_points")
            or raw_slide.get("points")
            or raw_slide.get("bullets")
        )[:6]
        if not bullet_points:
            bullet_points = [chapter_title]
        slides.append(
            CourseContentSlideOutlineItem(
                slide_index=_normalize_positive_int(raw_slide.get("slide_index")) or index,
                title=_limit_text(raw_slide.get("title"), 120) or f"{chapter_title}要点",
                layout=_limit_text(raw_slide.get("layout"), 64) or "content",
                bullet_points=bullet_points,
                visual_hint=_limit_text(raw_slide.get("visual_hint"), 300)
                or "使用本章关键流程或示例截图作为视觉提示。",
                speaker_notes=_limit_text(raw_slide.get("speaker_notes"), 800)
                or "讲解时关联本章讲义、章节目标和实操要求。",
            ).model_dump()
        )

    if slides:
        return slides

    target_count = 4 if content_type == "full" else 2
    base_slides = [
        {
            "title": chapter_title,
            "layout": "cover",
            "bullet_points": [intro],
            "visual_hint": "展示本章标题、学习目标和章节产出。",
            "speaker_notes": "说明本章在课程中的位置，以及学习完成后的可检查成果。",
        }
    ]
    for section in sections[: max(1, target_count - 2)]:
        base_slides.append(
            {
                "title": str(section.get("section_title") or "核心要点"),
                "layout": "content",
                "bullet_points": [
                    str(section.get("explanation") or ""),
                    str(section.get("why_it_matters") or ""),
                    str(section.get("example") or ""),
                ],
                "visual_hint": "用流程图、字段示例或步骤清单呈现本页内容。",
                "speaker_notes": "本页内容必须对应讲义中的小节，不扩展无关主题。",
            }
        )
    base_slides.append(
        {
            "title": "实操与小结",
            "layout": "summary",
            "bullet_points": [summary, "完成配套实操并对照验收标准自检。"],
            "visual_hint": "展示实操步骤和验收标准清单。",
            "speaker_notes": "收束本章重点，引导学习者进入实操指南和章节测验。",
        }
    )
    return [
        CourseContentSlideOutlineItem(
            slide_index=index,
            title=_limit_text(slide["title"], 120) or f"第 {index} 页",
            layout=_limit_text(slide["layout"], 64) or "content",
            bullet_points=[point for point in _normalize_list(slide["bullet_points"]) if point][:6]
            or [chapter_title],
            visual_hint=_limit_text(slide["visual_hint"], 300) or "",
            speaker_notes=_limit_text(slide["speaker_notes"], 800) or "",
        ).model_dump()
        for index, slide in enumerate(base_slides[:8], start=1)
    ]


def _normalize_hands_on_guide(
    value: Any,
    *,
    hands_on_task: dict[str, Any],
) -> dict[str, Any]:
    raw_guide = value if isinstance(value, dict) else {}
    guide = {
        "scenario": _limit_text(raw_guide.get("scenario"), 800)
        or _limit_text(raw_guide.get("description"), 800)
        or str(hands_on_task.get("description") or ""),
        "steps": _normalize_list(raw_guide.get("steps"))[:8]
        or _normalize_list(hands_on_task.get("steps"))[:8],
        "deliverables": _normalize_list(raw_guide.get("deliverables"))[:6]
        or _normalize_list(hands_on_task.get("deliverables"))[:6],
        "acceptance_criteria": _normalize_list(raw_guide.get("acceptance_criteria"))[:6]
        or _normalize_list(hands_on_task.get("acceptance_criteria"))[:6],
    }
    return CourseContentHandsOnGuide.model_validate(guide).model_dump()


def _normalize_check_questions(
    value: Any,
    *,
    sections: list[dict[str, Any]],
    chapter_title: str,
) -> list[str]:
    questions = _normalize_list(value)[:6]
    for section in sections:
        if len(questions) >= 3:
            break
        title = str(section.get("section_title") or "").strip()
        if title:
            questions.append(f"{title}如何帮助完成{chapter_title}？")
    while len(questions) < 2:
        questions.append(f"完成{chapter_title}后，你能提交什么学习成果？")
        questions.append(f"{chapter_title}中最容易出错的一步是什么？")
    deduped = _dedupe(questions)
    while len(deduped) < 2:
        deduped.append(f"{chapter_title}中最容易出错的一步是什么？")
        deduped = _dedupe(deduped)
    return deduped[:6]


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


def _normalize_positive_int(value: Any) -> int:
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return 0
    return max(0, parsed)


def _safe_course_content_failure_code(error: BaseException) -> str:
    reason = fallback_reason_from_exception(error)
    return (
        reason
        if reason in _SAFE_COURSE_CONTENT_FAILURE_CODES
        else "schema_validation_failed"
    )


def _course_content_safe_log_context(
    error: BaseException,
    *,
    validation_metadata: Any,
) -> dict[str, Any]:
    """Return log metadata that cannot carry provider or Pydantic text."""

    metadata = validation_metadata if isinstance(validation_metadata, Mapping) else {}
    content_hash = str(metadata.get("assistant_content_sha256") or "").lower()
    content_bytes = metadata.get("assistant_content_bytes")
    error_count = metadata.get("validation_error_count")
    return {
        "agent_name": "course_content_agent",
        "fallback_reason": _safe_course_content_failure_code(error),
        "error_type": error.__class__.__name__,
        "validation_contract": (
            "phase4.rag.course_content.validation.v1"
            if metadata.get("contract_version")
            == "phase4.rag.course_content.validation.v1"
            else ""
        ),
        "validation_status": (
            metadata.get("validation_status")
            if metadata.get("validation_status") in {"failed", "passed"}
            else "failed"
        ),
        "validation_error_count": (
            max(0, int(error_count))
            if isinstance(error_count, int | float)
            else 0
        ),
        "assistant_content_bytes": (
            max(0, int(content_bytes))
            if isinstance(content_bytes, int | float)
            else 0
        ),
        "assistant_content_sha256": (
            content_hash if re.fullmatch(r"[0-9a-f]{64}", content_hash) else ""
        ),
    }


def _safe_response_excerpt(value: Any, *, max_length: int = 1000) -> str:
    if value is None:
        return ""
    text = strip_think_blocks(str(value))
    text = re.sub(r"\s+", " ", text).strip()
    return text[:max_length]


def _normalize_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [
            normalized
            for item in value
            if (normalized := _normalize_text(item)) is not None
        ]
    if isinstance(value, tuple | set):
        return [
            normalized
            for item in value
            if (normalized := _normalize_text(item)) is not None
        ]
    normalized = _normalize_text(value)
    return [] if normalized is None else [normalized]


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


def _section_example(request: CourseContentRequest, point: str) -> str:
    if _is_programming_content(request):
        if "python" in request.course_title.lower() or "python" in request.chapter_goal.lower():
            return (
                "示例：先写一个最小函数接收输入，再打印处理结果，确认输入、处理、输出三步都能被观察。"
            )
        return "示例：用一个最小 demo 验证本节概念，保留输入参数、执行步骤和输出结果。"
    return f"示例：选择一个与{request.chapter_title}相关的小场景，说明{point}如何影响最终结果。"


def _is_programming_content(request: CourseContentRequest) -> bool:
    combined = " ".join(
        [
            request.course_title,
            request.module_title,
            request.chapter_title,
            request.chapter_goal,
            " ".join(request.key_points),
        ]
    ).lower()
    programming_keywords = [
        "python",
        "javascript",
        "typescript",
        "fastapi",
        "vue",
        "react",
        "sql",
        "api",
        "rag",
        "爬虫",
        "requests",
        "beautifulsoup",
        "embedding",
        "向量",
        "检索",
        "代码",
        "编程",
        "前端",
        "后端",
        "接口",
        "开发",
    ]
    return any(keyword in combined for keyword in programming_keywords)
