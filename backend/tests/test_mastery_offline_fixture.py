from __future__ import annotations

import json
from pathlib import Path


FIXTURE_PATH = (
    Path(__file__).resolve().parent
    / "fixtures"
    / "stage7_mastery_projection_offline_v1.json"
)


def test_stage7_offline_fixture_is_provider_free_and_privacy_safe():
    fixture = json.loads(FIXTURE_PATH.read_text(encoding="utf-8"))

    assert fixture["fixture_id"] == "stage7-mastery-projection-offline-v1"
    assert fixture["contract_version"] == "mastery.projection.v1"
    assert fixture["algorithm_version"] == "mastery.rules.v1"
    assert fixture["data_scope"] == "demo"
    assert fixture["expected"]["status_after_full_replay"] == "needs_reassessment"
    assert fixture["expected"]["provider_dispatches"] == 0
    assert fixture["privacy"] == {
        "contains_raw_answers": False,
        "contains_reference_answers": False,
        "contains_prompts": False,
    }

    events = fixture["events"]
    assert events == sorted(
        events,
        key=lambda event: (event["occurred_at"], event["stable_event_key"]),
    )
    forbidden_event_fields = {"raw_answer", "reference_answer", "prompt"}
    assert all(
        forbidden_event_fields.isdisjoint(event)
        for event in events
    )
