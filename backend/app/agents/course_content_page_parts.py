"""Page-level chapter generation parts (Phase 1.2).

One whole-chapter LLM call is replaced by several planning-call-sized
requests (framing / one call per page / application).  Each part carries
its own deterministic rule fallback so a single failed LLM call degrades
only that part instead of the whole chapter.

Split out of course_content_agent.py to keep the agent module focused on
the legacy whole-chapter path while page-level generation matures.
"""

from __future__ import annotations

from typing import Any

from app.schemas.course_content import CourseContentRequest

__all__ = [
    "build_framing_user_prompt",
    "build_page_user_prompt",
    "build_application_user_prompt",
    "page_section_by_rules",
    "chapter_framing_by_rules",
    "chapter_application_by_rules",
]

_SYSTEM_PROMPT = (
    "你是课程内容生成器。只返回一个紧凑、完整的单一 JSON 对象；"
    "禁止 Markdown、代码围栏、解释文字或多对象包装。"
)


def system_prompt() -> str:
    return _SYSTEM_PROMPT


def _context_line(request: CourseContentRequest) -> str:
    points_json = json_dumps(list(request.key_points or []))
    base = (
        f"课程：{request.course_title}；模块：{request.module_title}；"
        f"章节：{request.chapter_title}；章目标：{request.chapter_goal[:300]}；"
        f"难度：{request.difficulty}；章节要点：{points_json}。"
    )
    grounding = str(request.knowledge_grounding or "").strip()
    if not grounding:
        return base
    # Gap 2: writing must be grounded on the retrieved knowledge原文 provided
    # below — never invent facts beyond it. Empty grounding means no basis.
    return (
        f"{base}\n"
        "以下是从知识库检索到的本章事实依据（据此写作，不得凭空编造、"
        "不得脱离本依据虚构来源；依据未覆盖的部分如实弱化表述）：\n"
        f"{grounding}"
    )


def json_dumps(value: Any) -> str:
    import json

    return json.dumps(value, ensure_ascii=False)


def build_framing_user_prompt(request: CourseContentRequest) -> str:
    return (
        f"{_context_line(request)}\n请生成该章节的框架部分 JSON，仅含字段："
        "learning_objectives(2-5条,每条不超过40字)、intro(1段,不超过300字)、"
        "summary(不超过300字)、check_questions(2-6条)、"
        "next_step_suggestion(不超过200字)。"
    )


def build_page_user_prompt(
    request: CourseContentRequest, *, point: str, index: int, total: int, others: list[str]
) -> str:
    return (
        f"{_context_line(request)}\n本章共{total}页；当前生成第{index}页，"
        f"对应要点：「{point}」。其他要点仅供衔接参考、不要展开："
        f"{json_dumps(others)}。\n"
        "仅生成本页讲解 section JSON：section_title(不超过60字,体现本页要点)、"
        "explanation(400-700字,面向该难度的完整讲解)、why_it_matters(不超过140字)、"
        "usage_scenario(不超过140字)、example(一个具体例子,不超过300字)、"
        "common_mistakes(0-3条)、key_terms(0-6个术语)。"
    )


def build_application_user_prompt(request: CourseContentRequest) -> str:
    return (
        f"{_context_line(request)}\n请基于以上章节生成应用部分 JSON，"
        "顶层必须恰好包含以下三个键（缺一不可）："
        "case_study{title(不超过60字),description(不超过400字),steps(3-5步),"
        "expected_result(不超过200字)}、hands_on_task{title,description(不超过400字),"
        "steps(2-6步,每步一句话),deliverables(1-4条),acceptance_criteria(1-4条)}、"
        "lecture_notes{title,body(600-1200字),key_points(3-6条),examples(0-3条)}。"
        '\n输出骨架示例：{"case_study":{"title":"...","description":"...","steps":["..."],"expected_result":"..."},'
        '"hands_on_task":{"title":"...","description":"...","steps":["...","..."],"deliverables":["..."],"acceptance_criteria":["..."]},'
        '"lecture_notes":{"title":"...","body":"...","key_points":["..."],"examples":[]}}'
    )


def page_section_by_rules(key_point: str, index: int) -> dict[str, Any]:
    safe = str(key_point).strip()[:100] or f"要点{index}"
    return {
        "section_title": safe[:120],
        "explanation": (
            f"本节围绕「{safe}」展开：先给出可操作的定义与适用边界，再通过一个最小示例"
            "说明它在整章目标中的作用，最后指出上手时最常见的顺序误区。"
        )[:1600],
        "why_it_matters": f"掌握「{safe}」是达成本章目标不可跳过的一环。"[:800],
        "usage_scenario": "在完成本章实践任务的过程中会直接用到该要点。"[:800],
        "example": f"以「{safe}」为核心的最小演示步骤已并入本章实践任务。"[:1200],
        "common_mistakes": ["跳过前置概念直接进入实现", "只记结论不动手验证"],
        "key_terms": [],
    }


def chapter_framing_by_rules(request: CourseContentRequest) -> dict[str, Any]:
    points = [str(p).strip() for p in (request.key_points or []) if str(p).strip()]
    objectives = [f"理解并能复述「{p}」的核心含义" for p in points[:3]]
    while len(objectives) < 2:
        objectives.append("建立对本章主题的整体认知")
    joined = "」「".join(points[:3]) if points else str(request.chapter_title)
    return {
        "learning_objectives": objectives[:5],
        "intro": (
            f"本章围绕「{request.chapter_title}」展开，目标是{request.chapter_goal[:200]}。"
            "我们将按要点逐页推进，每页都配一个可直接上手的例子。"
        )[:1000],
        "summary": f"本章按「{joined}」的顺序完成讲解与实践。"[:1000],
        "check_questions": [
            "你能用自己的话说明本章要解决的问题吗？",
            "本章各要点之间的先后依赖是什么？",
        ],
        "next_step_suggestion": "先完成本章动手任务，再进入下一章。"[:500],
    }


def chapter_application_by_rules(request: CourseContentRequest) -> dict[str, Any]:
    label = str(request.chapter_title)[:60]
    case_title = label + "典型场景"
    task_title = "动手完成" + label + "最小实现"
    notes_title = label + "讲义摘要"
    return {
        "case_study": {
            "title": case_title[:120],
            "description": (
                f"以「{label}」为背景的完整案例：从输入、处理到结果校验的全过程。"
            )[:1200],
            "steps": ["明确输入与预期输出", "按章节要点逐步实现", "对照验收标准自查"],
            "expected_result": "案例按步骤完成后得到可验证的正确结果。"[:800],
        },
        "hands_on_task": {
            "title": task_title[:120],
            "description": "按本章要点顺序完成一个最小可运行实现。"[:1200],
            "steps": ["搭建最小环境", "实现核心流程", "运行并核对输出"],
            "deliverables": ["可运行的代码或配置", "一段结果说明"],
            "acceptance_criteria": ["流程可重复执行", "输出符合预期"],
        },
        "lecture_notes": {
            "title": notes_title[:120],
            "body": (
                f"本讲义覆盖「{label}」的关键要点与常见误区，配合每页例子复习效果最佳。"
            )[:4000],
            "key_points": [str(p).strip()[:80] for p in (request.key_points or [])][:6],
            "examples": [],
        },
    }
