import argparse
import hashlib
import json
import sqlite3
from collections import defaultdict
from pathlib import Path
from typing import Any
from urllib.parse import quote

from pydantic import ValidationError

from app.schemas.knowledge_evidence import KnowledgeEvidenceBundle
from app.services.evidence_validator import EvidenceValidator
from app.services.markdown_knowledge_service import MarkdownKnowledgeBase


def audit_database(
    *,
    database_path: str | Path,
    course_ids: list[int],
    knowledge_root: str | Path,
) -> dict[str, Any]:
    database = Path(database_path).resolve()
    if not database.is_file():
        raise FileNotFoundError(f"Database does not exist: {database}")
    normalized_course_ids = sorted({int(course_id) for course_id in course_ids})
    if not normalized_course_ids:
        raise ValueError("At least one course id is required")

    connection = _open_read_only(database)
    try:
        return audit_connection(
            connection=connection,
            database_path=database,
            course_ids=normalized_course_ids,
            knowledge_root=knowledge_root,
        )
    finally:
        connection.close()


def audit_connection(
    *,
    connection: sqlite3.Connection,
    database_path: str | Path,
    course_ids: list[int],
    knowledge_root: str | Path,
) -> dict[str, Any]:
    database = Path(database_path).resolve()
    normalized_course_ids = sorted({int(course_id) for course_id in course_ids})
    if not normalized_course_ids:
        raise ValueError("At least one course id is required")
    occurrences = _citation_occurrences(connection, normalized_course_ids)
    bundles_by_course = _evidence_bundles(connection, normalized_course_ids)
    isolated_by_course = _isolated_references(connection, normalized_course_ids)
    current_chunks = {
        chunk.chunk_id: chunk
        for chunk in MarkdownKnowledgeBase(root_path=knowledge_root).list_chunks()
    }
    validator = EvidenceValidator()
    grouped: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for occurrence in occurrences:
        grouped[occurrence["chunk_id"]].append(occurrence)

    references: list[dict[str, Any]] = []
    for chunk_id in sorted(grouped):
        citation_occurrences = grouped[chunk_id]
        course_id_set = sorted({item["course_id"] for item in citation_occurrences})
        verified_course_ids: list[int] = []
        isolated_course_ids: list[int] = []
        verification_reasons: list[str] = []
        for course_id in course_id_set:
            verified, reasons = _course_citation_verified(
                chunk_id=chunk_id,
                bundles=bundles_by_course.get(course_id, []),
                validator=validator,
            )
            if verified:
                verified_course_ids.append(course_id)
            elif _isolation_record_matches(
                isolated_by_course.get(course_id, {}).get(chunk_id),
                citation_occurrences=[
                    item
                    for item in citation_occurrences
                    if item["course_id"] == course_id
                ],
            ):
                isolated_course_ids.append(course_id)
            else:
                verification_reasons.extend(reasons)

        current_chunk = current_chunks.get(chunk_id)
        if current_chunk is None:
            current_resolution = "missing"
        else:
            current_resolution = current_chunk.verification_status
        all_occurrences_verified = verified_course_ids == course_id_set
        all_occurrences_resolved = sorted(
            [*verified_course_ids, *isolated_course_ids]
        ) == course_id_set
        if all_occurrences_verified:
            classification = "verified"
            reason = "immutable_evidence_bundle_verified"
        elif all_occurrences_resolved and isolated_course_ids:
            classification = "isolated"
            reason = "historical_reference_isolated"
        else:
            classification = "isolate_candidate"
            if current_chunk is None:
                verification_reasons.append("chunk_id_not_resolvable")
            else:
                verification_reasons.append("missing_immutable_evidence_snapshot")
            reason = ",".join(_dedupe(verification_reasons))

        references.append(
            {
                "chunk_id": chunk_id,
                "classification": classification,
                "reason": reason,
                "occurrence_count": len(citation_occurrences),
                "course_ids": course_id_set,
                "slide_ids": sorted({item["slide_id"] for item in citation_occurrences}),
                "verified_course_ids": verified_course_ids,
                "isolated_course_ids": isolated_course_ids,
                "current_resolution": current_resolution,
            }
        )

    verified_count = sum(item["classification"] == "verified" for item in references)
    isolated_count = sum(item["classification"] == "isolated" for item in references)
    isolate_count = sum(
        item["classification"] == "isolate_candidate" for item in references
    )
    candidate_set_sha256 = _candidate_set_sha256(references)
    return {
        "dry_run": True,
        "database_writes": False,
        "database_path": str(database),
        "course_ids": normalized_course_ids,
        "candidate_set_sha256": candidate_set_sha256,
        "summary": {
            "citation_occurrences": len(occurrences),
            "unique_references": len(references),
            "verified": verified_count,
            "isolated": isolated_count,
            "isolate_candidates": isolate_count,
            "unclassified": (
                len(references) - verified_count - isolated_count - isolate_count
            ),
        },
        "references": references,
    }


