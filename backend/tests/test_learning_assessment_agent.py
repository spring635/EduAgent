import json

import pytest

from app.agents.learning_assessment_agent import LearningAssessmentAgent
from app.agents.learning_assessment_agent import LearningAssessmentError
from app.agents.learning_assessment_agent import assess_learning_by_rules
from app.agents.learning_assessment_agent import parse_learning_assessment_response
from app.core.config import get_settings


def _course_plan() -> dict[str, object]:
    return {
        "course_title": "Python 数据分析入门",
        "modules": [
            {
                "module_index": 1,
                "module_title": "基础",
                "chapters": [
                    {"chapter_index": 1, "chapter_title": "环境搭建"},
                    {"chapter_index": 2, "chapter_title": "pandas 基础"},
                    {"chapter_index": 3, "chapter_title": "数据读取"},
                    {"chapter_index": 4, "chapter_title": "数据清洗"},
                    {"chapter_index": 5, "chapter_title": "简单可视化"},
                    {"chapter_index": 6, "chapter_title": "综合练习"},
                    {"chapter_index": 7, "chapter_title": "项目复盘"},
                    {"chapter_index": 8, "chapter_title": "后续提升"},
                    {"chapter_index": 9, "chapter_title": "报告输出"},
                    {"chapter_index": 10, "chapter_title": "课程总结"},
                ],
            }
        ],
    }


def _payload(
    *,
    completed_chapters: int,
    total_chapters: int = 10,
    study_minutes: int = 120,
    practice_results: object | None = None,
) -> dict[str, object]:
    return {
        "user_profile": {"nickname": "测试用户"},
        "course_plan": _course_plan(),
        "learning_records": {
            "completed_chapters": completed_chapters,
            "total_chapters": total_chapters,
            "study_minutes": study_minutes,
            "last_study_time": "2099-01-01T00:00:00+00:00",
            "practice_results": [] if practice_results is None else practice_results,
        },
        "goal_recognition_result": {
            "topic": "Python 数据分析",
            "target_depth": "完成入门项目",
        },
        "profile_diagnosis_result": {
            "baseline_level": "入门基础",
            "recommended_difficulty": "入门到中级",
        },
    }


def _llm_result() -> dict[str, object]:
    return {
        "overall_status": "正常推进",
        "completion_rate": 0.45,
        "mastery_level": "基础掌握中",
        "strengths": ["已完成基础章节学习"],
        "weaknesses": ["练习完成数量较少"],
        "risk_flags": ["学习连续性不足"],
        "next_actions": ["复习最近两个章节", "完成一个小练习", "继续学习下一章节"],
        "review_suggestion": "建议每完成 2 个章节进行一次复盘。",
        "encouragement": "当前已经完成部分学习内容，建议保持稳定节奏。",
        "confidence": 0.72,
        "source": "llm",
    }


def test_parse_learning_assessment_response_strips_think_and_extracts_json():
    response_text = f"""
<think>hidden notes</think>
```json
{json.dumps(_llm_result(), ensure_ascii=False)}
```
"""

    result = parse_learning_assessment_response(response_text)

    assert result["source"] == "llm"
    assert result["overall_status"] == "正常推进"
    assert result["completion_rate"] == 0.45
    assert "<think>" not in str(result)


def test_parse_learning_assessment_response_rejects_missing_fields():
    with pytest.raises(LearningAssessmentError):
        parse_learning_assessment_response('{"overall_status": "正常推进"}')


def test_rule_fallback_handles_zero_completion():
    result = assess_learning_by_rules(
        _payload(completed_chapters=0, study_minutes=0, practice_results=[])
    )

    assert result["source"] == "fallback"
    assert result["completion_rate"] == 0
    assert result["overall_status"] == "刚开始学习"
    assert result["mastery_level"] == "待观察"
    assert "学习投入时间不足" in result["risk_flags"]
    assert "缺少练习数据" in result["weaknesses"]


def test_rule_fallback_handles_thirty_percent_completion():
    result = assess_learning_by_rules(
        _payload(
            completed_chapters=3,
            study_minutes=180,
            practice_results=[{"correct_rate": 0.8}],
        )
    )

    assert result["completion_rate"] == 0.3
    assert result["overall_status"] == "正常推进"
    assert result["mastery_level"] == "基础掌握中"
    assert "学习进度已稳定推进" in result["strengths"]


def test_rule_fallback_handles_eighty_percent_completion():
    result = assess_learning_by_rules(
        _payload(
            completed_chapters=8,
            study_minutes=360,
            practice_results=[{"correct_count": 8, "total_count": 10}],
        )
    )

    assert result["completion_rate"] == 0.8
    assert result["overall_status"] == "接近完成"
    assert result["mastery_level"] == "较好"
    assert "课程推进进度较好" in result["strengths"]


def test_rule_fallback_marks_missing_practice_data():
    result = assess_learning_by_rules(
        _payload(completed_chapters=3, study_minutes=120, practice_results=[])
    )

    assert "缺少练习数据" in result["weaknesses"]
    assert "完成一个小练习并记录结果" in result["next_actions"]


def test_rule_fallback_marks_low_practice_accuracy():
    result = assess_learning_by_rules(
        _payload(
            completed_chapters=3,
            study_minutes=120,
            practice_results=[{"accuracy": 0.42}, {"score": 55}],
        )
    )

    assert "练习正确率偏低" in result["weaknesses"]
    assert "练习掌握风险" in result["risk_flags"]
    assert "针对错题知识点完成一次专项复习" in result["next_actions"]


def test_learning_assessment_agent_uses_unified_llm_chat():
    captured: dict[str, object] = {}

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        return json.dumps(_llm_result(), ensure_ascii=False)

    result = LearningAssessmentAgent(llm_chat=fake_chat).assess(
        _payload(
            completed_chapters=4,
            study_minutes=200,
            practice_results=[{"correct_rate": 0.7}],
        )
    )

    assert result["source"] == "llm"
    assert result["overall_status"] == "正常推进"
    assert captured["response_format"] == "json_object"
    assert captured["max_tokens"] <= 1200
    assert "学习评估 Agent" in captured["messages"][0]["content"]


def test_learning_assessment_agent_falls_back_when_provider_is_none(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("LLM_PROVIDER", "none")
    get_settings.cache_clear()

    result = LearningAssessmentAgent().assess(
        _payload(completed_chapters=3, study_minutes=120)
    )

    assert result["source"] == "fallback"
    assert result["overall_status"] == "正常推进"


def test_learning_assessment_agent_falls_back_when_ollama_unavailable(
    monkeypatch: pytest.MonkeyPatch,
):
    async def unavailable_chat(**kwargs):
        return None

    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    get_settings.cache_clear()

    result = LearningAssessmentAgent(llm_chat=unavailable_chat).assess(
        _payload(completed_chapters=8, study_minutes=360)
    )

    assert result["source"] == "fallback"
    assert result["overall_status"] == "接近完成"
