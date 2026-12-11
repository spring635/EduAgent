"""Stage 14B TTS API（Kokoro 本地语音；docs/designs/stage14-14b-... §3.2/3.3）。

端点：
- `POST /tts/consent`：记录/撤回语音合成同意（append-only，未同意一律 skipped）；
- `POST /courses/{course_id}/scenes/{scene_id}/speech-audio`：按 scene 的 speech
  actions 批量生成音频（受 tts_enabled + tts_provider + 同意控制）；
- 下载/删除复用 `GET|DELETE /exports/{artifact_uuid}`（exports.py）。

Provider 边界：source=local_tts（真实本地生成）/ mock / fallback，绝不伪装外部 Provider。
"""

from __future__ import annotations

import hashlib
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.deps import get_current_user, get_optional_current_user
from app.core.response import success_response
from app.db.session import get_db
from app.models.course import Course, CourseSlide, UserCourse
from app.models.export_artifact import ExportArtifact
from app.models.tts_consent import TtsConsent
from app.models.user import UserAccount
from app.schemas.scene import DataScope
from app.services.kokoro_tts_service import TtsUnavailableError, synthesize_local_tts
from app.services.siliconflow_tts_service import (
    SiliconFlowTtsError,
    synthesize_speech as synthesize_siliconflow_speech,
)
from app.services.mimo_tts_service import (
    MimoTtsError,
    synthesize_speech as synthesize_mimo_speech,
)
from app.services.artifact_storage_service import (
    ArtifactStorageError,
    delete_stored_file,
    new_storage_key,
    record_artifact_deletion_attempt,
    resolve_record_storage_key,
    resolve_storage_key,
    sha256_file,
    write_bytes_atomically,
)
from app.services.scene_service import load_active_scene

router = APIRouter(prefix="", tags=["tts"])

# Compatibility constant only.  Persisted audio always uses the shared
# artifact-storage root and a relative storage key.
AUDIO_DATA_DIR = Path(__file__).resolve().parents[2] / "data" / "audio"

CONSENT_TEXT_DEFAULT = (
    "同意为我的课程课件生成本地语音讲解（Kokoro 本地合成，文本不离开本机）"
)


class TtsConsentRequest(BaseModel):
    model_config = {"extra": "forbid"}

    granted: bool
    consent_text: str = Field(default=CONSENT_TEXT_DEFAULT, min_length=1, max_length=500)


class TtsConsentEnvelopeV1(BaseModel):
    code: int
    message: str
    data: dict
    trace_id: str | None = None


class SpeechAudioResult(BaseModel):
    model_config = {"extra": "forbid"}

    artifact_uuid: str
    action_id: str
    download_url: str
    duration_seconds: float
    text_hash: str
    provider: str


class SpeechAudioEnvelopeV1(BaseModel):
    code: int
    message: str
    data: list[SpeechAudioResult]
    trace_id: str | None = None


class ReadAloudRequest(BaseModel):
    model_config = {"extra": "forbid"}

    text: str = Field(min_length=1, max_length=20000)
    context: str = Field(default="read-aloud", min_length=1, max_length=128)
    course_id: int | None = None


class TtsConsentChangedError(RuntimeError):
    """The consent snapshot used for synthesis is no longer the current grant."""


def _latest_consent(db: Session, user_id: int) -> TtsConsent | None:
    return (
        db.execute(
            select(TtsConsent)
            .where(TtsConsent.user_id == user_id)
            .order_by(TtsConsent.created_at.desc(), TtsConsent.id.desc())
            .limit(1)
        )
        .scalars()
        .first()
    )


