from __future__ import annotations

import pytest

from app.services.generation_budget import (
    GenerationBudget,
    GenerationBudgetExceeded,
    ProviderDispatchClassificationError,
    ProviderDispatchScope,
    activate_provider_dispatch_scope,
    reset_provider_dispatch_scope,
)
from app.services.evidence_generation_manifest import (
    build_formal_generation_unit_manifest,
)


PLANNING_UNIT = "phase4.planning.structure.v1"
CONTENT_UNIT = "phase4.content.chapter.01.v1"
CORRECTION_UNIT = "phase4.assessment.item.01.v1"


def _budget() -> GenerationBudget:
    return GenerationBudget(
        max_provider_requests=100,
        max_runtime_seconds=60,
        max_model_repairs=100,
        clock=lambda: 10.0,
    )


def _scope(
    classification: str,
    agent_key: str,
    logical_call_id: str,
    *,
    logical_call_kind: str = "primary",
    artifact_correction: bool = False,
    generation_unit_id: str | None = None,
) -> ProviderDispatchScope:
    return ProviderDispatchScope(
        classification=classification,
        agent_key=agent_key,
        logical_call_id=logical_call_id,
        generation_unit_id=generation_unit_id,
        logical_call_kind=logical_call_kind,
        artifact_correction=artifact_correction,
    )


def test_full_task_31_primary_dispatches_balance_27_evidence_and_4_non_evidence():
    budget = _budget()

    manifest = build_formal_generation_unit_manifest()
    for definition in manifest:
        logical_call_id = f"initial:{definition.generation_unit_id}"
        budget.before_provider_request(
            _scope(
                "evidence",
                definition.agent_key,
                logical_call_id,
                generation_unit_id=definition.generation_unit_id,
            ),
            dispatch_id=f"dispatch:{logical_call_id}",
        )
    for definition in manifest[-5:]:
        logical_call_id = f"correction:{definition.generation_unit_id}"
        budget.before_provider_request(
            _scope(
                "evidence",
                "quality_correction",
                logical_call_id,
                artifact_correction=True,
                generation_unit_id=definition.generation_unit_id,
            ),
            dispatch_id=f"dispatch:{logical_call_id}",
        )

    for logical_call_id, agent_key in (
        ("diagnosis:1", "diagnosis"),
        ("review:1", "review"),
        ("review:2", "review"),
        ("decision:1", "decision"),
    ):
        budget.before_provider_request(
            _scope("non_evidence", agent_key, logical_call_id),
            dispatch_id=f"dispatch:{logical_call_id}",
        )

    snapshot = budget.dispatch_ledger_snapshot()
    assert snapshot.provider_request_count == 31
    assert snapshot.evidence_dispatch_count == 27
    assert snapshot.non_evidence_dispatch_count == 4
    assert snapshot.unclassified_dispatch_count == 0
    assert snapshot.primary_logical_call_count == 31
    assert snapshot.repair_logical_call_count == 0
    assert snapshot.retry_count == 0
    budget.assert_dispatch_ledger_balanced()


def test_retry_ledger_uses_the_same_evidence_and_non_evidence_partition():
    budget = _budget()
    evidence = _scope(
        "evidence",
        "course_generation",
        "chapter:1",
        generation_unit_id=CONTENT_UNIT,
    )
    non_evidence = _scope("non_evidence", "review", "review:1")

    for index in range(3):
        budget.before_provider_request(evidence, dispatch_id=f"e:{index}")
    for index in range(2):
        budget.before_provider_request(non_evidence, dispatch_id=f"n:{index}")

    snapshot = budget.dispatch_ledger_snapshot()
    assert snapshot.provider_request_count == 5
    assert snapshot.evidence_dispatch_count == 3
    assert snapshot.non_evidence_dispatch_count == 2
    assert snapshot.retry_count == 3
    assert snapshot.evidence_retry_count == 2
    assert snapshot.non_evidence_retry_count == 1
    assert snapshot.unclassified_retry_count == 0
    budget.assert_dispatch_ledger_balanced()


