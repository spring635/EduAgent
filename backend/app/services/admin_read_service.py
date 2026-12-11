"""Read-only projections for the first EduAGent admin console.

This module intentionally does not mutate a business row.  It projects the
existing user-side models, the file-backed Markdown knowledge base, and (when
installed by the dedicated snapshot task) a historical formal-gate resource.
The projections are allow-list based so an ORM addition cannot accidentally
make a secret, prompt, provider response, or private user data visible.
"""

from __future__ import annotations

from collections import Counter, defaultdict
from collections.abc import Iterable, Mapping
from datetime import UTC, datetime, time, timedelta
from decimal import Decimal
from math import ceil
from typing import Any, Literal
from zoneinfo import ZoneInfo

from sqlalchemy import String, cast, func, or_, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.exceptions import AppException
from app.models.admin_audit import AdminAuditLog
from app.models.course import (
    Course,
    CourseSlide,
    CourseTestItem,
    LearningPath,
    PracticeGuide,
    UserCourse,
)
from app.models.generation import AgentLog, GenerationTask, ReviewReport
from app.models.task7 import TutorProviderDispatch
from app.models.user import UserAccount
from app.services.course_variant import metadata_from_course, metadata_from_task
from app.services.generation_source_service import (
    CONTRACT_VERSION,
    canonical_stage_code,
    generation_source_for_task,
    normalize_generation_source_summary,
    sanitize_public_metadata,
    stage_display_name,
)
from app.services.markdown_knowledge_service import MarkdownKnowledgeBase


ADMIN_TIMEZONE = "Asia/Shanghai"
_SHANGHAI = ZoneInfo(ADMIN_TIMEZONE)
_PAGE_SIZE_DEFAULT = 20
_PAGE_SIZE_MAX = 100
_SOURCE_VALUES = frozenset({"real_llm", "mixed", "rule_fallback", "seed", "mock", "unknown"})
_SAFE_STATUS_VALUES = frozenset(
    {
        "created",
        "running",
        "completed",
        "failed",
        "cancelled",
        "pending",
        "success",
        "fallback",
        "active",
        "disabled",
        "draft",
        "published",
        "rejected",
        "passed",
        "warning",
        "reserved",
        "completed",
    }
)
_PUBLIC_ERROR_CODES = frozenset(
    {
        "all_chapter_assessments_failed",
        "all_full_chapter_content_failed",
        "cancelled_by_admin",
        "cancelled_by_user",
        "cannot_demote_self",
        "cannot_disable_self",
        "chapter_assessment_failed",
        "chapter_content_failed",
        "generation_cancelled",
        "generation_failed",
        "generation_task_not_cancellable",
        "generation_task_not_found",
        "generation_task_state_conflict",
        "invalid_schema",
        "json_parse_failed",
        "llm_empty_response",
        "llm_invalid_json",
        "llm_timeout",
        "llm_unavailable",
        "last_system_admin_protected",
        "missing_config",
        "model_repair_failed",
        "model_repairs_budget_exceeded",
        "partial_output_incomplete",
        "provider_disabled",
        "provider_requests_budget_exceeded",
        "quality_correction_failed",
        "user_update_conflict",
        "runtime_budget_exceeded",
        "schema_validation_failed",
        "unknown_error",
    }
)

