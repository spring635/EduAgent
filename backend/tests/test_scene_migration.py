"""Stage 10 Scene/Action/Player Progress 持久化迁移测试（20260804_1800）。

覆盖（docs/designs/stage10-scene-action-web-player-schema-v1.md §8）：
- Fresh DB：空库 upgrade head 成功、单 head、alembic check 归零；
- 既有 1710 DB：升级 1710→1800 成功；
- 1710→1800→1710→1800 往返；
- 新表结构：scene / scene_revision / scene_action / scene_player_progress /
  scene_player_event_outbox 存在且约束生效；
- 约束反例：非法 data_scope / scene_type / status / execution_mode 拒绝；
- A→B→A 原子回滚语义：active_revision_id 指针可切换且 revision 行 append-only（服务层验证，
  迁移层验证指针列与唯一约束存在）；
- 旧表数据不受影响（course 等旧表原样保留）。

运行：python -m pytest tests/test_scene_migration.py -q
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


def _current_revision(db_path: Path) -> str:
    out = _run_alembic(db_path, "current")
    for line in out.splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("INFO"):
            continue
        return stripped
    return ""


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
            "SELECT sql FROM sqlite_master WHERE type='table' AND name=?", (table,)
        ).fetchone()
        return str(row[0] or "") if row else ""
    finally:
        conn.close()


def _has_column(conn: sqlite3.Connection, table: str, column: str) -> bool:
    return any(
        row[1] == column for row in conn.execute(f"PRAGMA table_info({table})").fetchall()
    )


def _seed_base(db_path: Path) -> None:
    """在 1710 schema 上插入最少字段的 course/user（旧表原样保留验证用）。"""
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "INSERT INTO user_account (username, password_hash, role, status) "
            "VALUES ('owner', 'x', 'user', 'active')"
        )
        conn.execute(
            "INSERT INTO course (user_id, title, domain, status) VALUES (1, 'RAG 课程', 'rag', 'published')"
        )
        conn.commit()
    finally:
        conn.close()


def _insert_scene(db_path: Path) -> None:
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "INSERT INTO scene (contract_version, scene_id, course_id, data_scope, active_revision_id, legacy) "
            "VALUES ('scene.persistence.v1', 'scene-rag-intro', 1, 'demo', NULL, 0)"
        )
        scene_row_id = conn.execute(
            "SELECT id FROM scene WHERE course_id = 1 AND data_scope = 'demo' "
            "AND scene_id = 'scene-rag-intro'"
        ).fetchone()[0]
        if _has_column(conn, "scene_revision", "scene_row_id"):
            conn.execute(
                "INSERT INTO scene_revision "
                "(contract_version, scene_row_id, scene_id, course_id, revision_no, revision_hash, "
                "schema_version, scene_type, position, title, blocks, actions, execution_mode, provider_role, "
                "data_scope, audit_status, validator_version, stale, governance_revision, legacy, operator) "
                "VALUES ('scene.revision.persistence.v1', ?, 'scene-rag-intro', 1, 1, 'h1', 'scene.v1', "
                "'lecture', 1, 'RAG 简介', '[{\"block_id\": \"b1\", \"revision_hash\": \"r1\", \"role\": \"primary\"}]', "
                "NULL, 'offline_rule', 'none', 'demo', 'passed', 'scene.v1.validator.1', 0, 0, 0, 'test')",
                (scene_row_id,),
            )
        else:
            conn.execute(
                "INSERT INTO scene_revision "
                "(contract_version, scene_id, course_id, revision_no, revision_hash, schema_version, "
                "scene_type, position, title, blocks, actions, execution_mode, provider_role, data_scope, "
                "audit_status, validator_version, stale, governance_revision, legacy, operator) "
                "VALUES ('scene.revision.persistence.v1', 'scene-rag-intro', 1, 1, 'h1', 'scene.v1', "
                "'lecture', 1, 'RAG 简介', '[{\"block_id\": \"b1\", \"revision_hash\": \"r1\", \"role\": \"primary\"}]', "
                "NULL, 'offline_rule', 'none', 'demo', 'passed', 'scene.v1.validator.1', 0, 0, 0, 'test')"
            )
        conn.execute(
            "UPDATE scene SET active_revision_id = (SELECT id FROM scene_revision "
            "WHERE scene_id = 'scene-rag-intro' AND course_id = 1 AND revision_no = 1) "
            "WHERE scene_id = 'scene-rag-intro' AND course_id = 1 AND data_scope = 'demo'"
        )
        if _has_column(conn, "scene_action", "scene_row_id"):
            conn.execute(
                "INSERT INTO scene_action "
                "(contract_version, scene_row_id, scene_id, course_id, action_id, scene_revision_hash, position, action_type, "
                "payload, bind_block_id, canonical_source_anchor, knowledge_insufficient, execution_mode, "
                "provider_role, data_scope, content_hash, operator) "
                "VALUES ('action.persistence.v1', ?, 'scene-rag-intro', 1, 'speak-1', 'h1', 1, 'speech', "
                "'{\"text\": \"RAG 即检索增强生成\"}', 'b1', '{\"document_version_id\": 1, \"canonical_chunk_id\": 1}', "
                "0, 'offline_rule', 'none', 'demo', 'ch1', 'test')",
                (scene_row_id,),
            )
        else:
            conn.execute(
                "INSERT INTO scene_action "
                "(contract_version, scene_id, course_id, action_id, scene_revision_hash, position, action_type, "
                "payload, bind_block_id, canonical_source_anchor, knowledge_insufficient, execution_mode, "
                "provider_role, data_scope, content_hash, operator) "
                "VALUES ('action.persistence.v1', 'scene-rag-intro', 1, 'speak-1', 'h1', 1, 'speech', "
                "'{\"text\": \"RAG 即检索增强生成\"}', 'b1', '{\"document_version_id\": 1, \"canonical_chunk_id\": 1}', "
                "0, 'offline_rule', 'none', 'demo', 'ch1', 'test')"
            )
        conn.execute(
            "INSERT INTO scene_player_progress "
            "(contract_version, user_id, course_id, scene_id, scene_revision_hash, status, "
            "last_action_position, generation, idempotency_key, execution_mode, provider_role, data_scope) "
            "VALUES ('player.progress.persistence.v1', 1, 1, 'scene-rag-intro', 'h1', 'PLAYING', "
            "1, 0, 'idem-1', 'offline_rule', 'none', 'demo')"
        )
        conn.commit()
    finally:
        conn.close()


def test_fresh_db_upgrade_to_head_and_check_clean(tmp_path: Path) -> None:
    db = tmp_path / "fresh.db"
    _run_alembic(db, "upgrade", "head")
    assert _current_revision(db) == f"{REPAIR_HEAD} (head)"
    _run_alembic(db, "check")
    tables = _tables(db)
    assert {
        "scene",
        "scene_revision",
        "scene_action",
        "scene_player_progress",
        "scene_player_event_outbox",
    } <= tables
    assert {"course", "user_account", "typed_content_block"} <= tables


def test_existing_1710_db_upgrade(tmp_path: Path) -> None:
    db = tmp_path / "existing.db"
    _run_alembic(db, "upgrade", "20260803_1710")
    _seed_base(db)
    _run_alembic(db, "upgrade", "head")
    assert _current_revision(db) == f"{REPAIR_HEAD} (head)"
    _run_alembic(db, "check")


def test_roundtrip_1710_to_1800(tmp_path: Path) -> None:
    db = tmp_path / "roundtrip.db"
    _run_alembic(db, "upgrade", "20260803_1710")
    _run_alembic(db, "upgrade", "head")
    assert _current_revision(db) == f"{REPAIR_HEAD} (head)"
    _run_alembic(db, "downgrade", "20260803_1710")
    assert _current_revision(db) == "20260803_1710"
    _run_alembic(db, "upgrade", "head")
    assert _current_revision(db) == f"{REPAIR_HEAD} (head)"  # 往返后仍单头


def test_downgrade_removes_new_tables_and_keeps_old(tmp_path: Path) -> None:
    db = tmp_path / "downgrade.db"
    _run_alembic(db, "upgrade", "head")
    _seed_base(db)
    _insert_scene(db)
    _run_alembic(db, "downgrade", "20260803_1710")
    tables = _tables(db)
    assert "scene" not in tables
    assert "scene_revision" not in tables
    assert "scene_action" not in tables
    assert "scene_player_progress" not in tables
    assert "scene_player_event_outbox" not in tables
    assert "course" in tables
    assert "user_account" in tables
    assert "typed_content_block" in tables
    _run_alembic(db, "upgrade", "head")  # 升级回来不报错
    assert _current_revision(db) == f"{REPAIR_HEAD} (head)"


def test_player_outbox_schema_and_downgrade_protection(tmp_path: Path) -> None:
    """Outbox records survive dispatcher failure and must never be silently lost."""
    db = tmp_path / "outbox.db"
    _run_alembic(db, "upgrade", "head")
    ddl = _table_ddl(db, "scene_player_event_outbox")
    assert "uq_scene_player_outbox_client_idem" in ddl
    assert "uq_scene_player_outbox_attempt" in ddl
    assert "ck_scene_player_outbox_status" in ddl
    assert "delivered_event_id" in ddl

    conn = sqlite3.connect(db)
    try:
        conn.execute(
            "INSERT INTO scene_player_event_outbox "
            "(contract_version, user_id, course_id, scene_id, scene_revision_hash, generation, "
            "attempt_no, event_type, client_idempotency_key, idempotency_key, payload, "
            "execution_mode, provider_role, data_scope, delivery_status, delivery_attempts) "
            "VALUES ('scene.player.outbox.v1', 1, 1, 'scene-outbox', ?, 0, 1, "
            "'scene_started', 'client-key', 'server-key', '{}', 'offline_rule', 'none', "
            "'demo', 'failed', 1)",
            ("a" * 64,),
        )
        conn.commit()
    finally:
        conn.close()

    result = _run_alembic_result(db, "downgrade", "20260807_1510")
    assert result.returncode != 0
    assert "cannot downgrade: scene_player_event_outbox contains 1 rows" in (
        result.stdout + result.stderr
    )


def test_constraints_reject_invalid_values(tmp_path: Path) -> None:
    db = tmp_path / "constraints.db"
    _run_alembic(db, "upgrade", "head")
    _seed_base(db)
    conn = sqlite3.connect(db)
    try:
        # 非法 data_scope
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO scene (contract_version, scene_id, course_id, data_scope, legacy) "
                "VALUES ('scene.persistence.v1', 'scene-bad-scope', 1, 'prod', 0)"
            )
        # 非法 scene_type
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO scene (contract_version, scene_id, course_id, data_scope, legacy) "
                "VALUES ('scene.persistence.v1', 'scene-revision-bad', 1, 'demo', 0)"
            )
            bad_revision_scene_id = conn.execute(
                "SELECT id FROM scene WHERE course_id = 1 AND data_scope = 'demo' "
                "AND scene_id = 'scene-revision-bad'"
            ).fetchone()[0]
            conn.execute(
                "INSERT INTO scene_revision "
                "(contract_version, scene_row_id, scene_id, course_id, revision_no, revision_hash, schema_version, "
                "scene_type, position, title, blocks, execution_mode, provider_role, data_scope, "
                "audit_status, validator_version, operator) "
                "VALUES ('scene.revision.persistence.v1', ?, 'scene-revision-bad', 1, 1, 'h', 'scene.v1', "
                "'game', 1, 'x', '[]', 'offline_rule', 'none', 'demo', 'passed', 'v1', 'test')",
                (bad_revision_scene_id,),
            )
        # 非法进度 status
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO scene_player_progress "
                "(contract_version, user_id, course_id, scene_id, scene_revision_hash, status, "
                "last_action_position, idempotency_key, execution_mode, provider_role, data_scope) "
                "VALUES ('player.progress.persistence.v1', 1, 1, 'scene-y', 'h', 'FINISHED', "
                "0, 'idem-bad', 'offline_rule', 'none', 'demo')"
            )
        # 非法 execution_mode
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO scene (contract_version, scene_id, course_id, data_scope, legacy) "
                "VALUES ('scene.persistence.v1', 'scene-action-bad', 1, 'demo', 0)"
            )
            bad_action_scene_id = conn.execute(
                "SELECT id FROM scene WHERE course_id = 1 AND data_scope = 'demo' "
                "AND scene_id = 'scene-action-bad'"
            ).fetchone()[0]
            conn.execute(
                "INSERT INTO scene_action "
                "(contract_version, scene_row_id, scene_id, course_id, action_id, scene_revision_hash, position, "
                "action_type, payload, execution_mode, provider_role, data_scope, content_hash, operator) "
                "VALUES ('action.persistence.v1', ?, 'scene-action-bad', 1, 'a1', 'h', 1, 'speech', '{}', "
                "'llm', 'none', 'demo', 'c1', 'test')",
                (bad_action_scene_id,),
            )
        # 合法行仍可插入（约束不误伤）
        conn.execute(
            "INSERT INTO scene (contract_version, scene_id, course_id, data_scope, legacy) "
            "VALUES ('scene.persistence.v1', 'scene-ok', 1, 'demo', 0)"
        )
        conn.commit()
    finally:
        conn.close()


def test_active_revision_pointer_semantics(tmp_path: Path) -> None:
    """A→B→A 指针切换与 append-only revision：迁移层验证唯一约束与指针列。"""
    db = tmp_path / "pointer.db"
    _run_alembic(db, "upgrade", "head")
    _seed_base(db)
    _insert_scene(db)
    conn = sqlite3.connect(db)
    try:
        scene_row_id = conn.execute(
            "SELECT id FROM scene WHERE course_id = 1 AND data_scope = 'demo' "
            "AND scene_id = 'scene-rag-intro'"
        ).fetchone()[0]
        # 同一 scene 的 revision_no 唯一
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO scene_revision "
                "(contract_version, scene_row_id, scene_id, course_id, revision_no, revision_hash, schema_version, "
                "scene_type, position, title, blocks, execution_mode, provider_role, data_scope, "
                "audit_status, validator_version, operator) "
                "VALUES ('scene.revision.persistence.v1', ?, 'scene-rag-intro', 1, 1, 'h2', 'scene.v1', "
                "'lecture', 1, 'dup', '[]', 'offline_rule', 'none', 'demo', 'passed', 'v1', 'test')",
                (scene_row_id,),
            )
        # 追加 revision_no=2 并切换指针（A→B）
        conn.execute(
            "INSERT INTO scene_revision "
            "(contract_version, scene_row_id, scene_id, course_id, revision_no, revision_hash, schema_version, "
            "scene_type, position, title, blocks, execution_mode, provider_role, data_scope, "
            "audit_status, validator_version, operator) "
            "VALUES ('scene.revision.persistence.v1', ?, 'scene-rag-intro', 1, 2, 'h2', 'scene.v1', "
            "'lecture', 1, 'RAG 简介 v2', '[{\"block_id\": \"b1\", \"revision_hash\": \"r1\", \"role\": \"primary\"}]', "
            "'offline_rule', 'none', 'demo', 'passed', 'v1', 'test')",
            (scene_row_id,),
        )
        conn.execute(
            "UPDATE scene SET active_revision_id = (SELECT id FROM scene_revision "
            "WHERE scene_row_id = ? AND revision_no = 2) "
            "WHERE id = ?",
            (scene_row_id, scene_row_id),
        )
        # B→A 回滚指针
        conn.execute(
            "UPDATE scene SET active_revision_id = (SELECT id FROM scene_revision "
            "WHERE scene_row_id = ? AND revision_no = 1) "
            "WHERE id = ?",
            (scene_row_id, scene_row_id),
        )
        conn.commit()
        rev_rows = conn.execute(
            "SELECT revision_no FROM scene_revision WHERE scene_row_id = ? ORDER BY revision_no",
            (scene_row_id,),
        ).fetchall()
        assert [r[0] for r in rev_rows] == [1, 2]  # append-only，两行都在
        pointer = conn.execute(
            "SELECT active_revision_id FROM scene WHERE id = ?", (scene_row_id,)
        ).fetchone()[0]
        first_rev = conn.execute(
            "SELECT id FROM scene_revision WHERE scene_row_id = ? AND revision_no = 1",
            (scene_row_id,),
        ).fetchone()[0]
        assert pointer == first_rev  # 指针回到 A
    finally:
        conn.close()


def test_active_revision_cross_identity_pointer_cleaned(tmp_path: Path) -> None:
    """审查 #2（P0）：跨课程/跨身份 active 指针在迁移 1500 被清理为 NULL。

    课程 A 的 scene 指针指向课程 B 的 revision → 迁移后 active_revision_id=NULL
    （fail-closed：宁可无 active revision 也不允许跨身份投影）。
    """
    db = tmp_path / "cross-identity.db"
    _run_alembic(db, "upgrade", "20260805_1400")  # 1500 之前：无 FK、无清理
    _seed_base(db)
    _insert_scene(db)  # scene-rag-intro (course 1) + revision (course 1)
    conn = sqlite3.connect(db)
    try:
        # 插入课程 2 的 scene + revision
        conn.execute(
            "INSERT INTO course (user_id, title, domain, status) VALUES (1, '课程B', 'rag', 'published')"
        )
        conn.execute(
            "INSERT INTO scene (contract_version, scene_id, course_id, data_scope, legacy) "
            "VALUES ('scene.persistence.v1', 'scene-other', 2, 'demo', 0)"
        )
        conn.execute(
            "INSERT INTO scene_revision "
            "(contract_version, scene_id, course_id, revision_no, revision_hash, schema_version, "
            "scene_type, position, title, blocks, execution_mode, provider_role, data_scope, "
            "audit_status, validator_version, operator) "
            "VALUES ('scene.revision.persistence.v1', 'scene-other', 2, 1, 'h2', 'scene.v1', "
            "'lecture', 1, '课程B 内容', '[{\"block_id\": \"b2\", \"revision_hash\": \"r2\", \"role\": \"primary\"}]', "
            "'offline_rule', 'none', 'demo', 'passed', 'v1', 'test')"
        )
        # 恶意指针：课程 1 的 scene 指向课程 2 的 revision
        rev_b = conn.execute(
            "SELECT id FROM scene_revision WHERE scene_id = 'scene-other'"
        ).fetchone()[0]
        conn.execute(
            "UPDATE scene SET active_revision_id = ? WHERE scene_id = 'scene-rag-intro'",
            (rev_b,),
        )
        conn.commit()
    finally:
        conn.close()
    _run_alembic(db, "upgrade", "head")
    assert _current_revision(db) == f"{REPAIR_HEAD} (head)"
    conn = sqlite3.connect(db)
    try:
        pointer = conn.execute(
            "SELECT active_revision_id FROM scene WHERE scene_id = 'scene-rag-intro'"
        ).fetchone()[0]
        assert pointer is None  # 跨身份指针被清理
        # 自己的合法指针不受影响
        pointer_ok = conn.execute(
            "SELECT active_revision_id FROM scene WHERE scene_id = 'scene-other'"
        ).fetchone()[0]
        assert pointer_ok is None  # scene-other 自己没设置指针（_insert_scene 只设置 scene-rag-intro）
        # 回填后仍可正常插入合法指针
        own_rev = conn.execute(
            "SELECT id FROM scene_revision WHERE scene_id = 'scene-rag-intro'"
        ).fetchone()[0]
        conn.execute(
            "UPDATE scene SET active_revision_id = ? WHERE scene_id = 'scene-rag-intro'",
            (own_rev,),
        )
        conn.commit()
    finally:
        conn.close()


def test_active_revision_fk_enforced_after_1500(tmp_path: Path) -> None:
    """审查 #2（P0）：1500 之后 active_revision_id 有外键约束（指向不存在的 revision 拒绝）。"""
    db = tmp_path / "fk.db"
    _run_alembic(db, "upgrade", "head")
    _seed_base(db)
    conn = sqlite3.connect(db)
    try:
        # 无外键约束时也应有 scene 行存在；1500 后 FK 生效
        conn.execute(
            "INSERT INTO scene (contract_version, scene_id, course_id, data_scope, legacy) "
            "VALUES ('scene.persistence.v1', 'scene-fk', 1, 'demo', 0)"
        )
        conn.commit()
    finally:
        conn.close()

    # SQLite 默认未开启外键；显式开启后验证 FK 拒绝不存在的 revision id
    conn = sqlite3.connect(db)
    try:
        conn.execute("PRAGMA foreign_keys = ON")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "UPDATE scene SET active_revision_id = 999999 WHERE scene_id = 'scene-fk'"
            )
    finally:
        conn.close()


