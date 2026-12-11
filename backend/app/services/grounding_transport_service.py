from __future__ import annotations

import hashlib
import json
from collections.abc import Callable, Mapping, Sequence
from contextvars import ContextVar, Token
from dataclasses import dataclass
from typing import Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.schemas.evidence_sidecar import (
    CanonicalChunkRef,
    GroundingRequestProjection,
    InvocationKind,
    InvocationMode,
    ReceiptOutcome,
    RequiredPointChunkBinding,
    RequiredPointDefinition,
    Sha256,
)
from app.services.canonical_hash_service import (
    canonical_json_bytes,
    canonical_json_value,
    canonical_sha256,
)
from app.services.knowledge_evidence_identity import (
    CHUNK_IDENTITY_VERSION,
    compute_chunk_id,
    compute_chunk_version,
    compute_content_sha256,
    normalize_chunk_content,
)
from app.services.knowledge_parsers import is_supported_parser_version
RUNTIME_GROUNDING_CONTRACT_VERSION = "phase6.runtime-grounding.v1"
GROUNDING_CONTEXT_CONTRACT_VERSION = "phase6.grounding-context.v1"
RULE_GROUNDING_INPUT_CONTRACT_VERSION = "phase6.rule-grounding-input.v1"


class GroundingTransportError(ValueError):
    pass


class _FrozenTransportModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class RuntimeGroundingChunk(_FrozenTransportModel):
    canonical_ref: CanonicalChunkRef
    content: str = Field(min_length=1)


class RuntimeRequiredPointGrounding(_FrozenTransportModel):
    required_point_id: str = Field(min_length=1)
    text: str = Field(min_length=1)
    supporting_chunk_ids: tuple[str, ...] = ()


class GroundingContextMaterial(_FrozenTransportModel):
    contract_version: Literal["phase6.grounding-context.v1"] = (
        GROUNDING_CONTEXT_CONTRACT_VERSION
    )
    generation_unit_id: str = Field(min_length=1)
    artifact_selector: str = Field(min_length=1)
    artifact_intent: str = Field(min_length=1)
    required_points: tuple[RuntimeRequiredPointGrounding, ...]
    missing_point_ids: tuple[str, ...] = ()
    canonical_chunks: tuple[RuntimeGroundingChunk, ...] = ()


class RuntimeGroundingContext(_FrozenTransportModel):
    contract_version: Literal["phase6.runtime-grounding.v1"] = (
        RUNTIME_GROUNDING_CONTRACT_VERSION
    )
    generation_unit_id: str = Field(min_length=1)
    artifact_selector: str = Field(min_length=1)
    artifact_intent: str = Field(min_length=1)
    required_points: tuple[RuntimeRequiredPointGrounding, ...]
    missing_point_ids: tuple[str, ...] = ()
    grounding_request: GroundingRequestProjection
    request_grounding_sha256: Sha256
    canonical_chunks: tuple[RuntimeGroundingChunk, ...] = ()


class GroundingTransport(_FrozenTransportModel):
    task_id: int = Field(ge=1)
    retrieval_identity_sha256: Sha256
    projection: GroundingRequestProjection
    grounding_context: GroundingContextMaterial
    runtime_grounding: RuntimeGroundingContext
    request_grounding_sha256: Sha256

    @model_validator(mode="after")
    def validate_hashes_and_identity(self) -> Self:
        if self.runtime_grounding.generation_unit_id != self.projection.generation_unit_id:
            raise ValueError("runtime grounding generation unit does not match projection")
        if self.runtime_grounding.grounding_request != self.projection:
            raise ValueError("runtime grounding request does not match projection")
        if self.runtime_grounding.request_grounding_sha256 != self.request_grounding_sha256:
            raise ValueError("runtime grounding request hash does not match transport")
        if canonical_sha256(self.grounding_context) != self.projection.grounding_context_sha256:
            raise ValueError("runtime grounding context hash does not match projection")
        if canonical_sha256(self.projection) != self.request_grounding_sha256:
            raise ValueError("request grounding hash does not match projection")
        return self


