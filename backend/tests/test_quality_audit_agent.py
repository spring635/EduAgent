import json
import logging
from types import SimpleNamespace

import pytest

from app.agents.quality_audit_agent import QualityAuditAgent
from app.agents.quality_audit_agent import QualityAuditError
from app.agents.quality_audit_agent import audit_quality_by_rules
from app.agents.quality_audit_agent import parse_quality_audit_response
from app.core.config import get_settings
from app.llm.client import LLMClientError
from app.services import llm_service


def _sample_payload() -> dict[str, object]:
    return {
        "raw_learning_goal": "我想学习 FastAPI 接口开发",
        "goal_recognition_result": {
            "domain": "后端开发",
            "topic": "FastAPI 接口开发",
            "target_depth": "完成一个可运行 Demo",
            "intent_type": "项目实操",
            "confidence": 0.86,
        },
        "profile_diagnosis_result": {
            "baseline_level": "入门基础",
            "weaknesses": ["请求参数"],
            "recommended_difficulty": "入门到中级",
            "confidence": 0.82,
        },
        "course_planning_result": {
            "course_title": "FastAPI 接口开发工作坊",
            "course_summary": "面向后端开发入门者，学习 FastAPI 接口开发。",
            "modules": [
                {
                    "module_title": "接口基础",
                    "chapters": [
                        {
                            "chapter_title": "请求参数与响应结构",
                            "chapter_goal": "理解 FastAPI 接口如何接收参数并返回稳定 JSON 响应",
                            "key_points": ["路径参数", "请求体", "响应模型"],
                            "difficulty": "入门到中级",
                        }
                    ],
                },
                {"module_title": "数据校验", "chapters": []},
                {"module_title": "小项目实战", "chapters": []},
            ],
            "difficulty_progression": "入门到中级",
        },
        "chapter_content_result": {
            "chapter_title": "请求参数与响应结构",
            "learning_objectives": [
                "理解路径参数与请求体",
                "掌握响应模型的稳定输出价值",
            ],
            "intro": "本章围绕 FastAPI 接口开发中的请求参数、请求体和响应模型展开。",
            "sections": [
                {
                    "section_title": "路径参数",
                    "explanation": "路径参数用于表达资源标识，是接口设计中的基础入口。",
                    "key_terms": ["路径参数"],
                },
                {
                    "section_title": "请求体与响应模型",
                    "explanation": "请求体承载结构化输入，响应模型约束稳定 JSON 输出。",
                    "key_terms": ["请求体", "响应模型"],
                },
            ],
            "examples": [
                {
                    "title": "课程详情接口",
                    "description": "使用 course_id 查询课程详情并返回稳定 JSON 响应。",
                    "steps": ["定义路径参数", "声明请求体", "设置响应模型"],
                }
            ],
            "summary": "完成本章后，可以解释路径参数、请求体、响应模型在 FastAPI 接口中的作用。",
        },
        "assessment_result": {
            "quiz_questions": [
                {
                    "question_id": "quiz-1",
                    "question": "路径参数最适合表达什么？",
                    "related_knowledge_points": ["路径参数"],
                    "related_chapter_goal": "理解 FastAPI 接口如何接收参数并返回稳定 JSON 响应",
                    "difficulty": "入门到中级",
                },
                {
                    "question_id": "quiz-2",
                    "question": "请求体通常用于传递什么？",
                    "related_knowledge_points": ["请求体"],
                    "related_chapter_goal": "理解 FastAPI 接口如何接收参数并返回稳定 JSON 响应",
                    "difficulty": "入门到中级",
                },
                {
                    "question_id": "quiz-3",
                    "question": "响应模型的价值是什么？",
                    "related_knowledge_points": ["响应模型"],
                    "related_chapter_goal": "理解 FastAPI 接口如何接收参数并返回稳定 JSON 响应",
                    "difficulty": "入门到中级",
                },
            ],
            "short_answer_questions": [
                {
                    "question_id": "short-1",
                    "question": "说明请求体和响应模型如何共同保证接口稳定。",
                    "related_knowledge_points": ["请求体", "响应模型"],
                    "related_chapter_goal": "理解 FastAPI 接口如何接收参数并返回稳定 JSON 响应",
                    "difficulty": "入门到中级",
                }
            ],
            "practice_tasks": [
                {
                    "task_id": "practice-1",
                    "title": "设计课程详情接口",
                    "description": "使用路径参数、请求体和响应模型设计一个接口草案。",
                    "related_knowledge_points": ["路径参数", "请求体", "响应模型"],
                    "related_chapter_goal": "理解 FastAPI 接口如何接收参数并返回稳定 JSON 响应",
                    "difficulty": "入门到中级",
                }
            ],
            "difficulty": "入门到中级",
        },
    }


