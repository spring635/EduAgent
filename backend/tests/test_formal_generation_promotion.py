"""Offline integration coverage for sealed formal course promotion.

The fake sidecar reader is limited to this service test: production obtains
the same object through the task-owned, audited sidecar adapter.  No Provider
transport, external model, TTS, or network service is involved here.
"""

from __future__ import annotations

from datetime import UTC, datetime
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models as _models  # noqa: F401 - register all FK targets
from app.db.base import Base
from app.models.course import Course, CourseTestItem, LearningPath
from app.models.formal_evidence import FormalGateArtifact
from app.models.generation import GenerationTask, LearningGoal
from app.models.knowledge import ArtifactSourceLineage
from app.models.mastery import (
    KnowledgePoint,
    LearningEventTruth,
    LearningEventTruthMapping,
    QuestionKnowledgePointMapping,
)
from app.models.profile import LearnerProfile
from app.models.scene import Scene, SceneAction
from app.models.task7 import TutorGroundingReceipt, TutorRequest, TutorSession
from app.models.typed_content_block import TypedContentBlock
from app.models.user import UserAccount
from app.schemas.evidence_sidecar import CanonicalChunkRef
from app.services.content_block_persistence_service import (
    evaluate_course_publishability,
    load_active_blocks,
)
from app.services.courseware_evidence_adapter import TaskOwnedEvidenceSidecarRead
from app.services.formal_evidence_service import (
    FormalEvidenceError,
    complete_formal_provider_session,
    derive_formal_preflight_authority_hashes,
    record_formal_acceptance_run,
    record_formal_gate_artifact,
    record_formal_preflight_authorization,
    reserve_formal_provider_session,
)
from app.services.formal_generation_service import (
    bind_prepared_formal_generation_target_bundle,
    prepare_formal_generation_target_bundle,
)
from app.services.knowledge_authority import DatabaseKnowledgeAuthority
from app.services.knowledge_lifecycle_service import KnowledgeLifecycleService
from app.services.knowledge_parsers import SourceSnapshot
from app.services.learning_decision_service import record_observation
from app.services.personalized_rag_resource_service import build_curated_rag_package
from app.services.personalized_rag_storage_service import persist_personalized_rag_package
from app.services.scene_service import load_active_scene
from app.services.content_release_service import publish_release
from app.services.canonical_hash_service import canonical_sha256


CANDIDATE_SHA = "e" * 40
TICKET_SECRET = "formal-promotion-ticket-secret-at-least-32-bytes"
PERSONAS = ("beginner", "backend_developer", "knowledge_operator")


def _db() -> tuple[Session, object]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, class_=Session, future=True)(), engine


def _seed_formal_release(db: Session) -> int:
    admin = UserAccount(
        username="formal-promotion-admin",
        password_hash="x",
        role="admin",
        status="active",
    )
    db.add(admin)
    db.flush()
    lifecycle = KnowledgeLifecycleService(db)
    lifecycle.register_snapshot(
        knowledge_base_id="formal-promotion-kb",
        knowledge_base_version="v1",
        snapshot=SourceSnapshot(
            source_path="formal-rag.md",
            content=(
                "# RAG formal source\n\n"
                "Retrieval augments generation with verified canonical chunks and citations."
            ).encode("utf-8"),
            media_type="text/markdown",
            source_version="formal-v1",
        ),
        data_scope="formal",
        execution_mode="human_authored",
        provider_role="parser",
        formal_gate_refs=None,
    )
    built = lifecycle.build_index(
        "formal-promotion-kb",
        data_scope="formal",
        execution_mode="offline_rule",
        provider_role="none",
        formal_gate_refs=None,
        build_request_key="formal-promotion-index",
    )
    assert built.index_version_id is not None
    assert lifecycle.validate_index(built.index_version_id).status == "validated"
    lifecycle.activate_index(
        knowledge_base_id="formal-promotion-kb",
        index_version_id=built.index_version_id,
        expected_revision=0,
        data_scope="formal",
    )
    release_run = record_formal_acceptance_run(
        db,
        run_id="formal-promotion-release-run-001",
        run_kind="knowledge_release",
        candidate_sha=CANDIDATE_SHA,
        candidate_branch="codex/formal-delivery-preprod",
        session_id="formal-promotion-release-session-001",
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
        "knowledge_base_id": "formal-promotion-kb",
        "knowledge_base_version": "v1",
        "index_version_id": built.index_version_id,
        "course_id": None,
    }
    artifact = record_formal_gate_artifact(
        db,
        formal_acceptance_run_id=release_run.id,
        gate="knowledge_release",
        course_id=None,
        block_id=None,
        block_revision_hash=None,
        artifact_hash="5" * 64,
        session_id=release_run.session_id,
        subject_type="knowledge_release",
        subject_identity=identity,
        execution_mode="human_authored",
        provider_role="none",
    )
    publish_release(
        db,
        actor_user_id=admin.id,
        knowledge_base_id="formal-promotion-kb",
        knowledge_base_version="v1",
        index_version_id=built.index_version_id,
        data_scope="formal",
        expected_revision=0,
        execution_mode="human_authored",
        provider_role="none",
        formal_gate_refs={
            "artifact_id": artifact.id,
            "artifact_hash": artifact.artifact_hash,
            "session_id": release_run.session_id,
            "candidate_sha": CANDIDATE_SHA,
            "run_id": release_run.run_id,
            "subject_sha256": canonical_sha256(identity),
        },
    )
    return built.index_version_id


