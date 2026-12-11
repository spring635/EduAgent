from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from typing import Any

from app.schemas.evidence_sidecar import (
    ATTEMPT_CHAIN_CONTRACT_VERSION,
    ArtifactEvidenceBinding,
    ArtifactKind,
    CanonicalChunkRef,
    ConsumptionAttemptChain,
    GroundingRequestProjection,
    RequiredPointChunkBinding,
)
from app.services.canonical_hash_service import canonical_sha256
from app.services.evidence_generation_manifest import (
    NON_EVIDENCE_AGENT_KEYS,
    ZERO_DISPATCH_AGENT_KEYS,
    build_formal_generation_unit_manifest,
)
from app.services.grounding_transport_service import GroundingConsumptionReceipt
from app.services.knowledge_evidence_identity import normalize_chunk_content


class EvidenceTraceIntegrityError(ValueError):
    """Raised when task-local grounding facts cannot form a trusted trace."""


@dataclass(frozen=True)
class RetrievalAuthorityChunk:
    """Task-local input fact used for final authority replay only.

    Content remains in memory and is deliberately absent from every sidecar DTO.
    """

    canonical_ref: CanonicalChunkRef
    content: str
    verification_status: str
    verification_reasons: tuple[str, ...]


@dataclass(frozen=True)
class RetrievalAuthoritySnapshot:
    knowledge_base_id: str
    knowledge_base_version: str
    manifest_status: str
    manifest_reasons: tuple[str, ...]
    chunks: tuple[RetrievalAuthorityChunk, ...]

    @property
    def retrieval_identity_set(self) -> tuple[str, ...]:
        identities = [
            f"knowledge-base:{self.knowledge_base_id}@{self.knowledge_base_version}",
            "manifest:"
            + canonical_sha256(
                {
                    "status": self.manifest_status,
                    "reasons": self.manifest_reasons,
                }
            ),
        ]
        identities.extend(
            f"chunk:{chunk.canonical_ref.chunk_id}@{chunk.canonical_ref.chunk_version}"
            for chunk in self.chunks
        )
        return _normalized_retrieval_identity_set(tuple(identities))


def build_retrieval_authority_snapshot(
    retrieval: Mapping[str, Any],
) -> RetrievalAuthoritySnapshot:
    """Capture exact retrieval input facts without selecting or ranking chunks."""

    knowledge_base_id = str(retrieval.get("knowledge_base_id") or "").strip()
    knowledge_base_version = str(
        retrieval.get("knowledge_base_version") or ""
    ).strip()
    if not knowledge_base_id or not knowledge_base_version:
        raise EvidenceTraceIntegrityError("retrieval authority identity is incomplete")

    chunks: list[RetrievalAuthorityChunk] = []
    for raw in retrieval.get("retrieved_chunks") or ():
        if isinstance(raw, Mapping):
            value = raw.get
        else:
            value = lambda key, default=None: getattr(raw, key, default)
        ref = CanonicalChunkRef(
            knowledge_base_id=str(value("knowledge_base_id") or ""),
            knowledge_base_version=str(value("knowledge_base_version") or ""),
            chunk_id=str(value("chunk_id") or ""),
            chunk_version=str(value("chunk_version") or ""),
            source_path=str(value("source_path") or ""),
            heading_path=tuple(str(item) for item in (value("heading_path") or ())),
            occurrence_index=int(value("occurrence_index") or 0),
            identity_version=str(value("identity_version") or ""),
            parser_version=str(value("parser_version") or ""),
            source_version=str(value("source_version") or ""),
            content_sha256=str(value("content_sha256") or ""),
        )
        chunks.append(
            RetrievalAuthorityChunk(
                canonical_ref=ref,
                content=normalize_chunk_content(str(value("content") or "")),
                verification_status=str(value("verification_status") or "unverified"),
                verification_reasons=tuple(
                    str(item)
                    for item in (value("verification_reasons") or ())
                    if str(item).strip()
                ),
            )
        )
    if len({item.canonical_ref.chunk_id for item in chunks}) != len(chunks):
        raise EvidenceTraceIntegrityError("retrieval authority chunk ids must be unique")
    return RetrievalAuthoritySnapshot(
        knowledge_base_id=knowledge_base_id,
        knowledge_base_version=knowledge_base_version,
        manifest_status=str(retrieval.get("manifest_status") or "unverified"),
        manifest_reasons=tuple(
            str(item)
            for item in (retrieval.get("manifest_reasons") or ())
            if str(item).strip()
        ),
        chunks=tuple(chunks),
    )


