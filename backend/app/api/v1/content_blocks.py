"""Stage 9 Typed Block 只读投影 API（`GET /api/v1/courses/{course_id}/content-blocks`）。

范围：只读投影既有 course_slide/practice_guide/course_test_item 为 typed.block.v1 视图（§5.1），
不写库、不迁移。
可见性：与既有课程读取端点一致（published 公开 / admin / 属主 / user_course），
匿名无权返回 404（防枚举）、登录无权返回 403、课程不存在返回 404。
`scope` 必传（§9 决议 15）；`test` scope 仅管理员可读（普通用户 403）。
响应统一走 success_response 包装（前端 request.ts 依赖 code=200），并声明 response_model。
发布动作由服务层门禁控制（can_publish_formal + 权威来源 resolver），本接口不提供写入口。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field, ValidationError
from sqlalchemy import inspect as sqlalchemy_inspect
from sqlalchemy.orm import Session

from app.core.deps import get_optional_current_user
from app.core.response import success_response
from app.db.session import get_db
from app.models.course import Course, CourseSlide, CourseTestItem, PracticeGuide, UserCourse
from app.models.mastery import CourseKnowledgePointMapping, KnowledgePoint
from app.models.typed_content_block import TypedContentBlock as TypedContentBlockRow
from app.models.user import UserAccount
from app.schemas.personalized_rag import RagAssessmentItemStorage, RagPracticeStepsStorage
from app.schemas.typed_block import DataScope, can_publish_formal
from app.services.content_block_service import (
    BlockProjection,
    ContentBlocksResponse,
    build_content_blocks_response,
)
from app.services.content_block_resolvers import (
    resolve_block_sources,
    resolve_gate_artifact,
)
from app.services.personalized_rag_storage_service import parse_handout_layout_marker
from app.services.typed_block_source_truth import typed_block_truth_for_resource_source

router = APIRouter(prefix="/courses", tags=["content-blocks"])


class ContentBlocksEnvelopeV1(BaseModel):
    """`success_response` 包装的 response_model（与前端 request.ts 的 code=200 约定一致）。"""

    code: int
    message: str
    data: ContentBlocksResponse
    trace_id: str | None = None


def _can_access_course(db: Session, course: Course, user: UserAccount | None) -> bool:
    """可见性校验（与 course_service._can_access_course 一致）：
    published 公开 / admin / 属主 / user_course。"""
    if course.status == "published":
        return True
    if user is None:
        return False
    if user.role == "admin":
        return True
    if course.user_id == user.id:
        return True
    return (
        db.query(UserCourse)
        .filter(
            UserCourse.course_id == course.id,
            UserCourse.user_id == user.id,
        )
        .first()
        is not None
    )


def _has_private_course_access(
    db: Session, course: Course, user: UserAccount | None
) -> bool:
    """Return diagnostic access for blocked formal content only.

    A normal enrollment can read a genuinely published course through
    ``_can_access_course``.  It must not become a preview entitlement when the
    formal typed-block gate has failed: that would expose unapproved facts to a
    learner merely because an old Course.status still says ``published``.
    Only the owner and an administrator may inspect blockers and failed formal
    projections for remediation.
    """
    if user is None:
        return False
    return user.role == "admin" or course.user_id == user.id


def _required_formal_goals(db: Session, course_id: int) -> list[str]:
    """Read server-owned approved course goals; no empty list is a publish pass."""
    mappings = (
        db.query(CourseKnowledgePointMapping, KnowledgePoint)
        .join(KnowledgePoint, KnowledgePoint.id == CourseKnowledgePointMapping.knowledge_point_id)
        .filter(
            CourseKnowledgePointMapping.course_id == course_id,
            CourseKnowledgePointMapping.data_scope == "formal",
            CourseKnowledgePointMapping.review_status == "approved",
        )
        .all()
    )
    return [f"{kp.namespace}:{kp.knowledge_key}" for _, kp in mappings]


def _source_truth_adapter_kwargs(resource_source: str | None) -> dict[str, str]:
    """Translate only an exact validated Phase 4 source into adapter metadata."""
    truth = typed_block_truth_for_resource_source(resource_source)
    if truth is None:
        return {}
    execution_mode, provider_role = truth
    return {
        "generation_source": execution_mode,
        "provider_role": provider_role,
    }


def _handout_source_truth_adapter_kwargs(layout_type: str | None) -> dict[str, str]:
    try:
        _, resource_source = parse_handout_layout_marker(layout_type)
    except ValueError:
        return {}
    return _source_truth_adapter_kwargs(resource_source)


def _practice_source_truth_adapter_kwargs(steps: Any) -> dict[str, str]:
    try:
        storage = RagPracticeStepsStorage.model_validate(steps)
    except ValidationError:
        return {}
    return _source_truth_adapter_kwargs(storage.resource_source)


def _assessment_source_truth_adapter_kwargs(knowledge_tags: Any) -> dict[str, str]:
    try:
        storage = RagAssessmentItemStorage.model_validate(knowledge_tags)
    except ValidationError:
        return {}
    return _source_truth_adapter_kwargs(storage.resource_source)


def _has_persisted_scope_rows(db: Session, course_id: int, scope: DataScope) -> bool:
    """Distinguish an absent compatibility projection from a corrupt one."""
    return (
        db.query(TypedContentBlockRow.id)
        .filter(
            TypedContentBlockRow.course_id == course_id,
            TypedContentBlockRow.data_scope == scope,
        )
        .first()
        is not None
    )


def _typed_block_storage_available(db: Session) -> bool:
    """Allow legacy demo reads before the Stage 9 persistence migration exists."""
    return sqlalchemy_inspect(db.get_bind()).has_table(
        TypedContentBlockRow.__tablename__
    )


@router.get("/{course_id}/content-blocks", response_model=ContentBlocksEnvelopeV1)
def read_course_content_blocks(
    course_id: int,
    request: Request,
    scope: DataScope = Query(...),
    db: Session = Depends(get_db),
    user: UserAccount | None = Depends(get_optional_current_user),
) -> dict[str, Any]:
    """将课程的既有 slides/practice/test 投影为 Typed Block 视图（legacy 只读投影）。

    - 可见性：published 公开 / admin / 属主 / user_course 才可读
      （匿名无权 404 防枚举，登录无权 403，课程不存在 404）。
    - `scope` **必传**（§9 决议 15）：formal 视图只返回 formal 块，不回退 demo/test 内容；
      `test` scope 仅管理员可读（普通用户 403，fail closed）。
    - 发布门禁：can_publish_formal + 权威来源 resolver（gate 与来源无法证明时 fail closed）。
    """
    if scope == "test" and (user is None or user.role != "admin"):
        raise HTTPException(status_code=403, detail="test scope requires admin")

    course = db.get(Course, course_id)
    if course is None:
        raise HTTPException(status_code=404, detail="course not found")
    if not _can_access_course(db, course, user):
        # 与 course_service._get_accessible_course 一致：匿名无权返回 404（防课程存在性枚举），
        # 登录但无权返回 403
        if user is None:
            raise HTTPException(status_code=404, detail="course not found")
        raise HTTPException(status_code=403, detail="course access denied")

    required_goals = _required_formal_goals(db, course.id)
    typed_block_storage_available = _typed_block_storage_available(db)

    # formal/test 只从显式同作用域的持久化行读取。绝不先构建 legacy
    # demo 投影，再依赖后处理过滤；那会在 active pointer 被污染时泄漏。
    if scope == "formal":
        response = (
            _build_formal_persisted_response(db, course.id, required_goals)
            if typed_block_storage_available
            else _build_unavailable_persisted_response(
                course.id, "formal", required_goals
            )
        )
        if not response.course_publishable and not _has_private_course_access(
            db, course, user
        ):
            # 即使旧 course.status 误为 published，也不能公开未通过正式 Block 门禁的内容。
            if user is None:
                raise HTTPException(status_code=404, detail="course not found")
            raise HTTPException(status_code=403, detail="formal course publication blocked")
        return success_response(data=response, trace_id=request.state.trace_id)
    if scope == "test":
        return success_response(
            data=(
                _build_test_persisted_response(db, course.id)
                if typed_block_storage_available
                else _build_unavailable_persisted_response(course.id, "test", [])
            ),
            trace_id=request.state.trace_id,
        )

    # A persisted demo scope owns its source truth and active-revision identity.
    # Never hide a corrupted persisted row by silently rebuilding old tables.
    if typed_block_storage_available and _has_persisted_scope_rows(
        db, course.id, "demo"
    ):
        return success_response(
            data=_build_demo_persisted_response(db, course.id, required_goals),
            trace_id=request.state.trace_id,
        )

    # demo 兼容读取：旧 course_slide/practice/test 只投影为 demo/legacy，
    # 使旧课程继续可读但不可能被 formal 查询回退使用。
    slides = (
        db.query(CourseSlide)
        .filter(CourseSlide.course_id == course.id)
        .order_by(CourseSlide.slide_no)
        .all()
    )
    slide_rows = [
        {
            "slide_no": slide.slide_no,
            "title": slide.title,
            "layout_type": slide.layout_type,
            "difficulty_marker": None,  # course_slide 表无此列
            "knowledge_tags": None,
            "content_md": slide.content_md,
            **_handout_source_truth_adapter_kwargs(slide.layout_type),
        }
        for slide in slides
    ]
    practice_rows = []
    for practice in (
        db.query(PracticeGuide)
        .filter(PracticeGuide.course_id == course.id)
        .order_by(PracticeGuide.id)
        .all()
    ):
        practice_rows.append(
            {
                "id": practice.id,
                "title": practice.title,
                "objective": practice.objective,
                "steps": practice.steps,
                **_practice_source_truth_adapter_kwargs(practice.steps),
            }
        )
    test_rows = []
    for test_item in (
        db.query(CourseTestItem)
        .filter(CourseTestItem.course_id == course.id)
        .order_by(CourseTestItem.id)
        .all()
    ):
        test_rows.append(
            {
                "id": test_item.id,
                "question": test_item.question,
                "options": test_item.options,
                "answer": test_item.answer,
                "explanation": test_item.explanation,
                "difficulty": test_item.difficulty,
                "knowledge_tags": test_item.knowledge_tags,
                **_assessment_source_truth_adapter_kwargs(test_item.knowledge_tags),
            }
        )
    response = build_content_blocks_response(
        course_id=course.id,
        slides=slide_rows,
        data_scope=scope,
        practice=practice_rows,
        tests=test_rows,
        required_goals=required_goals,
    )
    return success_response(data=response, trace_id=request.state.trace_id)


def _build_unavailable_persisted_response(
    course_id: int, scope: DataScope, required_goals: list[str]
) -> ContentBlocksResponse:
    """Fail closed for formal/test when the Stage 9 persistence schema is absent."""
    return ContentBlocksResponse(
        course_id=course_id,
        data_scope=scope,
        blocks=[],
        required_goals=required_goals,
        goals_covered=False,
        goal_blockers=["typed block persistence migration is unavailable"],
        course_publishable=False,
        course_publish_blockers=["typed block persistence migration is unavailable"],
    )


def _build_formal_persisted_response(
    db: Session, course_id: int, required_goals: list[str]
) -> ContentBlocksResponse:
    """从 typed_content_block 持久化表构建 formal 视图（真实正式块；空 formal 必须为空）。"""
    from app.services.content_block_persistence_service import (
        evaluate_course_publishability,
        load_active_blocks,
    )

    blocks = load_active_blocks(db, course_id, data_scope="formal")
    verdict = evaluate_course_publishability(db, course_id, required_goals)
    by_id = {p["block_id"]: p for p in verdict["blocks"]}
    projections: list[BlockProjection] = []
    for block in blocks:
        item = by_id.get(block.block_id, {})
        projections.append(
            BlockProjection(
                block=block,
                publishable=bool(item.get("publishable", False)),
                publish_blockers=list(item.get("blockers", [])),
            )
        )
    return ContentBlocksResponse(
        course_id=course_id,
        data_scope="formal",
        blocks=projections,
        required_goals=required_goals,
        goals_covered=verdict["goals_covered"],
        goal_blockers=verdict["goal_blockers"],
        course_publishable=verdict["course_publishable"],
        course_publish_blockers=verdict["course_publish_blockers"],
    )


def _build_demo_persisted_response(
    db: Session, course_id: int, required_goals: list[str]
) -> ContentBlocksResponse:
    """Read materialized demo blocks without a compatibility fallback.

    A persisted demo scope is an active-revision contract, not merely a cache.
    If one row is invalid, withhold the whole scope so no partial ordering or
    old-table reconstruction is mistaken for a valid Stage 10 scene input.
    """
    from app.services.content_block_persistence_service import (
        load_active_blocks_with_blockers,
    )

    blocks, integrity_blockers = load_active_blocks_with_blockers(
        db, course_id, data_scope="demo"
    )
    course_blockers = [
        "demo scope is not a formal publication target",
        *[f"integrity: {blocker}" for blocker in integrity_blockers],
    ]
    if integrity_blockers:
        return ContentBlocksResponse(
            course_id=course_id,
            data_scope="demo",
            blocks=[],
            required_goals=required_goals,
            goals_covered=False,
            goal_blockers=["demo scope cannot establish formal teaching-goal coverage"],
            course_publishable=False,
            course_publish_blockers=course_blockers,
        )

    projections: list[BlockProjection] = []
    for block in blocks:
        def _gate_resolver(ref, *, _block=block) -> bool:
            return resolve_gate_artifact(db, ref, course_id=course_id, block=_block)

        publishable, blockers = can_publish_formal(
            block,
            gate_resolver=_gate_resolver,
            source_resolver=lambda item: resolve_block_sources(db, item),
        )
        projections.append(
            BlockProjection(
                block=block,
                publishable=publishable,
                publish_blockers=blockers,
            )
        )
    return ContentBlocksResponse(
        course_id=course_id,
        data_scope="demo",
        blocks=projections,
        required_goals=required_goals,
        goals_covered=False,
        goal_blockers=["demo scope cannot establish formal teaching-goal coverage"],
        course_publishable=False,
        course_publish_blockers=course_blockers,
    )


def _build_test_persisted_response(
    db: Session, course_id: int
) -> ContentBlocksResponse:
    """管理员 test 视图只返回 persisted test blocks，且永不宣称可正式发布。"""
    from app.services.content_block_persistence_service import load_active_blocks

    blocks = load_active_blocks(db, course_id, data_scope="test")
    return ContentBlocksResponse(
        course_id=course_id,
        data_scope="test",
        blocks=[
            BlockProjection(
                block=block,
                publishable=False,
                publish_blockers=["test scope content cannot be formally published"],
            )
            for block in blocks
        ],
        course_publishable=False,
        course_publish_blockers=["test scope is not a formal publication target"],
    )
