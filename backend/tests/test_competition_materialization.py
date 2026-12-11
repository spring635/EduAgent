"""Contracts for non-formal competition-local course materialization.

The fixture deliberately uses local rule-generated DTO shapes only to make a
deterministic test payload.  The persisted task provenance and every required
generation-stage receipt are labelled as live LLM evidence; no Provider client
or network transport is constructed by this test.
"""

from __future__ import annotations

from copy import deepcopy
from datetime import UTC, datetime

import pytest
from sqlalchemy import create_engine, func, select, update
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 - register every mapped FK target
from app.agents.assessment_agent import generate_assessment_by_rules
from app.agents.competition_course_planning_contract import (
    CompetitionCompactPlanningStructure,
)
from app.agents.course_content_agent import generate_course_content_by_rules
from app.agents.course_planning_agent import plan_course_by_rules
from app.data.personalized_rag_resources import build_catalog_package
from app.db.base import Base
from app.models.course import Course, CourseSlide, CourseTestItem, UserCourse
from app.models.content_release import ContentRelease, ContentReleasePointer
from app.models.generation import AgentLog, GenerationTask, LearningGoal, ReviewReport
from app.models.knowledge import (
    CanonicalChunk,
    DocumentVersion,
    IndexChunkMaterialization,
    IndexDocumentVersion,
    IndexVersion,
    KnowledgeDocument,
    KnowledgeIndexPointer,
)
from app.models.mastery import CourseKnowledgePointMapping, QuestionKnowledgePointMapping
from app.models.scene import Scene, SceneAction
from app.models.typed_content_block import TypedContentBlockRevision
from app.models.user import UserAccount
from app.schemas.personalized_rag import RagHandout
from app.services.generation_source_service import CONTRACT_VERSION, REQUIRED_LLM_STAGES
from app.services.canonical_hash_service import canonical_sha256
from app.services.competition_assessment_evidence_service import (
    bind_competition_assessment_evidence,
)
from app.services.competition_planning_evidence_service import (
    CONTROLLED_CANONICAL_SUPPORT_EXPRESSIONS,
    bind_competition_planning_evidence,
    seal_competition_planning_evidence_receipt,
)
from app.services.knowledge_evidence_identity import (
    CHUNK_IDENTITY_VERSION,
    compute_chunk_id,
    compute_chunk_version,
    compute_content_sha256,
)
from app.services.knowledge_lifecycle_service import KnowledgeLifecycleService
from app.services.knowledge_runtime_service import database_knowledge_authority


def test_compact_planning_summary_contract_covers_materialized_handout_contract() -> None:
    planning_summary = CompetitionCompactPlanningStructure.model_json_schema()[
        "properties"
    ]["course_summary"]
    handout_summary = RagHandout.model_json_schema()["properties"]["summary"]

    assert planning_summary["minLength"] >= handout_summary["minLength"]
    assert planning_summary["maxLength"] <= handout_summary["maxLength"]


def _db() -> tuple[Session, object]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, class_=Session, future=True)(), engine


def _live_stage_meta(stage_code: str) -> dict[str, object]:
    return {
        "contract_version": CONTRACT_VERSION,
        "stage_code": stage_code,
        "source": "llm",
        "execution_mode": "live",
        "model_provider": "openai_compatible",
        "model_name": "competition-test-model",
        "attempt_count": 1,
        "final_attempt_count": 1,
        "retry_count": 0,
        "repair_count": 0,
        "fallback_used": False,
        "output_complete": True,
        "contributes_to_result": True,
        "synthetic_trace": False,
    }


def _seed_canonical_chunk(db: Session) -> CanonicalChunk:
    document = KnowledgeDocument(
        knowledge_base_id="eduagent-competition-rag-demo",
        document_key="competition-rag-foundations",
        source_path="competition-rag-foundations.md",
        source_format="markdown",
        data_scope="demo",
        status="active",
        title="Competition RAG foundations",
    )
    db.add(document)
    db.flush()
    version = DocumentVersion(
        document_id=document.id,
        knowledge_base_id=document.knowledge_base_id,
        version_key="competition-rag-v1:foundations",
        source_version="competition-rag-v1:foundations",
        source_sha256="c" * 64,
        source_snapshot=b"# RAG foundations\n",
        source_size_bytes=18,
        media_type="text/markdown",
        parser_contract_version="parser.v1",
        parser_name="markdown",
        parser_version="markdown-heading-v2",
        chunk_contract_version="chunk.v1",
        parse_status="parsed",
        parse_metadata={
            "knowledge_base_version": "competition-rag-v1",
            "parser_library": "eduagent",
            "parser_library_version": "markdown-heading-v2",
        },
        execution_mode="offline_rule",
        provider_role="none",
        data_scope="demo",
    )
    db.add(version)
    db.flush()
    content = " ".join(
        CONTROLLED_CANONICAL_SUPPORT_EXPRESSIONS[tag][0]
        for tag in (
            "rag_overview",
            "document_loading",
            "text_chunking",
            "vector_embedding",
            "retrieval",
            "prompt_assembly",
            "answer_generation",
        )
    )
    chunk_id = compute_chunk_id(
        source_path=document.source_path,
        heading_path=["RAG foundations"],
        occurrence_index=1,
    )
    content_sha256 = compute_content_sha256(content)
    chunk = CanonicalChunk(
        document_version_id=version.id,
        knowledge_base_id=document.knowledge_base_id,
        knowledge_base_version="competition-rag-v1",
        data_scope="demo",
        chunk_id=chunk_id,
        chunk_version=compute_chunk_version(
            chunk_id=chunk_id,
            parser_version=version.parser_version,
            source_version=version.source_version,
            content_sha256=content_sha256,
        ),
        identity_version=CHUNK_IDENTITY_VERSION,
        source_path=document.source_path,
        source_version=version.source_version,
        parser_version=version.parser_version,
        chunk_contract_version="chunk.v1",
        sequence_no=1,
        heading_path=["RAG foundations"],
        occurrence_index=1,
        source_locator={"line_start": 1, "line_end": 1},
        content=content,
        excerpt=content,
        content_sha256=content_sha256,
        metadata_payload={},
        verification_status="verified",
        verification_reasons=[],
    )
    db.add(chunk)
    db.flush()
    return chunk


