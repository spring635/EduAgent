import hashlib
import json
from datetime import datetime, timezone
from types import SimpleNamespace

import pytest

from app.agents.assessment_agent import AssessmentAgent
from app.agents.assessment_agent import AssessmentError
from app.agents.assessment_agent import derive_chapter_quiz_from_questions
from app.agents.assessment_agent import derive_tiered_practices_from_practice_task
from app.agents.assessment_agent import generate_assessment_by_rules
from app.agents.assessment_agent import parse_assessment_response
from app.core.config import get_settings
from app.llm.client import LLMClientError
from app.schemas.personalized_rag import REQUIRED_ASSESSMENT_DIMENSIONS
from app.services import llm_service
from app.services.generation_budget import (
    GenerationBudget,
    ProviderDispatchScope,
    activate_generation_budget,
    activate_provider_dispatch_scope,
    reset_generation_budget,
    reset_provider_dispatch_scope,
)
from app.services.personalized_rag_resource_service import build_rule_rag_package


COMPETITION_COMMON_ALLOWED_TAGS = [
    "rag_overview",
    "document_loading",
    "text_chunking",
    "vector_embedding",
    "retrieval",
    "prompt_assembly",
    "answer_generation",
    "source_attribution_display",
    "effect_evaluation",
]
COMPETITION_ALL_ALLOWED_TAGS = [
    *COMPETITION_COMMON_ALLOWED_TAGS,
    "service_deployment",
    "knowledge_operations",
    "permission_boundaries",
]


def _sample_payload() -> dict[str, object]:
    return {
        "chapter_title": "FastAPI 请求参数与响应结构",
        "chapter_content": (
            "本章讲解路径参数、查询参数、请求体和响应模型。学习者需要理解接口如何接收输入，"
            "并返回稳定的 JSON 结构。"
        ),
        "chapter_goal": "理解 FastAPI 接口如何接收参数并返回稳定 JSON 响应",
        "difficulty": "入门到中级",
        "key_points": ["路径参数", "请求体", "响应模型"],
        "profile_diagnosis_result": {
            "baseline_level": "入门基础",
            "weaknesses": ["数据校验"],
            "recommended_difficulty": "入门到中级",
            "confidence": 0.82,
        },
    }


def _phase4_rag_payload(segment: str = "knowledge_operator") -> dict[str, object]:
    package = build_rule_rag_package(segment)
    chapter = package.handout.chapters[0]
    return {
        "course_title": package.handout.title,
        "chapter_title": chapter.title,
        "chapter_content": chapter.explanation,
        "chapter_goal": chapter.learning_objectives[0],
        "difficulty": "intermediate",
        "key_points": chapter.knowledge_tags,
        "learner_segment": segment,
    }


def _with_competition_allowed_tags(
    payload: dict[str, object],
    *,
    allowed: list[str] | None = None,
) -> dict[str, object]:
    evidence = dict(payload.get("evidence_generation") or {})
    evidence["competition_allowed_knowledge_tags"] = list(
        allowed or COMPETITION_ALL_ALLOWED_TAGS
    )
    payload["evidence_generation"] = evidence
    return payload


def test_phase4_rag_assessment_fallback_has_four_dimensions_and_full_practice():
    result = generate_assessment_by_rules(_phase4_rag_payload())
    items = [*result["quiz_questions"], *result["short_answer_questions"]]
    practice = result["practice_tasks"][0]

    assert result["learner_segment"] == "knowledge_operator"
    assert {item["assessment_dimension"] for item in items} == REQUIRED_ASSESSMENT_DIMENSIONS
    assert all(item["knowledge_tags"] for item in items)
    assert all(item["expected_capability"] for item in items)
    assert len(practice["steps"]) >= 3
    assert practice["prerequisites"]
    assert practice["validation_criteria"]
    assert practice["common_errors"]
    assert practice["troubleshooting"]
    assert len(practice["expected_observations"]) == len(practice["steps"])


def test_phase4_rag_assessment_prompt_carries_segment_and_scope_boundaries():
    captured: dict[str, object] = {}

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        raise RuntimeError("provider is intentionally not called in this test")

    result = AssessmentAgent(llm_chat=fake_chat).generate(_phase4_rag_payload())
    messages = captured["messages"]
    prompt = messages[0]["content"]

    assert '"learner_segment": "knowledge_operator"' in messages[1]["content"]
    assert "EduAGent" in prompt
    assert "chunk_id" in prompt
    assert "citation" in prompt
    assert "knowledge_insufficient" in prompt
    assert "PPT" in prompt
    assert "你是智学工坊" not in prompt
    assert result["source"] == "fallback"


def test_phase4_rag_assessment_final_test_double_request_contains_canonical_grounding():
    captured: dict[str, object] = {}
    payload = _phase4_rag_payload()
    payload["evidence_generation"] = {
        "contract_version": "phase6.runtime-grounding.v1",
        "generation_unit_id": "phase4.assessment.item.01.v1",
        "request_grounding_sha256": "c" * 64,
        "canonical_chunks": [
            {"chunk_id": "knowledge://rag#evaluation", "content": "权威评估内容"}
        ],
    }
    payload["chapter_content"] = json.dumps(
        {
            "chapter_title": "RAG 评估",
            "summary": "FULL_LIVE_USER_PRIVACY_CANARY_abcdef123456",
            "key_points": ["效果评估"],
        },
        ensure_ascii=False,
    )

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        raise RuntimeError("test-double stops after observing the final request")

    AssessmentAgent(llm_chat=fake_chat).generate(payload)

    system_prompt = captured["messages"][0]["content"]
    user_prompt = captured["messages"][1]["content"]
    assert "Formal Phase 4 RAG evidence-unit compact contract" in system_prompt
    assert "artifact_selector dimension: concept_understanding" in system_prompt
    assert "target-envelope JSON" in system_prompt
    assert "not the full" in system_prompt
    assert "under 46 Chinese characters" in system_prompt
    assert captured["max_tokens"] == min(get_settings().llm_max_tokens, 4096)
    assert '"generation_unit_id": "phase4.assessment.item.01.v1"' in user_prompt
    assert user_prompt.startswith("Generate compact Chinese JSON")
    assert '"request_grounding_sha256": "' in user_prompt
    assert "权威评估内容" in user_prompt
    assert '"chapter_content": {' in user_prompt
    assert "FULL_LIVE_USER_PRIVACY_CANARY" not in user_prompt
    assert "[redacted]" in user_prompt


def test_phase4_rag_assessment_no_unit_requests_compact_full_package():
    captured: dict[str, object] = {}

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        raise RuntimeError("test-double stops after observing the final request")

    AssessmentAgent(llm_chat=fake_chat).generate(_phase4_rag_payload())

    system_prompt = captured["messages"][0]["content"]
    user_prompt = captured["messages"][1]["content"]
    assert "compact full-package contract" in system_prompt
    assert "exactly 3 quiz_questions" in system_prompt
    assert "exactly 1 short_answer" in system_prompt
    assert "exactly 1 practice_task" in system_prompt
    assert "exactly 5 reference_answers" in system_prompt
    assert "exactly 5 rubrics" in system_prompt
    assert "target-envelope" not in system_prompt
    assert "single formal unit" not in user_prompt
    assert "compact Chinese full assessment package" in user_prompt


