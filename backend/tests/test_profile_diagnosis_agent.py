import logging

import pytest

from app.core.config import get_settings
from app.agents.profile_diagnosis_agent import ProfileDiagnosisAgent
from app.agents.profile_diagnosis_agent import ProfileDiagnosisError
from app.agents.profile_diagnosis_agent import diagnose_profile_by_rules
from app.agents.profile_diagnosis_agent import parse_profile_diagnosis_response


@pytest.fixture(autouse=True)
def _reset_settings_cache():
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


def _sample_payload() -> dict[str, object]:
    return {
        "questionnaire_answers": {
            "skill_tags": ["Python", "HTML/CSS", "AI工具使用"],
            "project_experience": "有简单项目经验",
            "learning_goal": "学习RAG应用开发",
            "target_level": "能完成一个可运行Demo",
            "learning_preference": ["图文", "实操"],
            "weekly_time": "5-10小时",
        },
        "goal_recognition_result": {
            "domain": "AI应用开发",
            "topic": "RAG应用开发",
            "target_depth": "完成一个可运行Demo",
            "intent_type": "项目实操",
            "clarification_needed": False,
            "clarification_questions": [],
            "confidence": 0.9,
        },
        "raw_learning_goal": "我想学习RAG应用开发，希望能做一个知识库问答Demo",
    }


def test_parse_profile_diagnosis_response_strips_think_and_extracts_json():
    response_text = """
<think>hidden reasoning</think>
```json
{
  "base_level": "basic",
  "baseline_level": "入门基础",
  "knowledge_gaps": ["向量数据库基础"],
  "weaknesses": ["向量数据库基础"],
  "strengths": [],
  "recommended_difficulty": "入门到中级",
  "learning_style_suggestion": "采用小 Demo 任务驱动学习",
  "learning_style_suggestions": ["采用小 Demo 任务驱动学习"],
  "estimated_daily_minutes": 60,
  "diagnosis_summary": "当前适合从小 Demo 入手。",
  "confidence": 0.82,
  "need_more_info": false,
  "clarification_questions": []
}
```
"""

    result = parse_profile_diagnosis_response(response_text)

    assert result == {
        "base_level": "basic",
        "baseline_level": "入门基础",
        "knowledge_gaps": ["向量数据库基础"],
        "weaknesses": ["向量数据库基础"],
        "strengths": [],
        "recommended_difficulty": "入门到中级",
        "learning_style_suggestion": "采用小 Demo 任务驱动学习",
        "learning_style_suggestions": ["采用小 Demo 任务驱动学习"],
        "estimated_daily_minutes": 60,
        "diagnosis_summary": "当前适合从小 Demo 入手。",
        "confidence": 0.82,
        "need_more_info": False,
        "clarification_questions": [],
        "source": "llm",
        "fallback_used": False,
    }
    with pytest.raises(ProfileDiagnosisError):
        parse_profile_diagnosis_response(response_text, finish_reason="length")


def test_parse_profile_diagnosis_response_rejects_missing_fields():
    with pytest.raises(ProfileDiagnosisError):
        parse_profile_diagnosis_response('{"baseline_level": "入门基础"}')


def test_parse_profile_diagnosis_response_rejects_missing_daily_minutes():
    with pytest.raises(ProfileDiagnosisError):
        parse_profile_diagnosis_response(
            """
            {
              "base_level": "basic",
              "baseline_level": "入门基础",
              "knowledge_gaps": ["向量数据库基础"],
              "weaknesses": ["向量数据库基础"],
              "strengths": [],
              "recommended_difficulty": "入门到中级",
              "learning_style_suggestion": "项目驱动",
              "learning_style_suggestions": ["项目驱动"],
              "diagnosis_summary": "适合从小 Demo 入手。",
              "confidence": 0.82,
              "need_more_info": false,
              "clarification_questions": []
            }
            """
        )


def test_parse_profile_diagnosis_response_rejects_missing_clarification_questions_when_needed():
    with pytest.raises(ProfileDiagnosisError):
        parse_profile_diagnosis_response(
            """
            {
              "base_level": "basic",
              "baseline_level": "入门基础",
              "knowledge_gaps": [],
              "weaknesses": [],
              "strengths": [],
              "recommended_difficulty": "入门",
              "learning_style_suggestion": "图文学习",
              "learning_style_suggestions": ["图文学习"],
              "estimated_daily_minutes": 60,
              "diagnosis_summary": "仍需补充背景。",
              "confidence": 0.4,
              "need_more_info": true,
              "clarification_questions": []
            }
            """
        )


def test_diagnose_profile_by_rules_uses_questionnaire_and_goal_context():
    result = diagnose_profile_by_rules(_sample_payload())

    assert result["base_level"] == "intermediate"
    assert result["baseline_level"] == "中等基础"
    assert result["knowledge_gaps"] == result["weaknesses"]
    assert "向量数据库基础" in result["weaknesses"]
    assert "学习目标明确" in result["strengths"]
    assert result["recommended_difficulty"] == "中级"
    assert result["learning_style_suggestion"]
    assert "采用小 Demo 任务驱动学习" in result["learning_style_suggestions"]
    assert result["estimated_daily_minutes"] == 60
    assert result["need_more_info"] is False
    assert result["clarification_questions"] == []
    assert result["source"] == "fallback"
    assert result["fallback_used"] is True
    assert result["confidence"] >= 0.8