def _revoke_existing_audio(
    db: Session, *, user_id: int, consent_event_id: int
) -> None:
    """Best-effort delete revoked audio, retaining failed keys for a safe retry.

    ``record_tts_consent`` commits the withdrawal before this function starts,
    and downloads independently re-check the latest consent event.  Therefore
    no file remains downloadable while a locked-file deletion is retried.
    """
    rows = db.scalars(
        select(ExportArtifact).where(
            ExportArtifact.owner_user_id == user_id,
            ExportArtifact.artifact_kind == "audio",
            ExportArtifact.status.in_(("generated", "deletion_failed")),
        )
    ).all()
    for artifact in rows:
        # This state transition is committed independently from best-effort
        # filesystem cleanup.  ``GET /exports`` refuses a revoked event even
        # when the retry ledger says deletion has not completed yet.
        artifact.revoked_by_consent_event_id = consent_event_id
        artifact.revoked_at = datetime.now(timezone.utc)
        artifact.lifecycle_status = "consent_revoked"
        try:
            if not artifact.storage_key:
                raise ArtifactStorageError("artifact storage key is missing")
            delete_stored_file(
                artifact_uuid=artifact.artifact_uuid,
                artifact_kind="audio",
                storage_key=artifact.storage_key,
                expected_checksum=artifact.checksum_sha256,
            )
        except (ArtifactStorageError, OSError):
            artifact.status = "deletion_failed"
            artifact.lifecycle_status = "deletion_failed"
            record_artifact_deletion_attempt(
                db,
                artifact=artifact,
                reason_code="consent_revoked",
                status="failed",
                error_code="artifact_delete_failed",
                requested_by_consent_event_id=consent_event_id,
            )
        else:
            artifact.status = "deleted"
            artifact.lifecycle_status = "deleted"
            artifact.deletion_failure_code = None
            record_artifact_deletion_attempt(
                db,
                artifact=artifact,
                reason_code="consent_revoked",
                status="completed",
                requested_by_consent_event_id=consent_event_id,
            )
    db.flush()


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


