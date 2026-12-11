"""Fail-closed storage primitives for Stage 14 export artifacts.

The database only stores a relative storage key.  Resolving, writing and
removing a file always re-checks that the final path remains below the one
artifact root.  This prevents a compromised record from turning the download
or cleanup APIs into arbitrary-file readers/deleters.
"""

from __future__ import annotations

import hashlib
import hmac
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path, PurePosixPath

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.export_artifact import ArtifactDeletionAttempt, ExportArtifact


# Compatibility default for development and existing unit tests. Production
# deployments must set ARTIFACT_STORAGE_ROOT to a mounted persistent volume.
# Tests may still monkeypatch this symbol; configured settings take precedence.
ARTIFACT_STORAGE_ROOT = Path(__file__).resolve().parents[1] / "data" / "artifacts"

_FILE_SUFFIX_BY_KIND = {
    "audio": ".wav",
    "pptx": ".pptx",
    "offline_html": ".html",
    "thumbnail": ".png",
}

# Decision G: cloud TTS produces mp3; local Kokoro stays wav.  The first
# entry per kind remains the compatibility default used by legacy callers.
_FILE_SUFFIXES_BY_KIND = {
    "audio": (".wav", ".mp3"),
    "pptx": (".pptx",),
    "offline_html": (".html",),
    "thumbnail": (".png",),
}


class ArtifactStorageError(RuntimeError):
    """A persisted storage key or artifact file failed a security invariant."""


def _root() -> Path:
    configured = get_settings().artifact_storage_root.strip()
    return (Path(configured) if configured else ARTIFACT_STORAGE_ROOT).resolve()


def artifact_storage_health() -> dict[str, str]:
    """Return a non-mutating storage-volume readiness summary."""

    root = _root()
    if not root.is_dir():
        return {"status": "not_ready", "reason": "artifact_storage_root_missing"}
    if not os.access(root, os.R_OK | os.W_OK | os.X_OK):
        return {"status": "not_ready", "reason": "artifact_storage_root_unwritable"}
    return {"status": "ready", "reason": "configured"}


def storage_namespace_for_kind(artifact_kind: str) -> str:
    if artifact_kind == "audio":
        return "audio"
    if artifact_kind in {"pptx", "offline_html"}:
        return "export"
    if artifact_kind == "thumbnail":
        return "thumbnail"
    raise ArtifactStorageError(f"artifact kind {artifact_kind!r} has no file storage namespace")


def _validate_artifact_uuid(artifact_uuid: str) -> None:
    if (
        not isinstance(artifact_uuid, str)
        or len(artifact_uuid) != 32
        or any(ch not in "0123456789abcdef" for ch in artifact_uuid)
    ):
        raise ArtifactStorageError("artifact UUID must be a 32-character lowercase hex identifier")


def storage_suffixes_for_kind(artifact_kind: str) -> tuple[str, ...]:
    try:
        return _FILE_SUFFIXES_BY_KIND[artifact_kind]
    except KeyError as exc:
        raise ArtifactStorageError(
            f"artifact kind {artifact_kind!r} has no file storage suffix"
        ) from exc


def storage_suffix_for_kind(artifact_kind: str) -> str:
    try:
        return _FILE_SUFFIX_BY_KIND[artifact_kind]
    except KeyError as exc:
        raise ArtifactStorageError(
            f"artifact kind {artifact_kind!r} has no file storage suffix"
        ) from exc


def new_storage_key(*, artifact_uuid: str, artifact_kind: str, suffix: str) -> str:
    """Return a deterministic, per-record relative storage key.

    UUID identity, rather than a content hash, is deliberately part of the
    filename: two users' identical exports must never share a deletable file.
    """
    _validate_artifact_uuid(artifact_uuid)
    if suffix not in storage_suffixes_for_kind(artifact_kind):
        raise ArtifactStorageError("artifact suffix is invalid")
    return str(PurePosixPath(storage_namespace_for_kind(artifact_kind)) / f"{artifact_uuid}{suffix}")


def resolve_storage_key(*, artifact_kind: str, storage_key: str) -> Path:
    """Resolve a persisted key only when it stays within its expected namespace."""
    if not isinstance(storage_key, str) or not storage_key.strip():
        raise ArtifactStorageError("artifact storage key is missing")
    raw = Path(storage_key)
    if raw.is_absolute() or ".." in PurePosixPath(storage_key.replace("\\", "/")).parts:
        raise ArtifactStorageError("artifact storage key escapes storage root")
    namespace = storage_namespace_for_kind(artifact_kind)
    normalized = PurePosixPath(storage_key.replace("\\", "/"))
    if len(normalized.parts) != 2 or normalized.parts[0] != namespace:
        raise ArtifactStorageError("artifact storage key namespace mismatch")
    root = _root()
    resolved = (root / Path(*normalized.parts)).resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise ArtifactStorageError("artifact storage key escapes storage root") from exc
    return resolved


