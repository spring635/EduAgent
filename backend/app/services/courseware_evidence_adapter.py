from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from app.models.course import Course
from app.models.generation import AgentLog, GenerationTask
from app.schemas.evidence_sidecar import (
    CanonicalChunkRef,
    EvidenceSidecar,
    EvidenceSidecarPointer,
    EvidenceSidecarPolicy,
)
from app.schemas.courseware import CoursewareDeck
from app.schemas.courseware_evidence import (
    CoursewareEvidenceCitation,
    CoursewareEvidenceOverlay,
    CoursewareProjectionTrace,
    CoursewareSlideEvidence,
)
from app.schemas.personalized_rag import RagResourcePackage
from app.services.canonical_hash_service import canonical_sha256
from app.services.evidence_sidecar_service import (
    EvidenceSidecarIntegrityError,
    audit_connection,
    audit_persisted_sidecar_authority,
    evidence_sidecar_agent_log_metadata,
)
from app.services.courseware_service import CoursewareProjection
from app.services.knowledge_authority import KnowledgeAuthority
from app.services.markdown_knowledge_service import MarkdownKnowledgeBase


TaskOwnedSidecarStatus = Literal[
    "available",
    "not_available",
    "missing",
    "isolated",
    "tampered",
]


@dataclass(frozen=True)
class TaskOwnedEvidenceSidecarRead:
    """Internal read result; only the safe status is suitable for an API DTO."""

    status: TaskOwnedSidecarStatus
    sidecar: EvidenceSidecar | None = None

    def __post_init__(self) -> None:
        if (self.status == "available") != (self.sidecar is not None):
            raise ValueError("only an available read may carry a sidecar")


def adapt_courseware_evidence(
    *,
    projection: CoursewareProjection,
    sidecar_read: TaskOwnedEvidenceSidecarRead,
    authority: KnowledgeAuthority | None = None,
) -> CoursewareEvidenceOverlay:
    """Project exact task-owned bindings into a privacy-safe sibling overlay."""

    if sidecar_read.status != "available":
        return CoursewareEvidenceOverlay(status=sidecar_read.status)

    try:
        deck, trace = _validated_courseware_projection(projection)
        sidecar = EvidenceSidecar.model_validate(
            sidecar_read.sidecar.model_dump(mode="json")
        )
        if sidecar.phase4_package_sha256 != trace.phase4_package_sha256:
            raise EvidenceSidecarIntegrityError(
                "courseware projection package identity mismatch"
            )
        authority = authority or MarkdownKnowledgeBase()
        audit_persisted_sidecar_authority(sidecar, authority=authority)
        return _build_courseware_evidence_overlay(
            deck=deck,
            trace=trace,
            sidecar=sidecar,
            authority=authority,
        )
    except (
        AttributeError,
        EvidenceSidecarIntegrityError,
        KeyError,
        OSError,
        TypeError,
        ValueError,
    ):
        return CoursewareEvidenceOverlay(status="tampered")


def _validated_courseware_projection(
    projection: CoursewareProjection,
) -> tuple[CoursewareDeck, CoursewareProjectionTrace]:
    deck = CoursewareDeck.model_validate(projection.deck.model_dump(mode="json"))
    trace = CoursewareProjectionTrace.model_validate(
        projection.trace.model_dump(mode="json")
    )
    if canonical_sha256(deck) != trace.deck_sha256:
        raise EvidenceSidecarIntegrityError("courseware deck hash mismatch")
    if tuple(slide.slide_id for slide in deck.slides) != tuple(
        slide.slide_id for slide in trace.slides
    ):
        raise EvidenceSidecarIntegrityError("courseware projection slide mismatch")
    return deck, trace