@dataclass(frozen=True)
class GroundedProviderRequest:
    transport: GroundingTransport
    canonical_payload_json: bytes
    request_grounding_sha256: str
    final_request_sha256: str
    included_chunk_refs: tuple[str, ...]

    def to_payload(self) -> dict[str, Any]:
        payload = json.loads(self.canonical_payload_json.decode("utf-8"))
        if not isinstance(payload, dict):  # pragma: no cover - construction invariant
            raise GroundingTransportError("grounded Provider request must be an object")
        return payload


@dataclass
class ProviderRequestObservation:
    invocation_id: str
    invocation_kind: str
    final_request_sha256: str
    request_grounding_sha256: str
    included_chunk_refs: tuple[str, ...]
    physical_dispatch_count: int = 0
    transport_retry_count: int = 0
    output_complete: bool = False
    output_sha256: str | None = None
    error_code: str | None = None


@dataclass(frozen=True)
class GroundingInvocationCapture:
    transport: GroundingTransport
    invocation_prefix: str
    parent_invocation_kind: Literal["initial", "correction"]
    observations: list[ProviderRequestObservation]


_ACTIVE_GROUNDING_INVOCATION: ContextVar[GroundingInvocationCapture | None] = (
    ContextVar("active_grounding_invocation", default=None)
)


def activate_grounding_invocation(
    *,
    transport: GroundingTransport,
    invocation_prefix: str,
    invocation_kind: Literal["initial", "correction"] = "initial",
) -> Token:
    normalized_prefix = str(invocation_prefix or "").strip()
    if not normalized_prefix:
        raise GroundingTransportError("grounding invocation prefix cannot be empty")
    return _ACTIVE_GROUNDING_INVOCATION.set(
        GroundingInvocationCapture(
            transport=transport,
            invocation_prefix=normalized_prefix,
            parent_invocation_kind=invocation_kind,
            observations=[],
        )
    )


def reset_grounding_invocation(token: Token) -> None:
    _ACTIVE_GROUNDING_INVOCATION.reset(token)


def get_active_grounding_invocation() -> GroundingInvocationCapture | None:
    return _ACTIVE_GROUNDING_INVOCATION.get()


def capture_final_provider_request(
    payload: Mapping[str, Any],
    *,
    invocation_kind: str,
) -> ProviderRequestObservation | None:
    capture = get_active_grounding_invocation()
    if capture is None:
        return None
    runtime = capture.transport.runtime_grounding.model_dump(mode="json")
    _assert_single_canonical_grounding(payload, runtime)
    index = len(capture.observations) + 1
    observation = ProviderRequestObservation(
        invocation_id=f"{capture.invocation_prefix}:{index:02d}",
        invocation_kind=(
            "repair"
            if invocation_kind == "model_repair"
            else capture.parent_invocation_kind
        ),
        final_request_sha256=canonical_sha256(payload),
        request_grounding_sha256=capture.transport.request_grounding_sha256,
        included_chunk_refs=tuple(
            ref.chunk_id
            for ref in capture.transport.projection.canonical_chunk_refs
        ),
    )
    capture.observations.append(observation)
    return observation


def complete_final_provider_request(trace: Mapping[str, Any]) -> None:
    capture = get_active_grounding_invocation()
    if capture is None:
        return
    observation = next(
        (
            item
            for item in reversed(capture.observations)
            if item.physical_dispatch_count == 0
        ),
        None,
    )
    if observation is None:
        raise GroundingTransportError("grounded Provider observation is missing")
    observation.physical_dispatch_count = max(0, int(trace.get("attempt_count") or 0))
    observation.transport_retry_count = max(0, int(trace.get("retry_count") or 0))
    observation.output_complete = trace.get("output_complete") is True
    output_hash = trace.get("output_sha256")
    observation.output_sha256 = (
        str(output_hash) if isinstance(output_hash, str) and output_hash else None
    )
    error_code = trace.get("error_code")
    observation.error_code = (
        str(error_code) if isinstance(error_code, str) and error_code else None
    )


def canonical_grounding_block_count(value: Any) -> int:
    return len(_runtime_grounding_blocks(value))


