"""Part-wise assessment generation (Phase 1.2b).

The whole-chapter assessment JSON (quizzes + short answers + practice +
cross-referenced reference_answers and rubrics) repeatedly fails schema
validation on DeepSeek-V3.2 (task 41 evidence).  Same cure as the content
agent: several planning-call-sized part requests whose items carry their
own reference answers and rubric criteria inline; the assembler assigns
deterministic item_ids and splits the cross-referenced arrays, removing
the id-mismatch failure mode structurally.

Competition-mode contracts are NOT routed through here.
"""

from __future__ import annotations

from typing import TYPE_CHECKING, Any

import re

from pydantic import BaseModel, Field, ValidationError

if TYPE_CHECKING:  # pragma: no cover
    from app.agents.assessment_agent import AssessmentAgent
    from app.schemas.assessment import AssessmentRequest

__all__ = ["generate_part_level"]

_SYSTEM = (
    "你是课程测评生成器。只返回一个紧凑、完整的单一 JSON 对象；"
    "禁止 Markdown、代码围栏、解释文字或多对象包装。"
)


class _PartOption(BaseModel):
    model_config = {"extra": "ignore"}

    label: str = Field(..., min_length=1, max_length=8)
    text: str = Field(..., min_length=1, max_length=240)


class _PartCriterion(BaseModel):
    model_config = {"extra": "ignore"}

    criterion: str = Field(..., min_length=1, max_length=240)
    points: int = Field(..., ge=1, le=100)


class QuizPartItem(BaseModel):
    model_config = {"extra": "ignore"}

    question: str = Field(..., min_length=1, max_length=500)
    options: list[_PartOption] = Field(min_length=2, max_length=5)
    answer: str = Field(..., min_length=1, max_length=120)
    explanation: str = Field(..., min_length=1, max_length=500)
    related_knowledge_points: list[str] = Field(min_length=1, max_length=5)
    related_chapter_goal: str = Field(..., min_length=1, max_length=1000)
    difficulty: str = Field(..., min_length=1, max_length=64)
    score: int = Field(default=10, ge=1, le=100)
    reference_answer: str = Field(..., min_length=1, max_length=1200)
    criteria: list[_PartCriterion] = Field(min_length=1, max_length=5)


class QuizPartBundle(BaseModel):
    model_config = {"extra": "ignore"}

    quizzes: list[QuizPartItem] = Field(min_length=3, max_length=5)


class ShortPartItem(BaseModel):
    model_config = {"extra": "ignore"}

    question: str = Field(..., min_length=1, max_length=500)
    reference_answer: str = Field(..., min_length=1, max_length=1000)
    related_knowledge_points: list[str] = Field(min_length=1, max_length=5)
    related_chapter_goal: str = Field(..., min_length=1, max_length=1000)
    difficulty: str = Field(..., min_length=1, max_length=64)
    score: int = Field(default=15, ge=1, le=100)
    criteria: list[_PartCriterion] = Field(min_length=1, max_length=5)


class ShortPartBundle(BaseModel):
    model_config = {"extra": "ignore"}

    items: list[ShortPartItem] = Field(min_length=1, max_length=3)


class PracticePartItem(BaseModel):
    model_config = {"extra": "ignore"}

    title: str = Field(..., min_length=1, max_length=120)
    description: str = Field(..., min_length=1, max_length=800)
    steps: list[str] = Field(min_length=2, max_length=6)
    deliverables: list[str] = Field(min_length=1, max_length=5)
    reference_answer: str = Field(..., min_length=1, max_length=1200)
    related_knowledge_points: list[str] = Field(min_length=1, max_length=6)
    related_chapter_goal: str = Field(..., min_length=1, max_length=1000)
    estimated_minutes: int = Field(default=35, ge=5, le=180)
    difficulty: str = Field(..., min_length=1, max_length=64)
    score: int = Field(default=40, ge=1, le=100)
    criteria: list[_PartCriterion] = Field(min_length=1, max_length=5)


