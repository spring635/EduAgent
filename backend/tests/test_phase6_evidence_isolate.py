import json
import sqlite3
import threading
from datetime import datetime, timezone

import pytest

import scripts.phase6_evidence_audit as audit_module
import scripts.phase6_evidence_isolate as isolate_module
from scripts.phase6_evidence_audit import audit_connection, audit_database
from scripts.phase6_evidence_isolate import execute_isolate


def _create_database(path):
    with sqlite3.connect(path) as connection:
        connection.executescript(
            """
            CREATE TABLE course (
                id INTEGER PRIMARY KEY,
                title TEXT NOT NULL
            );
            CREATE TABLE course_slide (
                id INTEGER PRIMARY KEY,
                course_id INTEGER NOT NULL,
                title TEXT NOT NULL,
                used_chunk_ids JSON
            );
            CREATE TABLE generation_task (
                id INTEGER PRIMARY KEY,
                result_course_id INTEGER,
                generation_options JSON NOT NULL
            );
            CREATE TABLE agent_log (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                task_id INTEGER NOT NULL,
                agent_key TEXT NOT NULL,
                agent_name TEXT NOT NULL,
                status TEXT NOT NULL,
                input_data JSON,
                output_data JSON,
                summary TEXT,
                error_message TEXT,
                started_at TEXT,
                ended_at TEXT,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            );
            """
        )
        connection.executemany(
            "INSERT INTO course (id, title) VALUES (?, ?)",
            [(10, "Course 10"), (20, "Course 20")],
        )
        connection.executemany(
            "INSERT INTO course_slide (id, course_id, title, used_chunk_ids) VALUES (?, ?, ?, ?)",
            [
                (1, 10, "Slide 1", json.dumps(["knowledge://legacy.md#one"])),
                (2, 20, "Slide 2", json.dumps(["knowledge://legacy.md#two"])),
                (3, 20, "Slide 3", json.dumps(["knowledge://legacy.md#two"])),
            ],
        )
        connection.executemany(
            "INSERT INTO generation_task (id, result_course_id, generation_options) VALUES (?, ?, ?)",
            [
                (100, 10, json.dumps({"content_source": "seed"})),
                (200, 20, json.dumps({"content_source": "seed"})),
            ],
        )
        connection.executemany(
            """
            INSERT INTO agent_log (
                id, task_id, agent_key, agent_name, status, input_data, output_data, summary
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (1000, 100, "retrieval", "Retrieval", "success", "{}", json.dumps({"used_chunk_ids": ["knowledge://legacy.md#one"]}), "original"),
                (2000, 200, "retrieval", "Retrieval", "success", "{}", json.dumps({"used_chunk_ids": ["knowledge://legacy.md#two"]}), "original"),
            ],
        )


def _rows(path, sql):
    with sqlite3.connect(path) as connection:
        return connection.execute(sql).fetchall()


def _isolate_kwargs(tmp_path, *, operation_id="phase6-isolate-transaction-test"):
    database_path = tmp_path / "source.db"
    backup_path = tmp_path / "backup.db"
    journal_path = tmp_path / "journal.json"
    _create_database(database_path)
    knowledge_root = tmp_path / "missing-knowledge"
    dry_run = audit_database(
        database_path=database_path,
        course_ids=[10, 20],
        knowledge_root=knowledge_root,
    )
    return {
        "database_path": database_path,
        "course_ids": [10, 20],
        "knowledge_root": knowledge_root,
        "expected_unique_references": 2,
        "expected_candidate_set_sha256": dry_run["candidate_set_sha256"],
        "backup_path": backup_path,
        "journal_path": journal_path,
        "operation_id": operation_id,
        "occurred_at": datetime(2026, 7, 16, 8, 0, tzinfo=timezone.utc),
    }


def _expected_operation_manifest(kwargs):
    with sqlite3.connect(kwargs["database_path"]) as connection:
        rows = connection.execute(
            """
            SELECT
                gt.result_course_id,
                gt.id,
                al.id,
                al.input_data
            FROM generation_task AS gt
            JOIN agent_log AS al
              ON al.task_id = gt.id
             AND al.agent_key = 'evidence_validation'
            ORDER BY gt.result_course_id
            """
        ).fetchall()
    parsed_inputs = [json.loads(row[3]) for row in rows]
    return {
        "contract_version": "phase6.isolate.operation-manifest.v1",
        "operation_id": kwargs["operation_id"],
        "occurred_at": parsed_inputs[0]["occurred_at"],
        "course_ids": [row[0] for row in rows],
        "candidate_set_sha256": kwargs["expected_candidate_set_sha256"],
        "backup_sha256": parsed_inputs[0]["backup_sha256"],
        "records": [
            {
                "course_id": row[0],
                "task_id": row[1],
                "validation_log_id": row[2],
                "output_sha256": input_data["output_sha256"],
            }
            for row, input_data in zip(rows, parsed_inputs, strict=True)
        ],
    }


def test_execute_isolate_backs_up_and_only_adds_logs_and_meta_pointers(tmp_path):
    database_path = tmp_path / "source.db"
    backup_path = tmp_path / "backup.db"
    journal_path = tmp_path / "journal.json"
    _create_database(database_path)
    knowledge_root = tmp_path / "missing-knowledge"
    dry_run = audit_database(
        database_path=database_path,
        course_ids=[10, 20],
        knowledge_root=knowledge_root,
    )
    courses_before = _rows(database_path, "SELECT * FROM course ORDER BY id")
    slides_before = _rows(database_path, "SELECT * FROM course_slide ORDER BY id")
    original_logs_before = _rows(
        database_path,
        "SELECT * FROM agent_log WHERE agent_key != 'evidence_validation' ORDER BY id",
    )

    result = execute_isolate(
        database_path=database_path,
        course_ids=[10, 20],
        knowledge_root=knowledge_root,
        expected_unique_references=2,
        expected_candidate_set_sha256=dry_run["candidate_set_sha256"],
        backup_path=backup_path,
        journal_path=journal_path,
        operation_id="phase6-isolate-test-success",
        occurred_at=datetime(2026, 7, 16, 8, 0, tzinfo=timezone.utc),
    )

    assert result["status"] == "committed"
    assert result["backup"]["path"] == str(backup_path.resolve())
    assert result["backup"]["size"] > 0
    assert len(result["backup"]["sha256"]) == 64
    assert result["backup"]["integrity_check"] == "ok"
    assert _rows(
        backup_path,
        "SELECT COUNT(*) FROM agent_log WHERE agent_key = 'evidence_validation'",
    ) == [(0,)]
    assert all(
        "_evidence_meta" not in json.loads(row[0])
        for row in _rows(backup_path, "SELECT generation_options FROM generation_task")
    )
    assert result["exit_gate"]["passed"] is True
    assert result["exit_gate"]["summary"]["isolated"] == 2
    assert _rows(database_path, "SELECT * FROM course ORDER BY id") == courses_before
    assert _rows(database_path, "SELECT * FROM course_slide ORDER BY id") == slides_before
    assert _rows(
        database_path,
        "SELECT * FROM agent_log WHERE agent_key != 'evidence_validation' ORDER BY id",
    ) == original_logs_before
    assert _rows(
        database_path,
        "SELECT COUNT(*) FROM agent_log WHERE agent_key = 'evidence_validation'",
    ) == [(2,)]
    with sqlite3.connect(database_path) as connection:
        pointers = [
            json.loads(row[0])["_evidence_meta"]
            for row in connection.execute(
                "SELECT generation_options FROM generation_task ORDER BY id"
            )
        ]
    assert all(pointer["status"] == "isolated" for pointer in pointers)
    assert all(pointer["validation_log_id"] for pointer in pointers)
    assert json.loads(journal_path.read_text(encoding="utf-8"))["status"] == "committed"


def test_execute_isolate_rolls_back_all_database_changes_on_pointer_failure(tmp_path):
    database_path = tmp_path / "source.db"
    backup_path = tmp_path / "backup.db"
    journal_path = tmp_path / "journal.json"
    _create_database(database_path)
    knowledge_root = tmp_path / "missing-knowledge"
    dry_run = audit_database(
        database_path=database_path,
        course_ids=[10, 20],
        knowledge_root=knowledge_root,
    )
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            """
            CREATE TRIGGER reject_evidence_pointer
            BEFORE UPDATE OF generation_options ON generation_task
            BEGIN
                SELECT RAISE(ABORT, 'pointer update rejected');
            END;
            """
        )

    with pytest.raises(sqlite3.DatabaseError, match="pointer update rejected"):
        execute_isolate(
            database_path=database_path,
            course_ids=[10, 20],
            knowledge_root=knowledge_root,
            expected_unique_references=2,
            expected_candidate_set_sha256=dry_run["candidate_set_sha256"],
            backup_path=backup_path,
            journal_path=journal_path,
            operation_id="phase6-isolate-test-rollback",
            occurred_at=datetime(2026, 7, 16, 8, 0, tzinfo=timezone.utc),
        )

    assert backup_path.exists()
    assert _rows(
        database_path,
        "SELECT COUNT(*) FROM agent_log WHERE agent_key = 'evidence_validation'",
    ) == [(0,)]
    assert all(
        "_evidence_meta" not in json.loads(row[0])
        for row in _rows(database_path, "SELECT generation_options FROM generation_task")
    )
    journal = json.loads(journal_path.read_text(encoding="utf-8"))
    assert journal["status"] == "rolled_back"
    assert "pointer update rejected" in journal["error"]


def test_execute_isolate_refuses_candidate_set_drift_before_backup_or_write(tmp_path):
    database_path = tmp_path / "source.db"
    backup_path = tmp_path / "backup.db"
    journal_path = tmp_path / "journal.json"
    _create_database(database_path)

    with pytest.raises(ValueError, match="candidate set hash mismatch"):
        execute_isolate(
            database_path=database_path,
            course_ids=[10, 20],
            knowledge_root=tmp_path / "missing-knowledge",
            expected_unique_references=2,
            expected_candidate_set_sha256="0" * 64,
            backup_path=backup_path,
            journal_path=journal_path,
            operation_id="phase6-isolate-test-drift",
            occurred_at=datetime(2026, 7, 16, 8, 0, tzinfo=timezone.utc),
        )

    assert not backup_path.exists()
    assert not journal_path.exists()
    assert _rows(
        database_path,
        "SELECT COUNT(*) FROM agent_log WHERE agent_key = 'evidence_validation'",
    ) == [(0,)]


def test_precommit_audit_uses_current_connection_and_sees_uncommitted_rows(
    tmp_path,
    monkeypatch,
):
    kwargs = _isolate_kwargs(tmp_path)
    observed = []
    real_audit_connection = isolate_module.audit_connection

    def observing_audit_connection(**audit_kwargs):
        result = real_audit_connection(**audit_kwargs)
        observed.append(
            {
                "connection_id": id(audit_kwargs["connection"]),
                "in_transaction": audit_kwargs["connection"].in_transaction,
                "summary": result["summary"],
            }
        )
        return result

    monkeypatch.setattr(
        isolate_module,
        "audit_connection",
        observing_audit_connection,
    )

    result = execute_isolate(**kwargs)

    assert result["status"] == "committed"
    assert len(observed) == 2
    assert {item["connection_id"] for item in observed} == {observed[0]["connection_id"]}
    assert all(item["in_transaction"] for item in observed)
    assert observed[0]["summary"]["isolate_candidates"] == 2
    assert observed[1]["summary"]["isolated"] == 2
    assert result["precommit_audit"]["summary"]["isolated"] == 2


def test_audit_connection_does_not_commit_rollback_close_or_open_second_connection(
    tmp_path,
    monkeypatch,
):
    database_path = tmp_path / "source.db"
    _create_database(database_path)
    ownership_calls = []

    class OwnershipSpy:
        def __init__(self, connection):
            self._connection = connection

        def execute(self, *args, **kwargs):
            return self._connection.execute(*args, **kwargs)

        def commit(self):
            ownership_calls.append("commit")
            raise AssertionError("audit_connection must not commit")

        def rollback(self):
            ownership_calls.append("rollback")
            raise AssertionError("audit_connection must not roll back")

        def close(self):
            ownership_calls.append("close")
            raise AssertionError("audit_connection must not close")

    with sqlite3.connect(database_path) as connection:
        connection.row_factory = sqlite3.Row
        connection.execute("BEGIN IMMEDIATE")
        spy = OwnershipSpy(connection)

        def reject_second_connection(*args, **kwargs):
            ownership_calls.append("open")
            raise AssertionError("audit_connection must not open a second connection")

        monkeypatch.setattr(audit_module.sqlite3, "connect", reject_second_connection)
        result = audit_connection(
            connection=spy,
            database_path=database_path,
            course_ids=[10, 20],
            knowledge_root=tmp_path / "missing-knowledge",
        )

    assert result["summary"]["isolate_candidates"] == 2
    assert ownership_calls == []


def test_precommit_exit_gate_failure_rolls_back_without_changes(tmp_path, monkeypatch):
    kwargs = _isolate_kwargs(tmp_path)
    database_path = kwargs["database_path"]
    slides_before = _rows(database_path, "SELECT * FROM course_slide ORDER BY id")
    tasks_before = _rows(database_path, "SELECT * FROM generation_task ORDER BY id")
    logs_before = _rows(database_path, "SELECT * FROM agent_log ORDER BY id")

    def failing_gate(*, audit, expected_unique_references):
        return {
            "passed": False,
            "summary": audit["summary"],
            "rule": "forced test gate failure",
        }

    monkeypatch.setattr(isolate_module, "_historical_exit_gate", failing_gate)

    result = execute_isolate(**kwargs)

    assert result["status"] == "precommit_exit_gate_failed"
    assert result["committed"] is False
    assert result["rolled_back"] is True
    assert result["precommit_exit_gate"]["passed"] is False
    assert _rows(database_path, "SELECT * FROM course_slide ORDER BY id") == slides_before
    assert _rows(database_path, "SELECT * FROM generation_task ORDER BY id") == tasks_before
    assert _rows(database_path, "SELECT * FROM agent_log ORDER BY id") == logs_before
    assert "committed_exit_gate_failed" not in kwargs["journal_path"].read_text(
        encoding="utf-8"
    )


def test_second_course_failure_rolls_back_whole_batch(tmp_path):
    kwargs = _isolate_kwargs(tmp_path)
    database_path = kwargs["database_path"]
    tasks_before = _rows(database_path, "SELECT * FROM generation_task ORDER BY id")
    logs_before = _rows(database_path, "SELECT * FROM agent_log ORDER BY id")
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            """
            CREATE TRIGGER reject_second_course_validation_log
            BEFORE INSERT ON agent_log
            WHEN NEW.agent_key = 'evidence_validation' AND NEW.task_id = 200
            BEGIN
                SELECT RAISE(ABORT, 'second course rejected');
            END;
            """
        )

    with pytest.raises(sqlite3.DatabaseError, match="second course rejected"):
        execute_isolate(**kwargs)

    assert _rows(database_path, "SELECT * FROM generation_task ORDER BY id") == tasks_before
    assert _rows(database_path, "SELECT * FROM agent_log ORDER BY id") == logs_before
    journal = json.loads(kwargs["journal_path"].read_text(encoding="utf-8"))
    assert journal["status"] == "rolled_back"
    assert "second course rejected" in journal["error"]


def test_success_commits_exactly_once_after_precommit_gate(tmp_path, monkeypatch):
    kwargs = _isolate_kwargs(tmp_path)
    events = []
    real_gate = isolate_module._historical_exit_gate
    real_commit = isolate_module._commit_transaction

    def observing_gate(*, audit, expected_unique_references):
        events.append("gate")
        return real_gate(
            audit=audit,
            expected_unique_references=expected_unique_references,
        )

    def observing_commit(connection):
        events.append("commit")
        return real_commit(connection)

    monkeypatch.setattr(isolate_module, "_historical_exit_gate", observing_gate)
    monkeypatch.setattr(isolate_module, "_commit_transaction", observing_commit)

    result = execute_isolate(**kwargs)

    assert result["status"] == "committed"
    assert events.count("commit") == 1
    assert events.index("gate") < events.index("commit")
    assert result["precommit_exit_gate"]["passed"] is True


def test_post_audit_failure_reports_committed_truthfully(tmp_path, monkeypatch):
    kwargs = _isolate_kwargs(tmp_path)
    real_audit_database = isolate_module.audit_database
    audit_calls = 0

    def fail_post_audit(**audit_kwargs):
        nonlocal audit_calls
        audit_calls += 1
        if audit_calls == 2:
            raise RuntimeError("post audit unavailable")
        return real_audit_database(**audit_kwargs)

    monkeypatch.setattr(isolate_module, "audit_database", fail_post_audit)

    result = execute_isolate(**kwargs)

    assert result["status"] == "committed_post_audit_failed"
    assert result["committed"] is True
    assert result["rolled_back"] is False
    assert result["error"] == "post audit unavailable"
    assert _rows(
        kwargs["database_path"],
        "SELECT COUNT(*) FROM agent_log WHERE agent_key = 'evidence_validation'",
    ) == [(2,)]
    assert json.loads(kwargs["journal_path"].read_text(encoding="utf-8")) == result


def test_post_exit_gate_exception_reports_committed_truthfully(tmp_path, monkeypatch):
    kwargs = _isolate_kwargs(tmp_path)
    real_gate = isolate_module._historical_exit_gate
    gate_calls = 0

    def fail_post_gate(*, audit, expected_unique_references):
        nonlocal gate_calls
        gate_calls += 1
        if gate_calls == 2:
            raise RuntimeError("post gate unavailable")
        return real_gate(
            audit=audit,
            expected_unique_references=expected_unique_references,
        )

    monkeypatch.setattr(isolate_module, "_historical_exit_gate", fail_post_gate)

    result = execute_isolate(**kwargs)

    assert result["status"] == "committed_post_audit_failed"
    assert result["committed"] is True
    assert result["rolled_back"] is False
    assert result["error"] == "post gate unavailable"
    assert _rows(
        kwargs["database_path"],
        "SELECT COUNT(*) FROM agent_log WHERE agent_key = 'evidence_validation'",
    ) == [(2,)]


def test_same_operation_is_idempotent_noop(tmp_path, monkeypatch):
    kwargs = _isolate_kwargs(tmp_path, operation_id="phase6-exact-retry")
    first = execute_isolate(**kwargs)
    backup_before = kwargs["backup_path"].read_bytes()
    backup_mtime_before = kwargs["backup_path"].stat().st_mtime_ns
    logs_before = _rows(kwargs["database_path"], "SELECT * FROM agent_log ORDER BY id")
    tasks_before = _rows(
        kwargs["database_path"],
        "SELECT * FROM generation_task ORDER BY id",
    )
    commit_calls = []

    def reject_commit(connection):
        commit_calls.append(connection)
        raise AssertionError("idempotent retry must not call commit seam")

    monkeypatch.setattr(isolate_module, "_commit_transaction", reject_commit)

    second = execute_isolate(**kwargs)

    assert first["status"] == "committed"
    assert second["status"] == "already_committed"
    assert second["committed"] is True
    assert second["rolled_back"] is False
    assert second["transaction"]["commit_performed"] is False
    assert commit_calls == []
    assert _rows(kwargs["database_path"], "SELECT * FROM agent_log ORDER BY id") == logs_before
    assert _rows(
        kwargs["database_path"],
        "SELECT * FROM generation_task ORDER BY id",
    ) == tasks_before
    assert kwargs["backup_path"].read_bytes() == backup_before
    assert kwargs["backup_path"].stat().st_mtime_ns == backup_mtime_before


def test_different_operation_is_not_treated_as_idempotent(tmp_path):
    kwargs = _isolate_kwargs(tmp_path, operation_id="phase6-original-operation")
    execute_isolate(**kwargs)
    backup_before = kwargs["backup_path"].read_bytes()
    retry = {**kwargs, "operation_id": "phase6-different-operation"}

    with pytest.raises(ValueError, match="existing isolate records"):
        execute_isolate(**retry)

    assert kwargs["backup_path"].read_bytes() == backup_before
    assert _rows(
        kwargs["database_path"],
        "SELECT COUNT(*) FROM agent_log WHERE agent_key = 'evidence_validation'",
    ) == [(2,)]


@pytest.mark.parametrize("damage", ["pointer", "log"])
def test_damaged_pointer_or_log_fails_closed(tmp_path, damage):
    kwargs = _isolate_kwargs(tmp_path, operation_id="phase6-damaged-record")
    execute_isolate(**kwargs)
    backup_before = kwargs["backup_path"].read_bytes()
    with sqlite3.connect(kwargs["database_path"]) as connection:
        if damage == "pointer":
            row = connection.execute(
                "SELECT generation_options FROM generation_task WHERE id = 200"
            ).fetchone()
            options = json.loads(row[0])
            options["_evidence_meta"]["validation_log_id"] = 999999
            connection.execute(
                "UPDATE generation_task SET generation_options = ? WHERE id = 200",
                (json.dumps(options),),
            )
        else:
            row = connection.execute(
                """
                SELECT al.id, al.output_data
                FROM agent_log AS al
                WHERE al.task_id = 200 AND al.agent_key = 'evidence_validation'
                """
            ).fetchone()
            output = json.loads(row[1])
            output["operation_id"] = "phase6-corrupt-operation"
            connection.execute(
                "UPDATE agent_log SET output_data = ? WHERE id = ?",
                (json.dumps(output), row[0]),
            )

    with pytest.raises(ValueError, match="incomplete or inconsistent"):
        execute_isolate(**kwargs)

    assert kwargs["backup_path"].read_bytes() == backup_before
    assert _rows(
        kwargs["database_path"],
        "SELECT COUNT(*) FROM agent_log WHERE agent_key = 'evidence_validation'",
    ) == [(2,)]


def test_same_operation_with_different_course_set_fails_closed(tmp_path):
    kwargs = _isolate_kwargs(tmp_path, operation_id="phase6-course-set")
    database_path = kwargs["database_path"]
    single_course_audit = audit_database(
        database_path=database_path,
        course_ids=[10],
        knowledge_root=kwargs["knowledge_root"],
    )
    execute_isolate(**kwargs)
    retry = {
        **kwargs,
        "course_ids": [10],
        "expected_unique_references": 1,
        "expected_candidate_set_sha256": single_course_audit["candidate_set_sha256"],
    }

    with pytest.raises(ValueError, match="course set"):
        execute_isolate(**retry)


def test_idempotent_retry_rejects_live_candidate_hash_mismatch(tmp_path):
    kwargs = _isolate_kwargs(tmp_path, operation_id="phase6-candidate-mismatch")
    execute_isolate(**kwargs)
    retry = {**kwargs, "expected_candidate_set_sha256": "0" * 64}

    with pytest.raises(ValueError, match="live candidate set hash mismatch"):
        execute_isolate(**retry)


def test_idempotent_decision_holds_write_lock_until_already_committed_result(
    tmp_path,
    monkeypatch,
):
    kwargs = _isolate_kwargs(tmp_path, operation_id="phase6-linearizable-retry")
    execute_isolate(**kwargs)
    real_inspection = isolate_module._inspect_idempotent_operation
    concurrent_outcomes = []

    def inspect_with_concurrent_pointer_write(**inspection_kwargs):
        inspection = real_inspection(**inspection_kwargs)
        if inspection is None:
            return None

        def corrupt_pointer():
            try:
                with sqlite3.connect(kwargs["database_path"], timeout=0) as connection:
                    connection.execute("BEGIN IMMEDIATE")
                    row = connection.execute(
                        "SELECT generation_options FROM generation_task WHERE id = 200"
                    ).fetchone()
                    options = json.loads(row[0])
                    options["_evidence_meta"]["validation_log_id"] = 999999
                    connection.execute(
                        "UPDATE generation_task SET generation_options = ? WHERE id = 200",
                        (json.dumps(options),),
                    )
                    connection.commit()
                concurrent_outcomes.append("mutated")
            except sqlite3.OperationalError as exc:
                assert "locked" in str(exc).lower()
                concurrent_outcomes.append("blocked")

        writer = threading.Thread(target=corrupt_pointer)
        writer.start()
        writer.join()
        return inspection

    monkeypatch.setattr(
        isolate_module,
        "_inspect_idempotent_operation",
        inspect_with_concurrent_pointer_write,
    )

    result = execute_isolate(**kwargs)

    assert result["status"] == "already_committed"
    assert concurrent_outcomes == ["blocked"]
    with sqlite3.connect(kwargs["database_path"]) as connection:
        options = json.loads(
            connection.execute(
                "SELECT generation_options FROM generation_task WHERE id = 200"
            ).fetchone()[0]
        )
    assert options["_evidence_meta"]["validation_log_id"] != 999999


def test_commit_then_raise_reports_committed_truthfully(tmp_path, monkeypatch):
    kwargs = _isolate_kwargs(tmp_path, operation_id="phase6-commit-then-raise")
    real_commit = isolate_module._commit_transaction

    def commit_then_raise(connection):
        real_commit(connection)
        raise RuntimeError("commit acknowledgement lost")

    monkeypatch.setattr(isolate_module, "_commit_transaction", commit_then_raise)

    result = execute_isolate(**kwargs)

    assert result["status"] == "committed_post_audit_failed"
    assert result["committed"] is True
    assert result["rolled_back"] is False
    assert result["error"] == "commit acknowledgement lost"
    assert _rows(
        kwargs["database_path"],
        "SELECT COUNT(*) FROM agent_log WHERE agent_key = 'evidence_validation'",
    ) == [(2,)]
    assert json.loads(kwargs["journal_path"].read_text(encoding="utf-8")) == result


def test_post_exit_gate_false_reports_committed_observation_failure(
    tmp_path,
    monkeypatch,
):
    kwargs = _isolate_kwargs(tmp_path, operation_id="phase6-post-gate-false")
    real_gate = isolate_module._historical_exit_gate
    gate_calls = 0

    def fail_post_gate(*, audit, expected_unique_references):
        nonlocal gate_calls
        gate_calls += 1
        if gate_calls == 2:
            return {
                "passed": False,
                "summary": audit["summary"],
                "rule": "forced post-commit observation failure",
            }
        return real_gate(
            audit=audit,
            expected_unique_references=expected_unique_references,
        )

    monkeypatch.setattr(isolate_module, "_historical_exit_gate", fail_post_gate)

    result = execute_isolate(**kwargs)

    assert result["status"] == "committed_post_audit_failed"
    assert result["committed"] is True
    assert result["rolled_back"] is False
    assert result["exit_gate"]["passed"] is False
    assert result["error"] == "post-commit audit exit gate failed"
    assert _rows(
        kwargs["database_path"],
        "SELECT COUNT(*) FROM agent_log WHERE agent_key = 'evidence_validation'",
    ) == [(2,)]


@pytest.mark.parametrize("failure_point", ["audit", "gate"])
def test_precommit_operational_exception_rolls_back_and_journals_truthfully(
    tmp_path,
    monkeypatch,
    failure_point,
):
    kwargs = _isolate_kwargs(tmp_path, operation_id=f"phase6-precommit-{failure_point}")
    database_path = kwargs["database_path"]
    tasks_before = _rows(database_path, "SELECT * FROM generation_task ORDER BY id")
    logs_before = _rows(database_path, "SELECT * FROM agent_log ORDER BY id")
    if failure_point == "audit":
        real_audit = isolate_module.audit_connection
        audit_calls = 0

        def fail_precommit_audit(**audit_kwargs):
            nonlocal audit_calls
            audit_calls += 1
            if audit_calls == 2:
                raise RuntimeError("precommit audit unavailable")
            return real_audit(**audit_kwargs)

        monkeypatch.setattr(isolate_module, "audit_connection", fail_precommit_audit)
        expected_error = "precommit audit unavailable"
    else:
        def fail_precommit_gate(**kwargs):
            raise RuntimeError("precommit gate unavailable")

        monkeypatch.setattr(
            isolate_module,
            "_historical_exit_gate",
            fail_precommit_gate,
        )
        expected_error = "precommit gate unavailable"

    with pytest.raises(RuntimeError, match=expected_error):
        execute_isolate(**kwargs)

    assert _rows(database_path, "SELECT * FROM generation_task ORDER BY id") == tasks_before
    assert _rows(database_path, "SELECT * FROM agent_log ORDER BY id") == logs_before
    journal = json.loads(kwargs["journal_path"].read_text(encoding="utf-8"))
    assert journal["status"] == "rolled_back"
    assert journal["error"] == expected_error


def test_commit_exception_with_active_transaction_rolls_back(tmp_path, monkeypatch):
    kwargs = _isolate_kwargs(tmp_path, operation_id="phase6-commit-before-write")
    tasks_before = _rows(
        kwargs["database_path"],
        "SELECT * FROM generation_task ORDER BY id",
    )
    logs_before = _rows(kwargs["database_path"], "SELECT * FROM agent_log ORDER BY id")

    def fail_before_commit(connection):
        assert connection.in_transaction is True
        raise RuntimeError("commit rejected before persistence")

    monkeypatch.setattr(isolate_module, "_commit_transaction", fail_before_commit)

    with pytest.raises(RuntimeError, match="commit rejected before persistence"):
        execute_isolate(**kwargs)

    assert _rows(
        kwargs["database_path"],
        "SELECT * FROM generation_task ORDER BY id",
    ) == tasks_before
    assert _rows(kwargs["database_path"], "SELECT * FROM agent_log ORDER BY id") == logs_before
    journal = json.loads(kwargs["journal_path"].read_text(encoding="utf-8"))
    assert journal["status"] == "rolled_back"
    assert journal["error"] == "commit rejected before persistence"


@pytest.mark.parametrize("backup_sha256", [None, "not-a-sha256"])
def test_idempotent_retry_rejects_missing_or_invalid_backup_sha256(
    tmp_path,
    backup_sha256,
):
    kwargs = _isolate_kwargs(tmp_path, operation_id="phase6-backup-sha-integrity")
    execute_isolate(**kwargs)
    with sqlite3.connect(kwargs["database_path"]) as connection:
        row = connection.execute(
            """
            SELECT id, input_data
            FROM agent_log
            WHERE task_id = 200 AND agent_key = 'evidence_validation'
            """
        ).fetchone()
        input_data = json.loads(row[1])
        if backup_sha256 is None:
            input_data.pop("backup_sha256")
        else:
            input_data["backup_sha256"] = backup_sha256
        connection.execute(
            "UPDATE agent_log SET input_data = ? WHERE id = ?",
            (json.dumps(input_data), row[0]),
        )

    with pytest.raises(ValueError, match="incomplete or inconsistent"):
        execute_isolate(**kwargs)


@pytest.mark.parametrize(
    "damage",
    ["duplicate_log", "malformed_input", "missing_pointer"],
)
def test_duplicate_or_partial_idempotency_record_fails_closed(tmp_path, damage):
    kwargs = _isolate_kwargs(tmp_path, operation_id="phase6-partial-record")
    execute_isolate(**kwargs)
    with sqlite3.connect(kwargs["database_path"]) as connection:
        if damage == "duplicate_log":
            connection.execute(
                """
                INSERT INTO agent_log (
                    task_id, agent_key, agent_name, status, input_data, output_data,
                    summary, error_message, started_at, ended_at, created_at
                )
                SELECT
                    task_id, agent_key, agent_name, status, input_data, output_data,
                    summary, error_message, started_at, ended_at, created_at
                FROM agent_log
                WHERE task_id = 200 AND agent_key = 'evidence_validation'
                """
            )
        elif damage == "malformed_input":
            connection.execute(
                """
                UPDATE agent_log
                SET input_data = '{'
                WHERE task_id = 200 AND agent_key = 'evidence_validation'
                """
            )
        else:
            row = connection.execute(
                "SELECT generation_options FROM generation_task WHERE id = 200"
            ).fetchone()
            options = json.loads(row[0])
            options.pop("_evidence_meta")
            connection.execute(
                "UPDATE generation_task SET generation_options = ? WHERE id = 200",
                (json.dumps(options),),
            )

    with pytest.raises(ValueError, match="incomplete or inconsistent|course set"):
        execute_isolate(**kwargs)


def test_extra_same_operation_course_and_task_fails_closed(tmp_path):
    operation_id = "phase6-extra-operation-course"
    kwargs = _isolate_kwargs(tmp_path, operation_id=operation_id)
    execute_isolate(**kwargs)
    with sqlite3.connect(kwargs["database_path"]) as connection:
        source_log = connection.execute(
            """
            SELECT input_data, output_data
            FROM agent_log
            WHERE task_id = 100 AND agent_key = 'evidence_validation'
            """
        ).fetchone()
        input_data = json.loads(source_log[0])
        output_data = json.loads(source_log[1])
        input_data.update({"task_id": 300, "course_id": 30})
        output_data.update({"task_id": 300, "course_id": 30})
        connection.execute("INSERT INTO course (id, title) VALUES (30, 'Course 30')")
        connection.execute(
            """
            INSERT INTO generation_task (id, result_course_id, generation_options)
            VALUES (300, 30, '{}')
            """
        )
        cursor = connection.execute(
            """
            INSERT INTO agent_log (
                task_id, agent_key, agent_name, status, input_data, output_data
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                300,
                "evidence_validation",
                "EvidenceValidator",
                "success",
                json.dumps(input_data),
                json.dumps(output_data),
            ),
        )
        pointer = {
            "contract_version": "phase6.isolate.v1",
            "operation_id": operation_id,
            "status": "isolated",
            "validation_log_id": cursor.lastrowid,
        }
        connection.execute(
            "UPDATE generation_task SET generation_options = ? WHERE id = 300",
            (json.dumps({"_evidence_meta": pointer}),),
        )

    with pytest.raises(ValueError, match="course set"):
        execute_isolate(**kwargs)


