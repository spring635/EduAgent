"""Atomic non-legacy promotion for a sealed formal Provider session.

Strict formal generation deliberately stores its Phase-4 package without the
historical legacy TypedBlock adapter.  This module is the only bridge from a
sealed ``provider_acceptance`` run to publishable Block/Scene/Action data.  It
is designed as an ``after_seal_hook`` for
``complete_formal_provider_session`` and must never commit independently.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models.course import Course
from app.models.formal_evidence import FormalAcceptanceRun, FormalSessionTaskBinding
from app.models.generation import GenerationTask
from app.models.knowledge import CanonicalChunk, IndexVersion
from app.models.mastery import CourseKnowledgePointMapping, KnowledgePoint
from app.schemas.scene import TypedScene, TypedSceneAction
from app.schemas.scene_action_bodies import StepPayload
from app.schemas.typed_block import FormalGateRef, TypedContentBlock
from app.schemas.typed_block_bodies import ConceptBody
from app.services.canonical_hash_service import canonical_sha256
from app.services.content_block_persistence_service import (
    evaluate_course_publishability,
    materialize_blocks,
)
from app.services.content_block_revision import compute_block_revision_hash
from app.services.courseware_evidence_adapter import read_task_owned_evidence_sidecar
from app.services.formal_evidence_service import (
    FormalEvidenceError,
    record_formal_gate_artifact,
    resolve_sealed_formal_session_task_binding,
)
from app.services.formal_generation_service import (
    FormalGenerationRejected,
    formal_generation_target_from_context,
    verify_persisted_formal_provider_receipt,
)
from app.services.knowledge_authority import DatabaseKnowledgeAuthority
from app.services.mastery_projection_service import materialize_rag_knowledge_points
from app.services.personalized_rag_storage_service import load_personalized_rag_package
from app.services.scene_service import (
    compute_action_content_hash_for_action,
    compute_scene_hash,
    materialize_actions,
    materialize_scene,
    scene_publishable,
)


class FormalGenerationPromotionError(RuntimeError):
    """The sealed Provider result cannot be promoted to formal courseware."""


_PERSONAS = frozenset({"beginner", "backend_developer", "knowledge_operator"})
_GATES = ("REAL_LLM", "quality_gate")
_TARGET_CONTEXT_FIELDS = frozenset(
    {
        "reservation_id",
        "persona",
        "formal_session_task_binding_id",
        "course_id",
        "course_knowledge_binding_id",
        "knowledge_base_id",
        "knowledge_base_version",
        "index_version_id",
        "index_key",
    }
)


@dataclass(frozen=True)
class FormalGenerationPromotionResult:
    """Safe IDs produced by one all-or-nothing course promotion."""

    persona: str
    generation_task_id: int
    course_id: int
    block_ids: tuple[str, ...]
    scene_ids: tuple[str, ...]
    action_ids: tuple[str, ...]


@dataclass(frozen=True)
class _PromotionCandidate:
    persona: str
    binding: FormalSessionTaskBinding
    task: GenerationTask
    course: Course
    target_context: dict[str, object]
    package: Any
    sidecar: Any
    physical_dispatches: int
    actual_cost_cny_micros: int


def promote_sealed_formal_generation_bundle(
    db: Session,
    formal_acceptance_run: FormalAcceptanceRun,
) -> tuple[FormalGenerationPromotionResult, ...]:
    """Materialize and publish all three formal courses in one transaction.

    The caller must be ``complete_formal_provider_session(...,
    after_seal_hook=promote_sealed_formal_generation_bundle)``.  Any failure
    is raised before this function returns; the caller's hook contract then
    rolls the tentative sealed PASS back to a durable ``promotion_failed``
    terminal receipt.  This function itself never calls ``commit``.
    """

    _assert_sealed_provider_run(formal_acceptance_run)
    with db.begin_nested():
        candidates = _load_and_validate_candidates(
            db,
            formal_acceptance_run=formal_acceptance_run,
        )
        total_physical = sum(item.physical_dispatches for item in candidates)
        total_cost = sum(item.actual_cost_cny_micros for item in candidates)
        if (
            total_physical != int(formal_acceptance_run.physical_dispatches)
            or total_physical != int(formal_acceptance_run.logical_dispatches)
            or total_cost != int(formal_acceptance_run.actual_cost_cny_micros)
        ):
            raise FormalGenerationPromotionError(
                "formal_provider_session_cost_or_dispatch_mismatch"
            )

        results: list[FormalGenerationPromotionResult] = []
        for candidate in candidates:
            results.append(
                _promote_course(
                    db,
                    formal_acceptance_run=formal_acceptance_run,
                    candidate=candidate,
                )
            )
        db.flush()
    return tuple(results)


def _assert_sealed_provider_run(run: FormalAcceptanceRun) -> None:
    if (
        not isinstance(getattr(run, "id", None), int)
        or run.id < 1
        or run.status != "SEALED_PASS"
        or run.run_kind != "provider_acceptance"
        or run.data_scope != "formal"
        or run.execution_mode != "real_provider"
        or run.provider_role != "generation"
        or run.provider_session_reservation_id is None
    ):
        raise FormalGenerationPromotionError("sealed_formal_provider_run_required")


def _load_and_validate_candidates(
    db: Session,
    *,
    formal_acceptance_run: FormalAcceptanceRun,
) -> list[_PromotionCandidate]:
    rows = list(
        db.scalars(
            select(FormalSessionTaskBinding)
            .where(
                FormalSessionTaskBinding.reservation_id
                == formal_acceptance_run.provider_session_reservation_id
            )
            .order_by(FormalSessionTaskBinding.persona)
        )
    )
    by_persona = {row.persona: row for row in rows}
    if set(by_persona) != _PERSONAS or len(rows) != len(_PERSONAS):
        raise FormalGenerationPromotionError("formal_generation_bundle_incomplete")
    if len({row.bundle_id for row in rows}) != 1:
        raise FormalGenerationPromotionError("formal_generation_bundle_not_atomic")

    candidates: list[_PromotionCandidate] = []
    for persona in sorted(_PERSONAS):
        binding = by_persona[persona]
        try:
            binding = resolve_sealed_formal_session_task_binding(
                db,
                formal_acceptance_run_id=formal_acceptance_run.id,
                persona=persona,
                generation_task_id=binding.generation_task_id,
            )
        except FormalEvidenceError as exc:
            raise FormalGenerationPromotionError(
                "sealed_formal_generation_binding_invalid"
            ) from exc
        task = db.get(GenerationTask, binding.generation_task_id)
        course = db.get(Course, binding.course_id)
        if (
            task is None
            or course is None
            or task.status != "completed"
            or task.result_course_id != course.id
            or course.generation_task_id != task.id
            or course.user_id != task.user_id
            or course.status != "draft"
            or int(task.model_repair_count or 0) != 0
        ):
            raise FormalGenerationPromotionError("formal_generation_task_not_promotable")
        target_context = _target_context_for_binding(db, binding=binding)
        try:
            formal_generation_target_from_context(
                db,
                task=task,
                raw_target=target_context,
            )
        except FormalGenerationRejected as exc:
            raise FormalGenerationPromotionError(
                "formal_generation_knowledge_target_invalid"
            ) from exc
        physical, cost = _assert_task_provider_receipt(task, binding=binding)
        package = load_personalized_rag_package(db, course=course)
        if package is None:
            raise FormalGenerationPromotionError("formal_generation_package_missing")
        if any(
            source != "real_llm"
            for source in (
                package.sources.handout,
                package.sources.practice,
                package.sources.assessment,
                package.sources.learning_path,
            )
        ):
            raise FormalGenerationPromotionError("formal_generation_package_non_provider")
        sidecar_read = read_task_owned_evidence_sidecar(
            db,
            course=course,
            phase4_package=package,
        )
        if sidecar_read.status != "available" or sidecar_read.sidecar is None:
            raise FormalGenerationPromotionError("formal_generation_sidecar_unavailable")
        _assert_formal_sidecar_for_package(
            sidecar=sidecar_read.sidecar,
            task=task,
            course=course,
            package=package,
        )
        candidates.append(
            _PromotionCandidate(
                persona=persona,
                binding=binding,
                task=task,
                course=course,
                target_context=target_context,
                package=package,
                sidecar=sidecar_read.sidecar,
                physical_dispatches=physical,
                actual_cost_cny_micros=cost,
            )
        )
    return candidates


def _target_context_for_binding(
    db: Session,
    *,
    binding: FormalSessionTaskBinding,
) -> dict[str, object]:
    from app.models.formal_evidence import FormalSessionReservation
    from app.models.storm import CourseKnowledgeBinding

    reservation = db.get(FormalSessionReservation, binding.reservation_id)
    knowledge_binding = db.get(
        CourseKnowledgeBinding,
        binding.course_knowledge_binding_id,
    )
    index = (
        db.get(IndexVersion, knowledge_binding.index_version_id)
        if knowledge_binding is not None
        else None
    )
    if reservation is None or knowledge_binding is None or index is None:
        raise FormalGenerationPromotionError("formal_generation_knowledge_target_invalid")
    payload = {
        "reservation_id": reservation.reservation_id,
        "persona": binding.persona,
        "formal_session_task_binding_id": binding.id,
        "course_id": binding.course_id,
        "course_knowledge_binding_id": binding.course_knowledge_binding_id,
        "knowledge_base_id": knowledge_binding.knowledge_base_id,
        "knowledge_base_version": knowledge_binding.knowledge_base_version,
        "index_version_id": knowledge_binding.index_version_id,
        "index_key": index.index_key,
    }
    if set(payload) != _TARGET_CONTEXT_FIELDS:
        raise FormalGenerationPromotionError("formal_generation_knowledge_target_invalid")
    return payload


def _assert_task_provider_receipt(
    task: GenerationTask,
    *,
    binding: FormalSessionTaskBinding,
) -> tuple[int, int]:
    """Use the same sealed task receipt verifier as feedback projection."""

    try:
        receipt = verify_persisted_formal_provider_receipt(
            task,
            initial_provider_request_count=int(binding.initial_provider_request_count),
            initial_model_repair_count=int(binding.initial_model_repair_count),
        )
    except FormalGenerationRejected as exc:
        raise FormalGenerationPromotionError("formal_provider_cost_or_dispatch_invalid") from exc
    return int(receipt["physical_dispatches"]), int(receipt["actual_cost_cny_micros"])


def _assert_formal_sidecar_for_package(
    *,
    sidecar: Any,
    task: GenerationTask,
    course: Course,
    package: Any,
) -> None:
    if (
        getattr(sidecar, "task_id", None) != task.id
        or getattr(sidecar, "course_id", None) != course.id
        or tuple(getattr(sidecar, "missing_point_ids", ()))
    ):
        raise FormalGenerationPromotionError("formal_generation_sidecar_invalid")
    summaries = tuple(getattr(sidecar, "receipt_summaries", ()))
    bindings = tuple(getattr(sidecar, "artifact_bindings", ()))
    if not summaries or not bindings:
        raise FormalGenerationPromotionError("formal_generation_sidecar_invalid")
    for summary in summaries:
        if (
            getattr(summary, "invocation_mode", None) != "live"
            or getattr(summary, "invocation_kind", None) != "initial"
            or getattr(summary, "outcome", None) != "accepted"
            or int(getattr(summary, "physical_dispatch_count", -1)) != 1
            or int(getattr(summary, "transport_retry_count", -1)) != 0
            or int(getattr(summary, "local_repair_count", -1)) != 0
        ):
            raise FormalGenerationPromotionError("formal_generation_sidecar_non_strict")
    expected_selectors = {
        f"handout.chapter:{chapter.chapter_id}" for chapter in package.handout.chapters
    }
    by_selector = {
        str(getattr(binding, "artifact_selector", "")): binding
        for binding in bindings
    }
    if len(by_selector) != len(bindings) or not expected_selectors.issubset(by_selector):
        raise FormalGenerationPromotionError("formal_generation_sidecar_chapter_missing")
    for selector in expected_selectors:
        binding = by_selector[selector]
        if (
            getattr(binding, "artifact_kind", None) != "handout_chapter"
            or tuple(getattr(binding, "missing_point_ids", ()))
            or not tuple(getattr(binding, "canonical_chunk_refs", ()))
        ):
            raise FormalGenerationPromotionError("formal_generation_sidecar_chapter_invalid")


def _promote_course(
    db: Session,
    *,
    formal_acceptance_run: FormalAcceptanceRun,
    candidate: _PromotionCandidate,
) -> FormalGenerationPromotionResult:
    target = formal_generation_target_from_context(
        db,
        task=candidate.task,
        raw_target=candidate.target_context,
    )
    authority = DatabaseKnowledgeAuthority(
        db,
        knowledge_base_id=target.knowledge_base_id,
        data_scope="formal",
        index_key=target.index_key,
        allow_keyword_fallback=False,
    )
    points = materialize_rag_knowledge_points(db, data_scope="formal")
    bindings = {
        binding.artifact_selector: binding
        for binding in candidate.sidecar.artifact_bindings
    }
    blocks: list[TypedContentBlock] = []
    lineage_by_tag: dict[str, int] = {}
    block_by_chapter: dict[str, TypedContentBlock] = {}
    position = 1
    for chapter_position, chapter in enumerate(candidate.package.handout.chapters, start=1):
        sidecar_binding = bindings[f"handout.chapter:{chapter.chapter_id}"]
        anchor_ref = _resolve_exact_canonical_ref(
            db,
            authority=authority,
            target=target,
            refs=tuple(sidecar_binding.canonical_chunk_refs),
        )
        primary_block: TypedContentBlock | None = None
        for tag in chapter.knowledge_tags:
            point = points.get(tag)
            if point is None or point.data_scope != "formal" or point.status != "active":
                raise FormalGenerationPromotionError("formal_generation_knowledge_point_invalid")
            block = _build_formal_block(
                db,
                formal_acceptance_run=formal_acceptance_run,
                course=candidate.course,
                chapter=chapter,
                chapter_position=chapter_position,
                tag=tag,
                point=point,
                anchor_ref=anchor_ref,
                index_version_id=target.index_version_id,
                position=position,
                sidecar_sha256=str(getattr(candidate.sidecar, "sidecar_sha256", "")),
            )
            position += 1
            materialize_blocks(db, [block], operator="formal-provider-promotion")
            lineages = authority.record_lineage(
                artifact_type="typed_content_block_revision",
                artifact_id=block.block_id,
                artifact_version=block.revision_hash or "",
                canonical_refs=[anchor_ref.model_dump(mode="python")],
                execution_mode="real_provider",
                provider_role="generation",
                formal_gate_refs={
                    "run_id": formal_acceptance_run.run_id,
                    "session_id": formal_acceptance_run.session_id,
                    "artifacts": [
                        ref.model_dump(mode="json") for ref in block.formal_gate_refs
                    ],
                },
                index_version_id=target.index_version_id,
                strict_current_index=True,
            )
            if len(lineages) != 1:
                raise FormalGenerationPromotionError("formal_generation_lineage_invalid")
            lineage, _created = lineages[0]
            if (
                lineage.resolution_status != "resolved"
                or lineage.freshness_status != "fresh"
            ):
                raise FormalGenerationPromotionError("formal_generation_lineage_invalid")
            lineage.review_status = "reviewed"
            db.flush()
            lineage_by_tag.setdefault(tag, lineage.id)
            blocks.append(block)
            if primary_block is None:
                primary_block = block
        if primary_block is None:
            raise FormalGenerationPromotionError("formal_generation_chapter_without_tags")
        block_by_chapter[chapter.chapter_id] = primary_block

    _materialize_approved_course_mappings(
        db,
        course=candidate.course,
        points=points,
        lineage_by_tag=lineage_by_tag,
    )
    scenes, actions = _materialize_formal_scenes(
        db,
        course=candidate.course,
        package=candidate.package,
        block_by_chapter=block_by_chapter,
    )
    required_goals = sorted(f"rag:{tag}" for tag in lineage_by_tag)
    verdict = evaluate_course_publishability(
        db,
        candidate.course.id,
        required_goals=required_goals,
    )
    if verdict.get("course_publishable") is not True:
        raise FormalGenerationPromotionError("formal_generation_course_publish_blocked")
    candidate.course.status = "published"
    db.flush()
    return FormalGenerationPromotionResult(
        persona=candidate.persona,
        generation_task_id=candidate.task.id,
        course_id=candidate.course.id,
        block_ids=tuple(block.block_id for block in blocks),
        scene_ids=tuple(scene.scene_id for scene in scenes),
        action_ids=tuple(action.action_id for action in actions),
    )


def _resolve_exact_canonical_ref(
    db: Session,
    *,
    authority: DatabaseKnowledgeAuthority,
    target: Any,
    refs: Sequence[Any],
):
    for ref in refs:
        if (
            getattr(ref, "knowledge_base_id", None) != target.knowledge_base_id
            or getattr(ref, "knowledge_base_version", None)
            != target.knowledge_base_version
        ):
            continue
        resolved = authority.resolve_selector(ref.model_dump(mode="python"))
        if resolved is None or resolved.verification_status != "verified":
            continue
        row = db.scalar(
            select(CanonicalChunk).where(
                CanonicalChunk.knowledge_base_id == target.knowledge_base_id,
                CanonicalChunk.knowledge_base_version == target.knowledge_base_version,
                CanonicalChunk.data_scope == "formal",
                CanonicalChunk.chunk_id == ref.chunk_id,
                CanonicalChunk.chunk_version == ref.chunk_version,
                CanonicalChunk.content_sha256 == ref.content_sha256,
            )
        )
        if row is not None and row.verification_status == "verified":
            return ref
    raise FormalGenerationPromotionError("formal_generation_canonical_source_missing")


def _build_formal_block(
    db: Session,
    *,
    formal_acceptance_run: FormalAcceptanceRun,
    course: Course,
    chapter: Any,
    chapter_position: int,
    tag: str,
    point: KnowledgePoint,
    anchor_ref: Any,
    index_version_id: int,
    position: int,
    sidecar_sha256: str,
) -> TypedContentBlock:
    anchor_row = db.scalar(
        select(CanonicalChunk).where(
            CanonicalChunk.knowledge_base_id == anchor_ref.knowledge_base_id,
            CanonicalChunk.knowledge_base_version == anchor_ref.knowledge_base_version,
            CanonicalChunk.data_scope == "formal",
            CanonicalChunk.chunk_id == anchor_ref.chunk_id,
            CanonicalChunk.chunk_version == anchor_ref.chunk_version,
        )
    )
    if anchor_row is None:
        raise FormalGenerationPromotionError("formal_generation_canonical_source_missing")
    safe_tag = _stable_id_piece(tag)
    block_id = f"formal-{course.id}-chapter-{chapter_position}-{safe_tag}"
    text = str(chapter.explanation).strip()[:2000]
    if len(text) < 1:
        raise FormalGenerationPromotionError("formal_generation_block_content_missing")
    draft = TypedContentBlock(
        block_id=block_id,
        block_type="concept",
        block_category="required_knowledge",
        course_id=course.id,
        position=position,
        title=str(chapter.title).strip()[:190],
        body=ConceptBody(block_type="concept", text=text, key_terms=[tag]),
        difficulty="intermediate",
        knowledge_point_key=f"rag:{tag}",
        knowledge_point_id=point.id,
        knowledge_point_version=point.version,
        canonical_source_anchor={
            "document_version_id": anchor_row.document_version_id,
            "canonical_chunk_id": anchor_row.id,
            "index_version_id": index_version_id,
        },
        knowledge_tags=[tag],
        execution_mode="real_provider",
        provider_role="generation",
        data_scope="formal",
        audit_status="passed",
        legacy=False,
    )
    revision_hash = compute_block_revision_hash(draft)
    refs: list[FormalGateRef] = []
    identity = {
        "course_id": course.id,
        "block_id": block_id,
        "block_revision_hash": revision_hash,
    }
    for gate in _GATES:
        artifact = record_formal_gate_artifact(
            db,
            formal_acceptance_run_id=formal_acceptance_run.id,
            gate=gate,
            course_id=course.id,
            block_id=block_id,
            block_revision_hash=revision_hash,
            artifact_hash=canonical_sha256(
                {
                    "contract_version": "formal-generation-promotion-gate.v1",
                    "run_id": formal_acceptance_run.run_id,
                    "session_id": formal_acceptance_run.session_id,
                    "gate": gate,
                    "subject": identity,
                    "sidecar_sha256": sidecar_sha256,
                }
            ),
            session_id=formal_acceptance_run.session_id,
            subject_type="typed_content_block",
            subject_identity=identity,
            execution_mode="real_provider",
            provider_role="generation",
        )
        refs.append(
            FormalGateRef(
                gate=gate,
                status="PASS",
                artifact_id=artifact.id,
                artifact_hash=artifact.artifact_hash,
                session_id=artifact.session_id,
            )
        )
    return TypedContentBlock.model_validate(
        draft.model_dump(mode="json")
        | {
            "revision_hash": revision_hash,
            "formal_gate_refs": [ref.model_dump(mode="json") for ref in refs],
        }
    )


def _materialize_approved_course_mappings(
    db: Session,
    *,
    course: Course,
    points: Mapping[str, KnowledgePoint],
    lineage_by_tag: Mapping[str, int],
) -> None:
    for tag, lineage_id in sorted(lineage_by_tag.items()):
        point = points.get(tag)
        if point is None:
            raise FormalGenerationPromotionError("formal_generation_knowledge_point_invalid")
        existing = db.scalar(
            select(CourseKnowledgePointMapping).where(
                CourseKnowledgePointMapping.course_id == course.id,
                CourseKnowledgePointMapping.knowledge_point_id == point.id,
                CourseKnowledgePointMapping.data_scope == "formal",
            )
        )
        if existing is not None:
            raise FormalGenerationPromotionError("formal_generation_course_mapping_exists")
        db.add(
            CourseKnowledgePointMapping(
                course_id=course.id,
                knowledge_point_id=point.id,
                data_scope="formal",
                mapping_version=1,
                mapping_role="core",
                review_status="approved",
                source_lineage_id=lineage_id,
                # Mapping eligibility is still independently decided by the
                # sealed LearningEventTruth gate.  Do not invent global gate
                # PASS strings here merely to make a later mastery replay pass.
                formal_gate_refs=None,
            )
        )
    db.flush()


def _materialize_formal_scenes(
    db: Session,
    *,
    course: Course,
    package: Any,
    block_by_chapter: Mapping[str, TypedContentBlock],
) -> tuple[list[TypedScene], list[TypedSceneAction]]:
    scenes: list[TypedScene] = []
    actions: list[TypedSceneAction] = []
    for position, chapter in enumerate(package.handout.chapters, start=1):
        block = block_by_chapter.get(chapter.chapter_id)
        if block is None or block.revision_hash is None or block.canonical_source_anchor is None:
            raise FormalGenerationPromotionError("formal_generation_scene_block_missing")
        stable_chapter = _stable_id_piece(chapter.chapter_id)
        scene_id = f"formal-{course.id}-scene-{position}-{stable_chapter}"
        action_id = f"formal-{course.id}-action-{position}-{stable_chapter}"
        action_seed = TypedSceneAction(
            action_id=action_id,
            action_type="step",
            scene_id=scene_id,
            scene_revision_hash="0" * 64,
            position=1,
            payload=StepPayload(action_type="step", step_no=1, total_steps=1),
            bind_block_id=block.block_id,
            canonical_source_anchor=block.canonical_source_anchor,
            knowledge_insufficient=False,
            execution_mode="real_provider",
            provider_role="generation",
            data_scope="formal",
            operator="formal-provider-promotion",
        )
        action_hash = compute_action_content_hash_for_action(action_seed)
        scene = TypedScene(
            scene_id=scene_id,
            course_id=course.id,
            position=position,
            title=str(chapter.title).strip()[:200],
            scene_type="lecture",
            chapter_key=chapter.chapter_id,
            learning_objectives=list(chapter.learning_objectives),
            knowledge_point_key=block.knowledge_point_key,
            blocks=[
                {
                    "block_id": block.block_id,
                    "revision_hash": block.revision_hash,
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
            execution_mode="real_provider",
            provider_role="generation",
            data_scope="formal",
            # Scene and Action are bound through their exact referenced Block
            # revision; Actions have no independent gate field in the frozen
            # Stage-10 contract, so their scene_revision + bind_block edges
            # carry the same immutable FormalGateArtifact references.
            formal_gate_refs=block.formal_gate_refs,
            audit_status="passed",
            stale=False,
            legacy=False,
        )
        scene_hash = compute_scene_hash(scene)
        scene = TypedScene.model_validate(
            scene.model_dump(mode="json") | {"content_revision_hash": scene_hash}
        )
        action = TypedSceneAction.model_validate(
            action_seed.model_dump(mode="json")
            | {"scene_revision_hash": scene_hash, "content_hash": action_hash}
        )
        materialize_scene(db, scene, operator="formal-provider-promotion")
        materialize_actions(db, scene, [action], operator="formal-provider-promotion")
        publishable, blockers = scene_publishable(db, scene, [action])
        if not publishable:
            raise FormalGenerationPromotionError(
                "formal_generation_scene_publish_blocked: " + "; ".join(blockers)
            )
        scenes.append(scene)
        actions.append(action)
    return scenes, actions


def _stable_id_piece(value: object) -> str:
    normalized = re.sub(r"[^a-z0-9]+", "-", str(value).lower()).strip("-")
    if not normalized:
        raise FormalGenerationPromotionError("formal_generation_stable_id_invalid")
    return normalized[:24].rstrip("-")
