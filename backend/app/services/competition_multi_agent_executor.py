"""Server-owned competition-local real-provider multi-agent decision hook.

This module is deliberately separate from the historical Stage 11 offline
simulator.  It is usable only by a leased Stage 4 worker while the parent
generation task is paused at the decision boundary.  It persists the existing
proposal/critique/vote/arbitration protocol with a ``demo`` +
``real_provider`` truth tuple, but it never changes formal-gate status.

The fixed competition protocol consumes ten physical Provider calls per task:
three independent proposals, three cross-role critiques, three votes, and one
arbitration.  The caller must reserve a 20-call Stage 4 task budget before
invoking the whole generation pipeline; this executor refuses to start unless
ten calls remain.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from contextvars import ContextVar, Token
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings, get_settings
from app.models.generation import AgentLog, GenerationTask, LearningGoal
from app.models.knowledge import CanonicalChunk
from app.models.multi_agent import MultiAgentTask
from app.schemas.multi_agent import Arbitration, Critique, Proposal, TruthQuad, Vote
from app.services import multi_agent_service
from app.services.canonical_hash_service import canonical_sha256
from app.services.course_variant import PREVIEW_VARIANT, metadata_from_task
from app.services.generation_budget import (
    ProviderDispatchScope,
    activate_provider_dispatch_scope,
    get_active_generation_budget,
    reset_provider_dispatch_scope,
)
from app.services.generation_runtime import GenerationRuntimeGuard, assert_runtime_guard
from app.services.generation_source_service import (
    CONTRACT_VERSION,
    REQUIRED_LLM_STAGES,
    canonical_stage_code,
    generation_source_for_task,
)
from app.services.llm_service import chat as llm_chat
from app.services.llm_service import get_last_llm_trace, safe_json_loads


COMPETITION_MULTI_AGENT_CONTRACT_VERSION = "competition.multi-agent.v1"
COMPETITION_MULTI_AGENT_DECISION_CONTRACT_VERSION = (
    "competition.multi-agent.decision.v1"
)
COMPETITION_MULTI_AGENT_REQUIRED_CALLS = 10
COMPETITION_MULTI_AGENT_BUDGET_LIMIT = 10
COMPETITION_MULTI_AGENT_DEFAULT_COST_LIMIT_CNY_MICROS = 10_000_000
# These ceilings are enforced by the competition-local runner's dispatch
# guard, not merely reported after a response.  The generic course pipeline
# never needs a larger outbound completion, while the protocol-owned
# proposal/critique/vote/arbitration calls deliberately use the smaller
# 1,024-token ceiling below.
# This is intentionally a UTF-8 byte-derived token ceiling, not an estimate of
# actual Provider tokens.  Structured model-repair requests include the system
# contract, one safe invalid-output summary, and the original request envelope;
# 16K rejected those bounded requests before transport.  DeepSeek V4 supports a
# much larger context, while 32K still keeps the fixed 72-call preflight below
# the competition-local monetary ceiling.
COMPETITION_LIVE_MAX_INPUT_TOKENS_PER_CALL = 32_768
COMPETITION_LIVE_MAX_OUTPUT_TOKENS_PER_CALL = 4_096
COMPETITION_MULTI_AGENT_MAX_OUTPUT_TOKENS_PER_CALL = 1_024
COMPETITION_LIVE_TASK_PHYSICAL_DISPATCH_LIMIT = 24
COMPETITION_MULTI_AGENT_SCHEMA_VALIDATION_CONTRACT_VERSION = (
    "competition.multi-agent.schema-validation.v1"
)
_COMPETITION_PROVIDER_MESSAGE_OVERHEAD_TOKENS = 128

# The durable Stage 11 schema intentionally prevents the governance-only
# ``arbitrator`` role from submitting a proposal or vote.  Therefore the
# fixed collaboration has exactly three participatory identities
# (diagnosis, retrieval-planning, quality-review), followed by the one
# protocol-owned decision-arbiter dispatch.  It is still exactly
# 3 proposals + 3 critiques + 3 votes + 1 arbitration, never a 19-call loop.
_PARTICIPANT_ROLES: tuple[str, ...] = ("diagnosis", "planning", "review")
_PARTICIPANT_CAPABILITIES: Mapping[str, str] = {
    "diagnosis": "diagnosis",
    "planning": "retrieval-planning",
    "review": "quality-review",
    "arbitrator": "decision-arbiter",
}
_PRE_DECISION_REQUIRED_STAGES = tuple(
    stage for stage in REQUIRED_LLM_STAGES if stage != "decision"
)
_PRE_DECISION_MAX_MODEL_REPAIRS = 6


class CompetitionMultiAgentExecutionError(RuntimeError):
    """Raised when a competition-local real-provider decision is ineligible."""


@dataclass(frozen=True, slots=True)
class CompetitionProviderPricing:
    """Server-configured pricing snapshot used for one competition task."""

    pricing_version: str
    input_cny_micros_per_million_tokens: int
    output_cny_micros_per_million_tokens: int

    @classmethod
    def from_settings(cls, settings: Settings | Any) -> "CompetitionProviderPricing":
        pricing_version = str(
            getattr(settings, "competition_demo_pricing_version", "") or ""
        ).strip()
        input_rate = _positive_int(
            getattr(
                settings,
                "competition_demo_input_cny_micros_per_million_tokens",
                None,
            )
        )
        output_rate = _positive_int(
            getattr(
                settings,
                "competition_demo_output_cny_micros_per_million_tokens",
                None,
            )
        )
        if not pricing_version or input_rate is None or output_rate is None:
            raise CompetitionMultiAgentExecutionError(
                "competition_multi_agent_pricing_unconfigured"
            )
        return cls(
            pricing_version=pricing_version,
            input_cny_micros_per_million_tokens=input_rate,
            output_cny_micros_per_million_tokens=output_rate,
        )


@dataclass(frozen=True, slots=True)
class CompetitionProviderCostReservation:
    """One pre-dispatch price ceiling retained without prompt content."""

    reservation_id: int
    input_token_limit: int
    output_token_limit: int
    reserved_cost_cny_micros: int


class CompetitionProviderCostGuard:
    """Bound every competition-local Provider request before transport.

    The guard intentionally receives only pricing, byte-counted message
    envelopes and requested output caps.  It never retains prompts or raw
    responses.  A UTF-8 byte count plus a fixed protocol allowance is a
    conservative token ceiling for the client-owned OpenAI-compatible request
    payload; a provider receipt above that ceiling fails the task after the
    physical call and remains visible as failed cost evidence.
    """

    def __init__(
        self,
        *,
        pricing: CompetitionProviderPricing,
        max_cost_cny_micros: int,
    ) -> None:
        _validate_pricing(pricing)
        if _positive_int(max_cost_cny_micros) is None:
            raise CompetitionMultiAgentExecutionError(
                "competition_multi_agent_cost_limit_invalid"
            )
        self.pricing = pricing
        self.max_cost_cny_micros = int(max_cost_cny_micros)
        self._next_reservation_id = 1
        self._reservations: dict[int, CompetitionProviderCostReservation] = {}
        self._reserved_upper_bound_cost_cny_micros = 0
        self._actual_input_tokens = 0
        self._actual_output_tokens = 0
        self._settled_dispatches = 0

    @classmethod
    def from_settings(
        cls,
        settings: Settings | Any,
        *,
        max_cost_cny_micros: int,
    ) -> "CompetitionProviderCostGuard":
        return cls(
            pricing=CompetitionProviderPricing.from_settings(settings),
            max_cost_cny_micros=max_cost_cny_micros,
        )

    def reserve_provider_call(
        self,
        *,
        messages: Sequence[Mapping[str, Any]] | Any,
        max_output_tokens: Any,
    ) -> CompetitionProviderCostReservation:
        """Reserve a conservative maximum before a Provider transport opens."""

        input_token_limit = _message_input_token_upper_bound(messages)
        if input_token_limit > COMPETITION_LIVE_MAX_INPUT_TOKENS_PER_CALL:
            raise CompetitionMultiAgentExecutionError(
                "competition_live_input_token_limit_exceeded"
            )
        output_token_limit = _positive_int(max_output_tokens)
        if (
            output_token_limit is None
            or output_token_limit > COMPETITION_LIVE_MAX_OUTPUT_TOKENS_PER_CALL
        ):
            raise CompetitionMultiAgentExecutionError(
                "competition_live_output_token_limit_exceeded"
            )
        reserved_cost = _cost_micros(
            input_tokens=input_token_limit,
            output_tokens=output_token_limit,
            input_rate=self.pricing.input_cny_micros_per_million_tokens,
            output_rate=self.pricing.output_cny_micros_per_million_tokens,
        )
        if (
            self._actual_cost_cny_micros()
            + self._reserved_upper_bound_cost_cny_micros
            + reserved_cost
            > self.max_cost_cny_micros
        ):
            raise CompetitionMultiAgentExecutionError(
                "competition_multi_agent_cost_reservation_exceeded"
            )
        reservation = CompetitionProviderCostReservation(
            reservation_id=self._next_reservation_id,
            input_token_limit=input_token_limit,
            output_token_limit=output_token_limit,
            reserved_cost_cny_micros=reserved_cost,
        )
        self._next_reservation_id += 1
        self._reservations[reservation.reservation_id] = reservation
        self._reserved_upper_bound_cost_cny_micros += reserved_cost
        return reservation

    def settle_provider_call(
        self,
        reservation: CompetitionProviderCostReservation,
        *,
        usage: Mapping[str, Any] | Any,
    ) -> None:
        """Replace a reservation with a complete, bounded Provider receipt."""

        stored = self._pop_reservation(reservation)
        normalized = _normalize_usage(usage)
        input_tokens = _nonnegative_int(normalized.get("input_tokens"))
        output_tokens = _nonnegative_int(normalized.get("output_tokens"))
        if input_tokens is None or output_tokens is None:
            raise CompetitionMultiAgentExecutionError(
                "competition_multi_agent_usage_missing"
            )
        if input_tokens > stored.input_token_limit or output_tokens > stored.output_token_limit:
            # Retain the observed receipt in the in-memory safe ledger before
            # failing; the executor writes the matching redacted failure trace.
            self._actual_input_tokens += input_tokens
            self._actual_output_tokens += output_tokens
            self._settled_dispatches += 1
            raise CompetitionMultiAgentExecutionError(
                "competition_multi_agent_usage_exceeds_reserved_bound"
            )
        self._actual_input_tokens += input_tokens
        self._actual_output_tokens += output_tokens
        self._settled_dispatches += 1
        if (
            self._actual_cost_cny_micros()
            + self._reserved_upper_bound_cost_cny_micros
            > self.max_cost_cny_micros
        ):
            raise CompetitionMultiAgentExecutionError(
                "competition_multi_agent_cost_reservation_exceeded"
            )

    def mark_provider_call_unsettled(
        self,
        reservation: CompetitionProviderCostReservation,
    ) -> None:
        """Keep the reserved upper bound after a transport with no receipt."""

        if reservation.reservation_id not in self._reservations:
            return

    def remaining_cost_cny_micros(self) -> int:
        return max(
            0,
            self.max_cost_cny_micros
            - self._actual_cost_cny_micros()
            - self._reserved_upper_bound_cost_cny_micros,
        )

    def receipt(self) -> dict[str, Any]:
        """Return safe accounting only; never prompt or response content."""

        unsettled = bool(self._reservations)
        return {
            "pricing_version": self.pricing.pricing_version,
            "input_cny_micros_per_million_tokens": self.pricing.input_cny_micros_per_million_tokens,
            "output_cny_micros_per_million_tokens": self.pricing.output_cny_micros_per_million_tokens,
            "physical_dispatches": self._settled_dispatches + len(self._reservations),
            "settled_dispatches": self._settled_dispatches,
            "unsettled_dispatches": len(self._reservations),
            "input_tokens": self._actual_input_tokens if not unsettled else None,
            "output_tokens": self._actual_output_tokens if not unsettled else None,
            "actual_cost_cny_micros": (
                None if unsettled else self._actual_cost_cny_micros()
            ),
            "reserved_upper_bound_cost_cny_micros": self._reserved_upper_bound_cost_cny_micros,
            "cost_status": "usage_incomplete" if unsettled else "observed",
            "max_cost_cny_micros": self.max_cost_cny_micros,
        }

    def require_sealed_receipt(self) -> dict[str, Any]:
        receipt = self.receipt()
        if receipt["unsettled_dispatches"] or receipt["actual_cost_cny_micros"] is None:
            raise CompetitionMultiAgentExecutionError(
                "competition_live_cost_receipt_required"
            )
        if int(receipt["actual_cost_cny_micros"]) > self.max_cost_cny_micros:
            raise CompetitionMultiAgentExecutionError(
                "competition_multi_agent_cost_reservation_exceeded"
            )
        return receipt

    def _actual_cost_cny_micros(self) -> int:
        return _cost_micros(
            input_tokens=self._actual_input_tokens,
            output_tokens=self._actual_output_tokens,
            input_rate=self.pricing.input_cny_micros_per_million_tokens,
            output_rate=self.pricing.output_cny_micros_per_million_tokens,
        )

    def _pop_reservation(
        self,
        reservation: CompetitionProviderCostReservation,
    ) -> CompetitionProviderCostReservation:
        stored = self._reservations.pop(reservation.reservation_id, None)
        if stored != reservation:
            raise CompetitionMultiAgentExecutionError(
                "competition_multi_agent_cost_reservation_invalid"
            )
        self._reserved_upper_bound_cost_cny_micros -= stored.reserved_cost_cny_micros
        return stored


_ACTIVE_COMPETITION_PROVIDER_COST_GUARD: ContextVar[
    CompetitionProviderCostGuard | None
] = ContextVar("active_competition_provider_cost_guard", default=None)


def activate_competition_provider_cost_guard(
    guard: CompetitionProviderCostGuard,
) -> Token:
    return _ACTIVE_COMPETITION_PROVIDER_COST_GUARD.set(guard)


def reset_competition_provider_cost_guard(token: Token) -> None:
    _ACTIVE_COMPETITION_PROVIDER_COST_GUARD.reset(token)


def get_active_competition_provider_cost_guard() -> CompetitionProviderCostGuard | None:
    return _ACTIVE_COMPETITION_PROVIDER_COST_GUARD.get()


@dataclass(frozen=True, slots=True)
class CompetitionProviderResponse:
    """Provider response projected to safe, priceable telemetry only."""

    content: str
    provider: str
    model: str
    usage: Mapping[str, Any]
    attempt_count: int
    retry_count: int
    fallback_used: bool = False
    finish_reason: str | None = None
    output_bytes: int | None = None


@dataclass(frozen=True, slots=True)
class CompetitionProviderCall:
    """A server-created logical call.  No client controls these fields."""

    phase: Literal["proposal", "critique", "vote", "arbitration"]
    participant_role: str
    participant_call_id: str
    logical_call_id: str
    messages: tuple[dict[str, str], ...]
    allowed_evidence_refs: tuple[str, ...]
    dispatch_scope: ProviderDispatchScope
    repair_of: str | None = None
    invocation_kind: Literal["initial", "repair"] = "initial"
    protocol_action_id: str | None = None
    response_type: type[CompetitionProviderResponse] = CompetitionProviderResponse


class CompetitionProvider(Protocol):
    """Server-side transport seam.  HTTP endpoints never accept this object."""

    provider_name: str
    model_name: str

    def invoke(self, call: CompetitionProviderCall) -> CompetitionProviderResponse: ...


class OpenAICompatibleCompetitionProvider:
    """The only production provider adapter for competition-local live runs."""

    def __init__(self, *, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._validate_settings()
        self.provider_name = "openai_compatible"
        self.model_name = str(
            getattr(self.settings, "openai_compatible_model", "")
            or getattr(self.settings, "llm_model", "")
            or ""
        ).strip()

    def _validate_settings(self) -> None:
        provider = str(getattr(self.settings, "llm_provider", "") or "").strip()
        if provider not in {"openai_compatible", "openai-compatible"}:
            raise CompetitionMultiAgentExecutionError(
                "competition_multi_agent_openai_compatible_required"
            )
        if getattr(self.settings, "llm_enabled", True) is not True:
            raise CompetitionMultiAgentExecutionError(
                "competition_multi_agent_provider_unavailable"
            )
        if _nonnegative_int(getattr(self.settings, "llm_max_attempts", None)) != 1:
            raise CompetitionMultiAgentExecutionError(
                "competition_multi_agent_retries_forbidden"
            )
        task_model_repairs = _nonnegative_int(
            getattr(self.settings, "llm_task_max_model_repairs", None)
        )
        if _nonnegative_int(
            getattr(self.settings, "llm_structured_max_model_repairs", None)
        ) != 0 or task_model_repairs < 0 or task_model_repairs > 6:
            raise CompetitionMultiAgentExecutionError(
                "competition_multi_agent_repairs_forbidden"
            )
        if _nonnegative_int(
            getattr(self.settings, "llm_structured_max_local_repairs", None)
        ) != 1:
            raise CompetitionMultiAgentExecutionError(
                "competition_multi_agent_local_repair_limit_invalid"
            )

    def invoke(self, call: CompetitionProviderCall) -> CompetitionProviderResponse:
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            pass
        else:
            raise CompetitionMultiAgentExecutionError(
                "competition_multi_agent_async_dispatch_unsupported"
            )
        content, trace = asyncio.run(
            _competition_provider_chat_with_trace(
                messages=[dict(message) for message in call.messages],
                settings=self.settings,
                temperature=0.0,
                max_tokens=COMPETITION_MULTI_AGENT_MAX_OUTPUT_TOKENS_PER_CALL,
                response_format="json_object",
                raise_on_error=True,
                thinking_mode="disabled_if_supported",
            )
        )
        return CompetitionProviderResponse(
            content=str(content or ""),
            provider=str(trace.get("provider") or self.provider_name),
            model=str(trace.get("model") or self.model_name),
            usage={
                "usage_complete": trace.get("usage_complete"),
                "input_tokens": trace.get("input_tokens"),
                "output_tokens": trace.get("output_tokens"),
                "total_tokens": trace.get("total_tokens"),
            },
            attempt_count=_nonnegative_int(trace.get("attempt_count")),
            retry_count=_nonnegative_int(trace.get("retry_count")),
            fallback_used=False,
            finish_reason=_safe_finish_reason(trace.get("finish_reason")),
            output_bytes=_safe_nonnegative_optional_int(trace.get("output_bytes")),
        )


async def _competition_provider_chat_with_trace(
    **kwargs: Any,
) -> tuple[str | None, dict[str, Any]]:
    """Return content and its ContextVar trace before the event loop closes."""

    content = await llm_chat(**kwargs)
    return content, get_last_llm_trace()


@dataclass(frozen=True, slots=True)
class CompetitionMultiAgentExecutionResult:
    multi_agent_task_id: int
    state: str
    accepted: bool
    physical_dispatches: int
    provider_cost: dict[str, Any]
    evidence_sha256: str
    trace_sha256: str
    decision: dict[str, Any]


class _ProposalPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    claim_summary: str = Field(min_length=1, max_length=512)
    content: str = Field(min_length=1, max_length=4000)
    evidence_refs: list[str] = Field(min_length=1, max_length=8)
    knowledge_insufficient: bool = False


class _CritiquePayload(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    stance: Literal["support", "oppose", "partial"]
    targeted_assertions: list[str] = Field(min_length=1, max_length=8)
    reason: str = Field(min_length=1, max_length=4000)
    basis_evidence: list[str] = Field(min_length=1, max_length=8)


class _VotePayload(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    position: Literal[
        "approve",
        "warning",
        "revise",
        "remediate",
        "advance",
        "hold_preview",
        "abstain",
    ]
    reason: str = Field(default="", max_length=512)
    confidence: float = Field(ge=0.0, le=1.0)
    evidence_refs: list[str] = Field(default_factory=list, max_length=8)


class _ArbitrationPayload(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    verdict: Literal["accept", "revise", "regenerate", "hold", "unresolved"]
    reason: str = Field(min_length=1, max_length=4000)
    rule_basis: list[str] = Field(default_factory=list, max_length=12)
    can_start_learning: bool = False


_PHASE_CARDINALITY_INSTRUCTIONS: Mapping[str, str] = {
    "proposal": (
        "`evidence_refs` must contain 1 to 8 unique values selected from "
        "`allowed_evidence_refs`. If `allowed_evidence_refs` contains more than "
        "8 values, select only the 1 to 8 values that most directly support this "
        "response; never copy or echo the entire allowed list."
    ),
    "critique": (
        "`targeted_assertions` must contain 1 to 8 unique assertions, and "
        "`basis_evidence` must contain 1 to 8 unique values selected from "
        "`allowed_evidence_refs`. If `allowed_evidence_refs` contains more than "
        "8 values, select only the 1 to 8 values that most directly support this "
        "response; never copy or echo the entire allowed list."
    ),
    "vote": (
        "`evidence_refs` must contain 0 to 8 unique values selected from "
        "`allowed_evidence_refs`; 0 is allowed only for an abstain vote, while "
        "every non-abstain vote must include 1 to 8 supporting references. If "
        "`allowed_evidence_refs` contains more than 8 values, select only the "
        "values that most directly support this response; never copy or echo the "
        "entire allowed list."
    ),
    "arbitration": "`rule_basis` must contain 0 to 12 entries.",
}


def run_competition_multi_agent_decision(
    db: Session,
    *,
    task_id: int,
    runtime_guard: GenerationRuntimeGuard,
    checkpoint_context: Mapping[str, Any],
    provider: CompetitionProvider | None = None,
    pricing: CompetitionProviderPricing | None = None,
    max_cost_cny_micros: int = COMPETITION_MULTI_AGENT_DEFAULT_COST_LIMIT_CNY_MICROS,
) -> CompetitionMultiAgentExecutionResult:
    """Execute the fixed ten-call, server-owned competition decision protocol.

    The stable API is intentionally narrow: callers provide only a leased
    parent task and its server-held decision checkpoint context.  ``provider``
    is an internal dependency-injection seam for tests; normal callers omit it
    and get the OpenAI-compatible adapter.
    """

    normalized_checkpoint_context = dict(checkpoint_context)
    # Stage 4 deliberately invokes this hook *before* the ordinary decision
    # handler writes its checkpoint.  The existing bridge validates a complete
    # context shape, so reserve an explicit server-owned pending placeholder;
    # the sealed decision replaces it below.
    normalized_checkpoint_context.setdefault("decision", {"status": "pending"})
    parent = db.get(GenerationTask, task_id)
    if parent is None:
        raise CompetitionMultiAgentExecutionError("competition_multi_agent_task_missing")
    if runtime_guard is None or int(runtime_guard.task_id) != int(task_id):
        raise CompetitionMultiAgentExecutionError("competition_multi_agent_runtime_guard_invalid")
    try:
        assert_runtime_guard(db, guard=runtime_guard)
    except Exception as exc:
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_runtime_guard_invalid"
        ) from exc
    if str(parent.status or "").lower() != "running":
        raise CompetitionMultiAgentExecutionError("competition_multi_agent_parent_not_running")
    if str(parent.current_stage or "") != "decision":
        raise CompetitionMultiAgentExecutionError("competition_multi_agent_decision_stage_required")
    if get_active_generation_budget() is None:
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_budget_context_required"
        )
    if _positive_int(max_cost_cny_micros) is None:
        raise CompetitionMultiAgentExecutionError("competition_multi_agent_cost_limit_invalid")

    multi_task: MultiAgentTask | None = None
    call_records: list[dict[str, Any]] = []
    evidence_receipts: list[dict[str, Any]] = []
    active_pricing: CompetitionProviderPricing | None = None
    active_provider: CompetitionProvider | None = None
    try:
        multi_task = _create_or_reject_replay(
            db,
            parent=parent,
            runtime_guard=runtime_guard,
        )
        multi_agent_service.start_collaboration(
            db,
            multi_task.id,
            runtime_guard=runtime_guard,
        )
        multi_agent_service.begin_runtime_execution(
            db,
            task_id=multi_task.id,
            runtime_guard=runtime_guard,
            checkpoint_context=normalized_checkpoint_context,
        )
        _assert_competition_demo_parent(parent)
        # Validate live transport only after the durable task/runtime bridge
        # exists.  Configuration failure is then preserved as a FAILED demo
        # trace instead of silently disappearing before a protocol record.
        active_pricing = pricing or CompetitionProviderPricing.from_settings(
            get_settings()
        )
        _validate_pricing(active_pricing)
        _assert_protocol_cost_reservation(
            pricing=active_pricing,
            max_cost_cny_micros=max_cost_cny_micros,
        )
        active_provider = provider or OpenAICompatibleCompetitionProvider()
        _assert_predecision_generation_truth(db, parent=parent)
        evidence_receipts = _resolve_verified_canonical_evidence(
            db,
            checkpoint_context=normalized_checkpoint_context,
        )
        allowed_evidence_refs = tuple(
            receipt["evidence_ref"] for receipt in evidence_receipts
        )
        _assert_available_provider_budget(parent)
        _assert_predecision_quality_gate(
            checkpoint_context=normalized_checkpoint_context,
        )
        if active_provider is None or active_pricing is None:
            raise CompetitionMultiAgentExecutionError(
                "competition_multi_agent_provider_unavailable"
            )

        truth = TruthQuad(
            execution_mode="real_provider",
            provider_role="generation",
            data_scope="demo",
            formal_gate_refs=[],
        )
        evidence_sha256 = canonical_sha256(
            {
                "contract_version": COMPETITION_MULTI_AGENT_CONTRACT_VERSION,
                "evidence": evidence_receipts,
            }
        )
        initial_provider_count = int(parent.provider_request_count or 0)
        protocol_context = _build_protocol_context(
            parent=parent,
            checkpoint_context=normalized_checkpoint_context,
            evidence_receipts=evidence_receipts,
        )

        proposals = _run_proposals(
            db,
            task=multi_task,
            runtime_guard=runtime_guard,
            provider=active_provider,
            truth=truth,
            protocol_context=protocol_context,
            allowed_evidence_refs=allowed_evidence_refs,
            call_records=call_records,
        )
        multi_agent_service.advance_stage(
            db,
            multi_task.id,
            runtime_guard=runtime_guard,
        )
        critiques = _run_critiques(
            db,
            task=multi_task,
            runtime_guard=runtime_guard,
            provider=active_provider,
            truth=truth,
            proposals=proposals,
            protocol_context=protocol_context,
            allowed_evidence_refs=allowed_evidence_refs,
            call_records=call_records,
        )
        multi_agent_service.advance_stage(
            db,
            multi_task.id,
            runtime_guard=runtime_guard,
        )
        votes = _run_votes(
            db,
            task=multi_task,
            runtime_guard=runtime_guard,
            provider=active_provider,
            truth=truth,
            proposals=proposals,
            critiques=critiques,
            protocol_context=protocol_context,
            allowed_evidence_refs=allowed_evidence_refs,
            call_records=call_records,
        )
        multi_agent_service.advance_stage(
            db,
            multi_task.id,
            runtime_guard=runtime_guard,
        )
        arbitration = _run_arbitration(
            db,
            task=multi_task,
            runtime_guard=runtime_guard,
            provider=active_provider,
            truth=truth,
            proposals=proposals,
            critiques=critiques,
            votes=votes,
            protocol_context=protocol_context,
            allowed_evidence_refs=allowed_evidence_refs,
            call_records=call_records,
        )
        _assert_exact_dispatch_delta(
            parent=parent,
            initial_provider_count=initial_provider_count,
            call_records=call_records,
        )
        provider_cost = _calculate_provider_cost(call_records, pricing=active_pricing)
        if int(provider_cost["actual_cost_cny_micros"]) > int(max_cost_cny_micros):
            raise CompetitionMultiAgentExecutionError(
                "competition_multi_agent_cost_budget_exceeded"
            )
        accepted = (
            multi_task.state == "FINALIZED"
            and arbitration.verdict == "accept"
            and arbitration.can_start_learning is True
        )
        trace = _safe_trace(
            multi_task=multi_task,
            evidence_receipts=evidence_receipts,
            call_records=call_records,
            provider_cost=provider_cost,
            accepted=accepted,
            arbitration_id=arbitration.arbitration_id,
        )
        trace_sha256 = canonical_sha256(trace)
        decision = _decision_payload(
            multi_agent_task=multi_task,
            arbitration=arbitration,
            evidence_sha256=evidence_sha256,
            trace_sha256=trace_sha256,
            provider_cost=provider_cost,
            accepted=accepted,
        )
        _persist_decision_log(
            db,
            parent=parent,
            decision=decision,
            trace=trace,
            success=accepted,
            error_code=(None if accepted else "competition_multi_agent_unresolved"),
        )
        multi_agent_service.checkpoint_runtime_collaboration(
            db,
            task=multi_task,
            runtime_guard=runtime_guard,
            checkpoint_context={**normalized_checkpoint_context, "decision": decision},
            evidence_trace={
                "contract_version": COMPETITION_MULTI_AGENT_CONTRACT_VERSION,
                "trace_sha256": trace_sha256,
                "evidence_sha256": evidence_sha256,
            },
        )
        db.commit()
        return CompetitionMultiAgentExecutionResult(
            multi_agent_task_id=multi_task.id,
            state=multi_task.state,
            accepted=accepted,
            physical_dispatches=len(call_records),
            provider_cost=provider_cost,
            evidence_sha256=evidence_sha256,
            trace_sha256=trace_sha256,
            decision=decision,
        )
    except CompetitionMultiAgentExecutionError as exc:
        _persist_failure_evidence(
            db,
            parent=parent,
            multi_task=multi_task,
            runtime_guard=runtime_guard,
            checkpoint_context=normalized_checkpoint_context,
            call_records=call_records,
            evidence_receipts=evidence_receipts,
            provider_cost=_observed_provider_cost(
                call_records,
                pricing=active_pricing,
            ),
            reason=str(exc),
        )
        raise
    except Exception as exc:
        _persist_failure_evidence(
            db,
            parent=parent,
            multi_task=multi_task,
            runtime_guard=runtime_guard,
            checkpoint_context=normalized_checkpoint_context,
            call_records=call_records,
            evidence_receipts=evidence_receipts,
            provider_cost=_observed_provider_cost(
                call_records,
                pricing=active_pricing,
            ),
            reason="competition_multi_agent_internal_error",
        )
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_internal_error"
        ) from exc


def run_competition_generation_task(
    db: Session,
    *,
    task_id: int,
    runtime_guard: GenerationRuntimeGuard,
    provider: CompetitionProvider | None = None,
    pricing: CompetitionProviderPricing | None = None,
    max_cost_cny_micros: int = COMPETITION_MULTI_AGENT_DEFAULT_COST_LIMIT_CNY_MICROS,
) -> GenerationTask:
    """Stable server-only gateway used by the competition demo runner.

    It does not expose a route and does not accept a truth tuple.  The generic
    generator receives a decision hook only after the caller has acquired the
    Stage 4 lease; normal/demo paths retain their existing behavior.
    """

    from app.agents.mock_orchestrator import run_generation_task

    def decision_hook(
        session: Session,
        *,
        task: GenerationTask,
        checkpoint_context: Mapping[str, Any],
        guard: GenerationRuntimeGuard,
    ) -> dict[str, Any]:
        result = run_competition_multi_agent_decision(
            session,
            task_id=task.id,
            runtime_guard=guard,
            checkpoint_context=checkpoint_context,
            provider=provider,
            pricing=pricing,
            max_cost_cny_micros=max_cost_cny_micros,
        )
        if not result.accepted:
            raise CompetitionMultiAgentExecutionError(
                "competition_multi_agent_unresolved"
            )
        return result.decision

    return run_generation_task(
        db,
        task_id=task_id,
        runtime_guard=runtime_guard,
        strict_formal_execution=False,
        competition_decision_hook=decision_hook,
    )


def load_competition_multi_agent_evidence(
    db: Session,
    *,
    task_id: int,
) -> dict[str, Any]:
    """Return the runner-safe, persisted decision receipt for one task.

    The returned call and citation entries contain only server-derived IDs,
    hashes, usage telemetry, and canonical receipts.  They intentionally omit
    Provider prompts and raw completions.  Missing or altered evidence is a
    hard error, so a runner cannot substitute a self-reported success object.
    """

    log = db.scalar(
        select(AgentLog)
        .where(
            AgentLog.task_id == task_id,
            AgentLog.agent_key == "decision",
        )
        .order_by(AgentLog.id.desc())
    )
    if log is None or not isinstance(log.output_data, Mapping):
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_evidence_missing"
        )
    trace = log.output_data.get("competition_multi_agent")
    decision = log.output_data.get("competition_multi_agent_decision")
    if not isinstance(trace, Mapping) or not isinstance(decision, Mapping):
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_evidence_missing"
        )
    if trace.get("contract_version") != COMPETITION_MULTI_AGENT_CONTRACT_VERSION:
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_evidence_invalid"
        )
    trace_sha256 = str(decision.get("trace_sha256") or "").strip().lower()
    evidence_sha256 = str(decision.get("evidence_sha256") or "").strip().lower()
    if (
        len(trace_sha256) != 64
        or len(evidence_sha256) != 64
        or canonical_sha256(dict(trace)) != trace_sha256
        or str(trace.get("evidence_sha256") or "").strip().lower()
        != evidence_sha256
    ):
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_evidence_invalid"
        )
    calls = trace.get("calls")
    citations = trace.get("evidence")
    provider_cost = trace.get("provider_cost")
    if (
        not isinstance(calls, Sequence)
        or isinstance(calls, (str, bytes, bytearray))
        or not isinstance(citations, Sequence)
        or isinstance(citations, (str, bytes, bytearray))
        or not isinstance(provider_cost, Mapping)
        or any(not isinstance(item, Mapping) for item in calls)
        or any(not isinstance(item, Mapping) for item in citations)
    ):
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_evidence_invalid"
        )
    normalized_calls = [dict(item) for item in calls]
    normalized_citations = [dict(item) for item in citations]
    physical_dispatches = _nonnegative_int(trace.get("physical_dispatches"))
    logical_actions = _nonnegative_int(trace.get("logical_actions"))
    repair_dispatches = _nonnegative_int(trace.get("repair_dispatches"))
    if (
        physical_dispatches < 0
        or physical_dispatches != len(normalized_calls)
        or logical_actions != COMPETITION_MULTI_AGENT_REQUIRED_CALLS
        or repair_dispatches < 0
        or physical_dispatches != logical_actions + repair_dispatches
        or canonical_sha256(
            {
                "contract_version": COMPETITION_MULTI_AGENT_CONTRACT_VERSION,
                "evidence": normalized_citations,
            }
        )
        != evidence_sha256
    ):
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_evidence_invalid"
        )
    return {
        "contract_version": COMPETITION_MULTI_AGENT_CONTRACT_VERSION,
        "multi_agent_task_id": decision.get("multi_agent_task_id"),
        "state": decision.get("state"),
        "accepted": decision.get("accepted") is True,
        "logical_actions": logical_actions,
        "repair_dispatches": repair_dispatches,
        "physical_dispatches": physical_dispatches,
        "calls": normalized_calls,
        "provider_cost": dict(provider_cost),
        "trace_sha256": trace_sha256,
        "evidence_sha256": evidence_sha256,
        "citations": normalized_citations,
        "decision": dict(decision),
    }


def _create_or_reject_replay(
    db: Session,
    *,
    parent: GenerationTask,
    runtime_guard: GenerationRuntimeGuard,
) -> MultiAgentTask:
    idempotency_key = f"competition-real-provider-t{parent.id}"
    existing = db.scalar(
        select(MultiAgentTask).where(
            MultiAgentTask.generation_task_id == parent.id,
            MultiAgentTask.idempotency_key == idempotency_key,
        )
    )
    if existing is not None:
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_replay_forbidden"
        )
    return multi_agent_service.create_multi_agent_task(
        db,
        generation_task_id=parent.id,
        data_scope="demo",
        execution_mode="real_provider",
        provider_role="generation",
        idempotency_key=idempotency_key,
        budget_limit=COMPETITION_MULTI_AGENT_BUDGET_LIMIT,
        runtime_guard=runtime_guard,
    )


def _assert_predecision_generation_truth(db: Session, *, parent: GenerationTask) -> None:
    summary = generation_source_for_task(db, parent, output_complete=True)
    breakdown = summary.get("source_breakdown")
    if not isinstance(breakdown, Mapping):
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_generation_truth_missing"
        )
    task_repair_count = _nonnegative_int(parent.model_repair_count)
    task_repair_limit = _nonnegative_int(parent.model_repair_limit)
    summary_repair_count = _nonnegative_int(summary.get("repair_count"))
    if (
        task_repair_limit < 0
        or task_repair_limit > _PRE_DECISION_MAX_MODEL_REPAIRS
        or task_repair_count < 0
        or task_repair_count > task_repair_limit
        or summary_repair_count != task_repair_count
    ):
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_generation_truth_invalid"
        )
    raw_repair_counts: dict[str, int] = {}
    predecision_logs = list(
        db.scalars(
            select(AgentLog).where(
                AgentLog.task_id == parent.id,
                AgentLog.status == "success",
            )
        )
    )
    for stage in _PRE_DECISION_REQUIRED_STAGES:
        stage_logs = [
            log
            for log in predecision_logs
            if canonical_stage_code(log.agent_key) == stage
        ]
        if len(stage_logs) != 1:
            raise CompetitionMultiAgentExecutionError(
                "competition_multi_agent_generation_truth_invalid"
            )
        output_data = stage_logs[0].output_data
        agent_meta = (
            output_data.get("_agent_meta") if isinstance(output_data, Mapping) else None
        )
        raw_repair_count = (
            agent_meta.get("repair_count") if isinstance(agent_meta, Mapping) else None
        )
        if (
            isinstance(raw_repair_count, bool)
            or not isinstance(raw_repair_count, int)
            or raw_repair_count < 0
        ):
            raise CompetitionMultiAgentExecutionError(
                "competition_multi_agent_generation_truth_invalid"
            )
        raw_repair_counts[stage] = raw_repair_count
    stage_repair_total = 0
    for stage in _PRE_DECISION_REQUIRED_STAGES:
        record = breakdown.get(stage)
        if not isinstance(record, Mapping):
            raise CompetitionMultiAgentExecutionError(
                "competition_multi_agent_generation_truth_missing"
            )
        stage_repair_count = _nonnegative_int(record.get("repair_count"))
        if (
            record.get("source") != "llm"
            or record.get("execution_mode") != "live"
            or record.get("fallback_used") is not False
            or record.get("output_complete") is not True
            or record.get("synthetic_trace") is True
            or _nonnegative_int(record.get("final_attempt_count")) < 1
            or _nonnegative_int(record.get("retry_count")) != 0
            or stage_repair_count < 0
            or stage_repair_count != raw_repair_counts[stage]
            or not str(record.get("provider") or "").strip()
            or not str(record.get("model") or "").strip()
        ):
            raise CompetitionMultiAgentExecutionError(
                "competition_multi_agent_generation_truth_invalid"
            )
        stage_repair_total += stage_repair_count
    if stage_repair_total != task_repair_count:
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_generation_truth_invalid"
        )


def _assert_competition_demo_parent(parent: GenerationTask) -> None:
    """Keep the competition-local path unable to promote a formal course."""

    metadata = metadata_from_task(parent)
    if metadata.get("course_variant") != PREVIEW_VARIANT:
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_demo_scope_required"
        )


def _assert_predecision_quality_gate(
    *,
    checkpoint_context: Mapping[str, Any],
) -> None:
    """Do not let a new arbitration override an already-rejected review.

    The preceding generator owns assessment and quality auditing.  This hook
    only adds independent decision evidence, so its accept path is eligible
    only after that established review has explicitly opened learning.
    """

    review = checkpoint_context.get("review")
    if not isinstance(review, Mapping):
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_quality_gate_missing"
        )
    quality_status = str(review.get("quality_status") or "").strip().lower()
    if (
        review.get("can_start_learning") is not True
        or quality_status not in {"passed", "approved"}
    ):
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_quality_gate_rejected"
        )


def _resolve_verified_canonical_evidence(
    db: Session,
    *,
    checkpoint_context: Mapping[str, Any],
) -> list[dict[str, Any]]:
    retrieval = checkpoint_context.get("retrieval")
    if not isinstance(retrieval, Mapping):
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_retrieval_missing"
        )
    if retrieval.get("knowledge_insufficient") is True:
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_knowledge_insufficient"
        )
    if retrieval.get("fallback_used") is True:
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_retrieval_fallback"
        )
    knowledge_base_id = str(retrieval.get("knowledge_base_id") or "").strip()
    raw_chunks = retrieval.get("retrieved_chunks")
    if not knowledge_base_id or not isinstance(raw_chunks, Sequence) or isinstance(
        raw_chunks, (str, bytes, bytearray)
    ):
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_canonical_evidence_missing"
        )
    receipts: list[dict[str, Any]] = []
    identities: set[tuple[str, str]] = set()
    for raw_chunk in raw_chunks:
        if not isinstance(raw_chunk, Mapping):
            continue
        chunk_id = str(raw_chunk.get("chunk_id") or "").strip()
        chunk_version = str(raw_chunk.get("chunk_version") or "").strip().lower()
        if not chunk_id or len(chunk_version) != 64:
            continue
        identity = (chunk_id, chunk_version)
        if identity in identities:
            continue
        identities.add(identity)
        row = db.scalar(
            select(CanonicalChunk).where(
                CanonicalChunk.knowledge_base_id == knowledge_base_id,
                CanonicalChunk.data_scope == "demo",
                CanonicalChunk.chunk_id == chunk_id,
                CanonicalChunk.chunk_version == chunk_version,
                CanonicalChunk.verification_status == "verified",
            )
        )
        if row is None:
            raise CompetitionMultiAgentExecutionError(
                "competition_multi_agent_canonical_evidence_invalid"
            )
        declared_content_hash = str(raw_chunk.get("content_sha256") or "").strip().lower()
        if declared_content_hash and declared_content_hash != row.content_sha256:
            raise CompetitionMultiAgentExecutionError(
                "competition_multi_agent_canonical_evidence_invalid"
            )
        receipts.append(
            {
                "evidence_ref": f"canonical_chunk:{row.id}",
                "canonical_chunk_id": row.id,
                "knowledge_base_id": row.knowledge_base_id,
                "knowledge_base_version": row.knowledge_base_version,
                "chunk_id": row.chunk_id,
                "chunk_version": row.chunk_version,
                "content_sha256": row.content_sha256,
            }
        )
    if not receipts:
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_canonical_evidence_missing"
        )
    return receipts


def _assert_available_provider_budget(parent: GenerationTask) -> None:
    limit = _positive_int(parent.provider_request_limit)
    used = _nonnegative_int(parent.provider_request_count)
    if limit is None or used < 0 or limit - used < COMPETITION_MULTI_AGENT_REQUIRED_CALLS:
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_provider_budget_insufficient"
        )


def _build_protocol_context(
    *,
    parent: GenerationTask,
    checkpoint_context: Mapping[str, Any],
    evidence_receipts: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    goal = checkpoint_context.get("target_recognition")
    return {
        "task_id": parent.id,
        "goal": _safe_mapping_summary(goal),
        "diagnosis": _safe_mapping_summary(checkpoint_context.get("diagnosis")),
        "planning": _safe_mapping_summary(checkpoint_context.get("planning")),
        "generation": _safe_mapping_summary(
            checkpoint_context.get("course_generation")
        ),
        "assessment": _safe_mapping_summary(checkpoint_context.get("practice_test")),
        "review": _safe_mapping_summary(checkpoint_context.get("review")),
        "evidence": [
            {
                "evidence_ref": receipt["evidence_ref"],
                "chunk_id": receipt["chunk_id"],
                "chunk_version": receipt["chunk_version"],
                "content_sha256": receipt["content_sha256"],
            }
            for receipt in evidence_receipts
        ],
    }


def _run_proposals(
    db: Session,
    *,
    task: MultiAgentTask,
    runtime_guard: GenerationRuntimeGuard,
    provider: CompetitionProvider,
    truth: TruthQuad,
    protocol_context: Mapping[str, Any],
    allowed_evidence_refs: tuple[str, ...],
    call_records: list[dict[str, Any]],
) -> list[Any]:
    rows: list[Any] = []
    for role in _PARTICIPANT_ROLES:
        call = _provider_call(
            task=task,
            phase="proposal",
            participant_role=role,
            allowed_evidence_refs=allowed_evidence_refs,
            payload={"role": role, "context": protocol_context},
        )
        response = _invoke_provider(provider, call=call, call_records=call_records)
        payload, accepted_call = _parse_payload_with_one_provider_repair(
            provider=provider,
            call=call,
            response=response,
            model=_ProposalPayload,
            call_records=call_records,
        )
        if payload.knowledge_insufficient:
            raise CompetitionMultiAgentExecutionError(
                "competition_multi_agent_knowledge_insufficient"
            )
        evidence_refs = _validate_evidence_refs(
            payload.evidence_refs,
            allowed=allowed_evidence_refs,
        )
        row = multi_agent_service.submit_proposal(
            db,
            task.id,
            Proposal(
                proposal_id=_stable_id(task.id, role, "proposal"),
                round=1,
                role=role,
                participant_call_id=accepted_call.participant_call_id,
                claim_summary=payload.claim_summary,
                content=payload.content,
                evidence_refs=evidence_refs,
                knowledge_insufficient=False,
                content_hash=hashlib.sha256(
                    payload.content.encode("utf-8")
                ).hexdigest(),
                submitted_at=_utc_now(),
                truth=truth,
            ),
            runtime_guard=runtime_guard,
        )
        rows.append(row)
    return rows


def _run_critiques(
    db: Session,
    *,
    task: MultiAgentTask,
    runtime_guard: GenerationRuntimeGuard,
    provider: CompetitionProvider,
    truth: TruthQuad,
    proposals: Sequence[Any],
    protocol_context: Mapping[str, Any],
    allowed_evidence_refs: tuple[str, ...],
    call_records: list[dict[str, Any]],
) -> list[Any]:
    rows: list[Any] = []
    for index, target in enumerate(proposals):
        critic_role = _PARTICIPANT_ROLES[(index + 1) % len(_PARTICIPANT_ROLES)]
        call = _provider_call(
            task=task,
            phase="critique",
            participant_role=critic_role,
            allowed_evidence_refs=allowed_evidence_refs,
            payload={
                "role": critic_role,
                "target_proposal": _proposal_summary(target),
                "context": protocol_context,
            },
        )
        response = _invoke_provider(provider, call=call, call_records=call_records)
        payload, accepted_call = _parse_payload_with_one_provider_repair(
            provider=provider,
            call=call,
            response=response,
            model=_CritiquePayload,
            call_records=call_records,
        )
        evidence_refs = _validate_evidence_refs(
            payload.basis_evidence,
            allowed=allowed_evidence_refs,
        )
        row = multi_agent_service.submit_critique(
            db,
            task.id,
            Critique(
                critique_id=_stable_id(task.id, critic_role, f"critique-{index + 1}"),
                round=1,
                target_proposal_id=target.proposal_id,
                critic_role=critic_role,
                participant_call_id=accepted_call.participant_call_id,
                stance=payload.stance,
                targeted_assertions=payload.targeted_assertions,
                reason=payload.reason,
                basis_evidence=evidence_refs,
                content_hash=hashlib.sha256(
                    canonical_sha256(payload.model_dump()).encode("utf-8")
                ).hexdigest(),
                created_at=_utc_now(),
                truth=truth,
            ),
            runtime_guard=runtime_guard,
        )
        rows.append(row)
    return rows


def _run_votes(
    db: Session,
    *,
    task: MultiAgentTask,
    runtime_guard: GenerationRuntimeGuard,
    provider: CompetitionProvider,
    truth: TruthQuad,
    proposals: Sequence[Any],
    critiques: Sequence[Any],
    protocol_context: Mapping[str, Any],
    allowed_evidence_refs: tuple[str, ...],
    call_records: list[dict[str, Any]],
) -> list[Any]:
    rows: list[Any] = []
    for role in _PARTICIPANT_ROLES:
        call = _provider_call(
            task=task,
            phase="vote",
            participant_role=role,
            allowed_evidence_refs=allowed_evidence_refs,
            payload={
                "role": role,
                "proposals": [_proposal_summary(row) for row in proposals],
                "critiques": [_critique_summary(row) for row in critiques],
                "context": protocol_context,
            },
        )
        response = _invoke_provider(provider, call=call, call_records=call_records)
        payload, accepted_call = _parse_payload_with_one_provider_repair(
            provider=provider,
            call=call,
            response=response,
            model=_VotePayload,
            call_records=call_records,
        )
        evidence_refs = _validate_evidence_refs(
            payload.evidence_refs,
            allowed=allowed_evidence_refs,
            allow_empty=payload.position == "abstain",
        )
        if payload.position != "abstain" and not payload.reason.strip():
            raise CompetitionMultiAgentExecutionError(
                "competition_multi_agent_schema_invalid"
            )
        row = multi_agent_service.submit_vote(
            db,
            task.id,
            Vote(
                vote_id=_stable_id(task.id, role, "vote"),
                round=1,
                voter_role=role,
                participant_call_id=accepted_call.participant_call_id,
                position=payload.position,
                reason=payload.reason,
                confidence=payload.confidence,
                evidence_refs=evidence_refs,
                created_at=_utc_now(),
                truth=truth,
            ),
            runtime_guard=runtime_guard,
        )
        rows.append(row)
    return rows


def _run_arbitration(
    db: Session,
    *,
    task: MultiAgentTask,
    runtime_guard: GenerationRuntimeGuard,
    provider: CompetitionProvider,
    truth: TruthQuad,
    proposals: Sequence[Any],
    critiques: Sequence[Any],
    votes: Sequence[Any],
    protocol_context: Mapping[str, Any],
    allowed_evidence_refs: tuple[str, ...],
    call_records: list[dict[str, Any]],
):
    call = _provider_call(
        task=task,
        phase="arbitration",
        participant_role="arbitrator",
        allowed_evidence_refs=allowed_evidence_refs,
        payload={
            "proposals": [_proposal_summary(row) for row in proposals],
            "critiques": [_critique_summary(row) for row in critiques],
            "votes": [_vote_summary(row) for row in votes],
            "context": protocol_context,
        },
    )
    response = _invoke_provider(provider, call=call, call_records=call_records)
    payload, accepted_call = _parse_payload_with_one_provider_repair(
        provider=provider,
        call=call,
        response=response,
        model=_ArbitrationPayload,
        call_records=call_records,
    )
    arbitration = Arbitration(
        arbitration_id=_stable_id(task.id, "arbitrator", "arbitration"),
        round=1,
        consumed_proposal_ids=[row.proposal_id for row in proposals],
        consumed_critique_ids=[row.critique_id for row in critiques],
        consumed_vote_ids=[row.vote_id for row in votes],
        input_complete=True,
        verdict=payload.verdict,
        reason=payload.reason,
        rule_basis=[
            *payload.rule_basis,
            f"competition_arbitrator_call:{accepted_call.participant_call_id}",
        ],
        can_start_learning=payload.can_start_learning,
        created_at=_utc_now(),
        truth=truth,
    )
    return multi_agent_service.arbitrate(
        db,
        task.id,
        arbitration,
        runtime_guard=runtime_guard,
    )


def _provider_call(
    *,
    task: MultiAgentTask,
    phase: Literal["proposal", "critique", "vote", "arbitration"],
    participant_role: str,
    allowed_evidence_refs: tuple[str, ...],
    payload: Mapping[str, Any],
) -> CompetitionProviderCall:
    participant_call_id = _stable_call_id(task.id, phase, participant_role)
    logical_call_id = f"competition:t{task.generation_task_id}:{phase}:{participant_role}:r1"
    dispatch_scope = _dispatch_scope(
        phase=phase,
        participant_role=participant_role,
        logical_call_id=logical_call_id,
    )
    response_contract = _response_contract(phase)
    messages = (
        {
            "role": "system",
            "content": (
                "You are a competition-local multi-agent participant. Return only "
                "a single JSON object that exactly matches the requested JSON Schema. "
                "Use only schema-declared keys, preserve the declared JSON types, "
                "and obey every required, enum, length, and item-count constraint. "
                "Do not use citations outside allowed_evidence_refs."
            ),
        },
        {
            "role": "user",
            "content": json.dumps(
                {
                    "contract_version": COMPETITION_MULTI_AGENT_CONTRACT_VERSION,
                    "phase": phase,
                    "participant_role": participant_role,
                    "participant_capability": _PARTICIPANT_CAPABILITIES[
                        participant_role
                    ],
                    "participant_call_id": participant_call_id,
                    "allowed_evidence_refs": list(allowed_evidence_refs),
                    "cardinality_instruction": _PHASE_CARDINALITY_INSTRUCTIONS[
                        phase
                    ],
                    "response_schema": response_contract,
                    "input": payload,
                },
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ),
        },
    )
    return CompetitionProviderCall(
        phase=phase,
        participant_role=participant_role,
        participant_call_id=participant_call_id,
        logical_call_id=logical_call_id,
        messages=messages,
        allowed_evidence_refs=allowed_evidence_refs,
        dispatch_scope=dispatch_scope,
        protocol_action_id=logical_call_id,
    )


@contextmanager
def _provider_dispatch_scope(scope: ProviderDispatchScope):
    token = activate_provider_dispatch_scope(scope)
    try:
        yield
    finally:
        reset_provider_dispatch_scope(token)


def _invoke_provider(
    provider: CompetitionProvider,
    *,
    call: CompetitionProviderCall,
    call_records: list[dict[str, Any]],
) -> CompetitionProviderResponse:
    cost_guard = get_active_competition_provider_cost_guard()
    reservation: CompetitionProviderCostReservation | None = None
    if cost_guard is not None:
        reservation = cost_guard.reserve_provider_call(
            messages=call.messages,
            max_output_tokens=COMPETITION_MULTI_AGENT_MAX_OUTPUT_TOKENS_PER_CALL,
        )
    try:
        with _provider_dispatch_scope(call.dispatch_scope):
            response = provider.invoke(call)
    except CompetitionMultiAgentExecutionError:
        if reservation is not None and cost_guard is not None:
            cost_guard.mark_provider_call_unsettled(reservation)
        raise
    except Exception as exc:
        if reservation is not None and cost_guard is not None:
            cost_guard.mark_provider_call_unsettled(reservation)
        call_records.append(
            _failed_dispatch_record(
                call,
                outcome="transport_error",
                failure_code="competition_multi_agent_provider_failed",
            )
        )
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_provider_failed"
        ) from exc
    if not isinstance(response, CompetitionProviderResponse):
        if reservation is not None and cost_guard is not None:
            cost_guard.mark_provider_call_unsettled(reservation)
        call_records.append(
            _failed_dispatch_record(
                call,
                outcome="invalid_response",
                failure_code="competition_multi_agent_provider_response_invalid",
            )
        )
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_provider_response_invalid"
        )
    record = _provider_response_record(call, response)
    call_records.append(record)
    usage = _normalize_usage(response.usage)
    record["usage"] = usage
    if reservation is not None and cost_guard is not None:
        cost_guard.settle_provider_call(reservation, usage=usage)
    if response.fallback_used:
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_provider_fallback"
        )
    if not response.content.strip():
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_provider_empty"
        )
    if _nonnegative_int(response.attempt_count) != 1 or _nonnegative_int(
        response.retry_count
    ) != 0:
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_provider_retry_forbidden"
        )
    provider_name = str(response.provider or "").strip()
    model_name = str(response.model or "").strip()
    if not provider_name or not model_name:
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_provider_identity_missing"
        )
    if call_records and (
        any(
            str(existing.get("provider") or "").strip()
            not in {"", provider_name}
            for existing in call_records[:-1]
        )
        or any(
            str(existing.get("model") or "").strip() not in {"", model_name}
            for existing in call_records[:-1]
        )
    ):
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_provider_identity_inconsistent"
        )
    return response


def _provider_response_record(
    call: CompetitionProviderCall,
    response: CompetitionProviderResponse,
) -> dict[str, Any]:
    return {
        **_dispatch_record_base(call),
        "outcome": "response_received",
        "failure_code": None,
        "provider": str(response.provider or "").strip(),
        "model": str(response.model or "").strip(),
        "response_sha256": hashlib.sha256(
            str(response.content or "").encode("utf-8")
        ).hexdigest(),
        "response_bytes": (
            response.output_bytes
            if _safe_nonnegative_optional_int(response.output_bytes) is not None
            else len(str(response.content or "").encode("utf-8"))
        ),
        "finish_reason": _safe_finish_reason(response.finish_reason),
        "usage": _safe_usage_snapshot(response.usage),
        "attempt_count": _nonnegative_int(response.attempt_count),
        "retry_count": _nonnegative_int(response.retry_count),
        "fallback_used": bool(response.fallback_used),
        "local_repair_count": 0,
    }


def _failed_dispatch_record(
    call: CompetitionProviderCall,
    *,
    outcome: str,
    failure_code: str,
) -> dict[str, Any]:
    return {
        **_dispatch_record_base(call),
        "outcome": outcome,
        "failure_code": failure_code,
        "provider": "",
        "model": "",
        "response_sha256": "",
        "usage": {
            "usage_complete": False,
            "input_tokens": None,
            "output_tokens": None,
            "total_tokens": None,
        },
        "attempt_count": None,
        "retry_count": None,
        "fallback_used": False,
    }


def _dispatch_record_base(call: CompetitionProviderCall) -> dict[str, Any]:
    return {
        "participant_call_id": call.participant_call_id,
        "logical_call_id": call.logical_call_id,
        "protocol_action_id": call.protocol_action_id or call.logical_call_id,
        "invocation_kind": call.invocation_kind,
        "logical_call_kind": call.dispatch_scope.logical_call_kind,
        "repair_of": call.repair_of,
        "phase": call.phase,
        "participant_role": call.participant_role,
        "prompt_sha256": hashlib.sha256(
            json.dumps(
                list(call.messages),
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
        ).hexdigest(),
    }


def _parse_payload(
    content: str,
    model: type[BaseModel],
    *,
    record: dict[str, Any] | None = None,
) -> Any:
    local_repair_count = 0
    parsed: Any = None
    try:
        parsed = json.loads(content.strip())
    except (ValueError, TypeError, json.JSONDecodeError):
        parsed = safe_json_loads(content)
        if parsed is not None:
            local_repair_count = 1
    if record is not None:
        record["local_repair_count"] = local_repair_count
    if parsed is None:
        if record is not None:
            record["schema_validation"] = _safe_schema_validation_metadata(
                parsed=None,
                validation_error=None,
                syntax_invalid=True,
                model=model,
            )
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_schema_invalid"
        )
    try:
        validated = model.model_validate(parsed)
    except ValidationError as exc:
        if record is not None:
            record["schema_validation"] = _safe_schema_validation_metadata(
                parsed=parsed,
                validation_error=exc,
                syntax_invalid=False,
                model=model,
            )
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_schema_invalid"
        ) from exc
    except (ValueError, TypeError, json.JSONDecodeError) as exc:
        if record is not None:
            record["schema_validation"] = _safe_schema_validation_metadata(
                parsed=parsed,
                validation_error=None,
                syntax_invalid=False,
                model=model,
            )
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_schema_invalid"
        ) from exc
    if record is not None:
        record["schema_validation"] = {
            "contract_version": COMPETITION_MULTI_AGENT_SCHEMA_VALIDATION_CONTRACT_VERSION,
            "validation_status": "passed",
            "failure_classification": None,
            "validation_error_count": 0,
            "validation_error_types": {},
            "validation_field_paths": [],
            "parsed_top_level_type": _safe_json_top_level_type(parsed),
        }
    return validated


def _parse_payload_with_one_provider_repair(
    *,
    provider: CompetitionProvider,
    call: CompetitionProviderCall,
    response: CompetitionProviderResponse,
    model: type[BaseModel],
    call_records: list[dict[str, Any]],
) -> tuple[Any, CompetitionProviderCall]:
    record = call_records[-1]
    try:
        return _parse_payload(response.content, model, record=record), call
    except CompetitionMultiAgentExecutionError as exc:
        if str(exc) != "competition_multi_agent_schema_invalid" or not (
            _can_attempt_schema_provider_repair(call_records)
        ):
            raise

    budget = get_active_generation_budget()
    if budget is None:
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_schema_invalid"
        )
    try:
        budget.before_model_repair()
    except Exception as exc:
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_schema_invalid"
        ) from exc

    repair_call = _schema_repair_provider_call(
        call=call,
        model=model,
        validation_metadata=record.get("schema_validation"),
    )
    repair_response = _invoke_provider(
        provider,
        call=repair_call,
        call_records=call_records,
    )
    return (
        _parse_payload(
            repair_response.content,
            model,
            record=call_records[-1],
        ),
        repair_call,
    )


def _can_attempt_schema_provider_repair(
    call_records: Sequence[Mapping[str, Any]],
) -> bool:
    budget = get_active_generation_budget()
    if budget is None or budget.model_repair_count >= budget.max_model_repairs:
        return False
    primary_seen = sum(
        1
        for record in call_records
        if record.get("logical_call_kind") == "primary"
    )
    if primary_seen < 1 or primary_seen > COMPETITION_MULTI_AGENT_REQUIRED_CALLS:
        return False
    remaining_primary = COMPETITION_MULTI_AGENT_REQUIRED_CALLS - primary_seen
    required_dispatches = remaining_primary + 1
    effective_limit = min(
        COMPETITION_LIVE_TASK_PHYSICAL_DISPATCH_LIMIT,
        int(budget.max_provider_requests),
    )
    if effective_limit - int(budget.provider_request_count) < required_dispatches:
        return False
    cost_guard = get_active_competition_provider_cost_guard()
    if cost_guard is not None:
        required_cost = _cost_micros(
            input_tokens=COMPETITION_LIVE_MAX_INPUT_TOKENS_PER_CALL,
            output_tokens=COMPETITION_MULTI_AGENT_MAX_OUTPUT_TOKENS_PER_CALL,
            input_rate=cost_guard.pricing.input_cny_micros_per_million_tokens,
            output_rate=cost_guard.pricing.output_cny_micros_per_million_tokens,
        ) * required_dispatches
        if cost_guard.remaining_cost_cny_micros() < required_cost:
            return False
    return True


def _schema_repair_provider_call(
    *,
    call: CompetitionProviderCall,
    model: type[BaseModel],
    validation_metadata: Any,
) -> CompetitionProviderCall:
    logical_call_id = f"{call.logical_call_id}:repair:1"
    safe_validation = (
        dict(validation_metadata) if isinstance(validation_metadata, Mapping) else {}
    )
    messages = (
        *call.messages,
        {
            "role": "user",
            "content": json.dumps(
                {
                    "contract_version": COMPETITION_MULTI_AGENT_CONTRACT_VERSION,
                    "repair_of": call.logical_call_id,
                    "phase": call.phase,
                    "participant_role": call.participant_role,
                    "allowed_evidence_refs": list(call.allowed_evidence_refs),
                    "cardinality_instruction": _PHASE_CARDINALITY_INSTRUCTIONS[
                        call.phase
                    ],
                    "response_schema": model.model_json_schema(),
                    "validation_failure": safe_validation,
                    "instruction": (
                        "The prior response failed validation. Regenerate the same "
                        "logical action from the original input above. Return only "
                        "one JSON object; do not repeat or quote the invalid response."
                    ),
                },
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ),
        },
    )
    return CompetitionProviderCall(
        phase=call.phase,
        participant_role=call.participant_role,
        participant_call_id=f"{call.participant_call_id}-repair-1",
        logical_call_id=logical_call_id,
        messages=messages,
        allowed_evidence_refs=call.allowed_evidence_refs,
        dispatch_scope=_dispatch_scope(
            phase=call.phase,
            participant_role=call.participant_role,
            logical_call_id=logical_call_id,
            logical_call_kind="repair",
        ),
        repair_of=call.logical_call_id,
        invocation_kind="repair",
        protocol_action_id=call.protocol_action_id or call.logical_call_id,
    )


def _safe_schema_validation_metadata(
    *,
    parsed: Any,
    validation_error: ValidationError | None,
    syntax_invalid: bool,
    model: type[BaseModel],
) -> dict[str, Any]:
    if syntax_invalid:
        return {
            "contract_version": COMPETITION_MULTI_AGENT_SCHEMA_VALIDATION_CONTRACT_VERSION,
            "validation_status": "failed",
            "failure_classification": "json_syntax_error",
            "validation_error_count": 1,
            "validation_error_types": {"json_invalid": 1},
            "validation_field_paths": [],
            "parsed_top_level_type": "invalid",
        }
    errors = (
        validation_error.errors(
            include_url=False,
            include_context=False,
            include_input=False,
        )
        if validation_error is not None
        else [{"type": "contract_validation_error", "loc": ()}]
    )
    known_fields = set(model.model_fields)
    error_types: dict[str, int] = {}
    field_paths: list[str] = []
    for item in errors:
        error_type = _safe_schema_error_type(item.get("type"))
        error_types[error_type] = error_types.get(error_type, 0) + 1
        raw_location = item.get("loc")
        safe_parts: list[str] = []
        if isinstance(raw_location, tuple | list):
            for index, part in enumerate(raw_location):
                if isinstance(part, int) and not isinstance(part, bool) and part >= 0:
                    safe_parts.append(str(part))
                elif (
                    error_type == "extra_forbidden"
                    and index == len(raw_location) - 1
                ):
                    safe_parts.append("<extra>")
                elif isinstance(part, str) and part in known_fields:
                    safe_parts.append(part)
                else:
                    safe_parts.append("<field>")
        path = ".".join(safe_parts)
        if path and path not in field_paths:
            field_paths.append(path)
    return {
        "contract_version": COMPETITION_MULTI_AGENT_SCHEMA_VALIDATION_CONTRACT_VERSION,
        "validation_status": "failed",
        "failure_classification": "schema_validation_error",
        "validation_error_count": len(errors),
        "validation_error_types": dict(sorted(error_types.items())),
        "validation_field_paths": field_paths,
        "parsed_top_level_type": _safe_json_top_level_type(parsed),
    }


def _safe_schema_error_type(value: Any) -> str:
    token = str(value or "validation_error")
    if token and len(token) <= 64 and all(
        character.islower() or character.isdigit() or character == "_"
        for character in token
    ):
        return token
    return "validation_error"


def _safe_json_top_level_type(value: Any) -> str:
    if isinstance(value, Mapping):
        return "object"
    if isinstance(value, Sequence) and not isinstance(value, (str, bytes, bytearray)):
        return "array"
    if isinstance(value, str):
        return "string"
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, (int, float)):
        return "number"
    if value is None:
        return "null"
    return "invalid"


def _validate_evidence_refs(
    refs: Sequence[Any],
    *,
    allowed: tuple[str, ...],
    allow_empty: bool = False,
) -> list[str]:
    if not isinstance(refs, Sequence) or isinstance(refs, (str, bytes, bytearray)):
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_citation_invalid"
        )
    normalized = [str(item or "").strip() for item in refs]
    if not allow_empty and not normalized:
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_citation_missing"
        )
    if any(not item or item not in allowed for item in normalized):
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_citation_invalid"
        )
    if len(set(normalized)) != len(normalized):
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_citation_invalid"
        )
    return normalized


def _assert_exact_dispatch_delta(
    *,
    parent: GenerationTask,
    initial_provider_count: int,
    call_records: Sequence[Mapping[str, Any]],
) -> None:
    observed = _nonnegative_int(parent.provider_request_count) - initial_provider_count
    _assert_protocol_dispatch_records(call_records, require_complete=True)
    parent_limit = _positive_int(parent.provider_request_limit)
    if (
        observed != len(call_records)
        or parent_limit is None
        or _nonnegative_int(parent.provider_request_count) > parent_limit
        or _nonnegative_int(parent.provider_request_count)
        > COMPETITION_LIVE_TASK_PHYSICAL_DISPATCH_LIMIT
    ):
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_dispatch_ledger_mismatch"
        )


def _calculate_provider_cost(
    call_records: Sequence[Mapping[str, Any]],
    *,
    pricing: CompetitionProviderPricing,
) -> dict[str, Any]:
    _validate_pricing(pricing)
    _assert_protocol_dispatch_records(call_records, require_complete=True)
    safe_usage: list[dict[str, int]] = []
    for record in call_records:
        usage = record.get("usage")
        if not isinstance(usage, Mapping):
            raise CompetitionMultiAgentExecutionError(
                "competition_multi_agent_usage_missing"
            )
        input_tokens = _nonnegative_int(usage.get("input_tokens"))
        output_tokens = _nonnegative_int(usage.get("output_tokens"))
        total_tokens = _nonnegative_int(usage.get("total_tokens"))
        if (
            usage.get("usage_complete") is not True
            or input_tokens < 0
            or output_tokens < 0
            or total_tokens != input_tokens + output_tokens
        ):
            raise CompetitionMultiAgentExecutionError(
                "competition_multi_agent_usage_missing"
            )
        safe_usage.append(
            {
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "total_tokens": total_tokens,
            }
        )
    input_tokens = sum(item["input_tokens"] for item in safe_usage)
    output_tokens = sum(item["output_tokens"] for item in safe_usage)
    cost = _cost_micros(
        input_tokens=input_tokens,
        output_tokens=output_tokens,
        input_rate=pricing.input_cny_micros_per_million_tokens,
        output_rate=pricing.output_cny_micros_per_million_tokens,
    )
    usage_sha256 = canonical_sha256(
        {
            "pricing_version": pricing.pricing_version,
            "usage": safe_usage,
        }
    )
    return {
        "pricing_version": pricing.pricing_version,
        "input_cny_micros_per_million_tokens": pricing.input_cny_micros_per_million_tokens,
        "output_cny_micros_per_million_tokens": pricing.output_cny_micros_per_million_tokens,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "physical_dispatches": len(safe_usage),
        "actual_cost_cny_micros": cost,
        "usage_sha256": usage_sha256,
    }


def _assert_protocol_dispatch_records(
    call_records: Sequence[Mapping[str, Any]],
    *,
    require_complete: bool,
) -> None:
    initial_records = [
        record for record in call_records if record.get("invocation_kind") == "initial"
    ]
    repair_records = [
        record for record in call_records if record.get("invocation_kind") == "repair"
    ]
    if len(initial_records) + len(repair_records) != len(call_records):
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_dispatch_ledger_mismatch"
        )
    action_ids = [str(record.get("protocol_action_id") or "") for record in initial_records]
    if (
        any(not action_id for action_id in action_ids)
        or len(set(action_ids)) != len(action_ids)
        or (require_complete and len(action_ids) != COMPETITION_MULTI_AGENT_REQUIRED_CALLS)
        or len(action_ids) > COMPETITION_MULTI_AGENT_REQUIRED_CALLS
        or len(repair_records) > _PRE_DECISION_MAX_MODEL_REPAIRS
    ):
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_dispatch_ledger_mismatch"
        )
    repair_actions: set[str] = set()
    for record in repair_records:
        action_id = str(record.get("protocol_action_id") or "")
        repair_of = str(record.get("repair_of") or "")
        if (
            not action_id
            or action_id not in set(action_ids)
            or action_id in repair_actions
            or repair_of != action_id
            or record.get("logical_call_kind") != "repair"
        ):
            raise CompetitionMultiAgentExecutionError(
                "competition_multi_agent_dispatch_ledger_mismatch"
            )
        repair_actions.add(action_id)


def _observed_provider_cost(
    call_records: Sequence[Mapping[str, Any]],
    *,
    pricing: CompetitionProviderPricing | None,
) -> dict[str, Any]:
    """Derive transparent failed-run cost evidence without inventing usage.

    A provider may return a fallback or schema-invalid body *after* a physical
    dispatch.  That is not a successful run, but its safe token receipt must
    remain visible.  When a transport error has no receipt, the trace says
    cost is not computable rather than reporting a false zero.
    """

    base: dict[str, Any] = {
        "physical_dispatches": len(call_records),
        "cost_status": "not_dispatched" if not call_records else "usage_incomplete",
        "actual_cost_cny_micros": 0 if not call_records else None,
    }
    if pricing is None:
        base["cost_status"] = "pricing_unavailable"
        base["actual_cost_cny_micros"] = None
        return base
    try:
        _validate_pricing(pricing)
    except CompetitionMultiAgentExecutionError:
        base["cost_status"] = "pricing_invalid"
        base["actual_cost_cny_micros"] = None
        return base

    base.update(
        {
            "pricing_version": pricing.pricing_version,
            "input_cny_micros_per_million_tokens": (
                pricing.input_cny_micros_per_million_tokens
            ),
            "output_cny_micros_per_million_tokens": (
                pricing.output_cny_micros_per_million_tokens
            ),
        }
    )
    safe_usage: list[dict[str, int]] = []
    for record in call_records:
        usage = record.get("usage")
        if not isinstance(usage, Mapping):
            return base
        input_tokens = _nonnegative_int(usage.get("input_tokens"))
        output_tokens = _nonnegative_int(usage.get("output_tokens"))
        total_tokens = _nonnegative_int(usage.get("total_tokens"))
        if (
            usage.get("usage_complete") is not True
            or input_tokens < 0
            or output_tokens < 0
            or total_tokens != input_tokens + output_tokens
        ):
            return base
        safe_usage.append(
            {
                "input_tokens": input_tokens,
                "output_tokens": output_tokens,
                "total_tokens": total_tokens,
            }
        )
    input_tokens = sum(item["input_tokens"] for item in safe_usage)
    output_tokens = sum(item["output_tokens"] for item in safe_usage)
    base.update(
        {
            "cost_status": "observed",
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "actual_cost_cny_micros": _cost_micros(
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                input_rate=pricing.input_cny_micros_per_million_tokens,
                output_rate=pricing.output_cny_micros_per_million_tokens,
            ),
            "usage_sha256": canonical_sha256(
                {
                    "pricing_version": pricing.pricing_version,
                    "usage": safe_usage,
                }
            ),
        }
    )
    return base


def _persist_decision_log(
    db: Session,
    *,
    parent: GenerationTask,
    decision: Mapping[str, Any],
    trace: Mapping[str, Any],
    success: bool,
    error_code: str | None,
) -> None:
    existing = db.scalar(
        select(AgentLog).where(
            AgentLog.task_id == parent.id,
            AgentLog.agent_key == "decision",
        )
    )
    if existing is not None:
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_decision_log_conflict"
        )
    now = _utc_now()
    provider = str(trace.get("provider") or "")
    model = str(trace.get("model") or "")
    physical_dispatches = _nonnegative_int(trace.get("physical_dispatches"))
    repair_dispatches = _nonnegative_int(trace.get("repair_dispatches"))
    call_trace = trace.get("calls")
    fallback_used = isinstance(call_trace, Sequence) and any(
        isinstance(record, Mapping) and record.get("fallback_used") is True
        for record in call_trace
    )
    db.add(
        AgentLog(
            task_id=parent.id,
            agent_key="decision",
            agent_name="CompetitionMultiAgentDecision",
            status="success" if success else "failed",
            input_data={
                "contract_version": COMPETITION_MULTI_AGENT_DECISION_CONTRACT_VERSION,
                "multi_agent_task_id": decision.get("multi_agent_task_id"),
                "evidence_sha256": decision.get("evidence_sha256"),
            },
            output_data={
                "competition_multi_agent": dict(trace),
                "competition_multi_agent_decision": dict(decision),
                "_agent_meta": {
                    "contract_version": CONTRACT_VERSION,
                    "stage_code": "decision",
                    "source": "llm",
                    "fallback_used": fallback_used,
                    "fallback_reason": (
                        error_code if fallback_used and error_code is not None else ""
                    ),
                    "model_provider": provider,
                    "model_name": model,
                    "attempt_count": physical_dispatches,
                    "final_attempt_count": physical_dispatches,
                    "retry_count": 0,
                    "repair_count": max(0, repair_dispatches),
                    "partial_output": False,
                    "partial_recovered": False,
                    "output_complete": success,
                    "contributes_to_result": success,
                    "synthetic_trace": False,
                    "execution_mode": "live",
                    "error_code": error_code,
                },
            },
            summary=(
                "competition real-provider multi-agent decision accepted"
                if success
                else "competition real-provider multi-agent decision unresolved"
            ),
            error_message=error_code,
            started_at=now,
            ended_at=now,
        )
    )
    db.flush()


def _persist_failure_evidence(
    db: Session,
    *,
    parent: GenerationTask,
    multi_task: MultiAgentTask | None,
    runtime_guard: GenerationRuntimeGuard,
    checkpoint_context: Mapping[str, Any],
    call_records: Sequence[Mapping[str, Any]],
    evidence_receipts: Sequence[Mapping[str, Any]],
    provider_cost: Mapping[str, Any],
    reason: str,
) -> None:
    if multi_task is None:
        return
    safe_reason = _safe_failure_reason(reason)
    try:
        current = db.get(MultiAgentTask, multi_task.id)
        if current is None:
            return
        if current.state not in {"FINALIZED", "UNRESOLVED", "CANCELED", "FAILED"}:
            multi_agent_service.fail_task(
                db,
                current.id,
                reason=safe_reason,
                runtime_guard=runtime_guard,
            )
        trace = _safe_trace(
            multi_task=current,
            evidence_receipts=evidence_receipts,
            call_records=call_records,
            provider_cost=dict(provider_cost),
            accepted=False,
            arbitration_id=None,
            failure_code=safe_reason,
        )
        decision = {
            "contract_version": COMPETITION_MULTI_AGENT_DECISION_CONTRACT_VERSION,
            "multi_agent_task_id": current.id,
            "state": current.state,
            "accepted": False,
            "evidence_sha256": canonical_sha256(
                {
                    "contract_version": COMPETITION_MULTI_AGENT_CONTRACT_VERSION,
                    "evidence": [dict(receipt) for receipt in evidence_receipts],
                }
            ),
            "trace_sha256": canonical_sha256(trace),
            "failure_code": safe_reason,
        }
        existing = db.scalar(
            select(AgentLog).where(
                AgentLog.task_id == parent.id,
                AgentLog.agent_key == "decision",
            )
        )
        if existing is None:
            _persist_decision_log(
                db,
                parent=parent,
                decision=decision,
                trace=trace,
                success=False,
                error_code=safe_reason,
            )
        multi_agent_service.checkpoint_runtime_collaboration(
            db,
            task=current,
            runtime_guard=runtime_guard,
            checkpoint_context={**dict(checkpoint_context), "decision": decision},
            evidence_trace={
                "contract_version": COMPETITION_MULTI_AGENT_CONTRACT_VERSION,
                "trace_sha256": decision["trace_sha256"],
                "failure_code": safe_reason,
            },
        )
        db.commit()
    except Exception:
        db.rollback()


def _safe_trace(
    *,
    multi_task: MultiAgentTask,
    evidence_receipts: Sequence[Mapping[str, Any]],
    call_records: Sequence[Mapping[str, Any]],
    provider_cost: Mapping[str, Any],
    accepted: bool,
    arbitration_id: str | None,
    failure_code: str | None = None,
) -> dict[str, Any]:
    provider_values = {
        str(record.get("provider") or "") for record in call_records if record.get("provider")
    }
    model_values = {
        str(record.get("model") or "") for record in call_records if record.get("model")
    }
    logical_actions = len(
        {
            str(record.get("protocol_action_id") or "")
            for record in call_records
            if record.get("invocation_kind") == "initial"
            and str(record.get("protocol_action_id") or "")
        }
    )
    repair_dispatches = sum(
        record.get("invocation_kind") == "repair" for record in call_records
    )
    return {
        "contract_version": COMPETITION_MULTI_AGENT_CONTRACT_VERSION,
        "multi_agent_task_id": multi_task.id,
        "generation_task_id": multi_task.generation_task_id,
        "data_scope": multi_task.data_scope,
        "execution_mode": multi_task.execution_mode,
        "provider_role": multi_task.provider_role,
        "state": multi_task.state,
        "accepted": accepted,
        "arbitration_id": arbitration_id,
        "failure_code": failure_code,
        # _invoke_provider rejects a mixed identity before the record is
        # appended.  Sorting nevertheless keeps the derived trace hash stable
        # for failure paths and protects future changes to that invariant.
        "provider": sorted(provider_values)[0] if provider_values else "",
        "model": sorted(model_values)[0] if model_values else "",
        "logical_actions": logical_actions,
        "repair_dispatches": repair_dispatches,
        "physical_dispatches": len(call_records),
        "calls": [dict(record) for record in call_records],
        "evidence": [dict(receipt) for receipt in evidence_receipts],
        "evidence_sha256": canonical_sha256(
            {
                "contract_version": COMPETITION_MULTI_AGENT_CONTRACT_VERSION,
                "evidence": [dict(receipt) for receipt in evidence_receipts],
            }
        ),
        "provider_cost": dict(provider_cost),
    }


def _decision_payload(
    *,
    multi_agent_task: MultiAgentTask,
    arbitration: Any,
    evidence_sha256: str,
    trace_sha256: str,
    provider_cost: Mapping[str, Any],
    accepted: bool,
) -> dict[str, Any]:
    return {
        "contract_version": COMPETITION_MULTI_AGENT_DECISION_CONTRACT_VERSION,
        "multi_agent_task_id": multi_agent_task.id,
        "state": multi_agent_task.state,
        "verdict": arbitration.verdict,
        "can_start_learning": arbitration.can_start_learning is True,
        "accepted": accepted,
        "evidence_sha256": evidence_sha256,
        "trace_sha256": trace_sha256,
        "provider_cost": dict(provider_cost),
    }


def _dispatch_scope(
    *,
    phase: str,
    participant_role: str,
    logical_call_id: str,
    logical_call_kind: Literal["primary", "repair"] = "primary",
) -> ProviderDispatchScope:
    if participant_role == "planning":
        return ProviderDispatchScope(
            classification="evidence",
            agent_key="planning",
            logical_call_id=logical_call_id,
            generation_unit_id="phase4.planning.structure.v1",
            logical_call_kind=logical_call_kind,
        )
    agent_key = "decision" if participant_role == "arbitrator" else participant_role
    return ProviderDispatchScope(
        classification="non_evidence",
        agent_key=agent_key,
        logical_call_id=logical_call_id,
        logical_call_kind=logical_call_kind,
    )


def _response_contract(phase: str) -> dict[str, Any]:
    models: Mapping[str, type[BaseModel]] = {
        "proposal": _ProposalPayload,
        "critique": _CritiquePayload,
        "vote": _VotePayload,
        "arbitration": _ArbitrationPayload,
    }
    return models.get(phase, _ArbitrationPayload).model_json_schema()


def _proposal_summary(row: Any) -> dict[str, Any]:
    return {
        "proposal_id": row.proposal_id,
        "role": row.role,
        "claim_summary": row.claim_summary,
        "content_sha256": row.content_hash,
        "evidence_refs": list(row.evidence_refs),
    }


def _critique_summary(row: Any) -> dict[str, Any]:
    return {
        "critique_id": row.critique_id,
        "target_proposal_id": row.target_proposal_id,
        "critic_role": row.critic_role,
        "stance": row.stance,
        "basis_evidence": list(row.basis_evidence),
    }


def _vote_summary(row: Any) -> dict[str, Any]:
    return {
        "vote_id": row.vote_id,
        "voter_role": row.voter_role,
        "position": row.position,
        "confidence": row.confidence,
        "evidence_refs": list(row.evidence_refs),
    }


def _stable_id(task_id: int, role: str, suffix: str) -> str:
    return f"cmp-t{task_id}-r1-{role}-{suffix}".replace("_", "-")


def _stable_call_id(task_id: int, phase: str, role: str) -> str:
    return f"competition-call-t{task_id}-r1-{phase}-{role}"


def _normalize_usage(value: Mapping[str, Any] | Any) -> dict[str, int | bool | None]:
    if not isinstance(value, Mapping):
        raise CompetitionMultiAgentExecutionError("competition_multi_agent_usage_missing")
    input_tokens = _nonnegative_int(value.get("input_tokens"))
    output_tokens = _nonnegative_int(value.get("output_tokens"))
    total_tokens = _nonnegative_int(value.get("total_tokens"))
    complete = (
        value.get("usage_complete") is True
        or (
            input_tokens >= 0
            and output_tokens >= 0
            and total_tokens == input_tokens + output_tokens
        )
    )
    if not complete or input_tokens < 0 or output_tokens < 0 or total_tokens < 0:
        raise CompetitionMultiAgentExecutionError("competition_multi_agent_usage_missing")
    return {
        "usage_complete": True,
        "input_tokens": input_tokens,
        "output_tokens": output_tokens,
        "total_tokens": total_tokens,
    }


def _safe_usage_snapshot(value: Mapping[str, Any] | Any) -> dict[str, int | bool | None]:
    """Retain only priceable telemetry for a failed response, never content."""

    if not isinstance(value, Mapping):
        return {
            "usage_complete": False,
            "input_tokens": None,
            "output_tokens": None,
            "total_tokens": None,
        }
    input_tokens = _nonnegative_int(value.get("input_tokens"))
    output_tokens = _nonnegative_int(value.get("output_tokens"))
    total_tokens = _nonnegative_int(value.get("total_tokens"))
    complete = (
        value.get("usage_complete") is True
        or (
            input_tokens >= 0
            and output_tokens >= 0
            and total_tokens == input_tokens + output_tokens
        )
    )
    return {
        "usage_complete": complete,
        "input_tokens": input_tokens if input_tokens >= 0 else None,
        "output_tokens": output_tokens if output_tokens >= 0 else None,
        "total_tokens": total_tokens if total_tokens >= 0 else None,
    }


def _safe_mapping_summary(value: Any) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        return {}
    serialized = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    if len(serialized) > 8000:
        return {"summary_sha256": hashlib.sha256(serialized.encode("utf-8")).hexdigest()}
    return json.loads(serialized)


def _validate_pricing(pricing: CompetitionProviderPricing) -> None:
    if (
        not str(pricing.pricing_version or "").strip()
        or _positive_int(pricing.input_cny_micros_per_million_tokens) is None
        or _positive_int(pricing.output_cny_micros_per_million_tokens) is None
    ):
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_pricing_unconfigured"
        )


def _message_input_token_upper_bound(messages: Sequence[Mapping[str, Any]] | Any) -> int:
    """Return a conservative, content-free ceiling for an outbound payload."""

    if not isinstance(messages, Sequence) or isinstance(
        messages,
        (str, bytes, bytearray),
    ):
        raise CompetitionMultiAgentExecutionError(
            "competition_live_input_token_limit_exceeded"
        )
    normalized: list[dict[str, Any]] = []
    for message in messages:
        if not isinstance(message, Mapping):
            raise CompetitionMultiAgentExecutionError(
                "competition_live_input_token_limit_exceeded"
            )
        normalized.append({str(key): value for key, value in message.items()})
    try:
        encoded = json.dumps(
            normalized,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise CompetitionMultiAgentExecutionError(
            "competition_live_input_token_limit_exceeded"
        ) from exc
    # Each client-supplied token consumes at least one UTF-8 byte.  Reserve a
    # fixed allowance for role/message accounting performed by providers.
    return len(encoded) + len(normalized) * _COMPETITION_PROVIDER_MESSAGE_OVERHEAD_TOKENS


def competition_multi_agent_cost_upper_bound(
    *,
    pricing: CompetitionProviderPricing,
) -> int:
    """Return the fixed ten-call pre-dispatch price ceiling for one task."""

    _validate_pricing(pricing)
    per_call = _cost_micros(
        input_tokens=COMPETITION_LIVE_MAX_INPUT_TOKENS_PER_CALL,
        output_tokens=COMPETITION_MULTI_AGENT_MAX_OUTPUT_TOKENS_PER_CALL,
        input_rate=pricing.input_cny_micros_per_million_tokens,
        output_rate=pricing.output_cny_micros_per_million_tokens,
    )
    return per_call * COMPETITION_MULTI_AGENT_REQUIRED_CALLS


def _assert_protocol_cost_reservation(
    *,
    pricing: CompetitionProviderPricing,
    max_cost_cny_micros: int,
) -> None:
    required_cost = competition_multi_agent_cost_upper_bound(pricing=pricing)
    active_guard = get_active_competition_provider_cost_guard()
    if required_cost > int(max_cost_cny_micros) or (
        active_guard is not None
        and required_cost > active_guard.remaining_cost_cny_micros()
    ):
        raise CompetitionMultiAgentExecutionError(
            "competition_multi_agent_cost_reservation_exceeded"
        )


def _cost_micros(
    *,
    input_tokens: int,
    output_tokens: int,
    input_rate: int,
    output_rate: int,
) -> int:
    divisor = 1_000_000
    return (
        (input_tokens * input_rate + divisor - 1) // divisor
        + (output_tokens * output_rate + divisor - 1) // divisor
    )


def _safe_failure_reason(reason: str) -> str:
    allowed = {
        "competition_multi_agent_knowledge_insufficient",
        "competition_multi_agent_retrieval_fallback",
        "competition_multi_agent_canonical_evidence_missing",
        "competition_multi_agent_canonical_evidence_invalid",
        "competition_multi_agent_generation_truth_invalid",
        "competition_multi_agent_generation_truth_missing",
        "competition_multi_agent_demo_scope_required",
        "competition_multi_agent_quality_gate_missing",
        "competition_multi_agent_quality_gate_rejected",
        "competition_multi_agent_pricing_unconfigured",
        "competition_multi_agent_openai_compatible_required",
        "competition_multi_agent_provider_unavailable",
        "competition_multi_agent_retries_forbidden",
        "competition_multi_agent_repairs_forbidden",
        "competition_multi_agent_provider_budget_insufficient",
        "competition_multi_agent_provider_response_invalid",
        "competition_multi_agent_provider_fallback",
        "competition_multi_agent_provider_failed",
        "competition_multi_agent_provider_empty",
        "competition_multi_agent_provider_retry_forbidden",
        "competition_multi_agent_provider_identity_missing",
        "competition_multi_agent_provider_identity_inconsistent",
        "competition_multi_agent_schema_invalid",
        "competition_multi_agent_citation_invalid",
        "competition_multi_agent_citation_missing",
        "competition_multi_agent_usage_missing",
        "competition_multi_agent_cost_budget_exceeded",
        "competition_multi_agent_dispatch_ledger_mismatch",
        "competition_multi_agent_unresolved",
    }
    return reason if reason in allowed else "competition_multi_agent_internal_error"


def _positive_int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        return None
    return value


def _nonnegative_int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return -1
    return value


def _safe_nonnegative_optional_int(value: object) -> int | None:
    resolved = _nonnegative_int(value)
    return resolved if resolved >= 0 else None


def _safe_finish_reason(value: object) -> str | None:
    token = str(value or "").strip().lower()
    if not token:
        return None
    if len(token) <= 64 and all(
        character.islower() or character.isdigit() or character in {"_", "-"}
        for character in token
    ):
        return token
    return "unknown"


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)
