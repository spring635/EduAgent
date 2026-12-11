from __future__ import annotations

from pathlib import Path

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool

from app.core.config import Settings
from app.db.base import Base
from app.models.content_release import ContentRelease, ContentReleasePointer
from app.models.course import Course
from app.models.generation import AgentLog, GenerationTask, LearningGoal
from app.models.knowledge import CanonicalChunk, IndexVersion, KnowledgeDocument
from app.models.profile import LearnerProfile
from app.models.user import UserAccount
from app.services.knowledge_runtime_service import database_knowledge_authority
from scripts import provision_competition_rag_demo as provision


def _count(db: Session, model: type[object]) -> int:
    return int(db.scalar(select(func.count()).select_from(model)) or 0)


def test_fixture_password_reader_accepts_windows_utf8_bom(tmp_path: Path) -> None:
    path = tmp_path / "fixture-password.txt"
    path.write_bytes(b"\xef\xbb\xbfcompetition-fixture-password\r\n")

    assert (
        provision._read_fixture_password_file(path)
        == "competition-fixture-password"
    )


@pytest.fixture()
def session_factory():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    try:
        yield lambda: Session(engine, future=True)
    finally:
        Base.metadata.drop_all(engine)
        engine.dispose()


def test_provision_creates_one_demo_release_and_only_three_synthetic_profile_goals(
    session_factory,
) -> None:
    with session_factory() as db:
        first = provision.provision_competition_rag_demo(
            db,
            fixture_password="unit-test-only-password",
        )
        db.commit()

        assert first["knowledge_base_id"] == "eduagent-competition-rag-demo"
        assert first["data_scope"] == "demo"
        assert first["index_key"] == "competition-keyword-v1"
        assert first["release"]["is_active"] is True
        assert len(first["synthetic_profiles"]) == 3
        assert _count(db, KnowledgeDocument) == 4
        assert _count(db, CanonicalChunk) > 0
        assert _count(db, IndexVersion) == 1
        assert _count(db, ContentRelease) == 1
        assert _count(db, ContentReleasePointer) == 1
        assert _count(db, LearnerProfile) == 3
        assert _count(db, LearningGoal) == 3
        assert _count(db, GenerationTask) == 0
        assert _count(db, AgentLog) == 0
        assert _count(db, Course) == 0

        profiles = list(db.scalars(select(LearnerProfile).order_by(LearnerProfile.id)))
        assert {profile.profile_source for profile in profiles} == {"seed"}
        assert all(
            (profile.learning_preference or {}).get("_profile_meta", {}).get(
                "competition_synthetic_fixture"
            )
            is True
            for profile in profiles
        )

        authority = database_knowledge_authority(
            db,
            knowledge_base_id=first["knowledge_base_id"],
            data_scope=first["data_scope"],
            index_key=first["index_key"],
            bootstrap_if_missing=False,
            detect_source_drift=False,
        )
        result = authority.search(query="FastAPI RAG 引用")
        assert result.knowledge_insufficient is False
        assert result.retrieved_chunks


def test_provision_is_idempotent_and_refuses_tampered_runtime_source(
    session_factory,
    tmp_path: Path,
) -> None:
    with session_factory() as db:
        first = provision.provision_competition_rag_demo(
            db,
            fixture_password="unit-test-only-password",
        )
        db.commit()
        second = provision.provision_competition_rag_demo(
            db,
            fixture_password="unit-test-only-password",
        )
        db.commit()

        assert second["index_version_id"] == first["index_version_id"]
        assert second["release"]["id"] == first["release"]["id"]
        assert _count(db, UserAccount) == 4
        assert _count(db, LearnerProfile) == 3
        assert _count(db, LearningGoal) == 3
        assert _count(db, ContentRelease) == 1

    tampered_root = tmp_path / "tampered-kb"
    provision.copy_runtime_knowledge_base(tampered_root)
    guide = tampered_root / "01-rag-foundations-and-citations.md"
    guide.write_text(guide.read_text(encoding="utf-8") + "\n篡改\n", encoding="utf-8")
    with pytest.raises(provision.CompetitionProvisionError, match="runtime_source_hash_mismatch"):
        provision.validate_runtime_knowledge_base(tampered_root)


def test_provisioned_competition_authority_requires_its_runtime_source_root(
    session_factory,
    monkeypatch,
) -> None:
    """Drift checking must validate the demo mirror, never the legacy KB root."""

    settings = Settings(
        knowledge_base_id=provision.COMPETITION_KNOWLEDGE_BASE_ID,
        knowledge_data_scope=provision.COMPETITION_DATA_SCOPE,
        knowledge_index_key=provision.COMPETITION_INDEX_KEY,
    )
    with session_factory() as db:
        provision.provision_competition_rag_demo(
            db,
            fixture_password="unit-test-only-password",
        )
        db.commit()

        monkeypatch.setenv(
            "KNOWLEDGE_BASE_PATH",
            str(provision.RUNTIME_KNOWLEDGE_ROOT),
        )
        verified_authority = database_knowledge_authority(
            db,
            bootstrap_if_missing=False,
            detect_source_drift=True,
            settings=settings,
        )
        verified_result = verified_authority.search(query="FastAPI RAG 引用")
        assert verified_result.knowledge_insufficient is False
        assert verified_result.retrieved_chunks

        monkeypatch.setenv(
            "KNOWLEDGE_BASE_PATH",
            str(provision.RUNTIME_KNOWLEDGE_ROOT.parent),
        )
        legacy_root_authority = database_knowledge_authority(
            db,
            bootstrap_if_missing=False,
            detect_source_drift=True,
            settings=settings,
        )
        mismatched_root_result = legacy_root_authority.search(
            query="FastAPI RAG 引用"
        )
        assert mismatched_root_result.knowledge_insufficient is True
        assert mismatched_root_result.insufficiency_reasons


def test_provision_rejects_a_fixture_username_collision_without_partial_kb_state(
    session_factory,
) -> None:
    with session_factory() as db:
        db.add(
            UserAccount(
                username="competition_beginner_student_v1",
                password_hash="not-a-fixture-owner",
                role="user",
                status="active",
            )
        )
        db.commit()

        with pytest.raises(
            provision.CompetitionProvisionError,
            match="synthetic_fixture_profile_conflict",
        ):
            provision.provision_competition_rag_demo(
                db,
                fixture_password="unit-test-only-password",
            )

        assert _count(db, KnowledgeDocument) == 0
        assert _count(db, CanonicalChunk) == 0
        assert _count(db, IndexVersion) == 0
        assert _count(db, ContentRelease) == 0