def test_idempotent_retry_rejects_valid_but_different_course_backup_sha(tmp_path):
    kwargs = _isolate_kwargs(tmp_path, operation_id="phase6-valid-wrong-backup-sha")
    execute_isolate(**kwargs)
    with sqlite3.connect(kwargs["database_path"]) as connection:
        row = connection.execute(
            """
            SELECT id, input_data
            FROM agent_log
            WHERE task_id = 200 AND agent_key = 'evidence_validation'
            """
        ).fetchone()
        input_data = json.loads(row[1])
        input_data["backup_sha256"] = "0" * 64
        connection.execute(
            "UPDATE agent_log SET input_data = ? WHERE id = ?",
            (json.dumps(input_data), row[0]),
        )

    with pytest.raises(ValueError, match="incomplete or inconsistent"):
        execute_isolate(**kwargs)


def test_idempotent_retry_rejects_batch_sha_not_matching_existing_backup(tmp_path):
    kwargs = _isolate_kwargs(tmp_path, operation_id="phase6-wrong-backup-provenance")
    execute_isolate(**kwargs)
    with sqlite3.connect(kwargs["database_path"]) as connection:
        rows = connection.execute(
            """
            SELECT id, input_data
            FROM agent_log
            WHERE agent_key = 'evidence_validation'
            ORDER BY id
            """
        ).fetchall()
        for log_id, input_text in rows:
            input_data = json.loads(input_text)
            input_data["backup_sha256"] = "0" * 64
            connection.execute(
                "UPDATE agent_log SET input_data = ? WHERE id = ?",
                (json.dumps(input_data), log_id),
            )

    with pytest.raises(ValueError, match="incomplete or inconsistent"):
        execute_isolate(**kwargs)


