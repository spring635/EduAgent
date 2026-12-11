import hashlib
import json
import sqlite3

import pytest

from app.services.evidence_validator import EvidenceValidator
from app.services.knowledge_evidence_identity import compute_chunk_version
from app.services.knowledge_evidence_identity import compute_content_sha256
from app.services.markdown_knowledge_service import MarkdownKnowledgeBase
from app.services.markdown_knowledge_service import PARSER_VERSION
from scripts.phase6_evidence_audit import audit_database


def _canonical_sha256(value) -> str:
    canonical = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _verified_knowledge_base(root):
    source = "# RAG\n\n## Grounding\n\nAlways cite retrieved evidence.\n"
    (root / "rag.md").write_text(source, encoding="utf-8")
    (root / "manifest.json").write_text(
        json.dumps(
            {
                "contract_version": "phase6.evidence.v1",
                "knowledge_base_id": "test-rag-kb",
                "manifest_version": "test-rag-kb-v1",
                "parser_version": PARSER_VERSION,
                "sources": [
                    {
                        "source_path": "rag.md",
                        "source_version": "rag-source-v1",
                        "source_sha256": compute_content_sha256(source),
                    }
                ],
            }
        ),
        encoding="utf-8",
    )
    knowledge_base = MarkdownKnowledgeBase(root_path=root)
    chunk = knowledge_base.search(query="retrieved evidence", top_k=1).retrieved_chunks[0]
    return knowledge_base, chunk


def _internally_consistent_forged_bundle(knowledge_base, canonical):
    validator = EvidenceValidator(knowledge_base=knowledge_base)
    bundle = validator.build_bundle(
        retrieval={
            "knowledge_base_id": "test-rag-kb",
            "knowledge_base_version": "test-rag-kb-v1",
            "manifest_status": "verified",
            "query": "grounding",
            "knowledge_insufficient": False,
        },
        used_chunks=[canonical],
    ).model_dump(mode="json")
    snapshot = bundle["used_chunks"][0]
    snapshot["chunk_id"] = "knowledge://rag.md#forged-pre-fix"
    snapshot["content"] = "Forged but internally hash-consistent evidence."
    snapshot["excerpt"] = snapshot["content"]
    snapshot["content_sha256"] = compute_content_sha256(snapshot["content"])
    snapshot["chunk_version"] = compute_chunk_version(
        chunk_id=snapshot["chunk_id"],
        parser_version=snapshot["parser_version"],
        source_version=snapshot["source_version"],
        content_sha256=snapshot["content_sha256"],
    )
    snapshot_payload = dict(snapshot)
    snapshot_payload.pop("snapshot_sha256")
    snapshot["snapshot_sha256"] = _canonical_sha256(snapshot_payload)
    bundle_payload = dict(bundle)
    bundle_payload.pop("bundle_sha256")
    bundle["bundle_sha256"] = _canonical_sha256(bundle_payload)
    return bundle


def _internally_consistent_forged_excerpt_bundle(knowledge_base, canonical):
    validator = EvidenceValidator(knowledge_base=knowledge_base)
    bundle = validator.build_bundle(
        retrieval={
            "knowledge_base_id": "test-rag-kb",
            "knowledge_base_version": "test-rag-kb-v1",
            "manifest_status": "verified",
            "query": "grounding",
            "knowledge_insufficient": False,
        },
        used_chunks=[canonical],
    ).model_dump(mode="json")
    snapshot = bundle["used_chunks"][0]
    snapshot["excerpt"] = "Forged historical excerpt with canonical content."
    snapshot_payload = dict(snapshot)
    snapshot_payload.pop("snapshot_sha256")
    snapshot["snapshot_sha256"] = _canonical_sha256(snapshot_payload)
    bundle_payload = dict(bundle)
    bundle_payload.pop("bundle_sha256")
    bundle["bundle_sha256"] = _canonical_sha256(bundle_payload)
    return bundle


def _bundle_with_duplicate_snapshot(knowledge_base, canonical):
    bundle = EvidenceValidator(knowledge_base=knowledge_base).build_bundle(
        retrieval={
            "knowledge_base_id": canonical.knowledge_base_id,
            "knowledge_base_version": canonical.knowledge_base_version,
            "manifest_status": "verified",
            "query": "grounding",
            "knowledge_insufficient": False,
        },
        used_chunks=[canonical],
    ).model_dump(mode="json")
    duplicate = json.loads(json.dumps(bundle["used_chunks"][0]))
    bundle["used_chunks"].append(duplicate)
    bundle_payload = dict(bundle)
    bundle_payload.pop("bundle_sha256")
    bundle["bundle_sha256"] = _canonical_sha256(bundle_payload)
    return bundle


