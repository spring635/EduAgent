from __future__ import annotations

import json

import pytest
from pydantic import ValidationError

from app.schemas.courseware_evidence import (
    CoursewareEvidenceCitation,
    CoursewareEvidenceOverlay,
    CoursewareSlideEvidence,
)


def _citation(**updates) -> CoursewareEvidenceCitation:
    payload = {
        "chunk_id": "chunk-rag-grounding-01",
        "chunk_version": "1" * 64,
        "document_title": "RAG Grounding",
        "heading": "Grounding",
        "heading_path": ("RAG", "Grounding"),
        "source_path": "knowledge/rag.md",
        "excerpt": "Always cite canonical retrieved evidence.",
        "parser_version": "markdown-heading-v1",
        "source_version": "rag-source-v1",
        "content_sha256": "2" * 64,
        "verification_status": "verified",
    }
    payload.update(updates)
    return CoursewareEvidenceCitation(**payload)


def _slide(
    *,
    slide_id: str = "courseware-slide-05",
    status: str = "supported",
    citations=(),
    missing_points=(),
) -> CoursewareSlideEvidence:
    return CoursewareSlideEvidence(
        slide_id=slide_id,
        status=status,
        citations=citations,
        missing_points=missing_points,
    )


@pytest.mark.parametrize(
    "status",
    (
        "not_available",
        "unverified",
        "isolated",
        "tampered",
        "missing",
    ),
)
def test_safe_empty_overlay_statuses_are_explicit_and_never_unknown(status):
    overlay = CoursewareEvidenceOverlay(status=status)

    assert overlay.status == status
    assert overlay.slides == ()
    assert overlay.missing_points == ()

    with pytest.raises(ValidationError):
        CoursewareEvidenceOverlay(status="unknown")


@pytest.mark.parametrize(
    ("status", "citations", "missing_points"),
    (
        ("supported", (_citation(),), ()),
        ("partially_supported", (_citation(),), ("Explain citation grounding.",)),
        ("knowledge_insufficient", (), ("Explain citation grounding.",)),
    ),
)
def test_coverage_statuses_have_one_reachable_exact_semantics(
    status,
    citations,
    missing_points,
):
    slide = _slide(
        status=status,
        citations=citations,
        missing_points=missing_points,
    )
    overlay = CoursewareEvidenceOverlay(
        status=status,
        slides=(slide,),
        missing_points=missing_points,
    )

    assert overlay.status == status


@pytest.mark.parametrize(
    ("status", "citations", "missing_points"),
    (
        ("supported", (), ()),
        ("supported", (_citation(),), ("missing",)),
        ("partially_supported", (_citation(),), ()),
        ("partially_supported", (), ("missing",)),
        ("knowledge_insufficient", (_citation(),), ("missing",)),
        ("knowledge_insufficient", (), ()),
    ),
)
def test_coverage_status_cannot_contradict_verified_citation_and_missing_counts(
    status,
    citations,
    missing_points,
):
    with pytest.raises(ValidationError):
        _slide(
            status=status,
            citations=citations,
            missing_points=missing_points,
        )


@pytest.mark.parametrize(
    "status",
    ("not_available", "unverified", "isolated", "tampered", "missing"),
)
def test_fail_closed_statuses_cannot_carry_citations_or_evidence_text(status):
    with pytest.raises(ValidationError):
        CoursewareEvidenceOverlay(
            status=status,
            slides=(
                _slide(
                    status="supported",
                    citations=(_citation(),),
                ),
            ),
        )

    with pytest.raises(ValidationError):
        CoursewareEvidenceOverlay(
            status=status,
            missing_points=("internal evidence detail",),
        )


def test_overlay_missing_points_are_the_deterministic_slide_union():
    slides = (
        _slide(
            slide_id="courseware-slide-05",
            status="partially_supported",
            citations=(_citation(),),
            missing_points=("Point A",),
        ),
        _slide(
            slide_id="courseware-slide-06",
            status="knowledge_insufficient",
            missing_points=("Point B", "Point A"),
        ),
    )

    overlay = CoursewareEvidenceOverlay(
        status="partially_supported",
        slides=slides,
        missing_points=("Point A", "Point B"),
    )
    assert overlay.missing_points == ("Point A", "Point B")

    with pytest.raises(ValidationError):
        CoursewareEvidenceOverlay(
            status="partially_supported",
            slides=slides,
            missing_points=("Point B", "Point A"),
        )


def test_public_citation_is_verified_relative_and_privacy_safe():
    citation = _citation()
    payload = citation.model_dump(mode="json")
    serialized = json.dumps(payload, ensure_ascii=False).lower()

    assert payload["verification_status"] == "verified"
    assert payload["source_path"] == "knowledge/rag.md"
    for forbidden in (
        "task_id",
        "agent_log",
        "receipt",
        "request_grounding",
        "sidecar_sha256",
        "root_path",
        "prompt",
        "provider_response",
    ):
        assert forbidden not in serialized

    with pytest.raises(ValidationError):
        _citation(verification_status="unverified")
    with pytest.raises(ValidationError):
        _citation(source_path="C:/private/knowledge/rag.md")
    with pytest.raises(ValidationError):
        _citation(source_path="../private/rag.md")
    with pytest.raises(ValidationError):
        _citation(source_path="https://example.invalid/private/rag.md")
    with pytest.raises(ValidationError):
        _citation(source_path="file:///C:/private/knowledge/rag.md")
    with pytest.raises(ValidationError):
        CoursewareEvidenceCitation(
            **citation.model_dump(mode="python"),
            raw_prompt="secret",
        )


def test_duplicate_slide_and_citation_identities_are_rejected():
    citation = _citation()
    with pytest.raises(ValidationError):
        _slide(citations=(citation, citation))

    slide = _slide(citations=(citation,))
    with pytest.raises(ValidationError):
        CoursewareEvidenceOverlay(
            status="supported",
            slides=(slide, slide),
        )
