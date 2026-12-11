"""Stage 10 Scene/Action/Player Progress 服务测试（scene_service / player_progress_service）。

覆盖（docs/designs/stage10-scene-action-web-player-schema-v1.md）：
- materialize_scene：物化、幂等（相同内容 unchanged）、内容变化 append 新 revision + 更新 active；
- materialize_actions：绑定 scene_revision_hash、revision 不匹配拒绝、scope 不一致拒绝；
- load_active_scene：roundtrip 重建、blocker（无 active revision、hash 不匹配）；
- validate_action_executable：revision 绑定、白名单、来源、跨课程目标；
- scene_publishable：legacy/offline_rule/demo/audit 非 passed 阻断（fail closed）；
- player_progress：幂等保存（重复 idempotency_key 返回已有）、generation 旧响应拒绝、
  终态不可逆、resume_available（revision 匹配判断）。

运行：python -m pytest tests/test_scene_service.py -q
"""

from __future__ import annotations

import hashlib
import sys
from pathlib import Path

_BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.base import Base
from app.models.course import Course, CourseSlide
from app.models.scene import (
    Scene as SceneRow,
    SceneAction as SceneActionRow,
    SceneRevision as SceneRevisionRow,
)
from app.models.user import UserAccount
from app.schemas.scene import TypedScene, TypedSceneAction
from app.schemas.scene_action_bodies import SpeechPayload, StepPayload
from app.schemas.typed_block import TypedContentBlock
from app.services.content_block_persistence_service import materialize_blocks
from app.services.content_block_revision import compute_block_revision_hash
from app.services.player_progress_service import (
    load_latest_progress,
    resume_available,
    save_progress,
)
from app.services.scene_service import (
    compute_action_content_hash_for_action,
    compute_scene_hash,
    load_active_scene,
    materialize_actions,
    materialize_scene,
    scene_publishable,
    validate_action_executable,
)

engine = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
    future=True,
)
TestingSessionLocal = sessionmaker(
    autocommit=False, autoflush=False, bind=engine, class_=Session, future=True
)

H2 = hashlib.sha256(b"other").hexdigest()


def _demo_block() -> TypedContentBlock:
    """The Action fixture's Block is an active canonical Block, not a fake id."""
    return TypedContentBlock(
        block_id="block-concept",
        block_type="concept",
        block_category="required_knowledge",
        course_id=1,
        position=1,
        title="RAG 概念",
        body={
            "block_type": "concept",
            "text": "RAG 即检索增强生成。",
            "key_terms": ["RAG"],
        },
        difficulty="foundational",
        display_hint=None,
        canonical_source_anchor={
            "document_version_id": 1,
            "canonical_chunk_id": 2,
        },
        knowledge_point_key="rag:concept",
        knowledge_point_id=1,
        knowledge_point_version=1,
        knowledge_tags=["rag"],
        execution_mode="offline_rule",
        provider_role="none",
        data_scope="demo",
        formal_gate_refs=[],
        audit_status="passed",
        validator_version="typed.block.v1.validator.3",
        stale=False,
        governance_revision=0,
        legacy=False,
    )


H = compute_block_revision_hash(_demo_block())


def _declared_action_hash() -> str:
    """返回默认 speech Action 的稳定内容 hash（不依赖 scene revision hash）。"""
    action = TypedSceneAction(
        action_id="act-speak",
        action_type="speech",
        scene_id="scene-rag-intro",
        scene_revision_hash="0" * 64,
        position=1,
        payload=SpeechPayload(action_type="speech", text="RAG 即检索增强生成"),
        bind_block_id="block-concept",
        canonical_source_anchor={"document_version_id": 1, "canonical_chunk_id": 2},
        execution_mode="offline_rule",
        provider_role="none",
        data_scope="demo",
    )
    return compute_action_content_hash_for_action(action)