def _competition_compact_payload() -> dict[str, object]:
    tags = ["rag_overview", "retrieval", "generation", "citation"]
    chapters = [
        {
            "chapter_title": f"RAG compact chapter {index}",
            "intro": (
                "This chapter explains the specific-planning-point through RAG "
                "retrieval, grounded generation, canonical citations, verification, "
                "and a reproducible local workflow with observable acceptance checks."
            ),
            "sections": [
                {"section_title": "retrieve", "explanation": "Retrieve verified chunks."},
                {"section_title": "generate", "explanation": "Generate from evidence."},
                {"section_title": "cite", "explanation": "Cite canonical sources."},
            ],
            "knowledge_tags": tags,
            "difficulty": "beginner",
            "content_type": "full",
            "used_chunk_ids": [f"knowledge://rag/{index}"],
        }
        for index in range(1, 5)
    ]
    quiz_questions = [
        {
            "question_id": f"q{index}",
            "question": f"RAG question {index} about verified evidence",
            "knowledge_tags": [tags[index - 1]],
            "difficulty": "beginner",
        }
        for index in range(1, 4)
    ]
    return {
        "raw_learning_goal": "Understand RAG retrieval, generation, citations, and a local demo",
        "goal_recognition_result": {
            "domain": "RAG",
            "topic": "RAG",
            "target_depth": "beginner local demo",
            "intent_type": "project",
            "confidence": 0.9,
        },
        "profile_diagnosis_result": {
            "baseline_level": "beginner",
            "recommended_difficulty": "beginner",
            "confidence": 0.9,
        },
        "course_planning_result": {
            "course_title": "RAG compact course",
            "modules": [
                {"module_title": "RAG foundations", "chapters": chapters[:2]},
                {"module_title": "RAG practice", "chapters": chapters[2:]},
            ],
            "key_points": ["specific-planning-point"],
            "knowledge_tags": tags,
            "difficulty_progression": "beginner",
        },
        "chapter_content_result": chapters,
        "assessment_result": {
            "quiz_questions": quiz_questions,
            "short_answer_questions": [
                {
                    "question_id": "sa1",
                    "question": "Explain how RAG citations remain verifiable",
                    "knowledge_tags": ["citation"],
                    "difficulty": "beginner",
                }
            ],
            "practice_tasks": [
                {
                    "task_id": "pt1",
                    "title": "Build a grounded RAG demo",
                    "knowledge_tags": tags,
                    "difficulty": "beginner",
                }
            ],
            "assessment_coverage": {
                "full_chapters": 4,
                "covered_chapters": 4,
                "summary_chapters": 0,
            },
        },
    }


def test_competition_compact_rule_audit_uses_controlled_tag_alignment() -> None:
    payload = _competition_compact_payload()

    ordinary = audit_quality_by_rules(payload)
    competition = audit_quality_by_rules(payload, competition_mode=True)

    assert any(
        issue["issue_type"] == "assessment_misalignment"
        for issue in ordinary["issues"]
    )
    assert competition["audit_status"] == "pass"
    assert competition["risk_level"] == "low"
    assert competition["issues"] == []


def test_competition_compact_accepts_one_level_difficulty_progression() -> None:
    payload = _competition_compact_payload()
    payload["profile_diagnosis_result"]["recommended_difficulty"] = "introductory"
    payload["chapter_content_result"][0]["difficulty"] = "foundational"
    payload["chapter_content_result"][1]["difficulty"] = "intermediate"

    result = audit_quality_by_rules(payload, competition_mode=True)

    assert result["difficulty_match"] == 0.82
    assert not any(
        issue["issue_type"] == "difficulty_mismatch"
        for issue in result["issues"]
    )


