"""Offline regression tests for server-only formal target preparation.

The preparation phase has no Provider dispatch.  It creates the three draft
course shells from the one active, sealed formal release; only after that can
the evidence service atomically bind the three task identities to a fresh
Provider reservation.
"""

from __future__ import annotations

import inspect

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models as _models  # noqa: F401 - register every FK target
from app.db.base import Base
from app.models.course import Course
from app.models.generation import GenerationTask, LearningGoal
from app.models.profile import LearnerProfile
from app.models.user import UserAccount
from app.services.canonical_hash_service import canonical_sha256
from app.services.content_release_service import publish_release
from app.services.course_knowledge_binding_service import (
    resolve_active_course_knowledge_binding,
)
from app.services.formal_evidence_service import (
    bind_formal_session_task_bundle,
    derive_formal_preflight_authority_hashes,
    record_formal_acceptance_run,
    record_formal_gate_artifact,
    record_formal_preflight_authorization,
    reserve_formal_provider_session,
)
from app.services.knowledge_lifecycle_service import KnowledgeLifecycleService
from app.services.knowledge_parsers import SourceSnapshot


CANDIDATE_SHA = "a" * 40
TICKET_SECRET = "formal-target-preparation-ticket-secret-32bytes"


def _db() -> tuple[Session, object]:
    engine = create_engine(
        "sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, class_=Session, future=True)(), engine


def _create_current_formal_release(db: Session) -> None:
    admin = UserAccount(
        username="formal-target-admin", password_hash="x", role="admin", status="active"
    )
    db.add(admin)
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
        build_request_key="formal-target-preparation-index",
    )
    assert built.index_version_id is not None
    assert lifecycle.validate_index(built.index_version_id).status == "validated"
    lifecycle.activate_index(
        knowledge_base_id="formal-rag-kb",
        index_version_id=built.index_version_id,
        expected_revision=0,
        data_scope="formal",
    )
    run = record_formal_acceptance_run(
        db,
        run_id="formal-target-release-run-001",
        run_kind="knowledge_release",
        candidate_sha=CANDIDATE_SHA,
        candidate_branch="codex/formal-delivery-preprod",
        session_id="formal-target-release-session-001",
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
    identity = {
        "knowledge_base_id": "formal-rag-kb",
        "knowledge_base_version": "v1",
        "index_version_id": built.index_version_id,
        "course_id": None,
    }
    artifact = record_formal_gate_artifact(
        db,
        formal_acceptance_run_id=run.id,
        gate="knowledge_release",
        course_id=None,
        block_id=None,
        block_revision_hash=None,
        artifact_hash="5" * 64,
        session_id=run.session_id,
        subject_type="knowledge_release",
        subject_identity=identity,
        execution_mode="human_authored",
        provider_role="none",
    )
    receipt = {
        "artifact_id": artifact.id,
        "artifact_hash": artifact.artifact_hash,
        "session_id": run.session_id,
        "candidate_sha": CANDIDATE_SHA,
        "run_id": run.run_id,
        "subject_sha256": canonical_sha256(identity),
    }
    publish_release(
        db,
        actor_user_id=admin.id,
        knowledge_base_id="formal-rag-kb",
        knowledge_base_version="v1",
        index_version_id=built.index_version_id,
        data_scope="formal",
        expected_revision=0,
        execution_mode="human_authored",
        provider_role="none",
        formal_gate_refs=receipt,
    )


def _create_formal_task(db: Session, *, username: str, persona: str) -> GenerationTask:
    user = UserAccount(username=username, password_hash="x", role="user", status="active")
    db.add(user)
    db.flush()
    goal = LearningGoal(
        user_id=user.id,
        raw_input=f"Build a formal RAG course for {persona}",
        domain="rag",
        topic="retrieval",
        target_depth="intermediate",
        confirmed=True,
    )
    profile = LearnerProfile(
        user_id=user.id,
        current_level=persona,
        ability_scores={},
        weak_points=[],
        strong_points=[],
        learning_preference={},
        recommended_difficulty="intermediate",
        profile_source="diagnosed",
    )
    db.add_all((goal, profile))
    db.flush()
    task = GenerationTask(
        user_id=user.id,
        learning_goal_id=goal.id,
        status="created",
        generation_options={
            "generation_mode": "full",
            "course_variant": "formal",
            "is_preview": False,
            "_task_meta": {"execution_mode": "live", "profile_source": "diagnosed"},
        },
        provider_request_count=0,
        model_repair_count=0,
    )
    db.add(task)
    db.flush()
    return task


def _targets(tasks: dict[str, GenerationTask]) -> list[dict[str, object]]:
    return [
        {"persona": persona, "generation_task_id": task.id}
        for persona, task in sorted(tasks.items())
    ]


def test_server_only_preparer_creates_three_draft_targets_then_bundle_binds(monkeypatch) -> None:
    from app.models.formal_evidence import FormalSessionTaskBinding
    from app.services.formal_generation_service import (
        assert_prepared_formal_generation_target_bundle,
        bind_prepared_formal_generation_target_bundle,
        prepare_formal_generation_target_bundle,
    )

    monkeypatch.setenv("EDUAGENT_BUILD_SHA", CANDIDATE_SHA)
    db, engine = _db()
    try:
        _create_current_formal_release(db)
        tasks = {
            persona: _create_formal_task(
                db, username=f"formal-target-{persona}", persona=persona
            )
            for persona in ("beginner", "backend_developer", "knowledge_operator")
        }
        target_plan = _targets(tasks)

        # The coordinator has no parameter through which to nominate a KB,
        # release receipt, profile or arbitrary course identity.
        signature = inspect.signature(prepare_formal_generation_target_bundle)
        assert set(signature.parameters) == {"db", "targets"}

        prepared = prepare_formal_generation_target_bundle(db, targets=target_plan)
        assert set(prepared) == set(tasks)
        assert len({item.course_id for item in prepared.values()}) == 3
        db.commit()

        # The zero-call coordinator stores only this server-derived manifest
        # hash before it reserves any Provider budget.  A task may not swap in
        # an arbitrary course/KB between preflight and reservation.
        preflight = assert_prepared_formal_generation_target_bundle(
            db,
            targets=target_plan,
        )
        assert preflight["bundle_sha256"]
        assert [item["persona"] for item in preflight["targets"]] == [
            "backend_developer",
            "beginner",
            "knowledge_operator",
        ]
        authority_hashes = derive_formal_preflight_authority_hashes(
            db,
            targets=target_plan,
        )

        authorization = record_formal_preflight_authorization(
            db,
            authorization_id="formal-target-preflight-auth-001",
            candidate_sha=CANDIDATE_SHA,
            candidate_branch="codex/formal-delivery-preprod",
            session_id="formal-target-provider-session-001",
            run_id="formal-target-provider-run-001",
            runner_sha256="6" * 64,
            contract_sha256="7" * 64,
            config_sha256="8" * 64,
            budget_limit_cny_micros=100_000_000,
            logical_dispatch_limit=160,
            physical_dispatch_limit=160,
            manifest_sha256="9" * 64,
            preflight_sha256="a" * 64,
            formal_release_sha256=authority_hashes["formal_release_sha256"],
            formal_binding_sha256=authority_hashes["formal_binding_sha256"],
            clean_worktree_sha256="d" * 64,
            targets=target_plan,
        )

        for persona, task in tasks.items():
            db.refresh(task)
            item = prepared[persona]
            assert task.result_course_id == item.course_id
            course = db.get(Course, item.course_id)
            assert course is not None and course.status == "draft"
            binding = resolve_active_course_knowledge_binding(
                db, course_id=course.id, data_scope="formal"
            )
            assert binding is not None
            assert binding.id == item.course_knowledge_binding_id
            assert binding.knowledge_base_id == "formal-rag-kb"
            assert binding.knowledge_base_version == "v1"

        reservation = reserve_formal_provider_session(
            db,
            run_kind="provider_acceptance",
            run_id="formal-target-provider-run-001",
            candidate_sha=CANDIDATE_SHA,
            candidate_branch="codex/formal-delivery-preprod",
            session_id="formal-target-provider-session-001",
            runner_sha256="6" * 64,
            contract_sha256="7" * 64,
            config_sha256="8" * 64,
            budget_limit_cny_micros=100_000_000,
            logical_dispatch_limit=160,
            physical_dispatch_limit=160,
            ticket_secret=TICKET_SECRET,
            preflight_authorization_id=str(authorization["authorization_id"]),
        )
        resolved = bind_prepared_formal_generation_target_bundle(
            db,
            reservation_id=str(reservation["reservation_id"]),
            targets=target_plan,
        )
        assert set(resolved) == set(tasks)
        assert {item.course_id for item in resolved.values()} == {
            item.course_id for item in prepared.values()
        }
        rows = list(db.scalars(select(FormalSessionTaskBinding)))
        assert len(rows) == 3
        assert len({row.bundle_id for row in rows}) == 1
    finally:
        db.close()
        Base.metadata.drop_all(engine)


def test_preparer_rejects_an_arbitrary_existing_course_and_rolls_back_bundle(monkeypatch) -> None:
    from app.services.formal_generation_service import (
        FormalGenerationRejected,
        prepare_formal_generation_target_bundle,
    )

    monkeypatch.setenv("EDUAGENT_BUILD_SHA", CANDIDATE_SHA)
    db, engine = _db()
    try:
        _create_current_formal_release(db)
        tasks = {
            persona: _create_formal_task(
                db, username=f"formal-target-invalid-{persona}", persona=persona
            )
            for persona in ("beginner", "backend_developer", "knowledge_operator")
        }
        poisoned = next(iter(tasks.values()))
        arbitrary = Course(
            user_id=poisoned.user_id,
            generation_task_id=None,
            title="unrelated draft",
            domain="rag",
            status="draft",
        )
        db.add(arbitrary)
        db.flush()
        poisoned.result_course_id = arbitrary.id
        db.flush()
        course_count_before = db.scalar(select(func.count()).select_from(Course))

        with pytest.raises(
            FormalGenerationRejected, match="formal_knowledge_target_course_already_set"
        ):
            prepare_formal_generation_target_bundle(db, targets=_targets(tasks))
        assert db.scalar(select(func.count()).select_from(Course)) == course_count_before
        assert db.get(GenerationTask, poisoned.id).result_course_id == arbitrary.id
    finally:
        db.close()
        Base.metadata.drop_all(engine)
