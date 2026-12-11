import json

import pytest

from app.agents.content_generation_agent import ContentGenerationAgent
from app.agents.content_generation_agent import ContentGenerationError
from app.agents.content_generation_agent import generate_chapter_content_by_template
from app.agents.content_generation_agent import parse_content_generation_response
from app.core.config import get_settings


def _sample_course_plan() -> dict[str, object]:
    return {
        "course_title": "Python 数据分析入门到实践",
        "course_goal": "帮助学习者掌握 Python 数据分析基础，并完成一个小型数据分析项目。",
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
                        "key_points": ["Jupyter Notebook", "pip", "pandas"],
                    },
                    {
                        "chapter_index": 2,
                        "chapter_title": "pandas 基础",
                        "chapter_goal": "理解 DataFrame 的基本操作",
                        "estimated_minutes": 60,
                        "key_points": ["DataFrame", "Series", "读取数据"],
                    },
                ],
            },
            {
                "module_index": 2,
                "module_title": "数据清洗",
                "module_goal": "掌握常见数据清洗步骤",
                "chapters": [
                    {
                        "chapter_index": 1,
                        "chapter_title": "缺失值识别",
                        "chapter_goal": "识别数据集中常见缺失值",
                        "estimated_minutes": 50,
                        "key_points": ["缺失值", "isna", "统计"],
                    },
                    {
                        "chapter_index": 2,
                        "chapter_title": "缺失值处理",
                        "chapter_goal": "选择合适方式处理缺失值",
                        "estimated_minutes": 50,
                        "key_points": ["fillna", "dropna", "业务判断"],
                    },
                ],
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
                        "key_points": ["数据集", "分析问题", "指标"],
                    },
                    {
                        "chapter_index": 2,
                        "chapter_title": "分析报告",
                        "chapter_goal": "输出一份简短分析报告",
                        "estimated_minutes": 70,
                        "key_points": ["报告", "可视化", "结论"],
                    },
                ],
            },
        ],
    }


def _request_for_first_chapter() -> dict[str, object]:
    plan = _sample_course_plan()
    module = plan["modules"][0]
    chapter = module["chapters"][0]
    return {
        "course_plan": plan,
        "target_chapter": {
            "module_index": module["module_index"],
            "chapter_index": chapter["chapter_index"],
            "chapter_title": chapter["chapter_title"],
            "chapter_goal": chapter["chapter_goal"],
            "key_points": chapter["key_points"],
            "estimated_minutes": chapter["estimated_minutes"],
        },
        "profile_diagnosis_result": {
            "base_level": "beginner",
            "learning_style_suggestion": "项目驱动 + 分阶段练习",
            "knowledge_gaps": ["Python 包管理经验不足"],
        },
    }


def _request_for_middle_chapter() -> dict[str, object]:
    plan = _sample_course_plan()
    module = plan["modules"][1]
    chapter = module["chapters"][1]
    return {
        "course_plan": plan,
        "target_chapter": {
            "module_index": module["module_index"],
            "chapter_index": chapter["chapter_index"],
            "chapter_title": chapter["chapter_title"],
            "chapter_goal": chapter["chapter_goal"],
            "key_points": chapter["key_points"],
            "estimated_minutes": chapter["estimated_minutes"],
        },
        "profile_diagnosis_result": {
            "base_level": "basic",
            "learning_style_suggestion": "案例驱动",
            "knowledge_gaps": ["业务判断经验不足"],
        },
    }


def _llm_chapter_payload() -> dict[str, object]:
    return {
        "course_title": "Python 数据分析入门到实践",
        "module_title": "Python 数据分析基础",
        "chapter_title": "数据分析环境搭建",
        "learning_objectives": [
            "理解数据分析环境的作用",
            "完成 Python 与 Jupyter 的基础配置",
        ],
        "content_blocks": [
            {
                "block_type": "explanation",
                "title": "为什么需要数据分析环境",
                "content": "数据分析环境用于编写、运行和记录分析过程。初学者先搭好稳定环境，可以减少工具问题，把注意力放在数据读取、清洗和分析思路上。",
            },
            {
                "block_type": "example",
                "title": "常见工具组合",
                "content": "Python、Jupyter Notebook 和 pandas 是常见的数据分析学习组合。你可以在 Notebook 中逐步运行代码，观察每一步数据变化。",
            },
        ],
        "key_terms": [
            {
                "term": "Jupyter Notebook",
                "definition": "一种适合交互式编程和数据分析记录的工具。",
            }
        ],
        "practice_tasks": [
            {
                "task_title": "安装并打开 Jupyter Notebook",
                "task_description": "完成安装并新建一个 Notebook 文件，记录第一次运行结果。",
                "difficulty": "easy",
            }
        ],
        "chapter_summary": "本章完成了数据分析环境的基础认识和搭建准备。",
        "next_step_suggestion": "下一章可以开始学习 Python 数据处理基础。",
        "source": "llm",
    }