def test_missing_source_database_raises_without_creating_file(tmp_path):
    database_path = tmp_path / "missing.db"
    backup_path = tmp_path / "backup.db"
    journal_path = tmp_path / "journal.json"

    with pytest.raises(FileNotFoundError, match="Database does not exist"):
        execute_isolate(
            database_path=database_path,
            course_ids=[10],
            knowledge_root=tmp_path / "missing-knowledge",
            expected_unique_references=1,
            expected_candidate_set_sha256="0" * 64,
            backup_path=backup_path,
            journal_path=journal_path,
            operation_id="phase6-missing-source",
        )

    assert not database_path.exists()
    assert not backup_path.exists()
    assert not journal_path.exists()


def test_postcommit_source_hash_failure_reports_committed_truthfully(
    tmp_path,
    monkeypatch,
):
    kwargs = _isolate_kwargs(tmp_path, operation_id="phase6-postcommit-hash-failure")
    database_path = kwargs["database_path"].resolve()
    real_file_sha256 = isolate_module._file_sha256
    database_hash_calls = 0

    def fail_first_postcommit_database_hash(path):
        nonlocal database_hash_calls
        if path.resolve() == database_path:
            database_hash_calls += 1
            if database_hash_calls == 2:
                raise OSError("postcommit database hash unavailable")
        return real_file_sha256(path)

    monkeypatch.setattr(
        isolate_module,
        "_file_sha256",
        fail_first_postcommit_database_hash,
    )

    result = execute_isolate(**kwargs)

    assert result["status"] == "committed_post_audit_failed"
    assert result["committed"] is True
    assert result["rolled_back"] is False
    assert result["error"] == "postcommit database hash unavailable"
    assert _rows(
        kwargs["database_path"],
        "SELECT COUNT(*) FROM agent_log WHERE agent_key = 'evidence_validation'",
    ) == [(2,)]
    assert json.loads(kwargs["journal_path"].read_text(encoding="utf-8")) == result


