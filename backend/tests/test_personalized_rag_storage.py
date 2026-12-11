import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import Session

from app.db.base import Base
from app.models.course import (
    Course,
    CourseSlide,
    CourseTestItem,
    LearningPath,
    PracticeGuide,
)
from app.models.generation import AgentLog
from app.models.user import UserAccount
from app.services.personalized_rag_resource_service import (
    build_curated_rag_package,
)
from app.services.personalized_rag_storage_service import (
    PersonalizedRagStorageError,
    handout_layout_marker,
    load_personalized_rag_package,
    parse_handout_layout_marker,
    persist_personalized_rag_package,
)
from app.services.content_block_persistence_service import load_active_blocks
from app.services.scene_service import load_active_scene


@pytest.fixture()
def db():
    engine = create_engine("sqlite://", future=True)
    Base.metadata.create_all(bind=engine)
    with Session(engine) as session:
        yield session
    Base.metadata.drop_all(bind=engine)


def test_handout_marker_uses_exact_allowlist():
    assert handout_layout_marker("real_llm") == "p4rag_handout_v1__real_llm"
    assert parse_handout_layout_marker("p4rag_handout_v1__seed") == (
        "phase4.rag.v1",
        "seed",
    )

    with pytest.raises(ValueError):
        parse_handout_layout_marker("p4rag_handout_v1__seed_extra")
    with pytest.raises(ValueError):
        parse_handout_layout_marker("content")


@pytest.mark.parametrize(
    ("resource_source", "expected_execution_mode", "expected_provider_role"),
    [
        ("seed", "seed", "none"),
        ("mock", "mock", "none"),
        ("rule_fallback", "fallback", "none"),
        ("real_llm", "real_provider", "generation"),
    ],
)
def test_known_package_source_survives_typed_block_materialization(
    db, resource_source, expected_execution_mode, expected_provider_role
):
    """New packages preserve their real source truth; only historical backfill is unknown."""
    user = UserAccount(
        username=f"typed-block-source-{resource_source}",
        password_hash="not-used",
        role="user",
        status="active",
    )
    db.add(user)
    db.flush()
    course = Course(
        user_id=user.id,
        title="source truth",
        domain="AI",
        topic="RAG",
        status="draft",
    )
    db.add(course)
    db.flush()

    persist_personalized_rag_package(
        db,
        course=course,
        user_id=user.id,
        package=build_curated_rag_package("beginner", resource_source=resource_source),
    )
    blocks = load_active_blocks(db, course.id, data_scope="demo")

    assert blocks
    assert {block.execution_mode for block in blocks} == {expected_execution_mode}
    assert {block.provider_role for block in blocks} == {expected_provider_role}
    assert {block.legacy_production_mode for block in blocks} == {"unverified"}
    positions = [block.position for block in blocks]
    assert len(positions) == len(set(positions))
    # Scene/Action must inherit the actual active Block revision truth.  A
    # real_provider source is still demo-scoped legacy content here, but it
    # must never be silently rewritten to offline_rule/none just to fit the
    # player path.
    scene, actions, blockers = load_active_scene(
        db,
        course.id,
        f"scene-course-{course.id}-slide-1",
        data_scope="demo",
    )
    assert scene is not None, blockers
    assert scene.execution_mode == expected_execution_mode
    assert scene.provider_role == expected_provider_role
    assert len(actions) == 1
    assert actions[0].execution_mode == expected_execution_mode
    assert actions[0].provider_role == expected_provider_role


