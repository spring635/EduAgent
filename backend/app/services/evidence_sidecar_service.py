from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import Connection, func, select
from sqlalchemy.orm import Session

from app.models.course import Course
from app.models.generation import AgentLog, GenerationTask
from app.schemas.evidence_sidecar import (
    ATTEMPT_CHAIN_CONTRACT_VERSION,
    EVIDENCE_SIDECAR_CONTRACT_VERSION,
    RECEIPT_SUMMARY_CONTRACT_VERSION,
    ArtifactEvidenceBinding,
    ArtifactKind,
    CanonicalChunkRef,
    ConsumptionAttemptChain,
    ConsumptionReceiptSummary,
    EvidenceSidecar,
    EvidenceSidecarPointer,
    EvidenceSidecarPolicy,
    GroundingRequestProjection,
)
from app.schemas.personalized_rag import RagResourcePackage
from app.services.canonical_hash_service import canonical_sha256
from app.services.evidence_generation_manifest import (
    ASSESSMENT_DIMENSION_ORDER,
    GenerationUnitDefinition,
    build_formal_generation_unit_manifest,
)
from app.services.generation_evidence_trace import (
    EvidenceTraceIntegrityError,
    GenerationEvidenceTrace,
    GenerationUnitEvidence,
    RetrievalAuthorityChunk,
)
from app.services.grounding_transport_service import (
    GroundingContextMaterial,
    RuntimeGroundingChunk,
    RuntimeRequiredPointGrounding,
)
from app.services.knowledge_evidence_identity import (
    compute_chunk_id,
    compute_chunk_version,
    compute_content_sha256,
    normalize_chunk_content,
)
from app.services.knowledge_authority import KnowledgeAuthority
from app.services.knowledge_parsers import is_supported_parser_version
from app.services.markdown_knowledge_service import MarkdownKnowledgeBase


ARTIFACT_PROJECTION_CONTRACT_VERSION = "phase4.artifact-projection.v1"
ARTIFACT_BINDING_SET_CONTRACT_VERSION = "phase6.artifact-binding-set.v1"


class EvidenceSidecarIntegrityError(ValueError):
    """Raised when immutable task evidence cannot form a trusted sidecar."""


@dataclass(frozen=True)
class Phase4ArtifactIdentity:
    generation_unit_id: str
    artifact_selector: str
    artifact_kind: ArtifactKind
    artifact_version: str


@dataclass(frozen=True)
class EvidenceSidecarBuildResult:
    """Safe task-owned evidence bundle and its required-pointer policy."""

    sidecar: EvidenceSidecar
    policy: EvidenceSidecarPolicy


_SIDECAR_META = {
    "contract_version": EVIDENCE_SIDECAR_CONTRACT_VERSION,
    "deterministic": True,
    "contributes_to_result": False,
    "attempt_count": 0,
    "retry_count": 0,
    "repair_count": 0,
    "physical_dispatch_count": 0,
    "fallback_used": False,
    "synthetic_trace": False,
}
_FORBIDDEN_SIDECAR_KEYS = frozenset(
    {
        "api_key",
        "deck",
        "exception_body",
        "full_grounding",
        "messages",
        "prompt",
        "provider_response",
        "raw_exception",
        "raw_prompt",
        "raw_response",
        "slide_binding",
        "traceback",
    }
)


def evidence_sidecar_agent_log_metadata() -> dict[str, Any]:
    """Return the frozen safe envelope metadata expected by sidecar readers."""

    return dict(_SIDECAR_META)


