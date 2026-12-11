import argparse
import hashlib
import json
import os
import sqlite3
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from urllib.parse import quote

from scripts.phase6_evidence_audit import audit_connection, audit_database


ISOLATE_CONTRACT_VERSION = "phase6.isolate.v1"
OPERATION_MANIFEST_CONTRACT_VERSION = "phase6.isolate.operation-manifest.v1"


def _assert_distinct_paths(*, database: Path, backup: Path, journal: Path) -> None:
    normalized_paths = {
        os.path.normcase(os.path.normpath(str(path)))
        for path in (database, backup, journal)
    }
    if len(normalized_paths) != 3:
        raise ValueError("database, backup, and journal paths must differ")


def execute_isolate(
    *,
    database_path: str | Path,
    course_ids: list[int],
    knowledge_root: str | Path,
    expected_unique_references: int,
    expected_candidate_set_sha256: str,
    backup_path: str | Path,
    journal_path: str | Path,
    operation_id: str,
    occurred_at: datetime | None = None,
) -> dict[str, Any]:
    database = Path(database_path).resolve()
    backup = Path(backup_path).resolve()
    journal = Path(journal_path).resolve()
    _assert_distinct_paths(database=database, backup=backup, journal=journal)
    if not database.is_file():
        raise FileNotFoundError(f"Database does not exist: {database}")
    normalized_course_ids = sorted({int(course_id) for course_id in course_ids})
    if not normalized_course_ids:
        raise ValueError("At least one course id is required")
    timestamp = occurred_at or datetime.now(timezone.utc)
    timestamp_iso = timestamp.astimezone(timezone.utc).isoformat()

    idempotency_result: dict[str, Any] | None = None
    idempotency_primary_exc: BaseException | None = None
    idempotency_connection = _open_connection(database, read_only=False)
    idempotency_connection.isolation_level = None
    try:
        idempotency_connection.execute("BEGIN IMMEDIATE")
        idempotent = _inspect_idempotent_operation(
            connection=idempotency_connection,
            backup_path=backup,
            course_ids=normalized_course_ids,
            expected_unique_references=expected_unique_references,
            expected_candidate_set_sha256=expected_candidate_set_sha256,
            operation_id=operation_id,
        )
        if idempotent is not None:
            database_manifest = idempotent.pop("_operation_manifest", None)
            operation_manifest = _load_validated_operation_manifest(
                journal_path=journal,
                operation_id=operation_id,
                database_path=database,
                course_ids=normalized_course_ids,
                expected_unique_references=expected_unique_references,
                expected_candidate_set_sha256=expected_candidate_set_sha256,
                database_manifest=database_manifest,
            )
            result = {
                "contract_version": ISOLATE_CONTRACT_VERSION,
                "operation_id": operation_id,
                "occurred_at": timestamp_iso,
                "database_path": str(database),
                "course_ids": normalized_course_ids,
                "expected_unique_references": expected_unique_references,
                "expected_candidate_set_sha256": expected_candidate_set_sha256,
                "status": "already_committed",
                "committed": True,
                "rolled_back": False,
                "transaction": {
                    "transaction_mode": "BEGIN IMMEDIATE",
                    "commit_performed": False,
                    "committed": True,
                    "rolled_back": False,
                    "inserted_evidence_validation_logs": [],
                    "updated_evidence_meta_pointers": 0,
                },
                "idempotency": idempotent,
                "operation_manifest": operation_manifest,
            }
            try:
                result["source_sha256_after"] = _file_sha256(database)
                result["backup"] = _observe_existing_backup(backup)
            except Exception as exc:
                result = {
                    **result,
                    "status": "committed_post_audit_failed",
                    "error": _exception_text(exc),
                }
            result = _persist_committed_result(journal, result)
            try:
                idempotency_connection.rollback()
            except Exception as exc:
                _append_resource_error(result, exc)
            idempotency_result = result
        else:
            idempotency_connection.rollback()
    except Exception as exc:
        idempotency_primary_exc = exc
        if idempotency_connection.in_transaction:
            try:
                idempotency_connection.rollback()
            except Exception as rollback_exc:
                exc.add_note(
                    "idempotency rollback failed: "
                    f"{_exception_text(rollback_exc)}"
                )
        raise
    finally:
        try:
            idempotency_connection.close()
        except Exception as close_exc:
            if idempotency_primary_exc is not None:
                idempotency_primary_exc.add_note(
                    "idempotency connection close failed: "
                    f"{_exception_text(close_exc)}"
                )
            elif idempotency_result is not None:
                _append_resource_error(idempotency_result, close_exc)
            else:
                raise

    if idempotency_result is not None:
        if idempotency_result.get("resource_error"):
            idempotency_result["status"] = "committed_post_audit_failed"
            if not idempotency_result.get("error"):
                idempotency_result["error"] = idempotency_result["resource_error"]
            idempotency_result = _persist_committed_result(
                journal,
                idempotency_result,
            )
        return idempotency_result

    pre_audit = audit_database(
        database_path=database,
        course_ids=normalized_course_ids,
        knowledge_root=knowledge_root,
    )
    _assert_candidate_preconditions(
        audit=pre_audit,
        expected_unique_references=expected_unique_references,
        expected_candidate_set_sha256=expected_candidate_set_sha256,
    )

    source_sha256_before = _file_sha256(database)
    backup_info = create_consistent_backup(
        database_path=database,
        backup_path=backup,
    )
    base_journal: dict[str, Any] = {
        "contract_version": ISOLATE_CONTRACT_VERSION,
        "operation_id": operation_id,
        "occurred_at": timestamp_iso,
        "database_path": str(database),
        "course_ids": normalized_course_ids,
        "expected_unique_references": expected_unique_references,
        "expected_candidate_set_sha256": expected_candidate_set_sha256,
        "source_sha256_before": source_sha256_before,
        "backup": backup_info,
        "pre_audit": pre_audit,
        "allowed_database_mutations": [
            "insert agent_log rows with agent_key=evidence_validation",
            "update generation_task.generation_options._evidence_meta",
        ],
        "similarity_backfill_used": False,
    }
    try:
        transaction = _apply_isolate_transaction(
            database_path=database,
            course_ids=normalized_course_ids,
            expected_unique_references=expected_unique_references,
            expected_candidate_set_sha256=expected_candidate_set_sha256,
            operation_id=operation_id,
            occurred_at=timestamp_iso,
            backup_info=backup_info,
            knowledge_root=knowledge_root,
        )
    except Exception as exc:
        failure_journal = {
            **base_journal,
            "status": "rolled_back",
            "error": _exception_text(exc),
        }
        try:
            failure_journal["source_sha256_after"] = _file_sha256(database)
        except Exception as observation_exc:
            exc.add_note(
                "source_sha256_after observation failed: "
                f"{_exception_text(observation_exc)}"
            )
        try:
            _write_json_atomic(journal, failure_journal)
        except Exception as journal_exc:
            exc.add_note(f"failure journal write failed: {_exception_text(journal_exc)}")
        raise

    operation_manifest = transaction.pop("_operation_manifest", None)
    common_result: dict[str, Any] = {
        **base_journal,
        "transaction": transaction,
        "precommit_audit": transaction["precommit_audit"],
        "precommit_exit_gate": transaction["precommit_exit_gate"],
        "committed": transaction["committed"],
        "rolled_back": transaction["rolled_back"],
    }
    if transaction["committed"]:
        common_result["operation_manifest"] = operation_manifest
    resource_error = transaction.get("resource_error")
    if resource_error is not None:
        common_result["resource_error"] = resource_error
    if not transaction["committed"]:
        result = {
            **common_result,
            "status": "precommit_exit_gate_failed",
        }
        try:
            result["source_sha256_after"] = _file_sha256(database)
        except Exception as exc:
            result["observation_error"] = _exception_text(exc)
        return _persist_rolled_back_result(journal, result)

    commit_error = transaction.get("commit_error")
    transaction_error = commit_error or resource_error
    try:
        common_result["source_sha256_after"] = _file_sha256(database)
    except Exception as exc:
        result = {
            **common_result,
            "status": "committed_post_audit_failed",
            "error": transaction_error or _exception_text(exc),
        }
        if transaction_error is not None:
            result["observation_error"] = _exception_text(exc)
        return _persist_committed_result(journal, result)

    if transaction_error is not None:
        result = {
            **common_result,
            "status": "committed_post_audit_failed",
            "error": transaction_error,
        }
        return _persist_committed_result(journal, result)

    try:
        post_audit = audit_database(
            database_path=database,
            course_ids=normalized_course_ids,
            knowledge_root=knowledge_root,
        )
        exit_gate = _historical_exit_gate(
            audit=post_audit,
            expected_unique_references=expected_unique_references,
        )
    except Exception as exc:
        result = {
            **common_result,
            "status": "committed_post_audit_failed",
            "error": _exception_text(exc),
        }
        return _persist_committed_result(journal, result)
    if not exit_gate["passed"]:
        result = {
            **common_result,
            "status": "committed_post_audit_failed",
            "error": "post-commit audit exit gate failed",
            "post_audit": post_audit,
            "exit_gate": exit_gate,
        }
        return _persist_committed_result(journal, result)
    result = {
        **common_result,
        "status": "committed",
        "post_audit": post_audit,
        "exit_gate": exit_gate,
    }
    return _persist_committed_result(journal, result)