@router.post("/tts/consent", response_model=TtsConsentEnvelopeV1)
def record_tts_consent(
    payload: TtsConsentRequest,
    user: UserAccount = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    settings = get_settings()
    # The feature flag blocks *new grants/synthesis*, never the safety path.
    # A user must remain able to append a withdrawal and revoke audio that was
    # generated before operators disabled TTS or removed the local model.
    if payload.granted and not settings.tts_enabled:
        raise HTTPException(status_code=400, detail="feature_disabled: tts_enabled=false")
    row = TtsConsent(
        user_id=user.id,
        consent_version="tts.consent.v1",
        consent_granted=payload.granted,
        consent_text=payload.consent_text,
        operator=user.username,
    )
    db.add(row)
    db.flush()
    if not payload.granted:
        # Commit the append-only withdrawal first.  GET /exports then denies
        # any audio whose consent event is no longer the latest grant, even if
        # deleting a locked file takes time or needs a later retry.
        db.commit()
        _revoke_existing_audio(db, user_id=user.id, consent_event_id=row.id)
        db.commit()
    else:
        db.commit()
    return success_response(
        data={
            "consent_granted": payload.granted,
            "consent_version": "tts.consent.v1",
        }
    )


def _record_audio_artifact(
    db: Session,
    *,
    course_id: int | None,
    action_id: str,
    text: str,
    artifact_uuid: str,
    storage_key: str | None,
    provider: str,
    status: str,
    consent_event_id: int,
    data_scope: str,
    duration_seconds: float | None = None,
    failure_reason: str | None = None,
    owner_user_id: int | None = None,
) -> ExportArtifact:
    settings = get_settings()
    checksum = None
    if storage_key is not None:
        checksum = sha256_file(
            resolve_record_storage_key(
                artifact_uuid=artifact_uuid,
                artifact_kind="audio",
                storage_key=storage_key,
            )
        )
    if data_scope not in {"demo", "formal", "test"}:
        raise ArtifactStorageError("audio artifact data scope is invalid")
    meta = {
        "action_id": action_id,
        "text_length": len(text),
        "attempts": 1,
        "fallback_used": False,
        "fallback_reason": None,
        "provider_role": "media",
        "provider_calls": 0,
        "estimated_cost_micros": 0,
    }
    if duration_seconds is not None:
        meta["duration_seconds"] = duration_seconds
    if failure_reason is not None:
        meta["failure_reason"] = failure_reason
        meta["lifecycle"] = "generation_failed"
    row = ExportArtifact(
        artifact_uuid=artifact_uuid,
        artifact_kind="audio",
        course_id=course_id,
        content_revision_hash=hashlib.sha256(text.encode("utf-8")).hexdigest(),
        file_path=None,
        storage_key=storage_key,
        checksum_sha256=checksum,
        provider=provider,
        status=status,
        meta_json=meta,
        owner_user_id=owner_user_id,
        data_scope=data_scope,
        consent_event_id=consent_event_id,
        lifecycle_status="active" if status == "generated" else "generation_failed",
        expires_at=datetime.now(timezone.utc)
        + timedelta(days=settings.tts_artifact_ttl_days),
    )
    db.add(row)
    db.flush()
    return row


def _discard_unrecorded_audio(*, artifact_uuid: str, storage_key: str) -> None:
    """Compensate a filesystem write if its database record cannot commit."""
    try:
        path = resolve_record_storage_key(
            artifact_uuid=artifact_uuid,
            artifact_kind="audio",
            storage_key=storage_key,
        )
        if path.exists():
            delete_stored_file(
                artifact_uuid=artifact_uuid,
                artifact_kind="audio",
                storage_key=storage_key,
                expected_checksum=sha256_file(path),
            )
    except (ArtifactStorageError, OSError):
        # Nothing can make an unrecorded artifact downloadable.  A startup
        # sweeper may later remove an orphan; never broaden deletion scope.
        pass


@router.post(
    "/courses/{course_id}/scenes/{scene_id}/speech-audio",
    response_model=SpeechAudioEnvelopeV1,
)
def generate_scene_speech_audio(
    course_id: int,
    scene_id: str,
    scope: DataScope = Query(...),
    user: UserAccount | None = Depends(get_optional_current_user),
    db: Session = Depends(get_db),
) -> dict:
    settings = get_settings()
    if not settings.tts_enabled:
        raise HTTPException(status_code=400, detail="feature_disabled: tts_enabled=false")
    if settings.tts_provider not in {"local_tts", "mock"}:
        raise HTTPException(
            status_code=400, detail=f"feature_disabled: tts_provider={settings.tts_provider}"
        )
    _enforce_course_access(db, course_id, user)
    if scope == "test" and (user is None or user.role != "admin"):
        raise HTTPException(status_code=403, detail="test scope requires admin")
    if user is None:
        raise HTTPException(status_code=401, detail="authentication required")

    consent = _latest_consent(db, user.id)
    if consent is None or not consent.consent_granted:
        raise HTTPException(
            status_code=403,
            detail="tts consent required: POST /api/v1/tts/consent first",
        )

    scene, actions, blockers = load_active_scene(
        db, course_id, scene_id, data_scope=scope
    )
    if scene is None or blockers:
        raise HTTPException(status_code=409, detail=f"scene not decodable: {blockers[:3]}")

    speech_actions = [
        action
        for action in actions
        if action.action_type == "speech" and (action.payload.text or "").strip()
    ]
    if not speech_actions:
        raise HTTPException(status_code=409, detail="scene has no speech action")
    # An audio request is bound one-to-one to an Action, consent receipt and
    # artifact.  Batch dispatch would make revocation and budget attribution
    # ambiguous, so the endpoint deliberately rejects both zero and multi-
    # Action scenes even if a permissive environment value is present.
    if len(speech_actions) != 1:
        raise HTTPException(
            status_code=400,
            detail="tts request must contain exactly one speech action",
        )
    total_chars = sum(len((action.payload.text or "").strip()) for action in speech_actions)
    if total_chars > settings.tts_max_chars_per_request:
        raise HTTPException(
            status_code=400,
            detail="tts character budget exceeded for request",
        )
    results: list[dict] = []
    for action in speech_actions:
        text = (action.payload.text or "").strip()
        if len(text) > settings.tts_max_chars_per_call:
            raise HTTPException(
                status_code=400,
                detail="tts character budget exceeded for action",
            )
        text_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
        artifact_uuid = uuid.uuid4().hex
        storage_key = new_storage_key(
            artifact_uuid=artifact_uuid, artifact_kind="audio", suffix=".wav"
        )
        provider = "local_tts"
        try:
            if settings.tts_provider == "mock":
                # mock：仅测试/演示用途，明确标识 provider=mock，不伪装真实朗读。
                write_bytes_atomically(
                    artifact_kind="audio",
                    storage_key=storage_key,
                    content=b"RIFF\x00\x00\x00\x00WAVEfmt ",
                )
                provider = "mock"
                duration = 0.0
            else:
                temp_key = f"audio/.{artifact_uuid}.synthesis.tmp"
                temp_path = resolve_storage_key(
                    artifact_kind="audio", storage_key=temp_key
                )
                temp_path.parent.mkdir(parents=True, exist_ok=True)
                try:
                    result = synthesize_local_tts(
                        text,
                        temp_path,
                        speed=1.0,
                        voice=settings.kokoro_voice,
                        request_id=artifact_uuid,
                    )
                    duration = float(result.get("duration_seconds", 0))
                    write_bytes_atomically(
                        artifact_kind="audio",
                        storage_key=storage_key,
                        content=temp_path.read_bytes(),
                    )
                finally:
                    try:
                        temp_path.unlink(missing_ok=True)
                    except OSError:
                        pass
            # A withdrawal may commit while local synthesis is running.  The
            # file is not publishable unless the same grant remains current at
            # the final persistence boundary.
            current_consent = _latest_consent(db, user.id)
            if (
                current_consent is None
                or not current_consent.consent_granted
                or current_consent.id != consent.id
            ):
                raise TtsConsentChangedError("tts consent changed during generation")
            row = _record_audio_artifact(
                db,
                course_id=course_id,
                action_id=action.action_id,
                text=text,
                artifact_uuid=artifact_uuid,
                storage_key=storage_key,
                provider=provider,
                status="generated",
                consent_event_id=consent.id,
                data_scope=scope,
                duration_seconds=duration,
                owner_user_id=user.id,
            )
            # Stage 14B permits exactly one Action/request, so committing here
            # gives each produced file a one-to-one durable record.  A commit
            # error triggers compensating deletion below rather than leaving
            # an untracked audio file.
            db.commit()
        except (
            ArtifactStorageError,
            OSError,
            TtsUnavailableError,
            TtsConsentChangedError,
            SQLAlchemyError,
        ) as exc:
            db.rollback()
            _discard_unrecorded_audio(
                artifact_uuid=artifact_uuid,
                storage_key=storage_key,
            )
            # A failed dispatch is a persisted fact.  No output path is stored,
            # so a partial/unsafe file can never become downloadable.
            try:
                _record_audio_artifact(
                    db,
                    course_id=course_id,
                    action_id=action.action_id,
                    text=text,
                    artifact_uuid=artifact_uuid,
                    storage_key=None,
                    provider="local_tts" if settings.tts_provider == "local_tts" else "mock",
                    status="failed",
                    consent_event_id=consent.id,
                    data_scope=scope,
                    failure_reason=(
                        "consent_revoked_during_generation"
                        if isinstance(exc, TtsConsentChangedError)
                        else "tts_unavailable"
                    ),
                    owner_user_id=user.id,
                )
                db.commit()
            except SQLAlchemyError:
                db.rollback()
            if isinstance(exc, TtsConsentChangedError):
                raise HTTPException(status_code=409, detail=str(exc)) from exc
            raise HTTPException(status_code=503, detail=f"tts unavailable: {exc}") from exc
        results.append(
            {
                "artifact_uuid": artifact_uuid,
                "action_id": action.action_id,
                "download_url": f"/api/v1/courses/exports/{artifact_uuid}",
                "duration_seconds": duration,
                "text_hash": text_hash,
                "provider": provider,
            }
        )
    return success_response(data=results)


def _slide_speech_text(slide: CourseSlide) -> str:
    """Flatten a slide into speakable prose (title first, markdown stripped)."""

    import re

    content = str(slide.content_md or "")
    content = re.sub(r"```.*?```", "（代码示例见课件）", content, flags=re.DOTALL)
    content = re.sub(r"[#*_>`\[\]]", "", content)
    lines = [line.strip() for line in content.splitlines()]
    prose = "。".join(line for line in lines if line)
    title = str(slide.title or "").strip()
    return (f"{title}。{prose}" if title else prose).strip()


@router.post(
    "/tts/courses/{course_id}/slides/{slide_no}/speech-audio",
    response_model=SpeechAudioEnvelopeV1,
)
def generate_slide_speech_audio(
    course_id: int,
    slide_no: int,
    user: UserAccount | None = Depends(get_optional_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """Phase 3.3 immersive page narration (decision G, SiliconFlow cloud TTS).

    Reuses the Stage 14B safety scaffolding: consent gate, consent-changed
    double-check at the persistence boundary, artifact ledger, and automatic
    deletion on consent withdrawal (the existing revoke path deletes every
    ``audio`` artifact owned by the user).
    """

    settings = get_settings()
    if not settings.tts_enabled:
        raise HTTPException(status_code=400, detail="feature_disabled: tts_enabled=false")
    if settings.tts_provider not in {"siliconflow", "mimo"}:
        raise HTTPException(
            status_code=400,
            detail=f"feature_disabled: tts_provider={settings.tts_provider}",
        )
    if slide_no < 1:
        raise HTTPException(status_code=400, detail="slide_no must be >= 1")
    _enforce_course_access(db, course_id, user)
    if user is None:
        raise HTTPException(status_code=401, detail="authentication required")

    consent = _latest_consent(db, user.id)
    if consent is None or not consent.consent_granted:
        raise HTTPException(
            status_code=403,
            detail="tts consent required: POST /api/v1/tts/consent first",
        )

    slide = (
        db.execute(
            select(CourseSlide)
            .where(
                CourseSlide.course_id == course_id,
                CourseSlide.slide_no == slide_no,
            )
            .limit(1)
        )
        .scalars()
        .first()
    )
    if slide is None:
        raise HTTPException(status_code=404, detail="slide not found")

    text = _slide_speech_text(slide)
    if not text.strip():
        raise HTTPException(status_code=409, detail="slide has no speakable content")
    if len(text) > settings.tts_max_chars_per_call:
        text = text[: settings.tts_max_chars_per_call]

    text_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
    artifact_uuid = uuid.uuid4().hex
    storage_key = new_storage_key(
        artifact_uuid=artifact_uuid, artifact_kind="audio", suffix=".mp3"
    )
    provider = settings.tts_provider
    duration: float = 0.0
    try:
        if provider == "mimo":
            audio_bytes = synthesize_mimo_speech(text)
        else:
            audio_bytes = synthesize_siliconflow_speech(text)
        write_bytes_atomically(
            artifact_kind="audio",
            storage_key=storage_key,
            content=audio_bytes,
        )
        # A withdrawal may commit while cloud synthesis runs.  The file is not
        # publishable unless the same grant remains current at persistence.
        current_consent = _latest_consent(db, user.id)
        if (
            current_consent is None
            or not current_consent.consent_granted
            or current_consent.id != consent.id
        ):
            raise TtsConsentChangedError("tts consent changed during generation")
        # Rough mp3 duration estimate (~16 kbit/s floor); informational only.
        duration = round(len(audio_bytes) * 8 / 16000.0, 2)
        row = _record_audio_artifact(
            db,
            course_id=course_id,
            action_id=f"slide-{slide_no}",
            text=text,
            artifact_uuid=artifact_uuid,
            storage_key=storage_key,
            provider=provider,
            status="generated",
            consent_event_id=consent.id,
            data_scope="demo",
            duration_seconds=duration,
            owner_user_id=user.id,
        )
        db.commit()
    except (
        ArtifactStorageError,
        OSError,
        SiliconFlowTtsError,
        MimoTtsError,
        TtsConsentChangedError,
        SQLAlchemyError,
    ) as exc:
        db.rollback()
        _discard_unrecorded_audio(artifact_uuid=artifact_uuid, storage_key=storage_key)
        try:
            _record_audio_artifact(
                db,
                course_id=course_id,
                action_id=f"slide-{slide_no}",
                text=text,
                artifact_uuid=artifact_uuid,
                storage_key=None,
                provider=provider,
                status="failed",
                consent_event_id=consent.id,
                data_scope="demo",
                failure_reason=(
                    "consent_revoked_during_generation"
                    if isinstance(exc, TtsConsentChangedError)
                    else "tts_unavailable"
                ),
                owner_user_id=user.id,
            )
            db.commit()
        except SQLAlchemyError:
            db.rollback()
        if isinstance(exc, TtsConsentChangedError):
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        raise HTTPException(status_code=503, detail=f"tts unavailable: {exc}") from exc
    return success_response(
        data=[
            {
                "artifact_uuid": artifact_uuid,
                "action_id": f"slide-{slide_no}",
                "download_url": f"/api/v1/courses/exports/{artifact_uuid}",
                "duration_seconds": duration,
                "text_hash": text_hash,
                "provider": provider,
            }
        ]
    )


READ_ALOUD_PROVIDERS = {"siliconflow", "mimo", "local_tts", "mock"}


@router.post("/tts/read-aloud", response_model=SpeechAudioEnvelopeV1)
def generate_read_aloud_audio(
    payload: ReadAloudRequest,
    user: UserAccount = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """通用内容朗读：任意页面传入纯文本，按配置 provider 合成一段音频。

    复用 slide 旁白的安全脚手架：consent 门禁、持久化边界的同意变更二次
    复核、artifact 台账、失败补偿删除；撤回同意时由共享 revoke 路径删除。
    course_id 可空：课程页之外的朗读（如学情报告）记录为无课程产物，下载
    按属主鉴权；给定时仍强制课程可见性。超预算直接拒绝（400），由前端
    截断并提示，绝不静默裁剪用户内容。
    """

    settings = get_settings()
    if not settings.tts_enabled:
        raise HTTPException(status_code=400, detail="feature_disabled: tts_enabled=false")
    if settings.tts_provider not in READ_ALOUD_PROVIDERS:
        raise HTTPException(
            status_code=400,
            detail=f"feature_disabled: tts_provider={settings.tts_provider}",
        )
    text = payload.text.strip()
    if not text:
        raise HTTPException(status_code=400, detail="read-aloud text is blank")
    if len(text) > settings.tts_max_chars_per_call:
        raise HTTPException(status_code=400, detail="tts character budget exceeded for request")
    if payload.course_id is not None:
        _enforce_course_access(db, payload.course_id, user)

    consent = _latest_consent(db, user.id)
    if consent is None or not consent.consent_granted:
        raise HTTPException(
            status_code=403,
            detail="tts consent required: POST /api/v1/tts/consent first",
        )

    action_id = f"read-aloud:{payload.context}"[:128]
    text_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
    artifact_uuid = uuid.uuid4().hex
    provider = settings.tts_provider
    suffix = ".wav" if provider in {"local_tts", "mock"} else ".mp3"
    storage_key = new_storage_key(
        artifact_uuid=artifact_uuid, artifact_kind="audio", suffix=suffix
    )
    duration: float = 0.0
    try:
        if provider == "mock":
            # mock：仅测试/演示用途，明确标识 provider=mock，不伪装真实朗读。
            write_bytes_atomically(
                artifact_kind="audio",
                storage_key=storage_key,
                content=b"RIFF\x00\x00\x00\x00WAVEfmt ",
            )
        elif provider == "local_tts":
            temp_key = f"audio/.{artifact_uuid}.synthesis.tmp"
            temp_path = resolve_storage_key(artifact_kind="audio", storage_key=temp_key)
            temp_path.parent.mkdir(parents=True, exist_ok=True)
            try:
                result = synthesize_local_tts(
                    text,
                    temp_path,
                    speed=1.0,
                    voice=settings.kokoro_voice,
                    request_id=artifact_uuid,
                )
                duration = float(result.get("duration_seconds", 0))
                write_bytes_atomically(
                    artifact_kind="audio",
                    storage_key=storage_key,
                    content=temp_path.read_bytes(),
                )
            finally:
                try:
                    temp_path.unlink(missing_ok=True)
                except OSError:
                    pass
        else:
            audio_bytes = (
                synthesize_mimo_speech(text)
                if provider == "mimo"
                else synthesize_siliconflow_speech(text)
            )
            # Rough mp3 duration estimate (~16 kbit/s floor); informational only.
            duration = round(len(audio_bytes) * 8 / 16000.0, 2)
            write_bytes_atomically(
                artifact_kind="audio",
                storage_key=storage_key,
                content=audio_bytes,
            )
        # A withdrawal may commit while synthesis runs.  The file is not
        # publishable unless the same grant remains current at persistence.
        current_consent = _latest_consent(db, user.id)
        if (
            current_consent is None
            or not current_consent.consent_granted
            or current_consent.id != consent.id
        ):
            raise TtsConsentChangedError("tts consent changed during generation")
        row = _record_audio_artifact(
            db,
            course_id=payload.course_id,
            action_id=action_id,
            text=text,
            artifact_uuid=artifact_uuid,
            storage_key=storage_key,
            provider=provider,
            status="generated",
            consent_event_id=consent.id,
            data_scope="demo",
            duration_seconds=duration,
            owner_user_id=user.id,
        )
        db.commit()
    except (
        ArtifactStorageError,
        OSError,
        SiliconFlowTtsError,
        MimoTtsError,
        TtsUnavailableError,
        TtsConsentChangedError,
        SQLAlchemyError,
    ) as exc:
        db.rollback()
        _discard_unrecorded_audio(artifact_uuid=artifact_uuid, storage_key=storage_key)
        try:
            _record_audio_artifact(
                db,
                course_id=payload.course_id,
                action_id=action_id,
                text=text,
                artifact_uuid=artifact_uuid,
                storage_key=None,
                provider=provider,
                status="failed",
                consent_event_id=consent.id,
                data_scope="demo",
                failure_reason=(
                    "consent_revoked_during_generation"
                    if isinstance(exc, TtsConsentChangedError)
                    else "tts_unavailable"
                ),
                owner_user_id=user.id,
            )
            db.commit()
        except SQLAlchemyError:
            db.rollback()
        if isinstance(exc, TtsConsentChangedError):
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        raise HTTPException(status_code=503, detail=f"tts unavailable: {exc}") from exc
    return success_response(
        data=[
            {
                "artifact_uuid": artifact_uuid,
                "action_id": action_id,
                "download_url": f"/api/v1/courses/exports/{artifact_uuid}",
                "duration_seconds": duration,
                "text_hash": text_hash,
                "provider": provider,
            }
        ]
    )