def test_phase4_rag_assessment_empty_final_content_records_safe_observability():
    payload = _phase4_rag_payload()
    payload["evidence_generation"] = {
        "contract_version": "phase6.runtime-grounding.v1",
        "generation_unit_id": "phase4.assessment.item.01.v1",
        "request_grounding_sha256": "c" * 64,
        "canonical_chunks": [
            {"chunk_id": "knowledge://rag#evaluation", "content": "权威评估内容"}
        ],
    }
    calls = 0
    traces: list[dict[str, object]] = []
    budget = GenerationBudget(
        max_provider_requests=37,
        max_runtime_seconds=300,
        max_model_repairs=0,
    )

    async def fake_chat(**kwargs):
        nonlocal calls
        calls += 1
        llm_service._record_llm_trace(
            provider="openai_compatible",
            model="deepseek-v4-flash",
            attempt_count=1,
            retry_count=0,
            started_at=datetime.now(timezone.utc),
            status_code=200,
            finish_reason="stop",
            partial_output=True,
            output_complete=False,
            error_code="llm_empty_response",
            content="",
        )
        return ""

    trace_token = llm_service.activate_llm_trace_collection(traces)
    budget_token = activate_generation_budget(budget)
    scope_token = activate_provider_dispatch_scope(
        ProviderDispatchScope(
            classification="evidence",
            agent_key="practice_test",
            logical_call_id="task:17:phase4.assessment.item.01.v1:initial:01",
            generation_unit_id="phase4.assessment.item.01.v1",
        )
    )
    try:
        result = AssessmentAgent(llm_chat=fake_chat).generate(payload)
    finally:
        reset_provider_dispatch_scope(scope_token)
        reset_generation_budget(budget_token)
        llm_service.reset_llm_trace_collection(trace_token)

    assert result["source"] == "fallback"
    assert result["fallback_used"] is True
    assert result["fallback_reason"] == "llm_empty_response"
    assert result["error_message"] == "llm_empty_response"
    assert calls == 1
    assert budget.model_repair_count == 0
    assert len(traces) == 1
    metadata = traces[0]["structured_output_metadata"]
    assert metadata["contract_version"] == "phase4.rag.assessment.validation.v2"
    assert metadata["generation_unit_id"] == "phase4.assessment.item.01.v1"
    assert metadata["fallback_reason"] == "llm_empty_response"
    assert metadata["validation_status"] == "failed"
    assert metadata["assistant_content_bytes"] == 0
    assert metadata["empty_assistant_content"] is True
    assert metadata["primary"] == {
        **metadata["primary"],
        "validation_phase": "primary",
        "error_codes": {"empty_assistant_content": 1},
        "assistant_content_bytes": 0,
        "empty_assistant_content": True,
    }
    assert metadata["repair"] == {
        **metadata["repair"],
        "validation_phase": "repair",
        "error_codes": {"repair_empty_response": 1},
        "assistant_content_bytes": 0,
        "empty_assistant_content": True,
    }
    assert metadata["repair_requested"] is True
    assert metadata["repair_budget_authorized"] is False
    assert metadata["repair_dispatch_attempted"] is False
    assert metadata["repair_dispatch_observed"] is False
    assert metadata["repair_response_received"] is False
    assert metadata["repair_response_valid"] is False
    assert metadata["repair_applied"] is False
    assert metadata["repair_decision_reason"] == "skipped_budget"
    serialized = json.dumps(metadata, ensure_ascii=False, sort_keys=True)
    assert "权威评估内容" not in serialized
    assert "raw_response_excerpt" not in serialized
    assert "prompt" not in serialized


def test_phase4_rag_assessment_accepts_target_envelope_for_formal_unit():
    payload = _phase4_rag_payload()
    payload["evidence_generation"] = {
        "contract_version": "phase6.runtime-grounding.v1",
        "generation_unit_id": "phase4.assessment.item.02.v1",
        "request_grounding_sha256": "c" * 64,
        "canonical_chunks": [
            {"chunk_id": "knowledge://rag#chunking", "content": "切片参数会影响召回。"}
        ],
    }

    async def fake_chat(**kwargs):
        return json.dumps(
            {
                "learner_segment": "knowledge_operator",
                "difficulty": "intermediate",
                "confidence": 0.86,
                "item": {
                    "question": "配置切片参数时最应先确认什么？",
                    "options": [
                        {"label": "A", "text": "文档结构"},
                        {"label": "B", "text": "按钮颜色"},
                    ],
                    "answer": "A",
                    "explanation": "切片要先匹配文档结构和检索目标。",
                    "assessment_dimension": "implementation_configuration",
                    "knowledge_tags": ["text_chunking", "retrieval"],
                    "expected_capability": "能说明切片参数与召回质量的关系",
                },
                "reference_answer": {"answer": "先确认文档结构与召回目标。"},
                "rubric": {"criterion": "能说明配置依据", "points": 10},
            },
            ensure_ascii=False,
        )

    result = AssessmentAgent(llm_chat=fake_chat).generate(payload)

    assert result["source"] == "llm"
    assert result["fallback_used"] is False
    target = next(
        item
        for item in result["quiz_questions"]
        if item["assessment_dimension"] == "implementation_configuration"
    )
    assert target["question"] == "配置切片参数时最应先确认什么？"
    assert len(result["quiz_questions"]) == 3
    assert len(result["short_answer_questions"]) == 1
    assert len(result["practice_tasks"]) == 1
    assert len(result["reference_answers"]) == 5
    assert any(
        answer["item_id"] == target["question_id"]
        and answer["answer"] == "先确认文档结构与召回目标。"
        for answer in result["reference_answers"]
    )


@pytest.mark.parametrize(
    ("source_field", "source_value", "expected"),
    [
        ("expected_answer", "先核对召回结果，再评估回答依据。", "先核对召回结果，再评估回答依据。"),
        (
            "answer_explanation",
            "答案需要说明检索质量与生成质量的关系。",
            "答案需要说明检索质量与生成质量的关系。",
        ),
        (
            "expected_points",
            ["检查召回相关性", "核对回答是否被证据支撑"],
            "检查召回相关性；核对回答是否被证据支撑",
        ),
        (
            "expected_points",
            ["暂无", "检查召回相关性", {"point": "待补充"}, {"text": "核对引用依据"}],
            "检查召回相关性；核对引用依据",
        ),
    ],
)
def test_phase4_rag_assessment_normalizes_supported_reference_answer_sources(
    source_field: str,
    source_value: object,
    expected: str,
):
    payload = _phase4_rag_payload()
    payload["evidence_generation"] = {
        "contract_version": "phase6.runtime-grounding.v1",
        "generation_unit_id": "phase4.assessment.item.04.v1",
        "request_grounding_sha256": "f" * 64,
        "canonical_chunks": [
            {"chunk_id": "knowledge://rag#evaluation", "content": "评估需要核对证据。"}
        ],
    }
    item = {
        "question": "如何评估 RAG 回答是否可靠？",
        "reference_answer": "短",
        "assessment_dimension": "effect_evaluation",
        "knowledge_tags": ["effect_evaluation", "retrieval"],
        "expected_capability": "能依据检索与引用判断回答质量",
        source_field: source_value,
    }
    response = {
        "learner_segment": "knowledge_operator",
        "difficulty": "intermediate",
        "confidence": 0.86,
        "item": item,
        "reference_answer": {"answer": "略"},
        "rubric": {"criterion": "能说明评估依据", "points": 20},
    }

    async def fake_chat(**_kwargs):
        return json.dumps(response, ensure_ascii=False)

    result = AssessmentAgent(llm_chat=fake_chat).generate(payload)

    target = result["short_answer_questions"][0]
    assert target["reference_answer"] == expected
    assert source_field not in target


def test_phase4_rag_assessment_repairs_short_reference_answer_before_package():
    calls: list[dict[str, object]] = []
    payload = _phase4_rag_payload()
    payload["evidence_generation"] = {
        "contract_version": "phase6.runtime-grounding.v1",
        "generation_unit_id": "phase4.assessment.item.04.v1",
        "request_grounding_sha256": "f" * 64,
        "canonical_chunks": [
            {"chunk_id": "knowledge://rag#evaluation", "content": "评估需要核对证据。"}
        ],
    }
    short_item = {
        "question": "如何评估 RAG 回答是否可靠？",
        "reference_answer": "短",
        "assessment_dimension": "effect_evaluation",
        "knowledge_tags": ["effect_evaluation", "retrieval"],
        "expected_capability": "能依据检索与引用判断回答质量",
    }
    repaired_answer = "先核对召回结果，再判断引用是否覆盖结论。"
    responses = iter(
        [
            json.dumps(
                {
                    "learner_segment": "knowledge_operator",
                    "difficulty": "intermediate",
                    "confidence": 0.86,
                    "item": short_item,
                    "reference_answer": {"answer": "略"},
                    "rubric": {"criterion": "能说明评估依据", "points": 20},
                },
                ensure_ascii=False,
            ),
            json.dumps(
                {
                    "learner_segment": "knowledge_operator",
                    "difficulty": "intermediate",
                    "confidence": 0.86,
                    "item": {**short_item, "expected_answer": repaired_answer},
                    "reference_answer": {"answer": repaired_answer},
                    "rubric": {"criterion": "能说明评估依据", "points": 20},
                },
                ensure_ascii=False,
            ),
        ]
    )

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        return next(responses)

    result = AssessmentAgent(llm_chat=fake_chat).generate(payload)

    assert result["source"] == "llm"
    assert result["fallback_used"] is False
    assert len(calls) == 2
    assert result["short_answer_questions"][0]["reference_answer"] == repaired_answer
    short_answer = next(
        item for item in result["reference_answers"] if item["item_type"] == "short_answer"
    )
    assert short_answer["answer"] == repaired_answer


