from __future__ import annotations

from dataclasses import dataclass
from html import escape
import json
import re
from typing import Any, Literal, cast

from pydantic import ValidationError
from sqlalchemy import delete, inspect as sqlalchemy_inspect, select
from sqlalchemy.orm import Session

from app.models.course import (
    Course,
    CourseSlide,
    CourseTestItem,
    LearningPath,
    PracticeGuide,
)
from app.schemas.personalized_rag import (
    PERSONALIZED_RAG_CONTRACT_VERSION,
    ResourceSource,
    RagAssessment,
    RagAssessmentItem,
    RagAssessmentItemStorage,
    RagAssessmentOptionListStorage,
    RagHandout,
    RagHandoutChapter,
    RagHandoutLearningObjectivesStorage,
    RagLearningPath,
    RagLearningPathStorage,
    RagPracticeGuide,
    RagPracticeStepsStorage,
    RagResourcePackage,
    RagResourceSources,
)
from app.services.typed_block_source_truth import (
    typed_block_truth_for_resource_source,
)


_HANDOUT_LAYOUT_MARKERS: dict[ResourceSource, str] = {
    "real_llm": "p4rag_handout_v1__real_llm",
    "rule_fallback": "p4rag_handout_v1__rule_fallback",
    "seed": "p4rag_handout_v1__seed",
    "mock": "p4rag_handout_v1__mock",
}
_MARKER_IDENTITIES = {
    marker: (PERSONALIZED_RAG_CONTRACT_VERSION, source)
    for source, marker in _HANDOUT_LAYOUT_MARKERS.items()
}
_HANDOUT_HEADINGS = (
    "## 学习目标",
    "## 课程结构标签",
    "## 核心讲解",
    "## 情境示例",
    "## 常见误区",
    "## 本章检查点",
)
_HEADING_PATTERN = re.compile(r"(?m)^## [^\r\n]+$")


class PersonalizedRagStorageError(ValueError):
    pass


@dataclass(frozen=True)
class PersistedRagResourceIds:
    slide_ids: tuple[int, ...]
    practice_guide_ids: tuple[int, ...]
    test_item_ids: tuple[int, ...]
    learning_path_id: int


@dataclass(frozen=True)
class _ParsedHandoutChapter:
    chapter: RagHandoutChapter


def handout_layout_marker(resource_source: ResourceSource) -> str:
    try:
        return _HANDOUT_LAYOUT_MARKERS[resource_source]
    except KeyError as exc:
        raise ValueError("unsupported handout resource source") from exc


def parse_handout_layout_marker(
    marker: str | None,
) -> tuple[str, ResourceSource]:
    try:
        return _MARKER_IDENTITIES[str(marker)]
    except KeyError as exc:
        raise ValueError("unknown Phase 4 handout layout marker") from exc


def _require_typed_block_truth_for_resource_source(
    resource_source: ResourceSource,
) -> tuple[str, str]:
    truth = typed_block_truth_for_resource_source(resource_source)
    if truth is None:  # Defensive guard for future ResourceSource expansion.
        raise PersonalizedRagStorageError(
            "unsupported resource source for typed block materialization"
        )
    return truth