def test_competition_knowledge_operator_role_oriented_uses_intermediate_level() -> None:
    payload = _competition_compact_payload()
    payload["profile_diagnosis_result"]["recommended_difficulty"] = "role_oriented"
    payload["course_planning_result"]["learner_segment"] = "knowledge_operator"
    payload["course_planning_result"]["difficulty_progression"] = "intermediate"
    for chapter in payload["chapter_content_result"]:
        chapter["difficulty"] = "intermediate"
    for collection_name in (
        "quiz_questions",
        "short_answer_questions",
        "practice_tasks",
    ):
        for item in payload["assessment_result"][collection_name]:
            item["difficulty"] = "intermediate"

    ordinary = audit_quality_by_rules(payload)
    competition = audit_quality_by_rules(payload, competition_mode=True)

    assert ordinary["difficulty_match"] == 0.65
    assert any(
        issue["issue_type"] == "difficulty_mismatch"
        for issue in ordinary["issues"]
    )
    assert competition["difficulty_match"] == 0.82
    assert not any(
        issue["issue_type"] == "difficulty_mismatch"
        for issue in competition["issues"]
    )


def test_competition_quality_prompt_declares_compact_contract() -> None:
    captured: dict[str, object] = {}

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        return json.dumps(
            {
                "audit_status": "pass",
                "risk_level": "low",
                "issues": [],
                "revision_suggestions": [],
                "missing_key_points": [],
                "difficulty_match": 1.0,
                "topic_alignment": 1.0,
                "should_regenerate": False,
                "confidence": 0.9,
            }
        )

    payload = _competition_compact_payload()
    fifth_chapter = {
        **payload["chapter_content_result"][0],
        "chapter_title": "RAG compact chapter 5",
        "used_chunk_ids": ["knowledge://rag/5"],
    }
    payload["chapter_content_result"].append(fifth_chapter)
    payload["course_planning_result"]["modules"].append(
        {"module_title": "RAG operations", "chapters": [fifth_chapter]}
    )
    payload["assessment_result"]["assessment_coverage"].update(
        {"full_chapters": 5, "covered_chapters": 5}
    )

    result = QualityAuditAgent(
        llm_chat=fake_chat,
        use_llm=True,
        competition_mode=True,
    ).audit(payload)

    assert result["source"] == "llm"
    system_prompt = captured["messages"][0]["content"]
    user_prompt = captured["messages"][1]["content"]
    assert "competition_rag_compact_v1" in system_prompt
    assert "2-4 modules" in system_prompt
    assert "4-6 full chapters" in system_prompt
    assert "exactly 2 modules and 4 full chapters" not in system_prompt
    assert "input_summary" in system_prompt
    assert '"contract_profile": "competition_rag_compact_v1"' in captured["messages"][1]["content"]
    assert '"audit_status": "pass"' in captured["messages"][1]["content"]
    assert '"module_count": 3' in user_prompt
    assert '"chapter_count": 5' in user_prompt
    assert '"full_chapters": 5' in user_prompt
    assert '"covered_chapters": 5' in user_prompt


def test_competition_quality_prompt_does_not_count_server_coverage_note_as_chapter() -> None:
    captured: dict[str, object] = {}

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        return json.dumps(
            {
                "audit_status": "pass",
                "risk_level": "low",
                "issues": [],
                "revision_suggestions": [],
                "missing_key_points": [],
                "difficulty_match": 0.82,
                "topic_alignment": 1.0,
                "should_regenerate": False,
                "confidence": 0.9,
            }
        )

    payload = _competition_compact_payload()
    payload["chapter_content_result"].append(
        {
            "coverage_type": "course_slide_outline",
            "full_chapters": 4,
            "summary_chapters": 0,
            "description": "server-owned coverage receipt",
        }
    )

    result = QualityAuditAgent(
        llm_chat=fake_chat,
        use_llm=True,
        competition_mode=True,
    ).audit(payload)

    assert result["source"] == "llm"
    user_prompt = captured["messages"][1]["content"]
    assert '"chapter_count": 4' in user_prompt
    assert '"full_chapters": 4' in user_prompt
    assert '"chapter_count": 5' not in user_prompt


def test_audit_quality_by_rules_passes_aligned_outputs():
    result = audit_quality_by_rules(_sample_payload())

    assert result["audit_status"] == "pass"
    assert result["risk_level"] == "low"
    assert result["issues"] == []
    assert result["missing_key_points"] == []
    assert result["difficulty_match"] >= 0.9
    assert result["topic_alignment"] >= 0.5
    assert result["should_regenerate"] is False
    assert result["source"] == "rules"
    assert result["fallback_used"] is False


