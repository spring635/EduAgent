import asyncio
import json
import logging
import math
import re
import threading
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

from pydantic import ValidationError

from app.core.config import get_settings
from app.llm.base import LLMEmptyResponseError
from app.schemas.course_planning import (
    CoursePlanningChapter,
    CoursePlanningModule,
    CoursePlanningRequest,
    CoursePlanningResponse,
    RagCoursePlanningChapter,
    RagCoursePlanningResponse,
)
from app.services.personalized_rag_resource_service import (
    build_rule_rag_package,
    is_rag_topic,
)
from app.services.llm_service import (
    StructuredOutputFailure,
    StructuredOutputIssue,
    build_json_prompt,
    call_model_repair,
    chat,
    fallback_reason_from_exception,
    is_fail_closed_provider_observer_error,
    llm_finish_reason_for_content,
    mark_partial_output_recovered,
    parse_and_validate_structured_output,
    record_structured_output_failure,
    record_structured_output_metadata,
    record_structured_output_result,
)
from app.agents.course_planning_contract import (
    PlanningContractBundle,
    rag_node_contract_bundle,
    rag_node_envelope_issues,
    rag_node_provider_contract_issues,
    rag_structure_contract_bundle,
    rag_structure_envelope_issues,
    rag_structure_provider_contract_issues,
    render_planning_contract_block,
)
from app.agents.competition_course_planning_contract import (
    COMPETITION_RAG_COMPACT_NODE_CONTRACT_VERSION,
    COMPETITION_RAG_COMPACT_STRUCTURE_CONTRACT_VERSION,
    CompetitionCompactPlanningStructure,
    compact_node_size_issue,
    compact_node_system_prompt,
    compact_structure_size_issue,
    compact_structure_tag_cover_issue,
    compact_structure_system_prompt,
    expand_compact_node,
    expand_compact_structure,
)
from app.services.generation_budget import (
    GenerationBudgetExceeded,
    GenerationCancelled,
    ProviderDispatchClassificationError,
)
from app.services.grounding_transport_service import GroundingTransportError
from app.services.planning_diagnostic_observability import (
    PlanningDiagnosticContext,
    PlanningDiagnosticError,
)


logger = logging.getLogger(__name__)

PHASE4_RAG_PLANNING_INITIAL_SYSTEM_MAX_UTF8_BYTES = 9448
PHASE4_RAG_PLANNING_REPAIR_SYSTEM_MAX_UTF8_BYTES = 9448

PHASE4_RAG_PLANNING_PROMPT = """You are EduAGent's Phase 4 RAG course planning Agent.
Phase 4 RAG personalization rules:
- learner_segment is required and must be copied to every chapter.
- beginner emphasizes concepts, intuitive examples, and step-by-step operation;
  backend_developer emphasizes implementation, APIs, debugging, and engineering trade-offs;
  knowledge_operator emphasizes document governance, knowledge quality, operating workflow,
  evaluation, and permission boundaries.
- Every chapter must use only the fixed knowledge_tags declared by the request/contract.
- knowledge_tags describe course structure only; they are not knowledge evidence.
- Do not create chunk_id, citation, retrieval evidence, or knowledge_insufficient fields.
- Do not create or modify a PPT schema. Existing legacy slide requirement fields may remain empty.
"""

REQUIRED_PLANNING_FIELDS = (
    "course_title",
    "course_goal",
    "target_audience",
    "difficulty",
    "prerequisites",
    "modules",
    "estimated_total_hours",
    "difficulty_progression",
    "learning_path_summary",
    "confidence",
)

THINK_BLOCK_PATTERN = re.compile(r"<think\b[^>]*>.*?</think>", re.IGNORECASE | re.DOTALL)
OPEN_THINK_PATTERN = re.compile(r"<think\b[^>]*>.*", re.IGNORECASE | re.DOTALL)
PLANNING_NODE_STABLE_ID_PATTERN = re.compile(r"^[a-z0-9][a-z0-9-]{0,63}$")

COURSE_PLANNING_SYSTEM_PROMPT = build_json_prompt(
    """你是“智学工坊”的课程规划 Agent。
你只负责生成课程结构，不生成完整课程正文。
请根据学习目标和画像诊断结果生成课程标题、课程目标、模块、章节、学习路径。
请只输出合法 JSON。不要输出 markdown。不要输出解释文字。
章节数量控制在 5 到 12 个之间。
每章必须有学习目标、预计学习时间和关键知识点。
正式课程 formal 必须为后续 6 个固定模块提供规划依据：
1. 学习路径
2. 讲义
3. PPT式课件
4. 实操指南
5. 分阶练习
6. 章节测验
如果信息不足，请生成保守的入门课程结构，不要编造用户不存在的背景。
如果学习目标包含“完成 demo / 项目 / 测试 / 交付物 / 实战”，必须按项目交付型路径规划：
- 课程标题要明确最终成果。
- 章节必须围绕最终交付物展开，不能只输出“目标拆解、核心概念、关键流程、总结复盘”。
- 技术类课程必须包含环境准备、工具使用、核心流程、实操交付、测试验收与复盘。
- 每章 chapter_goal 必须说明本章可产出的具体成果。
- 技术类、项目类、实战类课程每章必须填写 expected_deliverable 和 acceptance_criteria。
必须严格依据画像诊断结果（profile_diagnosis_result）调整课程视角与深度：
- 如果诊断显示学习者是企业运营/非技术背景（recommended_difficulty 含 business/运营/管理 等），课程必须侧重业务流程、配置、效果评估、知识来源管理与运营实操，避免深度代码实现、环境搭建或前端开发章节。
- 如果诊断显示学习者偏零基础（recommended_difficulty 含 入门/基础/beginner），课程必须侧重概念理解、引导式步骤与最小可运行结果，避免高级实现细节。
  - 对于 RAG 主题的 beginner 课程：严禁任何代码编写章节。只能用截图/流程图展示操作步骤，章节标题必须为中文且不含英文技术术语。
  - 举例允许的 beginner 章节："认识 RAG 是什么"、"RAG 的工作流程"、"运行已有 Demo"、"观察检索结果"、"评估回答质量"、"总结与拓展"
  - 举例禁止的 beginner 章节："环境搭建"、"安装 Python"、"编写检索代码"、"FastAPI 接口开发"、"前端页面"
- 如果诊断显示学习者有工程背景（recommended_difficulty 含 中级/intermediate/开发 等），课程方可侧重工程实现、架构与部署。
- 每章 difficulty 必须与画像推荐难度一致，测评与练习要求也必须与画像意图一致。
- 课程章节必须紧密围绕用户原始目标主题，不得加入与目标无关的旁支主题（如目标为后端实现时不应规划前端页面章节）。
- ⚠️ 当主题涉及 "RAG" / "检索增强生成" / "知识库问答" 或类似技术主题时，必须严格执行以下禁止列表：
  - ❌ 禁止出现"前端"、"页面设计"、"CSS"、"HTML"、"JavaScript"、"Vue"、"React" 等前端技术章节标题
  - ❌ 禁止出现"性能模块"、"项目优化"、"系统联调"、"测试联调" 等非 RAG 核心章节
  - ❌ 禁止 beginner 画像出现"代码编写"、"环境搭建"、"API 开发"、"FastAPI 路由" 等章节
  - ✅ 允许的章节类型：概念理解、流程讲解、Demo 演示操作、知识库配置、检索测试、结果验证、评估方法
  - ✅ 合理的章节示例：["RAG 核心概念与工作流程", "知识库构建与检索测试", "运行最小问答 Demo", "检索结果质量评估", "知识库运营与维护", "学习总结与下一步"]
- 每章的 key_points 必须使用知识库文档中的核心术语（如 "RAG"、"检索"、"引用"、"知识库"、"评估"、"chunk"、"embedding"、"BM25" 等），以便后续知识引用匹配。

JSON 必须包含以下字段：
{
  "course_title": "",
  "course_goal": "",
  "course_summary": "",
  "target_audience": "",
  "difficulty": "",
  "estimated_total_hours": 8.0,
  "difficulty_progression": "",
  "learning_path_summary": "",
  "confidence": 0.0,
  "prerequisites": [],
  "modules": [
    {
      "module_index": 1,
      "module_id": "m1",
      "module_title": "",
      "module_goal": "",
      "chapters": [
        {
          "chapter_index": 1,
          "chapter_id": "ch-1-1",
          "chapter_title": "",
          "chapter_goal": "",
          "estimated_minutes": 45,
          "difficulty": "",
          "key_points": [],
          "lecture_note_requirements": [],
          "slide_requirements": [],
          "hands_on_requirements": [],
          "tiered_practice_requirements": [],
          "quiz_requirements": [],
          "expected_deliverable": "",
          "acceptance_criteria": []
        }
      ]
    }
  ],
  "source": "llm"
}
约束：
- modules 数量必须是 3 到 5 个。
- 每个模块的 chapters 数量必须是 2 到 4 个。
- 总章节数量必须是 5 到 12 个。
- key_points、lecture_note_requirements、slide_requirements、hands_on_requirements、tiered_practice_requirements、quiz_requirements、acceptance_criteria、prerequisites 必须是 JSON 字符串数组，每个元素是独立的一条完整要求；绝不能是单个字符串或用分号、换行拼接的文本。tiered_practice_requirements 请使用形如 ["basic: 完成示例", "advanced: 增加边界处理", "challenge: 完成扩展优化"] 的数组，每个档位一条。
- 只规划课程标题、简介、大纲、章节目标、关键点、学习时长、路径和难度递进。
- 每章的 lecture_note_requirements 说明讲义需要覆盖什么。
- 每章的 slide_requirements 说明 PPT式课件需要呈现什么。
- 每章的 hands_on_requirements 说明实操指南需要完成什么。
- 每章的 tiered_practice_requirements 说明 basic、advanced、challenge 三档练习如何递进。
- 每章的 quiz_requirements 说明章节测验要检查哪些知识点。
- 不要生成完整课程正文。
- 不要生成练习题、测试题或答案。
- 不要生成审核结论。
- 如果信息不足，也必须由模型明确填写上述全部字段；后端不会补写课程目标、路径、难度递进或章节交付内容。"""
)

LLMChat = Callable[..., Awaitable[str | None]]


class CoursePlanningError(Exception):
    """Raised when course planning output cannot be trusted."""


