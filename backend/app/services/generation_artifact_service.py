from __future__ import annotations

from collections.abc import Callable
from decimal import Decimal
from typing import Any, TYPE_CHECKING

from sqlalchemy import Connection, func, update
from sqlalchemy.orm import Session

from app.models.course import Course
from app.models.generation import GenerationTask

if TYPE_CHECKING:
    from app.services.generation_runtime import GenerationRuntimeGuard


LEGAL_GENERATION_TRANSITIONS: dict[str, set[str]] = {
    "created": {"running", "cancelled"},
    "running": {"completed", "failed", "cancelled"},
    "completed": set(),
    "failed": set(),
    "cancelled": set(),
}


class GenerationCompletionConflict(RuntimeError):
    """Raised when cancellation or another terminal transition wins finalization."""


class GenerationOutputIncomplete(RuntimeError):
    """Raised when incomplete model output cannot be committed as completed."""

    fallback_reason = "partial_output_incomplete"


class GenerationTransactionBoundaryError(RuntimeError):
    """Raised when finalization does not own a clean write boundary."""


def conditional_transition_task(
    db: Session,
    *,
    task_id: int,
    from_statuses: set[str],
    to_status: str,
    values: dict[str, Any] | None = None,
    runtime_guard: GenerationRuntimeGuard | None = None,
) -> bool:
    legal_sources = {
        source
        for source in from_statuses
        if to_status in LEGAL_GENERATION_TRANSITIONS.get(source, set())
    }
    if not legal_sources:
        return False
    predicates = [
        GenerationTask.id == task_id,
        GenerationTask.status.in_(legal_sources),
    ]
    if runtime_guard is not None:
        predicates.extend(
            [
                GenerationTask.worker_owner == runtime_guard.worker_owner,
                GenerationTask.lease_epoch == runtime_guard.lease_epoch,
                GenerationTask.lease_token == runtime_guard.lease_token,
                GenerationTask.lease_expires_at > func.now(),
            ]
        )
    result = db.execute(
        update(GenerationTask)
        .where(*predicates)
        .values(status=to_status, **(values or {}))
        .execution_options(synchronize_session="fetch")
    )
    return bool(result.rowcount == 1)


def finalize_generation_transaction(
    db: Session,
    *,
    task_id: int,
    build_artifacts: Callable[[Session, GenerationTask], Course],
    source_summary: dict[str, Any],
    precommit_audit: (
        Callable[[Connection, GenerationTask, Course], None] | None
    ) = None,
    runtime_guard: GenerationRuntimeGuard | None = None,
) -> Course:
    try:
        if db.new or db.dirty or db.deleted:
            raise GenerationTransactionBoundaryError(
                "generation_final_transaction_requires_a_clean_session"
            )
        connection = db.connection()
        if connection.dialect.name == "sqlite":
            connection.exec_driver_sql("BEGIN IMMEDIATE")
        task = db.get(GenerationTask, task_id)
        if task is not None:
            db.refresh(task)
        if task is None or task.status != "running":
            raise GenerationCompletionConflict("generation_completion_conflict")
        if runtime_guard is not None:
            from app.services.generation_runtime import assert_runtime_guard

            assert_runtime_guard(db, guard=runtime_guard)
        if not bool(source_summary.get("output_complete")):
            raise GenerationOutputIncomplete("partial_output_incomplete")

        course = build_artifacts(db, task)
        db.flush()
        course.generation_task_id = task.id
        task.result_course_id = course.id
        options = dict(task.generation_options or {})
        existing_meta = options.get("_task_meta")
        task_meta = dict(existing_meta) if isinstance(existing_meta, dict) else {}
        task_meta.update(source_summary)
        task_meta["current_stage"] = "completed"
        options["_task_meta"] = task_meta
        task.generation_options = options
        db.flush()

        transitioned = conditional_transition_task(
            db,
            task_id=task.id,
            from_statuses={"running"},
            to_status="completed",
            values={
                "current_stage": "completed",
                "progress": Decimal("100.00"),
                "error_message": None,
                **(
                    {
                        "safe_failure_code": None,
                        "terminal_at": func.now(),
                        "worker_owner": None,
                        "lease_token": None,
                        "lease_expires_at": None,
                    }
                    if runtime_guard is not None
                    else {}
                ),
            },
            runtime_guard=runtime_guard,
        )
        if not transitioned:
            raise GenerationCompletionConflict("generation_completion_conflict")
        db.flush()
        if precommit_audit is not None:
            precommit_audit(connection, task, course)
        if runtime_guard is not None:
            from app.services.generation_runtime import record_terminal_event

            db.refresh(task)
            record_terminal_event(
                db,
                task_id=task.id,
                terminal_status="completed",
                lease_epoch=runtime_guard.lease_epoch,
            )
        db.commit()
        db.refresh(course)
        return course
    except Exception:
        db.rollback()
        raise