def _assert_single_canonical_grounding(
    value: Any,
    expected: Mapping[str, Any],
) -> None:
    blocks = _runtime_grounding_blocks(value)
    if len(blocks) != 1:
        raise GroundingTransportError(
            "grounding_transport_canonical_block_count_invalid"
        )
    if blocks[0] != expected:
        raise GroundingTransportError(
            "grounding_transport_canonical_identity_mismatch"
        )


def _runtime_grounding_blocks(value: Any) -> list[Any]:
    if isinstance(value, Mapping):
        blocks: list[Any] = []
        for key, item in value.items():
            if key == "evidence_generation":
                blocks.append(item)
                continue
            blocks.extend(_runtime_grounding_blocks(item))
        return blocks
    if isinstance(value, (list, tuple)):
        blocks = []
        for item in value:
            blocks.extend(_runtime_grounding_blocks(item))
        return blocks
    if not isinstance(value, str):
        return []
    decoder = json.JSONDecoder()
    blocks = []
    cursor = 0
    while cursor < len(value):
        object_index = value.find("{", cursor)
        array_index = value.find("[", cursor)
        candidates = [index for index in (object_index, array_index) if index >= 0]
        if not candidates:
            break
        index = min(candidates)
        try:
            candidate, end_index = decoder.raw_decode(value[index:])
        except json.JSONDecodeError:
            cursor = index + 1
            continue
        blocks.extend(_runtime_grounding_blocks(candidate))
        cursor = index + max(1, end_index)
    return blocks


@dataclass(frozen=True)
class GroundingConsumptionReceipt:
    """Immutable facts captured for exactly one logical invocation.

    Contributor selection intentionally does not belong to this object. A sealed
    attempt chain decides which accepted receipt contributes to an artifact.
    """

    task_id: int
    retrieval_identity_sha256: str
    agent_key: str
    generation_unit_id: str
    invocation_id: str
    invocation_mode: InvocationMode
    invocation_kind: InvocationKind
    logical_attempt_index: int
    grounding_context_sha256: str
    request_grounding_sha256: str
    final_request_sha256: str
    accepted_output_sha256: str | None
    consumed_chunk_refs: tuple[str, ...]
    outcome: ReceiptOutcome
    physical_dispatch_count: int
    transport_retry_count: int
    local_repair_count: int
    previous_receipt_sha256: str | None
    receipt_sha256: str = ""

    def __post_init__(self) -> None:
        if self.task_id < 1:
            raise ValueError("receipt task id must be positive")
        if not self.agent_key or not self.generation_unit_id or not self.invocation_id:
            raise ValueError("receipt identity fields must be non-empty")
        if self.invocation_mode not in {"live", "test_double", "rule_fallback"}:
            raise ValueError("unsupported receipt invocation mode")
        if self.invocation_kind not in {
            "initial",
            "repair",
            "correction",
            "fallback",
        }:
            raise ValueError("unsupported receipt invocation kind")
        if self.outcome not in {"accepted", "rejected", "failed", "missing"}:
            raise ValueError("unsupported receipt outcome")
        if self.logical_attempt_index < 1:
            raise ValueError("logical attempt index must be positive")
        for field_name in (
            "retrieval_identity_sha256",
            "grounding_context_sha256",
            "request_grounding_sha256",
            "final_request_sha256",
        ):
            _validate_sha256(getattr(self, field_name), field_name)
        if self.accepted_output_sha256 is not None:
            _validate_sha256(self.accepted_output_sha256, "accepted_output_sha256")
        if self.previous_receipt_sha256 is not None:
            _validate_sha256(self.previous_receipt_sha256, "previous_receipt_sha256")
        if len(self.consumed_chunk_refs) != len(set(self.consumed_chunk_refs)):
            raise ValueError("consumed chunk refs must be unique")
        if not 0 <= self.physical_dispatch_count <= 3:
            raise ValueError("physical dispatch count is outside the frozen limit")
        if not 0 <= self.transport_retry_count <= 2:
            raise ValueError("transport retry count is outside the frozen limit")
        if not 0 <= self.local_repair_count <= 6:
            raise ValueError("local repair count is outside the frozen limit")
        if self.transport_retry_count > max(0, self.physical_dispatch_count - 1):
            raise ValueError("transport retries cannot exceed physical dispatches")
        if self.invocation_mode == "rule_fallback":
            if self.physical_dispatch_count or self.transport_retry_count:
                raise ValueError("rule fallback cannot dispatch a Provider request")
        elif self.physical_dispatch_count < 1:
            raise ValueError("Provider invocation requires a physical dispatch")
        if self.outcome == "accepted" and self.accepted_output_sha256 is None:
            raise ValueError("accepted receipt requires an output hash")

        expected_hash = canonical_sha256(self.hash_material())
        if self.receipt_sha256:
            _validate_sha256(self.receipt_sha256, "receipt_sha256")
            if self.receipt_sha256 != expected_hash:
                raise ValueError("receipt hash does not match immutable facts")
        else:
            object.__setattr__(self, "receipt_sha256", expected_hash)

    def hash_material(self) -> dict[str, Any]:
        return {
            "task_id": self.task_id,
            "retrieval_identity_sha256": self.retrieval_identity_sha256,
            "agent_key": self.agent_key,
            "generation_unit_id": self.generation_unit_id,
            "invocation_id": self.invocation_id,
            "invocation_mode": self.invocation_mode,
            "invocation_kind": self.invocation_kind,
            "logical_attempt_index": self.logical_attempt_index,
            "grounding_context_sha256": self.grounding_context_sha256,
            "request_grounding_sha256": self.request_grounding_sha256,
            "final_request_sha256": self.final_request_sha256,
            "accepted_output_sha256": self.accepted_output_sha256,
            "consumed_chunk_refs": self.consumed_chunk_refs,
            "outcome": self.outcome,
            "physical_dispatch_count": self.physical_dispatch_count,
            "transport_retry_count": self.transport_retry_count,
            "local_repair_count": self.local_repair_count,
            "previous_receipt_sha256": self.previous_receipt_sha256,
        }

    def verify_integrity(self) -> None:
        if canonical_sha256(self.hash_material()) != self.receipt_sha256:
            raise ValueError("receipt hash does not match immutable facts")