def _open_read_only(database_path: Path) -> sqlite3.Connection:
    uri_path = quote(database_path.as_posix(), safe="/:")
    connection = sqlite3.connect(f"file:{uri_path}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only = ON")
    return connection


def _citation_occurrences(
    connection: sqlite3.Connection,
    course_ids: list[int],
) -> list[dict[str, Any]]:
    placeholders = ",".join("?" for _ in course_ids)
    rows = connection.execute(
        f"""
        SELECT
            cs.id AS slide_id,
            cs.course_id AS course_id,
            CAST(citation.value AS TEXT) AS chunk_id
        FROM course_slide AS cs
        JOIN json_each(
            CASE
                WHEN json_valid(cs.used_chunk_ids) THEN cs.used_chunk_ids
                ELSE '[]'
            END
        ) AS citation
        WHERE cs.course_id IN ({placeholders})
          AND CAST(citation.value AS TEXT) LIKE 'knowledge://%'
        ORDER BY cs.course_id, cs.id, chunk_id
        """,
        course_ids,
    ).fetchall()
    return [
        {
            "slide_id": int(row["slide_id"]),
            "course_id": int(row["course_id"]),
            "chunk_id": str(row["chunk_id"]),
        }
        for row in rows
    ]


def _evidence_bundles(
    connection: sqlite3.Connection,
    course_ids: list[int],
) -> dict[int, list[KnowledgeEvidenceBundle]]:
    placeholders = ",".join("?" for _ in course_ids)
    rows = connection.execute(
        f"""
        SELECT gt.result_course_id AS course_id, al.output_data AS output_data
        FROM generation_task AS gt
        JOIN agent_log AS al ON al.task_id = gt.id
        WHERE gt.result_course_id IN ({placeholders})
          AND al.agent_key = 'course_generation'
        ORDER BY gt.id, al.id
        """,
        course_ids,
    ).fetchall()
    result: dict[int, list[KnowledgeEvidenceBundle]] = defaultdict(list)
    for row in rows:
        try:
            output = json.loads(row["output_data"] or "{}")
            bundle_raw = output.get("evidence_bundle") if isinstance(output, dict) else None
            if bundle_raw is None:
                continue
            bundle = KnowledgeEvidenceBundle.model_validate(bundle_raw)
        except (json.JSONDecodeError, TypeError, ValidationError):
            continue
        result[int(row["course_id"])].append(bundle)
    return result