_ARTIFACT_KIND_BY_UNIT_KIND: dict[str, ArtifactKind] = {
    "planning_structure": "learning_path",
    "planning_node": "learning_path_node",
    "content_chapter": "handout_chapter",
    "assessment_item": "assessment_item",
    "practice_guide": "practice_guide",
}


@dataclass(frozen=True)
class GenerationUnitEvidence:
    agent_key: str
    artifact_kind: ArtifactKind
    artifact_selector: str
    artifact_intent: str
    projection: GroundingRequestProjection

    @property
    def generation_unit_id(self) -> str:
        return self.projection.generation_unit_id


def _normalized_retrieval_identity_set(values: tuple[str, ...]) -> tuple[str, ...]:
    normalized = tuple(str(value or "").strip() for value in values)
    if not normalized or any(not value for value in normalized):
        raise EvidenceTraceIntegrityError("retrieval identity set cannot be empty")
    if len(normalized) != len(set(normalized)):
        raise EvidenceTraceIntegrityError("retrieval identity set must be unique")
    return tuple(sorted(normalized))


def retrieval_identity_set_sha256(values: tuple[str, ...]) -> str:
    normalized = _normalized_retrieval_identity_set(values)
    return canonical_sha256(
        {
            "contract_version": "phase6.retrieval-identity-set.v1",
            "retrieval_identity_set": normalized,
        }
    )