def _seed_supplemental_canonical_chunk(
    db: Session,
    *,
    primary: CanonicalChunk,
) -> CanonicalChunk:
    content = " ".join(
        CONTROLLED_CANONICAL_SUPPORT_EXPRESSIONS[tag][0]
        for tag in ("source_attribution_display", "effect_evaluation")
    )
    chunk_id = compute_chunk_id(
        source_path=primary.source_path,
        heading_path=["RAG evaluation"],
        occurrence_index=1,
    )
    content_sha256 = compute_content_sha256(content)
    chunk = CanonicalChunk(
        document_version_id=primary.document_version_id,
        knowledge_base_id=primary.knowledge_base_id,
        knowledge_base_version=primary.knowledge_base_version,
        data_scope=primary.data_scope,
        chunk_id=chunk_id,
        chunk_version=compute_chunk_version(
            chunk_id=chunk_id,
            parser_version=primary.parser_version,
            source_version=primary.source_version,
            content_sha256=content_sha256,
        ),
        identity_version=primary.identity_version,
        source_path=primary.source_path,
        source_version=primary.source_version,
        parser_version=primary.parser_version,
        chunk_contract_version=primary.chunk_contract_version,
        sequence_no=2,
        heading_path=["RAG evaluation"],
        occurrence_index=1,
        source_locator={"line_start": 2, "line_end": 2},
        content=content,
        excerpt=content,
        content_sha256=content_sha256,
        metadata_payload={},
        verification_status="verified",
        verification_reasons=[],
    )
    db.add(chunk)
    db.flush()
    return chunk


def _seed_historical_chunk_outside_active_index(db: Session) -> CanonicalChunk:
    document = KnowledgeDocument(
        knowledge_base_id="eduagent-competition-rag-demo",
        document_key="retired-competition-rag-history",
        source_path="retired-competition-rag-history.md",
        source_format="markdown",
        data_scope="demo",
        status="retired",
        title="Retired competition RAG history",
    )
    db.add(document)
    db.flush()
    version = DocumentVersion(
        document_id=document.id,
        knowledge_base_id=document.knowledge_base_id,
        version_key="competition-rag-v0:retired",
        source_version="competition-rag-v0:retired",
        source_sha256="e" * 64,
        source_snapshot=b"# Retired RAG history\n",
        source_size_bytes=22,
        media_type="text/markdown",
        parser_contract_version="parser.v1",
        parser_name="markdown",
        parser_version="markdown-heading-v2",
        chunk_contract_version="chunk.v1",
        parse_status="parsed",
        parse_metadata={
            "knowledge_base_version": "competition-rag-v1",
            "parser_library": "eduagent",
            "parser_library_version": "markdown-heading-v2",
        },
        execution_mode="offline_rule",
        provider_role="none",
        data_scope="demo",
    )
    db.add(version)
    db.flush()
    content = CONTROLLED_CANONICAL_SUPPORT_EXPRESSIONS["rag_overview"][0]
    chunk_id = compute_chunk_id(
        source_path=document.source_path,
        heading_path=["Retired RAG history"],
        occurrence_index=1,
    )
    content_sha256 = compute_content_sha256(content)
    chunk = CanonicalChunk(
        document_version_id=version.id,
        knowledge_base_id=document.knowledge_base_id,
        knowledge_base_version="competition-rag-v1",
        data_scope="demo",
        chunk_id=chunk_id,
        chunk_version=compute_chunk_version(
            chunk_id=chunk_id,
            parser_version=version.parser_version,
            source_version=version.source_version,
            content_sha256=content_sha256,
        ),
        identity_version=CHUNK_IDENTITY_VERSION,
        source_path=document.source_path,
        source_version=version.source_version,
        parser_version=version.parser_version,
        chunk_contract_version=version.chunk_contract_version,
        sequence_no=1,
        heading_path=["Retired RAG history"],
        occurrence_index=1,
        source_locator={"line_start": 1, "line_end": 1},
        content=content,
        excerpt=content,
        content_sha256=content_sha256,
        metadata_payload={},
        verification_status="verified",
        verification_reasons=[],
    )
    db.add(chunk)
    db.flush()
    return chunk