def _bundle_with_invalid_verified_sibling(knowledge_base, canonical, *, same_chunk_id):
    bundle = _verified_bundle(knowledge_base, canonical)
    sibling = json.loads(json.dumps(bundle["used_chunks"][0]))
    if not same_chunk_id:
        sibling["chunk_id"] = "knowledge://rag.md#forged-verified-sibling"
    sibling["content"] = "Forged sibling content that is internally consistent."
    sibling["excerpt"] = sibling["content"]
    sibling["content_sha256"] = compute_content_sha256(sibling["content"])
    sibling["chunk_version"] = compute_chunk_version(
        chunk_id=sibling["chunk_id"],
        parser_version=sibling["parser_version"],
        source_version=sibling["source_version"],
        content_sha256=sibling["content_sha256"],
    )
    sibling["verification_status"] = "verified"
    sibling["verification_reasons"] = []
    sibling_payload = dict(sibling)
    sibling_payload.pop("snapshot_sha256")
    sibling["snapshot_sha256"] = _canonical_sha256(sibling_payload)
    bundle["used_chunks"].append(sibling)
    bundle_payload = dict(bundle)
    bundle_payload.pop("bundle_sha256")
    bundle["bundle_sha256"] = _canonical_sha256(bundle_payload)
    return bundle


def _verified_bundle(knowledge_base, chunk) -> dict:
    return EvidenceValidator(knowledge_base=knowledge_base).build_bundle(
        retrieval={
            "knowledge_base_id": chunk.knowledge_base_id,
            "knowledge_base_version": chunk.knowledge_base_version,
            "manifest_status": "verified",
            "manifest_reasons": [],
            "query": "grounding",
            "query_tags": ["RAG"],
            "knowledge_insufficient": False,
            "insufficiency_reasons": [],
        },
        used_chunks=[chunk],
    ).model_dump(mode="json")


def test_phase6_historical_audit_is_read_only_and_classifies_every_reference(
    tmp_path,
    monkeypatch,
):
    knowledge_base, canonical = _verified_knowledge_base(tmp_path)
    monkeypatch.setenv("KNOWLEDGE_BASE_PATH", str(tmp_path))
    database_path = tmp_path / "audit.db"
    with sqlite3.connect(database_path) as connection:
        connection.executescript(
            """
            CREATE TABLE course_slide (
                id INTEGER PRIMARY KEY,
                course_id INTEGER NOT NULL,
                used_chunk_ids JSON
            );
            CREATE TABLE generation_task (
                id INTEGER PRIMARY KEY,
                result_course_id INTEGER,
                generation_options JSON
            );
            CREATE TABLE agent_log (
                id INTEGER PRIMARY KEY,
                task_id INTEGER NOT NULL,
                agent_key TEXT NOT NULL,
                output_data JSON
            );
            """
        )
        connection.executemany(
            "INSERT INTO course_slide (id, course_id, used_chunk_ids) VALUES (?, ?, ?)",
            [
                (1, 10, json.dumps([canonical.chunk_id])),
                (2, 20, json.dumps(["knowledge://rag.md#stale"])),
                (3, 20, json.dumps(["knowledge://rag.md#stale"])),
            ],
        )
        connection.execute(
            "INSERT INTO generation_task (id, result_course_id) VALUES (?, ?)",
            (100, 10),
        )
        connection.execute(
            "INSERT INTO agent_log (id, task_id, agent_key, output_data) VALUES (?, ?, ?, ?)",
            (
                1000,
                100,
                "course_generation",
                json.dumps(
                    {"evidence_bundle": _verified_bundle(knowledge_base, canonical)}
                ),
            ),
        )

    result = audit_database(
        database_path=database_path,
        course_ids=[10, 20],
        knowledge_root=tmp_path,
    )

    assert result["dry_run"] is True
    assert result["database_writes"] is False
    assert result["summary"] == {
        "citation_occurrences": 3,
        "unique_references": 2,
        "verified": 1,
        "isolated": 0,
        "isolate_candidates": 1,
        "unclassified": 0,
    }
    assert len(result["candidate_set_sha256"]) == 64
    assert {item["classification"] for item in result["references"]} == {
        "verified",
        "isolate_candidate",
    }

    with sqlite3.connect(database_path) as connection:
        assert connection.execute("SELECT COUNT(*) FROM course_slide").fetchone()[0] == 3