@pytest.fixture(autouse=True)
def _db():
    Base.metadata.create_all(bind=engine)
    with TestingSessionLocal() as db:
        db.add(UserAccount(id=1, username="p", password_hash="x", role="user", status="active"))
        db.add(Course(id=1, user_id=1, title="c", domain="rag", status="draft"))
        materialize_blocks(db, [_demo_block()], operator="scene-test-fixture")
        db.commit()
    yield
    Base.metadata.drop_all(bind=engine)


def _scene(**overrides) -> TypedScene:
    base = dict(
        scene_id="scene-rag-intro",
        course_id=1,
        position=1,
        title="RAG 简介",
        scene_type="lecture",
        blocks=[{"block_id": "block-concept", "revision_hash": H, "role": "primary"}],
        actions=[
            {
                "action_id": "act-speak",
                "position": 1,
                "content_hash": _declared_action_hash(),
            }
        ],
        execution_mode="offline_rule",
        provider_role="none",
        data_scope="demo",
    )
    base.update(overrides)
    return TypedScene(**base)


def _action(scene_hash: str | None = None, **overrides) -> TypedSceneAction:
    if scene_hash is None:
        scene_hash = compute_scene_hash(_scene())
    base = dict(
        action_id="act-speak",
        action_type="speech",
        scene_id="scene-rag-intro",
        scene_revision_hash=scene_hash,
        position=1,
        payload=SpeechPayload(action_type="speech", text="RAG 即检索增强生成"),
        bind_block_id="block-concept",
        canonical_source_anchor={"document_version_id": 1, "canonical_chunk_id": 2},
        execution_mode="offline_rule",
        provider_role="none",
        data_scope="demo",
    )
    base.update(overrides)
    return TypedSceneAction(**base)


# ---------------------------------------------------------------------------
# Scene 物化
# ---------------------------------------------------------------------------


def test_materialize_scene_idempotent_and_append_revision() -> None:
    with TestingSessionLocal() as db:
        scene = _scene()
        first = materialize_scene(db, scene, operator="tester")
        assert first["materialized"] is True
        # 相同内容幂等
        again = materialize_scene(db, scene, operator="tester")
        assert again["unchanged"] is True
        revisions = db.scalars(
            select(SceneRevisionRow).where(SceneRevisionRow.scene_id == scene.scene_id)
        ).all()
        assert len(revisions) == 1
        # 内容变化（blocks 引用变化）append 新 revision + active 指针更新
        changed = _scene(
            blocks=[{"block_id": "block-concept", "revision_hash": H2, "role": "primary"}]
        )
        updated = materialize_scene(db, changed, operator="tester")
        assert updated["updated"] is True
        revisions = db.scalars(
            select(SceneRevisionRow)
            .where(SceneRevisionRow.scene_id == scene.scene_id)
            .order_by(SceneRevisionRow.revision_no)
        ).all()
        assert [r.revision_no for r in revisions] == [1, 2]
        row = db.scalar(
            select(SceneRow).where(SceneRow.scene_id == scene.scene_id)
        )
        assert row.active_revision_id == revisions[-1].id


def test_materialize_scene_identity_mismatch_rejected() -> None:
    with TestingSessionLocal() as db:
        materialize_scene(db, _scene(), operator="tester")
        with pytest.raises(ValueError):
            materialize_scene(
                db,
                _scene(legacy=True, legacy_from="legacy-test"),
                operator="tester",
            )


def test_scene_content_hash_covers_rendered_content_and_truth() -> None:
    """任何会改变播放器语义或正式真值的字段都必须产生新 revision。"""
    baseline = _scene()
    variants = (
        _scene(title="RAG 原理"),
        _scene(scene_type="interactive"),
        _scene(chapter_key="chapter-rag"),
        _scene(learning_objectives=["解释检索与生成的关系"]),
        _scene(knowledge_point_key="rag:retrieval"),
        _scene(execution_mode="seed"),
        _scene(provider_role="generation"),
    )

    baseline_hash = compute_scene_hash(baseline)
    assert all(compute_scene_hash(variant) != baseline_hash for variant in variants)


