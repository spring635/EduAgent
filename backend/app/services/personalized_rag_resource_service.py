from __future__ import annotations

from collections.abc import Mapping, Sequence
import re
from typing import Any, cast

from pydantic import ValidationError

from app.data.personalized_rag_resources import (
    PERSONA_ANCHORS,
    build_catalog_package,
)
from app.schemas.personalized_rag import (
    RagAssessment,
    RagAssessmentItem,
    RagAssessmentOption,
    RagCommonError,
    RagHandout,
    RagHandoutChapter,
    RagLearningPath,
    RagLearningPathNode,
    RagPracticeGuide,
    RagPracticeStep,
    LearnerSegment,
    ResourceSource,
    RagResourcePackage,
    RagResourceSources,
    RagTroubleshootingItem,
)
from app.schemas.generation_source import GenerationSourceSummary


_VALID_SEGMENTS: frozenset[str] = frozenset(PERSONA_ANCHORS)
_BACKEND_ANCHORS = (
    "python",
    "fastapi",
    "django",
    "flask",
    "backend",
    "后端",
    "接口",
    "api",
)
_OPERATOR_ANCHORS = (
    "文档",
    "知识运营",
    "知识库运营",
    "内容运营",
    "治理",
    "运营",
    "权限",
    "审核",
    "验收",
    "责任人",
)
_BEGINNER_ANCHORS = (
    "零基础",
    "入门",
    "beginner",
    "novice",
    "暂无项目经验",
    "无编程",
)
_RAG_PHRASES = (
    "检索增强生成",
    "检索增强式生成",
    "知识库问答",
    "retrieval augmented generation",
    "retrieval-augmented generation",
)
_RAG_TOKEN = re.compile(r"(^|[^a-z0-9])rag([^a-z0-9]|$)", re.IGNORECASE)
_RAG_RESOURCE_ID_TOKEN = re.compile(r"[^a-z0-9-]+")
_RAG_RESOURCE_ID_DASHES = re.compile(r"-+")
PRACTICE_STEP_INSTRUCTION_MIN_LENGTH = 10
PRACTICE_STEP_OBSERVATION_MIN_LENGTH = 8
RAG_REFERENCE_ANSWER_MIN_LENGTH = 4
RAG_REFERENCE_ANSWER_MAX_LENGTH = 2000
_REFERENCE_ANSWER_PLACEHOLDERS = frozenset(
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
_INVALID_ASSESSMENT_COMPANION = object()


def is_rag_topic(*values: object) -> bool:
    for value in values:
        if not isinstance(value, str):
            continue
        normalized = " ".join(value.strip().split()).casefold()
        if not normalized:
            continue
        if _RAG_TOKEN.search(normalized):
            return True
        if any(phrase in normalized for phrase in _RAG_PHRASES):
            return True
    return False


def resolve_rag_learner_segment(
    profile: object | None,
    *,
    seed_key: str | None = None,
    diagnosis: Mapping[str, Any] | None = None,
) -> LearnerSegment:
    resolved_seed_key = _valid_seed_key(seed_key) or _profile_seed_key(profile)
    if resolved_seed_key is not None:
        return resolved_seed_key

    skill_text = _join_profile_values(
        _profile_value(profile, "skill_tags"),
        _profile_value(profile, "project_experience"),
        _profile_value(profile, "strong_points"),
        (diagnosis or {}).get("strengths"),
    ).casefold()
    if any(anchor in skill_text for anchor in _BACKEND_ANCHORS):
        return "backend_developer"
    if any(anchor in skill_text for anchor in _OPERATOR_ANCHORS):
        return "knowledge_operator"

    level_text = _join_profile_values(
        _profile_value(profile, "current_level"),
        _profile_value(profile, "recommended_difficulty"),
        (diagnosis or {}).get("current_level"),
        (diagnosis or {}).get("recommended_difficulty"),
    ).casefold()
    if any(anchor in level_text for anchor in _BEGINNER_ANCHORS):
        return "beginner"
    return "beginner"


def build_curated_rag_package(
    learner_segment: LearnerSegment,
    *,
    resource_source: ResourceSource,
) -> RagResourcePackage:
    if learner_segment not in _VALID_SEGMENTS:
        raise ValueError("unsupported RAG learner segment")
    return build_catalog_package(
        learner_segment,
        resource_source=resource_source,
    )


def build_rule_rag_package(
    learner_segment: LearnerSegment,
) -> RagResourcePackage:
    return build_curated_rag_package(
        learner_segment,
        resource_source="rule_fallback",
    )


def build_rag_package_from_agent_outputs(
    *,
    learner_segment: LearnerSegment,
    planning_output: Mapping[str, Any],
    chapter_content_outputs: Sequence[Mapping[str, Any]],
    assessment_output: Mapping[str, Any],
    resource_sources: Mapping[str, Any],
    generation_source: GenerationSourceSummary | Mapping[str, Any] | None = None,
    assessment_reference_observations: list[dict[str, Any]] | None = None,
) -> RagResourcePackage:
    """Validate and adapt Phase 4 Agent DTOs into the canonical resource contract.

    This adapter is deliberately strict: it maps only declared Phase 4 fields and
    lets the canonical Pydantic schemas reject missing or malformed data. It does
    not synthesize retrieval evidence or arbitrary metadata.
    """

    sources = RagResourceSources.model_validate(resource_sources)
    planning_chapters = [
        chapter
        for module in _mapping_list(planning_output.get("modules"))
        for chapter in _mapping_list(module.get("chapters"))
    ]
    contents = list(chapter_content_outputs)
    if len(planning_chapters) != len(contents):
        raise ValueError("planning chapters and content outputs must have equal length")
    _validate_agent_resource_source(planning_output, sources.learning_path)
    for content in contents:
        _validate_agent_resource_source(content, sources.handout)
    _validate_agent_resource_source(assessment_output, sources.practice)
    _validate_agent_resource_source(assessment_output, sources.assessment)
    real_llm_stages: set[str] = set()
    if sources.handout == "real_llm":
        real_llm_stages.add("content_generation")
    if sources.practice == "real_llm" or sources.assessment == "real_llm":
        real_llm_stages.add("assessment")
    if sources.learning_path == "real_llm":
        real_llm_stages.add("planning")
    if real_llm_stages:
        _validate_real_llm_provenance(
            generation_source,
            required_stages=real_llm_stages,
        )

    handout_chapters: list[RagHandoutChapter] = []
    for planned, content in zip(planning_chapters, contents, strict=True):
        if planned.get("learner_segment") != learner_segment:
            raise ValueError("planning chapter learner segment does not match")
        if content.get("learner_segment") != learner_segment:
            raise ValueError("content learner segment does not match")
        sections = _mapping_list(content.get("sections"))
        case_study = _as_mapping(content.get("case_study"))
        handout_chapters.append(
            RagHandoutChapter.model_validate(
                {
                    "chapter_id": planned.get("chapter_id"),
                    "title": content.get("chapter_title"),
                    "learning_objectives": content.get("learning_objectives"),
                    "knowledge_tags": content.get("knowledge_tags"),
                    "explanation": "\n\n".join(
                        str(section.get("explanation", "")) for section in sections
                    ),
                    "worked_example": "\n".join(
                        filter(
                            None,
                            (
                                str(case_study.get("description", "")),
                                str(case_study.get("expected_result", "")),
                            ),
                        )
                    ),
                    "common_misunderstandings": content.get(
                        "common_misunderstandings"
                    ),
                    "checkpoint": _first_list_item(content.get("check_questions")),
                }
            )
        )

    objectives = list(
        dict.fromkeys(
            objective
            for chapter in handout_chapters
            for objective in chapter.learning_objectives
        )
    )
    handout = RagHandout.model_validate(
        {
            "learner_segment": learner_segment,
            "resource_source": sources.handout,
            "title": planning_output.get("course_title"),
            "summary": planning_output.get("course_summary"),
            "learning_objectives": objectives,
            "chapters": handout_chapters,
        }
    )

    practice_payload = _as_mapping(
        _first_list_item(assessment_output.get("practice_tasks"))
    )
    practice_steps = _string_list(practice_payload.get("steps"))
    observations = _string_list(practice_payload.get("expected_observations"))
    if len(practice_steps) != len(observations):
        raise ValueError("practice steps and expected observations must align")
    practice_step_pairs = [
        (instruction_text, observation_text)
        for instruction, observation in zip(practice_steps, observations, strict=True)
        if (
            len(instruction_text := instruction.strip())
            >= PRACTICE_STEP_INSTRUCTION_MIN_LENGTH
            and len(observation_text := observation.strip())
            >= PRACTICE_STEP_OBSERVATION_MIN_LENGTH
        )
    ]
    practice = RagPracticeGuide.model_validate(
        {
            "learner_segment": learner_segment,
            "resource_source": sources.practice,
            "title": practice_payload.get("title"),
            "objective": practice_payload.get("description"),
            "prerequisites": practice_payload.get("prerequisites"),
            "steps": [
                RagPracticeStep(
                    step_id=f"agent-step-{index}",
                    title=f"步骤 {index}",
                    instruction=instruction,
                    expected_observation=observation,
                )
                for index, (instruction, observation) in enumerate(
                    practice_step_pairs,
                    start=1,
                )
            ],
            "expected_deliverables": practice_payload.get("deliverables"),
            "validation_criteria": practice_payload.get("validation_criteria"),
            "common_errors": [
                RagCommonError.model_validate(item)
                for item in _mapping_list(practice_payload.get("common_errors"))
            ],
            "troubleshooting": [
                RagTroubleshootingItem.model_validate(item)
                for item in _mapping_list(practice_payload.get("troubleshooting"))
            ],
            "knowledge_tags": practice_payload.get("knowledge_tags"),
        }
    )

    assessment_items: list[RagAssessmentItem] = []
    used_assessment_item_ids: set[str] = set()
    for item_index, item in enumerate(
        [
        *_mapping_list(assessment_output.get("quiz_questions")),
        *_mapping_list(assessment_output.get("short_answer_questions")),
        ],
        start=1,
    ):
        is_choice = "options" in item
        item_id = _canonical_rag_resource_id(
            item.get("question_id"),
            fallback=f"assessment-{item_index}",
            used_values=used_assessment_item_ids,
        )
        reference_answer = _rag_assessment_reference_answer(
            item,
            assessment_output=assessment_output,
            is_choice=is_choice,
        )
        observation = _assessment_reference_observation(
            item,
            assessment_output=assessment_output,
            item_index=item_index,
            item_id=item_id,
            is_choice=is_choice,
            reference_answer=reference_answer,
        )
        if assessment_reference_observations is not None:
            assessment_reference_observations.append(observation)
        try:
            assessment_item = RagAssessmentItem.model_validate(
                {
                    "learner_segment": learner_segment,
                    "resource_source": sources.assessment,
                    "item_id": item_id,
                    "question_type": "single_choice" if is_choice else "short_answer",
                    "prompt": item.get("question"),
                    "options": [
                        RagAssessmentOption.model_validate(option)
                        for option in _mapping_list(item.get("options"))
                    ],
                    "reference_answer": reference_answer,
                    "explanation": item.get(
                        "explanation" if is_choice else "explanation"
                    ),
                    "assessment_dimension": item.get("assessment_dimension"),
                    "knowledge_tags": item.get("knowledge_tags"),
                    "difficulty": item.get("difficulty"),
                    "expected_capability": item.get("expected_capability"),
                    "score": item.get("score"),
                }
            )
        except ValidationError as exc:
            _record_assessment_reference_validation_failure(
                observation,
                exc=exc,
                reference_answer=reference_answer,
            )
            raise
        observation["package_included"] = True
        assessment_items.append(assessment_item)
    assessment = RagAssessment.model_validate(
        {
            "learner_segment": learner_segment,
            "resource_source": sources.assessment,
            "title": f"{planning_output.get('course_title', '')}分阶段评估",
            "items": assessment_items,
        }
    )

    nodes = [
        RagLearningPathNode.model_validate(
            {
                "node_id": chapter.get("chapter_id"),
                "title": chapter.get("chapter_title"),
                "goal": chapter.get("chapter_goal"),
                "knowledge_tags": chapter.get("knowledge_tags"),
                "required_deliverable": chapter.get("expected_deliverable"),
                "completion_criteria": "；".join(
                    _string_list(chapter.get("acceptance_criteria"))
                ),
                "recommended_minutes": chapter.get("estimated_minutes"),
                "next_node_id": (
                    planning_chapters[index + 1].get("chapter_id")
                    if index + 1 < len(planning_chapters)
                    else None
                ),
            }
        )
        for index, chapter in enumerate(planning_chapters)
    ]
    path = RagLearningPath.model_validate(
        {
            "learner_segment": learner_segment,
            "resource_source": sources.learning_path,
            "nodes": nodes,
            "current_node_id": nodes[0].node_id if nodes else None,
            "next_recommendation": planning_output.get("learning_path_summary"),
        }
    )
    return RagResourcePackage.model_validate(
        {
            "handout": handout,
            "practice_guides": [practice],
            "assessment": assessment,
            "learning_path": path,
            "sources": sources,
        }
    )


def _as_mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _mapping_list(value: object) -> list[Mapping[str, Any]]:
    if not isinstance(value, Sequence) or isinstance(value, str | bytes | bytearray):
        return []
    return [item for item in value if isinstance(item, Mapping)]


def _string_list(value: object) -> list[str]:
    if not isinstance(value, Sequence) or isinstance(value, str | bytes | bytearray):
        return []
    return [item for item in value if isinstance(item, str)]


def _first_list_item(value: object) -> Any:
    if not isinstance(value, Sequence) or isinstance(value, str | bytes | bytearray):
        return None
    return value[0] if value else None


def _canonical_rag_resource_id(
    value: object,
    *,
    fallback: str,
    used_values: set[str],
) -> str:
    raw = str(value or "").strip().casefold()
    normalized = _RAG_RESOURCE_ID_TOKEN.sub("-", raw)
    normalized = _RAG_RESOURCE_ID_DASHES.sub("-", normalized).strip("-")[:64]
    candidate = normalized or fallback
    if candidate in used_values:
        base = candidate[:58].rstrip("-") or fallback[:58].rstrip("-") or "item"
        suffix = 2
        while f"{base}-{suffix}" in used_values:
            suffix += 1
        candidate = f"{base}-{suffix}"
    used_values.add(candidate)
    return candidate


def _choice_reference_answer(item: Mapping[str, Any]) -> Any:
    answer = item.get("answer")
    normalized_answer = _normalized_choice_answer(answer)
    if normalized_answer is None:
        return answer
    for option in _mapping_list(item.get("options")):
        label = option.get("label")
        text = option.get("text")
        combined = (
            f"{label}. {text}"
            if isinstance(label, str) and isinstance(text, str)
            else None
        )
        if normalized_answer not in {
            _normalized_choice_answer(label),
            _normalized_choice_answer(text),
            _normalized_choice_answer(combined),
        }:
            continue
        normalized_text = " ".join(str(text or "").strip().split())
        if _is_reference_answer_placeholder(normalized_text):
            return None
        if len(normalized_text) >= RAG_REFERENCE_ANSWER_MIN_LENGTH:
            return normalized_text
        return " ".join(str(combined or "").strip().split())
    return answer


def _normalized_choice_answer(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = " ".join(value.strip().split()).casefold()
    return normalized or None


def _rag_assessment_reference_answer(
    item: Mapping[str, Any],
    *,
    assessment_output: Mapping[str, Any],
    is_choice: bool,
) -> str | None:
    prompt = item.get("question") or item.get("prompt")
    if is_choice:
        return _valid_reference_answer_text(
            _choice_reference_answer(item),
            prompt=prompt,
        )

    direct_answer = _valid_reference_answer_text(
        item.get("reference_answer"),
        prompt=prompt,
    )
    if direct_answer is not None:
        return direct_answer

    companion_answer = _unique_assessment_companion_answer(
        item,
        assessment_output=assessment_output,
        expected_type="short_answer",
    )
    if companion_answer is _INVALID_ASSESSMENT_COMPANION:
        return None
    return _valid_reference_answer_text(companion_answer, prompt=prompt)


def _assessment_reference_observation(
    item: Mapping[str, Any],
    *,
    assessment_output: Mapping[str, Any],
    item_index: int,
    item_id: str,
    is_choice: bool,
    reference_answer: str | None,
) -> dict[str, Any]:
    prompt = item.get("question") or item.get("prompt")
    direct_field = "answer" if is_choice else "reference_answer"
    direct_present = direct_field in item
    direct_value = item.get(direct_field)
    companion_value: Any = _INVALID_ASSESSMENT_COMPANION
    if not is_choice and _valid_reference_answer_text(direct_value, prompt=prompt) is None:
        companion_value = _unique_assessment_companion_answer(
            item,
            assessment_output=assessment_output,
            expected_type="short_answer",
        )

    if is_choice:
        selected_source_field, source_value, adapter_action, selected_source_reason = (
            _choice_reference_observation_source(item)
        )
    elif _valid_reference_answer_text(direct_value, prompt=prompt) is not None:
        selected_source_field = "reference_answer"
        source_value = direct_value
        adapter_action = "direct_reference_answer"
        selected_source_reason = "direct_reference_answer_valid"
    elif companion_value is not _INVALID_ASSESSMENT_COMPANION:
        selected_source_field = "reference_answers[].answer"
        source_value = companion_value
        adapter_action = "companion_reference_answer"
        selected_source_reason = "direct_invalid_companion_candidate"
    else:
        selected_source_field = "reference_answer"
        source_value = direct_value
        adapter_action = "reference_answer_rejected"
        selected_source_reason = "no_supported_candidate"

    direct_type = (
        _safe_observation_json_type(direct_value) if direct_present else "missing"
    )
    companion_type = (
        "missing"
        if companion_value is _INVALID_ASSESSMENT_COMPANION
        else _safe_observation_json_type(companion_value)
    )
    if selected_source_field == "reference_answer" and not direct_present:
        selected_type = "missing"
    elif (
        selected_source_field == "reference_answers[].answer"
        and companion_value is _INVALID_ASSESSMENT_COMPANION
    ):
        selected_type = "missing"
    else:
        selected_type = _safe_observation_json_type(source_value)

    return {
        "contract_version": "phase4.rag.package-reference-observation.v1",
        "item_index": item_index,
        "item_id_present": bool(item_id),
        "question_type": "single_choice" if is_choice else "short_answer",
        "object_field_names": _safe_assessment_field_names(item),
        "object_field_names_truncated": len(item) > 20,
        "candidate_source_fields_present": {
            "answer": "answer" in item,
            "reference_answer": "reference_answer" in item,
            "options": "options" in item,
            "reference_answers": "reference_answers" in assessment_output,
        },
        "direct_source_value_type": direct_type,
        "direct_source_string_length": _safe_observation_string_length(direct_value),
        "direct_source_list_count": _safe_observation_list_count(direct_value),
        "direct_source_dict_key_count": _safe_observation_dict_key_count(
            direct_value
        ),
        "direct_validation_reason": _reference_answer_validation_reason(
            direct_value,
            prompt=prompt,
        ),
        "companion_source_value_type": companion_type,
        "companion_source_string_length": _safe_observation_string_length(
            None
            if companion_value is _INVALID_ASSESSMENT_COMPANION
            else companion_value
        ),
        "companion_source_list_count": _safe_observation_list_count(
            None
            if companion_value is _INVALID_ASSESSMENT_COMPANION
            else companion_value
        ),
        "companion_source_dict_key_count": _safe_observation_dict_key_count(
            None
            if companion_value is _INVALID_ASSESSMENT_COMPANION
            else companion_value
        ),
        "companion_validation_reason": _reference_answer_validation_reason(
            None
            if companion_value is _INVALID_ASSESSMENT_COMPANION
            else companion_value,
            prompt=prompt,
        ),
        "selected_source_field": selected_source_field,
        "selected_source_reason": selected_source_reason,
        "selected_source_value_type": selected_type,
        "selected_source_string_length": _safe_observation_string_length(source_value),
        "selected_source_list_count": _safe_observation_list_count(source_value),
        "selected_source_dict_key_count": _safe_observation_dict_key_count(
            source_value
        ),
        "selected_raw_type": selected_type,
        "selected_string_length": _safe_observation_string_length(source_value),
        "selected_list_count": _safe_observation_list_count(source_value),
        "selected_dict_key_count": _safe_observation_dict_key_count(source_value),
        "adapter_reference_answer_type": _safe_observation_json_type(reference_answer),
        "adapter_reference_answer_length": _safe_observation_string_length(
            reference_answer
        ),
        "adapter_action": adapter_action,
        "normalizer_applied": False,
        "normalizer_transformations": [],
        "package_included": False,
        "package_filtered": False,
        "filter_reason": "",
        "validation_error_type": "",
        "validation_field_path": "",
        "validation_expected_type": "",
        "validation_actual_type": "",
        "validation_observed_length": 0,
        "validation_observed_count": 0,
    }


def _choice_reference_observation_source(
    item: Mapping[str, Any],
) -> tuple[str, Any, str, str]:
    answer = item.get("answer")
    normalized_answer = _normalized_choice_answer(answer)
    if normalized_answer is not None:
        for option in _mapping_list(item.get("options")):
            label = option.get("label")
            text = option.get("text")
            combined = (
                f"{label}. {text}"
                if isinstance(label, str) and isinstance(text, str)
                else None
            )
            if normalized_answer not in {
                _normalized_choice_answer(label),
                _normalized_choice_answer(text),
                _normalized_choice_answer(combined),
            }:
                continue
            if isinstance(text, str) and len(" ".join(text.strip().split())) >= RAG_REFERENCE_ANSWER_MIN_LENGTH:
                return (
                    "options[].text",
                    text,
                    "choice_option_text",
                    "choice_answer_matches_option_text",
                )
            return (
                "options[].label_text",
                combined,
                "choice_option_label_text",
                "choice_answer_matches_option_label_text",
            )
    return "answer", answer, "choice_answer_passthrough", "choice_no_option_match"


def _record_assessment_reference_validation_failure(
    observation: dict[str, Any],
    *,
    exc: ValidationError,
    reference_answer: str | None,
) -> None:
    try:
        errors = exc.errors(include_url=False, include_input=False)
    except TypeError:
        errors = exc.errors()
    error = next((entry for entry in errors if isinstance(entry, Mapping)), {})
    error_type = str(error.get("type") or "validation_error")
    field_path = ".".join(str(part) for part in (error.get("loc") or ()))
    observation.update(
        {
            "validation_error_type": error_type[:80],
            "validation_field_path": field_path[:160],
            "validation_expected_type": "string"
            if field_path == "reference_answer"
            else "",
            "validation_actual_type": _safe_observation_json_type(reference_answer),
            "validation_observed_length": _safe_observation_string_length(
                reference_answer
            ),
            "validation_observed_count": _safe_observation_list_count(
                reference_answer
            )
            or _safe_observation_dict_key_count(reference_answer),
        }
    )


def _safe_observation_json_type(value: Any) -> str:
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, str):
        return "string"
    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        return "list"
    if isinstance(value, Mapping):
        return "object"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, float):
        return "number"
    return "unknown"


