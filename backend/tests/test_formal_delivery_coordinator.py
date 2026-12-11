"""Offline contracts for the Stage 9-14 formal-delivery coordinator."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from scripts import formal_delivery_coordinator as coordinator


def _manifest(candidate_sha: str) -> dict[str, object]:
    return {
        "contract_version": "eduagent.formal-delivery.v3",
        "candidate_sha": candidate_sha,
        "candidate_branch": "codex/formal-delivery-preprod",
        "formal_base_release_hash": "a" * 64,
        "formal_base_authority_hash": "b" * 64,
        "formal_authority": {
            "knowledge_base_id": "formal-rag-kb",
            "knowledge_base_version": "v1",
            "index_version_id": 7,
        },
        "budgets": {
            "diagnostic_budget_cny_micros": 20_000_000,
            "diagnostic_max_physical_dispatches": 20,
            "acceptance_budget_cny_micros": 80_000_000,
            "acceptance_max_physical_dispatches": 160,
            "v2_budget_cny_micros": 100_000_000,
            "v2_max_physical_dispatches": 200,
        },
        "required_gate_kinds": [
            "knowledge_release",
            "provider_acceptance",
            "v2_holdout",
            "tts_acceptance",
            "deployment_acceptance",
        ],
    }


def _authority_facts() -> dict[str, object]:
    return {
        "formal_base_release_hash": "a" * 64,
        "formal_base_authority_hash": "b" * 64,
        "authority_valid": True,
        # This is a server-derived DB fact in the CLI path, never a client
        # supplied plan assertion.  A reused formal session is blocked before
        # any Provider transport can be constructed.
        "session_unused": True,
    }


def _formal_execution_config() -> dict[str, object]:
    """The secret-free, provider-enabled config frozen before live execution."""

    from scripts import formal_provider_acceptance_runner as provider_runner

    return {
        "contract_version": provider_runner.FORMAL_EXECUTION_CONFIG_CONTRACT,
        "app_env": "formal",
        "llm_enabled": True,
        "llm_provider": "openai_compatible",
        # The coordinator accepts only a public endpoint digest, never the
        # endpoint itself or a credential.
        "llm_base_url_sha256": "c" * 64,
        "llm_model": "formal-model-v1",
        "llm_max_attempts": 1,
        "llm_task_max_provider_requests": provider_runner.MAX_TASK_PHYSICAL_DISPATCHES,
        "llm_task_max_model_repairs": 0,
        "embedding_provider": "none",
        "knowledge_retrieval_mode": "keyword",
    }


def test_preflight_is_zero_dispatch_and_requires_disabled_provider(tmp_path: Path) -> None:
    candidate_sha = "1" * 40
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(_manifest(candidate_sha)), encoding="utf-8")

    summary = coordinator.build_preflight_summary(
        manifest_path=manifest_path,
        candidate_sha=candidate_sha,
        session_id="formal-diag-11111111-001",
        environment={"LLM_PROVIDER": "none", "EDUAGENT_BUILD_SHA": candidate_sha},
        git_facts={
            "branch": "codex/formal-delivery-preprod",
            "head_sha": candidate_sha,
            "clean": True,
        },
        migration_heads=["20260809_1700"],
        authority_facts=_authority_facts(),
        receipt_signing_key_ready=True,
        v2_execution_ticket_secret_ready=True,
        provider_session_ticket_secret_ready=True,
    )

    assert summary["status"] == "ready"
    assert summary["http_dispatches"] == 0
    assert summary["provider_enabled"] is False
    assert summary["candidate_sha"] == candidate_sha

    with pytest.raises(coordinator.FormalDeliveryPreflightError, match="provider_disabled"):
        coordinator.build_preflight_summary(
            manifest_path=manifest_path,
            candidate_sha=candidate_sha,
            session_id="formal-diag-11111111-001",
            environment={"LLM_PROVIDER": "openai_compatible", "EDUAGENT_BUILD_SHA": candidate_sha},
            git_facts={
                "branch": "codex/formal-delivery-preprod",
                "head_sha": candidate_sha,
                "clean": True,
            },
            migration_heads=["20260809_1700"],
            authority_facts=_authority_facts(),
            receipt_signing_key_ready=True,
            v2_execution_ticket_secret_ready=True,
            provider_session_ticket_secret_ready=True,
        )

    with pytest.raises(
        coordinator.FormalDeliveryPreflightError,
        match="embedding_disabled_required",
    ):
        coordinator.build_preflight_summary(
            manifest_path=manifest_path,
            candidate_sha=candidate_sha,
            session_id="formal-diag-11111111-001",
            environment={
                "LLM_PROVIDER": "none",
                "EMBEDDING_PROVIDER": "local_bge",
                "EDUAGENT_BUILD_SHA": candidate_sha,
            },
            git_facts={
                "branch": "codex/formal-delivery-preprod",
                "head_sha": candidate_sha,
                "clean": True,
            },
            migration_heads=["20260809_1700"],
            authority_facts=_authority_facts(),
            receipt_signing_key_ready=True,
            v2_execution_ticket_secret_ready=True,
            provider_session_ticket_secret_ready=True,
        )


def test_preflight_rejects_reused_or_wrong_candidate_session(tmp_path: Path) -> None:
    candidate_sha = "2" * 40
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(_manifest(candidate_sha)), encoding="utf-8")

    with pytest.raises(coordinator.FormalDeliveryPreflightError, match="candidate_sha"):
        coordinator.build_preflight_summary(
            manifest_path=manifest_path,
            candidate_sha="3" * 40,
            session_id="formal-diag-22222222-001",
            environment={"LLM_PROVIDER": "none", "EDUAGENT_BUILD_SHA": candidate_sha},
            git_facts={
                "branch": "codex/formal-delivery-preprod",
                "head_sha": candidate_sha,
                "clean": True,
            },
            migration_heads=["20260809_1700"],
            authority_facts=_authority_facts(),
            receipt_signing_key_ready=True,
            v2_execution_ticket_secret_ready=True,
            provider_session_ticket_secret_ready=True,
        )


@pytest.mark.parametrize(
    (
        "authority_facts",
        "receipt_signing_key_ready",
        "v2_execution_ticket_secret_ready",
        "provider_session_ticket_secret_ready",
        "error",
    ),
    [
        (
            {**_authority_facts(), "authority_valid": False},
            True,
            True,
            True,
            "formal_authority_invalid",
        ),
        (
            {**_authority_facts(), "formal_base_authority_hash": "c" * 64},
            True,
            True,
            True,
            "formal_base_authority_hash_mismatch",
        ),
        ({**_authority_facts(), "session_unused": False}, True, True, True, "session_consumed"),
        (_authority_facts(), False, True, True, "formal_v2_receipt_signing_key_unavailable"),
        (
            _authority_facts(),
            True,
            False,
            True,
            "formal_v2_execution_ticket_secret_unavailable",
        ),
        (
            _authority_facts(),
            True,
            True,
            False,
            "formal_provider_session_ticket_secret_unavailable",
        ),
    ],
)
def test_preflight_requires_current_build_server_authority_and_v2_receipt_key(
    tmp_path: Path,
    authority_facts: dict[str, object],
    receipt_signing_key_ready: bool,
    v2_execution_ticket_secret_ready: bool,
    provider_session_ticket_secret_ready: bool,
    error: str,
) -> None:
    candidate_sha = "4" * 40
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(_manifest(candidate_sha)), encoding="utf-8")

    with pytest.raises(coordinator.FormalDeliveryPreflightError, match=error):
        coordinator.build_preflight_summary(
            manifest_path=manifest_path,
            candidate_sha=candidate_sha,
            session_id="formal-diag-44444444-001",
            environment={"LLM_PROVIDER": "none", "EDUAGENT_BUILD_SHA": candidate_sha},
            git_facts={
                "branch": "codex/formal-delivery-preprod",
                "head_sha": candidate_sha,
                "clean": True,
            },
            migration_heads=["20260809_1700"],
            authority_facts=authority_facts,
            receipt_signing_key_ready=receipt_signing_key_ready,
            v2_execution_ticket_secret_ready=v2_execution_ticket_secret_ready,
            provider_session_ticket_secret_ready=provider_session_ticket_secret_ready,
        )

    with pytest.raises(coordinator.FormalDeliveryPreflightError, match="session_consumed"):
        coordinator.assert_session_unused(
            "formal-diag-22222222-001",
            consumed_sessions={"formal-diag-22222222-001"},
        )


def test_preflight_rejects_authority_facts_without_server_session_check(tmp_path: Path) -> None:
    candidate_sha = "5" * 40
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(_manifest(candidate_sha)), encoding="utf-8")

    facts = _authority_facts()
    facts.pop("session_unused")
    with pytest.raises(coordinator.FormalDeliveryPreflightError, match="session_authority_invalid"):
        coordinator.build_preflight_summary(
            manifest_path=manifest_path,
            candidate_sha=candidate_sha,
            session_id="formal-diag-55555555-001",
            environment={"LLM_PROVIDER": "none", "EDUAGENT_BUILD_SHA": candidate_sha},
            git_facts={
                "branch": "codex/formal-delivery-preprod",
                "head_sha": candidate_sha,
                "clean": True,
            },
            migration_heads=["20260809_1700"],
            authority_facts=facts,
            receipt_signing_key_ready=True,
            v2_execution_ticket_secret_ready=True,
            provider_session_ticket_secret_ready=True,
        )


def test_zero_dispatch_preflight_freezes_secret_free_live_execution_config(tmp_path: Path) -> None:
    """The formal execution hash must not be derived from ``LLM_PROVIDER=none``."""

    from scripts import formal_provider_acceptance_runner as provider_runner

    candidate_sha = "6" * 40
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(_manifest(candidate_sha)), encoding="utf-8")
    execution_config = _formal_execution_config()

    summary = coordinator.build_preflight_summary(
        manifest_path=manifest_path,
        candidate_sha=candidate_sha,
        session_id="formal-accept-66666666-001",
        environment={"LLM_PROVIDER": "none", "EDUAGENT_BUILD_SHA": candidate_sha},
        git_facts={
            "branch": "codex/formal-delivery-preprod",
            "head_sha": candidate_sha,
            "clean": True,
        },
        migration_heads=["20260809_1620"],
        authority_facts=_authority_facts(),
        receipt_signing_key_ready=True,
        v2_execution_ticket_secret_ready=True,
        provider_session_ticket_secret_ready=True,
        formal_execution_config=execution_config,
    )

    assert summary["formal_execution_config_sha256"] == (
        provider_runner.formal_execution_config_sha256(execution_config)
    )
    assert "llm_base_url" not in summary
    assert summary["provider_enabled"] is False


def test_manifest_v3_rejects_static_course_ids_as_formal_authority(tmp_path: Path) -> None:
    """Target courses are created server-side after preflight, never in a plan."""

    candidate_sha = "9" * 40
    raw = _manifest(candidate_sha)
    raw["formal_authority"] = {
        **raw["formal_authority"],
        "course_ids": [11, 12, 13],
    }
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(raw), encoding="utf-8")

    with pytest.raises(coordinator.FormalDeliveryPreflightError, match="formal_authority_contract_invalid"):
        coordinator.load_manifest(manifest_path)


def test_provider_preflight_authorizer_rechecks_and_records_only_opaque_receipt(
    tmp_path: Path,
) -> None:
    """A server-only closure may record 1620 only after fresh revalidation."""

    from scripts import formal_provider_acceptance_runner as provider_runner

    candidate_sha = "7" * 40
    session_id = "formal-accept-77777777-001"
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(_manifest(candidate_sha)), encoding="utf-8")
    execution_config = _formal_execution_config()
    summary = coordinator.build_preflight_summary(
        manifest_path=manifest_path,
        candidate_sha=candidate_sha,
        session_id=session_id,
        environment={"LLM_PROVIDER": "none", "EDUAGENT_BUILD_SHA": candidate_sha},
        git_facts={
            "branch": "codex/formal-delivery-preprod",
            "head_sha": candidate_sha,
            "clean": True,
        },
        migration_heads=["20260809_1620"],
        authority_facts=_authority_facts(),
        receipt_signing_key_ready=True,
        v2_execution_ticket_secret_ready=True,
        provider_session_ticket_secret_ready=True,
        formal_execution_config=execution_config,
    )
    calls: list[dict[str, object]] = []

    def record(db, **kwargs):
        assert db == "server-db"
        calls.append(dict(kwargs))
        return {
            "authorization_id": kwargs["authorization_id"],
            "status": "AUTHORIZED",
            "candidate_sha": kwargs["candidate_sha"],
            "candidate_branch": kwargs["candidate_branch"],
            "session_id": kwargs["session_id"],
            "run_id": kwargs["run_id"],
            "runner_sha256": kwargs["runner_sha256"],
            "config_sha256": kwargs["config_sha256"],
            "prepared_targets_sha256": "c" * 64,
            "expires_at_epoch": 1,
        }

    authorizer = coordinator.make_formal_provider_preflight_authorizer(
        zero_dispatch_summary=summary,
        formal_execution_config=execution_config,
        manifest_path=manifest_path,
        worktree=tmp_path / "worktree",
        git_facts_loader=lambda _worktree: {
            "branch": "codex/formal-delivery-preprod",
            "head_sha": candidate_sha,
            "clean": True,
        },
        migration_heads_loader=lambda _backend_root: ["20260809_1620"],
        authority_facts_loader=lambda _manifest, *, session_id: (
            _authority_facts() if session_id == "formal-accept-77777777-001" else pytest.fail("wrong session")
        ),
        runtime_execution_config_loader=lambda: execution_config,
        authority_hash_deriver=lambda _db, *, targets: {
            # Target-specific authority intentionally has a distinct hash
            # contract from the static base release/index observation.
            "prepared_targets_sha256": "c" * 64,
            "formal_release_sha256": "d" * 64,
            "formal_binding_sha256": "e" * 64,
        },
        authorization_recorder=record,
        authorization_id_factory=lambda: "formal-preflight-77777777",
    )

    result = authorizer(
        "server-db",
        candidate_sha=candidate_sha,
        candidate_branch="codex/formal-delivery-preprod",
        session_id=session_id,
        run_id="formal-provider-accept-77777777-001",
        runner_sha256=provider_runner._self_sha256(),
        contract_sha256=provider_runner.FORMAL_PROVIDER_ACCEPTANCE_CONTRACT_SHA256,
        config_sha256=provider_runner.formal_execution_config_sha256(execution_config),
        budget_limit_cny_micros=80_000_000,
        logical_dispatch_limit=160,
        physical_dispatch_limit=160,
        targets=[
            {"persona": "beginner", "generation_task_id": 101},
            {"persona": "backend_developer", "generation_task_id": 102},
            {"persona": "knowledge_operator", "generation_task_id": 103},
        ],
    )

    assert result == {"preflight_authorization_id": "formal-preflight-77777777"}
    assert len(calls) == 1
    assert calls[0]["formal_release_sha256"] == "d" * 64
    assert calls[0]["formal_binding_sha256"] == "e" * 64
    assert calls[0]["manifest_sha256"] == summary["manifest_sha256"]
    assert calls[0]["preflight_sha256"] == coordinator.canonical_sha256(summary)
    assert calls[0]["targets"] == [
        {"persona": "beginner", "generation_task_id": 101},
        {"persona": "backend_developer", "generation_task_id": 102},
        {"persona": "knowledge_operator", "generation_task_id": 103},
    ]


def test_provider_preflight_authorizer_rechecks_base_authority_after_target_derivation(
    tmp_path: Path,
) -> None:
    """A release/index change during shell derivation blocks 1620 sealing."""

    from scripts import formal_provider_acceptance_runner as provider_runner

    candidate_sha = "a" * 40
    session_id = "formal-accept-aaaaaaaa-001"
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(_manifest(candidate_sha)), encoding="utf-8")
    execution_config = _formal_execution_config()
    summary = coordinator.build_preflight_summary(
        manifest_path=manifest_path,
        candidate_sha=candidate_sha,
        session_id=session_id,
        environment={"LLM_PROVIDER": "none", "EDUAGENT_BUILD_SHA": candidate_sha},
        git_facts={
            "branch": "codex/formal-delivery-preprod",
            "head_sha": candidate_sha,
            "clean": True,
        },
        migration_heads=["20260809_1620"],
        authority_facts=_authority_facts(),
        receipt_signing_key_ready=True,
        v2_execution_ticket_secret_ready=True,
        provider_session_ticket_secret_ready=True,
        formal_execution_config=execution_config,
    )
    authority_observations = [
        _authority_facts(),
        {**_authority_facts(), "formal_base_release_hash": "f" * 64},
    ]
    writes: list[dict[str, object]] = []
    authorizer = coordinator.make_formal_provider_preflight_authorizer(
        zero_dispatch_summary=summary,
        formal_execution_config=execution_config,
        manifest_path=manifest_path,
        worktree=tmp_path / "worktree",
        git_facts_loader=lambda _worktree: {
            "branch": "codex/formal-delivery-preprod",
            "head_sha": candidate_sha,
            "clean": True,
        },
        migration_heads_loader=lambda _backend_root: ["20260809_1620"],
        authority_facts_loader=lambda _manifest, *, session_id: authority_observations.pop(0),
        runtime_execution_config_loader=lambda: execution_config,
        authority_hash_deriver=lambda _db, *, targets: {
            "prepared_targets_sha256": "c" * 64,
            "formal_release_sha256": "d" * 64,
            "formal_binding_sha256": "e" * 64,
        },
        authorization_recorder=lambda *_args, **kwargs: writes.append(dict(kwargs)),
    )

    with pytest.raises(coordinator.FormalDeliveryPreflightError, match="formal_base_release_hash_mismatch"):
        authorizer(
            "server-db",
            candidate_sha=candidate_sha,
            candidate_branch="codex/formal-delivery-preprod",
            session_id=session_id,
            run_id="formal-provider-accept-aaaaaaaa-001",
            runner_sha256=provider_runner._self_sha256(),
            contract_sha256=provider_runner.FORMAL_PROVIDER_ACCEPTANCE_CONTRACT_SHA256,
            config_sha256=provider_runner.formal_execution_config_sha256(execution_config),
            budget_limit_cny_micros=80_000_000,
            logical_dispatch_limit=160,
            physical_dispatch_limit=160,
            targets=[
                {"persona": "beginner", "generation_task_id": 101},
                {"persona": "backend_developer", "generation_task_id": 102},
                {"persona": "knowledge_operator", "generation_task_id": 103},
            ],
        )

    assert writes == []


@pytest.mark.parametrize(
    ("runtime_execution_config", "git_facts", "targets", "error"),
    [
        (
            {**_formal_execution_config(), "llm_model": "drifted-model"},
            {"branch": "codex/formal-delivery-preprod", "head_sha": "8" * 40, "clean": True},
            [
                {"persona": "beginner", "generation_task_id": 101},
                {"persona": "backend_developer", "generation_task_id": 102},
                {"persona": "knowledge_operator", "generation_task_id": 103},
            ],
            "formal_execution_config_drift",
        ),
        (
            _formal_execution_config(),
            {"branch": "codex/formal-delivery-preprod", "head_sha": "8" * 40, "clean": False},
            [
                {"persona": "beginner", "generation_task_id": 101},
                {"persona": "backend_developer", "generation_task_id": 102},
                {"persona": "knowledge_operator", "generation_task_id": 103},
            ],
            "worktree_not_clean",
        ),
        (
            _formal_execution_config(),
            {"branch": "codex/formal-delivery-preprod", "head_sha": "8" * 40, "clean": True},
            [
                {"persona": "beginner", "generation_task_id": 101, "course_id": 999},
                {"persona": "backend_developer", "generation_task_id": 102},
                {"persona": "knowledge_operator", "generation_task_id": 103},
            ],
            "formal_preflight_targets_invalid",
        ),
    ],
)
def test_provider_preflight_authorizer_fails_before_evidence_write_when_revalidation_drifts(
    tmp_path: Path,
    runtime_execution_config: dict[str, object],
    git_facts: dict[str, object],
    targets: list[dict[str, object]],
    error: str,
) -> None:
    """A stale preflight, dirty candidate, or client-shaped target cannot reserve."""

    from scripts import formal_provider_acceptance_runner as provider_runner

    candidate_sha = "8" * 40
    session_id = "formal-accept-88888888-001"
    manifest_path = tmp_path / "manifest.json"
    manifest_path.write_text(json.dumps(_manifest(candidate_sha)), encoding="utf-8")
    execution_config = _formal_execution_config()
    summary = coordinator.build_preflight_summary(
        manifest_path=manifest_path,
        candidate_sha=candidate_sha,
        session_id=session_id,
        environment={"LLM_PROVIDER": "none", "EDUAGENT_BUILD_SHA": candidate_sha},
        git_facts={
            "branch": "codex/formal-delivery-preprod",
            "head_sha": candidate_sha,
            "clean": True,
        },
        migration_heads=["20260809_1620"],
        authority_facts=_authority_facts(),
        receipt_signing_key_ready=True,
        v2_execution_ticket_secret_ready=True,
        provider_session_ticket_secret_ready=True,
        formal_execution_config=execution_config,
    )
    calls: list[dict[str, object]] = []
    authorizer = coordinator.make_formal_provider_preflight_authorizer(
        zero_dispatch_summary=summary,
        formal_execution_config=execution_config,
        manifest_path=manifest_path,
        worktree=tmp_path / "worktree",
        git_facts_loader=lambda _worktree: git_facts,
        migration_heads_loader=lambda _backend_root: ["20260809_1620"],
        authority_facts_loader=lambda _manifest, *, session_id: _authority_facts(),
        runtime_execution_config_loader=lambda: runtime_execution_config,
        authority_hash_deriver=lambda _db, *, targets: {
            "prepared_targets_sha256": "e" * 64,
            "formal_release_sha256": "a" * 64,
            "formal_binding_sha256": "b" * 64,
        },
        authorization_recorder=lambda *_args, **kwargs: calls.append(dict(kwargs)),
    )

    with pytest.raises(coordinator.FormalDeliveryPreflightError, match=error):
        authorizer(
            "server-db",
            candidate_sha=candidate_sha,
            candidate_branch="codex/formal-delivery-preprod",
            session_id=session_id,
            run_id="formal-provider-accept-88888888-001",
            runner_sha256=provider_runner._self_sha256(),
            contract_sha256=provider_runner.FORMAL_PROVIDER_ACCEPTANCE_CONTRACT_SHA256,
            config_sha256=provider_runner.formal_execution_config_sha256(execution_config),
            budget_limit_cny_micros=80_000_000,
            logical_dispatch_limit=160,
            physical_dispatch_limit=160,
            targets=targets,
        )

    assert calls == []
