"""Contracts for the Stage 9-14 formal Provider acceptance coordinator.

The tests use only synthetic server-owned tasks and injected adapters.  They
must never construct a Provider client, a TTS client, or a holdout reader.
"""

from __future__ import annotations

from contextlib import contextmanager
import hashlib
import json
from types import SimpleNamespace

import pytest

from scripts import formal_provider_acceptance_runner as runner


CANDIDATE_SHA = "a" * 40
CONFIG_SHA = "b" * 64
RUNNER_SHA = "c" * 64
SESSION_ID = "formal-accept-aaaaaaaa-001"


class FakeDb:
    def __init__(self, tasks: dict[int, object]) -> None:
        self.tasks = tasks
        self.commits = 0
        self.rollbacks = 0

    def get(self, _model: object, task_id: int) -> object | None:
        return self.tasks.get(task_id)

    def commit(self) -> None:
        self.commits += 1

    def rollback(self) -> None:
        self.rollbacks += 1

    @contextmanager
    def begin(self):
        yield self


class CommitAwareDb(FakeDb):
    def __init__(self, tasks: dict[int, object], events: list[str]) -> None:
        super().__init__(tasks)
        self.events = events

    def commit(self) -> None:
        super().commit()
        self.events.append("target_commit")


def _task(*, task_id: int, persona: str) -> SimpleNamespace:
    course_id = task_id + 1000
    return SimpleNamespace(
        id=task_id,
        test_persona=persona,
        user_id=task_id + 100,
        learning_goal_id=task_id + 200,
        status="created",
        result_course_id=course_id,
        request_fingerprint=f"{task_id:x}".rjust(64, "0"),
        provider_request_count=0,
        provider_request_limit=48,
        model_repair_count=0,
        model_repair_limit=0,
        generation_options={
            "generation_mode": "full",
            "course_variant": "formal",
            "is_preview": False,
            "_task_meta": {
                "execution_mode": "live",
                "profile_source": "diagnosed",
            },
        },
    )


def _raw_plan(tasks: list[SimpleNamespace]) -> dict[str, object]:
    return {
        "contract_version": runner.FORMAL_PROVIDER_ACCEPTANCE_PLAN_CONTRACT,
        "candidate_sha": CANDIDATE_SHA,
        "candidate_branch": "codex/formal-delivery-preprod",
        "session_id": SESSION_ID,
        "run_id": "formal-provider-accept-aaaaaaaa-001",
        "runner_sha256": RUNNER_SHA,
        "contract_sha256": runner.FORMAL_PROVIDER_ACCEPTANCE_CONTRACT_SHA256,
        "config_sha256": CONFIG_SHA,
        "budget_limit_cny_micros": 80_000_000,
        "max_physical_dispatches": 160,
        "persona_tasks": [
            {
                "persona": task.test_persona,
                "task_id": task.id,
                "task_contract_sha256": runner.formal_task_contract_sha256(task),
            }
            for task in tasks
        ],
    }


def _tasks() -> list[SimpleNamespace]:
    return [
        _task(task_id=11, persona="beginner"),
        _task(task_id=12, persona="backend_developer"),
        _task(task_id=13, persona="knowledge_operator"),
    ]


def _server_bundle_adapters(tasks, events: list[str] | None = None):
    by_task = {task.id: task for task in tasks}
    bound: dict[str, SimpleNamespace] = {}

    def bind_bundle(
        _db,
        *,
        reservation_id,
        targets,
    ):
        assert reservation_id.startswith("reservation-")
        assert targets == [
            {"persona": persona, "generation_task_id": task.id}
            for persona, task in zip(runner.REQUIRED_PERSONAS, tasks, strict=True)
        ]
        if events is not None:
            events.append("bind_bundle")
        for target in targets:
            persona = target["persona"]
            generation_task_id = target["generation_task_id"]
            task = by_task[generation_task_id]
            bound[persona] = SimpleNamespace(
                persona=persona,
                generation_task_id=generation_task_id,
                learner_profile_id=generation_task_id + 300,
                course_id=task.result_course_id,
                course_knowledge_binding_id=generation_task_id + 400,
                candidate_sha=CANDIDATE_SHA,
                data_scope="formal",
                bundle_id="bundle-server-derived-001",
                binding_sha256=f"{generation_task_id:x}".rjust(64, "0"),
            )
        return dict(bound)

    def assert_bundle(_db, *, reservation_id):
        assert reservation_id.startswith("reservation-")
        if events is not None:
            events.append("assert_bundle")
        return dict(bound)

    return bind_bundle, assert_bundle


def _server_target_preparer(tasks, events: list[str] | None = None):
    """Synthetic server-owned target preparation; it sees IDs only."""

    def prepare(_db, *, targets):
        assert targets == [
            {"persona": persona, "generation_task_id": task.id}
            for persona, task in zip(runner.REQUIRED_PERSONAS, tasks, strict=True)
        ]
        if events is not None:
            events.append("target_prepare")
        return None

    return prepare


def _coordinator_preflight_authorizer(tasks, events: list[str] | None = None):
    """Synthetic stand-in for the coordinator's durable 1620 receipt writer."""

    expected_targets = [
        {"persona": persona, "generation_task_id": task.id}
        for persona, task in zip(runner.REQUIRED_PERSONAS, tasks, strict=True)
    ]

    def authorize(
        _db,
        *,
        candidate_sha,
        candidate_branch,
        session_id,
        run_id,
        runner_sha256,
        contract_sha256,
        config_sha256,
        budget_limit_cny_micros,
        logical_dispatch_limit,
        physical_dispatch_limit,
        targets,
    ):
        assert candidate_sha == CANDIDATE_SHA
        assert candidate_branch == "codex/formal-delivery-preprod"
        assert session_id == SESSION_ID
        assert run_id == "formal-provider-accept-aaaaaaaa-001"
        assert runner_sha256 == RUNNER_SHA
        assert contract_sha256 == runner.FORMAL_PROVIDER_ACCEPTANCE_CONTRACT_SHA256
        assert config_sha256 == CONFIG_SHA
        assert budget_limit_cny_micros >= 1
        assert logical_dispatch_limit == physical_dispatch_limit
        assert targets == expected_targets
        if events is not None:
            events.append("coordinator_preflight")
        # This is an opaque server-issued receipt ID.  It is neither a plan
        # field nor any course/profile/KB authority selected by a caller.
        return {"preflight_authorization_id": "formal-preflight-001"}

    return authorize