def test_formal_rag_nested_assessment_coverage_is_not_reduced_to_first_chapter():
    payload = _sample_payload()
    payload["chapter_content_result"] = [
        {
            **payload["chapter_content_result"],
            "chapter_id": f"chapter-{index}",
            "chapter_title": f"FastAPI 接口开发 {index}",
        }
        for index in range(1, 9)
    ]
    payload["assessment_result"] = {
        "assessment": payload["assessment_result"],
        "assessment_coverage": {
            "full_chapters": 8,
            "covered_chapters": 8,
            "summary_chapters": 0,
        },
        "assessment_generation_stats": {
            "assessment_resource_calls": 5,
            "llm_success_chapters": 8,
            "fallback_chapters": 0,
        },
    }

    result = audit_quality_by_rules(payload)

    assert result["audit_status"] == "pass"
    assert not any(
        issue["issue_type"] == "practice_only_covers_first_chapter"
        for issue in result["issues"]
    )


def test_quality_audit_llm_prompt_counts_nested_formal_assessment():
    captured: dict[str, object] = {}
    payload = _sample_payload()
    payload["assessment_result"] = {
        "assessment": payload["assessment_result"],
        "assessment_coverage": {
            "full_chapters": 8,
            "covered_chapters": 8,
            "summary_chapters": 0,
        },
    }

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        return json.dumps(
            {
                "audit_status": "pass",
                "risk_level": "low",
                "issues": [],
                "revision_suggestions": [],
                "missing_key_points": [],
                "difficulty_match": 0.9,
                "topic_alignment": 0.9,
                "should_regenerate": False,
                "confidence": 0.82,
            },
            ensure_ascii=False,
        )

    QualityAuditAgent(llm_chat=fake_chat, use_llm=True).audit(payload)

    user_prompt = captured["messages"][1]["content"]
    assert '"quiz_count": 3' in user_prompt
    assert '"short_answer_count": 1' in user_prompt
    assert '"practice_count": 1' in user_prompt
    assert '"covered_chapters": 8' in user_prompt


def test_quality_audit_agent_keeps_provider_default_thinking_for_initial_and_repair():
    calls: list[dict[str, object]] = []
    responses = iter(
        [
            '{"risk": "low"}',
            json.dumps(
                {
                    "audit_status": "pass",
                    "risk_level": "low",
                    "issues": [],
                    "revision_suggestions": [],
                    "missing_key_points": [],
                    "difficulty_match": 0.9,
                    "topic_alignment": 0.9,
                    "should_regenerate": False,
                    "confidence": 0.8,
                },
                ensure_ascii=False,
            ),
        ]
    )

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        return next(responses)

    result = QualityAuditAgent(llm_chat=fake_chat, use_llm=True).audit(
        _sample_payload()
    )

    assert result["source"] == "llm"
    assert len(calls) == 2
    assert all("thinking_mode" not in call for call in calls)


def test_quality_audit_agent_can_disable_thinking_for_initial_and_repair():
    calls: list[dict[str, object]] = []
    responses = iter(
        [
            '{"risk": "low"}',
            json.dumps(
                {
                    "audit_status": "pass",
                    "risk_level": "low",
                    "issues": [],
                    "revision_suggestions": [],
                    "missing_key_points": [],
                    "difficulty_match": 0.9,
                    "topic_alignment": 0.9,
                    "should_regenerate": False,
                    "confidence": 0.8,
                },
                ensure_ascii=False,
            ),
        ]
    )

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        return next(responses)

    result = QualityAuditAgent(
        llm_chat=fake_chat,
        use_llm=True,
        disable_thinking=True,
    ).audit(_sample_payload())

    assert result["source"] == "llm"
    assert len(calls) == 2
    assert [call["thinking_mode"] for call in calls] == [
        "disabled_if_supported",
        "disabled_if_supported",
    ]


def test_audit_quality_by_rules_detects_topic_misalignment():
    payload = _sample_payload()
    payload["course_planning_result"] = None
    payload["assessment_result"] = None
    payload["chapter_content_result"] = {
        "chapter_title": "烘焙入门",
        "learning_objectives": ["认识面粉"],
        "intro": "本章讲解蛋糕制作。",
        "sections": [{"section_title": "面粉", "explanation": "面粉用于制作蛋糕。"}],
    }

    result = audit_quality_by_rules(payload)

    assert result["audit_status"] == "failed"
    assert result["risk_level"] == "high"
    assert result["should_regenerate"] is True
    assert any(issue["issue_type"] == "topic_misalignment" for issue in result["issues"])