def persist_personalized_rag_package(
    db: Session,
    *,
    course: Course,
    user_id: int,
    package: RagResourcePackage,
    materialization_mode: Literal["legacy", "defer_formal"] = "legacy",
) -> PersistedRagResourceIds:
    """Persist a package, optionally deferring any typed-block projection.

    The defer mode is reserved for strict formal generation. It keeps business
    package rows but leaves non-legacy Block/Scene/Action creation to the
    sealed formal-promotion transaction.
    """
    if materialization_mode not in {"legacy", "defer_formal"}:
        raise PersonalizedRagStorageError("unsupported package materialization mode")
    validated = RagResourcePackage.model_validate(package.model_dump(mode="json"))
    review_status_history = sqlalchemy_inspect(course).attrs.review_status.history
    prior_review_statuses = {
        str(value or "").strip().lower()
        for value in review_status_history.deleted
    }
    if (
        str(course.review_status or "").strip().lower() == "rejected"
        or "rejected" in prior_review_statuses
    ):
        raise PersonalizedRagStorageError(
            "rejected course resources are immutable; regenerate a new course"
        )
    if course.id is None:
        raise PersonalizedRagStorageError("course must be persisted before resources")
    if user_id < 1:
        raise PersonalizedRagStorageError("user_id must be a persisted identifier")
    if course.user_id != user_id:
        raise PersonalizedRagStorageError(
            "learning path owner must match the course owner"
        )
    derived_objectives = _derive_handout_objectives(validated.handout.chapters)
    if validated.handout.learning_objectives != derived_objectives:
        raise PersonalizedRagStorageError(
            "handout objectives must be the stable chapter-objective union"
        )

    for model in (CourseSlide, PracticeGuide, CourseTestItem, LearningPath):
        db.execute(delete(model).where(model.course_id == course.id))
    db.flush()

    course.title = validated.handout.title
    course.summary = validated.handout.summary

    slides: list[CourseSlide] = []
    for index, chapter in enumerate(validated.handout.chapters, start=1):
        markdown = _serialize_handout_chapter(chapter)
        slide = CourseSlide(
            course_id=course.id,
            slide_no=index,
            title=chapter.title,
            content_md=markdown,
            content_html=_render_handout_chapter_html(chapter),
            layout_type=handout_layout_marker(
                validated.sources.handout
            ),
            used_chunk_ids=None,
        )
        db.add(slide)
        slides.append(slide)

    guides: list[PracticeGuide] = []
    for guide in validated.practice_guides:
        validated_guide = RagPracticeGuide.model_validate(
            guide.model_dump(mode="json")
        )
        steps_storage = RagPracticeStepsStorage(
            learner_segment=validated_guide.learner_segment,
            resource_source=validated_guide.resource_source,
            knowledge_tags=validated_guide.knowledge_tags,
            expected_deliverables=validated_guide.expected_deliverables,
            steps=validated_guide.steps,
        )
        row = PracticeGuide(
            course_id=course.id,
            title=validated_guide.title,
            objective=validated_guide.objective,
            prerequisites=list(validated_guide.prerequisites),
            steps=steps_storage.model_dump(mode="json"),
            example_code=None,
            acceptance_criteria=list(validated_guide.validation_criteria),
            common_errors=[
                item.model_dump(mode="json")
                for item in validated_guide.common_errors
            ],
            troubleshooting=[
                item.model_dump(mode="json")
                for item in validated_guide.troubleshooting
            ],
        )
        db.add(row)
        guides.append(row)

    test_items: list[CourseTestItem] = []
    for item in validated.assessment.items:
        validated_item = RagAssessmentItem.model_validate(
            item.model_dump(mode="json")
        )
        options_storage = RagAssessmentOptionListStorage(
            options=validated_item.options
        )
        item_storage = RagAssessmentItemStorage(
            learner_segment=validated_item.learner_segment,
            resource_source=validated_item.resource_source,
            assessment_title=validated.assessment.title,
            item_id=validated_item.item_id,
            assessment_dimension=validated_item.assessment_dimension,
            knowledge_tags=validated_item.knowledge_tags,
            difficulty=validated_item.difficulty,
            expected_capability=validated_item.expected_capability,
        )
        row = CourseTestItem(
            course_id=course.id,
            question_type=validated_item.question_type,
            question=validated_item.prompt,
            options=options_storage.model_dump(mode="json")["options"],
            answer=validated_item.reference_answer,
            explanation=validated_item.explanation,
            knowledge_tags=item_storage.model_dump(mode="json"),
            difficulty=validated_item.difficulty,
            score=validated_item.score,
        )
        db.add(row)
        test_items.append(row)

    validated_path = RagLearningPath.model_validate(
        validated.learning_path.model_dump(mode="json")
    )
    path_storage = RagLearningPathStorage(
        learner_segment=validated_path.learner_segment,
        resource_source=validated_path.resource_source,
        nodes=validated_path.nodes,
    )
    path = LearningPath(
        course_id=course.id,
        user_id=user_id,
        path_nodes=path_storage.model_dump(mode="json"),
        current_node=validated_path.current_node_id,
        next_recommendation=validated_path.next_recommendation,
    )
    db.add(path)
    db.flush()

    if materialization_mode == "defer_formal":
        # A strict formal task may retain its package for review, but it must
        # not traverse the legacy demo adapter before a sealed provider gate
        # authorizes the separate non-legacy promotion.
        return PersistedRagResourceIds(
            slide_ids=tuple(_required_id(slide.id) for slide in slides),
            practice_guide_ids=tuple(_required_id(guide.id) for guide in guides),
            test_item_ids=tuple(_required_id(item.id) for item in test_items),
            learning_path_id=_required_id(path.id),
        )

    # Stage 9 主链：生成产物以 draft 物化为 Typed Block（legacy 只读投影，不可正式发布；
    # 生成主链不得直接把未验证内容置为正式发布——正式发布需通过
    # content_block_persistence_service.evaluate_course_publishability 门禁）
    _materialize_generated_blocks(
        db,
        course_id=course.id,
        slides=slides,
        guides=guides,
        test_items=test_items,
        handout_source=validated.sources.handout,
        practice_source=validated.sources.practice,
        assessment_source=validated.sources.assessment,
    )
    _materialize_generated_scenes(
        db,
        course_id=course.id,
        slides=slides,
        chapter_objectives={
            index: list(chapter.learning_objectives)
            for index, chapter in enumerate(validated.handout.chapters, start=1)
        },
    )

    return PersistedRagResourceIds(
        slide_ids=tuple(_required_id(slide.id) for slide in slides),
        practice_guide_ids=tuple(_required_id(guide.id) for guide in guides),
        test_item_ids=tuple(_required_id(item.id) for item in test_items),
        learning_path_id=_required_id(path.id),
    )


