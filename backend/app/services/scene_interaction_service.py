"""Stage 10 场景互动 LearningEvent 服务（docs/designs/stage10-... §6）。

事件映射（全部为观察事件，不投影掌握；合同 player.progress.v1）：
- scene_started / scene_action_executed / widget_completed / widget_attempt / scene_completed

幂等：复用 (user_id, event_type, idempotency_key) 唯一约束；重复恢复不产生重复事件。
真值四维：execution_mode/provider_role/data_scope 继承 Scene 真值。
禁止：本服务不直接写 learner_weak_point / 掌握快照（阶段 7 资格门槛不因本阶段放宽）。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models.task7 import LearningEvent

SCENE_EVENT_CONTRACT_VERSION = "player.progress.v1"

SCENE_EVENT_TYPES = frozenset(
    {
        "scene_started",
        "scene_action_executed",
        "widget_completed",
        "widget_attempt",
        "scene_completed",
    }
)


def _existing_event(
    db: Session,
    *,
    user_id: int,
    event_type: str,
    idempotency_key: str,
) -> LearningEvent | None:
    return db.scalar(
        select(LearningEvent).where(
            LearningEvent.user_id == user_id,
            LearningEvent.event_type == event_type,
            LearningEvent.idempotency_key == idempotency_key,
        )
    )


def append_scene_event(
    db: Session,
    *,
    user_id: int,
    course_id: int | None,
    event_type: str,
    idempotency_key: str,
    scene_id: str,
    scene_revision_hash: str,
    event_payload: dict[str, Any],
    execution_mode: str,
    provider_role: str,
    data_scope: str,
    reason: str = "",
) -> LearningEvent:
    """追加场景互动事件（幂等）；调用方负责 commit。"""
    if event_type not in SCENE_EVENT_TYPES:
        raise ValueError(f"unknown scene event type {event_type!r}")

    existing = _existing_event(
        db, user_id=user_id, event_type=event_type, idempotency_key=idempotency_key
    )
    if existing is not None:
        return existing

    event = LearningEvent(
        user_id=user_id,
        course_id=course_id,
        event_type=event_type,
        contract_version=SCENE_EVENT_CONTRACT_VERSION,
        source_entity_type="scene",
        source_entity_id=scene_id,
        reason=reason,
        evidence_payload={
            "scene_id": scene_id,
            "scene_revision_hash": scene_revision_hash,
            "execution_mode": execution_mode,
            "provider_role": provider_role,
            "data_scope": data_scope,
        },
        event_payload={
            "contract_version": SCENE_EVENT_CONTRACT_VERSION,
            "event_type": event_type,
            "scene_id": scene_id,
            "scene_revision_hash": scene_revision_hash,
            **event_payload,
        },
        source="scene_player",
        execution_mode=execution_mode,
        fallback_used=False,
        idempotency_key=idempotency_key,
    )
    try:
        with db.begin_nested():
            db.add(event)
            db.flush()
    except IntegrityError:
        existing = _existing_event(
            db, user_id=user_id, event_type=event_type, idempotency_key=idempotency_key
        )
        if existing is None:
            raise
        return existing
    return event


def record_scene_started(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    scene_id: str,
    scene_revision_hash: str,
    execution_mode: str,
    provider_role: str,
    data_scope: str,
    idempotency_key: str,
) -> LearningEvent:
    return append_scene_event(
        db,
        user_id=user_id,
        course_id=course_id,
        event_type="scene_started",
        idempotency_key=idempotency_key,
        scene_id=scene_id,
        scene_revision_hash=scene_revision_hash,
        event_payload={"position": 0},
        execution_mode=execution_mode,
        provider_role=provider_role,
        data_scope=data_scope,
    )


def record_scene_action_executed(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    scene_id: str,
    scene_revision_hash: str,
    action_id: str,
    action_type: str,
    position: int,
    execution_mode: str,
    provider_role: str,
    data_scope: str,
    idempotency_key: str,
) -> LearningEvent:
    return append_scene_event(
        db,
        user_id=user_id,
        course_id=course_id,
        event_type="scene_action_executed",
        idempotency_key=idempotency_key,
        scene_id=scene_id,
        scene_revision_hash=scene_revision_hash,
        event_payload={
            "action_id": action_id,
            "action_type": action_type,
            "position": position,
        },
        execution_mode=execution_mode,
        provider_role=provider_role,
        data_scope=data_scope,
    )


def record_widget_completed(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    scene_id: str,
    scene_revision_hash: str,
    widget_type: str,
    block_id: str,
    step_count: int,
    execution_mode: str,
    provider_role: str,
    data_scope: str,
    idempotency_key: str,
) -> LearningEvent:
    return append_scene_event(
        db,
        user_id=user_id,
        course_id=course_id,
        event_type="widget_completed",
        idempotency_key=idempotency_key,
        scene_id=scene_id,
        scene_revision_hash=scene_revision_hash,
        event_payload={
            "widget_type": widget_type,
            "block_id": block_id,
            "step_count": step_count,
        },
        execution_mode=execution_mode,
        provider_role=provider_role,
        data_scope=data_scope,
    )


def record_widget_attempt(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    scene_id: str,
    scene_revision_hash: str,
    widget_type: str,
    block_id: str,
    correct: bool,
    attempts: int,
    execution_mode: str,
    provider_role: str,
    data_scope: str,
    idempotency_key: str,
) -> LearningEvent:
    return append_scene_event(
        db,
        user_id=user_id,
        course_id=course_id,
        event_type="widget_attempt",
        idempotency_key=idempotency_key,
        scene_id=scene_id,
        scene_revision_hash=scene_revision_hash,
        event_payload={
            "widget_type": widget_type,
            "block_id": block_id,
            "correct": correct,
            "attempts": attempts,
        },
        execution_mode=execution_mode,
        provider_role=provider_role,
        data_scope=data_scope,
    )


def record_scene_completed(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    scene_id: str,
    scene_revision_hash: str,
    execution_mode: str,
    provider_role: str,
    data_scope: str,
    idempotency_key: str,
) -> LearningEvent:
    return append_scene_event(
        db,
        user_id=user_id,
        course_id=course_id,
        event_type="scene_completed",
        idempotency_key=idempotency_key,
        scene_id=scene_id,
        scene_revision_hash=scene_revision_hash,
        event_payload={},
        execution_mode=execution_mode,
        provider_role=provider_role,
        data_scope=data_scope,
    )