class CoursePlanningAgent:
    def __init__(self, *, llm_chat: LLMChat | None = None) -> None:
        self.llm_chat = llm_chat or chat

    def plan(
        self,
        payload: CoursePlanningRequest | dict[str, Any],
        *,
        diagnostic_context: PlanningDiagnosticContext | None = None,
        competition_compact: bool = False,
    ) -> dict[str, Any]:
        request = CoursePlanningRequest.model_validate(payload)
        return _run_async_from_sync(
            self.plan_async(
                request,
                diagnostic_context=diagnostic_context,
                competition_compact=competition_compact,
            )
        )

    def plan_node(
        self,
        payload: CoursePlanningRequest | dict[str, Any],
        *,
        module_index: int,
        chapter_index: int,
        expected_node: RagCoursePlanningChapter | dict[str, Any],
        diagnostic_context: PlanningDiagnosticContext | None = None,
    ) -> dict[str, Any]:
        return _run_async_from_sync(
            self.plan_node_async(
                payload,
                module_index=module_index,
                chapter_index=chapter_index,
                expected_node=expected_node,
                diagnostic_context=diagnostic_context,
            )
        )

    async def plan_node_async(
        self,
        payload: CoursePlanningRequest | dict[str, Any],
        *,
        module_index: int,
        chapter_index: int,
        expected_node: RagCoursePlanningChapter | dict[str, Any],
        diagnostic_context: PlanningDiagnosticContext | None = None,
    ) -> dict[str, Any]:
        request = CoursePlanningRequest.model_validate(payload)
        if not _is_phase4_rag_request(request) or request.learner_segment is None:
            raise CoursePlanningError("planning_node_requires_phase4_rag")
        if request.evidence_generation is None:
            raise GroundingTransportError(
                "grounding_transport_canonical_block_count_invalid"
            )
        try:
            seed = RagCoursePlanningChapter.model_validate(expected_node)
        except ValidationError:
            raise CoursePlanningError("planning_node_seed_invalid") from None
        _validate_planning_node_seed_identity(
            request=request,
            seed=seed,
            module_index=module_index,
            chapter_index=chapter_index,
        )
        try:
            return await self._plan_node_with_llm(
                request,
                seed=seed,
                module_index=module_index,
                chapter_index=chapter_index,
                diagnostic_context=diagnostic_context,
            )
        except (
            GenerationBudgetExceeded,
            GenerationCancelled,
            ProviderDispatchClassificationError,
            GroundingTransportError,
            PlanningDiagnosticError,
            CoursePlanningError,
        ):
            raise
        except Exception:
            logger.warning(
                "Unexpected grounded planning node provider failure",
                extra={
                    "agent_name": "course_planning_agent",
                    "error_message": "planning_grounded_provider_failed",
                },
            )
            raise CoursePlanningError("planning_grounded_provider_failed") from None

    async def plan_async(
        self,
        payload: CoursePlanningRequest | dict[str, Any],
        *,
        diagnostic_context: PlanningDiagnosticContext | None = None,
        competition_compact: bool = False,
    ) -> dict[str, Any]:
        request = CoursePlanningRequest.model_validate(payload)
        privacy_sensitive = bool(
            _is_phase4_rag_request(request)
            and (
                request.evidence_generation is not None
                or competition_compact is True
            )
        )
        fallback_exc: BaseException | None = None
        try:
            return await self._plan_with_llm(
                request,
                diagnostic_context=diagnostic_context,
                competition_compact_requested=competition_compact,
            )
        except (
            GenerationBudgetExceeded,
            GenerationCancelled,
            ProviderDispatchClassificationError,
            GroundingTransportError,
            PlanningDiagnosticError,
        ):
            raise
        except LLMEmptyResponseError as exc:
            if (
                _is_phase4_rag_request(request)
                and request.evidence_generation is not None
                and exc.finish_reason in {"length", "max_tokens"}
                and exc.partial_output
            ):
                setattr(
                    exc,
                    "structured_output_failure",
                    StructuredOutputFailure(classification="truncation"),
                )
                try:
                    repaired = await self._repair_course_planning_response(
                        request=request,
                        original_response="",
                        original_error=exc,
                        settings=get_settings(),
                        diagnostic_context=diagnostic_context,
                    )
                except (
                    GenerationBudgetExceeded,
                    GenerationCancelled,
                    ProviderDispatchClassificationError,
                    GroundingTransportError,
                    PlanningDiagnosticError,
                ):
                    raise
                except Exception as repair_exc:
                    if is_fail_closed_provider_observer_error(repair_exc):
                        raise
                    fallback_exc = repair_exc
                else:
                    structured_total_hours = _structured_total_hours_from_request(request)
                    if structured_total_hours is not None:
                        repaired["estimated_total_hours"] = structured_total_hours
                    logger.info(
                        "Course planning agent completed",
                        extra=_planning_completion_log_extra(
                            request=request,
                            output=repaired,
                            diagnostic_context=diagnostic_context,
                        ),
                    )
                    return repaired
            else:
                fallback_exc = exc
            logger.warning(
                "Course planning LLM agent failed; falling back to rules",
                extra=_planning_failure_log_extra(
                    fallback_exc,
                    diagnostic_context,
                    privacy_sensitive=privacy_sensitive,
                ),
            )
        except (CoursePlanningError, ValidationError) as exc:
            fallback_exc = exc
            logger.warning(
                "Course planning LLM agent failed; falling back to rules",
                extra=_planning_failure_log_extra(
                    exc,
                    diagnostic_context,
                    privacy_sensitive=privacy_sensitive,
                ),
            )
        except Exception as exc:
            if is_fail_closed_provider_observer_error(exc):
                raise
            fallback_exc = exc
            log_unexpected = (
                logger.warning
                if diagnostic_context is not None or privacy_sensitive
                else logger.exception
            )
            log_unexpected(
                "Unexpected course planning LLM agent failure; falling back to rules",
                extra=_planning_failure_log_extra(
                    exc,
                    diagnostic_context,
                    privacy_sensitive=privacy_sensitive,
                ),
            )
        fallback = plan_course_by_rules(request)
        if fallback_exc is not None:
            fallback["fallback_reason"] = fallback_reason_from_exception(fallback_exc)
            fallback["error_message"] = (
                "planning_diagnostic_planning_invalid"
                if diagnostic_context is not None
                else "planning_grounded_provider_failed"
                if privacy_sensitive
                else str(fallback_exc)
            )
            raw_excerpt = (
                ""
                if diagnostic_context is not None or privacy_sensitive
                else getattr(fallback_exc, "raw_response_excerpt", "")
            )
            if isinstance(raw_excerpt, str) and raw_excerpt:
                fallback["llm_raw_response_excerpt"] = raw_excerpt
        logger.info(
            "Course planning agent completed",
            extra=_planning_completion_log_extra(
                request=request,
                output=fallback,
                diagnostic_context=diagnostic_context,
            ),
        )
        return fallback

    async def _plan_with_llm(
        self,
        request: CoursePlanningRequest,
        *,
        diagnostic_context: PlanningDiagnosticContext | None,
        competition_compact_requested: bool = False,
    ) -> dict[str, Any]:
        settings = get_settings()
        competition_compact = _uses_competition_compact_planning(
            settings,
            request,
            explicitly_requested=competition_compact_requested,
        )
        response_text = await self.llm_chat(
            messages=[
                {
                    "role": "system",
                    "content": _planning_prompt_for(
                        request,
                        competition_compact=competition_compact,
                    ),
                },
                {
                    "role": "user",
                    "content": _planning_initial_user_prompt(request),
                },
            ],
            max_tokens=_planning_max_tokens(settings, request),
            temperature=settings.llm_temperature,
            response_format="json_object",
            raise_on_error=True,
            **_phase4_rag_thinking_chat_kwargs(request),
            **_planning_diagnostic_chat_kwargs(diagnostic_context, "initial"),
        )
        if response_text is None:
            raise CoursePlanningError("course planning LLM service returned no content")
        try:
            parsed = _parse_planning_for_request(
                response_text,
                request,
                competition_compact=competition_compact,
                diagnostic_context=diagnostic_context,
                diagnostic_invocation_kind="initial",
            )
        except (CoursePlanningError, ValidationError) as exc:
            if competition_compact:
                parsed = await self._repair_compact_course_planning_response(
                    request=request,
                    original_error=exc,
                    settings=settings,
                    diagnostic_context=diagnostic_context,
                )
            else:
                parsed = await self._repair_course_planning_response(
                    request=request,
                    original_response=response_text,
                    original_error=exc,
                    settings=settings,
                    diagnostic_context=diagnostic_context,
                )
        structured_total_hours = _structured_total_hours_from_request(request)
        if structured_total_hours is not None:
            parsed["estimated_total_hours"] = structured_total_hours
        logger.info(
            "Course planning agent completed",
            extra=_planning_completion_log_extra(
                request=request,
                output=parsed,
                diagnostic_context=diagnostic_context,
            ),
        )
        return parsed

    async def _plan_node_with_llm(
        self,
        request: CoursePlanningRequest,
        *,
        seed: RagCoursePlanningChapter,
        module_index: int,
        chapter_index: int,
        diagnostic_context: PlanningDiagnosticContext | None,
    ) -> dict[str, Any]:
        settings = get_settings()
        competition_compact = _uses_competition_compact_planning(settings, request)
        if competition_compact:
            system_prompt = build_json_prompt(
                compact_node_system_prompt(request.learner_segment)
            )
        else:
            contract = rag_node_contract_bundle(
                request.learner_segment,
                module_index=module_index,
                chapter_index=chapter_index,
                chapter_id=seed.chapter_id,
            )
            system_prompt = build_json_prompt(
                "You author exactly one Phase 4 RAG planning chapter node. Return a "
                "short complete replacement object within the frozen node envelope."
            ) + "\n" + render_planning_contract_block(contract)
        request_payload = {
            "evidence_generation": request.evidence_generation,
            "planning_node": {
                "module_index": module_index,
                "chapter_index": chapter_index,
                "chapter_id": seed.chapter_id,
                "learner_segment": request.learner_segment,
                "chapter_seed": seed.model_dump(mode="json"),
            },
        }
        if competition_compact:
            request_payload["planning_node"] = {
                "module_index": module_index,
                "chapter_index": chapter_index,
                "chapter_id": seed.chapter_id,
                "learner_segment": request.learner_segment,
                "semantic_seed": {
                    "chapter_title": seed.chapter_title,
                    "chapter_goal": seed.chapter_goal,
                    "knowledge_tags": seed.knowledge_tags,
                },
            }
        response_text = await self.llm_chat(
            messages=[
                {"role": "system", "content": system_prompt},
                {
                    "role": "user",
                    "content": json.dumps(
                        request_payload,
                        ensure_ascii=False,
                        sort_keys=True,
                        separators=(",", ":"),
                    ),
                },
            ],
            max_tokens=_planning_max_tokens(settings, request),
            temperature=settings.llm_temperature,
            response_format="json_object",
            raise_on_error=True,
            **_phase4_rag_thinking_chat_kwargs(request),
            **_planning_diagnostic_chat_kwargs(diagnostic_context, "initial"),
        )
        if response_text is None:
            raise CoursePlanningError("planning_node_provider_empty")
        try:
            chapter = _parse_planning_node_response(
                response_text,
                request=request,
                expected_chapter_id=seed.chapter_id,
                chapter_index=chapter_index,
                seed=seed,
                competition_compact=competition_compact,
                diagnostic_context=diagnostic_context,
                diagnostic_invocation_kind="initial",
            )
        except CoursePlanningError as exc:
            if competition_compact:
                raise
            chapter = await self._repair_planning_node_response(
                request=request,
                original_response=response_text,
                original_error=exc,
                module_index=module_index,
                chapter_index=chapter_index,
                expected_chapter_id=seed.chapter_id,
                settings=settings,
                diagnostic_context=diagnostic_context,
            )
        return {
            "chapter": chapter,
            "source": "llm",
            "fallback_used": False,
        }

    async def _repair_planning_node_response(
        self,
        *,
        request: CoursePlanningRequest,
        original_response: str,
        original_error: CoursePlanningError,
        module_index: int,
        chapter_index: int,
        expected_chapter_id: str,
        settings: Any,
        diagnostic_context: PlanningDiagnosticContext | None,
    ) -> dict[str, Any]:
        if request.learner_segment is None:  # pragma: no cover - request invariant
            raise CoursePlanningError("planning_node_requires_phase4_rag")
        contract = rag_node_contract_bundle(
            request.learner_segment,
            module_index=module_index,
            chapter_index=chapter_index,
            chapter_id=expected_chapter_id,
        )
        structured_failure = getattr(
            original_error,
            "structured_output_failure",
            None,
        )
        if not isinstance(structured_failure, StructuredOutputFailure):
            structured_failure = StructuredOutputFailure(
                classification="schema_validation_error"
            )
        repair_system_prompt = _planning_repair_system_prompt(
            contract,
            structured_failure,
        )
        repair_response = await call_model_repair(
            self.llm_chat,
            messages=[
                {"role": "system", "content": repair_system_prompt},
                {
                    "role": "user",
                    "content": _build_course_planning_repair_prompt(
                        request=request,
                        validation_error="planning_node_invalid",
                        raw_response_excerpt="",
                        structured_failure=structured_failure,
                    ),
                },
            ],
            max_tokens=_planning_max_tokens(settings, request),
            temperature=0,
            response_format="json_object",
            raise_on_error=True,
            **_phase4_rag_thinking_chat_kwargs(request),
            **_planning_diagnostic_chat_kwargs(diagnostic_context, "repair"),
        )
        if repair_response is None:
            raise CoursePlanningError("planning_node_repair_empty") from original_error
        try:
            repaired = _parse_planning_node_response(
                repair_response,
                request=request,
                expected_chapter_id=expected_chapter_id,
                chapter_index=chapter_index,
                diagnostic_context=diagnostic_context,
                diagnostic_invocation_kind="repair",
            )
        except CoursePlanningError as repair_error:
            raise repair_error from original_error
        if (
            llm_finish_reason_for_content(original_response)
            in {"length", "max_tokens"}
            or getattr(original_error, "partial_output", False)
        ):
            mark_partial_output_recovered()
        return repaired

    async def _repair_course_planning_response(
        self,
        *,
        request: CoursePlanningRequest,
        original_response: str,
        original_error: BaseException,
        settings: Any,
        diagnostic_context: PlanningDiagnosticContext | None,
    ) -> dict[str, Any]:
        is_phase4_rag = _is_phase4_rag_request(request)
        original_excerpt = (
            "" if is_phase4_rag else _safe_response_excerpt(original_response)
        )
        setattr(
            original_error,
            "raw_response_excerpt",
            "" if diagnostic_context is not None or is_phase4_rag else original_excerpt,
        )
        logger.warning(
            "Course planning LLM response failed JSON/schema validation",
            extra=_planning_validation_log_extra(
                original_error,
                diagnostic_context=diagnostic_context,
                raw_response_excerpt=original_excerpt,
                privacy_sensitive=is_phase4_rag,
            ),
        )
        original_finish_reason = llm_finish_reason_for_content(original_response)
        structured_failure = getattr(
            original_error,
            "structured_output_failure",
            None,
        )
        if is_phase4_rag:
            if request.learner_segment is None:  # pragma: no cover - request invariant
                raise CoursePlanningError("RAG planning requires learner_segment")
            contract = rag_structure_contract_bundle(request.learner_segment)
            if not isinstance(structured_failure, StructuredOutputFailure):
                structured_failure = StructuredOutputFailure(
                    classification=(
                        "truncation"
                        if original_finish_reason in {"length", "max_tokens"}
                        else "schema_validation_error"
                    )
                )
            elif original_finish_reason in {"length", "max_tokens"} and (
                structured_failure.classification != "truncation"
            ):
                structured_failure = StructuredOutputFailure(
                    classification="truncation",
                    error_count=structured_failure.error_count,
                    issues=structured_failure.issues,
                )
            if original_finish_reason in {"length", "max_tokens"} or (
                isinstance(structured_failure, StructuredOutputFailure)
                and structured_failure.classification == "truncation"
            ):
                structured_failure = StructuredOutputFailure(
                    classification="truncation",
                    error_count=structured_failure.error_count,
                    issues=structured_failure.issues,
                )
            repair_system_prompt = _planning_repair_system_prompt(
                contract,
                structured_failure,
            )
        else:
            repair_system_prompt = build_json_prompt(
                "你是课程规划 JSON 修复器。根据用户提供的错误信息，修复并输出一个"
                "完整、合法的课程规划 JSON 对象，字段与数量必须完全符合课程规划契约："
                "顶层必须包含 course_title, course_goal, course_summary, target_audience, "
                "difficulty, prerequisites, modules, estimated_total_hours, "
                "difficulty_progression, learning_path_summary, confidence, source, "
                "fallback_used；modules 必须是 3 到 5 个；每个模块必须包含 module_id, "
                "module_title, module_goal, chapters，且每个模块的 chapters 必须是 2 到 4 个；"
                "每一章必须包含 chapter_id, chapter_title, chapter_goal, key_points, "
                "estimated_minutes, difficulty, lecture_note_requirements, "
                "slide_requirements, hands_on_requirements, tiered_practice_requirements, "
                "quiz_requirements, expected_deliverable, acceptance_criteria；"
                "key_points、lecture_note_requirements、slide_requirements、"
                "hands_on_requirements、tiered_practice_requirements、quiz_requirements、"
                "acceptance_criteria 以及顶层的 prerequisites 必须是 JSON 字符串数组，"
                "每个元素是独立的一条要求，绝不能是单个字符串或用分号拼接的文本；"
                "总章节数量必须是 5 到 12 个。只输出修正后的完整 JSON 对象，"
                "不要输出任何解释文字、markdown 或代码围栏。"
            )
        repair_response = await call_model_repair(
            self.llm_chat,
            messages=[
                {
                    "role": "system",
                    "content": repair_system_prompt,
                },
                {
                    "role": "user",
                    "content": _build_course_planning_repair_prompt(
                        request=request,
                        validation_error=str(original_error),
                        raw_response_excerpt=original_excerpt,
                        structured_failure=structured_failure,
                    ),
                },
            ],
            max_tokens=_planning_max_tokens(settings, request),
            temperature=0,
            response_format="json_object",
            raise_on_error=True,
            **_phase4_rag_thinking_chat_kwargs(request),
            **_planning_diagnostic_chat_kwargs(diagnostic_context, "repair"),
        )
        if repair_response is None:
            repair_error = CoursePlanningError("course planning repair returned no content")
            setattr(
                repair_error,
                "raw_response_excerpt",
                ""
                if diagnostic_context is not None or is_phase4_rag
                else original_excerpt,
            )
            raise repair_error from original_error
        try:
            repaired = _parse_planning_for_request(
                repair_response,
                request,
                diagnostic_context=diagnostic_context,
                diagnostic_invocation_kind="repair",
            )
        except (CoursePlanningError, ValidationError) as repair_exc:
            setattr(
                repair_exc,
                "raw_response_excerpt",
                (
                    ""
                    if diagnostic_context is not None or is_phase4_rag
                    else _safe_response_excerpt(repair_response)
                ),
            )
            logger.warning(
                "Course planning LLM schema repair failed; falling back to rules",
                extra=_planning_validation_log_extra(
                    repair_exc,
                    diagnostic_context=diagnostic_context,
                    raw_response_excerpt=getattr(
                        repair_exc,
                        "raw_response_excerpt",
                        "",
                    ),
                    privacy_sensitive=is_phase4_rag,
                ),
            )
            raise repair_exc from original_error
        logger.info(
            "Course planning LLM schema repair success",
            extra={
                "agent_name": "course_planning_agent",
                "event": "llm_schema_repair_success",
            },
        )
        if (
            original_finish_reason in {"length", "max_tokens"}
            or getattr(original_error, "partial_output", False)
        ):
            mark_partial_output_recovered()
        return repaired

    async def _repair_compact_course_planning_response(
        self,
        *,
        request: CoursePlanningRequest,
        original_error: BaseException,
        settings: Any,
        diagnostic_context: PlanningDiagnosticContext | None,
    ) -> dict[str, Any]:
        if request.learner_segment is None:  # pragma: no cover - request invariant
            raise CoursePlanningError("compact planning requires learner_segment")
        failure = getattr(original_error, "structured_output_failure", None)
        if not isinstance(failure, StructuredOutputFailure):
            failure = StructuredOutputFailure(classification="schema_validation_error")
        repair_response = await call_model_repair(
            self.llm_chat,
            messages=[
                {
                    "role": "system",
                    "content": build_json_prompt(
                        "You repair one compact EduAgent RAG planning object. Correct "
                        "every listed safe validation issue and return one complete "
                        "replacement object. Do not repeat, quote, or continue the "
                        "invalid response. "
                        + compact_structure_system_prompt(request.learner_segment)
                    ),
                },
                {
                    "role": "user",
                    "content": _build_compact_planning_repair_prompt(
                        request=request,
                        failure=failure,
                    ),
                },
            ],
            max_tokens=_planning_max_tokens(settings, request),
            temperature=0,
            response_format="json_object",
            raise_on_error=True,
            **_phase4_rag_thinking_chat_kwargs(request),
            **_planning_diagnostic_chat_kwargs(diagnostic_context, "repair"),
        )
        if repair_response is None:
            raise CoursePlanningError(
                "compact course planning repair returned no content"
            ) from original_error
        try:
            repaired = _parse_planning_for_request(
                repair_response,
                request,
                competition_compact=True,
                diagnostic_context=diagnostic_context,
                diagnostic_invocation_kind="repair",
            )
        except (CoursePlanningError, ValidationError) as repair_error:
            raise repair_error from original_error
        if getattr(original_error, "partial_output", False):
            mark_partial_output_recovered()
        return repaired