@dataclass(frozen=True)
class GroundedRuleExecution:
    output: Any
    receipt: GroundingConsumptionReceipt
    missing_point_ids: tuple[str, ...]


class RuleGroundingReader:
    """The only supported rule access path to canonical grounding content."""

    def __init__(self, transport: GroundingTransport) -> None:
        self._transport = transport
        self._points = {
            point.required_point_id: point
            for point in transport.runtime_grounding.required_points
        }
        self._chunks = {
            chunk.canonical_ref.chunk_id: chunk
            for chunk in transport.runtime_grounding.canonical_chunks
        }
        self._read_point_ids: set[str] = set()
        self._consumed_chunk_ids: set[str] = set()

    def read_required_point(
        self, required_point_id: str
    ) -> tuple[RuntimeGroundingChunk, ...]:
        point = self._points.get(str(required_point_id))
        if point is None:
            raise GroundingTransportError(
                f"required point is not in grounding projection: {required_point_id}"
            )
        self._read_point_ids.add(point.required_point_id)
        self._consumed_chunk_ids.update(point.supporting_chunk_ids)
        return tuple(self._chunks[chunk_id] for chunk_id in point.supporting_chunk_ids)

    def consumed_chunk_refs(self) -> tuple[str, ...]:
        canonical_order = (
            ref.chunk_id for ref in self._transport.projection.canonical_chunk_refs
        )
        return tuple(
            chunk_id
            for chunk_id in canonical_order
            if chunk_id in self._consumed_chunk_ids
        )

    def missing_point_ids(self) -> tuple[str, ...]:
        return tuple(
            point_id
            for point_id in self._transport.projection.required_point_ids
            if point_id not in self._read_point_ids
            or not self._points[point_id].supporting_chunk_ids
        )


@dataclass(frozen=True)
class _CanonicalRuntimeChunk:
    ref: CanonicalChunkRef
    content: str