def test_generated_package_materializes_dynamic_scene_and_action_chain(db):
    """课程生成事务必须把每个已落盘讲义 Block 编排成可播放 Scene/Action。

    This is deliberately an integration assertion instead of a Scene service unit
    test: the defect was that the production package persistence path never called
    ``materialize_scene`` / ``materialize_actions`` at all.  The public identity
    must be course-scoped and cannot fall back to the old hard-coded
    ``scene-rag-intro`` fixture id.
    """
    user = UserAccount(
        username="scene-materialization-owner",
        password_hash="not-used",
        role="user",
        status="active",
    )
    db.add(user)
    db.flush()
    course = Course(
        user_id=user.id,
        title="scene materialization",
        domain="AI",
        topic="RAG",
        status="draft",
    )
    db.add(course)
    db.flush()
    package = build_curated_rag_package("beginner", resource_source="seed")

    persist_personalized_rag_package(
        db,
        course=course,
        user_id=user.id,
        package=package,
    )

    for slide_no, chapter in enumerate(package.handout.chapters, start=1):
        scene_id = f"scene-course-{course.id}-slide-{slide_no}"
        scene, actions, blockers = load_active_scene(
            db,
            course.id,
            scene_id,
            data_scope="demo",
        )
        assert scene is not None, blockers
        assert scene.scene_id == scene_id
        assert scene.scene_id != "scene-rag-intro"
        assert scene.title == chapter.title
        assert scene.blocks[0].block_id == f"legacy-{course.id}-slide-{slide_no}"
        assert len(actions) == 1
        assert actions[0].bind_block_id == scene.blocks[0].block_id
        assert actions[0].scene_revision_hash == scene.content_revision_hash
        assert blockers == []


def test_formal_deferred_package_never_materializes_legacy_blocks_or_scenes(db):
    """Strict formal execution persists its package but cannot use legacy adapters.

    The sealed formal promotion is the only later writer of non-legacy formal
    Block/Scene/Action records.  In particular, merely persisting generated
    handout rows must not produce demo-scoped compatibility projections.
    """
    user = UserAccount(
        username="formal-deferred-materialization-owner",
        password_hash="not-used",
        role="user",
        status="active",
    )
    db.add(user)
    db.flush()
    course = Course(
        user_id=user.id,
        title="formal deferred materialization",
        domain="AI",
        topic="RAG",
        status="draft",
    )
    db.add(course)
    db.flush()

    persist_personalized_rag_package(
        db,
        course=course,
        user_id=user.id,
        package=build_curated_rag_package("beginner", resource_source="real_llm"),
        materialization_mode="defer_formal",
    )

    assert load_active_blocks(db, course.id, data_scope="demo") == []
    assert load_active_blocks(db, course.id, data_scope="formal") == []
    scene, actions, blockers = load_active_scene(
        db,
        course.id,
        f"scene-course-{course.id}-slide-1",
        data_scope="demo",
    )
    assert scene is None
    assert actions == []
    assert blockers


def test_materialization_uses_each_validated_resource_source(db):
    """Practice and assessment truth must not be inferred from a slide marker."""
    user = UserAccount(
        username="typed-block-mixed-sources",
        password_hash="not-used",
        role="user",
        status="active",
    )
    db.add(user)
    db.flush()
    course = Course(
        user_id=user.id,
        title="source truth",
        domain="AI",
        topic="RAG",
        status="draft",
    )
    db.add(course)
    db.flush()

    package = build_curated_rag_package("beginner", resource_source="seed")
    mixed_package = package.model_copy(
        update={
            "practice_guides": [
                guide.model_copy(update={"resource_source": "mock"})
                for guide in package.practice_guides
            ],
            "assessment": package.assessment.model_copy(
                update={
                    "resource_source": "real_llm",
                    "items": [
                        item.model_copy(update={"resource_source": "real_llm"})
                        for item in package.assessment.items
                    ],
                }
            ),
            "learning_path": package.learning_path.model_copy(
                update={"resource_source": "rule_fallback"}
            ),
            "sources": package.sources.model_copy(
                update={
                    "handout": "seed",
                    "practice": "mock",
                    "assessment": "real_llm",
                    "learning_path": "rule_fallback",
                }
            ),
        }
    )

    persist_personalized_rag_package(
        db,
        course=course,
        user_id=user.id,
        package=mixed_package,
    )
    blocks = load_active_blocks(db, course.id, data_scope="demo")
    by_prefix = {
        "slide": [
            block
            for block in blocks
            if f"legacy-{course.id}-slide-" in block.block_id
        ],
        "practice": [
            block
            for block in blocks
            if f"legacy-{course.id}-practice-" in block.block_id
        ],
        "assessment": [
            block
            for block in blocks
            if f"legacy-{course.id}-test-" in block.block_id
        ],
    }

    assert all(
        (block.execution_mode, block.provider_role) == ("seed", "none")
        for block in by_prefix["slide"]
    )
    assert all(
        (block.execution_mode, block.provider_role) == ("mock", "none")
        for block in by_prefix["practice"]
    )
    assert all(
        (block.execution_mode, block.provider_role) == ("real_provider", "generation")
        for block in by_prefix["assessment"]
    )
    assert all(by_prefix.values())


