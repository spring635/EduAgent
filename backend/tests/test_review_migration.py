from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import subprocess
import sys

from datetime import datetime, timezone
from hashlib import sha256
import json

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session, sessionmaker


REVIEW_TABLES = {
    "review_parameter_set",
    "review_card",
    "review_session",
    "review_log",
    "review_projection_run",
    "review_schedule_snapshot",
}
REVIEW_TRIGGERS = {
    "trg_review_parameter_set_no_update",
    "trg_review_parameter_set_no_delete",
    "trg_review_log_no_update",
    "trg_review_log_no_delete",
    "trg_review_projection_run_no_update",
    "trg_review_projection_run_no_delete",
    "trg_review_schedule_snapshot_no_update",
    "trg_review_schedule_snapshot_no_delete",
    "trg_review_card_identity_no_update",
    "trg_review_session_identity_no_update",
    "trg_review_card_scope_guard",
    "trg_review_session_scope_guard",
    "trg_review_log_scope_guard",
    "trg_review_projection_run_scope_guard",
    "trg_review_schedule_snapshot_scope_guard",
}


def _alembic(backend: Path, database: Path, *arguments: str) -> None:
    environment = dict(os.environ)
    environment["DATABASE_URL"] = f"sqlite:///{database.as_posix()}"
    environment["LLM_PROVIDER"] = "none"
    completed = subprocess.run(
        [
            sys.executable,
            "-I",
            "-m",
            "alembic",
            "-c",
            str(backend / "alembic.ini"),
            *arguments,
        ],
        cwd=backend,
        env=environment,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=90,
    )
    assert completed.returncode == 0, completed.stderr


def test_review_migration_roundtrip_and_append_only_guards(tmp_path: Path):
    backend = Path(__file__).resolve().parents[1]
    database = tmp_path / "stage8-review.sqlite3"

    _alembic(backend, database, "upgrade", "20260802_1400")
    _alembic(backend, database, "upgrade", "20260803_1500")
    connection = sqlite3.connect(database)
    try:
        tables = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'table'")
        }
        triggers = {
            row[0]
            for row in connection.execute("SELECT name FROM sqlite_master WHERE type = 'trigger'")
        }
        assert REVIEW_TABLES <= tables
        assert REVIEW_TRIGGERS <= triggers
        connection.execute(
            "INSERT INTO review_parameter_set "
            "(parameter_key, algorithm_version, py_fsrs_version, weights, desired_retention, "
            "learning_steps_seconds, relearning_steps_seconds, maximum_interval_days, "
            "enable_fuzzing, timezone_name, optimization_status, input_sha256) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                "migration-default",
                "fsrs-6/py-fsrs-6.3.1",
                "6.3.1",
                "[]",
                0.9,
                "[]",
                "[]",
                36500,
                0,
                "UTC",
                "default_unoptimized",
                "a" * 64,
            ),
        )
        connection.commit()
        try:
            connection.execute(
                "UPDATE review_parameter_set SET desired_retention = ? WHERE parameter_key = ?",
                (0.8, "migration-default"),
            )
        except sqlite3.IntegrityError as exc:
            assert "immutable" in str(exc)
            connection.rollback()
        else:  # pragma: no cover - documents the required migration guard
            raise AssertionError("parameter set update unexpectedly succeeded")
    finally:
        connection.close()

    # 1500 may be removed and re-applied cleanly on top of the Stage 7 head.
    _alembic(backend, database, "downgrade", "20260802_1400")
    _alembic(backend, database, "upgrade", "20260803_1500")
    connection = sqlite3.connect(database)
    try:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "20260803_1500",
        )
    finally:
        connection.close()