def _seed_competition_authority(
    db: Session,
    *,
    published_by: int,
) -> dict[str, object]:
    lifecycle = KnowledgeLifecycleService(db)
    build = lifecycle.build_index(
        "eduagent-competition-rag-demo",
        index_key="competition-keyword-v1",
        data_scope="demo",
        execution_mode="offline_rule",
        provider_role="none",
    )
    validation = lifecycle.validate_index(build.index_version_id)
    assert validation.valid is True
    status = lifecycle.get_status(
        knowledge_base_id="eduagent-competition-rag-demo",
        index_key="competition-keyword-v1",
        data_scope="demo",
        runtime_signature=None,
        mark_drift=False,
    )
    lifecycle.activate_index(
        knowledge_base_id="eduagent-competition-rag-demo",
        index_version_id=build.index_version_id,
        expected_revision=status.pointer_revision,
        index_key="competition-keyword-v1",
        data_scope="demo",
    )
    index_pointer = db.scalar(
        select(KnowledgeIndexPointer).where(
            KnowledgeIndexPointer.knowledge_base_id
            == "eduagent-competition-rag-demo",
            KnowledgeIndexPointer.data_scope == "demo",
            KnowledgeIndexPointer.index_key == "competition-keyword-v1",
        )
    )
    assert index_pointer is not None
    release = ContentRelease(
        release_key="competition-materialization-release-v1",
        knowledge_base_id="eduagent-competition-rag-demo",
        knowledge_base_version="competition-rag-v1",
        release_revision=1,
        index_version_id=build.index_version_id,
        data_scope="demo",
        status="published",
        published_by=published_by,
        published_at=datetime.now(UTC),
        execution_mode="offline_rule",
        provider_role="none",
        formal_gate_refs={},
    )
    db.add(release)
    db.flush()
    release_pointer = ContentReleasePointer(
        knowledge_base_id="eduagent-competition-rag-demo",
        data_scope="demo",
        active_release_id=release.id,
        revision=1,
    )
    db.add(release_pointer)
    db.flush()
    return {
        "contract_version": "competition.knowledge-binding.v1",
        "knowledge_base_id": "eduagent-competition-rag-demo",
        "knowledge_base_version": "competition-rag-v1",
        "data_scope": "demo",
        "index_key": "competition-keyword-v1",
        "index_version_id": int(build.index_version_id),
        "index_pointer_revision": int(index_pointer.revision),
        "release_id": int(release.id),
        "release_revision": int(release.release_revision),
        "release_pointer_revision": int(release_pointer.revision),
    }


def _agent_outputs() -> tuple[dict[str, object], list[dict[str, object]], dict[str, object]]:
    segment = "beginner"
    catalog = build_catalog_package(segment, resource_source="rule_fallback")
    planning = plan_course_by_rules(
        {
            "raw_learning_goal": "Learn RAG and build a small verifiable demo",
            "goal_recognition_result": {
                "domain": "RAG",
                "topic": "RAG learning path",
                "target_depth": "build and evaluate a local RAG demo",
            },
            "profile_diagnosis_result": {},
            "learner_segment": segment,
        }
    )
    contents: list[dict[str, object]] = []
    for module in planning["modules"]:
        for chapter in module["chapters"]:
            contents.append(
                generate_course_content_by_rules(
                    {
                        "course_title": planning["course_title"],
                        "module_title": module["module_title"],
                        "chapter_title": chapter["chapter_title"],
                        "chapter_goal": chapter["chapter_goal"],
                        "key_points": chapter["key_points"],
                        "knowledge_tags": chapter["knowledge_tags"],
                        "difficulty": chapter["difficulty"],
                        "expected_deliverable": chapter["expected_deliverable"],
                        "acceptance_criteria": chapter["acceptance_criteria"],
                        "learner_segment": segment,
                    }
                )
            )
    assessment = generate_assessment_by_rules(
        {
            "course_title": catalog.handout.title,
            "chapter_title": catalog.handout.chapters[-1].title,
            "chapter_content": catalog.handout.summary,
            "chapter_goal": catalog.handout.chapters[-1].learning_objectives[0],
            "difficulty": "foundational",
            "key_points": list(catalog.course_structure_tags())[:10],
            "learner_segment": segment,
        }
    )
    for output in (planning, *contents, assessment):
        output["source"] = "llm"
        output["fallback_used"] = False
    return planning, contents, assessment


def _retrieved_chunk_payload(chunk: CanonicalChunk) -> dict[str, object]:
    return {
        "chunk_id": chunk.chunk_id,
        "chunk_version": chunk.chunk_version,
        "content_sha256": chunk.content_sha256,
        "knowledge_base_id": chunk.knowledge_base_id,
        "knowledge_base_version": chunk.knowledge_base_version,
        "document_title": "Competition RAG foundations",
        "heading": chunk.heading_path[-1],
        "source_path": chunk.source_path,
        "heading_path": list(chunk.heading_path),
        "occurrence_index": chunk.occurrence_index,
        "parser_version": chunk.parser_version,
        "source_version": chunk.source_version,
        "verification_status": chunk.verification_status,
        "verification_reasons": list(chunk.verification_reasons or []),
        "knowledge_tags": [],
        "excerpt": chunk.excerpt,
        "content": chunk.content,
    }


def _reseal_receipt(receipt: dict[str, object]) -> dict[str, object]:
    return seal_competition_planning_evidence_receipt(deepcopy(receipt))


def _replace_context_receipt(
    context: dict[str, object],
    receipt: dict[str, object],
) -> None:
    context["planning"] = {
        **context["planning"],
        "competition_evidence_coverage": deepcopy(receipt),
    }
    context["retrieval"] = {
        **context["retrieval"],
        "competition_evidence_coverage": deepcopy(receipt),
    }