def parse_course_planning_response(
    response_text: str | None,
    *,
    finish_reason: str | None = None,
) -> dict[str, Any]:
    if not response_text or not response_text.strip():
        raise CoursePlanningError("course planning output is empty")
    cleaned_text = strip_think_blocks(response_text)
    try:
        result = parse_and_validate_structured_output(
            cleaned_text,
            schema=CoursePlanningResponse,
            finish_reason=finish_reason,
            normalizer=lambda parsed: _normalize_planning(
                parsed,
                source="llm",
                fallback_used=False,
            ),
        )
    except CoursePlanningError as error:
        error.fallback_reason = "schema_validation_failed"
        error.partial_output = True
        record_structured_output_failure(
            fallback_reason="schema_validation_failed",
            partial_output=True,
        )
        raise
    record_structured_output_result(result)
    if result.value is None:
        error = CoursePlanningError(
            f"course planning output rejected: {result.fallback_reason}"
        )
        error.fallback_reason = result.fallback_reason
        error.partial_output = result.partial_output
        raise error
    return result.value


def _build_course_planning_repair_prompt(
    *,
    request: CoursePlanningRequest,
    validation_error: str,
    raw_response_excerpt: str,
    structured_failure: StructuredOutputFailure | None = None,
) -> str:
    if _is_phase4_rag_request(request):
        failure = structured_failure or StructuredOutputFailure(
            classification="schema_validation_error",
        )
        repair_payload: dict[str, Any] = {
            "repair": {
                "classification": failure.classification,
                "error_count": failure.error_count,
                "errors": [
                    {
                        "field_path": list(issue.field_path),
                        "error_type": issue.error_type,
                    }
                    for issue in failure.issues
                ],
            }
        }
        if request.evidence_generation is not None:
            repair_payload = {
                "evidence_generation": request.evidence_generation,
                **repair_payload,
            }
        return json.dumps(
            repair_payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    request_json = json.dumps(_planning_request_payload(request), ensure_ascii=False)
    required_fields = ", ".join(
        [
            "course_title",
            "course_goal",
            "target_audience",
            "difficulty",
            "estimated_total_hours",
            "difficulty_progression",
            "learning_path_summary",
            "confidence",
            "prerequisites",
            "modules",
            "source",
        ]
    )
    return (
        "上一次课程规划输出不是可用 JSON 或未通过 schema 校验。\n"
        f"校验错误：{validation_error}\n"
        f"原始输出摘要（已截断）：{raw_response_excerpt}\n"
        f"课程输入：{request_json}\n\n"
        "请只返回一个最小可用课程规划 JSON 对象，不要输出 Markdown、代码块或解释文字。"
        f"顶层只需要补齐这些字段：{required_fields}。"
        "modules 使用 3-5 个模块，总章节数 5-12；每个章节必须由模型完整提供 chapter_title、"
        "chapter_goal、estimated_minutes、key_points、difficulty、lecture_note_requirements、"
        "slide_requirements、hands_on_requirements、tiered_practice_requirements、"
        "quiz_requirements、expected_deliverable、acceptance_criteria。source 固定为 llm。"
    )


def _build_compact_planning_repair_prompt(
    *,
    request: CoursePlanningRequest,
    failure: StructuredOutputFailure,
) -> str:
    payload: dict[str, Any] = {
        "repair": {
            "classification": failure.classification,
            "error_count": failure.error_count,
            "errors": [
                {
                    "field_path": list(issue.field_path),
                    "error_type": issue.error_type,
                }
                for issue in failure.issues
            ],
        }
    }
    if request.evidence_generation is not None:
        payload = {
            "evidence_generation": request.evidence_generation,
            **payload,
        }
    return json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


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
        raise CoursePlanningError("course planning async runner returned no result")
    return result


def plan_course_by_rules(
    payload: CoursePlanningRequest | dict[str, Any],
) -> dict[str, Any]:
    request = CoursePlanningRequest.model_validate(payload)
    if _is_phase4_rag_request(request):
        return _plan_phase4_rag_by_rules(request)
    goal = request.goal_recognition_result
    diagnosis = request.profile_diagnosis_result

    topic = _first_text(goal.topic, request.raw_learning_goal, "个性化学习主题")
    domain = _first_text(goal.domain, "通用学习")
    target_depth = _first_text(goal.target_depth, "形成可执行学习路径")
    intent_type = _first_text(goal.intent_type, "系统学习")
    baseline_level = _first_text(
        diagnosis.baseline_level,
        _baseline_from_base_level(diagnosis.base_level),
        "入门基础",
    )
    recommended_difficulty = _first_text(diagnosis.recommended_difficulty, "入门到中级")
    estimated_learning_time = _estimated_learning_time_from_request(request)
    preferences = _dedupe(
        _normalize_list(request.learning_preferences)
        + _normalize_list(diagnosis.learning_style_suggestions)
        + _normalize_list(diagnosis.learning_style_suggestion)
        + _normalize_list(request.preferred_style)
    )
    weaknesses = _dedupe(
        _normalize_list(diagnosis.knowledge_gaps)
        + _normalize_list(diagnosis.weaknesses)
    )
    module_count = 5
    prerequisites = _build_prerequisites(
        baseline_level=baseline_level,
        domain=domain,
        weaknesses=weaknesses,
    )
    project_profile = _project_delivery_profile(
        topic=topic,
        target_depth=target_depth,
        raw_learning_goal=request.raw_learning_goal,
    )
    modules = _build_rule_modules(
        topic=topic,
        domain=domain,
        target_depth=target_depth,
        recommended_difficulty=recommended_difficulty,
        module_count=module_count,
        estimated_learning_time=estimated_learning_time,
        project_profile=project_profile,
    )
    total_minutes = sum(
        chapter.estimated_minutes
        for module in modules
        for chapter in module.chapters
    )
    course_title = (
        project_profile["course_title"]
        if project_profile is not None
        else _build_course_title(topic=topic, target_depth=target_depth)
    )
    course_goal = (
        project_profile["course_goal"]
        if project_profile is not None
        else (
            f"帮助学习者围绕{topic}建立清晰知识框架，"
            f"按{recommended_difficulty}难度完成阶段化学习路径。"
        )
    )
    course_summary = (
        project_profile["course_summary"]
        if project_profile is not None
        else (
            f"围绕{topic}建立从目标拆解、核心概念、关键流程到阶段产出的课程大纲，"
            f"帮助学习者按{recommended_difficulty}难度逐步完成{target_depth}。"
        )
    )
    learning_path_summary = (
        project_profile["learning_path_summary"]
        if project_profile is not None
        else (
            f"建议先明确{topic}学习边界，再补齐必要先修知识，"
            "随后按模块完成概念理解、流程梳理、阶段产出规划和总结复盘。"
        )
    )

    result = {
        "course_title": course_title,
        "course_goal": course_goal,
        "course_summary": course_summary,
        "target_audience": _build_target_audience(
            baseline_level=baseline_level,
            domain=domain,
            preferences=preferences,
        ),
        "difficulty": recommended_difficulty,
        "prerequisites": prerequisites,
        "modules": [module.model_dump() for module in modules],
        "estimated_total_hours": round(total_minutes / 60, 1),
        "difficulty_progression": (
            f"课程从{baseline_level}可进入的基础概念开始，"
            f"逐步过渡到{recommended_difficulty}难度的流程拆解、应用规划和复盘提升。"
        ),
        "learning_path_summary": learning_path_summary,
        "confidence": _infer_rule_confidence(request),
        "source": "fallback",
        "fallback_used": True,
    }
    return CoursePlanningResponse.model_validate(result).model_dump()


def _is_phase4_rag_request(request: CoursePlanningRequest) -> bool:
    goal = request.goal_recognition_result
    return request.learner_segment is not None and is_rag_topic(
        request.raw_learning_goal,
        goal.topic,
        goal.domain,
    )


def _planning_max_tokens(settings: Any, request: CoursePlanningRequest) -> int:
    return min(settings.llm_max_tokens, 8192)


def _planning_request_payload(request: CoursePlanningRequest) -> dict[str, Any]:
    if _is_phase4_rag_request(request):
        return request.model_dump()
    return request.model_dump(exclude={"learner_segment", "evidence_generation"})


def _planning_initial_user_prompt(request: CoursePlanningRequest) -> str:
    payload = _planning_request_payload(request)
    if _is_phase4_rag_request(request):
        return "INPUT_REQUEST=" + json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    request_json = json.dumps(payload, ensure_ascii=False)
    return f"请规划以下课程大纲，并只返回 JSON：{request_json}"


def _planning_repair_system_prompt(
    contract: PlanningContractBundle,
    failure: StructuredOutputFailure,
) -> str:
    if failure.classification == "truncation":
        lead = (
            "You repair truncated Phase 4 RAG planning JSON. Discard the truncated "
            "fragment instead of continuing it. Return one shorter complete replacement "
            "object from MINIMAL_VALID_EXAMPLE."
        )
        selected_rules = [("truncation", contract.correction_actions["truncation"])]
    elif failure.classification == "json_syntax_error":
        lead = (
            "You repair invalid Phase 4 RAG planning JSON. Discard the invalid text and "
            "return one complete replacement object from MINIMAL_VALID_EXAMPLE."
        )
        selected_rules = [
            (
                "json_syntax_error",
                "Return one exact JSON object with no prose, fence, prefix, or suffix.",
            )
        ]
    else:
        lead = (
            "You repair Phase 4 RAG planning JSON. Correct every listed safe validation "
            "issue and return one complete replacement object."
        )
        error_types = sorted({issue.error_type for issue in failure.issues})
        selected_rules = [
            (error_type, contract.correction_actions[error_type])
            for error_type in error_types
            if error_type in contract.correction_actions
        ]
        if any(
            error_type not in contract.correction_actions
            for error_type in error_types
        ) or not selected_rules:
            selected_rules.append(
                (
                    "schema_other",
                    "Rebuild listed fields from MINIMAL_VALID_EXAMPLE using compact-contract types.",
                )
            )
    repair_rules = ";".join(
        f"{error_type}:{action}" for error_type, action in selected_rules
    )
    instruction = (
        f"{lead} REPAIR_CLASSIFICATION={failure.classification}. "
        f"REPAIR_RULES={repair_rules} Preserve IDENTITY_RULES byte-for-byte."
    )
    rendered = (
        build_json_prompt(instruction)
        + "\n"
        + render_planning_contract_block(contract)
    )
    if (
        len(rendered.encode("utf-8"))
        > PHASE4_RAG_PLANNING_REPAIR_SYSTEM_MAX_UTF8_BYTES
    ):
        raise CoursePlanningError("planning_repair_system_prompt_too_large")
    return rendered


def _planning_prompt_for(
    request: CoursePlanningRequest,
    *,
    competition_compact: bool = False,
) -> str:
    if not _is_phase4_rag_request(request):
        return COURSE_PLANNING_SYSTEM_PROMPT
    if request.learner_segment is None:  # pragma: no cover - guarded by request mode
        raise CoursePlanningError("RAG planning requires learner_segment")
    if competition_compact:
        return build_json_prompt(
            compact_structure_system_prompt(request.learner_segment)
        )
    contract = rag_structure_contract_bundle(request.learner_segment)
    rendered = (
        PHASE4_RAG_PLANNING_PROMPT
        + "\n\n"
        + render_planning_contract_block(contract)
    )
    if (
        len(rendered.encode("utf-8"))
        > PHASE4_RAG_PLANNING_INITIAL_SYSTEM_MAX_UTF8_BYTES
    ):
        raise CoursePlanningError("planning_initial_system_prompt_too_large")
    return rendered


def _parse_planning_node_response(
    response_text: str,
    *,
    request: CoursePlanningRequest,
    expected_chapter_id: str,
    chapter_index: int,
    seed: RagCoursePlanningChapter | None = None,
    competition_compact: bool = False,
    diagnostic_context: PlanningDiagnosticContext | None = None,
    diagnostic_invocation_kind: str = "initial",
) -> dict[str, Any]:
    cleaned = strip_think_blocks(response_text)
    if competition_compact:
        if seed is None:  # pragma: no cover - guarded by caller
            raise CoursePlanningError("planning_compact_node_seed_missing")

        def normalize_compact_node(value: Any) -> dict[str, Any]:
            return expand_compact_node(
                value,
                seed=seed,
                learner_segment=request.learner_segment,
            )

        result = parse_and_validate_structured_output(
            cleaned,
            schema=RagCoursePlanningChapter,
            finish_reason=llm_finish_reason_for_content(response_text),
            normalizer=normalize_compact_node,
            raw_contract_validator=lambda value: (
                (
                    StructuredOutputIssue(
                        field_path=(),
                        error_type="compact_node_output_too_large",
                    ),
                )
                if compact_node_size_issue(value)
                else ()
            ),
            diagnostic_context=diagnostic_context,
            diagnostic_invocation_kind=diagnostic_invocation_kind,
        )
        record_structured_output_result(result)
        if result.value is None:
            raise _planning_node_error(
                "planning_compact_node_output_invalid",
                failure=result.failure,
                fallback_reason=result.fallback_reason,
                partial_output=result.partial_output,
            )
        record_structured_output_metadata(
            {
                "contract_version": COMPETITION_RAG_COMPACT_NODE_CONTRACT_VERSION,
                "validation_status": "passed",
                "normalizer_transformations": [
                    "copy_frozen_node_identity",
                    "wrap_semantic_scalars_as_single_item_lists",
                    "copy_learner_segment_and_seed_runtime_fields",
                ],
            }
        )
        return RagCoursePlanningChapter.model_validate(result.value).model_dump(
            mode="json"
        )
    result = parse_and_validate_structured_output(
        cleaned,
        schema=RagCoursePlanningChapter,
        finish_reason=llm_finish_reason_for_content(response_text),
        raw_contract_validator=lambda value: tuple(
            StructuredOutputIssue(
                field_path=issue.field_path,
                error_type=issue.error_type,
            )
            for issue in rag_node_provider_contract_issues(
                value,
                learner_segment=request.learner_segment,
                expected_chapter_id=expected_chapter_id,
                chapter_index=chapter_index,
            )
        ),
        diagnostic_context=diagnostic_context,
        diagnostic_invocation_kind=diagnostic_invocation_kind,
    )
    record_structured_output_result(result)
    if result.value is None:
        raise _planning_node_error(
            "planning_node_output_invalid",
            failure=result.failure,
            fallback_reason=result.fallback_reason,
            partial_output=result.partial_output,
        )
    parsed = RagCoursePlanningChapter.model_validate(result.value)
    try:
        _assert_planning_node_identity(
            request=request,
            node=parsed,
            expected_chapter_id=expected_chapter_id,
            chapter_index=chapter_index,
            error_code="planning_node_output_identity_mismatch",
            error_type="value_mismatch",
        )
    except CoursePlanningError:
        record_structured_output_failure(
            fallback_reason="schema_validation_failed",
            partial_output=True,
        )
        raise
    dumped = parsed.model_dump(mode="json")
    envelope_issues = rag_node_envelope_issues(dumped)
    if envelope_issues:
        record_structured_output_failure(
            fallback_reason="schema_validation_failed",
            partial_output=True,
        )
        raise _planning_node_error(
            "planning_node_output_envelope_invalid",
            failure=StructuredOutputFailure(
                classification="schema_validation_error",
                error_count=len(envelope_issues),
                issues=tuple(
                    StructuredOutputIssue(
                        field_path=issue.field_path,
                        error_type=issue.error_type,
                    )
                    for issue in envelope_issues
                ),
            ),
            fallback_reason="schema_validation_failed",
            partial_output=True,
        )
    return dumped


def _assert_planning_node_identity(
    *,
    request: CoursePlanningRequest,
    node: RagCoursePlanningChapter,
    expected_chapter_id: str,
    chapter_index: int,
    error_code: str,
    error_type: str,
    allow_missing_chapter_index: bool = False,
) -> None:
    mismatches: list[StructuredOutputIssue] = []
    if node.chapter_index != chapter_index and not (
        allow_missing_chapter_index and node.chapter_index is None
    ):
        mismatches.append(
            StructuredOutputIssue(
                field_path=("chapter_index",),
                error_type=error_type,
            )
        )
    if node.chapter_id != expected_chapter_id:
        mismatches.append(
            StructuredOutputIssue(
                field_path=("chapter_id",),
                error_type=error_type,
            )
        )
    if node.learner_segment != request.learner_segment:
        mismatches.append(
            StructuredOutputIssue(
                field_path=("learner_segment",),
                error_type=error_type,
            )
        )
    if mismatches:
        raise _planning_node_error(
            error_code,
            failure=StructuredOutputFailure(
                classification="schema_validation_error",
                error_count=len(mismatches),
                issues=tuple(mismatches),
            ),
            fallback_reason="schema_validation_failed",
            partial_output=True,
        )


def _validate_planning_node_seed_identity(
    *,
    request: CoursePlanningRequest,
    seed: RagCoursePlanningChapter,
    module_index: int,
    chapter_index: int,
) -> None:
    valid = (
        1 <= module_index <= 4
        and 1 <= chapter_index <= 2
        and seed.chapter_index in {None, chapter_index}
        and seed.learner_segment == request.learner_segment
        and PLANNING_NODE_STABLE_ID_PATTERN.fullmatch(seed.chapter_id) is not None
    )
    if not valid:
        raise GroundingTransportError("planning_node_seed_identity_invalid")


def _planning_node_error(
    code: str,
    *,
    failure: StructuredOutputFailure | None,
    fallback_reason: str | None,
    partial_output: bool,
) -> CoursePlanningError:
    error = CoursePlanningError(code)
    error.structured_output_failure = failure
    error.fallback_reason = fallback_reason
    error.partial_output = partial_output
    error.raw_response_excerpt = ""
    return error


def _parse_planning_for_request(
    response_text: str,
    request: CoursePlanningRequest,
    *,
    competition_compact: bool = False,
    diagnostic_context: PlanningDiagnosticContext | None = None,
    diagnostic_invocation_kind: str = "initial",
) -> dict[str, Any]:
    if not _is_phase4_rag_request(request):
        return parse_course_planning_response(
            response_text,
            finish_reason=llm_finish_reason_for_content(response_text),
        )
    cleaned = strip_think_blocks(response_text)
    if competition_compact:
        result = parse_and_validate_structured_output(
            cleaned,
            schema=RagCoursePlanningResponse,
            finish_reason=llm_finish_reason_for_content(response_text),
            normalizer=lambda value: expand_compact_structure(
                CompetitionCompactPlanningStructure.model_validate(value),
                learner_segment=request.learner_segment,
            ),
            raw_contract_validator=lambda value: tuple(
                issue
                for issue, present in (
                    (
                        StructuredOutputIssue(
                            field_path=(),
                            error_type="compact_structure_output_too_large",
                        ),
                        compact_structure_size_issue(value),
                    ),
                    (
                        StructuredOutputIssue(
                            field_path=("modules",),
                            error_type="compact_structure_tag_cover_invalid",
                        ),
                        compact_structure_tag_cover_issue(
                            value,
                            learner_segment=request.learner_segment,
                        ),
                    ),
                )
                if present
            ),
            diagnostic_context=diagnostic_context,
            diagnostic_invocation_kind=diagnostic_invocation_kind,
        )
        record_structured_output_result(result)
        if result.value is None:
            error = CoursePlanningError(
                "compact RAG planning output failed schema validation"
            )
            error.fallback_reason = result.fallback_reason
            error.partial_output = result.partial_output
            error.structured_output_failure = result.failure
            raise error
        record_structured_output_metadata(
            {
                "contract_version": COMPETITION_RAG_COMPACT_STRUCTURE_CONTRACT_VERSION,
                "validation_status": "passed",
                "normalizer_transformations": [
                    "assign_frozen_module_and_chapter_identity",
                    "wrap_semantic_scalars_as_single_item_lists",
                    "derive_fixed_segment_runtime_fields",
                ],
            }
        )
        return RagCoursePlanningResponse.model_validate(result.value).model_dump(
            mode="json"
        )

    def normalize(value: Any) -> dict[str, Any]:
        if not isinstance(value, dict):
            raise CoursePlanningError("RAG planning output must be an object")
        normalized = dict(value)
        normalized["source"] = "llm"
        normalized["fallback_used"] = False
        return normalized

    def validate_raw_contract(value: Any) -> tuple[StructuredOutputIssue, ...]:
        issues = list(
            rag_structure_provider_contract_issues(
                value,
                learner_segment=request.learner_segment,
            )
        )
        if isinstance(value, Mapping):
            issues.extend(rag_structure_envelope_issues(value))
        return tuple(
            StructuredOutputIssue(
                field_path=issue.field_path,
                error_type=issue.error_type,
            )
            for issue in issues
        )

    result = parse_and_validate_structured_output(
        cleaned,
        schema=RagCoursePlanningResponse,
        finish_reason=llm_finish_reason_for_content(response_text),
        normalizer=normalize,
        raw_contract_validator=validate_raw_contract,
        diagnostic_context=diagnostic_context,
        diagnostic_invocation_kind=diagnostic_invocation_kind,
    )
    record_structured_output_result(result)
    if result.value is None:
        error = CoursePlanningError("RAG planning output failed schema validation")
        error.fallback_reason = result.fallback_reason
        error.partial_output = result.partial_output
        error.structured_output_failure = result.failure
        raise error
    parsed = RagCoursePlanningResponse.model_validate(result.value)
    if parsed.learner_segment != request.learner_segment:
        error = CoursePlanningError(
            "RAG planning learner segment does not match request"
        )
        error.fallback_reason = "schema_validation_failed"
        error.partial_output = True
        error.structured_output_failure = StructuredOutputFailure(
            classification="schema_validation_error",
            error_count=1,
            issues=(
                StructuredOutputIssue(
                    field_path=("learner_segment",),
                    error_type="value_mismatch",
                ),
            ),
        )
        raise error
    return parsed.model_dump()


def _uses_competition_compact_planning(
    settings: Any,
    request: CoursePlanningRequest,
    *,
    explicitly_requested: bool = False,
) -> bool:
    return (
        str(getattr(settings, "app_env", "") or "").strip() == "competition_local"
        and _is_phase4_rag_request(request)
        and (
            request.evidence_generation is not None
            or explicitly_requested is True
        )
    )


def _planning_diagnostic_chat_kwargs(
    diagnostic_context: PlanningDiagnosticContext | None,
    invocation_kind: str,
) -> dict[str, Any]:
    if diagnostic_context is None:
        return {}
    return {
        "diagnostic_context": diagnostic_context,
        "diagnostic_invocation_kind": invocation_kind,
    }


def _phase4_rag_thinking_chat_kwargs(
    request: CoursePlanningRequest,
) -> dict[str, str]:
    if not _is_phase4_rag_request(request):
        return {}
    return {"thinking_mode": "disabled_if_supported"}


def _planning_failure_log_extra(
    error: BaseException,
    diagnostic_context: PlanningDiagnosticContext | None,
    *,
    privacy_sensitive: bool = False,
) -> dict[str, Any]:
    return {
        "agent_name": "course_planning_agent",
        "error_type": error.__class__.__name__,
        "error_message": (
            "planning_diagnostic_planning_invalid"
            if diagnostic_context is not None or privacy_sensitive
            else str(error)
        ),
    }


def _planning_validation_log_extra(
    error: BaseException,
    *,
    diagnostic_context: PlanningDiagnosticContext | None,
    raw_response_excerpt: str,
    privacy_sensitive: bool = False,
) -> dict[str, Any]:
    return {
        "agent_name": "course_planning_agent",
        "fallback_reason": fallback_reason_from_exception(error),
        "error_type": error.__class__.__name__,
        "error_message": (
            "planning_diagnostic_planning_invalid"
            if diagnostic_context is not None or privacy_sensitive
            else str(error)
        ),
        "raw_response_excerpt": (
            ""
            if diagnostic_context is not None or privacy_sensitive
            else raw_response_excerpt
        ),
    }


def _planning_completion_log_extra(
    *,
    request: CoursePlanningRequest,
    output: dict[str, Any],
    diagnostic_context: PlanningDiagnosticContext | None,
) -> dict[str, Any]:
    if diagnostic_context is not None or request.evidence_generation is not None:
        return {
            "agent_name": "course_planning_agent",
            "input": {},
            "source": output.get("source"),
            "output": {},
            "error_message": "",
        }
    return {
        "agent_name": "course_planning_agent",
        "input": _planning_request_payload(request),
        "source": output.get("source"),
        "output": output,
        "error_message": "",
    }


def _plan_phase4_rag_by_rules(request: CoursePlanningRequest) -> dict[str, Any]:
    segment = request.learner_segment
    if segment is None:
        raise CoursePlanningError("RAG planning requires learner_segment")
    package = build_rule_rag_package(segment)
    audience = {
        "beginner": "零基础学生：重视概念、直观示例与分步操作",
        "backend_developer": "Python/后端开发者：重视接口实现、调试与工程取舍",
        "knowledge_operator": "企业知识运营人员：重视文档治理、质量评估与权限边界",
    }[segment]
    difficulty = {
        "beginner": "foundational",
        "backend_developer": "intermediate",
        "knowledge_operator": "intermediate",
    }[segment]
    chapters: list[dict[str, Any]] = []
    for chapter in package.handout.chapters:
        chapters.append(
            {
                "chapter_id": chapter.chapter_id,
                "chapter_title": chapter.title,
                "chapter_goal": "；".join(chapter.learning_objectives),
                "key_points": chapter.learning_objectives,
                "estimated_minutes": 45,
                "difficulty": difficulty,
                "lecture_note_requirements": chapter.learning_objectives,
                "slide_requirements": [],
                "hands_on_requirements": [chapter.checkpoint],
                "tiered_practice_requirements": [chapter.checkpoint],
                "quiz_requirements": [chapter.checkpoint],
                "expected_deliverable": chapter.checkpoint,
                "acceptance_criteria": [chapter.checkpoint],
                "learner_segment": segment,
                "knowledge_tags": chapter.knowledge_tags,
            }
        )
    modules = []
    for index in range(0, len(chapters), 2):
        pair = chapters[index : index + 2]
        module_number = index // 2 + 1
        modules.append(
            {
                "module_index": module_number,
                "module_id": f"rag-module-{module_number}",
                "module_title": f"{pair[0]['chapter_title']} · {pair[1]['chapter_title']}",
                "module_goal": f"完成“{pair[0]['chapter_goal']}”并衔接“{pair[1]['chapter_goal']}”",
                "chapters": pair,
            }
        )
    result = {
        "course_title": package.handout.title,
        "course_goal": package.handout.learning_objectives[0],
        "course_summary": package.handout.summary,
        "target_audience": audience,
        "difficulty": difficulty,
        "prerequisites": package.practice_guides[0].prerequisites,
        "modules": modules,
        "estimated_total_hours": round(sum(item["estimated_minutes"] for item in chapters) / 60, 1),
        "difficulty_progression": package.learning_path.next_recommendation,
        "learning_path_summary": package.learning_path.next_recommendation,
        "confidence": 0.88,
        "learner_segment": segment,
        "source": "fallback",
        "fallback_used": True,
    }
    return RagCoursePlanningResponse.model_validate(result).model_dump()


def strip_think_blocks(text: str) -> str:
    without_closed_blocks = THINK_BLOCK_PATTERN.sub("", text)
    return OPEN_THINK_PATTERN.sub("", without_closed_blocks).strip()


def _normalize_planning(
    parsed: dict[str, Any],
    *,
    source: str,
    fallback_used: bool,
) -> dict[str, Any]:
    if not isinstance(parsed, dict):
        raise CoursePlanningError("course planning output must be an object")
    missing_fields = [
        field for field in REQUIRED_PLANNING_FIELDS if field not in parsed
    ]
    if missing_fields:
        raise CoursePlanningError(
            "course planning output missing required schema fields: "
            + ", ".join(missing_fields)
        )

    modules = _normalize_modules(parsed["modules"])
    if not 3 <= len(modules) <= 5:
        raise CoursePlanningError("course planning modules count must be 3 to 5")
    total_chapters = sum(len(module["chapters"]) for module in modules)
    if not 5 <= total_chapters <= 12:
        raise CoursePlanningError("course planning chapters count must be 5 to 12")

    total_hours = _require_positive_float(
        parsed["estimated_total_hours"], field="estimated_total_hours"
    )
    course_goal = _require_llm_text(parsed["course_goal"], field="course_goal")
    difficulty = _require_llm_text(parsed["difficulty"], field="difficulty")
    course_summary = parsed.get("course_summary", course_goal)
    result = {
        "course_title": _require_llm_text(parsed["course_title"], field="course_title"),
        "course_goal": course_goal,
        "course_summary": _require_llm_text(course_summary, field="course_summary"),
        "target_audience": _require_llm_text(
            parsed["target_audience"], field="target_audience"
        ),
        "difficulty": difficulty,
        "prerequisites": _require_llm_string_list(
            parsed["prerequisites"], field="prerequisites", allow_empty=True
        ),
        "modules": modules,
        "estimated_total_hours": total_hours,
        "difficulty_progression": _require_llm_text(
            parsed["difficulty_progression"], field="difficulty_progression"
        ),
        "learning_path_summary": _require_llm_text(
            parsed["learning_path_summary"], field="learning_path_summary"
        ),
        "confidence": _require_confidence(parsed["confidence"]),
        "source": source,
        "fallback_used": fallback_used,
    }
    return CoursePlanningResponse.model_validate(result).model_dump()


def _normalize_modules(value: Any) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise CoursePlanningError("course planning modules must be a list")
    if not 3 <= len(value) <= 5:
        raise CoursePlanningError("course planning modules count must be 3 to 5")

    modules: list[dict[str, Any]] = []
    for module_index, raw_module in enumerate(value, start=1):
        if not isinstance(raw_module, dict):
            raise CoursePlanningError("course planning module must be an object")
        if "module_title" not in raw_module or "module_goal" not in raw_module:
            raise CoursePlanningError("course planning module missing title or goal")
        if "chapters" not in raw_module:
            raise CoursePlanningError("course planning module missing chapters")

        chapters = _normalize_chapters(raw_module["chapters"], module_index=module_index)
        if not 2 <= len(chapters) <= 4:
            raise CoursePlanningError("course planning chapter count must be 2 to 4")

        modules.append(
            {
                "module_index": _normalize_int(raw_module.get("module_index")) or module_index,
                "module_id": _normalize_text(raw_module.get("module_id")) or f"module-{module_index}",
                "module_title": _require_llm_text(
                    raw_module["module_title"], field="module_title"
                ),
                "module_goal": _require_llm_text(
                    raw_module["module_goal"], field="module_goal"
                ),
                "chapters": chapters,
            }
        )
    return modules


def _normalize_chapters(value: Any, *, module_index: int) -> list[dict[str, Any]]:
    if not isinstance(value, list):
        raise CoursePlanningError("course planning chapters must be a list")
    if not 2 <= len(value) <= 4:
        raise CoursePlanningError("course planning chapter count must be 2 to 4")

    chapters: list[dict[str, Any]] = []
    for chapter_index, raw_chapter in enumerate(value, start=1):
        if not isinstance(raw_chapter, dict):
            raise CoursePlanningError("course planning chapter must be an object")
        required_fields = (
            "chapter_title",
            "chapter_goal",
            "estimated_minutes",
            "key_points",
            "difficulty",
            "lecture_note_requirements",
            "slide_requirements",
            "hands_on_requirements",
            "tiered_practice_requirements",
            "quiz_requirements",
            "expected_deliverable",
            "acceptance_criteria",
        )
        if any(field not in raw_chapter for field in required_fields):
            raise CoursePlanningError(
                "course planning chapter missing required contract fields"
            )

        estimated_minutes = _require_positive_int(
            raw_chapter["estimated_minutes"], field="estimated_minutes"
        )
        chapter_title = _require_llm_text(
            raw_chapter["chapter_title"], field="chapter_title"
        )
        chapter_goal = _require_llm_text(
            raw_chapter["chapter_goal"], field="chapter_goal"
        )
        key_points = _require_llm_string_list(
            raw_chapter["key_points"], field="key_points", allow_empty=True
        )
        if len(key_points) > 8:
            raise CoursePlanningError("key_points cannot contain more than 8 items")
        contract_fields = _normalize_chapter_contract_fields(raw_chapter=raw_chapter)
        chapters.append(
            {
                "chapter_index": (
                    _normalize_int(raw_chapter.get("chapter_index")) or chapter_index
                ),
                "chapter_id": (
                    _normalize_text(raw_chapter.get("chapter_id"))
                    or f"chapter-{module_index}-{chapter_index}"
                ),
                "chapter_title": chapter_title,
                "chapter_goal": chapter_goal,
                "key_points": key_points,
                "estimated_minutes": estimated_minutes,
                "difficulty": _require_llm_text(
                    raw_chapter["difficulty"], field="difficulty"
                ),
                **contract_fields,
            }
        )
    return chapters


def _normalize_chapter_contract_fields(
    *,
    raw_chapter: dict[str, Any],
) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for field in (
        "lecture_note_requirements",
        "slide_requirements",
        "hands_on_requirements",
        "tiered_practice_requirements",
        "quiz_requirements",
        "acceptance_criteria",
    ):
        items = _require_llm_string_list(
            raw_chapter[field], field=field, allow_empty=True
        )
        if len(items) > 6:
            raise CoursePlanningError(f"{field} cannot contain more than 6 items")
        result[field] = items
    result["expected_deliverable"] = _require_llm_text(
        raw_chapter["expected_deliverable"], field="expected_deliverable"
    )
    return result


def _chapter_contract_fields(
    *,
    raw_chapter: dict[str, Any],
    chapter_title: str,
    chapter_goal: str,
    key_points: list[str],
) -> dict[str, Any]:
    """Build substantive chapter contracts only for the explicit rules fallback."""
    points = key_points or [chapter_title]
    first_point = points[0]
    expected_deliverable = (
        _normalize_text(raw_chapter.get("expected_deliverable"))
        or _normalize_text(raw_chapter.get("deliverable"))
        or f"完成一份围绕“{chapter_title}”的学习产出记录"
    )
    acceptance_criteria = _normalize_list(raw_chapter.get("acceptance_criteria"))[:6]
    if not acceptance_criteria:
        acceptance_criteria = [
            f"能说明{first_point}与章节目标的关系",
            "能提交可检查的学习记录或实操结果",
        ]
    return {
        "lecture_note_requirements": _normalize_list(
            raw_chapter.get("lecture_note_requirements")
        )[:6]
        or [
            f"讲清{chapter_title}的概念、作用和边界",
            f"围绕章节目标“{chapter_goal}”给出例子",
        ],
        "slide_requirements": _normalize_list(raw_chapter.get("slide_requirements"))[:6]
        or [
            "4-8 页 PPT式课件覆盖目标、关键点、示例、实操和小结",
            "每页应能追溯到本章讲义或章节目标",
        ],
        "hands_on_requirements": _normalize_list(
            raw_chapter.get("hands_on_requirements")
        )[:6]
        or [
            "给出可执行步骤、交付物和验收标准",
            "实操任务必须直接服务本章目标",
        ],
        "tiered_practice_requirements": _normalize_list(
            raw_chapter.get("tiered_practice_requirements")
        )[:6]
        or [
            "basic：概念识别",
            "advanced：步骤应用",
            "challenge：综合交付",
        ],
        "quiz_requirements": _normalize_list(raw_chapter.get("quiz_requirements"))[:6]
        or [
            "检查章节目标和关键知识点",
            "包含选择题与简答题，并给出参考答案",
        ],
        "expected_deliverable": expected_deliverable,
        "acceptance_criteria": acceptance_criteria,
    }


def _require_llm_text(value: Any, *, field: str) -> str:
    if not isinstance(value, str):
        raise CoursePlanningError(f"{field} must be a string")
    text = strip_think_blocks(value).strip()
    if not text:
        raise CoursePlanningError(f"{field} cannot be empty")
    return text


def _require_llm_string_list(
    value: Any,
    *,
    field: str,
    allow_empty: bool,
) -> list[str]:
    if not isinstance(value, list):
        raise CoursePlanningError(f"{field} must be a list")
    result = [_require_llm_text(item, field=field) for item in value]
    if not allow_empty and not result:
        raise CoursePlanningError(f"{field} cannot be empty")
    return result


def _require_positive_float(value: Any, *, field: str) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise CoursePlanningError(f"{field} must be a number")
    result = float(value)
    if not math.isfinite(result) or result <= 0:
        raise CoursePlanningError(f"{field} must be positive")
    return round(result, 1)


def _require_positive_int(value: Any, *, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise CoursePlanningError(f"{field} must be an integer")
    if value <= 0:
        raise CoursePlanningError(f"{field} must be positive")
    return value


def _require_confidence(value: Any) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise CoursePlanningError("confidence must be a number")
    result = float(value)
    if not math.isfinite(result) or not 0 <= result <= 1:
        raise CoursePlanningError("confidence must be between 0 and 1")
    return round(result, 4)


def _build_course_title(*, topic: str, target_depth: str) -> str:
    if any(keyword in target_depth for keyword in ["Demo", "项目", "实操"]):
        return f"{topic}入门到项目规划"
    if any(keyword in target_depth for keyword in ["考试", "面试"]):
        return f"{topic}考试重点规划"
    if any(keyword in target_depth for keyword in ["深入", "独立设计", "进阶"]):
        return f"{topic}进阶学习规划"
    return f"{topic}系统学习规划"


def _build_target_audience(
    *,
    baseline_level: str,
    domain: str,
    preferences: list[str],
) -> str:
    preference_text = "、".join(preferences[:3])
    suffix = f"，偏好{preference_text}方式" if preference_text else ""
    return f"适合处于{baseline_level}、希望系统学习{domain}{suffix}的学习者。"


def _build_prerequisites(
    *,
    baseline_level: str,
    domain: str,
    weaknesses: list[str],
) -> list[str]:
    if "零基础" in baseline_level:
        prerequisites = ["无需系统先修基础", f"对{domain}有基本学习兴趣", "每周保留固定学习时间"]
    else:
        prerequisites = [f"{domain}基础认知", "基础工具使用能力", "能够按步骤完成学习任务"]

    for weakness in weaknesses[:2]:
        prerequisites.append(f"建议提前了解：{weakness}")
    return _dedupe(prerequisites)


def _build_rule_modules(
    *,
    topic: str,
    domain: str,
    target_depth: str,
    recommended_difficulty: str,
    module_count: int,
    estimated_learning_time: str | None,
    project_profile: dict[str, Any] | None = None,
) -> list[CoursePlanningModule]:
    if project_profile is not None:
        return _build_project_modules(
            project_profile=project_profile,
            recommended_difficulty=recommended_difficulty,
            estimated_learning_time=estimated_learning_time,
        )

    blueprint = [
        (
            f"{topic}基础认知",
            f"建立{topic}的学习边界、应用场景和基础概念。",
            [
                (f"{topic}学习目标拆解", f"把{topic}学习目标拆成可执行阶段。", [topic, target_depth, "学习边界"]),
                (f"{topic}核心概念地图", f"建立{topic}的基础概念框架。", [domain, topic, "核心概念"]),
            ],
        ),
        (
            f"{topic}核心知识",
            f"梳理{topic}的关键组成、标准流程和常见约束。",
            [
                (f"{topic}关键组成要素", f"识别{topic}中的核心对象和关系。", [topic, "关键组成", "知识结构"]),
                (f"{topic}标准流程梳理", f"理解{topic}从输入到阶段成果的主要流程。", ["流程", "阶段", "产出"]),
            ],
        ),
        (
            f"{topic}案例练习",
            f"通过小案例把{topic}知识转成可检查的阶段产出。",
            [
                (f"{topic}典型场景拆解", f"选择适合{topic}学习的典型场景。", ["场景", topic, "目标产出"]),
                (f"{topic}阶段成果练习", "定义并完成每个学习阶段的可检查成果。", ["阶段成果", "验收标准", "练习"]),
            ],
        ),
        (
            f"{topic}综合项目",
            f"串联{topic}学习内容，形成一个小型综合产出。",
            [
                (f"{topic}综合项目设计", "把前面模块连接成连续项目路径。", ["项目设计", "模块衔接", "节奏安排"]),
                (f"{topic}成果检查标准", "定义综合项目的完成标准和检查指标。", ["检查指标", "目标达成", "质量标准"]),
            ],
        ),
        (
            f"{topic}复盘与提升",
            f"复盘{topic}学习成果，确定后续进阶方向。",
            [
                (f"{topic}学习复盘", "总结薄弱点并沉淀学习方法。", ["复盘", "薄弱点", "学习方法"]),
                (f"{topic}进阶建议", "选择后续最值得深入的能力方向。", ["进阶主题", topic, "能力扩展"]),
            ],
        ),
    ]
    selected_blueprint = blueprint[:module_count]
    total_hours = _parse_estimated_hours(estimated_learning_time)
    chapter_count = sum(len(item[2]) for item in selected_blueprint)
    minutes_per_chapter = _infer_minutes_per_chapter(
        total_hours=total_hours,
        chapter_count=chapter_count,
        recommended_difficulty=recommended_difficulty,
    )

    modules: list[CoursePlanningModule] = []
    for module_index, (title, goal, chapters) in enumerate(selected_blueprint, start=1):
        modules.append(
            CoursePlanningModule(
                module_index=module_index,
                module_id=f"module-{module_index}",
                module_title=title,
                module_goal=goal,
                chapters=[
                    CoursePlanningChapter(
                        chapter_index=chapter_index,
                        chapter_id=f"chapter-{module_index}-{chapter_index}",
                        chapter_title=chapter_title,
                        chapter_goal=chapter_goal,
                        key_points=key_points,
                        estimated_minutes=minutes_per_chapter,
                        difficulty=_chapter_difficulty(
                            module_index=module_index,
                            module_count=module_count,
                            recommended_difficulty=recommended_difficulty,
                        ),
                        **_chapter_contract_fields(
                            raw_chapter={},
                            chapter_title=chapter_title,
                            chapter_goal=chapter_goal,
                            key_points=key_points,
                        ),
                    )
                    for chapter_index, (chapter_title, chapter_goal, key_points) in enumerate(
                        chapters,
                        start=1,
                    )
                ],
            )
        )
    return modules


def _project_delivery_profile(
    *,
    topic: str,
    target_depth: str,
    raw_learning_goal: str,
) -> dict[str, Any] | None:
    combined = f"{topic} {target_depth} {raw_learning_goal}".lower()
    if any(keyword in combined for keyword in ["爬虫", "crawler", "requests", "beautifulsoup"]):
        return {
            "course_title": "Python爬虫入门：完成一次简单爬虫测试",
            "course_goal": (
                "帮助学习者从 Python 环境、HTTP 请求、页面解析、数据提取与保存开始，"
                "完成一次可验收的简单爬虫测试。"
            ),
            "course_summary": (
                "课程围绕“完成简单爬虫测试”组织章节，从环境准备到 requests 请求、"
                "HTML/BeautifulSoup 解析、CSV/JSON 保存、合规提醒和项目验收逐步推进。"
            ),
            "learning_path_summary": (
                "先准备 Python 环境，再完成网页请求与解析，随后提取并保存数据，"
                "最后按合规和验收标准完成一次简单爬虫测试。"
            ),
            "modules": [
                (
                    "环境与 HTTP 基础",
                    "准备可运行的 Python 爬虫环境，并理解网页请求和响应。",
                    [
                        (
                            "Python 爬虫环境准备",
                            "安装 Python、虚拟环境和依赖管理工具，产出可运行的爬虫项目目录。",
                            ["Python 环境", "虚拟环境", "pip", "项目目录"],
                        ),
                        (
                            "HTTP 请求与网页响应",
                            "理解 URL、请求方法、状态码和响应文本，产出一次手动请求分析记录。",
                            ["HTTP", "URL", "状态码", "响应内容"],
                        ),
                    ],
                ),
                (
                    "请求获取与页面解析",
                    "使用 requests 获取页面，并理解 HTML 页面结构。",
                    [
                        (
                            "requests 获取网页内容",
                            "用 requests 发起 GET 请求并处理响应，产出一个可运行的最小请求脚本。",
                            ["requests", "GET 请求", "响应对象", "异常处理"],
                        ),
                        (
                            "HTML 结构与 BeautifulSoup 解析",
                            "识别标签、属性和层级关系，产出一个能定位目标节点的解析脚本。",
                            ["HTML", "标签", "BeautifulSoup", "选择器"],
                        ),
                    ],
                ),
                (
                    "数据提取与保存",
                    "把页面节点转成结构化字段，并保存为本地文件。",
                    [
                        (
                            "字段提取与清洗",
                            "从页面中提取标题、链接或文本字段，产出一组结构化数据样例。",
                            ["字段提取", "文本清洗", "链接", "结构化数据"],
                        ),
                        (
                            "保存为 CSV / JSON",
                            "将提取结果保存为 CSV 或 JSON，产出可打开检查的数据文件。",
                            ["CSV", "JSON", "文件写入", "数据检查"],
                        ),
                    ],
                ),
                (
                    "合规与稳定性",
                    "加入基础合规提醒和稳定运行策略。",
                    [
                        (
                            "robots、频率与合规提醒",
                            "了解 robots、请求频率和网站条款，产出一份爬虫合规检查清单。",
                            ["robots", "请求频率", "User-Agent", "合规"],
                        ),
                        (
                            "异常处理与重试边界",
                            "处理超时、状态码异常和解析为空的情况，产出更稳健的请求流程。",
                            ["超时", "异常处理", "重试", "日志"],
                        ),
                    ],
                ),
                (
                    "简单爬虫测试与复盘",
                    "完成并验收一次简单爬虫测试。",
                    [
                        (
                            "完成一次简单爬虫测试",
                            "串联请求、解析、提取和保存，产出一个可运行的简单爬虫脚本。",
                            ["端到端脚本", "爬虫测试", "数据保存", "运行结果"],
                        ),
                        (
                            "项目验收与复盘",
                            "按交付物、运行记录和合规清单复盘，产出验收报告和后续优化项。",
                            ["验收标准", "运行记录", "问题复盘", "优化清单"],
                        ),
                    ],
                ),
            ],
        }
    if any(keyword in combined for keyword in ["rag", "知识库问答", "问答demo", "问答 demo"]):
        return {
            "course_title": "RAG应用入门：完成知识库问答 Demo",
            "course_goal": (
                "帮助学习者理解 RAG 的检索增强生成链路，并完成一个包含文档加载、"
                "切分、Embedding、向量检索、Prompt 组装和问答接口的知识库问答 Demo。"
            ),
            "course_summary": (
                "课程围绕“完成知识库问答 Demo”组织章节，按工程路径覆盖文档处理、"
                "向量库、检索、Prompt、LLM 回答、后端接口、简易前端和验收优化。"
            ),
            "learning_path_summary": (
                "先理解 RAG 与 Demo 架构，再完成文档加载、切分和向量化，"
                "随后串联检索、Prompt 和回答生成，最后交付可测试的问答 Demo。"
            ),
            "modules": [
                (
                    "RAG 认知与 Demo 架构",
                    "建立 RAG 基础认知，并确定知识库问答 Demo 的最小架构。",
                    [
                        (
                            "RAG 基础认知",
                            "理解检索增强生成的作用边界，产出一张 RAG 流程图。",
                            ["RAG", "检索增强生成", "上下文", "幻觉控制"],
                        ),
                        (
                            "知识库问答 Demo 总体架构",
                            "拆分前端、后端、向量库和模型调用，产出 Demo 架构清单。",
                            ["Demo 架构", "后端接口", "向量库", "问答页面"],
                        ),
                    ],
                ),
                (
                    "文档加载与向量化",
                    "把原始文档处理成可检索的向量数据。",
                    [
                        (
                            "文档加载",
                            "读取本地文本或 Markdown 文档，产出统一的文档对象列表。",
                            ["文档加载", "Markdown", "文本清洗", "元数据"],
                        ),
                        (
                            "文档切分与 Embedding",
                            "按段落或长度切分文本并生成向量，产出 chunk 与 embedding 数据。",
                            ["文档切分", "Chunk", "Embedding", "向量表示"],
                        ),
                    ],
                ),
                (
                    "向量库与检索",
                    "保存向量并实现 Top-K 召回。",
                    [
                        (
                            "向量库写入",
                            "将 chunk、embedding 和元数据写入向量库，产出可查询的索引。",
                            ["向量库", "索引", "元数据", "写入"],
                        ),
                        (
                            "检索与召回结果检查",
                            "根据用户问题召回相关片段，产出 Top-K 检索结果和质量记录。",
                            ["检索", "Top-K", "相似度", "召回质量"],
                        ),
                    ],
                ),
                (
                    "Prompt、接口与前端",
                    "把检索结果组装进 Prompt，并通过接口和页面完成问答。",
                    [
                        (
                            "Prompt 组装与 LLM 回答生成",
                            "把问题和检索片段组装成 Prompt，产出一次带上下文的回答。",
                            ["Prompt", "上下文", "LLM", "回答生成"],
                        ),
                        (
                            "后端接口与简易前端问答页",
                            "实现问答接口和最小输入页面，产出可交互的知识库问答 Demo。",
                            ["API", "问答接口", "前端页面", "交互测试"],
                        ),
                    ],
                ),
                (
                    "Demo 验收与优化",
                    "测试 Demo 的召回与回答质量，并形成优化清单。",
                    [
                        (
                            "测试验收与问题样例",
                            "准备问题集并检查回答是否引用正确片段，产出 Demo 验收记录。",
                            ["测试问题", "验收记录", "引用片段", "回答质量"],
                        ),
                        (
                            "检索与回答优化复盘",
                            "从切分、Top-K、Prompt 和接口体验复盘，产出后续优化路线。",
                            ["切分优化", "Top-K 调整", "Prompt 优化", "复盘"],
                        ),
                    ],
                ),
            ],
        }
    return None


def _build_project_modules(
    *,
    project_profile: dict[str, Any],
    recommended_difficulty: str,
    estimated_learning_time: str | None,
) -> list[CoursePlanningModule]:
    module_blueprint = project_profile["modules"]
    chapter_count = sum(len(module[2]) for module in module_blueprint)
    minutes_per_chapter = _infer_minutes_per_chapter(
        total_hours=_parse_estimated_hours(estimated_learning_time),
        chapter_count=chapter_count,
        recommended_difficulty=recommended_difficulty,
    )

    modules: list[CoursePlanningModule] = []
    for module_index, (title, goal, chapters) in enumerate(module_blueprint, start=1):
        modules.append(
            CoursePlanningModule(
                module_index=module_index,
                module_id=f"module-{module_index}",
                module_title=title,
                module_goal=goal,
                chapters=[
                    CoursePlanningChapter(
                        chapter_index=chapter_index,
                        chapter_id=f"chapter-{module_index}-{chapter_index}",
                        chapter_title=chapter_title,
                        chapter_goal=chapter_goal,
                        key_points=key_points,
                        estimated_minutes=minutes_per_chapter,
                        difficulty=_chapter_difficulty(
                            module_index=module_index,
                            module_count=len(module_blueprint),
                            recommended_difficulty=recommended_difficulty,
                        ),
                        **_chapter_contract_fields(
                            raw_chapter={},
                            chapter_title=chapter_title,
                            chapter_goal=chapter_goal,
                            key_points=key_points,
                        ),
                    )
                    for chapter_index, (chapter_title, chapter_goal, key_points) in enumerate(
                        chapters,
                        start=1,
                    )
                ],
            )
        )
    return modules


def _infer_module_count(
    *,
    target_depth: str,
    intent_type: str,
    estimated_learning_time: str | None,
    course_duration_days: int | None,
) -> int:
    hours = _parse_estimated_hours(estimated_learning_time)
    combined = f"{target_depth} {intent_type}"
    if course_duration_days is not None and course_duration_days <= 3:
        return 3
    if course_duration_days is not None and course_duration_days >= 10:
        return 5
    if hours is not None and hours <= 5:
        return 3
    if hours is not None and hours >= 14:
        return 5
    if any(keyword in combined for keyword in ["深入", "独立设计", "进阶"]):
        return 5
    if any(keyword in combined for keyword in ["概念", "考试", "了解"]):
        return 3
    return 4


def _parse_estimated_hours(value: str | None) -> float | None:
    if not value:
        return None
    normalized = value.strip().lower()
    repeated_hours = _parse_repeated_daily_hours(normalized)
    if repeated_hours is not None:
        return repeated_hours
    numbers = [float(number) for number in re.findall(r"\d+(?:\.\d+)?", normalized)]
    if not numbers:
        return None
    if "+" in normalized or "以上" in normalized:
        return max(numbers)
    return sum(numbers) / len(numbers)


def _parse_repeated_daily_hours(normalized: str) -> float | None:
    duration_days = _parse_duration_days(normalized)
    daily_hours = _parse_daily_hours(normalized)
    if duration_days is None or daily_hours is None:
        return None
    return round(duration_days * daily_hours, 1)


def _parse_duration_days(normalized: str) -> float | None:
    weeks_match = re.search(r"(\d+(?:\.\d+)?)\s*(?:周|星期|week|weeks|w)", normalized)
    if weeks_match:
        return float(weeks_match.group(1)) * 7

    days_match = re.search(r"(\d+(?:\.\d+)?)\s*(?:天|日|day|days|d)", normalized)
    if days_match:
        return float(days_match.group(1))

    return None


def _parse_daily_hours(normalized: str) -> float | None:
    daily_prefix = r"(?:每天|每日|每\s*天|daily|per\s*day)"
    minute_units = r"(?:分钟|分|min|mins|minute|minutes)"
    hour_units = r"(?:小时|时|h|hour|hours)"

    minute_match = re.search(
        rf"{daily_prefix}[^\d]*(\d+(?:\.\d+)?)\s*{minute_units}",
        normalized,
    ) or re.search(
        rf"(\d+(?:\.\d+)?)\s*{minute_units}\s*(?:每天|每日|每\s*天|/天|per\s*day)",
        normalized,
    )
    if minute_match:
        return float(minute_match.group(1)) / 60

    hour_match = re.search(
        rf"{daily_prefix}[^\d]*(\d+(?:\.\d+)?)\s*{hour_units}",
        normalized,
    ) or re.search(
        rf"(\d+(?:\.\d+)?)\s*{hour_units}\s*(?:每天|每日|每\s*天|/天|per\s*day)",
        normalized,
    )
    if hour_match:
        return float(hour_match.group(1))

    return None


def _estimated_learning_time_from_request(request: CoursePlanningRequest) -> str | None:
    if request.course_duration_days is not None and request.daily_minutes is not None:
        hours = round(request.course_duration_days * request.daily_minutes / 60, 1)
        return f"{hours}小时"
    return request.estimated_learning_time


def _structured_total_hours_from_request(request: CoursePlanningRequest) -> float | None:
    if request.course_duration_days is None or request.daily_minutes is None:
        return None
    return round(request.course_duration_days * request.daily_minutes / 60, 1)


def _infer_minutes_per_chapter(
    *,
    total_hours: float | None,
    chapter_count: int,
    recommended_difficulty: str,
) -> int:
    if total_hours is not None and chapter_count > 0:
        return max(20, int(round(total_hours * 60 / chapter_count)))
    if any(keyword in recommended_difficulty for keyword in ["进阶", "高级"]):
        return 60
    if "中级" in recommended_difficulty:
        return 50
    return 40


def _chapter_difficulty(
    *,
    module_index: int,
    module_count: int,
    recommended_difficulty: str,
) -> str:
    if module_index == 1:
        return "入门"
    if module_index == module_count and any(
        keyword in recommended_difficulty for keyword in ["进阶", "高级"]
    ):
        return "进阶"
    if module_index >= max(3, module_count - 1):
        return "中级"
    return "入门到中级"


def _infer_rule_confidence(request: CoursePlanningRequest) -> float:
    goal = request.goal_recognition_result
    diagnosis = request.profile_diagnosis_result
    confidence = 0.45
    if goal.topic:
        confidence += 0.12
    if goal.domain:
        confidence += 0.08
    if goal.target_depth:
        confidence += 0.08
    if diagnosis.baseline_level:
        confidence += 0.08
    if diagnosis.recommended_difficulty:
        confidence += 0.07
    if diagnosis.weaknesses:
        confidence += 0.05
    if request.learning_preferences:
        confidence += 0.03
    if diagnosis.need_more_info or goal.clarification_needed:
        confidence -= 0.1
    return round(max(0.25, min(confidence, 0.9)), 4)


def _first_text(*values: Any) -> str:
    for value in values:
        text = _normalize_text(value)
        if text:
            return text
    return ""


def _baseline_from_base_level(base_level: str | None) -> str | None:
    mapping = {
        "beginner": "零基础",
        "basic": "入门基础",
        "intermediate": "中等基础",
        "advanced": "进阶基础",
    }
    return mapping.get((base_level or "").strip().lower())


def _normalize_text(value: Any) -> str | None:
    if value is None:
        return None
    if isinstance(value, str):
        stripped = strip_think_blocks(value).strip()
        return stripped or None
    return str(value).strip() or None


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


def _normalize_float(value: Any) -> float:
    try:
        return round(float(value), 1)
    except (TypeError, ValueError):
        return 0.0


def _normalize_int(value: Any) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


def _clamp_confidence(value: Any) -> float:
    try:
        confidence = float(value)
    except (TypeError, ValueError):
        confidence = 0.0
    return round(max(0.0, min(confidence, 1.0)), 4)


def _safe_response_excerpt(value: Any, *, max_length: int = 1000) -> str:
    if value is None:
        return ""
    text = strip_think_blocks(str(value))
    text = re.sub(r"\s+", " ", text).strip()
    return text[:max_length]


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
