"""Compatibility contract for the conflicted 20260805_1100 revision.

The released Stage 12B database recorded ``20260805_1100`` after creating
``content_release``.  The later Stage 14 branch reused that revision id for
``export_artifact``.  Revision 1105 is the reconciliation boundary: it must
accept either physical interpretation without replacing existing data.
"""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest


BACKEND = Path(__file__).resolve().parents[1]
REVISION_1000 = "20260805_1000"
REVISION_1100 = "20260805_1100"
REVISION_1105 = "20260805_1105"


def _run_alembic(db_path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = dict(
        os.environ,
        DATABASE_URL=f"sqlite:///{db_path.as_posix()}",
        LLM_PROVIDER="none",
        TUTOR_PROVIDER="none",
        EDUAGENT_SKIP_DOTENV="true",
    )
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
        check=False,
    )


def _run_alembic_ok(db_path: Path, *args: str) -> str:
    result = _run_alembic(db_path, *args)
    assert result.returncode == 0, (
        f"alembic {' '.join(args)} failed:\n{result.stdout}\n{result.stderr}"
    )
    return result.stdout + result.stderr


def _tables(db_path: Path) -> set[str]:
    with sqlite3.connect(db_path) as conn:
        return {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }


def _version(db_path: Path) -> str:
    with sqlite3.connect(db_path) as conn:
        return conn.execute("SELECT version_num FROM alembic_version").fetchone()[0]


def _prepare_revision_1100(db_path: Path) -> None:
    """Create the shared 1000 base, then emulate the released revision receipt."""
    _run_alembic_ok(db_path, "upgrade", REVISION_1000)
    with sqlite3.connect(db_path) as conn:
        conn.execute("UPDATE alembic_version SET version_num = ?", (REVISION_1100,))
        conn.commit()


def _create_content_release(conn: sqlite3.Connection) -> None:
    """Physical schema emitted by the released Stage 12B 1100 migration."""
    conn.executescript(
        """
        CREATE TABLE content_release (
            id INTEGER NOT NULL,
            contract_version VARCHAR(64) NOT NULL,
            release_key VARCHAR(160) NOT NULL,
            knowledge_base_id VARCHAR(128) NOT NULL,
            knowledge_base_version VARCHAR(255) NOT NULL,
            index_version_id INTEGER,
            data_scope VARCHAR(16) NOT NULL,
            status VARCHAR(16) NOT NULL,
            published_by INTEGER,
            published_at DATETIME NOT NULL,
            revoked_by INTEGER,
            revoked_at DATETIME,
            revoke_reason_code VARCHAR(128),
            execution_mode VARCHAR(32) NOT NULL,
            provider_role VARCHAR(32) NOT NULL,
            formal_gate_refs JSON,
            note TEXT,
            PRIMARY KEY (id),
            FOREIGN KEY(index_version_id) REFERENCES index_version (id),
            FOREIGN KEY(published_by) REFERENCES user_account (id),
            FOREIGN KEY(revoked_by) REFERENCES user_account (id),
            CONSTRAINT uq_content_release_key UNIQUE (release_key),
            CONSTRAINT ck_content_release_status CHECK (status IN ('published', 'revoked')),
            CONSTRAINT ck_content_release_scope CHECK (data_scope IN ('test', 'demo', 'formal')),
            CONSTRAINT ck_content_release_key CHECK (length(trim(release_key)) BETWEEN 1 AND 160),
            CONSTRAINT ck_content_release_kb CHECK (length(trim(knowledge_base_id)) BETWEEN 1 AND 128),
            CONSTRAINT ck_content_release_revoke_state CHECK (
                (status = 'published' AND revoked_at IS NULL)
                OR (status = 'revoked' AND revoked_at IS NOT NULL)
            )
        );
        CREATE INDEX ix_content_release_kb_scope_status
            ON content_release (knowledge_base_id, data_scope, status);
        CREATE INDEX ix_content_release_index_version_id
            ON content_release (index_version_id);
        """
    )