def create_consistent_backup(
    *,
    database_path: str | Path,
    backup_path: str | Path,
) -> dict[str, Any]:
    database = Path(database_path).resolve()
    backup = Path(backup_path).resolve()
    if not database.is_file():
        raise FileNotFoundError(f"Database does not exist: {database}")
    if backup.exists():
        raise FileExistsError(f"Backup already exists: {backup}")
    backup.parent.mkdir(parents=True, exist_ok=True)

    source = _open_connection(database, read_only=True)
    try:
        destination = sqlite3.connect(backup)
        try:
            source.backup(destination)
            destination.commit()
            integrity_row = destination.execute("PRAGMA integrity_check").fetchone()
            integrity_check = str(integrity_row[0] if integrity_row else "missing")
        finally:
            destination.close()
    finally:
        source.close()
    if integrity_check != "ok":
        raise RuntimeError(f"Backup integrity_check failed: {integrity_check}")
    return {
        "path": str(backup),
        "size": backup.stat().st_size,
        "sha256": _file_sha256(backup),
        "integrity_check": integrity_check,
        "method": "sqlite3.Connection.backup",
    }


def _build_operation_manifest(
    *,
    operation_id: str,
    occurred_at: str,
    course_ids: list[int],
    candidate_set_sha256: str,
    backup_sha256: str,
    records: list[dict[str, Any]],
) -> dict[str, Any]:
    canonical_records = [
        {
            "course_id": record["course_id"],
            "task_id": record["task_id"],
            "validation_log_id": record["validation_log_id"],
            "output_sha256": record["output_sha256"],
        }
        for record in sorted(records, key=lambda item: item["course_id"])
    ]
    return {
        "contract_version": OPERATION_MANIFEST_CONTRACT_VERSION,
        "operation_id": operation_id,
        "occurred_at": occurred_at,
        "course_ids": list(course_ids),
        "candidate_set_sha256": candidate_set_sha256,
        "backup_sha256": backup_sha256,
        "records": canonical_records,
    }


def _is_exact_int_list(value: Any, expected: list[int]) -> bool:
    return (
        type(value) is list
        and all(type(item) is int for item in value)
        and value == expected
    )