def test_diagnose_profile_by_rules_requests_more_info_when_context_is_sparse():
    result = diagnose_profile_by_rules(
        {
            "goal_recognition_result": {
                "domain": "AI应用开发",
                "topic": "",
                "target_depth": "",
                "intent_type": "",
                "clarification_needed": True,
                "clarification_questions": ["请补充你的学习目标。"],
                "confidence": 0.4,
            },
            "raw_learning_goal": "学AI",
        }
    )

    assert result["baseline_level"] == "零基础"
    assert result["base_level"] == "beginner"
    assert result["need_more_info"] is True
    assert "当前画像信息不足，仅生成基础诊断结果" in result["diagnosis_summary"]
    assert "请补充你的学习目标。" in result["clarification_questions"]
    assert result["fallback_used"] is True


def test_profile_diagnosis_agent_uses_unified_llm_chat(
    monkeypatch: pytest.MonkeyPatch,
):
    captured: dict[str, object] = {}

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        return """
        {
          "base_level": "basic",
          "baseline_level": "入门基础",
          "knowledge_gaps": ["项目实践经验不足"],
          "weaknesses": ["项目实践经验不足"],
          "strengths": ["学习目标明确", "具备一定编程基础"],
          "recommended_difficulty": "入门到进阶",
          "learning_style_suggestion": "项目驱动 + 分阶段练习",
          "learning_style_suggestions": ["项目驱动 + 分阶段练习"],
          "estimated_daily_minutes": 60,
          "diagnosis_summary": "用户适合从基础知识复习开始，逐步进入项目实践。",
          "confidence": 0.78,
          "need_more_info": false,
          "clarification_questions": [],
          "source": "llm"
        }
        """

    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("LLM_MAX_TOKENS", "2048")
    monkeypatch.setenv("LLM_TEMPERATURE", "0.2")
    get_settings.cache_clear()

    result = ProfileDiagnosisAgent(llm_chat=fake_chat).diagnose(_sample_payload())

    assert result["source"] == "llm"
    assert result["fallback_used"] is False
    assert result["base_level"] == "basic"
    assert result["baseline_level"] == "入门基础"
    assert result["knowledge_gaps"] == ["项目实践经验不足"]
    assert result["strengths"] == ["学习目标明确", "具备一定编程基础"]
    assert result["estimated_daily_minutes"] == 60
    assert captured["response_format"] == "json_object"
    assert captured["max_tokens"] == 1200
    assert captured["thinking_mode"] == "disabled_if_supported"
    assert captured["messages"][0]["role"] == "system"
    assert "只输出合法 JSON" in captured["messages"][0]["content"]


def test_competition_profile_diagnosis_uses_larger_json_budget(
    monkeypatch: pytest.MonkeyPatch,
):
    captured: dict[str, object] = {}

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        return """
        {
          "base_level": "basic",
          "baseline_level": "入门基础",
          "knowledge_gaps": ["项目实践经验不足"],
          "weaknesses": ["项目实践经验不足"],
          "strengths": ["学习目标明确"],
          "recommended_difficulty": "入门到进阶",
          "learning_style_suggestion": "项目驱动",
          "learning_style_suggestions": ["项目驱动"],
          "estimated_daily_minutes": 60,
          "diagnosis_summary": "从基础复习进入项目实践。",
          "confidence": 0.78,
          "need_more_info": false,
          "clarification_questions": [],
          "source": "llm"
        }
        """

    monkeypatch.setattr(
        "app.agents.profile_diagnosis_agent.get_settings",
        lambda: type(
            "CompetitionSettings",
            (),
            {
                "llm_enabled": True,
                "llm_max_tokens": 4096,
                "llm_temperature": 0.2,
                "app_env": "competition_local",
            },
        )(),
    )

    result = ProfileDiagnosisAgent(llm_chat=fake_chat).diagnose(_sample_payload())

    assert result["source"] == "llm"
    assert captured["max_tokens"] == 2200
    assert captured["thinking_mode"] == "disabled_if_supported"


def test_profile_diagnosis_agent_falls_back_when_llm_returns_none():
    async def unavailable_chat(**kwargs):
        return None

    result = ProfileDiagnosisAgent(llm_chat=unavailable_chat).diagnose(_sample_payload())

    assert result["source"] == "fallback"
    assert result["fallback_used"] is True
    assert result["baseline_level"] == "中等基础"


def test_profile_diagnosis_agent_falls_back_when_model_json_is_incomplete():
    async def incomplete_chat(**kwargs):
        return '{"baseline_level": "入门基础"}'

    result = ProfileDiagnosisAgent(llm_chat=incomplete_chat).diagnose(_sample_payload())

    assert result["source"] == "fallback"
    assert result["fallback_used"] is True
    assert result["baseline_level"] == "中等基础"


def test_profile_diagnosis_fallback_and_logs_do_not_expose_exception_text(caplog):
    provider_marker = "PROFILE_DIAGNOSIS_PROVIDER_EXCEPTION_CANARY"

    async def failing_chat(**kwargs):
        raise RuntimeError(provider_marker)

    with caplog.at_level(logging.WARNING, logger="app.agents.profile_diagnosis_agent"):
        result = ProfileDiagnosisAgent(llm_chat=failing_chat).diagnose(_sample_payload())

    persisted = repr(result)
    logged = caplog.text + "\n".join(
        repr(record.__dict__) for record in caplog.records
    )
    assert provider_marker not in persisted
    assert provider_marker not in logged
    assert result["fallback_reason"] == "unknown_error"
    assert result["error_message"] == "unknown_error"


def test_diagnose_profile_by_rules_respects_advanced_target_depth():
    payload = _sample_payload()
    payload["goal_recognition_result"]["target_depth"] = "advanced"

    result = diagnose_profile_by_rules(payload)

    assert result["recommended_difficulty"] in {"进阶", "中级到进阶"}