def _create_export_artifact(conn: sqlite3.Connection) -> None:
    """Physical schema emitted by the superseded Stage 14 1100 migration."""
    conn.executescript(
        """
        CREATE TABLE export_artifact (
            id INTEGER NOT NULL,
            contract_version VARCHAR(64) NOT NULL,
            artifact_uuid VARCHAR(64) NOT NULL,
            artifact_kind VARCHAR(32) NOT NULL,
            course_id INTEGER NOT NULL,
            content_revision_hash VARCHAR(64),
            file_path VARCHAR(512),
            checksum_sha256 VARCHAR(64),
            provider VARCHAR(32) NOT NULL,
            status VARCHAR(16) NOT NULL,
            meta_json JSON,
            created_at DATETIME DEFAULT (CURRENT_TIMESTAMP) NOT NULL,
            expires_at DATETIME,
            PRIMARY KEY (id),
            UNIQUE (artifact_uuid),
            FOREIGN KEY(course_id) REFERENCES course (id) ON DELETE RESTRICT,
            CONSTRAINT ck_export_artifact_kind CHECK (
                artifact_kind IN ('pptx', 'offline_html', 'audio', 'graph_index', 'research_note')
            ),
            CONSTRAINT ck_export_artifact_status CHECK (
                status IN ('generated', 'failed', 'deleted')
            ),
            CONSTRAINT ck_export_artifact_provider CHECK (
                provider IN ('offline_rule', 'mock', 'seed', 'fallback', 'local_tts', 'local_llm', 'human_authored', 'none')
            )
        );
        CREATE INDEX ix_export_artifact_course_kind
            ON export_artifact (course_id, artifact_kind);
        CREATE INDEX ix_export_artifact_course_id
            ON export_artifact (course_id);
        CREATE INDEX ix_export_artifact_created
            ON export_artifact (created_at);
        """
    )


def _seed_content_release(conn: sqlite3.Connection, release_key: str) -> None:
    conn.execute(
        """
        INSERT INTO content_release (
            contract_version, release_key, knowledge_base_id, knowledge_base_version,
            index_version_id, data_scope, status, published_by, published_at,
            revoked_by, revoked_at, revoke_reason_code, execution_mode,
            provider_role, formal_gate_refs, note
        ) VALUES (?, ?, ?, ?, NULL, ?, ?, NULL, ?, NULL, NULL, NULL, ?, ?, NULL, ?)
        """,
        (
            "content.release.v1",
            release_key,
            "kb-rag",
            "v1",
            "demo",
            "published",
            "2026-08-05 10:00:00",
            "human_authored",
            "none",
            "legacy sentinel",
        ),
    )


def _seed_export_artifact(conn: sqlite3.Connection, artifact_uuid: str) -> None:
    conn.execute(
        """
        INSERT INTO export_artifact (
            contract_version, artifact_uuid, artifact_kind, course_id,
            content_revision_hash, file_path, checksum_sha256, provider,
            status, meta_json, expires_at
        ) VALUES (?, ?, ?, ?, NULL, NULL, NULL, ?, ?, NULL, NULL)
        """,
        (
            "export.artifact.v1",
            artifact_uuid,
            "pptx",
            1,
            "offline_rule",
            "generated",
        ),
    )


def test_canonical_1100_creates_content_release_before_compat_export(tmp_path: Path) -> None:
    db = tmp_path / "canonical-1100.db"

    _run_alembic_ok(db, "upgrade", REVISION_1100)

    assert _version(db) == REVISION_1100
    assert "content_release" in _tables(db)
    assert "export_artifact" not in _tables(db)


def test_legacy_content_release_at_1100_is_reconciled_without_data_loss(tmp_path: Path) -> None:
    db = tmp_path / "legacy-content-release.db"
    _prepare_revision_1100(db)
    with sqlite3.connect(db) as conn:
        _create_content_release(conn)
        _seed_content_release(conn, "legacy-release")
        conn.commit()

    _run_alembic_ok(db, "upgrade", REVISION_1105)

    assert _version(db) == REVISION_1105
    assert {"content_release", "export_artifact"} <= _tables(db)
    with sqlite3.connect(db) as conn:
        assert conn.execute(
            "SELECT note FROM content_release WHERE release_key='legacy-release'"
        ).fetchone() == ("legacy sentinel",)


def test_export_only_1100_is_reconciled_without_data_loss(tmp_path: Path) -> None:
    db = tmp_path / "export-only.db"
    _prepare_revision_1100(db)
    with sqlite3.connect(db) as conn:
        _create_export_artifact(conn)
        _seed_export_artifact(conn, "wrong-1100-export")
        conn.commit()

    _run_alembic_ok(db, "upgrade", REVISION_1105)

    assert {"content_release", "export_artifact"} <= _tables(db)
    with sqlite3.connect(db) as conn:
        assert conn.execute(
            "SELECT artifact_uuid FROM export_artifact WHERE artifact_uuid='wrong-1100-export'"
        ).fetchone() == ("wrong-1100-export",)