def _operation_manifest_has_exact_schema(
    manifest: Any,
    *,
    operation_id: str,
    course_ids: list[int],
    expected_candidate_set_sha256: str,
) -> bool:
    manifest_keys = {
        "contract_version",
        "operation_id",
        "occurred_at",
        "course_ids",
        "candidate_set_sha256",
        "backup_sha256",
        "records",
    }
    record_keys = {
        "course_id",
        "task_id",
        "validation_log_id",
        "output_sha256",
    }
    if (
        type(manifest) is not dict
        or set(manifest) != manifest_keys
        or manifest.get("contract_version")
        != OPERATION_MANIFEST_CONTRACT_VERSION
        or type(manifest.get("operation_id")) is not str
        or manifest.get("operation_id") != operation_id
        or not _is_canonical_utc_iso_timestamp(manifest.get("occurred_at"))
        or not _is_exact_int_list(manifest.get("course_ids"), course_ids)
        or manifest.get("candidate_set_sha256")
        != expected_candidate_set_sha256
        or not _is_sha256(manifest.get("candidate_set_sha256"))
        or not _is_sha256(manifest.get("backup_sha256"))
        or type(manifest.get("records")) is not list
        or len(manifest["records"]) != len(course_ids)
    ):
        return False
    records = manifest["records"]
    if any(
        type(record) is not dict
        or set(record) != record_keys
        or type(record.get("course_id")) is not int
        or type(record.get("task_id")) is not int
        or type(record.get("validation_log_id")) is not int
        or not _is_sha256(record.get("output_sha256"))
        for record in records
    ):
        return False
    return (
        [record["course_id"] for record in records] == course_ids
        and len({record["task_id"] for record in records}) == len(records)
        and len({record["validation_log_id"] for record in records})
        == len(records)
    )


def _load_validated_operation_manifest(
    *,
    journal_path: Path,
    operation_id: str,
    database_path: Path,
    course_ids: list[int],
    expected_unique_references: int,
    expected_candidate_set_sha256: str,
    database_manifest: Any,
) -> dict[str, Any]:
    error = "existing isolate operation journal is missing or inconsistent"
    try:
        journal = json.loads(journal_path.read_text(encoding="utf-8"))
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError(error) from exc
    committed_statuses = {
        "committed",
        "already_committed",
        "committed_post_audit_failed",
    }
    if (
        type(journal) is not dict
        or journal.get("contract_version") != ISOLATE_CONTRACT_VERSION
        or type(journal.get("operation_id")) is not str
        or journal.get("operation_id") != operation_id
        or type(journal.get("database_path")) is not str
        or journal.get("database_path") != str(database_path)
        or not _is_exact_int_list(journal.get("course_ids"), course_ids)
        or type(journal.get("expected_unique_references")) is not int
        or journal.get("expected_unique_references")
        != expected_unique_references
        or journal.get("expected_candidate_set_sha256")
        != expected_candidate_set_sha256
        or not _is_sha256(journal.get("expected_candidate_set_sha256"))
        or type(journal.get("status")) is not str
        or journal.get("status") not in committed_statuses
        or journal.get("committed") is not True
        or journal.get("rolled_back") is not False
    ):
        raise ValueError(error)
    manifest = journal.get("operation_manifest")
    if (
        not _operation_manifest_has_exact_schema(
            manifest,
            operation_id=operation_id,
            course_ids=course_ids,
            expected_candidate_set_sha256=expected_candidate_set_sha256,
        )
        or not _operation_manifest_has_exact_schema(
            database_manifest,
            operation_id=operation_id,
            course_ids=course_ids,
            expected_candidate_set_sha256=expected_candidate_set_sha256,
        )
        or manifest != database_manifest
    ):
        raise ValueError(error)
    return manifest