def _create_task(db: Session, *, persona: str) -> GenerationTask:
    user = UserAccount(
        username=f"formal-promotion-{persona}",
        password_hash="x",
        role="user",
        status="active",
    )
    db.add(user)
    db.flush()
    goal = LearningGoal(
        user_id=user.id,
        raw_input=f"Learn formal RAG as a {persona}",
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
        provider_request_count=0,
        model_repair_count=0,
        generation_options={
            "generation_mode": "full",
            "course_variant": "formal",
            "is_preview": False,
            "_task_meta": {"execution_mode": "live", "profile_source": "diagnosed"},
        },
    )
    db.add(task)
    db.flush()
    return task


def _targets(tasks: dict[str, GenerationTask]) -> list[dict[str, object]]:
    return [
        {"persona": persona, "generation_task_id": tasks[persona].id}
        for persona in PERSONAS
    ]


def _strict_task_meta(*, dispatches: int, cost: int) -> dict[str, object]:
    from app.services.generation_source_service import REQUIRED_LLM_STAGES

    return {
        "execution_mode": "live",
        "profile_source": "diagnosed",
        "content_source": "real_llm",
        "output_complete": True,
        "fallback_used": False,
        "seed_involved": False,
        "synthetic_trace": False,
        "source_breakdown": {
            stage: {
                "source": "llm",
                "execution_mode": "live",
                "fallback_used": False,
                "synthetic_trace": False,
                "output_complete": True,
                "final_attempt_count": 1,
                "provider": "openai-compatible",
                "model": "formal-test-model",
            }
            for stage in REQUIRED_LLM_STAGES
        },
        "formal_provider_dispatch_ledger": {
            "initial_provider_request_count": 0,
            "final_provider_request_count": dispatches,
            "logical_dispatches": dispatches,
            "physical_dispatches": dispatches,
        },
        "formal_provider_cost": {
            "pricing_version": "formal-test-pricing.v1",
            "input_cny_micros_per_million_tokens": 50_000_000,
            "output_cny_micros_per_million_tokens": 50_000_000,
            "input_tokens": 1,
            "output_tokens": 1,
            "physical_dispatches": dispatches,
            "actual_cost_cny_micros": cost,
            "usage_sha256": "c" * 64,
        },
    }


def _canonical_ref(db: Session, *, index_version_id: int) -> CanonicalChunkRef:
    authority = DatabaseKnowledgeAuthority(
        db,
        knowledge_base_id="formal-promotion-kb",
        data_scope="formal",
        index_key="canonical-keyword",
        allow_keyword_fallback=False,
    )
    chunks = authority.list_chunks()
    assert chunks
    chunk = chunks[0]
    return CanonicalChunkRef(
        knowledge_base_id=chunk.knowledge_base_id,
        knowledge_base_version=chunk.knowledge_base_version,
        chunk_id=chunk.chunk_id,
        chunk_version=chunk.chunk_version,
        source_path=chunk.source_path,
        heading_path=tuple(chunk.heading_path),
        occurrence_index=chunk.occurrence_index,
        identity_version=chunk.identity_version,
        parser_version=chunk.parser_version,
        source_version=chunk.source_version,
        content_sha256=chunk.content_sha256,
    )