def list_generation_tasks(
    db: Session,
    *,
    page: int,
    page_size: int,
    sort_by: str,
    sort_order: str,
    status: str | None = None,
    stage: str | None = None,
    source: str | None = None,
    user_id: int | None = None,
    course_id: int | None = None,
    username: str | None = None,
    search: str | None = None,
    provider: str | None = None,
    has_repair: bool | None = None,
    has_fallback: bool | None = None,
    quality_gate: str | None = None,
    created_from: datetime | None = None,
    created_to: datetime | None = None,
) -> dict[str, Any]:
    """List tasks without loading raw generation options or Agent payloads."""

    _validate_page(page, page_size)
    order_column = _sort_column(
        sort_by,
        {
            "id": GenerationTask.id,
            "created_at": GenerationTask.created_at,
            "updated_at": GenerationTask.updated_at,
            "status": GenerationTask.status,
            "progress": GenerationTask.progress,
        },
    )
    filters = []
    if status:
        filters.append(GenerationTask.status == status.strip())
    if stage:
        filters.append(GenerationTask.current_stage == stage.strip())
    if user_id is not None:
        filters.append(GenerationTask.user_id == user_id)
    if course_id is not None:
        filters.append(GenerationTask.result_course_id == course_id)
    normalized_username = _normalized_search(username)
    if normalized_username:
        filters.append(UserAccount.username.ilike(f"%{normalized_username}%"))
    normalized_search = _normalized_search(search)
    if normalized_search:
        search_clauses = [
            UserAccount.username.ilike(f"%{normalized_search}%"),
            Course.title.ilike(f"%{normalized_search}%"),
        ]
        if normalized_search.isdecimal():
            search_clauses.append(GenerationTask.id == int(normalized_search))
        filters.append(or_(*search_clauses))
    if quality_gate:
        normalized_quality_gate = quality_gate.strip()
        if normalized_quality_gate not in {"completed", "failed", "cancelled"}:
            _unsupported_filter("quality_gate")
        filters.append(GenerationTask.status == normalized_quality_gate)
    if created_from is not None:
        filters.append(GenerationTask.created_at >= _database_datetime(db, created_from))
    if created_to is not None:
        filters.append(GenerationTask.created_at <= _database_datetime(db, created_to))

    task_meta_source = _task_meta_scalar(db, "content_source")
    task_meta_provider = _task_meta_scalar(db, "provider")
    task_meta_repairs = _task_meta_scalar(db, "repair_count")
    task_meta_fallback = _task_meta_scalar(db, "fallback_used")
    if source:
        normalized_source = source.strip().lower()
        if normalized_source == "fallback":
            normalized_source = "rule_fallback"
        if normalized_source not in _SOURCE_VALUES:
            _unsupported_filter("source")
        if task_meta_source is None:
            _unsupported_filter("source")
        filters.append(task_meta_source == normalized_source)
    if provider:
        if task_meta_provider is None:
            _unsupported_filter("provider")
        filters.append(task_meta_provider == provider.strip())
    if has_repair is not None:
        if task_meta_repairs is None:
            _unsupported_filter("has_repair")
        filters.append(task_meta_repairs != "0" if has_repair else task_meta_repairs == "0")
    if has_fallback is not None:
        if task_meta_fallback is None:
            _unsupported_filter("has_fallback")
        filters.append(
            task_meta_fallback.in_(("true", "1"))
            if has_fallback
            else task_meta_fallback.in_(("false", "0"))
        )

    base = (
        select(GenerationTask, UserAccount.username, Course.title)
        .outerjoin(UserAccount, UserAccount.id == GenerationTask.user_id)
        .outerjoin(Course, Course.id == GenerationTask.result_course_id)
        .where(*filters)
    )
    total = int(
        db.scalar(
            select(func.count())
            .select_from(GenerationTask)
            .outerjoin(UserAccount, UserAccount.id == GenerationTask.user_id)
            .outerjoin(Course, Course.id == GenerationTask.result_course_id)
            .where(*filters)
        )
        or 0
    )
    rows = db.execute(
        base.order_by(_ordered(order_column, sort_order), GenerationTask.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    task_ids = [task.id for task, _, _ in rows if task.id is not None]
    log_counts = _count_by_id(db, AgentLog.task_id, task_ids)
    return _page_payload(
        [
            _task_summary(
                task,
                username=owner_username,
                course_title=course_title,
                agent_run_count=log_counts.get(task.id, 0),
                db=None,
            )
            for task, owner_username, course_title in rows
        ],
        page=page,
        page_size=page_size,
        total=total,
    )


def get_generation_task_detail(db: Session, *, task_id: int) -> dict[str, Any]:
    task = db.get(GenerationTask, task_id)
    if task is None:
        _not_found("generation_task_not_found")
    owner = db.get(UserAccount, task.user_id)
    course = db.get(Course, task.result_course_id) if task.result_course_id else None
    logs = db.scalars(
        select(AgentLog)
        .where(AgentLog.task_id == task.id)
        .order_by(AgentLog.created_at.asc(), AgentLog.id.asc())
    ).all()
    detail = _task_summary(
        task,
        username=owner.username if owner else None,
        course_title=course.title if course else None,
        agent_run_count=len(logs),
        db=db,
    )
    detail["agent_runs"] = [_agent_run_projection(log) for log in logs]
    detail["stages"] = [
        {
            "stage": run["stage_code"],
            "status": run["status"],
            "started_at": run["started_at"],
            "ended_at": run["ended_at"],
            "duration_ms": run["duration_ms"],
            "source": run["source"],
        }
        for run in detail["agent_runs"]
    ]
    detail["evidence"] = _task_evidence_projection(task=task, logs=logs)
    detail["task7_receipt"] = _unavailable("task7_formal_gate_blocked")
    detail["task7_grounding_receipt"] = detail["task7_receipt"]
    detail["task7_receipt"] = _unavailable(
        "task7_formal_gate_blocked"
    )
    if course is not None:
        review = db.scalar(
            select(ReviewReport)
            .where(ReviewReport.course_id == course.id)
            .order_by(ReviewReport.created_at.desc(), ReviewReport.id.desc())
        )
        detail["course"] = _course_summary(
            course,
            task=task,
            resource_counts=_course_resource_counts(db, [course.id]),
            review=review,
        )
    else:
        detail["course"] = None
    return detail


def get_dashboard(db: Session) -> dict[str, Any]:
    """Return only actual database/manifest aggregates for the dashboard."""

    user_count = int(db.scalar(select(func.count()).select_from(UserAccount)) or 0)
    active_user_count = int(
        db.scalar(
            select(func.count())
            .select_from(UserAccount)
            .where(UserAccount.status == "active")
        )
        or 0
    )
    course_count = int(db.scalar(select(func.count()).select_from(Course)) or 0)
    published_course_count = int(
        db.scalar(
            select(func.count()).select_from(Course).where(Course.status == "published")
        )
        or 0
    )
    task_count = int(db.scalar(select(func.count()).select_from(GenerationTask)) or 0)
    agent_run_count = int(db.scalar(select(func.count()).select_from(AgentLog)) or 0)

    task_status_rows = db.execute(
        select(GenerationTask.status, func.count(GenerationTask.id))
        .group_by(GenerationTask.status)
        .order_by(GenerationTask.status.asc())
    ).all()
    task_statuses = [
        {"status": _safe_status(status), "count": int(count)}
        for status, count in task_status_rows
    ]
    task_status_counts = {item["status"]: item["count"] for item in task_statuses}
    review_rows = db.execute(
        select(ReviewReport.review_status, func.count(ReviewReport.id))
        .group_by(ReviewReport.review_status)
        .order_by(ReviewReport.review_status.asc())
    ).all()
    review_statuses = [
        {"status": _safe_status(status), "count": int(count)}
        for status, count in review_rows
    ]
    recent_rows = db.execute(
        select(GenerationTask, UserAccount.username, Course.title)
        .outerjoin(UserAccount, UserAccount.id == GenerationTask.user_id)
        .outerjoin(Course, Course.id == GenerationTask.result_course_id)
        .order_by(GenerationTask.created_at.desc(), GenerationTask.id.desc())
        .limit(8)
    ).all()
    recent_ids = [task.id for task, _, _ in recent_rows if task.id is not None]
    log_counts = _count_by_id(db, AgentLog.task_id, recent_ids)
    source_counter: Counter[str] = Counter()
    demo_seen = False
    for task in db.scalars(select(GenerationTask)).all():
        source = _task_source(task, db=None)
        source_counter[str(source["content_source"])] += 1
        demo_seen = demo_seen or _is_demo_source(source)
    knowledge = _knowledge_index()
    snapshot = _formal_gate_snapshot()
    formal_gate = snapshot.get("data") if snapshot.get("availability") == "available" else None
    failure_rows = db.execute(
        select(GenerationTask, UserAccount.username, Course.title)
        .outerjoin(UserAccount, UserAccount.id == GenerationTask.user_id)
        .outerjoin(Course, Course.id == GenerationTask.result_course_id)
        .where(GenerationTask.status.in_(("failed", "cancelled")))
        .order_by(GenerationTask.updated_at.desc(), GenerationTask.id.desc())
        .limit(8)
    ).all()
    failure_ids = [task.id for task, _, _ in failure_rows if task.id is not None]
    failure_log_counts = _count_by_id(db, AgentLog.task_id, failure_ids)
    recent_agent_logs = db.scalars(
        select(AgentLog)
        .order_by(AgentLog.created_at.desc(), AgentLog.id.desc())
        .limit(8)
    ).all()
    return {
        "generated_at": _iso(datetime.now(UTC)),
        **_provenance(
            includes_demo=demo_seen,
            data_sources=[
                "user_account",
                "course",
                "generation_task",
                "agent_log",
                "review_report",
                "markdown_knowledge_base",
            ],
        ),
        "counts": {
            "users": user_count,
            "active_users": active_user_count,
            "courses": course_count,
            "published_courses": published_course_count,
            "generation_tasks": task_count,
            "agent_runs": agent_run_count,
            "knowledge_bases": 1 if knowledge["availability"] == "available" else 0,
            "resources": len(knowledge.get("data", {}).get("documents", []))
            if knowledge["availability"] == "available"
            else 0,
        },
        "metrics": [
            {"key": "users", "label": "用户总数", "value": user_count},
            {"key": "active_users", "label": "有效用户", "value": active_user_count},
            {"key": "courses", "label": "课程总数", "value": course_count},
            {"key": "published_courses", "label": "已发布课程", "value": published_course_count},
            {"key": "generation_tasks", "label": "生成任务", "value": task_count},
            {"key": "running_tasks", "label": "运行中任务", "value": task_status_counts.get("running", 0)},
            {"key": "completed_tasks", "label": "已完成任务", "value": task_status_counts.get("completed", 0)},
            {"key": "failed_tasks", "label": "失败任务", "value": task_status_counts.get("failed", 0)},
            {"key": "cancelled_tasks", "label": "已取消任务", "value": task_status_counts.get("cancelled", 0)},
            {"key": "agent_runs", "label": "Agent 运行", "value": agent_run_count},
            {
                "key": "knowledge_bases",
                "label": "知识库数量",
                "value": 1 if knowledge["availability"] == "available" else None,
                "availability": knowledge["availability"],
                "reason_code": knowledge.get("reason_code"),
            },
            {
                "key": "knowledge_resources",
                "label": "知识库资料",
                "value": len(knowledge.get("data", {}).get("documents", []))
                if knowledge["availability"] == "available"
                else None,
                "availability": knowledge["availability"],
                "reason_code": knowledge.get("reason_code"),
            },
        ],
        "task_statuses": task_statuses,
        "review_statuses": review_statuses,
        "generation_sources": [
            {"content_source": source, "count": count}
            for source, count in sorted(source_counter.items())
        ],
        "recent_tasks": [
            _task_summary(
                task,
                username=username,
                course_title=course_title,
                agent_run_count=log_counts.get(task.id, 0),
                db=None,
            )
            for task, username, course_title in recent_rows
        ],
        "knowledge_base": _knowledge_overview(knowledge),
        "formal_gate": formal_gate,
        "formal_gate_availability": snapshot,
        "recent_failures": [
            _task_summary(
                task,
                username=username,
                course_title=course_title,
                agent_run_count=failure_log_counts.get(task.id, 0),
                db=None,
            )
            for task, username, course_title in failure_rows
        ],
        "recent_audit_events": [],
        "recent_agent_runs": [_agent_run_projection(log) for log in recent_agent_logs],
        "recent_admin_activity": _unavailable("admin_audit_log_not_migrated"),
    }


def get_operations(db: Session, *, days: int) -> dict[str, Any]:
    if not 1 <= days <= 365:
        raise AppException(
            code=422,
            message="invalid operations period",
            error={"error_code": "invalid_period"},
        )
    now = datetime.now(UTC)
    local_today = now.astimezone(_SHANGHAI).date()
    first_day = local_today - timedelta(days=days - 1)
    date_keys = [(first_day + timedelta(days=index)).isoformat() for index in range(days)]
    period_start = datetime.combine(first_day, time.min, tzinfo=_SHANGHAI).astimezone(UTC)
    db_start = _database_datetime(db, period_start)

    tasks = db.scalars(
        select(GenerationTask).where(GenerationTask.created_at >= db_start)
    ).all()
    courses = db.scalars(select(Course).where(Course.created_at >= db_start)).all()
    agents = db.scalars(select(AgentLog).where(AgentLog.created_at >= db_start)).all()
    users = db.scalars(
        select(UserAccount).where(UserAccount.last_login_at >= db_start)
    ).all()
    dispatches = db.scalars(
        select(TutorProviderDispatch).where(TutorProviderDispatch.started_at >= db_start)
    ).all()
    user_courses = db.scalars(
        select(UserCourse).where(UserCourse.updated_at >= db_start)
    ).all()

    task_created = _series_counter(date_keys, (task.created_at for task in tasks))
    course_created = _series_counter(date_keys, (course.created_at for course in courses))
    agent_created = _series_counter(date_keys, (log.created_at for log in agents))
    login_users: dict[str, set[int]] = defaultdict(set)
    for user in users:
        key = _local_date_key(user.last_login_at)
        if key in date_keys:
            login_users[key].add(user.id)
    source_counts: Counter[str] = Counter()
    demo_seen = False
    status_series: dict[str, Counter[str]] = defaultdict(Counter)
    for task in tasks:
        source = _task_source(task, db=None)
        source_counts[str(source["content_source"])] += 1
        demo_seen = demo_seen or _is_demo_source(source)
        key = _local_date_key(task.created_at)
        if key in date_keys:
            status_series[_safe_status(task.status)][key] += 1

    tutor_input: Counter[str] = Counter()
    tutor_output: Counter[str] = Counter()
    tutor_cost: Counter[str] = Counter()
    tutor_has_records = bool(dispatches)
    for item in dispatches:
        key = _local_date_key(item.started_at)
        if key not in date_keys:
            continue
        tutor_input[key] += max(0, int(item.effective_input_tokens or 0))
        tutor_output[key] += max(0, int(item.effective_output_tokens or 0))
        tutor_cost[key] += max(0, int(item.effective_cost_micros or 0))
    completion: Counter[str] = Counter()
    for item in user_courses:
        if item.status != "completed":
            continue
        key = _local_date_key(item.updated_at)
        if key in date_keys:
            completion[key] += 1

    tutor_series = (
        [
            {
                "key": "tutor_effective_input_tokens",
                "label": "Tutor 有效输入 Token",
                "scope": "tutor_provider_dispatch",
                "points": [{"date": key, "value": tutor_input[key]} for key in sorted(tutor_input)],
                "availability": "available",
            },
            {
                "key": "tutor_effective_output_tokens",
                "label": "Tutor 有效输出 Token",
                "scope": "tutor_provider_dispatch",
                "points": [{"date": key, "value": tutor_output[key]} for key in sorted(tutor_output)],
                "availability": "available",
            },
            {
                "key": "tutor_effective_cost_micros",
                "label": "Tutor 有效成本（微元）",
                "scope": "tutor_provider_dispatch",
                "points": [{"date": key, "value": tutor_cost[key]} for key in sorted(tutor_cost)],
                "availability": "available",
            },
        ]
        if tutor_has_records
        else [
            {
                "key": "tutor_provider_dispatch",
                "label": "Tutor Provider 调度",
                "scope": "tutor_provider_dispatch",
                "points": [],
                "availability": "unavailable",
                "reason_code": "tutor_provider_dispatch_absent",
            }
        ]
    )
    series = [
        {
            "key": "generation_tasks_created",
            "label": "生成任务创建数",
            "points": task_created,
            "availability": "available",
        },
        {
            "key": "courses_created",
            "label": "课程创建数",
            "points": course_created,
            "availability": "available",
        },
        {
            "key": "agent_runs",
            "label": "Agent 运行数",
            "points": agent_created,
            "availability": "available",
        },
        {
            "key": "recent_login_users",
            "label": "最近登录用户数",
            "points": [
                {"date": key, "value": len(login_users[key])}
                for key in sorted(login_users)
            ],
            "availability": "available",
        },
        {
            "key": "course_completions",
            "label": "课程完成记录",
            "points": [{"date": key, "value": completion[key]} for key in sorted(completion)],
            "availability": "available",
        },
        *[
            {
                "key": f"generation_tasks_{status}",
                "label": f"生成任务：{status}",
                "points": [{"date": key, "value": counter[key]} for key in sorted(counter)],
                "availability": "available",
            }
            for status, counter in sorted(status_series.items())
        ],
        *tutor_series,
        {
            "key": "knowledge_base_usage",
            "label": "知识库使用量",
            "points": [],
            "availability": "unavailable",
            "reason_code": "knowledge_base_usage_not_persisted",
        },
    ]
    return {
        "generated_at": _iso(now),
        "period": {
            "days": days,
            "timezone": ADMIN_TIMEZONE,
            "start": first_day.isoformat(),
            "end": local_today.isoformat(),
        },
        "timezone": ADMIN_TIMEZONE,
        **_provenance(
            includes_demo=demo_seen,
            data_sources=[
                "generation_task",
                "course",
                "agent_log",
                "user_account.last_login_at",
                "tutor_provider_dispatch",
                "user_course",
            ],
        ),
        "series": series,
        "generation_source_distribution": [
            {"content_source": source, "count": count}
            for source, count in sorted(source_counts.items())
        ],
    }


def list_agents(db: Session) -> dict[str, Any]:
    """List the actual orchestration registry plus observed, non-registry logs."""

    registry: list[dict[str, Any]] = []
    try:
        from app.agents.mock_orchestrator import STAGES

        registry = [
            {
                "agent_key": str(stage["key"]),
                "agent_name": str(stage["name"]),
                "stage_code": canonical_stage_code(stage["key"]),
                "source": "orchestration_registry",
            }
            for stage in STAGES
            if isinstance(stage, Mapping) and stage.get("key") and stage.get("name")
        ]
    except (ImportError, AttributeError, TypeError):
        # The API remains useful during partial local upgrades; observed logs
        # below are still an actual data source.
        registry = []
    rows = db.execute(
        select(
            AgentLog.agent_key,
            AgentLog.agent_name,
            AgentLog.status,
            func.count(AgentLog.id),
        )
        .group_by(AgentLog.agent_key, AgentLog.agent_name, AgentLog.status)
        .order_by(AgentLog.agent_key.asc(), AgentLog.agent_name.asc(), AgentLog.status.asc())
    ).all()
    summary: dict[tuple[str, str], dict[str, Any]] = {}
    for key, name, status, count in rows:
        item = summary.setdefault(
            (str(key), str(name)),
            {
                "agent_key": str(key),
                "agent_name": str(name),
                "stage_code": canonical_stage_code(key),
                "source": "agent_log",
                "run_count": 0,
                "status_counts": {},
            },
        )
        item["run_count"] += int(count)
        item["status_counts"][_safe_status(status)] = int(count)
    registry_keys = {item["agent_key"] for item in registry}
    for item in registry:
        observed = next(
            (
                value
                for (key, _name), value in summary.items()
                if key == item["agent_key"]
            ),
            None,
        )
        item["run_count"] = int(observed["run_count"]) if observed else 0
        item["status_counts"] = dict(observed["status_counts"]) if observed else {}
    extras = [item for item in summary.values() if item["agent_key"] not in registry_keys]
    items = [*registry, *sorted(extras, key=lambda item: item["agent_key"])]
    for item in items:
        statuses = item.get("status_counts") if isinstance(item.get("status_counts"), Mapping) else {}
        item["stage"] = item.get("stage_code")
        item["success_count"] = int(statuses.get("success", 0))
        item["failed_count"] = int(statuses.get("failed", 0))
        item["last_run_at"] = None
    return _available(items)


def list_agent_runs(
    db: Session,
    *,
    page: int,
    page_size: int,
    sort_by: str,
    sort_order: str,
    task_id: int | None = None,
    agent_key: str | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    _validate_page(page, page_size)
    order_column = _sort_column(
        sort_by,
        {
            "id": AgentLog.id,
            "created_at": AgentLog.created_at,
            "started_at": AgentLog.started_at,
            "ended_at": AgentLog.ended_at,
            "status": AgentLog.status,
        },
    )
    filters = []
    if task_id is not None:
        filters.append(AgentLog.task_id == task_id)
    if agent_key:
        filters.append(AgentLog.agent_key == agent_key.strip())
    if status:
        filters.append(AgentLog.status == status.strip())
    total = int(
        db.scalar(select(func.count()).select_from(AgentLog).where(*filters)) or 0
    )
    logs = db.scalars(
        select(AgentLog)
        .where(*filters)
        .order_by(_ordered(order_column, sort_order), AgentLog.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return _page_payload(
        [_agent_run_projection(log) for log in logs],
        page=page,
        page_size=page_size,
        total=total,
    )


def get_agent_run_detail(db: Session, *, run_id: int) -> dict[str, Any]:
    log = db.get(AgentLog, run_id)
    if log is None:
        _not_found("agent_run_not_found")
    return _agent_run_projection(log)


def list_audit_events(
    db: Session,
    *,
    event_source: Literal[
        "generation_agent", "tutor_dispatch", "formal_acceptance", "admin_action"
    ],
    page: int,
    page_size: int,
    result: str | None = None,
) -> dict[str, Any]:
    _validate_page(page, page_size)
    if event_source == "generation_agent":
        filters = [AgentLog.status == result.strip()] if result else []
        total = int(db.scalar(select(func.count()).select_from(AgentLog).where(*filters)) or 0)
        logs = db.scalars(
            select(AgentLog)
            .where(*filters)
            .order_by(AgentLog.created_at.desc(), AgentLog.id.desc())
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
        return _available(
            _page_payload(
                [_agent_audit_event(log) for log in logs],
                page=page,
                page_size=page_size,
                total=total,
            )
        )
    if event_source == "tutor_dispatch":
        filters = [TutorProviderDispatch.reservation_status == result.strip()] if result else []
        total = int(
            db.scalar(select(func.count()).select_from(TutorProviderDispatch).where(*filters)) or 0
        )
        dispatches = db.scalars(
            select(TutorProviderDispatch)
            .where(*filters)
            .order_by(
                TutorProviderDispatch.started_at.desc(), TutorProviderDispatch.id.desc()
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        ).all()
        return _available(
            _page_payload(
                [_tutor_audit_event(item) for item in dispatches],
                page=page,
                page_size=page_size,
                total=total,
            )
        )
    if event_source == "formal_acceptance":
        snapshot = _formal_gate_snapshot()
        if snapshot["availability"] != "available":
            return snapshot
        data = snapshot["data"]
        run_id = str(data.get("run_id") or "historical")
        if result and result.strip() != str(data.get("snapshot_status") or "historical"):
            return _available(_page_payload([], page=page, page_size=page_size, total=0))
        event = {
            "event_id": f"formal:{run_id.lower()}",
            "event_source": "formal_acceptance",
            "created_at": data.get("captured_at"),
            "result": data.get("snapshot_status", "historical"),
            "formal_gate": data,
        }
        return _available(_page_payload([event], page=page, page_size=page_size, total=1))
    filters = [AdminAuditLog.result == result.strip()] if result else []
    total = int(
        db.scalar(select(func.count()).select_from(AdminAuditLog).where(*filters)) or 0
    )
    rows = db.scalars(
        select(AdminAuditLog)
        .where(*filters)
        .order_by(AdminAuditLog.created_at.desc(), AdminAuditLog.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    return _available(
        _page_payload(
            [_admin_audit_event(row) for row in rows],
            page=page,
            page_size=page_size,
            total=total,
        )
    )


def get_audit_event_detail(db: Session, *, event_id: str) -> dict[str, Any]:
    source, separator, identifier = event_id.partition(":")
    if not separator or not identifier:
        _not_found("audit_event_not_found")
    if source == "agent":
        try:
            return _available(_agent_audit_event(_require_agent_log(db, identifier)))
        except ValueError:
            _not_found("audit_event_not_found")
    if source == "tutor":
        try:
            dispatch_id = int(identifier)
        except ValueError:
            _not_found("audit_event_not_found")
        dispatch = db.get(TutorProviderDispatch, dispatch_id)
        if dispatch is None:
            _not_found("audit_event_not_found")
        return _available(_tutor_audit_event(dispatch))
    if source == "formal":
        snapshot = _formal_gate_snapshot()
        if snapshot["availability"] != "available":
            return snapshot
        data = snapshot["data"]
        run_id = str(data.get("run_id") or "historical").lower()
        if identifier.lower() != run_id:
            _not_found("audit_event_not_found")
        return _available(
            {
                "event_id": f"formal:{run_id}",
                "event_source": "formal_acceptance",
                "created_at": data.get("captured_at"),
                "result": data.get("snapshot_status", "historical"),
                "formal_gate": data,
            }
        )
    if source == "admin":
        try:
            audit_id = int(identifier)
        except ValueError:
            _not_found("audit_event_not_found")
        entry = db.get(AdminAuditLog, audit_id)
        if entry is None:
            _not_found("audit_event_not_found")
        return _available(_admin_audit_event(entry))
    _not_found("audit_event_not_found")


def list_courses(
    db: Session,
    *,
    page: int,
    page_size: int,
    sort_by: str,
    sort_order: str,
    status: str | None = None,
    user_id: int | None = None,
    search: str | None = None,
) -> dict[str, Any]:
    _validate_page(page, page_size)
    order_column = _sort_column(
        sort_by,
        {
            "id": Course.id,
            "created_at": Course.created_at,
            "updated_at": Course.updated_at,
            "status": Course.status,
            "title": Course.title,
        },
    )
    filters = []
    if status:
        filters.append(Course.status == status.strip())
    if user_id is not None:
        filters.append(Course.user_id == user_id)
    normalized_search = _normalized_search(search)
    if normalized_search:
        filters.append(Course.title.ilike(f"%{normalized_search}%"))
    total = int(db.scalar(select(func.count()).select_from(Course).where(*filters)) or 0)
    courses = db.scalars(
        select(Course)
        .where(*filters)
        .order_by(_ordered(order_column, sort_order), Course.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    task_map = _task_map(db, [course.generation_task_id for course in courses])
    review_map = _review_map(db, [course.id for course in courses])
    counts = _course_resource_counts(db, [course.id for course in courses])
    return _page_payload(
        [
            _course_summary(
                course,
                task=task_map.get(course.generation_task_id),
                resource_counts=counts,
                review=review_map.get(course.id),
            )
            for course in courses
        ],
        page=page,
        page_size=page_size,
        total=total,
    )


def get_course_detail(db: Session, *, course_id: int) -> dict[str, Any]:
    course = db.get(Course, course_id)
    if course is None:
        _not_found("course_not_found")
    task = db.get(GenerationTask, course.generation_task_id) if course.generation_task_id else None
    review = db.scalar(
        select(ReviewReport)
        .where(ReviewReport.course_id == course.id)
        .order_by(ReviewReport.created_at.desc(), ReviewReport.id.desc())
    )
    output = _course_summary(
        course,
        task=task,
        resource_counts=_course_resource_counts(db, [course.id]),
        review=review,
    )
    output["summary"] = _short_text(course.summary, limit=1200)
    output["chapter_count"] = _unavailable("course_chapter_entity_not_defined")
    if task is not None:
        logs = db.scalars(
            select(AgentLog)
            .where(AgentLog.task_id == task.id)
            .order_by(AgentLog.created_at.asc(), AgentLog.id.asc())
        ).all()
        output["evidence"] = _task_evidence_projection(task=task, logs=logs)
    else:
        output["evidence"] = {
            "retrieval": _unavailable("generation_task_absent"),
            "knowledge_bundle": _unavailable("generation_task_absent"),
            "evidence_sidecar": _unavailable("generation_task_absent"),
        }
    return output


def list_resources(
    *,
    page: int,
    page_size: int,
    sort_by: str,
    sort_order: str,
    search: str | None = None,
) -> dict[str, Any]:
    _validate_page(page, page_size)
    knowledge = _knowledge_index()
    if knowledge["availability"] != "available":
        return {
            **_page_payload([], page=page, page_size=page_size, total=0),
            "availability": knowledge["availability"],
            "reason_code": knowledge.get("reason_code"),
        }
    documents = [_resource_projection(item) for item in knowledge["data"]["documents"]]
    normalized_search = _normalized_search(search)
    if normalized_search:
        documents = [
            item
            for item in documents
            if normalized_search in str(item.get("title") or "").lower()
            or normalized_search in str(item.get("source_path") or "").lower()
        ]
    sort_keys = {
        "source_path": "source_path",
        "document_title": "title",
        "title": "title",
        "chunk_count": "chunk_count",
        "verification_status": "verification_status",
    }
    sort_key = sort_keys.get(sort_by)
    if sort_key is None:
        _unsupported_sort(sort_by)
    reverse = _descending(sort_order)
    documents.sort(key=lambda item: (str(item[sort_key]), item["source_path"]), reverse=reverse)
    return {
        **_page_payload(
            documents[(page - 1) * page_size : page * page_size],
            page=page,
            page_size=page_size,
            total=len(documents),
        ),
        "availability": "available",
        "reason_code": None,
    }


def list_knowledge_bases() -> dict[str, Any]:
    knowledge = _knowledge_index()
    if knowledge["availability"] != "available":
        return {
            **_page_payload([], page=1, page_size=20, total=0),
            "availability": knowledge["availability"],
            "reason_code": knowledge.get("reason_code"),
        }
    data = knowledge["data"]
    item = {
        "knowledge_base_id": data["knowledge_base_id"],
        "id": data["knowledge_base_id"],
        "name": data["knowledge_base_id"],
        "description": "文件型 Markdown 知识库",
        "version": data["knowledge_base_version"],
        "manifest_status": data["manifest_status"],
        "manifest_reasons": data["manifest_reasons"],
        "document_count": len(data["documents"]),
        "chunk_count": len(data["chunks"]),
        "embedding_status": "not_configured",
        "index_status": "unsupported",
        "storage": "file_backed_markdown",
    }
    return {
        **_page_payload([item], page=1, page_size=20, total=1),
        "availability": "available",
        "reason_code": None,
    }


def get_knowledge_base_detail(
    *,
    knowledge_base_id: str,
    page: int,
    page_size: int,
) -> dict[str, Any]:
    _validate_page(page, page_size)
    knowledge = _knowledge_index()
    if knowledge["availability"] != "available":
        return {
            "knowledge_base_id": knowledge_base_id,
            "name": knowledge_base_id,
            "documents": [],
            "chunks": [],
            "availability": knowledge["availability"],
            "reason_code": knowledge.get("reason_code"),
        }
    data = knowledge["data"]
    if knowledge_base_id != data["knowledge_base_id"]:
        _not_found("knowledge_base_not_found")
    chunks = data["chunks"]
    chunk_items = chunks[(page - 1) * page_size : page * page_size]
    return {
        "knowledge_base_id": data["knowledge_base_id"],
        "id": data["knowledge_base_id"],
        "name": data["knowledge_base_id"],
        "description": "文件型 Markdown 知识库",
        "version": data["knowledge_base_version"],
        "manifest_status": data["manifest_status"],
        "manifest_reasons": data["manifest_reasons"],
        "document_count": len(data["documents"]),
        "chunk_count": len(chunks),
        "embedding_status": "not_configured",
        "index_status": "unsupported",
        "documents": [_resource_projection(item) for item in data["documents"]],
        "chunks": chunk_items,
        "chunk_page": _page_payload(
            chunk_items,
            page=page,
            page_size=page_size,
            total=len(chunks),
        ),
        "availability": "available",
        "reason_code": None,
    }


def list_users(
    db: Session,
    *,
    page: int,
    page_size: int,
    sort_by: str,
    sort_order: str,
    role: str | None = None,
    status: str | None = None,
    search: str | None = None,
) -> dict[str, Any]:
    _validate_page(page, page_size)
    order_column = _sort_column(
        sort_by,
        {
            "id": UserAccount.id,
            "username": UserAccount.username,
            "role": UserAccount.role,
            "status": UserAccount.status,
            "created_at": UserAccount.created_at,
            "last_login_at": UserAccount.last_login_at,
        },
    )
    filters = []
    if role:
        filters.append(UserAccount.role == role.strip())
    if status:
        filters.append(UserAccount.status == status.strip())
    normalized_search = _normalized_search(search)
    if normalized_search:
        filters.append(
            or_(
                UserAccount.username.ilike(f"%{normalized_search}%"),
                UserAccount.nickname.ilike(f"%{normalized_search}%"),
            )
        )
    total = int(
        db.scalar(select(func.count()).select_from(UserAccount).where(*filters)) or 0
    )
    users = db.scalars(
        select(UserAccount)
        .where(*filters)
        .order_by(_ordered(order_column, sort_order), UserAccount.id.desc())
        .offset((page - 1) * page_size)
        .limit(page_size)
    ).all()
    user_ids = [user.id for user in users]
    task_counts = _count_by_id(db, GenerationTask.user_id, user_ids)
    course_counts = _count_by_id(db, Course.user_id, user_ids)
    return _page_payload(
        [
            _user_projection(
                user,
                task_count=task_counts.get(user.id, 0),
                course_count=course_counts.get(user.id, 0),
            )
            for user in users
        ],
        page=page,
        page_size=page_size,
        total=total,
    )


def get_user_detail(db: Session, *, user_id: int) -> dict[str, Any]:
    user = db.get(UserAccount, user_id)
    if user is None:
        _not_found("user_not_found")
    task_count = int(
        db.scalar(
            select(func.count()).select_from(GenerationTask).where(GenerationTask.user_id == user.id)
        )
        or 0
    )
    course_count = int(
        db.scalar(select(func.count()).select_from(Course).where(Course.user_id == user.id))
        or 0
    )
    completed_course_count = int(
        db.scalar(
            select(func.count())
            .select_from(UserCourse)
            .where(UserCourse.user_id == user.id, UserCourse.status == "completed")
        )
        or 0
    )
    return _user_projection(
        user,
        task_count=task_count,
        course_count=course_count,
        completed_course_count=completed_course_count,
    )


def get_roles() -> dict[str, Any]:
    return _available(
        [
            {
                "role": "admin",
                "role_key": "admin",
                "canonical_name": "system_admin",
                "display_name": "系统管理员",
                "description": "固定管理端权限集合",
                "mutable": False,
                "editable": False,
                "permissions": [
                    "admin.dashboard.read",
                    "admin.generation_task.read",
                    "admin.generation_task.cancel",
                    "admin.agent.read",
                    "admin.audit.read",
                    "admin.course.read",
                    "admin.resource.read",
                    "admin.knowledge_base.read",
                    "admin.knowledge.ingest",
                    "admin.knowledge.index.build",
                    "admin.knowledge.index.activate",
                    "admin.knowledge.index.rollback",
                    "admin.knowledge.release",
                    "admin.user.read",
                    "admin.user.manage",
                    "admin.role.read",
                    "admin.system_status.read",
                    "admin.operations.read",
                    "admin.governance.read",
                ],
            },
            {
                "role": "user",
                "role_key": "user",
                "canonical_name": "user",
                "display_name": "普通用户",
                "description": "用户端学习账户",
                "mutable": False,
                "editable": False,
                "permissions": [],
            },
        ]
    )


def get_system_status(db: Session) -> dict[str, Any]:
    settings = get_settings()
    try:
        db.scalar(select(1))
        database_status = _available({"status": "available"})
    except Exception:
        # Do not disclose a connection string or database exception through a
        # shared admin response.
        database_status = _unavailable("database_unavailable")
    knowledge = _knowledge_index()
    llm_model = _safe_runtime_label(settings.llm_model)
    tutor_model = _safe_runtime_label(settings.tutor_model)
    formal = _formal_gate_snapshot()
    formal_data = formal.get("data") if formal.get("availability") == "available" else None
    knowledge_overview = _knowledge_overview(knowledge)
    provider_configured = bool(settings.llm_enabled and llm_model and settings.llm_api_key)
    return {
        "app_env": _safe_runtime_label(settings.app_env) or "unknown",
        "app_version": None,
        "app_git_commit": None,
        "provider_type": _safe_runtime_label(settings.llm_provider) or "none",
        "provider_model": llm_model,
        "provider_configured": provider_configured,
        "provider_verified": (
            formal_data.get("statuses", {}).get("REAL_LLM") == "VERIFIED"
            if isinstance(formal_data, Mapping)
            else None
        ),
        "database_status": (
            "available" if database_status.get("availability") == "available" else "unavailable"
        ),
        "knowledge_base_status": (
            knowledge_overview.get("data", {}).get("manifest_status")
            if knowledge_overview.get("availability") == "available"
            else "unavailable"
        ),
        "vector_store_status": "not_configured",
        "storage_status": (
            "available" if knowledge.get("availability") == "available" else "unavailable"
        ),
        "feature_flags": [
            {"key": "rag_demo_seed", "enabled": bool(settings.enable_rag_demo_seed), "availability": "available"},
            {"key": "admin_demo_seed", "enabled": bool(getattr(settings, "enable_admin_demo_seed", False)), "availability": "available"},
        ],
        "formal_gate": formal_data,
        "formal_gate_availability": formal,
        "includes_demo": bool(getattr(settings, "enable_admin_demo_seed", False) and settings.app_env == "demo"),
        "app": {
            "name": _safe_runtime_label(settings.app_name) or "EduAGent",
            "environment": _safe_runtime_label(settings.app_env) or "unknown",
            "version": _unavailable("app_version_not_configured"),
        },
        "database": database_status,
        "knowledge_base": knowledge_overview,
        "vector_store": _unavailable("vector_store_not_configured"),
        "generation_provider": {
            "type": _safe_runtime_label(settings.llm_provider) or "none",
            "model": llm_model,
            "configured": provider_configured,
            "network_checked": False,
        },
        "tutor_provider": {
            "type": _safe_runtime_label(settings.tutor_provider) or "none",
            "model": tutor_model,
            "configured": bool(
                settings.tutor_provider != "none" and tutor_model and settings.tutor_model
            ),
            "network_checked": False,
        },
        "formal_gate_projection": formal,
        "feature_flag_map": {
            "rag_demo_seed": bool(settings.enable_rag_demo_seed),
            "admin_demo_seed": bool(getattr(settings, "enable_admin_demo_seed", False)),
        },
        "limits": {
            "generation_max_provider_requests": settings.llm_task_max_provider_requests,
            "generation_max_seconds": settings.llm_task_max_seconds,
            "tutor_request_timeout_seconds": settings.tutor_timeout_seconds,
        },
    }


def _task_summary(
    task: GenerationTask,
    *,
    username: str | None,
    course_title: str | None,
    agent_run_count: int,
    db: Session | None,
) -> dict[str, Any]:
    source = _task_source(task, db=db)
    metadata = metadata_from_task(task)
    usage = _unavailable("generation_usage_ledger_not_available")
    quality_gate = _safe_status(task.status) if task.status in {"completed", "failed", "cancelled"} else None
    return {
        "id": task.id,
        "task_id": task.id,
        "user_id": task.user_id,
        "user_name": username,
        "course_id": task.result_course_id,
        "course_title": course_title,
        "user": {"id": task.user_id, "username": username},
        "status": _safe_status(task.status),
        "current_stage": canonical_stage_code(
            task.status if task.status in {"completed", "failed", "cancelled"} else task.current_stage,
            default="target_recognition",
        ),
        "current_stage_display": stage_display_name(
            task.status if task.status in {"completed", "failed", "cancelled"} else task.current_stage
        ),
        "progress": _number(task.progress),
        "result_course": (
            {"id": task.result_course_id, "title": course_title}
            if task.result_course_id is not None
            else None
        ),
        "generation": {
            "generation_mode": metadata["generation_mode"],
            "course_variant": metadata["course_variant"],
            "is_preview": metadata["is_preview"],
            "source_preview_course_id": metadata["source_preview_course_id"],
        },
        "generation_source": source,
        "content_source": source["content_source"],
        "execution_mode": source["execution_mode"],
        "is_demo": _is_demo_source(source),
        "synthetic_trace": source["synthetic_trace"],
        "provider": source["provider"],
        "model": source["model"],
        "fallback": source["fallback_used"],
        "package_status": None,
        "quality_gate": quality_gate,
        "agent_run_count": agent_run_count,
        "usage": usage,
        "usage_status": "unavailable",
        "token_count": None,
        "cost_cny": None,
        "created_at": _iso(task.created_at),
        "updated_at": _iso(task.updated_at),
    }


def _task_source(task: GenerationTask, *, db: Session | None) -> dict[str, Any]:
    options = task.generation_options if isinstance(task.generation_options, Mapping) else {}
    stored = options.get("_task_meta")
    source: Mapping[str, Any] | None = None
    if isinstance(stored, Mapping) and stored.get("contract_version") == CONTRACT_VERSION:
        source = normalize_generation_source_summary(stored)
    elif db is not None:
        source = generation_source_for_task(db, task)
    if source is None:
        source = {
            "content_source": "unknown",
            "execution_mode": "live",
            "fallback_used": False,
            "fallback_stages": [],
            "fallback_reason": None,
            "provider": None,
            "model": None,
            "attempt_count": 0,
            "retry_count": 0,
            "repair_count": 0,
            "output_complete": False,
            "synthetic_trace": False,
            "error_code": None,
        }
    clean = sanitize_public_metadata(dict(source))
    if not isinstance(clean, Mapping):
        clean = {}
    content_source = str(clean.get("content_source") or "unknown")
    if content_source not in _SOURCE_VALUES:
        content_source = "unknown"
    return {
        "content_source": content_source,
        "execution_mode": _safe_runtime_label(clean.get("execution_mode")) or "unknown",
        "fallback_used": clean.get("fallback_used") is True,
        "fallback_stages": _safe_string_list(clean.get("fallback_stages")),
        "fallback_reason": _safe_error_code(clean.get("fallback_reason")),
        "provider": _safe_runtime_label(clean.get("provider")),
        "model": _safe_runtime_label(clean.get("model")),
        "attempt_count": _nonnegative_int(clean.get("attempt_count")),
        "retry_count": _nonnegative_int(clean.get("retry_count")),
        "repair_count": _nonnegative_int(clean.get("repair_count")),
        "output_complete": clean.get("output_complete") is True,
        "synthetic_trace": clean.get("synthetic_trace") is True,
        "error_code": _safe_error_code(clean.get("error_code")),
        "metrics_status": _safe_runtime_label(clean.get("metrics_status")) or "unavailable",
    }


def _agent_run_projection(log: AgentLog) -> dict[str, Any]:
    output = log.output_data if isinstance(log.output_data, Mapping) else {}
    raw_meta = output.get("_agent_meta")
    meta = raw_meta if isinstance(raw_meta, Mapping) else {}
    clean = sanitize_public_metadata(dict(meta))
    if not isinstance(clean, Mapping):
        clean = {}
    stage = canonical_stage_code(clean.get("stage_code") or log.agent_key)
    duration_ms = _duration_ms(log.started_at, log.ended_at)
    source = _safe_runtime_label(clean.get("source")) or "unknown"
    execution_mode = _safe_runtime_label(clean.get("execution_mode")) or "unknown"
    return {
        "id": log.id,
        "run_id": log.id,
        "task_id": log.task_id,
        "agent_key": log.agent_key,
        "agent_name": log.agent_name,
        "stage_code": stage,
        "stage": stage,
        "stage_display": stage_display_name(stage),
        "status": _safe_status(log.status),
        "source": source,
        "execution_mode": execution_mode,
        "content_source": source,
        "is_demo": execution_mode == "seed_fixture",
        "fallback_used": clean.get("fallback_used") is True or log.status == "fallback",
        "fallback_reason": _safe_error_code(clean.get("fallback_reason")),
        "attempt_count": _nonnegative_int(clean.get("attempt_count")),
        "retry_count": _nonnegative_int(clean.get("retry_count")),
        "repair_count": _nonnegative_int(clean.get("repair_count")),
        "provider": _safe_runtime_label(clean.get("provider")),
        "model": _safe_runtime_label(clean.get("model")),
        "output_complete": clean.get("output_complete") is True,
        "contributes_to_result": clean.get("contributes_to_result") is True,
        "synthetic_trace": clean.get("synthetic_trace") is True,
        "error_code": _safe_error_code(clean.get("error_code")),
        "safe_error_code": _safe_error_code(clean.get("error_code")),
        "duration_ms": duration_ms,
        "started_at": _iso(log.started_at),
        "ended_at": _iso(log.ended_at),
        "finished_at": _iso(log.ended_at),
        "created_at": _iso(log.created_at),
    }


def _agent_audit_event(log: AgentLog) -> dict[str, Any]:
    run = _agent_run_projection(log)
    return {
        "event_id": f"agent:{log.id}",
        "event_source": "generation_agent",
        "action": "agent_run",
        "resource_type": "generation_task",
        "resource_id": str(log.task_id),
        "result": run["status"],
        "safe_error_code": run["error_code"],
        "created_at": run["created_at"],
        "provider_called": None,
        "provenance": {
            "content_source": run["content_source"],
            "execution_mode": run["execution_mode"],
            "is_demo": run["is_demo"],
            "synthetic_trace": run["synthetic_trace"],
        },
        "agent_run": run,
    }


def _tutor_audit_event(dispatch: TutorProviderDispatch) -> dict[str, Any]:
    return {
        "event_id": f"tutor:{dispatch.id}",
        "event_source": "tutor_dispatch",
        "action": "provider_dispatch",
        "resource_type": "tutor_request",
        "resource_id": str(dispatch.request_id),
        "result": _safe_status(dispatch.reservation_status),
        "safe_error_code": _safe_error_code(dispatch.error_code),
        "created_at": _iso(dispatch.started_at),
        "provider_called": None,
        "dispatch": {
            "id": dispatch.id,
            "request_id": dispatch.request_id,
            "session_id": dispatch.session_id,
            "course_id": dispatch.course_id,
            "attempt_no": dispatch.attempt_no,
            "dispatch_kind": _safe_runtime_label(dispatch.dispatch_kind) or "unknown",
            "reservation_status": _safe_status(dispatch.reservation_status),
            "provider": _safe_runtime_label(dispatch.provider),
            "model": _safe_runtime_label(dispatch.model),
            "effective_input_tokens": max(0, int(dispatch.effective_input_tokens or 0)),
            "effective_output_tokens": max(0, int(dispatch.effective_output_tokens or 0)),
            "effective_cost_micros": (
                max(0, int(dispatch.effective_cost_micros))
                if dispatch.effective_cost_micros is not None
                else None
            ),
            "currency": _safe_runtime_label(dispatch.currency),
            "usage_complete": dispatch.usage_complete is True,
            "latency_ms": _nonnegative_int(dispatch.latency_ms),
            "finish_reason": _safe_runtime_label(dispatch.finish_reason),
            "error_code": _safe_error_code(dispatch.error_code),
            "started_at": _iso(dispatch.started_at),
            "completed_at": _iso(dispatch.completed_at),
        },
    }


def _admin_audit_event(entry: AdminAuditLog) -> dict[str, Any]:
    metadata = entry.safe_metadata_json if isinstance(entry.safe_metadata_json, Mapping) else {}
    safe_metadata = {
        key: value
        for key, value in metadata.items()
        if key
        in {
            "previous_role",
            "next_role",
            "previous_status",
            "next_status",
            "reason_code",
            "changed",
        }
        and isinstance(value, (str, bool))
    }
    return {
        "event_id": f"admin:{entry.id}",
        "event_source": "admin_action",
        "action": _safe_runtime_label(entry.action) or "unknown",
        "resource_type": _safe_runtime_label(entry.resource_type) or "unknown",
        "resource_id": _safe_runtime_label(entry.resource_id) or "unknown",
        "result": _safe_status(entry.result),
        "safe_error_code": _safe_error_code(entry.safe_error_code),
        "created_at": _iso(entry.created_at),
        "actor": {
            "user_id": entry.actor_user_id,
            "role": _safe_runtime_label(entry.actor_role) or "unknown",
            "permission": _safe_runtime_label(entry.permission) or "unknown",
        },
        "provenance": {
            "provider_called": entry.provider_called is True,
            "logical_request_count": max(0, int(entry.logical_request_count or 0)),
            "physical_request_count": max(0, int(entry.physical_request_count or 0)),
            "cost_cny": _number(entry.cost_cny),
            "rolled_back": entry.rolled_back is True,
        },
        "safe_metadata": safe_metadata,
    }


def _task_evidence_projection(*, task: GenerationTask, logs: Iterable[AgentLog]) -> dict[str, Any]:
    logs_by_key: dict[str, list[AgentLog]] = defaultdict(list)
    for log in logs:
        logs_by_key[log.agent_key].append(log)
    retrieval_log = _latest_log(logs_by_key.get("retrieval", []))
    course_log = _latest_log(logs_by_key.get("course_generation", []))
    sidecar_log = _latest_log(logs_by_key.get("evidence_sidecar", []))
    return {
        "retrieval": _retrieval_projection(retrieval_log),
        "knowledge_bundle": _knowledge_bundle_projection(course_log),
        "evidence_sidecar": _sidecar_projection(sidecar_log, task_id=task.id),
    }


def _retrieval_projection(log: AgentLog | None) -> dict[str, Any]:
    if log is None or not isinstance(log.output_data, Mapping):
        return _unavailable("retrieval_projection_absent")
    output = log.output_data
    raw_chunks = output.get("retrieved_chunks")
    if not isinstance(raw_chunks, list):
        return _unavailable("retrieval_projection_absent")
    chunks = [_safe_chunk_reference(item) for item in raw_chunks if isinstance(item, Mapping)]
    result = _available(chunks)
    result["metadata"] = {
        "retrieved_count": len(chunks),
        "knowledge_insufficient": output.get("knowledge_insufficient") is True,
        "manifest_status": _safe_manifest_status(output.get("manifest_status")),
        "manifest_reasons": _safe_string_list(output.get("manifest_reasons")),
    }
    return result


def _knowledge_bundle_projection(log: AgentLog | None) -> dict[str, Any]:
    if log is None or not isinstance(log.output_data, Mapping):
        return _unavailable("knowledge_bundle_absent")
    raw = log.output_data.get("evidence_bundle")
    if not isinstance(raw, Mapping) or raw.get("contract_version") != "phase6.evidence.v1":
        return _unavailable("knowledge_bundle_absent")
    raw_used = raw.get("used_chunks")
    used = [_safe_chunk_reference(item) for item in raw_used if isinstance(item, Mapping)] if isinstance(raw_used, list) else []
    return _available(
        {
            "schema_version": "phase6.evidence.v1",
            "contract_version": "phase6.evidence.v1",
            "knowledge_base_id": _safe_runtime_label(raw.get("knowledge_base_id")),
            "knowledge_base_version": _safe_runtime_label(raw.get("knowledge_base_version")),
            "manifest_status": _safe_manifest_status(raw.get("manifest_status")),
            "manifest_reasons": _safe_string_list(raw.get("manifest_reasons")),
            "knowledge_insufficient": raw.get("knowledge_insufficient") is True,
            "insufficiency_reasons": _safe_string_list(raw.get("insufficiency_reasons")),
            "used_chunks": used,
            "used_count": len(used),
            "bundle_sha256": _safe_sha256(raw.get("bundle_sha256")),
        }
    )


def _sidecar_projection(log: AgentLog | None, *, task_id: int | None) -> dict[str, Any]:
    if log is None or not isinstance(log.output_data, Mapping):
        return _unavailable("evidence_sidecar_absent")
    raw = log.output_data.get("evidence_sidecar")
    if not isinstance(raw, Mapping) or raw.get("contract_version") != "phase6.evidence-sidecar.v1":
        return _unavailable("evidence_sidecar_absent")
    if task_id is not None and raw.get("task_id") != task_id:
        return _unavailable("evidence_sidecar_task_mismatch")
    raw_bindings = raw.get("artifact_bindings")
    bindings = [
        _sidecar_binding_projection(item)
        for item in raw_bindings
        if isinstance(item, Mapping)
    ] if isinstance(raw_bindings, list) else []
    receipts = raw.get("receipt_summaries")
    safe_receipts = [
        {
            "generation_unit_id": _safe_runtime_label(item.get("generation_unit_id")),
            "invocation_mode": _safe_runtime_label(item.get("invocation_mode")),
            "outcome": _safe_runtime_label(item.get("outcome")),
            "consumed_chunk_refs": _safe_string_list(item.get("consumed_chunk_refs")),
            "physical_dispatch_count": _nonnegative_int(item.get("physical_dispatch_count")),
            "transport_retry_count": _nonnegative_int(item.get("transport_retry_count")),
            "local_repair_count": _nonnegative_int(item.get("local_repair_count")),
            "receipt_sha256": _safe_sha256(item.get("receipt_sha256")),
        }
        for item in receipts
        if isinstance(item, Mapping)
    ] if isinstance(receipts, list) else []
    consumed_refs = _dedupe_strings(
        ref
        for receipt in safe_receipts
        for ref in receipt.get("consumed_chunk_refs", [])
        if isinstance(ref, str)
    )
    actual_used_refs = _dedupe_strings(
        ref.get("chunk_id")
        for binding in bindings
        for ref in binding.get("actual_used_chunk_refs", [])
        if isinstance(ref, Mapping)
    )
    return _available(
        {
            "schema_version": "phase6.evidence-sidecar.v1",
            "contract_version": "phase6.evidence-sidecar.v1",
            "task_id": raw.get("task_id"),
            "course_id": raw.get("course_id"),
            "retrieval_identity_count": len(raw.get("retrieval_identity_set") or []),
            "artifact_bindings": bindings,
            "artifact_binding_status": "available",
            "receipt_summaries": safe_receipts,
            "consumed_refs": consumed_refs,
            "actual_used_refs": actual_used_refs,
            "used_chunk_refs": [
                _safe_chunk_reference(item)
                for item in raw.get("used_chunk_refs") or []
                if isinstance(item, Mapping)
            ],
            "missing_point_ids": _safe_string_list(raw.get("missing_point_ids")),
            "sidecar_sha256": _safe_sha256(raw.get("sidecar_sha256")),
        }
    )


def _sidecar_binding_projection(binding: Mapping[str, Any]) -> dict[str, Any]:
    request = binding.get("grounding_request_projection")
    request = request if isinstance(request, Mapping) else {}
    return {
        "generation_unit_id": _safe_runtime_label(binding.get("generation_unit_id")),
        "artifact_selector": _safe_runtime_label(binding.get("artifact_selector")),
        "artifact_kind": _safe_runtime_label(binding.get("artifact_kind")),
        "artifact_version": _safe_sha256(binding.get("artifact_version")),
        "request_projection": {
            "required_point_ids": _safe_string_list(request.get("required_point_ids")),
            "missing_point_ids": _safe_string_list(request.get("missing_point_ids")),
            "requested_chunk_refs": [
                _safe_chunk_reference(item)
                for item in request.get("canonical_chunk_refs") or []
                if isinstance(item, Mapping)
            ],
        },
        "consumed_chunk_refs": _safe_string_list(binding.get("consumed_chunk_refs")),
        "actual_used_chunk_refs": [
            _safe_chunk_reference(item)
            for item in binding.get("canonical_chunk_refs") or []
            if isinstance(item, Mapping)
        ],
        "missing_point_ids": _safe_string_list(binding.get("missing_point_ids")),
    }


def _course_summary(
    course: Course,
    *,
    task: GenerationTask | None,
    resource_counts: Mapping[int, Mapping[str, int]],
    review: ReviewReport | None,
) -> dict[str, Any]:
    counts = resource_counts.get(course.id, {})
    metadata = metadata_from_course(course, task)
    return {
        "id": course.id,
        "course_id": course.id,
        "owner_user_id": course.user_id,
        "generation_task_id": course.generation_task_id,
        "title": _short_text(course.title, limit=255) or "",
        "domain": _short_text(course.domain, limit=128) or "",
        "topic": _short_text(course.topic, limit=128),
        "difficulty": _short_text(course.difficulty, limit=64),
        "target_level": _short_text(course.target_level, limit=64),
        "status": _safe_status(course.status),
        "review_status": _safe_status(course.review_status),
        "generation": metadata,
        "generation_source": _task_source(task, db=None) if task is not None else _unknown_source(),
        "resource_counts": {
            "course_slides": int(counts.get("course_slides", 0)),
            "practice_guides": int(counts.get("practice_guides", 0)),
            "test_items": int(counts.get("test_items", 0)),
            "learning_paths": int(counts.get("learning_paths", 0)),
        },
        "slide_count": int(counts.get("course_slides", 0)),
        "practice_count": int(counts.get("practice_guides", 0)),
        "test_count": int(counts.get("test_items", 0)),
        "path_count": int(counts.get("learning_paths", 0)),
        "review": (
            {
                "status": _safe_status(review.review_status),
                "risk_level": _safe_status(review.risk_level),
                "hallucination_risk": _number(review.hallucination_risk),
                "knowledge_coverage": _number(review.knowledge_coverage),
                "difficulty_match": _number(review.difficulty_match),
                "created_at": _iso(review.created_at),
            }
            if review is not None
            else _unavailable("review_report_absent")
        ),
        "created_at": _iso(course.created_at),
        "updated_at": _iso(course.updated_at),
    }


def _user_projection(
    user: UserAccount,
    *,
    task_count: int,
    course_count: int,
    completed_course_count: int | None = None,
) -> dict[str, Any]:
    return {
        "id": user.id,
        "user_id": user.id,
        "username": user.username,
        "nickname": _short_text(user.nickname, limit=64),
        "email": _mask_email(user.email),
        "email_masked": _mask_email(user.email),
        "phone": _mask_phone(user.phone),
        "phone_masked": _mask_phone(user.phone),
        "avatar_url": _safe_avatar_url(user.avatar_url),
        "role": "admin" if user.role == "admin" else "user",
        "role_display": "系统管理员" if user.role == "admin" else "普通用户",
        "status": _safe_status(user.status),
        "last_login_at": _iso(user.last_login_at),
        "created_at": _iso(user.created_at),
        "updated_at": _iso(user.updated_at),
        "statistics": {
            "generation_tasks": task_count,
            "courses": course_count,
            **(
                {"completed_courses": completed_course_count}
                if completed_course_count is not None
                else {}
            ),
        },
        "task_count": task_count,
        "course_count": course_count,
        "profile_status": "unavailable",
    }


def _knowledge_index() -> dict[str, Any]:
    """Read a file-backed KB and retain only source-safe metadata."""

    try:
        knowledge_base = MarkdownKnowledgeBase()
        manifest_probe = knowledge_base.search(query="", tags=[], top_k=1)
        chunks = knowledge_base.list_chunks()
    except (OSError, ValueError, TypeError):
        return _unavailable("knowledge_base_unavailable")
    manifest_status = _safe_manifest_status(manifest_probe.manifest_status)
    if manifest_status == "unverified" and not chunks:
        return _unavailable("knowledge_base_unavailable")
    safe_chunks = [_knowledge_chunk_projection(chunk) for chunk in chunks]
    documents: dict[str, dict[str, Any]] = {}
    for chunk in safe_chunks:
        key = chunk["source_path"]
        document = documents.setdefault(
            key,
            {
                "id": key,
                "source_path": key,
                "document_title": chunk["document_title"],
                "knowledge_base_id": chunk["knowledge_base_id"],
                "knowledge_base_version": chunk["knowledge_base_version"],
                "source_version": chunk["source_version"],
                "verification_status": chunk["verification_status"],
                "chunk_count": 0,
            },
        )
        document["chunk_count"] += 1
        if chunk["verification_status"] != "verified":
            document["verification_status"] = "unverified"
    return _available(
        {
            "knowledge_base_id": _safe_runtime_label(manifest_probe.knowledge_base_id)
            or "unknown",
            "knowledge_base_version": _safe_runtime_label(manifest_probe.knowledge_base_version)
            or "unknown",
            "manifest_status": manifest_status,
            "manifest_reasons": _safe_string_list(manifest_probe.manifest_reasons),
            "documents": sorted(documents.values(), key=lambda item: item["source_path"]),
            "chunks": sorted(safe_chunks, key=lambda item: (item["source_path"], item["chunk_id"])),
        }
    )


def _knowledge_chunk_projection(chunk: Any) -> dict[str, Any]:
    return {
        "chunk_id": _safe_runtime_label(getattr(chunk, "chunk_id", None)) or "",
        "chunk_version": _safe_sha256(getattr(chunk, "chunk_version", None)),
        "identity_version": _safe_runtime_label(getattr(chunk, "identity_version", None)),
        "document_title": _short_text(getattr(chunk, "document_title", None), limit=255)
        or "",
        "heading": _short_text(getattr(chunk, "heading", None), limit=255) or "",
        "heading_path": _safe_string_list(getattr(chunk, "heading_path", None)),
        "occurrence_index": _nonnegative_int(getattr(chunk, "occurrence_index", None)),
        "source_path": _safe_relative_path(getattr(chunk, "source_path", None)) or "",
        "source_version": _safe_runtime_label(getattr(chunk, "source_version", None)),
        "content_sha256": _safe_sha256(getattr(chunk, "content_sha256", None)),
        "knowledge_base_id": _safe_runtime_label(getattr(chunk, "knowledge_base_id", None))
        or "unknown",
        "knowledge_base_version": _safe_runtime_label(
            getattr(chunk, "knowledge_base_version", None)
        )
        or "unknown",
        "verification_status": _safe_manifest_status(
            getattr(chunk, "verification_status", None)
        ),
        "verification_reasons": _safe_string_list(
            getattr(chunk, "verification_reasons", None)
        ),
        "knowledge_tags": _safe_string_list(getattr(chunk, "knowledge_tags", None)),
        "excerpt": _short_text(getattr(chunk, "excerpt", None), limit=500),
    }


def _resource_projection(document: Mapping[str, Any]) -> dict[str, Any]:
    source_path = _safe_relative_path(document.get("source_path")) or ""
    return {
        "resource_id": source_path,
        "id": source_path,
        "title": _short_text(document.get("document_title"), limit=255) or source_path,
        "resource_type": "markdown",
        "relative_path": source_path,
        "source_path": source_path,
        "status": _safe_manifest_status(document.get("verification_status")),
        "verification_status": _safe_manifest_status(document.get("verification_status")),
        "source_hash": _safe_sha256(document.get("source_hash")),
        "source_version": _safe_runtime_label(document.get("source_version")),
        "chunk_count": _nonnegative_int(document.get("chunk_count")),
    }


def _knowledge_overview(knowledge: Mapping[str, Any]) -> dict[str, Any]:
    if knowledge.get("availability") != "available":
        return dict(knowledge)
    data = knowledge.get("data") if isinstance(knowledge.get("data"), Mapping) else {}
    return _available(
        {
            "id": data.get("knowledge_base_id"),
            "version": data.get("knowledge_base_version"),
            "manifest_status": data.get("manifest_status"),
            "document_count": len(data.get("documents") or []),
            "chunk_count": len(data.get("chunks") or []),
            "storage": "file_backed_markdown",
        }
    )


def _formal_gate_snapshot() -> dict[str, Any]:
    """Use the dedicated snapshot resource when it is present.

    The snapshot/Seed task owns its file and validator.  Keeping this optional
    prevents the read API from inventing a historical gate when that resource
    has not yet been integrated into a partial worktree.
    """

    try:
        from app.services.admin_formal_gate_snapshot import (
            AdminFormalGateSnapshotError,
            load_admin_formal_gate_snapshot,
        )
    except ImportError:
        return _unavailable("formal_gate_snapshot_not_installed")
    try:
        payload = load_admin_formal_gate_snapshot()
    except (AdminFormalGateSnapshotError, OSError, TypeError, ValueError):
        return _unavailable("formal_gate_snapshot_unavailable")
    clean = sanitize_public_metadata(payload)
    if not isinstance(clean, Mapping):
        return _unavailable("formal_gate_snapshot_invalid")
    projection = dict(clean)
    gate_state = clean.get("gate_state")
    if not isinstance(gate_state, Mapping):
        return _unavailable("formal_gate_snapshot_invalid")
    projection["statuses"] = {
        "GOAL_MODE": _safe_runtime_label(gate_state.get("goal_mode"))
        or "UNAVAILABLE",
        "BLOCK_REASON": _safe_runtime_label(gate_state.get("block_reason"))
        or "UNAVAILABLE",
        "REAL_LLM": _safe_runtime_label(gate_state.get("real_llm"))
        or "UNAVAILABLE",
        "PHASE4_6_EXIT_GATE": _safe_runtime_label(
            gate_state.get("phase4_6_exit_gate")
        )
        or "UNAVAILABLE",
        "TASK7_FORMAL_GATE": _safe_runtime_label(gate_state.get("task7_formal_gate"))
        or "UNAVAILABLE",
    }
    projection["overall_gate"] = projection["statuses"]["PHASE4_6_EXIT_GATE"]
    return _available(projection)


def _course_resource_counts(
    db: Session,
    course_ids: Iterable[int | None],
) -> dict[int, dict[str, int]]:
    ids = [course_id for course_id in course_ids if isinstance(course_id, int) and course_id > 0]
    result: dict[int, dict[str, int]] = {course_id: {} for course_id in ids}
    if not ids:
        return result
    for field, model, column in (
        ("course_slides", CourseSlide, CourseSlide.course_id),
        ("practice_guides", PracticeGuide, PracticeGuide.course_id),
        ("test_items", CourseTestItem, CourseTestItem.course_id),
        ("learning_paths", LearningPath, LearningPath.course_id),
    ):
        rows = db.execute(
            select(column, func.count(model.id)).where(column.in_(ids)).group_by(column)
        ).all()
        for course_id, count in rows:
            result.setdefault(course_id, {})[field] = int(count)
    return result


def _review_map(db: Session, course_ids: Iterable[int | None]) -> dict[int, ReviewReport]:
    ids = [course_id for course_id in course_ids if isinstance(course_id, int) and course_id > 0]
    if not ids:
        return {}
    reports = db.scalars(
        select(ReviewReport)
        .where(ReviewReport.course_id.in_(ids))
        .order_by(ReviewReport.course_id.asc(), ReviewReport.created_at.desc(), ReviewReport.id.desc())
    ).all()
    result: dict[int, ReviewReport] = {}
    for report in reports:
        result.setdefault(report.course_id, report)
    return result


def _task_map(db: Session, task_ids: Iterable[int | None]) -> dict[int, GenerationTask]:
    ids = [task_id for task_id in task_ids if isinstance(task_id, int) and task_id > 0]
    if not ids:
        return {}
    return {task.id: task for task in db.scalars(select(GenerationTask).where(GenerationTask.id.in_(ids))).all()}


def _count_by_id(db: Session, column: Any, ids: Iterable[int | None]) -> dict[int, int]:
    values = [value for value in ids if isinstance(value, int) and value > 0]
    if not values:
        return {}
    model = column.class_
    rows = db.execute(
        select(column, func.count()).select_from(model).where(column.in_(values)).group_by(column)
    ).all()
    return {int(value): int(count) for value, count in rows}


def _require_agent_log(db: Session, raw_id: str) -> AgentLog:
    try:
        log_id = int(raw_id)
    except ValueError as exc:
        raise ValueError("invalid agent event id") from exc
    log = db.get(AgentLog, log_id)
    if log is None:
        _not_found("audit_event_not_found")
    return log


def _latest_log(logs: Iterable[AgentLog]) -> AgentLog | None:
    values = list(logs)
    return (
        max(
            values,
            key=lambda item: (
                _as_utc(item.created_at) if item.created_at else datetime.min.replace(tzinfo=UTC),
                item.id or 0,
            ),
        )
        if values
        else None
    )


def _page_payload(
    items: list[dict[str, Any]], *, page: int, page_size: int, total: int
) -> dict[str, Any]:
    return {
        "items": items,
        "page": page,
        "page_size": page_size,
        "total": total,
        "total_pages": ceil(total / page_size) if total else 0,
    }


def _validate_page(page: int, page_size: int) -> None:
    if page < 1 or not 1 <= page_size <= _PAGE_SIZE_MAX:
        raise AppException(
            code=422,
            message="invalid pagination",
            error={"error_code": "invalid_pagination"},
        )


def _sort_column(sort_by: str, allowed: Mapping[str, Any]) -> Any:
    column = allowed.get(sort_by)
    if column is None:
        _unsupported_sort(sort_by)
    return column


def _task_meta_scalar(db: Session, key: str) -> Any | None:
    """Return a portable, read-only JSON scalar for an allow-listed task meta key.

    The admin API never deserializes every task in memory to implement a
    filter.  SQLite is the deployment default and PostgreSQL has a native
    SQLAlchemy JSON expression; a different dialect is explicitly reported as
    an unsupported filter rather than silently doing an unbounded scan.
    """

    if key not in {"content_source", "provider", "repair_count", "fallback_used"}:
        return None
    bind = db.get_bind()
    dialect = bind.dialect.name if bind is not None else ""
    if dialect == "sqlite":
        return cast(
            func.json_extract(GenerationTask.generation_options, f"$._task_meta.{key}"),
            String,
        )
    if dialect == "postgresql":
        return GenerationTask.generation_options["_task_meta"][key].as_string()
    return None


def _unsupported_sort(sort_by: str) -> None:
    raise AppException(
        code=422,
        message="unsupported sort",
        error={"error_code": "unsupported_sort", "field": sort_by},
    )


def _unsupported_filter(field: str) -> None:
    raise AppException(
        code=422,
        message="unsupported filter",
        error={"error_code": "unsupported_filter", "field": field},
    )


def _ordered(column: Any, sort_order: str) -> Any:
    return column.desc() if _descending(sort_order) else column.asc()


def _descending(sort_order: str) -> bool:
    normalized = sort_order.strip().lower()
    if normalized not in {"asc", "desc"}:
        raise AppException(
            code=422,
            message="invalid sort order",
            error={"error_code": "invalid_sort_order"},
        )
    return normalized == "desc"


def _not_found(error_code: str) -> None:
    raise AppException(code=404, message="not found", error={"error_code": error_code})


def _available(data: Any) -> dict[str, Any]:
    return {"availability": "available", "data": data, "reason_code": None}


def _unavailable(reason_code: str) -> dict[str, Any]:
    return {"availability": "unavailable", "data": None, "reason_code": reason_code}


def _provenance(*, includes_demo: bool, data_sources: list[str]) -> dict[str, Any]:
    return {
        "data_scope": "admin_read_only_projection",
        "includes_demo": includes_demo,
        "data_sources": data_sources,
    }


def _unknown_source() -> dict[str, Any]:
    return {
        "content_source": "unknown",
        "execution_mode": "unknown",
        "fallback_used": False,
        "fallback_stages": [],
        "fallback_reason": None,
        "provider": None,
        "model": None,
        "attempt_count": 0,
        "retry_count": 0,
        "repair_count": 0,
        "output_complete": False,
        "synthetic_trace": False,
        "error_code": None,
        "metrics_status": "unavailable",
    }


def _is_demo_source(source: Mapping[str, Any]) -> bool:
    return source.get("content_source") == "seed" or source.get("execution_mode") == "seed_fixture"


def _safe_chunk_reference(item: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "chunk_id": _safe_runtime_label(item.get("chunk_id")) or "",
        "chunk_version": _safe_sha256(item.get("chunk_version")),
        "source_path": _safe_relative_path(item.get("source_path")) or "",
        "source_version": _safe_runtime_label(item.get("source_version")),
        "document_title": _short_text(item.get("document_title") or item.get("title"), limit=255),
        "heading": _short_text(item.get("heading"), limit=255),
        "heading_path": _safe_string_list(item.get("heading_path")),
        "occurrence_index": _nonnegative_int(item.get("occurrence_index")),
        "parser_version": _safe_runtime_label(item.get("parser_version")),
        "content_sha256": _safe_sha256(item.get("content_sha256")),
        "verification_status": _safe_manifest_status(item.get("verification_status")),
        "verification_reasons": _safe_string_list(item.get("verification_reasons")),
        "excerpt": _short_text(item.get("excerpt"), limit=500),
    }


def _safe_manifest_status(value: Any) -> str:
    return "verified" if value == "verified" else "unverified"


def _safe_status(value: Any) -> str:
    text = _safe_runtime_label(value)
    return text or "unknown"


def _safe_error_code(value: Any) -> str | None:
    text = _safe_runtime_label(value)
    return text if text in _PUBLIC_ERROR_CODES else None


def _safe_runtime_label(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    clean = sanitize_public_metadata(value)
    if not isinstance(clean, str):
        return None
    text = clean.strip()
    if not text or len(text) > 256:
        return None
    if any(token in text.lower() for token in ("password", "secret", "token", "authorization", "prompt")):
        return None
    return text


def _safe_relative_path(value: Any) -> str | None:
    text = _safe_runtime_label(value)
    if text is None or text.startswith(("/", "\\")) or ":" in text:
        return None
    normalized = text.replace("\\", "/")
    if ".." in normalized.split("/"):
        return None
    return normalized


def _safe_sha256(value: Any) -> str | None:
    text = _safe_runtime_label(value)
    if text is None or len(text) != 64:
        return None
    return text.lower() if all(char in "0123456789abcdefABCDEF" for char in text) else None


def _safe_string_list(value: Any, *, limit: int = 64) -> list[str]:
    if not isinstance(value, (list, tuple, set)):
        return []
    result: list[str] = []
    for item in value:
        text = _safe_runtime_label(item)
        if text and text not in result:
            result.append(text)
        if len(result) >= limit:
            break
    return result


def _dedupe_strings(values: Iterable[Any], *, limit: int = 256) -> list[str]:
    result: list[str] = []
    for value in values:
        text = _safe_runtime_label(value)
        if text and text not in result:
            result.append(text)
        if len(result) >= limit:
            break
    return result


def _short_text(value: Any, *, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    text = " ".join(value.strip().split())
    if not text:
        return None
    return text[:limit]


def _mask_email(value: str | None) -> str | None:
    if not isinstance(value, str) or "@" not in value:
        return None
    local, domain = value.strip().split("@", 1)
    if not local or not domain:
        return None
    return f"{local[0]}***@{domain}"


def _mask_phone(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    digits = "".join(character for character in value if character.isdigit())
    return f"****{digits[-4:]}" if len(digits) >= 4 else None


def _safe_avatar_url(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text.startswith("/") or text.startswith("//") or ".." in text or "\\" in text:
        return None
    return text[:255]


def _number(value: Decimal | int | float | None) -> int | float | None:
    if value is None:
        return None
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    return None


def _nonnegative_int(value: Any) -> int:
    if isinstance(value, bool):
        return 0
    try:
        return max(0, int(value))
    except (TypeError, ValueError):
        return 0


def _duration_ms(started_at: datetime | None, ended_at: datetime | None) -> int | None:
    if started_at is None or ended_at is None:
        return None
    start = _as_utc(started_at)
    end = _as_utc(ended_at)
    return max(0, int((end - start).total_seconds() * 1000))


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    return _as_utc(value).isoformat()


def _as_utc(value: datetime) -> datetime:
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _local_date_key(value: datetime | None) -> str | None:
    if value is None:
        return None
    return _as_utc(value).astimezone(_SHANGHAI).date().isoformat()


def _series_counter(date_keys: list[str], values: Iterable[datetime | None]) -> list[dict[str, Any]]:
    counter: Counter[str] = Counter()
    for value in values:
        key = _local_date_key(value)
        if key in date_keys:
            counter[key] += 1
    return [{"date": key, "value": counter[key]} for key in sorted(counter)]


def _database_datetime(db: Session, value: datetime) -> datetime:
    bind = db.get_bind()
    return value.replace(tzinfo=None) if bind.dialect.name == "sqlite" else value


def _normalized_search(value: str | None) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    return text[:64] or None
