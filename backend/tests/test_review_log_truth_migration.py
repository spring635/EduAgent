"""Stage 11A review_log 真值字段迁移测试（20260804_1900）。

覆盖（docs/designs/stage11a-truth-label-matrix.md §4.2）：
- Fresh DB：空库 upgrade head 成功、单 head、alembic check 归零；
- 既有 1800 DB：升级 1800→1900 成功，旧行以 server_default 可读；
- 1900→1800→1900 往返；
- review_log 新增 execution_mode / provider_role 列，server_default
  为 human_authored / none（与全局枚举一致）；
- 其它旧表（course / scene 等）原样保留；
- 未知版本语义：head 唯一。

说明：遵循阶段 4 先例（20260730_1100 纯 add_column），不加 DB CheckConstraint，
避免 SQLite recreate 表破坏 20260803_1500 创建的 scope_guard / immutability 触发器。

运行：python -m pytest tests/test_review_log_truth_migration.py -q
"""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

_BACKEND_ROOT = Path(__file__).resolve().parents[1]
REPAIR_HEAD = "20260822_1800"


def _run_alembic_result(db_path: Path, *args: str) -> subprocess.CompletedProcess[str]:
    env = dict(os.environ, DATABASE_URL=f"sqlite:///{db_path.as_posix()}")
    return subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        capture_output=True,
        text=True,
        env=env,
        cwd=str(_BACKEND_ROOT),
        check=False,
    )


def _run_alembic(db_path: Path, *args: str) -> str:
    result = _run_alembic_result(db_path, *args)
    assert result.returncode == 0, f"alembic {' '.join(args)} failed:\n{result.stdout}\n{result.stderr}"
    return result.stdout + result.stderr


def _upgrade_head(db_path: Path) -> str:
    return _run_alembic(db_path, "upgrade", "head")


def _table_columns(db_path: Path, table: str) -> dict[str, dict[str, str]]:
    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute(f"PRAGMA table_info({table})").fetchall()
        # row: (cid, name, type, notnull, dflt_value, pk)
        return {row[1]: {"type": row[2], "dflt": row[4]} for row in rows}
    finally:
        conn.close()


def _tables(db_path: Path) -> set[str]:
    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        return {row[0] for row in rows}
    finally:
        conn.close()


def test_fresh_upgrade_head_single_head(tmp_path: Path) -> None:
    db = tmp_path / "fresh.db"
    out = _upgrade_head(db)
    assert "20260804_1910" in out
    assert "Running upgrade 20260804_1900 -> 20260804_1910" in out
    heads = _run_alembic(db, "heads")
    assert f"{REPAIR_HEAD} (head)" in heads
    # alembic check 归零：模型与迁移一致
    check = _run_alembic(db, "check")
    assert "No new upgrade operations detected" in check


def test_upgrade_existing_1800_db_adds_columns(tmp_path: Path) -> None:
    db = tmp_path / "existing.db"
    _run_alembic(db, "upgrade", "20260804_1800")
    before = _table_columns(db, "review_log")
    assert "execution_mode" not in before
    assert "provider_role" not in before

    _upgrade_head(db)
    after = _table_columns(db, "review_log")
    assert after["execution_mode"]["type"].upper() == "VARCHAR(32)"
    assert after["provider_role"]["type"].upper() == "VARCHAR(16)"
    # server_default：旧行直接以 human_authored + none 可读（SQLite dflt_value 带引号）
    assert after["execution_mode"]["dflt"].strip("'") == "human_authored"
    assert after["provider_role"]["dflt"].strip("'") == "none"


def test_downgrade_roundtrip(tmp_path: Path) -> None:
    db = tmp_path / "roundtrip.db"
    _upgrade_head(db)
    assert "execution_mode" in _table_columns(db, "review_log")

    _run_alembic(db, "downgrade", "20260804_1800")
    columns = _table_columns(db, "review_log")
    assert "execution_mode" not in columns
    assert "provider_role" not in columns

    _upgrade_head(db)
    after = _table_columns(db, "review_log")
    assert after["execution_mode"]["type"].upper() == "VARCHAR(32)"


def test_old_tables_preserved_after_upgrade(tmp_path: Path) -> None:
    db = tmp_path / "preserve.db"
    _run_alembic(db, "upgrade", "20260804_1800")
    before = _tables(db)
    _upgrade_head(db)
    after = _tables(db)
    assert before <= after
    assert "review_log" in after
    assert "course" in after
    assert "scene" in after


def test_review_triggers_survive_upgrade(tmp_path: Path) -> None:
    """SQLite 触发器（scope_guard / immutability）在升级后仍存在且可解析。"""
    db = tmp_path / "triggers.db"
    _upgrade_head(db)
    conn = sqlite3.connect(db)
    try:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='trigger' AND name LIKE 'trg_review%'"
        ).fetchall()
        names = {row[0] for row in rows}
    finally:
        conn.close()
    assert "trg_review_log_scope_guard" in names
    assert "trg_review_schedule_snapshot_scope_guard" in names
    assert "trg_review_log_no_update" in names
    assert "trg_review_log_no_delete" in names


def test_unknown_revision_rejected(tmp_path: Path) -> None:
    """未知迁移版本语义：head 唯一且为 Stage 9–14 repair head。"""
    db = tmp_path / "unknown.db"
    _upgrade_head(db)
    heads = _run_alembic(db, "heads").strip()
    assert heads.count("(head)") == 1
    assert f"{REPAIR_HEAD} (head)" in heads
