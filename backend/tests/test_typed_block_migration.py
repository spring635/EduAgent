"""Stage 9 Typed Block 持久化迁移测试（20260803_1700）。

覆盖（EDUAGENT-S9-NOMIG-REMEDIATION-20260803-01 测试要求）：
- Fresh DB：空库 upgrade head 成功、单 head、alembic check 归零；
- 既有 1600 DB：升级 1650→1700 成功；
- 1650→1700→1650→1700 往返；
- 幂等回填：有旧表数据的 DB 上执行 1700 回填，downgrade→upgrade 重跑不重复插入；
- 旧课程读取：回填后旧表数据原样保留；
- A→B→A 原子回滚：active_revision_id 指针原子回滚且 revision 行 append-only。

运行：python -m pytest tests/test_typed_block_migration.py -q
"""

from __future__ import annotations

import os
import json
import hashlib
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
        # alembic current 输出形如 "20260803_1700 (head)" 或 "20260803_1650"
        return stripped
    return ""


def _seed_legacy_data(db_path: Path) -> None:
    """在 1600 schema 上插入最少字段的旧表数据（course/slide/practice/test）。"""
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "INSERT INTO course (user_id, title, domain, status) VALUES (1, 'RAG 课程', 'rag', 'published')"
        )
        conn.execute(
            "INSERT INTO user_account (username, password_hash, role, status) "
            "VALUES ('owner', 'x', 'user', 'active')"
        )
        conn.execute(
            "INSERT INTO course_slide (course_id, slide_no, title, layout_type, content_md) "
            "VALUES (1, 1, 'RAG 概览', 'concept', '## RAG 正文')"
        )
        conn.execute(
            "INSERT INTO practice_guide (course_id, title, objective, steps) "
            "VALUES (1, 'RAG 实操', '跑通 Demo', '[\"安装依赖\",\"构建索引\"]')"
        )
        conn.execute(
            "INSERT INTO course_test_item (course_id, question_type, question, options, answer, explanation) "
            "VALUES (1, 'single', 'R 代表？', '[{\"label\":\"Retrieval\"},{\"label\":\"Random\"}]', "
            "'Retrieval', 'R 即 Retrieval。')"
        )
        conn.commit()
    finally:
        conn.close()


def _seed_legacy_handout_marker(db_path: Path, marker: str) -> None:
    """Seed a Phase 4 source marker without any pre-existing Typed Blocks."""
    conn = sqlite3.connect(db_path)
    try:
        conn.execute(
            "INSERT INTO user_account (id, username, password_hash, role, status) "
            "VALUES (1, 'marker-owner', 'x', 'user', 'active')"
        )
        conn.execute(
            "INSERT INTO course (id, user_id, title, domain, status) "
            "VALUES (1, 1, 'marker course', 'rag', 'draft')"
        )
        conn.execute(
            "INSERT INTO course_slide (course_id, slide_no, title, layout_type, content_md) "
            "VALUES (1, 1, 'marker slide', ?, 'legacy marker content')",
            (marker,),
        )
        conn.commit()
    finally:
        conn.close()


def _count_rows(db_path: Path, table: str) -> int:
    conn = sqlite3.connect(db_path)
    try:
        return conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
    finally:
        conn.close()


def _insert_legacy_revision(
    conn: sqlite3.Connection,
    *,
    block_id: str,
    course_id: int,
    data_scope: str,
    legacy: int,
    revision_no: int,
    revision_hash: str,
) -> int:
    cursor = conn.execute(
        "INSERT INTO typed_content_block_revision "
        "(contract_version, block_id, course_id, revision_no, revision_hash, "
        "schema_version, block_type, block_category, position, title, body, difficulty, "
        "execution_mode, provider_role, data_scope, audit_status, validator_version, "
        "legacy, legacy_from, legacy_production_mode, operator) "
        "VALUES (?, ?, ?, ?, ?, 'typed.block.v1', 'paragraph', 'required_knowledge', "
        "1, 'legacy', ?, 'foundational', 'unknown', 'none', ?, 'warning', "
        "'typed.block.v1.validator.3', ?, 'phase5.courseware.v1', 'legacy_unknown', 'test')",
        (
            "typed.block.revision.persistence.v1",
            block_id,
            course_id,
            revision_no,
            revision_hash,
            json.dumps({"block_type": "paragraph", "text": "legacy"}),
            data_scope,
            legacy,
        ),
    )
    return int(cursor.lastrowid)