def test_phase4_rag_assessment_rejects_placeholder_and_question_copy_answers():
    payload = _phase4_rag_payload()
    payload["evidence_generation"] = {
        "contract_version": "phase6.runtime-grounding.v1",
        "generation_unit_id": "phase4.assessment.item.04.v1",
        "request_grounding_sha256": "f" * 64,
        "canonical_chunks": [
            {"chunk_id": "knowledge://rag#evaluation", "content": "评估需要核对证据。"}
        ],
    }
    question = "如何评估 RAG 回答是否可靠？"
    response = {
        "learner_segment": "knowledge_operator",
        "difficulty": "intermediate",
        "confidence": 0.86,
        "item": {
            "question": question,
            "reference_answer": "参考答案",
            "expected_answer": "not provided",
            "answer_explanation": "无可用答案",
            "expected_points": [
                "暂无/待补充",
                {"point": "none / n/a"},
                {"text": "暂无\n待补充"},
                {"description": "暂无（待补充）"},
            ],
            "answer": question,
            "assessment_dimension": "effect_evaluation",
            "knowledge_tags": ["effect_evaluation", "retrieval"],
            "expected_capability": "能依据检索与引用判断回答质量",
        },
        "reference_answer": {"answer": "略"},
        "rubric": {"criterion": "能说明评估依据", "points": 20},
    }

    async def fake_chat(**_kwargs):
        return json.dumps(response, ensure_ascii=False)

    result = AssessmentAgent(llm_chat=fake_chat).generate(payload)

    assert result["source"] == "fallback"
    assert result["fallback_used"] is True


def test_phase4_rag_assessment_accepts_practice_target_envelope():
    payload = _phase4_rag_payload()
    payload["evidence_generation"] = {
        "contract_version": "phase6.runtime-grounding.v1",
        "generation_unit_id": "phase4.practice.guide.01.v1",
        "request_grounding_sha256": "d" * 64,
        "canonical_chunks": [
            {"chunk_id": "knowledge://rag#practice", "content": "实践需要检查引用。"}
        ],
    }

    async def fake_chat(**kwargs):
        return json.dumps(
            {
                "learner_segment": "knowledge_operator",
                "difficulty": "intermediate",
                "confidence": 0.84,
                "item": {
                    "title": "检查 RAG 引用链",
                    "description": "验证回答是否能追溯到知识片段。",
                    "steps": [
                        "整理待测问题与上下文信息",
                        "打开回答引用并核对片段",
                        "记录风险原因并形成结论",
                    ],
                    "expected_observations": [
                        "问题与上下文已完整记录",
                        "引用片段可以打开核对",
                        "风险原因和结论已记录",
                    ],
                    "deliverables": ["引用检查表"],
                    "reference_answer": "提交引用检查表并说明缺口。",
                    "prerequisites": ["已有 RAG 回答样例"],
                    "validation_criteria": ["引用与答案能对应"],
                    "common_errors": ["只看答案不查来源"],
                    "troubleshooting": ["回到检索结果核对"],
                    "knowledge_tags": ["source_attribution_display"],
                    "expected_capability": "能核对回答与引用来源的一致性",
                },
                "reference_answer": "提交引用检查表并说明缺口。",
                "rubric": "引用、答案和风险记录一致",
            },
            ensure_ascii=False,
        )

    result = AssessmentAgent(llm_chat=fake_chat).generate(payload)

    assert result["source"] == "llm"
    assert result["practice_tasks"][0]["title"] == "检查 RAG 引用链"
    assert len(result["practice_tasks"][0]["steps"]) == 3
    assert any(
        rubric["item_id"] == result["practice_tasks"][0]["task_id"]
        and rubric["criteria"][0]["criterion"] == "引用、答案和风险记录一致"
        for rubric in result["rubrics"]
    )


def test_phase4_rag_assessment_repairs_short_practice_text_before_package():
    calls: list[dict[str, object]] = []
    payload = _phase4_rag_payload()
    payload["evidence_generation"] = {
        "contract_version": "phase6.runtime-grounding.v1",
        "generation_unit_id": "phase4.practice.guide.01.v1",
        "request_grounding_sha256": "c" * 64,
        "canonical_chunks": [
            {"chunk_id": "knowledge://rag#practice", "content": "实践需要检查引用。"}
        ],
    }
    valid_item = {
        "title": "检查 RAG 引用链",
        "description": "验证回答是否能追溯到知识片段。",
        "steps": [
            "整理待测问题与上下文信息",
            "打开回答引用并核对片段",
            "记录风险原因并形成结论",
        ],
        "expected_observations": [
            "问题与上下文已完整记录",
            "引用片段可以打开核对",
            "风险原因和结论已记录",
        ],
        "deliverables": ["引用检查表"],
        "reference_answer": "提交引用检查表并说明缺口。",
        "prerequisites": ["已有 RAG 回答样例"],
        "validation_criteria": ["引用与答案能对应"],
        "common_errors": ["只看答案不查来源"],
        "troubleshooting": ["回到检索结果核对"],
        "knowledge_tags": ["source_attribution_display"],
        "expected_capability": "能核对回答与引用来源的一致性",
    }

    def envelope(item: dict[str, object]) -> dict[str, object]:
        return {
            "learner_segment": "knowledge_operator",
            "difficulty": "intermediate",
            "confidence": 0.84,
            "item": item,
            "reference_answer": "提交引用检查表并说明缺口。",
            "rubric": "引用、答案和风险记录一致",
        }

    invalid_item = dict(valid_item)
    invalid_item["steps"] = ["短步骤", *valid_item["steps"][1:]]
    responses = iter(
        [
            json.dumps(envelope(invalid_item), ensure_ascii=False),
            json.dumps(envelope(valid_item), ensure_ascii=False),
        ]
    )

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        return next(responses)

    result = AssessmentAgent(llm_chat=fake_chat).generate(payload)

    assert result["source"] == "llm"
    assert result["fallback_used"] is False
    assert len(calls) == 2
    assert "at least 10 characters" in calls[1]["messages"][0]["content"]
    assert all(len(step.strip()) >= 10 for step in result["practice_tasks"][0]["steps"])
    assert all(
        len(observation.strip()) >= 8
        for observation in result["practice_tasks"][0]["expected_observations"]
    )


def test_phase4_rag_assessment_repair_keeps_target_envelope_scope():
    calls: list[dict[str, object]] = []
    bad_marker = "FULL_REPAIR_OUTPUT_SHOULD_NOT_BE_REPLAYED"
    payload = _phase4_rag_payload()
    payload["evidence_generation"] = {
        "contract_version": "phase6.runtime-grounding.v1",
        "generation_unit_id": "phase4.assessment.item.03.v1",
        "request_grounding_sha256": "e" * 64,
        "canonical_chunks": [
            {"chunk_id": "knowledge://rag#troubleshooting", "content": "排障需要核对日志。"}
        ],
    }
    responses = iter(
        [
            json.dumps({"bad": bad_marker}, ensure_ascii=False),
            json.dumps(
                {
                    "learner_segment": "knowledge_operator",
                    "difficulty": "intermediate",
                    "confidence": 0.85,
                    "item": {
                        "question": "检索为空时先检查什么？",
                        "options": [
                            {"label": "A", "text": "日志与索引"},
                            {"label": "B", "text": "字体颜色"},
                        ],
                        "answer": "A",
                        "explanation": "排障要先看日志、索引和检索链路。",
                        "assessment_dimension": "troubleshooting",
                        "knowledge_tags": ["retrieval", "text_chunking"],
                        "expected_capability": "能定位检索为空的常见原因",
                    },
                    "reference_answer": {"answer": "先看日志、索引和检索链路。"},
                    "rubric": {"criterion": "能说明定位顺序", "points": 10},
                },
                ensure_ascii=False,
            ),
        ]
    )

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        return next(responses)

    result = AssessmentAgent(llm_chat=fake_chat).generate(payload)

    assert result["source"] == "llm"
    assert result["fallback_used"] is False
    assert len(calls) == 2
    repair_prompt = calls[1]["messages"][1]["content"]
    assert "target-envelope JSON" in repair_prompt
    assert "top-level keys learner_segment, difficulty, confidence, item" in repair_prompt
    assert "Include exactly 3 quiz" not in repair_prompt
    assert "5 reference_answers" not in repair_prompt
    assert bad_marker not in repair_prompt
    assert calls[1]["max_tokens"] == min(get_settings().llm_max_tokens, 4096)
    target = next(
        item
        for item in result["quiz_questions"]
        if item["assessment_dimension"] == "troubleshooting"
    )
    assert target["question"] == "检索为空时先检查什么？"


def test_phase4_rag_assessment_uses_disabled_thinking_for_quality_correction_scope():
    captured: dict[str, object] = {}
    payload = _phase4_rag_payload()
    payload["evidence_generation"] = {
        "contract_version": "phase6.runtime-grounding.v1",
        "generation_unit_id": "phase4.assessment.item.01.v1",
        "request_grounding_sha256": "c" * 64,
        "canonical_chunks": [
            {"chunk_id": "knowledge://rag#evaluation", "content": "评估内容"}
        ],
    }

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        raise RuntimeError("stop after capture")

    token = activate_provider_dispatch_scope(
        ProviderDispatchScope(
            classification="evidence",
            agent_key="quality_correction",
            logical_call_id="task:17:phase4.assessment.item.01.v1:correction:01",
            generation_unit_id="phase4.assessment.item.01.v1",
            artifact_correction=True,
        )
    )
    try:
        AssessmentAgent(llm_chat=fake_chat).generate(payload)
    finally:
        reset_provider_dispatch_scope(token)

    assert captured["thinking_mode"] == "disabled_if_supported"


