from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import subprocess
import sys
from datetime import datetime, timezone
from decimal import Decimal

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

from app.models.course import Course, UserCourse
from app.models.mastery import LearningEventTruth
from app.models.task7 import LearningEvent
from app.models.user import UserAccount
from app.services.learning_service import (
    get_learning_report,
    get_next_recommendation,
    update_course_progress,
)
from app.services.mastery_projection_service import append_mastery_void


STAGE7_TABLES = {
    "knowledge_point",
    "knowledge_point_prerequisite",
    "course_knowledge_point_mapping",
    "question_knowledge_point_mapping",
    "learning_event_truth",
    "learning_event_truth_mapping",
    "mastery_projection_run",
    "mastery_snapshot",
    "mastery_snapshot_evidence",
}
STAGE7_TRIGGERS = {
    "trg_learning_event_truth_no_update",
    "trg_learning_event_truth_no_delete",
    "trg_learning_event_truth_mapping_no_update",
    "trg_learning_event_truth_mapping_no_delete",
    "trg_mastery_projection_run_no_update",
    "trg_mastery_projection_run_no_delete",
    "trg_mastery_snapshot_no_update",
    "trg_mastery_snapshot_no_delete",
    "trg_mastery_snapshot_evidence_no_update",
    "trg_mastery_snapshot_evidence_no_delete",
    "trg_course_knowledge_point_mapping_scope_guard",
    "trg_question_knowledge_point_mapping_scope_guard",
    "trg_learning_event_truth_scope_guard",
    "trg_learning_event_truth_mapping_scope_guard",
    "trg_mastery_snapshot_scope_guard",
    "trg_mastery_snapshot_evidence_scope_guard",
}


def _run_alembic(backend: Path, database: Path, *arguments: str) -> None:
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
        timeout=90,
    )
    assert completed.returncode == 0, completed.stderr


