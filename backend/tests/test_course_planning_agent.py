from datetime import datetime, timezone
from copy import deepcopy
import json
import logging

import pytest
from pydantic import ValidationError

from app.core.config import get_settings
from app.agents import course_planning_agent as course_planning_agent_module
from app.agents.course_planning_agent import CoursePlanningAgent
from app.agents.course_planning_agent import CoursePlanningError
from app.agents.course_planning_agent import parse_course_planning_response
from app.agents.course_planning_agent import plan_course_by_rules
from app.agents.course_planning_contract import (
    RAG_PLANNING_CONTRACT_VERSION,
    minimal_valid_rag_node,
    minimal_valid_rag_structure,
    rag_node_contract_bundle,
    rag_structure_contract_bundle,
)
from app.agents import mock_orchestrator
from app.agents.competition_course_planning_contract import (
    CompetitionCompactPlanningStructure,
    compact_structure_system_prompt,
    compact_structure_tag_cover_issue,
)
from app.llm.base import LLMEmptyResponseError
from app.schemas.course_planning import RagCoursePlanningResponse
from app.services import llm_service
from app.services.grounding_transport_service import (
    GroundingTransportError,
    canonical_grounding_block_count,
)
from app.services.personalized_rag_resource_service import build_rule_rag_package


@pytest.fixture(autouse=True)
def _reset_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _sample_payload() -> dict[str, object]:
    return {
        "raw_learning_goal": "我想学习 RAG 应用开发，希望能完成一个知识库问答 Demo",
        "goal_recognition_result": {
            "domain": "AI应用开发",
            "topic": "RAG应用开发",
            "target_depth": "完成一个可运行Demo",
            "intent_type": "项目实操",
            "clarification_needed": False,
            "clarification_questions": [],
            "confidence": 0.9,
        },
        "profile_diagnosis_result": {
            "base_level": "basic",
            "baseline_level": "入门基础",
            "knowledge_gaps": ["向量数据库基础", "检索效果评估"],
            "weaknesses": ["向量数据库基础", "检索效果评估"],
            "strengths": ["学习目标明确"],
            "recommended_difficulty": "入门到中级",
            "learning_style_suggestion": "采用小 Demo 任务驱动学习",
            "learning_style_suggestions": ["采用小 Demo 任务驱动学习"],
            "estimated_daily_minutes": 60,
            "diagnosis_summary": "当前适合从小 Demo 入手。",
            "confidence": 0.82,
            "need_more_info": False,
            "clarification_questions": [],
        },
        "learning_preferences": ["项目实操", "图文教程"],
        "estimated_learning_time": "8小时",
    }


def _phase4_rag_payload(segment: str = "backend_developer") -> dict[str, object]:
    payload = _sample_payload()
    payload["learner_segment"] = segment
    return payload


def _phase4_grounded_node_payload() -> dict[str, object]:
    payload = _phase4_rag_payload()
    payload["evidence_generation"] = {
        "contract_version": "phase6.runtime-grounding.v1",
        "generation_unit_id": "phase4.planning.node.01.v1",
        "grounding_context_sha256": "b" * 64,
        "request_grounding_sha256": "a" * 64,
        "canonical_chunks": [],
        "required_points": [],
    }
    return payload


def _phase4_grounded_structure_payload() -> dict[str, object]:
    payload = _phase4_rag_payload()
    payload["evidence_generation"] = {
        "contract_version": "phase6.runtime-grounding.v1",
        "generation_unit_id": "phase4.planning.structure.v1",
        "grounding_context_sha256": "b" * 64,
        "request_grounding_sha256": "a" * 64,
        "canonical_chunks": [],
        "required_points": [],
    }
    return payload


def _competition_compact_structure_response(
    learner_segment: str = "backend_developer",
) -> dict[str, object]:
    persona_tags = {
        "beginner": ("rag_overview",),
        "backend_developer": ("service_deployment",),
        "knowledge_operator": ("knowledge_operations", "permission_boundaries"),
    }[learner_segment]
    knowledge_tags = list(
        (
            ("document_loading", "text_chunking"),
            ("vector_embedding", "retrieval"),
            ("prompt_assembly", "answer_generation"),
            ("source_attribution_display", "effect_evaluation"),
            ("rag_overview", "document_loading"),
            ("text_chunking", "retrieval"),
            ("vector_embedding", "prompt_assembly"),
            ("source_attribution_display", "effect_evaluation"),
        )
    )
    if learner_segment == "backend_developer":
        knowledge_tags[4] = ("rag_overview", persona_tags[0])
    elif learner_segment == "knowledge_operator":
        knowledge_tags[4] = ("rag_overview", persona_tags[0])
        knowledge_tags[5] = ("retrieval", persona_tags[1])
    return {
        "course_title": "RAG 工程实战",
        "course_goal": "完成可验证且带来源的 RAG 服务",
        "course_summary": "从知识准备到检索评估逐步完成可验证的工程交付。",
        "target_audience": "具备 Python 基础的后端开发者",
        "prerequisite": "能够编写基础 Python 接口",
        "difficulty_progression": "先理解数据链路，再完成服务与评估。",
        "learning_path_summary": "依次完成知识准备、检索、生成和验收。",
        "confidence": 0.86,
        "modules": [
            {
                "module_title": f"模块 {module_index}",
                "module_goal": f"完成第 {module_index} 阶段的可验证交付成果",
                "chapters": [
                    {
                        "chapter_title": f"章节 {module_index}-{chapter_index}",
                        "chapter_goal": (
                            f"完成第 {module_index}-{chapter_index} 个可检查成果"
                        ),
                        "key_point": "基于来源的 RAG 核心知识",
                        "completion_criterion": "能够提交并检查本章要求的成果",
                        "knowledge_tags": list(
                            knowledge_tags[
                                (module_index - 1) * 2 + chapter_index - 1
                            ]
                        ),
                    }
                    for chapter_index in range(1, 3)
                ],
            }
            for module_index in range(1, 5)
        ],
    }


def _competition_compact_node_response() -> dict[str, object]:
    return {
        "chapter_title": "向量检索服务",
        "chapter_goal": "完成一个可验证的向量检索接口",
        "key_point": "向量相似度与 Top-K 检索",
        "lecture_note_requirement": "解释向量化、索引和相似度计算的关系",
        "hands_on_requirement": "实现检索接口并返回来源与相似度",
        "tiered_practice_requirement": "从单次检索逐步扩展到过滤与评估",
        "quiz_requirement": "检查索引选择、Top-K 和相似度理解",
        "expected_deliverable": "可运行的向量检索接口",
        "acceptance_criterion": "查询能返回相关文本、来源与相似度分数",
        "knowledge_tag": "retrieval",
    }


def _fail_if_private_marker_present(
    safe_text: str,
    markers: tuple[str, ...],
    *,
    error_code: str,
) -> None:
    if any(marker in safe_text for marker in markers):
        pytest.fail(error_code, pytrace=False)


def test_phase4_rag_node_rejects_unsafe_seed_identity_before_provider_dispatch():
    payload = _phase4_grounded_node_payload()
    expected_node = minimal_valid_rag_node(
        "backend_developer",
        module_index=1,
        chapter_index=1,
    )
    expected_node["chapter_id"] = "UNSAFE_PRIVATE_SEED"
    dispatched = False

    async def fake_chat(**kwargs):
        nonlocal dispatched
        dispatched = True
        return json.dumps(expected_node)

    with pytest.raises(
        GroundingTransportError,
        match="planning_node_seed_identity_invalid",
    ):
        CoursePlanningAgent(llm_chat=fake_chat).plan_node(
            payload,
            module_index=1,
            chapter_index=1,
            expected_node=expected_node,
        )

    assert dispatched is False


def test_phase4_rag_planning_fallback_uses_catalog_contract_fields():
    result = plan_course_by_rules(_phase4_rag_payload())
    expected = build_rule_rag_package("backend_developer")

    chapters = [
        chapter
        for module in result["modules"]
        for chapter in module["chapters"]
    ]
    assert result["learner_segment"] == "backend_developer"
    assert result["course_title"] == expected.handout.title
    assert len(chapters) == len(expected.handout.chapters) == 8
    assert all(chapter["learner_segment"] == "backend_developer" for chapter in chapters)
    assert [chapter["knowledge_tags"] for chapter in chapters] == [
        chapter.knowledge_tags for chapter in expected.handout.chapters
    ]


def test_phase4_rag_planning_prompt_carries_segment_and_forbidden_boundaries():
    captured: dict[str, object] = {}

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        raise RuntimeError("provider is intentionally not called in this test")

    result = CoursePlanningAgent(llm_chat=fake_chat).plan(_phase4_rag_payload())
    messages = captured["messages"]
    system_prompt = messages[0]["content"]
    user_prompt = messages[1]["content"]
    request_payload = json.loads(user_prompt.removeprefix("INPUT_REQUEST="))

    assert request_payload["learner_segment"] == "backend_developer"
    assert "EduAGent" in system_prompt
    assert "chunk_id" in system_prompt
    assert "citation" in system_prompt
    assert "knowledge_insufficient" in system_prompt
    assert "PPT" in system_prompt
    assert "每章的 slide_requirements 说明 PPT式课件需要呈现什么" not in system_prompt
    assert result["source"] == "fallback"


def test_phase4_rag_planning_final_test_double_request_contains_canonical_grounding():
    captured: dict[str, object] = {}
    payload = _phase4_rag_payload()
    payload["evidence_generation"] = {
        "contract_version": "phase6.runtime-grounding.v1",
        "generation_unit_id": "phase4.planning.structure.v1",
        "request_grounding_sha256": "a" * 64,
        "canonical_chunks": [
            {"chunk_id": "knowledge://rag#retrieval", "content": "权威检索内容"}
        ],
    }

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        raise RuntimeError("test-double stops after observing the final request")

    CoursePlanningAgent(llm_chat=fake_chat).plan(payload)

    user_prompt = captured["messages"][1]["content"]
    request_payload = json.loads(user_prompt.removeprefix("INPUT_REQUEST="))
    assert (
        request_payload["evidence_generation"]["generation_unit_id"]
        == "phase4.planning.structure.v1"
    )
    assert request_payload["evidence_generation"]["request_grounding_sha256"]
    assert "权威检索内容" in user_prompt