def build_phase4_artifact_identities(
    package: RagResourcePackage,
) -> tuple[Phase4ArtifactIdentity, ...]:
    """Map manifest units to exact package artifacts without content inference."""

    validated = RagResourcePackage.model_validate(package.model_dump(mode="json"))
    chapters = tuple(validated.handout.chapters)
    nodes = tuple(validated.learning_path.nodes)
    practices = tuple(validated.practice_guides)
    if len(chapters) != 8 or len(nodes) != 8:
        raise EvidenceSidecarIntegrityError(
            "formal package requires eight chapters and eight path nodes"
        )
    if any(
        node.node_id != chapter.chapter_id
        for node, chapter in zip(nodes, chapters, strict=True)
    ):
        raise EvidenceSidecarIntegrityError("learning path and handout stable ids differ")
    if len(practices) != 1:
        raise EvidenceSidecarIntegrityError(
            "formal package requires one package-local practice guide"
        )

    assessment_by_dimension: dict[str, Any] = {}
    for dimension in ASSESSMENT_DIMENSION_ORDER:
        matches = tuple(
            item
            for item in validated.assessment.items
            if item.assessment_dimension == dimension
        )
        if len(matches) != 1:
            raise EvidenceSidecarIntegrityError(
                "assessment dimension does not map to one exact item"
            )
        assessment_by_dimension[dimension] = matches[0]

    manifest = build_formal_generation_unit_manifest()
    identities: list[Phase4ArtifactIdentity] = []
    for definition in manifest:
        ordinal = _unit_ordinal(definition)
        if definition.unit_kind == "planning_structure":
            selector = "learning_path:root"
            artifact: Any = {
                "learner_segment": validated.learning_path.learner_segment,
                "resource_source": validated.learning_path.resource_source,
                "node_ids": tuple(node.node_id for node in nodes),
                "current_node_id": validated.learning_path.current_node_id,
                "next_recommendation": validated.learning_path.next_recommendation,
            }
            kind: ArtifactKind = "learning_path"
        elif definition.unit_kind == "planning_node":
            artifact = nodes[ordinal - 1]
            selector = f"learning_path.node:{artifact.node_id}"
            kind = "learning_path_node"
        elif definition.unit_kind == "content_chapter":
            artifact = chapters[ordinal - 1]
            selector = f"handout.chapter:{artifact.chapter_id}"
            kind = "handout_chapter"
        elif definition.unit_kind == "assessment_item":
            if definition.assessment_dimension is None:
                raise EvidenceSidecarIntegrityError(
                    "assessment manifest dimension is missing"
                )
            artifact = assessment_by_dimension[definition.assessment_dimension]
            selector = f"assessment.item:{artifact.item_id}"
            kind = "assessment_item"
        else:
            artifact = practices[0]
            selector = "practice_guide:01"
            kind = "practice_guide"
        version_payload = {
            "contract_version": ARTIFACT_PROJECTION_CONTRACT_VERSION,
            "artifact_kind": kind,
            "artifact": (
                artifact.model_dump(mode="json")
                if hasattr(artifact, "model_dump")
                else artifact
            ),
        }
        identities.append(
            Phase4ArtifactIdentity(
                generation_unit_id=definition.generation_unit_id,
                artifact_selector=selector,
                artifact_kind=kind,
                artifact_version=canonical_sha256(version_payload),
            )
        )
    if len({item.artifact_selector for item in identities}) != len(identities):
        raise EvidenceSidecarIntegrityError("artifact selectors must be unique")
    return tuple(identities)


def build_evidence_sidecar(
    *,
    task_id: int,
    course_id: int,
    package: RagResourcePackage,
    trace: GenerationEvidenceTrace,
    authority: KnowledgeAuthority | None = None,
) -> EvidenceSidecarBuildResult:
    if int(task_id) != trace.task_id:
        raise EvidenceSidecarIntegrityError("task mismatch")
    if int(course_id) < 1:
        raise EvidenceSidecarIntegrityError("course id must be positive")
    try:
        trace.assert_identity(
            task_id=task_id,
            retrieval_identity_set=trace.retrieval_identity_set,
        )
        trace.assert_complete(
            tuple(
                definition.generation_unit_id
                for definition in build_formal_generation_unit_manifest()
            )
        )
    except EvidenceTraceIntegrityError as exc:
        raise EvidenceSidecarIntegrityError(str(exc)) from exc
    if trace.retrieval_authority is None:
        raise EvidenceSidecarIntegrityError("retrieval authority snapshot is missing")

    authority = authority or MarkdownKnowledgeBase()
    _audit_trace_authority(trace=trace, authority=authority)
    identities = build_phase4_artifact_identities(package)
    receipt_summaries = _build_receipt_summaries(trace)
    attempt_chains = _validated_attempt_chains(trace)
    bindings: list[ArtifactEvidenceBinding] = []
    summary_by_raw_hash = {
        summary.raw_receipt_sha256: summary for summary in receipt_summaries
    }
    retrieved_identities = set(trace.retrieval_identity_set)
    for identity in identities:
        try:
            binding = trace.build_artifact_binding(
                generation_unit_id=identity.generation_unit_id,
                artifact_version=identity.artifact_version,
                artifact_selector=identity.artifact_selector,
            )
            trace.validate_artifact_binding(binding)
        except EvidenceTraceIntegrityError as exc:
            raise EvidenceSidecarIntegrityError(str(exc)) from exc
        if binding.artifact_kind != identity.artifact_kind:
            raise EvidenceSidecarIntegrityError("artifact kind mismatch")
        contributor = summary_by_raw_hash.get(binding.contributing_receipt_sha256)
        if contributor is None:
            raise EvidenceSidecarIntegrityError("binding contributor summary is missing")
        if binding.consumed_chunk_refs != contributor.consumed_chunk_refs:
            raise EvidenceSidecarIntegrityError(
                "binding consumed refs differ from contributor receipt"
            )
        requested_by_id = {
            ref.chunk_id: ref
            for ref in binding.grounding_request_projection.canonical_chunk_refs
        }
        for chunk_id in binding.consumed_chunk_refs:
            ref = requested_by_id.get(chunk_id)
            if ref is None:
                raise EvidenceSidecarIntegrityError(
                    "consumed grounding chunk was not requested"
                )
            identity_value = f"chunk:{ref.chunk_id}@{ref.chunk_version}"
            if identity_value not in retrieved_identities:
                raise EvidenceSidecarIntegrityError(
                    "consumed grounding chunk was not retrieved"
                )
        bindings.append(binding)

    binding_set_payload = {
        "contract_version": ARTIFACT_BINDING_SET_CONTRACT_VERSION,
        "artifact_bindings": [
            binding.model_dump(mode="json") for binding in bindings
        ],
    }
    binding_set_sha256 = canonical_sha256(binding_set_payload)
    used_by_id: dict[str, CanonicalChunkRef] = {}
    for binding in bindings:
        for ref in binding.canonical_chunk_refs:
            previous = used_by_id.setdefault(ref.chunk_id, ref)
            if previous != ref:
                raise EvidenceSidecarIntegrityError(
                    "used chunk identity changed across artifact bindings"
                )
    missing_point_ids = tuple(
        dict.fromkeys(
            point_id
            for binding in bindings
            for point_id in binding.missing_point_ids
        )
    )
    package_sha256 = canonical_sha256(package)
    sidecar_payload = {
        "contract_version": EVIDENCE_SIDECAR_CONTRACT_VERSION,
        "task_id": task_id,
        "course_id": course_id,
        "phase4_package_sha256": package_sha256,
        "retrieval_identity_set": trace.retrieval_identity_set,
        "retrieval_identity_sha256": trace.retrieval_identity_sha256,
        "receipt_summaries": tuple(receipt_summaries),
        "attempt_chains": tuple(attempt_chains),
        "artifact_bindings": tuple(bindings),
        "artifact_binding_set_sha256": binding_set_sha256,
        "used_chunk_refs": tuple(used_by_id.values()),
        "missing_point_ids": missing_point_ids,
    }
    sidecar = EvidenceSidecar(
        **sidecar_payload,
        sidecar_sha256=canonical_sha256(sidecar_payload),
    )
    policy = EvidenceSidecarPolicy(
        task_id=task_id,
        course_id=course_id,
        phase4_package_sha256=package_sha256,
        artifact_binding_set_sha256=binding_set_sha256,
    )
    validate_evidence_sidecar(sidecar)
    return EvidenceSidecarBuildResult(sidecar=sidecar, policy=policy)


