"""Truthful, failure-isolated aggregation for the learner home screen.

The overview is intentionally read-only.  Each region is loaded independently so
an unavailable recommendation or path projection never turns a usable learning
center into a blank page.  It reports absence of measurement as ``null`` rather
than converting it to a misleading zero.
"""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, TypeVar

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models.course import (
    Course,
    CourseSlide,
    CourseTestItem,
    LearningPath,
    LearningRecord,
    PracticeGuide,
    TestSubmission,
    UserCourse,
)
from app.models.task7 import LearnerWeakPoint
from app.schemas.personalized_rag import RagLearningPathStorage
from app.services.learning_decision_service import list_recommendations
from app.services.learning_service import get_my_courses
from app.services.personalized_rag_storage_service import load_personalized_rag_package


_SECTION_UNAVAILABLE_MESSAGE = "该区域暂不可用，请稍后刷新。"
_T = TypeVar("_T")


def get_learning_overview(db: Session, *, user_id: int) -> dict[str, Any]:
    """Return a stable v1 overview without allowing one region to fail the rest."""

    courses = _safe_items_section(
        db,
        lambda: _course_items(db, user_id=user_id),
    )
    metrics = _safe_metrics_section(db, user_id=user_id)
    resources = _safe_items_section(
        db,
        lambda: _resource_entries(db, user_id=user_id),
    )
    path = _safe_items_section(
        db,
        lambda: _path_stages(db, user_id=user_id),
    )
    todos, recommendations = _safe_recommendation_sections(db, user_id=user_id)

    return {
        "contract_version": "learning.overview.v1",
        "metrics_status": metrics["metrics_status"],
        "metric_statuses": metrics["metric_statuses"],
        "stats": metrics["stats"],
        "sections": {
            "metrics": metrics["section"],
            "courses": courses,
            "resources": resources,
            "path": path,
            "todos": todos,
            "recommendations": recommendations,
        },
    }


def _course_items(db: Session, *, user_id: int) -> list[dict[str, Any]]:
    result = get_my_courses(
        db,
        user_id=user_id,
        status=None,
        page=1,
        page_size=20,
    )
    items = result.get("items")
    if not isinstance(items, list):
        raise ValueError("learning overview course result is invalid")
    return items


def _metrics(db: Session, *, user_id: int) -> dict[str, Any]:
    total_courses = int(
        db.scalar(
            select(func.count())
            .select_from(UserCourse)
            .where(UserCourse.user_id == user_id)
        )
        or 0
    )
    record_count = int(
        db.scalar(
            select(func.count())
            .select_from(LearningRecord)
            .where(LearningRecord.user_id == user_id)
        )
        or 0
    )
    total_seconds = db.scalar(
        select(func.sum(LearningRecord.learning_time_seconds)).where(
            LearningRecord.user_id == user_id
        )
    )
    correct_rates = [
        float(rate)
        for rate in db.scalars(
            select(TestSubmission.correct_rate).where(
                TestSubmission.user_id == user_id,
                TestSubmission.correct_rate.is_not(None),
            )
        ).all()
        if rate is not None
    ]
    weak_point_labels = [
        str(label).strip()
        for label in db.scalars(
            select(LearnerWeakPoint.label)
            .where(
                LearnerWeakPoint.user_id == user_id,
                LearnerWeakPoint.status.in_(("observed", "active")),
            )
            .order_by(LearnerWeakPoint.updated_at.desc(), LearnerWeakPoint.id.desc())
        ).all()
        if str(label).strip()
    ]

    learning_time_status = "measured" if record_count else "not_measured"
    correct_rate_status = "measured" if correct_rates else "not_measured"
    weak_points_status = "measured" if correct_rates else "not_measured"
    measured_states = {
        learning_time_status,
        correct_rate_status,
        weak_points_status,
    }
    metrics_status = (
        "measured"
        if measured_states == {"measured"}
        else "not_measured"
        if measured_states == {"not_measured"}
        else "partial"
    )

    return {
        "stats": {
            "total_courses": total_courses,
            "total_learning_time_minutes": (
                int(total_seconds or 0) // 60 if record_count else None
            ),
            "avg_correct_rate": (
                int(round(sum(correct_rates) / len(correct_rates) * 100))
                if correct_rates
                else None
            ),
            "weak_points": list(dict.fromkeys(weak_point_labels))[:6],
        },
        "metrics_status": metrics_status,
        "metric_statuses": {
            "total_courses": "measured",
            "total_learning_time": learning_time_status,
            "avg_correct_rate": correct_rate_status,
            "weak_points": weak_points_status,
        },
    }