def _safe_observation_string_length(value: Any) -> int:
    return len(value.strip()) if isinstance(value, str) else 0


def _safe_observation_list_count(value: Any) -> int:
    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        return len(value)
    return 0


def _safe_observation_dict_key_count(value: Any) -> int:
    return len(value) if isinstance(value, Mapping) else 0


def _reference_answer_validation_reason(value: Any, *, prompt: Any) -> str:
    if value is None:
        return "missing_or_null"
    if not isinstance(value, str):
        return "type_not_string"
    text = " ".join(value.strip().split())
    if not text:
        return "blank"
    if len(text) < RAG_REFERENCE_ANSWER_MIN_LENGTH:
        return "string_too_short"
    if len(text) > RAG_REFERENCE_ANSWER_MAX_LENGTH:
        return "string_too_long"
    normalized = text.casefold().strip(" .。；；")
    if _is_reference_answer_placeholder(normalized):
        return "placeholder"
    prompt_text = " ".join(str(prompt or "").strip().split()).casefold()
    if prompt_text and normalized == prompt_text.strip(" .。；；"):
        return "copies_prompt"
    return "valid"


def _safe_assessment_field_names(item: Mapping[str, Any]) -> list[str]:
    allowed = {
        "answer",
        "assessment_dimension",
        "difficulty",
        "expected_capability",
        "explanation",
        "knowledge_tags",
        "options",
        "prompt",
        "question",
        "question_id",
        "reference_answer",
        "score",
        "task_id",
    }
    return sorted(str(key) for key in item if str(key) in allowed)[:20]