def _reseal_assessment_receipt(receipt: dict[str, object]) -> dict[str, object]:
    sealed = deepcopy(receipt)
    sealed.pop("receipt_sha256", None)
    sealed["receipt_sha256"] = canonical_sha256(sealed)
    return sealed


def _seed_input(
    db: Session,
) -> tuple[GenerationTask, LearningGoal, Course, dict[str, object]]:
    from app.services.competition_materialization_service import (
        build_competition_task_provenance,
    )

    user = UserAccount(
        username="competition-materialization-user",
        password_hash="x",
        role="user",
        status="active",
    )
    db.add(user)
    db.flush()
    goal = LearningGoal(
        user_id=user.id,
        raw_input="Learn RAG and build a local demo",
        domain="RAG",
        topic="RAG",
        confirmed=True,
    )
    db.add(goal)
    db.flush()
    provenance = build_competition_task_provenance()
    provenance["persona"] = "beginner_student"
    task = GenerationTask(
        user_id=user.id,
        learning_goal_id=goal.id,
        status="running",
        current_stage="completed",
        generation_options={
            "generation_mode": "project_fast",
            "course_variant": "preview",
            "_competition_demo": provenance,
        },
        provider_request_count=len(REQUIRED_LLM_STAGES),
        provider_request_limit=24,
        model_repair_count=0,
        model_repair_limit=6,
    )
    db.add(task)
    db.flush()
    course = Course(
        user_id=user.id,
        generation_task_id=task.id,
        title="Competition RAG placeholder",
        domain="RAG",
        topic="RAG",
        difficulty="foundational",
        summary="placeholder",
        target_level="build a local RAG demo",
        status="draft",
    )
    db.add(course)
    db.flush()
    task.result_course_id = course.id
    for stage_code in REQUIRED_LLM_STAGES:
        db.add(
            AgentLog(
                task_id=task.id,
                agent_key={
                    "profile_diagnosis": "diagnosis",
                    "content_generation": "course_generation",
                    "assessment": "practice_test",
                }.get(stage_code, stage_code),
                agent_name=stage_code,
                status="success",
                output_data={"_agent_meta": _live_stage_meta(stage_code)},
            )
        )
    chunk = _seed_canonical_chunk(db)
    supplemental_chunk = _seed_supplemental_canonical_chunk(db, primary=chunk)
    knowledge_binding = _seed_competition_authority(db, published_by=user.id)
    task.generation_options = {
        **task.generation_options,
        "_competition_demo": {
            **task.generation_options["_competition_demo"],
            "knowledge_binding": knowledge_binding,
        },
    }
    planning, contents, assessment = _agent_outputs()
    initial_retrieval = {
        "knowledge_base_id": chunk.knowledge_base_id,
        "knowledge_base_version": chunk.knowledge_base_version,
        "data_scope": "demo",
        "knowledge_insufficient": False,
        "fallback_used": False,
        "manifest_status": "verified",
        "manifest_reasons": [],
        "retrieval_trace": {
            "strategy": "knowledge.keyword-baseline.v1",
            "fallback_used": False,
            "support_mode": "canonical-lexical-query",
        },
        "retrieved_chunks": [_retrieved_chunk_payload(chunk)],
    }
    authority = database_knowledge_authority(
        db,
        knowledge_base_id="eduagent-competition-rag-demo",
        data_scope="demo",
        index_key="competition-keyword-v1",
        bootstrap_if_missing=False,
        detect_source_drift=False,
    )
    planning, retrieval = bind_competition_planning_evidence(
        db,
        task=task,
        planning=planning,
        retrieval=initial_retrieval,
        authority=authority,
    )
    assessment = bind_competition_assessment_evidence(
        assessment=assessment,
        planning_receipt=planning["competition_evidence_coverage"],
        verified_chunks=retrieval["retrieved_chunks"],
    )
    canonical_reference = {
        "chunk_id": chunk.chunk_id,
        "chunk_version": chunk.chunk_version,
        "content_sha256": chunk.content_sha256,
        "knowledge_base_id": chunk.knowledge_base_id,
        "knowledge_base_version": chunk.knowledge_base_version,
        "verification_status": "verified",
    }
    for artifact in contents:
        artifact["knowledge_references"] = [dict(canonical_reference)]
        artifact["used_chunk_ids"] = [chunk.chunk_id]
        artifact["knowledge_insufficient"] = False
    context: dict[str, object] = {
        "retrieval": retrieval,
        "planning": planning,
        "course_generation": {"chapter_contents": contents},
        "practice_test": {"assessment": assessment},
        "review": {
            "review_status": "approved",
            "quality_status": "approved",
            "risk_level": "low",
            "hallucination_risk": 0.05,
            "knowledge_coverage": 0.90,
            "difficulty_match": 0.90,
            "can_start_learning": True,
            "review_summary": "competition-local review approved",
        },
        "decision": {
            "contract_version": "competition.multi-agent.decision.v1",
            "state": "FINALIZED",
            "accepted": True,
            "verdict": "accept",
            "can_start_learning": True,
            "evidence_sha256": "d" * 64,
            "trace_sha256": "e" * 64,
        },
    }
    db.flush()
    return task, goal, course, context


