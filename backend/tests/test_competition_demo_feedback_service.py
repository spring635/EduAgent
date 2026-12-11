"""Regression contracts for the competition-local synthetic-feedback bridge.

The bridge is deliberately a server-side, deterministic fixture operation.  It
does not construct a Provider client: it can only turn an already-completed
real-provider competition task into a clearly-labelled *synthetic fixture*
feedback event and a demo-only learning projection.
"""

from __future__ import annotations

from datetime import UTC, datetime
from hashlib import sha256
import json

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

import app.models  # noqa: F401 - register all mapped foreign-key targets
from app.db.base import Base
from app.models.course import Course, CourseTestItem, LearningPath
from app.models.generation import AgentLog, GenerationTask, LearningGoal
from app.models.knowledge import CanonicalChunk, DocumentVersion, KnowledgeDocument
from app.models.mastery import (
    KnowledgePoint,
    LearningEventTruth,
    QuestionKnowledgePointMapping,
)
from app.models.multi_agent import MultiAgentArbitration, MultiAgentTask
from app.models.profile import LearnerProfile
from app.models.task7 import LearningEvent, LearningRecommendation, TutorGroundingReceipt, TutorRequest
from app.models.user import UserAccount
from app.services.canonical_hash_service import canonical_sha256
from app.services.competition_assessment_evidence_service import (
    COMPETITION_ASSESSMENT_EVIDENCE_CONTRACT_VERSION,
    seal_competition_assessment_evidence_receipt,
)
from app.services.competition_planning_evidence_service import (
    COMPETITION_PLANNING_EVIDENCE_CONTRACT_VERSION,
    seal_competition_planning_evidence_receipt,
)
from app.services.generation_source_service import CONTRACT_VERSION, REQUIRED_LLM_STAGES


COMPETITION_KNOWLEDGE_BASE_ID = "eduagent-competition-rag-demo"
COMPETITION_FIXTURE_VERSION = "competition-rag-v1"
COMPETITION_FIXTURE_FAMILY = "competition-rag-synthetic-fixture"
COMPETITION_PERSONA = "beginner_student"
_TEST_CHUNK_SUPPORT: dict[int, tuple[str, str]] = {
    1: ("source_attribution_display", "实际引用 可追溯"),
    2: ("rag_overview", "检索增强生成 资料不足"),
    3: ("document_loading", "资料 登记"),
    4: ("text_chunking", "切分 标题路径"),
    5: ("vector_embedding", "向量检索 索引版本"),
    6: ("retrieval", "检索 候选片段"),
    7: ("prompt_assembly", "受控资料 组织回答"),
    8: ("answer_generation", "生成 受约束内容"),
    9: ("effect_evaluation", "指标 分子 分母"),
    10: ("service_deployment", "API 错误处理 部署"),
    11: ("knowledge_operations", "索引 发布 审计"),
}


def _db() -> tuple[Session, object]:
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, class_=Session, future=True)(), engine


def _live_stage_meta(
    stage_code: str,
    *,
    attempts: int = 1,
    repairs: int = 0,
) -> dict[str, object]:
    return {
        "contract_version": CONTRACT_VERSION,
        "stage_code": stage_code,
        "source": "llm",
        "execution_mode": "live",
        "model_provider": "openai_compatible",
        "model_name": "competition-test-model",
        "attempt_count": attempts,
        "final_attempt_count": attempts,
        "retry_count": 0,
        "repair_count": repairs,
        "fallback_used": False,
        "fallback_reason": "",
        "output_complete": True,
        "contributes_to_result": True,
        "synthetic_trace": False,
    }


def _seed_chunk(db: Session) -> CanonicalChunk:
    document = KnowledgeDocument(
        knowledge_base_id=COMPETITION_KNOWLEDGE_BASE_ID,
        document_key="competition-rag-feedback-guide",
        source_path="01-rag-foundations-and-citations.md",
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
        version_key="competition-rag-v1:feedback-guide",
        source_version="competition-rag-v1:feedback-guide",
        source_sha256="c" * 64,
        source_snapshot=b"# RAG foundations\n",
        source_size_bytes=18,
        media_type="text/markdown",
        parser_contract_version="parser.v1",
        parser_name="markdown",
        parser_version="markdown-v1",
        chunk_contract_version="chunk.v1",
        parse_status="parsed",
        execution_mode="offline_rule",
        provider_role="none",
        data_scope="demo",
    )
    db.add(version)
    db.flush()
    chunk = CanonicalChunk(
        document_version_id=version.id,
        knowledge_base_id=document.knowledge_base_id,
        knowledge_base_version=COMPETITION_FIXTURE_VERSION,
        data_scope="demo",
        chunk_id="knowledge://competition-rag/foundations-001",
        chunk_version="a" * 64,
        identity_version="canonical-chunk-id.v1",
        source_path=document.source_path,
        source_version=version.source_version,
        parser_version=version.parser_version,
        chunk_contract_version="chunk.v1",
        sequence_no=1,
        heading_path=["RAG foundations", "Canonical citations"],
        occurrence_index=1,
        source_locator={"line_start": 1, "line_end": 1},
        content=_TEST_CHUNK_SUPPORT[1][1],
        excerpt=_TEST_CHUNK_SUPPORT[1][1],
        content_sha256="b" * 64,
        metadata_payload={
            "document_title": document.title,
            "heading": "Canonical citations",
            "knowledge_tags": ["source_attribution_display"],
        },
        verification_status="verified",
        verification_reasons=[],
    )
    db.add(chunk)
    db.flush()
    return chunk


