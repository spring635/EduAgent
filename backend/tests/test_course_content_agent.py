from copy import deepcopy
import asyncio
from datetime import UTC, datetime
import hashlib
import logging
from math import ceil
import inspect
import json
from types import SimpleNamespace
from typing import Any

import httpx
import pytest

from app.agents import course_content_agent as course_content_agent_module
from app.agents.course_content_agent import CourseContentAgent
from app.agents.course_content_agent import CourseContentError
from app.agents.course_content_agent import PHASE4_RAG_CONTENT_PROMPT
from app.agents.course_content_agent import PHASE4_RAG_GENERATION_TARGETS
from app.agents.course_content_agent import PHASE4_RAG_MAX_ESTIMATED_PAYLOAD_TOKENS
from app.agents.course_content_agent import PHASE4_RAG_RECOMMENDED_LIST_COUNTS
from app.agents.course_content_agent import PHASE4_RAG_TEXT_BUDGETS
from app.agents.course_content_agent import RAG_VALIDATION_METADATA_BYTE_LIMIT
from app.agents.course_content_agent import RAG_VALIDATION_METADATA_ISSUE_LIMIT
from app.agents.course_content_agent import _phase4_rag_content_validation_metadata
from app.agents.course_content_agent import _parse_content_for_request
from app.agents.course_content_agent import derive_hands_on_guide_from_task
from app.agents.course_content_agent import derive_lecture_notes_from_content
from app.agents.course_content_agent import derive_slide_outline_from_content
from app.agents.course_content_agent import generate_course_content_by_rules
from app.agents.course_content_agent import parse_course_content_response
from app.core.config import Settings
from app.llm.client import LLMClientError
from app.schemas.course_content import CourseContentRequest
from app.schemas.course_content import RagCourseContentCaseStudy
from app.schemas.course_content import RagCourseContentExample
from app.schemas.course_content import RagCourseContentHandsOnGuide
from app.schemas.course_content import RagCourseContentHandsOnTask
from app.schemas.course_content import RagCourseContentLectureNotes
from app.schemas.course_content import RagCourseContentResponse
from app.schemas.course_content import RagCourseContentSection
from app.services import llm_service
from app.services.canonical_hash_service import canonical_sha256
from app.services.generation_budget import (
    GenerationBudget,
    ProviderDispatchScope,
    activate_generation_budget,
    activate_provider_dispatch_scope,
    get_active_generation_budget,
    reset_generation_budget,
    reset_provider_dispatch_scope,
)
from app.services.grounding_transport_service import (
    GroundingTransportError,
    activate_grounding_invocation,
    build_grounding_transport,
    canonical_grounding_block_count,
    get_active_grounding_invocation,
    reset_grounding_invocation,
)
from app.services.knowledge_evidence_identity import (
    CHUNK_IDENTITY_VERSION,
    compute_chunk_id,
    compute_chunk_version,
    compute_content_sha256,
)
from app.services.markdown_knowledge_service import PARSER_VERSION
from app.services.personalized_rag_resource_service import build_rule_rag_package


def _sample_payload() -> dict[str, object]:
    return {
        "course_title": "FastAPI 后端接口开发",
        "module_title": "接口基础与最小项目",
        "chapter_title": "请求参数与响应结构",
        "chapter_goal": "理解 FastAPI 接口如何接收参数并返回稳定 JSON 响应",
        "key_points": ["路径参数", "请求体", "响应模型"],
        "difficulty": "入门到中级",
        "profile_diagnosis_result": {
            "baseline_level": "入门基础",
            "weaknesses": ["接口设计基础", "数据校验"],
            "recommended_difficulty": "入门到中级",
            "learning_style_suggestions": ["采用小 Demo 任务驱动学习"],
            "diagnosis_summary": "适合从最小接口案例入手。",
            "confidence": 0.8,
        },
    }


def _phase4_rag_payload(segment: str = "backend_developer") -> dict[str, object]:
    package = build_rule_rag_package(segment)
    chapter = package.handout.chapters[0]
    return {
        "course_title": package.handout.title,
        "module_title": "RAG 个性化模块",
        "chapter_title": chapter.title,
        "chapter_goal": chapter.learning_objectives[0],
        "key_points": chapter.learning_objectives,
        "knowledge_tags": chapter.knowledge_tags,
        "difficulty": "intermediate",
        "learner_segment": segment,
    }


def _phase4_rag_evidence_payload(
    generation_unit_id: str = "phase4.content.chapter.01.v1",
) -> dict[str, object]:
    payload = _phase4_rag_payload()
    payload["evidence_generation"] = {
        "contract_version": "phase6.runtime-grounding.v1",
        "generation_unit_id": generation_unit_id,
        "request_grounding_sha256": "b" * 64,
    }
    return payload


def _phase4_grounding_transport(
    generation_unit_id: str = "phase4.content.chapter.01.v1",
):
    source_path = "app/data/knowledge_base/rag_knowledge_base_demo.md"
    heading_path = ("RAG", "检索")
    occurrence_index = 1
    source_version = "source-v1"
    content = "检索必须绑定可验证的权威知识片段。"
    content_sha256 = compute_content_sha256(content)
    chunk_id = compute_chunk_id(
        source_path=source_path,
        heading_path=heading_path,
        occurrence_index=occurrence_index,
        identity_version=CHUNK_IDENTITY_VERSION,
    )
    chunk = {
        "knowledge_base_id": "rag-demo",
        "knowledge_base_version": "2026-07-18",
        "chunk_id": chunk_id,
        "chunk_version": compute_chunk_version(
            chunk_id=chunk_id,
            parser_version=PARSER_VERSION,
            source_version=source_version,
            content_sha256=content_sha256,
        ),
        "source_path": source_path,
        "heading_path": heading_path,
        "occurrence_index": occurrence_index,
        "identity_version": CHUNK_IDENTITY_VERSION,
        "parser_version": PARSER_VERSION,
        "source_version": source_version,
        "content_sha256": content_sha256,
        "content": content,
        "verification_status": "verified",
    }
    return build_grounding_transport(
        task_id=17,
        retrieval_identity_sha256="9" * 64,
        generation_unit_id=generation_unit_id,
        artifact_selector="handout.chapter:06",
        artifact_intent="formal handout chapter 06",
        required_point_ids=("point.retrieval",),
        required_point_text_by_id={
            "point.retrieval": "说明RAG检索与来源绑定"
        },
        supporting_chunk_ids_by_required_point={
            "point.retrieval": (chunk_id,),
        },
        canonical_chunks=(chunk,),
    )


def _phase4_rag_grounded_payload(
    generation_unit_id: str = "phase4.content.chapter.01.v1",
) -> tuple[dict[str, object], Any]:
    transport = _phase4_grounding_transport(generation_unit_id)
    payload = _phase4_rag_payload()
    payload["evidence_generation"] = transport.runtime_grounding.model_dump(
        mode="json"
    )
    return payload, transport


def _phase4_rag_request(segment: str = "backend_developer") -> CourseContentRequest:
    return CourseContentRequest.model_validate(_phase4_rag_payload(segment))


def _phase4_rag_llm_response(
    segment: str = "backend_developer",
) -> dict[str, object]:
    response = generate_course_content_by_rules(_phase4_rag_payload(segment))
    response["source"] = "llm"
    response["fallback_used"] = False
    return response


def _canonical_utf8_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def _record_fake_provider_dispatch(dispatch_ids: list[str]) -> None:
    budget = get_active_generation_budget()
    if budget is None:
        return
    dispatch_id = f"fake-dispatch-{len(dispatch_ids) + 1}"
    budget.before_provider_request(dispatch_id=dispatch_id)
    dispatch_ids.append(dispatch_id)


def _course_generation_scope(
    generation_unit_id: str = "phase4.content.chapter.01.v1",
) -> ProviderDispatchScope:
    return ProviderDispatchScope(
        classification="evidence",
        agent_key="course_generation",
        logical_call_id=generation_unit_id,
        generation_unit_id=generation_unit_id,
        logical_call_kind="primary",
    )


def _dispatch_prior_run06_sequence(budget: GenerationBudget) -> None:
    def dispatch(scope: ProviderDispatchScope) -> None:
        budget.before_provider_request(
            scope,
            dispatch_id=f"prior-dispatch-{budget.provider_request_count + 1}",
        )

    dispatch(
        ProviderDispatchScope(
            classification="non_evidence",
            agent_key="diagnosis",
            logical_call_id="diagnosis:primary",
            logical_call_kind="primary",
        )
    )
    dispatch(
        ProviderDispatchScope(
            classification="evidence",
            agent_key="planning",
            logical_call_id="phase4.planning.structure.v1",
            generation_unit_id="phase4.planning.structure.v1",
            logical_call_kind="primary",
        )
    )
    budget.before_model_repair()
    dispatch(
        ProviderDispatchScope(
            classification="evidence",
            agent_key="planning",
            logical_call_id="phase4.planning.structure.v1:repair",
            generation_unit_id="phase4.planning.structure.v1",
            logical_call_kind="repair",
        )
    )
    for index in range(1, 9):
        unit_id = f"phase4.planning.node.{index:02d}.v1"
        dispatch(
            ProviderDispatchScope(
                classification="evidence",
                agent_key="planning",
                logical_call_id=unit_id,
                generation_unit_id=unit_id,
                logical_call_kind="primary",
            )
        )


def _dispatch_prior_run07_sequence(budget: GenerationBudget) -> None:
    _dispatch_prior_run06_sequence(budget)
    for index in range(1, 6):
        unit_id = f"phase4.content.chapter.{index:02d}.v1"
        budget.before_provider_request(
            ProviderDispatchScope(
                classification="evidence",
                agent_key="course_generation",
                logical_call_id=unit_id,
                generation_unit_id=unit_id,
                logical_call_kind="primary",
            ),
            dispatch_id=f"prior-dispatch-{budget.provider_request_count + 1}",
        )


def _estimated_tokens(value: Any) -> int:
    return ceil(len(_canonical_utf8_bytes(value)) / 4)


def _strings_in(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, dict):
        result: list[str] = []
        for item in value.values():
            result.extend(_strings_in(item))
        return result
    if isinstance(value, list):
        result: list[str] = []
        for item in value:
            result.extend(_strings_in(item))
        return result
    return []


def _grounding_blocks(value: Any) -> list[Any]:
    if isinstance(value, dict):
        blocks: list[Any] = []
        for key, item in value.items():
            if key == "evidence_generation":
                blocks.append(item)
            else:
                blocks.extend(_grounding_blocks(item))
        return blocks
    if isinstance(value, list):
        blocks = []
        for item in value:
            blocks.extend(_grounding_blocks(item))
        return blocks
    if isinstance(value, str):
        decoder = json.JSONDecoder()
        blocks = []
        cursor = 0
        while cursor < len(value):
            index = value.find("{", cursor)
            if index < 0:
                break
            try:
                parsed, end_index = decoder.raw_decode(value[index:])
            except json.JSONDecodeError:
                cursor = index + 1
                continue
            blocks.extend(_grounding_blocks(parsed))
            cursor = index + max(1, end_index)
        return blocks
    return []


def _payload_budget_metrics(value: dict[str, object]) -> dict[str, int]:
    strings = _strings_in(value)
    return {
        "canonical_utf8_bytes": len(_canonical_utf8_bytes(value)),
        "estimated_tokens": _estimated_tokens(value),
        "top_level_field_count": len(value),
        "list_count": sum(1 for item in _walk_values(value) if isinstance(item, list)),
        "max_single_string_bytes": max(
            (len(item.encode("utf-8")) for item in strings),
            default=0,
        ),
        "total_narrative_string_bytes": sum(
            len(item.encode("utf-8")) for item in strings
        ),
    }


def _walk_values(value: Any) -> list[Any]:
    values = [value]
    if isinstance(value, dict):
        for item in value.values():
            values.extend(_walk_values(item))
    elif isinstance(value, list):
        for item in value:
            values.extend(_walk_values(item))
    return values


def _set_nested_value(
    payload: dict[str, object],
    path: tuple[object, ...],
    value: Any,
) -> None:
    current: Any = payload
    for part in path[:-1]:
        current = current[part]
    current[path[-1]] = value


def _field_length_bound(model: type[Any], field_name: str, bound_name: str) -> int:
    bounds = [
        getattr(metadata, bound_name)
        for metadata in model.model_fields[field_name].metadata
        if getattr(metadata, bound_name, None) is not None
    ]
    if not bounds:
        return 0 if bound_name == "min_length" else 10**9
    return max(bounds) if bound_name == "min_length" else min(bounds)


def _schema_bounds_for_list_target(path: str) -> tuple[int, int]:
    field_map: dict[str, tuple[type[Any], str]] = {
        "learning_objectives": (RagCourseContentResponse, "learning_objectives"),
        "sections": (RagCourseContentResponse, "sections"),
        "sections[].common_mistakes": (RagCourseContentSection, "common_mistakes"),
        "examples": (RagCourseContentResponse, "examples"),
        "examples.steps": (RagCourseContentExample, "steps"),
        "case_study.steps": (RagCourseContentCaseStudy, "steps"),
        "hands_on_task.steps": (RagCourseContentHandsOnTask, "steps"),
        "hands_on_task.deliverables": (RagCourseContentHandsOnTask, "deliverables"),
        "hands_on_task.acceptance_criteria": (
            RagCourseContentHandsOnTask,
            "acceptance_criteria",
        ),
        "check_questions": (RagCourseContentResponse, "check_questions"),
        "common_misunderstandings": (
            RagCourseContentResponse,
            "common_misunderstandings",
        ),
        "lecture_notes.key_points": (RagCourseContentLectureNotes, "key_points"),
        "lecture_notes.examples": (RagCourseContentLectureNotes, "examples"),
        "slide_outline": (RagCourseContentResponse, "slide_outline"),
        "hands_on_guide.steps": (RagCourseContentHandsOnGuide, "steps"),
        "hands_on_guide.deliverables": (RagCourseContentHandsOnGuide, "deliverables"),
        "hands_on_guide.acceptance_criteria": (
            RagCourseContentHandsOnGuide,
            "acceptance_criteria",
        ),
    }
    model, field = field_map[path]
    return (
        _field_length_bound(model, field, "min_length"),
        _field_length_bound(model, field, "max_length"),
    )


def _list_count_at_path(value: dict[str, object], path: str) -> int:
    if path == "sections[].common_mistakes":
        counts = {len(section["common_mistakes"]) for section in value["sections"]}
        assert len(counts) == 1
        return counts.pop()
    if path == "examples.steps":
        counts = {len(example["steps"]) for example in value["examples"]}
        assert len(counts) == 1
        return counts.pop()
    current: Any = value
    for part in path.split("."):
        current = current[part]
    return len(current)


def _minimal_phase4_rag_valid_payload() -> dict[str, object]:
    base = _phase4_rag_llm_response()
    tags = list(base["knowledge_tags"])
    return {
        "chapter_title": "RAG",
        "content_type": "full",
        "learning_objectives": ["目标一", "目标二"],
        "intro": "导入。",
        "sections": [
            {
                "section_title": f"小节{index}",
                "explanation": "讲解。",
                "why_it_matters": "价值。",
                "usage_scenario": "场景。",
                "example": "例子。",
                "common_mistakes": ["误区一", "误区二"],
                "key_terms": tags[:1],
            }
            for index in range(1, 4)
        ],
        "examples": [
            {
                "example_type": "case",
                "title": "案例",
                "description": "案例说明。",
                "steps": ["步骤一", "步骤二", "步骤三"],
                "code": "def retrieve(q):\n    return top_chunks(q)[:3]",
            }
        ],
        "case_study": {
            "title": "案例复盘",
            "description": "复盘说明。",
            "steps": ["步骤一", "步骤二", "步骤三"],
            "expected_result": "结果。",
        },
        "hands_on_task": {
            "title": "实操",
            "description": "实操说明。",
            "steps": ["步骤一", "步骤二", "步骤三"],
            "deliverables": ["交付物"],
            "acceptance_criteria": ["验收标准"],
        },
        "check_questions": ["问题一？", "问题二？"],
        "summary": "小结。",
        "common_misunderstandings": ["误区一", "误区二"],
        "next_step_suggestion": "下一步。",
        "lecture_notes": {
            "title": "讲义",
            "body": "讲义正文。",
            "key_points": ["要点一", "要点二"],
            "examples": ["例子。"],
        },
        "slide_outline": [],
        "hands_on_guide": {
            "scenario": "实操场景。",
            "steps": ["步骤一", "步骤二", "步骤三"],
            "deliverables": ["交付物"],
            "acceptance_criteria": ["验收标准"],
        },
        "learner_segment": base["learner_segment"],
        "knowledge_tags": base["knowledge_tags"],
        "source": "llm",
        "fallback_used": False,
    }


