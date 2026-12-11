"""Stage 14C Course→Knowledge binding administration contract tests.

The binding is deliberately separate from STORM note generation: only an
administrator may select an already released, currently active knowledge
lineage for a course.  Callers never get to set binding status, version or
actor truth themselves.
"""

from __future__ import annotations

from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings
from app.core.security import hash_password
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.admin_audit import AdminAuditLog
from app.models.content_release import ContentReleasePointer
from app.models.course import Course
from app.models.knowledge import KnowledgeIndexPointer
from app.models.storm import CourseKnowledgeBinding, StormResearchRun
from app.models.user import UserAccount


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
    monkeypatch.setenv("SECRET_KEY", "course-binding-admin-test-secret-key-32")
    monkeypatch.setenv("LLM_PROVIDER", "none")
    monkeypatch.setenv("EMBEDDING_PROVIDER", "none")
    monkeypatch.setenv("RERANKER_PROVIDER", "none")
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


def _seed_accounts() -> None:
    with TestingSessionLocal() as db:
        db.add_all(
            [
                UserAccount(
                    username="binding-admin",
                    password_hash=hash_password("123456"),
                    role="admin",
                    status="active",
                ),
                UserAccount(
                    username="binding-learner",
                    password_hash=hash_password("123456"),
                    role="user",
                    status="active",
                ),
            ]
        )
        db.commit()


def _token(client: TestClient, *, username: str) -> str:
    response = client.post(
        "/api/v1/auth/login",
        json={"account": username, "password": "123456"},
    )
    assert response.status_code == 200, response.text
    return str(response.json()["data"]["access_token"])


def _create_course() -> int:
    with TestingSessionLocal() as db:
        learner = db.scalar(
            select(UserAccount).where(UserAccount.username == "binding-learner")
        )
        assert learner is not None
        course = Course(
            user_id=learner.id,
            title="RAG 受控知识课程",
            domain="rag",
            status="draft",
        )
        db.add(course)
        db.commit()
        return int(course.id)


def _prepare_active_release(client: TestClient, headers: dict[str, str]) -> int:
    """Build the exact active document → index → release lineage."""

    response = client.post(
        "/api/v1/admin/knowledge/ingest",
        files={
            "file": (
                "binding-rag.md",
                b"# RAG\n\nRetrieval grounded generation needs verified chunks.",
                "text/markdown",
            )
        },
        data={
            "knowledge_base_id": "binding-kb",
            "knowledge_base_version": "kb-v1",
            "data_scope": "test",
        },
        headers=headers,
    )
    assert response.status_code == 200, response.text
    response = client.post(
        "/api/v1/admin/knowledge/index/build",
        data={
            "knowledge_base_id": "binding-kb",
            "data_scope": "test",
            "index_key": "binding-default",
        },
        headers=headers,
    )
    assert response.status_code == 200, response.text
    index_id = int(response.json()["data"]["index_version_id"])
    response = client.post(
        f"/api/v1/admin/knowledge/index/{index_id}/validate",
        headers=headers,
    )
    assert response.status_code == 200, response.text
    response = client.post(
        f"/api/v1/admin/knowledge/index/{index_id}/activate",
        data={
            "knowledge_base_id": "binding-kb",
            "data_scope": "test",
            "index_key": "binding-default",
            "expected_revision": "0",
        },
        headers=headers,
    )
    assert response.status_code == 200, response.text
    response = client.post(
        "/api/v1/admin/knowledge/release",
        data={
            "knowledge_base_id": "binding-kb",
            "knowledge_base_version": "kb-v1",
            "data_scope": "test",
            "index_version_id": str(index_id),
            "expected_revision": "0",
        },
        headers=headers,
    )
    assert response.status_code == 200, response.text
    return index_id


def _payload(course_id: int, index_id: int, *, expected_revision: int) -> dict[str, object]:
    return {
        "course_id": course_id,
        "knowledge_base_id": "binding-kb",
        "knowledge_base_version": "kb-v1",
        "index_version_id": index_id,
        "data_scope": "test",
        "expected_revision": expected_revision,
    }