def test_empty_commit_exception_message_reports_committed_truthfully(
    tmp_path,
    monkeypatch,
):
    kwargs = _isolate_kwargs(tmp_path, operation_id="phase6-empty-commit-error")
    real_commit = isolate_module._commit_transaction

    def commit_then_raise_empty(connection):
        real_commit(connection)
        raise RuntimeError()

    monkeypatch.setattr(
        isolate_module,
        "_commit_transaction",
        commit_then_raise_empty,
    )

    result = execute_isolate(**kwargs)

    assert result["status"] == "committed_post_audit_failed"
    assert result["committed"] is True
    assert result["rolled_back"] is False
    assert result["error"] == "RuntimeError"
    assert _rows(
        kwargs["database_path"],
        "SELECT COUNT(*) FROM agent_log WHERE agent_key = 'evidence_validation'",
    ) == [(2,)]


def test_postcommit_journal_failure_returns_committed_truth(tmp_path, monkeypatch):
    kwargs = _isolate_kwargs(tmp_path, operation_id="phase6-journal-write-failure")

    def fail_journal_write(path, value):
        raise OSError("journal write unavailable")

    monkeypatch.setattr(isolate_module, "_write_json_atomic", fail_journal_write)

    result = execute_isolate(**kwargs)

    assert result["status"] == "committed_post_audit_failed"
    assert result["committed"] is True
    assert result["rolled_back"] is False
    assert result["error"] == "journal write unavailable"
    assert not kwargs["journal_path"].exists()
    assert _rows(
        kwargs["database_path"],
        "SELECT COUNT(*) FROM agent_log WHERE agent_key = 'evidence_validation'",
    ) == [(2,)]


def test_extra_validation_log_inserted_by_trigger_rolls_back_whole_batch(tmp_path):
    kwargs = _isolate_kwargs(tmp_path, operation_id="phase6-trigger-extra-log")
    database_path = kwargs["database_path"]
    tasks_before = _rows(database_path, "SELECT * FROM generation_task ORDER BY id")
    logs_before = _rows(database_path, "SELECT * FROM agent_log ORDER BY id")
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            """
            CREATE TRIGGER duplicate_validation_log
            AFTER INSERT ON agent_log
            WHEN NEW.agent_key = 'evidence_validation' AND NEW.task_id = 200
            BEGIN
                INSERT INTO agent_log (
                    task_id, agent_key, agent_name, status, input_data, output_data,
                    summary, error_message, started_at, ended_at
                ) VALUES (
                    NEW.task_id, NEW.agent_key, NEW.agent_name, NEW.status,
                    NEW.input_data, NEW.output_data, NEW.summary, NEW.error_message,
                    NEW.started_at, NEW.ended_at
                );
            END;
            """
        )

    with pytest.raises(RuntimeError, match="exact validation log set mismatch"):
        execute_isolate(**kwargs)

    assert _rows(database_path, "SELECT * FROM generation_task ORDER BY id") == tasks_before
    assert _rows(database_path, "SELECT * FROM agent_log ORDER BY id") == logs_before
    journal = json.loads(kwargs["journal_path"].read_text(encoding="utf-8"))
    assert journal["status"] == "rolled_back"
    assert journal["error"] == "exact validation log set mismatch"


def test_backup_source_closes_when_destination_open_fails(tmp_path, monkeypatch):
    database_path = tmp_path / "source.db"
    backup_path = tmp_path / "backup.db"
    _create_database(database_path)
    real_open_connection = isolate_module._open_connection
    real_sqlite_connect = sqlite3.connect
    source_spies = []

    class SourceSpy:
        def __init__(self, connection):
            self._connection = connection
            self.closed = False

        def close(self):
            self.closed = True
            self._connection.close()

        def __getattr__(self, name):
            return getattr(self._connection, name)

    def open_source_spy(path, *, read_only):
        spy = SourceSpy(real_open_connection(path, read_only=read_only))
        source_spies.append(spy)
        return spy

    def fail_destination_open(database, *args, **kwargs):
        if str(database) == str(backup_path.resolve()):
            raise sqlite3.OperationalError("destination open rejected")
        return real_sqlite_connect(database, *args, **kwargs)

    monkeypatch.setattr(isolate_module, "_open_connection", open_source_spy)
    monkeypatch.setattr(isolate_module.sqlite3, "connect", fail_destination_open)

    with pytest.raises(sqlite3.OperationalError, match="destination open rejected"):
        isolate_module.create_consistent_backup(
            database_path=database_path,
            backup_path=backup_path,
        )

    assert len(source_spies) == 1
    assert source_spies[0].closed is True
    assert not backup_path.exists()


@pytest.mark.parametrize(
    "conflict",
    ["database_backup", "database_journal", "backup_journal"],
)
def test_execute_isolate_rejects_conflicting_resolved_paths_before_side_effects(
    tmp_path,
    conflict,
):
    kwargs = _isolate_kwargs(tmp_path, operation_id=f"phase6-path-{conflict}")
    database_path = kwargs["database_path"]
    source_before = database_path.read_bytes()
    if conflict == "database_backup":
        kwargs["backup_path"] = database_path
    elif conflict == "database_journal":
        kwargs["journal_path"] = database_path
    else:
        shared_path = tmp_path / "backup-and-journal.db"
        kwargs["backup_path"] = shared_path
        kwargs["journal_path"] = shared_path

    with pytest.raises(ValueError, match="database, backup, and journal paths must differ"):
        execute_isolate(**kwargs)

    assert database_path.read_bytes() == source_before
    assert _rows(
        database_path,
        "SELECT COUNT(*) FROM agent_log WHERE agent_key = 'evidence_validation'",
    ) == [(0,)]
    if conflict == "backup_journal":
        assert not kwargs["backup_path"].exists()


@pytest.mark.parametrize("observation", ["database_hash", "backup"])
def test_exact_retry_observation_failure_preserves_committed_truth(
    tmp_path,
    monkeypatch,
    observation,
):
    kwargs = _isolate_kwargs(tmp_path, operation_id=f"phase6-retry-{observation}")
    execute_isolate(**kwargs)
    logs_before = _rows(kwargs["database_path"], "SELECT * FROM agent_log ORDER BY id")
    if observation == "database_hash":
        real_file_sha256 = isolate_module._file_sha256
        database_path = kwargs["database_path"].resolve()

        def fail_database_hash(path):
            if path.resolve() == database_path:
                raise OSError("retry database hash unavailable")
            return real_file_sha256(path)

        monkeypatch.setattr(isolate_module, "_file_sha256", fail_database_hash)
        expected_error = "retry database hash unavailable"
    else:
        def fail_backup_observation(path):
            raise OSError("retry backup observation unavailable")

        monkeypatch.setattr(
            isolate_module,
            "_observe_existing_backup",
            fail_backup_observation,
        )
        expected_error = "retry backup observation unavailable"

    result = execute_isolate(**kwargs)

    assert result["status"] == "committed_post_audit_failed"
    assert result["committed"] is True
    assert result["rolled_back"] is False
    assert result["error"] == expected_error
    assert result["idempotency"]["matched"] is True
    assert result["transaction"]["commit_performed"] is False
    assert _rows(kwargs["database_path"], "SELECT * FROM agent_log ORDER BY id") == logs_before
    assert json.loads(kwargs["journal_path"].read_text(encoding="utf-8")) == result


def test_exact_retry_observation_and_journal_failure_return_committed_truth(
    tmp_path,
    monkeypatch,
):
    kwargs = _isolate_kwargs(tmp_path, operation_id="phase6-retry-double-observation")
    execute_isolate(**kwargs)

    def fail_backup_observation(path):
        raise OSError("retry backup observation unavailable")

    def fail_journal(path, value):
        raise OSError("retry journal unavailable")

    monkeypatch.setattr(
        isolate_module,
        "_observe_existing_backup",
        fail_backup_observation,
    )
    monkeypatch.setattr(isolate_module, "_write_json_atomic", fail_journal)

    result = execute_isolate(**kwargs)

    assert result["status"] == "committed_post_audit_failed"
    assert result["committed"] is True
    assert result["rolled_back"] is False
    assert result["error"] == "retry backup observation unavailable"
    assert result["journal_error"] == "retry journal unavailable"
    assert result["idempotency"]["matched"] is True
    assert result["transaction"]["commit_performed"] is False


