"""Migration contracts for the formal evidence ledger revision."""

from __future__ import annotations

import os
from pathlib import Path
import sqlite3
import subprocess
import sys


BACKEND_ROOT = Path(__file__).resolve().parents[1]
FORMAL_EVIDENCE_HEAD = "20260822_1800"


def _alembic(db_path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND_ROOT,
        env={**os.environ, "DATABASE_URL": f"sqlite:///{db_path.as_posix()}"},
        text=True,
        capture_output=True,
        check=False,
    )


def _run(db_path: Path, *args: str) -> str:
    result = _alembic(db_path, *args)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout + result.stderr


def _assert_sqlite_integrity(db_path: Path) -> None:
    conn = sqlite3.connect(db_path)
    try:
        assert conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)]
        assert conn.execute("PRAGMA foreign_key_check").fetchall() == []
    finally:
        conn.close()


def test_formal_evidence_upgrade_head_and_downgrade_preserves_history(tmp_path: Path) -> None:
    db_path = tmp_path / "formal-evidence.db"
    _run(db_path, "upgrade", "20260808_1600")
    _run(db_path, "upgrade", "head")
    heads = _run(db_path, "heads")
    assert f"{FORMAL_EVIDENCE_HEAD} (head)" in heads
    assert heads.count("(head)") == 1

    conn = sqlite3.connect(db_path)
    try:
        tables = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        assert {
            "formal_acceptance_run",
            "formal_gate_artifact",
            "evaluation_trust_anchor",
            "formal_session_reservation",
            "formal_session_reservation_terminal",
            "formal_session_task_binding",
            "formal_preflight_authorization",
        }.issubset(tables)
        trigger_names = {
            row[0]
            for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='trigger'"
            )
        }
        assert {
            "trg_formal_acceptance_run_immutable_update",
            "trg_formal_acceptance_run_immutable_delete",
            "trg_formal_gate_artifact_immutable_update",
            "trg_formal_gate_artifact_immutable_delete",
            "trg_evaluation_trust_anchor_immutable_update",
            "trg_evaluation_trust_anchor_immutable_delete",
            "trg_formal_session_reservation_immutable_update",
            "trg_formal_session_reservation_immutable_delete",
            "trg_formal_session_reservation_terminal_immutable_update",
            "trg_formal_session_reservation_terminal_immutable_delete",
            "trg_formal_session_task_binding_immutable_update",
            "trg_formal_session_task_binding_immutable_delete",
            "trg_formal_preflight_authorization_immutable_update",
            "trg_formal_preflight_authorization_immutable_delete",
        }.issubset(trigger_names)
        reservation_columns = {
            row[1] for row in conn.execute("PRAGMA table_info(eval_split_reservation)")
        }
        assert {
            "budget_limit_cny_micros",
            "logical_dispatch_limit",
            "physical_dispatch_limit",
        }.issubset(reservation_columns)
        formal_reservation_columns = {
            row[1]
            for row in conn.execute("PRAGMA table_info(formal_session_reservation)")
        }
        assert "preflight_authorization_id" in formal_reservation_columns
        conn.execute(
            "INSERT INTO formal_acceptance_run "
            "(run_id, run_kind, candidate_sha, candidate_branch, session_id, "
            "runner_sha256, contract_sha256, config_sha256, report_sha256, "
            "budget_limit_cny_micros, actual_cost_cny_micros, logical_dispatches, "
            "physical_dispatches, execution_mode, provider_role, data_scope, status) "
            "VALUES ('migration-run', 'provider_acceptance', ?, 'codex/test', "
            "'migration-session', ?, ?, ?, ?, 1, 1, 1, 1, 'real_provider', "
            "'generation', 'formal', 'SEALED_PASS')",
            ("a" * 40, "b" * 64, "c" * 64, "d" * 64, "e" * 64),
        )
        run_id = conn.execute(
            "SELECT id FROM formal_acceptance_run WHERE run_id='migration-run'"
        ).fetchone()[0]
        # This migration-level test focuses on the triggers.  Foreign-key
        # enforcement is separately checked after the empty roundtrip below.
        conn.execute("PRAGMA foreign_keys = OFF")
        conn.execute(
            "INSERT INTO formal_gate_artifact "
            "(formal_acceptance_run_id, gate, status, course_id, block_id, "
            "block_revision_hash, artifact_hash, session_id, candidate_sha, data_scope, "
            "execution_mode, provider_role, subject_type, subject_identity_json, "
            "subject_identity_sha256) "
            "VALUES (?, 'quality_gate', 'PASS', 1, 'block-1', ?, ?, "
            "'migration-session', ?, 'formal', 'real_provider', 'generation', "
            "'typed_content_block', '{}', ?)",
            (run_id, "f" * 64, "0" * 64, "a" * 40, "1" * 64),
        )
        conn.execute(
            "INSERT INTO evaluation_trust_anchor "
            "(anchor_id, dataset_version_id, dataset_id, dataset_version, holdout_generation, "
            "dataset_manifest_sha256, threshold_contract_sha256, case_count, custodian_key_id, "
            "custodian_public_key, allowed_runner_sha256, allowed_producer_version, data_scope, status) "
            "VALUES ('migration-anchor-v2', 1, 'migration-holdout-v2', 'v2', 'v2', ?, ?, 1, "
            "'migration-custodian', 'public-key-only', ?, 'formal-v2-runner.v1', 'formal', 'ACTIVE')",
            ("2" * 64, "3" * 64, "4" * 64),
        )
        conn.commit()
        for table, predicate in (
            ("formal_acceptance_run", "run_id='migration-run'"),
            ("formal_gate_artifact", "gate='quality_gate'"),
            ("evaluation_trust_anchor", "anchor_id='migration-anchor-v2'"),
        ):
            for action in ("UPDATE", "DELETE"):
                statement = (
                    f"UPDATE {table} SET created_at=created_at WHERE {predicate}"
                    if action == "UPDATE"
                    else f"DELETE FROM {table} WHERE {predicate}"
                )
                try:
                    conn.execute(statement)
                except sqlite3.IntegrityError:
                    pass
                else:  # pragma: no cover - makes raw SQL mutation regressions explicit
                    raise AssertionError(f"direct SQL {action} must be blocked for {table}")
                conn.rollback()
    finally:
        conn.close()

    result = _alembic(db_path, "downgrade", "20260808_1600")
    assert result.returncode != 0
    assert "formal evidence" in (result.stdout + result.stderr).lower()


