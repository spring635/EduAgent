"""Stage 14B: TTS (Kokoro local) tests.

覆盖：
- 迁移往返（20260805_1200 单头，tts_consent 表）；
- consent 记录与撤回语义（append-only）；
- speech-audio API：开关/Provider 检查、未同意 403、mock 生成、下载与删除；
- local_tts 失败路径（TtsUnavailableError → 503 明确错误，不伪装成功）。

真实 Kokoro 合成冒烟见 docs/reports/stage14b-tts-pilot-report.md §3（smoke 命令）。

运行：python -m pytest tests/test_stage14b_tts.py -q
"""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
from collections.abc import Generator
from pathlib import Path
from types import ModuleType, SimpleNamespace

_BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings
from app.core.security import create_access_token, hash_password
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.course import Course
from app.models.export_artifact import ArtifactDeletionAttempt, ExportArtifact
from app.models.tts_consent import TtsConsent
from app.models.typed_content_block import TypedContentBlock, TypedContentBlockRevision
from app.models.user import UserAccount
from app.schemas.scene import TypedScene, TypedSceneAction
from app.services.kokoro_tts_service import TtsUnavailableError
from app.services.scene_service import (
    compute_action_content_hash_for_action,
    compute_scene_hash,
    materialize_actions,
    materialize_scene,
)

H = hashlib.sha256(b"content").hexdigest()

engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
    future=True,
)
TestingSessionLocal = sessionmaker(
    autocommit=False, autoflush=False, bind=engine, class_=Session, future=True
)


@pytest.fixture()
def client(monkeypatch, tmp_path: Path) -> Generator[TestClient, None, None]:
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-stage14b-32-bytes-ok")
    get_settings.cache_clear()
    from app.services import artifact_storage_service

    monkeypatch.setattr(artifact_storage_service, "ARTIFACT_STORAGE_ROOT", tmp_path / "artifacts")
    Base.metadata.create_all(bind=engine)

    def override_get_db() -> Generator[Session, None, None]:
        with TestingSessionLocal() as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(bind=engine)
        get_settings.cache_clear()


def _create_user(db: Session, username: str, role: str = "user") -> UserAccount:
    user = UserAccount(
        username=username,
        password_hash=hash_password("123456"),
        role=role,
        status="active",
    )
    db.add(user)
    db.flush()
    return user


def _token_for(user: UserAccount) -> str:
    return create_access_token(subject=user.id, role=user.role)


def _seed_speech_block(db: Session, course_id: int, block_id: str) -> str:
    """Materialize the canonical Block required by the Stage 10 Action binding."""
    anchor = {
        "document_version_id": 1,
        "canonical_chunk_id": 2,
        "index_version_id": 3,
    }
    block = TypedContentBlock(
        block_id=block_id,
        course_id=course_id,
        data_scope="demo",
        legacy=False,
    )
    db.add(block)
    db.flush()
    revision = TypedContentBlockRevision(
        block_id=block.block_id,
        course_id=course_id,
        revision_no=1,
        revision_hash=H,
        schema_version="typed.block.v1",
        block_type="concept",
        block_category="required_knowledge",
        position=1,
        title="语音讲解概念",
        body={"block_type": "concept", "text": "RAG 概念", "key_terms": ["RAG"]},
        difficulty="easy",
        display_hint=None,
        knowledge_point_key="rag-core",
        knowledge_point_id=None,
        knowledge_point_version=None,
        canonical_source_anchor=anchor,
        inherits_from=None,
        knowledge_tags=["rag"],
        execution_mode="offline_rule",
        provider_role="none",
        data_scope="demo",
        formal_gate_refs=None,
        audit_status="passed",
        validator_version="typed.block.v1.validator.3",
        stale=False,
        governance_revision=0,
        legacy=False,
        operator="test",
    )
    db.add(revision)
    db.flush()
    block.active_revision_id = revision.id
    return revision.revision_hash