def _run05_like_schema_error_payload() -> dict[str, object]:
    payload = _minimal_phase4_rag_valid_payload()
    payload["intro"] = "I" * 215
    payload["sections"][0]["why_it_matters"] = "W" * 144
    payload["sections"][2]["why_it_matters"] = "Y" * 141
    payload["examples"][0]["example_type"] = "demo"
    payload["examples"][0]["steps"][2] = "S" * 93
    payload["summary"] = "Z" * 198
    return payload


def _run06_like_schema_error_payload() -> dict[str, object]:
    payload = _minimal_phase4_rag_valid_payload()
    payload["summary"] = "S" * 177
    payload["lecture_notes"]["examples"] = [
        {
            "title": "课堂案例",
            "description": "用企业文档检索结果回答问题，并核对引用来源。",
        }
    ]
    return payload


def _run07_like_step_count_error_payload() -> dict[str, object]:
    payload = _minimal_phase4_rag_valid_payload()
    payload["examples"][0]["steps"] = [
        "步骤一",
        "步骤二",
        "步骤三",
        "步骤四",
        "步骤五",
    ]
    payload["case_study"]["steps"] = ["步骤一", "步骤二", "步骤三", "步骤四"]
    return payload


def _run05_expected_field_paths() -> list[str]:
    return [
        "intro",
        "sections.0.why_it_matters",
        "sections.2.why_it_matters",
        "examples.0.example_type",
        "examples.0.steps.2",
        "summary",
    ]


def _text(length: int, prefix: str) -> str:
    return (prefix + "x" * length)[:length]


def _near_limit_phase4_rag_valid_payload() -> dict[str, object]:
    payload = deepcopy(_minimal_phase4_rag_valid_payload())
    payload["intro"] = _text(PHASE4_RAG_TEXT_BUDGETS["intro_chars"], "intro")
    for index, section in enumerate(payload["sections"], start=1):
        section["section_title"] = _text(
            PHASE4_RAG_TEXT_BUDGETS["title_or_term_chars"],
            f"s{index}",
        )
        section["explanation"] = _text(
            PHASE4_RAG_TEXT_BUDGETS["section_explanation_chars"],
            f"explain{index}",
        )
        section["why_it_matters"] = _text(140, f"why{index}")
        section["usage_scenario"] = _text(
            PHASE4_RAG_TEXT_BUDGETS["scenario_or_example_chars"],
            f"scenario{index}",
        )
        section["example"] = _text(
            PHASE4_RAG_TEXT_BUDGETS["scenario_or_example_chars"],
            f"example{index}",
        )
        section["common_mistakes"] = [
            _text(PHASE4_RAG_TEXT_BUDGETS["short_list_item_chars"], f"mistake{index}a"),
            _text(PHASE4_RAG_TEXT_BUDGETS["short_list_item_chars"], f"mistake{index}b"),
        ]
    example = payload["examples"][0]
    example["title"] = _text(PHASE4_RAG_TEXT_BUDGETS["title_or_term_chars"], "example")
    example["description"] = _text(
        PHASE4_RAG_TEXT_BUDGETS["example_or_case_description_chars"],
        "description",
    )
    example["steps"] = [
        _text(PHASE4_RAG_TEXT_BUDGETS["short_list_item_chars"], f"example-step{index}")
        for index in range(1, 4)
    ]
    example["code"] = _text(300, "code")
    payload["case_study"] = {
        "title": _text(PHASE4_RAG_TEXT_BUDGETS["title_or_term_chars"], "case"),
        "description": _text(
            PHASE4_RAG_TEXT_BUDGETS["example_or_case_description_chars"],
            "case-description",
        ),
        "steps": [
            _text(PHASE4_RAG_TEXT_BUDGETS["short_list_item_chars"], f"case-step{index}")
            for index in range(1, 4)
        ],
        "expected_result": _text(140, "expected"),
    }
    payload["hands_on_task"] = {
        "title": _text(PHASE4_RAG_TEXT_BUDGETS["title_or_term_chars"], "task"),
        "description": _text(
            PHASE4_RAG_TEXT_BUDGETS["example_or_case_description_chars"],
            "task-description",
        ),
        "steps": [
            _text(PHASE4_RAG_TEXT_BUDGETS["short_list_item_chars"], f"task-step{index}")
            for index in range(1, 4)
        ],
        "deliverables": [
            _text(PHASE4_RAG_TEXT_BUDGETS["short_list_item_chars"], "deliverable")
        ],
        "acceptance_criteria": [
            _text(PHASE4_RAG_TEXT_BUDGETS["short_list_item_chars"], "acceptance")
        ],
    }
    payload["check_questions"] = [
        _text(PHASE4_RAG_TEXT_BUDGETS["short_list_item_chars"], "question1"),
        _text(PHASE4_RAG_TEXT_BUDGETS["short_list_item_chars"], "question2"),
    ]
    payload["summary"] = _text(PHASE4_RAG_TEXT_BUDGETS["summary_chars"], "summary")
    payload["common_misunderstandings"] = [
        _text(PHASE4_RAG_TEXT_BUDGETS["short_list_item_chars"], "misunderstanding1"),
        _text(PHASE4_RAG_TEXT_BUDGETS["short_list_item_chars"], "misunderstanding2"),
    ]
    payload["next_step_suggestion"] = _text(
        PHASE4_RAG_TEXT_BUDGETS["next_step_chars"],
        "next",
    )
    payload["lecture_notes"] = {
        "title": _text(PHASE4_RAG_TEXT_BUDGETS["title_or_term_chars"], "notes"),
        "body": _text(PHASE4_RAG_TEXT_BUDGETS["lecture_notes_body_chars"], "body"),
        "key_points": [
            _text(PHASE4_RAG_TEXT_BUDGETS["short_list_item_chars"], "key1"),
            _text(PHASE4_RAG_TEXT_BUDGETS["short_list_item_chars"], "key2"),
        ],
        "examples": [
            _text(PHASE4_RAG_TEXT_BUDGETS["scenario_or_example_chars"], "note-example")
        ],
    }
    payload["hands_on_guide"] = {
        "scenario": _text(
            PHASE4_RAG_TEXT_BUDGETS["scenario_or_example_chars"],
            "guide-scenario",
        ),
        "steps": [
            _text(PHASE4_RAG_TEXT_BUDGETS["short_list_item_chars"], f"guide-step{index}")
            for index in range(1, 4)
        ],
        "deliverables": [
            _text(PHASE4_RAG_TEXT_BUDGETS["short_list_item_chars"], "guide-deliverable")
        ],
        "acceptance_criteria": [
            _text(PHASE4_RAG_TEXT_BUDGETS["short_list_item_chars"], "guide-acceptance")
        ],
    }
    return payload


def _phase4_rag_alias_response() -> dict[str, object]:
    response = _phase4_rag_llm_response()
    for section in response["sections"]:
        section["title"] = section.pop("section_title")
        section["content"] = section.pop("explanation")
    if response["examples"]:
        response["examples"][0]["content"] = response["examples"][0].pop("description")
    else:
        response["examples"] = [
            {
                "example_type": "case",
                "title": "RAG planning example",
                "content": "Use a single RAG chapter to define scope and expected output.",
                "steps": ["Read the goal", "Map the output"],
                "code": None,
            }
        ]
    response["check_questions"] = [
        {"question": response["check_questions"][0]},
        {"text": response["check_questions"][1]},
    ]
    return response


def test_phase4_rag_prompt_schema_and_canonical_counts_are_consistent():
    canonical = _phase4_rag_llm_response()

    for path, target in PHASE4_RAG_RECOMMENDED_LIST_COUNTS.items():
        minimum, maximum = _schema_bounds_for_list_target(path)
        assert minimum <= target <= maximum
        assert _list_count_at_path(canonical, path) == target
        assert f"{path}={target}" in PHASE4_RAG_CONTENT_PROMPT

    assert "knowledge_tags" in PHASE4_RAG_CONTENT_PROMPT
    assert "slide_outline=0" in PHASE4_RAG_CONTENT_PROMPT


def test_phase4_rag_prompt_requires_code_budget_and_singleton_array_shape():
    assert "examples[].code <= 300 chars" in PHASE4_RAG_CONTENT_PROMPT
    assert (
        f"target <= {PHASE4_RAG_GENERATION_TARGETS['code_chars']}"
        in PHASE4_RAG_CONTENT_PROMPT
    )
    assert "examples[].code may be null for case examples" in (
        PHASE4_RAG_CONTENT_PROMPT
    )
    assert 'use example_type "case" and code null' in PHASE4_RAG_CONTENT_PROMPT
    assert "one minimal runnable or pseudocode snippet" in PHASE4_RAG_CONTENT_PROMPT
    assert "not a full service" in PHASE4_RAG_CONTENT_PROMPT
    assert 'examples[].example_type must be exactly "case" or "code"' in (
        PHASE4_RAG_CONTENT_PROMPT
    )
    assert 'never output "example", "demo", "practice"' in PHASE4_RAG_CONTENT_PROMPT
    assert '{"deliverables":["一个交付物"],"acceptance_criteria":["一个可验证验收条件"]}' in (
        PHASE4_RAG_CONTENT_PROMPT
    )
    assert "Do not output a scalar" in PHASE4_RAG_CONTENT_PROMPT


def test_phase4_rag_prompt_generation_targets_are_below_schema_limits():
    assert f"intro <= {PHASE4_RAG_GENERATION_TARGETS['intro_chars']}" in (
        PHASE4_RAG_CONTENT_PROMPT
    )
    assert (
        f"sections[].explanation <= "
        f"{PHASE4_RAG_GENERATION_TARGETS['section_explanation_chars']}"
    ) in PHASE4_RAG_CONTENT_PROMPT
    assert (
        f"sections[].why_it_matters <= "
        f"{PHASE4_RAG_GENERATION_TARGETS['why_it_matters_chars']}"
    ) in PHASE4_RAG_CONTENT_PROMPT
    assert (
        f"examples[].steps[] <= "
        f"{PHASE4_RAG_GENERATION_TARGETS['example_step_chars']}"
    ) in PHASE4_RAG_CONTENT_PROMPT
    assert (
        f"examples[].code <= 300 chars, target <= "
        f"{PHASE4_RAG_GENERATION_TARGETS['code_chars']}"
    ) in PHASE4_RAG_CONTENT_PROMPT
    assert f"summary <= {PHASE4_RAG_GENERATION_TARGETS['summary_chars']}" in (
        PHASE4_RAG_CONTENT_PROMPT
    )
    assert "compress sentences instead of omitting any trailing required field" in (
        PHASE4_RAG_CONTENT_PROMPT
    )
    assert "max-length budget" in PHASE4_RAG_CONTENT_PROMPT
    assert PHASE4_RAG_GENERATION_TARGETS["intro_chars"] < PHASE4_RAG_TEXT_BUDGETS[
        "intro_chars"
    ]
    assert PHASE4_RAG_GENERATION_TARGETS[
        "section_explanation_chars"
    ] < PHASE4_RAG_TEXT_BUDGETS["section_explanation_chars"]
    assert PHASE4_RAG_GENERATION_TARGETS["why_it_matters_chars"] < 140
    assert PHASE4_RAG_GENERATION_TARGETS["example_step_chars"] < (
        PHASE4_RAG_TEXT_BUDGETS["short_list_item_chars"]
    )
    assert PHASE4_RAG_GENERATION_TARGETS["code_chars"] < 300
    assert PHASE4_RAG_GENERATION_TARGETS["summary_chars"] < PHASE4_RAG_TEXT_BUDGETS[
        "summary_chars"
    ]


def test_phase4_rag_prompt_prioritizes_trailing_fields_and_not_longform():
    forbidden_longform_phrases = (
        "尽可能详细",
        "全面展开",
        "深入阐述所有内容",
    )

    assert "不得因篇幅省略后部必填字段" in PHASE4_RAG_CONTENT_PROMPT
    assert "shorten explanations before any trailing required field" in (
        PHASE4_RAG_CONTENT_PROMPT
    )
    assert "No Markdown" in PHASE4_RAG_CONTENT_PROMPT
    for phrase in forbidden_longform_phrases:
        assert phrase not in PHASE4_RAG_CONTENT_PROMPT


def test_phase4_rag_minimum_valid_payload_passes_schema_and_normalizer():
    payload = _minimal_phase4_rag_valid_payload()
    request = _phase4_rag_request()

    validated = RagCourseContentResponse.model_validate(payload).model_dump()
    parsed = _parse_content_for_request(json.dumps(payload, ensure_ascii=False), request)

    assert parsed == validated
    assert len(parsed["examples"][0]["code"]) <= 300
    assert _payload_budget_metrics(parsed)["estimated_tokens"] < 700


def test_phase4_rag_typical_valid_payload_is_well_below_course_generation_cap():
    payload = _phase4_rag_llm_response()
    request = _phase4_rag_request()

    parsed = _parse_content_for_request(json.dumps(payload, ensure_ascii=False), request)
    metrics = _payload_budget_metrics(parsed)

    assert RagCourseContentResponse.model_validate(payload)
    assert metrics["estimated_tokens"] < 1800
    assert metrics["top_level_field_count"] == len(payload)
    assert metrics["max_single_string_bytes"] < 600


def test_phase4_rag_near_limit_valid_payload_stays_inside_offline_gate():
    payload = _near_limit_phase4_rag_valid_payload()
    request = _phase4_rag_request()

    validated = RagCourseContentResponse.model_validate(payload).model_dump()
    parsed = _parse_content_for_request(json.dumps(payload, ensure_ascii=False), request)
    metrics = _payload_budget_metrics(parsed)

    assert parsed == validated
    assert metrics["estimated_tokens"] <= PHASE4_RAG_MAX_ESTIMATED_PAYLOAD_TOKENS
    assert metrics["max_single_string_bytes"] == PHASE4_RAG_TEXT_BUDGETS[
        "lecture_notes_body_chars"
    ]


def test_phase4_rag_over_budget_payload_fails_without_truncation():
    payload = _near_limit_phase4_rag_valid_payload()
    payload["sections"][0]["explanation"] = "x" * (
        PHASE4_RAG_TEXT_BUDGETS["section_explanation_chars"] + 1
    )

    with pytest.raises(CourseContentError):
        _parse_content_for_request(
            json.dumps(payload, ensure_ascii=False),
            _phase4_rag_request(),
        )

    assert len(payload["sections"][0]["explanation"]) == (
        PHASE4_RAG_TEXT_BUDGETS["section_explanation_chars"] + 1
    )


def test_phase4_rag_code_over_budget_fails_without_truncation():
    payload = _minimal_phase4_rag_valid_payload()
    payload["examples"][0]["code"] = "x" * 301

    with pytest.raises(CourseContentError) as exc_info:
        _parse_content_for_request(
            json.dumps(payload, ensure_ascii=False),
            _phase4_rag_request(),
        )

    assert "field_path=examples.0.code" in str(exc_info.value)
    assert "error_type=string_too_long" in str(exc_info.value)
    assert len(payload["examples"][0]["code"]) == 301


def test_phase4_rag_run05_like_schema_errors_produce_safe_validation_metadata():
    payload = _run05_like_schema_error_payload()
    response_text = json.dumps(payload, ensure_ascii=False)

    metadata = _phase4_rag_content_validation_metadata(
        response_text,
        finish_reason="stop",
        repair_eligible=True,
        repair_invoked=False,
        repair_decision_reason="eligible",
    )

    assert metadata["validation_status"] == "failed"
    assert metadata["validation_error_count"] == 6
    assert metadata["validation_error_types"] == {
        "literal_error": 1,
        "string_too_long": 5,
    }
    assert metadata["validation_field_paths"] == _run05_expected_field_paths()
    assert metadata["validation_observed_sizes"] == [
        {"field_path": "intro", "observed_length": 215},
        {"field_path": "sections.0.why_it_matters", "observed_length": 144},
        {"field_path": "sections.2.why_it_matters", "observed_length": 141},
        {"field_path": "examples.0.steps.2", "observed_length": 93},
        {"field_path": "summary", "observed_length": 198},
    ]
    assert metadata["validation_contract_limits"] == [
        {"field_path": "intro", "max_length": 180},
        {"field_path": "sections.0.why_it_matters", "max_length": 140},
        {"field_path": "sections.2.why_it_matters", "max_length": 140},
        {"field_path": "examples.0.steps.2", "max_length": 90},
        {"field_path": "summary", "max_length": 160},
    ]
    literal_error = next(
        item
        for item in metadata["validation_errors"]
        if item["field_path"] == "examples.0.example_type"
    )
    assert literal_error == {
        "field_path": "examples.0.example_type",
        "error_type": "literal_error",
        "expected_type": "string",
        "expected_literals": ["case", "code"],
        "actual_type": "string",
    }
    assert metadata["normalizer_transformations"] == []
    assert metadata["finish_reason"] == "stop"
    assert metadata["assistant_content_bytes"] == len(response_text.encode("utf-8"))
    assert metadata["assistant_content_sha256"] == hashlib.sha256(
        response_text.encode("utf-8")
    ).hexdigest()
    assert metadata["repair_eligible"] is True
    assert metadata["repair_invoked"] is False
    assert metadata["repair_decision_reason"] == "eligible"
    serialized = json.dumps(metadata, ensure_ascii=False, sort_keys=True)
    assert "demo" not in serialized
    assert "I" * 40 not in serialized
    assert "S" * 40 not in serialized