def _unique_assessment_companion_answer(
    item: Mapping[str, Any],
    *,
    assessment_output: Mapping[str, Any],
    expected_type: str,
) -> Any:
    item_id = str(item.get("question_id") or item.get("task_id") or "").strip()
    if not item_id:
        return _INVALID_ASSESSMENT_COMPANION
    matches = [
        candidate
        for candidate in _mapping_list(assessment_output.get("reference_answers"))
        if str(candidate.get("item_id") or "").strip() == item_id
    ]
    if len(matches) != 1:
        return _INVALID_ASSESSMENT_COMPANION
    companion = matches[0]
    if str(companion.get("item_type") or "").strip() != expected_type:
        return _INVALID_ASSESSMENT_COMPANION
    return companion.get("answer")


def _valid_reference_answer_text(value: Any, *, prompt: Any) -> str | None:
    if not isinstance(value, str):
        return None

    text = " ".join(value.strip().split())
    if not (
        RAG_REFERENCE_ANSWER_MIN_LENGTH
        <= len(text)
        <= RAG_REFERENCE_ANSWER_MAX_LENGTH
    ):
        return None
    normalized = text.casefold().strip(" .。:：;；")
    if _is_reference_answer_placeholder(normalized):
        return None
    prompt_text = " ".join(str(prompt or "").strip().split()).casefold()
    if prompt_text and normalized == prompt_text.strip(" .。:：;；"):
        return None
    return text