def test_materialize_scene_same_public_id_is_scoped_by_course_and_scope() -> None:
    """同一课程外的同名 scene 不能因旧的全局唯一约束写入失败。"""
    with TestingSessionLocal() as db:
        db.add(Course(id=2, user_id=1, title="other", domain="rag", status="draft"))
        db.commit()

        first = materialize_scene(db, _scene(), operator="tester")
        second = materialize_scene(
            db,
            _scene(course_id=2),
            operator="tester",
        )
        db.flush()

        rows = db.scalars(
            select(SceneRow).where(SceneRow.scene_id == "scene-rag-intro")
        ).all()
        assert first["materialized"] is True
        assert second["materialized"] is True
        assert {(row.course_id, row.data_scope) for row in rows} == {
            (1, "demo"),
            (2, "demo"),
        }


# ---------------------------------------------------------------------------
# Action 物化
# ---------------------------------------------------------------------------


def test_materialize_actions_binds_scene_revision() -> None:
    with TestingSessionLocal() as db:
        scene = _scene()
        materialize_scene(db, scene, operator="tester")
        action = _action()
        stats = materialize_actions(db, scene, [action], operator="tester")
        assert stats["materialized"] == 1
        # 幂等
        again = materialize_actions(db, scene, [action], operator="tester")
        assert again["unchanged"] == 1
        rows = db.scalars(select(SceneActionRow)).all()
        assert len(rows) == 1


def test_materialize_actions_rejects_stale_revision_binding() -> None:
    with TestingSessionLocal() as db:
        scene = _scene()
        materialize_scene(db, scene, operator="tester")
        with pytest.raises(ValueError):
            materialize_actions(db, scene, [_action(scene_hash=H2)], operator="tester")


def test_materialize_actions_scope_mismatch_rejected() -> None:
    with TestingSessionLocal() as db:
        scene = _scene()
        materialize_scene(db, scene, operator="tester")
        with pytest.raises(ValueError):
            materialize_actions(
                db, scene, [_action(data_scope="test")], operator="tester"
            )


def test_materialize_actions_wrong_scene_rejected() -> None:
    with TestingSessionLocal() as db:
        scene = _scene()
        materialize_scene(db, scene, operator="tester")
        with pytest.raises(ValueError):
            materialize_actions(
                db, scene, [_action(scene_id="scene-other")], operator="tester"
            )


def test_materialize_actions_rejects_action_bound_outside_active_scene_blocks() -> None:
    """Action 不得绑定未在当前 Scene 声明的 Block，即使 action 自身合同合法。"""
    with TestingSessionLocal() as db:
        scene = _scene()
        materialize_scene(db, scene, operator="tester")
        with pytest.raises(ValueError, match="bind_block_id"):
            materialize_actions(
                db,
                scene,
                [_action(bind_block_id="block-not-in-scene")],
                operator="tester",
            )


# ---------------------------------------------------------------------------
# 读取
# ---------------------------------------------------------------------------


def test_load_active_scene_roundtrip() -> None:
    with TestingSessionLocal() as db:
        scene = _scene()
        materialize_scene(db, scene, operator="tester")
        materialize_actions(db, scene, [_action()], operator="tester")
        loaded, actions, blockers = load_active_scene(
            db, 1, "scene-rag-intro", data_scope="demo"
        )
        assert loaded is not None
        assert blockers == []
        assert loaded.scene_id == "scene-rag-intro"
        assert loaded.content_revision_hash == compute_scene_hash(scene)
        assert len(actions) == 1
        assert actions[0].action_id == "act-speak"