def test_phase4_rag_parse_exception_carries_same_safe_metadata():
    payload = _run05_like_schema_error_payload()

    with pytest.raises(CourseContentError) as exc_info:
        _parse_content_for_request(
            json.dumps(payload, ensure_ascii=False),
            _phase4_rag_request(),
        )

    metadata = getattr(exc_info.value, "validation_metadata")
    assert metadata["validation_error_count"] == 6
    assert metadata["validation_field_paths"] == _run05_expected_field_paths()
    assert metadata["repair_eligible"] is True
    assert metadata["repair_invoked"] is False
    assert metadata["repair_decision_reason"] == "eligible"


def test_phase4_rag_run06_like_schema_errors_remain_fail_closed():
    payload = _run06_like_schema_error_payload()

    with pytest.raises(CourseContentError) as exc_info:
        _parse_content_for_request(
            json.dumps(payload, ensure_ascii=False),
            _phase4_rag_request(),
        )

    metadata = getattr(exc_info.value, "validation_metadata")
    assert metadata["validation_status"] == "failed"
    assert metadata["validation_error_count"] == 2
    assert metadata["validation_error_types"] == {
        "string_too_long": 1,
        "string_type": 1,
    }
    assert metadata["validation_field_paths"] == [
        "summary",
        "lecture_notes.examples.0",
    ]
    assert metadata["validation_observed_sizes"] == [
        {"field_path": "summary", "observed_length": 177}
    ]
    assert metadata["validation_contract_limits"] == [
        {"field_path": "summary", "max_length": 160},
        {"field_path": "lecture_notes.examples.0", "max_length": 160},
    ]
    example_error = next(
        item
        for item in metadata["validation_errors"]
        if item["field_path"] == "lecture_notes.examples.0"
    )
    assert example_error["error_type"] == "string_type"
    assert example_error["expected_type"] == "string"
    assert example_error["actual_type"] == "object"


def test_phase4_rag_run07_list_count_errors_record_safe_counts_without_trimming():
    payload = _run07_like_step_count_error_payload()
    response_text = json.dumps(payload, ensure_ascii=False)

    metadata = _phase4_rag_content_validation_metadata(
        response_text,
        finish_reason="stop",
        repair_eligible=True,
        repair_invoked=False,
        repair_decision_reason="eligible",
        generation_unit_id="phase4.content.chapter.06.v1",
    )

    assert metadata["validation_status"] == "failed"
    assert metadata["validation_error_count"] == 2
    assert metadata["validation_error_types"] == {"too_long": 2}
    assert metadata["validation_field_paths"] == [
        "examples.0.steps",
        "case_study.steps",
    ]
    assert metadata["validation_observed_sizes"] == [
        {"field_path": "examples.0.steps", "observed_count": 5},
        {"field_path": "case_study.steps", "observed_count": 4},
    ]
    assert metadata["validation_contract_limits"] == [
        {"field_path": "examples.0.steps", "min_count": 3, "max_count": 3},
        {"field_path": "case_study.steps", "min_count": 3, "max_count": 3},
    ]
    assert payload["examples"][0]["steps"] == [
        "步骤一",
        "步骤二",
        "步骤三",
        "步骤四",
        "步骤五",
    ]
    assert payload["case_study"]["steps"] == [
        "步骤一",
        "步骤二",
        "步骤三",
        "步骤四",
    ]

    with pytest.raises(CourseContentError) as exc_info:
        _parse_content_for_request(response_text, _phase4_rag_request())
    replay_metadata = getattr(exc_info.value, "validation_metadata")
    assert replay_metadata["validation_observed_sizes"] == (
        metadata["validation_observed_sizes"]
    )


def test_phase4_rag_valid_response_records_passed_validation_metadata():
    payload = _minimal_phase4_rag_valid_payload()
    payload["intro"] = _text(PHASE4_RAG_GENERATION_TARGETS["intro_chars"], "intro")
    for section in payload["sections"]:
        section["why_it_matters"] = _text(
            PHASE4_RAG_GENERATION_TARGETS["why_it_matters_chars"],
            "why",
        )
    payload["examples"][0]["steps"] = [
        _text(PHASE4_RAG_GENERATION_TARGETS["example_step_chars"], f"step{index}")
        for index in range(1, 4)
    ]
    payload["summary"] = _text(
        PHASE4_RAG_GENERATION_TARGETS["summary_chars"],
        "summary",
    )
    response_text = json.dumps(payload, ensure_ascii=False)

    parsed = _parse_content_for_request(response_text, _phase4_rag_request())
    metadata = _phase4_rag_content_validation_metadata(
        response_text,
        finish_reason="stop",
        repair_eligible=False,
        repair_invoked=False,
        repair_decision_reason="not_needed",
    )

    assert parsed["source"] == "llm"
    assert metadata["validation_status"] == "passed"
    assert metadata["validation_error_count"] == 0
    assert metadata["validation_errors"] == []
    assert metadata["validation_field_paths"] == []
    assert metadata["repair_eligible"] is False
    assert metadata["repair_invoked"] is False
    assert metadata["repair_decision_reason"] == "not_needed"


@pytest.mark.parametrize(
    ("path", "limit", "expected_field_path"),
    [
        (("intro",), 180, "intro"),
        (("sections", 0, "why_it_matters"), 140, "sections.0.why_it_matters"),
        (("examples", 0, "steps", 2), 90, "examples.0.steps.2"),
        (("summary",), 160, "summary"),
    ],
)
def test_phase4_rag_schema_length_boundaries_record_safe_sizes(
    path,
    limit,
    expected_field_path,
):
    valid_payload = _minimal_phase4_rag_valid_payload()
    _set_nested_value(valid_payload, path, "v" * limit)

    assert _parse_content_for_request(
        json.dumps(valid_payload, ensure_ascii=False),
        _phase4_rag_request(),
    )

    invalid_payload = _minimal_phase4_rag_valid_payload()
    _set_nested_value(invalid_payload, path, "x" * (limit + 1))
    with pytest.raises(CourseContentError) as exc_info:
        _parse_content_for_request(
            json.dumps(invalid_payload, ensure_ascii=False),
            _phase4_rag_request(),
        )

    metadata = getattr(exc_info.value, "validation_metadata")
    assert metadata["validation_field_paths"] == [expected_field_path]
    assert metadata["validation_observed_sizes"] == [
        {"field_path": expected_field_path, "observed_length": limit + 1}
    ]
    assert metadata["validation_contract_limits"] == [
        {"field_path": expected_field_path, "max_length": limit}
    ]


@pytest.mark.parametrize("example_type", ["case", "code"])
def test_phase4_rag_example_type_literals_pass(example_type):
    payload = _minimal_phase4_rag_valid_payload()
    payload["examples"][0]["example_type"] = example_type

    parsed = _parse_content_for_request(
        json.dumps(payload, ensure_ascii=False),
        _phase4_rag_request(),
    )

    assert parsed["examples"][0]["example_type"] == example_type


def test_phase4_rag_other_example_type_fails_without_recording_value():
    payload = _minimal_phase4_rag_valid_payload()
    payload["examples"][0]["example_type"] = "practice"

    with pytest.raises(CourseContentError) as exc_info:
        _parse_content_for_request(
            json.dumps(payload, ensure_ascii=False),
            _phase4_rag_request(),
        )

    metadata = getattr(exc_info.value, "validation_metadata")
    assert metadata["validation_field_paths"] == ["examples.0.example_type"]
    assert metadata["validation_errors"] == [
        {
            "field_path": "examples.0.example_type",
            "error_type": "literal_error",
            "expected_type": "string",
            "expected_literals": ["case", "code"],
            "actual_type": "string",
        }
    ]
    assert "practice" not in json.dumps(metadata, ensure_ascii=False)


def test_phase4_rag_validation_metadata_is_capped_and_privacy_safe():
    payload = _minimal_phase4_rag_valid_payload()
    for index in range(RAG_VALIDATION_METADATA_ISSUE_LIMIT + 5):
        payload[f"extra_field_{index:02d}"] = "PRIVATE_FIELD_TEXT_CANARY"

    metadata = _phase4_rag_content_validation_metadata(
        json.dumps(payload, ensure_ascii=False),
        finish_reason="stop",
        repair_eligible=True,
        repair_invoked=False,
        repair_decision_reason="eligible",
    )
    serialized = json.dumps(metadata, ensure_ascii=False, sort_keys=True)

    assert metadata["validation_error_count"] == RAG_VALIDATION_METADATA_ISSUE_LIMIT + 5
    assert len(metadata["validation_errors"]) == RAG_VALIDATION_METADATA_ISSUE_LIMIT
    assert len(metadata["validation_field_paths"]) == RAG_VALIDATION_METADATA_ISSUE_LIMIT
    assert metadata["metadata_truncated"] is True
    assert len(serialized.encode("utf-8")) <= RAG_VALIDATION_METADATA_BYTE_LIMIT
    assert "PRIVATE_FIELD_TEXT_CANARY" not in serialized


def test_phase4_rag_near_limit_payload_preserves_trailing_required_fields():
    parsed = _parse_content_for_request(
        json.dumps(_near_limit_phase4_rag_valid_payload(), ensure_ascii=False),
        _phase4_rag_request(),
    )

    for field in (
        "check_questions",
        "summary",
        "common_misunderstandings",
        "next_step_suggestion",
        "lecture_notes",
        "slide_outline",
        "hands_on_guide",
        "learner_segment",
        "knowledge_tags",
        "source",
        "fallback_used",
    ):
        assert field in parsed
    assert parsed["slide_outline"] == []
    assert parsed["hands_on_guide"]["steps"]


def test_phase4_rag_run03_style_truncated_steps_fixture_fails_closed():
    truncated = (
        '{"chapter_title":"RAG","content_type":"full",'
        '"learning_objectives":["a","b"],"intro":"x",'
        '"sections":[],"examples":[],"case_study":{},'
        '"hands_on_task":{"title":"x","description":"x","steps":["a","b","unterminated'
    )

    with pytest.raises(CourseContentError):
        _parse_content_for_request(truncated, _phase4_rag_request())


def test_phase4_rag_course_generation_uses_disabled_if_supported_for_formal_chapter(
    monkeypatch,
):
    captured: dict[str, object] = {}

    monkeypatch.setattr(
        course_content_agent_module,
        "get_settings",
        lambda: SimpleNamespace(llm_max_tokens=4096, llm_temperature=0.2),
    )

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        raise RuntimeError("stop before provider dispatch")

    result = CourseContentAgent(llm_chat=fake_chat).generate(
        _phase4_rag_evidence_payload()
    )

    assert result["source"] == "fallback"
    assert captured["max_tokens"] == 3600
    assert captured["temperature"] == 0.2
    assert captured["response_format"] == "json_object"
    assert captured["raise_on_error"] is True
    assert captured["thinking_mode"] == "disabled_if_supported"
    request_without_thinking = dict(captured)
    request_without_thinking.pop("thinking_mode")
    expected_without_thinking = {
        "messages": captured["messages"],
        "max_tokens": 3600,
        "temperature": 0.2,
        "response_format": "json_object",
        "raise_on_error": True,
    }
    assert hashlib.sha256(_canonical_utf8_bytes(request_without_thinking)).hexdigest()
    assert _canonical_utf8_bytes(request_without_thinking) == _canonical_utf8_bytes(
        expected_without_thinking
    )
    assert (
        inspect.signature(llm_service.chat).parameters["thinking_mode"].default
        == "provider_default"
    )


def test_phase4_rag_course_generation_without_formal_unit_keeps_provider_default():
    captured: dict[str, object] = {}

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        raise RuntimeError("stop before provider dispatch")

    result = CourseContentAgent(llm_chat=fake_chat).generate(_phase4_rag_payload())

    assert result["source"] == "fallback"
    assert "thinking_mode" not in captured


def test_server_controlled_course_generation_can_disable_provider_thinking():
    captured: dict[str, object] = {}

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        raise RuntimeError("stop before provider dispatch")

    result = CourseContentAgent(
        llm_chat=fake_chat,
        disable_thinking=True,
    ).generate(_phase4_rag_payload())

    assert result["source"] == "fallback"
    assert captured["thinking_mode"] == "disabled_if_supported"


def test_phase4_rag_course_generation_rejects_broad_content_unit_thinking_change():
    captured: dict[str, object] = {}

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        raise RuntimeError("stop before provider dispatch")

    result = CourseContentAgent(llm_chat=fake_chat).generate(
        _phase4_rag_evidence_payload("phase4.content.summary.01.v1")
    )

    assert result["source"] == "fallback"
    assert "thinking_mode" not in captured


def test_disabled_if_supported_deepseek_payload_only_changes_thinking(monkeypatch):
    payloads: list[dict[str, object]] = []

    async def fake_post(_client, url, *args, **kwargs):
        payloads.append(kwargs["json"])
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": '{"ok":true}'},
                    }
                ],
                "usage": {
                    "prompt_tokens": 10,
                    "completion_tokens": 2,
                    "total_tokens": 12,
                },
            },
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    settings = Settings(
        llm_provider="openai_compatible",
        openai_compatible_base_url="https://api.deepseek.com",
        openai_compatible_model="deepseek-v4-flash",
        openai_compatible_api_key="test-key",
        llm_max_attempts=1,
        llm_timeout_seconds=10,
    )
    messages = [{"role": "user", "content": "return json"}]
    common_kwargs = {
        "messages": messages,
        "temperature": 0.1,
        "max_tokens": 3600,
        "response_format": "json_object",
        "settings": settings,
        "raise_on_error": True,
    }

    asyncio.run(
        llm_service.chat(
            **common_kwargs,
            thinking_mode="provider_default",
        )
    )
    asyncio.run(
        llm_service.chat(
            **common_kwargs,
            thinking_mode="disabled_if_supported",
        )
    )

    assert "thinking" not in payloads[0]
    assert payloads[1]["thinking"] == {"type": "disabled"}
    default_projection = dict(payloads[0])
    disabled_projection = dict(payloads[1])
    disabled_projection.pop("thinking")
    assert hashlib.sha256(_canonical_utf8_bytes(default_projection)).hexdigest() == (
        hashlib.sha256(_canonical_utf8_bytes(disabled_projection)).hexdigest()
    )
    assert payloads[1]["max_tokens"] == 3600
    assert payloads[1]["temperature"] == 0.1
    assert payloads[1]["response_format"] == {"type": "json_object"}
    assert payloads[1]["stream"] is False


def test_disabled_if_supported_unsupported_provider_omits_thinking(monkeypatch):
    captured: dict[str, object] = {}

    async def fake_post(_client, url, *args, **kwargs):
        captured.update(kwargs["json"])
        return httpx.Response(
            200,
            json={
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": '{"ok":true}'},
                    }
                ],
                "usage": {
                    "prompt_tokens": 10,
                    "completion_tokens": 2,
                    "total_tokens": 12,
                },
            },
            request=httpx.Request("POST", url),
        )

    monkeypatch.setattr(httpx.AsyncClient, "post", fake_post)
    settings = Settings(
        llm_provider="openai_compatible",
        openai_compatible_base_url="https://provider.example",
        openai_compatible_model="provider-model",
        openai_compatible_api_key="test-key",
        llm_max_attempts=1,
        llm_timeout_seconds=10,
    )

    asyncio.run(
        llm_service.chat(
            messages=[{"role": "user", "content": "return json"}],
            temperature=0.1,
            max_tokens=3600,
            response_format="json_object",
            settings=settings,
            thinking_mode="disabled_if_supported",
            raise_on_error=True,
        )
    )

    assert "thinking" not in captured
    assert captured["max_tokens"] == 3600
    assert captured["temperature"] == 0.1


def test_phase4_rag_content_fallback_uses_catalog_chapter():
    payload = _phase4_rag_payload()
    expected = build_rule_rag_package("backend_developer").handout.chapters[0]
    result = generate_course_content_by_rules(payload)

    assert result["learner_segment"] == "backend_developer"
    assert result["knowledge_tags"] == expected.knowledge_tags
    assert result["learning_objectives"] == expected.learning_objectives
    assert expected.explanation in " ".join(
        section["explanation"] for section in result["sections"]
    )