def _materialize_generated_blocks(
    db: Session,
    *,
    course_id: int,
    slides: list[CourseSlide],
    guides: list[PracticeGuide],
    test_items: list[CourseTestItem],
    handout_source: ResourceSource,
    practice_source: ResourceSource,
    assessment_source: ResourceSource,
) -> None:
    """将生成主链产物投影为 legacy Typed Block 并物化（20260803_1700 持久化）。

    只读投影 + draft 语义：不宣称正式发布；历史回填无证据时才为
    unknown/legacy_unknown（禁止伪标 human_authored/offline_rule）。新资源包则
    使用其已校验的分资源 source truth，且仍不可通过 evaluate_course_publishability 门禁。
    """
    from app.services.content_block_persistence_service import materialize_blocks
    from app.schemas.typed_block import TypedContentBlock
    from app.services.typed_block_adapter import (
        adapt_course_slide_to_legacy_block,
        adapt_practice_guide_to_legacy_blocks,
        adapt_test_item_to_legacy_block,
    )

    blocks: list[TypedContentBlock] = []
    for slide in slides:
        try:
            _, slide_source = parse_handout_layout_marker(slide.layout_type)
        except ValueError as exc:
            raise PersonalizedRagStorageError(
                "typed block handout layout marker is invalid"
            ) from exc
        if slide_source != handout_source:
            raise PersonalizedRagStorageError(
                "typed block handout source does not match validated package source"
            )
        slide_execution_mode, slide_provider_role = (
            _require_typed_block_truth_for_resource_source(slide_source)
        )
        blocks.append(
            adapt_course_slide_to_legacy_block(
                course_id=course_id,
                slide_no=slide.slide_no,
                title=slide.title,
                layout_type=slide.layout_type,
                content_md=slide.content_md,
                generation_source=slide_execution_mode,
                provider_role=slide_provider_role,
            )
        )
    practice_execution_mode, practice_provider_role = (
        _require_typed_block_truth_for_resource_source(practice_source)
    )
    for guide in guides:
        guide_dict = {
            "id": guide.id,
            "title": guide.title,
            "objective": guide.objective,
            "steps": guide.steps,
        }
        blocks.extend(
            adapt_practice_guide_to_legacy_blocks(
                course_id=course_id,
                guide=guide_dict,
                generation_source=practice_execution_mode,
                provider_role=practice_provider_role,
            )
        )
    assessment_execution_mode, assessment_provider_role = (
        _require_typed_block_truth_for_resource_source(assessment_source)
    )
    for item in test_items:
        item_dict = {
            "id": item.id,
            "question": item.question,
            "options": item.options,
            "answer": item.answer,
            "explanation": item.explanation,
            "difficulty": item.difficulty,
            "knowledge_tags": item.knowledge_tags,
        }
        blocks.append(
            adapt_test_item_to_legacy_block(
                course_id=course_id,
                item=item_dict,
                generation_source=assessment_execution_mode,
                provider_role=assessment_provider_role,
            )
        )
    if blocks:
        materialize_blocks(db, blocks, operator="generation-persist")