def _seed_course_with_speech_scene(
    *,
    speech_text: str = "大家好，这是语音讲解。",
    speech_texts: list[str] | None = None,
    username: str = "s14b-user",
) -> tuple[int, str]:
    """Return a course whose active Scene has one or more bound speech Actions."""
    with TestingSessionLocal() as db:
        user = _create_user(db, username)
        course = Course(user_id=user.id, title="RAG 主课程", domain="rag", status="draft")
        db.add(course)
        db.flush()
        block_id = f"block-{username}"
        block_revision_hash = _seed_speech_block(db, course.id, block_id)
        texts = speech_texts if speech_texts is not None else [speech_text]
        assert texts
        anchor = {
            "document_version_id": 1,
            "canonical_chunk_id": 2,
            "index_version_id": 3,
        }
        draft_actions = [
            TypedSceneAction(
                action_id=f"act-speech-{position}",
                action_type="speech",
                scene_id="scene-tts-1",
                scene_revision_hash="0" * 64,
                position=position,
                payload={"action_type": "speech", "text": text},
                bind_block_id=block_id,
                canonical_source_anchor=anchor,
                execution_mode="offline_rule",
                provider_role="none",
                data_scope="demo",
            )
            for position, text in enumerate(texts, start=1)
        ]
        action_hashes = {
            action.action_id: compute_action_content_hash_for_action(action)
            for action in draft_actions
        }
        scene = TypedScene(
            scene_id="scene-tts-1",
            course_id=course.id,
            position=1,
            title="语音场景",
            blocks=[
                {
                    "block_id": block_id,
                    "revision_hash": block_revision_hash,
                    "role": "primary",
                }
            ],
            actions=[
                {
                    "action_id": action.action_id,
                    "position": action.position,
                    "content_hash": action_hashes[action.action_id],
                }
                for action in draft_actions
            ],
            execution_mode="offline_rule",
            provider_role="none",
            data_scope="demo",
        )
        # 先物化 Scene，再用当前内部 Scene 身份物化 Action。
        scene_hash = compute_scene_hash(scene)
        materialize_scene(db, scene, operator="api-test")
        materialize_actions(
            db,
            scene,
            [
                action.model_copy(
                    update={
                        "scene_revision_hash": scene_hash,
                        "content_hash": action_hashes[action.action_id],
                        "operator": "test",
                    }
                )
                for action in draft_actions
            ],
            operator="test",
        )
        db.commit()
        return course.id, _token_for(user)