def _assessment_reference(chunk: CanonicalChunk) -> dict[str, object]:
    metadata = (
        dict(chunk.metadata_payload)
        if isinstance(chunk.metadata_payload, dict)
        else {}
    )
    heading_path = [str(value) for value in chunk.heading_path or []]
    document_title = str(
        metadata.get("document_title")
        or (heading_path[0] if heading_path else chunk.source_path)
    )
    heading = str(
        metadata.get("heading")
        or (heading_path[-1] if heading_path else "")
    )
    return {
        "knowledge_base_id": chunk.knowledge_base_id,
        "knowledge_base_version": chunk.knowledge_base_version,
        "chunk_id": chunk.chunk_id,
        "chunk_version": chunk.chunk_version,
        "title": heading or document_title,
        "document_title": document_title,
        "source_path": chunk.source_path,
        "heading_path": list(chunk.heading_path or []),
        "occurrence_index": chunk.occurrence_index,
        "parser_version": chunk.parser_version,
        "source_version": chunk.source_version,
        "content_sha256": chunk.content_sha256,
        "verification_status": "verified",
        "verification_reasons": [],
        "knowledge_tags": [
            str(value) for value in metadata.get("knowledge_tags") or []
        ],
        "excerpt": chunk.excerpt,
    }


def _identity_ref(chunk: CanonicalChunk) -> dict[str, str]:
    return {
        "chunk_id": chunk.chunk_id,
        "chunk_version": chunk.chunk_version,
        "content_sha256": chunk.content_sha256,
    }


def _planning_evidence_receipt(
    chunks: list[CanonicalChunk],
) -> dict[str, object]:
    required_tags = [
        _TEST_CHUNK_SUPPORT[chunk.sequence_no][0] for chunk in chunks
    ]
    return seal_competition_planning_evidence_receipt(
        {
            "contract_version": COMPETITION_PLANNING_EVIDENCE_CONTRACT_VERSION,
            "status": "covered",
            "required_tags": required_tags,
            "covered_tags": sorted(required_tags),
            "missing_tags": [],
            "effective_refs": [_identity_ref(chunk) for chunk in chunks],
        }
    )