def test_fresh_db_upgrade_to_head_and_check_clean(tmp_path: Path) -> None:
    db = tmp_path / "fresh.db"
    _run_alembic(db, "upgrade", "head")
    assert _current_revision(db) == f"{REPAIR_HEAD} (head)"
    # alembic check 必须归零
    out = _run_alembic(db, "check")
    assert "No new upgrade operations detected." in out
    # 三张新表存在
    assert _count_rows(db, "typed_content_block") >= 0
    conn = sqlite3.connect(db)
    try:
        tables = {
            r[0]
            for r in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            ).fetchall()
        }
    finally:
        conn.close()
    assert "typed_content_block" in tables
    assert "typed_content_block_revision" in tables
    assert "typed_content_block_gate_event" in tables


def test_upgrade_from_existing_1600_db(tmp_path: Path) -> None:
    db = tmp_path / "from1600.db"
    _run_alembic(db, "upgrade", "20260803_1600")
    assert _current_revision(db) == "20260803_1600"
    _seed_legacy_data(db)
    _run_alembic(db, "upgrade", "head")
    assert _current_revision(db) == f"{REPAIR_HEAD} (head)"
    out = _run_alembic(db, "check")
    assert "No new upgrade operations detected." in out


def test_1650_1710_roundtrip(tmp_path: Path) -> None:
    db = tmp_path / "roundtrip.db"
    _run_alembic(db, "upgrade", "head")
    _run_alembic(db, "downgrade", "20260803_1700")
    assert _current_revision(db) == "20260803_1700"
    _run_alembic(db, "upgrade", "head")
    assert _current_revision(db) == f"{REPAIR_HEAD} (head)"
    out = _run_alembic(db, "check")
    assert "No new upgrade operations detected." in out


def test_backfill_idempotent_and_legacy_tables_kept(tmp_path: Path) -> None:
    """回填幂等：downgrade→upgrade 重跑回填不重复插入；旧表数据原样保留。"""
    db = tmp_path / "backfill.db"
    _run_alembic(db, "upgrade", "20260803_1600")
    _seed_legacy_data(db)
    _run_alembic(db, "upgrade", "head")
    assert _current_revision(db) == f"{REPAIR_HEAD} (head)"

    # 回填结果：slide 1 块 + practice 2 块 + test 1 块 = 4 个 legacy block；
    # 1710 还会对 1700 的 SQLite JSON 文本误回填追加修复 revision。
    blocks = _count_rows(db, "typed_content_block")
    revisions = _count_rows(db, "typed_content_block_revision")
    events = _count_rows(db, "typed_content_block_gate_event")
    assert blocks == 4, f"expected 4 backfilled blocks, got {blocks}"
    assert revisions >= 4
    assert events >= 4

    # 旧表数据原样保留（兼容/回滚来源）
    assert _count_rows(db, "course_slide") == 1
    assert _count_rows(db, "practice_guide") == 1
    assert _count_rows(db, "course_test_item") == 1

    # 幂等：downgrade 1650（回填数据被删除）→ upgrade 1700（重新回填）→ 数量一致
    _run_alembic(db, "downgrade", "20260803_1650")
    assert _current_revision(db) == "20260803_1650"
    _run_alembic(db, "upgrade", "head")
    assert _count_rows(db, "typed_content_block") == 4
    assert _count_rows(db, "typed_content_block_revision") >= 4
    # 旧表仍原样
    assert _count_rows(db, "course_slide") == 1
    assert _count_rows(db, "course_test_item") == 1

    # 回填块不可正式发布（legacy 投影语义）
    conn = sqlite3.connect(db)
    try:
        row = conn.execute(
            "SELECT b.legacy, r.block_type, r.block_category, r.legacy_production_mode, "
            "r.execution_mode FROM typed_content_block b "
            "JOIN typed_content_block_revision r ON r.id = b.active_revision_id "
            "WHERE b.block_id = 'legacy-1-test-1'"
        ).fetchone()
    finally:
        conn.close()
    assert row is not None
    legacy, block_type, block_category, prod_mode, exec_mode = row
    assert legacy == 1
    assert block_type == "quiz"  # 旧测评保留 quiz 语义
    assert block_category == "required_assessment"
    assert prod_mode == "legacy_unknown"
    assert exec_mode == "unknown"

    # 1700 通过 SQL 文本读取 SQLite JSON，曾把字符串逐字符适配；1710 必须先 json.loads
    # 并在保留历史 revision 的同时把 active 指针修复到语义正确的 revision。
    conn = sqlite3.connect(db)
    try:
        practice_body = json.loads(
            conn.execute(
                "SELECT r.body FROM typed_content_block b "
                "JOIN typed_content_block_revision r ON r.id = b.active_revision_id "
                "WHERE b.block_id = 'legacy-1-practice-1-steps'"
            ).fetchone()[0]
        )
        quiz_body = json.loads(
            conn.execute(
                "SELECT r.body FROM typed_content_block b "
                "JOIN typed_content_block_revision r ON r.id = b.active_revision_id "
                "WHERE b.block_id = 'legacy-1-test-1'"
            ).fetchone()[0]
        )
    finally:
        conn.close()
    assert practice_body["steps"] == ["安装依赖", "构建索引"]
    assert quiz_body["options"] == ["Retrieval", "Random"]
    assert quiz_body["answer_index"] == 0