class PracticePartBundle(BaseModel):
    model_config = {"extra": "ignore"}

    practice: PracticePartItem


def _ctx(request: "AssessmentRequest") -> str:
    import json as _json

    excerpt = str(request.chapter_content or "")[:1500]
    return (
        f"课程：{request.course_title or ''}；章节：{request.chapter_title or ''}；"
        f"章目标：{request.chapter_goal[:300]}；难度：{request.difficulty}；"
        f"要点：{_json.dumps(list(request.key_points or []), ensure_ascii=False)}；"
        f"内容摘要：{excerpt}"
    )


def _normalize_points_recursive(node: Any) -> None:
    # Models sometimes write descriptive text into numeric `points`;
    # extract the first integer (default 5) so one bad field cannot
    # degrade the whole part to rules.
    if isinstance(node, dict):
        for key, value in node.items():
            if key == "points" and not isinstance(value, int):
                match = re.search(r"\d+", str(value))
                node[key] = int(match.group()) if match else 5
            else:
                _normalize_points_recursive(value)
    elif isinstance(node, list):
        for item in node:
            _normalize_points_recursive(item)


async def _llm_part(agent: "AssessmentAgent", *, user_prompt: str, schema_model: Any, max_tokens: int) -> Any:
    from app.core.config import get_settings

    settings = get_settings()
    response_text = await agent.llm_chat(
        messages=[
            {"role": "system", "content": _SYSTEM},
            {"role": "user", "content": user_prompt},
        ],
        max_tokens=max_tokens,
        temperature=settings.llm_temperature,
        response_format="json_object",
        raise_on_error=True,
    )
    if not response_text:
        raise ValueError("assessment part LLM returned no content")
    from app.agents.assessment_agent import _extract_json_object

    raw = _extract_json_object(response_text)
    from app.agents.course_content_page_gen import _fit_to_schema
    _normalize_points_recursive(raw)
    fitted = _fit_to_schema(raw, schema_model)
    return schema_model.model_validate(fitted)


async def _llm_part_with_retry(agent: "AssessmentAgent", **kwargs: Any) -> Any | None:
    try:
        return await _llm_part(agent, **kwargs)
    except (ValueError, ValidationError):
        pass
    # Two bounded retries: at course scale a transient schema miss should not
    # cost the whole part to rule degradation.
    for _attempt in range(2):
        retry_kwargs = dict(kwargs)
        retry_kwargs["user_prompt"] = str(kwargs["user_prompt"]) + (
            "\n\n上一次输出未通过字段或长度校验。请严格按约束重新返回唯一的 JSON 对象。"
        )
        try:
            return await _llm_part(agent, **retry_kwargs)
        except (ValueError, ValidationError) as exc:
            import logging

            logging.getLogger(__name__).warning(
                "assessment part failed after retry: %s",
                str(exc)[:300],
            )
            continue
    return None


def _quiz_rules(request: "AssessmentRequest") -> QuizPartBundle:
    points = [str(p).strip() for p in (request.key_points or []) if str(p).strip()][:3]
    while len(points) < 3:
        points.append(f"{request.chapter_title or '本章'}要点{len(points) + 1}")
    goal = str(request.chapter_goal)[:800]
    quizzes = []
    for i, p in enumerate(points, start=1):
        quizzes.append(
            QuizPartItem(
                question=f"关于「{p}」，下列说法正确的是？"[:500],
                options=[
                    _PartOption(label="A", text=f"「{p}」的正确定义与用法"[:240]),
                    _PartOption(label="B", text="与该要点无关的干扰说法"[:240]),
                ],
                answer="A",
                explanation=f"「{p}」的要点见本章讲解与示例。"[:500],
                related_knowledge_points=[p[:60]],
                related_chapter_goal=goal,
                difficulty=str(request.difficulty)[:64],
                score=10,
                reference_answer=f"正确答案为 A：{p}。"[:1200],
                criteria=[_PartCriterion(criterion=f"正确理解「{p}」", points=10)],
            )
        )
    return QuizPartBundle(quizzes=quizzes)


