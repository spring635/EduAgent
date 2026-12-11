"""Stage 12B controlled administration write-surface tests.

Covers: permission boundary (non-admin 403 on every write endpoint),
generation-task cancellation idempotency and state conflicts, user
status/role changes with optimistic locking and self/last-admin protection,
knowledge ingestion idempotency, index build/validate/activate/rollback
state machine, content publish/revoke history preservation (append-only,
never overwrites), audit-log entries on every write, and Seed/scope
labelling.
"""

from __future__ import annotations

from collections.abc import Generator
from decimal import Decimal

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
from app.models.content_release import ContentRelease, ContentReleasePointer
from app.models.generation import GenerationTask
from app.models.user import UserAccount
from app.services.knowledge_parsers import parse_document
from evals.report import attach_test_evidence_attestation, canonical_report_sha256


EVAL_TEST_SIGNING_KEY = "stage13-admin-import-test-signing-key"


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
    monkeypatch.setenv("SECRET_KEY", "stage12b-test-secret-key-32-bytes")
    monkeypatch.setenv("LLM_PROVIDER", "none")
    monkeypatch.setenv("TUTOR_PROVIDER", "none")
    monkeypatch.setenv("EDUAGENT_EVAL_TEST_MODE", "1")
    monkeypatch.setenv("EDUAGENT_EVAL_TEST_SIGNING_KEY", EVAL_TEST_SIGNING_KEY)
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
        admin = UserAccount(
            username="admin-12b",
            password_hash=hash_password("123456"),
            role="admin",
            status="active",
            email="admin@example.com",
            phone="13800000001",
        )
        user = UserAccount(
            username="learner-12b",
            password_hash=hash_password("123456"),
            role="user",
            status="active",
            email="learner@example.com",
            phone="13800000002",
        )
        db.add_all([admin, user])
        db.commit()


def _token(client: TestClient, *, username: str) -> str:
    response = client.post(
        "/api/v1/auth/login",
        json={"account": username, "password": "123456"},
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]["access_token"]


def _seed_running_task() -> int:
    with TestingSessionLocal() as db:
        user = db.scalar(
            select(UserAccount).where(UserAccount.username == "learner-12b")
        ) or UserAccount(username="t-user", password_hash=hash_password("123456"), role="user")
        db.add(user)
        db.flush()
        task = GenerationTask(
            user_id=user.id,
            status="running",
            current_stage="generating",
            progress=Decimal("45.00"),
            generation_options={"_task_meta": {"content_source": "rag"}},
        )
        db.add(task)
        db.commit()
        return task.id


def _seed_markdown_file() -> tuple[str, bytes]:
    return (
        "rag-basics.md",
        b"# RAG basics\n\nRAG is retrieval augmented generation.\n\n"
        b"RAG combines retrieval and generation.",
    )


# ---------------------------------------------------------------------------
# Permission boundary
# ---------------------------------------------------------------------------


class TestWritePermissionBoundary:
    def test_non_admin_cannot_write_anywhere(self, client: TestClient) -> None:
        _seed_accounts()
        user_token = _token(client, username="learner-12b")
        headers = {"Authorization": f"Bearer {user_token}"}
        filename, content = _seed_markdown_file()

        checks = [
            ("post", "/api/v1/admin/generation-tasks/1/cancel"),
            ("patch", "/api/v1/admin/users/1"),
            ("post", "/api/v1/admin/knowledge/index/build"),
            ("post", "/api/v1/admin/knowledge/index/1/validate"),
            ("post", "/api/v1/admin/knowledge/index/1/activate"),
            ("post", "/api/v1/admin/knowledge/index/1/rollback"),
            ("post", "/api/v1/admin/knowledge/release"),
            ("post", "/api/v1/admin/knowledge/release/1/revoke"),
        ]
        for method, path in checks:
            response = client.request(method, path, headers=headers)
            assert response.status_code == 403, f"{method} {path}: {response.status_code}"

        response = client.post(
            "/api/v1/admin/knowledge/ingest",
            files={"file": (filename, content, "text/markdown")},
            data={"knowledge_base_id": "kb-x", "data_scope": "test"},
            headers=headers,
        )
        assert response.status_code == 403


# ---------------------------------------------------------------------------
# Generation-task cancellation
# ---------------------------------------------------------------------------