def test_course_binding_is_admin_only_and_rejects_client_supplied_truth(
    client: TestClient,
) -> None:
    _seed_accounts()
    admin_headers = {"Authorization": f"Bearer {_token(client, username='binding-admin')}"}
    learner_headers = {
        "Authorization": f"Bearer {_token(client, username='binding-learner')}"
    }
    course_id = _create_course()
    index_id = _prepare_active_release(client, admin_headers)
    request = _payload(course_id, index_id, expected_revision=0)

    response = client.get(
        f"/api/v1/admin/knowledge/course-bindings/{course_id}/status",
        params={"data_scope": "test"},
        headers=learner_headers,
    )
    assert response.status_code == 403

    response = client.post(
        "/api/v1/admin/knowledge/course-bindings",
        json=request,
        headers=learner_headers,
    )
    assert response.status_code == 403

    # ``status`` / version / actor are server-derived fields, not caller truth.
    response = client.post(
        "/api/v1/admin/knowledge/course-bindings",
        json={
            **request,
            "status": "active",
            "binding_version": 999,
            "bound_by_user_id": 999,
            "execution_mode": "real_provider",
        },
        headers=admin_headers,
    )
    assert response.status_code == 422
    assert response.json()["error"]["error_code"] == "request_validation_error"

    # Formal is a supported scope, but a test-scoped index can never be
    # relabelled as formal.  The service must fail closed before a binding row
    # is written; a separately sealed formal release/index is required.
    response = client.post(
        "/api/v1/admin/knowledge/course-bindings",
        json={**request, "data_scope": "formal"},
        headers=admin_headers,
    )
    assert response.status_code == 409
    assert (
        response.json()["error"]["error_code"]
        == "course_knowledge_binding_index_scope_mismatch"
    )