def test_phase4_rag_planning_accepts_strict_fake_llm_contract():
    payload = _phase4_rag_payload()
    response = minimal_valid_rag_structure("backend_developer")
    captured: dict[str, object] = {}

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        return json.dumps(response, ensure_ascii=False)

    result = CoursePlanningAgent(llm_chat=fake_chat).plan(payload)

    assert result["source"] == "llm"
    assert result["learner_segment"] == "backend_developer"
    assert all(
        chapter["knowledge_tags"]
        for module in result["modules"]
        for chapter in module["chapters"]
    )
    system_prompt = captured["messages"][0]["content"]
    contract = rag_structure_contract_bundle("backend_developer")
    assert f"CONTRACT_VERSION={RAG_PLANNING_CONTRACT_VERSION}" in system_prompt
    assert f"CONTRACT_SHA256={contract.contract_sha256}" in system_prompt
    assert "modules:array<MODULE>[minItems=4,maxItems=4]" in system_prompt
    assert "chapters:array<CHAPTER>[minItems=2,maxItems=2]" in system_prompt
    assert "prerequisites:array<string>" in system_prompt
    assert "module_id:string" in system_prompt
    assert "chapter_id:string" in system_prompt
    assert "estimated_minutes:integer[min=1]" in system_prompt
    assert "difficulty:string" in system_prompt
    assert "learner_segment:string[enum=" in system_prompt
    assert "slide_requirements:array<string>[maxItems=0]" in system_prompt
    assert "rag-module-{module_index}" in system_prompt
    assert "rag-chapter-{module_index}-{chapter_index}" in system_prompt
    assert "MINIMAL_VALID_EXAMPLE={" in system_prompt
    assert (
        'learner_segment="backend_developer"->TOP.learner_segment,'
        "MODULE[*].CHAPTER[*].learner_segment"
        in system_prompt
    )
    assert "IDENTITY_LITERALS=" not in system_prompt
    assert "IDENTITY_COPY_PATHS=" not in system_prompt
    assert "CORRECTION_ACTIONS=" not in system_prompt
    assert "preserve IDENTITY_RULES byte-for-byte" in system_prompt
    assert "customize only short teaching text" in system_prompt
    assert "exactly one complete compact course skeleton JSON object only" in system_prompt
    assert captured["response_format"] == "json_object"
    assert captured["max_tokens"] == 2200
    assert captured["thinking_mode"] == "disabled_if_supported"


