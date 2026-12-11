from __future__ import annotations

from typing import Annotated, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator


EVIDENCE_SIDECAR_CONTRACT_VERSION = "phase6.evidence-sidecar.v1"
GROUNDING_REQUEST_CONTRACT_VERSION = "phase6.grounding-request.v1"
RECEIPT_SUMMARY_CONTRACT_VERSION = "phase6.consumption-receipt-summary.v1"
ATTEMPT_CHAIN_CONTRACT_VERSION = "phase6.consumption-attempt-chain.v1"
ARTIFACT_BINDING_CONTRACT_VERSION = "phase6.artifact-binding.v1"

Sha256 = Annotated[
    str,
    StringConstraints(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$"),
]
ArtifactKind = Literal[
    "learning_path",
    "learning_path_node",
    "handout_chapter",
    "assessment_item",
    "practice_guide",
]
InvocationMode = Literal["live", "test_double", "rule_fallback"]
InvocationKind = Literal["initial", "repair", "correction", "fallback"]
ReceiptOutcome = Literal["accepted", "rejected", "failed", "missing"]


class FrozenSidecarModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class CanonicalChunkRef(FrozenSidecarModel):
    knowledge_base_id: str = Field(min_length=1)
    knowledge_base_version: str = Field(min_length=1)
    chunk_id: str = Field(min_length=1)
    chunk_version: Sha256
    source_path: str = Field(min_length=1)
    heading_path: tuple[str, ...] = Field(min_length=1)
    occurrence_index: int = Field(ge=1)
    identity_version: str = Field(min_length=1)
    parser_version: str = Field(min_length=1)
    source_version: str = Field(min_length=1)
    content_sha256: Sha256


class RequiredPointChunkBinding(FrozenSidecarModel):
    required_point_id: str = Field(min_length=1)
    chunk_ids: tuple[str, ...] = Field(min_length=1)

    @model_validator(mode="after")
    def validate_unique_chunks(self) -> Self:
        if len(self.chunk_ids) != len(set(self.chunk_ids)):
            raise ValueError("point chunk ids must be unique")
        return self


class RequiredPointDefinition(FrozenSidecarModel):
    required_point_id: str = Field(min_length=1)
    text: str = Field(min_length=1, max_length=1000)


class GroundingRequestProjection(FrozenSidecarModel):
    contract_version: Literal["phase6.grounding-request.v1"] = (
        GROUNDING_REQUEST_CONTRACT_VERSION
    )
    generation_unit_id: str = Field(min_length=1)
    required_point_ids: tuple[str, ...] = ()
    required_points: tuple[RequiredPointDefinition, ...] = ()
    point_chunk_bindings: tuple[RequiredPointChunkBinding, ...] = ()
    missing_point_ids: tuple[str, ...] = ()
    canonical_chunk_refs: tuple[CanonicalChunkRef, ...] = ()
    renderer_version: str = "phase6.grounding-renderer.v1"
    grounding_context_sha256: Sha256

    @model_validator(mode="after")
    def validate_point_partition(self) -> Self:
        required = self.required_point_ids
        if len(required) != len(set(required)):
            raise ValueError("required point ids must be unique")
        point_definition_ids = tuple(
            item.required_point_id for item in self.required_points
        )
        if point_definition_ids != required:
            raise ValueError(
                "required point definitions must preserve required point order"
            )
        if len(self.missing_point_ids) != len(set(self.missing_point_ids)):
            raise ValueError("missing point ids must be unique")
        binding_ids = tuple(item.required_point_id for item in self.point_chunk_bindings)
        if len(binding_ids) != len(set(binding_ids)):
            raise ValueError("required point bindings must be unique")
        if set(binding_ids).intersection(self.missing_point_ids):
            raise ValueError("a required point cannot be supported and missing")
        if set(binding_ids).union(self.missing_point_ids) != set(required):
            raise ValueError("required points must be exactly supported or missing")
        ref_ids = tuple(ref.chunk_id for ref in self.canonical_chunk_refs)
        if len(ref_ids) != len(set(ref_ids)):
            raise ValueError("canonical chunk refs must be unique")
        bound_chunk_ids = {
            chunk_id
            for binding in self.point_chunk_bindings
            for chunk_id in binding.chunk_ids
        }
        if bound_chunk_ids != set(ref_ids):
            raise ValueError("canonical chunk refs must equal supporting chunk ids")
        return self


class ConsumptionReceiptSummary(FrozenSidecarModel):
    contract_version: Literal["phase6.consumption-receipt-summary.v1"] = (
        RECEIPT_SUMMARY_CONTRACT_VERSION
    )
    generation_unit_id: str = Field(min_length=1)
    invocation_id: str = Field(min_length=1)
    invocation_mode: InvocationMode
    invocation_kind: InvocationKind
    logical_attempt_index: int = Field(ge=1)
    grounding_context_sha256: Sha256
    request_grounding_sha256: Sha256
    final_request_sha256: Sha256
    accepted_output_sha256: Sha256 | None = None
    consumed_chunk_refs: tuple[str, ...] = ()
    outcome: ReceiptOutcome
    physical_dispatch_count: int = Field(ge=0, le=3)
    transport_retry_count: int = Field(ge=0, le=2)
    local_repair_count: int = Field(ge=0, le=6)
    previous_receipt_sha256: Sha256 | None = None
    raw_receipt_sha256: Sha256
    receipt_sha256: Sha256

    @model_validator(mode="after")
    def validate_counts_and_output(self) -> Self:
        if self.transport_retry_count > max(0, self.physical_dispatch_count - 1):
            raise ValueError("transport retries cannot exceed physical dispatches")
        if self.invocation_mode == "rule_fallback" and self.physical_dispatch_count:
            raise ValueError("rule fallback cannot dispatch a Provider request")
        if self.outcome == "accepted" and self.accepted_output_sha256 is None:
            raise ValueError("accepted receipt requires an output hash")
        if len(self.consumed_chunk_refs) != len(set(self.consumed_chunk_refs)):
            raise ValueError("consumed chunk refs must be unique")
        return self


class ConsumptionAttemptChain(FrozenSidecarModel):
    contract_version: Literal["phase6.consumption-attempt-chain.v1"] = (
        ATTEMPT_CHAIN_CONTRACT_VERSION
    )
    generation_unit_id: str = Field(min_length=1)
    receipt_sha256s: tuple[Sha256, ...] = Field(min_length=1)
    contributing_receipt_sha256: Sha256
    chain_sha256: Sha256

    @model_validator(mode="after")
    def validate_contributor_membership(self) -> Self:
        if len(self.receipt_sha256s) != len(set(self.receipt_sha256s)):
            raise ValueError("attempt-chain receipts must be unique")
        if self.contributing_receipt_sha256 not in self.receipt_sha256s:
            raise ValueError("attempt-chain contributor must be a chain receipt")
        return self


class ArtifactEvidenceBinding(FrozenSidecarModel):
    contract_version: Literal["phase6.artifact-binding.v1"] = (
        ARTIFACT_BINDING_CONTRACT_VERSION
    )
    artifact_selector: str = Field(min_length=1)
    artifact_kind: ArtifactKind
    artifact_version: Sha256
    generation_unit_id: str = Field(min_length=1)
    required_point_ids: tuple[str, ...] = ()
    point_chunk_bindings: tuple[RequiredPointChunkBinding, ...] = ()
    missing_point_ids: tuple[str, ...] = ()
    canonical_chunk_refs: tuple[CanonicalChunkRef, ...] = ()
    consumed_chunk_refs: tuple[str, ...] = ()
    grounding_request_projection: GroundingRequestProjection
    request_grounding_sha256: Sha256
    attempt_chain_sha256: Sha256
    contributing_receipt_sha256: Sha256

    @model_validator(mode="after")
    def validate_projection_material(self) -> Self:
        GroundingRequestProjection(
            generation_unit_id=self.generation_unit_id,
            required_point_ids=self.required_point_ids,
            required_points=self.grounding_request_projection.required_points,
            point_chunk_bindings=self.point_chunk_bindings,
            missing_point_ids=self.missing_point_ids,
            canonical_chunk_refs=self.canonical_chunk_refs,
            grounding_context_sha256="0" * 64,
        )
        if (
            self.grounding_request_projection.generation_unit_id
            != self.generation_unit_id
            or self.grounding_request_projection.required_point_ids
            != self.required_point_ids
        ):
            raise ValueError("request projection identity does not match binding")
        from app.services.canonical_hash_service import canonical_sha256

        if canonical_sha256(self.grounding_request_projection) != (
            self.request_grounding_sha256
        ):
            raise ValueError("request grounding hash does not match projection")
        if len(self.consumed_chunk_refs) != len(set(self.consumed_chunk_refs)):
            raise ValueError("binding consumed chunk refs must be unique")
        requested_chunk_ids = {
            ref.chunk_id
            for ref in self.grounding_request_projection.canonical_chunk_refs
        }
        if not set(self.consumed_chunk_refs).issubset(requested_chunk_ids):
            raise ValueError("binding consumed chunks must be requested")
        requested_by_point = {
            item.required_point_id: item.chunk_ids
            for item in self.grounding_request_projection.point_chunk_bindings
        }
        consumed = set(self.consumed_chunk_refs)
        expected_bindings: list[RequiredPointChunkBinding] = []
        expected_missing: list[str] = []
        expected_used_ids: set[str] = set()
        for required_point_id in self.required_point_ids:
            used = tuple(
                chunk_id
                for chunk_id in requested_by_point.get(required_point_id, ())
                if chunk_id in consumed
            )
            if used:
                expected_bindings.append(
                    RequiredPointChunkBinding(
                        required_point_id=required_point_id,
                        chunk_ids=used,
                    )
                )
                expected_used_ids.update(used)
            else:
                expected_missing.append(required_point_id)
        expected_refs = tuple(
            ref
            for ref in self.grounding_request_projection.canonical_chunk_refs
            if ref.chunk_id in expected_used_ids
        )
        if (
            self.point_chunk_bindings != tuple(expected_bindings)
            or self.missing_point_ids != tuple(expected_missing)
            or self.canonical_chunk_refs != expected_refs
        ):
            raise ValueError(
                "binding actual-used material does not match consumed grounding"
            )
        used_chunk_ids = {
            chunk_id
            for point_binding in self.point_chunk_bindings
            for chunk_id in point_binding.chunk_ids
        }
        canonical_chunk_ids = {ref.chunk_id for ref in self.canonical_chunk_refs}
        if used_chunk_ids != canonical_chunk_ids:
            raise ValueError("binding canonical refs must equal used chunks")
        if not used_chunk_ids.issubset(self.consumed_chunk_refs):
            raise ValueError("binding used chunks must be consumed")
        return self


class EvidenceSidecarPolicy(FrozenSidecarModel):
    contract_version: Literal["phase6.evidence-sidecar.v1"] = (
        EVIDENCE_SIDECAR_CONTRACT_VERSION
    )
    required: bool = True
    task_id: int = Field(ge=1)
    course_id: int = Field(ge=1)
    phase4_package_sha256: Sha256
    artifact_binding_set_sha256: Sha256


class EvidenceSidecarPointer(FrozenSidecarModel):
    contract_version: Literal["phase6.evidence-sidecar.v1"] = (
        EVIDENCE_SIDECAR_CONTRACT_VERSION
    )
    task_id: int = Field(ge=1)
    course_id: int = Field(ge=1)
    agent_log_id: int = Field(ge=1)
    sidecar_sha256: Sha256


class EvidenceSidecar(FrozenSidecarModel):
    contract_version: Literal["phase6.evidence-sidecar.v1"] = (
        EVIDENCE_SIDECAR_CONTRACT_VERSION
    )
    task_id: int = Field(ge=1)
    course_id: int = Field(ge=1)
    phase4_package_sha256: Sha256
    retrieval_identity_set: tuple[str, ...]
    retrieval_identity_sha256: Sha256
    receipt_summaries: tuple[ConsumptionReceiptSummary, ...]
    attempt_chains: tuple[ConsumptionAttemptChain, ...]
    artifact_bindings: tuple[ArtifactEvidenceBinding, ...]
    artifact_binding_set_sha256: Sha256
    used_chunk_refs: tuple[CanonicalChunkRef, ...] = ()
    missing_point_ids: tuple[str, ...] = ()
    sidecar_sha256: Sha256

    @model_validator(mode="after")
    def validate_identity_and_unions(self) -> Self:
        if not self.retrieval_identity_set:
            raise ValueError("retrieval identity set cannot be empty")
        if len(self.retrieval_identity_set) != len(set(self.retrieval_identity_set)):
            raise ValueError("retrieval identity set must be unique")
        if tuple(sorted(self.retrieval_identity_set)) != self.retrieval_identity_set:
            raise ValueError("retrieval identity set must be canonical")
        if len({item.generation_unit_id for item in self.artifact_bindings}) != len(
            self.artifact_bindings
        ):
            raise ValueError("artifact binding generation units must be unique")
        if len({item.artifact_selector for item in self.artifact_bindings}) != len(
            self.artifact_bindings
        ):
            raise ValueError("artifact binding selectors must be unique")
        union_by_id: dict[str, CanonicalChunkRef] = {}
        for binding in self.artifact_bindings:
            for ref in binding.canonical_chunk_refs:
                previous = union_by_id.setdefault(ref.chunk_id, ref)
                if previous != ref:
                    raise ValueError("used chunk identity changed across bindings")
        if tuple(union_by_id.values()) != self.used_chunk_refs:
            raise ValueError("sidecar used chunks must equal the binding union")
        missing_union = tuple(
            dict.fromkeys(
                point_id
                for binding in self.artifact_bindings
                for point_id in binding.missing_point_ids
            )
        )
        if missing_union != self.missing_point_ids:
            raise ValueError("sidecar missing points must equal the binding union")
        return self