def test_audit_quality_by_rules_detects_missing_key_points_and_assessment_gap():
    payload = _sample_payload()
    payload["chapter_content_result"] = {
        "chapter_title": "请求参数",
        "learning_objectives": ["理解路径参数", "完成接口说明"],
        "intro": "本章只讲路径参数。",
        "sections": [
            {
                "section_title": "路径参数",
                "explanation": "路径参数用于表达资源标识。",
                "key_terms": ["路径参数"],
            },
            {
                "section_title": "路径参数示例",
                "explanation": "例如 /courses/{course_id}。",
                "key_terms": ["路径参数"],
            },
        ],
        "summary": "本章只覆盖路径参数。",
    }
    payload["assessment_result"] = {
        "quiz_questions": [
            {"question": "页面颜色如何选择？", "related_knowledge_points": ["颜色"]},
            {"question": "按钮圆角如何设置？", "related_knowledge_points": ["样式"]},
            {"question": "图标如何导入？", "related_knowledge_points": ["图标"]},
        ],
        "short_answer_questions": [
            {"question": "说明首页视觉层级。", "related_knowledge_points": ["视觉"]}
        ],
        "practice_tasks": [
            {"title": "设计首页", "related_knowledge_points": ["布局"]}
        ],
        "difficulty": "高级",
    }

    result = audit_quality_by_rules(payload)

    assert result["audit_status"] in {"warning", "failed"}
    assert "请求体" in result["missing_key_points"]
    assert "响应模型" in result["missing_key_points"]
    assert result["difficulty_match"] < 0.7
    assert any(issue["issue_type"] == "assessment_misalignment" for issue in result["issues"])


def test_parse_quality_audit_response_strips_think_and_normalizes_output():
    response_text = """
<think>hidden</think>
```json
{
  "audit_status": "warning",
  "risk_level": "medium",
  "issues": [
    {
      "issue_type": "thin_content",
      "severity": "medium",
      "location": "chapter_content_result",
      "description": "章节内容偏少。",
      "suggestion": "补充分节讲解和案例。",
      "requires_regeneration": false
    }
  ],
  "revision_suggestions": ["补充分节讲解和案例。"],
  "missing_key_points": [],
  "difficulty_match": 0.8,
  "topic_alignment": 0.9,
  "should_regenerate": false,
  "confidence": 0.72
}
```
"""
    result = parse_quality_audit_response(response_text)

    assert result["source"] == "llm"
    assert result["fallback_used"] is False
    with pytest.raises(QualityAuditError):
        parse_quality_audit_response(response_text, finish_reason="length")
    assert result["audit_status"] == "warning"
    assert result["issues"][0]["issue_type"] == "thin_content"
    assert "<think>" not in str(result)


def test_parse_quality_audit_response_does_not_rewrite_model_audit_decision():
    response_text = """
{
  "audit_status": "pass",
  "risk_level": "high",
  "issues": [],
  "revision_suggestions": ["Review the generated assessment before publishing."],
  "missing_key_points": [],
  "difficulty_match": 0.7,
  "topic_alignment": 0.75,
  "should_regenerate": false,
  "confidence": 0.7
}
"""
    result = parse_quality_audit_response(response_text)

    assert result["audit_status"] == "pass"
    assert result["risk_level"] == "high"
    assert result["should_regenerate"] is False


def test_parse_quality_audit_response_does_not_derive_status_from_regenerate_flag():
    response_text = """
{
  "audit_status": "pass",
  "risk_level": "high",
  "issues": [],
  "revision_suggestions": ["Regenerate the course."],
  "missing_key_points": [],
  "difficulty_match": 0.2,
  "topic_alignment": 0.2,
  "should_regenerate": true,
  "confidence": 0.7
}
"""
    result = parse_quality_audit_response(response_text)

    assert result["audit_status"] == "pass"
    assert result["risk_level"] == "high"
    assert result["should_regenerate"] is True


def test_parse_quality_audit_response_rejects_missing_substantive_audit_fields():
    with pytest.raises(QualityAuditError):
        parse_quality_audit_response('{"audit_status": "pass"}')