def test_precommit_gate_false_journal_failure_returns_rolled_back_truth(
    tmp_path,
    monkeypatch,
):
    kwargs = _isolate_kwargs(tmp_path, operation_id="phase6-gate-false-journal")
    database_path = kwargs["database_path"]
    tasks_before = _rows(database_path, "SELECT * FROM generation_task ORDER BY id")
    logs_before = _rows(database_path, "SELECT * FROM agent_log ORDER BY id")

    def failing_gate(*, audit, expected_unique_references):
        return {
            "passed": False,
            "summary": audit["summary"],
            "rule": "forced rollback",
        }

    def fail_journal(path, value):
        raise OSError("rollback journal unavailable")

    monkeypatch.setattr(isolate_module, "_historical_exit_gate", failing_gate)
    monkeypatch.setattr(isolate_module, "_write_json_atomic", fail_journal)

    result = execute_isolate(**kwargs)

    assert result["status"] == "precommit_exit_gate_failed"
    assert result["committed"] is False
    assert result["rolled_back"] is True
    assert result["journal_error"] == "rollback journal unavailable"
    assert _rows(database_path, "SELECT * FROM generation_task ORDER BY id") == tasks_before
    assert _rows(database_path, "SELECT * FROM agent_log ORDER BY id") == logs_before


@pytest.mark.parametrize("secondary_failure", ["journal", "source_hash"])
def test_transaction_failure_secondary_error_does_not_mask_original(
    tmp_path,
    monkeypatch,
    secondary_failure,
):
    kwargs = _isolate_kwargs(
        tmp_path,
        operation_id=f"phase6-transaction-secondary-{secondary_failure}",
    )
    database_path = kwargs["database_path"]
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            """
            CREATE TRIGGER reject_pointer_for_secondary_failure
            BEFORE UPDATE OF generation_options ON generation_task
            BEGIN
                SELECT RAISE(ABORT, 'original pointer failure');
            END;
            """
        )
    if secondary_failure == "journal":
        def fail_journal(path, value):
            raise OSError("secondary journal failure")

        monkeypatch.setattr(isolate_module, "_write_json_atomic", fail_journal)
        expected_note = "secondary journal failure"
    else:
        real_file_sha256 = isolate_module._file_sha256
        database_hash_calls = 0

        def fail_rollback_hash(path):
            nonlocal database_hash_calls
            if path.resolve() == database_path.resolve():
                database_hash_calls += 1
                if database_hash_calls == 2:
                    raise OSError("secondary source hash failure")
            return real_file_sha256(path)

        monkeypatch.setattr(isolate_module, "_file_sha256", fail_rollback_hash)
        expected_note = "secondary source hash failure"

    with pytest.raises(sqlite3.DatabaseError, match="original pointer failure") as exc_info:
        execute_isolate(**kwargs)

    assert any(
        expected_note in note
        for note in getattr(exc_info.value, "__notes__", [])
    )
    assert _rows(
        database_path,
        "SELECT COUNT(*) FROM agent_log WHERE agent_key = 'evidence_validation'",
    ) == [(0,)]


def test_precommit_gate_false_source_hash_failure_preserves_rolled_back_truth(
    tmp_path,
    monkeypatch,
):
    kwargs = _isolate_kwargs(tmp_path, operation_id="phase6-gate-false-hash")
    database_path = kwargs["database_path"].resolve()
    real_file_sha256 = isolate_module._file_sha256
    database_hash_calls = 0

    def failing_gate(*, audit, expected_unique_references):
        return {
            "passed": False,
            "summary": audit["summary"],
            "rule": "forced rollback",
        }

    def fail_post_rollback_hash(path):
        nonlocal database_hash_calls
        if path.resolve() == database_path:
            database_hash_calls += 1
            if database_hash_calls == 2:
                raise OSError("rollback source hash unavailable")
        return real_file_sha256(path)

    monkeypatch.setattr(isolate_module, "_historical_exit_gate", failing_gate)
    monkeypatch.setattr(isolate_module, "_file_sha256", fail_post_rollback_hash)

    result = execute_isolate(**kwargs)

    assert result["status"] == "precommit_exit_gate_failed"
    assert result["committed"] is False
    assert result["rolled_back"] is True
    assert result["observation_error"] == "rollback source hash unavailable"
    assert json.loads(kwargs["journal_path"].read_text(encoding="utf-8")) == result
    assert _rows(
        database_path,
        "SELECT COUNT(*) FROM agent_log WHERE agent_key = 'evidence_validation'",
    ) == [(0,)]


def test_precommit_gate_false_source_hash_and_journal_failure_return_truth(
    tmp_path,
    monkeypatch,
):
    kwargs = _isolate_kwargs(tmp_path, operation_id="phase6-gate-false-double-failure")
    database_path = kwargs["database_path"].resolve()
    real_file_sha256 = isolate_module._file_sha256
    database_hash_calls = 0

    def failing_gate(*, audit, expected_unique_references):
        return {
            "passed": False,
            "summary": audit["summary"],
            "rule": "forced rollback",
        }

    def fail_post_rollback_hash(path):
        nonlocal database_hash_calls
        if path.resolve() == database_path:
            database_hash_calls += 1
            if database_hash_calls == 2:
                raise OSError("rollback source hash unavailable")
        return real_file_sha256(path)

    def fail_journal(path, value):
        raise OSError("rollback journal unavailable")

    monkeypatch.setattr(isolate_module, "_historical_exit_gate", failing_gate)
    monkeypatch.setattr(isolate_module, "_file_sha256", fail_post_rollback_hash)
    monkeypatch.setattr(isolate_module, "_write_json_atomic", fail_journal)

    result = execute_isolate(**kwargs)

    assert result["status"] == "precommit_exit_gate_failed"
    assert result["committed"] is False
    assert result["rolled_back"] is True
    assert result["observation_error"] == "rollback source hash unavailable"
    assert result["journal_error"] == "rollback journal unavailable"
    assert not kwargs["journal_path"].exists()
    assert _rows(
        database_path,
        "SELECT COUNT(*) FROM agent_log WHERE agent_key = 'evidence_validation'",
    ) == [(0,)]


@pytest.mark.parametrize(
    "corruption",
    [
        "input_task_id_string",
        "input_course_id_string",
        "output_task_id_string",
        "output_course_id_string",
        "reference_occurrence_count_string",
        "reference_occurrence_count_float",
        "reference_slide_id_string",
        "reference_slide_id_float",
        "reference_reason_integer",
        "pointer_validation_log_id_float",
    ],
)
def test_idempotent_retry_rejects_semantically_equal_wrong_json_types(
    tmp_path,
    corruption,
):
    kwargs = _isolate_kwargs(
        tmp_path,
        operation_id=f"phase6-strict-json-types-{corruption}",
    )
    execute_isolate(**kwargs)

    with sqlite3.connect(kwargs["database_path"]) as connection:
        row = connection.execute(
            """
            SELECT id, input_data, output_data
            FROM agent_log
            WHERE task_id = 200 AND agent_key = 'evidence_validation'
            """
        ).fetchone()
        input_data = json.loads(row[1])
        output_data = json.loads(row[2])
        reference = output_data["isolated_references"][0]

        if corruption == "input_task_id_string":
            input_data["task_id"] = "200"
        elif corruption == "input_course_id_string":
            input_data["course_id"] = "20"
        elif corruption == "output_task_id_string":
            output_data["task_id"] = "200"
        elif corruption == "output_course_id_string":
            output_data["course_id"] = "20"
        elif corruption == "reference_occurrence_count_string":
            reference["occurrence_count"] = "2"
        elif corruption == "reference_occurrence_count_float":
            reference["occurrence_count"] = 2.0
        elif corruption == "reference_slide_id_string":
            reference["slide_ids"][0] = "2"
        elif corruption == "reference_slide_id_float":
            reference["slide_ids"][0] = 2.0
        elif corruption == "reference_reason_integer":
            reference["reason"] = 1
        else:
            options_row = connection.execute(
                "SELECT generation_options FROM generation_task WHERE id = 200"
            ).fetchone()
            options = json.loads(options_row[0])
            options["_evidence_meta"]["validation_log_id"] = float(row[0])
            connection.execute(
                "UPDATE generation_task SET generation_options = ? WHERE id = 200",
                (json.dumps(options),),
            )

        if not corruption.startswith("pointer_"):
            connection.execute(
                "UPDATE agent_log SET input_data = ?, output_data = ? WHERE id = ?",
                (json.dumps(input_data), json.dumps(output_data), row[0]),
            )

    with pytest.raises(ValueError, match="incomplete or inconsistent"):
        execute_isolate(**kwargs)


def test_external_task_validation_log_inserted_by_trigger_rolls_back_batch(tmp_path):
    kwargs = _isolate_kwargs(tmp_path, operation_id="phase6-trigger-external-log")
    database_path = kwargs["database_path"]
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            """
            INSERT INTO generation_task (id, result_course_id, generation_options)
            VALUES (300, NULL, '{}')
            """
        )
        connection.execute(
            """
            CREATE TRIGGER insert_external_validation_log
            AFTER INSERT ON agent_log
            WHEN NEW.agent_key = 'evidence_validation' AND NEW.task_id = 200
            BEGIN
                INSERT INTO agent_log (
                    task_id, agent_key, agent_name, status, input_data, output_data,
                    summary, error_message, started_at, ended_at
                ) VALUES (
                    300, NEW.agent_key, NEW.agent_name, NEW.status,
                    NEW.input_data, NEW.output_data, NEW.summary, NEW.error_message,
                    NEW.started_at, NEW.ended_at
                );
            END;
            """
        )
    tasks_before = _rows(database_path, "SELECT * FROM generation_task ORDER BY id")
    logs_before = _rows(database_path, "SELECT * FROM agent_log ORDER BY id")

    with pytest.raises(RuntimeError, match="exact validation log set mismatch"):
        execute_isolate(**kwargs)

    assert _rows(database_path, "SELECT * FROM generation_task ORDER BY id") == tasks_before
    assert _rows(database_path, "SELECT * FROM agent_log ORDER BY id") == logs_before
    journal = json.loads(kwargs["journal_path"].read_text(encoding="utf-8"))
    assert journal["status"] == "rolled_back"
    assert journal["error"] == "exact validation log set mismatch"


def test_preexisting_unrelated_validation_log_is_preserved_and_allows_commit(tmp_path):
    kwargs = _isolate_kwargs(tmp_path, operation_id="phase6-unrelated-existing-log")
    database_path = kwargs["database_path"]
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            """
            INSERT INTO generation_task (id, result_course_id, generation_options)
            VALUES (300, NULL, '{}')
            """
        )
        cursor = connection.execute(
            """
            INSERT INTO agent_log (
                task_id, agent_key, agent_name, status, input_data, output_data, summary
            ) VALUES (300, 'evidence_validation', 'ExternalValidator', 'success',
                      '{}', '{}', 'preexisting unrelated validation')
            """
        )
        preexisting_log_id = int(cursor.lastrowid)
    preexisting_before = _rows(
        database_path,
        f"SELECT * FROM agent_log WHERE id = {preexisting_log_id}",
    )

    result = execute_isolate(**kwargs)

    assert result["status"] == "committed"
    assert result["committed"] is True
    assert result["rolled_back"] is False
    assert _rows(
        database_path,
        f"SELECT * FROM agent_log WHERE id = {preexisting_log_id}",
    ) == preexisting_before
    assert _rows(
        database_path,
        "SELECT COUNT(*) FROM agent_log WHERE agent_key = 'evidence_validation'",
    ) == [(3,)]


