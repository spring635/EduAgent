"""Phase 3.3 immersive slide narration (decision G, SiliconFlow cloud TTS).

Covers:
- config accepts ``TTS_PROVIDER=siliconflow`` and requires its API key;
- the synthesis service posts to /v1/audio/speech and returns mp3 bytes
  (mocked transport), failing loudly on provider errors;
- the slide speech-audio endpoint: feature gates, consent gate, happy path
  artifact creation, and automatic revocation deletion via the existing
  consent withdrawal path.
"""

from __future__ import annotations

import sys
from collections.abc import Generator
from pathlib import Path
from types import SimpleNamespace

import httpx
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
from app.models.course import Course, CourseSlide
from app.models.user import UserAccount
from app.services import siliconflow_tts_service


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
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-tts-slide-32-bytes-ok")
    monkeypatch.setenv("LLM_PROVIDER", "none")
    monkeypatch.setenv("TTS_ENABLED", "true")
    monkeypatch.setenv("TTS_PROVIDER", "siliconflow")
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
    db.flush()
    return user


def _token_for(user: UserAccount) -> str:
    return create_access_token(subject=user.id, role=user.role)


def _seed_course_with_slide(db: Session, user: UserAccount) -> tuple[int, int]:
    course = Course(
        user_id=user.id,
        title="沉浸页配音课",
        domain="AI",
        topic="RAG",
        difficulty="中级",
        summary="s",
        status="published",
    )
    db.add(course)
    db.flush()
    slide = CourseSlide(
        course_id=course.id,
        slide_no=1,
        title="检索增强生成基础",
        content_md="## 要点\n\nRAG 先检索后生成。\n\n```python\nprint('hi')\n```\n",
        layout_type="content",
    )
    db.add(slide)
    db.commit()
    return course.id, slide.slide_no


# ---------------------------------------------------------------------------
# config contract

def test_config_accepts_siliconflow_provider_and_requires_key(monkeypatch):
    monkeypatch.setenv("TTS_ENABLED", "true")
    monkeypatch.setenv("TTS_PROVIDER", "siliconflow")
    monkeypatch.delenv("SILICONFLOW_TTS_API_KEY", raising=False)
    get_settings.cache_clear()
    try:
        with pytest.raises(Exception):
            get_settings()
        monkeypatch.setenv("SILICONFLOW_TTS_API_KEY", "sk-x")
        get_settings.cache_clear()
        settings = get_settings()
        assert settings.tts_provider == "siliconflow"
        assert settings.siliconflow_tts_model
        assert settings.siliconflow_tts_base_url.startswith("https://")
    finally:
        get_settings.cache_clear()


# ---------------------------------------------------------------------------
# service contract

def _settings_stub() -> SimpleNamespace:
    return SimpleNamespace(
        siliconflow_tts_api_key="sk-test",
        siliconflow_tts_base_url="https://api.siliconflow.cn",
        siliconflow_tts_model="MiMo-V2.5-TTS",
        siliconflow_tts_voice="",
        siliconflow_tts_timeout_seconds=5,
    )


def test_synthesize_posts_speech_request_and_returns_bytes():
    captured: dict = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("Authorization")
        captured["body"] = request.read()
        return httpx.Response(200, content=b"ID3mp3bytes")

    transport = httpx.MockTransport(handler)
    out = siliconflow_tts_service.synthesize_speech(
        "你好课堂",
        settings=_settings_stub(),
        transport=transport,
    )
    assert out == b"ID3mp3bytes"
    assert captured["url"].endswith("/v1/audio/speech")
    assert captured["auth"] == "Bearer sk-test"
    body = json.loads(captured["body"]) if (json := __import__("json")) else {}
    assert body["model"] == "MiMo-V2.5-TTS"
    assert body["input"] == "你好课堂"
    assert body["response_format"] == "mp3"


def test_synthesize_fails_loudly_on_provider_error():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(429, text="rate limited")

    with pytest.raises(siliconflow_tts_service.SiliconFlowTtsError):
        siliconflow_tts_service.synthesize_speech(
            "你好", settings=_settings_stub(), transport=httpx.MockTransport(handler),
        )


def test_synthesize_rejects_empty_text():
    with pytest.raises(siliconflow_tts_service.SiliconFlowTtsError):
        siliconflow_tts_service.synthesize_speech("   ", settings=_settings_stub())


# ---------------------------------------------------------------------------
# endpoint contract

def test_slide_audio_requires_consent(client: TestClient):
    with TestingSessionLocal() as db:
        user = _create_user(db, "tts-slide-user")
        token = _token_for(user)
        course_id, slide_no = _seed_course_with_slide(db, user)

    response = client.post(
        f"/api/v1/tts/courses/{course_id}/slides/{slide_no}/speech-audio",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 403
    assert "consent" in response.json()["detail"]


def test_slide_audio_happy_path_creates_artifact_and_revocation_deletes_it(
    client: TestClient,
    monkeypatch,
):
    from app.api.v1 import tts as tts_api

    monkeypatch.setattr(
        tts_api,
        "synthesize_siliconflow_speech",
        lambda text, **_: b"ID3audio-bytes",
    )

    with TestingSessionLocal() as db:
        user = _create_user(db, "tts-slide-happy")
        token = _token_for(user)
        course_id, slide_no = _seed_course_with_slide(db, user)
        user_id = user.id

    grant = client.post(
        "/api/v1/tts/consent",
        json={"granted": True},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert grant.status_code == 200

    audio = client.post(
        f"/api/v1/tts/courses/{course_id}/slides/{slide_no}/speech-audio",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert audio.status_code == 200, audio.text
    data = audio.json()["data"][0]
    assert data["provider"] == "siliconflow"
    assert data["download_url"].startswith("/api/v1/courses/exports/")

    # 撤回同意即删音频：existing revoke path marks artifacts deleted.
    revoke = client.post(
        "/api/v1/tts/consent",
        json={"granted": False},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert revoke.status_code == 200

    from app.models.export_artifact import ExportArtifact

    with TestingSessionLocal() as db:
        rows = (
            db.query(ExportArtifact)
            .filter(ExportArtifact.owner_user_id == user_id)
            .all()
        )
        assert rows and all(r.status == "deleted" for r in rows)


def test_slide_audio_unknown_slide_404(client: TestClient):
    with TestingSessionLocal() as db:
        user = _create_user(db, "tts-slide-404")
        token = _token_for(user)
        course_id, _ = _seed_course_with_slide(db, user)

    client.post(
        "/api/v1/tts/consent",
        json={"granted": True},
        headers={"Authorization": f"Bearer {token}"},
    )
    response = client.post(
        f"/api/v1/tts/courses/{course_id}/slides/999/speech-audio",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 404