def _build_assessment_evidence(
    chunks: list[CanonicalChunk],
) -> dict[str, object]:
    if not chunks:
        raise AssertionError("test assessment evidence requires chunks")
    groups = [
        chunks[:1],
        chunks[1:5] or chunks[:1],
        chunks[5:8] or chunks[:1],
        chunks[8:10] or chunks[:1],
        chunks[10:11] or chunks[:1],
    ]
    specifications = (
        (
            "quiz",
            "quiz_questions",
            "question_id",
            "quiz-1",
            "concept_understanding",
        ),
        (
            "quiz",
            "quiz_questions",
            "question_id",
            "quiz-2",
            "implementation_configuration",
        ),
        ("quiz", "quiz_questions", "question_id", "quiz-3", "troubleshooting"),
        (
            "short_answer",
            "short_answer_questions",
            "question_id",
            "short-1",
            "effect_evaluation",
        ),
        ("practice", "practice_tasks", "task_id", "practice-1", "effect_evaluation"),
    )
    assessment: dict[str, object] = {
        "source": "llm",
        "fallback_used": False,
        "knowledge_insufficient": False,
        "quiz_questions": [],
        "short_answer_questions": [],
        "practice_tasks": [],
    }
    item_bindings: list[dict[str, object]] = []
    effective_chunks: list[CanonicalChunk] = []
    item_hashes: list[dict[str, object]] = []
    for specification, selected in zip(specifications, groups, strict=True):
        item_type, collection_key, id_key, item_id, dimension = specification
        knowledge_tags = [
            _TEST_CHUNK_SUPPORT[chunk.sequence_no][0] for chunk in selected
        ]
        used_chunk_ids = [chunk.chunk_id for chunk in selected]
        item = {
            id_key: item_id,
            "assessment_dimension": dimension,
            "knowledge_tags": knowledge_tags,
            "used_chunk_ids": used_chunk_ids,
            "knowledge_references": [
                _assessment_reference(chunk) for chunk in selected
            ],
            "knowledge_insufficient": False,
        }
        collection = assessment[collection_key]
        assert isinstance(collection, list)
        collection.append(item)
        item_bindings.append(
            {
                "item_type": item_type,
                "item_id": item_id,
                "required_tags": knowledge_tags,
                "covered_tags": sorted(knowledge_tags),
                "missing_tags": [],
                "selected_refs": [
                    {
                        **_identity_ref(chunk),
                        "supported_tags": [
                            _TEST_CHUNK_SUPPORT[chunk.sequence_no][0]
                        ],
                    }
                    for chunk in selected
                ],
            }
        )
        item_hashes.append(
            {
                "item_type": item_type,
                "item_id": item_id,
                "knowledge_tags": knowledge_tags,
                "used_chunk_ids": used_chunk_ids,
            }
        )
        for chunk in selected:
            if chunk not in effective_chunks:
                effective_chunks.append(chunk)
    assessment["used_chunk_ids"] = [chunk.chunk_id for chunk in effective_chunks]
    assessment["knowledge_references"] = [
        _assessment_reference(chunk) for chunk in effective_chunks
    ]
    assessment["competition_assessment_evidence"] = (
        seal_competition_assessment_evidence_receipt(
            {
                "contract_version": COMPETITION_ASSESSMENT_EVIDENCE_CONTRACT_VERSION,
                "status": "covered",
                "planning_receipt_sha256": _planning_evidence_receipt(chunks)[
                    "receipt_sha256"
                ],
                "assessment_items_sha256": canonical_sha256(item_hashes),
                "required_tags": sorted(
                    {
                        _TEST_CHUNK_SUPPORT[chunk.sequence_no][0]
                        for chunk in effective_chunks
                    }
                ),
                "covered_tags": sorted(
                    {
                        _TEST_CHUNK_SUPPORT[chunk.sequence_no][0]
                        for chunk in effective_chunks
                    }
                ),
                "missing_tags": [],
                "effective_refs": [
                    _identity_ref(chunk) for chunk in effective_chunks
                ],
                "item_bindings": item_bindings,
            }
        )
    )
    return assessment


def _reseal_assessment_receipt(assessment: dict[str, object]) -> None:
    receipt = assessment.get("competition_assessment_evidence")
    assert isinstance(receipt, dict)
    assessment["competition_assessment_evidence"] = (
        seal_competition_assessment_evidence_receipt(receipt)
    )


