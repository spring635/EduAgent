"""Offline, replayable FSRS scheduling for Stage 8.

This service is deliberately self-contained: it invokes only the pinned
``py-fsrs`` algorithm, operates on UTC timestamps, and never dispatches a
Provider.  Source contracts are rechecked on every projection, so a changed
or withdrawn question blocks its card instead of silently changing the item a
learner will see.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime, timedelta, timezone
from hashlib import sha256
import json
from typing import Any

from fsrs import Card, Rating, Scheduler, State
from sqlalchemy import inspect, select
from sqlalchemy.orm import Session

from app.core.exceptions import AppException
from app.models.course import CourseTestItem, UserCourse
from app.models.mastery import KnowledgePoint, QuestionKnowledgePointMapping
from app.models.review import (
    REVIEW_ALGORITHM_VERSION,
    REVIEW_DEFAULT_PARAMETER_KEY,
    ReviewCard,
    ReviewLog,
    ReviewParameterSet,
    ReviewProjectionRun,
    ReviewScheduleSnapshot,
    ReviewSession,
)
from app.services.mastery_projection_service import _mapping_is_currently_eligible


PUBLIC_REVIEW_SCOPES = {"formal", "demo"}
ALL_REVIEW_SCOPES = PUBLIC_REVIEW_SCOPES | {"test"}
DEFAULT_FSRS_WEIGHTS = (
    0.212,
    1.2931,
    2.3065,
    8.2956,
    6.4133,
    0.8334,
    3.0194,
    0.001,
    1.8722,
    0.1666,
    0.796,
    1.4835,
    0.0614,
    0.2629,
    1.6483,
    0.6014,
    1.8729,
    0.5425,
    0.0912,
    0.0658,
    0.1542,
)
DEFAULT_DESIRED_RETENTION = 0.9
DEFAULT_LEARNING_STEPS_SECONDS = (60, 600)
DEFAULT_RELEARNING_STEPS_SECONDS = (600,)
DEFAULT_MAXIMUM_INTERVAL_DAYS = 36500
_SESSION_LIFETIME = timedelta(minutes=30)
_DUE_WINDOW = timedelta(hours=24)
_EVIDENCE_MEMORY_TABLES = (
    "memory_consent_event",
    "memory_fact",
    "memory_fact_evidence",
    "memory_fact_tombstone",
    "memory_fact_conflict",
    "memory_projection_run",
)


def ensure_default_review_parameter_set(db: Session) -> ReviewParameterSet:
    """Return the one frozen official-default, non-optimised parameter set."""

    parameter_set = db.scalar(
        select(ReviewParameterSet).where(
            ReviewParameterSet.parameter_key == REVIEW_DEFAULT_PARAMETER_KEY
        )
    )
    if parameter_set is not None:
        return parameter_set

    payload = {
        "parameter_key": REVIEW_DEFAULT_PARAMETER_KEY,
        "algorithm_version": REVIEW_ALGORITHM_VERSION,
        "py_fsrs_version": "6.3.1",
        "weights": list(DEFAULT_FSRS_WEIGHTS),
        "desired_retention": DEFAULT_DESIRED_RETENTION,
        "learning_steps_seconds": list(DEFAULT_LEARNING_STEPS_SECONDS),
        "relearning_steps_seconds": list(DEFAULT_RELEARNING_STEPS_SECONDS),
        "maximum_interval_days": DEFAULT_MAXIMUM_INTERVAL_DAYS,
        "enable_fuzzing": False,
        "timezone_name": "UTC",
        "optimization_status": "default_unoptimized",
    }
    parameter_set = ReviewParameterSet(
        **payload,
        input_sha256=_sha256_json(payload),
    )
    db.add(parameter_set)
    db.flush()
    return parameter_set


def materialize_review_cards(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    data_scope: str,
) -> list[ReviewCard]:
    """Create only source-valid cards and never replace a card's question.

    If the originally bound mapping later becomes invalid, it remains bound and
    is blocked during replay.  A newer eligible mapping is not substituted:
    that would hide source drift from the learner and the audit ledger.
    """

    _require_scope(data_scope)
    _ensure_course_owned(db, user_id=user_id, course_id=course_id)
    membership = db.scalar(
        select(UserCourse).where(
            UserCourse.user_id == user_id,
            UserCourse.course_id == course_id,
        )
    )
    if membership is None:  # defensive: ownership was checked immediately above
        raise AppException(code=404, message="review course not found")
    parameter_set = ensure_default_review_parameter_set(db)
    existing = {
        card.knowledge_point_id: card
        for card in db.scalars(
            select(ReviewCard).where(
                ReviewCard.user_id == user_id,
                ReviewCard.course_id == course_id,
                ReviewCard.data_scope == data_scope,
            )
        ).all()
    }
    candidate_rows = db.execute(
        select(QuestionKnowledgePointMapping, CourseTestItem, KnowledgePoint)
        .join(
            CourseTestItem,
            CourseTestItem.id == QuestionKnowledgePointMapping.course_test_item_id,
        )
        .join(KnowledgePoint, KnowledgePoint.id == QuestionKnowledgePointMapping.knowledge_point_id)
        .where(
            QuestionKnowledgePointMapping.course_id == course_id,
            QuestionKnowledgePointMapping.data_scope == data_scope,
        )
        .order_by(
            QuestionKnowledgePointMapping.knowledge_point_id,
            QuestionKnowledgePointMapping.id,
        )
    ).all()
    cards = list(existing.values())
    for mapping, item, point in candidate_rows:
        if point.id in existing:
            continue
        eligible, _reason, source_hash = _mapping_source_status(
            db, mapping=mapping, item=item, point=point
        )
        if not eligible:
            continue
        card = ReviewCard(
            user_id=user_id,
            course_id=course_id,
            knowledge_point_id=point.id,
            data_scope=data_scope,
            parameter_set_id=parameter_set.id,
            source_question_mapping_id=mapping.id,
            source_course_test_item_id=item.id,
            source_contract_sha256=source_hash,
            status="active",
            # ReviewCard is lazily materialised.  Its persisted timestamp is a
            # stable activation anchor, rather than the incidental time of a
            # GET request, so fixed-as_of replay stays reproducible.
            created_at=_source_activation_anchor(mapping, membership),
        )
        db.add(card)
        db.flush()
        existing[point.id] = card
        cards.append(card)
    return sorted(cards, key=lambda candidate: candidate.id)


def replay_review_projection(
    db: Session,
    *,
    user_id: int,
    course_id: int,
    data_scope: str,
    as_of: datetime | None = None,
) -> list[ReviewScheduleSnapshot]:
    """Replay immutable eligible logs ordered by UTC timestamp and stable key."""

    _require_scope(data_scope)
    _ensure_course_owned(db, user_id=user_id, course_id=course_id)
    as_of_utc = _utc(as_of)
    materialized_cards = materialize_review_cards(
        db, user_id=user_id, course_id=course_id, data_scope=data_scope
    )
    # A historic as_of must not show a card that had not become eligible for
    # this user/course yet, even when a later request already materialised it.
    cards = [
        card
        for card in materialized_cards
        if _utc(card.created_at) <= as_of_utc
    ]
    parameter_set = ensure_default_review_parameter_set(db)
    source_by_card = {
        card.id: _card_source_status(db, card=card) for card in cards
    }
    logs_by_card = _logs_by_card(
        db,
        cards=cards,
        as_of=as_of_utc,
    )
    input_payload = {
        "algorithm_version": REVIEW_ALGORITHM_VERSION,
        "parameter_set": _parameter_set_payload(parameter_set),
        "user_id": user_id,
        "course_id": course_id,
        "data_scope": data_scope,
        "as_of": _iso(as_of_utc),
        "cards": [
            {
                "id": card.id,
                "parameter_set_id": card.parameter_set_id,
                "source_mapping_id": card.source_question_mapping_id,
                "source_item_id": card.source_course_test_item_id,
                "source_contract_sha256": card.source_contract_sha256,
                "initial_anchor_at": _iso(_initial_anchor_at(card)),
                "source": {
                    "eligible": source_by_card[card.id][0],
                    "reason": source_by_card[card.id][1],
                    "hash": source_by_card[card.id][2],
                },
                "logs": [_log_input_payload(log) for log in logs_by_card[card.id]],
            }
            for card in cards
        ],
    }
    input_sha = _sha256_json(input_payload)
    run_key = f"review:v1:{data_scope}:{user_id}:{course_id}:{input_sha}"
    existing = db.scalar(
        select(ReviewProjectionRun).where(ReviewProjectionRun.run_key == run_key)
    )
    if existing is not None:
        return db.scalars(
            select(ReviewScheduleSnapshot)
            .where(ReviewScheduleSnapshot.projection_run_id == existing.id)
            .order_by(ReviewScheduleSnapshot.review_card_id)
        ).all()

    run = ReviewProjectionRun(
        run_key=run_key,
        user_id=user_id,
        course_id=course_id,
        data_scope=data_scope,
        parameter_set_id=parameter_set.id,
        algorithm_version=REVIEW_ALGORITHM_VERSION,
        input_sha256=input_sha,
        event_cutoff_at=as_of_utc,
        status="completed",
        completed_at=as_of_utc,
    )
    db.add(run)
    db.flush()
    snapshots: list[ReviewScheduleSnapshot] = []
    for card in cards:
        source_eligible, source_reason, source_hash, _item, _point = source_by_card[card.id]
        if source_eligible:
            card.status = "active"
            card.blocked_reason_code = None
        else:
            card.status = "blocked"
            card.blocked_reason_code = source_reason
        fsrs_card = _initial_card(card)
        latest_log: ReviewLog | None = None
        if source_eligible:
            scheduler = _scheduler(parameter_set)
            for review_log in logs_by_card[card.id]:
                if (
                    review_log.qualification_status != "eligible"
                    or review_log.rating is None
                ):
                    continue
                fsrs_card, _fsrs_log = scheduler.review_card(
                    fsrs_card,
                    Rating[review_log.rating],
                    _utc(review_log.reviewed_at),
                )
                latest_log = review_log
            retrievability = _retrievability(scheduler, fsrs_card, as_of_utc)
        else:
            retrievability = None
        snapshot = ReviewScheduleSnapshot(
            projection_run_id=run.id,
            review_card_id=card.id,
            user_id=card.user_id,
            course_id=card.course_id,
            knowledge_point_id=card.knowledge_point_id,
            data_scope=card.data_scope,
            parameter_set_id=card.parameter_set_id,
            as_of=as_of_utc,
            fsrs_card_payload=fsrs_card.to_dict(),
            fsrs_state=_state_name(fsrs_card.state),
            fsrs_step=fsrs_card.step,
            difficulty=fsrs_card.difficulty,
            stability=fsrs_card.stability,
            retrievability=retrievability,
            next_due_at=_utc(fsrs_card.due),
            last_reviewed_at=_utc(fsrs_card.last_review)
            if fsrs_card.last_review is not None
            else None,
            last_review_log_id=latest_log.id if latest_log is not None else None,
            source_qualification_status="eligible" if source_eligible else "blocked",
            source_reason_code=source_reason,
            input_sha256=input_sha,
        )
        db.add(snapshot)
        snapshots.append(snapshot)
    db.flush()
    return snapshots


def get_review_queue(
    db: Session,
    *,
    user_id: int,
    course_id: int | None = None,
    data_scope: str = "formal",
    status: str | None = None,
    as_of: datetime | None = None,
) -> dict[str, Any]:
    """Return one explicit-scope queue; it never falls back from formal to demo."""

    _require_scope(data_scope)
    if status is not None and status not in {"overdue", "due", "upcoming", "blocked"}:
        raise AppException(code=400, message="invalid review queue status")
    as_of_utc = _utc(as_of)
    course_ids = (
        [course_id]
        if course_id is not None
        else list(
            db.scalars(
                select(UserCourse.course_id).where(UserCourse.user_id == user_id)
            ).all()
        )
    )
    snapshots: list[ReviewScheduleSnapshot] = []
    for selected_course_id in sorted(set(course_ids)):
        _ensure_course_owned(db, user_id=user_id, course_id=selected_course_id)
        snapshots.extend(
            replay_review_projection(
                db,
                user_id=user_id,
                course_id=selected_course_id,
                data_scope=data_scope,
                as_of=as_of_utc,
            )
        )
    parameter_set = ensure_default_review_parameter_set(db)
    cards = {
        card.id: card
        for card in db.scalars(
            select(ReviewCard).where(
                ReviewCard.user_id == user_id,
                ReviewCard.data_scope == data_scope,
                ReviewCard.course_id.in_(course_ids or [-1]),
            )
        ).all()
    }
    points = {
        point.id: point
        for point in db.scalars(
            select(KnowledgePoint).where(
                KnowledgePoint.id.in_([snapshot.knowledge_point_id for snapshot in snapshots] or [-1])
            )
        ).all()
    }
    items: list[dict[str, Any]] = []
    for snapshot in snapshots:
        card = cards.get(snapshot.review_card_id)
        point = points.get(snapshot.knowledge_point_id)
        if card is None or point is None:
            continue
        derived_state = _queue_state(snapshot=snapshot, as_of=as_of_utc)
        if status is not None and derived_state != status:
            continue
        items.append(
            {
                "card_id": card.id,
                "course_id": card.course_id,
                "knowledge_point_key": point.knowledge_key,
                "knowledge_point_label": point.label,
                "state": derived_state,
                "fsrs_state": snapshot.fsrs_state,
                "difficulty": snapshot.difficulty,
                "stability": snapshot.stability,
                "retrievability": snapshot.retrievability,
                "next_due_at": snapshot.next_due_at,
                "last_reviewed_at": snapshot.last_reviewed_at,
                "source_status": snapshot.source_qualification_status,
                "source_reason_code": snapshot.source_reason_code,
                "default_parameter_set": card.parameter_set_id == parameter_set.id,
            }
        )
    items.sort(
        key=lambda item: (
            {"overdue": 0, "due": 1, "upcoming": 2, "blocked": 3}[item["state"]],
            _utc(item["next_due_at"]),
            item["card_id"],
        )
    )
    summary = {key: 0 for key in ("overdue", "due", "upcoming", "blocked")}
    for item in items:
        summary[item["state"]] += 1
    return {
        "contract_version": "review.queue.v1",
        "data_scope": data_scope,
        "as_of": as_of_utc,
        "timezone_name": "UTC",
        "parameter_set": _parameter_set_read(parameter_set),
        "summary": summary,
        "items": items,
    }


def get_review_summary_readonly(
    db: Session,
    *,
    user_id: int,
    course_id: int | None = None,
    data_scope: str = "formal",
    as_of: datetime | None = None,
) -> dict[str, Any]:
    """Read an already-materialised review summary without creating a run.

    Report and recommendation GET paths must not create cards or scheduler
    snapshots as a side effect.  If the queue has not been materialised yet,
    callers receive an explicit zero/``not_materialized`` summary rather than
    a Demo fallback or an implicit write.
    """

    _require_scope(data_scope)
    current_time = _utc(as_of)
    query = select(ReviewCard).where(
        ReviewCard.user_id == user_id,
        ReviewCard.data_scope == data_scope,
    )
    if course_id is not None:
        _ensure_course_owned(db, user_id=user_id, course_id=course_id)
        query = query.where(ReviewCard.course_id == course_id)
    else:
        # A historical card must not leak into a report/recommendation after
        # its learner-course membership has gone away.  The public queue uses
        # the same ownership boundary before it projects any card.
        owned_course_ids = list(
            db.scalars(
                select(UserCourse.course_id).where(UserCourse.user_id == user_id)
            ).all()
        )
        query = query.where(ReviewCard.course_id.in_(owned_course_ids or [-1]))
    cards = [
        card
        for card in db.scalars(query.order_by(ReviewCard.id)).all()
        if _utc(card.created_at) <= current_time
    ]
    summary = {key: 0 for key in ("overdue", "due", "upcoming", "blocked")}
    candidates: list[dict[str, Any]] = []
    materialized = False
    for card in cards:
        snapshot = db.scalar(
            select(ReviewScheduleSnapshot)
            .where(
                ReviewScheduleSnapshot.review_card_id == card.id,
                ReviewScheduleSnapshot.as_of <= current_time,
            )
            .order_by(
                ReviewScheduleSnapshot.as_of.desc(),
                ReviewScheduleSnapshot.id.desc(),
            )
        )
        if snapshot is None:
            continue
        materialized = True
        source_eligible, source_reason, _source_hash, _item, _point = _card_source_status(
            db, card=card
        )
        # Do not write a blocking status or a replacement snapshot from a
        # report/recommendation GET.  Current source validation is enough to
        # fail closed and prevents an old eligible snapshot from becoming a
        # recommendation after its mapping/lineage drifted.
        state = (
            _queue_state(snapshot=snapshot, as_of=current_time)
            if source_eligible
            else "blocked"
        )
        summary[state] += 1
        if state in {"overdue", "due"}:
            candidates.append(
                {
                    "card_id": card.id,
                    "course_id": card.course_id,
                    "state": state,
                    "next_due_at": snapshot.next_due_at,
                    "source_reason_code": (
                        snapshot.source_reason_code if source_eligible else source_reason
                    ),
                }
            )
    candidates.sort(
        key=lambda item: (
            0 if item["state"] == "overdue" else 1,
            _utc(item["next_due_at"]),
            item["card_id"],
        )
    )
    return {
        "contract_version": "review.summary.v1",
        "data_scope": data_scope,
        "as_of": current_time,
        "catalog_status": "materialized" if materialized else "not_materialized",
        "summary": summary,
        "candidates": candidates,
    }


def create_or_resume_review_session(
    db: Session,
    *,
    user_id: int,
    card_id: int,
    idempotency_key: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Create or resume a card session; only final due reviews reschedule.

    An upcoming card is intentionally reviewable.  Its terminal attempt is
    retained as an observation-only ReviewLog by ``submit_review_attempt``;
    this gives learners an auditable early-review record without changing D/S
    or ``next_due``.
    """

    current_time = _utc(now)
    key = _required_key(idempotency_key)
    existing = db.scalar(
        select(ReviewSession).where(
            ReviewSession.user_id == user_id,
            ReviewSession.idempotency_key == key,
        )
    )
    if existing is not None:
        # A caller can otherwise guess a test-scope card id and resume the
        # matching server session without going through the public queue's
        # Literal[formal, demo] contract.
        _require_public_record_scope(existing.data_scope, record_kind="session")
        _ensure_course_owned(db, user_id=user_id, course_id=existing.course_id)
        if existing.review_card_id != card_id:
            raise AppException(code=409, message="review session idempotency key conflict")
        _mark_expired(existing, now=current_time)
        return _session_read(db, existing)
    card = _owned_card(db, user_id=user_id, card_id=card_id)
    open_session = db.scalar(
        select(ReviewSession)
        .where(
            ReviewSession.user_id == user_id,
            ReviewSession.review_card_id == card.id,
            ReviewSession.status == "open",
        )
        .order_by(ReviewSession.id.desc())
    )
    if open_session is not None:
        _mark_expired(open_session, now=current_time)
        if open_session.status == "open":
            return _session_read(db, open_session)
    snapshot = _snapshot_for_card(db, card=card, now=current_time)
    queue_state = _queue_state(snapshot=snapshot, as_of=current_time)
    if queue_state == "blocked":
        raise AppException(code=409, message="review card source is blocked")
    session = ReviewSession(
        review_card_id=card.id,
        user_id=user_id,
        course_id=card.course_id,
        data_scope=card.data_scope,
        source_question_mapping_id=card.source_question_mapping_id,
        source_course_test_item_id=card.source_course_test_item_id,
        idempotency_key=key,
        status="open",
        opened_at=current_time,
        expires_at=current_time + _SESSION_LIFETIME,
        attempt_count=0,
        hint_used=False,
        attempt_receipts=[],
    )
    db.add(session)
    db.flush()
    return _session_read(db, session)