def test_trigger_mutating_preexisting_validation_row_rolls_back_batch(tmp_path):
    kwargs = _isolate_kwargs(tmp_path, operation_id="phase6-trigger-mutates-history")
    database_path = kwargs["database_path"]
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            """
            INSERT INTO generation_task (id, result_course_id, generation_options)
            VALUES (300, NULL, '{}')
            """
        )
        cursor = connection.execute(
            """
            INSERT INTO agent_log (
                task_id, agent_key, agent_name, status, input_data, output_data, summary
            ) VALUES (300, 'evidence_validation', 'ExternalValidator', 'success',
                      '{}', '{}', 'immutable historical validation')
            """
        )
        historical_log_id = int(cursor.lastrowid)
        connection.execute(
            f"""
            CREATE TRIGGER mutate_historical_validation_log
            AFTER INSERT ON agent_log
            WHEN NEW.agent_key = 'evidence_validation' AND NEW.task_id = 200
            BEGIN
                UPDATE agent_log
                SET summary = 'tampered historical validation'
                WHERE id = {historical_log_id};
            END;
            """
        )
    tasks_before = _rows(database_path, "SELECT * FROM generation_task ORDER BY id")
    logs_before = _rows(database_path, "SELECT * FROM agent_log ORDER BY id")

    with pytest.raises(RuntimeError, match="preexisting validation log row changed"):
        execute_isolate(**kwargs)

    assert _rows(database_path, "SELECT * FROM generation_task ORDER BY id") == tasks_before
    assert _rows(database_path, "SELECT * FROM agent_log ORDER BY id") == logs_before
    journal = json.loads(kwargs["journal_path"].read_text(encoding="utf-8"))
    assert journal["status"] == "rolled_back"
    assert journal["error"] == "preexisting validation log row changed"


@pytest.mark.parametrize(
    "corruption",
    [
        "pointer_validation_log_id_real",
        "pointer_occurred_at",
        "pointer_output_sha256",
        "log_task_ids_string",
        "log_input_contract",
        "log_backup_sha",
        "log_input_occurred_at",
        "log_input_output_sha256",
        "log_output_reason",
        "log_summary",
        "log_ended_at",
    ],
)
def test_trigger_corrupting_canonical_new_records_rolls_back_batch(
    tmp_path,
    corruption,
):
    kwargs = _isolate_kwargs(
        tmp_path,
        operation_id=f"phase6-trigger-canonical-{corruption}",
    )
    database_path = kwargs["database_path"]
    with sqlite3.connect(database_path) as connection:
        if corruption == "pointer_validation_log_id_real":
            connection.execute(
                """
                CREATE TRIGGER corrupt_pointer_validation_log_id_type
                AFTER UPDATE OF generation_options ON generation_task
                WHEN NEW.id = 200
                BEGIN
                    UPDATE generation_task
                    SET generation_options = json_set(
                        NEW.generation_options,
                        '$._evidence_meta.validation_log_id',
                        CAST(json_extract(
                            NEW.generation_options,
                            '$._evidence_meta.validation_log_id'
                        ) AS REAL)
                    )
                    WHERE id = NEW.id;
                END;
                """
            )
        elif corruption in {"pointer_occurred_at", "pointer_output_sha256"}:
            pointer_field = (
                "occurred_at"
                if corruption == "pointer_occurred_at"
                else "output_sha256"
            )
            pointer_value = (
                "2099-01-01T00:00:00+00:00"
                if corruption == "pointer_occurred_at"
                else "0" * 64
            )
            connection.execute(
                f"""
                CREATE TRIGGER corrupt_pointer_binding
                AFTER UPDATE OF generation_options ON generation_task
                WHEN NEW.id = 200
                BEGIN
                    UPDATE generation_task
                    SET generation_options = json_set(
                        NEW.generation_options,
                        '$._evidence_meta.{pointer_field}',
                        '{pointer_value}'
                    )
                    WHERE id = NEW.id;
                END;
                """
            )
        elif corruption == "log_task_ids_string":
            connection.execute(
                """
                CREATE TRIGGER corrupt_new_log_task_id_types
                AFTER INSERT ON agent_log
                WHEN NEW.agent_key = 'evidence_validation' AND NEW.task_id = 200
                BEGIN
                    UPDATE agent_log
                    SET input_data = json_set(
                            NEW.input_data,
                            '$.task_id',
                            CAST(json_extract(NEW.input_data, '$.task_id') AS TEXT)
                        ),
                        output_data = json_set(
                            NEW.output_data,
                            '$.task_id',
                            CAST(json_extract(NEW.output_data, '$.task_id') AS TEXT)
                        )
                    WHERE id = NEW.id;
                END;
                """
            )
        elif corruption == "log_input_contract":
            connection.execute(
                """
                CREATE TRIGGER corrupt_new_log_contract
                AFTER INSERT ON agent_log
                WHEN NEW.agent_key = 'evidence_validation' AND NEW.task_id = 200
                BEGIN
                    UPDATE agent_log
                    SET input_data = json_set(
                        NEW.input_data,
                        '$.contract_version',
                        'tampered.contract'
                    )
                    WHERE id = NEW.id;
                END;
                """
            )
        elif corruption == "log_backup_sha":
            connection.execute(
                """
                CREATE TRIGGER corrupt_new_log_backup_sha
                AFTER INSERT ON agent_log
                WHEN NEW.agent_key = 'evidence_validation' AND NEW.task_id = 200
                BEGIN
                    UPDATE agent_log
                    SET input_data = json_set(
                        NEW.input_data,
                        '$.backup_sha256',
                        'tampered-backup-sha'
                    )
                    WHERE id = NEW.id;
                END;
                """
            )
        elif corruption in {"log_input_occurred_at", "log_input_output_sha256"}:
            input_field = (
                "occurred_at"
                if corruption == "log_input_occurred_at"
                else "output_sha256"
            )
            input_value = (
                "2099-01-01T00:00:00+00:00"
                if corruption == "log_input_occurred_at"
                else "0" * 64
            )
            connection.execute(
                f"""
                CREATE TRIGGER corrupt_new_log_input_binding
                AFTER INSERT ON agent_log
                WHEN NEW.agent_key = 'evidence_validation' AND NEW.task_id = 200
                BEGIN
                    UPDATE agent_log
                    SET input_data = json_set(
                        NEW.input_data,
                        '$.{input_field}',
                        '{input_value}'
                    )
                    WHERE id = NEW.id;
                END;
                """
            )
        elif corruption == "log_output_reason":
            connection.execute(
                """
                CREATE TRIGGER corrupt_new_log_output_reason
                AFTER INSERT ON agent_log
                WHEN NEW.agent_key = 'evidence_validation' AND NEW.task_id = 200
                BEGIN
                    UPDATE agent_log
                    SET output_data = json_set(
                        NEW.output_data,
                        '$.isolated_references[0].reason',
                        'rewritten output reason'
                    )
                    WHERE id = NEW.id;
                END;
                """
            )
        elif corruption == "log_summary":
            connection.execute(
                """
                CREATE TRIGGER corrupt_new_log_summary
                AFTER INSERT ON agent_log
                WHEN NEW.agent_key = 'evidence_validation' AND NEW.task_id = 200
                BEGIN
                    UPDATE agent_log
                    SET summary = 'tampered isolate summary'
                    WHERE id = NEW.id;
                END;
                """
            )
        else:
            connection.execute(
                """
                CREATE TRIGGER corrupt_new_log_ended_at
                AFTER INSERT ON agent_log
                WHEN NEW.agent_key = 'evidence_validation' AND NEW.task_id = 200
                BEGIN
                    UPDATE agent_log
                    SET ended_at = '2099-01-01T00:00:00+00:00'
                    WHERE id = NEW.id;
                END;
                """
            )
    tasks_before = _rows(database_path, "SELECT * FROM generation_task ORDER BY id")
    logs_before = _rows(database_path, "SELECT * FROM agent_log ORDER BY id")

    with pytest.raises(RuntimeError, match="canonical isolate record mismatch"):
        execute_isolate(**kwargs)

    assert _rows(database_path, "SELECT * FROM generation_task ORDER BY id") == tasks_before
    assert _rows(database_path, "SELECT * FROM agent_log ORDER BY id") == logs_before
    journal = json.loads(kwargs["journal_path"].read_text(encoding="utf-8"))
    assert journal["status"] == "rolled_back"
    assert journal["error"] == "canonical isolate record mismatch"


@pytest.mark.parametrize(
    "corruption",
    [
        "summary",
        "ended_at",
        "created_at",
        "error_message",
        "pointer_extra_key",
        "input_extra_key",
        "output_extra_key",
        "reference_extra_key",
        "backup_sha_uppercase",
    ],
)
def test_exact_retry_rejects_noncanonical_persisted_record_fields(
    tmp_path,
    corruption,
):
    kwargs = _isolate_kwargs(
        tmp_path,
        operation_id=f"phase6-retry-canonical-{corruption}",
    )
    execute_isolate(**kwargs)
    with sqlite3.connect(kwargs["database_path"]) as connection:
        row = connection.execute(
            """
            SELECT id, input_data, output_data
            FROM agent_log
            WHERE task_id = 200 AND agent_key = 'evidence_validation'
            """
        ).fetchone()
        if corruption in {"summary", "ended_at", "created_at", "error_message"}:
            column_values = {
                "summary": "tampered retry summary",
                "ended_at": "2099-01-01T00:00:00+00:00",
                "created_at": "2099-01-01T00:00:00+00:00",
                "error_message": "tampered retry error",
            }
            connection.execute(
                f"UPDATE agent_log SET {corruption} = ? WHERE id = ?",
                (column_values[corruption], row[0]),
            )
        elif corruption == "pointer_extra_key":
            options_row = connection.execute(
                "SELECT generation_options FROM generation_task WHERE id = 200"
            ).fetchone()
            options = json.loads(options_row[0])
            options["_evidence_meta"]["unexpected"] = True
            connection.execute(
                "UPDATE generation_task SET generation_options = ? WHERE id = 200",
                (json.dumps(options),),
            )
        else:
            input_data = json.loads(row[1])
            output_data = json.loads(row[2])
            if corruption == "input_extra_key":
                input_data["unexpected"] = True
            elif corruption == "output_extra_key":
                output_data["unexpected"] = True
            elif corruption == "reference_extra_key":
                output_data["isolated_references"][0]["unexpected"] = True
            else:
                input_data["backup_sha256"] = input_data["backup_sha256"].upper()
            connection.execute(
                "UPDATE agent_log SET input_data = ?, output_data = ? WHERE id = ?",
                (json.dumps(input_data), json.dumps(output_data), row[0]),
            )

    with pytest.raises(ValueError, match="incomplete or inconsistent"):
        execute_isolate(**kwargs)


def test_exact_retry_allows_unrelated_generation_options_top_level_evolution(tmp_path):
    kwargs = _isolate_kwargs(tmp_path, operation_id="phase6-retry-options-evolution")
    execute_isolate(**kwargs)
    with sqlite3.connect(kwargs["database_path"]) as connection:
        row = connection.execute(
            "SELECT generation_options FROM generation_task WHERE id = 200"
        ).fetchone()
        options = json.loads(row[0])
        options["future_unrelated_option"] = {"enabled": True}
        connection.execute(
            "UPDATE generation_task SET generation_options = ? WHERE id = 200",
            (json.dumps(options),),
        )

    result = execute_isolate(**kwargs)

    assert result["status"] == "already_committed"
    assert result["committed"] is True
    assert result["rolled_back"] is False