@pytest.mark.parametrize("field", ["issue_suggestion", "revision_suggestion"])
def test_parse_quality_audit_response_rejects_blank_audit_content(field: str):
    payload = {
        "audit_status": "warning",
        "risk_level": "medium",
        "issues": [
            {
                "issue_type": "thin_content",
                "severity": "medium",
                "description": "章节内容偏少。",
                "suggestion": "补充正文。",
            }
        ],
        "revision_suggestions": ["补充正文。"],
        "missing_key_points": [],
        "difficulty_match": 0.7,
        "topic_alignment": 0.8,
        "should_regenerate": False,
        "confidence": 0.75,
    }
    if field == "issue_suggestion":
        payload["issues"][0]["suggestion"] = "  "
    else:
        payload["revision_suggestions"] = [""]

    with pytest.raises(QualityAuditError):
        parse_quality_audit_response(json.dumps(payload, ensure_ascii=False))


def test_parse_quality_audit_response_normalizes_compatible_aliases():
    response_text = """
{
  "review_status": "warning",
  "risk": "medium",
  "problems": [],
  "suggestions": [],
  "missing_key_points": [],
  "difficulty_match": 0.62,
  "topic_alignment": 0.62,
  "should_regenerate": false,
  "confidence": 0.7
}
"""

    result = parse_quality_audit_response(response_text)

    assert result["audit_status"] == "warning"
    assert result["risk_level"] == "medium"
    assert result["issues"] == []
    assert result["revision_suggestions"] == []
    assert result["difficulty_match"] == 0.62
    assert result["topic_alignment"] == 0.62


def test_parse_quality_audit_response_normalizes_singular_repair_aliases():
    response_text = """
{
  "reviewStatus": "passed",
  "riskLevel": "low",
  "problems": {
    "type": "minor_gap",
    "severity": "warning",
    "detail": "课程中有一处说明可以更具体。",
    "recommendation": "人工复核发布说明。",
    "requiresRegeneration": "false"
  },
  "revision_suggestion": "人工复核发布说明。",
  "missingKeyPoint": "发布前检查引用展示。",
  "difficultyMatch": "82%",
  "topicAlignment": 0.88,
  "shouldRegenerate": "false",
  "confidence": "76%"
}
"""

    result = parse_quality_audit_response(response_text)

    assert result["audit_status"] == "pass"
    assert result["risk_level"] == "low"
    assert result["issues"][0]["issue_type"] == "minor_gap"
    assert result["issues"][0]["severity"] == "medium"
    assert result["issues"][0]["suggestion"] == "人工复核发布说明。"
    assert result["issues"][0]["requires_regeneration"] is False
    assert result["revision_suggestions"] == ["人工复核发布说明。"]
    assert result["missing_key_points"] == ["发布前检查引用展示。"]
    assert result["difficulty_match"] == 0.82
    assert result["topic_alignment"] == 0.88
    assert result["should_regenerate"] is False
    assert result["confidence"] == 0.76


def test_parse_quality_audit_response_rejects_missing_status():
    with pytest.raises(QualityAuditError):
        parse_quality_audit_response('{"risk": "low"}')


def test_quality_audit_schema_failure_records_safe_trace_metadata():
    traces = [
        {
            "provider": "openai_compatible",
            "model": "deepseek-v4-flash",
            "attempt_count": 1,
            "retry_count": 0,
            "repair_count": 0,
            "partial_output": False,
            "partial_recovered": False,
            "output_complete": True,
            "finish_reason": "stop",
            "last_status_code": 200,
            "sdk_retry_disabled": True,
            "started_at": None,
            "ended_at": None,
            "error_code": None,
            "output_sha256": None,
        }
    ]
    token = llm_service.activate_llm_trace_collection(traces)
    try:
        with pytest.raises(QualityAuditError):
            parse_quality_audit_response('{"audit_status": "pass"}')
    finally:
        llm_service.reset_llm_trace_collection(token)

    metadata = traces[0]["structured_output_metadata"]
    assert metadata["contract_version"] == "quality_audit.validation.v1"
    assert metadata["validation_status"] == "failed"
    assert metadata["fallback_reason"] == "schema_validation_failed"
    assert metadata["field_paths"] == [
        "risk_level",
        "issues",
        "revision_suggestions",
        "missing_key_points",
        "difficulty_match",
        "topic_alignment",
        "should_regenerate",
        "confidence",
    ]
    assert metadata["error_types"] == {"missing": 8}
    assert metadata["assistant_content_bytes"] > 0
    assert len(metadata["assistant_content_sha256"]) == 64
    assert "audit_status" not in metadata