def reveal_review_hint(
    db: Session,
    *,
    user_id: int,
    session_id: int,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Expose only the question's existing safe explanation and audit hint use."""

    session = _owned_session(db, user_id=user_id, session_id=session_id)
    current_time = _utc(now)
    _require_open_session(session, now=current_time)
    card = _owned_card(db, user_id=user_id, card_id=session.review_card_id)
    source_eligible, reason, _source_hash, item, _point = _card_source_status(db, card=card)
    if not source_eligible or item is None:
        _block_card(card, reason)
        session.status = "abandoned"
        session.completion_reason_code = reason
        _append_source_ineligible_observation(
            db,
            card=card,
            session=session,
            reason_code=reason,
            source_contract_sha256=_source_hash,
            occurred_at=current_time,
            attempted=False,
        )
        db.flush()
        raise AppException(code=409, message="review source is no longer eligible")
    session.hint_used = True
    db.flush()
    return {
        "session_id": session.id,
        "hint_used": True,
        "explanation": item.explanation,
        "remaining_attempts": max(0, 2 - session.attempt_count),
    }


def submit_review_attempt(
    db: Session,
    *,
    user_id: int,
    session_id: int,
    answer: str | None,
    give_up: bool,
    easy: bool,
    idempotency_key: str,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Score one answer server-side and append one eligible scheduler log at most."""

    session = _owned_session(db, user_id=user_id, session_id=session_id)
    current_time = _utc(now)
    attempt_key = _required_key(idempotency_key)
    for receipt in list(session.attempt_receipts or []):
        if receipt.get("idempotency_key") == attempt_key:
            result = receipt.get("result")
            if isinstance(result, dict):
                return result
    _require_open_session(session, now=current_time)
    if give_up and easy:
        raise AppException(code=400, message="easy cannot be selected when giving up")
    if not give_up and not str(answer or "").strip():
        raise AppException(code=400, message="answer is required unless giving up")
    card = _owned_card(db, user_id=user_id, card_id=session.review_card_id)
    source_eligible, source_reason, source_hash, item, _point = _card_source_status(
        db, card=card
    )
    if not source_eligible or item is None:
        _block_card(card, source_reason)
        session.attempt_count = min(2, session.attempt_count + 1)
        session.status = "abandoned"
        session.completion_reason_code = source_reason
        _append_source_ineligible_observation(
            db,
            card=card,
            session=session,
            reason_code=source_reason,
            source_contract_sha256=source_hash,
            occurred_at=current_time,
            attempted=True,
        )
        db.flush()
        raise AppException(code=409, message="review source is no longer eligible")
    is_correct = False if give_up else _is_correct_answer(item, str(answer))
    session.attempt_count += 1
    terminal = give_up or is_correct or session.attempt_count >= 2
    if not terminal:
        result = {
            "session_id": session.id,
            "status": "open",
            "accepted": True,
            "is_correct": False,
            "attempt_count": session.attempt_count,
            "retry_available": True,
            "rating": None,
            "rating_reason_code": "retry_available",
            "qualification_status": None,
            "next_due_at": None,
            "source_reason_code": source_reason,
        }
        _append_attempt_receipt(
            session,
            idempotency_key=attempt_key,
            outcome="incorrect",
            occurred_at=current_time,
            result=result,
        )
        db.flush()
        return result

    rating, rating_reason = _rating_for_terminal_attempt(
        is_correct=is_correct,
        give_up=give_up,
        attempt_count=session.attempt_count,
        hint_used=session.hint_used,
        easy=easy,
    )
    before = _snapshot_for_card(db, card=card, now=current_time)
    current_state = _queue_state(snapshot=before, as_of=current_time)
    qualification_status = "eligible"
    qualification_reason = "eligible_due_review"
    if current_state not in {"due", "overdue"}:
        # A session can outlive a due window or be manually invoked by internal
        # callers; it is preserved as an observation, never changes FSRS state.
        qualification_status = "observation_only"
        qualification_reason = "review_not_due_at_completion"
    prior_due = before.next_due_at
    retrievability = before.retrievability if qualification_status == "eligible" else None
    resulting_due: datetime | None = None
    fsrs_log_payload: dict[str, Any] | None = None
    if qualification_status == "eligible":
        scheduler = _scheduler(ensure_default_review_parameter_set(db))
        fsrs_card = Card.from_dict(before.fsrs_card_payload)
        reviewed_card, fsrs_log = scheduler.review_card(
            fsrs_card, Rating[rating], current_time
        )
        if rating == "Again":
            _ensure_again_not_longer(
                reviewed_card,
                previous_card=fsrs_card,
                reviewed_at=current_time,
            )
        resulting_due = _utc(reviewed_card.due)
        fsrs_log_payload = fsrs_log.to_dict()
    stable_event_key = f"review:v1:{card.data_scope}:session:{session.id}"
    payload = {
        "stable_event_key": stable_event_key,
        "reviewed_at": _iso(current_time),
        "rating": rating,
        "qualification_status": qualification_status,
        "qualification_reason": qualification_reason,
        "source_contract_sha256": source_hash,
        "parameter_set_id": card.parameter_set_id,
        "attempt_count": session.attempt_count,
        "hint_used": session.hint_used,
    }
    log = ReviewLog(
        review_card_id=card.id,
        review_session_id=session.id,
        user_id=user_id,
        course_id=card.course_id,
        knowledge_point_id=card.knowledge_point_id,
        data_scope=card.data_scope,
        parameter_set_id=card.parameter_set_id,
        source_question_mapping_id=card.source_question_mapping_id,
        source_contract_sha256=source_hash,
        stable_event_key=stable_event_key,
        reviewed_at=current_time,
        rating=rating,
        is_correct=is_correct,
        hint_used=session.hint_used,
        attempt_count=session.attempt_count,
        qualification_status=qualification_status,
        qualification_reason_code=qualification_reason,
        retrievability_at_review=retrievability,
        prior_due_at=prior_due,
        resulting_due_at=resulting_due,
        fsrs_log_payload=fsrs_log_payload,
        input_sha256=_sha256_json(payload),
    )
    db.add(log)
    db.flush()
    _materialize_review_l1_and_memory(
        db,
        card=card,
        review_log=log,
        knowledge_point_key=_point.knowledge_key if _point is not None else None,
    )
    session.status = "completed"
    session.completed_at = current_time
    session.completed_rating = rating
    session.completion_reason_code = rating_reason
    snapshots = replay_review_projection(
        db,
        user_id=user_id,
        course_id=card.course_id,
        data_scope=card.data_scope,
        as_of=current_time,
    )
    after = next(snapshot for snapshot in snapshots if snapshot.review_card_id == card.id)
    result = {
        "session_id": session.id,
        "status": "completed",
        "accepted": True,
        "is_correct": is_correct,
        "attempt_count": session.attempt_count,
        "retry_available": False,
        "rating": rating,
        "rating_reason_code": rating_reason,
        "qualification_status": qualification_status,
        # ISO is deliberately retained in the persisted result, so a
        # duplicate request returns the same public shape as its first call.
        "next_due_at": _iso(after.next_due_at)
        if qualification_status == "eligible"
        else None,
        "source_reason_code": after.source_reason_code,
    }
    session.result_payload = _json_safe(result)
    _append_attempt_receipt(
        session,
        idempotency_key=attempt_key,
        outcome="correct" if is_correct else "give_up" if give_up else "incorrect",
        occurred_at=current_time,
        result=result,
    )
    db.flush()
    return result


def record_review_observation(
    db: Session,
    *,
    user_id: int,
    card_id: int,
    stable_event_key: str,
    reason_code: str,
    occurred_at: datetime | None = None,
) -> ReviewLog:
    """Append non-scheduling observations (early view/browse/feedback) safely."""

    # This is an internal evidence helper, not a public HTTP operation.  Test
    # scope remains available here for isolated scheduler fixtures, while all
    # direct learner-facing ID helpers below require formal|demo.
    card = _owned_card(
        db,
        user_id=user_id,
        card_id=card_id,
        allow_internal_scope=True,
    )
    event_key = _required_key(stable_event_key)
    existing = db.scalar(
        select(ReviewLog).where(ReviewLog.stable_event_key == event_key)
    )
    if existing is not None:
        return existing
    current_time = _utc(occurred_at)
    _eligible, source_reason, source_hash, _item, _point = _card_source_status(db, card=card)
    payload = {
        "stable_event_key": event_key,
        "reason_code": reason_code,
        "reviewed_at": _iso(current_time),
        "source_contract_sha256": source_hash,
        "parameter_set_id": card.parameter_set_id,
    }
    observation = ReviewLog(
        review_card_id=card.id,
        user_id=user_id,
        course_id=card.course_id,
        knowledge_point_id=card.knowledge_point_id,
        data_scope=card.data_scope,
        parameter_set_id=card.parameter_set_id,
        source_question_mapping_id=card.source_question_mapping_id,
        source_contract_sha256=source_hash,
        stable_event_key=event_key,
        reviewed_at=current_time,
        rating=None,
        is_correct=None,
        hint_used=False,
        attempt_count=0,
        qualification_status="observation_only",
        qualification_reason_code=reason_code or source_reason,
        retrievability_at_review=None,
        prior_due_at=None,
        resulting_due_at=None,
        fsrs_log_payload=None,
        input_sha256=_sha256_json(payload),
    )
    db.add(observation)
    db.flush()
    return observation


def get_review_logs(
    db: Session,
    *,
    user_id: int,
    card_id: int,
) -> dict[str, Any]:
    """Return privacy-safe rating/timing history, deliberately without answers."""

    card = _owned_card(db, user_id=user_id, card_id=card_id)
    logs = db.scalars(
        select(ReviewLog)
        .where(ReviewLog.review_card_id == card.id, ReviewLog.user_id == user_id)
        .order_by(ReviewLog.reviewed_at, ReviewLog.stable_event_key)
    ).all()
    return {
        "contract_version": "review.log.v1",
        "card_id": card.id,
        "data_scope": card.data_scope,
        "logs": [
            {
                "log_id": log.id,
                "reviewed_at": log.reviewed_at,
                "rating": log.rating,
                "rating_reason_code": log.qualification_reason_code,
                "qualification_status": log.qualification_status,
                "hint_used": log.hint_used,
                "attempt_count": log.attempt_count,
                "retrievability_at_review": log.retrievability_at_review,
                "prior_due_at": log.prior_due_at,
                "resulting_due_at": log.resulting_due_at,
            }
            for log in logs
        ],
    }


def _snapshot_for_card(
    db: Session,
    *,
    card: ReviewCard,
    now: datetime,
) -> ReviewScheduleSnapshot:
    snapshots = replay_review_projection(
        db,
        user_id=card.user_id,
        course_id=card.course_id,
        data_scope=card.data_scope,
        as_of=now,
    )
    for snapshot in snapshots:
        if snapshot.review_card_id == card.id:
            return snapshot
    raise AppException(code=404, message="review card projection not found")


def _materialize_review_l1_and_memory(
    db: Session,
    *,
    card: ReviewCard,
    review_log: ReviewLog,
    knowledge_point_key: str | None,
) -> None:
    """Bridge a completed review into the consent-gated L1 -> L2 -> L3 chain.

    The local imports intentionally keep the FSRS scheduler independent of the
    optional memory projection at import time.  The L1 event stores just the
    ReviewLog identifier and safe metadata emitted by the Stage 7 helper; no
    raw answer, question, prompt or explanation is copied.  Crucially, this
    does *not* replay the Stage 7 mastery projection: reviews are scheduling
    evidence and must not rewrite mastery state.
    """

    if review_log.qualification_status != "eligible" or review_log.rating is None:
        return
    # ``record_non_assessment_observation`` is append-only/idempotent through
    # its source entity reference.  It creates LearningEvent +
    # LearningEventTruth with observation-only qualification.
    from app.services.mastery_projection_service import record_non_assessment_observation

    truth = record_non_assessment_observation(
        db,
        user_id=card.user_id,
        course_id=card.course_id,
        event_kind="practice",
        source_entity_type="review_log",
        source_entity_id=str(review_log.id),
        data_scope=card.data_scope,
        execution_mode="offline_rule",
        provider_role="none",
        occurred_at=review_log.reviewed_at,
    )
    if not knowledge_point_key:
        return
    # Revision 1500 is intentionally independently migratable.  During the
    # short 1500-only state record the L1 audit link but defer the optional
    # L2/L3 projection until revision 1600 creates its tables.
    # Inspect the session connection, never the Engine: acquiring a separate
    # StaticPool connection in an in-memory test can roll back its active
    # transaction and make a valid membership disappear.
    if not all(
        inspect(db.connection()).has_table(table_name)
        for table_name in _EVIDENCE_MEMORY_TABLES
    ):
        return
    # Memory imports this module's model but not this service.  Keeping the
    # dependency local prevents an import cycle while making consent absence a
    # documented no-op instead of a fallback storage path.
    from app.services.learning_memory_service import (
        materialize_memory_fact_from_truth,
        rebuild_cross_scene_memory,
    )

    materialize_memory_fact_from_truth(
        db,
        user_id=card.user_id,
        course_id=card.course_id,
        data_scope=card.data_scope,
        learning_event_truth_id=truth.id,
        fact_key=f"review_outcome:{knowledge_point_key}",
        value_code=review_log.rating.lower(),
        provenance_type="observed",
        stable_fact_key=f"review-memory:v1:{card.data_scope}:log:{review_log.id}",
        occurred_at=review_log.reviewed_at,
    )
    rebuild_cross_scene_memory(
        db,
        user_id=card.user_id,
        data_scope=card.data_scope,
        as_of=review_log.reviewed_at,
    )


def _append_source_ineligible_observation(
    db: Session,
    *,
    card: ReviewCard,
    session: ReviewSession,
    reason_code: str,
    source_contract_sha256: str,
    occurred_at: datetime,
    attempted: bool,
) -> ReviewLog:
    """Preserve source drift/invalid scoring as a non-scheduling audit row."""

    existing = db.scalar(
        select(ReviewLog).where(ReviewLog.review_session_id == session.id)
    )
    if existing is not None:
        return existing
    stable_event_key = f"review:v1:{card.data_scope}:session:{session.id}:source-invalid"
    payload = {
        "stable_event_key": stable_event_key,
        "reviewed_at": _iso(occurred_at),
        "qualification_status": "observation_only",
        "qualification_reason_code": reason_code,
        "source_contract_sha256": source_contract_sha256,
        "parameter_set_id": card.parameter_set_id,
        "attempt_count": session.attempt_count,
        "hint_used": session.hint_used,
        "attempted": attempted,
    }
    observation = ReviewLog(
        review_card_id=card.id,
        review_session_id=session.id,
        user_id=card.user_id,
        course_id=card.course_id,
        knowledge_point_id=card.knowledge_point_id,
        data_scope=card.data_scope,
        parameter_set_id=card.parameter_set_id,
        source_question_mapping_id=card.source_question_mapping_id,
        source_contract_sha256=source_contract_sha256,
        stable_event_key=stable_event_key,
        reviewed_at=occurred_at,
        rating=None,
        is_correct=None,
        hint_used=session.hint_used,
        attempt_count=session.attempt_count,
        qualification_status="observation_only",
        qualification_reason_code=reason_code,
        retrievability_at_review=None,
        prior_due_at=None,
        resulting_due_at=None,
        fsrs_log_payload=None,
        input_sha256=_sha256_json(payload),
    )
    db.add(observation)
    db.flush()
    return observation


def _session_read(db: Session, session: ReviewSession) -> dict[str, Any]:
    card = _owned_card(db, user_id=session.user_id, card_id=session.review_card_id)
    source_eligible, reason, _source_hash, item, point = _card_source_status(db, card=card)
    if not source_eligible or item is None or point is None:
        _block_card(card, reason)
        raise AppException(code=409, message="review source is no longer eligible")
    return {
        "session_id": session.id,
        "card_id": card.id,
        "data_scope": session.data_scope,
        "status": session.status,
        "opened_at": session.opened_at,
        "expires_at": session.expires_at,
        "attempt_count": session.attempt_count,
        "hint_used": session.hint_used,
        "prompt": {
            "question": item.question,
            "options": tuple(item.options or []),
            "knowledge_point_label": point.label,
            "grading_mode": _grading_mode(item),
        },
    }


def _logs_by_card(
    db: Session,
    *,
    cards: Iterable[ReviewCard],
    as_of: datetime,
) -> dict[int, list[ReviewLog]]:
    card_ids = [card.id for card in cards]
    rows = db.scalars(
        select(ReviewLog)
        .where(
            ReviewLog.review_card_id.in_(card_ids or [-1]),
            ReviewLog.reviewed_at <= as_of,
        )
        .order_by(ReviewLog.review_card_id, ReviewLog.reviewed_at, ReviewLog.stable_event_key)
    ).all()
    by_card: dict[int, list[ReviewLog]] = {card_id: [] for card_id in card_ids}
    for row in rows:
        by_card.setdefault(row.review_card_id, []).append(row)
    return by_card


def _card_source_status(
    db: Session,
    *,
    card: ReviewCard,
) -> tuple[bool, str, str, CourseTestItem | None, KnowledgePoint | None]:
    mapping = db.get(QuestionKnowledgePointMapping, card.source_question_mapping_id)
    item = db.get(CourseTestItem, card.source_course_test_item_id)
    point = db.get(KnowledgePoint, card.knowledge_point_id)
    if mapping is None or item is None or point is None:
        return False, "source_missing", card.source_contract_sha256, item, point
    if (
        mapping.course_id != card.course_id
        or mapping.course_test_item_id != item.id
        or mapping.knowledge_point_id != point.id
        or mapping.data_scope != card.data_scope
        or point.data_scope != card.data_scope
    ):
        return False, "source_scope_mismatch", card.source_contract_sha256, item, point
    eligible, reason, source_hash = _mapping_source_status(
        db, mapping=mapping, item=item, point=point
    )
    if not eligible:
        return False, reason, source_hash, item, point
    if card.source_contract_sha256 != source_hash:
        return False, "source_contract_drift", source_hash, item, point
    return True, "eligible_current", source_hash, item, point


def _mapping_source_status(
    db: Session,
    *,
    mapping: QuestionKnowledgePointMapping,
    item: CourseTestItem,
    point: KnowledgePoint,
) -> tuple[bool, str, str]:
    source_hash = _source_contract_hash(mapping, item, point)
    if item.course_id != mapping.course_id or point.id != mapping.knowledge_point_id:
        return False, "source_scope_mismatch", source_hash
    if point.data_scope != mapping.data_scope:
        return False, "source_scope_mismatch", source_hash
    # A retired knowledge point is no longer an eligible teaching target.
    # Evaluate it before the generic hash-drift branch so callers get a
    # stable, actionable fail-closed reason rather than silently scheduling a
    # card against a superseded curriculum concept.
    if point.status != "active":
        return False, "knowledge_point_retired", source_hash
    grading_mode = _grading_mode(item)
    current_question_hash, current_reference_hash, current_scoring_hash = _item_hashes(item)
    if (
        mapping.question_sha256 != current_question_hash
        or mapping.reference_answer_sha256 != current_reference_hash
        or mapping.scoring_rule_sha256 != current_scoring_hash
        or mapping.grading_mode != grading_mode
    ):
        return False, "source_contract_drift", source_hash
    if grading_mode not in {"automatic_exact", "option_match"} or current_reference_hash is None:
        return False, "grading_not_deterministic", source_hash
    eligible, reason = _mapping_is_currently_eligible(db, mapping)
    if not eligible:
        return False, reason, source_hash
    return True, "eligible_current", source_hash


def _source_contract_hash(
    mapping: QuestionKnowledgePointMapping,
    item: CourseTestItem,
    point: KnowledgePoint,
) -> str:
    question_hash, reference_hash, scoring_hash = _item_hashes(item)
    return _sha256_json(
        {
            "mapping_id": mapping.id,
            "course_id": mapping.course_id,
            "course_test_item_id": mapping.course_test_item_id,
            "knowledge_point_id": mapping.knowledge_point_id,
            "data_scope": mapping.data_scope,
            "mapping_version": mapping.mapping_version,
            "review_status": mapping.review_status,
            "question_sha256": question_hash,
            "reference_answer_sha256": reference_hash,
            "scoring_rule_sha256": scoring_hash,
            "grading_mode": _grading_mode(item),
            "source_lineage_id": mapping.source_lineage_id,
            "formal_gate_refs": mapping.formal_gate_refs,
            # Hints are user-visible source content.  Bind only their
            # irreversible digest: a changed explanation blocks an existing
            # card without placing the explanation itself in an audit hash.
            "explanation_sha256": _sha256(str(item.explanation or "")),
            "knowledge_point": {
                "id": point.id,
                "knowledge_key": point.knowledge_key,
                "version": point.version,
                "data_scope": point.data_scope,
                "status": point.status,
            },
        }
    )


def _item_hashes(item: CourseTestItem) -> tuple[str, str | None, str]:
    return (
        _sha256(str(item.question or "")),
        _sha256(str(item.answer)) if str(item.answer or "").strip() else None,
        _sha256_json(
            {
                "question_type": str(item.question_type or ""),
                "options": item.options if isinstance(item.options, list) else [],
                "score": item.score,
            }
        ),
    )


def _grading_mode(item: CourseTestItem) -> str:
    if not str(item.answer or "").strip():
        return "unverified"
    if str(item.question_type or "").strip() in {"single_choice", "multiple_choice"}:
        return "option_match"
    return "automatic_exact"


def _scheduler(parameter_set: ReviewParameterSet) -> Scheduler:
    """Instantiate py-fsrs with all defaults frozen and fuzzing disabled."""

    return Scheduler(
        parameters=tuple(float(value) for value in parameter_set.weights),
        desired_retention=float(parameter_set.desired_retention),
        learning_steps=tuple(
            timedelta(seconds=int(value)) for value in parameter_set.learning_steps_seconds
        ),
        relearning_steps=tuple(
            timedelta(seconds=int(value)) for value in parameter_set.relearning_steps_seconds
        ),
        maximum_interval=int(parameter_set.maximum_interval_days),
        enable_fuzzing=False,
    )


def _initial_card(card: ReviewCard) -> Card:
    return Card(card_id=card.id, due=_initial_anchor_at(card))


def _initial_anchor_at(card: ReviewCard) -> datetime:
    """Return a stable source-derived first-due anchor, never read time.

    A ReviewCard is materialised lazily, so ordinary row creation time would
    depend on whichever queue read happened first.  At materialisation we
    explicitly persist the max of membership and approved-mapping creation as
    this value; replay uses that persisted anchor verbatim and never consults
    the current clock or mutable source state.
    """

    # ``created_at`` is assigned explicitly at card materialisation to the
    # max(UserCourse.created_at, QuestionKnowledgePointMapping.created_at).
    # Treat that persisted value as the immutable activation anchor instead of
    # re-reading mutable/current source state during replay.  This is what
    # keeps a historical replay stable after membership removal or source
    # drift, while current eligibility is handled separately and fail-closed.
    return _utc(card.created_at)


def _source_activation_anchor(
    mapping: QuestionKnowledgePointMapping,
    membership: UserCourse,
) -> datetime:
    """The card may exist only after both membership and audited mapping exist."""

    return max(_utc(mapping.created_at), _utc(membership.created_at))


def _retrievability(scheduler: Scheduler, card: Card, as_of: datetime) -> float | None:
    if card.last_review is None:
        return None
    return float(scheduler.get_card_retrievability(card, as_of))


def _ensure_again_not_longer(
    reviewed_card: Card,
    *,
    previous_card: Card,
    reviewed_at: datetime,
) -> None:
    """A failed review must not lengthen its preceding scheduled interval."""

    if previous_card.last_review is None or previous_card.due is None:
        return
    original_interval = _utc(previous_card.due) - _utc(previous_card.last_review)
    if original_interval <= timedelta(0):
        return
    new_interval = _utc(reviewed_card.due) - reviewed_at
    if new_interval > original_interval:
        reviewed_card.due = reviewed_at + original_interval


def _queue_state(*, snapshot: ReviewScheduleSnapshot, as_of: datetime) -> str:
    if snapshot.source_qualification_status != "eligible":
        return "blocked"
    due_at = _utc(snapshot.next_due_at)
    if as_of < due_at:
        return "upcoming"
    if as_of <= due_at + _DUE_WINDOW:
        return "due"
    return "overdue"


def _rating_for_terminal_attempt(
    *,
    is_correct: bool,
    give_up: bool,
    attempt_count: int,
    hint_used: bool,
    easy: bool,
) -> tuple[str, str]:
    if give_up or not is_correct:
        return "Again", "terminal_incorrect_or_give_up"
    if hint_used or attempt_count > 1:
        return "Hard", "correct_with_hint_or_retry"
    if easy:
        return "Easy", "first_correct_without_hint_easy_selected"
    return "Good", "first_correct_without_hint"


def _is_correct_answer(item: CourseTestItem, submitted_answer: str) -> bool:
    expected = str(item.answer or "").strip()
    if _normalize_answer(submitted_answer) == _normalize_answer(expected):
        return True
    if not isinstance(item.options, list):
        return False
    for option in item.options:
        if not isinstance(option, dict):
            continue
        label = str(option.get("label") or "").strip()
        text = str(option.get("text") or option.get("value") or "").strip()
        if _normalize_answer(label) == _normalize_answer(expected):
            return _normalize_answer(text) == _normalize_answer(submitted_answer)
    return False


def _append_attempt_receipt(
    session: ReviewSession,
    *,
    idempotency_key: str,
    outcome: str,
    occurred_at: datetime,
    result: dict[str, Any],
) -> None:
    receipts = list(session.attempt_receipts or [])
    receipts.append(
        {
            "idempotency_key": idempotency_key,
            "outcome": outcome,
            "occurred_at": _iso(occurred_at),
            "result": _json_safe(result),
        }
    )
    session.attempt_receipts = receipts


def _owned_card(
    db: Session,
    *,
    user_id: int,
    card_id: int,
    allow_internal_scope: bool = False,
) -> ReviewCard:
    card = db.scalar(
        select(ReviewCard).where(ReviewCard.id == card_id, ReviewCard.user_id == user_id)
    )
    if card is None:
        raise AppException(code=404, message="review card not found")
    _ensure_course_owned(db, user_id=user_id, course_id=card.course_id)
    if not allow_internal_scope:
        _require_public_record_scope(card.data_scope, record_kind="card")
    return card


def _owned_session(db: Session, *, user_id: int, session_id: int) -> ReviewSession:
    session = db.scalar(
        select(ReviewSession).where(
            ReviewSession.id == session_id, ReviewSession.user_id == user_id
        )
    )
    if session is None:
        raise AppException(code=404, message="review session not found")
    _ensure_course_owned(db, user_id=user_id, course_id=session.course_id)
    _require_public_record_scope(session.data_scope, record_kind="session")
    return session


def _ensure_course_owned(db: Session, *, user_id: int, course_id: int) -> None:
    membership = db.scalar(
        select(UserCourse.id).where(
            UserCourse.user_id == user_id, UserCourse.course_id == course_id
        )
    )
    if membership is None:
        raise AppException(code=404, message="review course not found")


def _mark_expired(session: ReviewSession, *, now: datetime) -> None:
    if session.status == "open" and now > _utc(session.expires_at):
        session.status = "expired"
        session.completed_at = now
        session.completion_reason_code = "session_expired"


def _require_open_session(session: ReviewSession, *, now: datetime) -> None:
    _mark_expired(session, now=now)
    if session.status != "open":
        raise AppException(code=409, message=f"review session is {session.status}")
    if session.attempt_count >= 2:
        raise AppException(code=409, message="review session retry limit reached")


def _block_card(card: ReviewCard, reason: str) -> None:
    card.status = "blocked"
    card.blocked_reason_code = reason


def _parameter_set_payload(parameter_set: ReviewParameterSet) -> dict[str, Any]:
    return {
        "id": parameter_set.id,
        "parameter_key": parameter_set.parameter_key,
        "algorithm_version": parameter_set.algorithm_version,
        "py_fsrs_version": parameter_set.py_fsrs_version,
        "weights": list(parameter_set.weights),
        "desired_retention": parameter_set.desired_retention,
        "learning_steps_seconds": list(parameter_set.learning_steps_seconds),
        "relearning_steps_seconds": list(parameter_set.relearning_steps_seconds),
        "maximum_interval_days": parameter_set.maximum_interval_days,
        "enable_fuzzing": parameter_set.enable_fuzzing,
        "timezone_name": parameter_set.timezone_name,
        "optimization_status": parameter_set.optimization_status,
        "input_sha256": parameter_set.input_sha256,
    }


def _parameter_set_read(parameter_set: ReviewParameterSet) -> dict[str, Any]:
    return {
        "parameter_key": parameter_set.parameter_key,
        "algorithm_version": parameter_set.algorithm_version,
        "desired_retention": parameter_set.desired_retention,
        "learning_steps_seconds": tuple(parameter_set.learning_steps_seconds),
        "relearning_steps_seconds": tuple(parameter_set.relearning_steps_seconds),
        "enable_fuzzing": parameter_set.enable_fuzzing,
        "timezone_name": parameter_set.timezone_name,
        "optimization_status": parameter_set.optimization_status,
    }


def _log_input_payload(log: ReviewLog) -> dict[str, Any]:
    return {
        "id": log.id,
        "stable_event_key": log.stable_event_key,
        "reviewed_at": _iso(_utc(log.reviewed_at)),
        "rating": log.rating,
        "qualification_status": log.qualification_status,
        "qualification_reason_code": log.qualification_reason_code,
        "source_contract_sha256": log.source_contract_sha256,
        "input_sha256": log.input_sha256,
    }


def _state_name(state: State) -> str:
    return state.name


def _required_key(value: str) -> str:
    normalized = str(value or "").strip()
    if not normalized:
        raise AppException(code=400, message="idempotency key is required")
    if len(normalized) > 160:
        raise AppException(code=400, message="idempotency key is too long")
    return normalized


def _require_scope(data_scope: str) -> None:
    if data_scope not in ALL_REVIEW_SCOPES:
        raise AppException(code=400, message="invalid review data scope")


def _require_public_record_scope(data_scope: str, *, record_kind: str) -> None:
    """Hide internal test-scope rows from ID-addressed learner operations."""

    if data_scope not in PUBLIC_REVIEW_SCOPES:
        # Treat internal rows as absent rather than exposing their existence or
        # accepting an identifier from a caller that cannot name that scope in
        # the public API contract.
        raise AppException(code=404, message=f"review {record_kind} not found")


def _utc(value: datetime | None) -> datetime:
    if value is None:
        return datetime.now(timezone.utc)
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _iso(value: datetime) -> str:
    return _utc(value).isoformat()


def _normalize_answer(value: str) -> str:
    return value.strip().lower()


def _sha256(value: str) -> str:
    return sha256(value.encode("utf-8")).hexdigest()


def _sha256_json(value: Any) -> str:
    return _sha256(
        json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)
    )


def _json_safe(value: Any) -> Any:
    """Convert values retained in JSON columns without preserving raw input."""

    if isinstance(value, datetime):
        return _iso(value)
    if isinstance(value, dict):
        return {str(key): _json_safe(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_json_safe(item) for item in value]
    return value
