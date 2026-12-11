"""Stage 11B multi-agent dispute API 测试（app/api/v1/multi_agent.py）。

覆盖：
- 创建协作任务（Idempotency-Key 幂等；generation_task 属主隔离；非属主 404）；
- start：NOT_STARTED -> PROPOSING；
- simulate：demo 作用域可模拟（trace 含多角色独立产物）；formal 作用域拒绝 403；
- collaboration 快照：state/round/执行方式/产物 trace；
- 无真实 Provider：simulate 产物全部 offline_rule。

运行：python -m pytest tests/test_multi_agent_api.py -q
"""

from __future__ import annotations

import sys
from collections.abc import Generator
from pathlib import Path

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
from app.models.generation import GenerationTask, LearningGoal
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
def client(monkeypatch) -> Generator[TestClient, None, None]:
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-multi-agent-32-bytes-ab")
    monkeypatch.setenv("ACCESS_TOKEN_EXPIRE_MINUTES", "120")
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


def _create_user(db: Session, username: str, role: str = "user") -> UserAccount:
    user = UserAccount(
        username=username,
        password_hash=hash_password("123456"),
        role=role,
        status="active",
    )
    db.add(user)
    db.flush()
    db.commit()
    return user


def _create_generation_task(
    db: Session,
    user_id: int,
    *,
    status: str = "completed",
) -> int:
    goal = LearningGoal(user_id=user_id, raw_input="学习 RAG")
    db.add(goal)
    db.flush()
    task = GenerationTask(
        user_id=user_id,
        learning_goal_id=goal.id,
        status=status,
        generation_options={},
    )
    db.add(task)
    db.flush()
    db.commit()
    return task.id


def _token_for(user: UserAccount) -> str:
    return create_access_token(subject=user.id, role=user.role)