def test_load_active_scene_reports_missing_declared_action() -> None:
    """Scene revision 中声明的 Action 必须与当前 revision 的实际 Action 一一对应。"""
    with TestingSessionLocal() as db:
        scene = _scene()
        materialize_scene(db, scene, operator="tester")

        loaded, actions, blockers = load_active_scene(
            db, 1, "scene-rag-intro", data_scope="demo"
        )

        assert loaded is not None
        assert actions == []
        assert any("declared action" in blocker for blocker in blockers)


def test_load_active_scene_missing_returns_blocker() -> None:
    with TestingSessionLocal() as db:
        loaded, actions, blockers = load_active_scene(
            db, 1, "scene-absent", data_scope="demo"
        )
        assert loaded is None
        assert actions == []
        assert blockers


def test_load_active_scene_scope_filter() -> None:
    with TestingSessionLocal() as db:
        materialize_scene(db, _scene(), operator="tester")
        loaded, _, blockers = load_active_scene(
            db, 1, "scene-rag-intro", data_scope="formal"
        )
        assert loaded is None
        assert blockers  # scope 不匹配 → 找不到


# ---------------------------------------------------------------------------
# Action 执行校验
# ---------------------------------------------------------------------------


def test_validate_action_executable_ok() -> None:
    scene = _scene()
    scene.content_revision_hash = compute_scene_hash(scene)
    action = _action(scene_hash=scene.content_revision_hash)
    assert validate_action_executable(action, scene=scene) == []


def test_validate_action_executable_revision_mismatch() -> None:
    scene = _scene()
    scene.content_revision_hash = H2
    action = _action(scene_hash=H)
    blockers = validate_action_executable(action, scene=scene)
    assert any("revision" in b for b in blockers)


def test_validate_action_executable_unknown_type() -> None:
    scene = _scene()
    scene.content_revision_hash = compute_scene_hash(scene)
    # model_copy 跳过 validators（阶段 9 同模式）：构造合同层之外的非法 Action，测服务层兜底
    action = _action().model_copy(
        update={"action_type": "hack", "payload": {"action_type": "hack"}}
    )
    blockers = validate_action_executable(action, scene=scene)
    assert any("whitelist" in b for b in blockers)


def test_validate_action_executable_no_source() -> None:
    scene = _scene()
    scene.content_revision_hash = compute_scene_hash(scene)
    # model_copy 跳过 validators：构造无来源 Action，测服务层来源兜底
    action = _action().model_copy(
        update={"canonical_source_anchor": None, "knowledge_insufficient": False}
    )
    blockers = validate_action_executable(action, scene=scene)
    assert any("knowledge" in b for b in blockers)


def test_cross_course_scene_blocked_at_read_layer() -> None:
    """跨课程防护在读取层：load_active_scene 按请求 course_id 过滤，不返回他课 Scene。"""
    with TestingSessionLocal() as db:
        # 课程 2 存在但没有 scene
        db.add(Course(id=2, user_id=1, title="other", domain="rag", status="draft"))
        db.commit()
        materialize_scene(db, _scene(), operator="tester")
        # 用 course_id=2 请求 course_id=1 的 scene → 找不到（blocker）
        loaded, _, blockers = load_active_scene(db, 2, "scene-rag-intro", data_scope="demo")
        assert loaded is None
        assert blockers


def test_cross_course_active_revision_pointer_blocked() -> None:
    """审查 #2（P0）：active_revision_id 指向他课 revision 时读取必须 fail-closed。

    课程 A 的 scene 指针被改成课程 B 的 revision 后，读取不得返回 B 的内容，
    也不得泄漏 B 的标题等元数据。
    """
    with TestingSessionLocal() as db:
        db.add(Course(id=2, user_id=1, title="other", domain="rag", status="draft"))
        db.commit()
        # 课程 1 的 scene 与 revision
        materialize_scene(db, _scene(), operator="tester")
        # 课程 2 的 scene 与 revision
        scene_b = _scene(
            scene_id="scene-other",
            course_id=2,
            data_scope="demo",
            blocks=[{"block_id": "block-b", "revision_hash": H2, "role": "primary"}],
        )
        materialize_scene(db, scene_b, operator="tester")
        # 恶意/错误指针：课程 1 的 scene 指向课程 2 的 revision
        row_a = db.scalar(
            select(SceneRow).where(SceneRow.scene_id == "scene-rag-intro")
        )
        rev_b = db.scalar(
            select(SceneRevisionRow).where(SceneRevisionRow.scene_id == "scene-other")
        )
        assert row_a is not None and rev_b is not None
        row_a.active_revision_id = rev_b.id
        db.commit()
        loaded, _, blockers = load_active_scene(db, 1, "scene-rag-intro", data_scope="demo")
        assert loaded is None
        assert any("identity mismatch" in b for b in blockers)


