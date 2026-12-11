"""Audited administrator actions for the existing generation-task state machine."""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.core.exceptions import AppException
from app.models.generation import GenerationTask
from app.models.user import UserAccount
from app.services.admin_audit_service import append_admin_audit_log
from app.services.admin_audit_service import hash_user_agent
from app.services.admin_audit_service import mask_ip_address
from app.services.admin_audit_service import summarize_user_agent
from app.services.generation_artifact_service import conditional_transition_task


_CANCELLABLE_STATUSES = frozenset({"created", "running"})
_TERMINAL_CONFLICT_STATUSES = frozenset({"completed", "failed"})


def cancel_generation_task_as_admin(
    db: Session,
    *,
    actor: UserAccount,
    task_id: int,
    trace_id: str | None,
    client_ip: str | None,
    user_agent: str | None,
) -> dict[str, Any]:
    """Cancel with the canonical conditional update and same-transaction audit.

    This deliberately does not call the user-side wrapper because that wrapper
    commits before an administrator audit event can join the transaction.
    """

    audit_context = _audit_context(
        trace_id=trace_id,
        client_ip=client_ip,
        user_agent=user_agent,
    )
    actor_id = int(actor.id)
    task = db.get(GenerationTask, task_id)
    if task is None:
        db.rollback()
        _record_after_rollback(
            db,
            actor_user_id=actor_id,
            task_id=task_id,
            result="denied",
            safe_error_code="generation_task_not_found",
            audit_context=audit_context,
            changed=False,
        )
        raise AppException(
            code=404,
            message="generation_task_not_found",
            error={"error_code": "generation_task_not_found"},
        )

    transitioned = conditional_transition_task(
        db,
        task_id=task.id,
        from_statuses=set(_CANCELLABLE_STATUSES),
        to_status="cancelled",
        values={"error_message": "cancelled_by_admin"},
    )
    if transitioned:
        try:
            append_admin_audit_log(
                db,
                actor_user_id=actor_id,
                actor_role="admin",
                permission="admin.generation_task.cancel",
                action="generation_task.cancel",
                resource_type="generation_task",
                resource_id=str(task.id),
                result="success",
                safe_metadata={
                    "changed": True,
                    "reason_code": "cancelled_by_admin",
                },
                **audit_context,
            )
            db.commit()
        except Exception:
            db.rollback()
            raise
        return {"task_id": task.id, "status": "cancelled", "changed": True}

    db.rollback()
    fresh_task = db.get(GenerationTask, task_id)
    if fresh_task is not None and fresh_task.status == "cancelled":
        db.rollback()
        _record_after_rollback(
            db,
            actor_user_id=actor_id,
            task_id=task_id,
            result="noop",
            safe_error_code=None,
            audit_context=audit_context,
            changed=False,
        )
        return {"task_id": task_id, "status": "cancelled", "changed": False}

    status = fresh_task.status if fresh_task is not None else None
    db.rollback()
    error_code = (
        "generation_task_not_cancellable"
        if status in _TERMINAL_CONFLICT_STATUSES
        else "generation_task_state_conflict"
    )
    _record_after_rollback(
        db,
        actor_user_id=actor_id,
        task_id=task_id,
        result="denied",
        safe_error_code=error_code,
        audit_context=audit_context,
        changed=False,
    )
    raise AppException(
        code=409,
        message=error_code,
        error={"error_code": error_code},
    )


def _audit_context(
    *,
    trace_id: str | None,
    client_ip: str | None,
    user_agent: str | None,
) -> dict[str, Any]:
    return {
        "trace_id": trace_id,
        "masked_ip": mask_ip_address(client_ip),
        "user_agent_summary": summarize_user_agent(user_agent),
        "user_agent_sha256": hash_user_agent(user_agent),
        "provider_called": False,
        "logical_request_count": 0,
        "physical_request_count": 0,
        "cost_cny": 0,
        "rolled_back": False,
    }


def _record_after_rollback(
    db: Session,
    *,
    actor_user_id: int,
    task_id: int,
    result: str,
    safe_error_code: str | None,
    audit_context: dict[str, Any],
    changed: bool,
) -> None:
    """Record a denied/no-op action after its business transaction is closed."""

    audit_db = Session(bind=db.get_bind(), future=True)
    try:
        append_admin_audit_log(
            audit_db,
            actor_user_id=actor_user_id,
            actor_role="admin",
            permission="admin.generation_task.cancel",
            action="generation_task.cancel",
            resource_type="generation_task",
            resource_id=str(task_id),
            result=result,
            safe_error_code=safe_error_code,
            safe_metadata={
                "changed": changed,
                "reason_code": safe_error_code or "already_cancelled",
            },
            **{**audit_context, "rolled_back": result == "denied"},
        )
        audit_db.commit()
    except Exception:
        audit_db.rollback()
    finally:
        audit_db.close()
