"""Generic read-aloud TTS (通用内容朗读).

Covers:
- the endpoint refuses unauthenticated calls, disabled features, oversized
  or blank text, and missing consent;
- happy path persists an audio artifact with a nullable course (course-less
  reading from pages like the learning report) and the owner can download it;
- course-scoped requests enforce course access;
- consent withdrawal still deletes read-aloud audio via the shared revoke
  path; mock provider is labelled honestly.
"""

from __future__ import annotations

import sys
from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

_BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

from app.core.config import get_settings
from app.core.security import create_access_token, hash_password
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.course import Course
from app.models.user import UserAccount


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
def client(request, monkeypatch, tmp_path: Path) -> Generator[TestClient, None, None]:
    provider = getattr(request, "param", "siliconflow")
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-tts-readaloud-32bytes")
    monkeypatch.setenv("LLM_PROVIDER", "none")
    monkeypatch.setenv("TTS_ENABLED", "true")
    monkeypatch.setenv("TTS_PROVIDER", provider)
    if provider == "siliconflow":
        monkeypatch.setenv("SILICONFLOW_TTS_API_KEY", "sk-test-tts-key")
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


def _create_user(db: Session, username: str) -> UserAccount:
    user = UserAccount(
        username=username,
        password_hash=hash_password("123456"),
        role="user",
        status="active",
    )
    db.add(user)
    # 提交：StaticPool 共享单连接，不 commit 会在 session 关闭时回滚，
    # 请求内的 get_current_user 将查不到该用户。
    db.commit()
    return user


def _token_for(user: UserAccount) -> str:
    return create_access_token(subject=user.id, role=user.role)