# ---------------------------------------------------------------------------
# 发布判断
# ---------------------------------------------------------------------------


def test_scene_publishable_fail_closed() -> None:
    scene = _scene()  # offline_rule + demo
    scene.content_revision_hash = compute_scene_hash(scene)
    action = _action(scene_hash=scene.content_revision_hash)
    with TestingSessionLocal() as db:
        ok, reasons = scene_publishable(db, scene, [action])
    assert not ok
    assert any("offline_rule" in r or "execution_mode" in r for r in reasons)
    assert any("data_scope" in r for r in reasons)


def test_scene_publishable_audit_not_passed() -> None:
    scene = _scene(
        execution_mode="real_provider",
        provider_role="generation",
        data_scope="formal",
        audit_status="pending",
    )
    scene.content_revision_hash = compute_scene_hash(scene)
    with TestingSessionLocal() as db:
        ok, reasons = scene_publishable(
            db, scene, [_action(scene_hash=scene.content_revision_hash)]
        )
    assert not ok
    assert any("audit_status" in r for r in reasons)


def test_scene_publishable_legacy_blocked() -> None:
    scene = _scene(
        legacy=True,
        legacy_from="phase5.courseware.v1",
        execution_mode="unknown",
        data_scope="demo",
    )
    scene.content_revision_hash = compute_scene_hash(scene)
    action = _action(scene_hash=scene.content_revision_hash, execution_mode="unknown")
    with TestingSessionLocal() as db:
        ok, reasons = scene_publishable(db, scene, [action])
    assert not ok
    assert any("legacy" in r for r in reasons)


def test_scene_publishable_unknown_block_ref_blocked() -> None:
    """审查 #1（P0）：引用不存在的 Block 阻断正式发布（fail closed）。"""
    scene = _scene(
        execution_mode="real_provider",
        provider_role="generation",
        data_scope="formal",
        audit_status="passed",
        blocks=[
            {
                "block_id": "block-missing",
                "revision_hash": H,
                "role": "primary",
            }
        ],
    )
    scene.content_revision_hash = compute_scene_hash(scene)
    with TestingSessionLocal() as db:
        ok, reasons = scene_publishable(
            db, scene, [_action(scene_hash=scene.content_revision_hash)]
        )
    assert not ok
    assert any("unknown block" in r for r in reasons)


