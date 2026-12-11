"""Stage 10 Scene/Action/Player Progress 合同（`scene.v1` / `action.v1` / `player.progress.v1`）。

设计依据：docs/designs/stage10-scene-action-web-player-schema-v1.md（DRAFT，随实现冻结）。
本模块只定义合同与校验，不包含 PPTX/TTS（14A/14B）、管理端（12）、真实多智能体（11B）。

核心约束（与阶段 9 typed.block.v1 一致）：
- 全部 `extra="forbid"`，未知字段整体拒绝；
- 真值四维正交：execution_mode / provider_role / data_scope / formal_gate_refs；
- Scene 只编排既有 Typed Block（SceneBlockRef 绑定 block_id + revision_hash），不新增知识事实；
- Action 绑定 scene_revision_hash，revision 不匹配拒绝执行；
- 知识性 Action 必须携带 canonical_source_anchor 或 knowledge_insufficient=true；
- ACTION_TYPES 为冻结白名单集合 + is_action_type guard（未知类型拒绝，非可选降级）。
"""

from __future__ import annotations

from datetime import datetime
from typing import Annotated, Callable, Literal

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator

from app.schemas.scene_action_bodies import ActionPayloadUnion
from app.schemas.typed_block import (
    CanonicalSourceAnchor,
    DataScope,
    ExecutionMode,
    FormalGateRef,
    ProviderRole,
    parse_knowledge_point_key,
)

SCENE_CONTRACT_VERSION = "scene.v1"
SCENE_VALIDATOR_VERSION = "scene.v1.validator.1"
ACTION_CONTRACT_VERSION = "action.v1"
ACTION_VALIDATOR_VERSION = "action.v1.validator.1"
PLAYER_PROGRESS_CONTRACT_VERSION = "player.progress.v1"

AuditStatus = Literal["pending", "passed", "warning", "rejected"]

SceneType = Literal["lecture", "quiz", "interactive", "pbl_lite"]

# ---------------------------------------------------------------------------
# Action 类型白名单（冻结集合；参照 OpenMAIC ACTION_TYPES 模式，仅借鉴设计不迁移代码）
# ---------------------------------------------------------------------------

ACTION_TYPES: frozenset[str] = frozenset(
    {
        "speech",
        "highlight",
        "step",
        "ask",
        "check",
        "branch",
        "whiteboard",
        "widget",
    }
)

# 知识性 Action：必须携带 canonical_source_anchor 或 knowledge_insufficient=true
KNOWLEDGE_ACTION_TYPES: frozenset[str] = frozenset(
    {"speech", "highlight", "step", "ask", "check", "whiteboard", "widget"}
)


def is_action_type(value: object) -> bool:
    """Action 白名单 guard：未知类型返回 False（调用方拒绝，不做可选降级）。"""
    return isinstance(value, str) and value in ACTION_TYPES


# ---------------------------------------------------------------------------
# 受限字符串与子模型
# ---------------------------------------------------------------------------

StableId = Annotated[
    str,
    StringConstraints(
        strip_whitespace=True,
        min_length=3,
        max_length=64,
        pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$",
    ),
]
BoundedTitle = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=2, max_length=200),
]
BoundedObjective = Annotated[
    str,
    StringConstraints(strip_whitespace=True, min_length=2, max_length=200),
]
RevisionHash = Annotated[
    str,
    StringConstraints(min_length=64, max_length=64, pattern=r"^[0-9a-fA-F]{64}$"),
]


class SceneBlockRef(BaseModel):
    """§2.4 SceneBlockRef：绑定已物化 Typed Block 的稳定身份 + active revision hash。"""

    model_config = ConfigDict(extra="forbid")

    block_id: StableId
    revision_hash: RevisionHash
    role: Literal["primary", "support"] = "primary"


class SceneActionRef(BaseModel):
    """§3.4 SceneActionRef：Scene 编排中的 Action 引用（详情存 scene_action 表）。"""

    model_config = ConfigDict(extra="forbid")

    action_id: StableId
    position: int = Field(ge=1)
    content_hash: RevisionHash


