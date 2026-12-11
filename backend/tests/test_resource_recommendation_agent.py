import json

import pytest

from app.agents.resource_recommendation_agent import ResourceRecommendationAgent
from app.agents.resource_recommendation_agent import ResourceRecommendationError
from app.agents.resource_recommendation_agent import parse_resource_recommendation_response
from app.agents.resource_recommendation_agent import recommend_resources_by_rules
from app.core.config import get_settings


def _payload(
    *,
    topic: str = "Python 编程基础",
    domain: str = "编程学习",
    recommended_difficulty: str = "入门",
    target_depth: str = "完成入门学习",
    candidate_resources: list[dict[str, object]] | None = None,
) -> dict[str, object]:
    return {
        "goal_recognition_result": {
            "domain": domain,
            "topic": topic,
            "target_depth": target_depth,
            "intent_type": "系统学习",
            "confidence": 0.9,
        },
        "profile_diagnosis_result": {
            "baseline_level": "零基础",
            "recommended_difficulty": recommended_difficulty,
            "knowledge_gaps": ["基础概念不足"],
        },
        "course_plan": {
            "course_title": f"{topic}学习计划",
            "difficulty": recommended_difficulty,
            "modules": [
                {
                    "module_title": "基础阶段",
                    "chapters": [
                        {
                            "chapter_title": f"{topic}核心概念",
                            "key_points": [topic],
                        }
                    ],
                }
            ],
        },
        "current_chapter": {
            "chapter_title": f"{topic}入门",
            "key_points": [topic],
        },
        "candidate_resources": [] if candidate_resources is None else candidate_resources,
    }


def _llm_result() -> dict[str, object]:
    return {
        "recommendations": [
            {
                "resource_id": "python_practice_002",
                "reason": "该资源适合用练习巩固 Python 基础语法。",
                "matched_tags": ["Python", "练习"],
                "priority": 1,
                "url": "https://example.invalid/not-allowed",
            },
            {
                "resource_id": "python_basic_001",
                "reason": "该资源适合先补齐 Python 基础概念。",
                "matched_tags": ["Python", "编程基础"],
                "priority": 2,
            },
        ],
        "recommendation_summary": "优先推荐 Python 基础资料和练习型资源。",
        "source": "llm",
    }


def test_rule_fallback_recommends_python_beginner_resources_from_default_mock():
    result = recommend_resources_by_rules(_payload())

    assert result["source"] == "fallback"
    assert 3 <= len(result["recommendations"]) <= 5
    assert result["recommendations"][0]["resource_id"] == "python_basic_001"
    assert "Python" in result["recommendations"][0]["matched_tags"]
    assert "url" not in result["recommendations"][0]
    assert result["recommendation_summary"]


def test_rule_fallback_recommends_ai_application_resources():
    result = recommend_resources_by_rules(
        _payload(
            topic="AI 应用开发",
            domain="AI应用开发",
            recommended_difficulty="入门到中级",
            target_depth="完成 RAG 知识库问答 Demo",
        )
    )

    resource_ids = [item["resource_id"] for item in result["recommendations"]]

    assert result["source"] == "fallback"
    assert "ai_app_basic_001" in resource_ids
    assert "rag_demo_002" in resource_ids


def test_rule_fallback_recommends_postgraduate_math_resources():
    result = recommend_resources_by_rules(
        _payload(
            topic="考研数学",
            domain="数学备考",
            recommended_difficulty="入门",
            target_depth="完成高等数学基础复习",
        )
    )

    resource_ids = [item["resource_id"] for item in result["recommendations"]]

    assert result["source"] == "fallback"
    assert "math_postgraduate_basic_001" in resource_ids
    assert any("考研数学" in item["matched_tags"] for item in result["recommendations"])


def test_parse_resource_recommendation_response_uses_candidate_fields_only():
    candidates = [
        {
            "resource_id": "python_basic_001",
            "title": "Python 基础入门资料",
            "resource_type": "article",
            "topic_tags": ["Python", "编程基础"],
            "difficulty": "beginner",
            "description": "适合 Python 初学者了解语法基础。",
            "url": "",
            "source_type": "internal_mock",
        },
        {
            "resource_id": "python_practice_002",
            "title": "Python 入门练习清单",
            "resource_type": "practice",
            "topic_tags": ["Python", "练习"],
            "difficulty": "beginner",
            "description": "通过小练习巩固 Python 基础语法。",
            "url": "",
            "source_type": "internal_mock",
        },
    ]
    response_text = f"""
<think>hidden notes</think>
```json
{json.dumps(_llm_result(), ensure_ascii=False)}
```
"""

    result = parse_resource_recommendation_response(
        response_text,
        candidate_resources=candidates,
    )

    assert result["source"] == "llm"
    assert result["recommendations"][0]["title"] == "Python 入门练习清单"
    assert result["recommendations"][0]["resource_type"] == "practice"
    assert "url" not in result["recommendations"][0]
    assert "<think>" not in str(result)


def test_parse_resource_recommendation_response_rejects_fabricated_resource_id():
    response_text = json.dumps(
        {
            "recommendations": [
                {
                    "resource_id": "external_fake_999",
                    "reason": "模型编造的外部资源。",
                    "matched_tags": ["不存在"],
                    "priority": 1,
                }
            ],
            "recommendation_summary": "非法推荐。",
        },
        ensure_ascii=False,
    )

    with pytest.raises(ResourceRecommendationError):
        parse_resource_recommendation_response(
            response_text,
            candidate_resources=[
                {
                    "resource_id": "python_basic_001",
                    "title": "Python 基础入门资料",
                    "resource_type": "article",
                    "topic_tags": ["Python"],
                    "difficulty": "beginner",
                    "description": "",
                    "url": "",
                    "source_type": "internal_mock",
                }
            ],
        )


def test_resource_recommendation_agent_uses_unified_llm_chat(
    monkeypatch: pytest.MonkeyPatch,
):
    captured: dict[str, object] = {}

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        return json.dumps(_llm_result(), ensure_ascii=False)

    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    get_settings.cache_clear()

    result = ResourceRecommendationAgent(llm_chat=fake_chat).recommend(_payload())

    assert result["source"] == "llm"
    assert result["recommendations"][0]["resource_id"] == "python_practice_002"
    assert captured["response_format"] == "json_object"
    assert captured["max_tokens"] <= 1200
    assert "只能从 candidate_resources 中选择资源" in captured["messages"][0]["content"]
    assert '"url"' not in captured["messages"][1]["content"]


def test_resource_recommendation_agent_falls_back_when_candidate_resources_empty(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("LLM_PROVIDER", "none")
    get_settings.cache_clear()

    result = ResourceRecommendationAgent().recommend(_payload(candidate_resources=[]))

    assert result["source"] == "fallback"
    assert 3 <= len(result["recommendations"]) <= 5
    assert result["recommendations"][0]["resource_id"].startswith("python_")


def test_resource_recommendation_agent_falls_back_when_provider_is_none(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("LLM_PROVIDER", "none")
    get_settings.cache_clear()

    result = ResourceRecommendationAgent().recommend(_payload())

    assert result["source"] == "fallback"
    assert result["recommendations"]


def test_resource_recommendation_agent_falls_back_when_ollama_unavailable(
    monkeypatch: pytest.MonkeyPatch,
):
    async def unavailable_chat(**kwargs):
        return None

    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    get_settings.cache_clear()

    result = ResourceRecommendationAgent(llm_chat=unavailable_chat).recommend(_payload())

    assert result["source"] == "fallback"
    assert result["recommendations"][0]["resource_id"].startswith("python_")