@pytest.mark.parametrize(
    ("marker", "expected_execution_mode", "expected_provider_role"),
    [
        ("p4rag_handout_v1__seed", "seed", "none"),
        ("p4rag_handout_v1__real_llm", "real_provider", "generation"),
    ],
)
def test_1710_preserves_known_handout_marker_truth(
    tmp_path: Path,
    marker: str,
    expected_execution_mode: str,
    expected_provider_role: str,
) -> None:
    """1710 upgrades exact old source markers instead of erasing them as unknown."""
    db = tmp_path / f"marker-{expected_execution_mode}.db"
    _run_alembic(db, "upgrade", "20260803_1600")
    _seed_legacy_handout_marker(db, marker)
    _run_alembic(db, "upgrade", "head")

    conn = sqlite3.connect(db)
    try:
        row = conn.execute(
            "SELECT r.execution_mode, r.provider_role, r.legacy_production_mode "
            "FROM typed_content_block b "
            "JOIN typed_content_block_revision r ON r.id = b.active_revision_id "
            "WHERE b.block_id = 'legacy-1-slide-1'"
        ).fetchone()
    finally:
        conn.close()
    assert row == (expected_execution_mode, expected_provider_role, "unverified")


def test_1710_repairs_an_existing_1700_sqlite_json_backfill(tmp_path: Path) -> None:
    """已到 1700 的数据库也要前向修复，不能要求重建或改写 1700。"""
    db = tmp_path / "from1700.db"
    _run_alembic(db, "upgrade", "20260803_1600")
    _seed_legacy_data(db)
    _run_alembic(db, "upgrade", "20260803_1700")

    conn = sqlite3.connect(db)
    try:
        buggy_body = json.loads(
            conn.execute(
                "SELECT r.body FROM typed_content_block b "
                "JOIN typed_content_block_revision r ON r.id = b.active_revision_id "
                "WHERE b.block_id = 'legacy-1-practice-1-steps'"
            ).fetchone()[0]
        )
    finally:
        conn.close()
    assert buggy_body["steps"] != ["安装依赖", "构建索引"]

    _run_alembic(db, "upgrade", "head")
    assert _current_revision(db) == f"{REPAIR_HEAD} (head)"
    conn = sqlite3.connect(db)
    try:
        repaired_body = json.loads(
            conn.execute(
                "SELECT r.body FROM typed_content_block b "
                "JOIN typed_content_block_revision r ON r.id = b.active_revision_id "
                "WHERE b.block_id = 'legacy-1-practice-1-steps'"
            ).fetchone()[0]
        )
    finally:
        conn.close()
    assert repaired_body["steps"] == ["安装依赖", "构建索引"]


