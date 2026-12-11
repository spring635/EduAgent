"""Stage 14A export API（PPTX 导出与离线课程包；docs/designs/stage14-14a-... §3.4）。

端点：
- `POST /courses/{course_id}/exports/pptx`：生成 PPTX（受 export_pptx_enabled 开关控制）；
- `POST /courses/{course_id}/exports/offline`：生成离线课程包 HTML（受 export_offline_enabled 开关控制）；
- `GET /exports/{artifact_uuid}`：下载已生成产物（按 artifact 记录校验）。

可见性与权限复用 scenes.py 语义（published 公开 / admin / 属主 / user_course），
`scope` 必传；`test` scope 仅管理员。开关关闭时返回明确 feature_disabled，
不静默降级；生成失败不落半成品文件（ATOMICITY_GATE）。
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.deps import get_current_user
from app.core.response import success_response
from app.db.session import get_db
from app.models.course import Course, UserCourse
from app.models.export_artifact import ExportArtifact
from app.models.tts_consent import TtsConsent
from app.models.user import UserAccount
from app.schemas.scene import DataScope
from app.services.export_snapshot_service import (
    ExportBlockedError,
    collect_course_export_snapshot,
    snapshot_to_json,
)
from app.services.artifact_storage_service import (
    ArtifactStorageError,
    delete_stored_file,
    new_storage_key,
    record_artifact_deletion_attempt,
    resolve_record_storage_key,
    sha256_file,
    verify_stored_file,
    write_bytes_atomically,
)
from app.services.pptx_export_service import render_pptx_bytes

router = APIRouter(prefix="/courses", tags=["exports"])

# Kept as a compatibility import for callers/tests.  New files are stored
# below artifact_storage_service.ARTIFACT_STORAGE_ROOT and this legacy path is
# never trusted when reading a persisted record.
EXPORT_DATA_DIR = Path(__file__).resolve().parents[2] / "data" / "export"
OFFLINE_TEMPLATE_PATH = (
    Path(__file__).resolve().parents[2]
    / "data"
    / "offline_templates"
    / "offline-player.template.html"
)


class ExportResult(BaseModel):
    """导出产物记录（API 返回）。"""

    model_config = {"extra": "forbid"}

    artifact_uuid: str
    artifact_kind: str
    course_id: int
    content_revision_hash: str | None = None
    provider: str
    status: str
    download_url: str
    meta: dict = Field(default_factory=dict)


class ExportEnvelopeV1(BaseModel):
    code: int
    message: str
    data: ExportResult
    trace_id: str | None = None


def _can_access_course(db: Session, course: Course, user: UserAccount | None) -> bool:
    if course.status == "published":
        return True
    if user is None:
        return False
    if user.role == "admin":
        return True
    if course.user_id == user.id:
        return True
    return (
        db.query(UserCourse.id)
        .filter(UserCourse.course_id == course.id, UserCourse.user_id == user.id)
        .first()
        is not None
    )


def _enforce_course_access(db: Session, course_id: int, user: UserAccount | None) -> Course:
    course = db.get(Course, course_id)
    if course is None:
        raise HTTPException(status_code=404, detail="course not found")
    if not _can_access_course(db, course, user):
        if user is None:
            raise HTTPException(status_code=404, detail="course not found")
        raise HTTPException(status_code=403, detail="course access denied")
    return course


def _enforce_scope(scope: DataScope, user: UserAccount | None) -> None:
    if scope == "test" and (user is None or user.role != "admin"):
        raise HTTPException(status_code=403, detail="test scope requires admin")


def _storage_available(db: Session) -> bool:
    from sqlalchemy import inspect as sqlalchemy_inspect

    from app.models.export_artifact import ExportArtifact as ArtifactRow

    return sqlalchemy_inspect(db.get_bind()).has_table(ArtifactRow.__tablename__)


def _record_artifact(
    db: Session,
    *,
    artifact_kind: str,
    course_id: int,
    content_revision_hash: str,
    artifact_uuid: str,
    storage_key: str | None,
    provider: str,
    status: str,
    data_scope: str,
    meta: dict | None = None,
    owner_user_id: int | None = None,
) -> ExportArtifact:
    checksum: str | None = None
    if storage_key is not None:
        checksum = sha256_file(
            resolve_record_storage_key(
                artifact_uuid=artifact_uuid,
                artifact_kind=artifact_kind,
                storage_key=storage_key,
            )
        )
    settings = get_settings()
    if data_scope not in {"demo", "formal", "test"}:
        raise ArtifactStorageError("artifact data scope is missing or invalid")
    recorded_meta = dict(meta or {})
    row = ExportArtifact(
        artifact_uuid=artifact_uuid,
        artifact_kind=artifact_kind,
        course_id=course_id,
        content_revision_hash=content_revision_hash,
        # ``file_path`` is legacy provenance only.  All new access control
        # starts from the typed, UUID-bound relative storage key below.
        file_path=None,
        storage_key=storage_key,
        checksum_sha256=checksum,
        provider=provider,
        status=status,
        meta_json=recorded_meta,
        owner_user_id=owner_user_id,
        data_scope=data_scope,
        lifecycle_status="active" if status == "generated" else "generation_failed",
        expires_at=datetime.now(timezone.utc) + timedelta(days=settings.export_artifact_ttl_days),
    )
    db.add(row)
    db.flush()
    return row


def _store_generated_artifact(
    db: Session,
    *,
    artifact_kind: str,
    course_id: int,
    content_revision_hash: str,
    content: bytes,
    suffix: str,
    provider: str,
    data_scope: str,
    meta: dict,
    owner_user_id: int | None,
) -> ExportArtifact:
    """Publish file then record it; clean the file if the DB transaction fails."""
    artifact_uuid = uuid.uuid4().hex
    storage_key = new_storage_key(
        artifact_uuid=artifact_uuid, artifact_kind=artifact_kind, suffix=suffix
    )
    try:
        write_bytes_atomically(
            artifact_kind=artifact_kind, storage_key=storage_key, content=content
        )
        row = _record_artifact(
            db,
            artifact_kind=artifact_kind,
            course_id=course_id,
            content_revision_hash=content_revision_hash,
            artifact_uuid=artifact_uuid,
            storage_key=storage_key,
            provider=provider,
            status="generated",
            data_scope=data_scope,
            meta=meta,
            owner_user_id=owner_user_id,
        )
        db.commit()
        db.refresh(row)
        return row
    except Exception:
        db.rollback()
        try:
            checksum = sha256_file(
                resolve_record_storage_key(
                    artifact_uuid=artifact_uuid,
                    artifact_kind=artifact_kind,
                    storage_key=storage_key,
                )
            )
            delete_stored_file(
                artifact_uuid=artifact_uuid,
                artifact_kind=artifact_kind,
                storage_key=storage_key,
                expected_checksum=checksum,
            )
        except (ArtifactStorageError, OSError):
            pass
        raise


def _artifact_scope(row: ExportArtifact) -> str:
    scope = row.data_scope
    if scope not in {"demo", "formal", "test"}:
        raise ArtifactStorageError("artifact data scope is missing or invalid")
    return scope


def _owner_can_access_artifact(
    *, row: ExportArtifact, course: Course, user: UserAccount
) -> bool:
    """Artifacts are user-owned even if their source course is published."""
    if user.role == "admin" or course.user_id == user.id:
        return True
    return row.owner_user_id is not None and row.owner_user_id == user.id


def _is_expired(row: ExportArtifact) -> bool:
    if row.expires_at is None:
        return True
    expiry = row.expires_at
    if expiry.tzinfo is None:
        expiry = expiry.replace(tzinfo=timezone.utc)
    return expiry <= datetime.now(timezone.utc)


def _audio_consent_allows_download(db: Session, row: ExportArtifact) -> bool:
    """Require the exact current consent event for every downloadable audio file.

    This independently blocks a stale generated row as soon as a withdrawal
    commits, before best-effort filesystem cleanup completes.  A later grant
    does not revive audio created under an earlier consent event.
    """
    if row.artifact_kind != "audio" or row.owner_user_id is None:
        return row.artifact_kind != "audio"
    consent_event_id = row.consent_event_id
    if not isinstance(consent_event_id, int) or isinstance(consent_event_id, bool):
        return False
    if row.revoked_at is not None or row.revoked_by_consent_event_id is not None:
        return False
    if row.lifecycle_status != "active":
        return False
    latest = db.scalar(
        select(TtsConsent)
        .where(TtsConsent.user_id == row.owner_user_id)
        .order_by(TtsConsent.created_at.desc(), TtsConsent.id.desc())
        .limit(1)
    )
    return bool(
        latest
        and latest.consent_granted
        and latest.id == consent_event_id
    )


def _record_lifecycle_failure(
    db: Session, row: ExportArtifact, *, lifecycle: str, reason: str
) -> None:
    """Mark deletion failure without using mutable metadata as security truth."""
    if lifecycle != "deletion_failed":
        raise ArtifactStorageError("unsupported artifact failure lifecycle")
    row.status = "deletion_failed"
    row.lifecycle_status = lifecycle
    record_artifact_deletion_attempt(
        db,
        artifact=row,
        reason_code=reason,
        status="failed",
        error_code=reason,
    )


def _retire_artifact_file(db: Session, row: ExportArtifact, *, reason: str) -> None:
    """Make a no-longer-downloadable artifact fail closed and record deletion truth."""
    storage_key = row.storage_key
    try:
        if not storage_key:
            raise ArtifactStorageError("artifact storage key is missing")
        delete_stored_file(
            artifact_uuid=row.artifact_uuid,
            artifact_kind=row.artifact_kind,
            storage_key=storage_key,
            expected_checksum=row.checksum_sha256,
        )
    except (ArtifactStorageError, OSError):
        _record_lifecycle_failure(db, row, lifecycle="deletion_failed", reason=reason)
        db.commit()
        return
    row.status = "deleted"
    row.lifecycle_status = "deleted"
    row.deletion_failure_code = None
    record_artifact_deletion_attempt(
        db, artifact=row, reason_code=reason, status="completed"
    )
    db.commit()


def _download_url(artifact_uuid: str) -> str:
    return f"/api/v1/courses/exports/{artifact_uuid}"


@router.post("/{course_id}/exports/pptx", response_model=ExportEnvelopeV1)
def export_course_pptx(
    course_id: int,
    scope: DataScope = Query(...),
    user: UserAccount = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    settings = get_settings()
    if not settings.export_pptx_enabled:
        raise HTTPException(status_code=400, detail="feature_disabled: export_pptx_enabled=false")
    _enforce_course_access(db, course_id, user)
    _enforce_scope(scope, user)
    if not _storage_available(db):
        raise HTTPException(status_code=503, detail="export_artifact table not available")

    try:
        snapshot = collect_course_export_snapshot(db, course_id, scope)
        pptx_bytes = render_pptx_bytes(snapshot.scenes)
    except ExportBlockedError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    content_hash = snapshot.content_hash()
    try:
        row = _store_generated_artifact(
            db,
            artifact_kind="pptx",
            course_id=course_id,
            content_revision_hash=content_hash,
            content=pptx_bytes,
            suffix=".pptx",
            provider="offline_rule",
            data_scope=scope,
            meta={"slide_count": 0, "data_scope": scope},
            owner_user_id=user.id,
        )
    except (ArtifactStorageError, OSError) as exc:
        raise HTTPException(status_code=503, detail="export artifact storage failed") from exc
    return success_response(
        data=ExportResult(
            artifact_uuid=row.artifact_uuid,
            artifact_kind="pptx",
            course_id=course_id,
            content_revision_hash=content_hash,
            provider="offline_rule",
            status="generated",
            download_url=_download_url(row.artifact_uuid),
            meta={"data_scope": scope},
        ).model_dump()
    )


@router.post("/{course_id}/exports/offline", response_model=ExportEnvelopeV1)
def export_course_offline(
    course_id: int,
    scope: DataScope = Query(...),
    user: UserAccount = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    settings = get_settings()
    if not settings.export_offline_enabled:
        raise HTTPException(
            status_code=400, detail="feature_disabled: export_offline_enabled=false"
        )
    _enforce_course_access(db, course_id, user)
    _enforce_scope(scope, user)
    if not _storage_available(db):
        raise HTTPException(status_code=503, detail="export_artifact table not available")
    if not OFFLINE_TEMPLATE_PATH.exists():
        raise HTTPException(
            status_code=503,
            detail="offline player template not built (run frontend offline-player build)",
        )

    try:
        snapshot = collect_course_export_snapshot(db, course_id, scope)
    except ExportBlockedError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    course_json = snapshot_to_json(snapshot)
    # 防 </script> 注入破坏 HTML：< 转义为 \u003c（合法 JSON 转义）
    course_json = course_json.replace("<", "\\u003c")
    template = OFFLINE_TEMPLATE_PATH.read_text(encoding="utf-8")
    if "__EDUAGENT_COURSE_JSON__" not in template:
        raise HTTPException(status_code=503, detail="offline template placeholder missing")
    html = template.replace("__EDUAGENT_COURSE_JSON__", course_json)

    content_hash = snapshot.content_hash()
    try:
        row = _store_generated_artifact(
            db,
            artifact_kind="offline_html",
            course_id=course_id,
            content_revision_hash=content_hash,
            content=html.encode("utf-8"),
            suffix=".html",
            provider="offline_rule",
            data_scope=scope,
            meta={"data_scope": scope},
            owner_user_id=user.id,
        )
    except (ArtifactStorageError, OSError) as exc:
        raise HTTPException(status_code=503, detail="export artifact storage failed") from exc
    return success_response(
        data=ExportResult(
            artifact_uuid=row.artifact_uuid,
            artifact_kind="offline_html",
            course_id=course_id,
            content_revision_hash=content_hash,
            provider="offline_rule",
            status="generated",
            download_url=_download_url(row.artifact_uuid),
            meta={"data_scope": scope},
        ).model_dump()
    )


@router.get("/exports/{artifact_uuid}")
def download_export_artifact(
    artifact_uuid: str,
    db: Session = Depends(get_db),
    user: UserAccount = Depends(get_current_user),
) -> FileResponse:
    """下载产物（审查 #3 P0 修复）：需登录 + 课程可见性权限。

    匿名 401；登录但无课程权限（非 published 公开 / 非 admin / 非属主 /
    非 user_course）403；产物不存在 404。
    """
    row = db.execute(
        select(ExportArtifact).where(ExportArtifact.artifact_uuid == artifact_uuid)
    ).scalar_one_or_none()
    if (
        row is None
        or row.status != "generated"
        or row.lifecycle_status != "active"
        or not row.storage_key
    ):
        raise HTTPException(status_code=404, detail="artifact not found or not generated")
    # 无课程上下文的产物（如 read-aloud 音频）：course 鉴权不适用，
    # 改为仅属主或 admin 可访问（fail-closed）。
    course = db.get(Course, row.course_id) if row.course_id is not None else None
    if row.course_id is not None and course is None:
        raise HTTPException(status_code=404, detail="artifact not found or not generated")
    if course is not None:
        if not _can_access_course(db, course, user):
            raise HTTPException(status_code=403, detail="artifact access denied")
        if not _owner_can_access_artifact(row=row, course=course, user=user):
            raise HTTPException(status_code=403, detail="artifact access denied")
    elif not (
        user.role == "admin"
        or (row.owner_user_id is not None and row.owner_user_id == user.id)
    ):
        raise HTTPException(status_code=403, detail="artifact access denied")
    try:
        scope = _artifact_scope(row)
    except ArtifactStorageError:
        _retire_artifact_file(db, row, reason="invalid_data_scope")
        raise HTTPException(status_code=410, detail="artifact metadata invalid")
    if (
        course is not None
        and scope == "test"
        and user.role != "admin"
        and course.user_id != user.id
    ):
        raise HTTPException(status_code=403, detail="artifact access denied")
    if not _audio_consent_allows_download(db, row):
        raise HTTPException(status_code=404, detail="artifact revoked")
    if _is_expired(row):
        _retire_artifact_file(db, row, reason="expired")
        raise HTTPException(status_code=410, detail="artifact expired")
    try:
        path = verify_stored_file(
            artifact_uuid=row.artifact_uuid,
            artifact_kind=row.artifact_kind,
            storage_key=row.storage_key,
            expected_checksum=row.checksum_sha256,
        )
    except ArtifactStorageError:
        _retire_artifact_file(db, row, reason="integrity_or_path_failure")
        raise HTTPException(status_code=410, detail="artifact integrity check failed")
    row.integrity_checked_at = datetime.now(timezone.utc)
    db.commit()
    media_type = (
        "application/vnd.openxmlformats-officedocument.presentationml.presentation"
        if row.artifact_kind == "pptx"
        else "audio/wav"
        if row.artifact_kind == "audio"
        else "text/html"
    )
    return FileResponse(path, media_type=media_type, filename=path.name)


@router.delete("/exports/{artifact_uuid}")
def delete_export_artifact(
    artifact_uuid: str,
    db: Session = Depends(get_db),
    user: UserAccount = Depends(get_current_user),
) -> dict:
    """删除产物（审查 #3 P0 修复）：仅属主 / 课程属主 / admin。

    产物记录属主 owner_user_id；存量 NULL 属主按 fail-closed 处理——
    仅课程属主（course.user_id）或 admin 可删。
    """
    row = db.execute(
        select(ExportArtifact).where(ExportArtifact.artifact_uuid == artifact_uuid)
    ).scalar_one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="artifact not found")
    # 无课程上下文的产物：不按 course 判定，属主 / admin 之外一律拒绝。
    course = db.get(Course, row.course_id) if row.course_id is not None else None
    if row.course_id is not None and course is None:
        raise HTTPException(status_code=404, detail="artifact not found")
    is_owner = row.owner_user_id is not None and row.owner_user_id == user.id
    is_course_owner = course is not None and course.user_id == user.id
    is_admin = user.role == "admin"
    if not (is_owner or is_course_owner or is_admin):
        raise HTTPException(status_code=403, detail="artifact delete denied")
    if row.status not in {"generated", "deletion_failed"}:
        raise HTTPException(status_code=404, detail="artifact not deletable")
    try:
        _artifact_scope(row)
        if not row.storage_key:
            raise ArtifactStorageError("artifact storage key is missing")
        delete_stored_file(
            artifact_uuid=row.artifact_uuid,
            artifact_kind=row.artifact_kind,
            storage_key=row.storage_key,
            expected_checksum=row.checksum_sha256,
        )
    except (ArtifactStorageError, OSError) as exc:
        _record_lifecycle_failure(
            db, row, lifecycle="deletion_failed", reason="user_delete"
        )
        db.commit()
        raise HTTPException(status_code=503, detail="artifact deletion failed") from exc
    row.status = "deleted"
    row.lifecycle_status = "deleted"
    row.deletion_failure_code = None
    record_artifact_deletion_attempt(
        db, artifact=row, reason_code="user_delete", status="completed"
    )
    db.commit()
    return success_response(
        data={"artifact_uuid": artifact_uuid, "status": "deleted"}
    )
