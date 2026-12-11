"""Formal knowledge lifecycle regression tests.

The formal scope is allowed to stage human-authored documents and a local
keyword index, but it cannot become release/binding authority until the
server verifies a sealed knowledge-release receipt.  These tests deliberately
use a local verifier double; they never create an external Provider call.
"""

from __future__ import annotations

from app.services.canonical_hash_service import canonical_sha256
from sqlalchemy import create_engine
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.models.course import Course
from app.models.user import UserAccount
from app.services import content_release_service
from app.services.content_release_service import publish_release
from app.services.course_knowledge_binding_service import bind_course_knowledge
from app.services.knowledge_lifecycle_service import KnowledgeLifecycleService
from app.services.knowledge_parsers import SourceSnapshot
from app.db.base import Base
from app.core.exceptions import AppException


def _db() -> tuple[Session, object]:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, class_=Session, future=True)(), engine


def _formal_receipt() -> dict[str, object]:
    return {
        "artifact_id": "gate-artifact-knowledge-release-001",
        "artifact_hash": "a" * 64,
        "session_id": "formal-accept-test-001",
        "candidate_sha": "b" * 40,
        "run_id": "formal-run-001",
        "subject_sha256": "c" * 64,
    }


def _server_issued_formal_receipt(
    db: Session,
    *,
    knowledge_base_id: str,
    knowledge_base_version: str,
    index_version_id: int,
) -> dict[str, object]:
    """Create a ledger record exactly as the controlled runner would."""

    from app.services.formal_evidence_service import (
        record_formal_acceptance_run,
        record_formal_gate_artifact,
    )

    candidate_sha = "b" * 40
    session_id = "formal-knowledge-release-001"
    run_id = "formal-knowledge-release-run-001"
    run = record_formal_acceptance_run(
        db,
        run_id=run_id,
        run_kind="knowledge_release",
        candidate_sha=candidate_sha,
        candidate_branch="codex/formal-delivery-preprod",
        session_id=session_id,
        runner_sha256="1" * 64,
        contract_sha256="2" * 64,
        config_sha256="3" * 64,
        report_sha256="4" * 64,
        budget_limit_cny_micros=0,
        actual_cost_cny_micros=0,
        logical_dispatches=0,
        physical_dispatches=0,
        execution_mode="human_authored",
        provider_role="none",
        status="SEALED_PASS",
    )
    artifact = record_formal_gate_artifact(
        db,
        formal_acceptance_run_id=run.id,
        gate="knowledge_release",
        course_id=None,
        block_id=None,
        block_revision_hash=None,
        artifact_hash="5" * 64,
        session_id=session_id,
        subject_type="knowledge_release",
        subject_identity={
            "knowledge_base_id": knowledge_base_id,
            "knowledge_base_version": knowledge_base_version,
            "index_version_id": index_version_id,
            "course_id": None,
        },
        execution_mode="human_authored",
        provider_role="none",
    )
    identity = {
        "knowledge_base_id": knowledge_base_id,
        "knowledge_base_version": knowledge_base_version,
        "index_version_id": index_version_id,
        "course_id": None,
    }
    return {
        "artifact_id": artifact.id,
        "artifact_hash": artifact.artifact_hash,
        "session_id": session_id,
        "candidate_sha": candidate_sha,
        "run_id": run_id,
        "subject_sha256": canonical_sha256(identity),
    }


def _prepared_formal_kb(db: Session) -> tuple[UserAccount, Course, int]:
    admin = UserAccount(username="formal-kb-admin", password_hash="x", role="admin", status="active")
    owner = UserAccount(username="formal-kb-owner", password_hash="x", role="user", status="active")
    db.add_all((admin, owner))
    db.flush()
    course = Course(user_id=owner.id, title="Formal RAG", domain="RAG", status="draft")
    db.add(course)
    db.flush()

    lifecycle = KnowledgeLifecycleService(db)
    lifecycle.register_snapshot(
        knowledge_base_id="formal-rag-kb",
        knowledge_base_version="v1",
        snapshot=SourceSnapshot(
            source_path="reviewed-rag.md",
            content=b"# RAG\n\nRetrieve verified canonical chunks before generation.",
            media_type="text/markdown",
            source_version="reviewed-v1",
        ),
        data_scope="formal",
        execution_mode="human_authored",
        provider_role="parser",
        formal_gate_refs=None,
    )
    built = lifecycle.build_index(
        "formal-rag-kb",
        data_scope="formal",
        execution_mode="offline_rule",
        provider_role="none",
        formal_gate_refs=None,
        build_request_key="formal-kb-test",
    )
    assert built.index_version_id is not None
    validation = lifecycle.validate_index(built.index_version_id)
    assert validation.status == "validated"
    lifecycle.activate_index(
        knowledge_base_id="formal-rag-kb",
        index_version_id=built.index_version_id,
        expected_revision=0,
        data_scope="formal",
    )
    db.flush()
    return admin, course, built.index_version_id