def _build_courseware_evidence_overlay(
    *,
    deck: CoursewareDeck,
    trace: CoursewareProjectionTrace,
    sidecar: EvidenceSidecar,
    authority: KnowledgeAuthority,
) -> CoursewareEvidenceOverlay:
    bindings_by_selector = {
        binding.artifact_selector: binding
        for binding in sidecar.artifact_bindings
    }
    if len(bindings_by_selector) != len(sidecar.artifact_bindings):
        raise EvidenceSidecarIntegrityError("sidecar artifact selector is ambiguous")

    citation_cache: dict[tuple[str, str], CoursewareEvidenceCitation] = {}
    slide_evidence: list[CoursewareSlideEvidence] = []
    for deck_slide, slide_projection in zip(
        deck.slides,
        trace.slides,
        strict=True,
    ):
        if deck_slide.slide_id != slide_projection.slide_id:
            raise EvidenceSidecarIntegrityError(
                "courseware projection slide identity changed"
            )
        citations: list[CoursewareEvidenceCitation] = []
        missing_points: list[str] = []
        for selector in slide_projection.artifact_selectors:
            binding = bindings_by_selector.get(selector)
            if binding is None:
                raise EvidenceSidecarIntegrityError(
                    "courseware projection selector is not task-owned"
                )
            required_point_text = {
                point.required_point_id: point.text
                for point in binding.grounding_request_projection.required_points
            }
            for point_id in binding.missing_point_ids:
                point_text = required_point_text.get(point_id)
                if point_text is None:
                    raise EvidenceSidecarIntegrityError(
                        "courseware missing point has no canonical definition"
                    )
                if point_text not in missing_points:
                    missing_points.append(point_text)
            for ref in binding.canonical_chunk_refs:
                identity = (ref.chunk_id, ref.chunk_version)
                citation = citation_cache.get(identity)
                if citation is None:
                    citation = _canonical_verified_citation(
                        authority=authority,
                        ref=ref,
                    )
                    citation_cache[identity] = citation
                if citation not in citations:
                    citations.append(citation)

        slide_evidence.append(
            CoursewareSlideEvidence(
                slide_id=deck_slide.slide_id,
                status=_coverage_status(
                    citation_count=len(citations),
                    missing_count=len(missing_points),
                ),
                citations=tuple(citations),
                missing_points=tuple(missing_points),
            )
        )

    citation_count = sum(len(slide.citations) for slide in slide_evidence)
    missing_points = tuple(
        dict.fromkeys(
            point
            for slide in slide_evidence
            for point in slide.missing_points
        )
    )
    if citation_count == 0 and not missing_points:
        return CoursewareEvidenceOverlay(status="not_available")
    return CoursewareEvidenceOverlay(
        status=_coverage_status(
            citation_count=citation_count,
            missing_count=len(missing_points),
        ),
        slides=tuple(slide_evidence),
        missing_points=missing_points,
    )


def _canonical_verified_citation(
    *,
    authority: KnowledgeAuthority,
    ref: CanonicalChunkRef,
) -> CoursewareEvidenceCitation:
    resolved = authority.resolve_selector(ref.model_dump(mode="python"))
    if (
        resolved is None
        or resolved.verification_status != "verified"
        or resolved.verification_reasons
    ):
        raise EvidenceSidecarIntegrityError("canonical citation is not verified")
    resolved_ref = CanonicalChunkRef(
        knowledge_base_id=resolved.knowledge_base_id,
        knowledge_base_version=resolved.knowledge_base_version,
        chunk_id=resolved.chunk_id,
        chunk_version=resolved.chunk_version,
        source_path=resolved.source_path,
        heading_path=tuple(resolved.heading_path),
        occurrence_index=resolved.occurrence_index,
        identity_version=resolved.identity_version,
        parser_version=resolved.parser_version,
        source_version=resolved.source_version,
        content_sha256=resolved.content_sha256,
    )
    if resolved_ref != ref:
        raise EvidenceSidecarIntegrityError("canonical citation identity changed")
    return CoursewareEvidenceCitation(
        chunk_id=resolved.chunk_id,
        chunk_version=resolved.chunk_version,
        document_title=resolved.document_title,
        heading=resolved.heading,
        heading_path=tuple(resolved.heading_path),
        source_path=resolved.source_path,
        excerpt=resolved.excerpt,
        parser_version=resolved.parser_version,
        source_version=resolved.source_version,
        content_sha256=resolved.content_sha256,
        verification_status="verified",
    )


def _coverage_status(
    *,
    citation_count: int,
    missing_count: int,
) -> Literal[
    "not_available",
    "supported",
    "partially_supported",
    "knowledge_insufficient",
]:
    if citation_count > 0 and missing_count == 0:
        return "supported"
    if citation_count > 0 and missing_count > 0:
        return "partially_supported"
    if missing_count > 0:
        return "knowledge_insufficient"
    return "not_available"


