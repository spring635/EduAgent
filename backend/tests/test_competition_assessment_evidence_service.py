from __future__ import annotations

import copy

import pytest

from app.services.competition_assessment_evidence_service import (
    CompetitionAssessmentEvidenceError,
    bind_competition_assessment_evidence,
    verify_competition_assessment_evidence,
)
from app.services.competition_planning_evidence_service import (
    COMPETITION_PLANNING_EVIDENCE_CONTRACT_VERSION,
    CONTROLLED_CANONICAL_SUPPORT_EXPRESSIONS,
    seal_competition_planning_evidence_receipt,
)


def _chunk(*, suffix: str, tags: list[str], reasons: list[str] | None = None) -> dict:
    support = " ".join(
        CONTROLLED_CANONICAL_SUPPORT_EXPRESSIONS[tag][0] for tag in tags
    )
    return {
        "knowledge_base_id": "eduagent-competition-rag-demo",
        "knowledge_base_version": "competition-rag-v1",
        "data_scope": "demo",
        "chunk_id": f"knowledge://competition-rag/{suffix}",
        "chunk_version": suffix[0] * 64,
        "content_sha256": suffix[-1] * 64,
        "verification_status": "verified",
        "verification_reasons": [] if reasons is None else reasons,
        "content": f"private-canary {support}",
        "excerpt": support,
        "heading": suffix,
        "document_title": "fixture",
        "source_path": "fixture.md",
        "heading_path": ["RAG"],
        "occurrence_index": 1,
        "parser_version": "test-v1",
        "source_version": "test-v1",
        "knowledge_tags": [],
    }


def _planning_receipt(chunks: list[dict], *, tags: list[str]) -> dict:
    return seal_competition_planning_evidence_receipt(
        {
            "contract_version": COMPETITION_PLANNING_EVIDENCE_CONTRACT_VERSION,
            "status": "covered",
            "missing_tags": [],
            "required_tags": tags,
            "effective_refs": [
                {
                    "chunk_id": chunk["chunk_id"],
                    "chunk_version": chunk["chunk_version"],
                    "content_sha256": chunk["content_sha256"],
                }
                for chunk in chunks
            ],
        }
    )


def _assessment() -> dict:
    return {
        "source": "llm",
        "fallback_used": False,
        "quiz_questions": [
            {"question_id": "q1", "knowledge_tags": ["retrieval"]},
            {"question_id": "q2", "knowledge_tags": ["effect_evaluation"]},
        ],
        "short_answer_questions": [],
        "practice_tasks": [
            {
                "task_id": "pt1",
                "knowledge_tags": ["retrieval", "effect_evaluation"],
            }
        ],
    }


def test_binder_selects_per_item_minimum_and_verifies_exact_receipt() -> None:
    retrieval = _chunk(suffix="a1", tags=["retrieval"])
    evaluation = _chunk(suffix="b2", tags=["effect_evaluation"])
    unrelated = _chunk(suffix="c3", tags=["permission_boundaries"])
    chunks = [retrieval, evaluation, unrelated]
    receipt = _planning_receipt(
        chunks,
        tags=["retrieval", "effect_evaluation", "permission_boundaries"],
    )

    bound = bind_competition_assessment_evidence(
        assessment=_assessment(),
        planning_receipt=receipt,
        verified_chunks=chunks,
    )

    assert bound["quiz_questions"][0]["used_chunk_ids"] == [retrieval["chunk_id"]]
    assert bound["quiz_questions"][1]["used_chunk_ids"] == [evaluation["chunk_id"]]
    assert bound["practice_tasks"][0]["used_chunk_ids"] == [
        retrieval["chunk_id"],
        evaluation["chunk_id"],
    ]
    assert bound["used_chunk_ids"] == [retrieval["chunk_id"], evaluation["chunk_id"]]
    assert unrelated["chunk_id"] not in bound["used_chunk_ids"]
    assert "private-canary" not in str(bound)
    verified = verify_competition_assessment_evidence(
        assessment=bound,
        planning_receipt=receipt,
        verified_chunks=chunks,
    )
    assert verified["receipt_sha256"] == bound["competition_assessment_evidence"][
        "receipt_sha256"
    ]


def test_binder_accepts_real_retrieval_dto_without_redundant_data_scope() -> None:
    retrieval = _chunk(suffix="a1", tags=["retrieval"])
    retrieval.pop("data_scope")
    receipt = _planning_receipt([retrieval], tags=["retrieval"])

    bound = bind_competition_assessment_evidence(
        assessment={
            "source": "llm",
            "fallback_used": False,
            "quiz_questions": [
                {"question_id": "q1", "knowledge_tags": ["retrieval"]}
            ],
            "short_answer_questions": [],
            "practice_tasks": [],
        },
        planning_receipt=receipt,
        verified_chunks=[retrieval],
    )

    assert bound["quiz_questions"][0]["used_chunk_ids"] == [
        retrieval["chunk_id"]
    ]


@pytest.mark.parametrize(
    "mutation",
    [
        "unplanned_tag",
        "unknown_tag",
        "duplicate_item_id",
        "nonempty_reasons",
        "wrong_scope",
        "tampered_item_ids",
    ],
)
def test_binder_and_verifier_fail_closed_for_untrusted_evidence(mutation: str) -> None:
    retrieval = _chunk(suffix="a1", tags=["retrieval"])
    chunks = [retrieval]
    receipt = _planning_receipt(chunks, tags=["retrieval"])
    assessment = {
        "source": "llm",
        "fallback_used": False,
        "quiz_questions": [
            {"question_id": "q1", "knowledge_tags": ["retrieval"]}
        ],
        "short_answer_questions": [],
        "practice_tasks": [],
    }
    if mutation == "unplanned_tag":
        assessment["quiz_questions"][0]["knowledge_tags"] = ["effect_evaluation"]
    elif mutation == "unknown_tag":
        assessment["quiz_questions"][0]["knowledge_tags"] = ["not-controlled"]
    elif mutation == "duplicate_item_id":
        assessment["quiz_questions"].append(
            {"question_id": "q1", "knowledge_tags": ["retrieval"]}
        )
    elif mutation == "nonempty_reasons":
        chunks[0]["verification_reasons"] = ["unsafe"]
    elif mutation == "wrong_scope":
        chunks[0]["data_scope"] = "formal"
    else:
        bound = bind_competition_assessment_evidence(
            assessment=assessment,
            planning_receipt=receipt,
            verified_chunks=chunks,
        )
        tampered = copy.deepcopy(bound)
        tampered["quiz_questions"][0]["used_chunk_ids"] = ["unrelated"]
        with pytest.raises(
            CompetitionAssessmentEvidenceError,
            match="competition_assessment_evidence_receipt_invalid",
        ):
            verify_competition_assessment_evidence(
                assessment=tampered,
                planning_receipt=receipt,
                verified_chunks=chunks,
            )
        return

    with pytest.raises(
        CompetitionAssessmentEvidenceError,
        match="competition_assessment_canonical_tag_coverage_missing",
    ):
        bind_competition_assessment_evidence(
            assessment=assessment,
            planning_receipt=receipt,
            verified_chunks=chunks,
        )
