from collections.abc import Generator

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings
from app.db.base import Base
from app.db.session import get_db
from app.main import app


engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
    future=True,
)
TestingSessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=engine,
    class_=Session,
    future=True,
)


@pytest.fixture()
def client(monkeypatch) -> Generator[TestClient, None, None]:
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-voice-output-32-bytes")
    monkeypatch.setenv("ACCESS_TOKEN_EXPIRE_MINUTES", "120")
    monkeypatch.setenv("VOICE_PROVIDER", "mock")
    get_settings.cache_clear()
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


def _login_user(client: TestClient, username: str = "voice-output-user") -> str:
    client.post(
        "/api/v1/auth/register",
        json={"username": username, "password": "123456"},
    )
    response = client.post(
        "/api/v1/auth/login",
        json={"account": username, "password": "123456"},
    )
    return response.json()["data"]["access_token"]


def _payload() -> dict[str, object]:
    return {
        "text": "本章我们将学习 Python 数据分析的基础概念。",
        "voice_style": "standard",
        "speed": 1.0,
    }


def test_agents_voice_generate_endpoint_returns_mock_result(client: TestClient):
    token = _login_user(client)

    response = client.post(
        "/api/v1/agents/voice/generate",
        json=_payload(),
        headers={
            "Authorization": f"Bearer {token}",
            "X-Request-ID": "voice-output-trace-id",
        },
    )
    body = response.json()
    data = body["data"]

    assert response.status_code == 200
    assert body["code"] == 200
    assert body["message"] == "success"
    assert body["trace_id"] == "voice-output-trace-id"
    assert data == {
        "status": "mocked",
        "audio_url": "",
        "audio_file_path": "",
        "duration_seconds": 0,
        "message": "当前使用 mock 语音输出，未生成真实音频。",
        "source": "mock",
    }


def test_agents_voice_generate_endpoint_returns_none_result(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("VOICE_PROVIDER", "none")
    get_settings.cache_clear()

    token = _login_user(client, username="voice-output-none-user")
    response = client.post(
        "/api/v1/agents/voice/generate",
        json=_payload(),
        headers={"Authorization": f"Bearer {token}"},
    )
    data = response.json()["data"]

    assert response.status_code == 200
    assert data["status"] == "skipped"
    assert data["audio_url"] == ""
    assert data["audio_file_path"] == ""
    assert data["source"] == "none"


def test_agents_voice_generate_endpoint_returns_fallback_for_local_tts(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    monkeypatch.setenv("VOICE_PROVIDER", "local_tts")
    get_settings.cache_clear()

    token = _login_user(client, username="voice-output-local-tts-user")
    response = client.post(
        "/api/v1/agents/voice/generate",
        json=_payload(),
        headers={"Authorization": f"Bearer {token}"},
    )
    data = response.json()["data"]

    assert response.status_code == 200
    assert data == {
        "status": "failed_fallback",
        "audio_url": "",
        "audio_file_path": "",
        "duration_seconds": 0,
        "message": "语音输出暂不可用，已跳过。",
        "source": "fallback",
    }


def test_agents_voice_generate_endpoint_requires_login(client: TestClient):
    response = client.post(
        "/api/v1/agents/voice/generate",
        json=_payload(),
        headers={"X-Request-ID": "voice-output-no-token-trace-id"},
    )

    assert response.status_code == 401
    assert response.json() == {
        "code": 401,
        "message": "unauthorized",
        "error": {},
        "trace_id": "voice-output-no-token-trace-id",
    }