def persist_task_evidence_sidecar(
    db: Session,
    *,
    task: GenerationTask,
    course: Course,
    build: EvidenceSidecarBuildResult,
) -> EvidenceSidecarPointer:
    """Append one sidecar using only the caller-owned Session transaction."""

    if task.id is None or course.id is None:
        raise EvidenceSidecarIntegrityError("task and course must be persisted")
    if task.status != "running":
        raise EvidenceSidecarIntegrityError("only a running task can own a sidecar")
    if course.generation_task_id != task.id:
        raise EvidenceSidecarIntegrityError("course task ownership mismatch")
    sidecar = build.sidecar
    if sidecar.task_id != task.id or sidecar.course_id != course.id:
        raise EvidenceSidecarIntegrityError("sidecar ownership mismatch")
    if build.policy.task_id != task.id or build.policy.course_id != course.id:
        raise EvidenceSidecarIntegrityError("sidecar policy ownership mismatch")
    validate_evidence_sidecar(sidecar)

    options = dict(task.generation_options or {})
    if options.get("_evidence_meta") is not None:
        raise EvidenceSidecarIntegrityError(
            "historical evidence pointer takes precedence"
        )
    if (
        options.get("_evidence_sidecar_policy") is not None
        or options.get("_evidence_sidecar_meta") is not None
    ):
        raise EvidenceSidecarIntegrityError("current sidecar already exists")
    existing = db.scalar(
        select(func.count())
        .select_from(AgentLog)
        .where(
            AgentLog.task_id == task.id,
            AgentLog.agent_key == "evidence_sidecar",
        )
    )
    if int(existing or 0):
        raise EvidenceSidecarIntegrityError("task already has a sidecar log")

    _assert_safe_sidecar_value(sidecar.model_dump(mode="python"))
    now = datetime.now(UTC)
    log = AgentLog(
        task_id=task.id,
        agent_key="evidence_sidecar",
        agent_name="EvidenceSidecarBuilder",
        status="success",
        input_data={"policy": build.policy.model_dump(mode="json")},
        output_data={
            "evidence_sidecar": sidecar.model_dump(mode="json"),
            "_evidence_sidecar_meta": dict(_SIDECAR_META),
        },
        summary="Deterministic task-owned evidence sidecar committed.",
        started_at=now,
        ended_at=now,
    )
    db.add(log)
    db.flush()
    if log.id is None:
        raise EvidenceSidecarIntegrityError("sidecar log id is missing")
    pointer = EvidenceSidecarPointer(
        task_id=task.id,
        course_id=course.id,
        agent_log_id=log.id,
        sidecar_sha256=sidecar.sidecar_sha256,
    )
    options["_evidence_sidecar_policy"] = build.policy.model_dump(mode="json")
    options["_evidence_sidecar_meta"] = pointer.model_dump(mode="json")
    task.generation_options = options
    db.flush()
    return pointer