def test_repair_migration_backfills_scene_child_rows_by_full_identity(
    tmp_path: Path,
) -> None:
    """1510 存量 child 行升级后必须绑定到唯一内部 Scene 行。"""
    db = tmp_path / "scene-row-backfill.db"
    _run_alembic(db, "upgrade", "20260807_1510")
    _seed_base(db)
    _insert_scene(db)

    conn = sqlite3.connect(db)
    try:
        before = conn.execute(
            "SELECT id FROM scene WHERE course_id = 1 AND data_scope = 'demo' "
            "AND scene_id = 'scene-rag-intro'"
        ).fetchone()[0]
    finally:
        conn.close()

    _run_alembic(db, "upgrade", "head")
    conn = sqlite3.connect(db)
    try:
        revision_scene_row_id = conn.execute(
            "SELECT scene_row_id FROM scene_revision WHERE scene_id = 'scene-rag-intro' "
            "AND course_id = 1 AND data_scope = 'demo'"
        ).fetchone()[0]
        action_scene_row_id = conn.execute(
            "SELECT scene_row_id FROM scene_action WHERE scene_id = 'scene-rag-intro' "
            "AND course_id = 1 AND data_scope = 'demo'"
        ).fetchone()[0]
    finally:
        conn.close()

    assert revision_scene_row_id == before
    assert action_scene_row_id == before


