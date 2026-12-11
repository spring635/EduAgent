"""Stage 12A read-only governance tests.

Covers: permission boundary (non-admin 403), read-only surface (no hidden
write path), sensitive-field masking, Seed/demo scope labelling, reproducible
governance metrics, and audit-log integrity hashing.
"""

from __future__ import annotations

from collections.abc import Generator

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings
from app.core.security import hash_password
from app.db.base import Base
from app.db.session import get_db
from app.main import app
from app.models.user import UserAccount
from app.services.admin_audit_service import (
    build_admin_audit_payload,
    mask_ip_address,
)
from app.services.canonical_hash_service import canonical_sha256
from app.services.admin_governance_read_service import get_governance_overview
from app.services.admin_governance_read_service import get_multi_agent_task_detail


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
    monkeypatch.setenv("SECRET_KEY", "stage12-test-secret-key-32-bytes")
    monkeypatch.setenv("LLM_PROVIDER", "none")
    monkeypatch.setenv("TUTOR_PROVIDER", "none")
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
            username="admin-12a",
            password_hash=hash_password("123456"),
            role="admin",
            status="active",
            email="admin@example.com",
            phone="13800000001",
        )
        user = UserAccount(
            username="learner-12a",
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


class TestPermissionBoundary:
    def test_non_admin_cannot_access_governance(self, client: TestClient) -> None:
        _seed_accounts()
        headers = {"Authorization": f"Bearer {_token(client, username='learner-12a')}"}
        for path in [
            "/api/v1/admin/governance/overview",
            "/api/v1/admin/governance/documents",
            "/api/v1/admin/governance/multi-agent-tasks",
            "/api/v1/admin/dashboard",
            "/api/v1/admin/users",
        ]:
            response = client.get(path, headers=headers)
            assert response.status_code == 403, (path, response.status_code)

    def test_admin_can_read_governance(self, client: TestClient) -> None:
        _seed_accounts()
        headers = {"Authorization": f"Bearer {_token(client, username='admin-12a')}"}
        response = client.get("/api/v1/admin/governance/overview", headers=headers)
        assert response.status_code == 200
        assert response.json()["code"] == 200
        data = response.json()["data"]
        assert "knowledge" in data and "tasks" in data and "learning" in data


class TestReadOnlySurface:
    def test_admin_routes_contain_no_write_methods(self, client: TestClient) -> None:
        _seed_accounts()
        headers = {"Authorization": f"Bearer {_token(client, username='admin-12a')}"}
        # 12A 只读子面（governance）无写方法；12B 受控写端点（cancel/PATCH users）合法存在
        response = client.post(
            "/api/v1/admin/generation-tasks/1/cancel", headers=headers
        )
        assert response.status_code in (404, 409)  # 端点存在（12B），任务不存在 → 404
        response = client.patch(
            "/api/v1/admin/users/1", json={"status": "disabled"}, headers=headers
        )
        # 端点存在（12B）；缺 expected_updated_at → 422，或用户校验 409
        assert response.status_code in (404, 409, 422)

    def test_admin_routes_all_get(self) -> None:
        # 12A 只读治理子面：/admin/governance/* 必须全部 GET
        for route in app.routes:
            path = getattr(route, "path", "")
            if not path.startswith("/api/v1/admin/governance"):
                continue
            methods = getattr(route, "methods", None) or set()
            assert methods == {"GET"}, (path, methods)


class TestSensitiveMasking:
    def test_user_detail_masks_email_phone_avatar(self, client: TestClient) -> None:
        _seed_accounts()
        headers = {"Authorization": f"Bearer {_token(client, username='admin-12a')}"}
        response = client.get("/api/v1/admin/users/2", headers=headers)
        assert response.status_code == 200
        data = response.json()["data"]
        # email/phone 必须脱敏，不得返回完整原文
        assert data["email_masked"] is not None
        assert data["email"] != "learner@example.com"
        assert "learner@example.com" not in str(data)
        assert data["phone"] != "13800000002"
        assert "13800000002" not in str(data)

    def test_system_status_does_not_leak_keys(self, client: TestClient) -> None:
        _seed_accounts()
        headers = {"Authorization": f"Bearer {_token(client, username='admin-12a')}"}
        response = client.get("/api/v1/admin/system-status", headers=headers)
        assert response.status_code == 200
        body = str(response.json())
        assert "api_key" not in body
        assert "secret" not in body


class TestSeedScopeLabelling:
    def test_governance_overview_separates_formal_scope(
        self, client: TestClient
    ) -> None:
        _seed_accounts()
        headers = {"Authorization": f"Bearer {_token(client, username='admin-12a')}"}
        response = client.get("/api/v1/admin/governance/overview", headers=headers)
        assert response.status_code == 200
        data = response.json()["data"]
        # provenance 必须声明数据源与口径，formal 计数独立存在
        assert data["provenance"]["data_scope"] == "admin_read_only_projection"
        assert "knowledge_document" in data["provenance"]["data_sources"]
        assert "documents_total" in data["knowledge"]
        assert "documents_formal" in data["knowledge"]

    def test_overview_metric_reproducible_via_query(
        self, client: TestClient
    ) -> None:
        with TestingSessionLocal() as db:
            overview = get_governance_overview(db)
        assert overview["provenance"]["reproducibility"]
        # 直接查表可复现 documents_total
        with TestingSessionLocal() as db:
            from sqlalchemy import func, select

            from app.models.knowledge import KnowledgeDocument

            actual = db.scalar(
                select(func.count()).select_from(KnowledgeDocument)
            ) or 0
        assert overview["knowledge"]["documents_total"] == actual

    def test_multi_agent_detail_uses_persisted_model_names(self, client: TestClient) -> None:
        """有任务行时详情页不得因错误的模型 import 而崩溃。"""
        from app.models.multi_agent import MultiAgentTask

        with TestingSessionLocal() as db:
            task = MultiAgentTask(
                generation_task_id=1,
                state="NOT_STARTED",
                current_round=0,
                max_rounds=3,
                budget_used=0,
                budget_limit=18,
                data_scope="demo",
                execution_mode="offline_rule",
                provider_role="none",
            )
            db.add(task)
            db.commit()
            detail = get_multi_agent_task_detail(db, task_id=task.id)

        assert detail["artifact_counts"] == {
            "proposals": 0,
            "critiques": 0,
            "votes": 0,
            "disputes": 0,
            "arbitrations": 0,
            "revisions": 0,
        }


class TestAuditIntegrity:
    def test_audit_payload_sha256_detects_tampering(self) -> None:
        payload = build_admin_audit_payload(
            actor_user_id=1,
            actor_role="admin",
            permission="admin.user.read",
            action="read",
            resource_type="user",
            resource_id="7",
            result="success",
            trace_id="trace-1",
            masked_ip="203.0.113.0/24",
            user_agent_summary="mozilla",
            user_agent_sha256="a" * 64,
            provider_called=False,
        )
        digest = canonical_sha256(payload)
        assert len(digest) == 64
        # 篡改任一字段会改变哈希
        altered = dict(payload)
        altered["resource_id"] = "8"
        assert canonical_sha256(altered) != digest

    def test_ip_masking(self) -> None:
        assert mask_ip_address("203.0.113.9") == "203.0.113.0/24"
        assert mask_ip_address("2001:db8::1") == "2001:db8::/64"
        assert mask_ip_address(None) is None

class TestFormalGateSnapshot:
    def test_dashboard_serves_formal_gate_snapshot(self, client: TestClient) -> None:
        _seed_accounts()
        headers = {"Authorization": f"Bearer {_token(client, username='admin-12a')}"}
        response = client.get("/api/v1/admin/dashboard", headers=headers)
        assert response.status_code == 200
        data = response.json()["data"]
        # 快照模块已移植：dashboard formal_gate 不再 unavailable
        assert data.get("formal_gate") is not None
        # 正式状态投影与全局门禁一致
        statuses = data["formal_gate"].get("statuses") or {}
        assert statuses.get("REAL_LLM") == "NOT_VERIFIED"
        assert statuses.get("PHASE4_6_EXIT_GATE") == "FAIL"
        assert statuses.get("TASK7_FORMAL_GATE") == "BLOCKED"

    def test_snapshot_payload_is_json_safe(self) -> None:
        from app.services.admin_formal_gate_snapshot_service import (
            admin_formal_gate_snapshot_payload,
        )

        payload = admin_formal_gate_snapshot_payload()
        assert isinstance(payload, dict)
        assert payload["schema_version"] == "admin.formal-gate-snapshot.v1"
        assert payload["snapshot_status"] == "historical"
        assert payload["is_live"] is False
        assert payload["gate_state"]["real_llm"] == "NOT_VERIFIED"
        # JSON-safe：无 Decimal/datetime 对象
        import json

        json.dumps(payload)