def _is_reference_answer_placeholder(value: str) -> bool:
    normalized = " ".join(value.strip().split()).casefold()
    normalized = normalized.strip(" .。:：;；")
    if normalized in _REFERENCE_ANSWER_PLACEHOLDERS:
        return True
    remainder = normalized
    for placeholder in sorted(
        _REFERENCE_ANSWER_PLACEHOLDERS,
        key=len,
        reverse=True,
    ):
        remainder = remainder.replace(placeholder, "")
    return not re.sub(r"[\W_]+", "", remainder, flags=re.UNICODE)


def _validate_agent_resource_source(
    payload: Mapping[str, Any],
    declared_source: ResourceSource,
) -> None:
    source = payload.get("source")
    fallback_used = payload.get("fallback_used")
    if source == "llm" and fallback_used is False:
        if declared_source not in {"real_llm", "mock"}:
            raise ValueError("agent output does not match declared resource source")
        return
    if source == "fallback" and fallback_used is True:
        if declared_source not in {"rule_fallback", "mock"}:
            raise ValueError("agent output does not match declared resource source")
        return
    raise ValueError("agent output source and fallback state are inconsistent")


def _validate_real_llm_provenance(
    value: GenerationSourceSummary | Mapping[str, Any] | None,
    *,
    required_stages: set[str],
) -> None:
    if value is None:
        raise ValueError("real_llm resource source requires generation source provenance")
    source = GenerationSourceSummary.model_validate(value)
    if not source.output_complete or source.synthetic_trace or source.seed_involved:
        raise ValueError("real_llm generation source provenance is not trustworthy")
    for stage_code in required_stages:
        record = source.source_breakdown.get(stage_code)
        if record is None:
            raise ValueError("real_llm generation source provenance is not trustworthy")
        live_evidence = (
            record.source == "llm"
            and record.execution_mode == "live"
            and bool(record.provider)
            and bool(record.model)
            and record.final_attempt_count > 0
            and record.output_complete
            and not record.fallback_used
            and not record.synthetic_trace
        )
        reused_evidence = (
            record.source == "llm"
            and record.execution_mode == "reused"
            and record.origin_source == "real_llm"
            and record.origin_task_id is not None
            and bool(record.origin_content_sha256)
            and record.output_complete
            and not record.synthetic_trace
        )
        if not live_evidence and not reused_evidence:
            raise ValueError(
                "real_llm generation source provenance is not trustworthy"
            )


def _profile_value(profile: object | None, key: str) -> Any:
    if profile is None:
        return None
    if isinstance(profile, Mapping):
        return profile.get(key)
    return getattr(profile, key, None)


def _profile_seed_key(profile: object | None) -> LearnerSegment | None:
    preference = _profile_value(profile, "learning_preference")
    if not isinstance(preference, Mapping):
        return None
    metadata = preference.get("_profile_meta")
    if not isinstance(metadata, Mapping):
        return None
    return _valid_seed_key(metadata.get("seed_key"))


def _valid_seed_key(value: object) -> LearnerSegment | None:
    if isinstance(value, str) and value in _VALID_SEGMENTS:
        return cast(LearnerSegment, value)
    return None


def _join_profile_values(*values: object) -> str:
    parts: list[str] = []
    for value in values:
        if isinstance(value, str):
            parts.append(value)
            continue
        if isinstance(value, Sequence) and not isinstance(value, bytes | bytearray):
            parts.extend(item for item in value if isinstance(item, str))
    return " ".join(parts)