def _sidecar_for(*, task: GenerationTask, course: Course, package, ref: CanonicalChunkRef):
    receipt = SimpleNamespace(
        invocation_mode="live",
        invocation_kind="initial",
        outcome="accepted",
        physical_dispatch_count=1,
        transport_retry_count=0,
        local_repair_count=0,
    )
    bindings = tuple(
        SimpleNamespace(
            artifact_selector=f"handout.chapter:{chapter.chapter_id}",
            artifact_kind="handout_chapter",
            missing_point_ids=(),
            canonical_chunk_refs=(ref,),
        )
        for chapter in package.handout.chapters
    )
    return SimpleNamespace(
        task_id=task.id,
        course_id=course.id,
        missing_point_ids=(),
        receipt_summaries=(receipt,),
        artifact_bindings=bindings,
        sidecar_sha256="f" * 64,
    )


def _seed_formal_learning_truth(
    db: Session,
    *,
    task: GenerationTask,
    course: Course,
    ref: CanonicalChunkRef,
    suffix: str,
) -> tuple[LearningEventTruth, LearningPath]:
    """Create an eligible assessment truth using server-persisted evidence.

    The formal Provider run itself is prepared by the surrounding integration
    fixture.  This helper deliberately does not accept a gate or a run ID: the
    controlled projection command must derive that authority from the sealed
    run and the task/course binding instead.
    """

    path = LearningPath(
        user_id=task.user_id,
        course_id=course.id,
        path_nodes=[],
        next_recommendation="continue formal course",
    )
    db.add(path)
    db.flush()
    tutor_session = TutorSession(
        user_id=task.user_id,
        course_id=course.id,
        title=f"formal feedback {suffix}",
    )
    db.add(tutor_session)
    db.flush()
    request = TutorRequest(
        user_id=task.user_id,
        course_id=course.id,
        client_request_id=f"formal-promotion-feedback-{suffix}",
        session_id=tutor_session.id,
        status="success",
    )
    db.add(request)
    db.flush()
    receipt = TutorGroundingReceipt(
        request_id=request.id,
        contract_version="task7.tutor-grounding-receipt.v1",
        receipt_sha256="a" * 63 + suffix[-1],
        receipt_payload={
            "used_chunk_refs": [
                {
                    "knowledge_base_id": ref.knowledge_base_id,
                    "knowledge_base_version": ref.knowledge_base_version,
                    "chunk_id": ref.chunk_id,
                    "chunk_version": ref.chunk_version,
                    "content_sha256": ref.content_sha256,
                    "document_title": "Formal RAG source",
                    "heading": "RAG formal source",
                    "excerpt": "Retrieval augments generation with verified canonical chunks.",
                    "source_label": "Formal RAG source",
                }
            ]
        },
    )
    db.add(receipt)
    db.flush()
    evidence = {
        "evidence_type": "canonical_chunk",
        "grounding_receipt_id": receipt.id,
        "grounding_receipt_sha256": receipt.receipt_sha256,
        "chunk_id": ref.chunk_id,
        "chunk_version": ref.chunk_version,
        "content_sha256": ref.content_sha256,
    }
    source_event = record_observation(
        db,
        user_id=task.user_id,
        course_id=course.id,
        observation_type="test_result",
        knowledge_key=f"formal-feedback-{suffix}",
        label="Formal feedback",
        observed_value="wrong_answer",
        measurement_status="measured",
        evidence_refs=(evidence,),
        reason_code="formal_assessment_wrong_answer",
        idempotency_key=f"formal-promotion-source-event-{suffix}",
        source="real_llm",
        execution_mode="live",
    )
    point = KnowledgePoint(
        namespace="formal-feedback",
        knowledge_key=f"feedback-{suffix}",
        label="Formal feedback",
        data_scope="formal",
        version=1,
        status="active",
    )
    item = CourseTestItem(
        course_id=course.id,
        question_type="single_choice",
        question="Which evidence grounds formal RAG generation?",
        options=[],
        answer="verified canonical chunks",
        explanation="",
        knowledge_tags=[point.knowledge_key],
        difficulty="beginner",
        score=1,
    )
    db.add_all((point, item))
    db.flush()
    mapping = QuestionKnowledgePointMapping(
        course_id=course.id,
        course_test_item_id=item.id,
        knowledge_point_id=point.id,
        data_scope="formal",
        mapping_version=1,
        weight=1.0,
        question_sha256="b" * 64,
        reference_answer_sha256="c" * 64,
        scoring_rule_sha256="d" * 64,
        grading_mode="automatic_exact",
        review_status="approved",
        formal_gate_refs={"gate": "formal-learning-truth"},
    )
    db.add(mapping)
    db.flush()
    truth = LearningEventTruth(
        learning_event_id=source_event.id,
        user_id=task.user_id,
        course_id=course.id,
        data_scope="formal",
        execution_mode="real_provider",
        provider_role="generation",
        event_kind="assessment",
        occurred_at=datetime.now(UTC),
        stable_event_key=f"formal-promotion-truth-{suffix}",
        course_test_item_id=item.id,
        question_sha256="b" * 64,
        reference_answer_sha256="c" * 64,
        scoring_rule_sha256="d" * 64,
        grading_mode="automatic_exact",
        is_correct=False,
        qualification_status="eligible",
        eligibility_reason_code="formal_truth_verified",
        formal_gate_refs={"gate": "formal-learning-truth"},
    )
    db.add(truth)
    db.flush()
    db.add(LearningEventTruthMapping(learning_event_truth_id=truth.id, question_mapping_id=mapping.id))
    db.flush()
    return truth, path