class TypedScene(BaseModel):
    """`scene.v1` 合同主体（§2.3）。"""

    model_config = ConfigDict(extra="forbid")

    # 合同与身份
    schema_version: str = Field(
        default=SCENE_CONTRACT_VERSION,
        min_length=1,
        max_length=64,
    )
    scene_id: StableId
    course_id: int = Field(ge=1)
    position: int = Field(ge=1)
    title: BoundedTitle
    scene_type: SceneType = "lecture"

    # 编排关系
    chapter_key: str | None = Field(default=None, min_length=1, max_length=64)
    learning_objectives: list[BoundedObjective] = Field(default_factory=list, max_length=20)
    knowledge_point_key: str | None = None
    blocks: list[SceneBlockRef] = Field(..., min_length=1)
    actions: list[SceneActionRef] = Field(default_factory=list, max_length=200)

    # 真值四维（正交）
    execution_mode: ExecutionMode
    provider_role: ProviderRole
    data_scope: DataScope
    formal_gate_refs: list[FormalGateRef] = Field(default_factory=list)

    # 状态与审核
    audit_status: AuditStatus = "pending"
    validator_version: str = SCENE_VALIDATOR_VERSION
    stale: bool = False
    governance_revision: int = Field(default=0, ge=0)
    content_revision_hash: RevisionHash | None = None

    legacy: bool = False
    legacy_from: str | None = None

    created_at: datetime | None = None
    updated_at: datetime | None = None

    @model_validator(mode="after")
    def validate_scene(self) -> "TypedScene":
        _validate_scene(self)
        return self


class TypedSceneAction(BaseModel):
    """`action.v1` 合同主体（§3.3）。"""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = Field(
        default=ACTION_CONTRACT_VERSION,
        min_length=1,
        max_length=64,
    )
    action_id: StableId
    action_type: str = Field(..., min_length=1, max_length=32)
    scene_id: StableId
    scene_revision_hash: RevisionHash
    position: int = Field(ge=1)
    payload: ActionPayloadUnion
    bind_block_id: StableId | None = None
    canonical_source_anchor: CanonicalSourceAnchor | None = None
    knowledge_insufficient: bool = False

    # 真值四维
    execution_mode: ExecutionMode
    provider_role: ProviderRole
    data_scope: DataScope

    # 内容 hash：payload 序列化的 SHA-256（服务层计算）
    content_hash: RevisionHash | None = None

    operator: str = Field(default="system", min_length=1, max_length=128)
    created_at: datetime | None = None

    @model_validator(mode="after")
    def validate_action(self) -> "TypedSceneAction":
        _validate_action(self)
        return self


class PlayerProgress(BaseModel):
    """`player.progress.v1`：播放器进度合同（§4）。"""

    model_config = ConfigDict(extra="forbid")

    schema_version: str = Field(
        default=PLAYER_PROGRESS_CONTRACT_VERSION,
        min_length=1,
        max_length=64,
    )
    user_id: int = Field(ge=1)
    course_id: int = Field(ge=1)
    scene_id: StableId
    scene_revision_hash: RevisionHash
    status: Literal[
        "NOT_STARTED", "PLAYING", "PAUSED", "COMPLETED", "ERROR", "TERMINAL"
    ]
    last_action_position: int = Field(default=0, ge=0)
    last_block_id: StableId | None = None
    generation: int = Field(default=0, ge=0)
    idempotency_key: str = Field(min_length=1, max_length=160)
    execution_mode: ExecutionMode
    provider_role: ProviderRole
    data_scope: DataScope

    @model_validator(mode="after")
    def validate_progress(self) -> "PlayerProgress":
        if self.status == "COMPLETED" and self.last_action_position < 0:
            raise ValueError("COMPLETED progress must have last_action_position >= 0")
        return self


# ---------------------------------------------------------------------------
# Validator（纯函数）
# ---------------------------------------------------------------------------