def test_context_scope_classifies_legacy_no_argument_dispatch_call():
    budget = _budget()
    token = activate_provider_dispatch_scope(
        _scope(
            "evidence",
            "planning",
            "planning:structure",
            generation_unit_id=PLANNING_UNIT,
        )
    )
    try:
        budget.before_provider_request(dispatch_id="planning:structure:dispatch:1")
    finally:
        reset_provider_dispatch_scope(token)

    snapshot = budget.dispatch_ledger_snapshot()
    assert snapshot.evidence_dispatch_count == 1
    assert snapshot.unclassified_dispatch_count == 0
    budget.assert_dispatch_ledger_balanced()


def test_legacy_no_argument_dispatch_remains_counted_but_fails_precommit_balance():
    budget = _budget()

    budget.before_provider_request()

    assert budget.provider_request_count == 1
    assert budget.dispatch_ledger_snapshot().unclassified_dispatch_count == 1
    with pytest.raises(
        ProviderDispatchClassificationError,
        match="provider_dispatch_unclassified",
    ):
        budget.assert_dispatch_ledger_balanced()


@pytest.mark.parametrize(
    ("scope", "reason"),
    [
        (
            _scope("zero_dispatch", "retrieval", "retrieval:1"),
            "provider_dispatch_zero_stage",
        ),
        (
            _scope("evidence", "made_up_stage", "unknown:1"),
            "provider_dispatch_unclassified",
        ),
        (
            _scope("evidence", "quality_correction", "correction:1"),
            "provider_dispatch_unclassified",
        ),
        (
            _scope("evidence", "review", "review:wrong"),
            "provider_dispatch_classification_mismatch",
        ),
    ],
)
def test_invalid_dispatch_classifications_fail_before_increment(scope, reason):
    budget = _budget()

    with pytest.raises(ProviderDispatchClassificationError, match=reason):
        budget.before_provider_request(scope, dispatch_id="dispatch:1")

    assert budget.provider_request_count == 0


def test_artifact_correction_is_evidence_but_final_quality_review_is_non_evidence():
    budget = _budget()
    budget.before_provider_request(
        _scope(
            "evidence",
            "quality_correction",
            "correction:chapter:1",
            artifact_correction=True,
            generation_unit_id=CORRECTION_UNIT,
        ),
        dispatch_id="correction:dispatch",
    )
    budget.before_provider_request(
        _scope("non_evidence", "review", "final-quality-audit"),
        dispatch_id="review:dispatch",
    )

    snapshot = budget.dispatch_ledger_snapshot()
    assert snapshot.evidence_dispatch_count == 1
    assert snapshot.non_evidence_dispatch_count == 1
    budget.assert_dispatch_ledger_balanced()


def test_duplicate_dispatch_or_logical_call_reclassification_fails_closed():
    budget = _budget()
    planning = _scope(
        "evidence",
        "planning",
        "planning:1",
        generation_unit_id=PLANNING_UNIT,
    )
    budget.before_provider_request(planning, dispatch_id="dispatch:1")

    with pytest.raises(
        ProviderDispatchClassificationError,
        match="provider_dispatch_duplicate",
    ):
        budget.before_provider_request(planning, dispatch_id="dispatch:1")

    with pytest.raises(
        ProviderDispatchClassificationError,
        match="provider_dispatch_duplicate_classification",
    ):
        budget.before_provider_request(
            _scope("non_evidence", "review", "planning:1"),
            dispatch_id="dispatch:2",
        )

    assert budget.provider_request_count == 1