def test_phase4_rag_content_prompt_carries_segment_and_scope_boundaries():
    captured: dict[str, object] = {}

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        raise RuntimeError("provider is intentionally not called in this test")

    result = CourseContentAgent(llm_chat=fake_chat).generate(_phase4_rag_payload())
    messages = captured["messages"]
    prompt = messages[0]["content"]

    assert '"learner_segment": "backend_developer"' in messages[1]["content"]
    assert "EduAGent" in prompt
    assert "chunk_id" in prompt
    assert "citation" in prompt
    assert "knowledge_insufficient" in prompt
    assert "PPT" in prompt
    assert "不要开发 RAG" not in prompt
    assert "至少 4 页 slide_outline" not in prompt
    assert result["source"] == "fallback"


def test_phase4_rag_content_final_test_double_request_contains_canonical_grounding():
    captured: dict[str, object] = {}
    payload = _phase4_rag_payload()
    payload["evidence_generation"] = {
        "contract_version": "phase6.runtime-grounding.v1",
        "generation_unit_id": "phase4.content.chapter.01.v1",
        "request_grounding_sha256": "b" * 64,
        "canonical_chunks": [
            {"chunk_id": "knowledge://rag#chunking", "content": "权威切片内容"}
        ],
    }

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        raise RuntimeError("test-double stops after observing the final request")

    CourseContentAgent(llm_chat=fake_chat).generate(payload)

    user_prompt = captured["messages"][1]["content"]
    assert '"generation_unit_id": "phase4.content.chapter.01.v1"' in user_prompt
    assert '"request_grounding_sha256": "' in user_prompt
    assert "权威切片内容" in user_prompt


def test_phase4_rag_content_accepts_strict_fake_llm_contract():
    payload = _phase4_rag_payload()
    response = _phase4_rag_llm_response()

    async def fake_chat(**kwargs):
        return json.dumps(response, ensure_ascii=False)

    result = CourseContentAgent(llm_chat=fake_chat).generate(payload)

    assert result["source"] == "llm"
    assert result["learner_segment"] == "backend_developer"
    assert result["slide_outline"] == []


def test_phase4_rag_prompt_canonical_example_validates_official_schema():
    canonical = _phase4_rag_llm_response()
    validated = RagCourseContentResponse.model_validate(canonical).model_dump()

    assert validated["source"] == "llm"
    assert validated["fallback_used"] is False
    assert validated["slide_outline"] == []
    assert validated["lecture_notes"]["body"]
    assert validated["hands_on_guide"]["steps"]


def test_phase4_rag_contract_hashes_and_ab_fixture_are_explicit():
    from scripts import course_generation_thinking_ab as thinking_ab

    fixture = thinking_ab.load_fixture()
    material = thinking_ab.build_diagnostic_material(fixture)

    assert thinking_ab.prompt_sha256() == (
        "731d330ec1b82b139dab47a866c3ceb43d9305fcc3a749aaddf61d87eaa628be"
    )
    assert thinking_ab.schema_contract_sha256() == (
        "55ab119416f0eb0f02be8b129b95d638607f9baaf082713fc52cabeba7e204fb"
    )
    assert thinking_ab.normalizer_sha256() == (
        "08f6042d6891c0577a848063c518987a54bdd50efa1f3e83fb5c47ae8d156424"
    )
    assert material.knowledge_base_manifest["sha256"] == (
        "ee454de14d8c447c144a439e4f23db1274436b0add491f87e99139063b80961c"
    )


def test_phase4_rag_content_normalizes_safe_aliases_without_inventing_content():
    request = _phase4_rag_request()
    response = _phase4_rag_alias_response()

    result = _parse_content_for_request(json.dumps(response, ensure_ascii=False), request)

    assert result["source"] == "llm"
    assert result["fallback_used"] is False
    assert "title" not in result["sections"][0]
    assert "content" not in result["sections"][0]
    assert result["sections"][0]["section_title"]
    assert result["sections"][0]["explanation"]
    assert "content" not in result["examples"][0]
    assert result["examples"][0]["description"]
    assert all(isinstance(item, str) for item in result["check_questions"])


def _payload_with_scalar_compact_lists(
    *,
    code_length: int = 120,
    scalar_length: int = 12,
) -> dict[str, object]:
    payload = _minimal_phase4_rag_valid_payload()
    payload["examples"][0]["code"] = "x" * code_length
    scalar = _text(scalar_length, "item")
    payload["hands_on_task"]["deliverables"] = scalar
    payload["hands_on_task"]["acceptance_criteria"] = scalar
    payload["hands_on_guide"]["deliverables"] = scalar
    payload["hands_on_guide"]["acceptance_criteria"] = scalar
    return payload


@pytest.mark.parametrize("code_length", [471, 1162])
def test_phase4_rag_historical_ab_shapes_only_leave_code_error(code_length):
    payload = _payload_with_scalar_compact_lists(code_length=code_length)

    with pytest.raises(CourseContentError) as exc_info:
        _parse_content_for_request(
            json.dumps(payload, ensure_ascii=False),
            _phase4_rag_request(),
        )

    message = str(exc_info.value)
    assert "field_path=examples.0.code" in message
    assert "error_type=string_too_long" in message
    assert "field_path=hands_on_task.deliverables" not in message
    assert "field_path=hands_on_task.acceptance_criteria" not in message
    assert "field_path=hands_on_guide.deliverables" not in message
    assert "field_path=hands_on_guide.acceptance_criteria" not in message
    assert len(payload["examples"][0]["code"]) == code_length


def test_phase4_rag_scalar_compact_lists_normalize_to_valid_schema():
    payload = _payload_with_scalar_compact_lists(code_length=120)

    result = _parse_content_for_request(
        json.dumps(payload, ensure_ascii=False),
        _phase4_rag_request(),
    )

    assert result["hands_on_task"]["deliverables"] == ["itemxxxxxxxx"]
    assert result["hands_on_task"]["acceptance_criteria"] == ["itemxxxxxxxx"]
    assert result["hands_on_guide"]["deliverables"] == ["itemxxxxxxxx"]
    assert result["hands_on_guide"]["acceptance_criteria"] == ["itemxxxxxxxx"]
    assert RagCourseContentResponse.model_validate(result)


def test_phase4_rag_native_singleton_lists_are_not_wrapped_again():
    payload = _minimal_phase4_rag_valid_payload()

    result = _parse_content_for_request(
        json.dumps(payload, ensure_ascii=False),
        _phase4_rag_request(),
    )

    assert result["hands_on_task"]["deliverables"] == ["交付物"]
    assert result["hands_on_task"]["acceptance_criteria"] == ["验收标准"]
    assert result["hands_on_guide"]["deliverables"] == ["交付物"]
    assert result["hands_on_guide"]["acceptance_criteria"] == ["验收标准"]


@pytest.mark.parametrize(
    ("value", "expected_error"),
    [
        ({"text": "交付物"}, "list_type"),
        ("", "list_type"),
        (
            _text(PHASE4_RAG_TEXT_BUDGETS["short_list_item_chars"] + 1, "too-long"),
            "list_type",
        ),
        (123, "list_type"),
        (True, "list_type"),
        (["一", "二"], "too_long"),
        ([2], "string_type"),
    ],
)
def test_phase4_rag_singleton_list_alias_rejects_unsafe_shapes(
    value,
    expected_error,
):
    payload = _minimal_phase4_rag_valid_payload()
    payload["hands_on_task"]["deliverables"] = value

    with pytest.raises(CourseContentError) as exc_info:
        _parse_content_for_request(
            json.dumps(payload, ensure_ascii=False),
            _phase4_rag_request(),
        )

    message = str(exc_info.value)
    assert "field_path=hands_on_task.deliverables" in message
    assert f"error_type={expected_error}" in message


def test_phase4_rag_does_not_scalar_normalize_non_whitelisted_lists():
    payload = _minimal_phase4_rag_valid_payload()
    payload["learning_objectives"] = "目标一"

    with pytest.raises(CourseContentError) as exc_info:
        _parse_content_for_request(
            json.dumps(payload, ensure_ascii=False),
            _phase4_rag_request(),
        )

    assert "field_path=learning_objectives" in str(exc_info.value)
    assert "error_type=list_type" in str(exc_info.value)


def test_phase4_rag_content_does_not_invent_missing_expected_result():
    request = _phase4_rag_request()
    response = _phase4_rag_alias_response()
    response["case_study"].pop("expected_result")

    with pytest.raises(CourseContentError) as exc_info:
        _parse_content_for_request(json.dumps(response, ensure_ascii=False), request)

    assert "field_path=case_study.expected_result" in str(exc_info.value)
    assert "error_type=missing" in str(exc_info.value)


@pytest.mark.parametrize(
    ("field", "value", "expected_path"),
    [
        ("lecture_notes", "plain notes", "field_path=lecture_notes"),
        ("slide_outline", {"title": "bad"}, "field_path=slide_outline"),
        ("hands_on_guide", "plain guide", "field_path=hands_on_guide"),
    ],
)
def test_phase4_rag_content_reports_bad_courseware_shapes(field, value, expected_path):
    request = _phase4_rag_request()
    response = _phase4_rag_alias_response()
    response[field] = value

    with pytest.raises(CourseContentError) as exc_info:
        _parse_content_for_request(json.dumps(response, ensure_ascii=False), request)

    assert expected_path in str(exc_info.value)


def test_phase4_rag_content_does_not_swallow_meaningful_guide_extra_fields():
    request = _phase4_rag_request()
    response = _phase4_rag_alias_response()
    response["hands_on_guide"]["expected_output"] = "A working RAG demo"
    response["hands_on_guide"]["prerequisites"] = ["Python environment"]

    with pytest.raises(CourseContentError) as exc_info:
        _parse_content_for_request(json.dumps(response, ensure_ascii=False), request)

    message = str(exc_info.value)
    assert "error_count=2" in message
    assert "field_path=hands_on_guide.<extra>" in message
    assert "error_type=extra_forbidden" in message


def test_phase4_rag_repair_prompt_uses_field_path_errors_and_single_grounding_block():
    payload = _phase4_rag_evidence_payload()
    payload["evidence_generation"]["canonical_chunks"] = [
        {"chunk_id": "knowledge://rag#one", "content": "FULL_GROUNDING_CANARY"}
    ]
    bad_response = _phase4_rag_alias_response()
    bad_response["case_study"].pop("expected_result")
    bad_response["evidence_generation"] = {
        "canonical_chunks": [
            {"chunk_id": "knowledge://rag#bad", "content": "OUTPUT_GROUNDING_CANARY"}
        ]
    }
    repaired_response = _phase4_rag_llm_response()
    responses = iter([bad_response, repaired_response])
    calls: list[dict[str, object]] = []

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        return json.dumps(next(responses), ensure_ascii=False)

    result = CourseContentAgent(llm_chat=fake_chat).generate(payload)
    repair_prompt = calls[1]["messages"][1]["content"]

    assert result["source"] == "llm"
    assert calls[0]["thinking_mode"] == "disabled_if_supported"
    assert calls[1]["thinking_mode"] == "disabled_if_supported"
    assert "field_path=case_study.expected_result" in repair_prompt
    assert "expected_type=string" in repair_prompt
    assert "Only modify the listed failed fields" in repair_prompt
    assert "summary must be one short paragraph" in repair_prompt
    assert "lecture_notes.examples must be a JSON array containing exactly one" in repair_prompt
    assert "complete_canonical_invalid_json=" in repair_prompt
    assert '"generation_unit_id": "phase4.content.chapter.01.v1"' in repair_prompt
    assert "Canonical request JSON (contains exactly one evidence_generation block)" in (
        repair_prompt
    )
    assert "Repair instruction block" in repair_prompt
    assert "Safe request summary without grounding" in repair_prompt
    assert repair_prompt.count('"evidence_generation"') == 1
    assert "canonical_chunks" in repair_prompt
    assert "FULL_GROUNDING_CANARY" in repair_prompt
    assert "OUTPUT_GROUNDING_CANARY" not in repair_prompt


def test_phase4_rag_run06_repair_prompt_includes_safe_lengths_and_types():
    payload = _phase4_rag_evidence_payload()
    bad_response = _run06_like_schema_error_payload()
    repaired_response = _minimal_phase4_rag_valid_payload()
    responses = iter([bad_response, repaired_response])
    calls: list[dict[str, object]] = []

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        return json.dumps(next(responses), ensure_ascii=False)

    result = CourseContentAgent(llm_chat=fake_chat).generate(payload)
    repair_prompt = calls[1]["messages"][1]["content"]

    assert result["source"] == "llm"
    assert "field_path=summary" in repair_prompt
    assert "error_type=string_too_long" in repair_prompt
    assert "observed_length=177" in repair_prompt
    assert "max_length=160" in repair_prompt
    assert "String length repair instructions" in repair_prompt
    assert "summary must be <= 160 chars; current=177; target<=110" in repair_prompt
    assert "Rewrite summary as one concise sentence" in repair_prompt
    assert "The target length is binding" in repair_prompt
    assert "do not copy the original over-budget wording verbatim" in repair_prompt
    assert "field_path=lecture_notes.examples.0" in repair_prompt
    assert "error_type=string_type" in repair_prompt
    assert "expected_type=string" in repair_prompt
    assert "actual_type=object" in repair_prompt
    assert "Only modify the listed failed fields" in repair_prompt
    assert "lecture_notes.examples must be a JSON array containing exactly one" in repair_prompt


def test_phase4_rag_run17_repair_compacts_residual_string_overruns(monkeypatch):
    payload = _phase4_rag_evidence_payload("phase4.content.chapter.05.v1")
    repaired_response = _minimal_phase4_rag_valid_payload()
    repaired_response["sections"][2]["usage_scenario"] = _text(164, "scenario")
    repaired_response["summary"] = _text(171, "summary")
    responses = iter([_run06_like_schema_error_payload(), repaired_response])
    calls: list[dict[str, object]] = []
    traces: list[dict[str, object]] = []
    dispatch_ids: list[str] = []
    budget = GenerationBudget(
        max_provider_requests=37,
        max_runtime_seconds=300,
        max_model_repairs=6,
    )

    monkeypatch.setattr(
        course_content_agent_module,
        "get_settings",
        lambda: SimpleNamespace(llm_max_tokens=4096, llm_temperature=0.1),
    )

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        _record_fake_provider_dispatch(dispatch_ids)
        text = json.dumps(next(responses), ensure_ascii=False)
        llm_service._record_llm_trace(
            provider="openai_compatible",
            model="deepseek-v4-flash",
            attempt_count=1,
            retry_count=0,
            started_at=datetime.now(UTC),
            status_code=200,
            finish_reason="stop",
            partial_output=False,
            output_complete=True,
            error_code=None,
            content=text,
        )
        return text

    trace_token = llm_service.activate_llm_trace_collection(traces)
    budget_token = activate_generation_budget(budget)
    scope_token = activate_provider_dispatch_scope(_course_generation_scope())
    try:
        result = CourseContentAgent(llm_chat=fake_chat).generate(payload)
    finally:
        reset_provider_dispatch_scope(scope_token)
        reset_generation_budget(budget_token)
        llm_service.reset_llm_trace_collection(trace_token)

    assert result["source"] == "llm"
    assert len(result["sections"][2]["usage_scenario"]) == 160
    assert len(result["summary"]) == 160
    assert len(calls) == 2
    assert budget.provider_request_count == 2
    assert budget.model_repair_count == 1

    initial_metadata = traces[0]["structured_output_metadata"]
    assert initial_metadata["validation_status"] == "failed"
    assert initial_metadata["normalizer_transformations"] == []
    assert initial_metadata["repair_requested"] is True

    repair_metadata = traces[1]["structured_output_metadata"]
    assert repair_metadata["validation_status"] == "passed"
    assert repair_metadata["repair_response_valid"] is True
    assert repair_metadata["repair_applied"] is True
    assert repair_metadata["repair_error_delta"]["persisted"] == []
    assert repair_metadata["normalizer_transformations"] == [
        "length_compacted:sections.2.usage_scenario:164->160",
        "length_compacted:summary:171->160",
    ]


