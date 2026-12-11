from __future__ import annotations

from typing import Any

import pytest
from pydantic import TypeAdapter, ValidationError
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.base import Base
import app.models  # noqa: F401
from app.models.task7 import TutorProviderDispatch
from app.schemas.evidence_sidecar import CanonicalChunkRef
from app.schemas.task7 import (
    RecommendationUserAction,
    TutorAnswer,
    TutorCitation,
    TutorGroundingReceipt,
)


TASK7_TABLES = {
    "tutor_session",
    "tutor_request",
    "tutor_message",
    "tutor_provider_dispatch",
    "tutor_grounding_receipt",
    "learning_event",
    "learner_weak_point",
    "learning_recommendation",
    "recommendation_action_request",
    "learning_note",
    "wrong_answer_state",
}

SHA = "a" * 64
ALT_SHA = "b" * 64
CITATION_ID = "cit_" + SHA


def test_task7_models_register_exact_minimal_tables():
    registered = {
        table_name
        for table_name in Base.metadata.tables
        if table_name in TASK7_TABLES
    }

    assert registered == TASK7_TABLES
    assert len(registered) == 11


def test_task7_metadata_creates_tables_and_key_constraints():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    try:
        Base.metadata.create_all(bind=engine)
        inspector = inspect(engine)

        assert TASK7_TABLES.issubset(set(inspector.get_table_names()))
        assert _unique_columns(inspector, "tutor_request") >= {
            ("user_id", "course_id", "client_request_id")
        }
        assert _unique_columns(inspector, "wrong_answer_state") >= {
            ("user_id", "test_submission_id", "item_id")
        }
        assert _unique_columns(inspector, "learning_event") >= {
            ("user_id", "event_type", "idempotency_key")
        }
        assert any(
            index["unique"]
            and tuple(index["column_names"]) == ("active_slot_key",)
            for index in inspector.get_indexes("tutor_provider_dispatch")
        )
        session_local = sessionmaker(bind=engine, class_=Session, future=True)
        with session_local() as db:
            assert db.connection() is not None
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_tutor_dispatch_model_exposes_single_user_active_slot_index():
    indexes = TutorProviderDispatch.__table__.indexes

    assert any(
        index.unique and tuple(column.name for column in index.columns) == (
            "active_slot_key",
        )
        for index in indexes
    )


def test_tutor_grounding_receipt_enforces_used_consumed_requested_retrieved():
    chunk = _canonical_chunk("chunk-a", SHA)
    other_chunk = _canonical_chunk("chunk-b", ALT_SHA)

    receipt = _receipt(
        retrieved=(chunk,),
        requested=(chunk,),
        consumed=(chunk,),
        used=(chunk,),
    )

    assert receipt.used_chunk_refs == (chunk,)

    with pytest.raises(ValidationError, match="used chunks must be consumed"):
        _receipt(
            retrieved=(chunk, other_chunk),
            requested=(chunk, other_chunk),
            consumed=(chunk,),
            used=(chunk, other_chunk),
        )


def test_tutor_answer_binds_factual_blocks_to_existing_verified_citation():
    citation = _citation()
    answer = TutorAnswer(
        answer="RAG 先检索材料，再把检索结果交给生成器组织回答。",
        answer_blocks=(
            {
                "block_id": "b1",
                "block_type": "factual",
                "text": "RAG 先检索材料，再把检索结果交给生成器组织回答。",
                "citation_ids": (CITATION_ID,),
            },
        ),
        answer_type="concept_explanation",
        learner_segment="beginner",
        course_id=1,
        knowledge_status="grounded",
        citations=(citation,),
        grounding_receipt_id=1,
        source="rule_fallback",
        course_source="seed",
        course_seed_family="rag-demo",
        course_seed_key="beginner",
        course_seed_version="v1",
        profile_source="questionnaire",
        fallback_used=True,
        execution_mode="deterministic",
        safe_usage={"usage_complete": False},
    )

    assert answer.citations[0].verification_status == "verified"

    with pytest.raises(ValidationError, match="grounded factual blocks require"):
        TutorAnswer(
            answer="RAG 先检索材料。",
            answer_blocks=(
                {
                    "block_id": "b1",
                    "block_type": "factual",
                    "text": "RAG 先检索材料。",
                    "citation_ids": (),
                },
            ),
            answer_type="concept_explanation",
            learner_segment="beginner",
            course_id=1,
            knowledge_status="grounded",
            citations=(citation,),
            grounding_receipt_id=1,
            source="rule_fallback",
            course_source="seed",
            profile_source="questionnaire",
            fallback_used=True,
            execution_mode="deterministic",
            safe_usage={"usage_complete": False},
        )