def read_task_owned_evidence_sidecar(
    db: Session,
    *,
    course: Course,
    phase4_package: RagResourcePackage | None,
) -> TaskOwnedEvidenceSidecarRead:
    """Resolve only the course's explicit GenerationTask and exact sidecar pointer."""

    if course.generation_task_id is None:
        return _empty("not_available")
    task = db.get(GenerationTask, course.generation_task_id)
    if task is None:
        return _empty("tampered")
    if (
        task.status != "completed"
        or task.result_course_id != course.id
        or course.generation_task_id != task.id
        or task.user_id != course.user_id
    ):
        return _empty("tampered")

    options = task.generation_options
    if not isinstance(options, Mapping):
        return _empty("tampered")

    # A valid historical isolation is authoritative and cannot be undone by a
    # newer sidecar. A malformed historical pointer is an integrity failure.
    if "_evidence_meta" in options:
        if _historical_isolate_is_valid(
            db,
            task=task,
            course=course,
            raw_pointer=options["_evidence_meta"],
        ):
            return _empty("isolated")
        return _empty("tampered")

    policy_present = "_evidence_sidecar_policy" in options
    pointer_present = "_evidence_sidecar_meta" in options
    sidecar_rows = db.execute(
        select(AgentLog.id, AgentLog.output_data).where(
            AgentLog.task_id == task.id,
            AgentLog.agent_key == "evidence_sidecar",
        )
    ).mappings().all()
    if not policy_present and not pointer_present:
        return _empty("tampered" if sidecar_rows else "not_available")
    if not policy_present:
        return _empty("tampered")

    try:
        policy = EvidenceSidecarPolicy.model_validate(
            options["_evidence_sidecar_policy"]
        )
    except (TypeError, ValueError):
        return _empty("tampered")
    if (
        policy.required is not True
        or policy.task_id != task.id
        or policy.course_id != course.id
    ):
        return _empty("tampered")
    try:
        validated_package = RagResourcePackage.model_validate(phase4_package)
    except (TypeError, ValueError):
        return _empty("tampered")
    if canonical_sha256(validated_package) != policy.phase4_package_sha256:
        return _empty("tampered")
    if not pointer_present:
        return _empty("tampered" if sidecar_rows else "missing")
    try:
        pointer = EvidenceSidecarPointer.model_validate(
            options["_evidence_sidecar_meta"]
        )
    except (TypeError, ValueError):
        return _empty("tampered")
    if pointer.task_id != task.id or pointer.course_id != course.id:
        return _empty("tampered")

    pointed_log = db.get(AgentLog, pointer.agent_log_id)
    if pointed_log is None:
        return _empty("tampered" if sidecar_rows else "missing")
    if (
        len(sidecar_rows) != 1
        or sidecar_rows[0]["id"] != pointer.agent_log_id
        or pointed_log.task_id != task.id
        or pointed_log.agent_key != "evidence_sidecar"
    ):
        return _empty("tampered")
    input_data = pointed_log.input_data
    try:
        log_policy = EvidenceSidecarPolicy.model_validate(
            input_data.get("policy") if isinstance(input_data, Mapping) else None
        )
    except (TypeError, ValueError):
        return _empty("tampered")
    if (
        pointed_log.agent_name != "EvidenceSidecarBuilder"
        or pointed_log.status != "success"
        or pointed_log.error_message is not None
        or pointed_log.summary
        != "Deterministic task-owned evidence sidecar committed."
        or not isinstance(input_data, Mapping)
        or set(input_data) != {"policy"}
        or log_policy != policy
    ):
        return _empty("tampered")

    output = pointed_log.output_data
    if not isinstance(output, Mapping):
        return _empty("tampered")
    if "evidence_sidecar" not in output:
        if (
            set(output) == {"_evidence_sidecar_meta"}
            and output.get("_evidence_sidecar_meta")
            == evidence_sidecar_agent_log_metadata()
        ):
            return _empty("missing")
        return _empty("tampered")
    if output["evidence_sidecar"] is None:
        return _empty("tampered")
    try:
        sidecar = audit_connection(
            db.connection(),
            task_id=task.id,
            course_id=course.id,
            phase4_package=validated_package,
            sidecar_required=True,
        )
    except (EvidenceSidecarIntegrityError, SQLAlchemyError, TypeError, ValueError):
        return _empty("tampered")
    if sidecar is None:
        return _empty("tampered")
    return TaskOwnedEvidenceSidecarRead(status="available", sidecar=sidecar)


def _empty(status: TaskOwnedSidecarStatus) -> TaskOwnedEvidenceSidecarRead:
    return TaskOwnedEvidenceSidecarRead(status=status)


