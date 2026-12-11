import pytest
from pydantic import ValidationError

from app.schemas.courseware import (
    COURSEWARE_CONTRACT_VERSION,
    CoursewareDeck,
)


def _slide(index: int) -> dict:
    return {
        "slide_id": f"slide-{index:02d}",
        "slide_no": index,
        "teaching_objective": f"完成第 {index} 页的可检查学习目标",
        "title": f"第 {index} 页",
        "subtitle": "RAG 课堂课件",
        "key_points": ["识别输入", "检查输出"],
        "example": "用一个可观察结果验证本页结论。",
        "speaker_notes": "先说明目标，再用例子检查理解。",
        "layout_hint": "concept",
        "knowledge_tags": ["retrieval"],
        "citations": [],
        "difficulty_marker": "foundational",
    }


def _deck() -> dict:
    return {
        "contract_version": "phase5.courseware.v1",
        "learner_profile_id": "beginner",
        "title": "零基础 RAG 课堂课件",
        "generation_source": "rule_transform",
        "upstream_resource_source": "rule_fallback",
        "fallback_used": False,
        "evidence_chain_status": "not_enabled",
        "slides": [_slide(index) for index in range(1, 15)],
    }


def test_courseware_schema_accepts_complete_fourteen_page_deck():
    deck = CoursewareDeck.model_validate(_deck())

    assert deck.contract_version == COURSEWARE_CONTRACT_VERSION
    assert deck.learner_profile_id == "beginner"
    assert len(deck.slides) == 14
    assert deck.slides[-1].slide_no == 14


def test_courseware_schema_rejects_partial_and_invalid_json():
    with pytest.raises(ValidationError):
        CoursewareDeck.model_validate_json('{"title":"partial"}')
    with pytest.raises(ValidationError):
        CoursewareDeck.model_validate_json("{invalid")


def test_courseware_schema_forbids_unknown_fields():
    payload = _deck()
    payload["metadata"] = {"free": True}
    with pytest.raises(ValidationError):
        CoursewareDeck.model_validate(payload)


@pytest.mark.parametrize("page_count", [11, 17])
def test_courseware_schema_requires_twelve_to_sixteen_pages(page_count):
    payload = _deck()
    payload["slides"] = [_slide(index) for index in range(1, page_count + 1)]
    with pytest.raises(ValidationError):
        CoursewareDeck.model_validate(payload)


def test_courseware_schema_rejects_non_contiguous_pages_and_fake_citations():
    payload = _deck()
    payload["slides"][4]["slide_no"] = 9
    with pytest.raises(ValidationError, match="continuous"):
        CoursewareDeck.model_validate(payload)

    payload = _deck()
    payload["slides"][0]["citations"] = ["chunk-pretend"]
    with pytest.raises(ValidationError):
        CoursewareDeck.model_validate(payload)


def test_courseware_schema_requires_honest_fallback_state():
    payload = _deck()
    payload["generation_source"] = "fallback"
    with pytest.raises(ValidationError, match="fallback_used"):
        CoursewareDeck.model_validate(payload)


@pytest.mark.parametrize(
    ("upstream_source", "generation_source", "fallback_used"),
    [
        ("real_llm", "derived_from_course", False),
        ("rule_fallback", "rule_transform", False),
        ("seed", "seed", False),
        ("mock", "fallback", True),
    ],
)
def test_courseware_schema_accepts_approved_source_pairs(
    upstream_source,
    generation_source,
    fallback_used,
):
    payload = _deck()
    payload["upstream_resource_source"] = upstream_source
    payload["generation_source"] = generation_source
    payload["fallback_used"] = fallback_used

    deck = CoursewareDeck.model_validate(payload)

    assert deck.upstream_resource_source == upstream_source
    assert deck.generation_source == generation_source


@pytest.mark.parametrize(
    ("upstream_source", "generation_source", "fallback_used"),
    [
        ("real_llm", "rule_transform", False),
        ("rule_fallback", "derived_from_course", False),
        ("seed", "fallback", True),
        ("real_llm", "real_llm_generated", False),
    ],
)
def test_courseware_schema_rejects_unapproved_source_pairs(
    upstream_source,
    generation_source,
    fallback_used,
):
    payload = _deck()
    payload["upstream_resource_source"] = upstream_source
    payload["generation_source"] = generation_source
    payload["fallback_used"] = fallback_used

    with pytest.raises(ValidationError, match="source mapping"):
        CoursewareDeck.model_validate(payload)