def audit_connection(
    connection: Connection,
    *,
    task_id: int,
    course_id: int,
    phase4_package: RagResourcePackage | None = None,
    expected_sidecar_sha256: str | None = None,
    sidecar_required: bool = True,
) -> EvidenceSidecar | None:
    """Read uncommitted pointer/log data without owning transaction lifecycle."""

    task_row = connection.execute(
        select(
            GenerationTask.status,
            GenerationTask.result_course_id,
            GenerationTask.generation_options,
        ).where(GenerationTask.id == task_id)
    ).mappings().one_or_none()
    course_row = connection.execute(
        select(Course.generation_task_id, Course.review_status).where(
            Course.id == course_id
        )
    ).mappings().one_or_none()
    if task_row is None or course_row is None:
        raise EvidenceSidecarIntegrityError("task or course ownership row is missing")
    if (
        task_row["status"] != "completed"
        or task_row["result_course_id"] != course_id
        or course_row["generation_task_id"] != task_id
    ):
        raise EvidenceSidecarIntegrityError("task course bidirectional link mismatch")
    expected_sidecar_required = course_row["review_status"] != "rejected"
    if sidecar_required != expected_sidecar_required:
        raise EvidenceSidecarIntegrityError(
            "sidecar requirement does not match the Phase4 quality status"
        )
    options = task_row["generation_options"]
    if not isinstance(options, Mapping):
        raise EvidenceSidecarIntegrityError("task generation options are invalid")
    raw_policy = options.get("_evidence_sidecar_policy")
    raw_pointer = options.get("_evidence_sidecar_meta")
    if not sidecar_required:
        if raw_policy is not None or raw_pointer is not None:
            raise EvidenceSidecarIntegrityError(
                "rejected course cannot retain an evidence sidecar pointer"
            )
        log_count = connection.scalar(
            select(func.count())
            .select_from(AgentLog)
            .where(
                AgentLog.task_id == task_id,
                AgentLog.agent_key == "evidence_sidecar",
            )
        )
        if int(log_count or 0):
            raise EvidenceSidecarIntegrityError(
                "rejected course cannot retain an evidence sidecar log"
            )
        return None
    if raw_policy is None or raw_pointer is None:
        raise EvidenceSidecarIntegrityError("required sidecar pointer is missing")
    if phase4_package is None:
        raise EvidenceSidecarIntegrityError(
            "precommit Phase4 package is missing"
        )
    phase4_package_sha256 = canonical_sha256(phase4_package)
    try:
        policy = EvidenceSidecarPolicy.model_validate(raw_policy)
        pointer = EvidenceSidecarPointer.model_validate(raw_pointer)
    except (TypeError, ValueError) as exc:
        raise EvidenceSidecarIntegrityError("sidecar pointer is invalid") from exc
    if (
        policy.required is not True
        or policy.task_id != task_id
        or policy.course_id != course_id
        or pointer.task_id != task_id
        or pointer.course_id != course_id
    ):
        raise EvidenceSidecarIntegrityError("sidecar pointer ownership mismatch")
    if expected_sidecar_sha256 and pointer.sidecar_sha256 != expected_sidecar_sha256:
        raise EvidenceSidecarIntegrityError("sidecar pointer hash mismatch")

    rows = connection.execute(
        select(
            AgentLog.id,
            AgentLog.task_id,
            AgentLog.agent_key,
            AgentLog.agent_name,
            AgentLog.status,
            AgentLog.input_data,
            AgentLog.output_data,
        ).where(
            AgentLog.task_id == task_id,
            AgentLog.agent_key == "evidence_sidecar",
        )
    ).mappings().all()
    if len(rows) != 1 or rows[0]["id"] != pointer.agent_log_id:
        raise EvidenceSidecarIntegrityError("exact sidecar log is missing or ambiguous")
    row = rows[0]
    if (
        row["task_id"] != task_id
        or row["agent_name"] != "EvidenceSidecarBuilder"
        or row["status"] != "success"
    ):
        raise EvidenceSidecarIntegrityError("sidecar log identity mismatch")
    log_input = row["input_data"]
    if not isinstance(log_input, Mapping) or set(log_input) != {"policy"}:
        raise EvidenceSidecarIntegrityError("sidecar log policy shape mismatch")
    try:
        log_policy = EvidenceSidecarPolicy.model_validate(log_input.get("policy"))
    except (TypeError, ValueError) as exc:
        raise EvidenceSidecarIntegrityError("sidecar log policy invalid") from exc
    if log_policy != policy:
        raise EvidenceSidecarIntegrityError("sidecar log policy value mismatch")
    output = row["output_data"]
    if not isinstance(output, Mapping) or set(output) != {
        "evidence_sidecar",
        "_evidence_sidecar_meta",
    }:
        raise EvidenceSidecarIntegrityError("sidecar log output shape mismatch")
    if output.get("_evidence_sidecar_meta") != _SIDECAR_META:
        raise EvidenceSidecarIntegrityError("sidecar log metadata mismatch")
    try:
        sidecar = EvidenceSidecar.model_validate(output.get("evidence_sidecar"))
    except (TypeError, ValueError) as exc:
        raise EvidenceSidecarIntegrityError("sidecar payload is invalid") from exc
    validate_evidence_sidecar(sidecar)
    _assert_safe_sidecar_value(sidecar.model_dump(mode="python"))
    if (
        sidecar.task_id != task_id
        or sidecar.course_id != course_id
        or sidecar.sidecar_sha256 != pointer.sidecar_sha256
        or sidecar.phase4_package_sha256 != phase4_package_sha256
        or sidecar.phase4_package_sha256 != policy.phase4_package_sha256
        or sidecar.artifact_binding_set_sha256
        != policy.artifact_binding_set_sha256
    ):
        raise EvidenceSidecarIntegrityError("sidecar policy or pointer mismatch")
    expected_artifacts = build_phase4_artifact_identities(phase4_package)
    actual_artifacts = tuple(
        (
            binding.generation_unit_id,
            binding.artifact_selector,
            binding.artifact_kind,
            binding.artifact_version,
        )
        for binding in sidecar.artifact_bindings
    )
    if actual_artifacts != tuple(
        (
            identity.generation_unit_id,
            identity.artifact_selector,
            identity.artifact_kind,
            identity.artifact_version,
        )
        for identity in expected_artifacts
    ):
        raise EvidenceSidecarIntegrityError(
            "sidecar artifact bindings do not match the Phase4 package"
        )
    return sidecar