def test_recommendation_complete_requires_evidence_refs():
    adapter = TypeAdapter(RecommendationUserAction)

    accept_action = adapter.validate_python(
        {
            "action": "accept",
            "client_request_id": "accept-1",
            "expected_version": 1,
        }
    )
    assert accept_action.action == "accept"

    with pytest.raises(ValidationError):
        adapter.validate_python(
            {
                "action": "complete",
                "client_request_id": "complete-1",
                "expected_version": 1,
                "evidence_refs": [],
            }
        )

    complete_action = adapter.validate_python(
        {
            "action": "complete",
            "client_request_id": "complete-2",
            "expected_version": 2,
            "evidence_refs": [
                {
                    "evidence_type": "test_submission",
                    "test_submission_id": 1,
                    "item_id": "q1",
                    "measured_correct": False,
                }
            ],
        }
    )
    assert complete_action.action == "complete"
    assert len(complete_action.evidence_refs) == 1


def _unique_columns(inspector: Any, table_name: str) -> set[tuple[str, ...]]:
    return {
        tuple(constraint["column_names"])
        for constraint in inspector.get_unique_constraints(table_name)
    }


def _canonical_chunk(chunk_id: str, chunk_version: str) -> CanonicalChunkRef:
    return CanonicalChunkRef(
        knowledge_base_id="rag-demo",
        knowledge_base_version="v1",
        chunk_id=chunk_id,
        chunk_version=chunk_version,
        source_path="rag.md",
        heading_path=("RAG",),
        occurrence_index=1,
        identity_version="markdown-heading-v3",
        parser_version="markdown-heading-v3",
        source_version="doc-v1",
        content_sha256=chunk_version,
    )


def _receipt(
    *,
    retrieved: tuple[CanonicalChunkRef, ...],
    requested: tuple[CanonicalChunkRef, ...],
    consumed: tuple[CanonicalChunkRef, ...],
    used: tuple[CanonicalChunkRef, ...],
) -> TutorGroundingReceipt:
    return TutorGroundingReceipt(
        request_id=1,
        contributing_dispatch_id=None,
        contributing_attempt_no=0,
        knowledge_base_id="rag-demo",
        knowledge_base_version="v1",
        manifest_status="verified",
        retrieval_query_sha256=SHA,
        retrieved_chunk_refs=retrieved,
        requested_chunk_refs=requested,
        consumed_chunk_refs=consumed,
        used_chunk_refs=used,
        required_point_ids=("rp1",),
        point_chunk_bindings=(
            {
                "required_point_id": "rp1",
                "chunk_ids": ("chunk-a",),
            },
        ),
        grounding_context_sha256=SHA,
        final_request_sha256=SHA,
        accepted_output_sha256=SHA,
        execution_mode="deterministic",
        physical_dispatch_count=0,
        receipt_sha256=SHA,
    )


def _citation() -> TutorCitation:
    return TutorCitation(
        citation_id=CITATION_ID,
        knowledge_base_id="rag-demo",
        knowledge_base_version="v1",
        chunk_id="chunk-a",
        chunk_version=SHA,
        document_title="RAG Demo",
        source_path="rag.md",
        source_version="doc-v1",
        identity_version="markdown-heading-v3",
        heading="RAG",
        heading_path=("RAG",),
        occurrence_index=1,
        parser_version="markdown-heading-v3",
        excerpt="RAG 先检索材料，再把检索结果交给生成器组织回答。",
        content_sha256=SHA,
        snapshot_sha256=SHA,
    )
