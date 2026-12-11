"""Compatibility bridge for pre-Task7 learning feedback callers.

The historical service directly rewrote profile and path fields.  It now
delegates to the append-only decision stream so no second business truth is
kept beside ``LearningEvent``.
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import Session

from app.services.learning_decision_service import record_legacy_signal


def apply_feedback_decision(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    event_type: str,
    signals: dict[str, Any],
) -> dict[str, Any]:
    return record_legacy_signal(
        db,
        user_id=user_id,
        course_id=course_id,
        event_type=event_type,
        signals=signals,
    )