def test_repair_migration_rejects_unmatched_historical_scene_child(tmp_path: Path) -> None:
    """历史 child 无法映射到唯一 Scene 时不得借猜测继续升级。"""
    db = tmp_path / "unmatched-scene-child.db"
    _run_alembic(db, "upgrade", "20260807_1510")
    _seed_base(db)
    conn = sqlite3.connect(db)
    try:
        # SQLite 默认关闭外键，本用例故意构造一个历史损坏行，验证 1600
        # 在加入 scene_row_id 前显式 fail closed。
        conn.execute(
            "INSERT INTO scene_revision "
            "(contract_version, scene_id, course_id, revision_no, revision_hash, schema_version, "
            "scene_type, position, title, blocks, execution_mode, provider_role, data_scope, "
            "audit_status, validator_version, operator) "
            "VALUES ('scene.revision.persistence.v1', 'orphan-scene', 1, 1, 'orphan-hash', "
            "'scene.v1', 'lecture', 1, 'orphan', '[]', 'offline_rule', 'none', 'demo', "
            "'passed', 'v1', 'test')"
        )
        conn.commit()
    finally:
        conn.close()

    result = _run_alembic_result(db, "upgrade", "head")
    assert result.returncode != 0
    assert "cannot safely bind" in (result.stdout + result.stderr)