@pytest.mark.parametrize(
    "segment",
    ["beginner", "backend_developer", "knowledge_operator"],
)
def test_persona_package_round_trips_through_existing_business_tables(db, segment):
    user = UserAccount(
        username=f"storage-{segment}",
        password_hash="not-used",
        role="user",
        status="active",
    )
    db.add(user)
    db.flush()
    course = Course(
        user_id=user.id,
        title="placeholder",
        domain="AI",
        topic="RAG",
        difficulty="intermediate",
        summary="placeholder",
        status="draft",
    )
    db.add(course)
    db.flush()
    package = build_curated_rag_package(segment, resource_source="seed")

    ids = persist_personalized_rag_package(
        db,
        course=course,
        user_id=user.id,
        package=package,
    )
    db.flush()

    assert len(ids.slide_ids) == 8
    assert len(ids.practice_guide_ids) == len(package.practice_guides)
    assert len(ids.test_item_ids) == len(package.assessment.items)
    assert ids.learning_path_id > 0
    assert db.scalar(select(func.count()).select_from(AgentLog)) == 0

    slides = db.scalars(
        select(CourseSlide)
        .where(CourseSlide.course_id == course.id)
        .order_by(CourseSlide.slide_no)
    ).all()
    assert all(slide.used_chunk_ids is None for slide in slides)
    assert all(
        parse_handout_layout_marker(slide.layout_type)
        == ("phase4.rag.v1", "seed")
        for slide in slides
    )

    raw_practice = db.scalar(
        select(PracticeGuide).where(PracticeGuide.course_id == course.id)
    )
    raw_item = db.scalar(
        select(CourseTestItem).where(CourseTestItem.course_id == course.id)
    )
    raw_path = db.scalar(
        select(LearningPath).where(LearningPath.course_id == course.id)
    )
    assert raw_practice.steps["contract_version"] == "phase4.rag.v1"
    assert raw_practice.steps["resource_source"] == "seed"
    assert raw_item.knowledge_tags["contract_version"] == "phase4.rag.v1"
    assert raw_item.knowledge_tags["resource_source"] == "seed"
    assert raw_path.path_nodes["contract_version"] == "phase4.rag.v1"
    assert raw_path.path_nodes["resource_source"] == "seed"

    db.expire_all()
    reloaded_course = db.get(Course, course.id)
    reloaded = load_personalized_rag_package(db, course=reloaded_course)

    assert reloaded is not None
    assert reloaded.model_dump(mode="json") == package.model_dump(mode="json")


def test_persistence_replaces_only_target_course_resources_without_committing(
    db,
    monkeypatch,
):
    def reject_commit():
        raise AssertionError("storage service must not commit")

    monkeypatch.setattr(db, "commit", reject_commit)
    owner = UserAccount(
        username="replace-owner",
        password_hash="not-used",
        role="user",
        status="active",
    )
    db.add(owner)
    db.flush()
    first = Course(
        user_id=owner.id,
        title="first",
        domain="AI",
        topic="RAG",
        status="draft",
    )
    second = Course(
        user_id=owner.id,
        title="second",
        domain="AI",
        topic="RAG",
        status="draft",
    )
    db.add_all([first, second])
    db.flush()
    first_package = build_curated_rag_package(
        "beginner", resource_source="rule_fallback"
    )
    second_package = build_curated_rag_package(
        "knowledge_operator", resource_source="seed"
    )
    persist_personalized_rag_package(
        db, course=first, user_id=owner.id, package=first_package
    )
    persist_personalized_rag_package(
        db, course=second, user_id=owner.id, package=second_package
    )
    db.flush()
    second_slide_ids = list(
        db.scalars(
            select(CourseSlide.id).where(CourseSlide.course_id == second.id)
        )
    )

    replacement = build_curated_rag_package(
        "backend_developer", resource_source="mock"
    )
    persist_personalized_rag_package(
        db, course=first, user_id=owner.id, package=replacement
    )
    db.flush()

    assert list(
        db.scalars(
            select(CourseSlide.id).where(CourseSlide.course_id == second.id)
        )
    ) == second_slide_ids
    assert db.in_transaction() is True
    assert load_personalized_rag_package(
        db, course=first
    ).model_dump(mode="json") == replacement.model_dump(mode="json")