def test_formal_evidence_empty_sqlite_upgrade_downgrade_upgrade_roundtrip(
    tmp_path: Path,
) -> None:
    """An empty development DB can roundtrip; sealed evidence cannot be erased."""

    db_path = tmp_path / "formal-evidence-empty-roundtrip.db"
    _run(db_path, "upgrade", "head")
    _assert_sqlite_integrity(db_path)
    _run(db_path, "downgrade", "20260808_1600")
    conn = sqlite3.connect(db_path)
    try:
        assert conn.execute("SELECT version_num FROM alembic_version").fetchall() == [
            ("20260808_1600",)
        ]
    finally:
        conn.close()
    _run(db_path, "upgrade", "head")
    conn = sqlite3.connect(db_path)
    try:
        assert conn.execute("SELECT version_num FROM alembic_version").fetchall() == [
            (FORMAL_EVIDENCE_HEAD,)
        ]
    finally:
        conn.close()
    _assert_sqlite_integrity(db_path)


def test_preflight_authorization_is_immutable_and_blocks_1620_downgrade(
    tmp_path: Path,
) -> None:
    """A zero-call authorization is durable evidence, never an erasable cache."""

    db_path = tmp_path / "formal-preflight-evidence.db"
    _run(db_path, "upgrade", "head")
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "INSERT INTO formal_preflight_authorization "
            "(authorization_id, candidate_sha, candidate_branch, session_id, run_id, run_kind, "
            "runner_sha256, contract_sha256, config_sha256, budget_limit_cny_micros, "
            "logical_dispatch_limit, physical_dispatch_limit, manifest_sha256, preflight_sha256, "
            "formal_release_sha256, formal_binding_sha256, clean_worktree_sha256, "
            "prepared_targets_sha256, data_scope, status, expires_at) "
            "VALUES ('migration-preflight', ?, 'codex/test', 'migration-preflight-session', "
            "'migration-preflight-run', 'provider_acceptance', ?, ?, ?, 80, 1, 1, ?, ?, ?, ?, ?, ?, "
            "'formal', 'AUTHORIZED', datetime('now', '+1 hour'))",
            (
                "a" * 40,
                "b" * 64,
                "c" * 64,
                "d" * 64,
                "e" * 64,
                "f" * 64,
                "0" * 64,
                "1" * 64,
                "2" * 64,
                "3" * 64,
            ),
        )
        conn.commit()
        for action in ("UPDATE", "DELETE"):
            statement = (
                "UPDATE formal_preflight_authorization SET created_at=created_at "
                "WHERE authorization_id='migration-preflight'"
                if action == "UPDATE"
                else "DELETE FROM formal_preflight_authorization "
                "WHERE authorization_id='migration-preflight'"
            )
            try:
                conn.execute(statement)
            except sqlite3.IntegrityError:
                pass
            else:  # pragma: no cover - raw mutation must never become silently permitted
                raise AssertionError(
                    f"direct SQL {action} must be blocked for formal_preflight_authorization"
                )
            conn.rollback()
    finally:
        conn.close()

    result = _alembic(db_path, "downgrade", "20260808_1615")
    assert result.returncode != 0
    assert "formal preflight evidence" in (result.stdout + result.stderr).lower()


def test_formal_session_evidence_is_immutable_and_blocks_1615_downgrade(
    tmp_path: Path,
) -> None:
    """1615 may roundtrip only while it has no durable formal session proof."""

    db_path = tmp_path / "formal-session-evidence.db"
    _run(db_path, "upgrade", "head")
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "INSERT INTO formal_session_reservation "
            "(reservation_id, run_id, run_kind, candidate_sha, candidate_branch, session_id, "
            "runner_sha256, contract_sha256, config_sha256, budget_limit_cny_micros, "
            "logical_dispatch_limit, physical_dispatch_limit, data_scope, expires_at) "
            "VALUES ('migration-reservation', 'migration-reservation-run', 'provider_diagnostic', "
            "?, 'codex/test', 'migration-reservation-session', ?, ?, ?, 20, 1, 1, "
            "'formal', datetime('now', '+1 hour'))",
            ("a" * 40, "b" * 64, "c" * 64, "d" * 64),
        )
        conn.commit()
        for action in ("UPDATE", "DELETE"):
            statement = (
                "UPDATE formal_session_reservation SET created_at=created_at "
                "WHERE reservation_id='migration-reservation'"
                if action == "UPDATE"
                else "DELETE FROM formal_session_reservation "
                "WHERE reservation_id='migration-reservation'"
            )
            try:
                conn.execute(statement)
            except sqlite3.IntegrityError:
                pass
            else:  # pragma: no cover - turns a raw-SQL mutability regression into a hard failure
                raise AssertionError(
                    f"direct SQL {action} must be blocked for formal_session_reservation"
                )
            conn.rollback()
    finally:
        conn.close()

    result = _alembic(db_path, "downgrade", "20260808_1610")
    assert result.returncode != 0
    assert "formal session evidence" in (result.stdout + result.stderr).lower()
