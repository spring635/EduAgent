"""Stage 11B 多智能体争议决策协议迁移测试（20260804_1910）。

覆盖（docs/designs/stage11-multi-agent-dispute-schema-v1.md §5）：
- Fresh DB：空库 upgrade head 成功、单 head、alembic check 归零；
- 既有 1900 DB：升级 1900→1910 成功；
- 1910→1900→1910 往返；
- 新表结构：multi_agent_task / proposal / critique / vote / dispute /
  arbitration / revision 存在且唯一约束/CheckConstraint 生效（非法值拒绝）；
- 其它旧表原样保留。

运行：python -m pytest tests/test_multi_agent_migration.py -q
"""

from __future__ import annotations

import os
import sqlite3
import subprocess
import sys
from pathlib import Path

import pytest

_BACKEND_ROOT = Path(__file__).resolve().parents[1]
REPAIR_HEAD = "20260822_1800"

MULTI_AGENT_TABLES = (
    "multi_agent_task",
    "multi_agent_proposal",
    "multi_agent_critique",
    "multi_agent_vote",
    "multi_agent_dispute",
    "multi_agent_arbitration",
    "multi_agent_revision",
)
RUNTIME_TABLES = (
    "multi_agent_runtime_execution",
    "multi_agent_runtime_checkpoint",
)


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


def _tables(db_path: Path) -> set[str]:
    conn = sqlite3.connect(db_path)
    try:
        rows = conn.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%'"
        ).fetchall()
        return {row[0] for row in rows}
    finally:
        conn.close()


def _table_ddl(db_path: Path, table: str) -> str:
    conn = sqlite3.connect(db_path)
    try:
        row = conn.execute(
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
            (table,),
        ).fetchone()
        return row[0] or "" if row else ""
    finally:
        conn.close()


def test_fresh_upgrade_head_single_head(tmp_path: Path) -> None:
    db = tmp_path / "fresh.db"
    out = _upgrade_head(db)
    assert "20260804_1910" in out
    assert "Running upgrade 20260804_1900 -> 20260804_1910" in out
    heads = _run_alembic(db, "heads")
    assert f"{REPAIR_HEAD} (head)" in heads
    check = _run_alembic(db, "check")
    assert "No new upgrade operations detected" in check


def test_new_tables_and_constraints(tmp_path: Path) -> None:
    db = tmp_path / "tables.db"
    _upgrade_head(db)
    tables = _tables(db)
    for table in (*MULTI_AGENT_TABLES, *RUNTIME_TABLES):
        assert table in tables

    task_ddl = _table_ddl(db, "multi_agent_task")
    assert "uq_multi_agent_task_generation_idempotency" in task_ddl
    assert "generation_task_id, idempotency_key" in task_ddl
    assert "ck_multi_agent_task_state" in task_ddl
    assert "NOT_STARTED" in task_ddl

    proposal_ddl = _table_ddl(db, "multi_agent_proposal")
    assert "uq_multi_agent_proposal_id" in proposal_ddl
    assert "task_id, proposal_id" in proposal_ddl
    assert "ck_multi_agent_proposal_round" in proposal_ddl
    assert "participant_call_id" in proposal_ddl

    arbitration_ddl = _table_ddl(db, "multi_agent_arbitration")
    assert "ck_multi_agent_arbitration_verdict" in arbitration_ddl
    assert "input_complete" in arbitration_ddl

    revision_ddl = _table_ddl(db, "multi_agent_revision")
    assert "ck_multi_agent_revision_kind" in revision_ddl
    assert "parent_revision_ids" in revision_ddl

    execution_ddl = _table_ddl(db, "multi_agent_runtime_execution")
    assert "uq_multi_agent_runtime_execution_task" in execution_ddl
    assert "uq_multi_agent_runtime_execution_generation_checkpoint" in execution_ddl
    assert "ck_multi_agent_runtime_execution_state" in execution_ddl
    assert "lease_token" not in execution_ddl
    assert "worker_owner" not in execution_ddl

    checkpoint_ddl = _table_ddl(db, "multi_agent_runtime_checkpoint")
    assert "uq_multi_agent_runtime_checkpoint_sequence" in checkpoint_ddl
    assert "ck_multi_agent_runtime_checkpoint_budget" in checkpoint_ddl


def test_upgrade_existing_1900_db(tmp_path: Path) -> None:
    db = tmp_path / "existing.db"
    _run_alembic(db, "upgrade", "20260804_1900")
    assert "multi_agent_task" not in _tables(db)
    _upgrade_head(db)
    assert "multi_agent_task" in _tables(db)


def test_downgrade_roundtrip(tmp_path: Path) -> None:
    db = tmp_path / "roundtrip.db"
    _upgrade_head(db)
    assert "multi_agent_task" in _tables(db)

    _run_alembic(db, "downgrade", "20260804_1900")
    after_downgrade = _tables(db)
    for table in (*MULTI_AGENT_TABLES, *RUNTIME_TABLES):
        assert table not in after_downgrade
    assert "review_log" in after_downgrade

    _upgrade_head(db)
    assert "multi_agent_task" in _tables(db)