def test_phase4_rag_run22_repair_compacts_residual_explanation_overrun(
    monkeypatch,
):
    payload = _phase4_rag_evidence_payload("phase4.content.chapter.04.v1")
    primary_invalid = _minimal_phase4_rag_valid_payload()
    primary_invalid["intro"] = _text(211, "intro")
    primary_invalid["sections"][0]["explanation"] = _text(327, "explanation")
    primary_invalid["sections"][0]["why_it_matters"] = _text(153, "why")
    primary_invalid["case_study"]["steps"][2] = _text(108, "case")
    primary_invalid["hands_on_task"]["acceptance_criteria"][0] = _text(
        91,
        "criteria",
    )
    primary_invalid["summary"] = _text(218, "summary")

    repair_residual = _minimal_phase4_rag_valid_payload()
    repair_residual["sections"][0]["explanation"] = _text(314, "explanation")
    responses = iter([primary_invalid, repair_residual])
    calls: list[dict[str, object]] = []
    traces: list[dict[str, object]] = []
    dispatch_ids: list[str] = []
    budget = GenerationBudget(
        max_provider_requests=37,
        max_runtime_seconds=300,
        max_model_repairs=6,
    )

    monkeypatch.setattr(
        course_content_agent_module,
        "get_settings",
        lambda: SimpleNamespace(llm_max_tokens=4096, llm_temperature=0.1),
    )

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        _record_fake_provider_dispatch(dispatch_ids)
        text = json.dumps(next(responses), ensure_ascii=False)
        llm_service._record_llm_trace(
            provider="openai_compatible",
            model="deepseek-v4-flash",
            attempt_count=1,
            retry_count=0,
            started_at=datetime.now(UTC),
            status_code=200,
            finish_reason="stop",
            partial_output=False,
            output_complete=True,
            error_code=None,
            content=text,
        )
        return text

    trace_token = llm_service.activate_llm_trace_collection(traces)
    budget_token = activate_generation_budget(budget)
    scope_token = activate_provider_dispatch_scope(
        _course_generation_scope("phase4.content.chapter.04.v1")
    )
    try:
        result = CourseContentAgent(llm_chat=fake_chat).generate(payload)
    finally:
        reset_provider_dispatch_scope(scope_token)
        reset_generation_budget(budget_token)
        llm_service.reset_llm_trace_collection(trace_token)

    assert result["source"] == "llm"
    assert len(result["sections"][0]["explanation"]) == 260
    assert len(calls) == 2
    assert budget.provider_request_count == 2
    assert budget.model_repair_count == 1

    initial_metadata = traces[0]["structured_output_metadata"]
    assert initial_metadata["validation_status"] == "failed"
    assert set(initial_metadata["validation_field_paths"]) == {
        "intro",
        "sections.0.explanation",
        "sections.0.why_it_matters",
        "case_study.steps.2",
        "hands_on_task.acceptance_criteria.0",
        "summary",
    }
    assert initial_metadata["repair_requested"] is True

    repair_metadata = traces[1]["structured_output_metadata"]
    assert repair_metadata["validation_status"] == "passed"
    assert repair_metadata["repair_response_valid"] is True
    assert repair_metadata["repair_applied"] is True
    assert repair_metadata["repair_error_delta"]["persisted"] == []
    assert repair_metadata["normalizer_transformations"] == [
        "length_compacted:sections.0.explanation:314->260",
    ]


def test_phase4_rag_run37_repair_compacts_larger_residual_explanation_overrun():
    payload = _minimal_phase4_rag_valid_payload()
    payload["sections"][0]["explanation"] = _text(356, "explanation")

    parsed = _parse_content_for_request(
        json.dumps(payload, ensure_ascii=False),
        _phase4_rag_request(),
        allow_string_compaction=True,
        repair_string_compaction=True,
    )

    assert len(parsed["sections"][0]["explanation"]) == 260


def test_phase4_rag_repair_compaction_keeps_large_overruns_fail_closed():
    payload = _minimal_phase4_rag_valid_payload()
    payload["summary"] = _text(
        PHASE4_RAG_TEXT_BUDGETS["summary_chars"] + 41,
        "summary",
    )

    with pytest.raises(CourseContentError) as exc_info:
        _parse_content_for_request(
            json.dumps(payload, ensure_ascii=False),
            _phase4_rag_request(),
            allow_string_compaction=True,
        )

    metadata = getattr(exc_info.value, "validation_metadata")
    assert metadata["validation_status"] == "failed"
    assert metadata["validation_error_count"] == 1
    assert metadata["validation_field_paths"] == ["summary"]
    assert metadata["normalizer_transformations"] == []


def test_phase4_rag_primary_compaction_keeps_large_explanation_overrun_fail_closed():
    payload = _minimal_phase4_rag_valid_payload()
    payload["sections"][0]["explanation"] = _text(314, "explanation")

    with pytest.raises(CourseContentError) as exc_info:
        _parse_content_for_request(
            json.dumps(payload, ensure_ascii=False),
            _phase4_rag_request(),
            allow_string_compaction=True,
        )

    metadata = getattr(exc_info.value, "validation_metadata")
    assert metadata["validation_status"] == "failed"
    assert metadata["validation_error_count"] == 1
    assert metadata["validation_field_paths"] == ["sections.0.explanation"]
    assert metadata["normalizer_transformations"] == []


def test_phase4_rag_run09_length_repair_prompt_includes_field_targets():
    payload = _phase4_rag_evidence_payload("phase4.content.chapter.03.v1")
    bad_response = _minimal_phase4_rag_valid_payload()
    intro_canary = "COPY_INTRO_CANARY_"
    why_canary = "COPY_WHY_CANARY_"
    explanation_canary = "COPY_EXPLANATION_CANARY_"
    summary_canary = "COPY_SUMMARY_CANARY_"
    misunderstanding_canary = "COPY_MISUNDERSTANDING_CANARY_"
    body_canary = "COPY_BODY_CANARY_"
    bad_response["intro"] = intro_canary + _text(229 - len(intro_canary), "intro")
    bad_response["sections"][0]["why_it_matters"] = why_canary + _text(
        172 - len(why_canary),
        "why",
    )
    bad_response["sections"][1]["explanation"] = explanation_canary + _text(
        264 - len(explanation_canary),
        "explanation",
    )
    bad_response["summary"] = summary_canary + _text(
        221 - len(summary_canary),
        "summary",
    )
    bad_response["common_misunderstandings"][1] = (
        misunderstanding_canary
        + _text(94 - len(misunderstanding_canary), "mistake")
    )
    bad_response["lecture_notes"]["body"] = body_canary + _text(
        510 - len(body_canary),
        "body",
    )
    responses = iter([bad_response, _minimal_phase4_rag_valid_payload()])
    calls: list[dict[str, object]] = []

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        return json.dumps(next(responses), ensure_ascii=False)

    result = CourseContentAgent(llm_chat=fake_chat).generate(payload)
    repair_prompt = calls[1]["messages"][1]["content"]

    assert result["source"] == "llm"
    assert "String length repair instructions" in repair_prompt
    assert "intro must be <= 180 chars; current=229; target<=150" in repair_prompt
    assert (
        "sections.0.why_it_matters must be <= 140 chars; current=172; "
        "target<=120"
    ) in repair_prompt
    assert (
        "sections.1.explanation must be <= 260 chars; current=264; target<=220"
    ) in repair_prompt
    assert "Rewrite this explanation as 1-2 concise sentences" in repair_prompt
    assert "summary must be <= 160 chars; current=221; target<=110" in repair_prompt
    assert "Rewrite summary as one concise sentence" in repair_prompt
    assert "count characters before returning" in repair_prompt
    assert (
        "common_misunderstandings.1 must be <= 90 chars; current=94; target<=81"
    ) in repair_prompt
    assert (
        "lecture_notes.body must be <= 360 chars; current=510; target<=320"
    ) in repair_prompt
    assert "do not copy the original over-budget wording verbatim" in repair_prompt
    assert "redacted over-budget value" in repair_prompt
    for canary in (
        intro_canary,
        why_canary,
        explanation_canary,
        summary_canary,
        misunderstanding_canary,
        body_canary,
    ):
        assert canary not in repair_prompt
    marker = "Invalid JSON summary: complete_canonical_invalid_json="
    invalid_summary = json.loads(
        repair_prompt.split(marker, 1)[1].split(
            "\nSafe request summary without grounding:",
            1,
        )[0]
    )
    assert invalid_summary["intro"] is None
    assert invalid_summary["sections"][0]["why_it_matters"] is None
    assert invalid_summary["sections"][1]["explanation"] is None
    assert invalid_summary["summary"] is None
    assert invalid_summary["common_misunderstandings"][1] is None
    assert invalid_summary["lecture_notes"]["body"] is None
    assert result["lecture_notes"]["body"]


def test_phase4_rag_run10_code_length_repair_prompt_includes_code_target():
    payload = _phase4_rag_evidence_payload("phase4.content.chapter.01.v1")
    bad_response = _minimal_phase4_rag_valid_payload()
    bad_response["examples"][0]["example_type"] = "code"
    bad_response["examples"][0]["code"] = "COPY_CODE_CANARY_" + _text(360, "code")
    responses = iter([bad_response, _minimal_phase4_rag_valid_payload()])
    calls: list[dict[str, object]] = []

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        return json.dumps(next(responses), ensure_ascii=False)

    result = CourseContentAgent(llm_chat=fake_chat).generate(payload)
    repair_prompt = calls[1]["messages"][1]["content"]

    assert result["source"] == "llm"
    assert "String length repair instructions" in repair_prompt
    assert "examples.0.code must be <= 300 chars; current=377; target<=240" in (
        repair_prompt
    )
    assert "Default safe repair: set examples.0.code to null" in repair_prompt
    assert 'set examples.0.example_type to "case"' in repair_prompt
    assert "Keep code only if you can count and guarantee" in repair_prompt
    assert "one compact code or pseudocode snippet" in repair_prompt
    assert "prefer 2-4 short lines" in repair_prompt
    assert "full app bootstrap" in repair_prompt
    assert "Markdown fences" in repair_prompt
    assert "COPY_CODE_CANARY" not in repair_prompt
    marker = "Invalid JSON summary: complete_canonical_invalid_json="
    invalid_summary = json.loads(
        repair_prompt.split(marker, 1)[1].split(
            "\nSafe request summary without grounding:",
            1,
        )[0]
    )
    assert invalid_summary["examples"][0]["code"] is None
    assert invalid_summary["examples"][0]["example_type"] == "case"
    assert "shorter complete sentence" not in repair_prompt


def test_phase4_rag_run07_repair_prompt_includes_list_count_instructions():
    payload = _phase4_rag_evidence_payload("phase4.content.chapter.06.v1")
    responses = iter(
        [
            _run07_like_step_count_error_payload(),
            _minimal_phase4_rag_valid_payload(),
        ]
    )
    calls: list[dict[str, object]] = []

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        return json.dumps(next(responses), ensure_ascii=False)

    result = CourseContentAgent(llm_chat=fake_chat).generate(payload)
    repair_prompt = calls[1]["messages"][1]["content"]

    assert result["source"] == "llm"
    assert "field_path=examples.0.steps" in repair_prompt
    assert "error_type=too_long" in repair_prompt
    assert "expected_type=list" in repair_prompt
    assert "observed_count=5" in repair_prompt
    assert "min_count=3" in repair_prompt
    assert "max_count=3" in repair_prompt
    assert "examples.0.steps必须恰好3项，当前为5项。" in repair_prompt
    assert "case_study.steps必须恰好3项，当前为4项。" in repair_prompt
    assert "reorganize that failing list to exactly max_count complete items" in (
        repair_prompt
    )
    assert result["examples"][0]["steps"] == ["步骤一", "步骤二", "步骤三"]
    assert result["case_study"]["steps"] == ["步骤一", "步骤二", "步骤三"]


def test_phase4_rag_current_formal_repair_behavior_records_validation_metadata(
    monkeypatch,
):
    payload = _phase4_rag_evidence_payload()
    payload["evidence_generation"]["canonical_chunks"] = [
        {"chunk_id": "knowledge://rag#one", "content": "grounded identity"}
    ]
    responses = iter(
        [
            _run05_like_schema_error_payload(),
            _minimal_phase4_rag_valid_payload(),
        ]
    )
    calls: list[dict[str, object]] = []
    traces: list[dict[str, object]] = []
    dispatch_ids: list[str] = []
    budget = GenerationBudget(
        max_provider_requests=37,
        max_runtime_seconds=300,
        max_model_repairs=6,
    )

    monkeypatch.setattr(
        course_content_agent_module,
        "get_settings",
        lambda: SimpleNamespace(llm_max_tokens=4096, llm_temperature=0.1),
    )

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        _record_fake_provider_dispatch(dispatch_ids)
        text = json.dumps(next(responses), ensure_ascii=False)
        llm_service._record_llm_trace(
            provider="openai_compatible",
            model="deepseek-v4-flash",
            attempt_count=1,
            retry_count=0,
            started_at=datetime.now(UTC),
            status_code=200,
            finish_reason="stop",
            partial_output=False,
            output_complete=True,
            error_code=None,
            content=text,
        )
        return text

    trace_token = llm_service.activate_llm_trace_collection(traces)
    budget_token = activate_generation_budget(budget)
    scope_token = activate_provider_dispatch_scope(_course_generation_scope())
    try:
        result = CourseContentAgent(llm_chat=fake_chat).generate(payload)
    finally:
        reset_provider_dispatch_scope(scope_token)
        reset_generation_budget(budget_token)
        llm_service.reset_llm_trace_collection(trace_token)

    assert result["source"] == "llm"
    assert len(calls) == 2
    assert calls[0]["thinking_mode"] == "disabled_if_supported"
    assert calls[1]["thinking_mode"] == "disabled_if_supported"
    assert calls[0]["max_tokens"] == 3600
    assert calls[1]["max_tokens"] == 3600
    assert calls[0]["temperature"] == 0.1
    assert calls[1]["temperature"] == 0
    assert len(dispatch_ids) == 2
    assert budget.provider_request_count == 2
    assert budget.model_repair_count == 1
    assert traces[0]["repair_count"] == 0
    assert traces[1]["repair_count"] == 1
    assert traces[0]["retry_count"] == 0
    assert traces[1]["retry_count"] == 0

    initial_metadata = traces[0]["structured_output_metadata"]
    assert initial_metadata["validation_status"] == "failed"
    assert initial_metadata["validation_error_count"] == 6
    assert initial_metadata["validation_field_paths"] == _run05_expected_field_paths()
    assert initial_metadata["repair_eligible"] is True
    assert initial_metadata["repair_requested"] is True
    assert initial_metadata["repair_invoked"] is False
    assert initial_metadata["repair_decision_reason"] == "requested"
    assert initial_metadata["normalizer_transformations"] == []

    repair_metadata = traces[1]["structured_output_metadata"]
    assert repair_metadata["validation_status"] == "passed"
    assert repair_metadata["repair_eligible"] is False
    assert repair_metadata["repair_requested"] is True
    assert repair_metadata["repair_budget_authorized"] is True
    assert repair_metadata["repair_dispatch_attempted"] is True
    assert repair_metadata["repair_dispatch_observed"] is True
    assert repair_metadata["repair_response_received"] is True
    assert repair_metadata["repair_response_valid"] is True
    assert repair_metadata["repair_applied"] is True
    assert repair_metadata["repair_invoked"] is True
    assert repair_metadata["repair_decision_reason"] == "repair_applied"
    assert repair_metadata["repair_error_delta"] == {
        "fixed": _run05_expected_field_paths(),
        "persisted": [],
        "introduced": [],
    }


def test_phase4_rag_valid_primary_does_not_request_repair(monkeypatch):
    payload = _phase4_rag_evidence_payload()
    response = _minimal_phase4_rag_valid_payload()
    calls: list[dict[str, object]] = []
    traces: list[dict[str, object]] = []
    dispatch_ids: list[str] = []
    budget = GenerationBudget(
        max_provider_requests=37,
        max_runtime_seconds=300,
        max_model_repairs=6,
    )

    monkeypatch.setattr(
        course_content_agent_module,
        "get_settings",
        lambda: SimpleNamespace(llm_max_tokens=4096, llm_temperature=0.1),
    )

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        _record_fake_provider_dispatch(dispatch_ids)
        text = json.dumps(response, ensure_ascii=False)
        llm_service._record_llm_trace(
            provider="openai_compatible",
            model="deepseek-v4-flash",
            attempt_count=1,
            retry_count=0,
            started_at=datetime.now(UTC),
            status_code=200,
            finish_reason="stop",
            partial_output=False,
            output_complete=True,
            error_code=None,
            content=text,
        )
        return text

    trace_token = llm_service.activate_llm_trace_collection(traces)
    budget_token = activate_generation_budget(budget)
    scope_token = activate_provider_dispatch_scope(_course_generation_scope())
    try:
        result = CourseContentAgent(llm_chat=fake_chat).generate(payload)
    finally:
        reset_provider_dispatch_scope(scope_token)
        reset_generation_budget(budget_token)
        llm_service.reset_llm_trace_collection(trace_token)

    assert result["source"] == "llm"
    assert len(calls) == 1
    assert budget.provider_request_count == 1
    assert budget.model_repair_count == 0
    metadata = traces[0]["structured_output_metadata"]
    assert metadata["validation_status"] == "passed"
    assert metadata["repair_eligible"] is False
    assert metadata["repair_requested"] is False
    assert metadata["repair_invoked"] is False
    assert metadata["repair_decision_reason"] == "not_needed"