def build_grounding_transport(
    *,
    task_id: int,
    retrieval_identity_sha256: str,
    generation_unit_id: str,
    artifact_selector: str,
    artifact_intent: str,
    required_point_ids: Sequence[str],
    required_point_text_by_id: Mapping[str, str],
    supporting_chunk_ids_by_required_point: Mapping[str, Sequence[str]],
    canonical_chunks: Sequence[Mapping[str, Any] | Any],
) -> GroundingTransport:
    required = tuple(str(point_id).strip() for point_id in required_point_ids)
    if any(not point_id for point_id in required):
        raise GroundingTransportError("required point ids cannot contain an empty id")
    if len(required) != len(set(required)):
        raise GroundingTransportError("required point ids must be unique")
    if set(required_point_text_by_id) != set(required):
        raise GroundingTransportError(
            "required point text must exactly cover the required point ids"
        )
    if any(not str(required_point_text_by_id[point_id]).strip() for point_id in required):
        raise GroundingTransportError("required point text must be non-empty")
    unknown_points = set(supporting_chunk_ids_by_required_point).difference(required)
    if unknown_points:
        raise GroundingTransportError("support mapping contains an unknown required point")

    chunks_by_id: dict[str, _CanonicalRuntimeChunk] = {}
    for raw_chunk in canonical_chunks:
        chunk = _canonical_runtime_chunk(raw_chunk)
        if chunk.ref.chunk_id in chunks_by_id:
            raise GroundingTransportError("canonical chunk ids must be unique")
        chunks_by_id[chunk.ref.chunk_id] = chunk

    bindings: list[RequiredPointChunkBinding] = []
    missing: list[str] = []
    runtime_points: list[RuntimeRequiredPointGrounding] = []
    used_chunk_ids: set[str] = set()
    for point_id in required:
        raw_chunk_ids = tuple(
            str(chunk_id).strip()
            for chunk_id in supporting_chunk_ids_by_required_point.get(point_id, ())
        )
        if any(not chunk_id for chunk_id in raw_chunk_ids):
            raise GroundingTransportError("support mapping contains an empty chunk id")
        if len(raw_chunk_ids) != len(set(raw_chunk_ids)):
            raise GroundingTransportError("support mapping chunk ids must be unique")
        chunk_ids = tuple(sorted(raw_chunk_ids))
        unknown_chunks = set(chunk_ids).difference(chunks_by_id)
        if unknown_chunks:
            raise GroundingTransportError("support mapping references a non-canonical chunk")
        if chunk_ids:
            bindings.append(
                RequiredPointChunkBinding(
                    required_point_id=point_id,
                    chunk_ids=chunk_ids,
                )
            )
            used_chunk_ids.update(chunk_ids)
        else:
            missing.append(point_id)
        runtime_points.append(
            RuntimeRequiredPointGrounding(
                required_point_id=point_id,
                text=str(required_point_text_by_id[point_id]).strip(),
                supporting_chunk_ids=chunk_ids,
            )
        )

    canonical_refs = tuple(
        chunks_by_id[chunk_id].ref for chunk_id in sorted(used_chunk_ids)
    )
    runtime_chunks = tuple(
        RuntimeGroundingChunk(
            canonical_ref=chunks_by_id[chunk_id].ref,
            content=chunks_by_id[chunk_id].content,
        )
        for chunk_id in sorted(used_chunk_ids)
    )
    grounding_context = GroundingContextMaterial(
        generation_unit_id=generation_unit_id,
        artifact_selector=artifact_selector,
        artifact_intent=artifact_intent,
        required_points=tuple(runtime_points),
        missing_point_ids=tuple(missing),
        canonical_chunks=runtime_chunks,
    )
    projection = GroundingRequestProjection(
        generation_unit_id=generation_unit_id,
        required_point_ids=required,
        required_points=tuple(
            RequiredPointDefinition(
                required_point_id=point_id,
                text=str(required_point_text_by_id[point_id]).strip(),
            )
            for point_id in required
        ),
        point_chunk_bindings=tuple(bindings),
        missing_point_ids=tuple(missing),
        canonical_chunk_refs=canonical_refs,
        grounding_context_sha256=canonical_sha256(grounding_context),
    )
    request_grounding_sha256 = canonical_sha256(projection)
    runtime_grounding = RuntimeGroundingContext(
        generation_unit_id=generation_unit_id,
        artifact_selector=artifact_selector,
        artifact_intent=artifact_intent,
        required_points=tuple(runtime_points),
        missing_point_ids=tuple(missing),
        grounding_request=projection,
        request_grounding_sha256=request_grounding_sha256,
        canonical_chunks=runtime_chunks,
    )
    return GroundingTransport(
        task_id=task_id,
        retrieval_identity_sha256=retrieval_identity_sha256,
        projection=projection,
        grounding_context=grounding_context,
        runtime_grounding=runtime_grounding,
        request_grounding_sha256=request_grounding_sha256,
    )