def _inspect_idempotent_operation(
    *,
    connection: sqlite3.Connection,
    backup_path: Path,
    course_ids: list[int],
    expected_unique_references: int,
    expected_candidate_set_sha256: str,
    operation_id: str,
) -> dict[str, Any] | None:
    candidates = _live_candidates(connection, course_ids)
    if len(candidates) != expected_unique_references:
        raise ValueError(
            "live candidate unique reference count mismatch: "
            f"expected {expected_unique_references}, got {len(candidates)}"
        )
    live_hash = _candidate_set_sha256(candidates)
    if live_hash != expected_candidate_set_sha256:
        raise ValueError(
            "live candidate set hash mismatch: "
            f"expected {expected_candidate_set_sha256}, got {live_hash}"
        )

    task_by_course = _task_by_course(connection, course_ids)
    requested_task_ids = set(task_by_course.values())
    task_rows = connection.execute(
        """
        SELECT id, result_course_id, generation_options
        FROM generation_task
        ORDER BY id
        """
    ).fetchall()
    course_by_task = {
        int(row["id"]): int(row["result_course_id"])
        for row in task_rows
        if row["result_course_id"] is not None
    }
    pointers_by_task: dict[int, Any] = {}
    pointer_key_tasks: set[int] = set()
    operation_task_ids: set[int] = set()
    for row in task_rows:
        task_id = int(row["id"])
        options = _safe_json_object(row["generation_options"])
        if options is None or "_evidence_meta" not in options:
            continue
        pointer_key_tasks.add(task_id)
        pointer = options.get("_evidence_meta")
        pointers_by_task[task_id] = pointer
        if isinstance(pointer, dict) and pointer.get("operation_id") == operation_id:
            operation_task_ids.add(task_id)

    log_rows = connection.execute(
        """
        SELECT
            id,
            task_id,
            agent_key,
            agent_name,
            status,
            input_data,
            output_data,
            summary,
            error_message,
            started_at,
            ended_at,
            created_at
        FROM agent_log
        WHERE agent_key = 'evidence_validation'
        ORDER BY id
        """
    ).fetchall()
    logs_by_task: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for row in log_rows:
        task_id = int(row["task_id"])
        record = {
            "row": row,
            "input": _safe_json_object(row["input_data"]),
            "output": _safe_json_object(row["output_data"]),
        }
        logs_by_task[task_id].append(record)
        if (
            isinstance(record["input"], dict)
            and record["input"].get("operation_id") == operation_id
        ) or (
            isinstance(record["output"], dict)
            and record["output"].get("operation_id") == operation_id
        ):
            operation_task_ids.add(task_id)

    requested_has_records = bool(
        requested_task_ids.intersection(pointer_key_tasks)
        or any(logs_by_task.get(task_id) for task_id in requested_task_ids)
    )
    if not operation_task_ids and not requested_has_records:
        return None
    if not operation_task_ids:
        raise ValueError("existing isolate records use a different operation_id")
    if any(task_id not in course_by_task for task_id in operation_task_ids):
        raise ValueError("existing isolate records are incomplete or inconsistent")
    operation_course_ids = {course_by_task[task_id] for task_id in operation_task_ids}
    if operation_course_ids != set(course_ids):
        raise ValueError(
            "existing isolate operation course set does not exactly match request"
        )

    candidates_by_course: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for candidate in candidates:
        for course_id in candidate["course_ids"]:
            slide_ids = sorted(
                slide_id
                for slide_id, candidate_course_id in candidate["occurrences"]
                if candidate_course_id == course_id
            )
            candidates_by_course[course_id].append(
                {
                    "chunk_id": candidate["chunk_id"],
                    "occurrence_count": len(slide_ids),
                    "slide_ids": slide_ids,
                }
            )

    records: list[dict[str, int]] = []
    manifest_records: list[dict[str, Any]] = []
    logged_backup_sha256s: set[str] = set()
    operation_occurred_ats: set[str] = set()
    for course_id in course_ids:
        task_id = task_by_course[course_id]
        task_logs = logs_by_task.get(task_id, [])
        pointer = pointers_by_task.get(task_id)
        if len(task_logs) != 1 or not isinstance(pointer, dict):
            raise ValueError("existing isolate records are incomplete or inconsistent")
        record = task_logs[0]
        row = record["row"]
        input_data = record["input"]
        output_data = record["output"]
        log_id = int(row["id"])
        input_keys = {
            "contract_version",
            "operation_id",
            "mode",
            "task_id",
            "course_id",
            "candidate_set_sha256",
            "backup_sha256",
            "occurred_at",
            "output_sha256",
        }
        output_keys = {
            "contract_version",
            "operation_id",
            "validation_status",
            "task_id",
            "course_id",
            "isolated_references",
            "similarity_backfill_used",
            "source_replacement_performed",
        }
        pointer_keys = {
            "contract_version",
            "operation_id",
            "status",
            "validation_log_id",
            "occurred_at",
            "output_sha256",
        }
        if (
            not isinstance(input_data, dict)
            or set(input_data) != input_keys
            or not isinstance(output_data, dict)
            or set(output_data) != output_keys
            or set(pointer) != pointer_keys
            or not _is_exact_int(row["id"], log_id)
            or not _is_exact_int(row["task_id"], task_id)
            or row["agent_key"] != "evidence_validation"
            or row["agent_name"] != "EvidenceValidator"
            or row["status"] != "success"
            or input_data.get("contract_version") != ISOLATE_CONTRACT_VERSION
            or input_data.get("operation_id") != operation_id
            or input_data.get("mode") != "historical_isolate"
            or not _is_exact_int(input_data.get("task_id"), task_id)
            or not _is_exact_int(input_data.get("course_id"), course_id)
            or input_data.get("candidate_set_sha256")
            != expected_candidate_set_sha256
            or not _is_sha256(input_data.get("backup_sha256"))
            or not _is_canonical_utc_iso_timestamp(input_data.get("occurred_at"))
            or not _is_sha256(input_data.get("output_sha256"))
            or output_data.get("contract_version") != ISOLATE_CONTRACT_VERSION
            or output_data.get("operation_id") != operation_id
            or output_data.get("validation_status") != "isolated"
            or not _is_exact_int(output_data.get("task_id"), task_id)
            or not _is_exact_int(output_data.get("course_id"), course_id)
            or output_data.get("similarity_backfill_used") is not False
            or output_data.get("source_replacement_performed") is not False
            or pointer.get("contract_version") != ISOLATE_CONTRACT_VERSION
            or pointer.get("operation_id") != operation_id
            or pointer.get("status") != "isolated"
            or not _is_exact_int(pointer.get("validation_log_id"), log_id)
            or pointer.get("occurred_at") != input_data.get("occurred_at")
            or pointer.get("output_sha256") != input_data.get("output_sha256")
            or not _isolation_references_match(
                output_data.get("isolated_references"),
                candidates_by_course[course_id],
            )
        ):
            raise ValueError("existing isolate records are incomplete or inconsistent")
        canonical_input = {key: input_data[key] for key in input_keys}
        canonical_output = {key: output_data[key] for key in output_keys}
        canonical_timestamp = input_data["occurred_at"]
        raw_output_text = row["output_data"]
        expected_summary = (
            "Phase6 historical evidence isolate: "
            f"{len(output_data['isolated_references'])} invalid references retained."
        )
        if (
            row["input_data"] != _json_text(canonical_input)
            or row["output_data"] != _json_text(canonical_output)
            or type(raw_output_text) is not str
            or _utf8_sha256(raw_output_text) != input_data["output_sha256"]
            or row["summary"] != expected_summary
            or row["error_message"] is not None
            or row["started_at"] != canonical_timestamp
            or row["ended_at"] != canonical_timestamp
            or row["created_at"] != canonical_timestamp
        ):
            raise ValueError("existing isolate records are incomplete or inconsistent")
        operation_occurred_ats.add(canonical_timestamp)
        logged_backup_sha256s.add(input_data["backup_sha256"])
        records.append(
            {
                "course_id": course_id,
                "task_id": task_id,
                "validation_log_id": log_id,
            }
        )
        manifest_records.append(
            {
                "course_id": course_id,
                "task_id": task_id,
                "validation_log_id": log_id,
                "output_sha256": input_data["output_sha256"],
            }
        )

    if len(logged_backup_sha256s) != 1 or len(operation_occurred_ats) != 1:
        raise ValueError("existing isolate records are incomplete or inconsistent")
    logged_backup_sha256 = next(iter(logged_backup_sha256s))
    if (
        not backup_path.is_file()
        or _file_sha256(backup_path) != logged_backup_sha256
    ):
        raise ValueError("existing isolate records are incomplete or inconsistent")
    operation_manifest = _build_operation_manifest(
        operation_id=operation_id,
        occurred_at=next(iter(operation_occurred_ats)),
        course_ids=course_ids,
        candidate_set_sha256=live_hash,
        backup_sha256=logged_backup_sha256,
        records=manifest_records,
    )

    return {
        "matched": True,
        "operation_id": operation_id,
        "course_ids": course_ids,
        "candidate_set_sha256": live_hash,
        "backup_sha256": logged_backup_sha256,
        "evidence_validation_records": records,
        "_operation_manifest": operation_manifest,
    }