def _materialize_generated_scenes(
    db: Session,
    *,
    course_id: int,
    slides: list[CourseSlide],
    chapter_objectives: dict[int, list[str]],
) -> None:
    """Materialize the course-player chain from the blocks just persisted.

    The Phase 4 package used to finish after writing legacy Typed Blocks.  That
    left the Stage 10 player with no persisted Scene/Action chain; only tests
    exercised the materializers.  The scene scope and truth below are read from
    each active Block revision.  In particular, this function never rewrites a
    formal block as demo merely to make the legacy player work: an invalid
    formal/legacy combination is rejected in the same transaction instead.
    """
    from app.models.typed_content_block import (
        TypedContentBlock as TypedContentBlockRow,
        TypedContentBlockRevision,
    )
    from app.schemas.scene import TypedScene, TypedSceneAction
    from app.schemas.scene_action_bodies import StepPayload
    from app.services.scene_service import (
        compute_action_content_hash_for_action,
        compute_scene_hash,
        materialize_actions,
        materialize_scene,
    )

    for slide in slides:
        slide_no = int(slide.slide_no or 0)
        if slide_no < 1:
            raise PersonalizedRagStorageError("generated slide must have a positive slide_no")
        block_id = f"legacy-{course_id}-slide-{slide_no}"
        block_row = db.scalar(
            select(TypedContentBlockRow).where(
                TypedContentBlockRow.course_id == course_id,
                TypedContentBlockRow.block_id == block_id,
            )
        )
        if block_row is None or block_row.active_revision_id is None:
            raise PersonalizedRagStorageError(
                "generated slide block was not materialized before scene persistence"
            )
        revision = db.get(TypedContentBlockRevision, block_row.active_revision_id)
        if revision is None:
            raise PersonalizedRagStorageError("generated slide block active revision is missing")
        if (
            revision.block_id != block_row.block_id
            or revision.course_id != course_id
            or revision.data_scope != block_row.data_scope
            or bool(revision.legacy) is not bool(block_row.legacy)
        ):
            raise PersonalizedRagStorageError(
                "generated slide block active revision identity is inconsistent"
            )
        if revision.data_scope == "formal" and revision.legacy:
            raise PersonalizedRagStorageError(
                "legacy generated block cannot be materialized into formal Scene"
            )

        scene_id = f"scene-course-{course_id}-slide-{slide_no}"
        action_id = f"action-course-{course_id}-slide-{slide_no}"
        action_seed = TypedSceneAction(
            action_id=action_id,
            action_type="step",
            scene_id=scene_id,
            scene_revision_hash="0" * 64,
            position=1,
            payload=StepPayload(action_type="step", step_no=1, total_steps=1),
            bind_block_id=block_id,
            canonical_source_anchor=revision.canonical_source_anchor,
            knowledge_insufficient=revision.canonical_source_anchor is None,
            execution_mode=revision.execution_mode,
            provider_role=revision.provider_role,
            data_scope=revision.data_scope,
            operator="generation-persist",
        )
        action_hash = compute_action_content_hash_for_action(action_seed)
        scene = TypedScene(
            scene_id=scene_id,
            course_id=course_id,
            position=slide_no,
            title=slide.title or f"Scene {slide_no}",
            scene_type="lecture",
            chapter_key=f"chapter-{slide_no}",
            learning_objectives=chapter_objectives.get(slide_no, []),
            knowledge_point_key=revision.knowledge_point_key,
            blocks=[
                {
                    "block_id": block_id,
                    "revision_hash": revision.revision_hash,
                    "role": "primary",
                }
            ],
            actions=[
                {
                    "action_id": action_id,
                    "position": 1,
                    "content_hash": action_hash,
                }
            ],
            execution_mode=revision.execution_mode,
            provider_role=revision.provider_role,
            data_scope=revision.data_scope,
            formal_gate_refs=revision.formal_gate_refs or [],
            audit_status=revision.audit_status,
            validator_version=revision.validator_version,
            stale=revision.stale,
            governance_revision=revision.governance_revision,
            legacy=revision.legacy,
            legacy_from=revision.legacy_from,
        )
        scene_hash = compute_scene_hash(scene)
        scene = TypedScene.model_validate(
            scene.model_dump(mode="json") | {"content_revision_hash": scene_hash}
        )
        action = TypedSceneAction.model_validate(
            action_seed.model_dump(mode="json")
            | {
                "scene_revision_hash": scene_hash,
                "content_hash": action_hash,
            }
        )
        if compute_action_content_hash_for_action(action) != action.content_hash:
            raise PersonalizedRagStorageError("generated Scene Action content hash mismatch")

        materialize_scene(db, scene, operator="generation-persist")
        materialize_actions(db, scene, [action], operator="generation-persist")


