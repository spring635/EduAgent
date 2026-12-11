"""Stage 10 播放器进度服务（docs/designs/stage10-... §4）。

幂等与恢复语义：
- `save_progress`：按 (user_id, course_id, scope, scene_id, revision, generation,
  idempotency_key) 唯一约束幂等，并在同一事务写 `progress_saved` outbox；
  generation 小于同一 revision 已存值 → 拒绝（旧响应覆盖防护）；终态
  （COMPLETED/TERMINAL）生效后拒绝同一 revision/generation 的晚到写入；
- `load_latest_progress`：按 (user_id, course_id, scene_id) 取最新进度，可按
  revision 过滤以避免旧内容代际污染当前 Scene；
  scene_revision_hash 不匹配 → 返回 resume_available=false（前端降级静态或重新开始）；
- 调用方负责 commit/rollback。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.scene import (
    SCENE_PROGRESS_CONTRACT_VERSION,
    ScenePlayerEventOutbox,
    ScenePlayerProgress as ProgressRow,
)
from app.services.scene_player_outbox_service import (
    enqueue_progress_saved_outbox,
    scene_player_outbox_payload,
)

TERMINAL_STATUSES = frozenset({"COMPLETED", "TERMINAL"})


def _row_to_payload(
    row: ProgressRow, *, outbox: ScenePlayerEventOutbox | None = None
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "schema_version": SCENE_PROGRESS_CONTRACT_VERSION,
        "user_id": row.user_id,
        "course_id": row.course_id,
        "scene_id": row.scene_id,
        "scene_revision_hash": row.scene_revision_hash,
        "status": row.status,
        "last_action_position": row.last_action_position,
        "last_block_id": row.last_block_id,
        "generation": row.generation,
        "idempotency_key": row.idempotency_key,
        "execution_mode": row.execution_mode,
        "provider_role": row.provider_role,
        "data_scope": row.data_scope,
        "created_at": row.created_at,
        "updated_at": row.updated_at,
    }
    if outbox is not None:
        payload["outbox"] = scene_player_outbox_payload(outbox)
    return payload


def save_progress(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    scene_id: str,
    scene_revision_hash: str,
    status: str,
    last_action_position: int,
    last_block_id: str | None,
    generation: int,
    idempotency_key: str,
    execution_mode: str,
    provider_role: str,
    data_scope: str,
) -> tuple[dict[str, Any], bool]:
    """保存/更新进度；返回 (payload, created)。

    - 同一 (user, course, scope, scene, idempotency_key) 重复提交 → 返回已有行（幂等）；
    - generation 小于已有行 → ValueError（旧响应）；
    - 已有终态行且新提交非终态 → ValueError（终态不可逆）。
    """
    existing = db.scalar(
        select(ProgressRow).where(
            ProgressRow.user_id == user_id,
            ProgressRow.course_id == course_id,
            ProgressRow.data_scope == data_scope,
            ProgressRow.scene_id == scene_id,
            ProgressRow.scene_revision_hash == scene_revision_hash,
            ProgressRow.generation == generation,
            ProgressRow.idempotency_key == idempotency_key,
        )
    )
    if existing is not None:
        # 历史 progress 可能来自 outbox 合同前；重复提交时补入同一事务的
        # durable intent，而不是把“已保存”误报为“已投递”。
        outbox, _ = enqueue_progress_saved_outbox(db, progress=existing)
        return _row_to_payload(existing, outbox=outbox), False

    # 同一 generation 的终态不可逆；更高 generation 是用户显式重播，允许开始。
    latest = db.scalar(
        select(ProgressRow)
        .where(
            ProgressRow.user_id == user_id,
            ProgressRow.course_id == course_id,
            ProgressRow.data_scope == data_scope,
            ProgressRow.scene_id == scene_id,
            ProgressRow.scene_revision_hash == scene_revision_hash,
        )
        .order_by(ProgressRow.generation.desc(), ProgressRow.id.desc())
    )
    if latest is not None:
        if generation < latest.generation:
            raise ValueError(
                f"stale progress generation {generation} < current {latest.generation}"
            )
        if (
            generation == latest.generation
            and latest.status in TERMINAL_STATUSES
            and status not in TERMINAL_STATUSES
        ):
            raise ValueError(
                f"scene {scene_id!r} already reached terminal status {latest.status!r}"
            )

    row = ProgressRow(
        contract_version=SCENE_PROGRESS_CONTRACT_VERSION,
        user_id=user_id,
        course_id=course_id,
        scene_id=scene_id,
        scene_revision_hash=scene_revision_hash,
        status=status,
        last_action_position=last_action_position,
        last_block_id=last_block_id,
        generation=generation,
        idempotency_key=idempotency_key,
        execution_mode=execution_mode,
        provider_role=provider_role,
        data_scope=data_scope,
    )
    try:
        with db.begin_nested():
            db.add(row)
            db.flush()
            outbox, _ = enqueue_progress_saved_outbox(db, progress=row)
    except IntegrityError:
        # 并发同 key 提交：唯一约束冲突 → 返回已有行（幂等语义，不 500）
        existing = db.scalar(
            select(ProgressRow).where(
                ProgressRow.user_id == user_id,
                ProgressRow.course_id == course_id,
                ProgressRow.data_scope == data_scope,
                ProgressRow.scene_id == scene_id,
                ProgressRow.scene_revision_hash == scene_revision_hash,
                ProgressRow.generation == generation,
                ProgressRow.idempotency_key == idempotency_key,
            )
        )
        if existing is None:
            raise
        outbox, _ = enqueue_progress_saved_outbox(db, progress=existing)
        return _row_to_payload(existing, outbox=outbox), False
    return _row_to_payload(row, outbox=outbox), True


def load_latest_progress(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    scene_id: str,
    data_scope: str = "demo",
    scene_revision_hash: str | None = None,
) -> dict[str, Any] | None:
    """读取最新进度；无记录返回 None。"""
    statement = select(ProgressRow).where(
        ProgressRow.user_id == user_id,
        ProgressRow.course_id == course_id,
        ProgressRow.data_scope == data_scope,
        ProgressRow.scene_id == scene_id,
    )
    if scene_revision_hash is not None:
        statement = statement.where(
            ProgressRow.scene_revision_hash == scene_revision_hash
        )
    row = db.scalar(
        statement
        .order_by(ProgressRow.generation.desc(), ProgressRow.id.desc())
    )
    return _row_to_payload(row) if row is not None else None


def resume_available(progress: dict[str, Any] | None, scene_revision_hash: str) -> bool:
    """进度是否可续播：记录存在且 revision 匹配（不匹配 → 前端降级静态或重新开始）。"""
    if progress is None:
        return False
    return progress["scene_revision_hash"] == scene_revision_hash
