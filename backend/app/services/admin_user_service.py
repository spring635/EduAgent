"""Audited, concurrency-safe administrator updates for user accounts.

This module intentionally owns only the management-side ``status`` and
``role`` changes.  It does not change the user model, credentials, or the
user-side authentication contract.  Successful changes and their audit record
share one transaction; denials are recorded only after the business
transaction has been rolled back.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Select, String, cast, select, update
from sqlalchemy.orm import Session

from app.core.exceptions import AppException
from app.models.user import UserAccount
from app.schemas.admin import AdminUserPatch
from app.services.admin_audit_service import append_admin_audit_log
from app.services.admin_audit_service import hash_user_agent
from app.services.admin_audit_service import mask_ip_address
from app.services.admin_audit_service import summarize_user_agent
from app.services.admin_read_service import get_user_detail


_ACTIVE_ADMIN_ROLE = "admin"
_ACTIVE_USER_STATUS = "active"


def update_user_as_admin(
    db: Session,
    *,
    actor: UserAccount,
    user_id: int,
    patch: AdminUserPatch,
    trace_id: str | None,
    client_ip: str | None,
    user_agent: str | None,
) -> dict[str, Any]:
    """Apply one safe account update with an optimistic ``updated_at`` guard.

    SQLite obtains its documented write boundary using ``BEGIN IMMEDIATE``.
    Databases that support row locking lock the target plus all current active
    administrators in ID order before evaluating the last-admin invariant.
    The conditional ``UPDATE`` remains the final authority so a stale browser
    response can never overwrite a later administrative update.
    """

    actor_id = int(actor.id)
    audit_context = _audit_context(
        trace_id=trace_id,
        client_ip=client_ip,
        user_agent=user_agent,
    )

    try:
        dialect_name = _begin_guarded_write(db)
        target = _locked_target(db, user_id=user_id, dialect_name=dialect_name)
        if target is None:
            db.rollback()
            _record_after_rollback(
                db,
                actor_user_id=actor_id,
                user_id=user_id,
                result="denied",
                safe_error_code="user_not_found",
                audit_context=audit_context,
                previous_role=None,
                previous_status=None,
                next_role=patch.role,
                next_status=patch.status,
            )
            raise _admin_error(404, "user_not_found")

        if target.id == actor_id and patch.status == "disabled":
            db.rollback()
            _record_after_rollback(
                db,
                actor_user_id=actor_id,
                user_id=user_id,
                result="denied",
                safe_error_code="cannot_disable_self",
                audit_context=audit_context,
                previous_role=target.role,
                previous_status=target.status,
                next_role=patch.role or target.role,
                next_status=patch.status,
            )
            raise _admin_error(409, "cannot_disable_self")

        if target.id == actor_id and patch.role == "user":
            db.rollback()
            _record_after_rollback(
                db,
                actor_user_id=actor_id,
                user_id=user_id,
                result="denied",
                safe_error_code="cannot_demote_self",
                audit_context=audit_context,
                previous_role=target.role,
                previous_status=target.status,
                next_role=patch.role,
                next_status=patch.status or target.status,
            )
            raise _admin_error(409, "cannot_demote_self")

        # Keep these before-image values before the Core UPDATE can synchronize
        # the ORM identity map.  They are audit facts, not a re-read of the
        # post-update account.
        previous_role = target.role
        previous_status = target.status
        next_role = patch.role or previous_role
        next_status = patch.status or previous_status
        if _removes_active_admin(target, next_role=next_role, next_status=next_status):
            active_admins = _locked_active_admins(db, dialect_name=dialect_name)
            has_another_active_admin = any(
                active_admin.id != target.id for active_admin in active_admins
            )
            if not has_another_active_admin:
                db.rollback()
                _record_after_rollback(
                    db,
                    actor_user_id=actor_id,
                    user_id=user_id,
                    result="denied",
                    safe_error_code="last_system_admin_protected",
                    audit_context=audit_context,
                    previous_role=previous_role,
                    previous_status=previous_status,
                    next_role=next_role,
                    next_status=next_status,
                )
                raise _admin_error(409, "last_system_admin_protected")

        expected_updated_at = _database_datetime(
            patch.expected_updated_at,
            dialect_name=dialect_name,
        )
        updated_at = _database_datetime(datetime.now(UTC), dialect_name=dialect_name)
        update_values: dict[str, Any] = {"updated_at": updated_at}
        if patch.status is not None:
            update_values["status"] = patch.status
        if patch.role is not None:
            update_values["role"] = patch.role

        updated = db.execute(
            update(UserAccount)
            .where(
                UserAccount.id == target.id,
                _expected_updated_at_condition(
                    expected_updated_at,
                    dialect_name=dialect_name,
                ),
            )
            .values(**update_values)
        )
        if updated.rowcount != 1:
            db.rollback()
            _record_after_rollback(
                db,
                actor_user_id=actor_id,
                user_id=user_id,
                result="denied",
                safe_error_code="user_update_conflict",
                audit_context=audit_context,
                previous_role=previous_role,
                previous_status=previous_status,
                next_role=next_role,
                next_status=next_status,
            )
            raise _admin_error(409, "user_update_conflict")

        append_admin_audit_log(
            db,
            actor_user_id=actor_id,
            actor_role="admin",
            permission="admin.user.manage",
            action="user.update",
            resource_type="user",
            resource_id=str(target.id),
            result="success",
            safe_metadata={
                "changed": True,
                "previous_role": previous_role,
                "next_role": next_role,
                "previous_status": previous_status,
                "next_status": next_status,
            },
            **audit_context,
        )
        db.commit()
    except AppException:
        raise
    except Exception:
        db.rollback()
        raise

    return get_user_detail(db, user_id=user_id)


def _begin_guarded_write(db: Session) -> str:
    """Open a deterministic write boundary before reading mutable state."""

    connection = db.connection()
    dialect_name = connection.dialect.name
    if dialect_name == "sqlite":
        connection.exec_driver_sql("BEGIN IMMEDIATE")
    return dialect_name


def _locked_target(
    db: Session,
    *,
    user_id: int,
    dialect_name: str,
) -> UserAccount | None:
    statement: Select[tuple[UserAccount]] = (
        select(UserAccount)
        .where(UserAccount.id == user_id)
        .execution_options(populate_existing=True)
    )
    if dialect_name != "sqlite":
        statement = statement.with_for_update()
    return db.scalar(statement)


def _locked_active_admins(
    db: Session,
    *,
    dialect_name: str,
) -> list[UserAccount]:
    statement: Select[tuple[UserAccount]] = (
        select(UserAccount)
        .where(
            UserAccount.role == _ACTIVE_ADMIN_ROLE,
            UserAccount.status == _ACTIVE_USER_STATUS,
        )
        .order_by(UserAccount.id.asc())
        .execution_options(populate_existing=True)
    )
    if dialect_name != "sqlite":
        statement = statement.with_for_update()
    return list(db.scalars(statement))


def _removes_active_admin(
    target: UserAccount,
    *,
    next_role: str,
    next_status: str,
) -> bool:
    return (
        target.role == _ACTIVE_ADMIN_ROLE
        and target.status == _ACTIVE_USER_STATUS
        and (next_role != _ACTIVE_ADMIN_ROLE or next_status != _ACTIVE_USER_STATUS)
    )


def _database_datetime(value: datetime, *, dialect_name: str) -> datetime:
    """Match the repository's SQLite-naive and server timezone conventions."""

    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    normalized = value.astimezone(UTC)
    return normalized.replace(tzinfo=None) if dialect_name == "sqlite" else normalized


