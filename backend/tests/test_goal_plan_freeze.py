"""Phase 1.1 plan-first: goal plan preview, confirm-freeze, task injection.

Contract under test: ``goal.frozen_outline.v1`` —
- POST /goals/{id}/plan-preview produces a draft (no persistence);
- POST /goals/{id}/confirm-plan freezes outline_hash/frozen_at on the goal;
- POST /generation/tasks snapshots the frozen outline onto the task;
- the planning stage replays the frozen outline instead of re-planning and
  fails closed when the snapshot hash does not match.
"""

from contextlib import suppress
from fastapi.testclient import TestClient
import pytest
from sqlalchemy import select

from app.agents import mock_orchestrator
from app.main import app
from app.models.generation import AgentLog, GenerationTask, LearningGoal
from app.models.user import UserAccount
from app.services.canonical_hash_service import canonical_sha256
from app.services.generation_service import create_generation_task
from app.services.generation_source_service import generation_source_for_task
from app.services.planning_outline_service import (
    FROZEN_OUTLINE_CONTRACT_VERSION,
    outline_hash_for_plan,
    plan_chapter_anchors,
)
from tests.test_generation import (
    TestingSessionLocal,
    _create_confirmed_goal,
    _default_generation_payload,
    _login_user,
)
# Re-register test_generation's app fixture in this module's namespace.
from tests.test_generation import client  # noqa: F401


def _frozen_goal(client: TestClient, token: str, *, username: str = "plan-freeze-user") -> int:
    goal_id = _create_confirmed_goal(
        client,
        token,
        raw_input="我想学习 RAG 应用开发，并完成知识库问答 Demo",
    )
    return goal_id


def _preview_plan(client: TestClient, token: str, goal_id: int) -> dict:
    response = client.post(
        f"/api/v1/goals/{goal_id}/plan-preview",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]


def test_plan_preview_returns_draft_without_freezing(client: TestClient):
    token = _login_user(client, username="plan-preview-user")
    goal_id = _frozen_goal(client, token)

    data = _preview_plan(client, token, goal_id)

    assert data["contract_version"] == FROZEN_OUTLINE_CONTRACT_VERSION
    assert data["chapter_count"] >= 1
    assert data["outline_hash"]
    assert isinstance(data["plan"].get("modules"), list) and data["plan"]["modules"]
    # Anchors must be programmatically readable per Plan 1.1.
    anchors = plan_chapter_anchors(data["plan"])
    assert [anchor["order"] for anchor in anchors] == list(
        range(1, len(anchors) + 1)
    )
    for anchor in anchors:
        assert anchor["chapter_goal"]
        assert anchor["key_points"]
        assert anchor["difficulty"]
        assert anchor["estimated_minutes"] >= 1

    with TestingSessionLocal() as db:
        goal = db.get(LearningGoal, goal_id)
        assert goal.plan_outline is None
        assert goal.outline_hash is None
        assert goal.outline_frozen_at is None