def validate_evidence_sidecar(sidecar: EvidenceSidecar) -> None:
    try:
        sidecar = EvidenceSidecar.model_validate(sidecar.model_dump(mode="python"))
    except (TypeError, ValueError) as exc:
        raise EvidenceSidecarIntegrityError("sidecar schema invariant failed") from exc
    payload = sidecar.model_dump(mode="python")
    expected_sidecar_sha256 = str(payload.pop("sidecar_sha256"))
    if canonical_sha256(payload) != expected_sidecar_sha256:
        raise EvidenceSidecarIntegrityError("sidecar hash mismatch")
    expected_retrieval_hash = canonical_sha256(
        {
            "contract_version": "phase6.retrieval-identity-set.v1",
            "retrieval_identity_set": sidecar.retrieval_identity_set,
        }
    )
    if sidecar.retrieval_identity_sha256 != expected_retrieval_hash:
        raise EvidenceSidecarIntegrityError("retrieval identity hash mismatch")
    manifest = build_formal_generation_unit_manifest()
    expected_unit_ids = tuple(item.generation_unit_id for item in manifest)
    expected_kind_by_unit: dict[str, ArtifactKind] = {
        item.generation_unit_id: {
            "planning_structure": "learning_path",
            "planning_node": "learning_path_node",
            "content_chapter": "handout_chapter",
            "assessment_item": "assessment_item",
            "practice_guide": "practice_guide",
        }[item.unit_kind]
        for item in manifest
    }
    binding_unit_ids = tuple(
        binding.generation_unit_id for binding in sidecar.artifact_bindings
    )
    chain_unit_ids = tuple(chain.generation_unit_id for chain in sidecar.attempt_chains)
    if binding_unit_ids != expected_unit_ids or chain_unit_ids != expected_unit_ids:
        raise EvidenceSidecarIntegrityError(
            "sidecar artifact bindings and chains must match the exact manifest"
        )

    summaries_by_unit: dict[str, list[ConsumptionReceiptSummary]] = {
        unit_id: [] for unit_id in expected_unit_ids
    }
    summary_raw_hashes: set[str] = set()
    summary_hashes: set[str] = set()
    for summary in sidecar.receipt_summaries:
        summary_payload = summary.model_dump(mode="python")
        expected = str(summary_payload.pop("receipt_sha256"))
        if canonical_sha256(summary_payload) != expected:
            raise EvidenceSidecarIntegrityError("receipt summary hash mismatch")
        if summary.generation_unit_id not in summaries_by_unit:
            raise EvidenceSidecarIntegrityError(
                "receipt summary generation unit is not in the manifest"
            )
        if summary.raw_receipt_sha256 in summary_raw_hashes:
            raise EvidenceSidecarIntegrityError("raw receipt hash is duplicated")
        if summary.receipt_sha256 in summary_hashes:
            raise EvidenceSidecarIntegrityError("receipt summary hash is duplicated")
        summary_raw_hashes.add(summary.raw_receipt_sha256)
        summary_hashes.add(summary.receipt_sha256)
        summaries_by_unit[summary.generation_unit_id].append(summary)

    chain_by_unit = {
        chain.generation_unit_id: chain for chain in sidecar.attempt_chains
    }
    for generation_unit_id in expected_unit_ids:
        chain = chain_by_unit[generation_unit_id]
        chain_payload = chain.model_dump(mode="python")
        expected = str(chain_payload.pop("chain_sha256"))
        if canonical_sha256(chain_payload) != expected:
            raise EvidenceSidecarIntegrityError("attempt chain hash mismatch")
        summaries = summaries_by_unit[generation_unit_id]
        if not summaries:
            raise EvidenceSidecarIntegrityError(
                "attempt chain has no receipt summaries"
            )
        unit_raw_hashes = tuple(summary.raw_receipt_sha256 for summary in summaries)
        if chain.receipt_sha256s != unit_raw_hashes:
            raise EvidenceSidecarIntegrityError(
                "attempt chain receipts do not match the generation unit"
            )
        previous_hash: str | None = None
        for logical_attempt_index, summary in enumerate(summaries, start=1):
            if summary.logical_attempt_index != logical_attempt_index:
                raise EvidenceSidecarIntegrityError(
                    "receipt summary logical attempts are not sequential"
                )
            if summary.previous_receipt_sha256 != previous_hash:
                raise EvidenceSidecarIntegrityError(
                    "receipt summary previous link mismatch"
                )
            previous_hash = summary.raw_receipt_sha256
        contributor = next(
            (
                summary
                for summary in summaries
                if summary.raw_receipt_sha256
                == chain.contributing_receipt_sha256
            ),
            None,
        )
        if contributor is None:
            raise EvidenceSidecarIntegrityError(
                "attempt chain contributor is not a generation-unit receipt"
            )
        if contributor.outcome not in {"accepted", "missing"}:
            raise EvidenceSidecarIntegrityError(
                "attempt chain contributor is not an accepted artifact outcome"
            )
        if contributor.accepted_output_sha256 is None:
            raise EvidenceSidecarIntegrityError(
                "attempt chain contributor output hash is missing"
            )

    retrieved_identity_set = set(sidecar.retrieval_identity_set)
    for binding in sidecar.artifact_bindings:
        chain = chain_by_unit[binding.generation_unit_id]
        if binding.artifact_kind != expected_kind_by_unit[binding.generation_unit_id]:
            raise EvidenceSidecarIntegrityError("artifact binding kind mismatch")
        if binding.attempt_chain_sha256 != chain.chain_sha256:
            raise EvidenceSidecarIntegrityError("artifact binding chain mismatch")
        if (
            binding.contributing_receipt_sha256
            != chain.contributing_receipt_sha256
        ):
            raise EvidenceSidecarIntegrityError(
                "artifact binding references a non-contributing receipt"
            )
        contributor = next(
            summary
            for summary in summaries_by_unit[binding.generation_unit_id]
            if summary.raw_receipt_sha256 == chain.contributing_receipt_sha256
        )
        if binding.consumed_chunk_refs != contributor.consumed_chunk_refs:
            raise EvidenceSidecarIntegrityError(
                "artifact binding consumed refs differ from contributor receipt"
            )
        if (
            contributor.grounding_context_sha256
            != binding.grounding_request_projection.grounding_context_sha256
            or contributor.request_grounding_sha256
            != binding.request_grounding_sha256
        ):
            raise EvidenceSidecarIntegrityError(
                "artifact binding grounding hashes differ from contributor receipt"
            )
        requested_by_id = {
            ref.chunk_id: ref
            for ref in binding.grounding_request_projection.canonical_chunk_refs
        }
        for summary in summaries_by_unit[binding.generation_unit_id]:
            if (
                summary.grounding_context_sha256
                != binding.grounding_request_projection.grounding_context_sha256
                or summary.request_grounding_sha256
                != binding.request_grounding_sha256
            ):
                raise EvidenceSidecarIntegrityError(
                    "attempt receipt grounding differs from its generation unit"
                )
            if not set(summary.consumed_chunk_refs).issubset(requested_by_id):
                raise EvidenceSidecarIntegrityError(
                    "attempt receipt consumed refs were not requested"
                )
        if not set(binding.consumed_chunk_refs).issubset(requested_by_id):
            raise EvidenceSidecarIntegrityError(
                "artifact binding consumed refs were not requested"
            )
        for ref in requested_by_id.values():
            if f"chunk:{ref.chunk_id}@{ref.chunk_version}" not in retrieved_identity_set:
                raise EvidenceSidecarIntegrityError(
                    "artifact binding request ref was not retrieved"
                )
    binding_payload = {
        "contract_version": ARTIFACT_BINDING_SET_CONTRACT_VERSION,
        "artifact_bindings": [
            binding.model_dump(mode="json") for binding in sidecar.artifact_bindings
        ],
    }
    if canonical_sha256(binding_payload) != sidecar.artifact_binding_set_sha256:
        raise EvidenceSidecarIntegrityError("artifact binding set hash mismatch")