def _prepare_three_persona_session(db: Session, monkeypatch):
    monkeypatch.setenv("EDUAGENT_BUILD_SHA", CANDIDATE_SHA)
    index_version_id = _seed_formal_release(db)
    tasks = {persona: _create_task(db, persona=persona) for persona in PERSONAS}
    targets = _targets(tasks)
    prepared = prepare_formal_generation_target_bundle(db, targets=targets)
    db.commit()  # fixed preflight handoff: reserve must see committed shells.
    authority_hashes = derive_formal_preflight_authority_hashes(db, targets=targets)
    authorization = record_formal_preflight_authorization(
        db,
        authorization_id="formal-promotion-preflight-auth-001",
        candidate_sha=CANDIDATE_SHA,
        candidate_branch="codex/formal-delivery-preprod",
        session_id="formal-promotion-provider-session-001",
        run_id="formal-promotion-provider-run-001",
        runner_sha256="6" * 64,
        contract_sha256="7" * 64,
        config_sha256="8" * 64,
        budget_limit_cny_micros=300,
        logical_dispatch_limit=3,
        physical_dispatch_limit=3,
        manifest_sha256="9" * 64,
        preflight_sha256="a" * 64,
        formal_release_sha256=authority_hashes["formal_release_sha256"],
        formal_binding_sha256=authority_hashes["formal_binding_sha256"],
        clean_worktree_sha256="d" * 64,
        targets=targets,
    )
    reservation = reserve_formal_provider_session(
        db,
        run_kind="provider_acceptance",
        run_id="formal-promotion-provider-run-001",
        candidate_sha=CANDIDATE_SHA,
        candidate_branch="codex/formal-delivery-preprod",
        session_id="formal-promotion-provider-session-001",
        runner_sha256="6" * 64,
        contract_sha256="7" * 64,
        config_sha256="8" * 64,
        budget_limit_cny_micros=300,
        logical_dispatch_limit=3,
        physical_dispatch_limit=3,
        ticket_secret=TICKET_SECRET,
        preflight_authorization_id=str(authorization["authorization_id"]),
    )
    bind_prepared_formal_generation_target_bundle(
        db,
        reservation_id=str(reservation["reservation_id"]),
        targets=targets,
    )
    ref = _canonical_ref(db, index_version_id=index_version_id)
    sidecars = {}
    for persona, task in tasks.items():
        db.refresh(task)
        course = db.get(Course, task.result_course_id)
        assert course is not None
        package = build_curated_rag_package(persona, resource_source="real_llm")
        persist_personalized_rag_package(
            db,
            course=course,
            user_id=task.user_id,
            package=package,
            materialization_mode="defer_formal",
        )
        task.status = "completed"
        task.provider_request_count = 1
        task.model_repair_count = 0
        task.generation_options = {
            **task.generation_options,
            "_task_meta": _strict_task_meta(dispatches=1, cost=100),
        }
        sidecars[course.id] = _sidecar_for(
            task=task,
            course=course,
            package=package,
            ref=ref,
        )
    db.commit()
    return tasks, reservation, sidecars


