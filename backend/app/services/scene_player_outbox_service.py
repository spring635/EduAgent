"""Stage 10 播放器事件的事务性 outbox。

生产者只在调用者已有的数据库事务中写入进度/互动事件意图；不会在写入
之后直接吞掉投递异常。消费者必须显式调用 dispatcher：成功转为
``delivered``，失败保留 ``failed``、尝试次数和可审计错误，并可重试。
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, or_, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.scene import (
    SCENE_PLAYER_OUTBOX_CONTRACT_VERSION,
    ScenePlayerEventOutbox,
    ScenePlayerProgress,
)

PLAYER_PROGRESS_SAVED = "player_progress_saved"
OUTBOX_RETRYABLE_STATUSES = frozenset({"pending", "failed"})

DeliveryHandler = Callable[[dict[str, Any]], Any]


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def scene_player_outbox_payload(
    row: ScenePlayerEventOutbox, *, event_id: int | None = None
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "outbox_id": row.id,
        "contract_version": row.contract_version,
        "progress_id": row.progress_id,
        "event_type": row.event_type,
        "scene_id": row.scene_id,
        "scene_revision_hash": row.scene_revision_hash,
        "generation": row.generation,
        "attempt_no": row.attempt_no,
        "idempotency_key": row.idempotency_key,
        "delivery_status": row.delivery_status,
        "delivery_attempts": row.delivery_attempts,
        "last_error": row.last_error,
        "next_attempt_at": row.next_attempt_at,
        "delivered_at": row.delivered_at,
    }
    payload["event_id"] = (
        event_id if event_id is not None else row.delivered_event_id
    )
    return payload


def _client_idempotency_row(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    data_scope: str,
    scene_id: str,
    scene_revision_hash: str,
    generation: int,
    event_type: str,
    client_idempotency_key: str,
) -> ScenePlayerEventOutbox | None:
    return db.scalar(
        select(ScenePlayerEventOutbox).where(
            ScenePlayerEventOutbox.user_id == user_id,
            ScenePlayerEventOutbox.course_id == course_id,
            ScenePlayerEventOutbox.data_scope == data_scope,
            ScenePlayerEventOutbox.scene_id == scene_id,
            ScenePlayerEventOutbox.scene_revision_hash == scene_revision_hash,
            ScenePlayerEventOutbox.generation == generation,
            ScenePlayerEventOutbox.event_type == event_type,
            ScenePlayerEventOutbox.client_idempotency_key == client_idempotency_key,
        )
    )


def _next_attempt_no(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    data_scope: str,
    scene_id: str,
    scene_revision_hash: str,
    generation: int,
    event_type: str,
) -> int:
    current = db.scalar(
        select(func.max(ScenePlayerEventOutbox.attempt_no)).where(
            ScenePlayerEventOutbox.user_id == user_id,
            ScenePlayerEventOutbox.course_id == course_id,
            ScenePlayerEventOutbox.data_scope == data_scope,
            ScenePlayerEventOutbox.scene_id == scene_id,
            ScenePlayerEventOutbox.scene_revision_hash == scene_revision_hash,
            ScenePlayerEventOutbox.generation == generation,
            ScenePlayerEventOutbox.event_type == event_type,
        )
    )
    return int(current or 0) + 1


def _full_idempotency_key(
    *,
    user_id: int,
    course_id: int,
    data_scope: str,
    scene_id: str,
    scene_revision_hash: str,
    generation: int,
    event_type: str,
    attempt_no: int,
    client_idempotency_key: str,
) -> str:
    return (
        f"user:{user_id}:course:{course_id}:scope:{data_scope}:scene:{scene_id}:"
        f"revision:{scene_revision_hash}:generation:{generation}:"
        f"event:{event_type}:attempt:{attempt_no}:client:{client_idempotency_key}"
    )


def enqueue_scene_player_outbox(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    scene_id: str,
    scene_revision_hash: str,
    generation: int,
    event_type: str,
    client_idempotency_key: str,
    event_payload: dict[str, Any],
    execution_mode: str,
    provider_role: str,
    data_scope: str,
    progress_id: int | None = None,
) -> tuple[ScenePlayerEventOutbox, bool]:
    """在当前事务中创建/恢复一个播放器 outbox 意图。

    该函数不提交事务。对于同一客户端键的重放返回既有行；对于不同键，
    ``attempt_no`` 由服务端在对应 Scene revision/generation 内分配。唯一约束
    是最终并发裁决，遇到竞争会重新读取同键行或重新分配 attempt。
    """
    existing = _client_idempotency_row(
        db,
        user_id=user_id,
        course_id=course_id,
        data_scope=data_scope,
        scene_id=scene_id,
        scene_revision_hash=scene_revision_hash,
        generation=generation,
        event_type=event_type,
        client_idempotency_key=client_idempotency_key,
    )
    if existing is not None:
        return existing, False

    if progress_id is not None:
        linked = db.scalar(
            select(ScenePlayerEventOutbox).where(
                ScenePlayerEventOutbox.progress_id == progress_id
            )
        )
        if linked is not None:
            return linked, False

    # 竞争下 attempt_no 可能刚被另一事务占用；最多重新分配三次，然后把
    # 原始完整性错误暴露给调用者，而不是静默丢失事件。
    last_error: IntegrityError | None = None
    for _ in range(3):
        attempt_no = _next_attempt_no(
            db,
            user_id=user_id,
            course_id=course_id,
            data_scope=data_scope,
            scene_id=scene_id,
            scene_revision_hash=scene_revision_hash,
            generation=generation,
            event_type=event_type,
        )
        row = ScenePlayerEventOutbox(
            contract_version=SCENE_PLAYER_OUTBOX_CONTRACT_VERSION,
            progress_id=progress_id,
            user_id=user_id,
            course_id=course_id,
            scene_id=scene_id,
            scene_revision_hash=scene_revision_hash,
            generation=generation,
            attempt_no=attempt_no,
            event_type=event_type,
            client_idempotency_key=client_idempotency_key,
            idempotency_key=_full_idempotency_key(
                user_id=user_id,
                course_id=course_id,
                data_scope=data_scope,
                scene_id=scene_id,
                scene_revision_hash=scene_revision_hash,
                generation=generation,
                event_type=event_type,
                attempt_no=attempt_no,
                client_idempotency_key=client_idempotency_key,
            ),
            payload=event_payload,
            execution_mode=execution_mode,
            provider_role=provider_role,
            data_scope=data_scope,
            delivery_status="pending",
            delivery_attempts=0,
            next_attempt_at=_utcnow(),
        )
        try:
            with db.begin_nested():
                db.add(row)
                db.flush()
        except IntegrityError as exc:
            last_error = exc
            existing = _client_idempotency_row(
                db,
                user_id=user_id,
                course_id=course_id,
                data_scope=data_scope,
                scene_id=scene_id,
                scene_revision_hash=scene_revision_hash,
                generation=generation,
                event_type=event_type,
                client_idempotency_key=client_idempotency_key,
            )
            if existing is not None:
                return existing, False
            if progress_id is not None:
                linked = db.scalar(
                    select(ScenePlayerEventOutbox).where(
                        ScenePlayerEventOutbox.progress_id == progress_id
                    )
                )
                if linked is not None:
                    return linked, False
            continue
        return row, True

    assert last_error is not None
    raise last_error


def enqueue_progress_saved_outbox(
    db: Session, *, progress: ScenePlayerProgress
) -> tuple[ScenePlayerEventOutbox, bool]:
    """为已经 flush 的播放进度创建同事务的 ``progress_saved`` 意图。"""
    if progress.id is None:
        raise ValueError("progress must be flushed before its outbox is enqueued")
    return enqueue_scene_player_outbox(
        db,
        progress_id=progress.id,
        user_id=progress.user_id,
        course_id=progress.course_id,
        scene_id=progress.scene_id,
        scene_revision_hash=progress.scene_revision_hash,
        generation=progress.generation,
        event_type=PLAYER_PROGRESS_SAVED,
        client_idempotency_key=progress.idempotency_key,
        event_payload={
            "contract_version": progress.contract_version,
            "status": progress.status,
            "last_action_position": progress.last_action_position,
            "last_block_id": progress.last_block_id,
        },
        execution_mode=progress.execution_mode,
        provider_role=progress.provider_role,
        data_scope=progress.data_scope,
    )


def enqueue_scene_learning_event_outbox(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    scene_id: str,
    scene_revision_hash: str,
    generation: int,
    event_type: str,
    client_idempotency_key: str,
    event_payload: dict[str, Any],
    execution_mode: str,
    provider_role: str,
    data_scope: str,
    reason: str = "",
) -> tuple[ScenePlayerEventOutbox, bool]:
    """持久化互动 LearningEvent 意图；由 dispatcher 再写 ``learning_event``。"""
    return enqueue_scene_player_outbox(
        db,
        user_id=user_id,
        course_id=course_id,
        scene_id=scene_id,
        scene_revision_hash=scene_revision_hash,
        generation=generation,
        event_type=event_type,
        client_idempotency_key=client_idempotency_key,
        event_payload={"learning_event_payload": event_payload, "reason": reason},
        execution_mode=execution_mode,
        provider_role=provider_role,
        data_scope=data_scope,
    )


def current_scene_generation(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    scene_id: str,
    scene_revision_hash: str,
    data_scope: str,
) -> int:
    """当前 revision 的最新 generation；无进度时从 0 开始。"""
    value = db.scalar(
        select(ScenePlayerProgress.generation)
        .where(
            ScenePlayerProgress.user_id == user_id,
            ScenePlayerProgress.course_id == course_id,
            ScenePlayerProgress.data_scope == data_scope,
            ScenePlayerProgress.scene_id == scene_id,
            ScenePlayerProgress.scene_revision_hash == scene_revision_hash,
        )
        .order_by(ScenePlayerProgress.generation.desc(), ScenePlayerProgress.id.desc())
        .limit(1)
    )
    return int(value or 0)


def _safe_error(exc: Exception) -> str:
    message = str(exc).strip().replace("\n", " ")
    return f"{type(exc).__name__}: {message}"[:1024]


def _delivery_idempotency_key(row: ScenePlayerEventOutbox) -> str:
    # LearningEvent 的历史 schema 限制为 160 字符；仍从完整、可审计的
    # outbox key 派生，避免截断后碰撞。
    digest = hashlib.sha256(row.idempotency_key.encode("utf-8")).hexdigest()
    return f"scene-outbox:{digest}"


def _default_learning_event_delivery(
    db: Session, row: ScenePlayerEventOutbox
) -> int:
    if row.event_type == PLAYER_PROGRESS_SAVED:
        raise RuntimeError("no delivery handler is registered for player_progress_saved")

    from app.services.scene_interaction_service import append_scene_event

    payload = row.payload.get("learning_event_payload")
    if not isinstance(payload, dict):
        raise ValueError("learning event outbox payload is malformed")
    event = append_scene_event(
        db,
        user_id=row.user_id,
        course_id=row.course_id,
        event_type=row.event_type,
        idempotency_key=_delivery_idempotency_key(row),
        scene_id=row.scene_id,
        scene_revision_hash=row.scene_revision_hash,
        event_payload=payload,
        execution_mode=row.execution_mode,
        provider_role=row.provider_role,
        data_scope=row.data_scope,
        reason=str(row.payload.get("reason") or ""),
    )
    return event.id


def dispatch_scene_player_outbox(
    db: Session,
    *,
    outbox_id: int,
    delivery_handler: DeliveryHandler | None = None,
) -> dict[str, Any]:
    """显式消费一条 outbox。

    失败不会抛弃状态：函数把行转为 ``failed`` 并返回错误载荷，调用者可
    commit 后通过本函数重试。调用者仍负责外层事务的提交/回滚。
    """
    row = db.get(ScenePlayerEventOutbox, outbox_id)
    if row is None:
        raise ValueError(f"scene player outbox {outbox_id} does not exist")
    if row.delivery_status == "delivered":
        return scene_player_outbox_payload(row)
    if row.delivery_status not in OUTBOX_RETRYABLE_STATUSES:
        raise ValueError(
            f"scene player outbox {outbox_id} is not retryable from {row.delivery_status!r}"
        )

    row.delivery_status = "delivering"
    row.delivery_attempts += 1
    row.last_error = None
    row.next_attempt_at = None
    db.flush()

    try:
        if delivery_handler is None:
            result: Any = _default_learning_event_delivery(db, row)
        else:
            result = delivery_handler(scene_player_outbox_payload(row))
    except Exception as exc:  # caller sees durable failed state, not a silent loss
        row.delivery_status = "failed"
        row.last_error = _safe_error(exc)
        row.next_attempt_at = _utcnow()
        db.flush()
        return scene_player_outbox_payload(row)

    row.delivery_status = "delivered"
    row.last_error = None
    row.next_attempt_at = None
    row.delivered_at = _utcnow()
    if isinstance(result, int):
        row.delivered_event_id = result
    db.flush()
    event_id = result if isinstance(result, int) else None
    return scene_player_outbox_payload(row, event_id=event_id)


def dispatch_due_scene_player_outbox(
    db: Session,
    *,
    limit: int = 100,
    delivery_handler: DeliveryHandler | None = None,
) -> list[dict[str, Any]]:
    """消费到期的 pending/failed 消息；返回每条明确状态，绝不静默忽略。"""
    if limit < 1 or limit > 1000:
        raise ValueError("limit must be between 1 and 1000")
    now = _utcnow()
    rows = db.scalars(
        select(ScenePlayerEventOutbox)
        .where(
            ScenePlayerEventOutbox.delivery_status.in_(OUTBOX_RETRYABLE_STATUSES),
            or_(
                ScenePlayerEventOutbox.next_attempt_at.is_(None),
                ScenePlayerEventOutbox.next_attempt_at <= now,
            ),
        )
        .order_by(ScenePlayerEventOutbox.id.asc())
        .limit(limit)
    ).all()
    return [
        dispatch_scene_player_outbox(
            db, outbox_id=row.id, delivery_handler=delivery_handler
        )
        for row in rows
    ]
