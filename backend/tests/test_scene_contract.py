"""Stage 10 Scene/Action/Player Progress 合同测试（scene.v1 / action.v1 / player.progress.v1）。

覆盖（docs/designs/stage10-scene-action-web-player-schema-v1.md）：
- 合法 Scene/Action/Progress 构造与字段约束；
- Action 白名单：未知 action_type 拒绝、guard 行为；
- 知识性 Action 来源继承：必须 bind_block_id + canonical_source_anchor 或 knowledge_insufficient；
- canonical_source_anchor 与 knowledge_insufficient 互斥；
- 未知 schema_version 拒绝；
- blocks/actions 引用唯一性、primary block 至少 1 个、position 唯一；
- legacy 一致性（legacy_from 必填、formal scope 禁止）；
- branch 不能指向当前 scene；
- widget 模板类型枚举；
- 同一 Artifact 不得证明多个门禁；
- 播放器进度状态枚举与幂等键约束。

运行：python -m pytest tests/test_scene_contract.py -q
"""

from __future__ import annotations

import hashlib

import pytest
from pydantic import ValidationError

from app.schemas.scene import (
    ACTION_TYPES,
    PLAYER_PROGRESS_CONTRACT_VERSION,
    PlayerProgress,
    TypedScene,
    TypedSceneAction,
    is_action_type,
)
from app.schemas.scene_action_bodies import (
    AskPayload,
    BranchPayload,
    BranchOption,
    CheckPayload,
    HighlightPayload,
    SpeechPayload,
    StepPayload,
    WhiteboardPayload,
    WidgetPayload,
)

H = hashlib.sha256(b"content").hexdigest()


def _scene(**overrides) -> TypedScene:
    base = dict(
        scene_id="scene-rag-intro",
        course_id=1,
        position=1,
        title="RAG 简介",
        scene_type="lecture",
        blocks=[{"block_id": "block-concept", "revision_hash": H, "role": "primary"}],
        actions=[{"action_id": "act-speak", "position": 1, "content_hash": H}],
        execution_mode="offline_rule",
        provider_role="none",
        data_scope="demo",
    )
    base.update(overrides)
    return TypedScene(**base)


def _action(action_type: str = "speech", **overrides) -> TypedSceneAction:
    payloads = {
        "speech": SpeechPayload(action_type="speech", text="RAG 即检索增强生成"),
        "highlight": HighlightPayload(action_type="highlight", highlight_key="steps.0.text"),
        "step": StepPayload(action_type="step", step_no=1, total_steps=3),
        "ask": AskPayload(action_type="ask", question="R 代表什么？"),
        "check": CheckPayload(action_type="check", check_target="concept-retrieval"),
        "branch": BranchPayload(
            action_type="branch",
            branches=[
                BranchOption(label="继续", target_kind="scene", target_id="scene-rag-next"),
                BranchOption(label="复习", target_kind="block", target_id="block-concept"),
            ],
        ),
        "whiteboard": WhiteboardPayload(
            action_type="whiteboard",
            shapes=[{"kind": "rect", "x": 10, "y": 10, "width": 20, "height": 20}],
        ),
        "widget": WidgetPayload(
            action_type="widget",
            widget_type="concept_demo",
            widget_payload={"step_count": 3},
        ),
    }
    base = dict(
        action_id="act-1",
        action_type=action_type,
        scene_id="scene-rag-intro",
        scene_revision_hash=H,
        position=1,
        payload=payloads[action_type],
        bind_block_id="block-concept",
        canonical_source_anchor={"document_version_id": 1, "canonical_chunk_id": 2},
        execution_mode="offline_rule",
        provider_role="none",
        data_scope="demo",
    )
    base.update(overrides)
    return TypedSceneAction(**base)


def _progress(**overrides) -> PlayerProgress:
    base = dict(
        user_id=1,
        course_id=1,
        scene_id="scene-rag-intro",
        scene_revision_hash=H,
        status="PLAYING",
        last_action_position=1,
        idempotency_key="idem-1",
        execution_mode="offline_rule",
        provider_role="none",
        data_scope="demo",
    )
    base.update(overrides)
    return PlayerProgress(**base)


# ---------------------------------------------------------------------------
# Scene
# ---------------------------------------------------------------------------


def test_scene_valid() -> None:
    scene = _scene()
    assert scene.schema_version == "scene.v1"
    assert scene.blocks[0].block_id == "block-concept"
    assert scene.actions[0].action_id == "act-speak"


def test_scene_unknown_schema_version_rejected() -> None:
    with pytest.raises(ValidationError):
        _scene(schema_version="scene.v2")


def test_scene_requires_at_least_one_block() -> None:
    with pytest.raises(ValidationError):
        _scene(blocks=[])


def test_scene_requires_primary_block() -> None:
    with pytest.raises(ValidationError):
        _scene(
            blocks=[{"block_id": "block-x", "revision_hash": H, "role": "support"}]
        )


def test_scene_duplicate_block_ref_rejected() -> None:
    with pytest.raises(ValidationError):
        _scene(
            blocks=[
                {"block_id": "block-x", "revision_hash": H, "role": "primary"},
                {"block_id": "block-x", "revision_hash": H, "role": "support"},
            ]
        )