def test_scene_publishable_non_active_block_revision_blocked() -> None:
    """审查 #1（P0）：引用 Block 的 revision 不是当前 active revision 时阻断。"""
    from app.services.content_block_persistence_service import materialize_blocks
    from app.schemas.typed_block import TypedContentBlock

    block = TypedContentBlock(
        schema_version="typed.block.v1",
        block_id="block-formal-concept",
        block_type="concept",
        block_category="required_knowledge",
        course_id=1,
        position=2,
        title="RAG 概念",
        body={
            "block_type": "concept",
            "text": "RAG 即检索增强生成。",
            "key_terms": ["RAG"],
        },
        difficulty="foundational",
        display_hint=None,
        canonical_source_anchor={
            "document_version_id": 1,
            "canonical_chunk_id": 2,
            "index_version_id": 3,
        },
        knowledge_point_key="rag:concept",
        knowledge_point_id=1,
        knowledge_point_version=1,
        knowledge_tags=["rag"],
        execution_mode="real_provider",
        provider_role="generation",
        data_scope="formal",
        formal_gate_refs=[],
        audit_status="passed",
        validator_version="typed.block.v1.validator.3",
        stale=False,
        governance_revision=1,
        legacy=False,
    )
    with TestingSessionLocal() as db:
        materialize_blocks(db, [block], operator="tester")
        # 先物化一个真实 block revision，再让 scene 引用一个错误（非 active）hash
        scene = _scene(
            execution_mode="real_provider",
            provider_role="generation",
            data_scope="formal",
            audit_status="passed",
            blocks=[
                {
                    "block_id": "block-formal-concept",
                    "revision_hash": H2,  # 不是 active revision
                    "role": "primary",
                }
            ],
        )
        scene.content_revision_hash = compute_scene_hash(scene)
        ok, reasons = scene_publishable(
            db,
            scene,
            [
                _action(
                    scene_hash=scene.content_revision_hash,
                    bind_block_id="block-formal-concept",
                    execution_mode="real_provider",
                    provider_role="generation",
                    data_scope="formal",
                )
            ],
        )
    assert not ok
    assert any("active revision" in r for r in reasons)


# ---------------------------------------------------------------------------
# 播放进度
# ---------------------------------------------------------------------------


def _save(db, **overrides) -> dict:
    base = dict(
        user_id=1,
        course_id=1,
        scene_id="scene-rag-intro",
        scene_revision_hash=H,
        status="PLAYING",
        last_action_position=1,
        last_block_id="block-concept",
        generation=0,
        idempotency_key="idem-1",
        execution_mode="offline_rule",
        provider_role="none",
        data_scope="demo",
    )
    base.update(overrides)
    return save_progress(db, **base)


def test_save_progress_idempotent() -> None:
    with TestingSessionLocal() as db:
        payload, created = _save(db)
        assert created is True
        again, created2 = _save(db)
        assert created2 is False
        assert again["idempotency_key"] == "idem-1"


def test_save_progress_stale_generation_rejected() -> None:
    with TestingSessionLocal() as db:
        _save(db, generation=1)
        with pytest.raises(ValueError):
            _save(db, generation=0, idempotency_key="idem-2")


def test_save_progress_terminal_irreversible() -> None:
    with TestingSessionLocal() as db:
        _save(db, status="COMPLETED", generation=0)
        with pytest.raises(ValueError):
            _save(db, status="PLAYING", generation=0, idempotency_key="idem-2")


def test_save_progress_terminal_advance_ok() -> None:
    with TestingSessionLocal() as db:
        _save(db, status="COMPLETED", generation=0)
        _save(db, status="COMPLETED", generation=1, idempotency_key="idem-2")
        assert True


def test_save_progress_higher_generation_restarts_after_terminal() -> None:
    """终态只封闭当前 generation；用户显式重播必须创建下一 generation。"""
    with TestingSessionLocal() as db:
        _save(db, status="COMPLETED", generation=0, idempotency_key="done-g0")
        restarted, created = _save(
            db,
            status="PLAYING",
            generation=1,
            idempotency_key="restart-g1",
        )
        assert created is True
        assert restarted["generation"] == 1
        assert restarted["status"] == "PLAYING"


def test_save_progress_idempotency_isolated_by_data_scope() -> None:
    """同一用户/课程/scene/key 在不同 scope 不能相互覆盖或被误判为重放。"""
    with TestingSessionLocal() as db:
        demo, demo_created = _save(
            db,
            idempotency_key="same-key",
            data_scope="demo",
        )
        formal, formal_created = _save(
            db,
            idempotency_key="same-key",
            data_scope="formal",
            execution_mode="real_provider",
            provider_role="generation",
        )
        assert demo_created is True
        assert formal_created is True
        assert demo["data_scope"] == "demo"
        assert formal["data_scope"] == "formal"