def _unexpected_session_failer(*_args, **_kwargs):
    pytest.fail("this path has a verifiable result and must seal through complete")


def _unexpected_terminal_resolver(*_args, **_kwargs):
    pytest.fail("a successful synthetic terminal write must not need resolution")


def _outcome(*, task: SimpleNamespace, persona: str) -> dict[str, object]:
    return {
        "task_id": task.id,
        "result_course_id": int(task.result_course_id or 0),
        "source_summary": {
            "content_source": "real_llm",
            "execution_mode": "live",
            "output_complete": True,
            "fallback_used": False,
            "seed_involved": False,
            "synthetic_trace": False,
            "retry_count": 0,
            # This canary proves the runner retains a hash, never the source
            # summary or any raw Provider content.
            "raw_prompt_canary": "DO_NOT_RETAIN_FORMAL_PROVIDER_CONTENT",
        },
        "actual_cost_cny_micros": 1_000_000,
        "logical_dispatches": 12,
        "physical_dispatches": 12,
        "persona": persona,
    }


class SuccessfulPromotionGateway:
    def __init__(self, events: list[str]) -> None:
        self.events = events

    def prepare(self, _db, *, plan, outcomes, reservation):
        self.events.append("promotion_prepare")
        assert plan["session_id"] == SESSION_ID
        assert reservation["reservation_id"] == "reservation-001"
        assert len(outcomes) == 3
        return {
            "promotion_plan_sha256": "d" * 64,
            "persona_verifications": {
                item["persona"]: {
                    "schema_passed": True,
                    "typed_blocks_verified": True,
                    "scene_action_verified": True,
                    "multi_agent_verified": True,
                    "learning_projection_verified": True,
                    "formal_gate_artifact_count": 1,
                }
                for item in outcomes
            },
        }

    def after_seal(self, _db, *, formal_run, plan, prepared, outcomes):
        self.events.append("promotion_after_seal")
        assert formal_run.id == 71
        assert plan["session_id"] == SESSION_ID
        assert prepared["promotion_plan_sha256"] == "d" * 64
        assert len(outcomes) == 3
        return {"promotion_receipt_sha256": "e" * 64}


def test_zero_dispatch_preflight_is_plan_only_and_rejects_content_bearing_input() -> None:
    tasks = _tasks()
    raw_plan = _raw_plan(tasks)
    raw_plan["persona_tasks"] = list(reversed(raw_plan["persona_tasks"]))
    plan = runner.parse_formal_provider_acceptance_plan(raw_plan)

    summary = runner.zero_dispatch_preflight(plan)

    assert summary == {
        "candidate_branch": "codex/formal-delivery-preprod",
        "candidate_sha": CANDIDATE_SHA,
        "contract_version": runner.FORMAL_PROVIDER_ACCEPTANCE_PLAN_CONTRACT,
        "http_dispatches": 0,
        "mode": "zero_dispatch",
        "persona_task_ids": {
            "backend_developer": 12,
            "beginner": 11,
            "knowledge_operator": 13,
        },
        "provider_dispatches": 0,
        "run_id": "formal-provider-accept-aaaaaaaa-001",
        "session_id": SESSION_ID,
        "status": "METADATA_VALID_NOT_AUTHORIZED",
        "provider_authorized": False,
        "live_reservation_authorized": False,
        "authorization_required": "formal_delivery_coordinator_preflight",
        "tts_dispatches": 0,
        "v2_reads": 0,
    }

    unsafe = _raw_plan(tasks)
    unsafe["prompt"] = "must never be accepted"
    with pytest.raises(runner.FormalProviderPlanError, match="plan_fields_invalid"):
        runner.parse_formal_provider_acceptance_plan(unsafe)

    unsafe_binding = _raw_plan(tasks)
    unsafe_binding["persona_tasks"][0]["course_id"] = 1011
    with pytest.raises(runner.FormalProviderPlanError, match="persona_task_fields_invalid"):
        runner.parse_formal_provider_acceptance_plan(unsafe_binding)

    unsafe_authorization = _raw_plan(tasks)
    unsafe_authorization["preflight_authorization_id"] = "forged-from-plan"
    with pytest.raises(runner.FormalProviderPlanError, match="plan_fields_invalid"):
        runner.parse_formal_provider_acceptance_plan(unsafe_authorization)


def test_default_cli_plan_parse_never_grants_provider_authorization(
    tmp_path,
    capsys,
    monkeypatch,
) -> None:
    """A metadata file can be parsed, but cannot cause a live dispatch."""

    plan_path = tmp_path / "formal-provider-plan.json"
    plan_path.write_text(json.dumps(_raw_plan(_tasks())), encoding="utf-8")
    monkeypatch.setattr(
        runner,
        "execute_live_formal_provider_acceptance",
        lambda *_args, **_kwargs: pytest.fail("default CLI must not execute Provider work"),
    )

    assert runner.main(["--plan", str(plan_path)]) == 0
    payload = json.loads(capsys.readouterr().out)
    assert payload["status"] == "METADATA_VALID_NOT_AUTHORIZED"
    assert payload["provider_authorized"] is False
    assert payload["live_reservation_authorized"] is False
    assert payload["provider_dispatches"] == 0
    assert payload["http_dispatches"] == 0


