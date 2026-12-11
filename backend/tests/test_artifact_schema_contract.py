"""Schema contract: code-writable enum values must exist in the MIGRATED schema.

Regression for the 2026-09-04 read-aloud outage: ``ARTIFACT_PROVIDERS`` gained
``"mimo"`` in the models, but a database still at revision 20260827_0900 kept
the old CHECK constraint, so every read-aloud insert failed with
``CHECK constraint failed: ck_export_artifact_provider`` — and the failure
record (same provider) was rejected too, leaving zero ledger rows and a bare
503.  Unit tests never saw it because ``Base.metadata.create_all`` builds from
models, not from migrations.

These tests upgrade a fresh SQLite database through the real alembic chain and
assert the migrated schema accepts what the code writes.
"""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from collections.abc import Generator
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker

_BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(_BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(_BACKEND_ROOT))


def _run_alembic_ok(db_path: Path, *args: str) -> str:
    env = dict(os.environ, DATABASE_URL=f"sqlite:///{db_path.as_posix()}")
    result = subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=_BACKEND_ROOT,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )
    assert result.returncode == 0, (
        f"alembic {' '.join(args)} failed:\n{result.stdout}\n{result.stderr}"
    )
    return result.stdout + result.stderr


@pytest.fixture()
def migrated_db(tmp_path: Path) -> Path:
    db_path = tmp_path / "migrated.db"
    _run_alembic_ok(db_path, "upgrade", "head")
    return db_path


def test_artifact_provider_enum_matches_migrated_constraint(migrated_db: Path):
    from app.models.export_artifact import ARTIFACT_PROVIDERS

    with sqlite3.connect(migrated_db) as conn:
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name='export_artifact'"
        ).fetchone()
    assert row and row[0], "export_artifact table missing from migrated schema"
    table_sql = str(row[0])

    for provider in ARTIFACT_PROVIDERS:
        with sqlite3.connect(migrated_db) as conn:
            conn.execute("PRAGMA foreign_keys=OFF")
            try:
                conn.execute(
                    "INSERT INTO export_artifact "
                    "(artifact_uuid, artifact_kind, course_id, provider, status, "
                    "contract_version) VALUES (?, 'audio', NULL, ?, 'generated', 'probe')",
                    (f"probe-provider-{provider}", provider),
                )
            except sqlite3.IntegrityError as exc:
                pytest.fail(
                    f"ARTIFACT_PROVIDERS contains {provider!r} but the migrated "
                    f"schema rejects it ({exc}); extend the "
                    f"ck_export_artifact_provider constraint in a migration. "
                    f"Table SQL: {table_sql}"
                )


def test_read_aloud_happy_path_on_migrated_schema(
    migrated_db: Path, monkeypatch, tmp_path: Path
):
    """Read-aloud (course-less, provider=mimo) must work on the alembic schema."""

    engine = create_engine(
        f"sqlite:///{migrated_db.as_posix()}",
        connect_args={"check_same_thread": False},
        future=True,
    )
    TestingSession = sessionmaker(
        autocommit=False, autoflush=False, bind=engine, class_=Session, future=True
    )

    from app.core.config import get_settings

    monkeypatch.setenv("SECRET_KEY", "test-secret-key-for-schema-contract-32b")
    monkeypatch.setenv("LLM_PROVIDER", "none")
    monkeypatch.setenv("TTS_ENABLED", "true")
    monkeypatch.setenv("TTS_PROVIDER", "mimo")
    monkeypatch.setenv("MIMO_TTS_API_KEY", "sk-test-mimo-key")
    get_settings.cache_clear()
    from app.services import artifact_storage_service

    monkeypatch.setattr(
        artifact_storage_service, "ARTIFACT_STORAGE_ROOT", tmp_path / "artifacts"
    )

    from app.core.security import create_access_token, hash_password
    from app.db.session import get_db
    from app.main import app
    from app.models.user import UserAccount

    def override_get_db() -> Generator[Session, None, None]:
        with TestingSession() as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db
    try:
        with TestingSession() as db:
            user = UserAccount(
                username="schema-contract-user",
                password_hash=hash_password("123456"),
                role="user",
                status="active",
            )
            db.add(user)
            db.commit()
            user_id = user.id
        token = create_access_token(subject=user_id, role="user")

        client = TestClient(app)
        grant = client.post(
            "/api/v1/tts/consent",
            json={"granted": True},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert grant.status_code == 200

        from app.api.v1 import tts as tts_api
        from app.models.export_artifact import ExportArtifact

        monkeypatch.setattr(
            tts_api, "synthesize_mimo_speech", lambda text, **_: b"ID3mimo-bytes"
        )
        audio = client.post(
            "/api/v1/tts/read-aloud",
            json={"text": "迁移 schema 上的朗读验证。", "context": "learning-report"},
            headers={"Authorization": f"Bearer {token}"},
        )
        assert audio.status_code == 200, audio.text
        assert audio.json()["data"][0]["provider"] == "mimo"

        with TestingSession() as db:
            row = db.query(ExportArtifact).filter_by(owner_user_id=user_id).one()
            assert row.provider == "mimo"
            assert row.course_id is None
            assert row.status == "generated"
    finally:
        app.dependency_overrides.pop(get_db, None)
        engine.dispose()
        get_settings.cache_clear()