def _install_connection_cleanup_failure(
    monkeypatch,
    *,
    read_write_call,
    method,
    message,
):
    real_open_connection = isolate_module._open_connection
    read_write_calls = 0

    class CleanupFailureProxy:
        def __init__(self, connection):
            self._connection = connection

        @property
        def isolation_level(self):
            return self._connection.isolation_level

        @isolation_level.setter
        def isolation_level(self, value):
            self._connection.isolation_level = value

        def close(self):
            self._connection.close()
            if method == "close":
                raise RuntimeError(message)

        def rollback(self):
            self._connection.rollback()
            if method == "rollback":
                raise RuntimeError(message)

        def __getattr__(self, name):
            return getattr(self._connection, name)

    def open_with_cleanup_failure(path, *, read_only):
        nonlocal read_write_calls
        connection = real_open_connection(path, read_only=read_only)
        if not read_only:
            read_write_calls += 1
            if read_write_calls == read_write_call:
                return CleanupFailureProxy(connection)
        return connection

    monkeypatch.setattr(
        isolate_module,
        "_open_connection",
        open_with_cleanup_failure,
    )


def test_first_commit_close_after_real_close_preserves_committed_truth(
    tmp_path,
    monkeypatch,
):
    kwargs = _isolate_kwargs(tmp_path, operation_id="phase6-first-close-failure")
    _install_connection_cleanup_failure(
        monkeypatch,
        read_write_call=2,
        method="close",
        message="committed connection close unavailable",
    )

    result = execute_isolate(**kwargs)

    assert result["status"] == "committed_post_audit_failed"
    assert result["committed"] is True
    assert result["rolled_back"] is False
    assert result["error"] == "committed connection close unavailable"
    assert result["resource_error"] == "committed connection close unavailable"
    assert _rows(
        kwargs["database_path"],
        "SELECT COUNT(*) FROM agent_log WHERE agent_key = 'evidence_validation'",
    ) == [(2,)]
    assert json.loads(kwargs["journal_path"].read_text(encoding="utf-8")) == result


def test_exact_retry_close_after_real_close_preserves_committed_truth(
    tmp_path,
    monkeypatch,
):
    kwargs = _isolate_kwargs(tmp_path, operation_id="phase6-retry-close-failure")
    execute_isolate(**kwargs)
    _install_connection_cleanup_failure(
        monkeypatch,
        read_write_call=1,
        method="close",
        message="retry connection close unavailable",
    )

    result = execute_isolate(**kwargs)

    assert result["status"] == "committed_post_audit_failed"
    assert result["committed"] is True
    assert result["rolled_back"] is False
    assert result["error"] == "retry connection close unavailable"
    assert result["resource_error"] == "retry connection close unavailable"
    assert result["idempotency"]["matched"] is True
    assert json.loads(kwargs["journal_path"].read_text(encoding="utf-8")) == result


def test_precommit_primary_error_is_not_masked_by_close_error(tmp_path, monkeypatch):
    kwargs = _isolate_kwargs(tmp_path, operation_id="phase6-primary-close-failure")
    with sqlite3.connect(kwargs["database_path"]) as connection:
        connection.execute(
            """
            CREATE TRIGGER reject_pointer_before_close_failure
            BEFORE UPDATE OF generation_options ON generation_task
            BEGIN
                SELECT RAISE(ABORT, 'original precommit pointer failure');
            END;
            """
        )
    _install_connection_cleanup_failure(
        monkeypatch,
        read_write_call=2,
        method="close",
        message="failed transaction close unavailable",
    )

    with pytest.raises(
        sqlite3.DatabaseError,
        match="original precommit pointer failure",
    ) as exc_info:
        execute_isolate(**kwargs)

    assert any(
        "failed transaction close unavailable" in note
        for note in getattr(exc_info.value, "__notes__", [])
    )
    assert _rows(
        kwargs["database_path"],
        "SELECT COUNT(*) FROM agent_log WHERE agent_key = 'evidence_validation'",
    ) == [(0,)]


def test_gate_false_close_after_real_close_preserves_rolled_back_truth(
    tmp_path,
    monkeypatch,
):
    kwargs = _isolate_kwargs(tmp_path, operation_id="phase6-gate-close-failure")

    def failing_gate(*, audit, expected_unique_references):
        return {
            "passed": False,
            "summary": audit["summary"],
            "rule": "forced rollback",
        }

    monkeypatch.setattr(isolate_module, "_historical_exit_gate", failing_gate)
    _install_connection_cleanup_failure(
        monkeypatch,
        read_write_call=2,
        method="close",
        message="rolled back connection close unavailable",
    )

    result = execute_isolate(**kwargs)

    assert result["status"] == "precommit_exit_gate_failed"
    assert result["committed"] is False
    assert result["rolled_back"] is True
    assert result["resource_error"] == "rolled back connection close unavailable"
    assert _rows(
        kwargs["database_path"],
        "SELECT COUNT(*) FROM agent_log WHERE agent_key = 'evidence_validation'",
    ) == [(0,)]
    assert json.loads(kwargs["journal_path"].read_text(encoding="utf-8")) == result


def test_gate_false_rollback_then_raise_preserves_rolled_back_truth(
    tmp_path,
    monkeypatch,
):
    kwargs = _isolate_kwargs(tmp_path, operation_id="phase6-gate-rollback-raise")

    def failing_gate(*, audit, expected_unique_references):
        return {
            "passed": False,
            "summary": audit["summary"],
            "rule": "forced rollback",
        }

    monkeypatch.setattr(isolate_module, "_historical_exit_gate", failing_gate)
    _install_connection_cleanup_failure(
        monkeypatch,
        read_write_call=2,
        method="rollback",
        message="rollback acknowledgement unavailable",
    )

    result = execute_isolate(**kwargs)

    assert result["status"] == "precommit_exit_gate_failed"
    assert result["committed"] is False
    assert result["rolled_back"] is True
    assert result["resource_error"] == "rollback acknowledgement unavailable"
    assert _rows(
        kwargs["database_path"],
        "SELECT COUNT(*) FROM agent_log WHERE agent_key = 'evidence_validation'",
    ) == [(0,)]
    assert json.loads(kwargs["journal_path"].read_text(encoding="utf-8")) == result


@pytest.mark.parametrize("scope", ["single_course", "all_courses"])
def test_exact_retry_rejects_consistent_timestamp_rewrite(tmp_path, scope):
    kwargs = _isolate_kwargs(
        tmp_path,
        operation_id=f"phase6-retry-timestamp-binding-{scope}",
    )
    execute_isolate(**kwargs)
    rewritten_timestamp = "2099-01-01T00:00:00+00:00"
    where_clause = "AND task_id = 200" if scope == "single_course" else ""
    with sqlite3.connect(kwargs["database_path"]) as connection:
        connection.execute(
            f"""
            UPDATE agent_log
            SET started_at = ?, ended_at = ?, created_at = ?
            WHERE agent_key = 'evidence_validation' {where_clause}
            """,
            (rewritten_timestamp,) * 3,
        )

    with pytest.raises(ValueError, match="incomplete or inconsistent"):
        execute_isolate(**kwargs)


def test_exact_retry_rejects_reserialized_reference_reason_rewrite(tmp_path):
    kwargs = _isolate_kwargs(
        tmp_path,
        operation_id="phase6-retry-output-digest-reason",
    )
    execute_isolate(**kwargs)
    with sqlite3.connect(kwargs["database_path"]) as connection:
        row = connection.execute(
            """
            SELECT id, output_data
            FROM agent_log
            WHERE task_id = 200 AND agent_key = 'evidence_validation'
            """
        ).fetchone()
        output_data = json.loads(row[1])
        output_data["isolated_references"][0]["reason"] = (
            "rewritten but still nonempty isolate reason"
        )
        connection.execute(
            "UPDATE agent_log SET output_data = ? WHERE id = ?",
            (isolate_module._json_text(output_data), row[0]),
        )

    with pytest.raises(ValueError, match="incomplete or inconsistent"):
        execute_isolate(**kwargs)


@pytest.mark.parametrize(
    "corruption",
    [
        "input_occurred_at",
        "pointer_occurred_at",
        "input_output_sha256",
        "pointer_output_sha256",
        "output_sha256_vs_raw_output",
        "cross_course_occurred_at",
    ],
)
def test_exact_retry_rejects_binding_metadata_mismatch(tmp_path, corruption):
    kwargs = _isolate_kwargs(
        tmp_path,
        operation_id=f"phase6-retry-binding-{corruption}",
    )
    execute_isolate(**kwargs)
    rewritten_timestamp = "2099-01-01T00:00:00+00:00"
    rewritten_sha256 = "0" * 64
    with sqlite3.connect(kwargs["database_path"]) as connection:
        log_row = connection.execute(
            """
            SELECT id, input_data
            FROM agent_log
            WHERE task_id = 200 AND agent_key = 'evidence_validation'
            """
        ).fetchone()
        task_row = connection.execute(
            "SELECT generation_options FROM generation_task WHERE id = 200"
        ).fetchone()
        input_data = json.loads(log_row[1])
        options = json.loads(task_row[0])
        pointer = options["_evidence_meta"]

        if corruption == "input_occurred_at":
            input_data["occurred_at"] = rewritten_timestamp
        elif corruption == "pointer_occurred_at":
            pointer["occurred_at"] = rewritten_timestamp
        elif corruption == "input_output_sha256":
            input_data["output_sha256"] = rewritten_sha256
        elif corruption == "pointer_output_sha256":
            pointer["output_sha256"] = rewritten_sha256
        elif corruption == "output_sha256_vs_raw_output":
            input_data["output_sha256"] = rewritten_sha256
            pointer["output_sha256"] = rewritten_sha256
        else:
            input_data["occurred_at"] = rewritten_timestamp
            pointer["occurred_at"] = rewritten_timestamp
            connection.execute(
                """
                UPDATE agent_log
                SET started_at = ?, ended_at = ?, created_at = ?
                WHERE id = ?
                """,
                (rewritten_timestamp,) * 3 + (log_row[0],),
            )

        connection.execute(
            "UPDATE agent_log SET input_data = ? WHERE id = ?",
            (isolate_module._json_text(input_data), log_row[0]),
        )
        connection.execute(
            "UPDATE generation_task SET generation_options = ? WHERE id = 200",
            (isolate_module._json_text(options),),
        )

    with pytest.raises(ValueError, match="incomplete or inconsistent"):
        execute_isolate(**kwargs)


def test_exact_retry_rejects_coordinated_output_rewrite_without_journal_update(
    tmp_path,
):
    kwargs = _isolate_kwargs(
        tmp_path,
        operation_id="phase6-retry-journal-anchor-output",
    )
    execute_isolate(**kwargs)
    backup_before = kwargs["backup_path"].read_bytes()
    journal_before = kwargs["journal_path"].read_bytes()
    with sqlite3.connect(kwargs["database_path"]) as connection:
        log_row = connection.execute(
            """
            SELECT id, input_data, output_data
            FROM agent_log
            WHERE task_id = 200 AND agent_key = 'evidence_validation'
            """
        ).fetchone()
        options_row = connection.execute(
            "SELECT generation_options FROM generation_task WHERE id = 200"
        ).fetchone()
        input_data = json.loads(log_row[1])
        output_data = json.loads(log_row[2])
        options = json.loads(options_row[0])
        output_data["isolated_references"][0]["reason"] = (
            "coordinated rewritten isolate reason"
        )
        output_text = isolate_module._json_text(output_data)
        output_sha256 = isolate_module._utf8_sha256(output_text)
        input_data["output_sha256"] = output_sha256
        options["_evidence_meta"]["output_sha256"] = output_sha256
        connection.execute(
            "UPDATE agent_log SET input_data = ?, output_data = ? WHERE id = ?",
            (
                isolate_module._json_text(input_data),
                output_text,
                log_row[0],
            ),
        )
        connection.execute(
            "UPDATE generation_task SET generation_options = ? WHERE id = 200",
            (isolate_module._json_text(options),),
        )
    tasks_after_corruption = _rows(
        kwargs["database_path"],
        "SELECT * FROM generation_task ORDER BY id",
    )
    logs_after_corruption = _rows(
        kwargs["database_path"],
        "SELECT * FROM agent_log ORDER BY id",
    )

    with pytest.raises(ValueError):
        execute_isolate(**kwargs)

    assert _rows(
        kwargs["database_path"],
        "SELECT * FROM generation_task ORDER BY id",
    ) == tasks_after_corruption
    assert _rows(
        kwargs["database_path"],
        "SELECT * FROM agent_log ORDER BY id",
    ) == logs_after_corruption
    assert kwargs["backup_path"].read_bytes() == backup_before
    assert kwargs["journal_path"].read_bytes() == journal_before


