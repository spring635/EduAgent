"""Controlled Course→Knowledge/index binding authority for Stage 14C.

``CourseKnowledgeBinding`` is not a free-form configuration record.  A row is
usable only while it names the exact currently active content release and the
same validated, active index.  This service is shared by the admin write path
and STORM's read path so a revoked release or moved index pointer fails closed
instead of becoming a stale retrieval authority.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.core.exceptions import AppException
from app.models.content_release import ContentRelease, ContentReleasePointer
from app.models.course import Course
from app.models.knowledge import IndexVersion, KnowledgeIndexPointer
from app.models.storm import CourseKnowledgeBinding
from app.services.content_release_service import _assert_release_lineage
from app.services.formal_knowledge_authority import (
    assert_formal_knowledge_release_authority,
)


_BINDABLE_SCOPES = ("test", "demo", "formal")


@dataclass(frozen=True)
class CourseKnowledgeAuthority:
    """Server-derived evidence used for one safe binding write."""

    index: IndexVersion
    release: ContentRelease


@dataclass(frozen=True)
class CourseKnowledgeBindingResult:
    binding: CourseKnowledgeBinding
    authority: CourseKnowledgeAuthority
    action: str


def _raise(*, code: int, error_code: str, message: str, **error: Any) -> None:
    raise AppException(
        code=code,
        message=message,
        error={"error_code": error_code, **error},
    )


def _validate_scope(data_scope: str) -> str:
    if data_scope not in _BINDABLE_SCOPES:
        _raise(
            code=422,
            error_code="course_knowledge_binding_scope_unsupported",
            message="course knowledge bindings are currently limited to test/demo",
            supported=list(_BINDABLE_SCOPES),
        )
    return data_scope


def _normalise_required(value: str, *, name: str, max_length: int) -> str:
    normalized = (value or "").strip()
    if not normalized:
        _raise(
            code=422,
            error_code=f"course_knowledge_binding_{name}_missing",
            message=f"{name} is required",
        )
    if len(normalized) > max_length:
        _raise(
            code=422,
            error_code=f"course_knowledge_binding_{name}_invalid",
            message=f"{name} is too long",
        )
    return normalized


def _active_release(
    db: Session,
    *,
    knowledge_base_id: str,
    data_scope: str,
) -> ContentRelease:
    pointer = db.scalar(
        select(ContentReleasePointer).where(
            ContentReleasePointer.knowledge_base_id == knowledge_base_id,
            ContentReleasePointer.data_scope == data_scope,
        )
    )
    if pointer is None or pointer.active_release_id is None:
        _raise(
            code=409,
            error_code="course_knowledge_binding_active_release_missing",
            message="course binding requires an active content release",
        )
    release = db.get(ContentRelease, pointer.active_release_id)
    if (
        release is None
        or release.status != "published"
        or release.knowledge_base_id != knowledge_base_id
        or release.data_scope != data_scope
    ):
        _raise(
            code=409,
            error_code="course_knowledge_binding_active_release_invalid",
            message="active content release does not match the requested scope",
        )
    return release


def assert_course_knowledge_authority(
    db: Session,
    *,
    knowledge_base_id: str,
    knowledge_base_version: str,
    index_version_id: int,
    data_scope: str,
) -> CourseKnowledgeAuthority:
    """Verify the concrete release/index lineage; never trust a bare id/string."""

    _validate_scope(data_scope)
    knowledge_base_id = _normalise_required(
        knowledge_base_id, name="knowledge_base_id", max_length=128
    )
    knowledge_base_version = _normalise_required(
        knowledge_base_version, name="knowledge_base_version", max_length=255
    )
    if isinstance(index_version_id, bool) or not isinstance(index_version_id, int) or index_version_id < 1:
        _raise(
            code=422,
            error_code="course_knowledge_binding_index_version_invalid",
            message="index_version_id must be a positive integer",
        )

    index = db.get(IndexVersion, index_version_id)
    if index is None:
        _raise(
            code=404,
            error_code="course_knowledge_binding_index_not_found",
            message="index version not found",
        )
    if index.knowledge_base_id != knowledge_base_id or index.data_scope != data_scope:
        _raise(
            code=409,
            error_code="course_knowledge_binding_index_scope_mismatch",
            message="index version does not match the requested knowledge base/scope",
        )
    if index.status != "validated" or not index.signature_complete:
        _raise(
            code=409,
            error_code="course_knowledge_binding_index_not_validated",
            message="course binding requires a validated complete index",
            status=index.status,
        )
    index_pointer = db.scalar(
        select(KnowledgeIndexPointer).where(
            KnowledgeIndexPointer.index_key == index.index_key,
            KnowledgeIndexPointer.knowledge_base_id == knowledge_base_id,
            KnowledgeIndexPointer.data_scope == data_scope,
        )
    )
    if index_pointer is None or index_pointer.active_index_version_id != index.id:
        _raise(
            code=409,
            error_code="course_knowledge_binding_index_not_active",
            message="course binding requires the current active index",
        )

    release = _active_release(
        db,
        knowledge_base_id=knowledge_base_id,
        data_scope=data_scope,
    )
    if (
        release.knowledge_base_version != knowledge_base_version
        or release.index_version_id != index.id
    ):
        _raise(
            code=409,
            error_code="course_knowledge_binding_release_mismatch",
            message="requested knowledge version/index is not the active released authority",
        )

    # A pointer/release is necessary but not sufficient: re-check the active
    # document revisions, verified canonical chunks and materialized index so
    # lifecycle drift after publication cannot be rebound as truth.
    try:
        _assert_release_lineage(
            db,
            knowledge_base_id=knowledge_base_id,
            data_scope=data_scope,
            knowledge_base_version=knowledge_base_version,
            index_version_id=index.id,
        )
    except AppException as exc:
        _raise(
            code=409,
            error_code="course_knowledge_binding_release_lineage_invalid",
            message="active release lineage is no longer valid for course binding",
            cause=(exc.error or {}).get("error_code", "release_lineage_invalid"),
        )
    if data_scope == "formal":
        # Binding does not accept a new caller-supplied receipt.  It rechecks
        # the immutable active release receipt so a stale or forged binding
        # cannot acquire formal retrieval authority.
        assert_formal_knowledge_release_authority(
            db,
            receipt=release.formal_gate_refs,
            knowledge_base_id=knowledge_base_id,
            knowledge_base_version=knowledge_base_version,
            index_version_id=index.id,
        )
    return CourseKnowledgeAuthority(index=index, release=release)


def _active_binding_rows(
    db: Session, *, course_id: int, data_scope: str
) -> list[CourseKnowledgeBinding]:
    return list(
        db.scalars(
            select(CourseKnowledgeBinding)
            .where(
                CourseKnowledgeBinding.course_id == course_id,
                CourseKnowledgeBinding.data_scope == data_scope,
                CourseKnowledgeBinding.status == "active",
            )
            .order_by(CourseKnowledgeBinding.binding_version.desc())
        )
    )


def _binding_revision(
    db: Session, *, course_id: int, data_scope: str
) -> int:
    return int(
        db.scalar(
            select(func.max(CourseKnowledgeBinding.binding_version)).where(
                CourseKnowledgeBinding.course_id == course_id,
                CourseKnowledgeBinding.data_scope == data_scope,
            )
        )
        or 0
    )


def binding_status(
    db: Session, *, course_id: int, data_scope: str
) -> dict[str, Any]:
    """Read the explicit CAS revision and persisted active row for admin UI."""

    _validate_scope(data_scope)
    if db.get(Course, course_id) is None:
        _raise(
            code=404,
            error_code="course_knowledge_binding_course_not_found",
            message="course not found",
        )
    active_rows = _active_binding_rows(
        db, course_id=course_id, data_scope=data_scope
    )
    if len(active_rows) > 1:
        _raise(
            code=409,
            error_code="course_knowledge_binding_active_invariant_broken",
            message="multiple active course knowledge bindings found",
        )
    active = active_rows[0] if active_rows else None
    authority_valid = False
    if active is not None:
        try:
            assert_course_knowledge_authority(
                db,
                knowledge_base_id=active.knowledge_base_id,
                knowledge_base_version=active.knowledge_base_version,
                index_version_id=active.index_version_id,
                data_scope=active.data_scope,
            )
            authority_valid = True
        except AppException:
            # Status is an admin repair view.  Preserve the append-only row,
            # but never describe it as currently usable retrieval authority.
            authority_valid = False
    return {
        "course_id": course_id,
        "data_scope": data_scope,
        "binding_revision": _binding_revision(
            db, course_id=course_id, data_scope=data_scope
        ),
        "active_binding": binding_projection(active) if active is not None else None,
        "authority_valid": authority_valid,
    }


def bind_course_knowledge(
    db: Session,
    *,
    actor_user_id: int,
    course_id: int,
    knowledge_base_id: str,
    knowledge_base_version: str,
    index_version_id: int,
    data_scope: str,
    expected_revision: int,
) -> CourseKnowledgeBindingResult:
    """Atomically replace a course/scope binding with an append-only revision."""

    _validate_scope(data_scope)
    if isinstance(course_id, bool) or not isinstance(course_id, int) or course_id < 1:
        _raise(
            code=422,
            error_code="course_knowledge_binding_course_invalid",
            message="course_id must be a positive integer",
        )
    if isinstance(actor_user_id, bool) or not isinstance(actor_user_id, int) or actor_user_id < 1:
        _raise(
            code=422,
            error_code="course_knowledge_binding_actor_invalid",
            message="actor user id must be a positive integer",
        )
    if isinstance(expected_revision, bool) or not isinstance(expected_revision, int) or expected_revision < 0:
        _raise(
            code=422,
            error_code="course_knowledge_binding_expected_revision_invalid",
            message="expected_revision must be a non-negative integer",
        )
    if db.get(Course, course_id) is None:
        _raise(
            code=404,
            error_code="course_knowledge_binding_course_not_found",
            message="course not found",
        )

    authority = assert_course_knowledge_authority(
        db,
        knowledge_base_id=knowledge_base_id,
        knowledge_base_version=knowledge_base_version,
        index_version_id=index_version_id,
        data_scope=data_scope,
    )

    active_rows = _active_binding_rows(
        db, course_id=course_id, data_scope=data_scope
    )
    if len(active_rows) > 1:
        _raise(
            code=409,
            error_code="course_knowledge_binding_active_invariant_broken",
            message="multiple active course knowledge bindings found",
        )
    active = active_rows[0] if active_rows else None
    current_revision = _binding_revision(
        db, course_id=course_id, data_scope=data_scope
    )
    if active is not None and active.binding_version != current_revision:
        _raise(
            code=409,
            error_code="course_knowledge_binding_active_invariant_broken",
            message="active course knowledge binding is not the latest revision",
        )
    if current_revision != expected_revision:
        _raise(
            code=409,
            error_code="course_knowledge_binding_revision_conflict",
            message="the course knowledge binding revision changed",
        )

    now = datetime.now(UTC)
    created = CourseKnowledgeBinding(
        course_id=course_id,
        data_scope=data_scope,
        knowledge_base_id=authority.index.knowledge_base_id,
        knowledge_base_version=knowledge_base_version.strip(),
        index_version_id=authority.index.id,
        binding_version=current_revision + 1,
        status="active",
        bound_by_user_id=actor_user_id,
    )
    try:
        # The status change and new active row are one transaction.  The
        # conditional update plus unique active/version constraints makes a
        # racing request fail rather than silently replacing the winner.
        with db.begin_nested():
            if active is not None:
                retired = db.execute(
                    update(CourseKnowledgeBinding)
                    .where(
                        CourseKnowledgeBinding.id == active.id,
                        CourseKnowledgeBinding.status == "active",
                        CourseKnowledgeBinding.binding_version == expected_revision,
                    )
                    .values(status="retired", retired_at=now)
                )
                if retired.rowcount != 1:
                    _raise(
                        code=409,
                        error_code="course_knowledge_binding_revision_conflict",
                        message="the course knowledge binding revision changed",
                    )
            db.add(created)
            db.flush()
    except IntegrityError as exc:
        _raise(
            code=409,
            error_code="course_knowledge_binding_revision_conflict",
            message="the course knowledge binding revision changed",
        )
    except OperationalError as exc:
        if "locked" in str(exc).lower():
            _raise(
                code=409,
                error_code="course_knowledge_binding_revision_conflict",
                message="the course knowledge binding revision changed",
            )
        raise

    return CourseKnowledgeBindingResult(
        binding=created,
        authority=authority,
        action="replaced" if active is not None else "created",
    )


def resolve_active_course_knowledge_binding(
    db: Session, *, course_id: int, data_scope: str
) -> CourseKnowledgeBinding | None:
    """Return only a currently usable course binding for STORM reads.

    Read paths deliberately return ``None`` instead of surfacing authority
    internals to learners; STORM converts that into ``knowledge_insufficient``.
    """

    if data_scope not in _BINDABLE_SCOPES:
        return None
    active_rows = _active_binding_rows(
        db, course_id=course_id, data_scope=data_scope
    )
    if len(active_rows) != 1:
        return None
    binding = active_rows[0]
    try:
        assert_course_knowledge_authority(
            db,
            knowledge_base_id=binding.knowledge_base_id,
            knowledge_base_version=binding.knowledge_base_version,
            index_version_id=binding.index_version_id,
            data_scope=binding.data_scope,
        )
    except AppException:
        return None
    return binding


def binding_projection(binding: CourseKnowledgeBinding) -> dict[str, Any]:
    """Serialize only persisted/server-derived binding facts."""

    return {
        "id": binding.id,
        "course_id": binding.course_id,
        "data_scope": binding.data_scope,
        "knowledge_base_id": binding.knowledge_base_id,
        "knowledge_base_version": binding.knowledge_base_version,
        "index_version_id": binding.index_version_id,
        "binding_version": binding.binding_version,
        "status": binding.status,
        "bound_by_user_id": binding.bound_by_user_id,
        "bound_at": binding.bound_at.isoformat() if binding.bound_at else None,
        "retired_at": binding.retired_at.isoformat() if binding.retired_at else None,
    }


def binding_result_projection(result: CourseKnowledgeBindingResult) -> dict[str, Any]:
    """Attach the non-persisted, server-verified authority receipt."""

    payload = binding_projection(result.binding)
    payload["action"] = result.action
    payload["authority"] = {
        "index": {
            "id": result.authority.index.id,
            "index_key": result.authority.index.index_key,
            "knowledge_base_id": result.authority.index.knowledge_base_id,
            "data_scope": result.authority.index.data_scope,
            "status": result.authority.index.status,
            "signature_complete": result.authority.index.signature_complete,
        },
        "content_release": {
            "id": result.authority.release.id,
            "release_revision": result.authority.release.release_revision,
            "knowledge_base_id": result.authority.release.knowledge_base_id,
            "knowledge_base_version": result.authority.release.knowledge_base_version,
            "data_scope": result.authority.release.data_scope,
            "index_version_id": result.authority.release.index_version_id,
            "is_active": True,
        },
    }
    return payload
