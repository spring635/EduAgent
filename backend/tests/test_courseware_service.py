import pytest

from app.schemas.personalized_rag import RagResourcePackage
from app.services.courseware_service import (
    CoursewareSourceInsufficientError,
    build_courseware_deck,
)
from app.services.personalized_rag_resource_service import (
    build_curated_rag_package,
)


def _package_without_handout_tag(
    package: RagResourcePackage,
    missing_tag: str,
) -> RagResourcePackage:
    chapters = []
    for chapter in package.handout.chapters:
        knowledge_tags = [
            tag for tag in chapter.knowledge_tags if tag != missing_tag
        ]
        if not knowledge_tags:
            knowledge_tags = ["rag_overview"]
        chapters.append(
            chapter.model_copy(update={"knowledge_tags": knowledge_tags})
        )

    handout = package.handout.model_copy(update={"chapters": chapters})
    payload = package.model_copy(update={"handout": handout}).model_dump(
        mode="json"
    )
    return RagResourcePackage.model_validate(payload)


@pytest.mark.parametrize(
    ("segment", "difficulty"),
    [
        ("beginner", "beginner"),
        ("backend_developer", "advanced"),
        ("knowledge_operator", "intermediate"),
    ],
)
def test_courseware_transform_builds_fourteen_teaching_pages(segment, difficulty):
    package = build_curated_rag_package(segment, resource_source="rule_fallback")

    deck = build_courseware_deck(package, course_difficulty=difficulty)

    assert deck.learner_profile_id == segment
    assert len(deck.slides) == 14
    assert [slide.slide_no for slide in deck.slides] == list(range(1, 15))
    assert all(slide.teaching_objective for slide in deck.slides)
    assert all(slide.speaker_notes for slide in deck.slides)
    assert all(slide.knowledge_tags for slide in deck.slides)
    assert all(slide.citations == [] for slide in deck.slides)
    assert deck.evidence_chain_status == "not_enabled"


def test_courseware_transform_does_not_slice_handout_chapters_into_slides():
    package = build_curated_rag_package("beginner", resource_source="rule_fallback")

    deck = build_courseware_deck(package, course_difficulty="beginner")

    chapter_titles = [chapter.title for chapter in package.handout.chapters]
    deck_titles = [slide.title for slide in deck.slides]
    serialized = deck.model_dump_json()
    assert deck_titles != chapter_titles
    assert len(deck_titles) != len(chapter_titles)
    assert len(set(deck_titles)) == 14
    assert len(set(deck_titles) & set(chapter_titles)) <= 2
    assert "content_html" not in serialized
    assert "content_md" not in serialized
    assert "markdown" not in serialized
    assert "<section" not in serialized
    assert all(
        chapter.explanation not in serialized
        for chapter in package.handout.chapters
    )


def test_courseware_transform_rejects_missing_vector_embedding_source():
    package = _package_without_handout_tag(
        build_curated_rag_package(
            "backend_developer",
            resource_source="rule_fallback",
        ),
        "vector_embedding",
    )
    assert all(
        "vector_embedding" not in chapter.knowledge_tags
        for chapter in package.handout.chapters
    )

    with pytest.raises(CoursewareSourceInsufficientError) as exc_info:
        build_courseware_deck(package, course_difficulty="advanced")

    assert str(exc_info.value) == (
        "courseware source insufficient: missing knowledge tag vector_embedding"
    )


def test_courseware_reliability_slide_avoids_empty_citation_error_copy():
    package = build_curated_rag_package(
        "knowledge_operator",
        resource_source="seed",
    )

    deck = build_courseware_deck(package, course_difficulty="intermediate")

    assert "暂无引用" not in deck.model_dump_json()
    assert deck.slides[9].example == (
        "当前阶段重点学习如何验证来源，证据链将在后续阶段启用。"
    )


def test_courseware_personas_change_scenario_specialist_practice_and_summary():
    decks = {
        segment: build_courseware_deck(
            build_curated_rag_package(segment, resource_source="seed"),
            course_difficulty=None,
        )
        for segment in ("beginner", "backend_developer", "knowledge_operator")
    }

    for page_index in (2, 10, 11, 13):
        page_payloads = {
            deck.slides[page_index].model_dump_json()
            for deck in decks.values()
        }
        assert len(page_payloads) == 3

    assert "校园 FAQ" in decks["beginner"].slides[2].example
    assert "/ask" in decks["backend_developer"].slides[10].title
    assert "准入" in decks["knowledge_operator"].slides[10].title
    assert "最小 Demo" in decks["beginner"].slides[11].speaker_notes
    assert "FastAPI" in decks["backend_developer"].slides[11].speaker_notes
    assert "验收" in decks["knowledge_operator"].slides[13].speaker_notes


@pytest.mark.parametrize(
    ("upstream", "expected", "fallback_used"),
    [
        ("real_llm", "derived_from_course", False),
        ("rule_fallback", "rule_transform", False),
        ("seed", "seed", False),
        ("mock", "fallback", True),
    ],
)
def test_courseware_source_mapping_is_honest(upstream, expected, fallback_used):
    package = build_curated_rag_package("backend_developer", resource_source=upstream)

    deck = build_courseware_deck(package, course_difficulty="advanced")

    assert deck.generation_source == expected
    assert deck.upstream_resource_source == upstream
    assert deck.fallback_used is fallback_used
    if upstream == "real_llm":
        assert deck.generation_source != "real_llm_generated"