class TestCancelTask:
    def test_cancel_running_task_succeeds_and_audits(self, client: TestClient) -> None:
        _seed_accounts()
        task_id = _seed_running_task()
        admin_token = _token(client, username="admin-12b")
        headers = {"Authorization": f"Bearer {admin_token}"}

        response = client.post(
            f"/api/v1/admin/generation-tasks/{task_id}/cancel", headers=headers
        )
        assert response.status_code == 200, response.text
        assert response.json()["data"]["changed"] is True

        with TestingSessionLocal() as db:
            task = db.get(GenerationTask, task_id)
            assert task.status == "cancelled"
            audit = db.scalars(
                select(AdminAuditLog).where(
                    AdminAuditLog.permission == "admin.generation_task.cancel"
                )
            ).all()
            assert len(audit) == 1
            assert audit[0].resource_id == str(task_id)
            assert audit[0].result == "success"

    def test_cancel_completed_task_conflicts(self, client: TestClient) -> None:
        _seed_accounts()
        admin_token = _token(client, username="admin-12b")
        headers = {"Authorization": f"Bearer {admin_token}"}
        with TestingSessionLocal() as db:
            user = db.scalar(
                select(UserAccount).where(UserAccount.username == "learner-12b")
            )
            task = GenerationTask(
                user_id=user.id,
                status="completed",
                current_stage="completed",
                progress=Decimal("100.00"),
                generation_options={"_task_meta": {"content_source": "rag"}},
            )
            db.add(task)
            db.commit()
            task_id = task.id

        response = client.post(
            f"/api/v1/admin/generation-tasks/{task_id}/cancel", headers=headers
        )
        assert response.status_code == 409
        assert response.json()["error"]["error_code"] == "generation_task_not_cancellable"

    def test_cancel_unknown_task_404(self, client: TestClient) -> None:
        _seed_accounts()
        admin_token = _token(client, username="admin-12b")
        headers = {"Authorization": f"Bearer {admin_token}"}
        response = client.post(
            "/api/v1/admin/generation-tasks/999999/cancel", headers=headers
        )
        assert response.status_code == 404


# ---------------------------------------------------------------------------
# User management
# ---------------------------------------------------------------------------