@dataclass(frozen=True)
class GenerationEvidenceTrace:
    """Persistent task-local accumulator of actual grounding consumption facts.

    Mutating operations return a new value. The previously held trace and every
    appended raw receipt therefore remain unchanged when correction attempts are
    added or a final contributor is selected.
    """

    task_id: int
    execution_id: str
    retrieval_identity_set: tuple[str, ...]
    retrieval_authority: RetrievalAuthoritySnapshot | None = None
    generation_units: tuple[GenerationUnitEvidence, ...] = ()
    receipts: tuple[GroundingConsumptionReceipt, ...] = ()
    attempt_chains: tuple[ConsumptionAttemptChain, ...] = ()

    @classmethod
    def start(
        cls,
        *,
        task_id: int,
        execution_id: str,
        retrieval_identity_set: tuple[str, ...],
        retrieval_authority: RetrievalAuthoritySnapshot | None = None,
    ) -> GenerationEvidenceTrace:
        if int(task_id) < 1:
            raise EvidenceTraceIntegrityError("task id must be positive")
        normalized_execution_id = str(execution_id or "").strip()
        if not normalized_execution_id:
            raise EvidenceTraceIntegrityError("execution id cannot be empty")
        normalized_identity_set = _normalized_retrieval_identity_set(
            retrieval_identity_set
        )
        if (
            retrieval_authority is not None
            and retrieval_authority.retrieval_identity_set != normalized_identity_set
        ):
            raise EvidenceTraceIntegrityError("retrieval identity mismatch")
        return cls(
            task_id=int(task_id),
            execution_id=normalized_execution_id,
            retrieval_identity_set=normalized_identity_set,
            retrieval_authority=retrieval_authority,
        )

    @classmethod
    def for_retry(
        cls,
        *,
        previous: GenerationEvidenceTrace,
        execution_id: str,
    ) -> GenerationEvidenceTrace:
        normalized_execution_id = str(execution_id or "").strip()
        if normalized_execution_id == previous.execution_id:
            raise EvidenceTraceIntegrityError("retry requires a new execution id")
        return cls.start(
            task_id=previous.task_id,
            execution_id=normalized_execution_id,
            retrieval_identity_set=previous.retrieval_identity_set,
            retrieval_authority=previous.retrieval_authority,
        )

    @property
    def retrieval_identity_sha256(self) -> str:
        return retrieval_identity_set_sha256(self.retrieval_identity_set)

    def assert_identity(
        self,
        *,
        task_id: int,
        retrieval_identity_set: tuple[str, ...],
    ) -> None:
        if int(task_id) != self.task_id:
            raise EvidenceTraceIntegrityError("task mismatch")
        if (
            _normalized_retrieval_identity_set(retrieval_identity_set)
            != self.retrieval_identity_set
        ):
            raise EvidenceTraceIntegrityError("retrieval identity mismatch")
        if (
            self.retrieval_authority is not None
            and self.retrieval_authority.retrieval_identity_set
            != self.retrieval_identity_set
        ):
            raise EvidenceTraceIntegrityError("retrieval identity mismatch")

    def register_generation_unit(
        self,
        *,
        agent_key: str,
        artifact_kind: ArtifactKind,
        artifact_selector: str,
        artifact_intent: str,
        projection: GroundingRequestProjection,
    ) -> GenerationEvidenceTrace:
        if self._generation_unit_or_none(projection.generation_unit_id) is not None:
            raise EvidenceTraceIntegrityError("generation unit is already registered")
        definitions = {
            definition.generation_unit_id: definition
            for definition in build_formal_generation_unit_manifest()
        }
        definition = definitions.get(projection.generation_unit_id)
        if definition is None:
            raise EvidenceTraceIntegrityError("generation unit is not in the manifest")
        if str(agent_key or "").strip() != definition.agent_key:
            raise EvidenceTraceIntegrityError("generation unit agent mismatch")
        expected_kind = _ARTIFACT_KIND_BY_UNIT_KIND[definition.unit_kind]
        if artifact_kind != expected_kind:
            raise EvidenceTraceIntegrityError("generation unit artifact kind mismatch")
        if str(artifact_selector or "").strip() != definition.artifact_selector:
            raise EvidenceTraceIntegrityError("generation unit artifact selector mismatch")
        if str(artifact_intent or "").strip() != definition.artifact_intent:
            raise EvidenceTraceIntegrityError("generation unit artifact intent mismatch")
        record = GenerationUnitEvidence(
            agent_key=definition.agent_key,
            artifact_kind=artifact_kind,
            artifact_selector=definition.artifact_selector,
            artifact_intent=definition.artifact_intent,
            projection=projection,
        )
        if self.retrieval_authority is not None:
            authority_by_id = {
                chunk.canonical_ref.chunk_id: chunk.canonical_ref
                for chunk in self.retrieval_authority.chunks
            }
            for ref in projection.canonical_chunk_refs:
                if authority_by_id.get(ref.chunk_id) != ref:
                    raise EvidenceTraceIntegrityError(
                        "generation unit retrieval identity mismatch"
                    )
        return replace(self, generation_units=(*self.generation_units, record))

    def append_receipt(
        self, receipt: GroundingConsumptionReceipt
    ) -> GenerationEvidenceTrace:
        if int(getattr(receipt, "task_id", 0)) != self.task_id:
            raise EvidenceTraceIntegrityError("task mismatch")
        if (
            str(getattr(receipt, "retrieval_identity_sha256", ""))
            != self.retrieval_identity_sha256
        ):
            raise EvidenceTraceIntegrityError("retrieval identity mismatch")

        generation_unit_id = str(
            getattr(receipt, "generation_unit_id", "") or ""
        ).strip()
        unit = self._generation_unit_or_none(generation_unit_id)
        if unit is None:
            raise EvidenceTraceIntegrityError("generation unit is missing from trace")
        if self._attempt_chain_or_none(generation_unit_id) is not None:
            raise EvidenceTraceIntegrityError("attempt chain is already sealed")

        agent_key = str(getattr(receipt, "agent_key", "") or "").strip()
        if agent_key in NON_EVIDENCE_AGENT_KEYS or agent_key in ZERO_DISPATCH_AGENT_KEYS:
            raise EvidenceTraceIntegrityError(
                f"{agent_key} cannot create an artifact receipt"
            )
        if agent_key == "quality_correction":
            if unit.artifact_kind not in {"assessment_item", "practice_guide"}:
                raise EvidenceTraceIntegrityError(
                    "quality correction is not eligible for this generation unit"
                )
            if getattr(receipt, "invocation_kind", None) not in {
                "correction",
                "repair",
            }:
                raise EvidenceTraceIntegrityError(
                    "quality correction receipt must be a correction invocation"
                )
        elif agent_key != unit.agent_key:
            raise EvidenceTraceIntegrityError(
                f"{agent_key or 'unclassified stage'} cannot create an artifact receipt"
            )

        verification = getattr(receipt, "verify_integrity", None)
        if callable(verification):
            try:
                verification()
            except (TypeError, ValueError) as exc:
                raise EvidenceTraceIntegrityError("receipt hash mismatch") from exc

        projection = unit.projection
        if getattr(receipt, "grounding_context_sha256", None) != (
            projection.grounding_context_sha256
        ):
            raise EvidenceTraceIntegrityError("grounding context hash mismatch")
        if getattr(receipt, "request_grounding_sha256", None) != canonical_sha256(
            projection
        ):
            raise EvidenceTraceIntegrityError("request grounding hash mismatch")
        consumed_refs = tuple(getattr(receipt, "consumed_chunk_refs", ()) or ())
        if len(consumed_refs) != len(set(consumed_refs)):
            raise EvidenceTraceIntegrityError("consumed chunk refs must be unique")
        requested_refs = {
            item.chunk_id for item in projection.canonical_chunk_refs
        }
        if not set(consumed_refs).issubset(requested_refs):
            raise EvidenceTraceIntegrityError(
                "consumed chunks must be present in the grounding request"
            )

        unit_receipts = self._receipts_for(generation_unit_id)
        expected_index = len(unit_receipts) + 1
        if int(getattr(receipt, "logical_attempt_index", 0)) != expected_index:
            raise EvidenceTraceIntegrityError("logical attempt index is not sequential")
        expected_previous = (
            unit_receipts[-1].receipt_sha256 if unit_receipts else None
        )
        if getattr(receipt, "previous_receipt_sha256", None) != expected_previous:
            raise EvidenceTraceIntegrityError("previous receipt link mismatch")
        receipt_sha256 = str(getattr(receipt, "receipt_sha256", "") or "")
        if not receipt_sha256:
            raise EvidenceTraceIntegrityError("receipt hash is missing")
        if any(item.receipt_sha256 == receipt_sha256 for item in self.receipts):
            raise EvidenceTraceIntegrityError("receipt hash is duplicated")
        return replace(self, receipts=(*self.receipts, receipt))

    def seal_attempt_chain(
        self,
        *,
        generation_unit_id: str,
        contributing_receipt_sha256: str,
    ) -> GenerationEvidenceTrace:
        unit = self._generation_unit_or_none(generation_unit_id)
        if unit is None:
            raise EvidenceTraceIntegrityError("generation unit is missing from trace")
        if self._attempt_chain_or_none(generation_unit_id) is not None:
            raise EvidenceTraceIntegrityError("attempt chain is already sealed")
        receipts = self._receipts_for(generation_unit_id)
        receipt_hashes = tuple(receipt.receipt_sha256 for receipt in receipts)
        contributor = next(
            (
                receipt
                for receipt in receipts
                if receipt.receipt_sha256 == contributing_receipt_sha256
            ),
            None,
        )
        if contributor is None:
            raise EvidenceTraceIntegrityError(
                "chain contributor must be an attempt-chain receipt"
            )
        if getattr(contributor, "outcome", None) not in {"accepted", "missing"} or not getattr(
            contributor, "accepted_output_sha256", None
        ):
            raise EvidenceTraceIntegrityError(
                "chain contributor must carry an accepted artifact output"
            )
        chain_payload = {
            "contract_version": ATTEMPT_CHAIN_CONTRACT_VERSION,
            "generation_unit_id": generation_unit_id,
            "receipt_sha256s": receipt_hashes,
            "contributing_receipt_sha256": contributing_receipt_sha256,
        }
        chain = ConsumptionAttemptChain(
            **chain_payload,
            chain_sha256=canonical_sha256(chain_payload),
        )
        return replace(self, attempt_chains=(*self.attempt_chains, chain))

    def seal_final_artifact_outputs(
        self,
        final_artifact_sha256_by_unit: dict[str, str],
    ) -> GenerationEvidenceTrace:
        registered = {
            unit.generation_unit_id for unit in self.generation_units
        }
        if set(final_artifact_sha256_by_unit) != registered:
            raise EvidenceTraceIntegrityError(
                "final artifact set does not match generation units"
            )
        trace = self
        for unit in self.generation_units:
            generation_unit_id = unit.generation_unit_id
            expected_hash = str(
                final_artifact_sha256_by_unit[generation_unit_id] or ""
            )
            candidates = [
                receipt
                for receipt in trace._receipts_for(generation_unit_id)
                if receipt.outcome in {"accepted", "missing"}
                and receipt.accepted_output_sha256 == expected_hash
            ]
            if not candidates:
                raise EvidenceTraceIntegrityError(
                    f"final artifact has no matching receipt: {generation_unit_id}"
                )
            trace = trace.seal_attempt_chain(
                generation_unit_id=generation_unit_id,
                contributing_receipt_sha256=candidates[-1].receipt_sha256,
            )
        return trace

    def assert_final_artifact_outputs(
        self,
        final_artifact_sha256_by_unit: Mapping[str, str],
    ) -> None:
        """Recheck sealed contributors against the exact final Agent artifacts."""

        registered = tuple(unit.generation_unit_id for unit in self.generation_units)
        if set(final_artifact_sha256_by_unit) != set(registered):
            raise EvidenceTraceIntegrityError(
                "final artifact set does not match generation units"
            )
        for generation_unit_id in registered:
            chain = self.attempt_chain(generation_unit_id)
            contributor = self._receipt_by_sha256(
                chain.contributing_receipt_sha256
            )
            if contributor.generation_unit_id != generation_unit_id:
                raise EvidenceTraceIntegrityError(
                    "chain contributor belongs to another generation unit"
                )
            expected_hash = str(
                final_artifact_sha256_by_unit[generation_unit_id] or ""
            )
            if contributor.accepted_output_sha256 != expected_hash:
                raise EvidenceTraceIntegrityError(
                    f"final artifact does not match sealed contributor: "
                    f"{generation_unit_id}"
                )

    def attempt_chain(self, generation_unit_id: str) -> ConsumptionAttemptChain:
        chain = self._attempt_chain_or_none(generation_unit_id)
        if chain is None:
            raise EvidenceTraceIntegrityError("attempt chain is missing")
        return chain

    def build_artifact_binding(
        self,
        *,
        generation_unit_id: str,
        artifact_version: str,
        artifact_selector: str | None = None,
    ) -> ArtifactEvidenceBinding:
        unit = self._generation_unit_or_none(generation_unit_id)
        if unit is None:
            raise EvidenceTraceIntegrityError("generation unit is missing from trace")
        chain = self.attempt_chain(generation_unit_id)
        projection = unit.projection
        contributor = self._receipt_by_sha256(
            chain.contributing_receipt_sha256
        )
        if contributor.generation_unit_id != generation_unit_id:
            raise EvidenceTraceIntegrityError(
                "chain contributor belongs to another generation unit"
            )
        if not contributor.accepted_output_sha256:
            raise EvidenceTraceIntegrityError("contributing receipt has no accepted output")
        point_chunk_bindings, missing_point_ids, canonical_chunk_refs = (
            self._actual_used_projection_material(
                projection=projection,
                consumed_chunk_refs=contributor.consumed_chunk_refs,
            )
        )
        binding = ArtifactEvidenceBinding(
            artifact_selector=artifact_selector or unit.artifact_selector,
            artifact_kind=unit.artifact_kind,
            artifact_version=artifact_version,
            generation_unit_id=generation_unit_id,
            required_point_ids=projection.required_point_ids,
            point_chunk_bindings=point_chunk_bindings,
            missing_point_ids=missing_point_ids,
            canonical_chunk_refs=canonical_chunk_refs,
            consumed_chunk_refs=tuple(contributor.consumed_chunk_refs),
            grounding_request_projection=projection,
            request_grounding_sha256=canonical_sha256(projection),
            attempt_chain_sha256=chain.chain_sha256,
            contributing_receipt_sha256=chain.contributing_receipt_sha256,
        )
        self.validate_artifact_binding(binding)
        return binding

    def validate_artifact_binding(self, binding: ArtifactEvidenceBinding) -> None:
        unit = self._generation_unit_or_none(binding.generation_unit_id)
        if unit is None:
            raise EvidenceTraceIntegrityError("binding generation unit is missing")
        chain = self.attempt_chain(binding.generation_unit_id)
        if binding.attempt_chain_sha256 != chain.chain_sha256:
            raise EvidenceTraceIntegrityError("binding attempt chain mismatch")
        if (
            binding.contributing_receipt_sha256
            != chain.contributing_receipt_sha256
        ):
            raise EvidenceTraceIntegrityError(
                "binding references a non-contributing receipt"
            )
        projection = unit.projection
        contributor = self._receipt_by_sha256(
            chain.contributing_receipt_sha256
        )
        if contributor.generation_unit_id != binding.generation_unit_id:
            raise EvidenceTraceIntegrityError(
                "chain contributor belongs to another generation unit"
            )
        if not contributor.accepted_output_sha256:
            raise EvidenceTraceIntegrityError("contributing receipt has no accepted output")
        point_chunk_bindings, missing_point_ids, canonical_chunk_refs = (
            self._actual_used_projection_material(
                projection=projection,
                consumed_chunk_refs=contributor.consumed_chunk_refs,
            )
        )
        expected_projection_hash = canonical_sha256(projection)
        if binding.request_grounding_sha256 != expected_projection_hash:
            raise EvidenceTraceIntegrityError("binding request grounding mismatch")
        if (
            binding.artifact_kind != unit.artifact_kind
            or binding.required_point_ids != projection.required_point_ids
            or binding.grounding_request_projection != projection
            or binding.point_chunk_bindings != point_chunk_bindings
            or binding.missing_point_ids != missing_point_ids
            or binding.canonical_chunk_refs != canonical_chunk_refs
            or binding.consumed_chunk_refs != tuple(contributor.consumed_chunk_refs)
        ):
            raise EvidenceTraceIntegrityError("binding projection material mismatch")

    def assert_complete(self, expected_generation_unit_ids: tuple[str, ...]) -> None:
        expected = tuple(expected_generation_unit_ids)
        registered = tuple(unit.generation_unit_id for unit in self.generation_units)
        sealed = tuple(chain.generation_unit_id for chain in self.attempt_chains)
        if len(expected) != len(set(expected)):
            raise EvidenceTraceIntegrityError("expected generation units must be unique")
        if registered != expected or sealed != expected:
            raise EvidenceTraceIntegrityError("generation evidence trace is incomplete")
        receipt_hashes = tuple(receipt.receipt_sha256 for receipt in self.receipts)
        if len(receipt_hashes) != len(set(receipt_hashes)):
            raise EvidenceTraceIntegrityError("receipt hash is duplicated")
        if any(receipt.generation_unit_id not in expected for receipt in self.receipts):
            raise EvidenceTraceIntegrityError("receipt generation unit is not registered")
        for generation_unit_id in expected:
            receipts = self._receipts_for(generation_unit_id)
            if not receipts:
                raise EvidenceTraceIntegrityError("attempt chain has no receipts")
            chain = self.attempt_chain(generation_unit_id)
            self._validate_attempt_chain_integrity(
                generation_unit_id=generation_unit_id,
                receipts=receipts,
                chain=chain,
            )

    def _generation_unit_or_none(
        self, generation_unit_id: str
    ) -> GenerationUnitEvidence | None:
        return next(
            (
                unit
                for unit in self.generation_units
                if unit.generation_unit_id == generation_unit_id
            ),
            None,
        )

    def _attempt_chain_or_none(
        self, generation_unit_id: str
    ) -> ConsumptionAttemptChain | None:
        return next(
            (
                chain
                for chain in self.attempt_chains
                if chain.generation_unit_id == generation_unit_id
            ),
            None,
        )

    def _receipts_for(
        self, generation_unit_id: str
    ) -> tuple[GroundingConsumptionReceipt, ...]:
        return tuple(
            receipt
            for receipt in self.receipts
            if receipt.generation_unit_id == generation_unit_id
        )

    def _receipt_by_sha256(self, receipt_sha256: str) -> GroundingConsumptionReceipt:
        receipt = next(
            (
                item
                for item in self.receipts
                if item.receipt_sha256 == receipt_sha256
            ),
            None,
        )
        if receipt is None:
            raise EvidenceTraceIntegrityError("contributing receipt is missing")
        return receipt

    def _validate_attempt_chain_integrity(
        self,
        *,
        generation_unit_id: str,
        receipts: tuple[GroundingConsumptionReceipt, ...],
        chain: ConsumptionAttemptChain,
    ) -> None:
        if chain.generation_unit_id != generation_unit_id:
            raise EvidenceTraceIntegrityError("attempt chain generation unit mismatch")
        expected_receipt_hashes = tuple(receipt.receipt_sha256 for receipt in receipts)
        if chain.receipt_sha256s != expected_receipt_hashes:
            raise EvidenceTraceIntegrityError(
                "attempt chain receipts do not match the generation unit"
            )
        chain_payload = {
            "contract_version": ATTEMPT_CHAIN_CONTRACT_VERSION,
            "generation_unit_id": generation_unit_id,
            "receipt_sha256s": expected_receipt_hashes,
            "contributing_receipt_sha256": chain.contributing_receipt_sha256,
        }
        if canonical_sha256(chain_payload) != chain.chain_sha256:
            raise EvidenceTraceIntegrityError("attempt chain hash mismatch")
        previous_hash: str | None = None
        for index, receipt in enumerate(receipts, start=1):
            if receipt.task_id != self.task_id:
                raise EvidenceTraceIntegrityError("task mismatch")
            if receipt.retrieval_identity_sha256 != self.retrieval_identity_sha256:
                raise EvidenceTraceIntegrityError("retrieval identity mismatch")
            if receipt.generation_unit_id != generation_unit_id:
                raise EvidenceTraceIntegrityError(
                    "attempt chain receipt belongs to another generation unit"
                )
            try:
                receipt.verify_integrity()
            except (TypeError, ValueError) as exc:
                raise EvidenceTraceIntegrityError("receipt hash mismatch") from exc
            if receipt.logical_attempt_index != index:
                raise EvidenceTraceIntegrityError(
                    "logical attempt index is not sequential"
                )
            if receipt.previous_receipt_sha256 != previous_hash:
                raise EvidenceTraceIntegrityError("previous receipt link mismatch")
            previous_hash = receipt.receipt_sha256
        contributor = next(
            (
                receipt
                for receipt in receipts
                if receipt.receipt_sha256 == chain.contributing_receipt_sha256
            ),
            None,
        )
        if contributor is None:
            raise EvidenceTraceIntegrityError(
                "chain contributor must be a generation-unit receipt"
            )
        if contributor.outcome not in {"accepted", "missing"}:
            raise EvidenceTraceIntegrityError(
                "chain contributor must be an accepted artifact outcome"
            )
        if not contributor.accepted_output_sha256:
            raise EvidenceTraceIntegrityError(
                "chain contributor must carry an accepted artifact output"
            )

    @staticmethod
    def _actual_used_projection_material(
        *,
        projection: GroundingRequestProjection,
        consumed_chunk_refs: tuple[str, ...],
    ) -> tuple[
        tuple[RequiredPointChunkBinding, ...],
        tuple[str, ...],
        tuple,
    ]:
        consumed = set(consumed_chunk_refs)
        requested = {
            ref.chunk_id for ref in projection.canonical_chunk_refs
        }
        if not consumed.issubset(requested):
            raise EvidenceTraceIntegrityError(
                "contributor consumed chunks outside request projection"
            )
        original_by_point = {
            binding.required_point_id: binding.chunk_ids
            for binding in projection.point_chunk_bindings
        }
        actual_bindings: list[RequiredPointChunkBinding] = []
        missing: list[str] = []
        actual_chunk_ids: set[str] = set()
        for point_id in projection.required_point_ids:
            used = tuple(
                chunk_id
                for chunk_id in original_by_point.get(point_id, ())
                if chunk_id in consumed
            )
            if used:
                actual_bindings.append(
                    RequiredPointChunkBinding(
                        required_point_id=point_id,
                        chunk_ids=used,
                    )
                )
                actual_chunk_ids.update(used)
            else:
                missing.append(point_id)
        refs = tuple(
            ref
            for ref in projection.canonical_chunk_refs
            if ref.chunk_id in actual_chunk_ids
        )
        return tuple(actual_bindings), tuple(missing), refs