def test_save_progress_persists_revision_generation_scoped_outbox() -> None:
    """每次新的播放进度必须同事务写入可重试的 outbox 意图。

    该测试先固定审查发现的缺口：旧实现只写 progress，且相同客户端键会
    跨内容 revision 被误判为重放。outbox 的幂等键必须带 revision、generation
    与服务器分配的 attempt，不能依赖前端声明这些真值。
    """
    outbox_table = Base.metadata.tables.get("scene_player_event_outbox")
    assert outbox_table is not None, "progress save must create a durable outbox row"

    with TestingSessionLocal() as db:
        first, first_created = _save(db, idempotency_key="outbox-key")
        assert first_created is True
        duplicate, duplicate_created = _save(db, idempotency_key="outbox-key")
        assert duplicate_created is False
        # 新 revision + 相同客户端幂等键不是旧 revision 的重放。
        next_revision, next_created = _save(
            db,
            scene_revision_hash=H2,
            generation=0,
            idempotency_key="outbox-key",
        )
        assert next_created is True
        assert first["scene_revision_hash"] == H
        assert duplicate["scene_revision_hash"] == H
        assert next_revision["scene_revision_hash"] == H2

        rows = db.execute(outbox_table.select().order_by(outbox_table.c.id)).mappings().all()
        assert len(rows) == 2
        assert rows[0]["delivery_status"] == "pending"
        assert rows[0]["scene_revision_hash"] == H
        assert rows[0]["generation"] == 0
        assert rows[0]["attempt_no"] >= 1
        assert f"revision:{H}" in rows[0]["idempotency_key"]
        assert "generation:0" in rows[0]["idempotency_key"]
        assert f"attempt:{rows[0]['attempt_no']}" in rows[0]["idempotency_key"]


def test_scene_player_outbox_failed_delivery_is_persisted_and_retryable() -> None:
    """投递器错误必须留下 failed 状态，并由显式重试而非静默忽略恢复。"""
    outbox_table = Base.metadata.tables.get("scene_player_event_outbox")
    assert outbox_table is not None, "progress save must create a durable outbox row"

    from app.services.scene_player_outbox_service import dispatch_scene_player_outbox

    with TestingSessionLocal() as db:
        _save(db, idempotency_key="delivery-key")
        outbox = db.execute(outbox_table.select()).mappings().one()

        def _broken_delivery(_message):
            raise RuntimeError("test delivery unavailable")

        failed = dispatch_scene_player_outbox(
            db,
            outbox_id=outbox["id"],
            delivery_handler=_broken_delivery,
        )
        assert failed["delivery_status"] == "failed"
        assert failed["delivery_attempts"] == 1
        assert "unavailable" in failed["last_error"]

        delivered = dispatch_scene_player_outbox(
            db,
            outbox_id=outbox["id"],
            delivery_handler=lambda _message: {"delivered": True},
        )
        assert delivered["delivery_status"] == "delivered"
        assert delivered["delivery_attempts"] == 2


# ---------------------------------------------------------------------------
# Legacy 投影
# ---------------------------------------------------------------------------


def _legacy_slide(slide_no: int = 1) -> CourseSlide:
    slide = CourseSlide()
    slide.slide_no = slide_no
    slide.title = "RAG 概览"
    return slide


def test_legacy_scene_projection() -> None:
    from app.services.scene_legacy_adapter import (
        adapt_course_slide_to_legacy_scene,
        legacy_scene_actions,
    )

    scene = adapt_course_slide_to_legacy_scene(
        _legacy_slide(1), course_id=1, generation_source=None
    )
    assert scene.legacy is True
    assert scene.legacy_from == "phase5.courseware.v1"
    assert scene.execution_mode == "unknown"  # 无证据禁止伪标
    assert scene.data_scope == "demo"
    assert scene.audit_status == "warning"

    scene2 = adapt_course_slide_to_legacy_scene(
        _legacy_slide(2), course_id=1, generation_source="seed"
    )
    assert scene2.execution_mode == "seed"
    assert scene2.scene_id == "legacy-slide-2"

    actions = legacy_scene_actions(scene, step_count=3)
    assert len(actions) == 3
    assert all(a.knowledge_insufficient for a in actions)
    assert all(a.action_type == "step" for a in actions)