def test_both_1100_physical_tables_are_preserved(tmp_path: Path) -> None:
    db = tmp_path / "both.db"
    _prepare_revision_1100(db)
    with sqlite3.connect(db) as conn:
        _create_content_release(conn)
        _create_export_artifact(conn)
        _seed_content_release(conn, "both-release")
        _seed_export_artifact(conn, "both-export")
        conn.commit()

    _run_alembic_ok(db, "upgrade", REVISION_1105)

    with sqlite3.connect(db) as conn:
        assert conn.execute("SELECT count(*) FROM content_release").fetchone() == (1,)
        assert conn.execute("SELECT count(*) FROM export_artifact").fetchone() == (1,)


def test_missing_1100_physical_tables_are_both_created(tmp_path: Path) -> None:
    db = tmp_path / "neither.db"
    _prepare_revision_1100(db)

    _run_alembic_ok(db, "upgrade", REVISION_1105)

    assert {"content_release", "export_artifact"} <= _tables(db)


def test_malformed_content_release_fails_closed_before_creating_export(tmp_path: Path) -> None:
    db = tmp_path / "malformed-content.db"
    _prepare_revision_1100(db)
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE content_release (id INTEGER PRIMARY KEY)")
        conn.commit()

    result = _run_alembic(db, "upgrade", REVISION_1105)

    assert result.returncode != 0
    assert "incompatible existing content_release table" in (
        result.stdout + result.stderr
    ).lower()
    assert "export_artifact" not in _tables(db)


def test_malformed_export_artifact_fails_closed_before_creating_content(tmp_path: Path) -> None:
    db = tmp_path / "malformed-export.db"
    _prepare_revision_1100(db)
    with sqlite3.connect(db) as conn:
        conn.execute("CREATE TABLE export_artifact (id INTEGER PRIMARY KEY)")
        conn.commit()

    result = _run_alembic(db, "upgrade", REVISION_1105)

    assert result.returncode != 0
    assert "incompatible existing export_artifact table" in (
        result.stdout + result.stderr
    ).lower()
    assert "content_release" not in _tables(db)


def test_downgrade_to_canonical_1100_keeps_content_release_and_reupgrade_restores_export(
    tmp_path: Path,
) -> None:
    db = tmp_path / "canonical-roundtrip.db"
    _run_alembic_ok(db, "upgrade", REVISION_1105)
    with sqlite3.connect(db) as conn:
        _seed_content_release(conn, "roundtrip-release")
        conn.commit()

    _run_alembic_ok(db, "downgrade", REVISION_1100)

    assert _version(db) == REVISION_1100
    assert "content_release" in _tables(db)
    assert "export_artifact" not in _tables(db)
    with sqlite3.connect(db) as conn:
        assert conn.execute(
            "SELECT release_key FROM content_release WHERE release_key='roundtrip-release'"
        ).fetchone() == ("roundtrip-release",)

    _run_alembic_ok(db, "upgrade", REVISION_1105)
    assert "export_artifact" in _tables(db)
    with sqlite3.connect(db) as conn:
        assert conn.execute(
            "SELECT release_key FROM content_release WHERE release_key='roundtrip-release'"
        ).fetchone() == ("roundtrip-release",)


@pytest.mark.parametrize("target", ["head", REVISION_1105])
def test_legacy_content_release_database_can_reach_required_target(
    tmp_path: Path, target: str
) -> None:
    """The actual released shape must reach both the local reconciliation and head."""
    db = tmp_path / f"legacy-to-{target.replace('-', '_')}.db"
    _prepare_revision_1100(db)
    with sqlite3.connect(db) as conn:
        _create_content_release(conn)
        _seed_content_release(conn, "head-roundtrip-release")
        conn.commit()

    _run_alembic_ok(db, "upgrade", target)

    assert {"content_release", "export_artifact"} <= _tables(db)
    with sqlite3.connect(db) as conn:
        assert conn.execute(
            "SELECT release_key FROM content_release WHERE release_key='head-roundtrip-release'"
        ).fetchone() == ("head-roundtrip-release",)