class TestUserManagement:
    def test_update_user_status_optimistic_lock(self, client: TestClient) -> None:
        _seed_accounts()
        admin_token = _token(client, username="admin-12b")
        headers = {"Authorization": f"Bearer {admin_token}"}
        with TestingSessionLocal() as db:
            target = db.scalar(
                select(UserAccount).where(UserAccount.username == "learner-12b")
            )
            target_id = target.id
            updated_at = target.updated_at.isoformat()

        # 乐观锁：过期 updated_at → 409
        response = client.patch(
            f"/api/v1/admin/users/{target_id}",
            json={"expected_updated_at": "1970-01-01T00:00:00+00:00", "status": "disabled"},
            headers=headers,
        )
        assert response.status_code == 409
        assert response.json()["error"]["error_code"] == "user_update_conflict"

        # 正确 updated_at → 200
        response = client.patch(
            f"/api/v1/admin/users/{target_id}",
            json={"expected_updated_at": updated_at, "status": "disabled"},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        assert response.json()["data"]["status"] == "disabled"

        with TestingSessionLocal() as db:
            audit = db.scalars(
                select(AdminAuditLog)
                .where(AdminAuditLog.permission == "admin.user.manage")
                .order_by(AdminAuditLog.id.desc())
            ).all()
            assert len(audit) >= 1
            assert audit[0].result == "success"

    def test_cannot_disable_self(self, client: TestClient) -> None:
        _seed_accounts()
        admin_token = _token(client, username="admin-12b")
        headers = {"Authorization": f"Bearer {admin_token}"}
        with TestingSessionLocal() as db:
            admin = db.scalar(
                select(UserAccount).where(UserAccount.username == "admin-12b")
            )
            admin_id = admin.id
            updated_at = admin.updated_at.isoformat()

        response = client.patch(
            f"/api/v1/admin/users/{admin_id}",
            json={"expected_updated_at": updated_at, "status": "disabled"},
            headers=headers,
        )
        assert response.status_code == 409
        assert response.json()["error"]["error_code"] == "cannot_disable_self"

    def test_cannot_demote_self(self, client: TestClient) -> None:
        _seed_accounts()
        admin_token = _token(client, username="admin-12b")
        headers = {"Authorization": f"Bearer {admin_token}"}
        with TestingSessionLocal() as db:
            admin = db.scalar(
                select(UserAccount).where(UserAccount.username == "admin-12b")
            )
            admin_id = admin.id
            updated_at = admin.updated_at.isoformat()

        response = client.patch(
            f"/api/v1/admin/users/{admin_id}",
            json={"expected_updated_at": updated_at, "role": "user"},
            headers=headers,
        )
        assert response.status_code == 409
        assert response.json()["error"]["error_code"] == "cannot_demote_self"


# ---------------------------------------------------------------------------
# Knowledge ingestion
# ---------------------------------------------------------------------------


class TestKnowledgeIngest:
    def test_ingest_markdown_and_duplicate_conflict(self, client: TestClient) -> None:
        _seed_accounts()
        admin_token = _token(client, username="admin-12b")
        headers = {"Authorization": f"Bearer {admin_token}"}
        filename, content = _seed_markdown_file()

        response = client.post(
            "/api/v1/admin/knowledge/ingest",
            files={"file": (filename, content, "text/markdown")},
            data={"knowledge_base_id": "kb-rag", "knowledge_base_version": "v1", "data_scope": "test"},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        body = response.json()["data"]
        assert body["chunk_count"] >= 1
        assert body["created_document"] is True
        assert body["execution_mode"] == "human_authored"
        assert body["provider_role"] == "parser"

        # 相同 source_path + content 重复入库 → 幂等冲突（409）
        response = client.post(
            "/api/v1/admin/knowledge/ingest",
            files={"file": (filename, content, "text/markdown")},
            data={"knowledge_base_id": "kb-rag", "knowledge_base_version": "v1", "data_scope": "test"},
            headers=headers,
        )
        assert response.status_code in (200, 409)  # 幂等允许，或显式冲突

        # 审计存在
        with TestingSessionLocal() as db:
            audit = db.scalars(
                select(AdminAuditLog).where(
                    AdminAuditLog.permission == "admin.knowledge.ingest"
                )
            ).all()
            assert len(audit) >= 1

    def test_ingest_requires_admin(self, client: TestClient) -> None:
        _seed_accounts()
        user_token = _token(client, username="learner-12b")
        filename, content = _seed_markdown_file()
        response = client.post(
            "/api/v1/admin/knowledge/ingest",
            files={"file": (filename, content, "text/markdown")},
            data={"knowledge_base_id": "kb-rag", "data_scope": "test"},
            headers={"Authorization": f"Bearer {user_token}"},
        )
        assert response.status_code == 403


# ---------------------------------------------------------------------------
# Index lifecycle
# ---------------------------------------------------------------------------


class TestIndexLifecycle:
    def _ingest_and_build(self, client: TestClient, headers: dict[str, str]) -> int:
        filename, content = _seed_markdown_file()
        response = client.post(
            "/api/v1/admin/knowledge/ingest",
            files={"file": (filename, content, "text/markdown")},
            data={"knowledge_base_id": "kb-rag", "knowledge_base_version": "v1", "data_scope": "test"},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        response = client.post(
            "/api/v1/admin/knowledge/index/build",
            data={"knowledge_base_id": "kb-rag", "data_scope": "test", "index_key": "default"},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        return int(response.json()["data"]["index_version_id"])

    def test_build_validate_activate_rollback(self, client: TestClient) -> None:
        _seed_accounts()
        admin_token = _token(client, username="admin-12b")
        headers = {"Authorization": f"Bearer {admin_token}"}
        index_id = self._ingest_and_build(client, headers)

        response = client.post(
            f"/api/v1/admin/knowledge/index/{index_id}/validate", headers=headers
        )
        assert response.status_code == 200, response.text
        assert response.json()["data"]["status"] == "validated"

        response = client.post(
            f"/api/v1/admin/knowledge/index/{index_id}/activate",
            data={
                "knowledge_base_id": "kb-rag",
                "data_scope": "test",
                "expected_revision": "0",
            },
            headers=headers,
        )
        assert response.status_code == 200, response.text

        response = client.post(
            f"/api/v1/admin/knowledge/index/{index_id}/rollback",
            data={
                "knowledge_base_id": "kb-rag",
                "data_scope": "test",
                "expected_revision": "1",
            },
            headers=headers,
        )
        # 单版本场景允许 rollback 或返回明确状态；只要不 500
        assert response.status_code in (200, 409)

    def test_index_transitions_require_explicit_cas_revision(
        self, client: TestClient
    ) -> None:
        _seed_accounts()
        headers = {"Authorization": f"Bearer {_token(client, username='admin-12b')}"}
        index_id = self._ingest_and_build(client, headers)
        response = client.post(
            f"/api/v1/admin/knowledge/index/{index_id}/validate",
            headers=headers,
        )
        assert response.status_code == 200, response.text

        response = client.post(
            f"/api/v1/admin/knowledge/index/{index_id}/activate",
            data={"knowledge_base_id": "kb-rag", "data_scope": "test"},
            headers=headers,
        )
        assert response.status_code == 422

    def test_index_build_requires_admin(self, client: TestClient) -> None:
        _seed_accounts()
        user_token = _token(client, username="learner-12b")
        response = client.post(
            "/api/v1/admin/knowledge/index/build",
            data={"knowledge_base_id": "kb-rag", "data_scope": "test"},
            headers={"Authorization": f"Bearer {user_token}"},
        )
        assert response.status_code == 403


# ---------------------------------------------------------------------------
# Content publish / revoke
# ---------------------------------------------------------------------------


class TestContentRelease:
    @staticmethod
    def _prepare_releasable_kb(
        client: TestClient,
        headers: dict[str, str],
        *,
        knowledge_base_id: str = "kb-rag",
        knowledge_base_version: str = "v1",
        data_scope: str = "test",
    ) -> int:
        """Materialize the exact active doc → index → pointer release chain."""
        filename, content = _seed_markdown_file()
        response = client.post(
            "/api/v1/admin/knowledge/ingest",
            files={"file": (filename, content, "text/markdown")},
            data={
                "knowledge_base_id": knowledge_base_id,
                "knowledge_base_version": knowledge_base_version,
                "data_scope": data_scope,
            },
            headers=headers,
        )
        assert response.status_code == 200, response.text
        response = client.post(
            "/api/v1/admin/knowledge/index/build",
            data={
                "knowledge_base_id": knowledge_base_id,
                "data_scope": data_scope,
                "index_key": "default",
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
                "knowledge_base_id": knowledge_base_id,
                "data_scope": data_scope,
                "index_key": "default",
                "expected_revision": "0",
            },
            headers=headers,
        )
        assert response.status_code == 200, response.text
        return index_id

    def test_publish_empty_kb_rejected(self, client: TestClient) -> None:
        """审查 #6（P0）：空知识库禁止发布（fail-closed，防伪指标）。"""
        _seed_accounts()
        admin_token = _token(client, username="admin-12b")
        headers = {"Authorization": f"Bearer {admin_token}"}
        response = client.post(
            "/api/v1/admin/knowledge/release",
            data={
                "knowledge_base_id": "kb-empty",
                "data_scope": "test",
                "knowledge_base_version": "v1",
                "index_version_id": "1",
                "expected_revision": "0",
            },
            headers=headers,
        )
        assert response.status_code == 409
        assert response.json()["error"]["error_code"] == "release_active_document_missing"

    def test_publish_and_revoke_use_append_only_revision_and_active_pointer(
        self, client: TestClient
    ) -> None:
        _seed_accounts()
        admin_token = _token(client, username="admin-12b")
        headers = {"Authorization": f"Bearer {admin_token}"}
        index_id = self._prepare_releasable_kb(client, headers)

        response = client.post(
            "/api/v1/admin/knowledge/release",
            data={
                "knowledge_base_id": "kb-rag",
                "data_scope": "test",
                "knowledge_base_version": "v1",
                "index_version_id": str(index_id),
                "expected_revision": "0",
            },
            headers=headers,
        )
        assert response.status_code == 200, response.text
        release = response.json()["data"]
        release_id = release["id"]
        assert release["status"] == "published"
        assert release["data_scope"] == "test"
        assert release["release_revision"] == 1
        assert release["pointer_revision"] == 1
        assert release["is_active"] is True
        with TestingSessionLocal() as db:
            audit = db.scalar(
                select(AdminAuditLog)
                .where(AdminAuditLog.action == "knowledge.release")
                .order_by(AdminAuditLog.id.desc())
            )
            assert audit is not None
            assert audit.safe_metadata_json == {
                "reason_code": "released",
                "formal_receipt_verified": False,
            }
        response = client.get(
            "/api/v1/admin/knowledge/release/status",
            params={"knowledge_base_id": "kb-rag", "data_scope": "test"},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        assert response.json()["data"] == {
            "knowledge_base_id": "kb-rag",
            "data_scope": "test",
            "active_release_id": release_id,
            "pointer_revision": 1,
        }

        # Stale CAS may not replace the active pointer or create a release.
        response = client.post(
            "/api/v1/admin/knowledge/release",
            data={
                "knowledge_base_id": "kb-rag",
                "data_scope": "test",
                "knowledge_base_version": "v1",
                "index_version_id": str(index_id),
                "expected_revision": "0",
            },
            headers=headers,
        )
        assert response.status_code == 409
        assert response.json()["error"]["error_code"] == "content_release_pointer_revision_conflict"

        # A newer release appends one immutable revision and advances the pointer.
        response = client.post(
            "/api/v1/admin/knowledge/release",
            data={
                "knowledge_base_id": "kb-rag",
                "data_scope": "test",
                "knowledge_base_version": "v1",
                "index_version_id": str(index_id),
                "expected_revision": "1",
            },
            headers=headers,
        )
        assert response.status_code == 200, response.text
        second = response.json()["data"]
        second_id = second["id"]
        assert second["release_revision"] == 2
        assert second["pointer_revision"] == 2

        with TestingSessionLocal() as db:
            rows = db.scalars(select(ContentRelease)).all()
            assert len(rows) == 2
            by_id = {row.id: row for row in rows}
            assert by_id[release_id].status == "published"
            assert by_id[release_id].revoke_reason_code is None
            assert by_id[second_id].status == "published"
            pointer = db.scalar(select(ContentReleasePointer))
            assert pointer is not None
            assert pointer.active_release_id == second_id
            assert pointer.revision == 2

        # Revocation clears the one active pointer; historical release rows stay immutable.
        response = client.post(
            f"/api/v1/admin/knowledge/release/{second_id}/revoke",
            data={"reason_code": "admin_test_revoke", "expected_revision": "2"},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        assert response.json()["data"]["is_active"] is False
        assert response.json()["data"]["pointer_revision"] == 3
        response = client.get(
            "/api/v1/admin/knowledge/release/status",
            params={"knowledge_base_id": "kb-rag", "data_scope": "test"},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        assert response.json()["data"]["active_release_id"] is None
        assert response.json()["data"]["pointer_revision"] == 3
        with TestingSessionLocal() as db:
            second = db.get(ContentRelease, second_id)
            assert second is not None
            assert second.status == "published"
            assert second.revoke_reason_code is None
            pointer = db.scalar(select(ContentReleasePointer))
            assert pointer is not None
            assert pointer.active_release_id is None
            assert pointer.revision == 3

        # 只读治理视图仍能看到全部历史
        response = client.get("/api/v1/admin/governance/releases", headers=headers)
        assert response.status_code == 200
        assert response.json()["data"]["total"] == 2

    def test_release_requires_exact_active_document_chunks_index_and_cas(
        self, client: TestClient
    ) -> None:
        _seed_accounts()
        headers = {"Authorization": f"Bearer {_token(client, username='admin-12b')}"}
        index_id = self._prepare_releasable_kb(client, headers)

        # The release version must be grounded in current active document revisions
        # and canonical chunks, not merely look semver-shaped.
        response = client.post(
            "/api/v1/admin/knowledge/release",
            data={
                "knowledge_base_id": "kb-rag",
                "data_scope": "test",
                "knowledge_base_version": "v2",
                "index_version_id": str(index_id),
                "expected_revision": "0",
            },
            headers=headers,
        )
        assert response.status_code == 409
        assert response.json()["error"]["error_code"] == "release_document_revision_version_mismatch"

        # A release must name the successful index that is actively pointed to.
        response = client.post(
            "/api/v1/admin/knowledge/release",
            data={
                "knowledge_base_id": "kb-rag",
                "data_scope": "test",
                "knowledge_base_version": "v1",
                "expected_revision": "0",
            },
            headers=headers,
        )
        assert response.status_code == 422

        # CAS is a required part of the public write contract, not an implicit lookup.
        response = client.post(
            "/api/v1/admin/knowledge/release",
            data={
                "knowledge_base_id": "kb-rag",
                "data_scope": "test",
                "knowledge_base_version": "v1",
                "index_version_id": str(index_id),
            },
            headers=headers,
        )
        assert response.status_code == 422

    def test_revoke_unknown_release_404(self, client: TestClient) -> None:
        _seed_accounts()
        admin_token = _token(client, username="admin-12b")
        response = client.post(
            "/api/v1/admin/knowledge/release/999999/revoke",
            data={"reason_code": "x", "expected_revision": "0"},
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert response.status_code == 404

    def test_release_pointer_status_requires_admin(self, client: TestClient) -> None:
        _seed_accounts()
        response = client.get(
            "/api/v1/admin/knowledge/release/status",
            params={"knowledge_base_id": "kb-rag", "data_scope": "test"},
            headers={"Authorization": f"Bearer {_token(client, username='learner-12b')}"},
        )
        assert response.status_code == 403


# ---------------------------------------------------------------------------
# Audit integrity on write surface
# ---------------------------------------------------------------------------


class TestWriteAudit:
    def test_ingest_writes_audit_with_masked_ip(self, client: TestClient) -> None:
        _seed_accounts()
        admin_token = _token(client, username="admin-12b")
        headers = {"Authorization": f"Bearer {admin_token}"}
        filename, content = _seed_markdown_file()
        response = client.post(
            "/api/v1/admin/knowledge/ingest",
            files={"file": (filename, content, "text/markdown")},
            data={"knowledge_base_id": "kb-audit", "data_scope": "test"},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        with TestingSessionLocal() as db:
            audit = db.scalars(
                select(AdminAuditLog).where(
                    AdminAuditLog.permission == "admin.knowledge.ingest"
                )
            ).all()
            assert len(audit) == 1
            assert audit[0].provider_called is False
            assert audit[0].result == "success"


# ---------------------------------------------------------------------------
# Read-only test-item operations view
# ---------------------------------------------------------------------------


class TestTestItemsReadOnly:
    def test_test_items_endpoint_requires_admin_and_is_get_only(self, client: TestClient) -> None:
        _seed_accounts()
        admin_token = _token(client, username="admin-12b")
        user_token = _token(client, username="learner-12b")

        # user 403
        response = client.get(
            "/api/v1/admin/governance/test-items",
            headers={"Authorization": f"Bearer {user_token}"},
        )
        assert response.status_code == 403

        # admin 200（空列表或数据）
        response = client.get(
            "/api/v1/admin/governance/test-items",
            headers={"Authorization": f"Bearer {admin_token}"},
        )
        assert response.status_code == 200
        assert "items" in response.json()["data"]

# ---------------------------------------------------------------------------
# EvalRun service-layer persistence (stage 13 / 12B integration)
# ---------------------------------------------------------------------------


def _seed_kb_document() -> None:
    """插入一条 active 知识库文档（空知识库禁止发布门禁需要真实内容）。"""
    from app.models.knowledge import KnowledgeDocument

    with TestingSessionLocal() as db:
        existing = db.scalar(
            select(KnowledgeDocument).where(
                KnowledgeDocument.knowledge_base_id == "kb-rag",
                KnowledgeDocument.data_scope == "test",
            )
        )
        if existing is not None:
            return
        db.add(
            KnowledgeDocument(
                knowledge_base_id="kb-rag",
                document_key="doc-rag-basics",
                source_path="rag/basics.md",
                source_format="markdown",
                data_scope="test",
                status="active",
                title="RAG 基础",
            )
        )
        db.commit()


def _seed_eval_dataset() -> None:
    from app.models.evaluation import EvalDatasetVersion

    with TestingSessionLocal() as db:
        db.add(
            EvalDatasetVersion(
                dataset_id="stage13-import-test-v2",
                dataset_version="2",
                contract_version="eduagent.eval-dataset.v2",
                personas=["beginner", "backend_developer", "knowledge_operator"],
                case_counts={"dev": 60, "holdout": 30},
                source_sha256="a" * 64,
                data_scope="test",
                human_authored=True,
            )
        )
        db.commit()


def _eval_report(run_id: str) -> dict:
    report = {
        "contract_version": "eduagent.eval-report.v2",
        "run_id": run_id,
        "dataset_id": "stage13-import-test-v2",
        "dataset_version": "2",
        "dataset_sha256": "a" * 64,
        "split": "development",
        "dimension": "retrieval",
        "truth_quadrants": {
            "execution_mode": "offline_rule",
            "provider_role": "none",
            "participant_authenticity": "fixed_sample",
            "data_scope": "test",
        },
        "outcomes": {
            "passed": 8,
            "failed": 2,
            "timeout": 0,
            "fallback": 0,
            "aborted": 0,
            "skipped": 0,
        },
        "denominator": 10,
        "case_total": 10,
        "metrics": {
            "mrr_at_5": {"value": 0.8, "denominator": 10, "gate_passed": None, "reason": "informational"},
            "recall_at_3": {"value": 0.8, "denominator": 10, "gate_passed": None, "reason": "informational"},
            "citation_accuracy": {"value": 0.8, "denominator": 10, "gate_passed": None, "reason": "informational"},
            "citation_coverage": {"value": 0.8, "denominator": 10, "gate_passed": True, "reason": "pass"},
            "invalid_citation_rate": {"value": 0.0, "denominator": 10, "gate_passed": True, "reason": "pass"},
            "knowledge_insufficient_accuracy": {"value": 1.0, "denominator": 10, "gate_passed": True, "reason": "pass"},
        },
        "failed_cases": [],
        "gate_failures": [],
        "report_path": "reports/eval-run.json",
        "trace_id": "trace-eval-1",
        "status": "completed",
        "provenance": {
            "candidate_sha256": "b" * 40,
            "freeze_sha256": "c" * 64,
            "config_sha256": "d" * 64,
            "input_sha256": "e" * 64,
            "observation_receipt_sha256": "f" * 64,
            "observation_mode": "test_only_precomputed",
        },
    }
    report["report_sha256"] = canonical_report_sha256(report)
    return attach_test_evidence_attestation(report, EVAL_TEST_SIGNING_KEY)


def _rehash_eval_report(report: dict) -> dict:
    report.pop("evidence_signature", None)
    report["report_sha256"] = canonical_report_sha256(report)
    return attach_test_evidence_attestation(report, EVAL_TEST_SIGNING_KEY)


class TestEvalRunPersistence:
    def test_persist_eval_run_roundtrip(self, client: TestClient) -> None:
        _seed_accounts()
        _seed_eval_dataset()
        headers = {"Authorization": f"Bearer {_token(client, username='admin-12b')}"}
        response = client.post(
            "/api/v1/admin/knowledge/eval/import",
            json=_eval_report("eval-run-001"),
            headers=headers,
        )
        assert response.status_code == 200, response.text
        data = response.json()["data"]
        assert data["run_id"] == "eval-run-001"
        assert data["execution_mode"] == "offline_rule"
        assert data["data_scope"] == "test"
        assert data["case_total"] == 10 and data["denominator"] == 10

        # 服务层持久化内容核对（DB 中的 case 计数）
        from app.models.evaluation import EvalRun
        from sqlalchemy import select

        with TestingSessionLocal() as db:
            row = db.scalar(select(EvalRun).where(EvalRun.run_id == "eval-run-001"))
            assert row is not None
            assert row.case_passed == 8 and row.case_failed == 2
            assert row.execution_mode == "offline_rule"
            assert row.provider_role == "none"

        # 幂等：同 run_id 重复导入 → 409
        response2 = client.post(
            "/api/v1/admin/knowledge/eval/import",
            json=_eval_report("eval-run-001"),
            headers=headers,
        )
        assert response2.status_code == 409

    def test_eval_import_rejects_an_unattested_client_report(self, client: TestClient) -> None:
        """A client-computable JSON checksum must not authorize a quality claim."""
        _seed_accounts()
        _seed_eval_dataset()
        headers = {"Authorization": f"Bearer {_token(client, username='admin-12b')}"}
        report = _eval_report("eval-run-unattested-client-report")
        report.pop("evidence_signature")
        response = client.post(
            "/api/v1/admin/knowledge/eval/import",
            json=report,
            headers=headers,
        )
        assert response.status_code == 422
        assert any(
            "signature" in blocker or "attestation" in blocker
            for blocker in response.json()["error"]["blockers"]
        )

    def test_eval_import_is_closed_outside_test_evidence_mode(
        self, client: TestClient, monkeypatch
    ) -> None:
        _seed_accounts()
        _seed_eval_dataset()
        monkeypatch.delenv("EDUAGENT_EVAL_TEST_MODE")
        monkeypatch.delenv("EDUAGENT_EVAL_TEST_SIGNING_KEY")
        headers = {"Authorization": f"Bearer {_token(client, username='admin-12b')}"}
        response = client.post(
            "/api/v1/admin/knowledge/eval/import",
            json=_eval_report("eval-run-outside-test-mode"),
            headers=headers,
        )
        assert response.status_code == 422
        assert any(
            "outside the isolated test environment" in blocker
            for blocker in response.json()["error"]["blockers"]
        )

    def test_eval_import_rejects_non_test_scope(self, client: TestClient) -> None:
        _seed_accounts()
        headers = {"Authorization": f"Bearer {_token(client, username='admin-12b')}"}
        report = _eval_report("eval-run-002")
        report["truth_quadrants"]["data_scope"] = "formal"
        _rehash_eval_report(report)
        response = client.post(
            "/api/v1/admin/knowledge/eval/import",
            json=report,
            headers=headers,
        )
        assert response.status_code == 422

    def test_eval_import_requires_admin(self, client: TestClient) -> None:
        _seed_accounts()
        headers = {"Authorization": f"Bearer {_token(client, username='learner-12b')}"}
        response = client.post(
            "/api/v1/admin/knowledge/eval/import",
            json=_eval_report("eval-run-003"),
            headers=headers,
        )
        assert response.status_code == 403

    def test_eval_import_rejects_unknown_truth_quadrant(self, client: TestClient) -> None:
        """审查 #6（P0）：truth 四维非法枚举值拒绝（fail-closed，防伪指标）。"""
        _seed_accounts()
        headers = {"Authorization": f"Bearer {_token(client, username='admin-12b')}"}
        report = _eval_report("eval-run-004")
        report["truth_quadrants"]["participant_authenticity"] = "fabricated_result"
        _rehash_eval_report(report)
        response = client.post(
            "/api/v1/admin/knowledge/eval/import",
            json=report,
            headers=headers,
        )
        assert response.status_code == 422
        assert "invalid eval report v2" in response.json()["message"]
        assert any(
            "unknown participant_authenticity" in b
            for b in response.json()["error"]["blockers"]
        )

    def test_eval_import_rejects_offline_claiming_human(self, client: TestClient) -> None:
        """审查 #6（P0）：离线规则运行不得声称人类真实参与（防伪指标）。"""
        _seed_accounts()
        headers = {"Authorization": f"Bearer {_token(client, username='admin-12b')}"}
        report = _eval_report("eval-run-005")
        report["truth_quadrants"]["participant_authenticity"] = "human_learner"
        _rehash_eval_report(report)
        response = client.post(
            "/api/v1/admin/knowledge/eval/import",
            json=report,
            headers=headers,
        )
        assert response.status_code == 422
        assert any(
            "cannot claim human learner" in b
            for b in response.json()["error"]["blockers"]
        )

    def test_eval_import_rejects_passed_over_denominator(self, client: TestClient) -> None:
        """审查 #6（P0）：passed 超过 denominator 拒绝（防伪指标 passed=999）。"""
        _seed_accounts()
        headers = {"Authorization": f"Bearer {_token(client, username='admin-12b')}"}
        report = _eval_report("eval-run-006")
        report["outcomes"]["passed"] = 999
        _rehash_eval_report(report)
        response = client.post(
            "/api/v1/admin/knowledge/eval/import",
            json=report,
            headers=headers,
        )
        assert response.status_code == 422
        assert any(
            "must equal denominator" in b
            for b in response.json()["error"]["blockers"]
        )

    def test_eval_import_rejects_incomplete_outcome_buckets(self, client: TestClient) -> None:
        _seed_accounts()
        headers = {"Authorization": f"Bearer {_token(client, username='admin-12b')}"}
        report = _eval_report("eval-run-incomplete-outcomes")
        report["outcomes"].pop("skipped")
        _rehash_eval_report(report)
        response = client.post(
            "/api/v1/admin/knowledge/eval/import",
            json=report,
            headers=headers,
        )
        assert response.status_code == 422
        assert any(
            "outcomes must contain exactly" in blocker
            for blocker in response.json()["error"]["blockers"]
        )

    def test_eval_import_derives_gate_failed_status(self, client: TestClient) -> None:
        _seed_accounts()
        headers = {"Authorization": f"Bearer {_token(client, username='admin-12b')}"}
        report = _eval_report("eval-run-status-mismatch")
        report["metrics"]["citation_coverage"]["gate_passed"] = False
        report["metrics"]["citation_coverage"]["reason"] = "below threshold"
        _rehash_eval_report(report)
        response = client.post(
            "/api/v1/admin/knowledge/eval/import",
            json=report,
            headers=headers,
        )
        assert response.status_code == 422
        assert any(
            "server-derived as 'gate_failed'" in blocker
            for blocker in response.json()["error"]["blockers"]
        )

    def test_eval_import_rejects_real_provider_without_formal_ledger(self, client: TestClient) -> None:
        """修正：execution_mode=real_provider + participant_authenticity=fixed_sample
        是合法组合（真实 Provider 跑固定样例），参与者来源明确即可。"""
        _seed_accounts()
        _seed_eval_dataset()
        headers = {"Authorization": f"Bearer {_token(client, username='admin-12b')}"}
        report = _eval_report("eval-run-007")
        report["truth_quadrants"]["execution_mode"] = "real_provider"
        report["truth_quadrants"]["provider_role"] = "generation"
        report["truth_quadrants"]["participant_authenticity"] = "fixed_sample"
        report["provider_requests"] = 90
        _rehash_eval_report(report)
        response = client.post(
            "/api/v1/admin/knowledge/eval/import",
            json=report,
            headers=headers,
        )
        assert response.status_code == 422
        assert any(
            "only offline_rule" in blocker
            for blocker in response.json()["error"]["blockers"]
        )

    def test_release_rejects_fake_version(self, client: TestClient) -> None:
        """审查 #6（P0）：捏造的 knowledge_base_version 拒绝（防伪版本）。"""
        _seed_accounts()
        headers = {"Authorization": f"Bearer {_token(client, username='admin-12b')}"}
        index_id = TestContentRelease._prepare_releasable_kb(client, headers)
        response = client.post(
            "/api/v1/admin/knowledge/release",
            data={
                "knowledge_base_id": "kb-rag",
                "data_scope": "test",
                "knowledge_base_version": "v9999-fake",
                "index_version_id": str(index_id),
                "expected_revision": "0",
            },
            headers=headers,
        )
        assert response.status_code == 409
        assert (
            response.json()["error"]["error_code"]
            == "release_document_revision_version_mismatch"
        )

class TestFormalScopeAuthority:
    def test_ingest_allows_formal_staging_without_publishing_authority(self, client: TestClient) -> None:
        _seed_accounts()
        headers = {"Authorization": f"Bearer {_token(client, username='admin-12b')}"}
        filename, content = _seed_markdown_file()
        response = client.post(
            "/api/v1/admin/knowledge/ingest",
            data={
                "knowledge_base_id": "kb-formal",
                "knowledge_base_version": "v1",
                "data_scope": "formal",
            },
            files={"file": (filename, content, "text/markdown")},
            headers=headers,
        )
        assert response.status_code == 200, response.text
        assert response.json()["data"]["data_scope"] == "formal"

    def test_release_requires_a_formal_receipt_before_pointer_write(self, client: TestClient) -> None:
        _seed_accounts()
        headers = {"Authorization": f"Bearer {_token(client, username='admin-12b')}"}
        index_id = TestContentRelease._prepare_releasable_kb(
            client,
            headers,
            knowledge_base_id="kb-formal",
            knowledge_base_version="v1",
            data_scope="formal",
        )
        response = client.post(
            "/api/v1/admin/knowledge/release",
            data={
                "knowledge_base_id": "kb-formal",
                "knowledge_base_version": "v1",
                "data_scope": "formal",
                "index_version_id": str(index_id),
                "expected_revision": "0",
            },
            headers=headers,
        )
        assert response.status_code == 422
        assert response.json()["error"]["error_code"] == "formal_knowledge_release_receipt_invalid"