def load_personalized_rag_package(
    db: Session,
    *,
    course: Course,
) -> RagResourcePackage | None:
    slides = db.scalars(
        select(CourseSlide)
        .where(CourseSlide.course_id == course.id)
        .order_by(CourseSlide.slide_no)
    ).all()
    if not slides:
        return None
    try:
        _, handout_source = parse_handout_layout_marker(slides[0].layout_type)
    except ValueError:
        return None

    try:
        parsed_chapters: list[_ParsedHandoutChapter] = []
        for slide in slides:
            identity = parse_handout_layout_marker(slide.layout_type)
            if identity != (PERSONALIZED_RAG_CONTRACT_VERSION, handout_source):
                raise PersonalizedRagStorageError(
                    "handout marker identity changed within one course"
                )
            if slide.used_chunk_ids is not None:
                raise PersonalizedRagStorageError(
                    "Phase 4 handout cannot contain chunk identifiers"
                )
            parsed_chapters.append(
                _parse_handout_chapter(
                    title=slide.title,
                    markdown=slide.content_md or "",
                )
            )
        handout_objectives = _derive_handout_objectives(
            [item.chapter for item in parsed_chapters]
        )

        guide_rows = db.scalars(
            select(PracticeGuide)
            .where(PracticeGuide.course_id == course.id)
            .order_by(PracticeGuide.id)
        ).all()
        if not guide_rows:
            raise PersonalizedRagStorageError("Phase 4 practice guide is missing")
        guides: list[RagPracticeGuide] = []
        for row in guide_rows:
            steps_storage = RagPracticeStepsStorage.model_validate(row.steps)
            guides.append(
                RagPracticeGuide(
                    learner_segment=steps_storage.learner_segment,
                    resource_source=steps_storage.resource_source,
                    title=row.title,
                    objective=row.objective or "",
                    prerequisites=row.prerequisites or [],
                    steps=steps_storage.steps,
                    expected_deliverables=steps_storage.expected_deliverables,
                    validation_criteria=row.acceptance_criteria or [],
                    common_errors=row.common_errors or [],
                    troubleshooting=row.troubleshooting or [],
                    knowledge_tags=steps_storage.knowledge_tags,
                )
            )

        assessment_rows = db.scalars(
            select(CourseTestItem)
            .where(CourseTestItem.course_id == course.id)
            .order_by(CourseTestItem.id)
        ).all()
        if not assessment_rows:
            raise PersonalizedRagStorageError("Phase 4 assessment is missing")
        assessment_items: list[RagAssessmentItem] = []
        assessment_title: str | None = None
        assessment_segment = None
        assessment_source = None
        for row in assessment_rows:
            item_storage = RagAssessmentItemStorage.model_validate(
                row.knowledge_tags
            )
            if assessment_title is None:
                assessment_title = item_storage.assessment_title
                assessment_segment = item_storage.learner_segment
                assessment_source = item_storage.resource_source
            elif assessment_title != item_storage.assessment_title:
                raise PersonalizedRagStorageError(
                    "assessment title changed within one course"
                )
            options_storage = RagAssessmentOptionListStorage(
                options=row.options or []
            )
            assessment_items.append(
                RagAssessmentItem(
                    learner_segment=item_storage.learner_segment,
                    resource_source=item_storage.resource_source,
                    item_id=item_storage.item_id,
                    question_type=row.question_type,
                    prompt=row.question,
                    options=options_storage.options,
                    reference_answer=row.answer or "",
                    explanation=row.explanation or "",
                    assessment_dimension=item_storage.assessment_dimension,
                    knowledge_tags=item_storage.knowledge_tags,
                    difficulty=item_storage.difficulty,
                    expected_capability=item_storage.expected_capability,
                    score=row.score or 0,
                )
            )

        path_rows = db.scalars(
            select(LearningPath)
            .where(LearningPath.course_id == course.id)
            .order_by(LearningPath.id)
        ).all()
        if len(path_rows) != 1:
            raise PersonalizedRagStorageError(
                "Phase 4 course must have exactly one learning path"
            )
        path_row = path_rows[0]
        path_storage = RagLearningPathStorage.model_validate(path_row.path_nodes)
        learning_path = RagLearningPath(
            learner_segment=path_storage.learner_segment,
            resource_source=path_storage.resource_source,
            nodes=path_storage.nodes,
            current_node_id=path_row.current_node,
            next_recommendation=path_row.next_recommendation or "",
        )
        handout = RagHandout(
            learner_segment=guides[0].learner_segment,
            resource_source=handout_source,
            title=course.title,
            summary=course.summary or "",
            learning_objectives=handout_objectives,
            chapters=[item.chapter for item in parsed_chapters],
        )
        assessment = RagAssessment(
            learner_segment=assessment_segment,
            resource_source=assessment_source,
            title=assessment_title or "",
            items=assessment_items,
        )
        return RagResourcePackage(
            handout=handout,
            practice_guides=guides,
            assessment=assessment,
            learning_path=learning_path,
            sources=RagResourceSources(
                handout=handout_source,
                practice=guides[0].resource_source,
                assessment=assessment.resource_source,
                learning_path=learning_path.resource_source,
            ),
        )
    except (ValidationError, TypeError, ValueError) as exc:
        if isinstance(exc, PersonalizedRagStorageError):
            raise
        raise PersonalizedRagStorageError(
            "stored Phase 4 RAG package failed Schema validation"
        ) from exc