def test_course_binding_is_exact_cas_versioned_and_keeps_history(
    client: TestClient,
) -> None:
    _seed_accounts()
    admin_headers = {"Authorization": f"Bearer {_token(client, username='binding-admin')}"}
    course_id = _create_course()
    index_id = _prepare_active_release(client, admin_headers)

    response = client.get(
        f"/api/v1/admin/knowledge/course-bindings/{course_id}/status",
        params={"data_scope": "test"},
        headers=admin_headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["binding_revision"] == 0
    assert response.json()["data"]["active_binding"] is None
    assert response.json()["data"]["authority_valid"] is False

    response = client.post(
        "/api/v1/admin/knowledge/course-bindings",
        json=_payload(course_id, index_id, expected_revision=0),
        headers=admin_headers,
    )
    assert response.status_code == 200, response.text
    first = response.json()["data"]
    assert first["course_id"] == course_id
    assert first["knowledge_base_id"] == "binding-kb"
    assert first["knowledge_base_version"] == "kb-v1"
    assert first["index_version_id"] == index_id
    assert first["data_scope"] == "test"
    assert first["binding_version"] == 1
    assert first["status"] == "active"
    assert first["authority"]["content_release"]["is_active"] is True

    # A stale CAS cannot overwrite the active binding or create history.
    response = client.post(
        "/api/v1/admin/knowledge/course-bindings",
        json=_payload(course_id, index_id, expected_revision=0),
        headers=admin_headers,
    )
    assert response.status_code == 409
    assert response.json()["error"]["error_code"] == "course_knowledge_binding_revision_conflict"

    # A deliberate replacement appends a new active revision and retires only
    # the prior row, preserving the complete authorization history.
    response = client.post(
        "/api/v1/admin/knowledge/course-bindings",
        json=_payload(course_id, index_id, expected_revision=1),
        headers=admin_headers,
    )
    assert response.status_code == 200, response.text
    second = response.json()["data"]
    assert second["binding_version"] == 2
    assert second["status"] == "active"

    response = client.get(
        f"/api/v1/admin/knowledge/course-bindings/{course_id}/status",
        params={"data_scope": "test"},
        headers=admin_headers,
    )
    assert response.status_code == 200, response.text
    current = response.json()["data"]
    assert current["binding_revision"] == 2
    assert current["active_binding"]["id"] == second["id"]
    assert current["active_binding"]["binding_version"] == 2
    assert current["authority_valid"] is True

    with TestingSessionLocal() as db:
        bindings = list(
            db.scalars(
                select(CourseKnowledgeBinding)
                .where(
                    CourseKnowledgeBinding.course_id == course_id,
                    CourseKnowledgeBinding.data_scope == "test",
                )
                .order_by(CourseKnowledgeBinding.binding_version)
            )
        )
        assert [(row.binding_version, row.status) for row in bindings] == [
            (1, "retired"),
            (2, "active"),
        ]
        assert bindings[0].retired_at is not None
        assert bindings[1].bound_by_user_id is not None
        audit = list(
            db.scalars(
                select(AdminAuditLog).where(
                    AdminAuditLog.permission == "admin.knowledge.course_binding"
                )
            )
        )
        assert len(audit) == 2
        assert all(row.provider_called is False for row in audit)


def test_course_binding_rejects_fake_release_version_and_lost_active_index(
    client: TestClient,
) -> None:
    _seed_accounts()
    admin_headers = {"Authorization": f"Bearer {_token(client, username='binding-admin')}"}
    course_id = _create_course()
    index_id = _prepare_active_release(client, admin_headers)

    response = client.post(
        "/api/v1/admin/knowledge/course-bindings",
        json=_payload(course_id + 999_999, index_id, expected_revision=0),
        headers=admin_headers,
    )
    assert response.status_code == 404
    assert response.json()["error"]["error_code"] == "course_knowledge_binding_course_not_found"

    response = client.post(
        "/api/v1/admin/knowledge/course-bindings",
        json={
            **_payload(course_id, index_id, expected_revision=0),
            "knowledge_base_version": "forged-v999",
        },
        headers=admin_headers,
    )
    assert response.status_code == 409
    assert response.json()["error"]["error_code"] == "course_knowledge_binding_release_mismatch"

    # Losing the active index pointer invalidates the formerly released route;
    # the binding write must fail closed instead of trusting a bare index id.
    from app.models.knowledge import KnowledgeIndexPointer

    with TestingSessionLocal() as db:
        pointer = db.scalar(select(KnowledgeIndexPointer))
        assert pointer is not None
        pointer.active_index_version_id = None
        db.commit()
    response = client.post(
        "/api/v1/admin/knowledge/course-bindings",
        json=_payload(course_id, index_id, expected_revision=0),
        headers=admin_headers,
    )
    assert response.status_code == 409
    assert response.json()["error"]["error_code"] == "course_knowledge_binding_index_not_active"


def test_storm_fails_closed_when_a_previously_bound_release_is_revoked(
    client: TestClient, monkeypatch
) -> None:
    """A persisted binding is not a permanent retrieval grant after revoke."""

    _seed_accounts()
    admin_headers = {"Authorization": f"Bearer {_token(client, username='binding-admin')}"}
    course_id = _create_course()
    index_id = _prepare_active_release(client, admin_headers)
    response = client.post(
        "/api/v1/admin/knowledge/course-bindings",
        json=_payload(course_id, index_id, expected_revision=0),
        headers=admin_headers,
    )
    assert response.status_code == 200, response.text

    with TestingSessionLocal() as db:
        pointer = db.scalar(select(ContentReleasePointer))
        assert pointer is not None
        pointer.active_release_id = None
        db.commit()

    response = client.get(
        f"/api/v1/admin/knowledge/course-bindings/{course_id}/status",
        params={"data_scope": "test"},
        headers=admin_headers,
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["authority_valid"] is False

    monkeypatch.setenv("STORM_ENABLED", "true")
    monkeypatch.setenv("LLM_PROVIDER", "none")
    get_settings.cache_clear()
    response = client.post(
        "/api/v1/storm/notes",
        json={
            "course_id": course_id,
            "topic": "受控 RAG 检索",
            "data_scope": "test",
        },
        headers=admin_headers,
    )
    assert response.status_code == 200, response.text
    note = response.json()["data"]["note"]
    assert note["knowledge_insufficient"] is True
    assert note["knowledge_binding_status"] == "missing"
    assert all(section["chunk_refs"] == [] for section in note["sections"])
    with TestingSessionLocal() as db:
        run = db.scalar(select(StormResearchRun))
        assert run is not None
        assert run.course_knowledge_binding_id is None
        assert run.status == "knowledge_insufficient"


def test_storm_fails_closed_when_a_previously_bound_index_pointer_moves(
    client: TestClient, monkeypatch
) -> None:
    """An active binding also loses authority when its active index moves."""

    _seed_accounts()
    admin_headers = {"Authorization": f"Bearer {_token(client, username='binding-admin')}"}
    course_id = _create_course()
    index_id = _prepare_active_release(client, admin_headers)
    response = client.post(
        "/api/v1/admin/knowledge/course-bindings",
        json=_payload(course_id, index_id, expected_revision=0),
        headers=admin_headers,
    )
    assert response.status_code == 200, response.text

    with TestingSessionLocal() as db:
        pointer = db.scalar(select(KnowledgeIndexPointer))
        assert pointer is not None
        pointer.active_index_version_id = None
        db.commit()

    monkeypatch.setenv("STORM_ENABLED", "true")
    monkeypatch.setenv("LLM_PROVIDER", "none")
    get_settings.cache_clear()
    response = client.post(
        "/api/v1/storm/notes",
        json={
            "course_id": course_id,
            "topic": "受控 RAG 索引",
            "data_scope": "test",
        },
        headers=admin_headers,
    )
    assert response.status_code == 200, response.text
    note = response.json()["data"]["note"]
    assert note["knowledge_insufficient"] is True
    assert note["knowledge_binding_status"] == "missing"
    with TestingSessionLocal() as db:
        run = db.scalar(select(StormResearchRun))
        assert run is not None
        assert run.course_knowledge_binding_id is None
        assert run.status == "knowledge_insufficient"