def resolve_record_storage_key(
    *, artifact_uuid: str, artifact_kind: str, storage_key: str
) -> Path:
    """Resolve a key only if it names this exact artifact record's file.

    Checking merely that a path is in the storage root permits a compromised
    row to point at another valid artifact owned by the same user.  The record
    UUID and kind-derived suffix are part of the storage capability.
    """
    _validate_artifact_uuid(artifact_uuid)
    path = resolve_storage_key(artifact_kind=artifact_kind, storage_key=storage_key)
    normalized = PurePosixPath(storage_key.replace("\\", "/"))
    expected_names = {
        f"{artifact_uuid}{suffix}" for suffix in storage_suffixes_for_kind(artifact_kind)
    }
    if normalized.name not in expected_names:
        raise ArtifactStorageError("artifact storage key does not belong to record UUID")
    return path


def write_bytes_atomically(*, artifact_kind: str, storage_key: str, content: bytes) -> Path:
    """Fsync a temporary sibling and atomically publish it at the expected key."""
    path = resolve_storage_key(artifact_kind=artifact_kind, storage_key=storage_key)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, path)
        # Persist the directory entry where supported; Windows may reject this.
        try:
            directory_fd = os.open(path.parent, os.O_RDONLY)
        except OSError:
            directory_fd = None
        if directory_fd is not None:
            try:
                os.fsync(directory_fd)
            except OSError:
                pass
            finally:
                os.close(directory_fd)
        return path
    except Exception:
        try:
            temp_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def verify_stored_file(
    *,
    artifact_uuid: str,
    artifact_kind: str,
    storage_key: str,
    expected_checksum: str | None,
) -> Path:
    """Return a regular, in-root file only when the persisted checksum matches."""
    path = resolve_record_storage_key(
        artifact_uuid=artifact_uuid,
        artifact_kind=artifact_kind,
        storage_key=storage_key,
    )
    if not path.is_file():
        raise ArtifactStorageError("artifact file is missing")
    if not expected_checksum or len(expected_checksum) != 64:
        raise ArtifactStorageError("artifact checksum is missing")
    actual = sha256_file(path)
    if not hmac.compare_digest(actual, expected_checksum):
        raise ArtifactStorageError("artifact checksum mismatch")
    return path


def delete_stored_file(
    *,
    artifact_uuid: str,
    artifact_kind: str,
    storage_key: str,
    expected_checksum: str | None,
) -> None:
    """Delete only a verified in-root file.

    An absent file cannot be checksum-verified.  Treat it as a failed deletion
    instead of silently reporting ``deleted``: the database keeps its retry
    key and callers record a typed ``deletion_failed`` ledger entry.
    """
    path = resolve_record_storage_key(
        artifact_uuid=artifact_uuid,
        artifact_kind=artifact_kind,
        storage_key=storage_key,
    )
    if not path.exists():
        raise ArtifactStorageError("artifact file is missing during deletion")
    verified = verify_stored_file(
        artifact_uuid=artifact_uuid,
        artifact_kind=artifact_kind,
        storage_key=storage_key,
        expected_checksum=expected_checksum,
    )
    verified.unlink()


def record_artifact_deletion_attempt(
    db: Session,
    *,
    artifact: ExportArtifact,
    reason_code: str,
    status: str,
    error_code: str | None = None,
    requested_by_consent_event_id: int | None = None,
) -> ArtifactDeletionAttempt:
    """Append one typed deletion outcome and update only its retry counters.

    The storage key stays on the artifact record for audit and, after a
    failure, an explicit safe retry.  Callers must still set the lifecycle and
    public status themselves; this helper only owns the append-only attempt
    ledger and its corresponding counters.
    """
    if status not in {"requested", "completed", "failed"}:
        raise ArtifactStorageError("invalid artifact deletion attempt status")
    now = datetime.now(timezone.utc)
    attempt_no = int(artifact.deletion_attempts or 0) + 1
    row = ArtifactDeletionAttempt(
        artifact_id=artifact.id,
        attempt_no=attempt_no,
        requested_by_consent_event_id=requested_by_consent_event_id,
        reason_code=reason_code,
        status=status,
        error_code=error_code,
        attempted_at=now,
        completed_at=now if status == "completed" else None,
    )
    artifact.deletion_attempts = attempt_no
    artifact.last_deletion_attempt_at = now
    artifact.deletion_failure_code = error_code
    db.add(row)
    return row
