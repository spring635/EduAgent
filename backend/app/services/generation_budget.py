from __future__ import annotations

import time
from collections.abc import Callable
from contextvars import ContextVar, Token
from dataclasses import dataclass
from typing import Literal

from app.services.evidence_generation_manifest import (
    build_formal_generation_unit_manifest,
)


FROZEN_PROVIDER_DISPATCH_CAP = 48
FROZEN_PRIMARY_LOGICAL_CALL_CAP = 31
FROZEN_MODEL_REPAIR_LOGICAL_CALL_CAP = 6
FROZEN_PROVIDER_RETRY_CAP = 11

DispatchClassification = Literal["evidence", "non_evidence", "zero_dispatch"]
LogicalCallKind = Literal["primary", "repair"]

EVIDENCE_PROVIDER_AGENT_KEYS = frozenset(
    {"planning", "course_generation", "practice_test"}
)
NON_EVIDENCE_PROVIDER_AGENT_KEYS = frozenset({"diagnosis", "review", "decision"})
ZERO_DISPATCH_AGENT_KEYS = frozenset(
    {"target_recognition", "retrieval", "evidence_sidecar", "completed"}
)


class GenerationBudgetExceeded(RuntimeError):
    """Raised with a sanitized category when a task budget is exhausted."""


class GenerationCancelled(RuntimeError):
    """Raised when cooperative cancellation wins at a checkpoint."""


class ProviderDispatchClassificationError(RuntimeError):
    """Raised with a sanitized code when Provider dispatch accounting is invalid."""


@dataclass(frozen=True, slots=True)
class ProviderDispatchScope:
    """Immutable classification shared by every physical dispatch of one call."""

    classification: DispatchClassification | str
    agent_key: str
    logical_call_id: str
    generation_unit_id: str | None = None
    logical_call_kind: LogicalCallKind | str = "primary"
    artifact_correction: bool = False


@dataclass(frozen=True, slots=True)
class ProviderDispatchLedgerSnapshot:
    provider_request_count: int
    evidence_dispatch_count: int
    non_evidence_dispatch_count: int
    unclassified_dispatch_count: int
    retry_count: int
    evidence_retry_count: int
    non_evidence_retry_count: int
    unclassified_retry_count: int
    primary_logical_call_count: int
    repair_logical_call_count: int