def _auth_headers(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def test_create_task_idempotent_and_owner_isolated(client: TestClient) -> None:
    with TestingSessionLocal() as db:
        owner = _create_user(db, "owner1")
        other = _create_user(db, "other1")
        owner_task_id = _create_generation_task(db, owner.id)
        other_task_id = _create_generation_task(db, other.id)
        owner_token = _token_for(owner)
        other_token = _token_for(other)
    headers = _auth_headers(owner_token)

    # 幂等：同 Idempotency-Key 返回同一任务
    resp1 = client.post(
        "/api/v1/multi-agent/tasks",
        json={"generation_task_id": owner_task_id},
        headers={**headers, "Idempotency-Key": "k-001"},
    )
    assert resp1.status_code == 200, resp1.text
    task_id = resp1.json()["data"]["task_id"]
    resp2 = client.post(
        "/api/v1/multi-agent/tasks",
        json={"generation_task_id": owner_task_id},
        headers={**headers, "Idempotency-Key": "k-001"},
    )
    assert resp2.json()["data"]["task_id"] == task_id

    # 非属主访问他人任务：404（不泄露存在性）
    resp_other = client.post(
        "/api/v1/multi-agent/tasks",
        json={"generation_task_id": owner_task_id},
        headers=_auth_headers(other_token),
    )
    assert resp_other.status_code == 404


def test_create_task_rejects_client_declared_formal_or_provider_truth(client: TestClient) -> None:
    """用户端不能把离线协作伪装成 formal / real_provider。"""
    with TestingSessionLocal() as db:
        owner = _create_user(db, "truth-owner")
        task_id = _create_generation_task(db, owner.id)
        token = _token_for(owner)

    response = client.post(
        "/api/v1/multi-agent/tasks",
        json={
            "generation_task_id": task_id,
            "data_scope": "formal",
            "execution_mode": "real_provider",
        },
        headers=_auth_headers(token),
    )
    assert response.status_code == 422


def test_create_task_rejects_generation_not_completed_without_leased_executor(
    client: TestClient,
) -> None:
    """11B 离线轨道不能与 Stage4 running 任务并发，避免无 fencing 的竞态。"""
    with TestingSessionLocal() as db:
        owner = _create_user(db, "runtime-owner")
        task_id = _create_generation_task(db, owner.id, status="running")
        token = _token_for(owner)

    response = client.post(
        "/api/v1/multi-agent/tasks",
        json={"generation_task_id": task_id},
        headers=_auth_headers(token),
    )
    assert response.status_code == 409
    assert "completed" in response.json()["detail"]


def test_parent_cancellation_fences_start_and_returns_conflict(
    client: TestClient,
) -> None:
    with TestingSessionLocal() as db:
        owner = _create_user(db, "cancel-owner")
        task_id = _create_generation_task(db, owner.id)
        token = _token_for(owner)
    headers = _auth_headers(token)
    created = client.post(
        "/api/v1/multi-agent/tasks",
        json={"generation_task_id": task_id},
        headers=headers,
    )
    assert created.status_code == 200
    ma_task_id = created.json()["data"]["task_id"]
    with TestingSessionLocal() as db:
        parent = db.get(GenerationTask, task_id)
        assert parent is not None
        parent.status = "cancelled"
        db.commit()

    response = client.post(
        f"/api/v1/multi-agent/tasks/{ma_task_id}/start",
        headers=headers,
    )
    assert response.status_code == 409
    assert "cancelled" in response.json()["detail"]


def test_other_user_cannot_start_simulate_read_others_task(
    client: TestClient,
) -> None:
    """审查 #5（P0）：他人不可 start/simulate/读取协作任务（一律 404 防枚举）。"""
    with TestingSessionLocal() as db:
        owner = _create_user(db, "owner-a")
        other = _create_user(db, "other-a")
        task_id = _create_generation_task(db, owner.id)
        owner_token = _token_for(owner)
        other_token = _token_for(other)
    created = client.post(
        "/api/v1/multi-agent/tasks",
        json={"generation_task_id": task_id},
        headers=_auth_headers(owner_token),
    ).json()["data"]
    ma_task_id = created["task_id"]

    other_headers = _auth_headers(other_token)
    # start
    resp = client.post(f"/api/v1/multi-agent/tasks/{ma_task_id}/start", headers=other_headers)
    assert resp.status_code == 404
    # simulate
    resp = client.post(
        f"/api/v1/multi-agent/tasks/{ma_task_id}/simulate", json={}, headers=other_headers
    )
    assert resp.status_code == 404
    # collaboration 只读
    resp = client.get(
        f"/api/v1/multi-agent/tasks/{ma_task_id}/collaboration", headers=other_headers
    )
    assert resp.status_code == 404
    # 属主仍可操作（对照）
    resp = client.post(
        f"/api/v1/multi-agent/tasks/{ma_task_id}/simulate", json={}, headers=_auth_headers(owner_token)
    )
    assert resp.status_code == 200


def test_start_and_simulate_demo_scope(client: TestClient) -> None:
    with TestingSessionLocal() as db:
        owner = _create_user(db, "owner2")
        task_id = _create_generation_task(db, owner.id)
        token = _token_for(owner)
    headers = _auth_headers(token)

    created = client.post(
        "/api/v1/multi-agent/tasks",
        json={"generation_task_id": task_id},
        headers=headers,
    ).json()["data"]
    ma_task_id = created["task_id"]

    started = client.post(f"/api/v1/multi-agent/tasks/{ma_task_id}/start", headers=headers)
    assert started.status_code == 200
    assert started.json()["data"]["state"] == "PROPOSING"

    simulated = client.post(
        f"/api/v1/multi-agent/tasks/{ma_task_id}/simulate",
        json={},
        headers=headers,
    )
    assert simulated.status_code == 200, simulated.text
    data = simulated.json()["data"]
    assert data["state"] == "UNRESOLVED"
    trace = data["trace"]
    assert len(trace["proposals"]) == 6
    assert len(trace["votes"]) == 6
    # mock 替身不冒充真实 Provider
    for proposal in trace["proposals"]:
        assert proposal["execution_mode"] == "offline_rule"
        assert proposal["knowledge_insufficient"] is True


def test_simulate_formal_scope_rejected(client: TestClient) -> None:
    with TestingSessionLocal() as db:
        owner = _create_user(db, "owner3")
        task_id = _create_generation_task(db, owner.id)
        token = _token_for(owner)
    headers = _auth_headers(token)
    # API 创建端点拒绝 client truth；用受信服务层构造历史 formal 行，验证
    # simulate 端点仍对它 fail-closed。
    from app.services import multi_agent_service as svc

    with TestingSessionLocal() as db:
        formal_task = svc.create_multi_agent_task(
            db,
            generation_task_id=task_id,
            data_scope="formal",
            execution_mode="real_provider",
            provider_role="generation",
        )
        db.commit()
        ma_task_id = formal_task.id

    resp = client.post(
        f"/api/v1/multi-agent/tasks/{ma_task_id}/simulate",
        json={},
        headers=headers,
    )
    assert resp.status_code == 403
    assert "not allowed in formal scope" in resp.json()["detail"]


def test_collaboration_trace_endpoint(client: TestClient) -> None:
    with TestingSessionLocal() as db:
        owner = _create_user(db, "owner4")
        task_id = _create_generation_task(db, owner.id)
        token = _token_for(owner)
    headers = _auth_headers(token)

    created = client.post(
        "/api/v1/multi-agent/tasks",
        json={"generation_task_id": task_id},
        headers=headers,
    ).json()["data"]
    ma_task_id = created["task_id"]
    client.post(f"/api/v1/multi-agent/tasks/{ma_task_id}/simulate", json={}, headers=headers)

    trace_resp = client.get(
        f"/api/v1/multi-agent/tasks/{ma_task_id}/collaboration",
        headers=headers,
    )
    assert trace_resp.status_code == 200
    data = trace_resp.json()["data"]
    assert data["state"] == "UNRESOLVED"
    assert data["data_scope"] == "demo"
    assert data["execution_mode"] == "offline_rule"
    assert len(data["trace"]["proposals"]) == 6
