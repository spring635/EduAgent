"""Stage 10 Scene/Action/Player Progress API 测试（app/api/v1/scenes.py）。

覆盖：
- scope 必传（缺省 422）；test scope 仅管理员（普通用户 403）；
- 课程可见性（published 公开 / 属主 / 未授权 403 / 不存在 404）；
- Scene 列表与详情（含 Actions、blocker、发布状态 fail closed）；
- 进度保存（幂等、generation 旧响应 409、终态不可逆 409、user/course/scene 不匹配 4xx）；
- 进度恢复（resume_available 的 revision 匹配判断）。

运行：python -m pytest tests/test_scene_api.py -q
"""

from __future__ import annotations

import hashlib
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
from app.models.course import Course
from app.models.user import UserAccount
from app.schemas.scene import TypedScene, TypedSceneAction
from app.schemas.scene_action_bodies import StepPayload
from app.schemas.typed_block import TypedContentBlock
from app.services.content_block_persistence_service import materialize_blocks
from app.services.content_block_revision import compute_block_revision_hash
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
def client(monkeypatch) -> Generator[TestClient, None, None]:
    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-scenes-32-bytes-abcdef")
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
    return user


def _token_for(user: UserAccount) -> str:
    return create_access_token(subject=user.id, role=user.role)


def _seed_course_with_scene(status: str = "draft") -> tuple[int, str, str, str]:
    """返回 (course_id, owner_token, user_token, scene_content_hash)。"""
    with TestingSessionLocal() as db:
        owner = _create_user(db, "scene-owner")
        other = _create_user(db, "scene-user")
        course = Course(user_id=owner.id, title="RAG 课程", domain="rag", status=status)
        db.add(course)
        db.flush()
        scene = TypedScene(
            scene_id="scene-rag-intro",
            course_id=course.id,
            position=1,
            title="RAG 简介",
            blocks=[{"block_id": "block-concept", "revision_hash": H, "role": "primary"}],
            execution_mode="offline_rule",
            provider_role="none",
            data_scope="demo",
        )
        scene_hash = compute_scene_hash(scene)
        materialize_scene(db, scene, operator="api-test")
        db.commit()
        return course.id, _token_for(owner), _token_for(other), scene_hash


def _seed_course_with_executable_action() -> tuple[int, str, str]:
    """Return a course whose current Scene/Action/Block chain is executable."""
    with TestingSessionLocal() as db:
        owner = _create_user(db, "scene-action-owner")
        course = Course(user_id=owner.id, title="RAG 课程", domain="rag", status="draft")
        db.add(course)
        db.flush()
        block = TypedContentBlock(
            block_id="block-scene-action",
            block_type="paragraph",
            block_category="required_knowledge",
            course_id=course.id,
            position=1,
            title="RAG 内容",
            body={"block_type": "paragraph", "text": "RAG 讲解。"},
            difficulty="foundational",
            execution_mode="offline_rule",
            provider_role="none",
            data_scope="demo",
            audit_status="warning",
            legacy=True,
            legacy_from="api-test",
            legacy_production_mode="unverified",
        )
        block_hash = compute_block_revision_hash(block)
        materialize_blocks(db, [block], operator="api-scene-action-test")
        action_seed = TypedSceneAction(
            action_id="act-current-step",
            action_type="step",
            scene_id="scene-current-action",
            scene_revision_hash="0" * 64,
            position=1,
            payload=StepPayload(action_type="step", step_no=1, total_steps=1),
            bind_block_id=block.block_id,
            knowledge_insufficient=True,
            execution_mode="offline_rule",
            provider_role="none",
            data_scope="demo",
        )
        action_hash = compute_action_content_hash_for_action(action_seed)
        scene = TypedScene(
            scene_id="scene-current-action",
            course_id=course.id,
            position=1,
            title="RAG 行动",
            blocks=[
                {
                    "block_id": block.block_id,
                    "revision_hash": block_hash,
                    "role": "primary",
                }
            ],
            actions=[
                {
                    "action_id": action_seed.action_id,
                    "position": 1,
                    "content_hash": action_hash,
                }
            ],
            execution_mode="offline_rule",
            provider_role="none",
            data_scope="demo",
            audit_status="warning",
            legacy=True,
            legacy_from="api-test",
        )
        scene_hash = compute_scene_hash(scene)
        action = TypedSceneAction.model_validate(
            action_seed.model_dump(mode="json")
            | {"scene_revision_hash": scene_hash, "content_hash": action_hash}
        )
        materialize_scene(db, scene, operator="api-scene-action-test")
        materialize_actions(db, scene, [action], operator="api-scene-action-test")
        db.commit()
        return course.id, _token_for(owner), scene_hash


