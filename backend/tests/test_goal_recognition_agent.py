import pytest

from app.core.config import get_settings
from app.llm.goal_recognition_agent import GoalRecognitionAgent
from app.llm.goal_recognition_agent import GoalRecognitionError
from app.llm.goal_recognition_agent import parse_goal_recognition_response
from app.llm.goal_recognition_agent import strip_think_blocks


def test_parse_goal_recognition_response_strips_think_and_extracts_json():
    response_text = """
<think>用户想做知识库问答，这里不能返回给前端。</think>
```json
{
  "domain": "AI应用开发",
  "topic": "RAG应用开发",
  "target_depth": "完成一个可运行Demo",
  "intent_type": "项目实操",
  "clarification_needed": false,
  "clarification_questions": [],
  "confidence": 0.87
}
```
"""

    result = parse_goal_recognition_response(response_text)

    assert result == {
        "domain": "AI应用开发",
        "topic": "RAG应用开发",
        "target_depth": "完成一个可运行Demo",
        "intent_type": "项目实操",
        "clarification_needed": False,
        "clarification_questions": [],
        "confidence": 0.87,
    }
    assert "<think>" not in "".join(str(value) for value in result.values())


@pytest.mark.parametrize(
    "response_text",
    [
        """
        {
          "domain": null,
          "topic": "RAG",
          "target_depth": "入门",
          "intent_type": "理论理解",
          "clarification_questions": [],
          "confidence": 0.8
        }
        """,
        """
        {
          "domain": "AI应用开发",
          "topic": 123,
          "target_depth": "入门",
          "intent_type": "理论理解",
          "clarification_questions": [],
          "confidence": 0.8
        }
        """,
        """
        {
          "domain": "AI应用开发",
          "topic": "RAG",
          "target_depth": "入门",
          "intent_type": "理论理解",
          "clarification_questions": [],
          "confidence": 1.8
        }
        """,
    ],
)
def test_parse_goal_recognition_response_rejects_invalid_types_and_confidence(
    response_text: str,
):
    with pytest.raises(GoalRecognitionError) as exc_info:
        parse_goal_recognition_response(response_text)

    assert exc_info.value.fallback_reason == "schema_validation_failed"


def test_parse_goal_recognition_response_rejects_missing_fields():
    with pytest.raises(GoalRecognitionError) as exc_info:
        parse_goal_recognition_response('{"domain": "AI应用开发"}')

    assert exc_info.value.fallback_reason == "schema_validation_failed"


@pytest.mark.parametrize(
    "clarification_questions",
    [[], ["   "]],
)
def test_parse_goal_recognition_response_requires_real_question_for_unknown_fields(
    clarification_questions: list[str],
):
    response_text = f"""
    {{
      "domain": "",
      "topic": "RAG应用开发",
      "target_depth": "入门",
      "intent_type": "项目实操",
      "clarification_questions": {clarification_questions!r},
      "confidence": 0.5
    }}
    """.replace("'", '"')

    with pytest.raises(GoalRecognitionError):
        parse_goal_recognition_response(response_text)


def test_strip_think_blocks_removes_reasoning_text():
    cleaned = strip_think_blocks("<think>hidden</think>{\"domain\":\"AI应用开发\"}")

    assert cleaned == '{"domain":"AI应用开发"}'


def test_parse_goal_recognition_response_uses_questions_for_clarification():
    result = parse_goal_recognition_response(
        """
        {
          "domain": "编程",
          "topic": "Python",
          "target_depth": "入门",
          "intent_type": "课程生成",
          "clarification_needed": false,
          "clarification_questions": ["你希望做项目还是刷题？"],
          "confidence": 0.6
        }
        """
    )

    assert result["clarification_needed"] is True
    assert result["clarification_questions"] == ["你希望做项目还是刷题？"]


def test_parse_goal_recognition_response_rejects_non_json_with_stable_reason():
    with pytest.raises(GoalRecognitionError) as exc_info:
        parse_goal_recognition_response("我觉得你可以先学习 FastAPI")

    assert exc_info.value.fallback_reason == "llm_invalid_json"


def test_goal_recognition_agent_uses_unified_llm_chat(
    monkeypatch: pytest.MonkeyPatch,
):
    captured: dict[str, object] = {}

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        return """
        {
          "domain": "编程",
          "topic": "Python 数据分析",
          "target_depth": "入门",
          "intent_type": "course_generation",
          "clarification_questions": [],
          "confidence": 0.82
        }
        """

    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    monkeypatch.setenv("LLM_MAX_TOKENS", "2048")
    monkeypatch.setenv("LLM_TEMPERATURE", "0.2")
    get_settings.cache_clear()

    result = GoalRecognitionAgent(llm_chat=fake_chat).recognize(
        "我想学习 Python 数据分析"
    )

    assert result == {
        "domain": "编程",
        "topic": "Python 数据分析",
        "target_depth": "入门",
        "intent_type": "course_generation",
        "clarification_needed": False,
        "clarification_questions": [],
        "confidence": 0.82,
    }
    assert captured["response_format"] == "json_object"
    assert captured["max_tokens"] == 1024
    assert captured["temperature"] == 0.2
    assert captured["messages"][0]["role"] == "system"
    assert "只输出 JSON" in captured["messages"][0]["content"]
    assert captured["messages"][1]["role"] == "user"
    assert "我想学习 Python 数据分析" in captured["messages"][1]["content"]


def test_goal_recognition_agent_fails_safely_when_llm_service_returns_none():
    async def fake_chat(**kwargs):
        return None

    get_settings.cache_clear()
    with pytest.raises(GoalRecognitionError) as exc_info:
        GoalRecognitionAgent(llm_chat=fake_chat).recognize("我想准备考研数学")

    assert exc_info.value.fallback_reason == "llm_empty_response"