def _grant_consent(client: TestClient, token: str) -> None:
    grant = client.post(
        "/api/v1/tts/consent",
        json={"granted": True},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert grant.status_code == 200


# ---------------------------------------------------------------------------
# gates


def test_read_aloud_requires_auth(client: TestClient):
    response = client.post(
        "/api/v1/tts/read-aloud",
        json={"text": "你好"},
    )
    assert response.status_code == 401


def test_read_aloud_requires_consent(client: TestClient):
    with TestingSessionLocal() as db:
        user = _create_user(db, "readaloud-noconsent")
        token = _token_for(user)

    response = client.post(
        "/api/v1/tts/read-aloud",
        json={"text": "你好课堂"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 403
    assert "consent" in response.json()["detail"]


def test_read_aloud_disabled_returns_feature_disabled(client: TestClient, monkeypatch):
    monkeypatch.setenv("TTS_ENABLED", "false")
    get_settings.cache_clear()
    try:
        with TestingSessionLocal() as db:
            user = _create_user(db, "readaloud-disabled")
            token = _token_for(user)
        response = client.post(
            "/api/v1/tts/read-aloud",
            json={"text": "你好课堂"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 400
        assert "feature_disabled" in response.json()["detail"]
    finally:
        get_settings.cache_clear()


def test_read_aloud_rejects_blank_and_oversized_text(client: TestClient, monkeypatch):
    monkeypatch.setenv("TTS_MAX_CHARS_PER_CALL", "100")
    get_settings.cache_clear()
    try:
        with TestingSessionLocal() as db:
            user = _create_user(db, "readaloud-budget")
            token = _token_for(user)
        _grant_consent(client, token)

        blank = client.post(
            "/api/v1/tts/read-aloud",
            json={"text": "   "},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert blank.status_code == 400

        oversized = client.post(
            "/api/v1/tts/read-aloud",
            json={"text": "长" * 101},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert oversized.status_code == 400
        assert "budget" in oversized.json()["detail"]
    finally:
        get_settings.cache_clear()


@pytest.mark.parametrize("client", ["mock"], indirect=True)
def test_read_aloud_rejects_unsupported_provider(client: TestClient, monkeypatch):
    # mock fixture grants a working config, then we flip the provider to none:
    # a config without any read-aloud backend must be refused, never degraded.
    monkeypatch.setenv("TTS_PROVIDER", "none")
    get_settings.cache_clear()
    try:
        with TestingSessionLocal() as db:
            user = _create_user(db, "readaloud-provider")
            token = _token_for(user)
        _grant_consent(client, token)
        response = client.post(
            "/api/v1/tts/read-aloud",
            json={"text": "你好课堂"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert response.status_code == 400
        assert "feature_disabled" in response.json()["detail"]
    finally:
        get_settings.cache_clear()


# ---------------------------------------------------------------------------
# happy paths


def test_read_aloud_happy_path_course_less_artifact_and_owner_download(
    client: TestClient, monkeypatch
):
    from app.api.v1 import tts as tts_api
    from app.models.export_artifact import ExportArtifact

    monkeypatch.setattr(
        tts_api,
        "synthesize_siliconflow_speech",
        lambda text, **_: b"ID3audio-bytes",
    )

    with TestingSessionLocal() as db:
        user = _create_user(db, "readaloud-happy")
        token = _token_for(user)
        user_id = user.id

    _grant_consent(client, token)
    audio = client.post(
        "/api/v1/tts/read-aloud",
        json={"text": "这是学情报告的朗读内容。", "context": "learning-report"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert audio.status_code == 200, audio.text
    data = audio.json()["data"][0]
    assert data["provider"] == "siliconflow"
    assert data["download_url"].startswith("/api/v1/courses/exports/")
    assert data["action_id"].startswith("read-aloud:")

    with TestingSessionLocal() as db:
        row = db.query(ExportArtifact).filter_by(owner_user_id=user_id).one()
        assert row.artifact_kind == "audio"
        assert row.course_id is None
        assert row.status == "generated"

    # Owner downloads a course-less artifact without a course-visibility pass.
    download = client.get(
        data["download_url"],
        headers={"Authorization": f"Bearer {token}"},
    )
    assert download.status_code == 200
    assert download.content == b"ID3audio-bytes"


def test_read_aloud_download_denied_for_other_user(client: TestClient, monkeypatch):
    from app.api.v1 import tts as tts_api

    monkeypatch.setattr(
        tts_api,
        "synthesize_siliconflow_speech",
        lambda text, **_: b"ID3audio-bytes",
    )

    with TestingSessionLocal() as db:
        user = _create_user(db, "readaloud-owner")
        other = _create_user(db, "readaloud-other")
        token = _token_for(user)
        other_token = _token_for(other)

    _grant_consent(client, token)
    audio = client.post(
        "/api/v1/tts/read-aloud",
        json={"text": "私人朗读内容"},
        headers={"Authorization": f"Bearer {token}"},
    )
    download_url = audio.json()["data"][0]["download_url"]

    denied = client.get(
        download_url,
        headers={"Authorization": f"Bearer {other_token}"},
    )
    assert denied.status_code == 403


def test_read_aloud_with_course_enforces_access(client: TestClient):
    with TestingSessionLocal() as db:
        user = _create_user(db, "readaloud-course")
        token = _token_for(user)

    _grant_consent(client, token)
    response = client.post(
        "/api/v1/tts/read-aloud",
        json={"text": "你好课堂", "course_id": 999},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 404


def test_read_aloud_with_course_persists_course_id(client: TestClient, monkeypatch):
    from app.api.v1 import tts as tts_api
    from app.models.export_artifact import ExportArtifact

    monkeypatch.setattr(
        tts_api,
        "synthesize_siliconflow_speech",
        lambda text, **_: b"ID3audio-bytes",
    )

    with TestingSessionLocal() as db:
        user = _create_user(db, "readaloud-scoped")
        token = _token_for(user)
        course = Course(
            user_id=user.id,
            title="朗读课程",
            domain="AI",
            topic="RAG",
            difficulty="中级",
            summary="s",
            status="published",
        )
        db.add(course)
        db.flush()
        db.commit()
        course_id = course.id
        user_id = user.id

    _grant_consent(client, token)
    audio = client.post(
        "/api/v1/tts/read-aloud",
        json={"text": "课程页朗读", "course_id": course_id},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert audio.status_code == 200
    with TestingSessionLocal() as db:
        row = db.query(ExportArtifact).filter_by(owner_user_id=user_id).one()
        assert row.course_id == course_id


# ---------------------------------------------------------------------------
# revocation + provider honesty


@pytest.mark.parametrize("client", ["mock"], indirect=True)
def test_read_aloud_mock_provider_is_labelled(client: TestClient):
    with TestingSessionLocal() as db:
        user = _create_user(db, "readaloud-mock")
        token = _token_for(user)
    _grant_consent(client, token)

    audio = client.post(
        "/api/v1/tts/read-aloud",
        json={"text": "演示朗读"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert audio.status_code == 200
    assert audio.json()["data"][0]["provider"] == "mock"


def test_read_aloud_revocation_deletes_audio(client: TestClient, monkeypatch):
    from app.api.v1 import tts as tts_api
    from app.models.export_artifact import ExportArtifact

    monkeypatch.setattr(
        tts_api,
        "synthesize_siliconflow_speech",
        lambda text, **_: b"ID3audio-bytes",
    )

    with TestingSessionLocal() as db:
        user = _create_user(db, "readaloud-revoke")
        token = _token_for(user)
        user_id = user.id

    _grant_consent(client, token)
    audio = client.post(
        "/api/v1/tts/read-aloud",
        json={"text": "将被撤回的朗读"},
        headers={"Authorization": f"Bearer {token}"},
    )
    download_url = audio.json()["data"][0]["download_url"]

    revoke = client.post(
        "/api/v1/tts/consent",
        json={"granted": False},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert revoke.status_code == 200

    with TestingSessionLocal() as db:
        rows = db.query(ExportArtifact).filter_by(owner_user_id=user_id).all()
        assert rows and all(r.status == "deleted" for r in rows)
    assert (
        client.get(download_url, headers={"Authorization": f"Bearer {token}"}).status_code
        == 404
    )