def test_phase4_rag_primary_residual_length_compaction_avoids_repair(monkeypatch):
    payload = _phase4_rag_evidence_payload("phase4.content.chapter.08.v1")
    response = _minimal_phase4_rag_valid_payload()
    response["sections"][0]["explanation"] = _text(
        PHASE4_RAG_TEXT_BUDGETS["section_explanation_chars"] + 16,
        "explanation",
    )
    response["sections"][0]["why_it_matters"] = _text(147, "why")
    response["sections"][1]["usage_scenario"] = _text(
        PHASE4_RAG_TEXT_BUDGETS["scenario_or_example_chars"] + 3,
        "scenario",
    )
    response["summary"] = _text(
        PHASE4_RAG_TEXT_BUDGETS["summary_chars"] + 27,
        "summary",
    )
    calls: list[dict[str, object]] = []
    traces: list[dict[str, object]] = []
    dispatch_ids: list[str] = []
    budget = GenerationBudget(
        max_provider_requests=37,
        max_runtime_seconds=300,
        max_model_repairs=6,
    )

    monkeypatch.setattr(
        course_content_agent_module,
        "get_settings",
        lambda: SimpleNamespace(llm_max_tokens=4096, llm_temperature=0.1),
    )

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        _record_fake_provider_dispatch(dispatch_ids)
        text = json.dumps(response, ensure_ascii=False)
        llm_service._record_llm_trace(
            provider="openai_compatible",
            model="deepseek-v4-flash",
            attempt_count=1,
            retry_count=0,
            started_at=datetime.now(UTC),
            status_code=200,
            finish_reason="stop",
            partial_output=False,
            output_complete=True,
            error_code=None,
            content=text,
        )
        return text

    trace_token = llm_service.activate_llm_trace_collection(traces)
    budget_token = activate_generation_budget(budget)
    scope_token = activate_provider_dispatch_scope(_course_generation_scope())
    try:
        result = CourseContentAgent(llm_chat=fake_chat).generate(payload)
    finally:
        reset_provider_dispatch_scope(scope_token)
        reset_generation_budget(budget_token)
        llm_service.reset_llm_trace_collection(trace_token)

    assert result["source"] == "llm"
    assert len(calls) == 1
    assert budget.provider_request_count == 1
    assert budget.model_repair_count == 0
    assert len(result["sections"][0]["explanation"]) == 260
    assert len(result["sections"][0]["why_it_matters"]) == 140
    assert len(result["sections"][1]["usage_scenario"]) == 160
    assert len(result["summary"]) == 160

    metadata = traces[0]["structured_output_metadata"]
    assert metadata["validation_status"] == "passed"
    assert metadata["repair_requested"] is False
    assert metadata["normalizer_transformations"] == [
        "length_compacted:sections.0.explanation:276->260",
        "length_compacted:sections.0.why_it_matters:147->140",
        "length_compacted:sections.1.usage_scenario:163->160",
        "length_compacted:summary:187->160",
    ]


def test_competition_primary_observed_summary_overrun_compacts_without_repair(
    monkeypatch,
):
    """Preserve the frozen default path while accepting the observed demo prose."""

    payload = _phase4_rag_evidence_payload("phase4.content.chapter.01.v1")
    response = _minimal_phase4_rag_valid_payload()
    response["intro"] = _text(186, "intro")
    response["summary"] = _text(215, "summary")
    response["lecture_notes"]["body"] = _text(375, "body")
    calls: list[dict[str, object]] = []
    traces: list[dict[str, object]] = []
    dispatch_ids: list[str] = []
    budget = GenerationBudget(
        max_provider_requests=20,
        max_runtime_seconds=300,
        max_model_repairs=0,
    )

    monkeypatch.setattr(
        course_content_agent_module,
        "get_settings",
        lambda: SimpleNamespace(llm_max_tokens=4096, llm_temperature=0.1),
    )

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        _record_fake_provider_dispatch(dispatch_ids)
        text = json.dumps(response, ensure_ascii=False)
        llm_service._record_llm_trace(
            provider="openai_compatible",
            model="deepseek-v4-flash",
            attempt_count=1,
            retry_count=0,
            started_at=datetime.now(UTC),
            status_code=200,
            finish_reason="stop",
            partial_output=False,
            output_complete=True,
            error_code=None,
            content=text,
        )
        return text

    trace_token = llm_service.activate_llm_trace_collection(traces)
    budget_token = activate_generation_budget(budget)
    scope_token = activate_provider_dispatch_scope(_course_generation_scope())
    try:
        result = CourseContentAgent(
            llm_chat=fake_chat,
            competition_mode=True,
        ).generate(payload)
    finally:
        reset_provider_dispatch_scope(scope_token)
        reset_generation_budget(budget_token)
        llm_service.reset_llm_trace_collection(trace_token)

    assert result["source"] == "llm"
    assert result["fallback_used"] is False
    assert len(calls) == 1
    assert budget.provider_request_count == 1
    assert budget.model_repair_count == 0
    assert len(result["intro"]) == 180
    assert len(result["summary"]) == 160
    assert len(result["lecture_notes"]["body"]) == 360
    metadata = traces[0]["structured_output_metadata"]
    assert metadata["validation_status"] == "passed"
    assert metadata["repair_requested"] is False
    assert metadata["normalizer_transformations"] == [
        "length_compacted:intro:186->180",
        "length_compacted:summary:215->160",
        "length_compacted:lecture_notes.body:375->360",
    ]


def test_competition_primary_summary_overrun_above_sixty_stays_fail_closed(
    monkeypatch,
):
    payload = _phase4_rag_evidence_payload("phase4.content.chapter.01.v1")
    response = _minimal_phase4_rag_valid_payload()
    response["summary"] = _text(221, "summary")
    calls: list[dict[str, object]] = []
    dispatch_ids: list[str] = []
    budget = GenerationBudget(
        max_provider_requests=20,
        max_runtime_seconds=300,
        max_model_repairs=0,
    )

    monkeypatch.setattr(
        course_content_agent_module,
        "get_settings",
        lambda: SimpleNamespace(llm_max_tokens=4096, llm_temperature=0.1),
    )

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        _record_fake_provider_dispatch(dispatch_ids)
        return json.dumps(response, ensure_ascii=False)

    budget_token = activate_generation_budget(budget)
    scope_token = activate_provider_dispatch_scope(_course_generation_scope())
    try:
        result = CourseContentAgent(
            llm_chat=fake_chat,
            competition_mode=True,
        ).generate(payload)
    finally:
        reset_provider_dispatch_scope(scope_token)
        reset_generation_budget(budget_token)

    assert len(calls) == 1
    assert budget.provider_request_count == 1
    assert budget.model_repair_count == 0
    assert result["source"] == "fallback"
    assert result["fallback_used"] is True
    assert result["fallback_reason"] == "llm_empty_response"


def test_phase4_rag_run31_primary_common_misunderstanding_objects_and_notes_overrun_pass_without_repair(
    monkeypatch,
):
    payload = _phase4_rag_evidence_payload("phase4.content.chapter.08.v1")
    response = _minimal_phase4_rag_valid_payload()
    response["sections"][0]["why_it_matters"] = _text(157, "why")
    response["summary"] = _text(193, "summary")
    response["lecture_notes"]["body"] = _text(525, "body")
    response["common_misunderstandings"] = [
        {"misunderstanding": "把召回结果当成最终答案"},
        {"title": "忽略引用来源"},
    ]
    calls: list[dict[str, object]] = []
    traces: list[dict[str, object]] = []
    dispatch_ids: list[str] = []
    budget = GenerationBudget(
        max_provider_requests=37,
        max_runtime_seconds=300,
        max_model_repairs=6,
    )
    for _ in range(6):
        budget.before_model_repair()

    monkeypatch.setattr(
        course_content_agent_module,
        "get_settings",
        lambda: SimpleNamespace(llm_max_tokens=4096, llm_temperature=0.1),
    )

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        _record_fake_provider_dispatch(dispatch_ids)
        text = json.dumps(response, ensure_ascii=False)
        llm_service._record_llm_trace(
            provider="openai_compatible",
            model="deepseek-v4-flash",
            attempt_count=1,
            retry_count=0,
            started_at=datetime.now(UTC),
            status_code=200,
            finish_reason="stop",
            partial_output=False,
            output_complete=True,
            error_code=None,
            content=text,
        )
        return text

    trace_token = llm_service.activate_llm_trace_collection(traces)
    budget_token = activate_generation_budget(budget)
    scope_token = activate_provider_dispatch_scope(_course_generation_scope())
    try:
        result = CourseContentAgent(llm_chat=fake_chat).generate(payload)
    finally:
        reset_provider_dispatch_scope(scope_token)
        reset_generation_budget(budget_token)
        llm_service.reset_llm_trace_collection(trace_token)

    assert result["source"] == "llm"
    assert len(calls) == 1
    assert budget.provider_request_count == 1
    assert budget.model_repair_count == 6
    assert result["common_misunderstandings"] == [
        "把召回结果当成最终答案",
        "忽略引用来源",
    ]
    assert len(result["sections"][0]["why_it_matters"]) == 140
    assert len(result["summary"]) == 160
    assert len(result["lecture_notes"]["body"]) == 360

    metadata = traces[0]["structured_output_metadata"]
    assert metadata["validation_status"] == "passed"
    assert metadata["repair_requested"] is False
    assert metadata["repair_invoked"] is False
    assert metadata["normalizer_transformations"] == [
        "object_text_extracted:common_misunderstandings.0:misunderstanding",
        "object_text_extracted:common_misunderstandings.1:title",
        "length_compacted:sections.0.why_it_matters:157->140",
        "length_compacted:summary:193->160",
        "length_compacted:lecture_notes.body:525->360",
    ]
    serialized = json.dumps(metadata, ensure_ascii=False, sort_keys=True)
    assert "把召回结果当成最终答案" not in serialized
    assert "忽略引用来源" not in serialized
    assert "body" * 20 not in serialized


def test_phase4_rag_primary_large_overrun_still_uses_repair(monkeypatch):
    payload = _phase4_rag_evidence_payload("phase4.content.chapter.08.v1")
    bad_response = _minimal_phase4_rag_valid_payload()
    bad_response["summary"] = _text(
        PHASE4_RAG_TEXT_BUDGETS["summary_chars"] + 41,
        "summary",
    )
    responses = iter([bad_response, _minimal_phase4_rag_valid_payload()])
    calls: list[dict[str, object]] = []
    traces: list[dict[str, object]] = []
    dispatch_ids: list[str] = []
    budget = GenerationBudget(
        max_provider_requests=37,
        max_runtime_seconds=300,
        max_model_repairs=6,
    )

    monkeypatch.setattr(
        course_content_agent_module,
        "get_settings",
        lambda: SimpleNamespace(llm_max_tokens=4096, llm_temperature=0.1),
    )

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        _record_fake_provider_dispatch(dispatch_ids)
        text = json.dumps(next(responses), ensure_ascii=False)
        llm_service._record_llm_trace(
            provider="openai_compatible",
            model="deepseek-v4-flash",
            attempt_count=1,
            retry_count=0,
            started_at=datetime.now(UTC),
            status_code=200,
            finish_reason="stop",
            partial_output=False,
            output_complete=True,
            error_code=None,
            content=text,
        )
        return text

    trace_token = llm_service.activate_llm_trace_collection(traces)
    budget_token = activate_generation_budget(budget)
    scope_token = activate_provider_dispatch_scope(_course_generation_scope())
    try:
        result = CourseContentAgent(llm_chat=fake_chat).generate(payload)
    finally:
        reset_provider_dispatch_scope(scope_token)
        reset_generation_budget(budget_token)
        llm_service.reset_llm_trace_collection(trace_token)

    assert result["source"] == "llm"
    assert len(calls) == 2
    assert budget.provider_request_count == 2
    assert budget.model_repair_count == 1
    assert traces[0]["structured_output_metadata"]["validation_status"] == "failed"
    assert traces[0]["structured_output_metadata"]["validation_field_paths"] == [
        "summary"
    ]
    assert traces[1]["structured_output_metadata"]["repair_applied"] is True


def test_phase4_rag_run06_prior_sequence_allows_course_physical_repair(monkeypatch):
    payload = _phase4_rag_evidence_payload()
    responses = iter(
        [
            _run06_like_schema_error_payload(),
            _minimal_phase4_rag_valid_payload(),
        ]
    )
    calls: list[dict[str, object]] = []
    traces: list[dict[str, object]] = []
    dispatch_ids: list[str] = []
    budget = GenerationBudget(
        max_provider_requests=37,
        max_runtime_seconds=300,
        max_model_repairs=6,
    )
    _dispatch_prior_run06_sequence(budget)

    monkeypatch.setattr(
        course_content_agent_module,
        "get_settings",
        lambda: SimpleNamespace(llm_max_tokens=4096, llm_temperature=0.1),
    )

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        _record_fake_provider_dispatch(dispatch_ids)
        text = json.dumps(next(responses), ensure_ascii=False)
        llm_service._record_llm_trace(
            provider="openai_compatible",
            model="deepseek-v4-flash",
            attempt_count=1,
            retry_count=0,
            started_at=datetime.now(UTC),
            status_code=200,
            finish_reason="stop",
            partial_output=False,
            output_complete=True,
            error_code=None,
            content=text,
        )
        return text

    trace_token = llm_service.activate_llm_trace_collection(traces)
    budget_token = activate_generation_budget(budget)
    scope_token = activate_provider_dispatch_scope(_course_generation_scope())
    try:
        result = CourseContentAgent(llm_chat=fake_chat).generate(payload)
    finally:
        reset_provider_dispatch_scope(scope_token)
        reset_generation_budget(budget_token)
        llm_service.reset_llm_trace_collection(trace_token)

    snapshot = budget.dispatch_ledger_snapshot()
    assert result["source"] == "llm"
    assert len(calls) == 2
    assert len(dispatch_ids) == 2
    assert budget.provider_request_count == 13
    assert budget.model_repair_count == 2
    assert snapshot.primary_logical_call_count == 11
    assert snapshot.repair_logical_call_count == 2
    assert traces[0]["structured_output_metadata"]["repair_requested"] is True
    assert traces[0]["structured_output_metadata"]["repair_invoked"] is False
    assert traces[1]["structured_output_metadata"]["repair_invoked"] is True
    assert traces[1]["structured_output_metadata"]["repair_applied"] is True