def audit_persisted_sidecar_authority(
    sidecar: EvidenceSidecar,
    *,
    authority: KnowledgeAuthority | None = None,
) -> None:
    """Replay request grounding from safe sidecar data and canonical Markdown."""

    validate_evidence_sidecar(sidecar)
    verified_manifest_identity = "manifest:" + canonical_sha256(
        {"status": "verified", "reasons": ()}
    )
    if verified_manifest_identity not in sidecar.retrieval_identity_set:
        raise EvidenceSidecarIntegrityError("manifest provenance is not verified")
    authority = authority or MarkdownKnowledgeBase()
    manifest_by_unit = {
        definition.generation_unit_id: definition
        for definition in build_formal_generation_unit_manifest()
    }
    for binding in sidecar.artifact_bindings:
        definition = manifest_by_unit.get(binding.generation_unit_id)
        if definition is None:
            raise EvidenceSidecarIntegrityError("binding generation unit is unknown")
        canonical_by_id: dict[str, RetrievalAuthorityChunk] = {}
        for ref in binding.grounding_request_projection.canonical_chunk_refs:
            resolved = authority.resolve_selector(ref.model_dump(mode="python"))
            if (
                resolved is None
                or resolved.verification_status != "verified"
                or resolved.verification_reasons
            ):
                raise EvidenceSidecarIntegrityError(
                    "canonical authority resolution failed"
                )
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
                raise EvidenceSidecarIntegrityError(
                    "canonical authority provenance mismatch"
                )
            canonical_by_id[ref.chunk_id] = RetrievalAuthorityChunk(
                canonical_ref=resolved_ref,
                content=normalize_chunk_content(resolved.content),
                verification_status=resolved.verification_status,
                verification_reasons=tuple(resolved.verification_reasons),
            )
        unit = GenerationUnitEvidence(
            agent_key=definition.agent_key,
            artifact_kind=binding.artifact_kind,
            artifact_selector=definition.artifact_selector,
            artifact_intent=definition.artifact_intent,
            projection=binding.grounding_request_projection,
        )
        _audit_projection_context(
            unit=unit,
            definition=definition,
            canonical_by_id=canonical_by_id,
        )
        if canonical_sha256(binding.grounding_request_projection) != (
            binding.request_grounding_sha256
        ):
            raise EvidenceSidecarIntegrityError("request grounding hash mismatch")