def test_formal_release_requires_server_verified_knowledge_receipt() -> None:
    db, engine = _db()
    try:
        admin, _course, index_id = _prepared_formal_kb(db)
        try:
            publish_release(
                db,
                actor_user_id=admin.id,
                knowledge_base_id="formal-rag-kb",
                knowledge_base_version="v1",
                index_version_id=index_id,
                data_scope="formal",
                expected_revision=0,
                execution_mode="human_authored",
                provider_role="none",
                formal_gate_refs=None,
            )
        except AppException as exc:
            assert (exc.error or {}).get("error_code") == "formal_knowledge_release_receipt_required"
        else:  # pragma: no cover - red assertion for the former bypass
            raise AssertionError("formal release must not be publishable without a receipt")
    finally:
        db.close()
        Base.metadata.drop_all(engine)


def test_formal_release_and_binding_recheck_the_persisted_receipt(monkeypatch) -> None:
    db, engine = _db()
    try:
        admin, course, index_id = _prepared_formal_kb(db)
        receipt = _formal_receipt()
        calls: list[dict[str, object]] = []

        def verify(_db: Session, **kwargs):
            calls.append(dict(kwargs))
            assert kwargs["receipt"] == receipt
            assert kwargs["knowledge_base_id"] == "formal-rag-kb"
            assert kwargs["knowledge_base_version"] == "v1"
            assert kwargs["index_version_id"] == index_id
            return {"verified": True, "artifact_id": receipt["artifact_id"]}

        monkeypatch.setattr(
            content_release_service,
            "assert_formal_knowledge_release_authority",
            verify,
        )
        release = publish_release(
            db,
            actor_user_id=admin.id,
            knowledge_base_id="formal-rag-kb",
            knowledge_base_version="v1",
            index_version_id=index_id,
            data_scope="formal",
            expected_revision=0,
            execution_mode="human_authored",
            provider_role="none",
            formal_gate_refs=receipt,
        )
        assert release["data_scope"] == "formal"
        assert release["formal_gate_refs"] == receipt

        # The binding service must derive authority from the persisted release,
        # not accept any client-controlled truth fields.
        from app.services import course_knowledge_binding_service

        monkeypatch.setattr(
            course_knowledge_binding_service,
            "assert_formal_knowledge_release_authority",
            verify,
        )
        bound = bind_course_knowledge(
            db,
            actor_user_id=admin.id,
            course_id=course.id,
            knowledge_base_id="formal-rag-kb",
            knowledge_base_version="v1",
            index_version_id=index_id,
            data_scope="formal",
            expected_revision=0,
        )
        assert bound.binding.data_scope == "formal"
        assert bound.binding.status == "active"
        assert len(calls) >= 2
    finally:
        db.close()
        Base.metadata.drop_all(engine)


def test_client_json_cannot_forge_a_formal_knowledge_release_receipt(monkeypatch) -> None:
    db, engine = _db()
    try:
        admin, _course, index_id = _prepared_formal_kb(db)
        monkeypatch.setenv("EDUAGENT_BUILD_SHA", "b" * 40)
        forged = {
            "artifact_id": 999,
            "artifact_hash": "5" * 64,
            "session_id": "formal-knowledge-release-001",
            "candidate_sha": "b" * 40,
            "run_id": "formal-knowledge-release-run-001",
            "subject_sha256": "6" * 64,
        }
        try:
            publish_release(
                db,
                actor_user_id=admin.id,
                knowledge_base_id="formal-rag-kb",
                knowledge_base_version="v1",
                index_version_id=index_id,
                data_scope="formal",
                expected_revision=0,
                execution_mode="human_authored",
                provider_role="none",
                formal_gate_refs=forged,
            )
        except AppException as exc:
            assert (exc.error or {}).get("error_code") == "formal_knowledge_release_receipt_invalid"
        else:  # pragma: no cover - regression guard for a client-JSON bypass
            raise AssertionError("an unrecorded receipt must never publish a formal release")
    finally:
        db.close()
        Base.metadata.drop_all(engine)


def test_server_issued_receipt_allows_release_then_binding(monkeypatch) -> None:
    db, engine = _db()
    try:
        admin, course, index_id = _prepared_formal_kb(db)
        monkeypatch.setenv("EDUAGENT_BUILD_SHA", "b" * 40)
        receipt = _server_issued_formal_receipt(
            db,
            knowledge_base_id="formal-rag-kb",
            knowledge_base_version="v1",
            index_version_id=index_id,
        )
        release = publish_release(
            db,
            actor_user_id=admin.id,
            knowledge_base_id="formal-rag-kb",
            knowledge_base_version="v1",
            index_version_id=index_id,
            data_scope="formal",
            expected_revision=0,
            execution_mode="human_authored",
            provider_role="none",
            formal_gate_refs=receipt,
        )
        binding = bind_course_knowledge(
            db,
            actor_user_id=admin.id,
            course_id=course.id,
            knowledge_base_id="formal-rag-kb",
            knowledge_base_version="v1",
            index_version_id=index_id,
            data_scope="formal",
            expected_revision=0,
        )
        assert release["data_scope"] == "formal"
        assert binding.binding.status == "active"
    finally:
        db.close()
        Base.metadata.drop_all(engine)