def test_repair_migration_scopes_public_scene_identity_and_child_rows(tmp_path: Path) -> None:
    """同名公开 Scene 可跨课程存在，子行只能绑定其确切内部 Scene 身份。"""
    db = tmp_path / "scoped-identity.db"
    _run_alembic(db, "upgrade", "head")
    _seed_base(db)
    conn = sqlite3.connect(db)
    try:
        conn.execute(
            "INSERT INTO course (user_id, title, domain, status) "
            "VALUES (1, '第二门课程', 'rag', 'published')"
        )
        conn.execute(
            "INSERT INTO scene (contract_version, scene_id, course_id, data_scope, legacy) "
            "VALUES ('scene.persistence.v1', 'shared-scene', 1, 'demo', 0)"
        )
        conn.execute(
            "INSERT INTO scene (contract_version, scene_id, course_id, data_scope, legacy) "
            "VALUES ('scene.persistence.v1', 'shared-scene', 2, 'demo', 0)"
        )
        first_scene_id = conn.execute(
            "SELECT id FROM scene WHERE course_id = 1 AND data_scope = 'demo' "
            "AND scene_id = 'shared-scene'"
        ).fetchone()[0]
        second_scene_id = conn.execute(
            "SELECT id FROM scene WHERE course_id = 2 AND data_scope = 'demo' "
            "AND scene_id = 'shared-scene'"
        ).fetchone()[0]
        conn.execute(
            "INSERT INTO scene_revision "
            "(contract_version, scene_row_id, scene_id, course_id, revision_no, revision_hash, "
            "schema_version, scene_type, position, title, blocks, execution_mode, provider_role, "
            "data_scope, audit_status, validator_version, operator) "
            "VALUES ('scene.revision.persistence.v1', ?, 'shared-scene', 1, 1, 'first-hash', "
            "'scene.v1', 'lecture', 1, 'first', '[]', 'offline_rule', 'none', 'demo', "
            "'passed', 'v1', 'test')",
            (first_scene_id,),
        )
        conn.execute(
            "INSERT INTO scene_revision "
            "(contract_version, scene_row_id, scene_id, course_id, revision_no, revision_hash, "
            "schema_version, scene_type, position, title, blocks, execution_mode, provider_role, "
            "data_scope, audit_status, validator_version, operator) "
            "VALUES ('scene.revision.persistence.v1', ?, 'shared-scene', 2, 1, 'second-hash', "
            "'scene.v1', 'lecture', 1, 'second', '[]', 'offline_rule', 'none', 'demo', "
            "'passed', 'v1', 'test')",
            (second_scene_id,),
        )
        conn.commit()
        conn.execute("PRAGMA foreign_keys = ON")
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO scene_revision "
                "(contract_version, scene_row_id, scene_id, course_id, revision_no, revision_hash, "
                "schema_version, scene_type, position, title, blocks, execution_mode, provider_role, "
                "data_scope, audit_status, validator_version, operator) "
                "VALUES ('scene.revision.persistence.v1', ?, 'shared-scene', 1, 1, 'duplicate-hash', "
                "'scene.v1', 'lecture', 1, 'duplicate', '[]', 'offline_rule', 'none', 'demo', "
                "'passed', 'v1', 'test')",
                (first_scene_id,),
            )
        # 内部 row_id 与冗余公开身份必须同属一个 Scene；只靠 row_id FK 会
        # 允许这条跨课程伪造行，故迁移必须建立四列复合 FK。
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO scene_revision "
                "(contract_version, scene_row_id, scene_id, course_id, revision_no, revision_hash, "
                "schema_version, scene_type, position, title, blocks, execution_mode, provider_role, "
                "data_scope, audit_status, validator_version, operator) "
                "VALUES ('scene.revision.persistence.v1', ?, 'shared-scene', 2, 2, 'forged-hash', "
                "'scene.v1', 'lecture', 2, 'forged', '[]', 'offline_rule', 'none', 'demo', "
                "'passed', 'v1', 'test')",
                (first_scene_id,),
            )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "INSERT INTO scene_action "
                "(contract_version, scene_row_id, scene_id, course_id, action_id, scene_revision_hash, "
                "position, action_type, payload, execution_mode, provider_role, data_scope, content_hash, operator) "
                "VALUES ('action.persistence.v1', ?, 'shared-scene', 2, 'forged-action', 'forged-hash', "
                "1, 'speech', '{}', 'offline_rule', 'none', 'demo', 'forged-content', 'test')",
                (first_scene_id,),
            )
    finally:
        conn.close()