def build_grounded_provider_request(
    *,
    base_payload: Mapping[str, Any],
    transport: GroundingTransport,
) -> GroundedProviderRequest:
    normalized = canonical_json_value(base_payload)
    if not isinstance(normalized, dict):
        raise GroundingTransportError("Provider request payload must be an object")
    if canonical_grounding_block_count(normalized) != 0:
        raise GroundingTransportError(
            "grounding_transport_base_request_contains_canonical_block"
        )
    payload = {
        **normalized,
        "evidence_generation": transport.runtime_grounding.model_dump(mode="json"),
    }
    payload_bytes = canonical_json_bytes(payload)
    _assert_single_canonical_grounding(
        payload,
        transport.runtime_grounding.model_dump(mode="json"),
    )
    included_chunk_refs = tuple(
        ref.chunk_id for ref in transport.projection.canonical_chunk_refs
    )
    return GroundedProviderRequest(
        transport=transport,
        canonical_payload_json=payload_bytes,
        request_grounding_sha256=transport.request_grounding_sha256,
        final_request_sha256=hashlib.sha256(payload_bytes).hexdigest(),
        included_chunk_refs=included_chunk_refs,
    )


def record_provider_consumption(
    *,
    request: GroundedProviderRequest,
    agent_key: str,
    invocation_id: str,
    invocation_mode: Literal["live", "test_double"],
    invocation_kind: InvocationKind,
    logical_attempt_index: int,
    accepted_output: Any,
    consumed_chunk_refs: Sequence[str],
    outcome: ReceiptOutcome,
    physical_dispatch_count: int,
    transport_retry_count: int,
    local_repair_count: int = 0,
    previous_receipt_sha256: str | None = None,
) -> GroundingConsumptionReceipt:
    if invocation_mode not in {"live", "test_double"}:
        raise GroundingTransportError("Provider receipt mode must be live or test_double")
    payload = request.to_payload()
    expected_grounding = request.transport.runtime_grounding.model_dump(mode="json")
    _assert_single_canonical_grounding(payload, expected_grounding)
    if canonical_sha256(payload) != request.final_request_sha256:
        raise GroundingTransportError("final Provider request hash mismatch")
    if canonical_sha256(request.transport.projection) != request.request_grounding_sha256:
        raise GroundingTransportError("request grounding hash mismatch")

    consumed = tuple(str(chunk_id) for chunk_id in consumed_chunk_refs)
    outside_request = set(consumed).difference(request.included_chunk_refs)
    if outside_request:
        raise GroundingTransportError("consumed chunk is not present in request")
    accepted_output_sha256 = (
        canonical_sha256(accepted_output) if outcome == "accepted" else None
    )
    return _build_receipt(
        transport=request.transport,
        agent_key=agent_key,
        invocation_id=invocation_id,
        invocation_mode=invocation_mode,
        invocation_kind=invocation_kind,
        logical_attempt_index=logical_attempt_index,
        final_request_sha256=request.final_request_sha256,
        accepted_output_sha256=accepted_output_sha256,
        consumed_chunk_refs=consumed,
        outcome=outcome,
        physical_dispatch_count=physical_dispatch_count,
        transport_retry_count=transport_retry_count,
        local_repair_count=local_repair_count,
        previous_receipt_sha256=previous_receipt_sha256,
    )