def _audit_trace_authority(
    *,
    trace: GenerationEvidenceTrace,
    authority: KnowledgeAuthority,
) -> None:
    snapshot = trace.retrieval_authority
    if snapshot is None:
        raise EvidenceSidecarIntegrityError("retrieval authority snapshot is missing")
    if snapshot.retrieval_identity_set != trace.retrieval_identity_set:
        raise EvidenceSidecarIntegrityError("retrieval identity mismatch")
    if snapshot.manifest_status != "verified" or snapshot.manifest_reasons:
        raise EvidenceSidecarIntegrityError("manifest provenance is not verified")

    canonical_by_id: dict[str, RetrievalAuthorityChunk] = {}
    for captured in snapshot.chunks:
        ref = captured.canonical_ref
        if (
            ref.knowledge_base_id != snapshot.knowledge_base_id
            or ref.knowledge_base_version != snapshot.knowledge_base_version
        ):
            raise EvidenceSidecarIntegrityError("knowledge base provenance mismatch")
        if captured.verification_status != "verified" or captured.verification_reasons:
            raise EvidenceSidecarIntegrityError("chunk provenance is not verified")
        if compute_content_sha256(captured.content) != ref.content_sha256:
            raise EvidenceSidecarIntegrityError("actual input content hash mismatch")
        canonical_chunk_id = compute_chunk_id(
            source_path=ref.source_path,
            heading_path=ref.heading_path,
            occurrence_index=ref.occurrence_index,
            identity_version=ref.identity_version,
        )
        if canonical_chunk_id != ref.chunk_id:
            raise EvidenceSidecarIntegrityError("canonical chunk id mismatch")
        if not is_supported_parser_version(ref.parser_version):
            raise EvidenceSidecarIntegrityError("parser provenance mismatch")
        canonical_chunk_version = compute_chunk_version(
            chunk_id=canonical_chunk_id,
            parser_version=ref.parser_version,
            source_version=ref.source_version,
            content_sha256=ref.content_sha256,
        )
        if canonical_chunk_version != ref.chunk_version:
            raise EvidenceSidecarIntegrityError("canonical chunk version mismatch")
        resolved = authority.resolve_selector(ref.model_dump(mode="python"))
        if resolved is None:
            raise EvidenceSidecarIntegrityError("canonical authority resolution failed")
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
        if (
            resolved_ref != ref
            or resolved.verification_status != "verified"
            or resolved.verification_reasons
        ):
            raise EvidenceSidecarIntegrityError("canonical authority provenance mismatch")
        if normalize_chunk_content(resolved.content) != captured.content:
            raise EvidenceSidecarIntegrityError("canonical authority content mismatch")
        canonical_by_id[ref.chunk_id] = captured

    manifest_by_unit = {
        definition.generation_unit_id: definition
        for definition in build_formal_generation_unit_manifest()
    }
    unit_by_id = {unit.generation_unit_id: unit for unit in trace.generation_units}
    for generation_unit_id, definition in manifest_by_unit.items():
        unit = unit_by_id.get(generation_unit_id)
        if unit is None:
            raise EvidenceSidecarIntegrityError("generation unit is missing")
        _audit_projection_context(
            unit=unit,
            definition=definition,
            canonical_by_id=canonical_by_id,
        )