def test_primary_repair_retry_and_physical_caps_are_frozen():
    primary_budget = _budget()
    for index in range(31):
        primary_budget.before_provider_request(
            _scope(
                "evidence",
                "planning",
                f"primary:{index}",
                generation_unit_id=PLANNING_UNIT,
            ),
            dispatch_id=f"primary-dispatch:{index}",
        )
    with pytest.raises(GenerationBudgetExceeded, match="primary_logical_calls"):
        primary_budget.before_provider_request(
            _scope(
                "evidence",
                "planning",
                "primary:overflow",
                generation_unit_id=PLANNING_UNIT,
            ),
            dispatch_id="primary-dispatch:overflow",
        )
    assert primary_budget.provider_request_count == 31

    repair_budget = _budget()
    for index in range(6):
        repair_budget.before_provider_request(
            _scope(
                "evidence",
                "course_generation",
                f"repair:{index}",
                logical_call_kind="repair",
                generation_unit_id=CONTENT_UNIT,
            ),
            dispatch_id=f"repair-dispatch:{index}",
        )
    with pytest.raises(GenerationBudgetExceeded, match="repair_logical_calls"):
        repair_budget.before_provider_request(
            _scope(
                "evidence",
                "course_generation",
                "repair:overflow",
                logical_call_kind="repair",
                generation_unit_id=CONTENT_UNIT,
            ),
            dispatch_id="repair-dispatch:overflow",
        )
    assert repair_budget.provider_request_count == 6

    retry_budget = _budget()
    scope = _scope(
        "evidence",
        "course_generation",
        "retry:1",
        generation_unit_id=CONTENT_UNIT,
    )
    retry_budget.before_provider_request(scope, dispatch_id="retry-dispatch:0")
    for index in range(1, 12):
        retry_budget.before_provider_request(
            scope,
            dispatch_id=f"retry-dispatch:{index}",
        )
    with pytest.raises(GenerationBudgetExceeded, match="provider_retries"):
        retry_budget.before_provider_request(
            scope,
            dispatch_id="retry-dispatch:overflow",
        )
    assert retry_budget.provider_request_count == 12
    assert retry_budget.dispatch_ledger_snapshot().retry_count == 11

    physical_budget = _budget()
    scopes = [
        *(
            _scope(
                "evidence",
                "planning",
                f"physical-primary:{index}",
                generation_unit_id=PLANNING_UNIT,
            )
            for index in range(31)
        ),
        *(
            _scope(
                "evidence",
                "course_generation",
                f"physical-repair:{index}",
                logical_call_kind="repair",
                generation_unit_id=CONTENT_UNIT,
            )
            for index in range(6)
        ),
    ]
    for index, dispatch_scope in enumerate(scopes):
        physical_budget.before_provider_request(
            dispatch_scope,
            dispatch_id=f"physical:{index}",
        )
    retry_scope = scopes[0]
    for index in range(11):
        physical_budget.before_provider_request(
            retry_scope,
            dispatch_id=f"physical-retry:{index}",
        )
    assert physical_budget.provider_request_count == 48
    with pytest.raises(GenerationBudgetExceeded, match="provider_requests"):
        physical_budget.before_provider_request(
            retry_scope,
            dispatch_id="physical:overflow",
        )


def test_earlier_retries_exhaust_budget_and_later_required_stage_fails_explicitly():
    budget = GenerationBudget(
        max_provider_requests=3,
        max_runtime_seconds=60,
        max_model_repairs=6,
        clock=lambda: 10.0,
    )
    evidence = _scope(
        "evidence",
        "course_generation",
        "chapter:retry-heavy",
        generation_unit_id=CONTENT_UNIT,
    )
    for index in range(3):
        budget.before_provider_request(
            evidence,
            dispatch_id=f"chapter:dispatch:{index}",
        )

    with pytest.raises(
        GenerationBudgetExceeded,
        match="provider_requests_budget_exceeded",
    ):
        budget.before_provider_request(
            _scope("non_evidence", "review", "required-review"),
            dispatch_id="review:dispatch:1",
        )

    snapshot = budget.dispatch_ledger_snapshot()
    assert snapshot.provider_request_count == 3
    assert snapshot.evidence_dispatch_count == 3
    assert snapshot.non_evidence_dispatch_count == 0
    assert snapshot.evidence_retry_count == 2
    budget.assert_dispatch_ledger_balanced()