def _isolation_references_match(
    raw_references: Any,
    expected_references: list[dict[str, Any]],
) -> bool:
    if not isinstance(raw_references, list):
        return False
    normalized: list[dict[str, Any]] = []
    for item in raw_references:
        if not isinstance(item, dict):
            return False
        if set(item) != {
            "chunk_id",
            "occurrence_count",
            "slide_ids",
            "reason",
            "original_reference_preserved",
            "replacement_chunk_id",
        }:
            return False
        chunk_id = item.get("chunk_id")
        occurrence_count = item.get("occurrence_count")
        slide_ids = item.get("slide_ids")
        reason = item.get("reason")
        if (
            type(chunk_id) is not str
            or type(occurrence_count) is not int
            or type(slide_ids) is not list
            or any(type(value) is not int for value in slide_ids)
            or type(reason) is not str
            or not reason.strip()
            or item.get("original_reference_preserved") is not True
            or item.get("replacement_chunk_id") is not None
        ):
            return False
        normalized.append(
            {
                "chunk_id": chunk_id,
                "occurrence_count": occurrence_count,
                "slide_ids": sorted(slide_ids),
            }
        )
    return sorted(normalized, key=lambda item: item["chunk_id"]) == sorted(
        expected_references,
        key=lambda item: item["chunk_id"],
    )


def _observe_existing_backup(backup_path: Path) -> dict[str, Any]:
    observation: dict[str, Any] = {
        "path": str(backup_path),
        "preserved": True,
        "exists": backup_path.is_file(),
    }
    if backup_path.is_file():
        observation.update(
            {
                "size": backup_path.stat().st_size,
                "sha256": _file_sha256(backup_path),
            }
        )
    return observation


def _commit_transaction(connection: sqlite3.Connection) -> None:
    connection.commit()


def _apply_isolate_transaction(
    *,
    database_path: Path,
    course_ids: list[int],
    expected_unique_references: int,
    expected_candidate_set_sha256: str,
    operation_id: str,
    occurred_at: str,
    backup_info: dict[str, Any],
    knowledge_root: str | Path,
) -> dict[str, Any]:
    connection = _open_connection(database_path, read_only=False)
    connection.isolation_level = None
    result: dict[str, Any] | None = None
    primary_exc: BaseException | None = None
    try:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("BEGIN IMMEDIATE")
        transaction_audit = audit_connection(
            connection=connection,
            database_path=database_path,
            course_ids=course_ids,
            knowledge_root=knowledge_root,
        )
        _assert_candidate_preconditions(
            audit=transaction_audit,
            expected_unique_references=expected_unique_references,
            expected_candidate_set_sha256=expected_candidate_set_sha256,
        )
        candidates = _live_candidates(connection, course_ids)
        if len(candidates) != expected_unique_references:
            raise ValueError(
                "candidate unique reference count mismatch inside transaction: "
                f"expected {expected_unique_references}, got {len(candidates)}"
            )
        live_hash = _candidate_set_sha256(candidates)
        if live_hash != expected_candidate_set_sha256:
            raise ValueError(
                "candidate set hash mismatch inside transaction: "
                f"expected {expected_candidate_set_sha256}, got {live_hash}"
            )

        task_by_course = _task_by_course(connection, course_ids)
        task_ids = sorted(task_by_course.values())
        _assert_not_previously_isolated(connection, task_ids)
        validation_logs_before = _validation_log_snapshot(connection)
        protected_before = _protected_snapshots(
            connection,
            course_ids=course_ids,
            task_ids=task_ids,
        )

        references_by_course: dict[int, list[dict[str, Any]]] = defaultdict(list)
        reason_by_chunk_id = {
            item["chunk_id"]: item["reason"]
            for item in transaction_audit["references"]
            if item.get("classification") == "isolate_candidate"
        }
        for candidate in candidates:
            for course_id in candidate["course_ids"]:
                course_slide_ids = [
                    slide_id
                    for slide_id, candidate_course_id in candidate["occurrences"]
                    if candidate_course_id == course_id
                ]
                references_by_course[course_id].append(
                    {
                        "chunk_id": candidate["chunk_id"],
                        "occurrence_count": len(course_slide_ids),
                        "slide_ids": sorted(course_slide_ids),
                        "reason": reason_by_chunk_id[candidate["chunk_id"]],
                        "original_reference_preserved": True,
                        "replacement_chunk_id": None,
                    }
                )

        evidence_records: list[dict[str, Any]] = []
        for course_id in course_ids:
            task_id = task_by_course[course_id]
            isolated_references = references_by_course[course_id]
            output_data = {
                "contract_version": ISOLATE_CONTRACT_VERSION,
                "operation_id": operation_id,
                "validation_status": "isolated",
                "task_id": task_id,
                "course_id": course_id,
                "isolated_references": isolated_references,
                "similarity_backfill_used": False,
                "source_replacement_performed": False,
            }
            output_text = _json_text(output_data)
            output_sha256 = _utf8_sha256(output_text)
            input_data = {
                "contract_version": ISOLATE_CONTRACT_VERSION,
                "operation_id": operation_id,
                "mode": "historical_isolate",
                "task_id": task_id,
                "course_id": course_id,
                "candidate_set_sha256": expected_candidate_set_sha256,
                "backup_sha256": backup_info["sha256"],
                "occurred_at": occurred_at,
                "output_sha256": output_sha256,
            }
            summary = (
                "Phase6 historical evidence isolate: "
                f"{len(isolated_references)} invalid references retained."
            )
            evidence_records.append(
                {
                    "course_id": course_id,
                    "task_id": task_id,
                    "input_data": input_data,
                    "output_data": output_data,
                    "output_text": output_text,
                    "output_sha256": output_sha256,
                    "summary": summary,
                    "occurred_at": occurred_at,
                    "generation_options": _generation_options(connection, task_id),
                }
            )

        inserted_logs: list[dict[str, int]] = []
        for record in evidence_records:
            cursor = connection.execute(
                """
                INSERT INTO agent_log (
                    task_id,
                    agent_key,
                    agent_name,
                    status,
                    input_data,
                    output_data,
                    summary,
                    error_message,
                    started_at,
                    ended_at,
                    created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?, ?, ?)
                """,
                (
                    record["task_id"],
                    "evidence_validation",
                    "EvidenceValidator",
                    "success",
                    _json_text(record["input_data"]),
                    record["output_text"],
                    record["summary"],
                    record["occurred_at"],
                    record["occurred_at"],
                    record["occurred_at"],
                ),
            )
            log_id = int(cursor.lastrowid)
            inserted_logs.append(
                {
                    "course_id": record["course_id"],
                    "task_id": record["task_id"],
                    "validation_log_id": log_id,
                }
            )

        for record, inserted_log in zip(evidence_records, inserted_logs, strict=True):
            options = record["generation_options"]
            options["_evidence_meta"] = {
                "contract_version": ISOLATE_CONTRACT_VERSION,
                "operation_id": operation_id,
                "status": "isolated",
                "validation_log_id": inserted_log["validation_log_id"],
                "occurred_at": record["occurred_at"],
                "output_sha256": record["output_sha256"],
            }
            connection.execute(
                "UPDATE generation_task SET generation_options = ? WHERE id = ?",
                (_json_text(options), record["task_id"]),
            )

        protected_after = _protected_snapshots(
            connection,
            course_ids=course_ids,
            task_ids=task_ids,
        )
        if protected_after != protected_before:
            raise RuntimeError("protected Course, CourseSlide, or original AgentLog rows changed")
        _validate_inserted_records(
            connection,
            inserted_logs=inserted_logs,
            canonical_records=evidence_records,
            validation_logs_before=validation_logs_before,
        )
        precommit_audit = audit_connection(
            connection=connection,
            database_path=database_path,
            course_ids=course_ids,
            knowledge_root=knowledge_root,
        )
        precommit_exit_gate = _historical_exit_gate(
            audit=precommit_audit,
            expected_unique_references=expected_unique_references,
        )
        if not precommit_exit_gate["passed"]:
            result = {
                "transaction_mode": "BEGIN IMMEDIATE",
                "commit_performed": False,
                "committed": False,
                "rolled_back": True,
                "inserted_evidence_validation_logs": [],
                "updated_evidence_meta_pointers": 0,
                "protected_rows_unchanged": True,
                "isolated_unique_references": len(candidates),
                "isolated_occurrences": sum(
                    item["occurrence_count"] for item in candidates
                ),
                "precommit_audit": precommit_audit,
                "precommit_exit_gate": precommit_exit_gate,
            }
            try:
                connection.rollback()
            except Exception as exc:
                if connection.in_transaction:
                    raise
                _append_resource_error(result, exc)
            return result

        operation_manifest = _build_operation_manifest(
            operation_id=operation_id,
            occurred_at=occurred_at,
            course_ids=course_ids,
            candidate_set_sha256=expected_candidate_set_sha256,
            backup_sha256=backup_info["sha256"],
            records=[
                {
                    "course_id": inserted_log["course_id"],
                    "task_id": inserted_log["task_id"],
                    "validation_log_id": inserted_log["validation_log_id"],
                    "output_sha256": canonical["output_sha256"],
                }
                for canonical, inserted_log in zip(
                    evidence_records,
                    inserted_logs,
                    strict=True,
                )
            ],
        )
        commit_error: str | None = None
        try:
            _commit_transaction(connection)
        except Exception as exc:
            if connection.in_transaction:
                raise
            commit_error = _exception_text(exc)
        result = {
            "transaction_mode": "BEGIN IMMEDIATE",
            "commit_performed": True,
            "committed": True,
            "rolled_back": False,
            "inserted_evidence_validation_logs": inserted_logs,
            "updated_evidence_meta_pointers": len(inserted_logs),
            "protected_rows_unchanged": True,
            "isolated_unique_references": len(candidates),
            "isolated_occurrences": sum(item["occurrence_count"] for item in candidates),
            "precommit_audit": precommit_audit,
            "precommit_exit_gate": precommit_exit_gate,
            "_operation_manifest": operation_manifest,
        }
        if commit_error is not None:
            result["commit_error"] = commit_error
        return result
    except Exception as exc:
        primary_exc = exc
        if connection.in_transaction:
            try:
                connection.rollback()
            except Exception as rollback_exc:
                exc.add_note(
                    "transaction rollback failed: "
                    f"{_exception_text(rollback_exc)}"
                )
        raise
    finally:
        try:
            connection.close()
        except Exception as close_exc:
            if primary_exc is not None:
                primary_exc.add_note(
                    "transaction connection close failed: "
                    f"{_exception_text(close_exc)}"
                )
            elif result is not None:
                _append_resource_error(result, close_exc)
            else:
                raise