def test_repair_downgrade_rejects_duplicate_scoped_public_scene_ids(tmp_path: Path) -> None:
    """回退到旧的全局 scene_id 模型前，必须在任何破坏性 DDL 前停止。"""
    db = tmp_path / "scoped-scene-downgrade-collision.db"
    _run_alembic(db, "upgrade", "head")
    _seed_base(db)
    conn = sqlite3.connect(db)
    try:
        conn.execute(
            "INSERT INTO course (user_id, title, domain, status) "
            "VALUES (1, '第二门课程', 'rag', 'published')"
        )
        for course_id in (1, 2):
            conn.execute(
                "INSERT INTO scene (contract_version, scene_id, course_id, data_scope, legacy) "
                "VALUES ('scene.persistence.v1', 'same-public-id', ?, 'demo', 0)",
                (course_id,),
            )
        conn.commit()
    finally:
        conn.close()

    result = _run_alembic_result(db, "downgrade", "20260807_1510")
    assert result.returncode != 0
    assert "cannot downgrade: scoped scene IDs would collide" in (
        result.stdout + result.stderr
    )
    # 失败不能半途丢数据；这也是 SQLite 非事务 DDL 下的显式回归保护。
    conn = sqlite3.connect(db)
    try:
        count = conn.execute(
            "SELECT count(*) FROM scene WHERE scene_id = 'same-public-id'"
        ).fetchone()[0]
    finally:
        conn.close()
    assert count == 2