def test_phase6_audit_recognizes_isolate_only_through_matching_log_pointer(tmp_path):
    database_path = tmp_path / "isolated.db"
    chunk_id = "knowledge://rag.md#stale"
    operation_id = "phase6-isolate-test"
    with sqlite3.connect(database_path) as connection:
        connection.executescript(
            """
            CREATE TABLE course_slide (
                id INTEGER PRIMARY KEY,
                course_id INTEGER NOT NULL,
                used_chunk_ids JSON
            );
            CREATE TABLE generation_task (
                id INTEGER PRIMARY KEY,
                result_course_id INTEGER,
                generation_options JSON
            );
            CREATE TABLE agent_log (
                id INTEGER PRIMARY KEY,
                task_id INTEGER NOT NULL,
                agent_key TEXT NOT NULL,
                agent_name TEXT,
                status TEXT,
                input_data JSON,
                output_data JSON,
                summary TEXT,
                error_message TEXT,
                started_at TEXT,
                ended_at TEXT,
                created_at TEXT
            );
            """
        )
        connection.execute(
            "INSERT INTO course_slide (id, course_id, used_chunk_ids) VALUES (?, ?, ?)",
            (1, 20, json.dumps([chunk_id])),
        )
        pointer = {
            "contract_version": "phase6.isolate.v1",
            "status": "isolated",
            "operation_id": operation_id,
            "validation_log_id": 2000,
        }
        connection.execute(
            "INSERT INTO generation_task (id, result_course_id, generation_options) VALUES (?, ?, ?)",
            (200, 20, json.dumps({"_evidence_meta": pointer})),
        )
        output = {
            "contract_version": "phase6.isolate.v1",
            "operation_id": operation_id,
            "validation_status": "isolated",
            "course_id": 20,
            "task_id": 200,
            "isolated_references": [
                {
                    "chunk_id": chunk_id,
                    "occurrence_count": 1,
                    "slide_ids": [1],
                    "reason": "missing_immutable_evidence_snapshot,chunk_id_not_resolvable",
                    "original_reference_preserved": True,
                    "replacement_chunk_id": None,
                }
            ],
        }
        connection.execute(
            """
            INSERT INTO agent_log (
                id, task_id, agent_key, agent_name, status, output_data
            ) VALUES (?, ?, ?, ?, ?, ?)
            """,
            (2000, 200, "evidence_validation", "EvidenceValidator", "success", json.dumps(output)),
        )

    result = audit_database(
        database_path=database_path,
        course_ids=[20],
        knowledge_root=tmp_path / "missing-knowledge-root",
    )

    assert result["summary"]["isolated"] == 1
    assert result["summary"]["isolate_candidates"] == 0
    assert result["references"][0]["classification"] == "isolated"
    assert result["references"][0]["reason"] == "historical_reference_isolated"

    output["isolated_references"][0]["slide_ids"] = [999]
    with sqlite3.connect(database_path) as connection:
        connection.execute(
            "UPDATE agent_log SET output_data = ? WHERE id = ?",
            (json.dumps(output), 2000),
        )
    tampered = audit_database(
        database_path=database_path,
        course_ids=[20],
        knowledge_root=tmp_path / "missing-knowledge-root",
    )

    assert tampered["summary"]["isolated"] == 0
    assert tampered["summary"]["isolate_candidates"] == 1


def test_phase6_audit_rejects_pre_snapshot_identity_forgery(tmp_path, monkeypatch):
    knowledge_base, canonical = _verified_knowledge_base(tmp_path)
    forged_bundle = _internally_consistent_forged_bundle(knowledge_base, canonical)
    forged_chunk_id = forged_bundle["used_chunks"][0]["chunk_id"]
    database_path = tmp_path / "forged-audit.db"
    with sqlite3.connect(database_path) as connection:
        connection.executescript(
            """
            CREATE TABLE course_slide (
                id INTEGER PRIMARY KEY,
                course_id INTEGER NOT NULL,
                used_chunk_ids JSON
            );
            CREATE TABLE generation_task (
                id INTEGER PRIMARY KEY,
                result_course_id INTEGER,
                generation_options JSON
            );
            CREATE TABLE agent_log (
                id INTEGER PRIMARY KEY,
                task_id INTEGER NOT NULL,
                agent_key TEXT NOT NULL,
                output_data JSON
            );
            """
        )
        connection.execute(
            "INSERT INTO course_slide (id, course_id, used_chunk_ids) VALUES (?, ?, ?)",
            (1, 30, json.dumps([forged_chunk_id])),
        )
        connection.execute(
            "INSERT INTO generation_task (id, result_course_id) VALUES (?, ?)",
            (300, 30),
        )
        connection.execute(
            "INSERT INTO agent_log (id, task_id, agent_key, output_data) VALUES (?, ?, ?, ?)",
            (
                3000,
                300,
                "course_generation",
                json.dumps({"evidence_bundle": forged_bundle}),
            ),
        )
    monkeypatch.setenv("KNOWLEDGE_BASE_PATH", str(tmp_path))

    result = audit_database(
        database_path=database_path,
        course_ids=[30],
        knowledge_root=tmp_path,
    )

    assert result["summary"]["verified"] == 0
    assert result["summary"]["isolate_candidates"] == 1
    assert result["references"][0]["classification"] == "isolate_candidate"
    assert "chunk_id_mismatch" in result["references"][0]["reason"]