def _assert_candidate_preconditions(
    *,
    audit: dict[str, Any],
    expected_unique_references: int,
    expected_candidate_set_sha256: str,
) -> None:
    summary = audit["summary"]
    if summary["unique_references"] != expected_unique_references:
        raise ValueError(
            "candidate unique reference count mismatch: "
            f"expected {expected_unique_references}, got {summary['unique_references']}"
        )
    if summary.get("verified") or summary.get("isolated") or summary.get("unclassified"):
        raise ValueError("candidate set is not exclusively isolate candidates")
    if summary["isolate_candidates"] != expected_unique_references:
        raise ValueError("candidate set is not exclusively isolate candidates")
    if audit["candidate_set_sha256"] != expected_candidate_set_sha256:
        raise ValueError(
            "candidate set hash mismatch: "
            f"expected {expected_candidate_set_sha256}, got {audit['candidate_set_sha256']}"
        )


def _live_candidates(
    connection: sqlite3.Connection,
    course_ids: list[int],
) -> list[dict[str, Any]]:
    placeholders = ",".join("?" for _ in course_ids)
    rows = connection.execute(
        f"""
        SELECT cs.id AS slide_id, cs.course_id AS course_id, CAST(c.value AS TEXT) AS chunk_id
        FROM course_slide AS cs
        JOIN json_each(
            CASE WHEN json_valid(cs.used_chunk_ids) THEN cs.used_chunk_ids ELSE '[]' END
        ) AS c
        WHERE cs.course_id IN ({placeholders})
          AND CAST(c.value AS TEXT) LIKE 'knowledge://%'
        ORDER BY cs.course_id, cs.id, chunk_id
        """,
        course_ids,
    ).fetchall()
    grouped: dict[str, list[tuple[int, int]]] = defaultdict(list)
    for row in rows:
        grouped[str(row["chunk_id"])].append(
            (int(row["slide_id"]), int(row["course_id"]))
        )
    return [
        {
            "chunk_id": chunk_id,
            "course_ids": sorted({course_id for _, course_id in occurrences}),
            "occurrence_count": len(occurrences),
            "slide_ids": sorted({slide_id for slide_id, _ in occurrences}),
            "occurrences": occurrences,
        }
        for chunk_id, occurrences in sorted(grouped.items())
    ]