def _resource_entries(db: Session, *, user_id: int) -> list[dict[str, Any]]:
    current = _current_user_course(db, user_id=user_id)
    if current is None:
        return []
    user_course, course = current
    package = load_personalized_rag_package(db, course=course)
    slide_count = int(
        db.scalar(
            select(func.count())
            .select_from(CourseSlide)
            .where(CourseSlide.course_id == course.id)
        )
        or 0
    )
    practice_count = int(
        db.scalar(
            select(func.count())
            .select_from(PracticeGuide)
            .where(PracticeGuide.course_id == course.id)
        )
        or 0
    )
    test_count = int(
        db.scalar(
            select(func.count())
            .select_from(CourseTestItem)
            .where(CourseTestItem.course_id == course.id)
        )
        or 0
    )
    path_exists = db.scalar(
        select(LearningPath.id)
        .where(
            LearningPath.course_id == course.id,
            LearningPath.user_id == user_id,
        )
        .limit(1)
    ) is not None
    course_status = _course_status_label(user_course.status)
    progress = f"进度 {float(user_course.progress or 0):g}%"
    entries: list[dict[str, Any]] = []
    if slide_count or package is not None:
        entries.append(
            {
                "id": "slides",
                "title": "网页课堂课件",
                "description": "在浏览器内按章节学习课程内容。",
                "status": course_status,
                "metric": progress,
                "route": f"/courses/{course.id}/slides",
            }
        )
    if practice_count or package is not None:
        entries.append(
            {
                "id": "practice",
                "title": "实操指南",
                "description": "查看当前课程已持久化的实践任务和验收标准。",
                "status": "可学习",
                "metric": f"{practice_count or len(package.practice_guides) if package is not None else practice_count} 项实操",
                "route": f"/courses/{course.id}/practice",
            }
        )
    if test_count or package is not None:
        entries.append(
            {
                "id": "test",
                "title": "分阶测试题",
                "description": "完成已持久化的测评并识别薄弱知识点。",
                "status": "可测评",
                "metric": f"{test_count or len(package.assessment.items) if package is not None else test_count} 道题目",
                "route": f"/courses/{course.id}/test",
            }
        )
    if path_exists or package is not None:
        entries.append(
            {
                "id": "path",
                "title": "学习路径",
                "description": "查看服务端返回的课程阶段路线和下一步建议。",
                "status": "可查看",
                "metric": "以路径详情为准",
                "route": f"/courses/{course.id}/path",
            }
        )
    if course.review_status:
        entries.append(
            {
                "id": "review",
                "title": "审核报告",
                "description": "查看课程生成依据、风险和难度匹配摘要。",
                "status": _review_status_label(course.review_status),
                "metric": "审核结论以详情页为准",
                "route": f"/courses/{course.id}",
            }
        )
    return entries


def _path_stages(db: Session, *, user_id: int) -> list[dict[str, Any]]:
    current = _current_user_course(db, user_id=user_id)
    if current is None:
        return []
    _, course = current
    path = db.scalar(
        select(LearningPath)
        .where(
            LearningPath.course_id == course.id,
            LearningPath.user_id == user_id,
        )
        .order_by(LearningPath.updated_at.desc(), LearningPath.id.desc())
    )
    if path is not None:
        return _stored_path_stages(path)

    package = load_personalized_rag_package(db, course=course)
    if package is None:
        return []
    return [
        {
            "id": node.node_id,
            "title": node.title,
            "description": node.goal,
            "status": (
                "current"
                if node.node_id == package.learning_path.current_node_id
                else "pending"
            ),
        }
        for node in package.learning_path.nodes
    ]


def _stored_path_stages(path: LearningPath) -> list[dict[str, Any]]:
    raw_nodes = path.path_nodes
    if isinstance(raw_nodes, dict):
        storage = RagLearningPathStorage.model_validate(raw_nodes)
        return [
            {
                "id": node.node_id,
                "title": node.title,
                "description": node.goal,
                "status": "current" if node.node_id == path.current_node else "pending",
            }
            for node in storage.nodes
        ]
    if not isinstance(raw_nodes, list):
        raise ValueError("learning path storage is invalid")

    stages: list[dict[str, Any]] = []
    for index, node in enumerate(raw_nodes, start=1):
        if not isinstance(node, dict):
            raise ValueError("learning path node is invalid")
        title = str(node.get("title") or "").strip()
        if not title:
            raise ValueError("learning path node title is missing")
        status = str(node.get("status") or "pending")
        if status not in {"completed", "current", "next", "pending"}:
            status = "pending"
        stages.append(
            {
                "id": str(node.get("id") or node.get("node_id") or f"path-node-{index}"),
                "title": title,
                "description": str(
                    node.get("description")
                    or node.get("goal")
                    or node.get("completion_criteria")
                    or ""
                ).strip(),
                "status": status,
            }
        )
    return stages