def _consent(client: TestClient, token: str, granted: bool = True) -> None:
    resp = client.post(
        "/api/v1/tts/consent",
        json={"granted": granted},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200, resp.text


# ---------------------------------------------------------------------------
# consent
# ---------------------------------------------------------------------------


def test_consent_disabled_by_default(client: TestClient) -> None:
    with TestingSessionLocal() as db:
        user = _create_user(db, "s14b-no-tts")
        db.commit()
        token = _token_for(user)
    resp = client.post(
        "/api/v1/tts/consent",
        json={"granted": True},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 400
    assert "feature_disabled" in resp.json()["detail"]


def test_consent_append_only_withdraw(client: TestClient, monkeypatch) -> None:
    monkeypatch.setenv("TTS_ENABLED", "true")
    get_settings.cache_clear()
    with TestingSessionLocal() as db:
        user = _create_user(db, "s14b-consent")
        db.commit()
        token = _token_for(user)
    _consent(client, token, True)
    with TestingSessionLocal() as db:
        rows = db.query(TtsConsent).filter(TtsConsent.user_id == user.id).all()
        assert len(rows) == 1 and rows[0].consent_granted is True
    # 撤回：新 false 记录（append-only，不删除历史）
    _consent(client, token, False)
    with TestingSessionLocal() as db:
        rows = db.query(TtsConsent).filter(TtsConsent.user_id == user.id).all()
        assert len(rows) == 2
        assert rows[-1].consent_granted is False


# ---------------------------------------------------------------------------
# speech-audio API
# ---------------------------------------------------------------------------


def test_speech_audio_requires_consent(client: TestClient, monkeypatch) -> None:
    monkeypatch.setenv("TTS_ENABLED", "true")
    monkeypatch.setenv("TTS_PROVIDER", "mock")
    get_settings.cache_clear()
    course_id, token = _seed_course_with_speech_scene()
    resp = client.post(
        f"/api/v1/courses/{course_id}/scenes/scene-tts-1/speech-audio",
        params={"scope": "demo"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 403
    assert "consent required" in resp.json()["detail"]


def test_speech_audio_mock_generate_download_delete(
    client: TestClient, monkeypatch
) -> None:
    monkeypatch.setenv("TTS_ENABLED", "true")
    monkeypatch.setenv("TTS_PROVIDER", "mock")
    get_settings.cache_clear()
    course_id, token = _seed_course_with_speech_scene()
    _consent(client, token)
    resp = client.post(
        f"/api/v1/courses/{course_id}/scenes/scene-tts-1/speech-audio",
        params={"scope": "demo"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 200, resp.text
    data = resp.json()["data"]
    assert len(data) == 1
    item = data[0]
    assert item["action_id"] == "act-speech-1"
    assert item["provider"] == "mock"
    assert len(item["text_hash"]) == 64

    with TestingSessionLocal() as db:
        row = db.query(ExportArtifact).filter_by(artifact_uuid=item["artifact_uuid"]).one()
        assert row.file_path is None
        assert row.storage_key
        assert row.data_scope == "demo"
        assert row.consent_event_id is not None
        assert row.lifecycle_status == "active"

    # 下载（audio/wav；审查 #3 P0 修复：需登录）
    download = client.get(
        item["download_url"], headers={"Authorization": f"Bearer {token}"}
    )
    assert download.status_code == 200
    assert download.headers["content-type"] == "audio/wav"

    # 删除：文件删除 + status=deleted；再下载 404（属主可删）
    deleted = client.delete(
        item["download_url"], headers={"Authorization": f"Bearer {token}"}
    )
    assert deleted.status_code == 200
    assert deleted.json()["data"]["status"] == "deleted"
    after = client.get(
        item["download_url"], headers={"Authorization": f"Bearer {token}"}
    )
    assert after.status_code == 404


def test_speech_audio_local_tts_unavailable_fails_open(
    client: TestClient, monkeypatch
) -> None:
    """local_tts 引擎不可用时返回 503 明确错误，不伪装成功。"""
    monkeypatch.setenv("TTS_ENABLED", "true")
    monkeypatch.setenv("TTS_PROVIDER", "local_tts")
    get_settings.cache_clear()
    course_id, token = _seed_course_with_speech_scene()
    _consent(client, token)

    from app.api.v1 import tts as tts_module

    def _boom(*args, **kwargs):
        raise TtsUnavailableError("kokoro venv python not found (test)")

    monkeypatch.setattr(tts_module, "synthesize_local_tts", _boom)
    resp = client.post(
        f"/api/v1/courses/{course_id}/scenes/scene-tts-1/speech-audio",
        params={"scope": "demo"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 503
    assert "tts unavailable" in resp.json()["detail"]
    # 失败必须留下失败事实，而非只在 HTTP 层丢失。
    with TestingSessionLocal() as db:
        failed = db.query(ExportArtifact).filter_by(artifact_kind="audio", status="failed").one()
        assert failed.file_path is None and failed.storage_key is None
        assert failed.lifecycle_status == "generation_failed"
        assert failed.meta_json["failure_reason"] == "tts_unavailable"


def test_speech_audio_provider_none_disabled(client: TestClient, monkeypatch) -> None:
    monkeypatch.setenv("TTS_ENABLED", "true")
    monkeypatch.setenv("TTS_PROVIDER", "none")
    get_settings.cache_clear()
    course_id, token = _seed_course_with_speech_scene()
    _consent(client, token)
    resp = client.post(
        f"/api/v1/courses/{course_id}/scenes/scene-tts-1/speech-audio",
        params={"scope": "demo"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 400
    assert "tts_provider=none" in resp.json()["detail"]


def test_withdrawing_consent_immediately_revokes_existing_audio(
    client: TestClient, monkeypatch
) -> None:
    """撤回同意不只影响未来请求，已有音频也必须立刻不可下载。"""
    monkeypatch.setenv("TTS_ENABLED", "true")
    monkeypatch.setenv("TTS_PROVIDER", "mock")
    get_settings.cache_clear()
    course_id, token = _seed_course_with_speech_scene()
    _consent(client, token, True)
    generated = client.post(
        f"/api/v1/courses/{course_id}/scenes/scene-tts-1/speech-audio",
        params={"scope": "demo"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert generated.status_code == 200, generated.text
    url = generated.json()["data"][0]["download_url"]

    _consent(client, token, False)
    assert client.get(url, headers={"Authorization": f"Bearer {token}"}).status_code == 404

    with TestingSessionLocal() as db:
        row = db.query(ExportArtifact).filter_by(artifact_kind="audio").one()
        assert row.status == "deleted"
        assert row.revoked_at is not None
        assert row.revoked_by_consent_event_id is not None
        assert row.lifecycle_status == "deleted"
        attempts = db.query(ArtifactDeletionAttempt).filter_by(artifact_id=row.id).all()
        assert len(attempts) == 1 and attempts[0].status == "completed"


def test_withdrawal_remains_available_when_tts_is_disabled_after_audio_generation(
    client: TestClient, monkeypatch
) -> None:
    """安全撤回不能依赖“允许发起新合成”的运行开关。"""
    monkeypatch.setenv("TTS_ENABLED", "true")
    monkeypatch.setenv("TTS_PROVIDER", "mock")
    get_settings.cache_clear()
    course_id, token = _seed_course_with_speech_scene(username="s14b-disable-after-audio")
    _consent(client, token, True)
    generated = client.post(
        f"/api/v1/courses/{course_id}/scenes/scene-tts-1/speech-audio",
        params={"scope": "demo"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert generated.status_code == 200, generated.text
    url = generated.json()["data"][0]["download_url"]

    # 关闭新合成后，既有音频仍必须能通过 append-only 撤回事件被禁用。
    monkeypatch.setenv("TTS_ENABLED", "false")
    get_settings.cache_clear()
    withdrawn = client.post(
        "/api/v1/tts/consent",
        json={"granted": False},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert withdrawn.status_code == 200, withdrawn.text
    assert withdrawn.json()["data"]["consent_granted"] is False
    assert client.get(url, headers={"Authorization": f"Bearer {token}"}).status_code == 404

    with TestingSessionLocal() as db:
        row = db.query(ExportArtifact).filter_by(artifact_kind="audio").one()
        assert row.revoked_at is not None
        assert row.revoked_by_consent_event_id is not None
        assert row.status in {"deleted", "deletion_failed"}
        assert row.lifecycle_status in {"deleted", "deletion_failed"}
        rows = db.query(TtsConsent).filter_by(user_id=row.owner_user_id).all()
        assert rows[-1].consent_granted is False


def test_consent_revoke_blocks_first_and_retries_a_failed_audio_deletion(
    client: TestClient, monkeypatch
) -> None:
    """A failed unlink stays blocked and is retried by the next revoke event."""
    monkeypatch.setenv("TTS_ENABLED", "true")
    monkeypatch.setenv("TTS_PROVIDER", "mock")
    get_settings.cache_clear()
    course_id, token = _seed_course_with_speech_scene()
    _consent(client, token, True)
    generated = client.post(
        f"/api/v1/courses/{course_id}/scenes/scene-tts-1/speech-audio",
        params={"scope": "demo"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert generated.status_code == 200, generated.text
    url = generated.json()["data"][0]["download_url"]

    from app.api.v1 import tts as tts_api
    original_delete = tts_api.delete_stored_file

    def _cannot_delete(**_kwargs) -> None:
        raise OSError("simulated locked file")

    monkeypatch.setattr(tts_api, "delete_stored_file", _cannot_delete)
    _consent(client, token, False)
    with TestingSessionLocal() as db:
        row = db.query(ExportArtifact).filter_by(artifact_kind="audio").one()
        assert row.status == "deletion_failed"
        # Keep the validated storage key only for an internal retry; failed
        # status and the current consent event make it non-downloadable.
        assert row.storage_key is not None
        assert row.lifecycle_status == "deletion_failed"
        assert row.deletion_attempts == 1
        assert row.revoked_at is not None
        assert row.revoked_by_consent_event_id is not None
        attempts = db.query(ArtifactDeletionAttempt).filter_by(artifact_id=row.id).all()
        assert len(attempts) == 1 and attempts[0].status == "failed"
        row.status = "generated"  # prove current consent independently blocks stale status.
        db.commit()
    assert client.get(url, headers={"Authorization": f"Bearer {token}"}).status_code == 404

    with TestingSessionLocal() as db:
        row = db.query(ExportArtifact).filter_by(artifact_kind="audio").one()
        row.status = "deletion_failed"
        db.commit()
    monkeypatch.setattr(tts_api, "delete_stored_file", original_delete)
    _consent(client, token, False)
    with TestingSessionLocal() as db:
        row = db.query(ExportArtifact).filter_by(artifact_kind="audio").one()
        assert row.status == "deleted"
        assert row.storage_key is not None
        assert row.lifecycle_status == "deleted"
        attempts = db.query(ArtifactDeletionAttempt).filter_by(artifact_id=row.id).all()
        assert [attempt.status for attempt in attempts] == ["failed", "completed"]


def test_tts_does_not_commit_audio_if_consent_changes_during_generation(
    client: TestClient, monkeypatch, tmp_path: Path
) -> None:
    """A withdrawal racing synthesis cannot be bypassed by a stale first read."""
    monkeypatch.setenv("TTS_ENABLED", "true")
    monkeypatch.setenv("TTS_PROVIDER", "mock")
    get_settings.cache_clear()
    from app.services import artifact_storage_service

    monkeypatch.setattr(artifact_storage_service, "ARTIFACT_STORAGE_ROOT", tmp_path / "artifacts")
    course_id, token = _seed_course_with_speech_scene()
    _consent(client, token, True)
    from app.api.v1 import tts as tts_api
    with TestingSessionLocal() as db:
        grants = db.query(TtsConsent).order_by(TtsConsent.id).all()
        assert len(grants) == 1 and grants[0].consent_granted is True
        granted_id = grants[0].id
        granted_user_id = grants[0].user_id
        revoked = TtsConsent(
            user_id=granted_user_id,
            consent_version="tts.consent.v1",
            consent_granted=False,
            consent_text="test revoke",
            operator="test",
        )
        db.add(revoked)
        db.commit()
        db.refresh(revoked)
        first = SimpleNamespace(id=granted_id, consent_granted=True)
        second = SimpleNamespace(id=revoked.id, consent_granted=False)

    calls = iter([first, second])
    monkeypatch.setattr(tts_api, "_latest_consent", lambda _db, _user_id: next(calls))
    response = client.post(
        f"/api/v1/courses/{course_id}/scenes/scene-tts-1/speech-audio",
        params={"scope": "demo"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 409
    with TestingSessionLocal() as db:
        row = db.query(ExportArtifact).filter_by(artifact_kind="audio").one()
        assert row.status == "failed"
        assert row.file_path is None and row.storage_key is None
        assert row.lifecycle_status == "generation_failed"
        assert row.meta_json["failure_reason"] == "consent_revoked_during_generation"


def test_tts_enforces_per_action_and_request_character_budget(
    client: TestClient, monkeypatch
) -> None:
    monkeypatch.setenv("TTS_ENABLED", "true")
    monkeypatch.setenv("TTS_PROVIDER", "mock")
    monkeypatch.setenv("TTS_MAX_CHARS_PER_CALL", "100")
    get_settings.cache_clear()
    course_id, token = _seed_course_with_speech_scene(speech_text="a" * 101)
    _consent(client, token, True)
    resp = client.post(
        f"/api/v1/courses/{course_id}/scenes/scene-tts-1/speech-audio",
        params={"scope": "demo"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 400
    assert "character budget" in resp.json()["detail"]


def test_tts_enforces_action_count_and_total_request_budget(
    client: TestClient, monkeypatch
) -> None:
    monkeypatch.setenv("TTS_ENABLED", "true")
    monkeypatch.setenv("TTS_PROVIDER", "mock")
    monkeypatch.setenv("TTS_MAX_ACTIONS_PER_REQUEST", "1")
    monkeypatch.setenv("TTS_MAX_CHARS_PER_REQUEST", "2000")
    get_settings.cache_clear()
    course_id, token = _seed_course_with_speech_scene(speech_texts=["a" * 60, "b" * 50])
    _consent(client, token, True)
    endpoint = f"/api/v1/courses/{course_id}/scenes/scene-tts-1/speech-audio"
    headers = {"Authorization": f"Bearer {token}"}
    action_limited = client.post(endpoint, params={"scope": "demo"}, headers=headers)
    assert action_limited.status_code == 400
    assert "exactly one" in action_limited.json()["detail"]

    # A separate single-Action scene exercises the request-wide character
    # budget independently of the per-Action cap.
    total_course_id, total_token = _seed_course_with_speech_scene(
        speech_text="a" * 101,
        username="s14b-total-budget",
    )
    monkeypatch.setenv("TTS_MAX_CHARS_PER_REQUEST", "100")
    monkeypatch.setenv("TTS_MAX_CHARS_PER_CALL", "200")
    get_settings.cache_clear()
    _consent(client, total_token, True)
    request_limited = client.post(
        f"/api/v1/courses/{total_course_id}/scenes/scene-tts-1/speech-audio",
        params={"scope": "demo"},
        headers={"Authorization": f"Bearer {total_token}"},
    )
    assert request_limited.status_code == 400
    assert "character budget" in request_limited.json()["detail"]


def _write_verified_kokoro_snapshot(
    root: Path,
    *,
    revision: str = "local-rev-1",
    repository: str = "hexgrad/Kokoro-82M",
) -> str:
    """Create a fake-but-hash-verified Kokoro snapshot without importing Kokoro."""
    (root / "voices").mkdir(parents=True)
    assets = {
        "config.json": b'{"vocab": {}}',
        "kokoro-v1_0.pth": b"offline-model-weights",
        "voices/zf_xiaobei.pt": b"offline-voice",
    }
    for relative_name, content in assets.items():
        (root / relative_name).write_bytes(content)
    manifest = {
        "repository": repository,
        "revision": revision,
        "files": {
            relative_name: hashlib.sha256(content).hexdigest()
            for relative_name, content in assets.items()
        },
    }
    manifest_path = root / "eduagent-kokoro-manifest.json"
    manifest_path.write_text(json.dumps(manifest, sort_keys=True), encoding="utf-8")
    return hashlib.sha256(manifest_path.read_bytes()).hexdigest()


def test_kokoro_runtime_requires_verified_local_manifest_and_strips_proxies(
    monkeypatch, tmp_path: Path
) -> None:
    """Local TTS pins the explicit snapshot and forces an offline proxy-free runtime."""
    from app.services.kokoro_tts_service import _verified_offline_environment

    manifest_sha256 = _write_verified_kokoro_snapshot(tmp_path)
    monkeypatch.setenv("KOKORO_MODEL_DIR", str(tmp_path))
    monkeypatch.setenv("KOKORO_MODEL_REVISION", "local-rev-1")
    monkeypatch.setenv("KOKORO_MODEL_MANIFEST_SHA256", manifest_sha256)
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.invalid:8080")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.invalid:8080")
    get_settings.cache_clear()
    env = _verified_offline_environment()
    assert env["HF_HUB_OFFLINE"] == "1"
    assert env["TRANSFORMERS_OFFLINE"] == "1"
    assert env["HF_DATASETS_OFFLINE"] == "1"
    assert env["NO_PROXY"] == "*"
    assert "HTTP_PROXY" not in env and "HTTPS_PROXY" not in env


def test_kokoro_snapshot_loader_uses_startup_verified_assets_not_cache_or_hub(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """A validated snapshot A must not silently switch to B or call HF during load."""
    from app.services.kokoro_tts_service import _verified_kokoro_snapshot
    from scripts import kokoro_cli

    snapshot_a_dir = tmp_path / "snapshot-a"
    snapshot_b_dir = tmp_path / "snapshot-b"
    manifest_a = _write_verified_kokoro_snapshot(snapshot_a_dir, revision="revision-a")
    manifest_b = _write_verified_kokoro_snapshot(snapshot_b_dir, revision="revision-b")
    monkeypatch.setenv("KOKORO_MODEL_DIR", str(snapshot_a_dir))
    monkeypatch.setenv("KOKORO_MODEL_REVISION", "revision-a")
    monkeypatch.setenv("KOKORO_MODEL_MANIFEST_SHA256", manifest_a)
    get_settings.cache_clear()
    snapshot_a = _verified_kokoro_snapshot()

    # Simulate a later environment/cache change. The request path must use the
    # object the sidecar validated at startup, not re-read these settings.
    monkeypatch.setenv("KOKORO_MODEL_DIR", str(snapshot_b_dir))
    monkeypatch.setenv("KOKORO_MODEL_REVISION", "revision-b")
    monkeypatch.setenv("KOKORO_MODEL_MANIFEST_SHA256", manifest_b)
    get_settings.cache_clear()

    captured: dict[str, object] = {}
    hub_calls: list[object] = []

    class FakeModel:
        def __init__(self, **kwargs) -> None:
            captured["model"] = kwargs
            captured["model_instance"] = self

    class FakePipeline:
        def __init__(self, **kwargs) -> None:
            captured["pipeline"] = kwargs

    fake_kokoro = ModuleType("kokoro")
    fake_kokoro.KModel = FakeModel
    fake_kokoro.KPipeline = FakePipeline
    fake_hub = ModuleType("huggingface_hub")

    def forbidden_hub_download(*args, **kwargs):
        hub_calls.append((args, kwargs))
        raise AssertionError("HF download must never be used for a verified local snapshot")

    fake_hub.hf_hub_download = forbidden_hub_download
    monkeypatch.setitem(sys.modules, "kokoro", fake_kokoro)
    monkeypatch.setitem(sys.modules, "huggingface_hub", fake_hub)

    _pipeline, local_voice = kokoro_cli._build_verified_pipeline(
        snapshot=snapshot_a,
        voice="zf_xiaobei",
    )

    assert captured["model"] == {
        "repo_id": "hexgrad/Kokoro-82M",
        "config": str(snapshot_a_dir / "config.json"),
        "model": str(snapshot_a_dir / "kokoro-v1_0.pth"),
    }
    assert captured["pipeline"] == {
        "lang_code": "z",
        "repo_id": "hexgrad/Kokoro-82M",
        "model": captured["model_instance"],
    }
    assert local_voice == str(snapshot_a_dir / "voices" / "zf_xiaobei.pt")
    assert hub_calls == []


def test_kokoro_snapshot_rejects_revision_mismatch_before_loader(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    from app.services.kokoro_tts_service import (
        TtsUnavailableError,
        _verified_kokoro_snapshot,
    )

    manifest_sha256 = _write_verified_kokoro_snapshot(tmp_path, revision="revision-a")
    monkeypatch.setenv("KOKORO_MODEL_DIR", str(tmp_path))
    monkeypatch.setenv("KOKORO_MODEL_REVISION", "revision-b")
    monkeypatch.setenv("KOKORO_MODEL_MANIFEST_SHA256", manifest_sha256)
    get_settings.cache_clear()

    with pytest.raises(TtsUnavailableError, match="revision does not match manifest"):
        _verified_kokoro_snapshot()


def test_kokoro_sidecar_passes_the_startup_verified_snapshot_to_cli(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    """The request path cannot exchange the startup snapshot for a later cache/config."""
    from fastapi.testclient import TestClient

    from app.services import kokoro_tts_sidecar
    from app.services.kokoro_tts_service import _verified_kokoro_snapshot
    from scripts import kokoro_cli

    snapshot_a_dir = tmp_path / "snapshot-a"
    snapshot_b_dir = tmp_path / "snapshot-b"
    manifest_a = _write_verified_kokoro_snapshot(snapshot_a_dir, revision="revision-a")
    manifest_b = _write_verified_kokoro_snapshot(snapshot_b_dir, revision="revision-b")
    monkeypatch.setenv("KOKORO_MODEL_DIR", str(snapshot_a_dir))
    monkeypatch.setenv("KOKORO_MODEL_REVISION", "revision-a")
    monkeypatch.setenv("KOKORO_MODEL_MANIFEST_SHA256", manifest_a)
    get_settings.cache_clear()
    snapshot_a = _verified_kokoro_snapshot()

    captured: dict[str, object] = {}

    def fake_synthesize(text, out_path, voice, speed, *, snapshot):
        captured.update(
            {
                "text": text,
                "voice": voice,
                "speed": speed,
                "snapshot": snapshot,
            }
        )
        Path(out_path).write_bytes(b"RIFF\x24\x00\x00\x00WAVEfmt ")
        return {"status": "generated", "duration_seconds": 1.0}

    monkeypatch.setattr(kokoro_tts_sidecar, "_tts_runtime_enabled", lambda: True)
    monkeypatch.setattr(kokoro_tts_sidecar, "_expected_token", lambda: "internal-test-token")
    monkeypatch.setattr(
        kokoro_tts_sidecar,
        "_configure_verified_offline_runtime",
        lambda: snapshot_a,
    )
    monkeypatch.setattr(kokoro_cli, "_synthesize", fake_synthesize)

    with TestClient(kokoro_tts_sidecar.app) as sidecar_client:
        # The validated object remains authoritative even if process settings
        # point at another snapshot before the request is made.
        monkeypatch.setenv("KOKORO_MODEL_DIR", str(snapshot_b_dir))
        monkeypatch.setenv("KOKORO_MODEL_REVISION", "revision-b")
        monkeypatch.setenv("KOKORO_MODEL_MANIFEST_SHA256", manifest_b)
        get_settings.cache_clear()
        response = sidecar_client.post(
            "/internal/v1/synthesize",
            headers={
                "X-EduAGent-TTS-Token": "internal-test-token",
                "X-EduAGent-TTS-Protocol": "eduagent.kokoro.sidecar.v1",
            },
            json={
                "text": "离线快照测试",
                "voice": "zf_xiaobei",
                "speed": 1.0,
                "request_id": "snapshot-request-1",
            },
        )

    assert response.status_code == 200
    assert captured["snapshot"] is snapshot_a
    assert captured["voice"] == "zf_xiaobei"


# ---------------------------------------------------------------------------
# 迁移往返
# ---------------------------------------------------------------------------


def _run_alembic(db_path: Path, *args: str) -> subprocess.CompletedProcess:
    env = dict(os.environ, DATABASE_URL=f"sqlite:///{db_path.as_posix()}")
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=_BACKEND_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )


def _run_alembic_ok(db_path: Path, *args: str) -> str:
    result = _run_alembic(db_path, *args)
    assert result.returncode == 0, (
        f"alembic {' '.join(args)} failed:\n{result.stdout}\n{result.stderr}"
    )
    return result.stdout + result.stderr


def _tables(db_path: Path) -> set[str]:
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
    return {r[0] for r in rows}


def test_migration_roundtrip_single_head(tmp_path) -> None:
    db = tmp_path / "fresh.db"
    _run_alembic_ok(db, "upgrade", "head")
    out = _run_alembic_ok(db, "heads").strip()
    assert "20260904_0900 (head)" in out
    assert out.count("(head)") == 1
    check = _run_alembic_ok(db, "check")
    assert "No new upgrade operations detected" in check
    assert {"tts_consent", "artifact_deletion_attempt"} <= _tables(db)

    _run_alembic_ok(db, "downgrade", "20260805_1100")
    assert "tts_consent" not in _tables(db)
    _run_alembic_ok(db, "upgrade", "head")
    assert "tts_consent" in _tables(db)