def test_phase6_audit_rejects_self_consistent_forged_excerpt(tmp_path, monkeypatch):
    knowledge_base, canonical = _verified_knowledge_base(tmp_path)
    forged_bundle = _internally_consistent_forged_excerpt_bundle(
        knowledge_base,
        canonical,
    )
    database_path = tmp_path / "forged-excerpt-audit.db"
    with sqlite3.connect(database_path) as connection:
        connection.executescript(
            """
            CREATE TABLE course_slide (
                id INTEGER PRIMARY KEY,
                course_id INTEGER NOT NULL,
                used_chunk_ids JSON
            );
            CREATE TABLE generation_task (
                id INTEGER PRIMARY KEY,
                result_course_id INTEGER,
                generation_options JSON
            );
            CREATE TABLE agent_log (
                id INTEGER PRIMARY KEY,
                task_id INTEGER NOT NULL,
                agent_key TEXT NOT NULL,
                output_data JSON
            );
            """
        )
        connection.execute(
            "INSERT INTO course_slide (id, course_id, used_chunk_ids) VALUES (?, ?, ?)",
            (1, 40, json.dumps([canonical.chunk_id])),
        )
        connection.execute(
            "INSERT INTO generation_task (id, result_course_id) VALUES (?, ?)",
            (400, 40),
        )
        connection.execute(
            "INSERT INTO agent_log (id, task_id, agent_key, output_data) VALUES (?, ?, ?, ?)",
            (
                4000,
                400,
                "course_generation",
                json.dumps({"evidence_bundle": forged_bundle}),
            ),
        )
    monkeypatch.setenv("KNOWLEDGE_BASE_PATH", str(tmp_path))

    result = audit_database(
        database_path=database_path,
        course_ids=[40],
        knowledge_root=tmp_path,
    )

    assert result["summary"]["verified"] == 0
    assert result["summary"]["isolate_candidates"] == 1
    assert result["references"][0]["classification"] == "isolate_candidate"
    assert "canonical_excerpt_mismatch" in result["references"][0]["reason"]


def test_phase6_audit_rejects_forged_bundle_provenance(tmp_path, monkeypatch):
    knowledge_base, canonical = _verified_knowledge_base(tmp_path)
    forged_bundle = EvidenceValidator(knowledge_base=knowledge_base).build_bundle(
        retrieval={
            "knowledge_base_id": "forged-kb",
            "knowledge_base_version": "forged-kb-v9",
            "manifest_status": "verified",
            "query": "grounding",
            "knowledge_insufficient": False,
        },
        used_chunks=[canonical],
    ).model_dump(mode="json")
    database_path = tmp_path / "forged-provenance-audit.db"
    with sqlite3.connect(database_path) as connection:
        connection.executescript(
            """
            CREATE TABLE course_slide (
                id INTEGER PRIMARY KEY,
                course_id INTEGER NOT NULL,
                used_chunk_ids JSON
            );
            CREATE TABLE generation_task (
                id INTEGER PRIMARY KEY,
                result_course_id INTEGER,
                generation_options JSON
            );
            CREATE TABLE agent_log (
                id INTEGER PRIMARY KEY,
                task_id INTEGER NOT NULL,
                agent_key TEXT NOT NULL,
                output_data JSON
            );
            """
        )
        connection.execute(
            "INSERT INTO course_slide (id, course_id, used_chunk_ids) VALUES (?, ?, ?)",
            (1, 50, json.dumps([canonical.chunk_id])),
        )
        connection.execute(
            "INSERT INTO generation_task (id, result_course_id) VALUES (?, ?)",
            (500, 50),
        )
        connection.execute(
            "INSERT INTO agent_log (id, task_id, agent_key, output_data) VALUES (?, ?, ?, ?)",
            (
                5000,
                500,
                "course_generation",
                json.dumps({"evidence_bundle": forged_bundle}),
            ),
        )
    monkeypatch.setenv("KNOWLEDGE_BASE_PATH", str(tmp_path))

    result = audit_database(
        database_path=database_path,
        course_ids=[50],
        knowledge_root=tmp_path,
    )

    assert result["summary"]["verified"] == 0
    assert result["summary"]["isolate_candidates"] == 1
    assert "knowledge_base_id_mismatch" in result["references"][0]["reason"]
    assert "knowledge_base_version_mismatch" in result["references"][0]["reason"]