def _safe_recommendation_sections(
    db: Session,
    *,
    user_id: int,
) -> tuple[dict[str, Any], dict[str, Any]]:
    try:
        result = list_recommendations(
            db,
            user_id=user_id,
            course_id=None,
            status=None,
            page=1,
            page_size=5,
        )
        rows = result.get("items")
        if not isinstance(rows, list):
            raise ValueError("learning overview recommendation result is invalid")
        todos = [_todo_item(row) for row in rows]
        recommendations = [_recommendation_item(row) for row in rows]
        return _items_section(todos), _items_section(recommendations)
    except Exception:
        _rollback_read_session(db)
        unavailable = _unavailable_items_section()
        return unavailable, unavailable.copy()


def _todo_item(row: Any) -> dict[str, Any]:
    if not isinstance(row, dict):
        raise ValueError("learning overview recommendation item is invalid")
    payload = row.get("payload")
    if not isinstance(payload, dict):
        raise ValueError("learning overview recommendation payload is invalid")
    recommendation_id = int(row.get("id"))
    title = str(payload.get("title") or "").strip()
    if not title:
        raise ValueError("learning overview recommendation title is missing")
    minutes = payload.get("estimated_minutes")
    return {
        "id": f"recommendation-{recommendation_id}",
        "title": title,
        "description": str(row.get("reason") or "").strip(),
        "status": str(row.get("status") or "pending"),
        "metric": f"预计 {minutes} 分钟" if isinstance(minutes, int) and minutes > 0 else "未提供预计时长",
        "route": f"/recommendations?recommendation_id={recommendation_id}",
    }


def _recommendation_item(row: Any) -> dict[str, Any]:
    todo = _todo_item(row)
    return {
        "id": int(str(todo["id"]).removeprefix("recommendation-")),
        "title": todo["title"],
        "reason": todo["description"],
        "tag": str(row.get("recommendation_type") or "").strip(),
        "route": todo["route"],
    }


def _safe_items_section(
    db: Session,
    loader: Callable[[], list[dict[str, Any]]],
) -> dict[str, Any]:
    try:
        return _items_section(loader())
    except Exception:
        _rollback_read_session(db)
        return _unavailable_items_section()


def _safe_metrics_section(db: Session, *, user_id: int) -> dict[str, Any]:
    try:
        values = _metrics(db, user_id=user_id)
        return {
            **values,
            "section": {"status": "available"},
        }
    except Exception:
        _rollback_read_session(db)
        return {
            "stats": {
                "total_courses": None,
                "total_learning_time_minutes": None,
                "avg_correct_rate": None,
                "weak_points": [],
            },
            "metrics_status": "unavailable",
            "metric_statuses": {
                "total_courses": "unavailable",
                "total_learning_time": "unavailable",
                "avg_correct_rate": "unavailable",
                "weak_points": "unavailable",
            },
            "section": {
                "status": "unavailable",
                "message": _SECTION_UNAVAILABLE_MESSAGE,
            },
        }


def _items_section(items: list[_T]) -> dict[str, Any]:
    return {
        "status": "available" if items else "empty",
        "items": items,
    }


def _unavailable_items_section() -> dict[str, Any]:
    return {
        "status": "unavailable",
        "items": [],
        "message": _SECTION_UNAVAILABLE_MESSAGE,
    }


def _current_user_course(
    db: Session,
    *,
    user_id: int,
) -> tuple[UserCourse, Course] | None:
    rows = db.execute(
        select(UserCourse, Course)
        .join(Course, Course.id == UserCourse.course_id)
        .where(UserCourse.user_id == user_id)
        .order_by(UserCourse.updated_at.desc(), UserCourse.id.desc())
    ).all()
    if not rows:
        return None
    return next((row for row in rows if row[0].status == "learning"), rows[0])


def _course_status_label(status: str) -> str:
    return {
        "saved": "已保存",
        "learning": "学习中",
        "completed": "已完成",
        "archived": "已归档",
    }.get(status, status)


def _review_status_label(status: str) -> str:
    return {
        "passed": "已通过",
        "approved": "已通过",
        "warning": "存在提示",
        "rejected": "未通过",
        "pending": "待审核",
    }.get(str(status).strip().lower(), str(status).strip() or "待审核")


def _rollback_read_session(db: Session) -> None:
    """Reset a failed read transaction without leaking exception details publicly."""

    try:
        db.rollback()
    except Exception:
        pass