def test_materializes_real_provider_demo_artifacts_and_mappings() -> None:
    from app.services.competition_materialization_service import (
        materialize_competition_demo_artifacts,
    )

    db, engine = _db()
    try:
        task, goal, course, context = _seed_input(db)

        result = materialize_competition_demo_artifacts(
            db,
            task=task,
            goal=goal,
            course=course,
            context=context,
        )
        db.flush()

        assert result["data_scope"] == "demo"
        assert result["formal_gate"] == "NOT_VERIFIED"
        assert result["resource_ids"]["slide_ids"]
        assert result["resource_ids"]["practice_guide_ids"]
        assert result["resource_ids"]["test_item_ids"]
        assert result["scene_action_proof"]
        assert result["review_report_id"] > 0
        assert len(result["canonical_evidence"]) == 2
        receipt = result["competition_evidence_coverage"]
        assert receipt["status"] == "covered"
        assert len(receipt["initial_refs"]) == 1
        assert len(receipt["supplemental_refs"]) == 1
        assert len(receipt["effective_refs"]) == 2
        assert len(receipt["receipt_sha256"]) == 64
        assert "content" not in receipt
        assert "excerpt" not in receipt
        assert db.scalar(select(func.count()).select_from(CourseSlide)) > 0
        assert db.scalar(select(func.count()).select_from(CourseTestItem)) > 0
        assert db.scalar(select(func.count()).select_from(ReviewReport)) == 1
        assert db.scalar(select(func.count()).select_from(CourseKnowledgePointMapping)) > 0
        assert db.scalar(select(func.count()).select_from(QuestionKnowledgePointMapping)) > 0
        assert {
            revision.execution_mode
            for revision in db.scalars(select(TypedContentBlockRevision)).all()
        } == {"real_provider"}
        assert {
            revision.provider_role
            for revision in db.scalars(select(TypedContentBlockRevision)).all()
        } == {"generation"}
        assert {
            revision.data_scope
            for revision in db.scalars(select(TypedContentBlockRevision)).all()
        } == {"demo"}
        assert {scene.data_scope for scene in db.scalars(select(Scene)).all()} == {"demo"}
        assert {
            action.data_scope for action in db.scalars(select(SceneAction)).all()
        } == {"demo"}
        assert {
            action.execution_mode for action in db.scalars(select(SceneAction)).all()
        } == {"real_provider"}
        assert not db.scalars(
            select(CourseKnowledgePointMapping).where(
                CourseKnowledgePointMapping.data_scope == "formal"
            )
        ).all()
        assert db.scalar(select(func.count()).select_from(IndexChunkMaterialization)) == 0
        assert not db.scalars(
            select(QuestionKnowledgePointMapping).where(
                QuestionKnowledgePointMapping.data_scope == "formal"
            )
        ).all()
    finally:
        db.close()
        Base.metadata.drop_all(engine)