def test_1710_rehashes_a_valid_active_revision_from_the_old_algorithm(
    tmp_path: Path,
) -> None:
    """Adding schema_version to revision_hash needs a forward, fail-closed repair."""
    from app.schemas.typed_block import TypedContentBlock
    from app.services.content_block_revision import HASH_INCLUDE_FIELDS

    db = tmp_path / "old-hash-algorithm.db"
    _run_alembic(db, "upgrade", "20260803_1700")
    body = {
        "block_type": "concept",
        "text": "text",
        "key_terms": [],
    }
    canonical_source_anchor = {"document_version_id": 1, "canonical_chunk_id": 1}
    block = TypedContentBlock.model_validate(
        {
            "schema_version": "typed.block.v1",
            "block_id": "hash-repair-block",
            "block_type": "concept",
            "block_category": "required_knowledge",
            "course_id": 1,
            "position": 1,
            "title": "Concept",
            "body": body,
            "difficulty": "foundational",
            "knowledge_point_key": "rag:concept",
            "knowledge_point_id": 1,
            "knowledge_point_version": 1,
            "canonical_source_anchor": canonical_source_anchor,
            "execution_mode": "real_provider",
            "provider_role": "generation",
            "data_scope": "demo",
            "formal_gate_refs": [],
            "audit_status": "passed",
            "validator_version": "typed.block.v1.validator.3",
            "stale": False,
            "governance_revision": 0,
            "legacy": False,
        }
    )
    # The 1700 algorithm was valid for this payload but omitted schema_version.
    old_payload = block.model_dump(
        mode="json", include=set(HASH_INCLUDE_FIELDS) - {"schema_version"}
    )
    old_hash = hashlib.sha256(
        json.dumps(
            old_payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")
        ).encode("utf-8")
    ).hexdigest()
    conn = sqlite3.connect(db)
    try:
        conn.execute(
            "INSERT INTO user_account (id, username, password_hash, role, status) "
            "VALUES (1, 'hash-owner', 'x', 'user', 'active')"
        )
        conn.execute(
            "INSERT INTO course (id, user_id, title, domain, status) "
            "VALUES (1, 1, 'c1', 'rag', 'draft')"
        )
        conn.execute(
            "INSERT INTO typed_content_block "
            "(contract_version, block_id, course_id, data_scope, legacy) "
            "VALUES ('typed.block.persistence.v1', 'hash-repair-block', 1, 'demo', 0)"
        )
        revision = conn.execute(
            "INSERT INTO typed_content_block_revision "
            "(contract_version, block_id, course_id, revision_no, revision_hash, "
            "schema_version, block_type, block_category, position, title, body, difficulty, "
            "knowledge_point_key, knowledge_point_id, knowledge_point_version, "
            "canonical_source_anchor, execution_mode, provider_role, data_scope, "
            "formal_gate_refs, audit_status, validator_version, stale, governance_revision, "
            "legacy, operator) "
            "VALUES ('typed.block.revision.persistence.v1', 'hash-repair-block', 1, 1, ?, "
            "'typed.block.v1', 'concept', 'required_knowledge', 1, 'Concept', ?, "
            "'foundational', 'rag:concept', 1, 1, ?, 'real_provider', 'generation', "
            "'demo', '[]', 'passed', 'typed.block.v1.validator.3', 0, 0, 0, 'manual')",
            (
                old_hash,
                json.dumps(body),
                json.dumps(canonical_source_anchor),
            ),
        )
        conn.execute(
            "UPDATE typed_content_block SET active_revision_id=? "
            "WHERE block_id='hash-repair-block'",
            (revision.lastrowid,),
        )
        conn.commit()
    finally:
        conn.close()

    _run_alembic(db, "upgrade", "head")
    conn = sqlite3.connect(db)
    try:
        active = conn.execute(
            "SELECT r.revision_no, r.revision_hash, r.audit_status, r.formal_gate_refs "
            "FROM typed_content_block b "
            "JOIN typed_content_block_revision r ON r.id = b.active_revision_id "
            "WHERE b.block_id='hash-repair-block'"
        ).fetchone()
    finally:
        conn.close()
    assert active is not None
    assert active[0] == 2
    assert active[1] != old_hash
    assert active[2] == "pending"
    assert json.loads(active[3]) == []