def test_stage7_migration_roundtrip_preserves_legacy_rows_and_immutability(
    tmp_path: Path,
):
    backend = Path(__file__).resolve().parents[1]
    database = tmp_path / "stage7-mastery.sqlite3"
    _run_alembic(backend, database, "upgrade", "20260731_1300")

    connection = sqlite3.connect(database)
    try:
        connection.execute("PRAGMA foreign_keys=ON")
        user_id = connection.execute(
            "INSERT INTO user_account (username, password_hash) VALUES (?, ?)",
            ("stage7-legacy-user", "not-a-real-password-hash"),
        ).lastrowid
        course_id = connection.execute(
            "INSERT INTO course (user_id, title, domain, status) VALUES (?, ?, ?, ?)",
            (user_id, "Stage 7 legacy course", "RAG", "published"),
        ).lastrowid
        connection.execute(
            "INSERT INTO user_course (user_id, course_id, status) VALUES (?, ?, ?)",
            (user_id, course_id, "learning"),
        )
        item_id = connection.execute(
            "INSERT INTO course_test_item "
            "(course_id, question_type, question, answer, knowledge_tags, score) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (course_id, "single_choice", "legacy question", "A", '["rag_overview"]', 1),
        ).lastrowid
        submission_id = connection.execute(
            "INSERT INTO test_submission (user_id, course_id, answers) VALUES (?, ?, ?)",
            (user_id, course_id, "{}"),
        ).lastrowid
        event_id = connection.execute(
            "INSERT INTO learning_event "
            "(user_id, course_id, event_type, contract_version, evidence_payload, "
            "event_payload, source, execution_mode, fallback_used, idempotency_key) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                user_id,
                course_id,
                "legacy_observation",
                "learning.event.v1",
                "{}",
                "{}",
                "legacy",
                "human_authored",
                0,
                "stage7-legacy-event",
            ),
        ).lastrowid
        connection.commit()
    finally:
        connection.close()


    _run_alembic(backend, database, "upgrade", "20260802_1400")
    connection = sqlite3.connect(database)
    try:
        connection.execute("PRAGMA foreign_keys=ON")
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "20260802_1400",
        )
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        triggers = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'trigger'"
            )
        }
        assert STAGE7_TABLES <= tables
        assert STAGE7_TRIGGERS <= triggers
        assert connection.execute(
            "SELECT count(*) FROM user_account WHERE id = ?", (user_id,)
        ).fetchone() == (1,)
        assert connection.execute(
            "SELECT count(*) FROM test_submission WHERE id = ?", (submission_id,)
        ).fetchone() == (1,)

        point_id = connection.execute(
            "INSERT INTO knowledge_point "
            "(namespace, knowledge_key, label, data_scope, version, status) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            ("rag", "rag_overview", "RAG overview", "demo", 1, "active"),
        ).lastrowid
        connection.commit()
        with pytest.raises(sqlite3.IntegrityError, match="course mastery mapping scope mismatch"):
            connection.execute(
                "INSERT INTO course_knowledge_point_mapping "
                "(course_id, knowledge_point_id, data_scope, mapping_version, mapping_role, review_status) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (course_id, point_id, "formal", 1, "core", "approved"),
            )
        connection.rollback()
        course_mapping_id = connection.execute(
            "INSERT INTO course_knowledge_point_mapping "
            "(course_id, knowledge_point_id, data_scope, mapping_version, mapping_role, review_status) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (course_id, point_id, "demo", 1, "core", "approved"),
        ).lastrowid
        question_mapping_id = connection.execute(
            "INSERT INTO question_knowledge_point_mapping "
            "(course_id, course_test_item_id, knowledge_point_id, data_scope, mapping_version, "
            "weight, question_sha256, scoring_rule_sha256, grading_mode, review_status) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                course_id,
                item_id,
                point_id,
                "demo",
                1,
                1,
                "a" * 64,
                "b" * 64,
                "option_match",
                "approved",
            ),
        ).lastrowid
        truth_event_id = connection.execute(
            "INSERT INTO learning_event "
            "(user_id, course_id, event_type, contract_version, evidence_payload, "
            "event_payload, source, execution_mode, fallback_used, idempotency_key) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                user_id,
                course_id,
                "mastery_assessment",
                "mastery.learning-event.v1",
                "{}",
                "{}",
                "mastery_projection",
                "human_authored",
                0,
                "stage7-truth-event",
            ),
        ).lastrowid
        truth_id = connection.execute(
            "INSERT INTO learning_event_truth "
            "(learning_event_id, user_id, course_id, data_scope, execution_mode, provider_role, "
            "event_kind, occurred_at, stable_event_key, source_submission_id, course_test_item_id, "
            "question_sha256, reference_answer_sha256, scoring_rule_sha256, grading_mode, is_correct, "
            "qualification_status, eligibility_reason_code) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                truth_event_id,
                user_id,
                course_id,
                "demo",
                "human_authored",
                "none",
                "assessment",
                "stage7-truth",
                submission_id,
                item_id,
                "a" * 64,
                "c" * 64,
                "b" * 64,
                "option_match",
                1,
                "eligible",
                "eligible_demo_or_test_evidence",
            ),
        ).lastrowid
        truth_mapping_id = connection.execute(
            "INSERT INTO learning_event_truth_mapping "
            "(learning_event_truth_id, question_mapping_id) VALUES (?, ?)",
            (truth_id, question_mapping_id),
        ).lastrowid
        run_id = connection.execute(
            "INSERT INTO mastery_projection_run "
            "(run_key, user_id, course_id, data_scope, algorithm_version, input_sha256, status, completed_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP)",
            (
                "stage7-run",
                user_id,
                course_id,
                "demo",
                "mastery.rules.v1",
                "d" * 64,
                "completed",
            ),
        ).lastrowid
        snapshot_id = connection.execute(
            "INSERT INTO mastery_snapshot "
            "(projection_run_id, user_id, course_id, knowledge_point_id, data_scope, status, "
            "evidence_level, eligible_observation_count, distinct_question_count, "
            "distinct_submission_count, explanation) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (
                run_id,
                user_id,
                course_id,
                point_id,
                "demo",
                "learning",
                "insufficient",
                1,
                1,
                1,
                "test snapshot",
            ),
        ).lastrowid
        evidence_id = connection.execute(
            "INSERT INTO mastery_snapshot_evidence "
            "(mastery_snapshot_id, learning_event_truth_id, question_mapping_id, evidence_role) "
            "VALUES (?, ?, ?, ?)",
            (snapshot_id, truth_id, question_mapping_id, "assessment"),
        ).lastrowid
        connection.commit()

        for table_name, row_id in (
            ("learning_event_truth", truth_id),
            ("learning_event_truth_mapping", truth_mapping_id),
            ("mastery_projection_run", run_id),
            ("mastery_snapshot", snapshot_id),
            ("mastery_snapshot_evidence", evidence_id),
        ):
            with pytest.raises(sqlite3.IntegrityError, match="immutable"):
                connection.execute(f"UPDATE {table_name} SET id = id WHERE id = ?", (row_id,))
            connection.rollback()
            with pytest.raises(sqlite3.IntegrityError, match="immutable"):
                connection.execute(f"DELETE FROM {table_name} WHERE id = ?", (row_id,))
            connection.rollback()
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute("PRAGMA quick_check").fetchone() == ("ok",)
        assert course_mapping_id > 0
    finally:
        connection.close()

    _run_alembic(backend, database, "downgrade", "20260731_1300")
    connection = sqlite3.connect(database)
    try:
        remaining_tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        remaining_triggers = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'trigger'"
            )
        }
        assert not STAGE7_TABLES.intersection(remaining_tables)
        assert not STAGE7_TRIGGERS.intersection(remaining_triggers)
        assert connection.execute(
            "SELECT count(*) FROM user_account WHERE id = ?", (user_id,)
        ).fetchone() == (1,)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute("PRAGMA quick_check").fetchone() == ("ok",)
    finally:
        connection.close()

    _run_alembic(backend, database, "upgrade", "20260802_1400")
    connection = sqlite3.connect(database)
    try:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "20260802_1400",
        )
        assert STAGE7_TABLES <= {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()


def test_mastery_void_skips_memory_lifecycle_before_1600(tmp_path: Path) -> None:
    """The Stage 7 void path must remain runnable at the 1400 schema head."""

    backend = Path(__file__).resolve().parents[1]
    database = tmp_path / "stage7-void-without-memory.sqlite3"
    _run_alembic(backend, database, "upgrade", "20260802_1400")
    engine = create_engine(f"sqlite:///{database.as_posix()}", future=True)
    SessionLocal = sessionmaker(bind=engine, class_=Session, future=True)
    try:
        with SessionLocal() as db:
            user = UserAccount(
                username="stage7-void-without-memory",
                password_hash="hash",
                role="user",
                status="active",
            )
            db.add(user)
            db.flush()
            course = Course(
                user_id=user.id,
                title="Stage 7 void without memory",
                domain="rag",
                status="published",
                review_status="approved",
            )
            db.add(course)
            db.flush()
            db.add(UserCourse(user_id=user.id, course_id=course.id, status="learning"))
            event = LearningEvent(
                user_id=user.id,
                course_id=course.id,
                event_type="assessment",
                contract_version="mastery.learning-event.v1",
                source_entity_type="test_submission",
                source_entity_id="stage7-void-source",
                reason="safe test evidence",
                evidence_payload={},
                event_payload={},
                source="seed",
                execution_mode="seed",
                fallback_used=False,
                idempotency_key="stage7-void-source-event",
            )
            db.add(event)
            db.flush()
            target = LearningEventTruth(
                learning_event_id=event.id,
                user_id=user.id,
                course_id=course.id,
                data_scope="demo",
                execution_mode="seed",
                provider_role="none",
                event_kind="assessment",
                occurred_at=datetime.now(timezone.utc),
                stable_event_key="stage7-void-source-truth",
                qualification_status="eligible",
                eligibility_reason_code="demo_seed_eligible",
                is_correct=False,
            )
            db.add(target)
            db.flush()

            void_truth = append_mastery_void(
                db,
                user_id=user.id,
                course_id=course.id,
                target_truth_id=target.id,
                stable_event_key="stage7-void-without-memory",
            )
            assert void_truth.supersedes_truth_id == target.id
            db.commit()
    finally:
        engine.dispose()

    connection = sqlite3.connect(database)
    try:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "20260802_1400",
        )
        assert connection.execute(
            "SELECT count(*) FROM learning_event_truth WHERE event_kind = 'void'"
        ).fetchone() == (1,)
        assert connection.execute(
            "SELECT count(*) FROM sqlite_master WHERE type = 'table' AND name = 'memory_fact'"
        ).fetchone() == (0,)
    finally:
        connection.close()