def test_review_runtime_respects_applied_sqlite_scope_and_immutability_triggers(
    tmp_path: Path,
):
    """Run one real schedule through head (1500 + subsequent migrations), not metadata-only tables.

    NOTE (stage 11A): upgraded from 20260803_1500 to head because the
    ReviewLog model now queries execution_mode/provider_role columns added by
    20260804_1900; the 1500-created triggers are preserved under head.
    """

    backend = Path(__file__).resolve().parents[1]
    database = tmp_path / "stage8-review-runtime.sqlite3"
    _alembic(backend, database, "upgrade", "head")

    # Imports occur after Alembic so no create_all path can mask migration bugs.
    from app.models.course import Course, CourseTestItem, UserCourse
    from app.models.mastery import KnowledgePoint, QuestionKnowledgePointMapping
    from app.models.review import ReviewCard
    from app.models.user import UserAccount
    from app.services.review_scheduler_service import (
        create_or_resume_review_session,
        get_review_queue,
        submit_review_attempt,
    )

    engine = create_engine(f"sqlite:///{database.as_posix()}", future=True)
    SessionLocal = sessionmaker(bind=engine, class_=Session, future=True)
    now = datetime(2026, 8, 3, 9, 0, tzinfo=timezone.utc)
    card_id: int
    session_id: int
    with SessionLocal() as db:
        user = UserAccount(username="review-migrated", password_hash="hash", role="user")
        db.add(user)
        db.flush()
        course = Course(user_id=user.id, title="Review migration", domain="rag", status="published")
        db.add(course)
        db.flush()
        membership = UserCourse(user_id=user.id, course_id=course.id, status="learning")
        db.add(membership)
        item = CourseTestItem(
            course_id=course.id,
            question_type="single_choice",
            question="迁移后的 RAG 题目",
            options=[{"label": "A", "text": "正确"}],
            answer="正确",
            explanation="安全解释",
            score=1,
        )
        point = KnowledgePoint(
            namespace="rag",
            knowledge_key="migration_review",
            label="Migration review",
            data_scope="demo",
            version=1,
            status="active",
        )
        db.add_all([item, point])
        db.flush()
        question_hash = _hash(item.question)
        answer_hash = _hash(item.answer or "")
        scoring_hash = _hash_json(
            {"question_type": item.question_type, "options": item.options, "score": item.score}
        )
        db.add(
            QuestionKnowledgePointMapping(
                course_id=course.id,
                course_test_item_id=item.id,
                knowledge_point_id=point.id,
                data_scope="demo",
                mapping_version=1,
                weight=1,
                question_sha256=question_hash,
                reference_answer_sha256=answer_hash,
                scoring_rule_sha256=scoring_hash,
                grading_mode="option_match",
                review_status="approved",
            )
        )
        db.flush()
        mapping = db.scalar(
            select(QuestionKnowledgePointMapping).where(
                QuestionKnowledgePointMapping.course_id == course.id
            )
        )
        assert mapping is not None
        membership.created_at = now
        mapping.created_at = now
        db.flush()
        queue = get_review_queue(
            db, user_id=user.id, course_id=course.id, data_scope="demo", as_of=now
        )
        card_id = queue["items"][0]["card_id"]
        card = db.get(ReviewCard, card_id)
        assert card is not None
        assert card.created_at.replace(tzinfo=timezone.utc) == now
        session = create_or_resume_review_session(
            db,
            user_id=user.id,
            card_id=card.id,
            idempotency_key="migrated-review-session",
            now=now,
        )
        session_id = session["session_id"]
        result = submit_review_attempt(
            db,
            user_id=user.id,
            session_id=session["session_id"],
            answer="正确",
            give_up=False,
            easy=False,
            idempotency_key="migrated-review-attempt",
            now=now,
        )
        db.commit()
        assert result["rating"] == "Good"

    # Raw SQL bypasses SQLAlchemy's model events, so verify the migration's
    # SQLite guard independently.  Status/reason remain the intentional
    # mutable state, while a source binding rewrite must be rejected.
    connection = sqlite3.connect(database)
    try:
        try:
            connection.execute(
                "UPDATE review_card SET source_question_mapping_id = ? WHERE id = ?",
                (999999, card_id),
            )
        except sqlite3.IntegrityError as exc:
            assert "source identity is immutable" in str(exc)
            connection.rollback()
        else:  # pragma: no cover - documents the required trigger contract
            raise AssertionError("review card source rewrite unexpectedly succeeded")
        connection.execute(
            "UPDATE review_card SET status = ?, blocked_reason_code = ? WHERE id = ?",
            ("blocked", "source_contract_drift", card_id),
        )
        connection.commit()
        assert connection.execute(
            "SELECT status, blocked_reason_code FROM review_card WHERE id = ?",
            (card_id,),
        ).fetchone() == ("blocked", "source_contract_drift")
        try:
            connection.execute(
                "UPDATE review_session SET expires_at = ? WHERE id = ?",
                ("2099-01-01 00:00:00", session_id),
            )
        except sqlite3.IntegrityError as exc:
            assert "session identity is immutable" in str(exc)
            connection.rollback()
        else:  # pragma: no cover - documents the required trigger contract
            raise AssertionError("review session time-window rewrite unexpectedly succeeded")
        connection.execute(
            "UPDATE review_session SET status = ?, attempt_count = ?, hint_used = ? WHERE id = ?",
            ("abandoned", 2, 1, session_id),
        )
        connection.commit()
        assert connection.execute(
            "SELECT status, attempt_count, hint_used FROM review_session WHERE id = ?",
            (session_id,),
        ).fetchone() == ("abandoned", 2, 1)
    finally:
        connection.close()


def _hash(value: str) -> str:
    return sha256(value.encode("utf-8")).hexdigest()


def _hash_json(value: object) -> str:
    return _hash(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")))