def test_sealed_pass_promotes_nonlegacy_blocks_scenes_and_actions_atomically(monkeypatch) -> None:
    from app.services import formal_generation_promotion_service as promotion

    db, engine = _db()
    try:
        tasks, reservation, sidecars = _prepare_three_persona_session(db, monkeypatch)
        monkeypatch.setattr(
            promotion,
            "read_task_owned_evidence_sidecar",
            lambda _db, *, course, phase4_package: TaskOwnedEvidenceSidecarRead(
                status="available", sidecar=sidecars[course.id]
            ),
        )
        run = complete_formal_provider_session(
            db,
            execution_ticket=str(reservation["execution_ticket"]),
            ticket_secret=TICKET_SECRET,
            status="SEALED_PASS",
            report_sha256="0" * 64,
            actual_cost_cny_micros=300,
            logical_dispatches=3,
            physical_dispatches=3,
            after_seal_hook=promotion.promote_sealed_formal_generation_bundle,
        )
        assert run.status == "SEALED_PASS"
        assert db.scalar(select(func.count()).select_from(FormalGateArtifact)) > 1
        for task in tasks.values():
            course = db.get(Course, task.result_course_id)
            assert course is not None and course.status == "published"
            blocks = load_active_blocks(db, course.id, data_scope="formal")
            assert blocks and all(not block.legacy for block in blocks)
            assert all(block.execution_mode == "real_provider" for block in blocks)
            assert all({ref.gate for ref in block.formal_gate_refs} == {"REAL_LLM", "quality_gate"} for block in blocks)
            verdict = evaluate_course_publishability(
                db,
                course.id,
                required_goals=sorted({block.knowledge_point_key for block in blocks}),
            )
            assert verdict["course_publishable"] is True, verdict
            scene, actions, blockers = load_active_scene(
                db,
                course.id,
                f"formal-{course.id}-scene-1-{tasks_to_first_chapter_id(task, db)}",
                data_scope="formal",
            )
            assert scene is not None, blockers
            assert actions and actions[0].bind_block_id == scene.blocks[0].block_id
            assert scene.formal_gate_refs == blocks[0].formal_gate_refs
        assert db.scalar(select(func.count()).select_from(ArtifactSourceLineage)) > 0
    finally:
        db.close()
        Base.metadata.drop_all(engine)


def test_sealed_formal_bundle_projects_only_bound_course_truth_with_exact_receipts(monkeypatch) -> None:
    """Feedback consumes the same sealed three-persona task/cost authority."""

    from app.services import formal_generation_promotion_service as promotion
    from app.services.formal_learning_projection_service import (
        seal_and_project_formal_learning_truth,
    )

    db, engine = _db()
    try:
        tasks, reservation, sidecars = _prepare_three_persona_session(db, monkeypatch)
        monkeypatch.setattr(
            promotion,
            "read_task_owned_evidence_sidecar",
            lambda _db, *, course, phase4_package: TaskOwnedEvidenceSidecarRead(
                status="available", sidecar=sidecars[course.id]
            ),
        )
        run = complete_formal_provider_session(
            db,
            execution_ticket=str(reservation["execution_ticket"]),
            ticket_secret=TICKET_SECRET,
            status="SEALED_PASS",
            report_sha256="0" * 64,
            actual_cost_cny_micros=300,
            logical_dispatches=3,
            physical_dispatches=3,
            after_seal_hook=promotion.promote_sealed_formal_generation_bundle,
        )
        task = tasks["beginner"]
        course = db.get(Course, task.result_course_id)
        assert course is not None
        truth, path = _seed_formal_learning_truth(
            db,
            task=task,
            course=course,
            ref=_canonical_ref(db, index_version_id=1),
            suffix="feedback-a",
        )

        result = seal_and_project_formal_learning_truth(
            db,
            learning_event_truth_id=truth.id,
            formal_acceptance_run_id=run.id,
            artifact_hash="e" * 64,
            session_id=run.session_id,
        )
        db.flush()

        assert result["status"] == "projected"
        assert truth.formal_gate_refs["artifacts"][0]["gate"] == "learning_event_truth"
        assert path.next_recommendation != "continue formal course"
    finally:
        db.close()
        Base.metadata.drop_all(engine)