def test_1710_sqlite_triggers_reject_cross_identity_revisions_and_active_pointer(
    tmp_path: Path,
) -> None:
    """数据库层也必须拒绝跨 course/scope/legacy 的 child revision 和 active 指针。"""
    db = tmp_path / "identity.db"
    _run_alembic(db, "upgrade", "head")
    conn = sqlite3.connect(db)
    try:
        conn.execute(
            "INSERT INTO user_account (id, username, password_hash, role, status) "
            "VALUES (1, 'identity-owner', 'x', 'user', 'active')"
        )
        conn.execute(
            "INSERT INTO course (id, user_id, title, domain, status) "
            "VALUES (1, 1, 'c1', 'rag', 'draft')"
        )
        conn.execute(
            "INSERT INTO course (id, user_id, title, domain, status) "
            "VALUES (2, 1, 'c2', 'rag', 'draft')"
        )
        conn.execute(
            "INSERT INTO typed_content_block "
            "(contract_version, block_id, course_id, data_scope, legacy) "
            "VALUES ('typed.block.persistence.v1', 'identity-a', 1, 'demo', 1)"
        )
        conn.execute(
            "INSERT INTO typed_content_block "
            "(contract_version, block_id, course_id, data_scope, legacy) "
            "VALUES ('typed.block.persistence.v1', 'identity-b', 2, 'test', 1)"
        )
        conn.execute(
            "INSERT INTO typed_content_block "
            "(contract_version, block_id, course_id, data_scope, legacy) "
            "VALUES ('typed.block.persistence.v1', 'identity-c', 1, 'formal', 1)"
        )
        revision_a = _insert_legacy_revision(
            conn,
            block_id="identity-a",
            course_id=1,
            data_scope="demo",
            legacy=1,
            revision_no=1,
            revision_hash="a" * 64,
        )
        revision_b = _insert_legacy_revision(
            conn,
            block_id="identity-b",
            course_id=2,
            data_scope="test",
            legacy=1,
            revision_no=1,
            revision_hash="b" * 64,
        )
        revision_c = _insert_legacy_revision(
            conn,
            block_id="identity-c",
            course_id=1,
            data_scope="formal",
            legacy=1,
            revision_no=1,
            revision_hash="c" * 64,
        )
        conn.execute(
            "UPDATE typed_content_block SET active_revision_id=? WHERE block_id='identity-a'",
            (revision_a,),
        )
        conn.execute(
            "UPDATE typed_content_block SET active_revision_id=? WHERE block_id='identity-b'",
            (revision_b,),
        )
        conn.commit()

        with pytest.raises(sqlite3.IntegrityError):
            _insert_legacy_revision(
                conn,
                block_id="identity-a",
                course_id=2,
                data_scope="test",
                legacy=1,
                revision_no=2,
                revision_hash="c" * 64,
            )
        with pytest.raises(sqlite3.IntegrityError):
            _insert_legacy_revision(
                conn,
                block_id="identity-a",
                course_id=1,
                data_scope="demo",
                legacy=0,
                revision_no=2,
                revision_hash="d" * 64,
            )
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "UPDATE typed_content_block SET active_revision_id=? WHERE block_id='identity-a'",
                (revision_b,),
            )
        # Position is course-global: a formal block cannot take the same active
        # position already occupied by demo, otherwise Stage 10 Scene order is
        # ambiguous even though scope-filtered reads differ.
        with pytest.raises(sqlite3.IntegrityError):
            conn.execute(
                "UPDATE typed_content_block SET active_revision_id=? WHERE block_id='identity-c'",
                (revision_c,),
            )
    finally:
        conn.close()


def test_1710_fails_closed_when_a_preexisting_course_position_conflicts(
    tmp_path: Path,
) -> None:
    """1710 may repair deterministic legacy data, but must not hide other collisions."""
    db = tmp_path / "historical-position-conflict.db"
    _run_alembic(db, "upgrade", "20260803_1700")
    conn = sqlite3.connect(db)
    try:
        conn.execute(
            "INSERT INTO user_account (id, username, password_hash, role, status) "
            "VALUES (1, 'position-owner', 'x', 'user', 'active')"
        )
        conn.execute(
            "INSERT INTO course (id, user_id, title, domain, status) "
            "VALUES (1, 1, 'c1', 'rag', 'draft')"
        )
        for block_id, scope, revision_hash in (
            ("historical-demo-a", "demo", "d" * 64),
            ("historical-demo-b", "demo", "e" * 64),
        ):
            conn.execute(
                "INSERT INTO typed_content_block "
                "(contract_version, block_id, course_id, data_scope, legacy) "
                "VALUES ('typed.block.persistence.v1', ?, 1, ?, 1)",
                (block_id, scope),
            )
            revision_id = _insert_legacy_revision(
                conn,
                block_id=block_id,
                course_id=1,
                data_scope=scope,
                legacy=1,
                revision_no=1,
                revision_hash=revision_hash,
            )
            conn.execute(
                "UPDATE typed_content_block SET active_revision_id=? WHERE block_id=?",
                (revision_id, block_id),
            )
        conn.commit()
    finally:
        conn.close()

    result = _run_alembic_result(db, "upgrade", "head")
    assert result.returncode != 0
    assert "active position conflicts remain" in (result.stdout + result.stderr)


