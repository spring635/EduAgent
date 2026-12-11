"""Stage 10 Scene/Action 物化、读取与校验服务（docs/designs/stage10-... §2/§3）。

职责（与阶段 9 content_block_persistence_service 同模式）：
- `materialize_scene`：draft Scene 物化（稳定身份 + append-only revision + active 指针）；
- `materialize_actions`：Action append-only 物化（绑定 scene_revision_hash，revision 不匹配拒绝）；
- `load_active_scene`：读取 active Scene 与绑定 Actions（含 revision 校验与 blocker 收集）；
- `validate_action_executable`：Action 执行前校验（revision 绑定、白名单、来源、跨课程目标）。

调用方负责 commit/rollback（课程级发布保持原子性）。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.scene import (
    SCENE_ACTION_CONTRACT_VERSION,
    SCENE_IDENTITY_FIELDS,
    SCENE_REVISION_CONTRACT_VERSION,
    Scene as SceneRow,
    SceneAction as SceneActionRow,
    SceneRevision as SceneRevisionRow,
)
from app.schemas.scene import (
    ACTION_CONTRACT_VERSION,
    ACTION_VALIDATOR_VERSION,
    SCENE_CONTRACT_VERSION,
    SCENE_VALIDATOR_VERSION,
    TypedScene,
    TypedSceneAction,
    is_action_type,
)
from app.schemas.scene_action_bodies import ActionPayloadUnion
from app.services.scene_content_hash import (
    compute_action_content_hash,
    compute_scene_content_revision_hash,
)

# 正式发布禁止的执行方式（继承阶段 9 规则）
FORMAL_PUBLISH_FORBIDDEN_EXECUTION_MODES: frozenset[str] = frozenset(
    {"seed", "mock", "fallback", "offline_rule", "unknown"}
)


def compute_action_content_hash_for_action(action: TypedSceneAction) -> str:
    return compute_action_content_hash(
        action_id=action.action_id,
        action_type=action.action_type,
        payload=action.payload.model_dump(mode="json"),
        bind_block_id=action.bind_block_id,
        canonical_source_anchor=(
            action.canonical_source_anchor.model_dump(mode="json")
            if action.canonical_source_anchor is not None
            else None
        ),
        knowledge_insufficient=action.knowledge_insufficient,
        execution_mode=action.execution_mode,
        provider_role=action.provider_role,
        data_scope=action.data_scope,
    )


def compute_scene_hash(scene: TypedScene) -> str:
    return compute_scene_content_revision_hash(
        scene_id=scene.scene_id,
        course_id=scene.course_id,
        position=scene.position,
        title=scene.title,
        scene_type=scene.scene_type,
        chapter_key=scene.chapter_key,
        learning_objectives=list(scene.learning_objectives),
        knowledge_point_key=scene.knowledge_point_key,
        blocks=[ref.model_dump(mode="json") for ref in scene.blocks],
        actions=[ref.model_dump(mode="json") for ref in scene.actions],
        execution_mode=scene.execution_mode,
        provider_role=scene.provider_role,
        data_scope=scene.data_scope,
        formal_gate_refs=[ref.model_dump(mode="json") for ref in scene.formal_gate_refs],
        audit_status=scene.audit_status,
        validator_version=scene.validator_version,
        stale=scene.stale,
        governance_revision=scene.governance_revision,
        legacy=scene.legacy,
        legacy_from=scene.legacy_from,
    )


def _scene_identity(row: SceneRow) -> tuple[Any, ...]:
    return tuple(getattr(row, field) for field in SCENE_IDENTITY_FIELDS)


def _assert_stable_identity(row: SceneRow, scene: TypedScene) -> None:
    expected = (scene.course_id, scene.data_scope, scene.scene_id, scene.legacy)
    if _scene_identity(row) != expected:
        raise ValueError(
            f"stable identity mismatch for scene {scene.scene_id!r}: "
            f"row={_scene_identity(row)!r} supplied={expected!r}"
        )


def _revision_payload(
    scene: TypedScene, operator: str, *, scene_row_id: int
) -> dict[str, Any]:
    """SceneRevision 行载荷（不含 revision_no/hash，由调用方补）。"""
    content_hash = compute_scene_hash(scene)
    return {
        "contract_version": SCENE_REVISION_CONTRACT_VERSION,
        "scene_row_id": scene_row_id,
        "scene_id": scene.scene_id,
        "course_id": scene.course_id,
        "revision_hash": content_hash,
        "schema_version": scene.schema_version,
        "scene_type": scene.scene_type,
        "position": scene.position,
        "title": scene.title,
        "chapter_key": scene.chapter_key,
        "learning_objectives": scene.learning_objectives,
        "knowledge_point_key": scene.knowledge_point_key,
        "blocks": [ref.model_dump(mode="json") for ref in scene.blocks],
        "actions": [ref.model_dump(mode="json") for ref in scene.actions],
        "execution_mode": scene.execution_mode,
        "provider_role": scene.provider_role,
        "data_scope": scene.data_scope,
        "formal_gate_refs": [
            ref.model_dump(mode="json") for ref in scene.formal_gate_refs
        ],
        "audit_status": scene.audit_status,
        "validator_version": scene.validator_version,
        "stale": scene.stale,
        "governance_revision": scene.governance_revision,
        "legacy": scene.legacy,
        "legacy_from": scene.legacy_from,
        "operator": operator,
    }


def _revision_to_scene(
    row: SceneRow, revision: SceneRevisionRow
) -> tuple[TypedScene | None, str | None]:
    """把 revision 行解码回 TypedScene；失败返回 (None, reason)。"""
    payload = {
        "schema_version": revision.schema_version,
        "scene_id": revision.scene_id,
        "course_id": revision.course_id,
        "position": revision.position,
        "title": revision.title,
        "scene_type": revision.scene_type,
        "chapter_key": revision.chapter_key,
        "learning_objectives": revision.learning_objectives,
        "knowledge_point_key": revision.knowledge_point_key,
        "blocks": revision.blocks,
        "actions": revision.actions or [],
        "execution_mode": revision.execution_mode,
        "provider_role": revision.provider_role,
        "data_scope": revision.data_scope,
        "formal_gate_refs": revision.formal_gate_refs or [],
        "audit_status": revision.audit_status,
        "validator_version": revision.validator_version,
        "stale": revision.stale,
        "governance_revision": revision.governance_revision,
        "content_revision_hash": revision.revision_hash,
        "legacy": revision.legacy,
        "legacy_from": revision.legacy_from,
    }
    try:
        scene = TypedScene.model_validate(payload)
    except Exception as exc:  # noqa: BLE001 - 解码失败统一转 blocker 原因
        return None, f"scene revision decode failed: {exc}"
    expected_hash = compute_scene_hash(scene)
    if expected_hash != revision.revision_hash:
        return None, (
            f"scene revision hash mismatch: stored={revision.revision_hash!r} "
            f"computed={expected_hash!r}"
        )
    return scene, None


def materialize_scene(
    db: Session,
    scene: TypedScene,
    *,
    operator: str,
) -> dict[str, Any]:
    """Materialize draft Scene：稳定身份 + append-only revision + active 指针。"""
    # 持久化边界重校验（Pydantic model_copy 跳过 validators）
    try:
        scene = TypedScene.model_validate(scene.model_dump(mode="json"))
    except Exception as exc:  # noqa: BLE001
        raise ValueError(f"scene input failed persistence-boundary validation: {exc}") from exc

    content_hash = compute_scene_hash(scene)
    row = db.scalar(
        select(SceneRow).where(
            SceneRow.course_id == scene.course_id,
            SceneRow.scene_id == scene.scene_id,
            SceneRow.data_scope == scene.data_scope,
        )
    )
    stats: dict[str, Any] = {"materialized": False, "updated": False, "unchanged": False}
    if row is None:
        row = SceneRow(
            contract_version="scene.persistence.v1",
            scene_id=scene.scene_id,
            course_id=scene.course_id,
            data_scope=scene.data_scope,
            legacy=scene.legacy,
        )
        db.add(row)
        db.flush()
        stats["materialized"] = True
    else:
        _assert_stable_identity(row, scene)
        existing = db.scalar(
            select(SceneRevisionRow).where(
                SceneRevisionRow.scene_row_id == row.id,
                SceneRevisionRow.revision_hash == content_hash,
            )
        )
        if existing is not None:
            stats["unchanged"] = True
            return stats
        stats["updated"] = True

    max_no = db.scalar(
        select(SceneRevisionRow.revision_no)
        .where(SceneRevisionRow.scene_row_id == row.id)
        .order_by(SceneRevisionRow.revision_no.desc())
    )
    payload = _revision_payload(scene, operator, scene_row_id=row.id)
    payload["revision_no"] = (max_no or 0) + 1
    revision = SceneRevisionRow(**payload)
    db.add(revision)
    db.flush()
    row.active_revision_id = revision.id
    db.flush()
    return stats


def materialize_actions(
    db: Session,
    scene: TypedScene,
    actions: list[TypedSceneAction],
    *,
    operator: str,
) -> dict[str, Any]:
    """Append-only 物化 Actions；scene_revision_hash 必须等于 Scene 当前内容 hash。"""
    scene_hash = compute_scene_hash(scene)
    scene_row = db.scalar(
        select(SceneRow).where(
            SceneRow.course_id == scene.course_id,
            SceneRow.scene_id == scene.scene_id,
            SceneRow.data_scope == scene.data_scope,
        )
    )
    if scene_row is None or scene_row.active_revision_id is None:
        raise ValueError("scene must be materialized before actions")
    active_revision = db.get(SceneRevisionRow, scene_row.active_revision_id)
    if active_revision is None or active_revision.scene_row_id != scene_row.id:
        raise ValueError("scene active revision identity is invalid")
    if active_revision.revision_hash != scene_hash:
        raise ValueError("scene active revision does not match supplied scene content")
    stats: dict[str, Any] = {"materialized": 0, "unchanged": 0}
    for action in actions:
        # 持久化边界重校验
        try:
            action = TypedSceneAction.model_validate(action.model_dump(mode="json"))
        except Exception as exc:  # noqa: BLE001
            raise ValueError(
                f"action input failed persistence-boundary validation: {exc}"
            ) from exc
        if action.scene_id != scene.scene_id:
            raise ValueError(
                f"action {action.action_id!r} scene_id {action.scene_id!r} "
                f"!= scene {scene.scene_id!r}"
            )
        if action.scene_revision_hash != scene_hash:
            raise ValueError(
                f"action {action.action_id!r} binds scene_revision_hash "
                f"{action.scene_revision_hash!r} but scene current hash is {scene_hash!r}"
            )
        if action.data_scope != scene.data_scope:
            raise ValueError(
                f"action {action.action_id!r} data_scope {action.data_scope!r} "
                f"!= scene data_scope {scene.data_scope!r}"
            )
        if action.execution_mode != scene.execution_mode:
            raise ValueError(
                f"action {action.action_id!r} execution_mode {action.execution_mode!r} "
                f"!= scene execution_mode {scene.execution_mode!r}"
            )
        if action.provider_role != scene.provider_role:
            raise ValueError(
                f"action {action.action_id!r} provider_role {action.provider_role!r} "
                f"!= scene provider_role {scene.provider_role!r}"
            )
        block_ref_blockers = _action_block_ref_blockers(db, scene, action)
        if block_ref_blockers:
            raise ValueError(
                f"action {action.action_id!r} cannot bind the current scene block: "
                + "; ".join(block_ref_blockers)
            )
        content_hash = compute_action_content_hash_for_action(action)
        existing = db.scalar(
            select(SceneActionRow).where(
                SceneActionRow.scene_row_id == scene_row.id,
                SceneActionRow.action_id == action.action_id,
                SceneActionRow.scene_revision_hash == scene_hash,
                SceneActionRow.content_hash == content_hash,
            )
        )
        if existing is not None:
            stats["unchanged"] += 1
            continue
        db.add(
            SceneActionRow(
                contract_version=SCENE_ACTION_CONTRACT_VERSION,
                scene_row_id=scene_row.id,
                scene_id=scene.scene_id,
                course_id=scene.course_id,
                action_id=action.action_id,
                scene_revision_hash=scene_hash,
                position=action.position,
                action_type=action.action_type,
                payload=action.payload.model_dump(mode="json"),
                bind_block_id=action.bind_block_id,
                canonical_source_anchor=(
                    action.canonical_source_anchor.model_dump(mode="json")
                    if action.canonical_source_anchor is not None
                    else None
                ),
                knowledge_insufficient=action.knowledge_insufficient,
                execution_mode=action.execution_mode,
                provider_role=action.provider_role,
                data_scope=action.data_scope,
                content_hash=content_hash,
                operator=operator,
            )
        )
        db.flush()
        stats["materialized"] += 1
    db.flush()
    return stats


def _action_to_schema(row: SceneActionRow) -> TypedSceneAction | None:
    try:
        return TypedSceneAction.model_validate(
            {
                "schema_version": ACTION_CONTRACT_VERSION,
                "action_id": row.action_id,
                "action_type": row.action_type,
                "scene_id": row.scene_id,
                "scene_revision_hash": row.scene_revision_hash,
                "position": row.position,
                "payload": row.payload,
                "bind_block_id": row.bind_block_id,
                "canonical_source_anchor": row.canonical_source_anchor,
                "knowledge_insufficient": row.knowledge_insufficient,
                "execution_mode": row.execution_mode,
                "provider_role": row.provider_role,
                "data_scope": row.data_scope,
                "content_hash": row.content_hash,
                "operator": row.operator,
                "created_at": row.created_at,
            }
        )
    except Exception:  # noqa: BLE001 - 单条 Action 解码失败 → 返回 None（blocker）
        return None


def load_active_scene(
    db: Session,
    course_id: int,
    scene_id: str,
    *,
    data_scope: str,
) -> tuple[TypedScene | None, list[TypedSceneAction], list[str]]:
    """读取 active Scene 与绑定 Actions；返回 (scene, actions, blockers)。"""
    row = db.scalar(
        select(SceneRow).where(
            SceneRow.course_id == course_id,
            SceneRow.scene_id == scene_id,
            SceneRow.data_scope == data_scope,
        )
    )
    if row is None:
        return None, [], [f"scene {scene_id!r} not found in course {course_id}"]
    if row.active_revision_id is None:
        return None, [], [f"scene {scene_id!r} has no active revision"]
    revision = db.get(SceneRevisionRow, row.active_revision_id)
    if revision is None:
        return None, [], [f"scene {scene_id!r} active revision is missing"]
    # 审查 #2（P0）修复：读取时强校验 revision 身份与 scene 稳定身份一致
    # （course/scene/scope 任一不匹配即视为跨课程/跨身份指针，fail-closed）。
    if (
        revision.course_id != row.course_id
        or revision.scene_id != row.scene_id
        or revision.data_scope != row.data_scope
        or revision.scene_row_id != row.id
    ):
        return None, [], [
            f"scene {scene_id!r} active revision identity mismatch "
            f"(revision course={revision.course_id!r} scene={revision.scene_id!r} "
            f"scope={revision.data_scope!r} != row course={row.course_id!r} "
            f"scene={row.scene_id!r} scope={row.data_scope!r})"
        ]
    scene, reason = _revision_to_scene(row, revision)
    if scene is None:
        return None, [], [f"scene {scene_id!r} {reason}"]

    action_rows = db.scalars(
        select(SceneActionRow)
        .where(
            SceneActionRow.scene_row_id == row.id,
            SceneActionRow.scene_revision_hash == revision.revision_hash,
        )
        .order_by(SceneActionRow.position)
    ).all()
    actions: list[TypedSceneAction] = []
    blockers: list[str] = []
    for action_row in action_rows:
        action = _action_to_schema(action_row)
        if action is None:
            blockers.append(
                f"action {action_row.action_id!r} failed schema decode (blocked)"
            )
            continue
        if (
            action.scene_id != scene.scene_id
            or action.data_scope != scene.data_scope
            or action.execution_mode != scene.execution_mode
            or action.provider_role != scene.provider_role
        ):
            blockers.append(
                f"action {action_row.action_id!r} truth or scene identity mismatch (blocked)"
            )
            continue
        block_ref_blockers = _action_block_ref_blockers(db, scene, action)
        if block_ref_blockers:
            blockers.append(
                f"action {action.action_id!r} current block binding invalid (blocked): "
                + "; ".join(block_ref_blockers)
            )
            continue
        actions.append(action)
    blockers.extend(_scene_action_ref_blockers(scene, actions))
    return scene, actions, blockers


def validate_action_executable(
    action: TypedSceneAction,
    *,
    scene: TypedScene,
) -> list[str]:
    """Action 执行前校验：返回 blocker 列表（空 = 可执行）。

    覆盖退出门禁：
    - revision 绑定：action.scene_revision_hash 必须等于 scene.content_revision_hash；
    - 白名单：action_type 必须在 ACTION_TYPES；
    - 来源：知识性 Action 必须携带 anchor 或 knowledge_insufficient。

    跨课程防护说明：调用方（API 读取路径）通过 `load_active_scene(db, course_id, ...)`
    按请求 course_id 过滤，scene 与 actions 已限定在请求课程内；branch 目标跳转在前端
    重新走同课程读取端点，后端按 course_id 过滤拒绝跨课程目标（不在此处重复恒真检查）。
    """
    blockers: list[str] = []
    if not is_action_type(action.action_type):
        blockers.append(f"action_type {action.action_type!r} not in whitelist")
    if action.scene_revision_hash != scene.content_revision_hash:
        blockers.append(
            f"action binds revision {action.scene_revision_hash!r} but scene "
            f"current revision is {scene.content_revision_hash!r}"
        )
    if action.scene_id != scene.scene_id:
        blockers.append(
            f"action scene_id {action.scene_id!r} != scene {scene.scene_id!r}"
        )
    if action.data_scope != scene.data_scope:
        blockers.append(
            f"action data_scope {action.data_scope!r} != scene {scene.data_scope!r}"
        )
    if action.execution_mode != scene.execution_mode:
        blockers.append(
            f"action execution_mode {action.execution_mode!r} != scene execution_mode {scene.execution_mode!r}"
        )
    if action.provider_role != scene.provider_role:
        blockers.append(
            f"action provider_role {action.provider_role!r} != scene provider_role {scene.provider_role!r}"
        )
    # 来源继承（合同已强制，此处为服务层兜底）
    if action.action_type in {"speech", "highlight", "step", "ask", "check", "whiteboard", "widget"}:
        if action.canonical_source_anchor is None and not action.knowledge_insufficient:
            blockers.append(
                "knowledge action must inherit canonical_source_anchor or set knowledge_insufficient"
            )
    return blockers


def _scene_action_ref_blockers(
    scene: TypedScene, actions: list[TypedSceneAction]
) -> list[str]:
    """确保 revision 声明的 Action 与持久化 Action 精确一一对应。"""
    blockers: list[str] = []
    declared = {ref.action_id: ref for ref in scene.actions}
    actual = {action.action_id: action for action in actions}
    if len(actual) != len(actions):
        blockers.append("duplicate persisted action_id for active scene revision")
    positions = [action.position for action in actions]
    if len(set(positions)) != len(positions):
        blockers.append("duplicate persisted action position for active scene revision")
    for action_id, ref in declared.items():
        action = actual.get(action_id)
        if action is None:
            blockers.append(f"declared action {action_id!r} is missing for active scene revision")
            continue
        if action.position != ref.position:
            blockers.append(
                f"declared action {action_id!r} position does not match persisted action"
            )
        if action.content_hash != ref.content_hash:
            blockers.append(
                f"declared action {action_id!r} hash does not match persisted action"
            )
    for action_id in actual:
        if action_id not in declared:
            blockers.append(
                f"persisted action {action_id!r} is not declared by active scene revision"
            )
    return blockers


def _action_block_ref_blockers(
    db: Session,
    scene: TypedScene,
    action: TypedSceneAction,
) -> list[str]:
    """Validate that an Action binds an active, declared canonical Block.

    An Action is not independently publishable/executable: its block binding is
    a three-way invariant between the active Scene revision, the active Typed
    Block revision and the Action source/truth fields.  Do not infer a block
    from position or accept a stale revision merely because its public id
    matches.
    """
    from app.models.typed_content_block import (
        TypedContentBlock as TypedContentBlockRow,
        TypedContentBlockRevision as TypedContentBlockRevisionRow,
    )

    blockers: list[str] = []
    if not action.bind_block_id:
        return ["bind_block_id is required for every Action"]

    declared_refs = [
        ref for ref in scene.blocks if ref.block_id == action.bind_block_id
    ]
    if len(declared_refs) != 1:
        return [
            f"bind_block_id {action.bind_block_id!r} is not declared exactly once by the active Scene"
        ]
    declared_ref = declared_refs[0]

    block_row = db.scalar(
        select(TypedContentBlockRow).where(
            TypedContentBlockRow.course_id == scene.course_id,
            TypedContentBlockRow.block_id == action.bind_block_id,
        )
    )
    if block_row is None:
        return [f"bind_block_id {action.bind_block_id!r} has no persisted Typed Block"]
    if block_row.data_scope != scene.data_scope:
        return [
            f"bound Block data_scope {block_row.data_scope!r} != scene data_scope {scene.data_scope!r}"
        ]
    if block_row.active_revision_id is None:
        return [f"bound Block {action.bind_block_id!r} has no active revision"]

    revision = db.get(TypedContentBlockRevisionRow, block_row.active_revision_id)
    if revision is None:
        return [f"bound Block {action.bind_block_id!r} active revision is missing"]
    if revision.block_id != block_row.block_id or revision.course_id != scene.course_id:
        return [f"bound Block {action.bind_block_id!r} active revision identity mismatch"]
    if revision.revision_hash != declared_ref.revision_hash:
        return [
            f"bound Block {action.bind_block_id!r} is at revision {revision.revision_hash!r}, "
            f"not the active Scene reference {declared_ref.revision_hash!r}"
        ]

    for field in ("data_scope", "execution_mode", "provider_role"):
        block_value = getattr(revision, field)
        action_value = getattr(action, field)
        if block_value != action_value:
            blockers.append(
                f"bound Block {field} {block_value!r} != action {field} {action_value!r}"
            )

    action_anchor = (
        action.canonical_source_anchor.model_dump(mode="json")
        if action.canonical_source_anchor is not None
        else None
    )
    if revision.canonical_source_anchor != action_anchor:
        blockers.append(
            f"bound Block canonical_source_anchor does not match action {action.action_id!r}"
        )
    return blockers


def _scene_block_ref_blockers(db: Session, scene: TypedScene) -> list[str]:
    """校验 Scene 引用的 Block：存在、active revision 匹配、通过阶段 9 发布门禁。

    修复审查 #1（P0）：scene_publishable 之前不验证引用 Block，导致可发布并公开
    无来源的 formal Scene。这里 fail-closed：引用任一无来源/未过门禁/非 active
    的 Block 都阻断发布。
    """
    from app.models.typed_content_block import (
        TypedContentBlock as TypedContentBlockRow,
        TypedContentBlockRevision as TypedContentBlockRevisionRow,
    )
    from app.schemas.typed_block import can_publish_formal
    from app.services.content_block_persistence_service import _revision_to_block
    from app.services.content_block_resolvers import (
        resolve_block_sources,
        resolve_gate_artifact,
    )

    blockers: list[str] = []
    for ref in scene.blocks:
        row = db.scalar(
            select(TypedContentBlockRow).where(
                TypedContentBlockRow.course_id == scene.course_id,
                TypedContentBlockRow.block_id == ref.block_id,
            )
        )
        if row is None:
            blockers.append(f"scene references unknown block {ref.block_id!r}")
            continue
        if row.data_scope != scene.data_scope:
            blockers.append(
                f"block {ref.block_id!r} data_scope {row.data_scope!r} "
                f"!= scene data_scope {scene.data_scope!r}"
            )
            continue
        if row.active_revision_id is None:
            blockers.append(f"block {ref.block_id!r} has no active revision")
            continue
        revision = db.get(TypedContentBlockRevisionRow, row.active_revision_id)
        if revision is None:
            blockers.append(f"block {ref.block_id!r} active revision is missing")
            continue
        if revision.revision_hash != ref.revision_hash:
            blockers.append(
                f"block {ref.block_id!r} ref binds revision {ref.revision_hash!r} "
                f"but active revision is {revision.revision_hash!r}"
            )
            continue
        block, reason = _revision_to_block(row, revision)
        if reason is not None:
            blockers.append(f"block {ref.block_id!r} {reason}")
            continue
        publishable, block_reasons = can_publish_formal(
            block,
            gate_resolver=lambda item: resolve_gate_artifact(
                db, item, course_id=scene.course_id, block=block
            ),
            source_resolver=lambda item: resolve_block_sources(db, item),
        )
        if not publishable:
            blockers.extend(f"block {ref.block_id!r}: {r}" for r in block_reasons)
    return blockers


def scene_publishable(
    db: Session,
    scene: TypedScene,
    actions: list[TypedSceneAction],
) -> tuple[bool, list[str]]:
    """Scene 正式发布判断（fail closed；继承阶段 9 规则）。

    阻断条件：
    - legacy 投影不可正式发布；
    - execution_mode 在禁止集合内；
    - data_scope != formal 不可发布；
    - audit_status != passed；
    - 引用任一无来源 gap 块（block 级由 Block 发布门禁处理，此处要求 Scene 自身条件齐备）；
    - 引用 Block 不存在 / 非 active revision / 未通过阶段 9 发布门禁（审查 #1 修复）；
    - 任一 Action 解码失败或存在 blocker。
    """
    reasons: list[str] = []
    if scene.legacy:
        reasons.append("legacy scene cannot be published formally")
    if scene.execution_mode in FORMAL_PUBLISH_FORBIDDEN_EXECUTION_MODES:
        reasons.append(
            f"execution_mode {scene.execution_mode!r} cannot be published formally"
        )
    if scene.data_scope != "formal":
        reasons.append(f"data_scope {scene.data_scope!r} != formal")
    if scene.audit_status != "passed":
        reasons.append(f"audit_status {scene.audit_status!r} != passed")
    if scene.stale:
        reasons.append("scene is stale")
    if scene.data_scope == "formal" and not scene.formal_gate_refs:
        reasons.append("formal scene has no formal_gate_refs")
    reasons.extend(_scene_action_ref_blockers(scene, actions))
    for action in actions:
        blockers = validate_action_executable(action, scene=scene)
        if blockers:
            reasons.append(f"action {action.action_id!r}: " + "; ".join(blockers))
        block_ref_blockers = _action_block_ref_blockers(db, scene, action)
        if block_ref_blockers:
            reasons.append(
                f"action {action.action_id!r}: " + "; ".join(block_ref_blockers)
            )
    reasons.extend(_scene_block_ref_blockers(db, scene))
    return len(reasons) == 0, reasons
