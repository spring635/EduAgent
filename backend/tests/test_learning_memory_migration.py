from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import subprocess
import sys

import pytest


MEMORY_TABLES = {
    "memory_consent_event",
    "memory_fact",
    "memory_fact_evidence",
    "memory_fact_tombstone",
    "memory_fact_conflict",
    "memory_projection_run",
}
MEMORY_TRIGGERS = {
    "trg_memory_consent_event_no_update",
    "trg_memory_consent_event_no_delete",
    "trg_memory_fact_no_update",
    "trg_memory_fact_no_delete",
    "trg_memory_fact_evidence_no_update",
    "trg_memory_fact_evidence_no_delete",
    "trg_memory_fact_tombstone_no_update",
    "trg_memory_fact_tombstone_no_delete",
    "trg_memory_fact_conflict_no_update",
    "trg_memory_fact_conflict_no_delete",
    "trg_memory_projection_run_no_update",
    "trg_memory_projection_run_no_delete",
    "trg_memory_fact_scope_guard",
    "trg_memory_fact_evidence_scope_guard",
    "trg_memory_tombstone_scope_guard",
    "trg_memory_conflict_scope_guard",
    "trg_memory_projection_scope_guard",
}


def _alembic(backend: Path, database: Path, *arguments: str) -> None:
    environment = dict(os.environ)
    environment.update(
        {
            "DATABASE_URL": f"sqlite:///{database.as_posix()}",
            "LLM_PROVIDER": "none",
            "TUTOR_PROVIDER": "none",
            "EMBEDDING_PROVIDER": "none",
            "VOICE_PROVIDER": "mock",
        }
    )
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


def test_memory_migration_full_linear_roundtrip_and_sqlite_guards(tmp_path: Path):
    """Exercise the required 1400→1500→1600→1500→1400→1600 path."""

    backend = Path(__file__).resolve().parents[1]
    database = tmp_path / "stage8-memory.sqlite3"
    _alembic(backend, database, "upgrade", "20260802_1400")

    connection = sqlite3.connect(database)
    try:
        connection.execute("PRAGMA foreign_keys=ON")
        user_id = connection.execute(
            "INSERT INTO user_account (username, password_hash) VALUES (?, ?)",
            ("memory-migration-user", "hash"),
        ).lastrowid
        course_id = connection.execute(
            "INSERT INTO course (user_id, title, domain, status) VALUES (?, ?, ?, ?)",
            (user_id, "Memory migration", "rag", "published"),
        ).lastrowid
        connection.execute(
            "INSERT INTO user_course (user_id, course_id, status) VALUES (?, ?, ?)",
            (user_id, course_id, "learning"),
        )
        connection.commit()
    finally:
        connection.close()

    _alembic(backend, database, "upgrade", "20260803_1500")
    _alembic(backend, database, "upgrade", "20260803_1600")
    connection = sqlite3.connect(database)
    try:
        connection.execute("PRAGMA foreign_keys=ON")
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "20260803_1600",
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
        assert MEMORY_TABLES <= tables
        assert MEMORY_TRIGGERS <= triggers

        consent_id = connection.execute(
            "INSERT INTO memory_consent_event "
            "(user_id, data_scope, purpose, decision, stable_event_key, occurred_at) "
            "VALUES (?, ?, ?, ?, ?, CURRENT_TIMESTAMP)",
            (
                user_id,
                "demo",
                "scene_learning_memory",
                "granted",
                "migration-consent",
            ),
        ).lastrowid
        fact_id = connection.execute(
            "INSERT INTO memory_fact "
            "(stable_fact_key, user_id, course_id, data_scope, layer, scene_kind, "
            "fact_key, value_code, provenance_type, consent_event_id, input_sha256, "
            "observed_at, expires_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, "
            "datetime(CURRENT_TIMESTAMP, '+180 days'))",
            (
                "migration-l2-fact",
                user_id,
                course_id,
                "demo",
                "L2",
                "assessment",
                "review_readiness",
                "needs_reinforcement",
                "observed",
                consent_id,
                "a" * 64,
            ),
        ).lastrowid
        connection.commit()

        with pytest.raises(sqlite3.IntegrityError, match="append-only"):
            connection.execute(
                "UPDATE memory_fact SET value_code = ? WHERE id = ?",
                ("other", fact_id),
            )
        connection.rollback()
        with pytest.raises(sqlite3.IntegrityError, match="memory fact scope mismatch"):
            connection.execute(
                "INSERT INTO memory_fact "
                "(stable_fact_key, user_id, course_id, data_scope, layer, scene_kind, "
                "fact_key, value_code, provenance_type, consent_event_id, input_sha256, "
                "observed_at, expires_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, CURRENT_TIMESTAMP, "
                "datetime(CURRENT_TIMESTAMP, '+180 days'))",
                (
                    "migration-bad-scope",
                    user_id,
                    course_id,
                    "formal",
                    "L2",
                    "assessment",
                    "review_readiness",
                    "needs_reinforcement",
                    "observed",
                    consent_id,
                    "b" * 64,
                ),
            )
        connection.rollback()
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
        assert connection.execute("PRAGMA quick_check").fetchone() == ("ok",)
    finally:
        connection.close()

    _alembic(backend, database, "downgrade", "20260803_1500")
    _alembic(backend, database, "downgrade", "20260802_1400")
    _alembic(backend, database, "upgrade", "20260803_1600")
    connection = sqlite3.connect(database)
    try:
        assert connection.execute("SELECT version_num FROM alembic_version").fetchone() == (
            "20260803_1600",
        )
        assert MEMORY_TABLES <= {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        assert connection.execute(
            "SELECT count(*) FROM user_account WHERE id = ?", (user_id,)
        ).fetchone() == (1,)
        assert connection.execute(
            "SELECT count(*) FROM course WHERE id = ?", (course_id,)
        ).fetchone() == (1,)
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        connection.close()
