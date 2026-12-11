"""Stage 13: dataset loading, contract validation, freeze integrity and
split-consumption tracking (evals/datasets.py)."""

from __future__ import annotations

import json
import multiprocessing

import pytest

from evals.datasets import (
    EvaluationDataError,
    assert_state_dataset_binding,
    complete_split,
    default_dataset_paths,
    load_state,
    reserve_split,
)

_, _, STATE_PATH = default_dataset_paths()


def _reserve_holdout_in_subprocess(state_path: str, run_id: str, queue) -> None:
    """Pickle-safe worker for the inter-process reservation regression test."""
    try:
        reserve_split(state_path, "holdout", run_id)
    except EvaluationDataError as exc:
        queue.put(("blocked", str(exc)))
    else:
        queue.put(("reserved", run_id))


def test_state_consumption_development_append_only(tmp_path):
    state = tmp_path / "state.json"
    state.write_text(
        json.dumps(
            {
                "contract_version": "eduagent.eval-set.state.v1",
                "dataset_id": "eval-set-v1",
                "dataset_version": "1",
                "consumption": {
                    "development": {
                        "status": "NOT_STARTED",
                        "first_consumed_at": None,
                        "run_ids": [],
                    },
                    "holdout": {
                        "status": "NOT_STARTED",
                        "first_consumed_at": None,
                        "run_ids": [],
                        "single_use": True,
                    },
                },
                "updated_at": "2026-08-05",
            }
        ),
        encoding="utf-8",
    )
    reserve_split(state, "development", "run-1")
    reserve_split(state, "development", "run-2")
    reserve_split(state, "development", "run-1")  # idempotent
    state_data = load_state(state)
    assert state_data["consumption"]["development"]["run_ids"] == ["run-1", "run-2"]


def test_state_holdout_single_use(tmp_path):
    state = tmp_path / "state.json"
    state.write_text(
        json.dumps(
            {
                "contract_version": "eduagent.eval-set.state.v1",
                "dataset_id": "eval-set-v1",
                "dataset_version": "1",
                "consumption": {
                    "holdout": {
                        "status": "NOT_STARTED",
                        "first_consumed_at": None,
                        "run_ids": [],
                        "single_use": True,
                    }
                },
                "updated_at": "2026-08-05",
            }
        ),
        encoding="utf-8",
    )
    reserve_split(state, "holdout", "ho-1")
    state_after_reservation = load_state(state)
    assert state_after_reservation["consumption"]["holdout"]["status"] == "RESERVED"
    complete_split(state, "holdout", "ho-1")
    with pytest.raises(EvaluationDataError, match="already reserved"):
        reserve_split(state, "holdout", "ho-2")
    with pytest.raises(EvaluationDataError, match="force_reproduction is disabled"):
        reserve_split(state, "holdout", "ho-2", force_reproduction=True)
    state_after_completion = load_state(state)
    assert state_after_completion["consumption"]["holdout"]["status"] == "CONSUMED"
    assert (
        state_after_completion["consumption"]["holdout"]["reservations"]["ho-1"]["status"]
        == "COMPLETED"
    )


def test_tainted_holdout_is_permanently_fail_closed(tmp_path):
    """A tainted v1 holdout cannot be reset or reproduced through state APIs."""
    state = tmp_path / "state.json"
    state.write_text(
        json.dumps(
            {
                "contract_version": "eduagent.eval-set.state.v1",
                "dataset_id": "eval-set-v1",
                "dataset_version": "1",
                "consumption": {
                    "holdout": {
                        "status": "TAINTED",
                        "single_use": True,
                        "run_ids": ["unauthorized-self-check"],
                        "taint_event": {
                            "event_id": "taint-001",
                            "reason": "holdout answer key was exposed",
                            "candidate_sha": "642054b62fadb91c29f74d99be1c2b9f5f646f77",
                            "command_category": "holdout_self_check",
                            "recorded_at": "2026-08-08T00:00:00Z",
                        },
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    with pytest.raises(EvaluationDataError, match="TAINTED"):
        reserve_split(state, "holdout", "another-run")
    with pytest.raises(EvaluationDataError, match="TAINTED"):
        reserve_split(
            state,
            "holdout",
            "forced-run",
            force_reproduction=True,
            reproduction_lineage="must not override taint",
        )


def test_state_dataset_binding_rejects_cross_dataset_reuse(tmp_path):
    state = tmp_path / "state.json"
    state.write_text(
        json.dumps(
            {
                "contract_version": "eduagent.eval-set.state.v1",
                "dataset_id": "dataset-a",
                "dataset_version": "1",
                "consumption": {},
            }
        ),
        encoding="utf-8",
    )
    with pytest.raises(EvaluationDataError, match="dataset_id mismatch"):
        assert_state_dataset_binding(
            state, dataset_id="dataset-b", dataset_version="1"
        )


def test_holdout_reservation_is_interprocess_atomic(tmp_path):
    """Twenty contenders may not obtain more than one holdout reservation."""
    state = tmp_path / "state.json"
    state.write_text(
        json.dumps(
            {
                "contract_version": "eduagent.eval-set.state.v1",
                "dataset_id": "future-private-holdout",
                "dataset_version": "2",
                "consumption": {
                    "holdout": {
                        "status": "NOT_STARTED",
                        "single_use": True,
                        "run_ids": [],
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    context = multiprocessing.get_context("spawn")
    queue = context.Queue()
    processes = [
        context.Process(
            target=_reserve_holdout_in_subprocess,
            args=(str(state), f"run-{index}", queue),
        )
        for index in range(20)
    ]
    for process in processes:
        process.start()
    for process in processes:
        process.join(timeout=30)
        assert process.exitcode == 0
    results = [queue.get(timeout=5) for _ in processes]
    assert sum(result[0] == "reserved" for result in results) == 1
    assert sum(result[0] == "blocked" for result in results) == 19


def test_load_state_real_file():
    state = load_state(STATE_PATH)
    assert state["contract_version"] == "eduagent.eval-set.state.v1"
    assert state["consumption"]["holdout"]["single_use"] is True
    assert state["consumption"]["holdout"]["status"] == "TAINTED"