@pytest.mark.parametrize("revision", ("20260802_1400", "20260803_1500"))
def test_normal_learning_actions_skip_optional_stage8_tables_before_1600(
    tmp_path: Path,
    revision: str,
) -> None:
    """Stage 7/1500 learning actions cannot require Stage 8B tables."""

    backend = Path(__file__).resolve().parents[1]
    database = tmp_path / f"learning-without-memory-{revision}.sqlite3"
    _run_alembic(backend, database, "upgrade", revision)
    engine = create_engine(f"sqlite:///{database.as_posix()}", future=True)
    SessionLocal = sessionmaker(bind=engine, class_=Session, future=True)
    try:
        with SessionLocal() as db:
            user = UserAccount(
                username=f"learning-without-memory-{revision}",
                password_hash="hash",
                role="user",
                status="active",
            )
            db.add(user)
            db.flush()
            course = Course(
                user_id=user.id,
                title="Learning without evidence memory",
                domain="rag",
                status="published",
                review_status="approved",
            )
            db.add(course)
            db.flush()
            db.add(UserCourse(user_id=user.id, course_id=course.id, status="learning"))
            db.commit()

            update_course_progress(
                db,
                user_id=user.id,
                course_id=course.id,
                progress=Decimal("20.00"),
                current_slide_no=2,
                status="learning",
            )
            report = get_learning_report(db, user_id=user.id)
            recommendation = get_next_recommendation(db, user_id=user.id)
            assert report["review_memory_summary"]["review"]["catalog_status"] == "not_materialized"
            assert report["review_memory_summary"]["memory"]["active_fact_count"] == 0
            assert isinstance(recommendation, dict)
    finally:
        engine.dispose()

    connection = sqlite3.connect(database)
    try:
        assert connection.execute(
            "SELECT count(*) FROM learning_record"
        ).fetchone() == (1,)
        assert connection.execute(
            "SELECT count(*) FROM sqlite_master WHERE type = 'table' AND name = 'memory_fact'"
        ).fetchone() == (0,)
    finally:
        connection.close()