def test_load_latest_progress_and_resume() -> None:
    with TestingSessionLocal() as db:
        assert load_latest_progress(db, user_id=1, course_id=1, scene_id="scene-rag-intro") is None
        _save(db)
        progress = load_latest_progress(db, user_id=1, course_id=1, scene_id="scene-rag-intro")
        assert progress is not None
        assert resume_available(progress, H) is True
        assert resume_available(progress, H2) is False  # revision 不匹配 → 不续播


# ---------------------------------------------------------------------------
# 互动 LearningEvent
# ---------------------------------------------------------------------------


def test_scene_event_idempotent_and_truth_dimensions() -> None:
    from app.models.task7 import LearningEvent as LearningEventRow
    from app.services.scene_interaction_service import (
        record_scene_action_executed,
        record_widget_attempt,
        record_widget_completed,
    )

    with TestingSessionLocal() as db:
        first = record_widget_completed(
            db,
            user_id=1,
            course_id=1,
            scene_id="scene-rag-intro",
            scene_revision_hash=H,
            widget_type="concept_demo",
            block_id="block-concept",
            step_count=3,
            execution_mode="offline_rule",
            provider_role="none",
            data_scope="demo",
            idempotency_key="w-1",
        )
        assert first.event_type == "widget_completed"
        # 幂等：同 idempotency_key 重复返回已有
        again = record_widget_completed(
            db,
            user_id=1,
            course_id=1,
            scene_id="scene-rag-intro",
            scene_revision_hash=H,
            widget_type="concept_demo",
            block_id="block-concept",
            step_count=3,
            execution_mode="offline_rule",
            provider_role="none",
            data_scope="demo",
            idempotency_key="w-1",
        )
        assert again.id == first.id
        rows = db.scalars(select(LearningEventRow)).all()
        assert len(rows) == 1

        action_event = record_scene_action_executed(
            db,
            user_id=1,
            course_id=1,
            scene_id="scene-rag-intro",
            scene_revision_hash=H,
            action_id="act-speak",
            action_type="speech",
            position=1,
            execution_mode="offline_rule",
            provider_role="none",
            data_scope="demo",
            idempotency_key="a-1",
        )
        assert action_event.event_payload["event_type"] == "scene_action_executed"
        assert action_event.event_payload["action_type"] == "speech"
        assert action_event.evidence_payload["data_scope"] == "demo"
        assert action_event.contract_version == "player.progress.v1"

        attempt = record_widget_attempt(
            db,
            user_id=1,
            course_id=1,
            scene_id="scene-rag-intro",
            scene_revision_hash=H,
            widget_type="retrieval_flow_sort",
            block_id="block-steps",
            correct=True,
            attempts=2,
            execution_mode="offline_rule",
            provider_role="none",
            data_scope="demo",
            idempotency_key="t-1",
        )
        assert attempt.event_payload["correct"] is True
        assert attempt.event_payload["attempts"] == 2
        db.commit()


def test_scene_event_unknown_type_rejected() -> None:
    from app.services.scene_interaction_service import append_scene_event

    with TestingSessionLocal() as db:
        with pytest.raises(ValueError):
            append_scene_event(
                db,
                user_id=1,
                course_id=1,
                event_type="not_a_scene_event",
                idempotency_key="x",
                scene_id="scene-rag-intro",
                scene_revision_hash=H,
                event_payload={},
                execution_mode="offline_rule",
                provider_role="none",
                data_scope="demo",
            )