def test_phase6_audit_rejects_duplicate_chunk_identity(tmp_path, monkeypatch):
    knowledge_base, canonical = _verified_knowledge_base(tmp_path)
    duplicated_bundle = _bundle_with_duplicate_snapshot(knowledge_base, canonical)
    database_path = tmp_path / "duplicate-identity-audit.db"
    with sqlite3.connect(database_path) as connection:
        connection.executescript(
            """
            CREATE TABLE course_slide (
                id INTEGER PRIMARY KEY,
                course_id INTEGER NOT NULL,
                used_chunk_ids JSON
            );
            CREATE TABLE generation_task (
                id INTEGER PRIMARY KEY,
                result_course_id INTEGER,
                generation_options JSON
            );
            CREATE TABLE agent_log (
                id INTEGER PRIMARY KEY,
                task_id INTEGER NOT NULL,
                agent_key TEXT NOT NULL,
                output_data JSON
            );
            """
        )
        connection.execute(
            "INSERT INTO course_slide (id, course_id, used_chunk_ids) VALUES (?, ?, ?)",
            (1, 60, json.dumps([canonical.chunk_id])),
        )
        connection.execute(
            "INSERT INTO generation_task (id, result_course_id) VALUES (?, ?)",
            (600, 60),
        )
        connection.execute(
            "INSERT INTO agent_log (id, task_id, agent_key, output_data) VALUES (?, ?, ?, ?)",
            (
                6000,
                600,
                "course_generation",
                json.dumps({"evidence_bundle": duplicated_bundle}),
            ),
        )
    monkeypatch.setenv("KNOWLEDGE_BASE_PATH", str(tmp_path))

    result = audit_database(
        database_path=database_path,
        course_ids=[60],
        knowledge_root=tmp_path,
    )

    assert result["summary"]["verified"] == 0
    assert result["summary"]["isolate_candidates"] == 1
    assert "ambiguous_chunk_identity" in result["references"][0]["reason"]


@pytest.mark.parametrize("same_chunk_id", [True, False], ids=["same-id", "different-id"])
def test_phase6_audit_rejects_invalid_verified_sibling(
    tmp_path,
    monkeypatch,
    same_chunk_id,
):
    knowledge_base, canonical = _verified_knowledge_base(tmp_path)
    forged_bundle = _bundle_with_invalid_verified_sibling(
        knowledge_base,
        canonical,
        same_chunk_id=same_chunk_id,
    )
    database_path = tmp_path / "invalid-verified-sibling-audit.db"
    with sqlite3.connect(database_path) as connection:
        connection.executescript(
            """
            CREATE TABLE course_slide (
                id INTEGER PRIMARY KEY,
                course_id INTEGER NOT NULL,
                used_chunk_ids JSON
            );
            CREATE TABLE generation_task (
                id INTEGER PRIMARY KEY,
                result_course_id INTEGER,
                generation_options JSON
            );
            CREATE TABLE agent_log (
                id INTEGER PRIMARY KEY,
                task_id INTEGER NOT NULL,
                agent_key TEXT NOT NULL,
                output_data JSON
            );
            """
        )
        connection.execute(
            "INSERT INTO course_slide (id, course_id, used_chunk_ids) VALUES (?, ?, ?)",
            (1, 70, json.dumps([canonical.chunk_id])),
        )
        connection.execute(
            "INSERT INTO generation_task (id, result_course_id) VALUES (?, ?)",
            (700, 70),
        )
        connection.execute(
            "INSERT INTO agent_log (id, task_id, agent_key, output_data) VALUES (?, ?, ?, ?)",
            (7000, 700, "course_generation", json.dumps({"evidence_bundle": forged_bundle})),
        )
    monkeypatch.setenv("KNOWLEDGE_BASE_PATH", str(tmp_path))

    result = audit_database(
        database_path=database_path,
        course_ids=[70],
        knowledge_root=tmp_path,
    )

    assert result["summary"]["verified"] == 0
    assert result["summary"]["isolate_candidates"] == 1
    assert result["references"][0]["classification"] == "isolate_candidate"
    if same_chunk_id:
        assert "ambiguous_chunk_identity" in result["references"][0]["reason"]
    assert "bundle_contains_invalid_verified_snapshot" in result["references"][0]["reason"]