def test_materialization_replays_assessment_evidence_before_package_or_writes(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Assessment evidence must be replayed before any package can be written."""

    from app.services import competition_materialization_service as service

    db, engine = _db()
    try:
        task, goal, course, context = _seed_input(db)
        replay_calls: list[dict[str, object]] = []
        original_builder = service.build_rag_package_from_agent_outputs

        def fake_replay(*_args: object, **kwargs: object) -> dict[str, object]:
            replay_calls.append(dict(kwargs))
            return {"status": "verified"}

        def guarded_builder(*args: object, **kwargs: object):
            assert len(replay_calls) == 1
            return original_builder(*args, **kwargs)

        monkeypatch.setattr(
            service,
            "verify_competition_assessment_evidence",
            fake_replay,
        )
        monkeypatch.setattr(
            service,
            "build_rag_package_from_agent_outputs",
            guarded_builder,
        )

        service.materialize_competition_demo_artifacts(
            db,
            task=task,
            goal=goal,
            course=course,
            context=context,
        )

        assert len(replay_calls) == 1
        assert db.scalar(select(func.count()).select_from(CourseSlide)) > 0
    finally:
        db.close()
        Base.metadata.drop_all(engine)


@pytest.mark.parametrize(
    "mutation",
    [
        "missing_receipt",
        "receipt_hash",
        "top_used_union",
        "top_reference_union",
        "quiz_used_ids",
        "short_answer_used_ids",
        "practice_used_ids",
        "item_reference_identity",
        "receipt_effective_identity",
        "receipt_support_claim",
    ],
)
def test_materialization_rejects_assessment_evidence_drift_before_package_or_writes(
    monkeypatch: pytest.MonkeyPatch,
    mutation: str,
) -> None:
    from app.services import competition_materialization_service as service

    db, engine = _db()
    try:
        task, goal, course, context = _seed_input(db)
        assessment = deepcopy(context["practice_test"]["assessment"])
        receipt = deepcopy(assessment["competition_assessment_evidence"])
        unrelated_chunk_id = "knowledge://competition-rag/unrelated"

        if mutation == "missing_receipt":
            assessment.pop("competition_assessment_evidence")
        elif mutation == "receipt_hash":
            receipt["receipt_sha256"] = "0" * 64
            assessment["competition_assessment_evidence"] = receipt
        elif mutation == "top_used_union":
            assessment["used_chunk_ids"].append(unrelated_chunk_id)
        elif mutation == "top_reference_union":
            assessment["knowledge_references"] = assessment[
                "knowledge_references"
            ][:-1]
        elif mutation == "quiz_used_ids":
            assessment["quiz_questions"][0]["used_chunk_ids"].append(
                unrelated_chunk_id
            )
        elif mutation == "short_answer_used_ids":
            assessment["short_answer_questions"][0]["used_chunk_ids"].append(
                unrelated_chunk_id
            )
        elif mutation == "practice_used_ids":
            assessment["practice_tasks"][0]["used_chunk_ids"].append(
                unrelated_chunk_id
            )
        elif mutation == "item_reference_identity":
            assessment["quiz_questions"][0]["knowledge_references"][0][
                "content_sha256"
            ] = "f" * 64
        elif mutation == "receipt_effective_identity":
            receipt["effective_refs"][0]["chunk_version"] = "f" * 64
            assessment["competition_assessment_evidence"] = (
                _reseal_assessment_receipt(receipt)
            )
        elif mutation == "receipt_support_claim":
            receipt["item_bindings"][0]["selected_refs"][0][
                "supported_tags"
            ] = []
            assessment["competition_assessment_evidence"] = (
                _reseal_assessment_receipt(receipt)
            )
        else:  # pragma: no cover - exhaustive parameter guard
            raise AssertionError(f"unsupported mutation: {mutation}")
        context["practice_test"] = {"assessment": assessment}

        def fail_if_package_built(*_args: object, **_kwargs: object):
            raise AssertionError("package build must follow assessment replay")

        monkeypatch.setattr(
            service,
            "build_rag_package_from_agent_outputs",
            fail_if_package_built,
        )

        with pytest.raises(
            service.CompetitionMaterializationRejected,
            match="competition_assessment_evidence_receipt_invalid",
        ):
            service.materialize_competition_demo_artifacts(
                db,
                task=task,
                goal=goal,
                course=course,
                context=context,
            )

        assert db.scalar(select(func.count()).select_from(CourseSlide)) == 0
        assert db.scalar(select(func.count()).select_from(CourseTestItem)) == 0
        assert db.scalar(select(func.count()).select_from(ReviewReport)) == 0
        assert db.scalar(select(func.count()).select_from(TypedContentBlockRevision)) == 0
    finally:
        db.close()
        Base.metadata.drop_all(engine)


def test_materialization_rejects_pointer_drift_before_nested_writes() -> None:
    from app.services.competition_materialization_service import (
        CompetitionMaterializationRejected,
        materialize_competition_demo_artifacts,
    )

    db, engine = _db()
    try:
        task, goal, course, context = _seed_input(db)
        pointer = db.scalar(
            select(KnowledgeIndexPointer).where(
                KnowledgeIndexPointer.index_key == "competition-keyword-v1"
            )
        )
        assert pointer is not None
        pointer.revision += 1
        db.flush()

        with pytest.raises(
            CompetitionMaterializationRejected,
            match="competition_knowledge_authority_drift",
        ):
            materialize_competition_demo_artifacts(
                db,
                task=task,
                goal=goal,
                course=course,
                context=context,
            )

        assert db.scalar(select(func.count()).select_from(CourseSlide)) == 0
        assert db.scalar(select(func.count()).select_from(ReviewReport)) == 0
    finally:
        db.close()
        Base.metadata.drop_all(engine)


@pytest.mark.parametrize("mutation", ["hash", "missing_tag"])
def test_materialization_rejects_tampered_coverage_receipt_before_nested_writes(
    mutation: str,
) -> None:
    from app.services.competition_materialization_service import (
        CompetitionMaterializationRejected,
        materialize_competition_demo_artifacts,
    )

    db, engine = _db()
    try:
        task, goal, course, context = _seed_input(db)
        receipt = deepcopy(context["retrieval"]["competition_evidence_coverage"])
        if mutation == "hash":
            receipt["receipt_sha256"] = "0" * 64
        else:
            receipt["chapter_bindings"][0]["covered_tags"] = []
            receipt = _reseal_receipt(receipt)
        _replace_context_receipt(context, receipt)

        with pytest.raises(
            CompetitionMaterializationRejected,
            match="competition_planning_evidence_receipt_invalid",
        ):
            materialize_competition_demo_artifacts(
                db,
                task=task,
                goal=goal,
                course=course,
                context=context,
            )

        assert db.scalar(select(func.count()).select_from(CourseSlide)) == 0
        assert db.scalar(select(func.count()).select_from(ReviewReport)) == 0
    finally:
        db.close()
        Base.metadata.drop_all(engine)


def test_materialization_rejects_historical_chunk_outside_pinned_index() -> None:
    from app.services.competition_materialization_service import (
        CompetitionMaterializationRejected,
        materialize_competition_demo_artifacts,
    )

    db, engine = _db()
    try:
        task, goal, course, context = _seed_input(db)
        historical = _seed_historical_chunk_outside_active_index(db)
        historical_payload = _retrieved_chunk_payload(historical)
        retrieval = deepcopy(context["retrieval"])
        retrieval["retrieved_chunks"].append(historical_payload)
        receipt = deepcopy(retrieval["competition_evidence_coverage"])
        historical_ref = {
            key: historical_payload[key]
            for key in ("chunk_id", "chunk_version", "content_sha256")
        }
        receipt["supplemental_refs"].append(historical_ref)
        receipt["effective_refs"].append(historical_ref)
        receipt = _reseal_receipt(receipt)
        context["retrieval"] = retrieval
        _replace_context_receipt(context, receipt)

        with pytest.raises(
            CompetitionMaterializationRejected,
            match="competition_planning_evidence_receipt_invalid",
        ):
            materialize_competition_demo_artifacts(
                db,
                task=task,
                goal=goal,
                course=course,
                context=context,
            )

        assert db.scalar(select(func.count()).select_from(CourseSlide)) == 0
        assert db.scalar(select(func.count()).select_from(ReviewReport)) == 0
    finally:
        db.close()
        Base.metadata.drop_all(engine)


@pytest.mark.parametrize("mutation", ["raw_reasons", "persisted_reasons"])
def test_materialization_rejects_verified_chunk_with_verification_reasons(
    mutation: str,
) -> None:
    from app.services.competition_materialization_service import (
        CompetitionMaterializationRejected,
        _resolve_verified_canonical_retrieval,
    )

    db, engine = _db()
    try:
        task, goal, course, context = _seed_input(db)
        proof = {
            "binding": deepcopy(
                task.generation_options["_competition_demo"]["knowledge_binding"]
            ),
            "receipt": deepcopy(context["planning"]["competition_evidence_coverage"]),
            "retrieved_chunks": deepcopy(context["retrieval"]["retrieved_chunks"]),
        }
        if mutation == "raw_reasons":
            proof["retrieved_chunks"][0]["verification_reasons"] = [
                "synthetic-verification-conflict"
            ]
        else:
            chunk_id = context["retrieval"]["retrieved_chunks"][0]["chunk_id"]
            # Canonical rows are ORM-immutable.  A Core update simulates a
            # corrupted/imported historical row so read-side replay is still
            # proven fail-closed.
            db.execute(
                update(CanonicalChunk)
                .where(CanonicalChunk.chunk_id == chunk_id)
                .values(verification_reasons=["synthetic-verification-conflict"])
            )
            db.flush()
            db.expire_all()

        with pytest.raises(
            CompetitionMaterializationRejected,
            match="competition_materialization_canonical_retrieval_required",
        ):
            _resolve_verified_canonical_retrieval(
                db,
                task=task,
                planning=context["planning"],
                proof=proof,
            )

        assert db.scalar(select(func.count()).select_from(CourseSlide)) == 0
        assert db.scalar(select(func.count()).select_from(CourseTestItem)) == 0
        assert db.scalar(select(func.count()).select_from(ReviewReport)) == 0
    finally:
        db.close()
        Base.metadata.drop_all(engine)


@pytest.mark.parametrize("repair_count", [1, 6])
def test_materialization_accepts_bounded_accounted_model_repairs(
    repair_count: int,
) -> None:
    from app.services.competition_materialization_service import (
        materialize_competition_demo_artifacts,
    )

    db, engine = _db()
    try:
        task, goal, course, context = _seed_input(db)
        assessment_log = db.scalar(
            select(AgentLog).where(
                AgentLog.task_id == task.id,
                AgentLog.agent_key == "practice_test",
            )
        )
        assert assessment_log is not None
        output_data = dict(assessment_log.output_data or {})
        agent_meta = dict(output_data.get("_agent_meta") or {})
        agent_meta["repair_count"] = repair_count
        output_data["_agent_meta"] = agent_meta
        assessment_log.output_data = output_data
        task.model_repair_count = repair_count
        db.flush()

        result = materialize_competition_demo_artifacts(
            db,
            task=task,
            goal=goal,
            course=course,
            context=context,
        )

        assert result["model_repair_count"] == repair_count
    finally:
        db.close()
        Base.metadata.drop_all(engine)


def test_materialization_preserves_startable_quality_advisories(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.schemas.personalized_rag import RagQualityGateResult
    from app.services import competition_materialization_service as service

    db, engine = _db()
    try:
        task, goal, course, context = _seed_input(db)
        monkeypatch.setattr(
            service,
            "evaluate_personalized_rag_quality",
            lambda *_args, **_kwargs: RagQualityGateResult(
                status="warning",
                can_start=True,
                warning_codes=["limited_error_variety"],
                message="Optional diversity advisory",
            ),
        )

        result = service.materialize_competition_demo_artifacts(
            db,
            task=task,
            goal=goal,
            course=course,
            context=context,
        )

        assert course.review_status == "approved"
        assert result["materialization_quality"]["status"] == "warning"
        assert result["materialization_quality"]["warning_codes"] == [
            "limited_error_variety"
        ]
    finally:
        db.close()
        Base.metadata.drop_all(engine)


@pytest.mark.parametrize(
    ("raw_repair_count", "task_repair_count", "task_repair_limit"),
    [
        (1, 0, 6),
        (0, 1, 6),
        (7, 7, 7),
        (None, 0, 6),
    ],
)
def test_materialization_rejects_unaccounted_or_invalid_model_repair(
    raw_repair_count: object,
    task_repair_count: int,
    task_repair_limit: int,
) -> None:
    from app.services.competition_materialization_service import (
        CompetitionMaterializationRejected,
        _assert_real_llm_generation,
    )

    db, engine = _db()
    try:
        task, _goal, _course, _context = _seed_input(db)
        assessment_log = db.scalar(
            select(AgentLog).where(
                AgentLog.task_id == task.id,
                AgentLog.agent_key == "practice_test",
            )
        )
        assert assessment_log is not None
        output_data = dict(assessment_log.output_data or {})
        agent_meta = dict(output_data.get("_agent_meta") or {})
        agent_meta["repair_count"] = raw_repair_count
        output_data["_agent_meta"] = agent_meta
        assessment_log.output_data = output_data
        task.model_repair_count = task_repair_count
        task.model_repair_limit = task_repair_limit
        db.flush()

        with pytest.raises(
            CompetitionMaterializationRejected,
            match="competition_materialization_real_llm_required",
        ):
            _assert_real_llm_generation(db, task=task)
    finally:
        db.close()
        Base.metadata.drop_all(engine)


def test_orchestrator_bridge_uses_competition_materializer_without_duplicate_preview_rows() -> None:
    """A marked competition task must bypass the old preview persistence branch."""

    from app.agents.mock_orchestrator import _persist_generation_artifacts

    db, engine = _db()
    try:
        task, goal, _unused_course, context = _seed_input(db)
        # The production finalizer supplies a fresh course shell and only links
        # result_course_id after this function returns.
        task.result_course_id = None

        course = _persist_generation_artifacts(
            db,
            task=task,
            goal=goal,
            context=context,
        )
        db.flush()

        assert course.id is not None
        assert db.scalar(select(func.count()).select_from(CourseSlide)) > 0
        assert db.scalar(select(func.count()).select_from(CourseTestItem)) > 0
        assert db.scalar(select(func.count()).select_from(TypedContentBlockRevision)) > 0
        assert db.scalar(select(func.count()).select_from(Scene)) > 0
        assert db.scalar(select(func.count()).select_from(SceneAction)) > 0
        assert db.scalar(select(func.count()).select_from(UserCourse)) == 1
        # Only materialize_competition_demo_artifacts may create the report;
        # the legacy preview branch would add a second report here.
        assert db.scalar(select(func.count()).select_from(ReviewReport)) == 1
        review = context["review"]
        generation = context["course_generation"]
        assert review["review_report_id"] > 0
        assert generation["competition_materialization"]["formal_gate"] == "NOT_VERIFIED"
        assert generation["competition_materialization"]["scene_action_proof"]
    finally:
        db.close()
        Base.metadata.drop_all(engine)


@pytest.mark.parametrize(
    ("mutation", "reason"),
    [
        ("missing_canonical", "competition_planning_evidence_receipt_invalid"),
        ("seed_stage", "competition_materialization_real_llm_required"),
        ("formal_variant", "competition_materialization_preview_variant_required"),
        ("non_demo_provenance", "competition_materialization_demo_scope_required"),
        ("completed_task", "competition_materialization_task_not_finalizing"),
        ("invalid_package", "competition_assessment_evidence_receipt_invalid"),
        (
            "missing_artifact_citation",
            "competition_materialization_artifact_citation_required",
        ),
        ("decision_hold", "competition_materialization_decision_not_accepted"),
        ("persona_mismatch", "competition_materialization_persona_mismatch"),
        ("review_warning", "competition_materialization_review_not_approved"),
    ],
)
def test_materialization_rejects_untrusted_inputs_before_writing_artifacts(
    mutation: str,
    reason: str,
) -> None:
    from app.services.competition_materialization_service import (
        CompetitionMaterializationRejected,
        materialize_competition_demo_artifacts,
    )

    db, engine = _db()
    try:
        task, goal, course, context = _seed_input(db)
        if mutation == "missing_canonical":
            context["retrieval"] = {**context["retrieval"], "retrieved_chunks": []}
        elif mutation == "seed_stage":
            log = db.scalar(select(AgentLog).where(AgentLog.agent_key == "planning"))
            assert log is not None
            log.output_data = {
                "_agent_meta": {**log.output_data["_agent_meta"], "source": "seed"}
            }
        elif mutation == "formal_variant":
            task.generation_options = {
                **task.generation_options,
                "generation_mode": "full",
                "course_variant": "formal",
            }
        elif mutation == "non_demo_provenance":
            task.generation_options = {
                **task.generation_options,
                "_competition_demo": {
                    **task.generation_options["_competition_demo"],
                    "data_scope": "formal",
                },
            }
        elif mutation == "completed_task":
            task.status = "completed"
        elif mutation == "invalid_package":
            broken = deepcopy(context["practice_test"])
            broken["assessment"] = {
                **broken["assessment"],
                "quiz_questions": [],
            }
            context["practice_test"] = broken
        elif mutation == "missing_artifact_citation":
            broken = deepcopy(context["course_generation"])
            broken["chapter_contents"][0].pop("knowledge_references")
            context["course_generation"] = broken
        elif mutation == "decision_hold":
            context["decision"] = {**context["decision"], "accepted": False, "verdict": "hold"}
        elif mutation == "persona_mismatch":
            task.generation_options = {
                **task.generation_options,
                "_competition_demo": {
                    **task.generation_options["_competition_demo"],
                    "persona": "backend_developer",
                },
            }
        elif mutation == "review_warning":
            context["review"] = {
                **context["review"],
                "quality_status": "warning",
                "risk_level": "medium",
            }

        with pytest.raises(CompetitionMaterializationRejected, match=reason):
            materialize_competition_demo_artifacts(
                db,
                task=task,
                goal=goal,
                course=course,
                context=context,
            )
        db.flush()
        assert db.scalar(select(func.count()).select_from(CourseSlide)) == 0
        assert db.scalar(select(func.count()).select_from(ReviewReport)) == 0
    finally:
        db.close()
        Base.metadata.drop_all(engine)