def test_phase4_rag_run07_formal_sequence_repairs_step_counts_at_http_boundary(
    monkeypatch,
):
    generation_unit_id = "phase4.content.chapter.06.v1"
    payload, transport = _phase4_rag_grounded_payload(generation_unit_id)
    provider_outputs = iter(
        [
            json.dumps(_run07_like_step_count_error_payload(), ensure_ascii=False),
            json.dumps(_minimal_phase4_rag_valid_payload(), ensure_ascii=False),
        ]
    )
    captured_payloads: list[dict[str, Any]] = []
    settings = Settings(
        llm_provider="openai_compatible",
        openai_compatible_base_url="https://api.deepseek.com",
        openai_compatible_model="deepseek-v4-flash",
        openai_compatible_api_key="test-key",
        llm_max_attempts=1,
        llm_timeout_seconds=10,
    )

    class FakeFinalHttpClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return None

        async def post(self, url, *, json, headers):
            captured_payloads.append(json)
            content = next(provider_outputs)
            return httpx.Response(
                200,
                request=httpx.Request("POST", str(url)),
                json={
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {"role": "assistant", "content": content},
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 100,
                        "completion_tokens": 20,
                        "total_tokens": 120,
                        "prompt_tokens_details": {"cached_tokens": 0},
                        "completion_tokens_details": {"reasoning_tokens": 0},
                    },
                },
            )

    async def live_chat(**kwargs):
        return await llm_service.chat(**kwargs, settings=settings)

    monkeypatch.setattr(llm_service.httpx, "AsyncClient", FakeFinalHttpClient)
    monkeypatch.setattr(
        course_content_agent_module,
        "get_settings",
        lambda: SimpleNamespace(llm_max_tokens=4096, llm_temperature=0.1),
    )
    traces: list[dict[str, object]] = []
    budget = GenerationBudget(
        max_provider_requests=37,
        max_runtime_seconds=300,
        max_model_repairs=6,
    )
    _dispatch_prior_run07_sequence(budget)

    trace_token = llm_service.activate_llm_trace_collection(traces)
    budget_token = activate_generation_budget(budget)
    scope_token = activate_provider_dispatch_scope(
        _course_generation_scope(generation_unit_id)
    )
    grounding_token = activate_grounding_invocation(
        transport=transport,
        invocation_prefix="task17:phase4.content.chapter.06.v1",
    )
    try:
        result = CourseContentAgent(llm_chat=live_chat).generate(payload)
        capture = get_active_grounding_invocation()
        assert capture is not None
        observations = tuple(capture.observations)
    finally:
        reset_grounding_invocation(grounding_token)
        reset_provider_dispatch_scope(scope_token)
        reset_generation_budget(budget_token)
        llm_service.reset_llm_trace_collection(trace_token)

    runtime_grounding = transport.runtime_grounding.model_dump(mode="json")
    expected_grounding_sha256 = canonical_sha256(runtime_grounding)
    primary_blocks = _grounding_blocks(captured_payloads[0])
    repair_blocks = _grounding_blocks(captured_payloads[1])
    snapshot = budget.dispatch_ledger_snapshot()

    assert result["source"] == "llm"
    assert len(captured_payloads) == 2
    assert [canonical_grounding_block_count(payload) for payload in captured_payloads] == [
        1,
        1,
    ]
    assert len(primary_blocks) == 1
    assert len(repair_blocks) == 1
    assert canonical_sha256(primary_blocks[0]) == expected_grounding_sha256
    assert canonical_sha256(repair_blocks[0]) == expected_grounding_sha256
    assert [item.invocation_kind for item in observations] == ["initial", "repair"]
    assert all(item.physical_dispatch_count == 1 for item in observations)
    assert all(item.transport_retry_count == 0 for item in observations)
    assert all(
        item.request_grounding_sha256 == transport.request_grounding_sha256
        for item in observations
    )
    assert budget.provider_request_count == 18
    assert budget.model_repair_count == 2
    assert snapshot.primary_logical_call_count == 16
    assert snapshot.repair_logical_call_count == 2
    assert captured_payloads[0]["thinking"] == {"type": "disabled"}
    assert captured_payloads[1]["thinking"] == {"type": "disabled"}
    assert captured_payloads[0]["max_tokens"] == 3600
    assert captured_payloads[1]["max_tokens"] == 3600
    assert traces[0]["repair_count"] == 0
    assert traces[1]["repair_count"] == 1
    assert traces[0]["retry_count"] == 0
    assert traces[1]["retry_count"] == 0

    initial_metadata = traces[0]["structured_output_metadata"]
    assert initial_metadata["validation_status"] == "failed"
    assert initial_metadata["validation_observed_sizes"] == [
        {"field_path": "examples.0.steps", "observed_count": 5},
        {"field_path": "case_study.steps", "observed_count": 4},
    ]
    assert initial_metadata["validation_contract_limits"] == [
        {"field_path": "examples.0.steps", "min_count": 3, "max_count": 3},
        {"field_path": "case_study.steps", "min_count": 3, "max_count": 3},
    ]
    assert initial_metadata["repair_requested"] is True
    assert initial_metadata["repair_invoked"] is False

    repair_metadata = traces[1]["structured_output_metadata"]
    assert repair_metadata["validation_status"] == "passed"
    assert repair_metadata["repair_dispatch_attempted"] is True
    assert repair_metadata["repair_dispatch_observed"] is True
    assert repair_metadata["repair_invoked"] is True
    assert repair_metadata["repair_response_received"] is True
    assert repair_metadata["repair_response_valid"] is True
    assert repair_metadata["repair_applied"] is True
    assert repair_metadata["repair_decision_reason"] == "repair_applied"
    assert repair_metadata["repair_error_delta"] == {
        "fixed": ["examples.0.steps", "case_study.steps"],
        "persisted": [],
        "introduced": [],
    }
    budget.assert_dispatch_ledger_balanced()


def test_phase4_rag_repair_grounding_mismatch_records_safe_prehttp_metadata(
    monkeypatch,
):
    generation_unit_id = "phase4.content.chapter.06.v1"
    payload, transport = _phase4_rag_grounded_payload(generation_unit_id)
    captured_payloads: list[dict[str, Any]] = []
    primary_content = json.dumps(
        _run07_like_step_count_error_payload(),
        ensure_ascii=False,
    )
    settings = Settings(
        llm_provider="openai_compatible",
        openai_compatible_base_url="https://api.deepseek.com",
        openai_compatible_model="deepseek-v4-flash",
        openai_compatible_api_key="test-key",
        llm_max_attempts=1,
        llm_timeout_seconds=10,
    )

    class PrimaryOnlyHttpClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, exc_type, exc, traceback):
            return None

        async def post(self, url, *, json, headers):
            captured_payloads.append(json)
            return httpx.Response(
                200,
                request=httpx.Request("POST", str(url)),
                json={
                    "choices": [
                        {
                            "finish_reason": "stop",
                            "message": {
                                "role": "assistant",
                                "content": primary_content,
                            },
                        }
                    ],
                    "usage": {
                        "prompt_tokens": 100,
                        "completion_tokens": 20,
                        "total_tokens": 120,
                    },
                },
            )

    call_count = 0

    async def live_chat_with_partial_repair_grounding(**kwargs):
        nonlocal call_count
        call_count += 1
        if call_count == 2:
            partial_grounding = {
                "contract_version": payload["evidence_generation"]["contract_version"],
                "generation_unit_id": generation_unit_id,
                "request_grounding_sha256": transport.request_grounding_sha256,
            }
            kwargs = {
                **kwargs,
                "messages": [
                    kwargs["messages"][0],
                    {
                        "role": "user",
                        "content": json.dumps(
                            {"evidence_generation": partial_grounding},
                            ensure_ascii=False,
                        ),
                    },
                ],
            }
        return await llm_service.chat(**kwargs, settings=settings)

    monkeypatch.setattr(llm_service.httpx, "AsyncClient", PrimaryOnlyHttpClient)
    monkeypatch.setattr(
        course_content_agent_module,
        "get_settings",
        lambda: SimpleNamespace(llm_max_tokens=4096, llm_temperature=0.1),
    )
    traces: list[dict[str, object]] = []
    budget = GenerationBudget(
        max_provider_requests=37,
        max_runtime_seconds=300,
        max_model_repairs=6,
    )

    trace_token = llm_service.activate_llm_trace_collection(traces)
    budget_token = activate_generation_budget(budget)
    scope_token = activate_provider_dispatch_scope(
        _course_generation_scope(generation_unit_id)
    )
    grounding_token = activate_grounding_invocation(
        transport=transport,
        invocation_prefix="task17:phase4.content.chapter.06.v1",
    )
    try:
        with pytest.raises(
            GroundingTransportError,
            match="grounding_transport_canonical_identity_mismatch",
        ):
            CourseContentAgent(llm_chat=live_chat_with_partial_repair_grounding).generate(
                payload
            )
    finally:
        reset_grounding_invocation(grounding_token)
        reset_provider_dispatch_scope(scope_token)
        reset_generation_budget(budget_token)
        llm_service.reset_llm_trace_collection(trace_token)

    assert call_count == 2
    assert len(captured_payloads) == 1
    assert budget.provider_request_count == 1
    assert budget.model_repair_count == 1
    metadata = traces[0]["structured_output_metadata"]
    assert metadata["repair_requested"] is True
    assert metadata["repair_budget_authorized"] is True
    assert metadata["repair_dispatch_attempted"] is True
    assert metadata["repair_dispatch_observed"] is False
    assert metadata["repair_invoked"] is False
    assert metadata["repair_decision_reason"] == "dispatch_exception_before_http"
    assert metadata["repair_validation"] is None
    assert metadata["repair_error_delta"] is None
    assert metadata["pre_http_exception_class"] == "GroundingTransportError"
    assert (
        metadata["pre_http_exception_category"]
        == "grounding_transport_canonical_identity_mismatch"
    )
    assert metadata["pre_http_exception_location"] == (
        "grounding_transport_service._assert_single_canonical_grounding"
    )
    assert metadata["last_successful_dispatch_step"] == (
        "repair_budget_authorized_and_llm_chat_entered"
    )
    assert metadata["first_failed_dispatch_step"] == (
        "canonical_grounding_identity_comparison"
    )
    assert "pre_http_exception_message_sha256" in metadata
    serialized = json.dumps(metadata, ensure_ascii=False, sort_keys=True)
    assert "检索必须绑定" not in serialized
    assert "evidence_generation" not in serialized


def test_phase4_rag_run07_repair_invalid_fails_closed_without_second_repair(
    monkeypatch,
):
    payload = _phase4_rag_evidence_payload("phase4.content.chapter.06.v1")
    repair_invalid = _minimal_phase4_rag_valid_payload()
    repair_invalid["examples"][0]["steps"] = [
        "步骤一",
        "步骤二",
        "步骤三",
        "步骤四",
    ]
    responses = iter([_run07_like_step_count_error_payload(), repair_invalid])
    calls: list[dict[str, object]] = []
    traces: list[dict[str, object]] = []
    dispatch_ids: list[str] = []
    budget = GenerationBudget(
        max_provider_requests=37,
        max_runtime_seconds=300,
        max_model_repairs=6,
    )

    monkeypatch.setattr(
        course_content_agent_module,
        "get_settings",
        lambda: SimpleNamespace(llm_max_tokens=4096, llm_temperature=0.1),
    )

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        _record_fake_provider_dispatch(dispatch_ids)
        text = json.dumps(next(responses), ensure_ascii=False)
        llm_service._record_llm_trace(
            provider="openai_compatible",
            model="deepseek-v4-flash",
            attempt_count=1,
            retry_count=0,
            started_at=datetime.now(UTC),
            status_code=200,
            finish_reason="stop",
            partial_output=False,
            output_complete=True,
            error_code=None,
            content=text,
        )
        return text

    trace_token = llm_service.activate_llm_trace_collection(traces)
    budget_token = activate_generation_budget(budget)
    scope_token = activate_provider_dispatch_scope(
        _course_generation_scope("phase4.content.chapter.06.v1")
    )
    try:
        result = CourseContentAgent(llm_chat=fake_chat).generate(payload)
    finally:
        reset_provider_dispatch_scope(scope_token)
        reset_generation_budget(budget_token)
        llm_service.reset_llm_trace_collection(trace_token)

    assert result["source"] == "fallback"
    assert len(calls) == 2
    assert len(dispatch_ids) == 2
    assert budget.provider_request_count == 2
    assert budget.model_repair_count == 1
    repair_metadata = traces[1]["structured_output_metadata"]
    assert repair_metadata["validation_status"] == "failed"
    assert repair_metadata["repair_dispatch_attempted"] is True
    assert repair_metadata["repair_dispatch_observed"] is True
    assert repair_metadata["repair_invoked"] is True
    assert repair_metadata["repair_response_received"] is True
    assert repair_metadata["repair_response_valid"] is False
    assert repair_metadata["repair_applied"] is False
    assert repair_metadata["repair_decision_reason"] == "repair_response_invalid"
    assert repair_metadata["repair_error_delta"] == {
        "fixed": ["case_study.steps"],
        "persisted": ["examples.0.steps"],
        "introduced": [],
    }


def test_phase4_rag_repair_budget_skip_does_not_mark_invoked(monkeypatch):
    payload = _phase4_rag_evidence_payload()
    calls: list[dict[str, object]] = []
    traces: list[dict[str, object]] = []
    dispatch_ids: list[str] = []
    budget = GenerationBudget(
        max_provider_requests=37,
        max_runtime_seconds=300,
        max_model_repairs=1,
    )
    budget.before_model_repair()

    monkeypatch.setattr(
        course_content_agent_module,
        "get_settings",
        lambda: SimpleNamespace(llm_max_tokens=4096, llm_temperature=0.1),
    )

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        _record_fake_provider_dispatch(dispatch_ids)
        text = json.dumps(_run06_like_schema_error_payload(), ensure_ascii=False)
        llm_service._record_llm_trace(
            provider="openai_compatible",
            model="deepseek-v4-flash",
            attempt_count=1,
            retry_count=0,
            started_at=datetime.now(UTC),
            status_code=200,
            finish_reason="stop",
            partial_output=False,
            output_complete=True,
            error_code=None,
            content=text,
        )
        return text

    trace_token = llm_service.activate_llm_trace_collection(traces)
    budget_token = activate_generation_budget(budget)
    scope_token = activate_provider_dispatch_scope(_course_generation_scope())
    try:
        result = CourseContentAgent(llm_chat=fake_chat).generate(payload)
    finally:
        reset_provider_dispatch_scope(scope_token)
        reset_generation_budget(budget_token)
        llm_service.reset_llm_trace_collection(trace_token)

    assert result["source"] == "fallback"
    assert len(calls) == 1
    assert len(dispatch_ids) == 1
    assert budget.provider_request_count == 1
    assert budget.model_repair_count == 1
    metadata = traces[0]["structured_output_metadata"]
    assert metadata["repair_requested"] is True
    assert metadata["repair_budget_authorized"] is False
    assert metadata["repair_dispatch_attempted"] is False
    assert metadata["repair_dispatch_observed"] is False
    assert metadata["repair_invoked"] is False
    assert metadata["repair_decision_reason"] == "skipped_budget"


def test_phase4_rag_repair_exception_before_http_records_safe_reason(monkeypatch):
    payload = _phase4_rag_evidence_payload()
    calls: list[dict[str, object]] = []
    traces: list[dict[str, object]] = []
    dispatch_ids: list[str] = []
    budget = GenerationBudget(
        max_provider_requests=37,
        max_runtime_seconds=300,
        max_model_repairs=6,
    )

    monkeypatch.setattr(
        course_content_agent_module,
        "get_settings",
        lambda: SimpleNamespace(llm_max_tokens=4096, llm_temperature=0.1),
    )

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            _record_fake_provider_dispatch(dispatch_ids)
            text = json.dumps(_run06_like_schema_error_payload(), ensure_ascii=False)
            llm_service._record_llm_trace(
                provider="openai_compatible",
                model="deepseek-v4-flash",
                attempt_count=1,
                retry_count=0,
                started_at=datetime.now(UTC),
                status_code=200,
                finish_reason="stop",
                partial_output=False,
                output_complete=True,
                error_code=None,
                content=text,
            )
            return text
        raise RuntimeError("SECRET_REPAIR_CANARY")

    trace_token = llm_service.activate_llm_trace_collection(traces)
    budget_token = activate_generation_budget(budget)
    scope_token = activate_provider_dispatch_scope(_course_generation_scope())
    try:
        result = CourseContentAgent(llm_chat=fake_chat).generate(payload)
    finally:
        reset_provider_dispatch_scope(scope_token)
        reset_generation_budget(budget_token)
        llm_service.reset_llm_trace_collection(trace_token)

    assert result["source"] == "fallback"
    assert len(calls) == 2
    assert len(dispatch_ids) == 1
    assert budget.provider_request_count == 1
    assert budget.model_repair_count == 1
    metadata = traces[0]["structured_output_metadata"]
    assert metadata["repair_requested"] is True
    assert metadata["repair_budget_authorized"] is True
    assert metadata["repair_dispatch_attempted"] is True
    assert metadata["repair_dispatch_observed"] is False
    assert metadata["repair_invoked"] is False
    assert metadata["repair_decision_reason"] == "dispatch_exception_before_http"
    assert "SECRET_REPAIR_CANARY" not in json.dumps(metadata, ensure_ascii=False)


def test_phase4_rag_repair_generation_unit_rejection_records_safe_reason(monkeypatch):
    payload = _phase4_rag_evidence_payload()
    calls: list[dict[str, object]] = []
    traces: list[dict[str, object]] = []
    budget = GenerationBudget(
        max_provider_requests=37,
        max_runtime_seconds=300,
        max_model_repairs=6,
    )

    monkeypatch.setattr(
        course_content_agent_module,
        "get_settings",
        lambda: SimpleNamespace(llm_max_tokens=4096, llm_temperature=0.1),
    )

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            budget.before_provider_request(
                _course_generation_scope(),
                dispatch_id="valid-primary",
            )
            text = json.dumps(_run06_like_schema_error_payload(), ensure_ascii=False)
            llm_service._record_llm_trace(
                provider="openai_compatible",
                model="deepseek-v4-flash",
                attempt_count=1,
                retry_count=0,
                started_at=datetime.now(UTC),
                status_code=200,
                finish_reason="stop",
                partial_output=False,
                output_complete=True,
                error_code=None,
                content=text,
            )
            return text
        budget.before_provider_request(dispatch_id="invalid-repair")
        return json.dumps(_minimal_phase4_rag_valid_payload(), ensure_ascii=False)

    trace_token = llm_service.activate_llm_trace_collection(traces)
    budget_token = activate_generation_budget(budget)
    scope_token = activate_provider_dispatch_scope(
        _course_generation_scope("phase4.content.chapter.99.v1")
    )
    try:
        with pytest.raises(Exception, match="provider_dispatch_generation_unit_invalid"):
            CourseContentAgent(llm_chat=fake_chat).generate(payload)
    finally:
        reset_provider_dispatch_scope(scope_token)
        reset_generation_budget(budget_token)
        llm_service.reset_llm_trace_collection(trace_token)

    assert len(calls) == 2
    assert budget.provider_request_count == 1
    assert budget.model_repair_count == 1
    metadata = traces[0]["structured_output_metadata"]
    assert metadata["repair_dispatch_attempted"] is True
    assert metadata["repair_dispatch_observed"] is False
    assert metadata["repair_invoked"] is False
    assert metadata["repair_decision_reason"] == "skipped_generation_unit_policy"