class GenerationBudget:
    def __init__(
        self,
        *,
        max_provider_requests: int,
        max_runtime_seconds: float,
        max_model_repairs: int,
        clock: Callable[[], float] = time.monotonic,
        is_cancelled: Callable[[], bool] = lambda: False,
        initial_provider_request_count: int = 0,
        initial_model_repair_count: int = 0,
        reserve_provider_request: Callable[[], int] | None = None,
        reserve_model_repair: Callable[[], int] | None = None,
    ) -> None:
        self.max_provider_requests = min(
            FROZEN_PROVIDER_DISPATCH_CAP,
            max(1, int(max_provider_requests)),
        )
        self.max_runtime_seconds = max(0.0, float(max_runtime_seconds))
        self.max_model_repairs = min(
            FROZEN_MODEL_REPAIR_LOGICAL_CALL_CAP,
            max(0, int(max_model_repairs)),
        )
        self.max_primary_logical_calls = FROZEN_PRIMARY_LOGICAL_CALL_CAP
        self.max_provider_retries = FROZEN_PROVIDER_RETRY_CAP
        self._clock = clock
        self._is_cancelled = is_cancelled
        self._reserve_provider_request = reserve_provider_request
        self._reserve_model_repair = reserve_model_repair
        self._started_at = clock()
        self._initial_provider_request_count = max(
            0,
            int(initial_provider_request_count),
        )
        self.provider_request_count = self._initial_provider_request_count
        self.model_repair_count = max(0, int(initial_model_repair_count))
        self._evidence_dispatch_count = 0
        self._non_evidence_dispatch_count = 0
        self._unclassified_dispatch_count = 0
        self._provider_retry_count = 0
        self._evidence_retry_count = 0
        self._non_evidence_retry_count = 0
        self._unclassified_retry_count = 0
        self._primary_logical_call_count = 0
        self._repair_logical_call_count = 0
        self._dispatch_ids: set[str] = set()
        self._logical_call_scopes: dict[str, ProviderDispatchScope] = {}
        self._implicit_dispatch_index = 0

    def checkpoint(self, label: str) -> None:
        if self._is_cancelled():
            raise GenerationCancelled("generation_cancelled")
        elapsed = self._clock() - self._started_at
        if elapsed > self.max_runtime_seconds:
            raise GenerationBudgetExceeded("runtime_budget_exceeded")

    def before_provider_request(
        self,
        scope: ProviderDispatchScope | None = None,
        *,
        dispatch_id: str | None = None,
    ) -> None:
        self.checkpoint("before_provider_request")
        resolved_scope = scope or get_active_provider_dispatch_scope()
        normalized_dispatch_id = self._normalized_dispatch_id(dispatch_id)
        if normalized_dispatch_id in self._dispatch_ids:
            raise ProviderDispatchClassificationError("provider_dispatch_duplicate")

        if resolved_scope is None:
            self._before_unclassified_provider_request(
                dispatch_id=normalized_dispatch_id
            )
            return

        self._validate_dispatch_scope(resolved_scope)
        previous_scope = self._logical_call_scopes.get(resolved_scope.logical_call_id)
        if previous_scope is not None and previous_scope != resolved_scope:
            raise ProviderDispatchClassificationError(
                "provider_dispatch_duplicate_classification"
            )
        is_retry = previous_scope is not None

        if self.provider_request_count >= self.max_provider_requests:
            raise GenerationBudgetExceeded("provider_requests_budget_exceeded")
        if is_retry:
            if self._provider_retry_count >= self.max_provider_retries:
                raise GenerationBudgetExceeded("provider_retries_budget_exceeded")
        elif resolved_scope.logical_call_kind == "primary":
            if self._primary_logical_call_count >= self.max_primary_logical_calls:
                raise GenerationBudgetExceeded(
                    "primary_logical_calls_budget_exceeded"
                )
        elif self._repair_logical_call_count >= self.max_model_repairs:
            raise GenerationBudgetExceeded("repair_logical_calls_budget_exceeded")

        persisted_count = (
            self._reserve_provider_request()
            if self._reserve_provider_request is not None
            else self.provider_request_count + 1
        )
        if int(persisted_count) != self.provider_request_count + 1:
            raise GenerationBudgetExceeded("provider_requests_budget_conflict")
        self._dispatch_ids.add(normalized_dispatch_id)
        self.provider_request_count = int(persisted_count)
        if previous_scope is None:
            self._logical_call_scopes[resolved_scope.logical_call_id] = resolved_scope
            if resolved_scope.logical_call_kind == "primary":
                self._primary_logical_call_count += 1
            else:
                self._repair_logical_call_count += 1
        else:
            self._provider_retry_count += 1

        if resolved_scope.classification == "evidence":
            self._evidence_dispatch_count += 1
            if is_retry:
                self._evidence_retry_count += 1
        else:
            self._non_evidence_dispatch_count += 1
            if is_retry:
                self._non_evidence_retry_count += 1

    def before_model_repair(self) -> None:
        self.checkpoint("before_model_repair")
        if self.model_repair_count >= self.max_model_repairs:
            raise GenerationBudgetExceeded("model_repairs_budget_exceeded")
        persisted_count = (
            self._reserve_model_repair()
            if self._reserve_model_repair is not None
            else self.model_repair_count + 1
        )
        if int(persisted_count) != self.model_repair_count + 1:
            raise GenerationBudgetExceeded("model_repairs_budget_conflict")
        self.model_repair_count = int(persisted_count)

    def dispatch_ledger_snapshot(self) -> ProviderDispatchLedgerSnapshot:
        return ProviderDispatchLedgerSnapshot(
            provider_request_count=(
                self.provider_request_count
                - self._initial_provider_request_count
            ),
            evidence_dispatch_count=self._evidence_dispatch_count,
            non_evidence_dispatch_count=self._non_evidence_dispatch_count,
            unclassified_dispatch_count=self._unclassified_dispatch_count,
            retry_count=self._provider_retry_count,
            evidence_retry_count=self._evidence_retry_count,
            non_evidence_retry_count=self._non_evidence_retry_count,
            unclassified_retry_count=self._unclassified_retry_count,
            primary_logical_call_count=self._primary_logical_call_count,
            repair_logical_call_count=self._repair_logical_call_count,
        )

    def assert_dispatch_ledger_balanced(self) -> None:
        snapshot = self.dispatch_ledger_snapshot()
        if snapshot.unclassified_dispatch_count:
            raise ProviderDispatchClassificationError(
                "provider_dispatch_unclassified"
            )
        if snapshot.provider_request_count != (
            snapshot.evidence_dispatch_count
            + snapshot.non_evidence_dispatch_count
        ):
            raise ProviderDispatchClassificationError(
                "provider_dispatch_ledger_unbalanced"
            )
        if snapshot.retry_count != (
            snapshot.evidence_retry_count + snapshot.non_evidence_retry_count
        ):
            raise ProviderDispatchClassificationError(
                "provider_retry_ledger_unbalanced"
            )

    def _before_unclassified_provider_request(self, *, dispatch_id: str) -> None:
        if self.provider_request_count >= self.max_provider_requests:
            raise GenerationBudgetExceeded("provider_requests_budget_exceeded")
        persisted_count = (
            self._reserve_provider_request()
            if self._reserve_provider_request is not None
            else self.provider_request_count + 1
        )
        if int(persisted_count) != self.provider_request_count + 1:
            raise GenerationBudgetExceeded("provider_requests_budget_conflict")
        self._dispatch_ids.add(dispatch_id)
        self.provider_request_count = int(persisted_count)
        self._unclassified_dispatch_count += 1

    def _normalized_dispatch_id(self, dispatch_id: str | None) -> str:
        if dispatch_id is not None:
            normalized = str(dispatch_id).strip()
            if not normalized:
                raise ProviderDispatchClassificationError(
                    "provider_dispatch_id_invalid"
                )
            return normalized
        self._implicit_dispatch_index += 1
        return f"implicit:{self._implicit_dispatch_index}"

    @staticmethod
    def _validate_dispatch_scope(scope: ProviderDispatchScope) -> None:
        if not isinstance(scope, ProviderDispatchScope):
            raise ProviderDispatchClassificationError(
                "provider_dispatch_unclassified"
            )
        agent_key = str(scope.agent_key).strip()
        logical_call_id = str(scope.logical_call_id).strip()
        generation_unit_id = str(scope.generation_unit_id or "").strip()
        if not logical_call_id:
            raise ProviderDispatchClassificationError(
                "provider_dispatch_logical_call_invalid"
            )
        if agent_key in ZERO_DISPATCH_AGENT_KEYS or scope.classification == "zero_dispatch":
            raise ProviderDispatchClassificationError("provider_dispatch_zero_stage")
        if scope.logical_call_kind not in {"primary", "repair"}:
            raise ProviderDispatchClassificationError(
                "provider_dispatch_logical_kind_invalid"
            )

        expected_classification: str | None = None
        if agent_key in EVIDENCE_PROVIDER_AGENT_KEYS:
            expected_classification = "evidence"
        elif agent_key == "quality_correction" and scope.artifact_correction:
            expected_classification = "evidence"
        elif agent_key in NON_EVIDENCE_PROVIDER_AGENT_KEYS:
            expected_classification = "non_evidence"

        if expected_classification is None:
            raise ProviderDispatchClassificationError(
                "provider_dispatch_unclassified"
            )
        if scope.artifact_correction and agent_key != "quality_correction":
            raise ProviderDispatchClassificationError(
                "provider_dispatch_classification_mismatch"
            )
        if scope.classification != expected_classification:
            raise ProviderDispatchClassificationError(
                "provider_dispatch_classification_mismatch"
            )

        manifest_by_id = {
            unit.generation_unit_id: unit
            for unit in build_formal_generation_unit_manifest()
        }
        if agent_key in EVIDENCE_PROVIDER_AGENT_KEYS:
            definition = manifest_by_id.get(generation_unit_id)
            if definition is None or definition.agent_key != agent_key:
                raise ProviderDispatchClassificationError(
                    "provider_dispatch_generation_unit_invalid"
                )
        elif agent_key == "quality_correction":
            correction_units = {
                unit.generation_unit_id
                for unit in manifest_by_id.values()
                if unit.unit_kind in {"assessment_item", "practice_guide"}
            }
            if generation_unit_id not in correction_units:
                raise ProviderDispatchClassificationError(
                    "provider_dispatch_correction_unit_invalid"
                )
        elif generation_unit_id:
            raise ProviderDispatchClassificationError(
                "provider_dispatch_non_evidence_unit_invalid"
            )


_ACTIVE_GENERATION_BUDGET: ContextVar[GenerationBudget | None] = ContextVar(
    "active_generation_budget",
    default=None,
)

_ACTIVE_PROVIDER_DISPATCH_SCOPE: ContextVar[ProviderDispatchScope | None] = ContextVar(
    "active_provider_dispatch_scope",
    default=None,
)


def activate_generation_budget(budget: GenerationBudget) -> Token:
    return _ACTIVE_GENERATION_BUDGET.set(budget)


def reset_generation_budget(token: Token) -> None:
    _ACTIVE_GENERATION_BUDGET.reset(token)


def get_active_generation_budget() -> GenerationBudget | None:
    return _ACTIVE_GENERATION_BUDGET.get()


def activate_provider_dispatch_scope(scope: ProviderDispatchScope) -> Token:
    return _ACTIVE_PROVIDER_DISPATCH_SCOPE.set(scope)


def reset_provider_dispatch_scope(token: Token) -> None:
    _ACTIVE_PROVIDER_DISPATCH_SCOPE.reset(token)


def get_active_provider_dispatch_scope() -> ProviderDispatchScope | None:
    return _ACTIVE_PROVIDER_DISPATCH_SCOPE.get()
