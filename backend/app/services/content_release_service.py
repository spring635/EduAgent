"""Fail-closed, append-only content-release service.

The release gate deliberately checks the same concrete lifecycle rows that
serve retrieval: active document revisions, canonical chunks and the active,
validated index pointer.  A semver-looking string is therefore never enough
to claim that a knowledge-base version was released.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Mapping

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.orm import Session

from app.core.exceptions import AppException
from app.models.content_release import ContentRelease, ContentReleasePointer
from app.models.knowledge import (
    CanonicalChunk,
    DocumentVersion,
    IndexDocumentVersion,
    IndexVersion,
    KnowledgeDocument,
    KnowledgeIndexPointer,
)
from app.services.formal_knowledge_authority import (
    assert_formal_knowledge_release_authority,
)


_RELEASE_WRITABLE_SCOPES = ("test", "demo", "formal")


def _release_projection(
    release: ContentRelease,
    *,
    pointer: ContentReleasePointer | None,
) -> dict[str, Any]:
    return {
        "id": release.id,
        "release_key": release.release_key,
        "contract_version": release.contract_version,
        "knowledge_base_id": release.knowledge_base_id,
        "knowledge_base_version": release.knowledge_base_version,
        "release_revision": release.release_revision,
        "index_version_id": release.index_version_id,
        "data_scope": release.data_scope,
        # ``status`` is immutable release-history metadata.  Current
        # availability is represented only by ``is_active`` below.
        "status": release.status,
        "is_active": bool(pointer and pointer.active_release_id == release.id),
        "pointer_revision": pointer.revision if pointer is not None else 0,
        "published_by": release.published_by,
        "published_at": release.published_at.isoformat() if release.published_at else None,
        "revoked_by": release.revoked_by,
        "revoked_at": release.revoked_at.isoformat() if release.revoked_at else None,
        "revoke_reason_code": release.revoke_reason_code,
        "execution_mode": release.execution_mode,
        "provider_role": release.provider_role,
        "formal_gate_refs": release.formal_gate_refs,
        "note": release.note,
    }


def _release_key(knowledge_base_id: str, data_scope: str, attempt: int = 0) -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%f")
    suffix = f"-{attempt}" if attempt else ""
    return f"rel-{knowledge_base_id}-{data_scope}-{stamp}{suffix}"


def _raise(
    *,
    code: int,
    error_code: str,
    message: str,
    **error: Any,
) -> None:
    raise AppException(
        code=code,
        message=message,
        error={"error_code": error_code, **error},
    )


def _validate_release_request(
    *,
    knowledge_base_id: str,
    data_scope: str,
    knowledge_base_version: str,
    index_version_id: int | None,
    expected_revision: int,
) -> tuple[str, str]:
    kb = (knowledge_base_id or "").strip()
    if not kb:
        _raise(
            code=422,
            error_code="knowledge_base_id_missing",
            message="knowledge_base_id required",
        )
    if data_scope not in _RELEASE_WRITABLE_SCOPES:
        _raise(
            code=422,
            error_code="unsupported_data_scope",
            message="unsupported data_scope",
            supported=list(_RELEASE_WRITABLE_SCOPES),
        )
    version = (knowledge_base_version or "").strip()
    if not version:
        _raise(
            code=422,
            error_code="knowledge_base_version_missing",
            message="knowledge_base_version required",
        )
    if len(version) > 255:
        _raise(
            code=422,
            error_code="knowledge_base_version_invalid",
            message="knowledge_base_version is too long",
        )
    if index_version_id is None:
        _raise(
            code=422,
            error_code="release_index_version_required",
            message="an active index_version_id is required for a release",
        )
    if expected_revision < 0:
        _raise(
            code=422,
            error_code="content_release_expected_revision_invalid",
            message="expected_revision must be non-negative",
        )
    return kb, version


def _active_document_versions(
    db: Session,
    *,
    knowledge_base_id: str,
    data_scope: str,
    knowledge_base_version: str,
) -> list[DocumentVersion]:
    """Return the current parsed revision of every active document, or fail.

    ``DocumentVersion.parse_metadata`` is where the lifecycle persists the
    knowledge-base version used when a source snapshot was registered.  The
    canonical chunks are checked separately below, so an arbitrary request
    string cannot claim a different version of the same document revision.
    """

    documents = list(
        db.scalars(
            select(KnowledgeDocument)
            .where(
                KnowledgeDocument.knowledge_base_id == knowledge_base_id,
                KnowledgeDocument.data_scope == data_scope,
                KnowledgeDocument.status == "active",
            )
            .order_by(KnowledgeDocument.id)
        )
    )
    if not documents:
        _raise(
            code=409,
            error_code="release_active_document_missing",
            message="release requires at least one active document",
        )

    versions: list[DocumentVersion] = []
    for document in documents:
        latest = db.scalar(
            select(DocumentVersion)
            .where(
                DocumentVersion.document_id == document.id,
                DocumentVersion.knowledge_base_id == knowledge_base_id,
                DocumentVersion.data_scope == data_scope,
            )
            .order_by(DocumentVersion.id.desc())
            .limit(1)
        )
        if latest is None:
            _raise(
                code=409,
                error_code="release_document_revision_missing",
                message="active document has no document revision",
                document_id=document.id,
            )
        if latest.parse_status != "parsed":
            _raise(
                code=409,
                error_code="release_document_revision_not_parsed",
                message="active document revision is not parsed",
                document_id=document.id,
                document_version_id=latest.id,
            )
        metadata = latest.parse_metadata
        stored_version = (
            metadata.get("knowledge_base_version")
            if isinstance(metadata, Mapping)
            else None
        )
        if stored_version != knowledge_base_version:
            _raise(
                code=409,
                error_code="release_document_revision_version_mismatch",
                message="active document revision does not match release version",
                document_id=document.id,
                document_version_id=latest.id,
                expected_knowledge_base_version=knowledge_base_version,
                actual_knowledge_base_version=stored_version,
            )
        versions.append(latest)
    return versions


def _assert_release_lineage(
    db: Session,
    *,
    knowledge_base_id: str,
    data_scope: str,
    knowledge_base_version: str,
    index_version_id: int,
) -> None:
    """Require exact active-doc → chunks → active-index lineage."""

    document_versions = _active_document_versions(
        db,
        knowledge_base_id=knowledge_base_id,
        data_scope=data_scope,
        knowledge_base_version=knowledge_base_version,
    )
    document_version_ids = {row.id for row in document_versions}

    chunks = list(
        db.scalars(
            select(CanonicalChunk).where(
                CanonicalChunk.knowledge_base_id == knowledge_base_id,
                CanonicalChunk.data_scope == data_scope,
                CanonicalChunk.knowledge_base_version == knowledge_base_version,
            )
        )
    )
    if not chunks:
        _raise(
            code=409,
            error_code="release_canonical_chunks_missing",
            message="release requires non-zero canonical chunks",
        )
    if any(chunk.verification_status != "verified" for chunk in chunks):
        _raise(
            code=409,
            error_code="release_canonical_chunk_unverified",
            message="release canonical chunks must be verified",
        )
    chunk_document_version_ids = {chunk.document_version_id for chunk in chunks}
    if chunk_document_version_ids != document_version_ids:
        _raise(
            code=409,
            error_code="release_canonical_chunk_revision_mismatch",
            message="canonical chunks do not exactly match active document revisions",
        )

    index = db.get(IndexVersion, index_version_id)
    if index is None:
        _raise(
            code=404,
            error_code="index_version_not_found",
            message="index version not found",
        )
    if index.knowledge_base_id != knowledge_base_id or index.data_scope != data_scope:
        _raise(
            code=409,
            error_code="index_version_scope_mismatch",
            message="index version does not belong to this knowledge base",
        )
    if index.status != "validated" or not index.signature_complete:
        _raise(
            code=409,
            error_code="release_index_not_validated",
            message="release requires a successful validated index",
            status=index.status,
        )
    index_pointer = db.scalar(
        select(KnowledgeIndexPointer).where(
            KnowledgeIndexPointer.knowledge_base_id == knowledge_base_id,
            KnowledgeIndexPointer.data_scope == data_scope,
            KnowledgeIndexPointer.index_key == index.index_key,
        )
    )
    if index_pointer is None or index_pointer.active_index_version_id != index.id:
        _raise(
            code=409,
            error_code="release_index_not_active",
            message="release requires the currently active index",
        )
    indexed_document_version_ids = set(
        db.scalars(
            select(IndexDocumentVersion.document_version_id).where(
                IndexDocumentVersion.index_version_id == index.id,
                IndexDocumentVersion.knowledge_base_id == knowledge_base_id,
                IndexDocumentVersion.data_scope == data_scope,
            )
        )
    )
    if indexed_document_version_ids != document_version_ids:
        _raise(
            code=409,
            error_code="release_index_document_revision_mismatch",
            message="active index does not exactly match active document revisions",
        )

    if data_scope == "formal":
        # A formal KB may use only the server's reviewed-document / keyword
        # baseline here.  Formal acceptance itself is established separately
        # by the sealed receipt checked before the pointer is advanced.
        if any(
            version.execution_mode != "human_authored"
            or version.provider_role != "parser"
            for version in document_versions
        ):
            _raise(
                code=409,
                error_code="formal_release_document_provenance_invalid",
                message="formal release requires reviewed human-authored document revisions",
            )
        if index.execution_mode != "offline_rule" or index.provider_role != "none":
            _raise(
                code=409,
                error_code="formal_release_index_provenance_invalid",
                message="formal release requires the server keyword index baseline",
            )


def _get_pointer(
    db: Session,
    *,
    knowledge_base_id: str,
    data_scope: str,
) -> ContentReleasePointer | None:
    return db.scalar(
        select(ContentReleasePointer).where(
            ContentReleasePointer.knowledge_base_id == knowledge_base_id,
            ContentReleasePointer.data_scope == data_scope,
        )
    )


def _pointer_or_conflict(
    db: Session,
    *,
    knowledge_base_id: str,
    data_scope: str,
    expected_revision: int,
) -> ContentReleasePointer:
    pointer = _get_pointer(
        db,
        knowledge_base_id=knowledge_base_id,
        data_scope=data_scope,
    )
    if pointer is None:
        if expected_revision != 0:
            _raise(
                code=409,
                error_code="content_release_pointer_revision_conflict",
                message="the content release pointer revision changed",
            )
        # A savepoint keeps an insert race from poisoning the caller-owned
        # transaction.  Re-read below and apply the normal CAS check.
        try:
            with db.begin_nested():
                db.add(
                    ContentReleasePointer(
                        knowledge_base_id=knowledge_base_id,
                        data_scope=data_scope,
                        active_release_id=None,
                        revision=0,
                    )
                )
                db.flush()
        except IntegrityError:
            pass
        except OperationalError as exc:
            if "locked" in str(exc).lower():
                _raise(
                    code=409,
                    error_code="content_release_pointer_revision_conflict",
                    message="the content release pointer revision changed",
                )
            raise
        pointer = _get_pointer(
            db,
            knowledge_base_id=knowledge_base_id,
            data_scope=data_scope,
        )
    if pointer is None or pointer.revision != expected_revision:
        _raise(
            code=409,
            error_code="content_release_pointer_revision_conflict",
            message="the content release pointer revision changed",
        )
    return pointer


def _advance_pointer(
    db: Session,
    *,
    pointer: ContentReleasePointer,
    expected_revision: int,
    active_release_id: int | None,
) -> int:
    """CAS update the only mutable release authority."""

    try:
        result = db.execute(
            update(ContentReleasePointer)
            .where(
                ContentReleasePointer.id == pointer.id,
                ContentReleasePointer.revision == expected_revision,
            )
            .values(
                active_release_id=active_release_id,
                revision=expected_revision + 1,
            )
        )
    except OperationalError as exc:
        if "locked" in str(exc).lower():
            _raise(
                code=409,
                error_code="content_release_pointer_revision_conflict",
                message="the content release pointer revision changed",
            )
        raise
    if result.rowcount != 1:
        _raise(
            code=409,
            error_code="content_release_pointer_revision_conflict",
            message="the content release pointer revision changed",
        )
    return expected_revision + 1


def release_pointer_status(
    db: Session,
    *,
    knowledge_base_id: str,
    data_scope: str,
) -> dict[str, Any]:
    """Read the public CAS token without granting an implicit write fallback."""

    kb = (knowledge_base_id or "").strip()
    if not kb:
        _raise(
            code=422,
            error_code="knowledge_base_id_missing",
            message="knowledge_base_id required",
        )
    if data_scope not in _RELEASE_WRITABLE_SCOPES:
        _raise(
            code=422,
            error_code="unsupported_data_scope",
            message="unsupported data_scope",
            supported=list(_RELEASE_WRITABLE_SCOPES),
        )
    pointer = _get_pointer(
        db,
        knowledge_base_id=kb,
        data_scope=data_scope,
    )
    return {
        "knowledge_base_id": kb,
        "data_scope": data_scope,
        "active_release_id": pointer.active_release_id if pointer else None,
        "pointer_revision": pointer.revision if pointer else 0,
    }


def publish_release(
    db: Session,
    *,
    actor_user_id: int,
    knowledge_base_id: str,
    data_scope: str,
    index_version_id: int | None,
    knowledge_base_version: str,
    expected_revision: int,
    execution_mode: str = "offline_rule",
    provider_role: str = "none",
    formal_gate_refs: Mapping[str, Any] | None = None,
    note: str | None = None,
) -> dict[str, Any]:
    """Append one immutable release revision and CAS-move its active pointer."""

    kb, version = _validate_release_request(
        knowledge_base_id=knowledge_base_id,
        data_scope=data_scope,
        knowledge_base_version=knowledge_base_version,
        index_version_id=index_version_id,
        expected_revision=expected_revision,
    )
    assert index_version_id is not None  # narrowed by _validate_release_request
    _assert_release_lineage(
        db,
        knowledge_base_id=kb,
        data_scope=data_scope,
        knowledge_base_version=version,
        index_version_id=index_version_id,
    )
    if data_scope == "formal":
        if execution_mode not in {"human_authored", "offline_rule"} or provider_role != "none":
            _raise(
                code=422,
                error_code="formal_release_execution_truth_invalid",
                message="formal knowledge releases use server-owned human/index provenance",
            )
        assert_formal_knowledge_release_authority(
            db,
            receipt=formal_gate_refs,
            knowledge_base_id=kb,
            knowledge_base_version=version,
            index_version_id=index_version_id,
        )
    pointer = _pointer_or_conflict(
        db,
        knowledge_base_id=kb,
        data_scope=data_scope,
        expected_revision=expected_revision,
    )

    # Reserve the next revision first.  The conditional update makes two
    # simultaneous writers with the same CAS token mutually exclusive.
    next_revision = _advance_pointer(
        db,
        pointer=pointer,
        expected_revision=expected_revision,
        active_release_id=None,
    )

    attempt = 0
    while True:
        key = _release_key(kb, data_scope, attempt)
        exists = db.scalar(
            select(ContentRelease.id).where(ContentRelease.release_key == key)
        )
        if exists is None:
            break
        attempt += 1

    release = ContentRelease(
        release_key=key,
        knowledge_base_id=kb,
        knowledge_base_version=version,
        release_revision=next_revision,
        index_version_id=index_version_id,
        data_scope=data_scope,
        status="published",
        published_by=actor_user_id,
        published_at=datetime.now(UTC),
        execution_mode=execution_mode,
        provider_role=provider_role,
        formal_gate_refs=dict(formal_gate_refs) if formal_gate_refs else None,
        note=note,
    )
    db.add(release)
    db.flush()
    # The reservation used NULL only inside this transaction.  No historical
    # release row is revoked or otherwise rewritten when a new release wins.
    result = db.execute(
        update(ContentReleasePointer)
        .where(
            ContentReleasePointer.id == pointer.id,
            ContentReleasePointer.revision == next_revision,
        )
        .values(active_release_id=release.id)
    )
    if result.rowcount != 1:
        _raise(
            code=409,
            error_code="content_release_pointer_revision_conflict",
            message="the content release pointer revision changed",
        )
    db.flush()
    db.refresh(pointer)
    return _release_projection(release, pointer=pointer)


def revoke_release(
    db: Session,
    *,
    actor_user_id: int,
    release_id: int,
    expected_revision: int,
    reason_code: str = "admin_revoke",
) -> dict[str, Any]:
    """CAS-clear an active pointer without modifying the release revision."""

    del actor_user_id, reason_code  # Both are persisted in the caller's audit log.
    if expected_revision < 0:
        _raise(
            code=422,
            error_code="content_release_expected_revision_invalid",
            message="expected_revision must be non-negative",
        )
    release = db.get(ContentRelease, release_id)
    if release is None:
        _raise(
            code=404,
            error_code="release_not_found",
            message="release not found",
        )
    pointer = _pointer_or_conflict(
        db,
        knowledge_base_id=release.knowledge_base_id,
        data_scope=release.data_scope,
        expected_revision=expected_revision,
    )
    if pointer.active_release_id != release.id:
        _raise(
            code=409,
            error_code="release_not_active",
            message="only the active release can be revoked",
        )
    _advance_pointer(
        db,
        pointer=pointer,
        expected_revision=expected_revision,
        active_release_id=None,
    )
    db.flush()
    db.refresh(pointer)
    return _release_projection(release, pointer=pointer)


def list_releases(
    db: Session,
    *,
    page: int = 1,
    page_size: int = 20,
    knowledge_base_id: str | None = None,
    data_scope: str | None = None,
    status: str | None = None,
) -> dict[str, Any]:
    """Read release history with current-pointer truth kept explicit."""

    filters = []
    if knowledge_base_id:
        filters.append(ContentRelease.knowledge_base_id == knowledge_base_id)
    if data_scope:
        filters.append(ContentRelease.data_scope == data_scope)
    if status:
        filters.append(ContentRelease.status == status)
    stmt = select(ContentRelease).where(*filters)
    total = int(
        db.scalar(
            select(func.count()).select_from(
                select(ContentRelease.id).where(*filters).subquery()
            )
        )
        or 0
    )
    rows = list(
        db.scalars(
            stmt.order_by(
                ContentRelease.knowledge_base_id,
                ContentRelease.data_scope,
                ContentRelease.release_revision.desc(),
            )
            .offset((page - 1) * page_size)
            .limit(page_size)
        )
    )
    pointers = {
        (pointer.knowledge_base_id, pointer.data_scope): pointer
        for pointer in db.scalars(select(ContentReleasePointer))
    }
    return {
        "items": [
            _release_projection(
                row,
                pointer=pointers.get((row.knowledge_base_id, row.data_scope)),
            )
            for row in rows
        ],
        "page": page,
        "page_size": page_size,
        "total": total,
        "total_pages": (total + page_size - 1) // page_size if total else 0,
    }