def _candidate_set_sha256(candidates: list[dict[str, Any]]) -> str:
    payload = [
        {
            "chunk_id": item["chunk_id"],
            "course_ids": item["course_ids"],
            "occurrence_count": item["occurrence_count"],
            "slide_ids": item["slide_ids"],
        }
        for item in candidates
    ]
    canonical = json.dumps(
        payload,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _task_by_course(
    connection: sqlite3.Connection,
    course_ids: list[int],
) -> dict[int, int]:
    placeholders = ",".join("?" for _ in course_ids)
    rows = connection.execute(
        f"""
        SELECT id, result_course_id
        FROM generation_task
        WHERE result_course_id IN ({placeholders})
        ORDER BY id
        """,
        course_ids,
    ).fetchall()
    grouped: dict[int, list[int]] = defaultdict(list)
    for row in rows:
        grouped[int(row["result_course_id"])].append(int(row["id"]))
    for course_id in course_ids:
        if len(grouped[course_id]) != 1:
            raise ValueError(
                f"course {course_id} must map to exactly one generation task; "
                f"found {len(grouped[course_id])}"
            )
    return {course_id: grouped[course_id][0] for course_id in course_ids}


def _assert_not_previously_isolated(
    connection: sqlite3.Connection,
    task_ids: list[int],
) -> None:
    placeholders = ",".join("?" for _ in task_ids)
    existing_logs = connection.execute(
        f"""
        SELECT COUNT(*)
        FROM agent_log
        WHERE task_id IN ({placeholders})
          AND agent_key = 'evidence_validation'
        """,
        task_ids,
    ).fetchone()[0]
    if int(existing_logs) != 0:
        raise ValueError("evidence_validation log already exists for isolate scope")
    for task_id in task_ids:
        if "_evidence_meta" in _generation_options(connection, task_id):
            raise ValueError(f"task {task_id} already has an _evidence_meta pointer")


def _protected_snapshots(
    connection: sqlite3.Connection,
    *,
    course_ids: list[int],
    task_ids: list[int],
) -> dict[str, list[tuple[Any, ...]]]:
    course_placeholders = ",".join("?" for _ in course_ids)
    task_placeholders = ",".join("?" for _ in task_ids)
    courses = connection.execute(
        f"SELECT * FROM course WHERE id IN ({course_placeholders}) ORDER BY id",
        course_ids,
    ).fetchall()
    slides = connection.execute(
        f"SELECT * FROM course_slide WHERE course_id IN ({course_placeholders}) ORDER BY id",
        course_ids,
    ).fetchall()
    original_logs = connection.execute(
        f"""
        SELECT * FROM agent_log
        WHERE task_id IN ({task_placeholders})
          AND agent_key != 'evidence_validation'
        ORDER BY id
        """,
        task_ids,
    ).fetchall()
    return {
        "course": [tuple(row) for row in courses],
        "course_slide": [tuple(row) for row in slides],
        "original_agent_log": [tuple(row) for row in original_logs],
    }


def _generation_options(connection: sqlite3.Connection, task_id: int) -> dict[str, Any]:
    row = connection.execute(
        "SELECT generation_options FROM generation_task WHERE id = ?",
        (task_id,),
    ).fetchone()
    if row is None:
        raise ValueError(f"generation task does not exist: {task_id}")
    try:
        options = json.loads(row["generation_options"] or "{}")
    except json.JSONDecodeError as exc:
        raise ValueError(f"generation task {task_id} options are invalid JSON") from exc
    if not isinstance(options, dict):
        raise ValueError(f"generation task {task_id} options must be a JSON object")
    return options


def _safe_json_object(value: Any) -> dict[str, Any] | None:
    try:
        parsed = json.loads(value or "{}")
    except (json.JSONDecodeError, TypeError):
        return None
    return parsed if isinstance(parsed, dict) else None


def _is_sha256(value: Any) -> bool:
    return (
        type(value) is str
        and len(value) == 64
        and all(character in "0123456789abcdef" for character in value)
    )


def _is_exact_int(value: Any, expected: int) -> bool:
    return type(value) is int and value == expected


def _is_canonical_utc_iso_timestamp(value: Any) -> bool:
    if type(value) is not str:
        return False
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return False
    return (
        parsed.tzinfo is not None
        and parsed.utcoffset() == timezone.utc.utcoffset(parsed)
        and parsed.astimezone(timezone.utc).isoformat() == value
    )


def _validate_inserted_records(
    connection: sqlite3.Connection,
    *,
    inserted_logs: list[dict[str, int]],
    canonical_records: list[dict[str, Any]],
    validation_logs_before: dict[int, tuple[Any, ...]],
) -> None:
    expected_log_ids = sorted(item["validation_log_id"] for item in inserted_logs)
    validation_log_ids_before = sorted(validation_logs_before)
    if set(validation_log_ids_before).intersection(expected_log_ids):
        raise RuntimeError("exact validation log set mismatch")
    validation_logs_after = _validation_log_snapshot(connection)
    if sorted(validation_logs_after) != sorted(
        [*validation_log_ids_before, *expected_log_ids]
    ):
        raise RuntimeError("exact validation log set mismatch")
    if any(
        validation_logs_after[log_id] != row
        for log_id, row in validation_logs_before.items()
    ):
        raise RuntimeError("preexisting validation log row changed")

    task_ids = sorted({item["task_id"] for item in inserted_logs})
    placeholders = ",".join("?" for _ in task_ids)
    actual_log_ids = [
        int(row["id"])
        for row in connection.execute(
            f"""
            SELECT id
            FROM agent_log
            WHERE task_id IN ({placeholders})
              AND agent_key = 'evidence_validation'
            ORDER BY id
            """,
            task_ids,
        ).fetchall()
    ]
    if actual_log_ids != expected_log_ids:
        raise RuntimeError("exact validation log set mismatch")

    if len(canonical_records) != len(inserted_logs):
        raise RuntimeError("canonical isolate record mismatch")
    for item, canonical in zip(inserted_logs, canonical_records, strict=True):
        log = connection.execute(
            """
            SELECT
                id,
                task_id,
                agent_key,
                agent_name,
                status,
                input_data,
                output_data,
                summary,
                error_message,
                started_at,
                ended_at,
                created_at
            FROM agent_log
            WHERE id = ?
            """,
            (item["validation_log_id"],),
        ).fetchone()
        if log is None:
            raise RuntimeError("inserted evidence_validation log is missing")
        expected_log = (
            item["validation_log_id"],
            canonical["task_id"],
            "evidence_validation",
            "EvidenceValidator",
            "success",
            _json_text(canonical["input_data"]),
            _json_text(canonical["output_data"]),
            canonical["summary"],
            None,
            canonical["occurred_at"],
            canonical["occurred_at"],
            canonical["occurred_at"],
        )
        options_row = connection.execute(
            "SELECT generation_options FROM generation_task WHERE id = ?",
            (canonical["task_id"],),
        ).fetchone()
        options = (
            _safe_json_object(options_row["generation_options"])
            if options_row is not None
            else None
        )
        pointer = options.get("_evidence_meta") if options is not None else None
        canonical_occurred_at = canonical["occurred_at"]
        canonical_output_sha256 = canonical["output_sha256"]
        raw_output_text = log["output_data"]
        binding_is_valid = (
            canonical["input_data"].get("occurred_at") == canonical_occurred_at
            and canonical["input_data"].get("output_sha256")
            == canonical_output_sha256
            and _is_canonical_utc_iso_timestamp(canonical_occurred_at)
            and _is_sha256(canonical_output_sha256)
            and isinstance(pointer, dict)
            and pointer.get("occurred_at") == canonical_occurred_at
            and pointer.get("output_sha256") == canonical_output_sha256
            and log["started_at"] == canonical_occurred_at
            and log["ended_at"] == canonical_occurred_at
            and log["created_at"] == canonical_occurred_at
            and type(raw_output_text) is str
            and raw_output_text == canonical["output_text"]
            and _utf8_sha256(raw_output_text) == canonical_output_sha256
        )
        if (
            tuple(log) != expected_log
            or options_row is None
            or options_row["generation_options"]
            != _json_text(canonical["generation_options"])
            or not binding_is_valid
        ):
            raise RuntimeError("canonical isolate record mismatch")


def _validation_log_snapshot(
    connection: sqlite3.Connection,
) -> dict[int, tuple[Any, ...]]:
    return {
        int(row["id"]): tuple(row)
        for row in connection.execute(
            """
            SELECT *
            FROM agent_log
            WHERE agent_key = 'evidence_validation'
            ORDER BY id
            """
        ).fetchall()
    }


def _historical_exit_gate(
    *,
    audit: dict[str, Any],
    expected_unique_references: int,
) -> dict[str, Any]:
    summary = audit["summary"]
    passed = (
        summary["unique_references"] == expected_unique_references
        and summary["verified"] + summary["isolated"] == expected_unique_references
        and summary["isolate_candidates"] == 0
        and summary["unclassified"] == 0
    )
    return {
        "passed": passed,
        "summary": summary,
        "rule": "all historical references must be verified or isolated",
    }


def _open_connection(path: Path, *, read_only: bool) -> sqlite3.Connection:
    uri_path = quote(path.as_posix(), safe="/:")
    mode = "ro" if read_only else "rw"
    connection = sqlite3.connect(f"file:{uri_path}?mode={mode}", uri=True)
    if read_only:
        connection.execute("PRAGMA query_only = ON")
    connection.row_factory = sqlite3.Row
    return connection


def _file_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        for block in iter(lambda: file.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _utf8_sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _json_text(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def _write_json_atomic(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f"{path.name}.tmp-{os.getpid()}")
    temporary.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True),
        encoding="utf-8",
    )
    temporary.replace(path)


def _exception_text(exc: BaseException) -> str:
    return str(exc).strip() or type(exc).__name__


def _append_resource_error(result: dict[str, Any], exc: BaseException) -> None:
    resource_error = _exception_text(exc)
    if result.get("resource_error"):
        result["resource_error"] = (
            f"{result['resource_error']}; {resource_error}"
        )
    else:
        result["resource_error"] = resource_error


def _persist_committed_result(
    journal_path: Path,
    result: dict[str, Any],
) -> dict[str, Any]:
    try:
        _write_json_atomic(journal_path, result)
    except Exception as exc:
        journal_error = _exception_text(exc)
        fallback = {**result}
        if fallback.get("status") != "committed_post_audit_failed":
            fallback["status"] = "committed_post_audit_failed"
        if fallback.get("error"):
            fallback["journal_error"] = journal_error
        else:
            fallback["error"] = journal_error
        return fallback
    return result


def _persist_rolled_back_result(
    journal_path: Path,
    result: dict[str, Any],
) -> dict[str, Any]:
    try:
        _write_json_atomic(journal_path, result)
    except Exception as exc:
        return {
            **result,
            "journal_error": _exception_text(exc),
        }
    return result


def _parse_course_ids(value: str) -> list[int]:
    return [int(item.strip()) for item in value.split(",") if item.strip()]


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Backup and atomically isolate approved Phase6 historical citations."
    )
    parser.add_argument("--database", required=True, type=Path)
    parser.add_argument("--course-ids", required=True, type=_parse_course_ids)
    parser.add_argument("--knowledge-root", required=True, type=Path)
    parser.add_argument("--expected-unique-references", required=True, type=int)
    parser.add_argument("--expected-candidate-set-sha256", required=True)
    parser.add_argument("--backup", required=True, type=Path)
    parser.add_argument("--journal", required=True, type=Path)
    parser.add_argument("--operation-id", required=True)
    args = parser.parse_args()
    result = execute_isolate(
        database_path=args.database,
        course_ids=args.course_ids,
        knowledge_root=args.knowledge_root,
        expected_unique_references=args.expected_unique_references,
        expected_candidate_set_sha256=args.expected_candidate_set_sha256,
        backup_path=args.backup,
        journal_path=args.journal,
        operation_id=args.operation_id,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