def _validate_scene(scene: TypedScene) -> None:
    """合同级纯函数校验（§2）。"""
    # 未知版本拒绝（Scene 是内容编排，无"可选表现降级"概念）
    if scene.schema_version != SCENE_CONTRACT_VERSION:
        raise ValueError(f"unknown scene schema_version {scene.schema_version!r}")

    # 编排引用唯一性
    seen_blocks: set[str] = set()
    primary_count = 0
    for ref in scene.blocks:
        if ref.block_id in seen_blocks:
            raise ValueError(f"duplicate block ref {ref.block_id!r}")
        seen_blocks.add(ref.block_id)
        if ref.role == "primary":
            primary_count += 1
    if primary_count == 0:
        raise ValueError("scene must reference at least one primary block")

    seen_actions: set[str] = set()
    seen_positions: set[int] = set()
    for ref in scene.actions:
        if ref.action_id in seen_actions:
            raise ValueError(f"duplicate action ref {ref.action_id!r}")
        seen_actions.add(ref.action_id)
        if ref.position in seen_positions:
            raise ValueError(f"duplicate action position {ref.position}")
        seen_positions.add(ref.position)

    # knowledge_point_key 格式
    if scene.knowledge_point_key is not None:
        parse_knowledge_point_key(scene.knowledge_point_key)

    # legacy 一致性（旧课程只读投影：不可正式发布）
    if scene.legacy and not scene.legacy_from:
        raise ValueError("legacy scene must set legacy_from")
    if not scene.legacy and scene.legacy_from is not None:
        raise ValueError("non-legacy scene must not set legacy_from")
    if scene.legacy and scene.data_scope == "formal":
        raise ValueError("legacy scene must not use data_scope=formal")

    # 同一 Artifact 不得证明多个独立门禁
    seen_artifacts: set[int] = set()
    seen_gates: set[str] = set()
    for ref in scene.formal_gate_refs:
        if ref.gate in seen_gates:
            raise ValueError(f"duplicate gate ref {ref.gate!r}")
        seen_gates.add(ref.gate)
        if ref.artifact_id is not None:
            if ref.artifact_id in seen_artifacts:
                raise ValueError(
                    f"artifact_id {ref.artifact_id} reused across multiple gates"
                )
            seen_artifacts.add(ref.artifact_id)


def _validate_action(action: TypedSceneAction) -> None:
    """合同级纯函数校验（§3）。"""
    if action.schema_version != ACTION_CONTRACT_VERSION:
        raise ValueError(f"unknown action schema_version {action.schema_version!r}")

    # Action 白名单 guard：未知类型拒绝（非可选降级）
    if not is_action_type(action.action_type):
        raise ValueError(f"action_type {action.action_type!r} not in ACTION_TYPES whitelist")

    # payload 判别一致性
    if action.payload.action_type != action.action_type:
        raise ValueError(
            f"payload.action_type {action.payload.action_type!r} != action_type {action.action_type!r}"
        )

    # 知识性 Action：必须绑定 Block + 继承来源或显式知识不足
    if action.action_type in KNOWLEDGE_ACTION_TYPES:
        if action.bind_block_id is None:
            raise ValueError(
                f"knowledge action {action.action_type!r} must bind a block (bind_block_id)"
            )
        if (
            action.canonical_source_anchor is None
            and not action.knowledge_insufficient
        ):
            raise ValueError(
                f"knowledge action {action.action_type!r} must inherit "
                "canonical_source_anchor or set knowledge_insufficient=true"
            )
        if action.canonical_source_anchor is not None and action.knowledge_insufficient:
            raise ValueError(
                "action must not carry canonical_source_anchor and knowledge_insufficient together"
            )

    # branch：目标必须是同课程 scene/block（跨课程跳转在服务层按 course 校验，
    # 合同层保证 target_id 是稳定 ID 格式）
    if action.action_type == "branch":
        for option in action.payload.branches:
            if option.target_kind == "scene" and option.target_id == action.scene_id:
                raise ValueError("branch target scene must differ from current scene")