def _audit_projection_context(
    *,
    unit: GenerationUnitEvidence,
    definition: GenerationUnitDefinition,
    canonical_by_id: Mapping[str, RetrievalAuthorityChunk],
) -> None:
    projection = unit.projection
    captured_chunks: list[RetrievalAuthorityChunk] = []
    for ref in projection.canonical_chunk_refs:
        captured = canonical_by_id.get(ref.chunk_id)
        if captured is None or captured.canonical_ref != ref:
            raise EvidenceSidecarIntegrityError("request retrieval identity mismatch")
        captured_chunks.append(captured)
    support_by_point = {
        binding.required_point_id: binding.chunk_ids
        for binding in projection.point_chunk_bindings
    }
    context = GroundingContextMaterial(
        generation_unit_id=projection.generation_unit_id,
        artifact_selector=definition.artifact_selector,
        artifact_intent=definition.artifact_intent,
        required_points=tuple(
            RuntimeRequiredPointGrounding(
                required_point_id=definition_item.required_point_id,
                text=definition_item.text,
                supporting_chunk_ids=support_by_point.get(
                    definition_item.required_point_id, ()
                ),
            )
            for definition_item in projection.required_points
        ),
        missing_point_ids=projection.missing_point_ids,
        canonical_chunks=tuple(
            RuntimeGroundingChunk(
                canonical_ref=captured.canonical_ref,
                content=captured.content,
            )
            for captured in captured_chunks
        ),
    )
    if canonical_sha256(context) != projection.grounding_context_sha256:
        raise EvidenceSidecarIntegrityError("grounding context hash mismatch")
    rebuilt = GroundingRequestProjection(
        generation_unit_id=projection.generation_unit_id,
        required_point_ids=projection.required_point_ids,
        required_points=projection.required_points,
        point_chunk_bindings=projection.point_chunk_bindings,
        missing_point_ids=projection.missing_point_ids,
        canonical_chunk_refs=tuple(
            captured.canonical_ref for captured in captured_chunks
        ),
        renderer_version=projection.renderer_version,
        grounding_context_sha256=canonical_sha256(context),
    )
    if rebuilt != projection or canonical_sha256(rebuilt) != canonical_sha256(projection):
        raise EvidenceSidecarIntegrityError("request grounding projection mismatch")


def _build_receipt_summaries(
    trace: GenerationEvidenceTrace,
) -> tuple[ConsumptionReceiptSummary, ...]:
    summaries: list[ConsumptionReceiptSummary] = []
    for receipt in trace.receipts:
        try:
            receipt.verify_integrity()
        except ValueError as exc:
            raise EvidenceSidecarIntegrityError("receipt hash mismatch") from exc
        payload = {
            "contract_version": RECEIPT_SUMMARY_CONTRACT_VERSION,
            "generation_unit_id": receipt.generation_unit_id,
            "invocation_id": receipt.invocation_id,
            "invocation_mode": receipt.invocation_mode,
            "invocation_kind": receipt.invocation_kind,
            "logical_attempt_index": receipt.logical_attempt_index,
            "grounding_context_sha256": receipt.grounding_context_sha256,
            "request_grounding_sha256": receipt.request_grounding_sha256,
            "final_request_sha256": receipt.final_request_sha256,
            "accepted_output_sha256": receipt.accepted_output_sha256,
            "consumed_chunk_refs": receipt.consumed_chunk_refs,
            "outcome": receipt.outcome,
            "physical_dispatch_count": receipt.physical_dispatch_count,
            "transport_retry_count": receipt.transport_retry_count,
            "local_repair_count": receipt.local_repair_count,
            "previous_receipt_sha256": receipt.previous_receipt_sha256,
            "raw_receipt_sha256": receipt.receipt_sha256,
        }
        summaries.append(
            ConsumptionReceiptSummary(
                **payload,
                receipt_sha256=canonical_sha256(payload),
            )
        )
    return tuple(summaries)


def _validated_attempt_chains(
    trace: GenerationEvidenceTrace,
) -> tuple[ConsumptionAttemptChain, ...]:
    chains: list[ConsumptionAttemptChain] = []
    receipt_hashes = {receipt.receipt_sha256 for receipt in trace.receipts}
    for chain in trace.attempt_chains:
        payload = {
            "contract_version": ATTEMPT_CHAIN_CONTRACT_VERSION,
            "generation_unit_id": chain.generation_unit_id,
            "receipt_sha256s": chain.receipt_sha256s,
            "contributing_receipt_sha256": chain.contributing_receipt_sha256,
        }
        if canonical_sha256(payload) != chain.chain_sha256:
            raise EvidenceSidecarIntegrityError("attempt chain hash mismatch")
        if not set(chain.receipt_sha256s).issubset(receipt_hashes):
            raise EvidenceSidecarIntegrityError("attempt chain receipt is missing")
        chains.append(chain)
    return tuple(chains)


def _unit_ordinal(definition: GenerationUnitDefinition) -> int:
    try:
        return int(definition.generation_unit_id.split(".")[-2])
    except (IndexError, ValueError) as exc:
        if definition.unit_kind == "planning_structure":
            return 0
        raise EvidenceSidecarIntegrityError("generation unit ordinal is invalid") from exc


def _assert_safe_sidecar_value(value: Any) -> None:
    if isinstance(value, Mapping):
        for raw_key, item in value.items():
            key = str(raw_key).strip().lower()
            if key in _FORBIDDEN_SIDECAR_KEYS:
                raise EvidenceSidecarIntegrityError(
                    "sidecar contains forbidden runtime material"
                )
            _assert_safe_sidecar_value(item)
        return
    if isinstance(value, (list, tuple)):
        for item in value:
            _assert_safe_sidecar_value(item)
