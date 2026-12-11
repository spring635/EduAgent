"""Safe, single-instance expiry cleanup for persisted export artifacts."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from sqlalchemy import select, text
from sqlalchemy.orm import Session, sessionmaker

from app.models.export_artifact import ExportArtifact
from app.services.artifact_storage_service import (
    ArtifactStorageError,
    delete_stored_file,
    record_artifact_deletion_attempt,
)


# Stable transaction-scoped PostgreSQL advisory lock namespace. A transaction
# lock is released even if the process crashes, unlike a process-local mutex.
_ARTIFACT_REAPER_ADVISORY_LOCK = 416_201_407


class ArtifactReaperError(RuntimeError):
    """The cleanup process could not establish its deployment invariants."""


@dataclass(frozen=True)
class ArtifactReaperSummary:
    scanned: int = 0
    deleted: int = 0
    deletion_failed: int = 0
    lock_acquired: bool = False


def run_artifact_reaper(
    session_factory: sessionmaker[Session],
    *,
    now: datetime | None = None,
    allow_non_postgresql_for_tests: bool = False,
) -> ArtifactReaperSummary:
    """Expire artifact records under one PostgreSQL transaction-scoped lock.

    Production refuses SQLite or an unknown dialect. Tests can opt into SQLite
    explicitly, which makes it impossible for a developer command to mistake
    the local test lock behavior for the PostgreSQL delivery guarantee.
    """

    observed_at = now or datetime.now(timezone.utc)
    with session_factory() as db:
        dialect = db.get_bind().dialect.name
        if dialect != "postgresql" and not allow_non_postgresql_for_tests:
            raise ArtifactReaperError("artifact reaper requires PostgreSQL in production")

        if dialect == "postgresql":
            acquired = bool(
                db.scalar(
                    text("SELECT pg_try_advisory_xact_lock(:lock_key)"),
                    {"lock_key": _ARTIFACT_REAPER_ADVISORY_LOCK},
                )
            )
            if not acquired:
                db.rollback()
                return ArtifactReaperSummary(lock_acquired=False)

        statement = (
            select(ExportArtifact)
            .where(
                ExportArtifact.expires_at.is_not(None),
                ExportArtifact.expires_at <= observed_at,
                ExportArtifact.status.in_(("generated", "deletion_failed")),
            )
            .order_by(ExportArtifact.id)
        )
        if dialect == "postgresql":
            statement = statement.with_for_update(skip_locked=True)
        artifacts = list(db.scalars(statement).all())
        deleted = 0
        deletion_failed = 0

        for artifact in artifacts:
            artifact.lifecycle_status = "expired"
            try:
                if not artifact.storage_key:
                    raise ArtifactStorageError("artifact storage key is missing")
                delete_stored_file(
                    artifact_uuid=artifact.artifact_uuid,
                    artifact_kind=artifact.artifact_kind,
                    storage_key=artifact.storage_key,
                    expected_checksum=artifact.checksum_sha256,
                )
            except (ArtifactStorageError, OSError):
                artifact.status = "deletion_failed"
                artifact.lifecycle_status = "deletion_failed"
                record_artifact_deletion_attempt(
                    db,
                    artifact=artifact,
                    reason_code="ttl_expired",
                    status="failed",
                    error_code="artifact_delete_failed",
                )
                deletion_failed += 1
            else:
                artifact.status = "deleted"
                artifact.lifecycle_status = "deleted"
                artifact.deletion_failure_code = None
                record_artifact_deletion_attempt(
                    db,
                    artifact=artifact,
                    reason_code="ttl_expired",
                    status="completed",
                )
                deleted += 1

        try:
            db.commit()
        except Exception:
            db.rollback()
            raise
        return ArtifactReaperSummary(
            scanned=len(artifacts),
            deleted=deleted,
            deletion_failed=deletion_failed,
            lock_acquired=True,
        )