def test_active_revision_atomic_rollback(tmp_path: Path) -> None:
    """A→B→A 原子回滚：只改 active_revision_id 指针，revision 行 append-only 保留。"""
    db = tmp_path / "rollback.db"
    _run_alembic(db, "upgrade", "head")
    conn = sqlite3.connect(db)
    try:
        # 物化 block + revision A
        conn.execute(
            "INSERT INTO typed_content_block (contract_version, block_id, course_id, data_scope, legacy) "
            "VALUES ('typed.block.persistence.v1', 'demo-block-1', 1, 'demo', 1)"
        )
        conn.execute(
            "INSERT INTO typed_content_block_revision "
            "(contract_version, block_id, course_id, revision_no, revision_hash, schema_version, "
            "block_type, block_category, position, title, body, difficulty, execution_mode, "
                "provider_role, data_scope, audit_status, validator_version, legacy, legacy_from, "
                "legacy_production_mode, operator) "
            "VALUES ('typed.block.revision.persistence.v1', 'demo-block-1', 1, 1, "
            "'aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa', "
            "'typed.block.v1', 'paragraph', 'required_knowledge', 1, 'A 版', "
            "'{\"block_type\": \"paragraph\", \"text\": \"A\"}', 'foundational', 'unknown', "
                "'none', 'demo', 'warning', 'typed.block.v1.validator.3', 1, "
                "'phase5.courseware.v1', 'legacy_unknown', 'tester')"
        )
        rev_a = conn.execute(
            "SELECT id FROM typed_content_block_revision WHERE block_id='demo-block-1' AND revision_no=1"
        ).fetchone()[0]
        # revision B
        conn.execute(
            "INSERT INTO typed_content_block_revision "
            "(contract_version, block_id, course_id, revision_no, revision_hash, schema_version, "
            "block_type, block_category, position, title, body, difficulty, execution_mode, "
                "provider_role, data_scope, audit_status, validator_version, legacy, legacy_from, "
                "legacy_production_mode, operator) "
            "VALUES ('typed.block.revision.persistence.v1', 'demo-block-1', 1, 2, "
            "'bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb', "
            "'typed.block.v1', 'paragraph', 'required_knowledge', 1, 'B 版', "
            "'{\"block_type\": \"paragraph\", \"text\": \"B\"}', 'foundational', 'unknown', "
                "'none', 'demo', 'warning', 'typed.block.v1.validator.3', 1, "
                "'phase5.courseware.v1', 'legacy_unknown', 'tester')"
        )
        rev_b = conn.execute(
            "SELECT id FROM typed_content_block_revision WHERE block_id='demo-block-1' AND revision_no=2"
        ).fetchone()[0]
        # A→B
        conn.execute(
            "UPDATE typed_content_block SET active_revision_id=? WHERE block_id='demo-block-1'",
            (rev_b,),
        )
        # B→A（原子回滚到旧 revision）
        conn.execute(
            "UPDATE typed_content_block SET active_revision_id=? WHERE block_id='demo-block-1'",
            (rev_a,),
        )
        conn.commit()
        active = conn.execute(
            "SELECT active_revision_id FROM typed_content_block WHERE block_id='demo-block-1'"
        ).fetchone()[0]
        rev_count = conn.execute(
            "SELECT COUNT(*) FROM typed_content_block_revision WHERE block_id='demo-block-1'"
        ).fetchone()[0]
        active_title = conn.execute(
            "SELECT title FROM typed_content_block_revision WHERE id=?", (active,)
        ).fetchone()[0]
    finally:
        conn.close()
    assert active == rev_a
    assert active_title == "A 版"
    # append-only：两次 revision 行都保留
    assert rev_count == 2