def _short_rules(request: "AssessmentRequest") -> ShortPartBundle:
    raw_points = request.key_points or []
    p = (str(raw_points[0]).strip() if raw_points else "本章核心要点")[:80]
    goal = str(request.chapter_goal)[:800]
    return ShortPartBundle(
        items=[
            ShortPartItem(
                question=f"请结合示例说明「{p}」的作用。"[:500],
                reference_answer=f"围绕「{p}」给出定义、一个示例与常见误区即可。"[:1000],
                related_knowledge_points=[p],
                related_chapter_goal=goal,
                difficulty=str(request.difficulty)[:64],
                score=15,
                criteria=[
                    _PartCriterion(criterion="要点准确", points=8),
                    _PartCriterion(criterion="有具体示例", points=7),
                ],
            )
        ]
    )


def _practice_rules(request: "AssessmentRequest") -> PracticePartBundle:
    title = str(request.chapter_title or "本章")[:60]
    kp = [str(p).strip()[:60] for p in (request.key_points or [])][:6] or ["本章要点"]
    return PracticePartBundle(
        practice=PracticePartItem(
            title=("动手完成" + title + "最小实现")[:120],
            description="按本章要点顺序完成一个最小可运行实现并自查。"[:800],
            steps=["明确输入输出", "实现核心流程", "运行并核对结果"],
            deliverables=["可运行代码或配置", "结果说明"],
            reference_answer="实现覆盖本章要点且结果可复现。"[:1200],
            related_knowledge_points=kp,
            related_chapter_goal=str(request.chapter_goal)[:1000],
            estimated_minutes=35,
            difficulty=str(request.difficulty)[:64],
            score=40,
            criteria=[
                _PartCriterion(criterion="流程可复现", points=20),
                _PartCriterion(criterion="结果正确", points=20),
            ],
        )
    )