def test_phase4_rag_assessment_keeps_provider_default_thinking_for_practice_test_scope():
    captured: dict[str, object] = {}

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        raise RuntimeError("stop after capture")

    token = activate_provider_dispatch_scope(
        ProviderDispatchScope(
            classification="evidence",
            agent_key="practice_test",
            logical_call_id="task:17:phase4.assessment.item.01.v1:initial:01",
            generation_unit_id="phase4.assessment.item.01.v1",
        )
    )
    try:
        AssessmentAgent(llm_chat=fake_chat).generate(_phase4_rag_payload())
    finally:
        reset_provider_dispatch_scope(token)

    assert captured["thinking_mode"] == "provider_default"


def test_phase4_rag_assessment_disable_thinking_applies_to_initial_and_repair():
    calls: list[dict[str, object]] = []
    response = generate_assessment_by_rules(_phase4_rag_payload())
    response["source"] = "llm"
    response["fallback_used"] = False

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        if len(calls) == 1:
            return "{}"
        return json.dumps(response, ensure_ascii=False)

    result = AssessmentAgent(
        llm_chat=fake_chat,
        disable_thinking=True,
    ).generate(_phase4_rag_payload())

    assert result["source"] == "llm"
    assert len(calls) == 2
    assert calls[0]["thinking_mode"] == "disabled_if_supported"
    assert calls[1]["thinking_mode"] == "disabled_if_supported"


def test_phase4_rag_assessment_propagates_full_live_safety_gate():
    async def fake_chat(**kwargs):
        raise RuntimeError("full_live_response_privacy_scan_failed")

    with pytest.raises(RuntimeError, match="full_live_response_privacy_scan_failed"):
        AssessmentAgent(llm_chat=fake_chat).generate(_phase4_rag_payload())


def test_phase4_rag_assessment_accepts_strict_fake_llm_contract():
    payload = _phase4_rag_payload()
    response = generate_assessment_by_rules(payload)
    response["source"] = "llm"
    response["fallback_used"] = False

    async def fake_chat(**kwargs):
        return json.dumps(response, ensure_ascii=False)

    result = AssessmentAgent(llm_chat=fake_chat).generate(payload)

    assert result["source"] == "llm"
    assert result["learner_segment"] == "knowledge_operator"
    assert {
        item["assessment_dimension"]
        for item in [*result["quiz_questions"], *result["short_answer_questions"]]
    } == REQUIRED_ASSESSMENT_DIMENSIONS


def test_competition_assessment_normalizes_short_practice_text_without_repair():
    payload = _with_competition_allowed_tags(_phase4_rag_payload())
    response = generate_assessment_by_rules(payload)
    response["source"] = "llm"
    response["fallback_used"] = False
    response["practice_tasks"][0]["steps"][0] = "检查"
    response["practice_tasks"][0]["expected_observations"][0] = "成功"
    calls: list[dict[str, object]] = []

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        return json.dumps(response, ensure_ascii=False)

    result = AssessmentAgent(
        llm_chat=fake_chat,
        disable_thinking=True,
        competition_mode=True,
    ).generate(payload)

    practice = result["practice_tasks"][0]
    assert result["source"] == "llm"
    assert result["fallback_used"] is False
    assert len(calls) == 1
    assert all(len(step.strip()) >= 10 for step in practice["steps"])
    assert all(
        len(observation.strip()) >= 8
        for observation in practice["expected_observations"]
    )


def test_competition_assessment_projects_repeated_dimensions_to_fixed_contract() -> None:
    payload = _with_competition_allowed_tags(_phase4_rag_payload())
    response = generate_assessment_by_rules(payload)
    response["source"] = "llm"
    response["fallback_used"] = False
    for item in [
        *response["quiz_questions"],
        *response["short_answer_questions"],
    ]:
        item["assessment_dimension"] = "concept_understanding"
    calls: list[dict[str, object]] = []

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        return json.dumps(response, ensure_ascii=False)

    result = AssessmentAgent(
        llm_chat=fake_chat,
        disable_thinking=True,
        competition_mode=True,
    ).generate(payload)

    assert result["source"] == "llm"
    assert result["fallback_used"] is False
    assert len(calls) == 1
    assert {
        item["assessment_dimension"]
        for item in [
            *result["quiz_questions"],
            *result["short_answer_questions"],
        ]
    } == REQUIRED_ASSESSMENT_DIMENSIONS


def test_competition_assessment_repairs_out_of_scope_knowledge_tag_once() -> None:
    payload = _with_competition_allowed_tags(
        _phase4_rag_payload("beginner"),
        allowed=COMPETITION_COMMON_ALLOWED_TAGS,
    )
    invalid = generate_assessment_by_rules(payload)
    invalid["source"] = "llm"
    invalid["fallback_used"] = False
    raw_out_of_scope_tag = "FULL_RAW_TAG_MUST_NOT_PERSIST"
    invalid["quiz_questions"][0]["knowledge_tags"] = [raw_out_of_scope_tag]
    repaired = generate_assessment_by_rules(payload)
    repaired["source"] = "llm"
    repaired["fallback_used"] = False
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

    result = AssessmentAgent(
        llm_chat=fake_chat,
        competition_mode=True,
    ).generate(payload)

    exact_allowed = json.dumps(
        COMPETITION_COMMON_ALLOWED_TAGS,
        ensure_ascii=False,
        separators=(",", ":"),
    )
    assert result["source"] == "llm"
    assert result["fallback_used"] is False
    assert len(calls) == 2
    assert exact_allowed in calls[0]["messages"][0]["content"]
    assert exact_allowed in calls[1]["messages"][0]["content"]
    repair_prompt = calls[1]["messages"][1]["content"]
    assert "contract_errors=competition_knowledge_tags_out_of_scope" in repair_prompt
    assert "fields=quiz_questions.0.knowledge_tags" in repair_prompt
    assert f"Exact allowed knowledge_tags: {exact_allowed}" in repair_prompt
    assert raw_out_of_scope_tag not in repair_prompt
    for item in [
        *result["quiz_questions"],
        *result["short_answer_questions"],
        *result["practice_tasks"],
    ]:
        assert item["knowledge_tags"]
        assert set(item["knowledge_tags"]) <= set(COMPETITION_COMMON_ALLOWED_TAGS)