def _historical_isolate_is_valid(
    db: Session,
    *,
    task: GenerationTask,
    course: Course,
    raw_pointer: object,
) -> bool:
    pointer_keys = {
        "contract_version",
        "operation_id",
        "status",
        "validation_log_id",
        "occurred_at",
        "output_sha256",
    }
    if not isinstance(raw_pointer, Mapping) or set(raw_pointer) != pointer_keys:
        return False
    operation_id = raw_pointer.get("operation_id")
    log_id = raw_pointer.get("validation_log_id")
    occurred_at = raw_pointer.get("occurred_at")
    output_sha256 = raw_pointer.get("output_sha256")
    if (
        raw_pointer.get("contract_version") != "phase6.isolate.v1"
        or raw_pointer.get("status") != "isolated"
        or type(operation_id) is not str
        or not operation_id
        or type(log_id) is not int
        or log_id < 1
        or not _is_canonical_utc_timestamp(occurred_at)
        or not _is_sha256(output_sha256)
    ):
        return False

    logs = db.scalars(
        select(AgentLog).where(
            AgentLog.task_id == task.id,
            AgentLog.agent_key == "evidence_validation",
        )
    ).all()
    pointed_log = db.get(AgentLog, log_id)
    if (
        len(logs) != 1
        or pointed_log is None
        or logs[0].id != log_id
        or pointed_log.task_id != task.id
        or pointed_log.agent_key != "evidence_validation"
        or pointed_log.agent_name != "EvidenceValidator"
        or pointed_log.status != "success"
        or pointed_log.error_message is not None
    ):
        return False

    input_data = pointed_log.input_data
    output_data = pointed_log.output_data
    input_keys = {
        "contract_version",
        "operation_id",
        "mode",
        "task_id",
        "course_id",
        "candidate_set_sha256",
        "backup_sha256",
        "occurred_at",
        "output_sha256",
    }
    output_keys = {
        "contract_version",
        "operation_id",
        "validation_status",
        "task_id",
        "course_id",
        "isolated_references",
        "similarity_backfill_used",
        "source_replacement_performed",
    }
    if (
        not isinstance(input_data, Mapping)
        or set(input_data) != input_keys
        or not isinstance(output_data, Mapping)
        or set(output_data) != output_keys
    ):
        return False
    references = output_data.get("isolated_references")
    references_valid = _historical_references_are_valid(references)
    if (
        input_data.get("contract_version") != "phase6.isolate.v1"
        or input_data.get("operation_id") != operation_id
        or input_data.get("mode") != "historical_isolate"
        or type(input_data.get("task_id")) is not int
        or input_data.get("task_id") != task.id
        or type(input_data.get("course_id")) is not int
        or input_data.get("course_id") != course.id
        or not _is_sha256(input_data.get("candidate_set_sha256"))
        or not _is_sha256(input_data.get("backup_sha256"))
        or input_data.get("occurred_at") != occurred_at
        or input_data.get("output_sha256") != output_sha256
        or output_data.get("contract_version") != "phase6.isolate.v1"
        or output_data.get("operation_id") != operation_id
        or output_data.get("validation_status") != "isolated"
        or type(output_data.get("task_id")) is not int
        or output_data.get("task_id") != task.id
        or type(output_data.get("course_id")) is not int
        or output_data.get("course_id") != course.id
        or not references_valid
        or output_data.get("similarity_backfill_used") is not False
        or output_data.get("source_replacement_performed") is not False
        or canonical_sha256(output_data) != output_sha256
        or pointed_log.summary
        != (
            "Phase6 historical evidence isolate: "
            f"{len(references)} invalid references retained."
        )
    ):
        return False
    return True


def _historical_references_are_valid(value: object) -> bool:
    if type(value) is not list or not value:
        return False
    expected_keys = {
        "chunk_id",
        "occurrence_count",
        "slide_ids",
        "reason",
        "original_reference_preserved",
        "replacement_chunk_id",
    }
    chunk_ids: list[str] = []
    for item in value:
        if not isinstance(item, Mapping) or set(item) != expected_keys:
            return False
        chunk_id = item.get("chunk_id")
        occurrence_count = item.get("occurrence_count")
        slide_ids = item.get("slide_ids")
        reason = item.get("reason")
        if (
            type(chunk_id) is not str
            or not chunk_id.startswith("knowledge://")
            or type(occurrence_count) is not int
            or occurrence_count < 1
            or type(slide_ids) is not list
            or not slide_ids
            or any(type(slide_id) is not int or slide_id < 1 for slide_id in slide_ids)
            or slide_ids != sorted(slide_ids)
            or occurrence_count != len(slide_ids)
            or type(reason) is not str
            or not reason.strip()
            or item.get("original_reference_preserved") is not True
            or item.get("replacement_chunk_id") is not None
        ):
            return False
        chunk_ids.append(chunk_id)
    return len(chunk_ids) == len(set(chunk_ids))


def _is_sha256(value: object) -> bool:
    return (
        type(value) is str
        and len(value) == 64
        and all(character in "0123456789abcdef" for character in value)
    )


def _is_canonical_utc_timestamp(value: object) -> bool:
    if type(value) is not str:
        return False
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return False
    return (
        parsed.tzinfo is not None
        and parsed.utcoffset() == UTC.utcoffset(parsed)
        and parsed.astimezone(UTC).isoformat() == value
    )