def test_scene_duplicate_action_position_rejected() -> None:
    with pytest.raises(ValidationError):
        _scene(
            actions=[
                {"action_id": "act-a", "position": 1, "content_hash": H},
                {"action_id": "act-b", "position": 1, "content_hash": H},
            ]
        )


def test_scene_extra_field_rejected() -> None:
    with pytest.raises(ValidationError):
        _scene(invented_field="x")


def test_scene_bad_knowledge_point_key_rejected() -> None:
    with pytest.raises(ValidationError):
        _scene(knowledge_point_key="not-a-valid-key")


def test_scene_legacy_requires_legacy_from() -> None:
    with pytest.raises(ValidationError):
        _scene(legacy=True)


def test_scene_legacy_formal_scope_rejected() -> None:
    with pytest.raises(ValidationError):
        _scene(legacy=True, legacy_from="phase5.courseware.v1", data_scope="formal")


def test_scene_legacy_ok() -> None:
    scene = _scene(legacy=True, legacy_from="phase5.courseware.v1", data_scope="demo")
    assert scene.legacy


def test_scene_gate_artifact_reuse_rejected() -> None:
    with pytest.raises(ValidationError):
        _scene(
            formal_gate_refs=[
                {"gate": "REAL_LLM", "status": "PASS", "artifact_id": 7},
                {"gate": "quality_gate", "status": "PASS", "artifact_id": 7},
            ]
        )


# ---------------------------------------------------------------------------
# Action
# ---------------------------------------------------------------------------


def test_action_whitelist_guard() -> None:
    assert is_action_type("speech")
    assert is_action_type("widget")
    assert not is_action_type("execute_arbitrary_code")
    assert not is_action_type("")
    assert not is_action_type(None)
    assert "speech" in ACTION_TYPES


@pytest.mark.parametrize(
    "action_type",
    ["speech", "highlight", "step", "ask", "check", "branch", "whiteboard", "widget"],
)
def test_action_types_valid(action_type: str) -> None:
    action = _action(action_type)
    assert action.payload.action_type == action_type


def test_action_unknown_type_rejected() -> None:
    with pytest.raises(ValidationError):
        TypedSceneAction(
            action_id="act-x",
            action_type="hack",
            scene_id="scene-rag-intro",
            scene_revision_hash=H,
            position=1,
            payload={"action_type": "hack"},
            execution_mode="offline_rule",
            provider_role="none",
            data_scope="demo",
        )


def test_knowledge_action_without_source_rejected() -> None:
    with pytest.raises(ValidationError):
        _action(
            "speech",
            canonical_source_anchor=None,
            knowledge_insufficient=False,
        )


def test_knowledge_action_with_knowledge_insufficient_ok() -> None:
    action = _action(
        "speech",
        canonical_source_anchor=None,
        knowledge_insufficient=True,
    )
    assert action.knowledge_insufficient


def test_knowledge_action_source_and_insufficient_mutually_exclusive() -> None:
    with pytest.raises(ValidationError):
        _action(
            "speech",
            canonical_source_anchor={"document_version_id": 1, "canonical_chunk_id": 2},
            knowledge_insufficient=True,
        )


def test_knowledge_action_requires_bind_block() -> None:
    with pytest.raises(ValidationError):
        _action("speech", bind_block_id=None, canonical_source_anchor=None, knowledge_insufficient=True)


def test_branch_self_target_rejected() -> None:
    with pytest.raises(ValidationError):
        _action(
            "branch",
            payload=BranchPayload(
                action_type="branch",
                branches=[
                    BranchOption(label="自己", target_kind="scene", target_id="scene-rag-intro"),
                    BranchOption(label="下一节", target_kind="scene", target_id="scene-rag-next"),
                ],
            ),
        )


def test_branch_cross_kind_ok() -> None:
    action = _action("branch")
    assert len(action.payload.branches) == 2


def test_widget_payload_union() -> None:
    action = _action(
        "widget",
        payload=WidgetPayload(
            action_type="widget",
            widget_type="citation_check",
            widget_payload={"chunk_id": 1},
        ),
    )
    assert action.payload.widget_type == "citation_check"


def test_action_extra_field_rejected() -> None:
    with pytest.raises(ValidationError):
        _action("speech", nonsense=1)


# ---------------------------------------------------------------------------
# Player Progress
# ---------------------------------------------------------------------------


def test_progress_valid() -> None:
    progress = _progress()
    assert progress.schema_version == PLAYER_PROGRESS_CONTRACT_VERSION
    assert progress.status == "PLAYING"


@pytest.mark.parametrize("status", ["NOT_STARTED", "PLAYING", "PAUSED", "COMPLETED", "ERROR", "TERMINAL"])
def test_progress_statuses(status: str) -> None:
    progress = _progress(status=status)
    assert progress.status == status


def test_progress_unknown_status_rejected() -> None:
    with pytest.raises(ValidationError):
        _progress(status="FINISHED")


def test_progress_idempotency_key_required() -> None:
    with pytest.raises(ValidationError):
        _progress(idempotency_key="")


def test_progress_generation_ge_zero() -> None:
    with pytest.raises(ValidationError):
        _progress(generation=-1)