def execute_grounded_rule_fallback(
    *,
    transport: GroundingTransport,
    agent_key: str,
    invocation_id: str,
    invocation_kind: InvocationKind,
    logical_attempt_index: int,
    rule: Callable[[RuleGroundingReader], Any],
    accepted_output_selector: Callable[[Any], Any] | None = None,
    local_repair_count: int = 0,
    previous_receipt_sha256: str | None = None,
) -> GroundedRuleExecution:
    reader = RuleGroundingReader(transport)
    candidate_output = rule(reader)
    consumed = reader.consumed_chunk_refs()
    missing = reader.missing_point_ids()
    outcome: ReceiptOutcome = "accepted" if consumed else "missing"
    accepted_output = (
        accepted_output_selector(candidate_output)
        if accepted_output_selector is not None
        else candidate_output
    )
    rule_input = {
        "contract_version": RULE_GROUNDING_INPUT_CONTRACT_VERSION,
        "request_grounding_sha256": transport.request_grounding_sha256,
        "evidence_generation": transport.runtime_grounding.model_dump(mode="json"),
    }
    receipt = _build_receipt(
        transport=transport,
        agent_key=agent_key,
        invocation_id=invocation_id,
        invocation_mode="rule_fallback",
        invocation_kind=invocation_kind,
        logical_attempt_index=logical_attempt_index,
        final_request_sha256=canonical_sha256(rule_input),
        accepted_output_sha256=canonical_sha256(accepted_output),
        consumed_chunk_refs=consumed,
        outcome=outcome,
        physical_dispatch_count=0,
        transport_retry_count=0,
        local_repair_count=local_repair_count,
        previous_receipt_sha256=previous_receipt_sha256,
    )
    return GroundedRuleExecution(
        output=candidate_output,
        receipt=receipt,
        missing_point_ids=missing,
    )


def record_observed_provider_consumption(
    *,
    transport: GroundingTransport,
    observation: ProviderRequestObservation,
    agent_key: str,
    invocation_mode: Literal["live", "test_double"],
    logical_attempt_index: int,
    accepted_output: Any | None,
    outcome: ReceiptOutcome,
    previous_receipt_sha256: str | None = None,
) -> GroundingConsumptionReceipt:
    """Convert one observed final HTTP request into immutable receipt facts.

    The observation is created only after the canonical grounding is found in
    the actual Provider payload.  The accepted artifact is supplied separately
    so parsing/correction can reject a complete Provider response without
    rewriting the original request facts.
    """

    if observation.request_grounding_sha256 != transport.request_grounding_sha256:
        raise GroundingTransportError("observed request grounding hash mismatch")
    requested_refs = tuple(
        ref.chunk_id for ref in transport.projection.canonical_chunk_refs
    )
    if observation.included_chunk_refs != requested_refs:
        raise GroundingTransportError("observed request chunk refs mismatch")
    invocation_kind: InvocationKind = (
        "repair"
        if observation.invocation_kind == "repair"
        else "correction"
        if observation.invocation_kind == "correction"
        else "initial"
    )
    accepted_output_sha256 = (
        canonical_sha256(accepted_output)
        if outcome == "accepted" and accepted_output is not None
        else None
    )
    consumed_chunk_refs = requested_refs
    return _build_receipt(
        transport=transport,
        agent_key=agent_key,
        invocation_id=observation.invocation_id,
        invocation_mode=invocation_mode,
        invocation_kind=invocation_kind,
        logical_attempt_index=logical_attempt_index,
        final_request_sha256=observation.final_request_sha256,
        accepted_output_sha256=accepted_output_sha256,
        consumed_chunk_refs=consumed_chunk_refs,
        outcome=outcome,
        physical_dispatch_count=observation.physical_dispatch_count,
        transport_retry_count=observation.transport_retry_count,
        local_repair_count=0,
        previous_receipt_sha256=previous_receipt_sha256,
    )