def test_exact_retry_rejects_coordinated_timestamp_rewrite_without_journal_update(
    tmp_path,
):
    kwargs = _isolate_kwargs(
        tmp_path,
        operation_id="phase6-retry-journal-anchor-timestamp",
    )
    execute_isolate(**kwargs)
    backup_before = kwargs["backup_path"].read_bytes()
    journal_before = kwargs["journal_path"].read_bytes()
    rewritten_timestamp = "2099-01-01T00:00:00+00:00"
    with sqlite3.connect(kwargs["database_path"]) as connection:
        log_rows = connection.execute(
            """
            SELECT id, task_id, input_data
            FROM agent_log
            WHERE agent_key = 'evidence_validation'
            ORDER BY task_id
            """
        ).fetchall()
        for log_id, task_id, raw_input in log_rows:
            input_data = json.loads(raw_input)
            input_data["occurred_at"] = rewritten_timestamp
            options_row = connection.execute(
                "SELECT generation_options FROM generation_task WHERE id = ?",
                (task_id,),
            ).fetchone()
            options = json.loads(options_row[0])
            options["_evidence_meta"]["occurred_at"] = rewritten_timestamp
            connection.execute(
                """
                UPDATE agent_log
                SET input_data = ?, started_at = ?, ended_at = ?, created_at = ?
                WHERE id = ?
                """,
                (
                    isolate_module._json_text(input_data),
                    rewritten_timestamp,
                    rewritten_timestamp,
                    rewritten_timestamp,
                    log_id,
                ),
            )
            connection.execute(
                "UPDATE generation_task SET generation_options = ? WHERE id = ?",
                (isolate_module._json_text(options), task_id),
            )
    tasks_after_corruption = _rows(
        kwargs["database_path"],
        "SELECT * FROM generation_task ORDER BY id",
    )
    logs_after_corruption = _rows(
        kwargs["database_path"],
        "SELECT * FROM agent_log ORDER BY id",
    )

    with pytest.raises(ValueError):
        execute_isolate(**kwargs)

    assert _rows(
        kwargs["database_path"],
        "SELECT * FROM generation_task ORDER BY id",
    ) == tasks_after_corruption
    assert _rows(
        kwargs["database_path"],
        "SELECT * FROM agent_log ORDER BY id",
    ) == logs_after_corruption
    assert kwargs["backup_path"].read_bytes() == backup_before
    assert kwargs["journal_path"].read_bytes() == journal_before


def test_operation_manifest_is_preserved_across_second_and_third_retry(tmp_path):
    kwargs = _isolate_kwargs(
        tmp_path,
        operation_id="phase6-journal-manifest-retry-chain",
    )

    first = execute_isolate(**kwargs)
    expected_manifest = _expected_operation_manifest(kwargs)
    second = execute_isolate(
        **{
            **kwargs,
            "occurred_at": datetime(2027, 1, 1, tzinfo=timezone.utc),
        }
    )
    third = execute_isolate(
        **{
            **kwargs,
            "occurred_at": datetime(2028, 1, 1, tzinfo=timezone.utc),
        }
    )

    assert first["status"] == "committed"
    assert second["status"] == "already_committed"
    assert third["status"] == "already_committed"
    assert first["operation_manifest"] == expected_manifest
    assert second["operation_manifest"] == expected_manifest
    assert third["operation_manifest"] == expected_manifest
    journal = json.loads(kwargs["journal_path"].read_text(encoding="utf-8"))
    assert journal["operation_manifest"] == expected_manifest


@pytest.mark.parametrize(
    "damage",
    [
        "missing_file",
        "malformed_json",
        "root_not_object",
        "manifest_missing",
        "manifest_extra_key",
        "manifest_task_id_bool",
        "manifest_output_sha256",
        "root_operation_id",
        "root_course_ids",
        "root_candidate_set_sha256",
        "root_database_path",
        "root_expected_unique_references",
        "root_committed_false",
    ],
)
def test_exact_retry_rejects_missing_or_inconsistent_operation_journal(
    tmp_path,
    damage,
):
    kwargs = _isolate_kwargs(
        tmp_path,
        operation_id=f"phase6-retry-journal-{damage}",
    )
    execute_isolate(**kwargs)
    journal_path = kwargs["journal_path"]
    journal = json.loads(journal_path.read_text(encoding="utf-8"))
    journal["operation_manifest"] = _expected_operation_manifest(kwargs)

    if damage == "missing_file":
        journal_path.unlink()
    elif damage == "malformed_json":
        journal_path.write_text("{malformed", encoding="utf-8")
    elif damage == "root_not_object":
        journal_path.write_text("[]", encoding="utf-8")
    else:
        if damage == "manifest_missing":
            journal.pop("operation_manifest")
        elif damage == "manifest_extra_key":
            journal["operation_manifest"]["unexpected"] = True
        elif damage == "manifest_task_id_bool":
            journal["operation_manifest"]["records"][0]["task_id"] = True
        elif damage == "manifest_output_sha256":
            journal["operation_manifest"]["records"][0]["output_sha256"] = "0" * 64
        elif damage == "root_operation_id":
            journal["operation_id"] = "different-operation"
        elif damage == "root_course_ids":
            journal["course_ids"] = [20, 10]
        elif damage == "root_candidate_set_sha256":
            journal["expected_candidate_set_sha256"] = "0" * 64
        elif damage == "root_database_path":
            journal["database_path"] = str(tmp_path / "different.db")
        elif damage == "root_expected_unique_references":
            journal["expected_unique_references"] = 999
        else:
            journal["status"] = "rolled_back"
            journal["committed"] = False
            journal["rolled_back"] = True
        journal_path.write_text(
            json.dumps(journal, ensure_ascii=False, sort_keys=True),
            encoding="utf-8",
        )

    tasks_before_retry = _rows(
        kwargs["database_path"],
        "SELECT * FROM generation_task ORDER BY id",
    )
    logs_before_retry = _rows(
        kwargs["database_path"],
        "SELECT * FROM agent_log ORDER BY id",
    )
    backup_before_retry = kwargs["backup_path"].read_bytes()
    journal_before_retry = journal_path.read_bytes() if journal_path.exists() else None

    with pytest.raises(ValueError, match="journal is missing or inconsistent"):
        execute_isolate(**kwargs)

    assert _rows(
        kwargs["database_path"],
        "SELECT * FROM generation_task ORDER BY id",
    ) == tasks_before_retry
    assert _rows(
        kwargs["database_path"],
        "SELECT * FROM agent_log ORDER BY id",
    ) == logs_before_retry
    assert kwargs["backup_path"].read_bytes() == backup_before_retry
    if journal_before_retry is None:
        assert not journal_path.exists()
    else:
        assert journal_path.read_bytes() == journal_before_retry


def test_exact_retry_rejects_missing_backup_without_overwriting_journal(tmp_path):
    kwargs = _isolate_kwargs(
        tmp_path,
        operation_id="phase6-retry-missing-backup-anchor",
    )
    execute_isolate(**kwargs)
    kwargs["backup_path"].unlink()
    journal_before_retry = kwargs["journal_path"].read_bytes()
    tasks_before_retry = _rows(
        kwargs["database_path"],
        "SELECT * FROM generation_task ORDER BY id",
    )
    logs_before_retry = _rows(
        kwargs["database_path"],
        "SELECT * FROM agent_log ORDER BY id",
    )

    with pytest.raises(ValueError, match="incomplete or inconsistent"):
        execute_isolate(**kwargs)

    assert not kwargs["backup_path"].exists()
    assert kwargs["journal_path"].read_bytes() == journal_before_retry
    assert _rows(
        kwargs["database_path"],
        "SELECT * FROM generation_task ORDER BY id",
    ) == tasks_before_retry
    assert _rows(
        kwargs["database_path"],
        "SELECT * FROM agent_log ORDER BY id",
    ) == logs_before_retry


def test_postcommit_observation_failure_manifest_supports_later_retry(
    tmp_path,
    monkeypatch,
):
    kwargs = _isolate_kwargs(
        tmp_path,
        operation_id="phase6-postcommit-manifest-retry",
    )
    database_path = kwargs["database_path"].resolve()
    real_file_sha256 = isolate_module._file_sha256
    database_hash_calls = 0

    def fail_first_postcommit_database_hash(path):
        nonlocal database_hash_calls
        if path.resolve() == database_path:
            database_hash_calls += 1
            if database_hash_calls == 2:
                raise OSError("postcommit manifest observation unavailable")
        return real_file_sha256(path)

    monkeypatch.setattr(
        isolate_module,
        "_file_sha256",
        fail_first_postcommit_database_hash,
    )

    first = execute_isolate(**kwargs)
    expected_manifest = _expected_operation_manifest(kwargs)
    second = execute_isolate(**kwargs)

    assert first["status"] == "committed_post_audit_failed"
    assert first["operation_manifest"] == expected_manifest
    assert second["status"] == "already_committed"
    assert second["operation_manifest"] == expected_manifest
    journal = json.loads(kwargs["journal_path"].read_text(encoding="utf-8"))
    assert journal["operation_manifest"] == expected_manifest


def test_postcommit_journal_failure_leaves_later_retry_without_anchor(
    tmp_path,
    monkeypatch,
):
    kwargs = _isolate_kwargs(
        tmp_path,
        operation_id="phase6-postcommit-missing-manifest-anchor",
    )
    real_write_json_atomic = isolate_module._write_json_atomic

    def fail_journal_write(path, value):
        raise OSError("initial operation journal unavailable")

    monkeypatch.setattr(isolate_module, "_write_json_atomic", fail_journal_write)
    first = execute_isolate(**kwargs)
    monkeypatch.setattr(
        isolate_module,
        "_write_json_atomic",
        real_write_json_atomic,
    )
    tasks_before_retry = _rows(
        kwargs["database_path"],
        "SELECT * FROM generation_task ORDER BY id",
    )
    logs_before_retry = _rows(
        kwargs["database_path"],
        "SELECT * FROM agent_log ORDER BY id",
    )
    backup_before_retry = kwargs["backup_path"].read_bytes()

    with pytest.raises(ValueError, match="journal is missing or inconsistent"):
        execute_isolate(**kwargs)

    assert first["status"] == "committed_post_audit_failed"
    assert first["committed"] is True
    assert first["operation_manifest"] == _expected_operation_manifest(kwargs)
    assert not kwargs["journal_path"].exists()
    assert _rows(
        kwargs["database_path"],
        "SELECT * FROM generation_task ORDER BY id",
    ) == tasks_before_retry
    assert _rows(
        kwargs["database_path"],
        "SELECT * FROM agent_log ORDER BY id",
    ) == logs_before_retry
    assert kwargs["backup_path"].read_bytes() == backup_before_retry