def test_old_tables_preserved_after_upgrade(tmp_path: Path) -> None:
    db = tmp_path / "preserve.db"
    _run_alembic(db, "upgrade", "20260804_1900")
    before = _tables(db)
    _upgrade_head(db)
    after = _tables(db)
    assert before <= after
    assert "scene" in after
    assert "review_log" in after


def test_task_scoped_proposal_id_allows_other_tasks_but_rejects_reuse_in_one_task(
    tmp_path: Path,
) -> None:
    db = tmp_path / "unique.db"
    _upgrade_head(db)
    conn = sqlite3.connect(db)
    try:
        # 不开启 PRAGMA foreign_keys：本用例只验证 proposal_id 唯一约束，
        # task_id 外键完整性由服务层保证（SQLite 默认不强制外键）。
        base = (
            "INSERT INTO multi_agent_proposal "
            "(contract_version, proposal_id, task_id, round, role, participant_call_id, "
            "claim_summary, content, evidence_refs, knowledge_insufficient, content_hash, "
            "submitted_at, data_scope, execution_mode, provider_role, created_at) "
            "VALUES ('proposal.v1', 'prop-001', 1, 1, 'planning', 'call-00000001', "
            "'summary', 'content', '[\"chunk-1\"]', 0, "
            "'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa', "
            "'2026-08-04 09:00:00', 'demo', 'offline_rule', 'none', '2026-08-04 09:00:00')"
        )
        conn.execute(base)
        # 同一稳定 proposal_id 可以在另一个 task 中使用：不再存在跨任务全局冲突。
        conn.execute(base.replace("'prop-001', 1", "'prop-001', 2"))
        conn.commit()
        try:
            conn.execute(base)
            conn.commit()
        except sqlite3.IntegrityError:
            pass
        else:  # pragma: no cover
            raise AssertionError("duplicate proposal_id unexpectedly succeeded")
    finally:
        conn.close()


def test_task_idempotency_key_is_scoped_to_generation_task(tmp_path: Path) -> None:
    db = tmp_path / "task-idempotency.db"
    _upgrade_head(db)
    conn = sqlite3.connect(db)
    try:
        base = (
            "INSERT INTO multi_agent_task "
            "(contract_version, generation_task_id, state, idempotency_key, data_scope, created_at, updated_at) "
            "VALUES ('multi-agent.dispute.v1', 1, 'NOT_STARTED', 'same-key', 'demo', "
            "'2026-08-04 09:00:00', '2026-08-04 09:00:00')"
        )
        conn.execute(base)
        conn.execute(base.replace(" 1, 'NOT_STARTED'", " 2, 'NOT_STARTED'", 1))
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(base)
    finally:
        conn.close()


def test_repair_downgrade_rejects_cross_task_stable_id_collision(tmp_path: Path) -> None:
    """旧全局 stable-ID 约束无法表达跨 task 同名数据时不得丢行回退。"""
    db = tmp_path / "task-stable-id-downgrade-collision.db"
    _upgrade_head(db)
    conn = sqlite3.connect(db)
    try:
        base = (
            "INSERT INTO multi_agent_proposal "
            "(contract_version, proposal_id, task_id, round, role, participant_call_id, "
            "claim_summary, content, evidence_refs, knowledge_insufficient, content_hash, "
            "submitted_at, data_scope, execution_mode, provider_role, created_at) "
            "VALUES ('proposal.v1', 'cross-task-stable-id', 1, 1, 'planning', 'call-00000001', "
            "'summary', 'content', '[\"chunk-1\"]', 0, "
            "'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa', "
            "'2026-08-04 09:00:00', 'demo', 'offline_rule', 'none', '2026-08-04 09:00:00')"
        )
        conn.execute(base)
        conn.execute(base.replace("'cross-task-stable-id', 1", "'cross-task-stable-id', 2"))
        conn.commit()
    finally:
        conn.close()

    result = _run_alembic_result(db, "downgrade", "20260807_1510")
    assert result.returncode != 0
    assert "cannot downgrade: multi_agent_proposal.proposal_id is no longer globally unique" in (
        result.stdout + result.stderr
    )
    conn = sqlite3.connect(db)
    try:
        count = conn.execute(
            "SELECT count(*) FROM multi_agent_proposal "
            "WHERE proposal_id = 'cross-task-stable-id'"
        ).fetchone()[0]
    finally:
        conn.close()
    assert count == 2


def test_check_constraint_rejects_invalid_state(tmp_path: Path) -> None:
    db = tmp_path / "state.db"
    _upgrade_head(db)
    conn = sqlite3.connect(db)
    try:
        try:
            conn.execute(
                "INSERT INTO multi_agent_task "
                "(contract_version, generation_task_id, state, data_scope, created_at, updated_at) "
                "VALUES ('multi-agent.dispute.v1', 1, 'BOGUS_STATE', 'demo', "
                "'2026-08-04 09:00:00', '2026-08-04 09:00:00')"
            )
            conn.commit()
        except sqlite3.IntegrityError:
            pass
        else:  # pragma: no cover
            raise AssertionError("invalid state unexpectedly accepted")
    finally:
        conn.close()