def _formal_execution_settings(**overrides: object) -> SimpleNamespace:
    values: dict[str, object] = {
        "app_env": "production",
        "llm_enabled": True,
        "llm_provider": "openai_compatible",
        "llm_base_url": "https://provider.example.test/v1",
        "llm_model": "formal-model-v1",
        "llm_max_attempts": 1,
        "llm_task_max_provider_requests": 48,
        "llm_task_max_model_repairs": 0,
        "embedding_provider": "none",
        "knowledge_retrieval_mode": "keyword",
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_formal_execution_config_hash_is_pure_secret_free_and_stable_for_equivalent_settings() -> None:
    live_settings = _formal_execution_settings()
    preflight_payload = runner.formal_execution_config_payload_from_settings(live_settings)
    equivalent_live_payload = runner.formal_execution_config_payload_from_settings(
        _formal_execution_settings()
    )

    assert set(preflight_payload) == runner.FORMAL_EXECUTION_CONFIG_FIELDS
    assert preflight_payload["contract_version"] == runner.FORMAL_EXECUTION_CONFIG_CONTRACT
    assert preflight_payload["llm_base_url_sha256"] == hashlib.sha256(
        b"https://provider.example.test/v1"
    ).hexdigest()
    assert "llm_base_url" not in preflight_payload
    assert "llm_api_key" not in preflight_payload
    assert runner.formal_execution_config_sha256(preflight_payload) == (
        runner.formal_execution_config_sha256(equivalent_live_payload)
    )

    raw_url_payload = {
        **preflight_payload,
        "llm_base_url": "https://must-not-be-persisted.example.test",
    }
    with pytest.raises(runner.FormalProviderPlanError, match="formal_execution_config_fields_invalid"):
        runner.formal_execution_config_sha256(raw_url_payload)

    with pytest.raises(runner.FormalProviderPlanError, match="formal_execution_config_contract_invalid"):
        runner.formal_execution_config_sha256(
            {**preflight_payload, "contract_version": "untrusted-config.v0"}
        )


@pytest.mark.parametrize(
    ("field", "replacement"),
    [
        ("app_env", "staging"),
        ("llm_enabled", False),
        ("llm_provider", "ollama"),
        ("llm_base_url_sha256", "f" * 64),
        ("llm_model", "formal-model-v2"),
        ("llm_max_attempts", 2),
        ("llm_task_max_provider_requests", 47),
        ("llm_task_max_model_repairs", 1),
        ("embedding_provider", "local_bge"),
        ("knowledge_retrieval_mode", "hybrid"),
    ],
)
def test_formal_execution_config_hash_changes_for_every_attested_value_drift(
    field,
    replacement,
) -> None:
    baseline = runner.formal_execution_config_payload_from_settings(_formal_execution_settings())
    drifted = {**baseline, field: replacement}

    assert runner.formal_execution_config_sha256(drifted) != (
        runner.formal_execution_config_sha256(baseline)
    )


def test_cli_live_flag_cannot_bypass_formal_coordinator_authorization(
    tmp_path,
    capsys,
    monkeypatch,
) -> None:
    """``--live`` alone is not a Provider authorization or DB reservation permit."""

    from app.db import session as app_db_session

    class NoopSession:
        def __enter__(self):
            return FakeDb({})

        def __exit__(self, *_args):
            return False

    plan_path = tmp_path / "formal-provider-plan.json"
    plan_path.write_text(json.dumps(_raw_plan(_tasks())), encoding="utf-8")
    monkeypatch.setattr(app_db_session, "SessionLocal", lambda: NoopSession())
    monkeypatch.setattr(
        runner,
        "execute_live_formal_provider_acceptance",
        lambda *_args, **_kwargs: pytest.fail("CLI --live must not self-authorize"),
    )

    assert runner.main(["--plan", str(plan_path), "--live"]) == 2
    payload = json.loads(capsys.readouterr().out)
    assert payload == {
        "status": "BLOCKED",
        "error": "formal_coordinator_authorization_required",
    }


def test_live_runner_requires_coordinator_authorization_before_target_or_reservation() -> None:
    """Injected task/lease adapters cannot stand in for coordinator authority."""

    tasks = _tasks()
    plan = runner.parse_formal_provider_acceptance_plan(_raw_plan(tasks))
    events: list[str] = []

    with pytest.raises(
        runner.FormalProviderAcceptanceBlocked,
        match="formal_coordinator_authorization_required",
    ):
        runner.execute_live_formal_provider_acceptance(
            FakeDb({task.id: task for task in tasks}),
            plan=plan,
            current_candidate_sha=CANDIDATE_SHA,
            current_runner_sha256=RUNNER_SHA,
            current_config_sha256=CONFIG_SHA,
            target_preparer=lambda *_args, **_kwargs: events.append("target_prepare"),
            session_reserver=lambda *_args, **_kwargs: events.append("reserve"),
            session_completer=lambda *_args, **_kwargs: events.append("complete"),
            session_failer=lambda *_args, **_kwargs: events.append("fail"),
            session_terminal_resolver=lambda *_args, **_kwargs: events.append("resolve"),
            task_claimer=lambda *_args, **_kwargs: events.append("claim"),
            task_executor=lambda *_args, **_kwargs: events.append("execute"),
            task_bundle_binder=lambda *_args, **_kwargs: {},
            persona_bundle_assertor=lambda *_args, **_kwargs: {},
            task_precondition_validator=lambda *_args, **_kwargs: None,
            completion_validator=lambda *_args, **_kwargs: None,
            task_result_reader=lambda *_args, **_kwargs: {},
            promotion_gateway=SuccessfulPromotionGateway(events),
        )

    assert events == []


def test_live_runner_rejects_nonopaque_authorizer_result_before_reservation() -> None:
    """The runner carries an ID only; it never trusts an injected authority blob."""

    tasks = _tasks()
    plan = runner.parse_formal_provider_acceptance_plan(_raw_plan(tasks))
    events: list[str] = []

    with pytest.raises(
        runner.FormalProviderAcceptanceBlocked,
        match="formal_preflight_authorization_invalid",
    ):
        runner.execute_live_formal_provider_acceptance(
            FakeDb({task.id: task for task in tasks}),
            plan=plan,
            current_candidate_sha=CANDIDATE_SHA,
            current_runner_sha256=RUNNER_SHA,
            current_config_sha256=CONFIG_SHA,
            preflight_authorizer=lambda *_args, **_kwargs: {
                "preflight_authorization_id": "formal-preflight-001",
                "candidate_sha": CANDIDATE_SHA,
            },
            target_preparer=lambda *_args, **_kwargs: events.append("target_prepare"),
            session_reserver=lambda *_args, **_kwargs: pytest.fail(
                "invalid coordinator receipt must not reserve a session"
            ),
            session_completer=lambda *_args, **_kwargs: events.append("complete"),
            session_failer=lambda *_args, **_kwargs: events.append("fail"),
            session_terminal_resolver=lambda *_args, **_kwargs: events.append("resolve"),
            task_claimer=lambda *_args, **_kwargs: events.append("claim"),
            task_executor=lambda *_args, **_kwargs: events.append("execute"),
            task_bundle_binder=lambda *_args, **_kwargs: {},
            persona_bundle_assertor=lambda *_args, **_kwargs: {},
            task_precondition_validator=lambda *_args, **_kwargs: None,
            completion_validator=lambda *_args, **_kwargs: None,
            task_result_reader=lambda *_args, **_kwargs: {},
            promotion_gateway=SuccessfulPromotionGateway(events),
        )

    assert events == ["target_prepare"]


def test_live_runner_seals_pass_only_after_all_personas_and_after_seal_promotion() -> None:
    tasks = _tasks()
    events: list[str] = []
    db = CommitAwareDb({task.id: task for task in tasks}, events)
    plan = runner.parse_formal_provider_acceptance_plan(_raw_plan(tasks))
    terminal_calls: list[dict[str, object]] = []
    task_bundle_binder, bundle_assertor = _server_bundle_adapters(tasks, events)

    def reserve(_db, *, plan, preflight_authorization_id):
        assert events == ["target_prepare", "target_commit", "coordinator_preflight"]
        assert preflight_authorization_id == "formal-preflight-001"
        events.append("reserve")
        assert plan["session_id"] == SESSION_ID
        return {"reservation_id": "reservation-001", "execution_ticket": "secret-ticket"}

    def claim(_db, *, task_id, worker_owner):
        events.append(f"claim:{task_id}")
        assert worker_owner.startswith("formal-provider-acceptance:")
        return {"guard_task_id": task_id}

    def execute(_db, *, task_id, runtime_guard, reservation_id, persona):
        events.append(f"execute:{task_id}")
        assert runtime_guard == {"guard_task_id": task_id}
        assert reservation_id == "reservation-001"
        assert persona in runner.REQUIRED_PERSONAS
        task = db.tasks[task_id]
        task.status = "completed"
        task.result_course_id = task_id + 1000
        task.provider_request_count = 12
        return task

    def complete(_db, *, reservation, status, report, reason_code, after_seal_hook):
        events.append(f"complete:{status}")
        terminal_calls.append(
            {
                "reservation": reservation,
                "status": status,
                "report": report,
                "reason_code": reason_code,
            }
        )
        formal_run = SimpleNamespace(id=71, status=status)
        if after_seal_hook is not None:
            after_seal_hook(_db, formal_run)
        return formal_run

    summary = runner.execute_live_formal_provider_acceptance(
        db,
        plan=plan,
        current_candidate_sha=CANDIDATE_SHA,
        current_runner_sha256=RUNNER_SHA,
        current_config_sha256=CONFIG_SHA,
        preflight_authorizer=_coordinator_preflight_authorizer(tasks, events),
        target_preparer=_server_target_preparer(tasks, events),
        session_reserver=reserve,
        session_completer=complete,
        session_failer=_unexpected_session_failer,
        session_terminal_resolver=_unexpected_terminal_resolver,
        task_claimer=claim,
        task_executor=execute,
        task_bundle_binder=task_bundle_binder,
        persona_bundle_assertor=bundle_assertor,
        task_precondition_validator=lambda task, **_: None,
        completion_validator=lambda summary: None,
        task_result_reader=lambda _db, *, task, persona, **_: _outcome(
            task=task, persona=persona
        ),
        promotion_gateway=SuccessfulPromotionGateway(events),
    )

    assert summary["status"] == "SEALED_PASS"
    assert summary["actual_cost_cny_micros"] == 3_000_000
    assert summary["physical_dispatches"] == 36
    assert terminal_calls[0]["status"] == "SEALED_PASS"
    assert terminal_calls[0]["reason_code"] is None
    assert events == [
        "target_prepare",
        "target_commit",
        "coordinator_preflight",
        "reserve",
        "bind_bundle",
        "assert_bundle",
        "claim:11",
        "execute:11",
        "claim:12",
        "execute:12",
        "claim:13",
        "execute:13",
        "promotion_prepare",
        "complete:SEALED_PASS",
        "promotion_after_seal",
    ]
    serialized = runner.canonical_json_bytes(summary).decode("utf-8")
    assert "DO_NOT_RETAIN_FORMAL_PROVIDER_CONTENT" not in serialized
    assert "secret-ticket" not in serialized


def test_live_runner_records_one_sealed_fail_without_retry_on_fallback() -> None:
    tasks = _tasks()
    db = FakeDb({task.id: task for task in tasks})
    plan = runner.parse_formal_provider_acceptance_plan(_raw_plan(tasks))
    executor_calls: list[int] = []
    terminal_calls: list[dict[str, object]] = []
    task_bundle_binder, bundle_assertor = _server_bundle_adapters(tasks)

    def execute(_db, *, task_id, runtime_guard, reservation_id, persona):
        del runtime_guard
        assert reservation_id == "reservation-002"
        assert persona in runner.REQUIRED_PERSONAS
        executor_calls.append(task_id)
        task = db.tasks[task_id]
        task.status = "completed"
        task.result_course_id = task_id + 1000
        task.provider_request_count = 1
        return task

    def complete(_db, *, reservation, status, report, reason_code, after_seal_hook):
        assert after_seal_hook is None
        terminal_calls.append(
            {
                "reservation": reservation,
                "status": status,
                "report": report,
                "reason_code": reason_code,
            }
        )
        return SimpleNamespace(id=72, status=status)

    def reject_fallback(source_summary):
        if source_summary["fallback_used"]:
            raise runner.FormalProviderAcceptanceBlocked(
                "formal_generation_fallback_observed"
            )

    def fallback_outcome(_db, *, task, persona, **_):
        result = _outcome(task=task, persona=persona)
        result["source_summary"] = {
            **result["source_summary"],
            "fallback_used": True,
        }
        result["logical_dispatches"] = 1
        result["physical_dispatches"] = 1
        return result

    summary = runner.execute_live_formal_provider_acceptance(
        db,
        plan=plan,
        current_candidate_sha=CANDIDATE_SHA,
        current_runner_sha256=RUNNER_SHA,
        current_config_sha256=CONFIG_SHA,
        preflight_authorizer=_coordinator_preflight_authorizer(tasks),
        target_preparer=_server_target_preparer(tasks),
        session_reserver=lambda _db, *, plan, preflight_authorization_id: {
            "reservation_id": "reservation-002",
            "execution_ticket": "secret-ticket",
        },
        session_completer=complete,
        session_failer=_unexpected_session_failer,
        session_terminal_resolver=_unexpected_terminal_resolver,
        task_claimer=lambda _db, *, task_id, worker_owner: {"task_id": task_id},
        task_executor=execute,
        task_bundle_binder=task_bundle_binder,
        persona_bundle_assertor=bundle_assertor,
        task_precondition_validator=lambda task, **_: None,
        completion_validator=reject_fallback,
        task_result_reader=fallback_outcome,
        promotion_gateway=SuccessfulPromotionGateway([]),
    )

    assert summary["status"] == "SEALED_FAIL"
    assert summary["failure_reason"] == "formal_generation_fallback_observed"
    assert executor_calls == [11]
    assert terminal_calls[0]["status"] == "SEALED_FAIL"
    assert terminal_calls[0]["reason_code"] == "formal_generation_fallback_observed"


def test_live_runner_binds_and_verifies_the_complete_server_bundle_before_any_claim() -> None:
    """A mismatched durable binding must stop before a Provider lease/dispatch."""

    tasks = _tasks()
    db = FakeDb({task.id: task for task in tasks})
    plan = runner.parse_formal_provider_acceptance_plan(_raw_plan(tasks))
    failure_calls: list[dict[str, object]] = []
    bind_events: list[str] = []
    task_bundle_binder, valid_bundle_assertor = _server_bundle_adapters(tasks, bind_events)

    def mismatched_bundle(_db, *, reservation_id):
        bundle = valid_bundle_assertor(_db, reservation_id=reservation_id)
        bundle["knowledge_operator"] = SimpleNamespace(
            **{
                **vars(bundle["knowledge_operator"]),
                "course_id": 999_999,
            }
        )
        return bundle

    def fail(_db, *, reservation, report, reason_code):
        failure_calls.append(
            {
                "reservation": reservation,
                "report": report,
                "reason_code": reason_code,
            }
        )
        return {
            "reservation_id": reservation["reservation_id"],
            "terminal_status": "FAILED",
            "reason_code": reason_code,
            "formal_acceptance_run_id": None,
        }

    summary = runner.execute_live_formal_provider_acceptance(
        db,
        plan=plan,
        current_candidate_sha=CANDIDATE_SHA,
        current_runner_sha256=RUNNER_SHA,
        current_config_sha256=CONFIG_SHA,
        preflight_authorizer=_coordinator_preflight_authorizer(tasks, bind_events),
        target_preparer=_server_target_preparer(tasks, bind_events),
        session_reserver=lambda _db, *, plan, preflight_authorization_id: {
            "reservation_id": "reservation-binding-mismatch",
            "execution_ticket": "secret-ticket",
        },
        session_completer=lambda *_args, **_kwargs: pytest.fail(
            "a pre-dispatch binding failure cannot fabricate a formal run"
        ),
        session_failer=fail,
        session_terminal_resolver=_unexpected_terminal_resolver,
        task_claimer=lambda *_args, **_kwargs: pytest.fail(
            "the full durable persona bundle must be verified before a lease"
        ),
        task_executor=lambda *_args, **_kwargs: pytest.fail(
            "a binding mismatch must not dispatch a Provider"
        ),
        task_bundle_binder=task_bundle_binder,
        persona_bundle_assertor=mismatched_bundle,
        task_precondition_validator=lambda task, **_: None,
        completion_validator=lambda summary: None,
        task_result_reader=lambda *_args, **_kwargs: pytest.fail(
            "a binding mismatch must not read a result"
        ),
        promotion_gateway=SuccessfulPromotionGateway([]),
    )

    assert bind_events == [
        "target_prepare",
        "coordinator_preflight",
        "bind_bundle",
        "assert_bundle",
    ]
    assert summary["status"] == "SEALED_FAIL"
    assert summary["failure_reason"] == "formal_session_task_course_binding_mismatch"
    assert len(failure_calls) == 1
    assert failure_calls[0]["reason_code"] == "formal_session_task_course_binding_mismatch"


def test_target_preparation_commit_failure_blocks_before_reservation_or_dispatch() -> None:
    class CommitFailDb(FakeDb):
        def commit(self) -> None:
            raise RuntimeError("synthetic commit failure")

    tasks = _tasks()
    db = CommitFailDb({task.id: task for task in tasks})
    plan = runner.parse_formal_provider_acceptance_plan(_raw_plan(tasks))
    task_bundle_binder, bundle_assertor = _server_bundle_adapters(tasks)

    with pytest.raises(
        runner.FormalProviderAcceptanceBlocked,
        match="formal_generation_target_preparation_failed",
    ):
        runner.execute_live_formal_provider_acceptance(
            db,
            plan=plan,
            current_candidate_sha=CANDIDATE_SHA,
            current_runner_sha256=RUNNER_SHA,
            current_config_sha256=CONFIG_SHA,
            preflight_authorizer=_coordinator_preflight_authorizer(tasks),
            target_preparer=_server_target_preparer(tasks),
            session_reserver=lambda *_args, **_kwargs: pytest.fail(
                "uncommitted targets cannot enter reservation"
            ),
            session_completer=lambda *_args, **_kwargs: pytest.fail(
                "uncommitted targets cannot seal a run"
            ),
            session_failer=_unexpected_session_failer,
            session_terminal_resolver=_unexpected_terminal_resolver,
            task_claimer=lambda *_args, **_kwargs: pytest.fail(
                "uncommitted targets cannot claim a task"
            ),
            task_executor=lambda *_args, **_kwargs: pytest.fail(
                "uncommitted targets cannot dispatch a Provider"
            ),
            task_bundle_binder=task_bundle_binder,
            persona_bundle_assertor=bundle_assertor,
            task_precondition_validator=lambda task, **_: None,
            completion_validator=lambda summary: None,
            task_result_reader=lambda *_args, **_kwargs: pytest.fail(
                "uncommitted targets cannot read a result"
            ),
            promotion_gateway=SuccessfulPromotionGateway([]),
        )

    assert db.rollbacks == 1


def test_terminal_resolver_prevents_ticket_replay_after_promotion_hook_failure() -> None:
    class PromotionHookFailure(SuccessfulPromotionGateway):
        def after_seal(self, _db, *, formal_run, plan, prepared, outcomes):
            del _db, formal_run, plan, prepared, outcomes
            self.events.append("promotion_after_seal_failed")
            raise RuntimeError("synthetic promotion failure")

    tasks = _tasks()
    db = FakeDb({task.id: task for task in tasks})
    plan = runner.parse_formal_provider_acceptance_plan(_raw_plan(tasks))
    events: list[str] = []
    task_bundle_binder, bundle_assertor = _server_bundle_adapters(tasks, events)
    complete_calls: list[str] = []
    resolve_calls: list[str] = []

    def execute(_db, *, task_id, runtime_guard, reservation_id, persona):
        del runtime_guard
        assert reservation_id == "reservation-001"
        assert persona in runner.REQUIRED_PERSONAS
        task = db.tasks[task_id]
        task.status = "completed"
        task.provider_request_count = 12
        return task

    def complete(_db, *, reservation, status, report, reason_code, after_seal_hook):
        del report, reason_code
        complete_calls.append(status)
        assert reservation["reservation_id"] == "reservation-001"
        assert status == "SEALED_PASS"
        assert after_seal_hook is not None
        after_seal_hook(_db, SimpleNamespace(id=77, status="SEALED_PASS"))
        raise AssertionError("the failed hook must interrupt the first terminal write")

    def resolve(_db, *, reservation_id):
        resolve_calls.append(reservation_id)
        return {
            "reservation_id": reservation_id,
            "terminal_status": "FAILED",
            "reason_code": "promotion_failed",
            "formal_acceptance_run_id": None,
        }

    summary = runner.execute_live_formal_provider_acceptance(
        db,
        plan=plan,
        current_candidate_sha=CANDIDATE_SHA,
        current_runner_sha256=RUNNER_SHA,
        current_config_sha256=CONFIG_SHA,
        preflight_authorizer=_coordinator_preflight_authorizer(tasks, events),
        target_preparer=_server_target_preparer(tasks, events),
        session_reserver=lambda _db, *, plan, preflight_authorization_id: {
            "reservation_id": "reservation-001",
            "execution_ticket": "secret-ticket",
        },
        session_completer=complete,
        session_failer=lambda *_args, **_kwargs: pytest.fail(
            "a consumed promotion ticket must never be replayed through fail"
        ),
        session_terminal_resolver=resolve,
        task_claimer=lambda _db, *, task_id, worker_owner: {"task_id": task_id},
        task_executor=execute,
        task_bundle_binder=task_bundle_binder,
        persona_bundle_assertor=bundle_assertor,
        task_precondition_validator=lambda task, **_: None,
        completion_validator=lambda summary: None,
        task_result_reader=lambda _db, *, task, persona, **_: _outcome(
            task=task, persona=persona
        ),
        promotion_gateway=PromotionHookFailure(events),
    )

    assert complete_calls == ["SEALED_PASS"]
    assert resolve_calls == ["reservation-001"]
    assert summary["status"] == "SEALED_FAIL"
    assert summary["failure_reason"] == "formal_promotion_transaction_failed"
    assert summary["terminal_status"] == "FAILED"
    assert summary["formal_acceptance_run_id"] is None


def test_non_real_provider_receipt_uses_no_run_terminal_and_records_dispatch_delta() -> None:
    tasks = _tasks()
    db = FakeDb({task.id: task for task in tasks})
    plan = runner.parse_formal_provider_acceptance_plan(_raw_plan(tasks))
    task_bundle_binder, bundle_assertor = _server_bundle_adapters(tasks)
    failure_calls: list[dict[str, object]] = []

    def execute(_db, *, task_id, runtime_guard, reservation_id, persona):
        del runtime_guard
        assert reservation_id == "reservation-non-real"
        assert persona == "beginner"
        task = db.tasks[task_id]
        task.status = "completed"
        task.provider_request_count = 1
        return task

    def non_real_outcome(_db, *, task, persona, **_):
        result = _outcome(task=task, persona=persona)
        result["source_summary"] = {
            **result["source_summary"],
            "content_source": "mock",
        }
        result["logical_dispatches"] = 1
        result["physical_dispatches"] = 1
        return result

    def fail(_db, *, reservation, report, reason_code):
        failure_calls.append(
            {
                "reservation": reservation,
                "report": report,
                "reason_code": reason_code,
            }
        )
        return {
            "reservation_id": reservation["reservation_id"],
            "terminal_status": "FAILED",
            "reason_code": reason_code,
            "formal_acceptance_run_id": None,
        }

    summary = runner.execute_live_formal_provider_acceptance(
        db,
        plan=plan,
        current_candidate_sha=CANDIDATE_SHA,
        current_runner_sha256=RUNNER_SHA,
        current_config_sha256=CONFIG_SHA,
        preflight_authorizer=_coordinator_preflight_authorizer(tasks),
        target_preparer=_server_target_preparer(tasks),
        session_reserver=lambda _db, *, plan, preflight_authorization_id: {
            "reservation_id": "reservation-non-real",
            "execution_ticket": "secret-ticket",
        },
        session_completer=lambda *_args, **_kwargs: pytest.fail(
            "a non-real provider receipt must not create a formal run"
        ),
        session_failer=fail,
        session_terminal_resolver=_unexpected_terminal_resolver,
        task_claimer=lambda _db, *, task_id, worker_owner: {"task_id": task_id},
        task_executor=execute,
        task_bundle_binder=task_bundle_binder,
        persona_bundle_assertor=bundle_assertor,
        task_precondition_validator=lambda task, **_: None,
        completion_validator=lambda summary: None,
        task_result_reader=non_real_outcome,
        promotion_gateway=SuccessfulPromotionGateway([]),
    )

    assert summary["status"] == "SEALED_FAIL"
    assert summary["failure_reason"] == "formal_generation_not_real_provider"
    assert summary["formal_acceptance_run_id"] is None
    assert summary["unreceipted_physical_dispatches"] == 1
    assert len(failure_calls) == 1
    assert failure_calls[0]["report"]["physical_dispatches"] == 1


@pytest.mark.parametrize(
    ("plan_change", "outcome_change", "expected_reason"),
    [
        (
            {"budget_limit_cny_micros": 1_500_000},
            {"actual_cost_cny_micros": 1_000_000},
            "formal_cost_budget_exceeded",
        ),
        (
            {"max_physical_dispatches": 20},
            {"physical_dispatches": 12, "logical_dispatches": 12},
            "formal_physical_dispatch_budget_exceeded",
        ),
    ],
)
def test_live_runner_stops_at_budget_or_physical_limit_without_a_third_retry(
    plan_change,
    outcome_change,
    expected_reason,
) -> None:
    tasks = _tasks()
    db = FakeDb({task.id: task for task in tasks})
    raw_plan = _raw_plan(tasks)
    raw_plan.update(plan_change)
    plan = runner.parse_formal_provider_acceptance_plan(raw_plan)
    executor_calls: list[int] = []
    terminal_calls: list[dict[str, object]] = []
    task_bundle_binder, bundle_assertor = _server_bundle_adapters(tasks)

    def execute(_db, *, task_id, runtime_guard, reservation_id, persona):
        del runtime_guard
        assert reservation_id == "reservation-limit"
        assert persona in runner.REQUIRED_PERSONAS
        executor_calls.append(task_id)
        task = db.tasks[task_id]
        task.status = "completed"
        task.result_course_id = task_id + 1000
        task.provider_request_count = 12
        return task

    def over_limit_outcome(_db, *, task, persona, **_):
        result = _outcome(task=task, persona=persona)
        result.update(outcome_change)
        return result

    def complete(_db, *, reservation, status, report, reason_code, after_seal_hook):
        assert after_seal_hook is None
        terminal_calls.append(
            {
                "reservation": reservation,
                "status": status,
                "report": report,
                "reason_code": reason_code,
            }
        )
        return SimpleNamespace(id=73, status=status)

    summary = runner.execute_live_formal_provider_acceptance(
        db,
        plan=plan,
        current_candidate_sha=CANDIDATE_SHA,
        current_runner_sha256=RUNNER_SHA,
        current_config_sha256=CONFIG_SHA,
        preflight_authorizer=_coordinator_preflight_authorizer(tasks),
        target_preparer=_server_target_preparer(tasks),
        session_reserver=lambda _db, *, plan, preflight_authorization_id: {
            "reservation_id": "reservation-limit",
            "execution_ticket": "secret-ticket",
        },
        session_completer=complete,
        session_failer=_unexpected_session_failer,
        session_terminal_resolver=_unexpected_terminal_resolver,
        task_claimer=lambda _db, *, task_id, worker_owner: {"task_id": task_id},
        task_executor=execute,
        task_bundle_binder=task_bundle_binder,
        persona_bundle_assertor=bundle_assertor,
        task_precondition_validator=lambda task, **_: None,
        completion_validator=lambda summary: None,
        task_result_reader=over_limit_outcome,
        promotion_gateway=SuccessfulPromotionGateway([]),
    )

    assert summary["status"] == "SEALED_FAIL"
    assert summary["failure_reason"] == expected_reason
    assert executor_calls == [11, 12]
    assert terminal_calls[0]["status"] == "SEALED_FAIL"
    assert terminal_calls[0]["reason_code"] == expected_reason


def test_live_runner_does_not_dispatch_when_durable_session_is_already_consumed() -> None:
    tasks = _tasks()
    plan = runner.parse_formal_provider_acceptance_plan(_raw_plan(tasks))
    task_bundle_binder, bundle_assertor = _server_bundle_adapters(tasks)

    def reject_second_reservation(_db, *, plan, preflight_authorization_id):
        assert plan["session_id"] == SESSION_ID
        assert preflight_authorization_id == "formal-preflight-001"
        raise runner.FormalProviderAcceptanceBlocked("formal_session_consumed")

    with pytest.raises(
        runner.FormalProviderAcceptanceBlocked,
        match="formal_session_consumed",
    ):
        runner.execute_live_formal_provider_acceptance(
            FakeDb({task.id: task for task in tasks}),
            plan=plan,
            current_candidate_sha=CANDIDATE_SHA,
            current_runner_sha256=RUNNER_SHA,
            current_config_sha256=CONFIG_SHA,
            preflight_authorizer=_coordinator_preflight_authorizer(tasks),
            target_preparer=_server_target_preparer(tasks),
            session_reserver=reject_second_reservation,
            session_completer=lambda *_args, **_kwargs: pytest.fail(
                "a consumed session cannot be terminalized again"
            ),
            session_failer=_unexpected_session_failer,
            session_terminal_resolver=_unexpected_terminal_resolver,
            task_claimer=lambda *_args, **_kwargs: pytest.fail(
                "a consumed session cannot claim a task"
            ),
            task_executor=lambda *_args, **_kwargs: pytest.fail(
                "a consumed session cannot dispatch a Provider"
            ),
            task_bundle_binder=task_bundle_binder,
            persona_bundle_assertor=bundle_assertor,
            task_precondition_validator=lambda task, **_: None,
            completion_validator=lambda summary: None,
            task_result_reader=lambda *_args, **_kwargs: pytest.fail(
                "a consumed session cannot read a result"
            ),
            promotion_gateway=SuccessfulPromotionGateway([]),
        )


def test_live_runner_fails_closed_before_reservation_when_adapters_are_missing(monkeypatch) -> None:
    tasks = _tasks()
    plan = runner.parse_formal_provider_acceptance_plan(_raw_plan(tasks))
    executor_called = False

    monkeypatch.setattr(runner, "_default_session_reserver", lambda: None)
    with pytest.raises(
        runner.FormalProviderAcceptanceBlocked,
        match="formal_session_reservation_unavailable",
    ):
        runner.execute_live_formal_provider_acceptance(
            FakeDb({task.id: task for task in tasks}),
            plan=plan,
            current_candidate_sha=CANDIDATE_SHA,
            current_runner_sha256=RUNNER_SHA,
            current_config_sha256=CONFIG_SHA,
            preflight_authorizer=_coordinator_preflight_authorizer(tasks),
            target_preparer=_server_target_preparer(tasks),
            task_executor=lambda *_args, **_kwargs: pytest.fail(
                "Provider execution must not be reachable"
            ),
            task_precondition_validator=lambda task, **_: None,
            task_result_reader=lambda *_args, **_kwargs: pytest.fail(
                "result reader must not be reached"
            ),
            promotion_gateway=SuccessfulPromotionGateway([]),
        )
    assert executor_called is False


def test_default_evidence_adapters_use_only_the_dedicated_provider_ticket_secret(
    monkeypatch,
) -> None:
    """The live adapter must not reuse the v2 signing key or expose its HMAC key."""

    from app.services import formal_evidence_service

    tasks = _tasks()
    plan = runner.parse_formal_provider_acceptance_plan(_raw_plan(tasks))
    dedicated_secret = "p" * 32
    captured: dict[str, object] = {}

    monkeypatch.setattr(
        runner,
        "_load_formal_provider_session_ticket_secret",
        lambda: dedicated_secret,
    )

    def reserve(_db, **kwargs):
        captured["reserve"] = kwargs
        return {
            "reservation_id": "reservation-default-adapter",
            "execution_ticket": "opaque-ticket",
            "reservation_sha256": "a" * 64,
            "expires_at_epoch": 1_800_000_000,
            "candidate_sha": CANDIDATE_SHA,
            "session_id": SESSION_ID,
            "run_kind": "provider_acceptance",
            "preflight_authorization_id": kwargs["preflight_authorization_id"],
        }

    def complete(_db, **kwargs):
        captured["complete"] = kwargs
        return SimpleNamespace(id=75, status=kwargs["status"])

    def fail(_db, **kwargs):
        captured["fail"] = kwargs
        return {
            "reservation_id": "reservation-default-adapter",
            "terminal_status": "FAILED",
            "reason_code": kwargs["reason_code"],
            "formal_acceptance_run_id": None,
        }

    def resolve(_db, **kwargs):
        captured["resolve"] = kwargs
        return {
            "reservation_id": kwargs["reservation_id"],
            "terminal_status": "FAILED",
            "reason_code": "promotion_failed",
            "formal_acceptance_run_id": None,
        }

    monkeypatch.setattr(formal_evidence_service, "reserve_formal_provider_session", reserve)
    monkeypatch.setattr(formal_evidence_service, "complete_formal_provider_session", complete)
    monkeypatch.setattr(formal_evidence_service, "fail_formal_provider_session", fail)
    monkeypatch.setattr(
        formal_evidence_service,
        "resolve_formal_provider_session_terminal",
        resolve,
    )

    reserver = runner._default_session_reserver()
    completer = runner._default_session_completer()
    failer = runner._default_session_failer()
    terminal_resolver = runner._default_session_terminal_resolver()
    assert reserver is not None
    assert completer is not None
    assert failer is not None
    assert terminal_resolver is not None
    reservation = runner._call_session_reserver(
        reserver,
        FakeDb({}),
        plan=plan,
        preflight_authorization_id="formal-preflight-001",
    )
    report = {
        "report_sha256": "f" * 64,
        "actual_cost_cny_micros": 3,
        "logical_dispatches": 4,
        "physical_dispatches": 4,
    }
    result = completer(
        FakeDb({}),
        reservation=reservation,
        status="SEALED_FAIL",
        report=report,
        reason_code="formal_generation_fallback_observed",
        after_seal_hook=None,
    )
    failed_terminal = runner._call_session_failer(
        failer,
        FakeDb({}),
        reservation=reservation,
        report=report,
        reason_code="formal_generation_fallback_observed",
    )
    resolved_terminal = runner._call_session_terminal_resolver(
        terminal_resolver,
        FakeDb({}),
        reservation=reservation,
    )

    assert result.status == "SEALED_FAIL"
    reserve_kwargs = captured["reserve"]
    complete_kwargs = captured["complete"]
    assert reserve_kwargs["ticket_secret"] == dedicated_secret
    assert reserve_kwargs["preflight_authorization_id"] == "formal-preflight-001"
    assert complete_kwargs["ticket_secret"] == dedicated_secret
    assert reserve_kwargs["run_kind"] == "provider_acceptance"
    assert reserve_kwargs["logical_dispatch_limit"] == plan["max_physical_dispatches"]
    assert complete_kwargs["execution_ticket"] == "opaque-ticket"
    assert complete_kwargs["report_sha256"] == "f" * 64
    assert complete_kwargs["actual_cost_cny_micros"] == 3
    assert complete_kwargs["logical_dispatches"] == 4
    assert complete_kwargs["physical_dispatches"] == 4
    fail_kwargs = captured["fail"]
    assert fail_kwargs["ticket_secret"] == dedicated_secret
    assert fail_kwargs["execution_ticket"] == "opaque-ticket"
    assert fail_kwargs["reason_code"] == "formal_generation_fallback_observed"
    assert failed_terminal["terminal_status"] == "FAILED"
    assert resolved_terminal["terminal_status"] == "FAILED"
    assert captured["resolve"] == {"reservation_id": "reservation-default-adapter"}
    assert reservation == {
        "reservation_id": "reservation-default-adapter",
        "execution_ticket": "opaque-ticket",
    }