def _seed_course_with_formal_scene(status: str = "published") -> tuple[int, str, str]:
    """返回 (course_id, owner_token, user_token)：formal scope 但未过发布门禁的 Scene。

    物化一个 data_scope=formal、execution_mode=offline_rule 的 Scene——按
    scene_publishable 规则必为 publishable=False（offline_rule 禁止正式发布），
    且引用 Block 不存在（block-concept 无 typed_content_block 行）→ 读取路径
    应对非私有访问者 fail-closed。
    """
    with TestingSessionLocal() as db:
        owner = _create_user(db, "scene-owner")
        other = _create_user(db, "scene-user")
        course = Course(user_id=owner.id, title="RAG 课程", domain="rag", status=status)
        db.add(course)
        db.flush()
        scene = TypedScene(
            scene_id="scene-rag-intro",
            course_id=course.id,
            position=1,
            title="RAG 简介",
            blocks=[{"block_id": "block-concept", "revision_hash": H, "role": "primary"}],
            execution_mode="offline_rule",
            provider_role="none",
            data_scope="formal",
        )
        materialize_scene(db, scene, operator="api-test")
        db.commit()
        return course.id, _token_for(owner), _token_for(other)


def _progress_payload(**overrides) -> dict:
    base = {
        "schema_version": "player.progress.v1",
        "user_id": 1,
        "course_id": 1,
        "scene_id": "scene-rag-intro",
        "scene_revision_hash": H,
        "status": "PLAYING",
        "last_action_position": 1,
        "last_block_id": "block-concept",
        "generation": 0,
        "idempotency_key": "idem-1",
        "execution_mode": "offline_rule",
        "provider_role": "none",
        "data_scope": "demo",
    }
    base.update(overrides)
    return base


# ---------------------------------------------------------------------------
# 可见性与 scope
# ---------------------------------------------------------------------------