def test_parse_content_generation_response_strips_think_and_extracts_json():
    response_text = f"""
<think>hidden notes</think>
```json
{json.dumps(_llm_chapter_payload(), ensure_ascii=False)}
```
"""

    result = parse_content_generation_response(
        response_text,
        request=_request_for_first_chapter(),
    )

    assert result["course_title"] == "Python 数据分析入门到实践"
    assert result["module_title"] == "Python 数据分析基础"
    assert result["chapter_title"] == "数据分析环境搭建"
    assert result["source"] == "llm"
    assert len(result["content_blocks"]) == 2
    assert "<think>" not in str(result)


def test_parse_content_generation_response_rejects_missing_fields():
    with pytest.raises(ContentGenerationError):
        parse_content_generation_response('{"chapter_title": "数据分析环境搭建"}')


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("chapter_summary", ""),
        ("next_step_suggestion", ""),
        ("practice_tasks", [{}]),
    ],
)
def test_parse_content_generation_response_does_not_invent_substantive_content(
    field: str,
    value: object,
):
    payload = _llm_chapter_payload()
    payload[field] = value

    with pytest.raises(ContentGenerationError):
        parse_content_generation_response(json.dumps(payload, ensure_ascii=False))


@pytest.mark.parametrize("field", ["course_title", "module_title", "chapter_title"])
def test_parse_content_generation_response_requires_model_titles_even_with_request(
    field: str,
):
    payload = _llm_chapter_payload()
    payload.pop(field)

    with pytest.raises(ContentGenerationError):
        parse_content_generation_response(
            json.dumps(payload, ensure_ascii=False),
            request=_request_for_first_chapter(),
        )


def test_content_generation_agent_generates_first_chapter_with_unified_llm_chat():
    captured: dict[str, object] = {}

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        return json.dumps(_llm_chapter_payload(), ensure_ascii=False)

    result = ContentGenerationAgent(llm_chat=fake_chat).generate(
        _request_for_first_chapter()
    )

    assert result["source"] == "llm"
    assert result["course_title"] == "Python 数据分析入门到实践"
    assert result["chapter_title"] == "数据分析环境搭建"
    assert len(result["learning_objectives"]) == 2
    assert {"block_type", "title", "content"} <= result["content_blocks"][0].keys()
    assert captured["response_format"] == "json_object"
    assert captured["max_tokens"] <= 1200
    assert "你只生成一个章节的教学内容" in captured["messages"][0]["content"]


def test_content_generation_agent_generates_middle_chapter_from_course_plan():
    captured: dict[str, object] = {}

    async def fake_chat(**kwargs):
        captured.update(kwargs)
        return json.dumps(_llm_chapter_payload(), ensure_ascii=False)

    result = ContentGenerationAgent(llm_chat=fake_chat).generate(
        _request_for_middle_chapter()
    )

    assert result["source"] == "llm"
    assert result["module_title"] == "数据清洗"
    assert result["chapter_title"] == "缺失值处理"
    assert "缺失值处理" in captured["messages"][1]["content"]
    assert "分析报告" in captured["messages"][1]["content"]


def test_content_generation_template_fallback_accepts_empty_profile():
    request = _request_for_first_chapter()
    request.pop("profile_diagnosis_result")

    result = generate_chapter_content_by_template(request)

    assert result["source"] == "fallback"
    assert result["chapter_title"] == "数据分析环境搭建"
    assert result["learning_objectives"] == [
        "理解本章核心概念",
        "掌握本章基础操作",
        "完成一个简单练习",
    ]
    assert result["key_terms"] == []


def test_content_generation_agent_falls_back_when_provider_is_none(
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("LLM_PROVIDER", "none")
    get_settings.cache_clear()

    result = ContentGenerationAgent().generate(_request_for_first_chapter())

    assert result["source"] == "fallback"
    assert result["chapter_title"] == "数据分析环境搭建"
    assert len(result["content_blocks"]) == 2


def test_content_generation_agent_falls_back_when_ollama_unavailable(
    monkeypatch: pytest.MonkeyPatch,
):
    async def unavailable_chat(**kwargs):
        return None

    monkeypatch.setenv("LLM_PROVIDER", "ollama")
    get_settings.cache_clear()

    result = ContentGenerationAgent(llm_chat=unavailable_chat).generate(
        _request_for_first_chapter()
    )

    assert result["source"] == "fallback"
    assert result["chapter_title"] == "数据分析环境搭建"


@pytest.mark.parametrize(
    "model_output",
    [
        "这不是 JSON",
        json.dumps(
            {
                **_llm_chapter_payload(),
                "content_blocks": [
                    {
                        "block_type": "explanation",
                        "title": "过长内容",
                        "content": "内容过长" * 90,
                    },
                    {
                        "block_type": "example",
                        "title": "基础示例",
                        "content": "这是一个短示例。",
                    },
                ],
            },
            ensure_ascii=False,
        ),
    ],
)
def test_content_generation_agent_falls_back_on_invalid_or_overlong_model_output(
    model_output: str,
):
    async def fake_chat(**kwargs):
        return model_output

    result = ContentGenerationAgent(llm_chat=fake_chat).generate(
        _request_for_first_chapter()
    )

    assert result["source"] == "fallback"
    assert result["content_blocks"][0]["title"] == "本章概念说明"