def test_formal_truth_rejects_created_zero_dispatch_or_cross_course_context(monkeypatch) -> None:
    """A sealed generic run cannot lend its PASS to a stale or foreign truth."""

    from app.core.exceptions import AppException
    from app.services import formal_generation_promotion_service as promotion
    from app.services.formal_learning_projection_service import (
        seal_and_project_formal_learning_truth,
    )

    db, engine = _db()
    try:
        tasks, reservation, sidecars = _prepare_three_persona_session(db, monkeypatch)
        monkeypatch.setattr(
            promotion,
            "read_task_owned_evidence_sidecar",
            lambda _db, *, course, phase4_package: TaskOwnedEvidenceSidecarRead(
                status="available", sidecar=sidecars[course.id]
            ),
        )
        run = complete_formal_provider_session(
            db,
            execution_ticket=str(reservation["execution_ticket"]),
            ticket_secret=TICKET_SECRET,
            status="SEALED_PASS",
            report_sha256="0" * 64,
            actual_cost_cny_micros=300,
            logical_dispatches=3,
            physical_dispatches=3,
            after_seal_hook=promotion.promote_sealed_formal_generation_bundle,
        )
        bound_task = tasks["beginner"]
        bound_course = db.get(Course, bound_task.result_course_id)
        assert bound_course is not None
        bound_truth, _path = _seed_formal_learning_truth(
            db,
            task=bound_task,
            course=bound_course,
            ref=_canonical_ref(db, index_version_id=1),
            suffix="feedback-b",
        )
        # The binding's initial baseline is zero.  A stale created task with no
        # dispatch must not be allowed to reuse a sealed session's totals.
        bound_task.status = "created"
        bound_task.provider_request_count = 0
        with pytest.raises(AppException, match="completed strict provider task"):
            seal_and_project_formal_learning_truth(
                db,
                learning_event_truth_id=bound_truth.id,
                formal_acceptance_run_id=run.id,
                artifact_hash="e" * 64,
                session_id=run.session_id,
            )
        bound_task.status = "completed"
        bound_task.provider_request_count = 1

        foreign_course = Course(
            user_id=bound_task.user_id,
            title="unbound formal course",
            domain="rag",
            status="draft",
        )
        db.add(foreign_course)
        db.flush()
        foreign_truth, _foreign_path = _seed_formal_learning_truth(
            db,
            task=bound_task,
            course=foreign_course,
            ref=_canonical_ref(db, index_version_id=1),
            suffix="feedback-c",
        )
        with pytest.raises(AppException, match="completed strict provider task"):
            seal_and_project_formal_learning_truth(
                db,
                learning_event_truth_id=foreign_truth.id,
                formal_acceptance_run_id=run.id,
                artifact_hash="f" * 64,
                session_id=run.session_id,
            )
    finally:
        db.close()
        Base.metadata.drop_all(engine)


def tasks_to_first_chapter_id(task: GenerationTask, db: Session) -> str:
    """Read the persisted package instead of repeating a client-side fixture ID."""

    from app.services.personalized_rag_storage_service import load_personalized_rag_package

    course = db.get(Course, task.result_course_id)
    assert course is not None
    package = load_personalized_rag_package(db, course=course)
    assert package is not None
    return package.handout.chapters[0].chapter_id


def test_promotion_failure_rolls_back_every_formal_block_scene_and_action(monkeypatch) -> None:
    from app.services import formal_generation_promotion_service as promotion

    db, engine = _db()
    try:
        tasks, reservation, sidecars = _prepare_three_persona_session(db, monkeypatch)
        denied_course_id = next(reversed(sorted(sidecars)))

        def read_sidecar(_db, *, course, phase4_package):
            if course.id == denied_course_id:
                return TaskOwnedEvidenceSidecarRead(status="missing")
            return TaskOwnedEvidenceSidecarRead(
                status="available", sidecar=sidecars[course.id]
            )

        monkeypatch.setattr(promotion, "read_task_owned_evidence_sidecar", read_sidecar)
        with pytest.raises(FormalEvidenceError, match="formal provider promotion failed"):
            complete_formal_provider_session(
                db,
                execution_ticket=str(reservation["execution_ticket"]),
                ticket_secret=TICKET_SECRET,
                status="SEALED_PASS",
                report_sha256="0" * 64,
                actual_cost_cny_micros=300,
                logical_dispatches=3,
                physical_dispatches=3,
                after_seal_hook=promotion.promote_sealed_formal_generation_bundle,
            )
        assert db.scalar(select(func.count()).select_from(TypedContentBlock)) == 0
        assert db.scalar(select(func.count()).select_from(Scene)) == 0
        assert db.scalar(select(func.count()).select_from(SceneAction)) == 0
        for task in tasks.values():
            course = db.get(Course, task.result_course_id)
            assert course is not None and course.status == "draft"
    finally:
        db.close()
        Base.metadata.drop_all(engine)