def _serialize_handout_chapter(
    chapter: RagHandoutChapter,
) -> str:
    validated = RagHandoutChapter.model_validate(chapter.model_dump(mode="json"))
    objectives_storage = RagHandoutLearningObjectivesStorage(
        chapter_id=validated.chapter_id,
        chapter_objectives=validated.learning_objectives,
    )
    payloads: tuple[Any, ...] = (
        objectives_storage.model_dump(mode="json"),
        validated.knowledge_tags,
        validated.explanation,
        validated.worked_example,
        validated.common_misunderstandings,
        validated.checkpoint,
    )
    return "\n\n".join(
        f"{heading}\n{json.dumps(payload, ensure_ascii=False, separators=(',', ':'))}"
        for heading, payload in zip(_HANDOUT_HEADINGS, payloads, strict=True)
    )


def _parse_handout_chapter(
    *,
    title: str,
    markdown: str,
) -> _ParsedHandoutChapter:
    headings = _HEADING_PATTERN.findall(markdown)
    if tuple(headings) != _HANDOUT_HEADINGS:
        raise PersonalizedRagStorageError(
            "handout Markdown headings do not match the V1 codec"
        )
    values: list[Any] = []
    for index, heading in enumerate(_HANDOUT_HEADINGS):
        start = markdown.index(heading) + len(heading)
        end = (
            markdown.index(_HANDOUT_HEADINGS[index + 1], start)
            if index + 1 < len(_HANDOUT_HEADINGS)
            else len(markdown)
        )
        raw_payload = markdown[start:end].strip()
        try:
            values.append(json.loads(raw_payload))
        except json.JSONDecodeError as exc:
            raise PersonalizedRagStorageError(
                "handout Markdown contains an invalid V1 payload"
            ) from exc
    objectives = RagHandoutLearningObjectivesStorage.model_validate(values[0])
    chapter = RagHandoutChapter(
        chapter_id=objectives.chapter_id,
        title=title,
        learning_objectives=objectives.chapter_objectives,
        knowledge_tags=values[1],
        explanation=values[2],
        worked_example=values[3],
        common_misunderstandings=values[4],
        checkpoint=values[5],
    )
    return _ParsedHandoutChapter(
        chapter=chapter,
    )


