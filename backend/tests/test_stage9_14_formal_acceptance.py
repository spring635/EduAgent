"""Pure, no-Provider contracts for Stage 9-14 formal acceptance."""

from __future__ import annotations

import pytest

from scripts import stage9_14_formal_acceptance as acceptance


def _persona_result(persona: str, *, fallback_used: bool = False) -> dict[str, object]:
    return {
        "persona": persona,
        "execution_mode": "real_provider",
        "provider_role": "generation",
        "fallback_used": fallback_used,
        "schema_passed": True,
        "typed_blocks_verified": True,
        "scene_action_verified": True,
        "multi_agent_verified": True,
        "learning_projection_verified": True,
        "formal_gate_artifact_count": 4,
        "physical_dispatches": 12,
        "actual_cost_cny": "10.00",
        "safe_trace_sha256": "a" * 64,
    }


def test_three_persona_result_requires_real_provider_and_all_formal_contracts() -> None:
    summary = acceptance.evaluate_acceptance_results(
        candidate_sha="1" * 40,
        session_id="formal-accept-11111111-001",
        results=[
            _persona_result("beginner"),
            _persona_result("backend_developer"),
            _persona_result("knowledge_operator"),
        ],
        budget_cny="80.00",
        max_physical_dispatches=160,
    )

    assert summary["status"] == "PASS"
    assert summary["gate_state"]["real_llm"] == "PASS"
    assert summary["actual_cost_cny"] == "30.00"
    assert summary["physical_dispatches"] == 36

    failed = acceptance.evaluate_acceptance_results(
        candidate_sha="1" * 40,
        session_id="formal-accept-11111111-001",
        results=[
            _persona_result("beginner", fallback_used=True),
            _persona_result("backend_developer"),
            _persona_result("knowledge_operator"),
        ],
        budget_cny="80.00",
        max_physical_dispatches=160,
    )
    assert failed["status"] == "FAIL"
    assert "fallback_used" in failed["blockers"]


def test_acceptance_rejects_duplicate_or_missing_personas_and_secret_bearing_trace() -> None:
    with pytest.raises(acceptance.FormalAcceptanceContractError, match="personas"):
        acceptance.evaluate_acceptance_results(
            candidate_sha="2" * 40,
            session_id="formal-accept-22222222-001",
            results=[_persona_result("beginner")] * 3,
            budget_cny="80.00",
            max_physical_dispatches=160,
        )

    safe = acceptance.redact_evidence(
        {
            "trace_id": "safe-trace",
            "prompt": "must not appear",
            "api_key": "must not appear",
            "response": {"raw": "must not appear"},
            "cost": "1.0",
        }
    )
    assert safe == {"trace_id": "safe-trace", "cost": "1.0"}
