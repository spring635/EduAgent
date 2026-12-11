from collections.abc import Generator
from types import SimpleNamespace

from fastapi.testclient import TestClient
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings
from app.core.security import create_access_token
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models import Course, LearningEvent, UserAccount


engine = create_engine(
    "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
)
SessionLocal = sessionmaker(bind=engine, class_=Session, future=True)


def _authority():
    chunk = SimpleNamespace(
        knowledge_base_id="task7-test-kb",
        knowledge_base_version="v1",
        chunk_id="rag-chunk",
        chunk_version="a" * 64,
        source_path="private/internal/rag.md",
        heading_path=["RAG"],
        occurrence_index=1,
        identity_version="markdown-heading-v3",
        parser_version="markdown-heading-v2",
        source_version="v1",
        content_sha256="b" * 64,
        document_title="RAG Guide",
        heading="RAG",
        excerpt="RAG retrieves verified knowledge before generating a response.",
        verification_reasons=(),
        verification_status="verified",
        to_dict=lambda: {"chunk_id": "rag-chunk"},
    )
    result = SimpleNamespace(
        manifest_status="verified",
        retrieved_chunks=[chunk],
        knowledge_base_id="task7-test-kb",
        knowledge_base_version="v1",
        manifest_reasons=(),
        query="what is RAG",
        knowledge_insufficient=False,
        supported_required_points=(),
        missing_required_points=(),
    )
    return SimpleNamespace(
        search=lambda **_kwargs: result,
        resolve_selector=lambda _selector: chunk,
    )


@pytest.fixture()
def client(monkeypatch) -> Generator[TestClient, None, None]:
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-tutor-api-32-bytes")
    get_settings.cache_clear()
    monkeypatch.setattr(
        "app.services.tutor_service.database_knowledge_authority",
        lambda _db: _authority(),
    )
    monkeypatch.setattr(
        "app.services.tutor_service._course_has_grounded_evidence",
        lambda _db, *, course: course.title == "RAG",
    )
    Base.metadata.create_all(bind=engine)

    def override_get_db() -> Generator[Session, None, None]:
        with SessionLocal() as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db, None)
        Base.metadata.drop_all(bind=engine)
        get_settings.cache_clear()


def _seed_course() -> tuple[UserAccount, Course]:
    with SessionLocal() as db:
        user = UserAccount(username="owner", password_hash="x", role="user", status="active")
        db.add(user)
        db.flush()
        course = Course(user_id=user.id, title="RAG", domain="RAG", status="published")
        db.add(course)
        db.commit()
        db.refresh(user)
        db.refresh(course)
        db.expunge_all()
        return user, course


def _auth(user: UserAccount) -> dict[str, str]:
    return {"Authorization": f"Bearer {create_access_token(user.id, user.role)}"}


def test_tutor_api_requires_login(client: TestClient):
    response = client.post(
        "/api/v1/courses/1/tutor/messages",
        json={"question": "What is RAG?", "client_request_id": "one"},
    )
    assert response.status_code == 401


def test_tutor_api_replays_and_does_not_expose_internal_citation_fields(client: TestClient):
    user, course = _seed_course()
    payload = {"question": "What is RAG?", "client_request_id": "one"}
    headers = _auth(user)

    created = client.post(f"/api/v1/courses/{course.id}/tutor/messages", json=payload, headers=headers)
    assert created.status_code == 200
    data = created.json()["data"]
    assert data["request"]["status"] == "fallback"
    citation = data["answer"]["citations"][0]
    assert set(citation) == {
        "citation_id", "document_title", "heading", "excerpt", "source_label",
        "knowledge_base_version", "verification_status",
    }
    assert "source_path" not in created.text
    assert "content_sha256" not in created.text
    with SessionLocal() as db:
        interaction = db.scalar(
            select(LearningEvent).where(
                LearningEvent.event_type == "tutor_interaction"
            )
        )
    assert interaction is not None
    assert interaction.event_payload["request_id"] == data["request"]["id"]
    assert "What is RAG?" not in str(interaction.event_payload)

    replayed = client.post(f"/api/v1/courses/{course.id}/tutor/messages", json=payload, headers=headers)
    assert replayed.status_code == 200
    assert replayed.headers["Idempotency-Replayed"] == "true"
    assert replayed.json()["data"]["request"]["replayed"] is True


def test_tutor_api_lists_reads_and_scrubs_session(client: TestClient):
    user, course = _seed_course()
    headers = _auth(user)
    created = client.post(
        f"/api/v1/courses/{course.id}/tutor/messages",
        json={"question": "What is RAG?", "client_request_id": "one"},
        headers=headers,
    ).json()["data"]
    session_id = created["session"]["id"]

    listed = client.get(f"/api/v1/courses/{course.id}/tutor/sessions", headers=headers)
    assert listed.status_code == 200
    assert listed.json()["data"]["total"] == 1
    detail = client.get(f"/api/v1/tutor/sessions/{session_id}", headers=headers)
    assert detail.status_code == 200
    assert detail.json()["data"]["messages"]["total"] == 2

    deleted = client.delete(f"/api/v1/tutor/sessions/{session_id}", headers=headers)
    assert deleted.status_code == 200
    assert deleted.json()["data"]["content_purged"] is True
    with SessionLocal() as db:
        interaction = db.scalar(
            select(LearningEvent).where(LearningEvent.event_type == "tutor_interaction")
        )
    assert interaction is not None
    assert interaction.tutor_message_id is None
    assert client.get(f"/api/v1/tutor/sessions/{session_id}", headers=headers).status_code == 404


def test_tutor_api_rate_limit_exposes_retry_after(client: TestClient, monkeypatch):
    monkeypatch.setenv("TUTOR_USER_REQUESTS_PER_MINUTE", "1")
    get_settings.cache_clear()
    user, course = _seed_course()
    headers = _auth(user)
    first = client.post(
        f"/api/v1/courses/{course.id}/tutor/messages",
        json={"question": "What is RAG?", "client_request_id": "one"},
        headers=headers,
    )
    assert first.status_code == 200
    limited = client.post(
        f"/api/v1/courses/{course.id}/tutor/messages",
        json={"question": "How does RAG work?", "client_request_id": "two"},
        headers=headers,
    )
    assert limited.status_code == 429
    # The header expresses the remaining portion of a rolling one-minute
    # window.  The two HTTP requests are not clock-frozen, so a response that
    # is produced a little later may correctly advertise 59 rather than 60.
    retry_after = int(limited.headers["Retry-After"])
    assert 1 <= retry_after <= 60
    assert limited.json()["error"]["error_code"] == "tutor_rate_limited"


def test_tutor_api_validation_never_echoes_question_content(client: TestClient):
    user, course = _seed_course()
    secret_question = "private tutor question must not appear in validation output"

    response = client.post(
        f"/api/v1/courses/{course.id}/tutor/messages",
        json={"question": secret_question, "client_request_id": ""},
        headers=_auth(user),
    )

    assert response.status_code == 422
    assert response.json()["error"]["error_code"] == "request_validation_error"
    assert secret_question not in response.text