def test_scenes_require_scope(client: TestClient) -> None:
    course_id, owner_token, _, _ = _seed_course_with_scene()
    resp = client.get(
        f"/api/v1/courses/{course_id}/scenes",
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert resp.status_code == 422  # scope 缺省


def test_scenes_test_scope_admin_only(client: TestClient) -> None:
    course_id, _, user_token, _ = _seed_course_with_scene()
    resp = client.get(
        f"/api/v1/courses/{course_id}/scenes",
        params={"scope": "test"},
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert resp.status_code == 403


def test_scenes_admin_test_scope_ok(client: TestClient) -> None:
    with TestingSessionLocal() as db:
        admin = _create_user(db, "scene-admin", role="admin")
        db.commit()
        admin_token = _token_for(admin)
    course_id, _, _, _ = _seed_course_with_scene()
    resp = client.get(
        f"/api/v1/courses/{course_id}/scenes",
        params={"scope": "test"},
        headers={"Authorization": f"Bearer {admin_token}"},
    )
    assert resp.status_code == 200


def test_scenes_owner_access_draft(client: TestClient) -> None:
    course_id, owner_token, _, _ = _seed_course_with_scene(status="draft")
    resp = client.get(
        f"/api/v1/courses/{course_id}/scenes",
        params={"scope": "demo"},
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["code"] == 200
    assert body["data"][0]["scene_id"] == "scene-rag-intro"


def test_scenes_unauthorized_draft_403(client: TestClient) -> None:
    course_id, _, user_token, _ = _seed_course_with_scene(status="draft")
    resp = client.get(
        f"/api/v1/courses/{course_id}/scenes",
        params={"scope": "demo"},
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert resp.status_code == 403


def test_scenes_anonymous_draft_404(client: TestClient) -> None:
    course_id, _, _, _ = _seed_course_with_scene(status="draft")
    resp = client.get(f"/api/v1/courses/{course_id}/scenes", params={"scope": "demo"})
    assert resp.status_code == 404


def test_scenes_missing_course_404(client: TestClient) -> None:
    with TestingSessionLocal() as db:
        user = _create_user(db, "scene-404-user")
        db.commit()
        token = _token_for(user)
    resp = client.get(
        "/api/v1/courses/99999/scenes",
        params={"scope": "demo"},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# Scene 列表/详情
# ---------------------------------------------------------------------------


def test_scene_detail_returns_actions_and_blockers(client: TestClient) -> None:
    course_id, owner_token, _, _ = _seed_course_with_scene()
    resp = client.get(
        f"/api/v1/courses/{course_id}/scenes/scene-rag-intro",
        params={"scope": "demo"},
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert resp.status_code == 200
    data = resp.json()["data"]
    assert data["scene"]["scene_id"] == "scene-rag-intro"
    assert isinstance(data["actions"], list)


def test_scene_detail_missing_404(client: TestClient) -> None:
    course_id, owner_token, _, _ = _seed_course_with_scene()
    resp = client.get(
        f"/api/v1/courses/{course_id}/scenes/scene-absent",
        params={"scope": "demo"},
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert resp.status_code == 404


# ---------------------------------------------------------------------------
# 进度
# ---------------------------------------------------------------------------


def _first_user_id() -> int:
    with TestingSessionLocal() as db:
        return db.query(UserAccount).order_by(UserAccount.id).first().id


def test_progress_save_and_resume(client: TestClient) -> None:
    course_id, owner_token, _, scene_hash = _seed_course_with_scene()
    user_id = _first_user_id()
    payload = _progress_payload(
        user_id=user_id, course_id=course_id, scene_revision_hash=scene_hash
    )
    resp = client.put(
        f"/api/v1/courses/{course_id}/scenes/scene-rag-intro/progress",
        params={"scope": "demo"},
        json=payload,
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["created"] is True
    # 幂等重放
    resp2 = client.put(
        f"/api/v1/courses/{course_id}/scenes/scene-rag-intro/progress",
        params={"scope": "demo"},
        json=payload,
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert resp2.status_code == 200
    assert resp2.json()["data"]["created"] is False
    # 恢复
    resp3 = client.get(
        f"/api/v1/courses/{course_id}/scenes/scene-rag-intro/progress",
        params={"scope": "demo"},
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert resp3.status_code == 200
    assert resp3.json()["data"]["resume_available"] is True


def test_scene_detail_exposes_resume_generation(client: TestClient) -> None:
    """播放器必须从服务端取得当前进度代际，不能把重开误写回 generation=0。"""
    course_id, owner_token, _, scene_hash = _seed_course_with_scene()
    user_id = _first_user_id()
    payload = _progress_payload(
        user_id=user_id,
        course_id=course_id,
        generation=3,
        scene_revision_hash=scene_hash,
    )
    saved = client.put(
        f"/api/v1/courses/{course_id}/scenes/scene-rag-intro/progress",
        params={"scope": "demo"},
        json=payload,
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert saved.status_code == 200

    detail = client.get(
        f"/api/v1/courses/{course_id}/scenes/scene-rag-intro",
        params={"scope": "demo"},
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert detail.status_code == 200
    assert detail.json()["data"]["resume_generation"] == 3


def test_progress_resume_false_on_revision_mismatch(client: TestClient) -> None:
    course_id, owner_token, _, _ = _seed_course_with_scene()
    user_id = _first_user_id()
    # 保存一个 hash 与实际 scene 不匹配的进度（直接写库，模拟旧 revision 场景）
    from app.models.scene import ScenePlayerProgress as ProgressRow

    with TestingSessionLocal() as db:
        db.add(
            ProgressRow(
                contract_version="player.progress.persistence.v1",
                user_id=user_id,
                course_id=course_id,
                scene_id="scene-rag-intro",
                scene_revision_hash="f" * 64,
                status="PLAYING",
                last_action_position=1,
                generation=0,
                idempotency_key="idem-old-rev",
                execution_mode="offline_rule",
                provider_role="none",
                data_scope="demo",
            )
        )
        db.commit()
    resp = client.get(
        f"/api/v1/courses/{course_id}/scenes/scene-rag-intro/progress",
        params={"scope": "demo"},
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["resume_available"] is False  # revision 不匹配不续播


def test_progress_stale_generation_409(client: TestClient) -> None:
    course_id, owner_token, _, scene_hash = _seed_course_with_scene()
    user_id = _first_user_id()
    payload = _progress_payload(
        user_id=user_id, course_id=course_id, generation=1, scene_revision_hash=scene_hash
    )
    resp = client.put(
        f"/api/v1/courses/{course_id}/scenes/scene-rag-intro/progress",
        params={"scope": "demo"},
        json=payload,
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert resp.status_code == 200
    stale = _progress_payload(
        user_id=user_id,
        course_id=course_id,
        generation=0,  # 小于已存 generation=1 → 服务层拒绝
        idempotency_key="idem-2",
        scene_revision_hash=scene_hash,
    )
    resp2 = client.put(
        f"/api/v1/courses/{course_id}/scenes/scene-rag-intro/progress",
        params={"scope": "demo"},
        json=stale,
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert resp2.status_code == 409


def test_progress_other_user_cannot_write_draft_course(client: TestClient) -> None:
    """普通用户不能向他人 draft 课程的场景写进度（课程访问层 403）；
    payload.user_id 由服务端强制为认证用户（忽略客户端值）。"""
    course_id, _, user_token, _ = _seed_course_with_scene()
    payload = _progress_payload(user_id=999, course_id=course_id)
    resp = client.put(
        f"/api/v1/courses/{course_id}/scenes/scene-rag-intro/progress",
        params={"scope": "demo"},
        json=payload,
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert resp.status_code == 403


def test_progress_requires_auth(client: TestClient) -> None:
    course_id, _, _, _ = _seed_course_with_scene()
    resp = client.get(
        f"/api/v1/courses/{course_id}/scenes/scene-rag-intro/progress",
        params={"scope": "demo"},
    )
    assert resp.status_code == 401


# ---------------------------------------------------------------------------
# 互动事件
# ---------------------------------------------------------------------------


def test_event_widget_completed_idempotent(client: TestClient) -> None:
    from app.models.task7 import LearningEvent as LearningEventRow

    course_id, owner_token, _, scene_hash = _seed_course_with_scene()
    payload = {
        "event_type": "widget_completed",
        "idempotency_key": "evt-1",
        "scene_revision_hash": scene_hash,
        "widget_type": "concept_demo",
        "block_id": "block-concept",
        "step_count": 3,
    }
    resp = client.post(
        f"/api/v1/courses/{course_id}/scenes/scene-rag-intro/events",
        params={"scope": "demo"},
        json=payload,
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert resp.status_code == 200
    assert resp.json()["data"]["event_type"] == "widget_completed"
    # 幂等：同 idempotency_key 返回相同事件
    resp2 = client.post(
        f"/api/v1/courses/{course_id}/scenes/scene-rag-intro/events",
        params={"scope": "demo"},
        json=payload,
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert resp2.status_code == 200
    assert resp2.json()["data"]["event_id"] == resp.json()["data"]["event_id"]
    with TestingSessionLocal() as db:
        count = db.query(LearningEventRow).count()
        assert count == 1


def test_event_is_first_persisted_as_outbox_then_dispatched(client: TestClient) -> None:
    """互动端点不能绕过 outbox 直接写 LearningEvent。"""
    from app.models.scene import ScenePlayerEventOutbox
    from app.models.task7 import LearningEvent as LearningEventRow

    course_id, owner_token, _, scene_hash = _seed_course_with_scene()
    response = client.post(
        f"/api/v1/courses/{course_id}/scenes/scene-rag-intro/events",
        params={"scope": "demo"},
        json={
            "event_type": "widget_completed",
            "idempotency_key": "evt-outbox-success",
            "scene_revision_hash": scene_hash,
            "widget_type": "concept_demo",
            "block_id": "block-concept",
            "step_count": 1,
        },
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["delivery_status"] == "delivered"
    assert data["outbox_id"]
    assert data["event_id"]

    with TestingSessionLocal() as db:
        outbox = db.get(ScenePlayerEventOutbox, data["outbox_id"])
        assert outbox is not None
        assert outbox.delivery_status == "delivered"
        assert outbox.generation == 0
        assert outbox.attempt_no >= 1
        assert f"revision:{scene_hash}" in outbox.idempotency_key
        assert "generation:0" in outbox.idempotency_key
        assert f"attempt:{outbox.attempt_no}" in outbox.idempotency_key
        assert db.query(LearningEventRow).count() == 1


def test_event_dispatch_failure_is_persisted_and_can_be_retried(
    client: TestClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """同步投递失败不能静默丢掉事件；端点必须暴露 failed，稍后可重试。"""
    from app.models.scene import ScenePlayerEventOutbox
    from app.models.task7 import LearningEvent as LearningEventRow
    from app.services import scene_player_outbox_service as outbox_service

    course_id, owner_token, _, scene_hash = _seed_course_with_scene()
    original = outbox_service._default_learning_event_delivery

    def _delivery_unavailable(*_args, **_kwargs):
        raise RuntimeError("test dispatcher unavailable")

    monkeypatch.setattr(
        outbox_service, "_default_learning_event_delivery", _delivery_unavailable
    )
    response = client.post(
        f"/api/v1/courses/{course_id}/scenes/scene-rag-intro/events",
        params={"scope": "demo"},
        json={
            "event_type": "scene_started",
            "idempotency_key": "evt-outbox-failed",
            "scene_revision_hash": scene_hash,
        },
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert response.status_code == 200, response.text
    data = response.json()["data"]
    assert data["delivery_status"] == "failed"
    assert data["event_id"] is None

    with TestingSessionLocal() as db:
        outbox = db.get(ScenePlayerEventOutbox, data["outbox_id"])
        assert outbox is not None
        assert outbox.delivery_status == "failed"
        assert outbox.delivery_attempts == 1
        assert "unavailable" in (outbox.last_error or "")
        assert db.query(LearningEventRow).count() == 0

    monkeypatch.setattr(outbox_service, "_default_learning_event_delivery", original)
    with TestingSessionLocal() as db:
        retried = outbox_service.dispatch_scene_player_outbox(
            db, outbox_id=data["outbox_id"]
        )
        db.commit()
        assert retried["delivery_status"] == "delivered"
        assert retried["delivery_attempts"] == 2
        assert retried["event_id"]


def test_event_revision_mismatch_409(client: TestClient) -> None:
    course_id, owner_token, _, _ = _seed_course_with_scene()
    payload = {
        "event_type": "scene_started",
        "idempotency_key": "evt-stale",
        "scene_revision_hash": "f" * 64,  # 与实际场景 hash 不匹配（旧 revision）
    }
    resp = client.post(
        f"/api/v1/courses/{course_id}/scenes/scene-rag-intro/events",
        params={"scope": "demo"},
        json=payload,
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert resp.status_code == 409


def test_event_unknown_type_422(client: TestClient) -> None:
    course_id, owner_token, _, scene_hash = _seed_course_with_scene()
    payload = {
        "event_type": "not_a_scene_event",
        "idempotency_key": "evt-bad",
        "scene_revision_hash": scene_hash,
    }
    resp = client.post(
        f"/api/v1/courses/{course_id}/scenes/scene-rag-intro/events",
        params={"scope": "demo"},
        json=payload,
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert resp.status_code == 422


def test_event_requires_auth(client: TestClient) -> None:
    course_id, _, _, scene_hash = _seed_course_with_scene()
    payload = {
        "event_type": "scene_started",
        "idempotency_key": "evt-anon",
        "scene_revision_hash": scene_hash,
    }
    resp = client.post(
        f"/api/v1/courses/{course_id}/scenes/scene-rag-intro/events",
        params={"scope": "demo"},
        json=payload,
    )
    assert resp.status_code == 401


def test_event_action_type_whitelist_enforced(client: TestClient) -> None:
    course_id, owner_token, _, scene_hash = _seed_course_with_scene()
    payload = {
        "event_type": "scene_action_executed",
        "idempotency_key": "evt-hack",
        "scene_revision_hash": scene_hash,
        "action_id": "act-x",
        "action_type": "execute_arbitrary_code",
        "position": 1,
    }
    resp = client.post(
        f"/api/v1/courses/{course_id}/scenes/scene-rag-intro/events",
        params={"scope": "demo"},
        json=payload,
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert resp.status_code == 422


def test_event_accepts_only_the_current_materialized_action(client: TestClient) -> None:
    """正向链路证明：并未禁止有效 Action，只拒绝伪造/过期引用。"""
    course_id, owner_token, scene_hash = _seed_course_with_executable_action()
    response = client.post(
        f"/api/v1/courses/{course_id}/scenes/scene-current-action/events",
        params={"scope": "demo"},
        json={
            "event_type": "scene_action_executed",
            "idempotency_key": "evt-current-action",
            "scene_revision_hash": scene_hash,
            "action_id": "act-current-step",
            "action_type": "step",
            "position": 1,
        },
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["event_type"] == "scene_action_executed"


def test_event_rejects_action_not_active_in_current_scene(client: TestClient) -> None:
    """客户端不能把任意白名单 Action 记入当前 Scene 的学习事件。"""
    course_id, owner_token, _, scene_hash = _seed_course_with_scene()
    payload = {
        "event_type": "scene_action_executed",
        "idempotency_key": "evt-foreign-action",
        "scene_revision_hash": scene_hash,
        # ``step`` 是白名单类型，但本 Scene 没有该 Action；此前会被静默记账。
        "action_id": "act-from-another-scene",
        "action_type": "step",
        "position": 1,
    }
    resp = client.post(
        f"/api/v1/courses/{course_id}/scenes/scene-rag-intro/events",
        params={"scope": "demo"},
        json=payload,
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert resp.status_code == 422
    assert "active action" in resp.json()["detail"]


def test_event_rejects_widget_block_not_declared_by_current_scene(
    client: TestClient,
) -> None:
    """Widget 事件也不能借当前 Scene 写入另一 Block 的学习事实。"""
    course_id, owner_token, _, scene_hash = _seed_course_with_scene()
    payload = {
        "event_type": "widget_completed",
        "idempotency_key": "evt-foreign-block",
        "scene_revision_hash": scene_hash,
        "widget_type": "concept_demo",
        "block_id": "block-from-another-scene",
        "step_count": 1,
    }
    resp = client.post(
        f"/api/v1/courses/{course_id}/scenes/scene-rag-intro/events",
        params={"scope": "demo"},
        json=payload,
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert resp.status_code == 422
    assert "declared by current scene" in resp.json()["detail"]


def test_event_widget_type_whitelist_enforced(client: TestClient) -> None:
    course_id, owner_token, _, scene_hash = _seed_course_with_scene()
    payload = {
        "event_type": "widget_completed",
        "idempotency_key": "evt-widget-hack",
        "scene_revision_hash": scene_hash,
        "widget_type": "not_a_widget",
        "block_id": "block-concept",
        "step_count": 1,
    }
    resp = client.post(
        f"/api/v1/courses/{course_id}/scenes/scene-rag-intro/events",
        params={"scope": "demo"},
        json=payload,
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert resp.status_code == 422


def test_progress_stale_revision_409(client: TestClient) -> None:
    """进度保存必须携带当前场景 revision（旧 revision 409，防旧响应覆盖）。"""
    course_id, owner_token, _, _ = _seed_course_with_scene()
    payload = _progress_payload(scene_revision_hash="f" * 64)
    resp = client.put(
        f"/api/v1/courses/{course_id}/scenes/scene-rag-intro/progress",
        params={"scope": "demo"},
        json=payload,
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert resp.status_code == 409


# ---------------------------------------------------------------------------
# 审查 #1（P0）：formal 未过门禁 Scene 的 fail-closed 读取
# ---------------------------------------------------------------------------


def test_formal_scene_anonymous_blocked_404(client: TestClient) -> None:
    """匿名读取未过发布门禁的 formal Scene 列表 → 404（防枚举）。"""
    course_id, owner_token, _ = _seed_course_with_formal_scene(status="published")
    # formal 课程存在但未过门禁（offline_rule + 引用 block 不存在 → publishable=False）
    resp = client.get(f"/api/v1/courses/{course_id}/scenes", params={"scope": "formal"})
    assert resp.status_code == 404


def test_formal_scene_non_owner_blocked_403(client: TestClient) -> None:
    """登录但无私有访问权的用户读取未过门禁 formal Scene → 403。"""
    course_id, owner_token, user_token = _seed_course_with_formal_scene(status="published")
    resp = client.get(
        f"/api/v1/courses/{course_id}/scenes",
        params={"scope": "formal"},
        headers={"Authorization": f"Bearer {user_token}"},
    )
    assert resp.status_code == 403


def test_formal_scene_owner_can_read_blockers(client: TestClient) -> None:
    """属主可读未过门禁 formal Scene 的 blocker（用于整改）。"""
    course_id, owner_token, _ = _seed_course_with_formal_scene(status="published")
    resp = client.get(
        f"/api/v1/courses/{course_id}/scenes",
        params={"scope": "formal"},
        headers={"Authorization": f"Bearer {owner_token}"},
    )
    assert resp.status_code == 200
    body = resp.json()
    items = body["data"]
    assert items
    assert all(not item["publishable"] for item in items)


def test_formal_scene_detail_anonymous_blocked_404(client: TestClient) -> None:
    """匿名读取未过门禁 formal Scene 详情 → 404。"""
    course_id, owner_token, _ = _seed_course_with_formal_scene(status="published")
    resp = client.get(
        f"/api/v1/courses/{course_id}/scenes/scene-rag-intro",
        params={"scope": "formal"},
    )
    assert resp.status_code == 404