@pytest.mark.parametrize(
    "learner_segment",
    ("beginner", "backend_developer", "knowledge_operator"),
)
def test_phase4_initial_request_uses_bounded_system_and_canonical_user_payload(
    learner_segment,
):
    payload = _phase4_rag_payload(learner_segment)
    payload["evidence_generation"] = _phase4_grounded_structure_payload()[
        "evidence_generation"
    ]
    response = minimal_valid_rag_structure(learner_segment)
    captured: dict[str, object] = {}

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        return json.dumps(response, ensure_ascii=False)

    result = CoursePlanningAgent(llm_chat=fake_chat).plan(payload)

    assert result["source"] == "llm"
    system_prompt = captured["messages"][0]["content"]
    user_prompt = captured["messages"][1]["content"]
    assert (
        course_planning_agent_module.PHASE4_RAG_PLANNING_INITIAL_SYSTEM_MAX_UTF8_BYTES
        == 9448
    )
    assert len(system_prompt.encode("utf-8")) <= 9448
    assert user_prompt.startswith("INPUT_REQUEST=")
    request_json = user_prompt.removeprefix("INPUT_REQUEST=")
    parsed_request = json.loads(request_json)
    assert request_json == json.dumps(
        parsed_request,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    assert canonical_grounding_block_count(captured["messages"]) == 1
    assert captured["response_format"] == "json_object"
    assert captured["max_tokens"] == 2200
    assert captured["thinking_mode"] == "disabled_if_supported"


def test_competition_rag_planning_uses_compact_semantic_contract(monkeypatch):
    payload = _phase4_grounded_structure_payload()
    response = _competition_compact_structure_response()
    captured: dict[str, object] = {}

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        return json.dumps(response, ensure_ascii=False)

    settings = get_settings().model_copy(
        update={
            "app_env": "competition_local",
            "llm_provider": "none",
            "llm_max_tokens": 4096,
        }
    )
    monkeypatch.setattr(course_planning_agent_module, "get_settings", lambda: settings)

    result = CoursePlanningAgent(llm_chat=fake_chat).plan(payload)

    assert result["source"] == "llm"
    assert result["fallback_used"] is False
    assert result["course_title"] == response["course_title"]
    assert len(result["modules"]) == 4
    assert [len(module["chapters"]) for module in result["modules"]] == [2] * 4
    assert result["modules"][0]["module_id"] == "rag-module-1"
    first_chapter = result["modules"][0]["chapters"][0]
    assert first_chapter["chapter_id"] == "rag-chapter-1-1"
    assert first_chapter["chapter_goal"] == response["modules"][0]["chapters"][0][
        "chapter_goal"
    ]
    compact_first = response["modules"][0]["chapters"][0]
    assert first_chapter["key_points"] == [compact_first["key_point"]]
    assert first_chapter["acceptance_criteria"] == [
        compact_first["completion_criterion"]
    ]
    assert first_chapter["knowledge_tags"] == compact_first["knowledge_tags"]
    assert captured["max_tokens"] == 2200
    assert captured["thinking_mode"] == "disabled_if_supported"
    assert "competition.rag.planning.compact.v5" in captured["messages"][0][
        "content"
    ]


def test_compact_request_cannot_override_a_non_competition_environment(monkeypatch):
    payload = _phase4_grounded_structure_payload()
    response = minimal_valid_rag_structure("backend_developer")
    captured: dict[str, object] = {}

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        return json.dumps(response, ensure_ascii=False)

    settings = get_settings().model_copy(
        update={
            "app_env": "formal",
            "llm_provider": "none",
            "llm_max_tokens": 4096,
        }
    )
    monkeypatch.setattr(course_planning_agent_module, "get_settings", lambda: settings)

    result = CoursePlanningAgent(llm_chat=fake_chat).plan(
        payload,
        competition_compact=True,
    )

    assert result["source"] == "llm"
    assert "competition.rag.planning.compact.v5" not in captured["messages"][0][
        "content"
    ]


def test_competition_rag_planning_node_uses_compact_scalar_contract(monkeypatch):
    payload = _phase4_grounded_node_payload()
    seed = minimal_valid_rag_node(
        "backend_developer",
        module_index=1,
        chapter_index=1,
    )
    response = _competition_compact_node_response()
    calls: list[dict[str, object]] = []

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        return json.dumps(response, ensure_ascii=False)

    settings = get_settings().model_copy(
        update={
            "app_env": "competition_local",
            "llm_provider": "none",
            "llm_max_tokens": 4096,
        }
    )
    monkeypatch.setattr(course_planning_agent_module, "get_settings", lambda: settings)

    result = CoursePlanningAgent(llm_chat=fake_chat).plan_node(
        payload,
        module_index=1,
        chapter_index=1,
        expected_node=seed,
    )

    assert len(calls) == 1
    assert result["source"] == "llm"
    assert result["fallback_used"] is False
    chapter = result["chapter"]
    assert chapter["chapter_id"] == seed["chapter_id"]
    assert chapter["chapter_index"] == seed["chapter_index"]
    assert chapter["chapter_title"] == response["chapter_title"]
    assert chapter["key_points"] == [response["key_point"]]
    assert chapter["lecture_note_requirements"] == [
        response["lecture_note_requirement"]
    ]
    assert chapter["acceptance_criteria"] == [response["acceptance_criterion"]]
    assert chapter["knowledge_tags"] == [response["knowledge_tag"]]
    assert calls[0]["max_tokens"] == 2200
    assert "competition.rag.planning.node.compact.v1" in calls[0]["messages"][0][
        "content"
    ]
    node_request = json.loads(calls[0]["messages"][1]["content"])["planning_node"]
    assert set(node_request["semantic_seed"]) == {
        "chapter_title",
        "chapter_goal",
        "knowledge_tags",
    }
    assert "chapter_seed" not in node_request


@pytest.mark.parametrize(
    "learner_segment",
    ("beginner", "backend_developer", "knowledge_operator"),
)
def test_competition_compact_structure_accepts_all_three_segments(
    monkeypatch,
    learner_segment,
):
    payload = _phase4_grounded_structure_payload()
    payload["learner_segment"] = learner_segment
    response = _competition_compact_structure_response(learner_segment)

    async def fake_chat(**kwargs):
        return json.dumps(response, ensure_ascii=False)

    settings = get_settings().model_copy(
        update={
            "app_env": "competition_local",
            "llm_provider": "none",
            "llm_max_tokens": 4096,
        }
    )
    monkeypatch.setattr(course_planning_agent_module, "get_settings", lambda: settings)

    result = CoursePlanningAgent(llm_chat=fake_chat).plan(payload)

    assert result["source"] == "llm"
    assert result["learner_segment"] == learner_segment
    assert all(
        chapter["learner_segment"] == learner_segment
        for module in result["modules"]
        for chapter in module["chapters"]
    )


@pytest.mark.parametrize(
    "learner_segment",
    ("beginner", "backend_developer", "knowledge_operator"),
)
def test_competition_compact_prompt_exact_shape_is_valid_for_each_persona(
    learner_segment: str,
) -> None:
    prompt = compact_structure_system_prompt(learner_segment)
    exact_shape = json.loads(prompt.partition("EXACT_SHAPE=")[2])

    CompetitionCompactPlanningStructure.model_validate(exact_shape)
    assert "course_summary must contain 20 to 100 characters" in prompt
    assert (
        "course_goal, difficulty_progression, learning_path_summary, module_goal, "
        "chapter_goal, and completion_criterion must contain 8 to 100 characters"
        in prompt
    )
    assert (
        compact_structure_tag_cover_issue(
            exact_shape,
            learner_segment=learner_segment,
        )
        is False
    )


@pytest.mark.parametrize(
    ("mutate", "error_path"),
    (
        (lambda payload: payload.pop("course_goal"), "course_goal"),
        (lambda payload: payload.__setitem__("private_reasoning", "hidden"), "<extra>"),
    ),
)
def test_competition_compact_structure_repairs_once_then_fails_closed(
    monkeypatch,
    mutate,
    error_path,
):
    payload = _phase4_grounded_structure_payload()
    response = _competition_compact_structure_response()
    mutate(response)
    calls: list[dict[str, object]] = []
    traces: list[dict[str, object]] = []

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        traces.append(
            {
                "provider": "offline",
                "model": "offline",
                "attempt_count": 1,
                "retry_count": 0,
                "repair_count": 0,
                "partial_output": False,
                "partial_recovered": False,
                "output_complete": True,
                "error_code": None,
                "output_sha256": None,
                "output_bytes": None,
            }
        )
        return json.dumps(response, ensure_ascii=False)

    settings = get_settings().model_copy(
        update={
            "app_env": "competition_local",
            "llm_provider": "none",
            "llm_max_tokens": 4096,
        }
    )
    monkeypatch.setattr(course_planning_agent_module, "get_settings", lambda: settings)

    token = llm_service.activate_llm_trace_collection(traces)
    try:
        result = CoursePlanningAgent(llm_chat=fake_chat).plan(payload)
    finally:
        llm_service.reset_llm_trace_collection(token)

    assert result["source"] == "fallback"
    assert result["fallback_used"] is True
    assert len(calls) == 2
    metadata = traces[0]["structured_output_metadata"]
    assert metadata["validation_status"] == "failed"
    assert any(error_path in path for path in metadata["validation_field_paths"])


def test_competition_compact_structure_repairs_short_module_goal_once(
    monkeypatch,
) -> None:
    payload = _phase4_grounded_structure_payload()
    invalid = _competition_compact_structure_response()
    invalid["modules"][2]["module_goal"] = "复盘"
    repaired = _competition_compact_structure_response()
    repaired["modules"][2]["module_goal"] = "完成检索评估与质量复盘"
    responses = iter((invalid, repaired))
    calls: list[dict[str, object]] = []
    traces: list[dict[str, object]] = []

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        response = json.dumps(next(responses), ensure_ascii=False)
        llm_service._record_llm_trace(
            provider="offline",
            model="offline",
            attempt_count=1,
            retry_count=0,
            started_at=datetime.now(timezone.utc),
            status_code=200,
            finish_reason="stop",
            partial_output=False,
            output_complete=True,
            error_code=None,
            content=response,
        )
        return response

    settings = get_settings().model_copy(
        update={
            "app_env": "competition_local",
            "llm_provider": "none",
            "llm_max_tokens": 4096,
        }
    )
    monkeypatch.setattr(course_planning_agent_module, "get_settings", lambda: settings)

    token = llm_service.activate_llm_trace_collection(traces)
    try:
        result = CoursePlanningAgent(llm_chat=fake_chat).plan(payload)
    finally:
        llm_service.reset_llm_trace_collection(token)

    assert result["source"] == "llm"
    assert result["fallback_used"] is False
    assert len(calls) == 2
    assert result["modules"][2]["module_goal"] == "完成检索评估与质量复盘"
    repair_payload = json.loads(calls[1]["messages"][1]["content"])
    assert repair_payload["repair"] == {
        "classification": "schema_validation_error",
        "error_count": 1,
        "errors": [
            {
                "field_path": ["modules", 2, "module_goal"],
                "error_type": "string_too_short",
            }
        ],
    }
    assert "INPUT_REQUEST" not in calls[1]["messages"][1]["content"]
    assert traces[0]["partial_output"] is True
    assert traces[0]["partial_recovered"] is True
    assert traces[1]["repair_count"] == 1
    assert traces[1]["structured_output_metadata"] == {
        "contract_version": "competition.rag.planning.compact.v5",
        "normalizer_transformations": [
            "assign_frozen_module_and_chapter_identity",
            "wrap_semantic_scalars_as_single_item_lists",
            "derive_fixed_segment_runtime_fields",
        ],
        "validation_status": "passed",
    }


def test_competition_compact_structure_repairs_short_course_summary_once(
    monkeypatch,
) -> None:
    payload = _phase4_grounded_structure_payload()
    invalid = _competition_compact_structure_response()
    invalid["course_summary"] = "x" * 17
    repaired = _competition_compact_structure_response()
    repaired["course_summary"] = "x" * 20
    responses = iter((invalid, repaired))
    calls: list[dict[str, object]] = []
    traces: list[dict[str, object]] = []

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        response = json.dumps(next(responses), ensure_ascii=False)
        llm_service._record_llm_trace(
            provider="offline",
            model="offline",
            attempt_count=1,
            retry_count=0,
            started_at=datetime.now(timezone.utc),
            status_code=200,
            finish_reason="stop",
            partial_output=False,
            output_complete=True,
            error_code=None,
            content=response,
        )
        return response

    settings = get_settings().model_copy(
        update={
            "app_env": "competition_local",
            "llm_provider": "none",
            "llm_max_tokens": 4096,
        }
    )
    monkeypatch.setattr(course_planning_agent_module, "get_settings", lambda: settings)

    token = llm_service.activate_llm_trace_collection(traces)
    try:
        result = CoursePlanningAgent(llm_chat=fake_chat).plan(payload)
    finally:
        llm_service.reset_llm_trace_collection(token)

    assert result["source"] == "llm"
    assert result["fallback_used"] is False
    assert result["course_summary"] == "x" * 20
    assert len(calls) == 2
    repair_payload = json.loads(calls[1]["messages"][1]["content"])
    assert repair_payload["repair"] == {
        "classification": "schema_validation_error",
        "error_count": 1,
        "errors": [
            {
                "field_path": ["course_summary"],
                "error_type": "string_too_short",
            }
        ],
    }
    assert traces[1]["repair_count"] == 1


def test_competition_compact_structure_short_course_summary_repair_fails_closed(
    monkeypatch,
) -> None:
    payload = _phase4_grounded_structure_payload()
    invalid = _competition_compact_structure_response()
    invalid["course_summary"] = "x" * 17
    calls: list[dict[str, object]] = []

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        return json.dumps(invalid, ensure_ascii=False)

    settings = get_settings().model_copy(
        update={
            "app_env": "competition_local",
            "llm_provider": "none",
            "llm_max_tokens": 4096,
        }
    )
    monkeypatch.setattr(course_planning_agent_module, "get_settings", lambda: settings)

    result = CoursePlanningAgent(llm_chat=fake_chat).plan(payload)

    assert result["source"] == "fallback"
    assert result["fallback_used"] is True
    assert len(calls) == 2


def test_competition_compact_structure_repair_still_short_fails_closed(
    monkeypatch,
) -> None:
    payload = _phase4_grounded_structure_payload()
    invalid = _competition_compact_structure_response()
    invalid["modules"][2]["module_goal"] = "复盘"
    calls: list[dict[str, object]] = []

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        return json.dumps(invalid, ensure_ascii=False)

    settings = get_settings().model_copy(
        update={
            "app_env": "competition_local",
            "llm_provider": "none",
            "llm_max_tokens": 4096,
        }
    )
    monkeypatch.setattr(course_planning_agent_module, "get_settings", lambda: settings)

    result = CoursePlanningAgent(llm_chat=fake_chat).plan(payload)

    assert result["source"] == "fallback"
    assert result["fallback_used"] is True
    assert len(calls) == 2


def test_competition_compact_structure_rejects_a_cover_over_six_chapters(
    monkeypatch,
):
    payload = _phase4_grounded_structure_payload()
    response = _competition_compact_structure_response()
    singleton_tags = (
        "document_loading",
        "text_chunking",
        "vector_embedding",
        "retrieval",
        "prompt_assembly",
        "answer_generation",
        "source_attribution_display",
        "effect_evaluation",
    )
    for index, chapter in enumerate(
        chapter
        for module in response["modules"]
        for chapter in module["chapters"]
    ):
        chapter["knowledge_tags"] = [singleton_tags[index]]
    traces: list[dict[str, object]] = []

    async def fake_chat(**_kwargs):
        traces.append(
            {
                "provider": "offline",
                "model": "offline",
                "attempt_count": 1,
                "retry_count": 0,
                "repair_count": 0,
                "partial_output": False,
                "partial_recovered": False,
                "output_complete": True,
                "error_code": None,
                "output_sha256": "a" * 64,
                "output_bytes": 100,
            }
        )
        return json.dumps(response, ensure_ascii=False)

    settings = get_settings().model_copy(
        update={
            "app_env": "competition_local",
            "llm_provider": "none",
            "llm_max_tokens": 4096,
        }
    )
    monkeypatch.setattr(course_planning_agent_module, "get_settings", lambda: settings)

    token = llm_service.activate_llm_trace_collection(traces)
    try:
        result = CoursePlanningAgent(llm_chat=fake_chat).plan(payload)
    finally:
        llm_service.reset_llm_trace_collection(token)

    assert result["source"] == "fallback"
    assert result["fallback_used"] is True
    metadata = traces[0]["structured_output_metadata"]
    assert metadata["validation_error_types"] == {
        "compact_structure_tag_cover_invalid": 1,
    }
    assert metadata["validation_field_paths"] == ["modules"]


def test_competition_compact_structure_tag_cover_uses_an_exact_six_chapter_search():
    response = _competition_compact_structure_response("beginner")
    tag_pairs = (
        ("document_loading",),
        ("text_chunking",),
        ("vector_embedding", "retrieval"),
        ("retrieval", "rag_overview"),
        ("prompt_assembly", "answer_generation"),
        ("document_loading", "text_chunking"),
        ("document_loading", "source_attribution_display"),
        ("answer_generation", "effect_evaluation"),
    )
    for chapter, tags in zip(
        (
            chapter
            for module in response["modules"]
            for chapter in module["chapters"]
        ),
        tag_pairs,
        strict=True,
    ):
        chapter["knowledge_tags"] = list(tags)

    assert (
        compact_structure_tag_cover_issue(
            response,
            learner_segment="beginner",
        )
        is False
    )


@pytest.mark.parametrize(
    ("learner_segment", "completion_tags"),
    [
        ("backend_developer", ("service_deployment",)),
        (
            "knowledge_operator",
            ("knowledge_operations", "permission_boundaries"),
        ),
    ],
)
def test_competition_compact_structure_requires_persona_completion_tag_cover(
    learner_segment: str,
    completion_tags: tuple[str, ...],
) -> None:
    response = _competition_compact_structure_response(learner_segment)
    for module in response["modules"]:
        for chapter in module["chapters"]:
            chapter["knowledge_tags"] = [
                tag
                for tag in chapter["knowledge_tags"]
                if tag not in completion_tags
            ] or ["retrieval"]

    assert (
        compact_structure_tag_cover_issue(
            response,
            learner_segment=learner_segment,
        )
        is True
    )

    spare_chapters = [
        chapter
        for module in response["modules"]
        for chapter in module["chapters"]
    ][4 : 4 + len(completion_tags)]
    for chapter, completion_tag in zip(
        spare_chapters,
        completion_tags,
        strict=True,
    ):
        chapter["knowledge_tags"] = [completion_tag]

    assert (
        compact_structure_tag_cover_issue(
            response,
            learner_segment=learner_segment,
        )
        is False
    )


def test_competition_compact_structure_rejects_duplicate_chapter_tags():
    response = _competition_compact_structure_response()
    response["modules"][0]["chapters"][0]["knowledge_tags"] = [
        "retrieval",
        "retrieval",
    ]

    with pytest.raises(ValidationError):
        CompetitionCompactPlanningStructure.model_validate(response)


def test_competition_compact_structure_records_semantic_adapter_metadata(monkeypatch):
    payload = _phase4_grounded_structure_payload()
    response = _competition_compact_structure_response()
    traces: list[dict[str, object]] = []

    async def fake_chat(**kwargs):
        traces.append(
            {
                "provider": "offline",
                "model": "offline",
                "attempt_count": 1,
                "retry_count": 0,
                "repair_count": 0,
                "partial_output": False,
                "partial_recovered": False,
                "output_complete": True,
                "error_code": None,
                "output_sha256": None,
                "output_bytes": None,
            }
        )
        return json.dumps(response, ensure_ascii=False)

    settings = get_settings().model_copy(
        update={
            "app_env": "competition_local",
            "llm_provider": "none",
            "llm_max_tokens": 4096,
        }
    )
    monkeypatch.setattr(course_planning_agent_module, "get_settings", lambda: settings)

    token = llm_service.activate_llm_trace_collection(traces)
    try:
        result = CoursePlanningAgent(llm_chat=fake_chat).plan(payload)
    finally:
        llm_service.reset_llm_trace_collection(token)

    assert result["source"] == "llm"
    assert traces[0]["structured_output_metadata"] == {
        "contract_version": "competition.rag.planning.compact.v5",
        "normalizer_transformations": [
            "assign_frozen_module_and_chapter_identity",
            "wrap_semantic_scalars_as_single_item_lists",
            "derive_fixed_segment_runtime_fields",
        ],
        "validation_status": "passed",
    }


def test_phase4_rag_structure_truncation_repairs_with_same_contract_and_grounding(
    monkeypatch,
):
    payload = _phase4_grounded_structure_payload()
    repaired = minimal_valid_rag_structure("backend_developer")
    truncated = '{"course_title":"RAG build","modules":['
    responses = iter([truncated, json.dumps(repaired, ensure_ascii=False)])
    calls: list[dict[str, object]] = []

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        return next(responses)

    monkeypatch.setattr(
        course_planning_agent_module,
        "llm_finish_reason_for_content",
        lambda content: "length" if content == truncated else "stop",
    )

    result = CoursePlanningAgent(llm_chat=fake_chat).plan(payload)

    assert result["source"] == "llm"
    assert len(calls) == 2
    contract = rag_structure_contract_bundle("backend_developer")
    contract_sha = f"CONTRACT_SHA256={contract.contract_sha256}"
    assert contract_sha in calls[0]["messages"][0]["content"]
    assert contract_sha in calls[1]["messages"][0]["content"]
    identity_line = (
        'learner_segment="backend_developer"->TOP.learner_segment,'
        "MODULE[*].CHAPTER[*].learner_segment"
    )
    assert identity_line in calls[0]["messages"][0]["content"]
    assert identity_line in calls[1]["messages"][0]["content"]
    assert "CORRECTION_ACTIONS=" not in calls[0]["messages"][0]["content"]
    assert "CORRECTION_ACTIONS=" not in calls[1]["messages"][0]["content"]
    assert "LIMITS=canonical_utf8<=5000" in calls[0]["messages"][0]["content"]
    assert "Discard the truncated fragment" in calls[1]["messages"][0]["content"]
    assert "shorter complete replacement" in calls[1]["messages"][0]["content"]
    assert "REPAIR_CLASSIFICATION=truncation" in calls[1]["messages"][0]["content"]
    assert "REPAIR_RULES=truncation:" in calls[1]["messages"][0]["content"]
    assert "missing:" not in calls[1]["messages"][0]["content"]
    assert len(calls[1]["messages"][0]["content"].encode("utf-8")) <= 9448
    assert canonical_grounding_block_count(calls[0]["messages"]) == 1
    assert canonical_grounding_block_count(calls[1]["messages"]) == 1
    assert calls[0]["messages"] != calls[1]["messages"]
    repair_payload = json.loads(calls[1]["messages"][1]["content"])
    assert repair_payload["evidence_generation"] == payload["evidence_generation"]
    assert repair_payload["repair"] == {
        "classification": "truncation",
        "error_count": 0,
        "errors": [],
    }
    assert calls[0]["max_tokens"] == calls[1]["max_tokens"] == 2200
    assert [call["thinking_mode"] for call in calls] == [
        "disabled_if_supported",
        "disabled_if_supported",
    ]


def test_grounded_structure_empty_transport_truncation_uses_single_repair():
    payload = _phase4_grounded_structure_payload()
    repaired = minimal_valid_rag_structure("backend_developer")
    calls: list[dict[str, object]] = []

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            raise LLMEmptyResponseError(
                "LLM service returned empty content",
                finish_reason="length",
                partial_output=True,
                attempt_count=1,
                retry_count=0,
            )
        return json.dumps(repaired, ensure_ascii=False)

    result = CoursePlanningAgent(llm_chat=fake_chat).plan(payload)

    assert result["source"] == "llm"
    assert len(calls) == 2
    assert canonical_grounding_block_count(calls[0]["messages"]) == 1
    assert canonical_grounding_block_count(calls[1]["messages"]) == 1
    repair_system = calls[1]["messages"][0]["content"]
    assert "Discard the truncated fragment" in repair_system
    assert "shorter complete replacement" in repair_system
    repair_payload = json.loads(calls[1]["messages"][1]["content"])
    assert repair_payload["evidence_generation"] == payload["evidence_generation"]
    assert repair_payload["repair"] == {
        "classification": "truncation",
        "error_count": 0,
        "errors": [],
    }
    assert calls[0]["max_tokens"] == calls[1]["max_tokens"] == 2200


@pytest.mark.parametrize(
    ("payload", "finish_reason"),
    [
        (_phase4_rag_payload(), "length"),
        (_phase4_grounded_structure_payload(), "stop"),
    ],
)
def test_empty_response_does_not_repair_outside_grounded_transport_truncation(
    payload,
    finish_reason,
):
    calls: list[dict[str, object]] = []

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        raise LLMEmptyResponseError(
            "LLM service returned empty content",
            finish_reason=finish_reason,
            partial_output=True,
            attempt_count=1,
            retry_count=0,
        )

    result = CoursePlanningAgent(llm_chat=fake_chat).plan(payload)

    assert result["source"] == "fallback"
    assert result["fallback_used"] is True
    assert len(calls) == 1


def test_phase4_rag_structure_over_envelope_response_is_repaired():
    payload = _phase4_rag_payload()
    oversized = minimal_valid_rag_structure("backend_developer")
    oversized["course_summary"] = "x" * 5001
    repaired = minimal_valid_rag_structure("backend_developer")
    responses = iter(
        [
            json.dumps(oversized, ensure_ascii=False),
            json.dumps(repaired, ensure_ascii=False),
        ]
    )
    calls: list[dict[str, object]] = []

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        return next(responses)

    result = CoursePlanningAgent(llm_chat=fake_chat).plan(payload)

    assert result["source"] == "llm"
    assert len(calls) == 2
    repair = json.loads(calls[1]["messages"][1]["content"])["repair"]
    assert repair["classification"] == "schema_validation_error"
    assert {
        (tuple(item["field_path"]), item["error_type"])
        for item in repair["errors"]
    } == {
        (("course_summary",), "string_too_long"),
        ((), "structure_output_too_large"),
    }


def test_phase4_rag_structure_rejects_short_acceptance_criteria():
    invalid = minimal_valid_rag_structure("backend_developer")
    invalid["modules"][0]["chapters"][0]["acceptance_criteria"] = ["bad"]

    with pytest.raises(ValidationError) as exc_info:
        RagCoursePlanningResponse.model_validate(invalid)

    assert {
        (tuple(error["loc"]), error["type"])
        for error in exc_info.value.errors()
    } == {
        (("modules", 0, "chapters", 0, "acceptance_criteria", 0), "string_too_short")
    }


def test_phase4_rag_short_acceptance_criteria_is_repaired_before_package():
    payload = _phase4_rag_payload()
    invalid = minimal_valid_rag_structure("backend_developer")
    invalid["modules"][0]["chapters"][0]["acceptance_criteria"] = ["bad"]
    repaired = minimal_valid_rag_structure("backend_developer")
    responses = iter(
        [
            json.dumps(invalid, ensure_ascii=False),
            json.dumps(repaired, ensure_ascii=False),
        ]
    )
    calls: list[dict[str, object]] = []

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        return next(responses)

    result = CoursePlanningAgent(llm_chat=fake_chat).plan(payload)

    assert result["source"] == "llm"
    assert len(calls) == 2
    repair = json.loads(calls[1]["messages"][1]["content"])["repair"]
    assert repair["classification"] == "schema_validation_error"
    assert repair["errors"] == [
        {
            "field_path": [
                "modules",
                0,
                "chapters",
                0,
                "acceptance_criteria",
                0,
            ],
            "error_type": "string_too_short",
        }
    ]


def test_phase4_rag_initial_prefix_does_not_duplicate_schema_fields_or_enum():
    prefix = course_planning_agent_module.PHASE4_RAG_PLANNING_PROMPT

    assert "The object must contain" not in prefix
    assert "Allowed knowledge_tags:" not in prefix
    assert "rag_overview" not in prefix
    assert "exactly four modules" not in prefix
    assert "fixed knowledge_tags declared by the request/contract" in prefix


def test_phase4_rag_missing_provider_fields_repairs_before_defaults_are_applied():
    payload = _phase4_rag_payload()
    invalid = minimal_valid_rag_structure("backend_developer")
    invalid.pop("course_goal")
    invalid.pop("difficulty")
    invalid.pop("prerequisites")
    invalid.pop("source")
    invalid.pop("fallback_used")
    invalid["modules"][0].pop("module_index")
    invalid["modules"][0]["chapters"][0].pop("chapter_index")
    invalid["modules"][0]["chapters"][0].pop("slide_requirements")
    invalid["modules"][0]["chapters"][0].pop("expected_deliverable")
    repaired = minimal_valid_rag_structure("backend_developer")
    responses = iter(
        [json.dumps(invalid, ensure_ascii=False), json.dumps(repaired, ensure_ascii=False)]
    )
    calls: list[dict[str, object]] = []

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        return next(responses)

    result = CoursePlanningAgent(llm_chat=fake_chat).plan(payload)

    assert result["source"] == "llm"
    assert len(calls) == 2
    repair = json.loads(calls[1]["messages"][1]["content"])["repair"]
    errors = {
        (tuple(item["field_path"]), item["error_type"])
        for item in repair["errors"]
    }
    assert repair["classification"] == "schema_validation_error"
    assert repair["error_count"] == len(errors) == 9
    assert errors == {
        (("course_goal",), "missing"),
        (("difficulty",), "missing"),
        (("prerequisites",), "missing"),
        (("source",), "missing"),
        (("fallback_used",), "missing"),
        (("modules", 0, "module_index"), "missing"),
        (("modules", 0, "chapters", 0, "chapter_index"), "missing"),
        (("modules", 0, "chapters", 0, "slide_requirements"), "missing"),
        (("modules", 0, "chapters", 0, "expected_deliverable"), "missing"),
    }


def test_phase4_rag_identity_and_false_llm_claim_enter_safe_repair():
    payload = _phase4_rag_payload()
    invalid = minimal_valid_rag_structure("backend_developer")
    invalid["source"] = "fallback"
    invalid["fallback_used"] = True
    invalid["modules"][0]["module_index"] = 2
    invalid["modules"][0]["module_id"] = "arbitrary-module"
    invalid["modules"][0]["chapters"][0]["chapter_index"] = 2
    invalid["modules"][0]["chapters"][0]["chapter_id"] = "arbitrary-chapter"
    invalid["modules"][0]["chapters"][0]["learner_segment"] = "beginner"
    repaired = minimal_valid_rag_structure("backend_developer")
    responses = iter(
        [json.dumps(invalid, ensure_ascii=False), json.dumps(repaired, ensure_ascii=False)]
    )
    calls: list[dict[str, object]] = []

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        return next(responses)

    result = CoursePlanningAgent(llm_chat=fake_chat).plan(payload)

    assert result["source"] == "llm"
    errors = {
        (tuple(item["field_path"]), item["error_type"])
        for item in json.loads(calls[1]["messages"][1]["content"])["repair"]["errors"]
    }
    assert errors == {
        (("source",), "value_mismatch"),
        (("fallback_used",), "value_mismatch"),
        (("modules", 0, "module_index"), "value_mismatch"),
        (("modules", 0, "module_id"), "value_mismatch"),
        (("modules", 0, "chapters", 0, "chapter_index"), "value_mismatch"),
        (("modules", 0, "chapters", 0, "chapter_id"), "value_mismatch"),
        (("modules", 0, "chapters", 0, "learner_segment"), "value_mismatch"),
    }


def test_phase4_rag_node_missing_defaulted_fields_enters_repair():
    payload = _phase4_grounded_node_payload()
    expected_node = minimal_valid_rag_node(
        "backend_developer",
        module_index=1,
        chapter_index=1,
    )
    invalid = deepcopy(expected_node)
    for field_name in (
        "chapter_index",
        "key_points",
        "slide_requirements",
        "expected_deliverable",
    ):
        invalid.pop(field_name)
    responses = iter(
        [
            json.dumps(invalid, ensure_ascii=False),
            json.dumps(expected_node, ensure_ascii=False),
        ]
    )
    calls: list[dict[str, object]] = []

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        return next(responses)

    result = CoursePlanningAgent(llm_chat=fake_chat).plan_node(
        payload,
        module_index=1,
        chapter_index=1,
        expected_node=expected_node,
    )

    assert result["source"] == "llm"
    repair = json.loads(calls[1]["messages"][1]["content"])["repair"]
    assert repair["error_count"] == 4
    assert {
        (tuple(item["field_path"]), item["error_type"])
        for item in repair["errors"]
    } == {
        (("chapter_index",), "missing"),
        (("key_points",), "missing"),
        (("slide_requirements",), "missing"),
        (("expected_deliverable",), "missing"),
    }


def test_phase4_rag_node_planning_requests_only_current_node_contract():
    payload = _phase4_grounded_node_payload()
    expected_node = minimal_valid_rag_node(
        "backend_developer",
        module_index=1,
        chapter_index=1,
    )
    captured: dict[str, object] = {}

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        return json.dumps(expected_node, ensure_ascii=False)

    result = CoursePlanningAgent(llm_chat=fake_chat).plan_node(
        payload,
        module_index=1,
        chapter_index=1,
        expected_node=expected_node,
    )

    assert result["source"] == "llm"
    assert result["fallback_used"] is False
    assert result["chapter"] == expected_node
    messages = captured["messages"]
    assert canonical_grounding_block_count(messages) == 1
    assert "RESPONSE_KIND=node" in messages[0]["content"]
    assert "RESPONSE_KIND=structure" not in messages[0]["content"]
    request_payload = json.loads(messages[1]["content"])
    assert set(request_payload) == {"evidence_generation", "planning_node"}
    assert request_payload["planning_node"] == {
        "module_index": 1,
        "chapter_index": 1,
        "chapter_id": expected_node["chapter_id"],
        "learner_segment": "backend_developer",
        "chapter_seed": expected_node,
    }
    assert captured["max_tokens"] == 2200
    assert captured["thinking_mode"] == "disabled_if_supported"


def test_phase4_rag_node_truncation_repairs_with_same_contract_and_grounding(
    monkeypatch,
):
    payload = _phase4_grounded_node_payload()
    expected_node = minimal_valid_rag_node(
        "backend_developer",
        module_index=1,
        chapter_index=1,
    )
    length_limited_node = {**expected_node, "chapter_title": "length-finished-node"}
    length_limited_json = json.dumps(length_limited_node, ensure_ascii=False)
    responses = iter(
        [length_limited_json, json.dumps(expected_node, ensure_ascii=False)]
    )
    calls: list[dict[str, object]] = []

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        return next(responses)

    monkeypatch.setattr(
        course_planning_agent_module,
        "llm_finish_reason_for_content",
        lambda content: "length" if content == length_limited_json else "stop",
    )
    result = CoursePlanningAgent(llm_chat=fake_chat).plan_node(
        payload,
        module_index=1,
        chapter_index=1,
        expected_node=expected_node,
    )

    assert result["source"] == "llm"
    assert len(calls) == 2
    contract = rag_node_contract_bundle(
        "backend_developer",
        module_index=1,
        chapter_index=1,
    )
    contract_sha = f"CONTRACT_SHA256={contract.contract_sha256}"
    assert contract_sha in calls[0]["messages"][0]["content"]
    assert contract_sha in calls[1]["messages"][0]["content"]
    assert canonical_grounding_block_count(calls[0]["messages"]) == 1
    assert canonical_grounding_block_count(calls[1]["messages"]) == 1
    repair_payload = json.loads(calls[1]["messages"][1]["content"])
    assert repair_payload["evidence_generation"] == payload["evidence_generation"]
    assert repair_payload["repair"]["classification"] == "truncation"
    assert calls[0]["max_tokens"] == calls[1]["max_tokens"] == 2200
    assert [call["thinking_mode"] for call in calls] == [
        "disabled_if_supported",
        "disabled_if_supported",
    ]


def test_phase4_rag_node_over_length_response_is_repaired():
    payload = _phase4_grounded_node_payload()
    expected_node = minimal_valid_rag_node(
        "backend_developer",
        module_index=1,
        chapter_index=1,
    )
    oversized = dict(expected_node)
    oversized["chapter_goal"] = "x" * 2200
    responses = iter(
        [
            json.dumps(oversized, ensure_ascii=False),
            json.dumps(expected_node, ensure_ascii=False),
        ]
    )
    calls: list[dict[str, object]] = []

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        return next(responses)

    result = CoursePlanningAgent(llm_chat=fake_chat).plan_node(
        payload,
        module_index=1,
        chapter_index=1,
        expected_node=expected_node,
    )

    assert result["source"] == "llm"
    repair_payload = json.loads(calls[1]["messages"][1]["content"])
    assert repair_payload["repair"] == {
        "classification": "schema_validation_error",
        "error_count": 2,
        "errors": [
            {
                "field_path": ["chapter_goal"],
                "error_type": "string_too_long",
            },
            {"field_path": [], "error_type": "node_output_too_large"},
        ],
    }


def test_phase4_rag_node_repair_preserves_supplied_stable_identity():
    payload = _phase4_grounded_node_payload()
    expected_node = {
        **minimal_valid_rag_node(
            "backend_developer",
            module_index=1,
            chapter_index=1,
        ),
        "chapter_id": "catalog-chapter-id",
    }
    wrong_identity = {**expected_node, "chapter_id": "different-id"}
    responses = iter(
        [
            json.dumps(wrong_identity, ensure_ascii=False),
            json.dumps(expected_node, ensure_ascii=False),
        ]
    )
    calls: list[dict[str, object]] = []
    traces: list[dict[str, object]] = []

    async def fake_chat(**kwargs):
        is_repair = bool(calls)
        calls.append(kwargs)
        traces.append(
            {
                "provider": "offline",
                "model": "offline",
                "attempt_count": 1,
                "retry_count": 0,
                "repair_count": 1 if is_repair else 0,
                "partial_output": False,
                "partial_recovered": False,
                "output_complete": True,
                "error_code": None,
            }
        )
        return next(responses)

    trace_token = llm_service.activate_llm_trace_collection(traces)
    try:
        result = CoursePlanningAgent(llm_chat=fake_chat).plan_node(
            payload,
            module_index=1,
            chapter_index=1,
            expected_node=expected_node,
        )
    finally:
        llm_service.reset_llm_trace_collection(trace_token)

    assert result["chapter"]["chapter_id"] == "catalog-chapter-id"
    repair_payload = json.loads(calls[1]["messages"][1]["content"])
    assert repair_payload["repair"]["errors"] == [
        {"field_path": ["chapter_id"], "error_type": "value_mismatch"}
    ]
    assert '"chapter_id":"catalog-chapter-id"' in calls[1]["messages"][0]["content"]
    assert traces[0]["partial_output"] is True
    assert traces[0]["partial_recovered"] is True
    assert traces[0]["output_complete"] is True
    assert traces[0]["error_code"] == "schema_validation_failed"
    assert traces[1]["repair_count"] == 1


def test_phase4_rag_node_repair_failure_keeps_provider_bodies_private(caplog):
    payload = _phase4_grounded_node_payload()
    expected_node = minimal_valid_rag_node(
        "backend_developer",
        module_index=1,
        chapter_index=1,
    )
    invalid_initial = {
        **expected_node,
        "INITIAL_NODE_RESPONSE_PRIVATE_MARKER": True,
    }
    invalid_repair = {
        **expected_node,
        "REPAIR_NODE_RESPONSE_PRIVATE_MARKER": True,
    }
    responses = iter(
        [
            json.dumps(invalid_initial, ensure_ascii=False),
            json.dumps(invalid_repair, ensure_ascii=False),
        ]
    )
    calls: list[dict[str, object]] = []

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        return next(responses)

    with caplog.at_level(logging.DEBUG):
        with pytest.raises(CoursePlanningError) as exc_info:
            CoursePlanningAgent(llm_chat=fake_chat).plan_node(
                payload,
                module_index=1,
                chapter_index=1,
                expected_node=expected_node,
            )

    repair_payload = json.loads(calls[1]["messages"][1]["content"])
    assert repair_payload["repair"]["errors"] == [
        {"field_path": ["<extra>"], "error_type": "extra_forbidden"}
    ]
    safe_text = (
        str(exc_info.value)
        + str(exc_info.value.__dict__)
        + calls[1]["messages"][0]["content"]
        + json.dumps(repair_payload["repair"], ensure_ascii=False)
        + caplog.text
        + "".join(str(record.__dict__) for record in caplog.records)
    )
    _fail_if_private_marker_present(
        safe_text,
        (
            "INITIAL_NODE_RESPONSE_PRIVATE_MARKER",
            "REPAIR_NODE_RESPONSE_PRIVATE_MARKER",
        ),
        error_code="planning_node_privacy_scan_failed",
    )


def test_phase4_rag_repair_uses_same_contract_safe_errors_and_one_grounding_block(
    caplog,
):
    payload = _phase4_rag_payload()
    payload["raw_learning_goal"] = "USER_PRIVATE_REPAIR_MARKER"
    payload["evidence_generation"] = {
        "contract_version": "phase6.runtime-grounding.v1",
        "generation_unit_id": "phase4.planning.structure.v1",
        "grounding_context_sha256": "b" * 64,
        "request_grounding_sha256": "a" * 64,
        "canonical_chunks": [
            {
                "chunk_id": "knowledge://rag#retrieval",
                "content": "GROUNDING_PRIVATE_REPAIR_MARKER",
            }
        ],
        "required_points": [
            {
                "required_point_id": "point.retrieval",
                "text": "GROUNDING_REQUIRED_POINT_MARKER",
            }
        ],
    }
    invalid = minimal_valid_rag_structure("backend_developer")
    invalid["course_summary"] = "RAW_RESPONSE_PRIVATE_REPAIR_MARKER"
    invalid["EXTRA_FIELD_PATH_PRIVATE_MARKER"] = "provider-controlled field"
    invalid["prerequisites"] = "Python"
    for module in invalid["modules"]:
        module.pop("module_id")
        for chapter in module["chapters"]:
            chapter.pop("chapter_id")
            chapter.pop("estimated_minutes")
            chapter.pop("difficulty")
            chapter.pop("learner_segment")
    repaired = minimal_valid_rag_structure("backend_developer")
    responses = iter(
        [
            json.dumps(invalid, ensure_ascii=False),
            json.dumps(repaired, ensure_ascii=False),
        ]
    )
    calls = []

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        return next(responses)

    with caplog.at_level(logging.DEBUG):
        result = CoursePlanningAgent(llm_chat=fake_chat).plan(payload)

    assert result["source"] == "llm"
    assert len(calls) == 2
    initial_messages = calls[0]["messages"]
    repair_messages = calls[1]["messages"]
    assert canonical_grounding_block_count(initial_messages) == 1
    assert canonical_grounding_block_count(repair_messages) == 1
    initial_system = initial_messages[0]["content"]
    repair_system = repair_messages[0]["content"]
    contract = rag_structure_contract_bundle("backend_developer")
    contract_identity = f"CONTRACT_SHA256={contract.contract_sha256}"
    contract_block = course_planning_agent_module.render_planning_contract_block(
        contract
    )
    assert contract_identity in initial_system
    assert contract_identity in repair_system
    assert contract.minimal_example in initial_system
    assert contract.minimal_example in repair_system
    assert initial_system.endswith(contract_block)
    assert repair_system.endswith(contract_block)
    assert initial_system.count(contract.minimal_example) == 1
    assert repair_system.count(contract.minimal_example) == 1
    assert "REPAIR_CLASSIFICATION=schema_validation_error" in repair_system
    assert "REPAIR_RULES=" in repair_system
    assert "missing:" in repair_system
    assert "schema_other:" in repair_system
    assert "truncation:" not in repair_system
    assert len(repair_system.encode("utf-8")) <= 9448

    repair_payload = json.loads(repair_messages[1]["content"])
    assert repair_payload["evidence_generation"] == payload["evidence_generation"]
    safe_repair = repair_payload["repair"]
    assert safe_repair["classification"] == "schema_validation_error"
    assert safe_repair["error_count"] == 38
    errors = {
        (tuple(item["field_path"]), item["error_type"])
        for item in safe_repair["errors"]
    }
    assert (("prerequisites",), "list_type") in errors
    assert (("modules", 0, "module_id"), "missing") in errors
    assert (("modules", 3, "chapters", 1, "chapter_id"), "missing") in errors
    assert (
        ("modules", 3, "chapters", 1, "estimated_minutes"),
        "missing",
    ) in errors
    assert (("modules", 3, "chapters", 1, "difficulty"), "missing") in errors
    assert (
        ("modules", 3, "chapters", 1, "learner_segment"),
        "missing",
    ) in errors
    repair_without_grounding = {
        key: value
        for key, value in repair_payload.items()
        if key != "evidence_generation"
    }
    safe_text = (
        repair_system
        + json.dumps(repair_without_grounding, ensure_ascii=False)
        + caplog.text
        + "".join(str(record.__dict__) for record in caplog.records)
    )
    _fail_if_private_marker_present(
        safe_text,
        (
            "GROUNDING_PRIVATE_REPAIR_MARKER",
            "GROUNDING_REQUIRED_POINT_MARKER",
            "RAW_RESPONSE_PRIVATE_REPAIR_MARKER",
            "USER_PRIVATE_REPAIR_MARKER",
            "EXTRA_FIELD_PATH_PRIVATE_MARKER",
        ),
        error_code="planning_repair_privacy_scan_failed",
    )


def test_phase4_rag_planning_rejects_forbidden_nested_fields():
    payload = _phase4_rag_payload()
    response = minimal_valid_rag_structure("backend_developer")
    response["modules"][0]["chapters"][0]["chunk_id"] = "forbidden"

    calls = []

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        return json.dumps(response, ensure_ascii=False)

    result = CoursePlanningAgent(llm_chat=fake_chat).plan(payload)

    assert result["source"] == "fallback"
    assert "chunk_id" not in result["modules"][0]["chapters"][0]
    assert "exactly four" in calls[1]["messages"][0]["content"]
    repair_payload = json.loads(calls[1]["messages"][1]["content"])
    assert repair_payload["repair"]["errors"] == [
        {
            "field_path": ["modules", 0, "chapters", 0, "<extra>"],
            "error_type": "extra_forbidden",
        }
    ]
    assert "chunk_id" not in calls[1]["messages"][1]["content"]
    assert "slide_requirements=[]" in calls[1]["messages"][0]["content"]


def test_phase4_grounded_repair_failure_does_not_expose_response_body(caplog):
    payload = _phase4_rag_payload()
    payload["evidence_generation"] = {
        "contract_version": "phase6.runtime-grounding.v1",
        "generation_unit_id": "phase4.planning.structure.v1",
        "grounding_context_sha256": "b" * 64,
        "request_grounding_sha256": "a" * 64,
        "canonical_chunks": [],
        "required_points": [],
    }
    invalid = minimal_valid_rag_structure("backend_developer")
    invalid["prerequisites"] = "Python"
    responses = iter(
        [
            json.dumps(invalid, ensure_ascii=False),
            '{"REPAIR_RESPONSE_PRIVATE_MARKER":true}',
        ]
    )

    async def fake_chat(**kwargs):
        return next(responses)

    with caplog.at_level(logging.DEBUG):
        result = CoursePlanningAgent(llm_chat=fake_chat).plan(payload)

    persisted_text = (
        json.dumps(result, ensure_ascii=False)
        + caplog.text
        + "".join(str(record.__dict__) for record in caplog.records)
    )
    _fail_if_private_marker_present(
        persisted_text,
        ("REPAIR_RESPONSE_PRIVATE_MARKER",),
        error_code="planning_repair_response_privacy_scan_failed",
    )


def test_phase4_grounded_unexpected_exception_does_not_expose_traceback(caplog):
    payload = _phase4_rag_payload()
    payload["evidence_generation"] = {
        "contract_version": "phase6.runtime-grounding.v1",
        "generation_unit_id": "phase4.planning.structure.v1",
        "grounding_context_sha256": "b" * 64,
        "request_grounding_sha256": "a" * 64,
        "canonical_chunks": [],
        "required_points": [],
    }

    async def fake_chat(**kwargs):
        raise RuntimeError("UNEXPECTED_EXCEPTION_PRIVATE_MARKER")

    with caplog.at_level(logging.DEBUG):
        result = CoursePlanningAgent(llm_chat=fake_chat).plan(payload)

    persisted_text = (
        json.dumps(result, ensure_ascii=False)
        + caplog.text
        + "".join(str(record.__dict__) for record in caplog.records)
    )
    _fail_if_private_marker_present(
        persisted_text,
        ("UNEXPECTED_EXCEPTION_PRIVATE_MARKER",),
        error_code="planning_exception_privacy_scan_failed",
    )


def test_non_rag_planning_output_does_not_add_phase4_contract_fields():
    payload = _sample_payload()
    payload["raw_learning_goal"] = "我想学习 FastAPI 接口设计"
    payload["goal_recognition_result"] = {
        **payload["goal_recognition_result"],
        "topic": "FastAPI 接口设计",
    }
    result = plan_course_by_rules(payload)

    assert "learner_segment" not in result
    assert all(
        "learner_segment" not in chapter and "knowledge_tags" not in chapter
        for module in result["modules"]
        for chapter in module["chapters"]
    )


def test_non_rag_planning_llm_request_does_not_leak_phase4_fields():
    captured: dict[str, object] = {}

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        raise RuntimeError("stop after capture")

    payload = _sample_payload()
    payload["raw_learning_goal"] = "学习 FastAPI 接口设计"
    payload["goal_recognition_result"] = {
        **payload["goal_recognition_result"],
        "topic": "FastAPI 接口设计",
    }
    CoursePlanningAgent(llm_chat=fake_chat).plan(payload)

    assert "learner_segment" not in captured["messages"][1]["content"]


def _minimal_planning_json(course_title: str = "Stable JSON Course") -> str:
    modules = []
    for module_index in range(1, 4):
        chapters = []
        for chapter_index in range(1, 3):
            chapters.append(
                {
                    "chapter_index": chapter_index,
                    "chapter_title": f"Chapter {module_index}-{chapter_index}",
                    "chapter_goal": "Complete the chapter outcome.",
                    "estimated_minutes": 45,
                    "key_points": ["concept", "workflow"],
                    "difficulty": "beginner",
                    "lecture_note_requirements": ["Explain the chapter concepts."],
                    "slide_requirements": ["Present the chapter workflow."],
                    "hands_on_requirements": ["Complete the chapter exercise."],
                    "tiered_practice_requirements": ["Progress from basic to challenge."],
                    "quiz_requirements": ["Assess the chapter goal."],
                    "expected_deliverable": "A reviewable chapter artifact.",
                    "acceptance_criteria": ["The artifact demonstrates the chapter goal."],
                }
            )
        modules.append(
            {
                "module_index": module_index,
                "module_title": f"Module {module_index}",
                "module_goal": "Complete the module outcome.",
                "chapters": chapters,
            }
        )
    return json.dumps(
        {
            "course_title": course_title,
            "course_goal": "Build a stable course plan.",
            "target_audience": "Beginner learners",
            "difficulty": "beginner",
            "estimated_total_hours": 4.5,
            "difficulty_progression": "Progress from concepts to delivery.",
            "learning_path_summary": "Learn in three modules.",
            "prerequisites": ["basic computer skills"],
            "modules": modules,
            "confidence": 0.8,
            "source": "llm",
        },
        ensure_ascii=False,
    )


def test_parse_course_planning_response_strips_think_and_extracts_json():
    response_text = """
<think>hidden planning notes</think>
```json
{
  "course_title": "RAG 应用开发入门规划",
  "course_summary": "围绕 RAG 应用开发形成课程大纲。",
  "target_audience": "适合有 Python 基础的学习者。",
  "prerequisites": ["Python 基础", "HTTP API 基础"],
  "modules": [
    {
      "module_id": "module-1",
      "module_title": "基础认知",
      "module_goal": "建立 RAG 基础概念。",
      "chapters": [
        {
          "chapter_id": "chapter-1-1",
          "chapter_title": "RAG 是什么",
          "chapter_goal": "理解检索增强生成的定位。",
          "key_points": ["RAG", "检索", "生成"],
          "estimated_minutes": 40,
          "difficulty": "入门"
        },
        {
          "chapter_id": "chapter-1-2",
          "chapter_title": "应用场景",
          "chapter_goal": "识别适合 RAG 的场景。",
          "key_points": ["知识库", "问答"],
          "estimated_minutes": 40,
          "difficulty": "入门"
        }
      ]
    },
    {
      "module_id": "module-2",
      "module_title": "核心流程",
      "module_goal": "梳理 RAG 的核心流程。",
      "chapters": [
        {
          "chapter_id": "chapter-2-1",
          "chapter_title": "文档处理",
          "chapter_goal": "理解文档切分。",
          "key_points": ["切分", "元数据"],
          "estimated_minutes": 45,
          "difficulty": "入门到中级"
        },
        {
          "chapter_id": "chapter-2-2",
          "chapter_title": "向量检索",
          "chapter_goal": "理解向量检索链路。",
          "key_points": ["Embedding", "向量数据库"],
          "estimated_minutes": 45,
          "difficulty": "入门到中级"
        }
      ]
    },
    {
      "module_id": "module-3",
      "module_title": "路径规划",
      "module_goal": "形成项目学习路线。",
      "chapters": [
        {
          "chapter_id": "chapter-3-1",
          "chapter_title": "阶段产出",
          "chapter_goal": "定义学习阶段成果。",
          "key_points": ["阶段", "产出"],
          "estimated_minutes": 50,
          "difficulty": "中级"
        },
        {
          "chapter_id": "chapter-3-2",
          "chapter_title": "复盘提升",
          "chapter_goal": "规划后续提升方向。",
          "key_points": ["复盘", "优化"],
          "estimated_minutes": 50,
          "difficulty": "中级"
        }
      ]
    }
  ],
  "estimated_total_hours": 4.5,
  "difficulty_progression": "从基础概念到流程拆解再到路径规划。",
  "learning_path_summary": "按模块顺序完成课程规划。",
  "confidence": 0.86
}
```
"""

    response_text = (
        "<think>hidden planning notes</think>\n```json\n"
        + _minimal_planning_json("RAG 应用开发入门规划")
        + "\n```"
    )
    result = parse_course_planning_response(response_text)

    assert result["course_title"] == "RAG 应用开发入门规划"
    assert result["course_goal"]
    assert result["difficulty"]
    assert result["source"] == "llm"
    assert result["fallback_used"] is False
    with pytest.raises(CoursePlanningError):
        parse_course_planning_response(response_text, finish_reason="length")
    assert len(result["modules"]) == 3
    assert result["modules"][0]["module_index"] == 1
    assert len(result["modules"][0]["chapters"]) == 2
    assert result["modules"][0]["chapters"][0]["chapter_index"] == 1
    assert "<think>" not in str(result)


def test_parse_course_planning_response_rejects_missing_fields():
    with pytest.raises(CoursePlanningError):
        parse_course_planning_response('{"course_title": "RAG"}')


def test_parse_course_planning_response_rejects_llm_chapters_without_contract_fields():
    payload = json.loads(_minimal_planning_json())
    payload["modules"][0]["chapters"][0].pop("expected_deliverable")

    with pytest.raises(CoursePlanningError, match="contract"):
        parse_course_planning_response(json.dumps(payload, ensure_ascii=False))


def test_plan_course_by_rules_generates_stable_outline_without_content_or_exercises():
    result = plan_course_by_rules(_sample_payload())

    assert result["source"] == "fallback"
    assert result["fallback_used"] is True
    assert "RAG" in result["course_title"]
    assert "知识库问答" in result["course_title"]
    assert result["course_goal"]
    assert result["difficulty"] == "入门到中级"
    assert 3 <= len(result["modules"]) <= 5
    total_chapters = sum(len(module["chapters"]) for module in result["modules"])
    assert 5 <= total_chapters <= 12
    assert result["estimated_total_hours"] > 0
    for module_index, module in enumerate(result["modules"], start=1):
        assert {"module_id", "module_title", "module_goal", "chapters"} <= module.keys()
        assert module["module_index"] == module_index
        assert 2 <= len(module["chapters"]) <= 4
        for chapter_index, chapter in enumerate(module["chapters"], start=1):
            assert {
                "chapter_id",
                "chapter_title",
                "chapter_goal",
                "key_points",
                "estimated_minutes",
                "difficulty",
                "lecture_note_requirements",
                "slide_requirements",
                "hands_on_requirements",
                "tiered_practice_requirements",
                "quiz_requirements",
                "expected_deliverable",
                "acceptance_criteria",
            } <= chapter.keys()
            assert chapter["chapter_index"] == chapter_index
            assert chapter["estimated_minutes"] > 0
            assert chapter["expected_deliverable"]
            assert chapter["acceptance_criteria"]
    assert "练习题" not in str(result)
    assert "审核" not in str(result)


def test_plan_course_by_rules_builds_python_crawler_delivery_path():
    result = plan_course_by_rules(
        {
            "raw_learning_goal": "我想学习Python爬虫，并完成一次简单的爬虫测试",
            "goal_recognition_result": {
                "domain": "编程",
                "topic": "Python爬虫",
                "target_depth": "完成一次简单的爬虫测试",
                "intent_type": "项目实操",
                "confidence": 0.9,
            },
            "profile_diagnosis_result": {
                "baseline_level": "入门阶段",
                "recommended_difficulty": "入门",
                "learning_style_suggestions": ["互动练习"],
                "confidence": 0.8,
            },
            "estimated_learning_time": "4-8 小时",
        }
    )

    outline_text = str(result)
    assert "Python爬虫" in result["course_title"]
    assert "简单爬虫测试" in result["course_title"]
    for keyword in ["环境准备", "requests", "HTML", "BeautifulSoup", "数据提取", "CSV", "JSON", "robots", "爬虫测试"]:
        assert keyword in outline_text


def test_plan_course_by_rules_builds_rag_demo_delivery_path():
    result = plan_course_by_rules(_sample_payload())

    outline_text = str(result)
    for keyword in ["文档加载", "文档切分", "Embedding", "向量库", "检索", "Prompt", "后端接口", "前端问答页", "验收"]:
        assert keyword in outline_text


def test_course_planning_agent_uses_unified_llm_chat(
    monkeypatch: pytest.MonkeyPatch,
):
    captured: dict[str, object] = {}

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        return _minimal_planning_json("Python 数据分析入门到实践")
        return """
        {
          "course_title": "Python 数据分析入门到实践",
          "course_goal": "帮助学习者掌握 Python 数据分析基础，并完成一个小型数据分析项目。",
          "target_audience": "具备基础编程经验的初学者",
          "difficulty": "入门到进阶",
          "estimated_total_hours": 20,
          "modules": [
            {
              "module_index": 1,
              "module_title": "Python 数据分析基础",
              "module_goal": "掌握数据分析所需的 Python 基础知识",
              "chapters": [
                {
                  "chapter_index": 1,
                  "chapter_title": "数据分析环境搭建",
                  "chapter_goal": "完成 Python、Jupyter 和常用库安装",
                  "estimated_minutes": 45,
                  "key_points": ["Jupyter Notebook", "pip", "pandas"]
                },
                {
                  "chapter_index": 2,
                  "chapter_title": "pandas 基础",
                  "chapter_goal": "理解 DataFrame 的基本操作",
                  "estimated_minutes": 60,
                  "key_points": ["DataFrame", "Series", "读取数据"]
                }
              ]
            },
            {
              "module_index": 2,
              "module_title": "数据清洗",
              "module_goal": "掌握常见数据清洗步骤",
              "chapters": [
                {
                  "chapter_index": 1,
                  "chapter_title": "缺失值处理",
                  "chapter_goal": "识别并处理常见缺失值",
                  "estimated_minutes": 50,
                  "key_points": ["缺失值", "fillna", "dropna"]
                },
                {
                  "chapter_index": 2,
                  "chapter_title": "数据筛选",
                  "chapter_goal": "完成条件筛选和排序",
                  "estimated_minutes": 50,
                  "key_points": ["筛选", "排序", "分组"]
                }
              ]
            },
            {
              "module_index": 3,
              "module_title": "综合项目",
              "module_goal": "完成一个小型数据分析项目",
              "chapters": [
                {
                  "chapter_index": 1,
                  "chapter_title": "项目选题",
                  "chapter_goal": "选择数据集并定义分析问题",
                  "estimated_minutes": 45,
                  "key_points": ["数据集", "分析问题", "指标"]
                },
                {
                  "chapter_index": 2,
                  "chapter_title": "分析报告",
                  "chapter_goal": "输出一份简短分析报告",
                  "estimated_minutes": 70,
                  "key_points": ["报告", "可视化", "结论"]
                }
              ]
            }
          ],
          "learning_path_summary": "先学习基础工具，再学习数据处理，最后完成综合项目。",
          "prerequisites": ["Python 基础语法"],
          "source": "llm"
        }
        """

    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("LLM_MAX_TOKENS", "4096")
    monkeypatch.setenv("LLM_TEMPERATURE", "0.2")
    get_settings.cache_clear()

    result = CoursePlanningAgent(llm_chat=fake_chat).plan(
        {
            **_sample_payload(),
            "goal_recognition_result": {
                "domain": "数据分析",
                "topic": "Python 数据分析",
                "target_depth": "入门到实践",
                "intent_type": "course_generation",
                "confidence": 0.9,
            },
            "course_duration_days": 14,
            "daily_minutes": 60,
        }
    )

    assert result["source"] == "llm"
    assert result["fallback_used"] is False
    assert result["course_title"] == "Python 数据分析入门到实践"
    assert result["course_goal"] == "Build a stable course plan."
    assert result["difficulty"] == "beginner"
    assert result["estimated_total_hours"] == pytest.approx(14.0)
    assert captured["response_format"] == "json_object"
    assert captured["max_tokens"] == 2200
    assert "thinking_mode" not in captured
    assert "只负责生成课程结构" in captured["messages"][0]["content"]
    assert "6 个固定模块" in captured["messages"][0]["content"]
    assert "lecture_note_requirements" in captured["messages"][0]["content"]


def test_course_planning_agent_falls_back_when_llm_returns_none():
    async def unavailable_chat(**kwargs):
        return None

    result = CoursePlanningAgent(llm_chat=unavailable_chat).plan(_sample_payload())

    assert result["source"] == "fallback"
    assert result["fallback_used"] is True
    assert len(result["modules"]) >= 3


def test_course_planning_agent_falls_back_when_model_json_is_invalid():
    async def invalid_json_chat(**kwargs):
        return "这不是 JSON"

    result = CoursePlanningAgent(llm_chat=invalid_json_chat).plan(_sample_payload())

    assert result["source"] == "fallback"
    assert result["fallback_used"] is True
    assert len(result["modules"]) >= 3


def test_course_planning_agent_repairs_non_json_first_response():
    calls: list[list[dict[str, str]]] = []
    traces: list[dict[str, object]] = []
    responses = iter(["not json", _minimal_planning_json("Repaired Course")])

    async def fake_chat(**kwargs):
        calls.append(kwargs["messages"])
        response = next(responses)
        llm_service._record_llm_trace(
            provider="test-provider",
            model="test-model",
            attempt_count=1,
            retry_count=0,
            started_at=datetime.now(timezone.utc),
            status_code=200,
            finish_reason="stop",
            partial_output=False,
            output_complete=True,
            error_code=None,
            content=response,
        )
        return response

    token = llm_service.activate_llm_trace_collection(traces)
    try:
        result = CoursePlanningAgent(llm_chat=fake_chat).plan(_sample_payload())
    finally:
        llm_service.reset_llm_trace_collection(token)

    aggregate = mock_orchestrator._aggregate_llm_traces(traces)
    assert result["source"] == "llm"
    assert result["fallback_used"] is False
    assert result["course_title"] == "Repaired Course"
    assert len(calls) == 2
    assert "course_title" in calls[1][-1]["content"]
    assert "modules" in calls[1][-1]["content"]
    assert "lecture_note_requirements" in calls[1][-1]["content"]
    assert aggregate["attempt_count"] == 2
    assert aggregate["repair_count"] == 1
    assert aggregate["partial_output"] is False
    assert aggregate["partial_recovered"] is False
    assert aggregate["output_complete"] is True


def test_course_planning_schema_repair_marks_partial_trace_recovered():
    responses = iter(["{}", _minimal_planning_json("Recovered Course")])
    traces: list[dict[str, object]] = []

    async def fake_chat(**kwargs):
        response = next(responses)
        llm_service._record_llm_trace(
            provider="test-provider",
            model="test-model",
            attempt_count=1,
            retry_count=0,
            started_at=datetime.now(timezone.utc),
            status_code=200,
            finish_reason="stop",
            partial_output=False,
            output_complete=True,
            error_code=None,
            content=response,
        )
        return response

    token = llm_service.activate_llm_trace_collection(traces)
    try:
        result = CoursePlanningAgent(llm_chat=fake_chat).plan(_sample_payload())
    finally:
        llm_service.reset_llm_trace_collection(token)

    aggregate = mock_orchestrator._aggregate_llm_traces(traces)
    assert result["source"] == "llm"
    assert aggregate["attempt_count"] == 2
    assert aggregate["repair_count"] == 1
    assert aggregate["partial_output"] is True
    assert aggregate["partial_recovered"] is True
    assert aggregate["output_complete"] is True


def test_course_planning_agent_preserves_raw_excerpt_when_repair_fails():
    async def fake_chat(**kwargs):
        return "still not json from deepseek"

    result = CoursePlanningAgent(llm_chat=fake_chat).plan(_sample_payload())

    assert result["source"] == "fallback"
    assert result["fallback_used"] is True
    assert result["fallback_reason"] == "llm_invalid_json"
    assert result["llm_raw_response_excerpt"] == "still not json from deepseek"


@pytest.mark.parametrize(
    ("topic", "base_level", "recommended_difficulty"),
    [
        ("Python 数据分析", "beginner", "入门到进阶"),
        ("AI 应用开发", "basic", "入门到进阶"),
        ("考研数学", "beginner", "入门"),
    ],
)
def test_plan_course_by_rules_stage_four_samples(
    topic: str,
    base_level: str,
    recommended_difficulty: str,
):
    result = plan_course_by_rules(
        {
            "goal_recognition_result": {
                "domain": "学习",
                "topic": topic,
                "target_depth": "入门",
                "intent_type": "course_generation",
                "confidence": 0.8,
            },
            "profile_diagnosis_result": {
                "base_level": base_level,
                "knowledge_gaps": ["基础概念掌握不完整"],
                "strengths": ["学习目标明确"],
                "recommended_difficulty": recommended_difficulty,
                "learning_style_suggestion": "项目驱动 + 分阶段练习",
                "estimated_daily_minutes": 60,
            },
            "course_duration_days": 7,
            "daily_minutes": 60,
            "preferred_style": "项目驱动",
        }
    )

    assert result["source"] == "fallback"
    assert topic in result["course_title"]
    assert result["difficulty"] == recommended_difficulty
    assert 5 <= sum(len(module["chapters"]) for module in result["modules"]) <= 12


def test_plan_course_by_rules_parses_daily_minutes_from_natural_duration():
    payload = _sample_payload()
    payload["estimated_learning_time"] = "2周，每天60分钟"

    result = plan_course_by_rules(payload)

    assert result["estimated_total_hours"] == pytest.approx(14.0)


def test_plan_course_by_rules_prefers_structured_duration_fields():
    payload = _sample_payload()
    payload["estimated_learning_time"] = "2周，每天30分钟"
    payload["course_duration_days"] = 14
    payload["daily_minutes"] = 60

    result = plan_course_by_rules(payload)

    assert result["estimated_total_hours"] == pytest.approx(14.0)


def test_plan_course_by_rules_machine_learning_concept_course_has_six_module_contracts():
    result = plan_course_by_rules(
        {
            "raw_learning_goal": "机器学习 我想学习机器学习，并能掌握相关概念",
            "goal_recognition_result": {
                "domain": "AI应用开发",
                "topic": "机器学习",
                "target_depth": "掌握相关概念",
                "intent_type": "理论理解",
                "confidence": 0.86,
            },
            "profile_diagnosis_result": {
                "baseline_level": "入门基础",
                "recommended_difficulty": "入门",
                "learning_style_suggestions": ["图文讲义", "章节测验"],
                "confidence": 0.75,
            },
        }
    )

    assert result["source"] == "fallback"
    assert "机器学习" in result["course_title"]
    first_chapter = result["modules"][0]["chapters"][0]
    assert first_chapter["lecture_note_requirements"]
    assert first_chapter["slide_requirements"]
    assert first_chapter["hands_on_requirements"]
    assert first_chapter["tiered_practice_requirements"]
    assert first_chapter["quiz_requirements"]
    assert first_chapter["expected_deliverable"]
    assert first_chapter["acceptance_criteria"]