def test_confirm_plan_freezes_outline_and_is_readable(client: TestClient):
    token = _login_user(client, username="plan-confirm-user")
    goal_id = _frozen_goal(client, token)
    draft = _preview_plan(client, token, goal_id)

    response = client.post(
        f"/api/v1/goals/{goal_id}/confirm-plan",
        json={"plan": draft["plan"]},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 200, response.text
    confirmed = response.json()["data"]
    assert confirmed["contract_version"] == FROZEN_OUTLINE_CONTRACT_VERSION
    assert confirmed["outline_hash"] == draft["outline_hash"]
    assert confirmed["chapter_count"] == draft["chapter_count"]
    assert confirmed["frozen_at"]

    state_response = client.get(
        f"/api/v1/goals/{goal_id}/plan",
        headers={"Authorization": f"Bearer {token}"},
    )
    assert state_response.status_code == 200
    state = state_response.json()["data"]
    assert state["frozen"] is True
    assert state["outline_hash"] == draft["outline_hash"]
    assert state["plan"] == draft["plan"]


def test_confirm_plan_rejects_empty_outline(client: TestClient):
    token = _login_user(client, username="plan-empty-user")
    goal_id = _frozen_goal(client, token)

    response = client.post(
        f"/api/v1/goals/{goal_id}/confirm-plan",
        json={"plan": {"course_title": "空大纲", "modules": []}},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert response.status_code == 400


def test_confirm_plan_requires_owner(client: TestClient):
    owner_token = _login_user(client, username="plan-owner-user")
    other_token = _login_user(client, username="plan-other-user")
    goal_id = _frozen_goal(client, owner_token)
    draft = _preview_plan(client, owner_token, goal_id)

    response = client.post(
        f"/api/v1/goals/{goal_id}/confirm-plan",
        json={"plan": draft["plan"]},
        headers={"Authorization": f"Bearer {other_token}"},
    )
    assert response.status_code == 404


def test_task_creation_snapshots_frozen_outline_and_planning_replays_it(
    client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
):
    token = _login_user(client, username="plan-replay-user")
    goal_id = _frozen_goal(client, token)
    draft = _preview_plan(client, token, goal_id)

    confirm = client.post(
        f"/api/v1/goals/{goal_id}/confirm-plan",
        json={"plan": draft["plan"]},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert confirm.status_code == 200

    # Create through the service layer so the pipeline does NOT auto-dispatch
    # (the API route would execute it synchronously via BackgroundTasks).
    with TestingSessionLocal() as db:
        user = db.scalar(
            select(UserAccount).where(UserAccount.username == "plan-replay-user")
        )
        created = create_generation_task(
            db,
            user_id=user.id,
            learning_goal_id=goal_id,
            generation_options=_default_generation_payload(goal_id)["generation_options"],
        )
    task_id = created["task_id"]

    with TestingSessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        frozen = task.generation_options.get("_frozen_plan")
        assert frozen is not None
        assert frozen["contract_version"] == FROZEN_OUTLINE_CONTRACT_VERSION
        assert frozen["outline_hash"] == draft["outline_hash"]

    def forbidden_plan(_self, _payload):  # pragma: no cover - tripped on regression
        raise AssertionError("planning agent must not run for a frozen outline")

    monkeypatch.setattr(
        mock_orchestrator.CoursePlanningAgent, "plan", forbidden_plan
    )

    # Offline rules mode terminates partial_output_incomplete by design; the
    # planning-stage evidence under test is written before finalization.
    with TestingSessionLocal() as db:
        with suppress(Exception):
            mock_orchestrator.run_generation_task(db, task_id=task_id)
        refreshed = db.get(GenerationTask, task_id)
        log = db.scalar(
            select(AgentLog)
            .where(AgentLog.task_id == task_id, AgentLog.agent_key == "planning")
            .order_by(AgentLog.id.desc())
        )
        planning_log = log.output_data if log is not None else None
        source = generation_source_for_task(db, refreshed)

    assert planning_log is not None
    assert planning_log["outline_hash"] == draft["outline_hash"]
    assert planning_log["planning_replayed_from_frozen_outline"] is True
    assert "planning_replayed_from_frozen_outline" in (
        planning_log.get("generation_events") or []
    )
    # The replayed plan keeps the confirmed anchor set byte-stable.
    assert outline_hash_for_plan(planning_log) == draft["outline_hash"]
    # Replay is deterministic success: it must not poison fallback stats.
    planning_stage = source["source_breakdown"]["planning"]
    assert planning_stage["fallback_used"] is False
    assert planning_stage["source"] == "deterministic"
    assert "planning" not in (source.get("fallback_stages") or [])


def test_planning_stage_fails_closed_on_snapshot_hash_mismatch(
    client: TestClient,
):
    token = _login_user(client, username="plan-tamper-user")
    goal_id = _frozen_goal(client, token)
    draft = _preview_plan(client, token, goal_id)
    confirm = client.post(
        f"/api/v1/goals/{goal_id}/confirm-plan",
        json={"plan": draft["plan"]},
        headers={"Authorization": f"Bearer {token}"},
    )
    assert confirm.status_code == 200

    # Service-layer creation: no background dispatch, so the tamper below
    # happens before any pipeline run.
    with TestingSessionLocal() as db:
        user = db.scalar(
            select(UserAccount).where(UserAccount.username == "plan-tamper-user")
        )
        created = create_generation_task(
            db,
            user_id=user.id,
            learning_goal_id=goal_id,
            generation_options=_default_generation_payload(goal_id)["generation_options"],
        )
    task_id = created["task_id"]

    with TestingSessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        options = dict(task.generation_options)
    options["_frozen_plan"]["outline_hash"] = canonical_sha256({"tampered": True})

    # Unit level: replay verification fails closed with the exact reason.
    tampered_task = GenerationTask(
        user_id=1,
        status="running",
        generation_options=options,
    )
    with pytest.raises(ValueError, match="frozen_outline_hash_mismatch"):
        mock_orchestrator._frozen_outline_planning_output(tampered_task)

    # End to end: persist a mismatched snapshot and drive the pipeline; it
    # must terminate failed without producing a plan from tampered data.
    options["_frozen_plan"]["outline_hash"] = "0" * 64
    with TestingSessionLocal() as db:
        stored = db.get(GenerationTask, task_id)
        stored.generation_options = options
        db.commit()
    with TestingSessionLocal() as db:
        mock_orchestrator.run_generation_task(db, task_id=task_id)
        refreshed = db.get(GenerationTask, task_id)
    assert refreshed.status == "failed"


def test_anchor_normalization_matches_orchestrator_extraction():
    """Drift guard: service anchors equal the orchestrator projection.

    The outline hash covers exactly the Plan 1.1 anchor fields; the service
    normalization must stay a faithful projection of the orchestrator's
    chapter references or frozen-outline verification would drift.
    """

    plan = {
        "course_title": "t",
        "modules": [
            {
                "module_title": "模块一",
                "chapters": [
                    {
                        "chapter_id": "chapter-1-1",
                        "chapter_title": "章一",
                        "chapter_goal": "g1",
                        "key_points": ["a", "b"],
                        "difficulty": "入门",
                        "estimated_minutes": 40,
                    },
                    {
                        "chapter_title": "章二",
                        "chapter_goal": "g2",
                        "key_points": [],
                        "difficulty": None,
                        "estimated_minutes": None,
                    },
                ],
            },
            {
                "module_title": "模块二",
                "module_index": 5,
                "chapters": [
                    {
                        "chapter_index": 3,
                        "chapter_goal": "g3",
                        "key_points": ["c"],
                    }
                ],
            },
            "not-a-dict",
        ],
    }
    service_anchors = plan_chapter_anchors(plan)
    orchestrator_refs = mock_orchestrator._chapter_references(plan)
    assert service_anchors == [
        {field: ref[field] for field in service_anchors[0]}
        for ref in orchestrator_refs
    ]