def test_persistence_rejects_learning_path_owner_mismatch(db):
    owner = UserAccount(
        username="course-owner",
        password_hash="not-used",
        role="user",
        status="active",
    )
    other = UserAccount(
        username="other-user",
        password_hash="not-used",
        role="user",
        status="active",
    )
    db.add_all([owner, other])
    db.flush()
    course = Course(
        user_id=owner.id,
        title="owned course",
        domain="AI",
        topic="RAG",
        status="draft",
    )
    db.add(course)
    db.flush()

    with pytest.raises(PersonalizedRagStorageError, match="owner"):
        persist_personalized_rag_package(
            db,
            course=course,
            user_id=other.id,
            package=build_curated_rag_package(
                "beginner", resource_source="rule_fallback"
            ),
        )


def test_loader_rejects_non_null_chunk_storage(db):
    owner = UserAccount(
        username="chunk-boundary-owner",
        password_hash="not-used",
        role="user",
        status="active",
    )
    db.add(owner)
    db.flush()
    course = Course(
        user_id=owner.id,
        title="chunk boundary",
        domain="AI",
        topic="RAG",
        status="draft",
    )
    db.add(course)
    db.flush()
    persist_personalized_rag_package(
        db,
        course=course,
        user_id=owner.id,
        package=build_curated_rag_package(
            "beginner", resource_source="rule_fallback"
        ),
    )
    slide = db.scalar(
        select(CourseSlide)
        .where(CourseSlide.course_id == course.id)
        .order_by(CourseSlide.slide_no)
    )
    slide.used_chunk_ids = []
    db.flush()
    db.expire_all()

    with pytest.raises(PersonalizedRagStorageError, match="chunk"):
        load_personalized_rag_package(db, course=db.get(Course, course.id))


def test_replacement_is_rolled_back_as_one_transaction(db):
    owner = UserAccount(
        username="rollback-owner",
        password_hash="not-used",
        role="user",
        status="active",
    )
    db.add(owner)
    db.flush()
    course = Course(
        user_id=owner.id,
        title="rollback",
        domain="AI",
        topic="RAG",
        status="draft",
    )
    db.add(course)
    db.flush()
    original = build_curated_rag_package("beginner", resource_source="seed")
    persist_personalized_rag_package(
        db,
        course=course,
        user_id=owner.id,
        package=original,
    )
    db.commit()

    persisted_course = db.get(Course, course.id)
    persist_personalized_rag_package(
        db,
        course=persisted_course,
        user_id=owner.id,
        package=build_curated_rag_package(
            "backend_developer", resource_source="mock"
        ),
    )
    db.rollback()
    db.expire_all()

    restored = load_personalized_rag_package(db, course=db.get(Course, course.id))
    assert restored.model_dump(mode="json") == original.model_dump(mode="json")


def test_rejected_course_resources_cannot_be_overwritten_in_place(db):
    owner = UserAccount(
        username="terminal-storage-owner",
        password_hash="not-used",
        role="user",
        status="active",
    )
    db.add(owner)
    db.flush()
    course = Course(
        user_id=owner.id,
        title="terminal RAG course",
        domain="AI",
        topic="RAG",
        status="draft",
        review_status="approved",
    )
    db.add(course)
    db.flush()
    original = build_curated_rag_package(
        "backend_developer", resource_source="rule_fallback"
    )
    persist_personalized_rag_package(
        db,
        course=course,
        user_id=owner.id,
        package=original,
    )
    course.review_status = "rejected"
    db.commit()

    with pytest.raises(PersonalizedRagStorageError, match="rejected"):
        persist_personalized_rag_package(
            db,
            course=course,
            user_id=owner.id,
            package=build_curated_rag_package(
                "beginner", resource_source="rule_fallback"
            ),
        )

    db.expire_all()
    persisted_course = db.get(Course, course.id)
    persisted = load_personalized_rag_package(db, course=persisted_course)
    assert persisted is not None
    assert persisted.model_dump(mode="json") == original.model_dump(mode="json")
    assert persisted_course.review_status == "rejected"