def _expected_updated_at_condition(
    expected: datetime,
    *,
    dialect_name: str,
) -> Any:
    """Compare SQLite's server-default text timestamps without precision loss.

    SQLite's ``CURRENT_TIMESTAMP`` stores second-precision text such as
    ``2026-07-27 16:07:01``.  SQLAlchemy's normal ``DateTime`` bind renders
    ``.000000`` instead, which would turn every first update into a false
    conflict.  Explicitly comparing the stable storage representation preserves
    the same optimistic token while retaining microseconds for later updates
    written by this service.
    """

    if dialect_name != "sqlite":
        return UserAccount.updated_at == expected
    timestamp_text = expected.strftime(
        "%Y-%m-%d %H:%M:%S"
        if expected.microsecond == 0
        else "%Y-%m-%d %H:%M:%S.%f"
    )
    return cast(UserAccount.updated_at, String) == timestamp_text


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
    user_id: int,
    result: str,
    safe_error_code: str | None,
    audit_context: dict[str, Any],
    previous_role: str | None,
    previous_status: str | None,
    next_role: str | None,
    next_status: str | None,
) -> None:
    """Persist an allow-listed denial after the failed transaction is closed."""

    metadata: dict[str, str | bool] = {"changed": False}
    if previous_role is not None:
        metadata["previous_role"] = previous_role
    if previous_status is not None:
        metadata["previous_status"] = previous_status
    if next_role is not None:
        metadata["next_role"] = next_role
    if next_status is not None:
        metadata["next_status"] = next_status
    if safe_error_code is not None:
        metadata["reason_code"] = safe_error_code

    audit_db = Session(bind=db.get_bind(), future=True)
    try:
        append_admin_audit_log(
            audit_db,
            actor_user_id=actor_user_id,
            actor_role="admin",
            permission="admin.user.manage",
            action="user.update",
            resource_type="user",
            resource_id=str(user_id),
            result=result,
            safe_error_code=safe_error_code,
            safe_metadata=metadata,
            **{**audit_context, "rolled_back": result == "denied"},
        )
        audit_db.commit()
    except Exception:
        audit_db.rollback()
    finally:
        audit_db.close()


def _admin_error(status_code: int, error_code: str) -> AppException:
    return AppException(
        code=status_code,
        message=error_code,
        error={"error_code": error_code},
    )