def _isolated_references(
    connection: sqlite3.Connection,
    course_ids: list[int],
) -> dict[int, dict[str, dict[str, Any]]]:
    placeholders = ",".join("?" for _ in course_ids)
    task_rows = connection.execute(
        f"""
        SELECT id, result_course_id, generation_options
        FROM generation_task
        WHERE result_course_id IN ({placeholders})
        ORDER BY id
        """,
        course_ids,
    ).fetchall()
    isolated: dict[int, dict[str, dict[str, Any]]] = defaultdict(dict)
    for task_row in task_rows:
        try:
            options = json.loads(task_row["generation_options"] or "{}")
            pointer = options.get("_evidence_meta") if isinstance(options, dict) else None
            if not isinstance(pointer, dict):
                continue
            log_id = int(pointer.get("validation_log_id"))
            operation_id = str(pointer.get("operation_id") or "")
            if (
                pointer.get("contract_version") != "phase6.isolate.v1"
                or pointer.get("status") != "isolated"
                or not operation_id
                or log_id < 1
            ):
                continue
        except (TypeError, ValueError, json.JSONDecodeError):
            continue
        log_row = connection.execute(
            """
            SELECT task_id, agent_key, status, output_data
            FROM agent_log
            WHERE id = ?
            """,
            (log_id,),
        ).fetchone()
        if (
            log_row is None
            or int(log_row["task_id"]) != int(task_row["id"])
            or log_row["agent_key"] != "evidence_validation"
            or log_row["status"] != "success"
        ):
            continue
        try:
            output = json.loads(log_row["output_data"] or "{}")
        except json.JSONDecodeError:
            continue
        if (
            not isinstance(output, dict)
            or output.get("contract_version") != "phase6.isolate.v1"
            or output.get("validation_status") != "isolated"
            or output.get("operation_id") != operation_id
            or int(output.get("task_id") or 0) != int(task_row["id"])
            or int(output.get("course_id") or 0) != int(task_row["result_course_id"])
        ):
            continue
        references = output.get("isolated_references")
        if not isinstance(references, list):
            continue
        course_id = int(task_row["result_course_id"])
        for item in references:
            if not isinstance(item, dict):
                continue
            chunk_id = str(item.get("chunk_id") or "")
            if not chunk_id.startswith("knowledge://") or chunk_id in isolated[course_id]:
                continue
            isolated[course_id][chunk_id] = item
    return isolated


def _isolation_record_matches(
    record: dict[str, Any] | None,
    *,
    citation_occurrences: list[dict[str, Any]],
) -> bool:
    if not isinstance(record, dict) or not citation_occurrences:
        return False
    try:
        occurrence_count = int(record.get("occurrence_count"))
        slide_ids = sorted({int(item) for item in record.get("slide_ids") or []})
    except (TypeError, ValueError):
        return False
    expected_slide_ids = sorted({item["slide_id"] for item in citation_occurrences})
    return (
        occurrence_count == len(citation_occurrences)
        and slide_ids == expected_slide_ids
        and record.get("original_reference_preserved") is True
        and record.get("replacement_chunk_id") is None
        and bool(str(record.get("reason") or "").strip())
    )


def _course_citation_verified(
    *,
    chunk_id: str,
    bundles: list[KnowledgeEvidenceBundle],
    validator: EvidenceValidator,
) -> tuple[bool, list[str]]:
    reasons: list[str] = []
    for bundle in bundles:
        for snapshot in bundle.used_chunks:
            if snapshot.chunk_id != chunk_id:
                continue
            citation = validator.verify_citation(
                {
                    "chunk_id": snapshot.chunk_id,
                    "chunk_version": snapshot.chunk_version,
                    "title": snapshot.heading,
                    "source_path": snapshot.source_path,
                },
                evidence_bundle=bundle,
            )
            if citation.verification_status == "verified":
                return True, []
            reasons.extend(citation.verification_reasons)
    if not reasons:
        reasons.append("missing_immutable_evidence_snapshot")
    return False, _dedupe(reasons)


def _candidate_set_sha256(references: list[dict[str, Any]]) -> str:
    candidates = [
        {
            "chunk_id": item["chunk_id"],
            "course_ids": item["course_ids"],
            "occurrence_count": item["occurrence_count"],
            "slide_ids": item["slide_ids"],
        }
        for item in references
        if item.get("classification") == "isolate_candidate"
    ]
    canonical = json.dumps(
        candidates,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _dedupe(values: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        normalized = str(value).strip()
        if not normalized or normalized in seen:
            continue
        result.append(normalized)
        seen.add(normalized)
    return result


def _parse_course_ids(value: str) -> list[int]:
    return [int(item.strip()) for item in value.split(",") if item.strip()]


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Read-only Phase6 historical evidence audit dry-run."
    )
    parser.add_argument("--database", required=True, type=Path)
    parser.add_argument("--course-ids", required=True, type=_parse_course_ids)
    parser.add_argument("--knowledge-root", required=True, type=Path)
    args = parser.parse_args()
    result = audit_database(
        database_path=args.database,
        course_ids=args.course_ids,
        knowledge_root=args.knowledge_root,
    )
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