def _render_handout_chapter_html(chapter: RagHandoutChapter) -> str:
    paragraphs = "".join(
        f"<p>{escape(paragraph)}</p>"
        for paragraph in chapter.explanation.split("\n\n")
        if paragraph
    )
    objectives = "".join(
        f"<li>{escape(item)}</li>" for item in chapter.learning_objectives
    )
    misunderstandings = "".join(
        f"<li>{escape(item)}</li>" for item in chapter.common_misunderstandings
    )
    tags = "".join(f"<li>{escape(tag)}</li>" for tag in chapter.knowledge_tags)
    return (
        '<section data-contract-version="phase4.rag.v1">'
        f"<h2>{escape(chapter.title)}</h2>"
        f"<h3>学习目标</h3><ul>{objectives}</ul>"
        f"<h3>课程结构标签</h3><ul>{tags}</ul>"
        f"<h3>核心讲解</h3>{paragraphs}"
        f"<h3>情境示例</h3><p>{escape(chapter.worked_example)}</p>"
        f"<h3>常见误区</h3><ul>{misunderstandings}</ul>"
        f"<h3>本章检查点</h3><p>{escape(chapter.checkpoint)}</p>"
        "</section>"
    )


def _required_id(value: int | None) -> int:
    if value is None:
        raise PersonalizedRagStorageError("persisted resource did not receive an id")
    return value


def _derive_handout_objectives(
    chapters: list[RagHandoutChapter],
) -> list[str]:
    return list(
        dict.fromkeys(
            objective
            for chapter in chapters
            for objective in chapter.learning_objectives
        )
    )
