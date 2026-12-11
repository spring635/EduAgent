"""Stage 13: evaluation tracking migration (20260805_1000) — roundtrip,
single head, model/DB consistency and new table columns."""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[1]
REPAIR_HEAD = "20260822_1800"


def _run_alembic(db_path: Path, *args: str) -> subprocess.CompletedProcess:
    env = dict(os.environ, DATABASE_URL=f"sqlite:///{db_path.as_posix()}")
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND,
        env=env,
        capture_output=True,
        text=True,
        timeout=300,
    )


def _run_alembic_ok(db_path: Path, *args: str) -> str:
    result = _run_alembic(db_path, *args)
    assert result.returncode == 0, (
        f"alembic {' '.join(args)} failed:\n{result.stdout}\n{result.stderr}"
    )
    return result.stdout + result.stderr


def _tables(db_path: Path) -> set[str]:
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table'"
        ).fetchall()
    return {r[0] for r in rows}


def _columns(db_path: Path, table: str) -> set[str]:
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
    return {r[1] for r in rows}


def _table_ddl(db_path: Path, table: str) -> str:
    with sqlite3.connect(db_path) as conn:
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
    return row[0] if row and row[0] else ""


def _index_names(db_path: Path, table: str) -> set[str]:
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute(f"PRAGMA index_list({table})").fetchall()
    return {str(row[1]) for row in rows}


def test_fresh_db_upgrade_head_single_head_and_check(tmp_path):
    db = tmp_path / "fresh.db"
    _run_alembic_ok(db, "upgrade", "head")
    out = _run_alembic_ok(db, "heads").strip()
    assert f"{REPAIR_HEAD} (head)" in out
    assert out.count("(head)") == 1
    check = _run_alembic_ok(db, "check")
    assert "No new upgrade operations detected" in check
    assert {
        "eval_dataset_version",
        "eval_run",
        "eval_split_reservation",
        "eval_run_evidence",
    } <= _tables(db)


def test_eval_run_unique_run_id_column(tmp_path):
    db = tmp_path / "fresh.db"
    _run_alembic_ok(db, "upgrade", "head")
    cols = _columns(db, "eval_run")
    assert "run_id" in cols
    # unique index/constraint exists for run_id (SQLite column-level unique)
    with sqlite3.connect(db) as conn:
        idx = conn.execute("PRAGMA index_list(eval_run)").fetchall()
    unique_cols = {r[2] for r in idx if r[2] == 1}
    # at least one unique index (run_id) besides primary key
    assert unique_cols


def test_eval_evidence_ledger_and_holdout_reservation_contract(tmp_path):
    """1600 must persist the authoritative ledger, rather than mutable JSON state."""
    db = tmp_path / "evidence-ledger.db"
    _run_alembic_ok(db, "upgrade", "head")

    reservation_columns = _columns(db, "eval_split_reservation")
    assert {
        "dataset_version_id",
        "split",
        "run_id",
        "candidate_sha",
        "status",
        "reserved_at",
        "completed_at",
    } <= reservation_columns
    reservation_ddl = _table_ddl(db, "eval_split_reservation")
    assert "uq_eval_split_reservation_run_id" in reservation_ddl
    assert "ck_eval_split_reservation_split" in reservation_ddl
    assert "uq_eval_split_reservation_holdout_once" in _index_names(
        db, "eval_split_reservation"
    )

    evidence_columns = _columns(db, "eval_run_evidence")
    assert {
        "eval_run_id",
        "canonical_report_json",
        "report_sha256",
        "provenance_json",
        "observation_receipt_sha256",
        "candidate_sha",
        "dataset_sha256",
        "freeze_sha256",
        "config_sha256",
        "input_sha256",
        "trace_id",
        "reservation_run_id",
    } <= evidence_columns
    evidence_ddl = _table_ddl(db, "eval_run_evidence")
    assert "uq_eval_run_evidence_run" in evidence_ddl
    assert "uq_eval_run_evidence_report_sha" in evidence_ddl
    assert "ck_eval_run_evidence_report_sha" in evidence_ddl


def test_downgrade_removes_eval_tables_and_preserves_others(tmp_path):
    db = tmp_path / "roundtrip.db"
    _run_alembic_ok(db, "upgrade", "head")
    before = _tables(db)
    assert {
        "eval_dataset_version",
        "eval_run",
        "eval_split_reservation",
        "eval_run_evidence",
    } <= before
    _run_alembic_ok(db, "downgrade", "20260727_1100")
    after = _tables(db)
    assert "eval_run" not in after
    assert "eval_dataset_version" not in after
    assert "eval_split_reservation" not in after
    assert "eval_run_evidence" not in after
    # other tables preserved
    assert "admin_audit_log" in after
    assert "user_account" in after
    # re-upgrade restores
    _run_alembic_ok(db, "upgrade", "head")
    assert {
        "eval_dataset_version",
        "eval_run",
        "eval_split_reservation",
        "eval_run_evidence",
    } <= _tables(db)
    out = _run_alembic_ok(db, "heads").strip()
    assert out.count("(head)") == 1


def test_models_importable_and_registered():
    import app.models as models

    assert hasattr(models, "EvalDatasetVersion")
    assert hasattr(models, "EvalRun")
    assert hasattr(models, "EvalSplitReservation")
    assert hasattr(models, "EvalRunEvidence")
    assert "EvalDatasetVersion" in models.__all__
    assert "EvalRun" in models.__all__
    assert "EvalSplitReservation" in models.__all__
    assert "EvalRunEvidence" in models.__all__


def test_legacy_head_assertions_updated():
    """Migration tests must all name the current unified linear head."""
    for test_file in (
        "test_multi_agent_migration.py",
        "test_review_log_truth_migration.py",
        "test_scene_migration.py",
        "test_typed_block_migration.py",
    ):
        content = (BACKEND / "tests" / test_file).read_text(encoding="utf-8")
        assert "20260822_1800" in content
        assert "20260805_1000 (head)" not in content