def _canonical_runtime_chunk(raw_chunk: Mapping[str, Any] | Any) -> _CanonicalRuntimeChunk:
    def value(field: str) -> Any:
        if isinstance(raw_chunk, Mapping):
            if field not in raw_chunk:
                raise GroundingTransportError(f"canonical chunk is missing {field}")
            return raw_chunk[field]
        if not hasattr(raw_chunk, field):
            raise GroundingTransportError(f"canonical chunk is missing {field}")
        return getattr(raw_chunk, field)

    status = value("verification_status")
    if str(status) != "verified":
        raise GroundingTransportError("grounding requires a verified canonical chunk")
    content = normalize_chunk_content(str(value("content")))
    content_sha256 = str(value("content_sha256"))
    if compute_content_sha256(content) != content_sha256:
        raise GroundingTransportError("canonical chunk content hash mismatch")
    ref = CanonicalChunkRef(
        knowledge_base_id=str(value("knowledge_base_id")),
        knowledge_base_version=str(value("knowledge_base_version")),
        chunk_id=str(value("chunk_id")),
        chunk_version=str(value("chunk_version")),
        source_path=str(value("source_path")),
        heading_path=tuple(str(item) for item in value("heading_path")),
        occurrence_index=int(value("occurrence_index")),
        identity_version=str(value("identity_version")),
        parser_version=str(value("parser_version")),
        source_version=str(value("source_version")),
        content_sha256=content_sha256,
    )
    if ref.identity_version != CHUNK_IDENTITY_VERSION:
        raise GroundingTransportError("canonical chunk identity version mismatch")
    if not is_supported_parser_version(ref.parser_version):
        raise GroundingTransportError("canonical chunk parser version mismatch")
    canonical_chunk_id = compute_chunk_id(
        source_path=ref.source_path,
        heading_path=ref.heading_path,
        occurrence_index=ref.occurrence_index,
        identity_version=ref.identity_version,
    )
    if ref.chunk_id != canonical_chunk_id:
        raise GroundingTransportError("canonical chunk id mismatch")
    canonical_chunk_version = compute_chunk_version(
        chunk_id=canonical_chunk_id,
        parser_version=ref.parser_version,
        source_version=ref.source_version,
        content_sha256=content_sha256,
    )
    if ref.chunk_version != canonical_chunk_version:
        raise GroundingTransportError("canonical chunk version mismatch")
    return _CanonicalRuntimeChunk(ref=ref, content=content)


def _build_receipt(
    *,
    transport: GroundingTransport,
    agent_key: str,
    invocation_id: str,
    invocation_mode: InvocationMode,
    invocation_kind: InvocationKind,
    logical_attempt_index: int,
    final_request_sha256: str,
    accepted_output_sha256: str | None,
    consumed_chunk_refs: tuple[str, ...],
    outcome: ReceiptOutcome,
    physical_dispatch_count: int,
    transport_retry_count: int,
    local_repair_count: int,
    previous_receipt_sha256: str | None,
) -> GroundingConsumptionReceipt:
    material = {
        "task_id": transport.task_id,
        "retrieval_identity_sha256": transport.retrieval_identity_sha256,
        "agent_key": agent_key,
        "generation_unit_id": transport.projection.generation_unit_id,
        "invocation_id": invocation_id,
        "invocation_mode": invocation_mode,
        "invocation_kind": invocation_kind,
        "logical_attempt_index": logical_attempt_index,
        "grounding_context_sha256": transport.projection.grounding_context_sha256,
        "request_grounding_sha256": transport.request_grounding_sha256,
        "final_request_sha256": final_request_sha256,
        "accepted_output_sha256": accepted_output_sha256,
        "consumed_chunk_refs": consumed_chunk_refs,
        "outcome": outcome,
        "physical_dispatch_count": physical_dispatch_count,
        "transport_retry_count": transport_retry_count,
        "local_repair_count": local_repair_count,
        "previous_receipt_sha256": previous_receipt_sha256,
    }
    return GroundingConsumptionReceipt(
        **material,
        receipt_sha256=canonical_sha256(material),
    )


def _validate_sha256(value: str, field_name: str) -> None:
    if len(value) != 64 or any(character not in "0123456789abcdef" for character in value):
        raise ValueError(f"{field_name} must be a lowercase SHA-256 digest")