def _item_contract(item: CourseTestItem) -> tuple[str, str | None, str, str]:
    reference = str(item.answer or "").strip()
    return (
        sha256(item.question.encode("utf-8")).hexdigest(),
        sha256(reference.encode("utf-8")).hexdigest() if reference else None,
        sha256(
            json.dumps(
                {
                    "question_type": str(item.question_type or ""),
                    "options": item.options if isinstance(item.options, list) else [],
                    "score": item.score,
                },
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest(),
        "option_match"
        if str(item.question_type or "").strip() in {"single_choice", "multiple_choice"}
        else "automatic_exact",
    )


def _safe_call_records(*, repair_count: int = 0) -> list[dict[str, object]]:
    calls: list[dict[str, object]] = []
    phases = (
        ("proposal", "diagnosis"),
        ("proposal", "planning"),
        ("proposal", "review"),
        ("critique", "diagnosis"),
        ("critique", "planning"),
        ("critique", "review"),
        ("vote", "diagnosis"),
        ("vote", "planning"),
        ("vote", "review"),
        ("arbitration", "arbitrator"),
    )
    for position, (phase, role) in enumerate(phases, start=1):
        protocol_action_id = f"action-{position:02d}"
        calls.append(
            {
                "participant_call_id": f"call-{position:02d}",
                "logical_call_id": f"competition:feedback:{position:02d}",
                "protocol_action_id": protocol_action_id,
                "invocation_kind": "initial",
                "phase": phase,
                "participant_role": role,
                "outcome": "response_received",
                "failure_code": None,
                "provider": "openai_compatible",
                "model": "competition-test-model",
                "response_sha256": f"{position:064x}",
                "usage": {
                    "usage_complete": True,
                    "input_tokens": 10,
                    "output_tokens": 5,
                    "total_tokens": 15,
                },
                "attempt_count": 1,
                "retry_count": 0,
                "fallback_used": False,
            }
        )
        if position <= repair_count:
            calls.append(
                {
                    "participant_call_id": f"call-{position:02d}-repair",
                    "logical_call_id": f"competition:feedback:{position:02d}:repair",
                    "protocol_action_id": protocol_action_id,
                    "invocation_kind": "repair",
                    "phase": phase,
                    "participant_role": role,
                    "outcome": "response_received",
                    "failure_code": None,
                    "provider": "openai_compatible",
                    "model": "competition-test-model",
                    "response_sha256": f"{position + 100:064x}",
                    "usage": {
                        "usage_complete": True,
                        "input_tokens": 8,
                        "output_tokens": 4,
                        "total_tokens": 12,
                    },
                    "attempt_count": 1,
                    "retry_count": 0,
                    "fallback_used": False,
                }
            )
    return calls


def _seed_completed_demo_task(
    db: Session,
    *,
    model_repair_count: int = 0,
    multi_agent_repair_count: int = 0,
) -> tuple[GenerationTask, Course, CanonicalChunk, QuestionKnowledgePointMapping]:
    user = UserAccount(
        username="competition-feedback-user",
        password_hash="x",
        role="user",
        status="active",
    )
    db.add(user)
    db.flush()
    goal = LearningGoal(
        user_id=user.id,
        raw_input="Learn RAG foundations through a local grounded demo",
        domain="RAG",
        topic="RAG",
        target_depth="beginner",
        intent_type="competition_synthetic_fixture",
        confirmed=True,
    )
    profile = LearnerProfile(
        user_id=user.id,
        major=COMPETITION_PERSONA,
        learning_goal=goal.raw_input,
        learning_preference={
            "_profile_meta": {
                "fixture_family": COMPETITION_FIXTURE_FAMILY,
                "fixture_profile_id": "competition-beginner-v1",
                "fixture_version": COMPETITION_FIXTURE_VERSION,
                "competition_synthetic_fixture": True,
                "data_classification": "synthetic_only",
            }
        },
        current_level="beginner",
        ability_scores={},
        weak_points=[],
        strong_points=[],
        recommended_difficulty="beginner",
        profile_source="seed",
    )
    db.add_all((goal, profile))
    db.flush()
    task = GenerationTask(
        user_id=user.id,
        learning_goal_id=goal.id,
        status="completed",
        current_stage="completed",
        generation_options={
            "generation_mode": "project_fast",
            "course_variant": "preview",
            "_competition_demo": {
                "contract_version": "eduagent.competition-demo.v1",
                "data_scope": "demo",
                "fixture_family": COMPETITION_FIXTURE_FAMILY,
                "fixture_version": COMPETITION_FIXTURE_VERSION,
                "session_id": "competition-local-test-001",
                "persona": COMPETITION_PERSONA,
            },
        },
        provider_request_count=16 + model_repair_count + multi_agent_repair_count,
        provider_request_limit=24,
        model_repair_count=model_repair_count + multi_agent_repair_count,
        model_repair_limit=6,
    )
    db.add(task)
    db.flush()
    course = Course(
        user_id=user.id,
        generation_task_id=task.id,
        title="Competition-local RAG course",
        domain="RAG",
        topic="RAG",
        status="published",
        review_status="approved",
    )
    db.add(course)
    db.flush()
    task.result_course_id = course.id
    db.add(
        LearningPath(
            user_id=user.id,
            course_id=course.id,
            path_nodes=[],
            next_recommendation="continue",
        )
    )

    chunk = _seed_chunk(db)
    point = KnowledgePoint(
        namespace="rag",
        knowledge_key="canonical_citation",
        label="Canonical citation",
        data_scope="demo",
        version=1,
        status="active",
    )
    item = CourseTestItem(
        course_id=course.id,
        question_type="single_choice",
        question="Which evidence may support a RAG answer?",
        options=[{"key": "a", "text": "verified canonical chunks"}],
        answer="a",
        explanation="",
        knowledge_tags={
            "contract_version": "phase4.rag.v1",
            "learner_segment": "beginner",
            "resource_source": "real_llm",
            "assessment_title": "RAG assessment",
            "item_id": "quiz-1",
            "assessment_dimension": "concept_understanding",
            "knowledge_tags": ["source_attribution_display"],
            "difficulty": "foundational",
            "expected_capability": "identify verified evidence",
        },
        difficulty="beginner",
        score=1,
    )
    db.add_all((point, item))
    db.flush()
    question_hash, reference_hash, scoring_hash, grading_mode = _item_contract(item)
    mapping = QuestionKnowledgePointMapping(
        course_id=course.id,
        course_test_item_id=item.id,
        knowledge_point_id=point.id,
        data_scope="demo",
        mapping_version=1,
        weight=1.0,
        question_sha256=question_hash,
        reference_answer_sha256=reference_hash,
        scoring_rule_sha256=scoring_hash,
        grading_mode=grading_mode,
        review_status="approved",
    )
    db.add(mapping)
    db.flush()

    multi_task = MultiAgentTask(
        generation_task_id=task.id,
        state="FINALIZED",
        current_round=1,
        idempotency_key="competition-multi-agent-feedback",
        max_rounds=1,
        budget_used=10,
        budget_limit=10,
        data_scope="demo",
        execution_mode="real_provider",
        provider_role="generation",
    )
    db.add(multi_task)
    db.flush()
    arbitration = MultiAgentArbitration(
        task_id=multi_task.id,
        arbitration_id="competition-feedback-arbitration",
        round=1,
        consumed_proposal_ids=["proposal-1", "proposal-2", "proposal-3"],
        consumed_critique_ids=["critique-1", "critique-2", "critique-3"],
        consumed_vote_ids=["vote-1", "vote-2", "vote-3"],
        input_complete=True,
        verdict="accept",
        reason="all required evidence is supported",
        rule_basis=["canonical_evidence"],
        can_start_learning=True,
        data_scope="demo",
        execution_mode="real_provider",
        provider_role="generation",
    )
    db.add(arbitration)
    db.flush()

    evidence = [
        {
            "evidence_ref": f"canonical_chunk:{chunk.id}",
            "canonical_chunk_id": chunk.id,
            "knowledge_base_id": chunk.knowledge_base_id,
            "knowledge_base_version": chunk.knowledge_base_version,
            "chunk_id": chunk.chunk_id,
            "chunk_version": chunk.chunk_version,
            "content_sha256": chunk.content_sha256,
        }
    ]
    calls = _safe_call_records(repair_count=multi_agent_repair_count)
    trace = {
        "contract_version": "competition.multi-agent.v1",
        "multi_agent_task_id": multi_task.id,
        "generation_task_id": task.id,
        "data_scope": "demo",
        "execution_mode": "real_provider",
        "provider_role": "generation",
        "state": "FINALIZED",
        "accepted": True,
        "arbitration_id": arbitration.arbitration_id,
        "failure_code": None,
        "provider": "openai_compatible",
        "model": "competition-test-model",
        "physical_dispatches": len(calls),
        "logical_actions": 10,
        "repair_dispatches": multi_agent_repair_count,
        "calls": calls,
        "evidence": evidence,
        "evidence_sha256": canonical_sha256(
            {"contract_version": "competition.multi-agent.v1", "evidence": evidence}
        ),
        "provider_cost": {
            "cost_status": "observed",
            "physical_dispatches": len(calls),
            "actual_cost_cny_micros": 100,
        },
    }
    decision = {
        "contract_version": "competition.multi-agent.decision.v1",
        "multi_agent_task_id": multi_task.id,
        "state": "FINALIZED",
        "verdict": "accept",
        "can_start_learning": True,
        "accepted": True,
        "evidence_sha256": trace["evidence_sha256"],
        "trace_sha256": canonical_sha256(trace),
        "provider_cost": trace["provider_cost"],
    }
    stage_by_agent = {
        "diagnosis": "profile_diagnosis",
        "planning": "planning",
        "course_generation": "content_generation",
        "practice_test": "assessment",
        "review": "review",
    }
    for agent_key, stage_code in stage_by_agent.items():
        output_data = {
            "_agent_meta": _live_stage_meta(
                stage_code,
                attempts=(2 if agent_key == "practice_test" and model_repair_count else 1),
                repairs=(model_repair_count if agent_key == "practice_test" else 0),
            )
        }
        if agent_key == "course_generation":
            output_data["competition_evidence_coverage"] = (
                _planning_evidence_receipt([chunk])
            )
        if agent_key == "practice_test":
            output_data["assessment"] = _build_assessment_evidence([chunk])
        db.add(
            AgentLog(
                task_id=task.id,
                agent_key=agent_key,
                agent_name=agent_key,
                status="success",
                output_data=output_data,
            )
        )
    db.add(
        AgentLog(
            task_id=task.id,
            agent_key="decision",
            agent_name="CompetitionMultiAgentDecision",
            status="success",
            output_data={
                "competition_multi_agent": trace,
                "competition_multi_agent_decision": decision,
                "_agent_meta": _live_stage_meta(
                    "decision",
                    attempts=len(calls),
                    repairs=multi_agent_repair_count,
                ),
            },
        )
    )
    db.flush()
    return task, course, chunk, mapping


def _extend_decision_evidence(
    db: Session,
    *,
    task: GenerationTask,
    base_chunk: CanonicalChunk,
    total: int,
) -> list[CanonicalChunk]:
    chunks = [base_chunk]
    for index in range(2, total + 1):
        chunk = CanonicalChunk(
            document_version_id=base_chunk.document_version_id,
            knowledge_base_id=base_chunk.knowledge_base_id,
            knowledge_base_version=base_chunk.knowledge_base_version,
            data_scope=base_chunk.data_scope,
            chunk_id=f"knowledge://competition-rag/feedback-{index:03d}",
            chunk_version=f"{index:064x}",
            identity_version=base_chunk.identity_version,
            source_path=base_chunk.source_path,
            source_version=base_chunk.source_version,
            parser_version=base_chunk.parser_version,
            chunk_contract_version=base_chunk.chunk_contract_version,
            sequence_no=index,
            heading_path=["RAG feedback", f"Evidence {index}"],
            occurrence_index=1,
            source_locator={"line_start": index, "line_end": index},
            content=_TEST_CHUNK_SUPPORT[index][1],
            excerpt=_TEST_CHUNK_SUPPORT[index][1],
            content_sha256=f"{index + 100:064x}",
            metadata_payload={
                "document_title": "RAG feedback evidence",
                "heading": f"Evidence {index}",
                "knowledge_tags": [_TEST_CHUNK_SUPPORT[index][0]],
            },
            verification_status="verified",
            verification_reasons=[],
        )
        db.add(chunk)
        chunks.append(chunk)
    db.flush()

    decision_log = db.scalar(
        select(AgentLog).where(
            AgentLog.task_id == task.id,
            AgentLog.agent_key == "decision",
        )
    )
    assert decision_log is not None
    output = dict(decision_log.output_data or {})
    trace = dict(output["competition_multi_agent"])
    evidence = [
        {
            "evidence_ref": f"canonical_chunk:{chunk.id}",
            "canonical_chunk_id": chunk.id,
            "knowledge_base_id": chunk.knowledge_base_id,
            "knowledge_base_version": chunk.knowledge_base_version,
            "chunk_id": chunk.chunk_id,
            "chunk_version": chunk.chunk_version,
            "content_sha256": chunk.content_sha256,
        }
        for chunk in chunks
    ]
    trace["evidence"] = evidence
    trace["evidence_sha256"] = canonical_sha256(
        {"contract_version": "competition.multi-agent.v1", "evidence": evidence}
    )
    decision = dict(output["competition_multi_agent_decision"])
    decision["evidence_sha256"] = trace["evidence_sha256"]
    decision["trace_sha256"] = canonical_sha256(trace)
    output["competition_multi_agent"] = trace
    output["competition_multi_agent_decision"] = decision
    decision_log.output_data = output
    practice_log = db.scalar(
        select(AgentLog).where(
            AgentLog.task_id == task.id,
            AgentLog.agent_key == "practice_test",
        )
    )
    assert practice_log is not None
    practice_output = dict(practice_log.output_data or {})
    practice_output["assessment"] = _build_assessment_evidence(chunks)
    practice_log.output_data = practice_output
    course_generation_log = db.scalar(
        select(AgentLog).where(
            AgentLog.task_id == task.id,
            AgentLog.agent_key == "course_generation",
        )
    )
    assert course_generation_log is not None
    course_generation_output = dict(course_generation_log.output_data or {})
    course_generation_output["competition_evidence_coverage"] = (
        _planning_evidence_receipt(chunks)
    )
    course_generation_log.output_data = course_generation_output
    db.flush()
    return chunks


def test_server_owned_synthetic_feedback_projects_once_without_provider_dispatch() -> None:
    from app.services.competition_demo_feedback_service import (
        record_competition_synthetic_fixture_feedback,
    )

    db, engine = _db()
    try:
        task, course, chunk, mapping = _seed_completed_demo_task(db)

        first = record_competition_synthetic_fixture_feedback(
            db,
            generation_task_id=task.id,
        )
        second = record_competition_synthetic_fixture_feedback(
            db,
            generation_task_id=task.id,
        )
        db.flush()

        event = db.get(LearningEvent, first["learning_event_id"])
        receipt = db.get(TutorGroundingReceipt, first["grounding_receipt_id"])
        truth = db.get(LearningEventTruth, first["learning_event_truth_id"])
        recommendation = db.get(LearningRecommendation, first["recommendation_id"])
        assert first["status"] == "projected"
        assert first["feedback_kind"] == "synthetic_fixture_feedback"
        assert first["formal_gate"] == "NOT_VERIFIED"
        assert first["data_scope"] == "demo"
        assert first["course_id"] == course.id
        assert first["question_mapping_id"] == mapping.id
        assert first["canonical_chunk_ids"] == [chunk.id]
        assert second["learning_event_truth_id"] == first["learning_event_truth_id"]
        assert second["recommendation_id"] == first["recommendation_id"]
        assert event is not None
        assert event.reason == "competition_synthetic_fixture_feedback"
        assert event.event_payload["observed_value"] == "synthetic_fixture_feedback_wrong_answer"
        assert receipt is not None
        assert receipt.receipt_payload["receipt_kind"] == "synthetic_fixture_feedback"
        assert receipt.receipt_payload["used_chunk_refs"][0]["chunk_id"] == chunk.chunk_id
        assert truth is not None
        assert truth.qualification_status == "eligible"
        assert truth.execution_mode == "real_provider"
        assert truth.formal_gate_refs is None
        assert recommendation is not None and recommendation.status == "pending"
        assert db.scalar(select(func.count()).select_from(TutorRequest)) == 1
        assert db.scalar(select(func.count()).select_from(TutorGroundingReceipt)) == 1
        assert db.scalar(select(func.count()).select_from(LearningEventTruth)) == 1
        assert db.scalar(select(func.count()).select_from(LearningRecommendation)) == 1
    finally:
        db.close()
        Base.metadata.drop_all(engine)


def test_feedback_scopes_large_course_evidence_to_assessment_verified_subset() -> None:
    from app.services.competition_demo_feedback_service import (
        record_competition_synthetic_fixture_feedback,
    )

    db, engine = _db()
    try:
        task, _course, chunk, _mapping = _seed_completed_demo_task(db)
        _extend_decision_evidence(db, task=task, base_chunk=chunk, total=11)

        result = record_competition_synthetic_fixture_feedback(
            db,
            generation_task_id=task.id,
        )

        assert result["status"] == "projected"
        assert result["canonical_chunk_ids"] == [chunk.id]
        receipt = db.get(TutorGroundingReceipt, result["grounding_receipt_id"])
        assert receipt is not None
        assert [
            item["chunk_id"] for item in receipt.receipt_payload["used_chunk_refs"]
        ] == [chunk.chunk_id]
    finally:
        db.close()
        Base.metadata.drop_all(engine)


@pytest.mark.parametrize(
    "mutation",
    [
        lambda assessment: assessment.update({"fallback_used": True}),
        lambda assessment: assessment["knowledge_references"][0].update(
            {"content_sha256": "f" * 64}
        ),
        lambda assessment: assessment["quiz_questions"][0].update(
            {"used_chunk_ids": ["knowledge://competition-rag/unrelated"]}
        ),
        lambda assessment: assessment.update({"used_chunk_ids": []}),
    ],
)
def test_feedback_rejects_untrusted_assessment_evidence_before_writes(
    mutation,
) -> None:
    from app.services.competition_demo_feedback_service import (
        CompetitionDemoFeedbackRejected,
        record_competition_synthetic_fixture_feedback,
    )

    db, engine = _db()
    try:
        task, _course, _chunk, _mapping = _seed_completed_demo_task(db)
        log = db.scalar(
            select(AgentLog).where(
                AgentLog.task_id == task.id,
                AgentLog.agent_key == "practice_test",
            )
        )
        assert log is not None
        output = json.loads(json.dumps(log.output_data))
        mutation(output["assessment"])
        log.output_data = output
        db.flush()

        with pytest.raises(
            CompetitionDemoFeedbackRejected,
            match="competition_feedback_assessment_evidence_invalid",
        ):
            record_competition_synthetic_fixture_feedback(
                db,
                generation_task_id=task.id,
            )

        assert db.scalar(select(func.count()).select_from(TutorRequest)) == 0
        assert db.scalar(select(func.count()).select_from(TutorGroundingReceipt)) == 0
        assert db.scalar(select(func.count()).select_from(LearningEvent)) == 0
        assert db.scalar(select(func.count()).select_from(LearningEventTruth)) == 0
        assert db.scalar(select(func.count()).select_from(LearningRecommendation)) == 0
    finally:
        db.close()
        Base.metadata.drop_all(engine)


@pytest.mark.parametrize("repair_count", [1, 6])
def test_feedback_accepts_bounded_model_repair_in_real_generation(
    repair_count: int,
) -> None:
    from app.services.competition_demo_feedback_service import (
        record_competition_synthetic_fixture_feedback,
    )

    db, engine = _db()
    try:
        task, _course, _chunk, _mapping = _seed_completed_demo_task(
            db,
            model_repair_count=repair_count,
        )

        result = record_competition_synthetic_fixture_feedback(
            db,
            generation_task_id=task.id,
        )

        assert result["status"] == "projected"
    finally:
        db.close()
        Base.metadata.drop_all(engine)


@pytest.mark.parametrize("repair_count", [1, 2])
def test_feedback_accepts_bounded_multi_agent_schema_repairs(
    repair_count: int,
) -> None:
    from app.services.competition_demo_feedback_service import (
        record_competition_synthetic_fixture_feedback,
    )

    db, engine = _db()
    try:
        task, _course, _chunk, _mapping = _seed_completed_demo_task(
            db,
            multi_agent_repair_count=repair_count,
        )

        result = record_competition_synthetic_fixture_feedback(
            db,
            generation_task_id=task.id,
        )

        assert result["status"] == "projected"
    finally:
        db.close()
        Base.metadata.drop_all(engine)


@pytest.mark.parametrize(
    "mutate",
    [
        lambda trace: trace.update({"logical_actions": 9}),
        lambda trace: trace.update({"repair_dispatches": 0}),
        lambda trace: trace.update({"physical_dispatches": 10}),
        lambda trace: trace["calls"][1].update({"protocol_action_id": "orphan-action"}),
        lambda trace: trace["calls"][1].update({"phase": "vote"}),
        lambda trace: trace["calls"].append(dict(trace["calls"][-1])),
    ],
)
def test_feedback_rejects_multi_agent_schema_repair_trace_tampering(
    mutate: object,
) -> None:
    from app.services.competition_demo_feedback_service import (
        CompetitionDemoFeedbackRejected,
        _assert_multi_agent_call_trace,
    )

    calls = _safe_call_records(repair_count=1)
    trace: dict[str, object] = {
        "provider": "openai_compatible",
        "model": "competition-test-model",
        "physical_dispatches": len(calls),
        "logical_actions": 10,
        "repair_dispatches": 1,
        "calls": calls,
    }
    assert callable(mutate)
    mutate(trace)

    with pytest.raises(
        CompetitionDemoFeedbackRejected,
        match="competition_feedback_multi_agent_trace_invalid",
    ):
        _assert_multi_agent_call_trace(trace)


@pytest.mark.parametrize(
    ("mutation", "reason"),
    [
        ("fallback", "competition_feedback_generation_not_real_llm"),
        ("canonical", "competition_feedback_canonical_evidence_invalid"),
        ("mapping", "competition_feedback_demo_mapping_required"),
        ("profile", "competition_feedback_synthetic_profile_required"),
        ("persona", "competition_feedback_persona_mismatch"),
        ("arbitration", "competition_feedback_multi_agent_unaccepted"),
        ("trace", "competition_feedback_multi_agent_trace_invalid"),
    ],
)
def test_feedback_fails_closed_before_creating_records(
    mutation: str,
    reason: str,
) -> None:
    from app.services.competition_demo_feedback_service import (
        CompetitionDemoFeedbackRejected,
        record_competition_synthetic_fixture_feedback,
    )

    db, engine = _db()
    try:
        task, _course, _chunk, mapping = _seed_completed_demo_task(db)
        decision_log = db.scalar(
            select(AgentLog).where(
                AgentLog.task_id == task.id,
                AgentLog.agent_key == "decision",
            )
        )
        assert decision_log is not None
        if mutation == "fallback":
            planning = db.scalar(
                select(AgentLog).where(
                    AgentLog.task_id == task.id,
                    AgentLog.agent_key == "planning",
                )
            )
            assert planning is not None
            planning.output_data = {
                "_agent_meta": {**planning.output_data["_agent_meta"], "fallback_used": True}
            }
        elif mutation == "canonical":
            trace = dict(decision_log.output_data["competition_multi_agent"])
            trace["evidence"] = []
            trace["evidence_sha256"] = canonical_sha256(
                {"contract_version": "competition.multi-agent.v1", "evidence": []}
            )
            decision = dict(decision_log.output_data["competition_multi_agent_decision"])
            decision["evidence_sha256"] = trace["evidence_sha256"]
            decision["trace_sha256"] = canonical_sha256(trace)
            decision_log.output_data = {
                **decision_log.output_data,
                "competition_multi_agent": trace,
                "competition_multi_agent_decision": decision,
            }
        elif mutation == "mapping":
            mapping.review_status = "needs_review"
        elif mutation == "profile":
            profile = db.scalar(select(LearnerProfile).where(LearnerProfile.user_id == task.user_id))
            assert profile is not None
            profile.profile_source = "questionnaire"
        elif mutation == "persona":
            options = dict(task.generation_options)
            marker = dict(options["_competition_demo"])
            marker["persona"] = "knowledge_operator"
            options["_competition_demo"] = marker
            task.generation_options = options
        elif mutation == "arbitration":
            arbitration = db.scalar(select(MultiAgentArbitration))
            assert arbitration is not None
            arbitration.verdict = "hold"
            arbitration.can_start_learning = False
        elif mutation == "trace":
            decision = dict(decision_log.output_data["competition_multi_agent_decision"])
            decision["trace_sha256"] = "0" * 64
            decision_log.output_data = {
                **decision_log.output_data,
                "competition_multi_agent_decision": decision,
            }
        db.flush()

        with pytest.raises(CompetitionDemoFeedbackRejected, match=reason):
            record_competition_synthetic_fixture_feedback(
                db,
                generation_task_id=task.id,
            )
        assert db.scalar(select(func.count()).select_from(TutorRequest)) == 0
        assert db.scalar(select(func.count()).select_from(TutorGroundingReceipt)) == 0
        assert db.scalar(select(func.count()).select_from(LearningEventTruth)) == 0
        assert db.scalar(select(func.count()).select_from(LearningRecommendation)) == 0
    finally:
        db.close()
        Base.metadata.drop_all(engine)