def test_quality_audit_agent_falls_back_when_llm_fails():
    class FailingLLMClient:
        settings = SimpleNamespace(llm_max_tokens=1024, llm_temperature=0.2)

        def chat_text(self, *args, **kwargs):
            raise LLMClientError("provider unavailable")

    agent = QualityAuditAgent(llm_client=FailingLLMClient(), use_llm=True)

    result = agent.audit(_sample_payload())

    assert result["source"] == "fallback"
    assert result["fallback_used"] is True
    assert result["audit_status"] == "pass"


def test_quality_audit_repair_failure_keeps_provider_output_out_of_logs_and_fallback(
    caplog,
):
    provider_marker = "QUALITY_AUDIT_PYDANTIC_RAW_CANARY"
    invalid_response = {
        "audit_status": "pass",
        "risk_level": provider_marker,
        "issues": [],
        "revision_suggestions": [],
        "missing_key_points": [],
        "difficulty_match": 0.8,
        "topic_alignment": 0.8,
        "should_regenerate": False,
        "confidence": 0.8,
    }
    responses = iter(
        [
            json.dumps(invalid_response, ensure_ascii=False),
            json.dumps(invalid_response, ensure_ascii=False),
        ]
    )
    calls: list[list[dict[str, str]]] = []

    async def fake_chat(**kwargs):
        calls.append(kwargs["messages"])
        return next(responses)

    with caplog.at_level(logging.WARNING, logger="app.agents.quality_audit_agent"):
        result = QualityAuditAgent(llm_chat=fake_chat, use_llm=True).audit(
            _sample_payload()
        )

    persisted = json.dumps(result, ensure_ascii=False, sort_keys=True)
    logged = caplog.text + "\n".join(
        repr(record.__dict__) for record in caplog.records
    )
    assert len(calls) == 2
    # The invalid model output is available to the single repair call only.
    assert provider_marker in calls[1][-1]["content"]
    assert provider_marker not in persisted
    assert provider_marker not in logged
    assert "llm_raw_response_excerpt" not in persisted
    assert "raw_response_excerpt" not in logged
    assert result["fallback_reason"] == "schema_validation_failed"
    assert result["error_message"] == "schema_validation_failed"


def test_quality_audit_agent_repairs_invalid_llm_audit_once():
    calls: list[list[dict[str, str]]] = []
    responses = iter(
        [
            '{"risk": "low"}',
            json.dumps(
                {
                    "audit_status": "pass",
                    "risk_level": "low",
                    "issues": [],
                    "revision_suggestions": [],
                    "missing_key_points": [],
                    "difficulty_match": 0.9,
                    "topic_alignment": 0.9,
                    "should_regenerate": False,
                    "confidence": 0.8,
                },
                ensure_ascii=False,
            ),
        ]
    )

    async def fake_chat(**kwargs):
        calls.append(kwargs["messages"])
        return next(responses)

    agent = QualityAuditAgent(llm_chat=fake_chat, use_llm=True)

    result = agent.audit(_sample_payload())

    assert result["source"] == "llm"
    assert result["fallback_used"] is False
    assert result["audit_status"] == "pass"
    assert result["risk_level"] == "low"
    assert len(calls) == 2
    assert "audit_status" in calls[1][-1]["content"]
    assert "risk_level" in calls[1][-1]["content"]


def test_quality_audit_agent_llm_prompt_uses_compact_redacted_context():
    captured: dict[str, object] = {}
    body_marker = "FULL_QUALITY_BODY_SHOULD_NOT_APPEAR"

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        return json.dumps(
            {
                "audit_status": "pass",
                "risk_level": "low",
                "issues": [],
                "revision_suggestions": [],
                "missing_key_points": [],
                "difficulty_match": 0.9,
                "topic_alignment": 0.9,
                "should_regenerate": False,
                "confidence": 0.82,
            },
            ensure_ascii=False,
        )

    payload = _sample_payload()
    payload["raw_learning_goal"] = (
        "学习 RAG FULL_LIVE_GOAL_PRIVACY_CANARY_abcdef123456"
    )
    payload["chapter_content_result"] = [
        {
            "chapter_title": "RAG 基础",
            "content_type": "full",
            "body": body_marker + ("正文" * 300),
        }
    ]

    result = QualityAuditAgent(llm_chat=fake_chat, use_llm=True).audit(payload)

    user_prompt = captured["messages"][1]["content"]
    assert result["source"] == "llm"
    assert "input_summary" in user_prompt
    assert "rule_audit_reference" in user_prompt
    assert body_marker not in user_prompt
    assert "FULL_LIVE_GOAL_PRIVACY_CANARY" not in user_prompt
    assert "[redacted]" in user_prompt
    assert len(user_prompt) < 5000