async def generate_part_level(agent: "AssessmentAgent", request: "AssessmentRequest") -> dict[str, Any]:
    """Assemble one chapter assessment from three small validated parts."""
    from app.schemas.assessment import (
        AssessmentResponse,
        PracticeTask,
        QuizQuestion,
        ReferenceAnswer,
        Rubric,
        ShortAnswerQuestion,
    )

    quiz_bundle_raw = await _llm_part_with_retry(
        agent,
        user_prompt=(
            f"{_ctx(request)}\n请生成本章选择题部分 JSON：quizzes 为恰好 3 道题的数组，每题含 "
            "question(不超过80字)、options(恰好2个,含label与text不超过40字)、answer(正确选项label)、"
            "explanation(不超过200字)、related_knowledge_points(1-3个)、"
            "related_chapter_goal(不超过200字)、difficulty、score=10、"
            "reference_answer(不超过200字)、criteria(1-3个评分点,每个含criterion与points)。"
        ),
        schema_model=QuizPartBundle,
        max_tokens=1800,
    )
    quiz_is_llm = quiz_bundle_raw is not None
    quiz_bundle = quiz_bundle_raw if quiz_is_llm else _quiz_rules(request)

    short_bundle_raw = await _llm_part_with_retry(
        agent,
        user_prompt=(
            f"{_ctx(request)}\n请生成本章简答题部分 JSON：items 为恰好 1 道题的数组，每题含 "
            "question(不超过80字)、reference_answer(不超过300字)、"
            "related_knowledge_points(1-3个)、related_chapter_goal(不超过200字)、"
            "difficulty、score=15、criteria(1-3个评分点,每个含criterion与points)。"
        ),
        schema_model=ShortPartBundle,
        max_tokens=900,
    )
    short_is_llm = short_bundle_raw is not None
    short_bundle = short_bundle_raw if short_is_llm else _short_rules(request)

    practice_bundle_raw = await _llm_part_with_retry(
        agent,
        user_prompt=(
            f"{_ctx(request)}\n请生成本章实践任务部分 JSON：practice 含 "
            "title(不超过60字)、description(不超过300字)、steps(3-5步)、"
            "deliverables(1-3条)、reference_answer(不超过300字)、"
            "related_knowledge_points(1-3个)、related_chapter_goal(不超过200字)、"
            "estimated_minutes(5-180)、difficulty、score=40、criteria(1-3个评分点,每个含criterion与points)。"
        ),
        schema_model=PracticePartBundle,
        max_tokens=1100,
    )
    practice_is_llm = practice_bundle_raw is not None
    practice_bundle = practice_bundle_raw if practice_is_llm else _practice_rules(request)

    quiz_questions: list[dict[str, Any]] = []
    short_questions: list[dict[str, Any]] = []
    reference_answers: list[ReferenceAnswer] = []
    rubrics: list[Rubric] = []

    for i, q in enumerate(quiz_bundle.quizzes[:5], start=1):
        qid = f"quiz-{i}"
        qd = q.model_dump()
        qd.pop("reference_answer", None)
        qd.pop("criteria", None)
        quiz_questions.append(QuizQuestion(question_id=qid, **qd).model_dump())
        reference_answers.append(
            ReferenceAnswer(item_id=qid, item_type="quiz", answer=q.reference_answer)
        )
        rubrics.append(
            Rubric(
                item_id=qid,
                item_type="quiz",
                criteria=[c.model_dump() for c in q.criteria],
                total_score=max(1, min(100, sum(c.points for c in q.criteria))),
            )
        )

    for i, s in enumerate(short_bundle.items[:3], start=1):
        sid = f"sa-{i}"
        sd = s.model_dump()
        sd.pop("criteria", None)
        short_questions.append(ShortAnswerQuestion(question_id=sid, **sd).model_dump())
        reference_answers.append(
            ReferenceAnswer(item_id=sid, item_type="short_answer", answer=s.reference_answer)
        )
        rubrics.append(
            Rubric(
                item_id=sid,
                item_type="short_answer",
                criteria=[c.model_dump() for c in s.criteria],
                total_score=max(1, min(100, sum(c.points for c in s.criteria))),
            )
        )

    practice = practice_bundle.practice
    pd = practice.model_dump()
    pd.pop("criteria", None)
    practice_task = PracticeTask(task_id="task-1", **pd).model_dump()
    reference_answers.append(
        ReferenceAnswer(item_id="task-1", item_type="practice_task", answer=practice.reference_answer)
    )
    rubrics.append(
        Rubric(
            item_id="task-1",
            item_type="practice_task",
            criteria=[c.model_dump() for c in practice.criteria],
            total_score=max(1, min(100, sum(c.points for c in practice.criteria))),
        )
    )

    estimated = max(
        10,
        min(240, practice.estimated_minutes + len(quiz_questions) * 3 + len(short_questions) * 5),
    )
    core = {
        "quiz_questions": quiz_questions,
        "short_answer_questions": short_questions,
        "practice_tasks": [practice_task],
        "reference_answers": [r.model_dump() for r in reference_answers],
        "rubrics": [r.model_dump() for r in rubrics],
        "estimated_minutes": estimated,
        "difficulty": str(request.difficulty)[:64],
        "confidence": 0.8,
    }
    validated = AssessmentResponse.model_validate(core).model_dump()
    parts_llm = int(quiz_is_llm) + int(short_is_llm) + int(practice_is_llm)
    validated["source"] = "fallback" if parts_llm == 0 else "llm"
    validated["fallback_used"] = parts_llm < 3
    events = validated.get("generation_events")
    if not isinstance(events, list):
        events = []
    events.extend([
        "assessment_part_level_generation",
        f"assessment_parts_llm:{parts_llm}",
        f"assessment_parts_fallback:{3 - parts_llm}",
    ])
    validated["generation_events"] = [str(e) for e in events]
    validated["assessment_part_generation"] = {
        "quizzes_llm": quiz_is_llm,
        "shorts_llm": short_is_llm,
        "practice_llm": practice_is_llm,
        "parts_llm": parts_llm,
        "parts_total": 3,
    }
    return validated