def test_phase4_rag_content_rejects_forbidden_nested_fields():
    payload = _phase4_rag_payload()
    response = generate_course_content_by_rules(payload)
    response["sections"][0]["citation"] = "forbidden"

    calls = []

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        return json.dumps(response, ensure_ascii=False)

    result = CourseContentAgent(llm_chat=fake_chat).generate(payload)

    assert result["source"] == "fallback"
    assert "citation" not in result["sections"][0]
    assert "slide_outline must be empty" in calls[1]["messages"][1]["content"]
    assert "至少 4 页" not in calls[1]["messages"][1]["content"]


def test_non_rag_content_output_does_not_add_phase4_contract_fields():
    result = generate_course_content_by_rules(_sample_payload())

    assert "learner_segment" not in result
    assert "knowledge_tags" not in result


def test_non_rag_content_llm_request_does_not_leak_phase4_fields():
    captured: dict[str, object] = {}

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        raise RuntimeError("stop after capture")

    CourseContentAgent(llm_chat=fake_chat).generate(_sample_payload())
    prompt = captured["messages"][1]["content"]

    assert "learner_segment" not in prompt
    assert "knowledge_tags" not in prompt
    assert "thinking_mode" not in captured


def _valid_course_content_payload() -> dict[str, object]:
    return {
        "chapter_title": "请求参数与响应结构",
        "content_type": "full",
        "learning_objectives": [
            "理解路径参数的作用",
            "掌握请求体的基本结构",
            "能说明响应模型为什么重要",
        ],
        "intro": "本章用一个短接口示例说明参数进入后端并返回 JSON 的过程。",
        "sections": [
            {
                "section_title": "路径参数",
                "explanation": "路径参数用于从 URL 中提取资源标识，适合表达要读取或操作的对象。",
                "why_it_matters": "它让接口路径更清晰。",
                "usage_scenario": "课程详情、用户详情等资源读取接口。",
                "example": "GET /courses/42 中的 42 就是路径参数。",
                "common_mistakes": ["把路径参数写进请求体"],
                "key_terms": ["URL", "路径参数"],
            },
            {
                "section_title": "请求体",
                "explanation": "请求体用于承载结构化输入，例如创建课程时提交标题和目标。",
                "why_it_matters": "它让复杂输入可校验。",
                "usage_scenario": "创建、更新类接口。",
                "example": "{\"title\":\"课程\"}",
                "common_mistakes": ["把复杂对象拆到 URL 中"],
                "key_terms": ["JSON", "请求体"],
            },
            {
                "section_title": "响应模型",
                "explanation": "响应模型用于约束接口输出，让前端获得稳定字段，也方便后续联调。",
                "why_it_matters": "它降低前后端联调的不确定性。",
                "usage_scenario": "需要长期维护的 API。",
                "example": "返回 course_id、title、summary 等固定字段。",
                "common_mistakes": ["随意增删响应字段"],
                "key_terms": ["Schema", "响应"],
            },
        ],
        "examples": [],
        "case_study": {
            "title": "课程详情接口",
            "description": "使用路径参数读取课程并返回稳定 JSON。",
            "steps": ["读取 course_id", "查询课程", "返回响应"],
            "expected_result": "响应包含稳定的课程字段。",
        },
        "hands_on_task": {
            "title": "完成课程详情接口草案",
            "description": "写出课程详情接口的输入、处理与输出。",
            "steps": ["定义输入", "写出响应", "检查字段"],
            "deliverables": ["接口字段说明", "响应示例"],
            "acceptance_criteria": ["输入输出字段完整", "响应结构稳定"],
        },
        "check_questions": [
            "路径参数适合表达什么？",
            "响应模型为什么能稳定接口输出？",
        ],
        "summary": "本章重点是让输入和输出结构稳定，便于前后端协作。",
        "common_misunderstandings": ["把路径参数放进请求体。"],
        "next_step_suggestion": "下一步可以用一个真实接口练习参数校验。",
        "lecture_notes": {
            "title": "请求参数与响应结构讲义",
            "body": "路径参数定位资源，请求体承载结构化输入，响应模型约束稳定输出。",
            "key_points": ["路径参数", "请求体", "响应模型"],
            "examples": ["GET /courses/42"],
        },
        "slide_outline": [
            {
                "slide_index": index,
                "title": title,
                "layout": "content",
                "bullet_points": [bullet],
                "visual_hint": "使用输入、处理、输出流程图。",
                "speaker_notes": "逐项解释并与课程详情接口关联。",
            }
            for index, (title, bullet) in enumerate(
                [
                    ("章节目标", "稳定接口输入输出"),
                    ("路径参数", "使用资源标识"),
                    ("请求体", "承载结构化输入"),
                    ("响应模型", "约束稳定输出"),
                ],
                start=1,
            )
        ],
        "hands_on_guide": {
            "scenario": "设计课程详情接口。",
            "steps": ["定义输入", "写出响应", "检查字段"],
            "deliverables": ["接口字段说明", "响应示例"],
            "acceptance_criteria": ["输入输出字段完整", "响应结构稳定"],
        },
    }


def _valid_course_content_json() -> str:
    import json

    return json.dumps(_valid_course_content_payload(), ensure_ascii=False)


def test_parse_course_content_response_accepts_pure_json():
    result = parse_course_content_response(_valid_course_content_json())

    assert result["source"] == "llm"
    assert result["fallback_used"] is False
    assert result["chapter_title"] == "请求参数与响应结构"
    assert len(result["sections"]) == 3
    assert result["lecture_notes"]["body"].startswith("路径参数")
    assert len(result["slide_outline"]) == 4
    assert result["hands_on_guide"]["steps"] == ["定义输入", "写出响应", "检查字段"]
    assert result["derived_fields"] == {
        "lecture_notes": False,
        "slide_outline": False,
        "hands_on_guide": False,
    }
    with pytest.raises(CourseContentError):
        parse_course_content_response(
            _valid_course_content_json(),
            finish_reason="length",
        )


def test_parse_course_content_response_extracts_json_after_explanatory_text():
    response_text = f"下面是修正后的 JSON：\n{_valid_course_content_json()}\n请查收。"

    result = parse_course_content_response(response_text)

    assert result["chapter_title"] == "请求参数与响应结构"
    assert result["fallback_used"] is False


def test_parse_course_content_response_rejects_partial_json_instead_of_filling_content():
    response_text = """
<think>hidden notes</think>
```json
{
  "chapter_title": "请求参数与响应结构",
  "learning_objectives": [
    "理解路径参数的作用",
    "掌握请求体的基本结构",
    "能说明响应模型为什么重要"
  ],
  "intro": "本章用一个短接口示例说明参数进入后端并返回 JSON 的过程。",
  "sections": [
    {
      "section_title": "路径参数",
      "explanation": "路径参数用于从 URL 中提取资源标识，适合表达要读取或操作的对象。",
      "key_terms": ["URL", "路径参数"]
    },
    {
      "section_title": "响应模型",
      "explanation": "响应模型用于约束接口输出，让前端获得稳定字段，也方便后续联调。",
      "key_terms": ["JSON", "Schema"]
    }
  ],
  "examples": [
    {
      "example_type": "case",
      "title": "课程详情接口",
      "description": "前端传入 course_id，后端读取课程并返回标题、摘要和章节列表。",
      "steps": ["读取 course_id", "查询课程", "返回 JSON"],
      "code": null
    },
    {
      "example_type": "code",
      "title": "最小接口",
      "description": "用 FastAPI 表达一个稳定响应。",
      "steps": ["定义路由", "返回字典"],
      "code": "from fastapi import FastAPI\\napp = FastAPI()\\n"
    }
  ],
  "summary": "本章重点是让输入和输出结构稳定，便于前后端协作。",
  "common_misunderstandings": [
    "把路径参数和请求体混为一谈",
    "忽略响应字段稳定性"
  ],
  "next_step_suggestion": "下一步可以用一个真实接口练习参数校验。"
}
```
"""

    with pytest.raises(CourseContentError):
        parse_course_content_response(response_text)


def test_parse_course_content_response_rejects_missing_fields():
    with pytest.raises(CourseContentError):
        parse_course_content_response('{"chapter_title": "请求参数"}')


def test_parse_course_content_response_rejects_body_only_instead_of_inventing_course():
    response_text = json.dumps(
        {
            "chapter_title": "Body Only Chapter",
            "body": (
                "This chapter explains stable JSON contracts. "
                "Learners compare inputs, processing steps, and outputs. "
                "They finish by checking the generated result against the schema."
            ),
        },
        ensure_ascii=False,
    )

    with pytest.raises(CourseContentError):
        parse_course_content_response(response_text)


def test_parse_course_content_response_rejects_missing_courseware_assets_for_llm():
    payload = _valid_course_content_payload()
    payload.pop("slide_outline", None)

    with pytest.raises(CourseContentError):
        parse_course_content_response(json.dumps(payload, ensure_ascii=False))


@pytest.mark.parametrize(
    "field",
    [
        "learning_objectives",
        "intro",
        "check_questions",
        "common_misunderstandings",
        "case_steps",
        "slide_bullets",
        "guide_steps",
    ],
)
def test_parse_course_content_response_rejects_blank_model_content_lists(field: str):
    payload = _valid_course_content_payload()
    if field == "learning_objectives":
        payload["learning_objectives"] = ["", "  "]
    elif field == "intro":
        payload["intro"] = "  "
    elif field == "check_questions":
        payload["check_questions"] = ["", "  "]
    elif field == "common_misunderstandings":
        payload["common_misunderstandings"] = [""]
    elif field == "case_steps":
        payload["case_study"]["steps"] = [""]
    elif field == "slide_bullets":
        payload["slide_outline"][0]["bullet_points"] = [""]
    else:
        payload["hands_on_guide"]["steps"] = [""]

    with pytest.raises(CourseContentError):
        parse_course_content_response(json.dumps(payload, ensure_ascii=False))


def test_course_content_derivation_helpers_are_available_for_backend_completion():
    sections = _valid_course_content_payload()["sections"]
    hands_on_task = {
        "title": "完成接口草案",
        "description": "写出一个课程详情接口的输入输出。",
        "steps": ["列出输入", "写出输出"],
        "deliverables": ["接口说明"],
        "acceptance_criteria": ["字段稳定"],
    }

    notes = derive_lecture_notes_from_content(
        chapter_title="请求参数与响应结构",
        intro="本章介绍接口输入输出。",
        sections=sections,
        summary="稳定接口契约。",
    )
    slides = derive_slide_outline_from_content(
        chapter_title="请求参数与响应结构",
        intro="本章介绍接口输入输出。",
        sections=sections,
        summary="稳定接口契约。",
        content_type="full",
    )
    guide = derive_hands_on_guide_from_task(hands_on_task)

    assert notes["body"]
    assert len(slides) >= 4
    assert guide["steps"] == hands_on_task["steps"]


def test_parse_course_content_response_does_not_expand_thin_rag_alias_payload():
    response_text = """
{
  "data": {
    "chapter_content": {
      "title": "文档加载与切分",
      "objectives": ["能加载本地文档", "能设置 chunk 参数"],
      "overview": "本章完成 RAG demo 中的文档加载、清洗与切分。",
      "knowledge_points": ["文档加载", "文本切分", "chunk size"],
      "conclusion": "完成后应得到可送入 embedding 的文本块。",
      "next_steps": "进入向量化与向量库章节。"
    }
  }
}
"""

    with pytest.raises(CourseContentError):
        parse_course_content_response(response_text)


def test_parse_course_content_response_does_not_expand_thin_camel_alias_payload():
    response_text = """
{
  "course_content": {
    "chapterContent": {
      "name": "检索与回答生成",
      "goals": ["串联检索流程", "完成回答生成验收"],
      "description": "本章把向量检索结果拼接为上下文，并生成可检查回答。",
      "details": ["检索参数选择", "上下文拼接", "回答质量检查"],
      "conclusion": "完成后可以跑通知识库问答 demo。",
      "next_steps": "记录失败样例并继续优化。"
    }
  }
}
"""

    with pytest.raises(CourseContentError):
        parse_course_content_response(response_text)


def test_generate_course_content_by_rules_returns_short_structured_content_without_quiz():
    result = generate_course_content_by_rules(_sample_payload())

    assert result["source"] == "fallback"
    assert result["fallback_used"] is True
    assert result["chapter_title"] == "请求参数与响应结构"
    assert 2 <= len(result["learning_objectives"]) <= 4
    assert 3 <= len(result["sections"]) <= 6
    assert any(example["example_type"] == "code" for example in result["examples"])
    assert result["content_type"] == "full"
    assert result["hands_on_task"]["acceptance_criteria"]
    assert result["lecture_notes"]["body"]
    assert len(result["slide_outline"]) >= 4
    assert result["hands_on_guide"]["deliverables"]
    assert len(result["check_questions"]) >= 2
    assert "测验题" not in str(result)
    assert "选择题" not in str(result)
    assert "TTS" not in str(result)


def test_course_content_agent_falls_back_when_llm_fails():
    class FailingLLMClient:
        settings = SimpleNamespace(llm_max_tokens=1024, llm_temperature=0.2)

        def chat_text(self, *args, **kwargs):
            raise LLMClientError("provider unavailable")

    agent = CourseContentAgent(llm_client=FailingLLMClient())

    result = agent.generate(_sample_payload())

    assert result["source"] == "fallback"
    assert result["fallback_used"] is True
    assert result["chapter_title"] == "请求参数与响应结构"
    assert len(result["sections"]) >= 3


def test_course_content_agent_repairs_missing_required_fields_without_fallback():
    calls: list[list[dict[str, str]]] = []
    responses = iter(
        [
            '{"chapter_title": "请求参数与响应结构"}',
            _valid_course_content_json(),
        ]
    )

    async def fake_chat(**kwargs):
        calls.append(kwargs["messages"])
        return next(responses)

    agent = CourseContentAgent(llm_chat=fake_chat)

    result = agent.generate(_sample_payload())

    assert result["source"] == "llm"
    assert result["fallback_used"] is False
    assert result.get("fallback_reason") is None
    assert result["chapter_title"] == "请求参数与响应结构"
    assert len(calls) == 2
    assert "schema_validation_failed" in calls[1][-1]["content"]
    assert "只返回修正后的 JSON" in calls[1][-1]["content"]
    assert "lecture_notes" in calls[1][-1]["content"]
    assert "slide_outline" in calls[1][-1]["content"]
    assert "hands_on_guide" in calls[1][-1]["content"]


def test_course_content_agent_prompt_requires_model_generated_courseware_assets():
    captured: dict[str, object] = {}

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        return _valid_course_content_json()

    agent = CourseContentAgent(llm_chat=fake_chat)

    result = agent.generate(_sample_payload())

    system_prompt = captured["messages"][0]["content"]
    assert result["source"] == "llm"
    assert '"lecture_notes"' in system_prompt
    assert '"slide_outline"' in system_prompt
    assert '"hands_on_guide"' in system_prompt
    assert "后端不会补写" in system_prompt


def test_course_content_agent_falls_back_only_after_repair_fails():
    calls: list[list[dict[str, str]]] = []

    async def fake_chat(**kwargs):
        calls.append(kwargs["messages"])
        return '{"chapter_title": "请求参数与响应结构"}'

    agent = CourseContentAgent(llm_chat=fake_chat)

    result = agent.generate(_sample_payload())

    assert result["source"] == "fallback"
    assert result["fallback_used"] is True
    assert result["fallback_reason"] == "schema_validation_failed"
    assert result["error_message"] == "schema_validation_failed"
    assert len(calls) == 2


def test_course_content_repair_failure_keeps_provider_output_out_of_logs_and_fallback(
    caplog,
):
    provider_marker = "COURSE_CONTENT_PROVIDER_RAW_CANARY"
    responses = iter(
        [
            json.dumps({"chapter_title": provider_marker}, ensure_ascii=False),
            json.dumps({"chapter_title": provider_marker}, ensure_ascii=False),
        ]
    )
    calls: list[list[dict[str, str]]] = []

    async def fake_chat(**kwargs):
        calls.append(kwargs["messages"])
        return next(responses)

    with caplog.at_level(logging.WARNING, logger="app.agents.course_content_agent"):
        result = CourseContentAgent(llm_chat=fake_chat).generate(_sample_payload())

    persisted = json.dumps(result, ensure_ascii=False, sort_keys=True)
    logged = caplog.text + "\n".join(
        repr(record.__dict__) for record in caplog.records
    )
    assert len(calls) == 2
    # The repair sees the invalid output in memory, but no persisted/logged
    # artifact receives it.
    assert provider_marker in calls[1][-1]["content"]
    assert provider_marker not in persisted
    assert provider_marker not in logged
    assert "llm_raw_response_excerpt" not in persisted
    assert "raw_response_excerpt" not in logged
    assert result["fallback_reason"] == "schema_validation_failed"
    assert result["error_message"] == "schema_validation_failed"