def test_quality_audit_repair_prompt_reuses_compact_redacted_context():
    calls: list[dict[str, object]] = []
    body_marker = "FULL_REPAIR_BODY_SHOULD_NOT_APPEAR"
    assessment_marker = "FULL_REPAIR_ASSESSMENT_SHOULD_NOT_APPEAR"
    responses = iter(
        [
            '{"risk": "low"}',
            json.dumps(
                {
                    "audit_status": "pass",
                    "risk_level": "low",
                    "issues": [],
                    "revision_suggestions": [],
                    "missing_key_points": [],
                    "difficulty_match": 0.9,
                    "topic_alignment": 0.9,
                    "should_regenerate": False,
                    "confidence": 0.82,
                },
                ensure_ascii=False,
            ),
        ]
    )

    async def fake_chat(**kwargs):
        calls.append(kwargs)
        return next(responses)

    payload = _sample_payload()
    payload["raw_learning_goal"] = (
        "学习 RAG FULL_LIVE_GOAL_PRIVACY_CANARY_abcdef123456"
    )
    payload["chapter_content_result"] = [
        {
            "chapter_title": f"RAG 章节 {index}",
            "content_type": "full",
            "body": body_marker + ("正文" * 300),
        }
        for index in range(1, 9)
    ]
    payload["assessment_result"] = {
        "assessment": {
            **payload["assessment_result"],
            "source": "llm",
            "fallback_used": False,
        },
        "assessment_coverage": {
            "full_chapters": 8,
            "covered_chapters": 8,
            "summary_chapters": 0,
        },
        "chapter_assessments": [
            {"chapter_id": f"chapter-{index}", "raw": assessment_marker * 20}
            for index in range(1, 9)
        ],
    }

    result = QualityAuditAgent(llm_chat=fake_chat, use_llm=True).audit(payload)

    assert result["source"] == "llm"
    assert len(calls) == 2
    repair_prompt = calls[1]["messages"][1]["content"]
    assert "input_summary" in repair_prompt
    assert "rule_audit_reference" in repair_prompt
    assert body_marker not in repair_prompt
    assert assessment_marker not in repair_prompt
    assert "FULL_LIVE_GOAL_PRIVACY_CANARY" not in repair_prompt
    assert "[redacted]" in repair_prompt
    assert "最多 1 个 issue" in repair_prompt
    assert "revision_suggestions" in repair_prompt
    assert "revision_suggestion 和" not in repair_prompt
    assert len(repair_prompt) < 6000
    assert calls[1]["max_tokens"] == min(get_settings().llm_max_tokens, 1800)


def test_quality_audit_agent_propagates_full_live_safety_gate():
    async def fake_chat(**kwargs):
        raise RuntimeError("full_live_response_privacy_scan_failed")

    with pytest.raises(RuntimeError, match="full_live_response_privacy_scan_failed"):
        QualityAuditAgent(llm_chat=fake_chat, use_llm=True).audit(_sample_payload())


def test_audit_quality_flags_incomplete_assessment_coverage():
    payload = _sample_payload()
    payload["chapter_content_result"] = [
        {
            "chapter_title": "环境搭建",
            "content_type": "full",
            "learning_objectives": ["完成环境搭建", "能运行最小 demo"],
            "intro": "搭建项目环境。",
            "sections": [{"section_title": "环境", "explanation": "准备 Python 环境。"}],
            "summary": "环境已准备。",
        },
        {
            "chapter_title": "文档加载与切分",
            "content_type": "full",
            "learning_objectives": ["加载文档", "完成切分"],
            "intro": "处理文档。",
            "sections": [{"section_title": "切分", "explanation": "设置 chunk 参数。"}],
            "summary": "完成文本切分。",
        },
    ]
    payload["assessment_result"] = {
        **payload["assessment_result"],
        "assessment_coverage": {
            "full_chapters": 2,
            "covered_chapters": 1,
            "summary_chapters": 0,
        },
    }

    result = audit_quality_by_rules(payload)

    assert result["risk_level"] == "high"
    assert any(issue["issue_type"] == "assessment_coverage_incomplete" for issue in result["issues"])