def test_competition_assessment_keeps_tag_failures_separate_then_second_pass_recovers(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    payload = _with_competition_allowed_tags(
        _phase4_rag_payload("beginner"),
        allowed=COMPETITION_COMMON_ALLOWED_TAGS,
    )
    raw_out_of_scope_tag = "FULL_RAW_TAG_METADATA_CANARY"
    primary_invalid = generate_assessment_by_rules(payload)
    primary_invalid["source"] = "llm"
    primary_invalid["fallback_used"] = False
    primary_invalid["quiz_questions"][0]["knowledge_tags"] = [raw_out_of_scope_tag]
    repair_invalid = generate_assessment_by_rules(payload)
    repair_invalid["source"] = "llm"
    repair_invalid["fallback_used"] = False
    repair_invalid["short_answer_questions"][0]["knowledge_tags"] = []
    recovered = generate_assessment_by_rules(payload)
    recovered["source"] = "llm"
    recovered["fallback_used"] = False
    primary_text = json.dumps(primary_invalid, ensure_ascii=False)
    repair_text = json.dumps(repair_invalid, ensure_ascii=False)
    # Two-round repair contract: round 1 returns a different violation, the
    # second pass recovers with a compliant package.
    responses = iter([primary_text, repair_text, json.dumps(recovered, ensure_ascii=False)])
    chat_calls: list[dict[str, object]] = []
    recorded_metadata: list[dict[str, object]] = []

    async def fake_chat(**kwargs):
        chat_calls.append(kwargs)
        return next(responses)

    monkeypatch.setattr(
        "app.agents.assessment_agent.record_structured_output_metadata",
        lambda metadata: recorded_metadata.append(json.loads(json.dumps(metadata))),
    )

    result = AssessmentAgent(
        llm_chat=fake_chat,
        competition_mode=True,
    ).generate(payload)

    assert result["source"] == "llm"
    assert result["fallback_used"] is False
    assert len(chat_calls) == 3
    # Phase separation survives the merge: the primary out-of-scope violation
    # and the round-1 missing-tags violation are recorded independently.
    failure_rounds = [
        metadata
        for metadata in recorded_metadata
        if metadata.get("repair_decision_reason") == "repair_response_invalid"
    ]
    assert len(failure_rounds) == 1
    round_one = failure_rounds[0]
    assert round_one["primary"]["error_codes"] == {
        "competition_knowledge_tags_out_of_scope": 1
    }
    assert round_one["primary"]["field_paths"] == [
        "quiz_questions.0.knowledge_tags"
    ]
    assert round_one["primary"]["assistant_content_bytes"] == len(
        primary_text.encode("utf-8")
    )
    assert round_one["primary"]["assistant_content_sha256"] == hashlib.sha256(
        primary_text.encode("utf-8")
    ).hexdigest()
    assert round_one["repair"]["error_codes"] == {
        "competition_knowledge_tags_missing": 1
    }
    assert round_one["repair"]["field_paths"] == [
        "short_answer_questions.0.knowledge_tags"
    ]
    assert round_one["repair"]["assistant_content_bytes"] == len(
        repair_text.encode("utf-8")
    )
    assert round_one["repair"]["assistant_content_sha256"] == hashlib.sha256(
        repair_text.encode("utf-8")
    ).hexdigest()
    final = recorded_metadata[-1]
    assert final["repair"]["validation_status"] == "passed"
    assert final["repair_applied"] is True
    serialized = json.dumps(recorded_metadata, ensure_ascii=False, sort_keys=True)
    assert raw_out_of_scope_tag not in serialized


def test_competition_assessment_repairs_duplicate_item_id_without_silent_rewrite() -> None:
    payload = _with_competition_allowed_tags(_phase4_rag_payload("beginner"))
    invalid = generate_assessment_by_rules(payload)
    invalid["source"] = "llm"
    invalid["fallback_used"] = False
    invalid["quiz_questions"][1]["question_id"] = invalid["quiz_questions"][0][
        "question_id"
    ]
    repaired = generate_assessment_by_rules(payload)
    repaired["source"] = "llm"
    repaired["fallback_used"] = False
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

    result = AssessmentAgent(
        llm_chat=fake_chat,
        competition_mode=True,
    ).generate(payload)

    assert result["source"] == "llm"
    assert result["fallback_used"] is False
    assert len(calls) == 2
    repair_prompt = calls[1]["messages"][1]["content"]
    assert "contract_errors=competition_item_id_duplicate" in repair_prompt
    assert "fields=quiz_questions.1.question_id" in repair_prompt
    item_ids = [
        *(item["question_id"] for item in result["quiz_questions"]),
        result["short_answer_questions"][0]["question_id"],
        result["practice_tasks"][0]["task_id"],
    ]
    assert len(item_ids) == 5
    assert len(set(item_ids)) == 5


def test_competition_assessment_falls_back_when_repair_keeps_out_of_scope_tag() -> None:
    payload = _with_competition_allowed_tags(
        _phase4_rag_payload("beginner"),
        allowed=COMPETITION_COMMON_ALLOWED_TAGS,
    )
    invalid = generate_assessment_by_rules(payload)
    invalid["source"] = "llm"
    invalid["fallback_used"] = False
    invalid["quiz_questions"][0]["knowledge_tags"] = ["service_deployment"]
    calls: list[dict[str, object]] = []

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        return json.dumps(invalid, ensure_ascii=False)

    # Two-round repair contract: a one-repair task budget deterministically
    # stops the second pass, so the agent falls back instead of looping.
    budget = GenerationBudget(
        max_provider_requests=10,
        max_runtime_seconds=60.0,
        max_model_repairs=1,
    )
    budget_token = activate_generation_budget(budget)
    try:
        result = AssessmentAgent(
            llm_chat=fake_chat,
            competition_mode=True,
        ).generate(payload)
    finally:
        reset_generation_budget(budget_token)

    assert result["source"] == "fallback"
    assert result["fallback_used"] is True
    assert result["fallback_reason"] == "schema_validation_failed"
    assert result["error_message"] == "schema_validation_failed"
    assert len(calls) == 2


def test_competition_assessment_missing_server_allowed_tags_fails_before_provider() -> None:
    calls = 0

    async def fake_chat(**kwargs):
        nonlocal calls
        calls += 1
        raise AssertionError("provider must not be called without server-owned allowed tags")

    with pytest.raises(AssessmentError, match="allowed knowledge tags are unavailable"):
        AssessmentAgent(
            llm_chat=fake_chat,
            competition_mode=True,
        ).generate(_phase4_rag_payload("beginner"))

    assert calls == 0


def test_phase4_rag_assessment_normalizes_live_schema_drift():
    payload = _phase4_rag_payload()
    response = generate_assessment_by_rules(payload)
    response["source"] = "llm"
    response["fallback_used"] = False
    response["difficulty"] = "入门到中级"
    response["short_answer_questions"][0].pop("explanation")
    practice = response["practice_tasks"][0]
    practice["deliverables"] = "RAG 配置记录"
    practice["prerequisites"] = "理解本章 RAG 流程"
    practice["validation_criterion"] = "回答能展示来源并通过自检"
    practice.pop("validation_criteria")
    practice["common_errors"] = "引用缺失"
    practice["troubleshooting"] = "检查检索结果和提示词"
    practice.pop("assessment_dimension")
    practice.pop("expected_capability")
    response["reference_answers"] = [
        item["answer"] for item in response["reference_answers"]
    ]
    response["rubrics"] = [
        {"question_id": item["item_id"], "criterion": "能对应题目目标", "max_score": 10}
        for item in response["rubrics"]
    ]

    async def fake_chat(**kwargs):
        return json.dumps(response, ensure_ascii=False)

    result = AssessmentAgent(llm_chat=fake_chat).generate(payload)

    assert result["source"] == "llm"
    assert result["fallback_used"] is False
    assert result["difficulty"] == "intermediate"
    assert result["short_answer_questions"][0]["explanation"]
    assert result["practice_tasks"][0]["validation_criteria"] == [
        "回答能展示来源并通过自检"
    ]
    assert result["practice_tasks"][0]["common_errors"][0]["symptom"] == "引用缺失"
    assert result["practice_tasks"][0]["troubleshooting"][0]["check"] == (
        "检查检索结果和提示词"
    )
    assert len(result["reference_answers"]) == 5
    assert len(result["rubrics"]) == 5


def test_phase4_rag_assessment_compacts_live_output_fields():
    payload = _phase4_rag_payload()
    response = generate_assessment_by_rules(payload)
    response["source"] = "llm"
    response["fallback_used"] = False
    long_text = "这是一段用于验证正式验收压缩策略的超长说明文字" * 20
    for quiz in response["quiz_questions"]:
        quiz["question"] = long_text
        quiz["options"] = [
            {"label": "A", "text": long_text},
            {"label": "B", "text": long_text},
            {"label": "C", "text": long_text},
        ]
        quiz["explanation"] = long_text
        quiz["related_chapter_goal"] = long_text
        quiz["expected_capability"] = long_text
    short_answer = response["short_answer_questions"][0]
    short_answer["question"] = long_text
    short_answer["reference_answer"] = long_text
    short_answer["explanation"] = long_text
    short_answer["related_chapter_goal"] = long_text
    short_answer["expected_capability"] = long_text
    practice = response["practice_tasks"][0]
    practice["title"] = long_text
    practice["description"] = long_text
    practice["steps"] = [long_text] * 5
    practice["expected_observations"] = [long_text] * 5
    practice["deliverables"] = [long_text] * 3
    practice["reference_answer"] = long_text
    practice["prerequisites"] = [long_text] * 3
    practice["validation_criteria"] = [long_text] * 3
    practice["common_errors"] = [
        {"symptom": long_text, "likely_cause": long_text},
        {"symptom": long_text, "likely_cause": long_text},
    ]
    practice["troubleshooting"] = [
        {"check": long_text, "action": long_text, "expected_result": long_text},
        {"check": long_text, "action": long_text, "expected_result": long_text},
    ]
    response["reference_answers"] = [
        {**item, "answer": long_text} for item in response["reference_answers"]
    ]
    response["rubrics"] = [
        {
            **item,
            "criteria": [
                {"criterion": long_text, "points": item["criteria"][0]["points"]}
            ],
        }
        for item in response["rubrics"]
    ]

    async def fake_chat(**kwargs):
        return json.dumps(response, ensure_ascii=False)

    result = AssessmentAgent(llm_chat=fake_chat).generate(payload)

    assert result["source"] == "llm"
    assert all(len(item["question"]) <= 46 for item in result["quiz_questions"])
    assert all(len(item["options"]) == 2 for item in result["quiz_questions"])
    assert all(
        len(option["text"]) <= 16
        for item in result["quiz_questions"]
        for option in item["options"]
    )
    assert all(len(item["explanation"]) <= 52 for item in result["quiz_questions"])
    assert len(result["short_answer_questions"][0]["reference_answer"]) <= 70
    compact_practice = result["practice_tasks"][0]
    assert len(compact_practice["steps"]) == 3
    assert len(compact_practice["deliverables"]) == 1
    assert len(compact_practice["prerequisites"]) == 1
    assert len(compact_practice["validation_criteria"]) == 1
    assert len(compact_practice["common_errors"]) == 1
    assert len(compact_practice["troubleshooting"]) == 1
    assert all(len(item) <= 28 for item in compact_practice["steps"])
    assert all(len(item["answer"]) <= 52 for item in result["reference_answers"])
    assert all(
        len(rubric["criteria"][0]["criterion"]) <= 52
        for rubric in result["rubrics"]
    )


def test_phase4_rag_assessment_normalizes_companion_maps_and_numeric_ids():
    payload = _phase4_rag_payload()
    response = generate_assessment_by_rules(payload)
    response["source"] = "llm"
    response["fallback_used"] = False
    for index, item in enumerate(response["quiz_questions"], start=1):
        item["question_id"] = index
    response["short_answer_questions"][0]["question_id"] = 4
    response["practice_tasks"][0]["task_id"] = 5
    response["reference_answers"] = {
        "q1": "答案一",
        "q2": "答案二",
        "q3": "答案三",
        "sa1": "简答答案",
        "pt1": "实践答案",
    }
    response["rubrics"] = {
        "q1": "选择正确且说明依据",
        "q2": "选择正确且说明依据",
        "q3": "选择正确且说明依据",
        "sa1": "覆盖评估指标",
        "pt1": "提交可检查交付物",
    }

    async def fake_chat(**kwargs):
        return json.dumps(response, ensure_ascii=False)

    result = AssessmentAgent(llm_chat=fake_chat).generate(payload)

    item_ids = [
        *(item["question_id"] for item in result["quiz_questions"]),
        result["short_answer_questions"][0]["question_id"],
        result["practice_tasks"][0]["task_id"],
    ]
    assert item_ids == ["1", "2", "3", "4", "5"]
    assert {item["item_id"] for item in result["reference_answers"]} == set(item_ids)
    assert {item["item_id"] for item in result["rubrics"]} == set(item_ids)
    assert result["source"] == "llm"


def test_phase4_rag_assessment_rejects_forbidden_nested_fields():
    payload = _phase4_rag_payload()
    response = generate_assessment_by_rules(payload)
    response["quiz_questions"][0]["retrieval_evidence"] = ["forbidden"]

    calls = []

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        return json.dumps(response, ensure_ascii=False)

    result = AssessmentAgent(llm_chat=fake_chat).generate(payload)

    assert result["source"] == "fallback"
    assert "retrieval_evidence" not in result["quiz_questions"][0]
    assert "concept_understanding" in calls[1]["messages"][1]["content"]


def test_non_rag_assessment_output_does_not_add_phase4_contract_fields():
    result = generate_assessment_by_rules(_sample_payload())

    assert "learner_segment" not in result
    assert all("assessment_dimension" not in item for item in result["quiz_questions"])
    assert "prerequisites" not in result["practice_tasks"][0]


def test_non_rag_assessment_llm_request_does_not_leak_phase4_fields():
    captured: dict[str, object] = {}

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        raise RuntimeError("stop after capture")

    AssessmentAgent(llm_chat=fake_chat).generate(_sample_payload())
    prompt = captured["messages"][1]["content"]

    assert "learner_segment" not in prompt
    assert "course_title" not in prompt


def _llm_response_json() -> str:
    return """
<think>hidden</think>
```json
{
  "quiz_questions": [
    {
      "question_id": "quiz-1",
      "question": "路径参数最适合表达什么？",
      "options": [
        {"label": "A", "text": "资源标识"},
        {"label": "B", "text": "页面颜色"},
        {"label": "C", "text": "登录背景图"},
        {"label": "D", "text": "无关描述"}
      ],
      "answer": "A",
      "explanation": "路径参数常用于表达 URL 中的资源标识。",
      "related_knowledge_points": ["路径参数"],
      "related_chapter_goal": "理解 FastAPI 接口如何接收参数并返回稳定 JSON 响应",
      "difficulty": "入门到中级",
      "score": 10
    },
    {
      "question_id": "quiz-2",
      "question": "请求体通常用于传递哪类数据？",
      "options": [
        {"label": "A", "text": "结构化输入"},
        {"label": "B", "text": "浏览器宽度"},
        {"label": "C", "text": "按钮颜色"},
        {"label": "D", "text": "无关噪声"}
      ],
      "answer": "A",
      "explanation": "请求体适合承载结构化输入数据。",
      "related_knowledge_points": ["请求体"],
      "related_chapter_goal": "理解 FastAPI 接口如何接收参数并返回稳定 JSON 响应",
      "difficulty": "入门到中级",
      "score": 10
    },
    {
      "question_id": "quiz-3",
      "question": "响应模型的主要价值是什么？",
      "options": [
        {"label": "A", "text": "约束稳定输出字段"},
        {"label": "B", "text": "替代数据库"},
        {"label": "C", "text": "生成头像"},
        {"label": "D", "text": "跳过校验"}
      ],
      "answer": "A",
      "explanation": "响应模型能帮助接口返回稳定字段。",
      "related_knowledge_points": ["响应模型"],
      "related_chapter_goal": "理解 FastAPI 接口如何接收参数并返回稳定 JSON 响应",
      "difficulty": "入门到中级",
      "score": 10
    }
  ],
  "short_answer_questions": [
    {
      "question_id": "short-1",
      "question": "简述请求体和响应模型的关系。",
      "reference_answer": "请求体约束输入，响应模型约束输出，两者共同保证接口输入输出稳定。",
      "related_knowledge_points": ["请求体", "响应模型"],
      "related_chapter_goal": "理解 FastAPI 接口如何接收参数并返回稳定 JSON 响应",
      "difficulty": "入门到中级",
      "score": 15
    }
  ],
  "practice_tasks": [
    {
      "task_id": "practice-1",
      "title": "设计一个课程详情接口",
      "description": "定义一个接收 course_id 并返回课程标题、摘要和章节列表的接口草案。",
      "steps": ["写出输入字段", "写出响应 JSON", "说明校验方式"],
      "deliverables": ["接口字段说明", "响应示例"],
      "reference_answer": "成果应包含 course_id 输入、稳定 JSON 输出和必要的数据校验说明。",
      "related_knowledge_points": ["路径参数", "响应模型"],
      "related_chapter_goal": "理解 FastAPI 接口如何接收参数并返回稳定 JSON 响应",
      "estimated_minutes": 30,
      "difficulty": "入门到中级",
      "score": 40
    }
  ],
  "reference_answers": [
    {"item_id": "quiz-1", "item_type": "quiz", "answer": "A"},
    {"item_id": "quiz-2", "item_type": "quiz", "answer": "A"},
    {"item_id": "quiz-3", "item_type": "quiz", "answer": "A"},
    {"item_id": "short-1", "item_type": "short_answer", "answer": "请求体约束输入，响应模型约束输出，两者共同保证接口输入输出稳定。"},
    {"item_id": "practice-1", "item_type": "practice_task", "answer": "成果应包含 course_id 输入、稳定 JSON 输出和必要的数据校验说明。"}
  ],
  "rubrics": [
    {"item_id": "quiz-1", "item_type": "quiz", "criteria": [{"criterion": "选择正确答案", "points": 10}], "total_score": 10},
    {"item_id": "quiz-2", "item_type": "quiz", "criteria": [{"criterion": "选择正确答案", "points": 10}], "total_score": 10},
    {"item_id": "quiz-3", "item_type": "quiz", "criteria": [{"criterion": "选择正确答案", "points": 10}], "total_score": 10},
    {"item_id": "short-1", "item_type": "short_answer", "criteria": [{"criterion": "说明输入输出约束关系", "points": 15}], "total_score": 15},
    {"item_id": "practice-1", "item_type": "practice_task", "criteria": [{"criterion": "交付接口字段说明和响应示例", "points": 40}], "total_score": 40}
  ],
  "estimated_minutes": 54,
  "difficulty": "入门到中级",
  "confidence": 0.83
}
```
"""


def _alias_response_json() -> str:
    return json.dumps(
        {
            "multiple_choice": [
                {
                    "question": "What does a path parameter identify?",
                    "choices": ["A. A resource id", "B. A theme color", "C. A browser width"],
                    "correct_answer": "A",
                    "explanation": "Path parameters usually identify a resource in the URL.",
                    "related_knowledge_points": ["路径参数"],
                    "related_chapter_goal": _sample_payload()["chapter_goal"],
                    "difficulty": "beginner",
                },
                {
                    "question": "Which field usually carries structured input?",
                    "choices": ["A. Request body", "B. Button radius", "C. Page shadow"],
                    "correct_answer": "A",
                    "explanation": "The request body carries structured input data.",
                    "related_knowledge_points": ["请求体"],
                    "related_chapter_goal": _sample_payload()["chapter_goal"],
                    "difficulty": "beginner",
                },
                {
                    "question": "Why define a response model?",
                    "choices": ["A. To stabilize output fields", "B. To skip validation", "C. To hide data"],
                    "correct_answer": "A",
                    "explanation": "A response model constrains and documents stable output fields.",
                    "related_knowledge_points": ["响应模型"],
                    "related_chapter_goal": _sample_payload()["chapter_goal"],
                    "difficulty": "beginner",
                },
            ],
            "short_questions": [
                {
                    "question": "Explain how request body and response model work together.",
                    "reference": "The request body constrains input and the response model constrains output.",
                    "related_knowledge_points": ["请求体", "响应模型"],
                    "related_chapter_goal": _sample_payload()["chapter_goal"],
                    "difficulty": "beginner",
                },
                {
                    "question": "Why should API output fields be stable?",
                    "reference": "Stable fields make the API easier to validate, document, and consume.",
                    "related_knowledge_points": ["响应模型"],
                    "related_chapter_goal": _sample_payload()["chapter_goal"],
                    "difficulty": "beginner",
                },
            ],
            "exercises": [
                {
                    "title": "Design a course detail endpoint",
                    "task_goal": "Draft a small API endpoint with stable input and output fields.",
                    "operation_steps": [
                        "Define the path parameter",
                        "Write the request or query fields",
                        "Write the JSON response example",
                    ],
                    "outputs": ["Endpoint field list", "JSON response example"],
                    "acceptance_criteria": ["The response contains stable fields"],
                    "common_errors": ["Missing response model"],
                    "related_knowledge_points": ["路径参数", "响应模型"],
                    "related_chapter_goal": _sample_payload()["chapter_goal"],
                    "estimated_minutes": 30,
                    "difficulty": "beginner",
                }
            ],
            "estimated_minutes": 55,
            "difficulty": "beginner",
            "confidence": 0.82,
        },
        ensure_ascii=False,
    )


def _quiz_only_response_json() -> str:
    alias_payload = json.loads(_alias_response_json())
    return json.dumps(
        {
            "quiz_questions": alias_payload["multiple_choice"],
            "estimated_minutes": 24,
            "difficulty": "beginner",
            "confidence": 0.78,
        },
        ensure_ascii=False,
    )


def test_parse_assessment_response_preserves_model_supplied_refs_and_rubrics():
    result = parse_assessment_response(_llm_response_json(), _sample_payload())

    assert result["source"] == "llm"
    assert result["fallback_used"] is False
    with pytest.raises(AssessmentError):
        parse_assessment_response(
            _llm_response_json(),
            _sample_payload(),
            finish_reason="length",
        )
    assert len(result["quiz_questions"]) == 3
    assert len(result["short_answer_questions"]) == 1
    assert len(result["practice_tasks"]) == 1
    assert len(result["reference_answers"]) == 5
    assert len(result["rubrics"]) == 5
    assert result["quiz_questions"][0]["answer"] == "A"
    assert result["quiz_questions"][0]["related_knowledge_points"] == ["路径参数"]
    assert result["tiered_practices"] is None
    assert result["chapter_quiz"] is None
    assert "<think>" not in str(result)


def test_parse_assessment_response_rejects_alias_payload_missing_answers_and_rubrics():
    with pytest.raises(AssessmentError):
        parse_assessment_response(_alias_response_json(), _sample_payload())


def test_parse_assessment_response_rejects_choice_alias_without_complete_contract():
    response_text = json.dumps(
        {
            "choice_questions": json.loads(_alias_response_json())["multiple_choice"],
            "short_answer_questions": json.loads(_alias_response_json())["short_questions"],
            "practice_tasks": json.loads(_alias_response_json())["exercises"],
            "estimated_minutes": 55,
            "difficulty": "beginner",
            "confidence": 0.82,
        },
        ensure_ascii=False,
    )

    with pytest.raises(AssessmentError):
        parse_assessment_response(response_text, _sample_payload())


def test_parse_assessment_response_rejects_nested_incomplete_assessment_payload():
    nested_response = json.dumps(
        {
            "result": {
                "assessment": json.loads(_alias_response_json()),
            }
        },
        ensure_ascii=False,
    )

    with pytest.raises(AssessmentError):
        parse_assessment_response(nested_response, _sample_payload())


def test_parse_assessment_response_reports_specific_shortage_for_empty_nested_tests():
    nested_response = json.dumps(
        {
            "result": {
                "tests": {
                    "quiz": [],
                    "short_answer": [],
                    "hands_on_tasks": [],
                }
            }
        },
        ensure_ascii=False,
    )

    with pytest.raises(AssessmentError, match="assessment output missing fields"):
        parse_assessment_response(nested_response, _sample_payload())


def test_parse_assessment_response_rejects_mixed_question_array_without_full_contract():
    mixed_response = json.dumps(
        {
            "questions": [
                {
                    "type": "quiz",
                    "question": "路径参数最适合表达什么？",
                    "choices": ["A. 资源标识", "B. 页面颜色", "C. 无关噪声"],
                    "correct_answer": "A",
                    "explanation": "路径参数常用于表达 URL 中的资源标识。",
                },
                {
                    "type": "quiz",
                    "question": "请求体通常承载什么？",
                    "choices": ["A. 结构化输入", "B. 按钮颜色", "C. 浏览器宽度"],
                    "correct_answer": "A",
                    "explanation": "请求体适合承载结构化输入数据。",
                },
                {
                    "type": "quiz",
                    "question": "响应模型的主要价值是什么？",
                    "choices": ["A. 稳定输出字段", "B. 跳过校验", "C. 替代数据库"],
                    "correct_answer": "A",
                    "explanation": "响应模型能帮助接口返回稳定字段。",
                },
                {
                    "type": "short_answer",
                    "question": "说明请求体和响应模型如何配合。",
                    "answer": "请求体约束输入，响应模型约束输出。",
                },
                {
                    "type": "practice_task",
                    "title": "设计课程详情接口",
                    "description": "完成一个稳定输入输出的接口草案。",
                    "steps": ["定义输入", "写出输出", "说明校验"],
                    "deliverables": ["字段说明", "响应示例"],
                    "reference_answer": "成果应包含输入、稳定输出和校验说明。",
                },
            ],
            "difficulty": "入门到中级",
        },
        ensure_ascii=False,
    )

    with pytest.raises(AssessmentError):
        parse_assessment_response(mixed_response, _sample_payload())


def test_parse_assessment_response_rejects_missing_fields():
    with pytest.raises(AssessmentError):
        parse_assessment_response('{"quiz_questions": []}', _sample_payload())


def test_parse_assessment_response_rejects_quiz_only_instead_of_inventing_assessment():
    with pytest.raises(AssessmentError):
        parse_assessment_response(_quiz_only_response_json(), _sample_payload())


def test_parse_assessment_response_does_not_derive_optional_assessment_views():
    result = parse_assessment_response(_llm_response_json(), _sample_payload())

    assert result["source"] == "llm"
    assert result["fallback_used"] is False
    assert result["tiered_practices"] is None
    assert result["chapter_quiz"] is None


@pytest.mark.parametrize(
    "field",
    [
        "top_difficulty",
        "quiz_related_points",
        "practice_steps",
        "reference_answer",
        "rubric_criterion",
    ],
)
def test_parse_assessment_response_rejects_blank_model_assessment_content(field: str):
    payload = json.loads(_llm_response_json().split("```json", 1)[1].rsplit("```", 1)[0])
    if field == "top_difficulty":
        payload["difficulty"] = "  "
    elif field == "quiz_related_points":
        payload["quiz_questions"][0]["related_knowledge_points"] = [""]
    elif field == "practice_steps":
        payload["practice_tasks"][0]["steps"] = ["", "  "]
    elif field == "reference_answer":
        payload["reference_answers"][0]["answer"] = "  "
    else:
        payload["rubrics"][0]["criteria"][0]["criterion"] = "  "

    with pytest.raises(AssessmentError):
        parse_assessment_response(json.dumps(payload, ensure_ascii=False), _sample_payload())


def test_assessment_derivation_helpers_are_available_for_backend_completion():
    parsed = parse_assessment_response(_llm_response_json(), _sample_payload())

    tiered = derive_tiered_practices_from_practice_task(
        parsed["practice_tasks"][0],
        request=_sample_payload(),
    )
    chapter_quiz = derive_chapter_quiz_from_questions(
        quiz_questions=parsed["quiz_questions"],
        short_answer_questions=parsed["short_answer_questions"],
        estimated_minutes=parsed["estimated_minutes"],
    )

    assert set(tiered) == {"basic", "advanced", "challenge"}
    assert tiered["basic"]
    assert tiered["advanced"]
    assert tiered["challenge"]
    assert len(chapter_quiz["quiz_questions"]) == len(parsed["quiz_questions"])
    assert chapter_quiz["short_answer_questions"]
    assert chapter_quiz["total_score"] > 0


def test_generate_assessment_by_rules_matches_mvp_counts_and_traceability():
    result = generate_assessment_by_rules(_sample_payload())

    assert result["source"] == "fallback"
    assert result["fallback_used"] is True
    assert 3 <= len(result["quiz_questions"]) <= 5
    assert 1 <= len(result["short_answer_questions"]) <= 3
    assert len(result["practice_tasks"]) == 1
    for item in result["quiz_questions"]:
        assert item["answer"]
        assert item["related_knowledge_points"]
        assert item["related_chapter_goal"] == _sample_payload()["chapter_goal"]
    for item in result["short_answer_questions"]:
        assert item["reference_answer"]
        assert item["related_knowledge_points"]
    assert result["practice_tasks"][0]["reference_answer"]
    assert set(result["tiered_practices"]) == {"basic", "advanced", "challenge"}
    assert "概念识别" in result["tiered_practices"]["basic"][0]["title"]
    assert "步骤应用" in result["tiered_practices"]["advanced"][0]["title"]
    assert "综合交付" in result["tiered_practices"]["challenge"][0]["title"]
    assert result["chapter_quiz"]["quiz_questions"]
    assert result["estimated_minutes"] > 0
    assert result["confidence"] > 0


def test_assessment_agent_falls_back_when_llm_fails():
    class FailingLLMClient:
        settings = SimpleNamespace(llm_max_tokens=1024, llm_temperature=0.2)

        def chat_text(self, *args, **kwargs):
            raise LLMClientError("provider unavailable")

    agent = AssessmentAgent(llm_client=FailingLLMClient())

    result = agent.generate(_sample_payload())

    assert result["source"] == "fallback"
    assert result["fallback_used"] is True
    assert len(result["quiz_questions"]) == 4
    assert len(result["short_answer_questions"]) == 2
    assert len(result["practice_tasks"]) == 1
    assert result["tiered_practices"]["basic"]
    assert result["chapter_quiz"]["short_answer_questions"]


def _part_quiz_json() -> str:
    quizzes = []
    for index in range(1, 4):
        quizzes.append(
            {
                "question": f"测试选择题{index}：下列关于路径参数的说法哪项正确？",
                "options": [
                    {"label": "A", "text": "路径参数从URL模板中提取"},
                    {"label": "B", "text": "与路径参数无关的干扰说法"},
                ],
                "answer": "A",
                "explanation": "路径参数自URL模板中提取并注入函数参数。",
                "related_knowledge_points": ["路径参数"],
                "related_chapter_goal": "理解 FastAPI 接口如何接收参数并返回稳定 JSON 响应",
                "difficulty": "入门到中级",
                "score": 10,
                "reference_answer": "正确答案为 A。",
                "criteria": [{"criterion": "概念准确", "points": 10}],
            }
        )
    return json.dumps({"quizzes": quizzes}, ensure_ascii=False)


def _part_short_json() -> str:
    return json.dumps(
        {
            "items": [
                {
                    "question": "请结合示例说明请求体的作用。",
                    "reference_answer": "请求体承载客户端提交的数据，需给出定义与一个示例。",
                    "related_knowledge_points": ["请求体"],
                    "related_chapter_goal": "理解 FastAPI 接口如何接收参数并返回稳定 JSON 响应",
                    "difficulty": "入门到中级",
                    "score": 15,
                    "criteria": [{"criterion": "要点准确", "points": 8}],
                }
            ]
        },
        ensure_ascii=False,
    )


def _part_practice_json() -> str:
    return json.dumps(
        {
            "practice": {
                "title": "实现最小参数校验接口",
                "description": "按本章要点顺序实现一个最小可运行接口并自查结果。",
                "steps": ["明确输入输出", "实现核心流程", "运行并核对结果"],
                "deliverables": ["可运行代码"],
                "reference_answer": "实现覆盖本章要点且结果可复现。",
                "related_knowledge_points": ["请求体", "响应模型"],
                "related_chapter_goal": "理解 FastAPI 接口如何接收参数并返回稳定 JSON 响应",
                "estimated_minutes": 35,
                "difficulty": "入门到中级",
                "score": 40,
                "criteria": [{"criterion": "流程可复现", "points": 20}],
            }
        },
        ensure_ascii=False,
    )


def test_assessment_part_level_degradation_marks_fallback_without_raw_excerpt():
    class MissingFieldsLLMClient:
        settings = SimpleNamespace(llm_max_tokens=1024, llm_temperature=0.2)

        def chat_text(self, *args, **kwargs):
            return '{"questions": []}'

    agent = AssessmentAgent(llm_client=MissingFieldsLLMClient())

    result = agent.generate(_sample_payload())

    # Every part missed its schema; per-part rule fallbacks still assemble a
    # complete package, and provider output never leaks into the payload.
    assert result["source"] == "fallback"
    assert result["fallback_used"] is True
    assert result["assessment_part_generation"]["parts_llm"] == 0
    assert len(result["quiz_questions"]) >= 3
    assert len(result["short_answer_questions"]) >= 1
    assert len(result["practice_tasks"]) == 1
    assert "llm_raw_response_excerpt" not in result


def test_assessment_part_level_repairs_invalid_part_without_rule_degradation():
    calls: list[list[dict[str, str]]] = []
    responses = iter(
        [
            '{"quizzes": []}',
            _part_quiz_json(),
            _part_short_json(),
            _part_practice_json(),
        ]
    )

    async def fake_chat(**kwargs):
        calls.append(kwargs["messages"])
        return next(responses)

    agent = AssessmentAgent(llm_chat=fake_chat)

    result = agent.generate(_sample_payload())

    assert result["source"] == "llm"
    assert result["fallback_used"] is False
    assert result["assessment_part_generation"]["parts_llm"] == 3
    assert len(result["quiz_questions"]) == 3
    # One bounded repair retry inside the quiz part; other parts pass first try.
    assert len(calls) == 4
    assert "上一次输出未通过字段或长度校验" not in calls[0][-1]["content"]
    assert "上一次输出未通过字段或长度校验" in calls[1][-1]["content"]


def test_assessment_part_prompts_require_inline_answers_within_budget():
    captured: list[dict[str, object]] = []

    async def fake_chat(**kwargs):
        captured.append(kwargs)
        return [_part_quiz_json(), _part_short_json(), _part_practice_json()][
            len(captured) - 1
        ]

    agent = AssessmentAgent(llm_chat=fake_chat)

    result = agent.generate(_sample_payload())

    assert result["source"] == "llm"
    assert [call["max_tokens"] for call in captured] == [1800, 900, 1100]
    for call in captured:
        system_prompt = call["messages"][0]["content"]
        user_prompt = call["messages"][-1]["content"]
        assert "JSON" in system_prompt
        assert "reference_answer" in user_prompt
        assert "criteria" in user_prompt
        assert "tiered_practices" not in system_prompt
        assert "chapter_quiz" not in system_prompt
    # Items carry inline answers and rubric criteria; the assembler splits the
    # cross-referenced arrays so id mismatch cannot occur structurally.
    assert {r["item_type"] for r in result["reference_answers"]} == {
        "quiz",
        "short_answer",
        "practice_task",
    }


def test_parse_assessment_response_accepts_tiered_practices_and_chapter_quiz():
    payload = json.loads(_llm_response_json().split("```json", 1)[1].rsplit("```", 1)[0])
    payload["tiered_practices"] = {
        "basic": [
            {
                "task_id": "basic-1",
                "title": "概念识别练习",
                "description": "识别路径参数、请求体和响应模型。",
                "steps": ["列出概念", "说明关系"],
                "deliverables": ["概念清单"],
                "reference_answer": "应能说明三个概念的作用。",
                "related_knowledge_points": ["路径参数"],
                "related_chapter_goal": _sample_payload()["chapter_goal"],
                "estimated_minutes": 12,
                "difficulty": "基础",
                "score": 20,
            }
        ],
        "advanced": [],
        "challenge": [],
    }
    payload["chapter_quiz"] = {
        "estimated_minutes": 28,
        "total_score": 45,
    }

    result = parse_assessment_response(json.dumps(payload, ensure_ascii=False), _sample_payload())

    assert result["tiered_practices"]["basic"][0]["title"] == "概念识别练习"
    assert result["tiered_practices"]["advanced"] == []
    assert result["tiered_practices"]["challenge"] == []
    assert result["chapter_quiz"]["estimated_minutes"] == 28
    assert result["chapter_quiz"]["total_score"] == 45


def test_assessment_part_level_falls_back_only_after_bounded_retries():
    calls: list[list[dict[str, str]]] = []

    async def fake_chat(**kwargs):
        calls.append(kwargs["messages"])
        return '{"quizzes": []}'

    agent = AssessmentAgent(llm_chat=fake_chat)

    result = agent.generate(_sample_payload())

    # 3 parts x (1 primary + 2 bounded retries); only then rule degradation.
    assert len(calls) == 9
    assert result["source"] == "fallback"
    assert result["fallback_used"] is True
    assert result["assessment_part_generation"]["parts_llm"] == 0
    assert result["assessment_part_generation"]["parts_total"] == 3
    assert "assessment_parts_fallback:3" in result["generation_events"]
    assert len(result["quiz_questions"]) >= 3
