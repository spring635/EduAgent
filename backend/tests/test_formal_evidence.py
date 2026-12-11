"""Formal evidence ledger regression tests.

These tests use only an in-memory SQLite database and locally generated
Ed25519 keys.  They must never dispatch a Provider, TTS process, or holdout
case.
"""

from __future__ import annotations

import base64
from collections.abc import Generator
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from pathlib import Path
import threading

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings
from app.core.security import hash_password
from app.db.base import Base
from app.db.session import get_db
from app.main import app
import app.models as _models  # noqa: F401  # register every FK target in test metadata
from app.models.user import UserAccount
from app.models.formal_evidence import (
    FormalPreflightAuthorization,
    FormalSessionReservation,
    FormalSessionTaskBinding,
)
from app.models.generation import GenerationTask
from app.schemas.typed_block import FormalGateRef, TypedContentBlock
from app.services.content_block_resolvers import resolve_gate_artifact
from app.services.content_block_revision import compute_block_revision_hash
from app.services.canonical_hash_service import canonical_sha256
from app.services.formal_evidence_service import (
    FormalEvidenceError,
    build_formal_v2_report_signature,
    bind_formal_session_task,
    bind_formal_session_task_bundle,
    complete_formal_provider_session,
    get_current_formal_gate_projection,
    import_signed_v2_terminal_report,
    load_formal_v2_execution_ticket_secret,
    load_formal_v2_receipt_signing_key,
    record_formal_acceptance_run,
    record_formal_preflight_authorization,
    record_formal_gate_artifact,
    register_evaluation_trust_anchor,
    reserve_v2_holdout,
    reserve_formal_provider_session,
    resolve_formal_provider_session_terminal,
    resolve_formal_session_task_binding_for_dispatch,
    resolve_sealed_formal_session_task_binding,
    verify_v2_reservation_receipt,
)
from app.services.generation_runtime import GenerationRuntimeGuard


ENGINE = create_engine(
    "sqlite://",
    connect_args={"check_same_thread": False},
    poolclass=StaticPool,
    future=True,
)
SessionLocal = sessionmaker(
    autocommit=False,
    autoflush=False,
    bind=ENGINE,
    class_=Session,
    future=True,
)

CANDIDATE_SHA = "a" * 40
TICKET_SECRET = "formal-v2-ticket-secret-at-least-32-bytes"
PROVIDER_TICKET_SECRET = "formal-provider-ticket-secret-at-least-32-bytes"


@pytest.fixture(autouse=True)
def database(monkeypatch: pytest.MonkeyPatch) -> Generator[None, None, None]:
    monkeypatch.setenv("EDUAGENT_BUILD_SHA", CANDIDATE_SHA)
    monkeypatch.setenv("SECRET_KEY", "formal-evidence-test-secret-key-32bytes")
    monkeypatch.setenv("LLM_PROVIDER", "none")
    monkeypatch.setenv("TUTOR_PROVIDER", "none")
    get_settings.cache_clear()
    Base.metadata.create_all(bind=ENGINE)
    yield
    Base.metadata.drop_all(bind=ENGINE)
    get_settings.cache_clear()


def _formal_block(*, artifact_id: int, artifact_hash: str, session_id: str) -> TypedContentBlock:
    payload = {
        "schema_version": "typed.block.v1",
        "block_id": "formal-rag-concept-01",
        "block_type": "concept",
        "block_category": "required_knowledge",
        "course_id": 1,
        "position": 1,
        "title": "RAG 概念",
        "body": {
            "block_type": "concept",
            "text": "RAG 将检索与生成结合。",
            "key_terms": [],
        },
        "difficulty": "foundational",
        "knowledge_point_key": "rag:rag_concept",
        "knowledge_point_id": 1,
        "knowledge_point_version": 1,
        "canonical_source_anchor": {
            "document_version_id": 1,
            "canonical_chunk_id": 1,
            "index_version_id": 1,
        },
        "execution_mode": "real_provider",
        "provider_role": "generation",
        "data_scope": "formal",
        "audit_status": "passed",
        "formal_gate_refs": [
            {
                "gate": "quality_gate",
                "status": "PASS",
                "artifact_id": artifact_id,
                "artifact_hash": artifact_hash,
                "session_id": session_id,
            }
        ],
        "stale": False,
        "legacy": False,
    }
    provisional = TypedContentBlock.model_validate(payload)
    return TypedContentBlock.model_validate(
        {**payload, "revision_hash": compute_block_revision_hash(provisional)}
    )


def _sealed_provider_run(db: Session, *, run_id: str = "formal-provider-1"):
    authorization = FormalPreflightAuthorization(
        authorization_id=f"test-preflight-{run_id}",
        candidate_sha=CANDIDATE_SHA,
        candidate_branch="codex/formal-delivery-preprod",
        session_id=f"formal-accept-{run_id}",
        run_id=run_id,
        run_kind="provider_acceptance",
        runner_sha256="1" * 64,
        contract_sha256="2" * 64,
        config_sha256="3" * 64,
        budget_limit_cny_micros=100_000_000,
        logical_dispatch_limit=2,
        physical_dispatch_limit=2,
        manifest_sha256="4" * 64,
        preflight_sha256="5" * 64,
        formal_release_sha256="6" * 64,
        formal_binding_sha256="7" * 64,
        clean_worktree_sha256="8" * 64,
        prepared_targets_sha256="9" * 64,
        data_scope="formal",
        status="AUTHORIZED",
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
    )
    db.add(authorization)
    db.commit()
    reservation = reserve_formal_provider_session(
        db,
        run_kind="provider_acceptance",
        run_id=run_id,
        candidate_sha=CANDIDATE_SHA,
        candidate_branch="codex/formal-delivery-preprod",
        session_id=f"formal-accept-{run_id}",
        runner_sha256="1" * 64,
        contract_sha256="2" * 64,
        config_sha256="3" * 64,
        budget_limit_cny_micros=100_000_000,
        logical_dispatch_limit=2,
        physical_dispatch_limit=2,
        ticket_secret=PROVIDER_TICKET_SECRET,
        preflight_authorization_id=authorization.authorization_id,
    )
    return complete_formal_provider_session(
        db,
        execution_ticket=str(reservation["execution_ticket"]),
        ticket_secret=PROVIDER_TICKET_SECRET,
        status="SEALED_PASS",
        report_sha256="4" * 64,
        actual_cost_cny_micros=1,
        logical_dispatches=1,
        physical_dispatches=1,
    )


def test_exact_sealed_gate_record_is_required_for_formal_block(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A matching client ref becomes usable only after server-owned sealing."""
    # This unit focuses on the Stage 9 exact-reference resolver.  End-to-end
    # three-persona authority is separately exercised by the formal generation
    # bundle tests; do not make a fake in-memory Block fixture impersonate it.
    import app.services.formal_evidence_service as evidence

    monkeypatch.setattr(
        evidence,
        "_provider_acceptance_run_has_current_persona_bundle",
        lambda *_args, **_kwargs: True,
    )
    with SessionLocal() as db:
        run = _sealed_provider_run(db)
        block = _formal_block(
            artifact_id=1,
            artifact_hash="5" * 64,
            session_id=run.session_id,
        )
        artifact = record_formal_gate_artifact(
            db,
            formal_acceptance_run_id=run.id,
            gate="quality_gate",
            course_id=block.course_id,
            block_id=block.block_id,
            block_revision_hash=str(block.revision_hash),
            artifact_hash="5" * 64,
            session_id=run.session_id,
            subject_type="typed_content_block",
            subject_identity={
                "course_id": block.course_id,
                "block_id": block.block_id,
                "block_revision_hash": block.revision_hash,
            },
            execution_mode="real_provider",
            provider_role="generation",
        )
        db.commit()

        ref = FormalGateRef(
            gate="quality_gate",
            status="PASS",
            artifact_id=artifact.id,
            artifact_hash=artifact.artifact_hash,
            session_id=artifact.session_id,
        )
        assert resolve_gate_artifact(db, ref, course_id=1, block=block) is True

        forged = ref.model_copy(update={"artifact_hash": "f" * 64})
        assert resolve_gate_artifact(db, forged, course_id=1, block=block) is False


def test_formal_content_gate_rejects_provider_pass_without_current_three_persona_bundle() -> None:
    """A sealed ticket receipt alone cannot publish a formal content gate."""

    with SessionLocal() as db:
        run = _sealed_provider_run(db, run_id="unbound-gate-provider-run")
        block = _formal_block(
            artifact_id=1,
            artifact_hash="5" * 64,
            session_id=run.session_id,
        )
        with pytest.raises(FormalEvidenceError, match="verified three-persona bundle"):
            record_formal_gate_artifact(
                db,
                formal_acceptance_run_id=run.id,
                gate="quality_gate",
                course_id=block.course_id,
                block_id=block.block_id,
                block_revision_hash=str(block.revision_hash),
                artifact_hash="5" * 64,
                session_id=run.session_id,
                subject_type="typed_content_block",
                subject_identity={
                    "course_id": block.course_id,
                    "block_id": block.block_id,
                    "block_revision_hash": block.revision_hash,
                },
                execution_mode="real_provider",
                provider_role="generation",
            )


def test_sealed_evidence_rows_cannot_be_updated_or_deleted() -> None:
    with SessionLocal() as db:
        run = _sealed_provider_run(db)
        db.commit()
        with pytest.raises(RuntimeError, match="append-only"):
            run.status = "SEALED_FAIL"
            db.commit()
        db.rollback()

        with pytest.raises(RuntimeError, match="append-only"):
            db.delete(run)
            db.commit()
        db.rollback()


def test_provider_acceptance_preflight_reservation_is_single_winner_and_terminal_once(
    tmp_path: Path,
) -> None:
    """Twenty workers cannot dispatch the same formal session twice."""

    path = tmp_path / "provider-session-race.db"
    engine = create_engine(
        f"sqlite:///{path.as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 10},
        future=True,
    )
    local_session = sessionmaker(bind=engine, class_=Session, future=True)
    Base.metadata.create_all(bind=engine)
    with local_session() as db:
        authorization = FormalPreflightAuthorization(
            authorization_id="provider-race-preflight-001",
            candidate_sha=CANDIDATE_SHA,
            candidate_branch="codex/formal-delivery-preprod",
            session_id="formal-accept-race-session-001",
            run_id="formal-accept-race-001",
            run_kind="provider_acceptance",
            runner_sha256="1" * 64,
            contract_sha256="2" * 64,
            config_sha256="3" * 64,
            budget_limit_cny_micros=80_000_000,
            logical_dispatch_limit=160,
            physical_dispatch_limit=160,
            manifest_sha256="4" * 64,
            preflight_sha256="5" * 64,
            formal_release_sha256="6" * 64,
            formal_binding_sha256="7" * 64,
            clean_worktree_sha256="8" * 64,
            prepared_targets_sha256="9" * 64,
            data_scope="formal",
            status="AUTHORIZED",
            expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
        )
        db.add(authorization)
        db.commit()
        authorization_id = authorization.authorization_id
    barrier = threading.Barrier(20)

    def reserve_one(_index: int) -> dict[str, object] | None:
        with local_session() as db:
            barrier.wait(timeout=20)
            try:
                return reserve_formal_provider_session(
                    db,
                    run_kind="provider_acceptance",
                    run_id="formal-accept-race-001",
                    candidate_sha=CANDIDATE_SHA,
                    candidate_branch="codex/formal-delivery-preprod",
                    session_id="formal-accept-race-session-001",
                    runner_sha256="1" * 64,
                    contract_sha256="2" * 64,
                    config_sha256="3" * 64,
                    budget_limit_cny_micros=80_000_000,
                    logical_dispatch_limit=160,
                    physical_dispatch_limit=160,
                    ticket_secret=PROVIDER_TICKET_SECRET,
                    preflight_authorization_id=authorization_id,
                )
            except FormalEvidenceError:
                return None

    with ThreadPoolExecutor(max_workers=20) as pool:
        reservations = list(pool.map(reserve_one, range(20)))
    winners = [value for value in reservations if value is not None]
    assert len(winners) == 1

    with local_session() as db:
        run = complete_formal_provider_session(
            db,
            execution_ticket=str(winners[0]["execution_ticket"]),
            ticket_secret=PROVIDER_TICKET_SECRET,
            status="SEALED_FAIL",
            report_sha256="4" * 64,
            actual_cost_cny_micros=1,
            logical_dispatches=1,
            physical_dispatches=1,
        )
        assert run.run_kind == "provider_acceptance"
        assert run.status == "SEALED_FAIL"
        with pytest.raises(FormalEvidenceError, match="already consumed"):
            complete_formal_provider_session(
                db,
                execution_ticket=str(winners[0]["execution_ticket"]),
                ticket_secret=PROVIDER_TICKET_SECRET,
                status="SEALED_FAIL",
                report_sha256="5" * 64,
                actual_cost_cny_micros=1,
                logical_dispatches=1,
                physical_dispatches=1,
            )


def test_formal_evidence_writer_and_projection_reject_wrong_candidate_or_forged_truth(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Neither an old build nor a raw mock PASS can become current evidence."""

    with SessionLocal() as db:
        with pytest.raises(FormalEvidenceError, match="does not match EDUAGENT_BUILD_SHA"):
            record_formal_acceptance_run(
                db,
                run_id="wrong-build-run",
                run_kind="provider_acceptance",
                candidate_sha="b" * 40,
                candidate_branch="codex/formal-delivery-preprod",
                session_id="wrong-build-session",
                runner_sha256="1" * 64,
                contract_sha256="2" * 64,
                config_sha256="3" * 64,
                report_sha256="4" * 64,
                budget_limit_cny_micros=1,
                actual_cost_cny_micros=1,
                logical_dispatches=1,
                physical_dispatches=1,
                execution_mode="real_provider",
                provider_role="generation",
                status="SEALED_PASS",
            )
        with pytest.raises(FormalEvidenceError, match="requires execution_mode/provider_role"):
            record_formal_acceptance_run(
                db,
                run_id="mock-provider-run",
                run_kind="provider_acceptance",
                candidate_sha=CANDIDATE_SHA,
                candidate_branch="codex/formal-delivery-preprod",
                session_id="mock-provider-session",
                runner_sha256="1" * 64,
                contract_sha256="2" * 64,
                config_sha256="3" * 64,
                report_sha256="4" * 64,
                budget_limit_cny_micros=1,
                actual_cost_cny_micros=1,
                logical_dispatches=1,
                physical_dispatches=1,
                execution_mode="mock",
                provider_role="generation",
                status="SEALED_PASS",
            )
        with pytest.raises(FormalEvidenceError, match="reservation-before-dispatch"):
            record_formal_acceptance_run(
                db,
                run_id="unreserved-provider-run",
                run_kind="provider_acceptance",
                candidate_sha=CANDIDATE_SHA,
                candidate_branch="codex/formal-delivery-preprod",
                session_id="unreserved-provider-session",
                runner_sha256="1" * 64,
                contract_sha256="2" * 64,
                config_sha256="3" * 64,
                report_sha256="4" * 64,
                budget_limit_cny_micros=1,
                actual_cost_cny_micros=1,
                logical_dispatches=1,
                physical_dispatches=1,
                execution_mode="real_provider",
                provider_role="generation",
                status="SEALED_PASS",
            )

        # Simulate a legacy/direct-SQL poisoned row.  The database constraint
        # blocks this in normal operation; the projection must still refuse it
        # rather than treating run_kind + status as enough for a Provider PASS.
        db.execute(text("PRAGMA ignore_check_constraints = ON"))
        db.execute(
            text(
                "INSERT INTO formal_acceptance_run "
                "(run_id, run_kind, candidate_sha, candidate_branch, session_id, "
                "runner_sha256, contract_sha256, config_sha256, report_sha256, "
                "budget_limit_cny_micros, actual_cost_cny_micros, logical_dispatches, "
                "physical_dispatches, execution_mode, provider_role, data_scope, status) "
                "VALUES (:run_id, 'provider_acceptance', :candidate_sha, 'codex/test', "
                "'poisoned-provider-session', :runner, :contract, :config, :report, "
                "1, 1, 1, 1, 'mock', 'generation', 'formal', 'SEALED_PASS')"
            ),
            {
                "run_id": "poisoned-provider-run",
                "candidate_sha": CANDIDATE_SHA,
                "runner": "1" * 64,
                "contract": "2" * 64,
                "config": "3" * 64,
                "report": "4" * 64,
            },
        )
        db.execute(text("PRAGMA ignore_check_constraints = OFF"))
        db.commit()
        assert get_current_formal_gate_projection(db)["gates"]["provider"]["status"] == "NOT_VERIFIED"

        run = _sealed_provider_run(db, run_id="historical-artifact-run")
        db.commit()
        block = _formal_block(
            artifact_id=1,
            artifact_hash="5" * 64,
            session_id=run.session_id,
        )
        monkeypatch.setenv("EDUAGENT_BUILD_SHA", "b" * 40)
        with pytest.raises(FormalEvidenceError, match="does not match EDUAGENT_BUILD_SHA"):
            record_formal_gate_artifact(
                db,
                formal_acceptance_run_id=run.id,
                gate="quality_gate",
                course_id=block.course_id,
                block_id=block.block_id,
                block_revision_hash=str(block.revision_hash),
                artifact_hash="5" * 64,
                session_id=run.session_id,
                subject_type="typed_content_block",
                subject_identity={
                    "course_id": block.course_id,
                    "block_id": block.block_id,
                    "block_revision_hash": block.revision_hash,
                },
                execution_mode="real_provider",
                provider_role="generation",
            )


def _public_key_b64(private_key: Ed25519PrivateKey) -> str:
    return base64.b64encode(
        private_key.public_key().public_bytes(
            encoding=serialization.Encoding.Raw,
            format=serialization.PublicFormat.Raw,
        )
    ).decode("ascii")


def test_receipt_signing_key_loader_requires_a_pinned_public_key(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The coordinator may load only a Docker-secret seed pinned to its public key."""

    private_key = Ed25519PrivateKey.generate()
    seed = private_key.private_bytes(
        encoding=serialization.Encoding.Raw,
        format=serialization.PrivateFormat.Raw,
        encryption_algorithm=serialization.NoEncryption(),
    )
    key_path = tmp_path / "formal-v2-receipt.key"
    key_path.write_text("base64:" + base64.b64encode(seed).decode("ascii"), encoding="ascii")
    monkeypatch.setenv("FORMAL_V2_RECEIPT_SIGNING_KEY_FILE", str(key_path))
    monkeypatch.setenv("FORMAL_V2_RECEIPT_PUBLIC_KEY", _public_key_b64(private_key))

    loaded = load_formal_v2_receipt_signing_key()
    assert _public_key_b64(loaded) == _public_key_b64(private_key)

    monkeypatch.setenv("FORMAL_V2_RECEIPT_PUBLIC_KEY", _public_key_b64(Ed25519PrivateKey.generate()))
    with pytest.raises(FormalEvidenceError, match="does not match"):
        load_formal_v2_receipt_signing_key()


def test_v2_reservation_is_before_read_once_and_signed_terminal_report_is_atomic() -> None:
    private_key = Ed25519PrivateKey.generate()
    receipt_key = Ed25519PrivateKey.generate()
    with SessionLocal() as db:
        anchor = register_evaluation_trust_anchor(
            db,
            anchor_id="rag-private-holdout-v2",
            dataset_id="rag-private-holdout-v2",
            dataset_version="v2",
            dataset_manifest_sha256="6" * 64,
            threshold_contract_sha256="7" * 64,
            case_count=2,
            custodian_key_id="custodian-v2-20260808",
            custodian_public_key=_public_key_b64(private_key),
            allowed_runner_sha256="8" * 64,
            allowed_producer_version="formal-v2-runner.v1",
        )
        db.commit()

        reservation = reserve_v2_holdout(
            db,
            anchor_id=anchor.anchor_id,
            candidate_sha=CANDIDATE_SHA,
            candidate_branch="codex/formal-delivery-preprod",
            session_id="formal-v2-001",
            runner_sha256="8" * 64,
            config_sha256="9" * 64,
            budget_limit_cny_micros=100_000_000,
            ticket_secret=TICKET_SECRET,
            receipt_signing_private_key=receipt_key,
        )
        assert verify_v2_reservation_receipt(
            reservation["receipt"], _public_key_b64(receipt_key)
        )["verified"] is True
        with pytest.raises(FormalEvidenceError, match="already reserved|already consumed"):
            reserve_v2_holdout(
                db,
                anchor_id=anchor.anchor_id,
                candidate_sha=CANDIDATE_SHA,
                candidate_branch="codex/formal-delivery-preprod",
                session_id="formal-v2-002",
                runner_sha256="8" * 64,
                config_sha256="9" * 64,
                budget_limit_cny_micros=100_000_000,
                ticket_secret=TICKET_SECRET,
                receipt_signing_private_key=receipt_key,
            )

        report = {
            "contract_version": "eduagent.formal-v2-report.v1",
            "reservation_id": reservation["reservation_id"],
            "run_id": "formal-v2-report-001",
            "candidate_sha": CANDIDATE_SHA,
            "candidate_branch": "codex/formal-delivery-preprod",
            "session_id": "formal-v2-001",
            "dataset_id": anchor.dataset_id,
            "dataset_version": anchor.dataset_version,
            "dataset_manifest_sha256": anchor.dataset_manifest_sha256,
            "threshold_contract_sha256": anchor.threshold_contract_sha256,
            "runner_sha256": "8" * 64,
            "producer_version": "formal-v2-runner.v1",
            "config_sha256": "9" * 64,
            "input_sha256": "a" * 64,
            "trace_id": "formal-v2-trace-001",
            "dimension": "content",
            "outcomes": {
                "passed": 2,
                "failed": 0,
                "timeout": 0,
                "fallback": 0,
                "aborted": 0,
                "skipped": 0,
            },
            "denominator": 2,
            "case_total": 2,
            "gate_results": [{"name": "content_quality", "required": True, "passed": True}],
            "actual_cost_cny_micros": 2,
            "logical_dispatches": 2,
            "physical_dispatches": 2,
        }
        report["report_sha256"] = canonical_sha256(report)
        report["signature"] = build_formal_v2_report_signature(report, private_key)
        result = import_signed_v2_terminal_report(
            db,
            report=report,
            execution_ticket=reservation["execution_ticket"],
            ticket_secret=TICKET_SECRET,
        )
        assert result["status"] == "SEALED_PASS"
        assert result["reservation_status"] == "COMPLETED"
        assert result["outcomes_total"] == 2


def test_v2_import_rejects_private_case_or_prompt_fields_and_consumes_ticket() -> None:
    custodian_key = Ed25519PrivateKey.generate()
    receipt_key = Ed25519PrivateKey.generate()
    with SessionLocal() as db:
        anchor = register_evaluation_trust_anchor(
            db,
            anchor_id="private-field-v2",
            dataset_id="private-field-v2",
            dataset_version="v2",
            dataset_manifest_sha256="b" * 64,
            threshold_contract_sha256="c" * 64,
            case_count=1,
            custodian_key_id="custodian-private-v2",
            custodian_public_key=_public_key_b64(custodian_key),
            allowed_runner_sha256="d" * 64,
            allowed_producer_version="formal-v2-runner.v1",
        )
        db.commit()
        reservation = reserve_v2_holdout(
            db,
            anchor_id=anchor.anchor_id,
            candidate_sha=CANDIDATE_SHA,
            candidate_branch="codex/formal-delivery-preprod",
            session_id="formal-v2-private-001",
            runner_sha256="d" * 64,
            config_sha256="e" * 64,
            budget_limit_cny_micros=100_000_000,
            ticket_secret=TICKET_SECRET,
            receipt_signing_private_key=receipt_key,
        )
        report = {
            "contract_version": "eduagent.formal-v2-report.v1",
            "reservation_id": reservation["reservation_id"],
            "run_id": "formal-v2-private-report",
            "candidate_sha": CANDIDATE_SHA,
            "candidate_branch": "codex/formal-delivery-preprod",
            "session_id": "formal-v2-private-001",
            "dataset_id": anchor.dataset_id,
            "dataset_version": anchor.dataset_version,
            "dataset_manifest_sha256": anchor.dataset_manifest_sha256,
            "threshold_contract_sha256": anchor.threshold_contract_sha256,
            "runner_sha256": "d" * 64,
            "producer_version": "formal-v2-runner.v1",
            "config_sha256": "e" * 64,
            "input_sha256": "f" * 64,
            "trace_id": "formal-v2-private-trace",
            "dimension": "content",
            "outcomes": {"passed": 1, "failed": 0, "timeout": 0, "fallback": 0, "aborted": 0, "skipped": 0},
            "denominator": 1,
            "case_total": 1,
            "gate_results": [{"name": "content_quality", "required": True, "passed": True}],
            "actual_cost_cny_micros": 1,
            "logical_dispatches": 1,
            "physical_dispatches": 1,
            "private_case": {"question": "must never be persisted"},
        }
        # The importer must reject the unsafe field before it attempts
        # signature verification.  Deliberately use an invalid placeholder:
        # signing helpers correctly refuse to sign a payload that contains
        # private holdout material in the first place.
        report["signature"] = "unsafe-private-payload-must-not-be-signed"
        with pytest.raises(FormalEvidenceError, match="unknown|private"):
            import_signed_v2_terminal_report(
                db,
                report=report,
                execution_ticket=reservation["execution_ticket"],
                ticket_secret=TICKET_SECRET,
            )
        with pytest.raises(FormalEvidenceError, match="already consumed"):
            import_signed_v2_terminal_report(
                db,
                report=report,
                execution_ticket=reservation["execution_ticket"],
                ticket_secret=TICKET_SECRET,
            )


def test_v2_concurrent_reservation_has_exactly_one_winner(tmp_path: Path) -> None:
    """Twenty independent SQLite sessions race before any private-data read."""
    from sqlalchemy import create_engine

    path = tmp_path / "v2-reservation-race.db"
    engine = create_engine(
        f"sqlite:///{path.as_posix()}",
        connect_args={"check_same_thread": False, "timeout": 10},
        future=True,
    )
    local_session = sessionmaker(bind=engine, class_=Session, future=True)
    Base.metadata.create_all(bind=engine)
    custodian = Ed25519PrivateKey.generate()
    receipt_key = Ed25519PrivateKey.generate()
    with local_session() as db:
        anchor = register_evaluation_trust_anchor(
            db,
            anchor_id="race-holdout-v2",
            dataset_id="race-holdout-v2",
            dataset_version="v2",
            dataset_manifest_sha256="1" * 64,
            threshold_contract_sha256="2" * 64,
            case_count=1,
            custodian_key_id="race-custodian",
            custodian_public_key=_public_key_b64(custodian),
            allowed_runner_sha256="3" * 64,
            allowed_producer_version="formal-v2-runner.v1",
        )
        db.commit()
        anchor_id = anchor.anchor_id
    barrier = threading.Barrier(20)

    def reserve_one(index: int) -> bool:
        with local_session() as db:
            barrier.wait(timeout=20)
            try:
                reserve_v2_holdout(
                    db,
                    anchor_id=anchor_id,
                    candidate_sha=CANDIDATE_SHA,
                    candidate_branch="codex/formal-delivery-preprod",
                    session_id=f"formal-v2-race-{index}",
                    runner_sha256="3" * 64,
                    config_sha256="4" * 64,
                    budget_limit_cny_micros=100_000_000,
                    ticket_secret=TICKET_SECRET,
                    receipt_signing_private_key=receipt_key,
                )
                return True
            except FormalEvidenceError:
                return False

    with ThreadPoolExecutor(max_workers=20) as pool:
        winners = list(pool.map(reserve_one, range(20)))
    assert sum(winners) == 1


@pytest.fixture()
def client() -> Generator[TestClient, None, None]:
    Base.metadata.create_all(bind=ENGINE)

    def override_get_db() -> Generator[Session, None, None]:
        with SessionLocal() as db:
            yield db

    app.dependency_overrides[get_db] = override_get_db
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.pop(get_db, None)


def _admin_token(client: TestClient) -> str:
    with SessionLocal() as db:
        db.add(
            UserAccount(
                username="formal-admin",
                password_hash=hash_password("123456"),
                role="admin",
                status="active",
            )
        )
        db.commit()
    response = client.post(
        "/api/v1/auth/login",
        json={"account": "formal-admin", "password": "123456"},
    )
    assert response.status_code == 200, response.text
    return response.json()["data"]["access_token"]


def test_current_formal_gate_projection_is_admin_only_read_only_and_fail_closed(
    client: TestClient,
) -> None:
    assert client.get("/api/v1/admin/formal-gates/current").status_code == 401
    headers = {"Authorization": f"Bearer {_admin_token(client)}"}
    response = client.get("/api/v1/admin/formal-gates/current", headers=headers)
    assert response.status_code == 200, response.text
    payload = response.json()["data"]
    assert payload["candidate_sha"] == CANDIDATE_SHA
    assert payload["overall_delivery_gate"] == "NOT_VERIFIED"
    assert set(payload["gates"]) == {
        "provider",
        "v2_holdout",
        "tts",
        "deployment",
        "formal_knowledge_base",
    }
    assert {item["status"] for item in payload["gates"].values()} == {"NOT_VERIFIED"}

    response = client.post("/api/v1/admin/formal-gates/current", headers=headers)
    assert response.status_code == 405


def test_current_gates_keep_run53_historical_and_cannot_promote_it(
    client: TestClient,
) -> None:
    """A bundled historical snapshot cannot become current DB-backed truth."""

    from pydantic import ValidationError

    from app.services.admin_formal_gate_snapshot_service import (
        get_admin_formal_gate_snapshot,
    )

    run53 = get_admin_formal_gate_snapshot()
    assert run53.run_id == "Run53"
    assert run53.snapshot_status == "historical"
    assert run53.is_live is False
    with pytest.raises(ValidationError):
        run53.run_id = "replacement-run"  # type: ignore[misc]

    headers = {"Authorization": f"Bearer {_admin_token(client)}"}
    current = client.get("/api/v1/admin/formal-gates/current", headers=headers)
    assert current.status_code == 200, current.text
    payload = current.json()["data"]
    assert payload["candidate_sha"] == CANDIDATE_SHA
    assert payload["overall_delivery_gate"] == "NOT_VERIFIED"
    assert {item["status"] for item in payload["gates"].values()} == {"NOT_VERIFIED"}


def test_current_provider_projection_rejects_a_sealed_run_without_three_bound_personas() -> None:
    """A terminal receipt alone must not advertise formal Provider acceptance."""

    with SessionLocal() as db:
        _sealed_provider_run(db, run_id="projection-needs-bundle")
        projection = get_current_formal_gate_projection(db)
    assert projection["gates"]["provider"]["status"] == "NOT_VERIFIED"


def _safe_v2_report(
    *,
    reservation: dict[str, object],
    anchor: object,
    custodian_private_key: Ed25519PrivateKey,
    run_id: str,
    session_id: str,
    count: int,
) -> dict[str, object]:
    """Build only the strict public terminal envelope, never a case payload."""

    report: dict[str, object] = {
        "contract_version": "eduagent.formal-v2-report.v1",
        "reservation_id": reservation["reservation_id"],
        "run_id": run_id,
        "candidate_sha": CANDIDATE_SHA,
        "candidate_branch": "codex/formal-delivery-preprod",
        "session_id": session_id,
        "dataset_id": getattr(anchor, "dataset_id"),
        "dataset_version": getattr(anchor, "dataset_version"),
        "dataset_manifest_sha256": getattr(anchor, "dataset_manifest_sha256"),
        "threshold_contract_sha256": getattr(anchor, "threshold_contract_sha256"),
        "runner_sha256": getattr(anchor, "allowed_runner_sha256"),
        "producer_version": getattr(anchor, "allowed_producer_version"),
        "config_sha256": "9" * 64,
        "input_sha256": "a" * 64,
        "trace_id": f"formal-v2-{run_id}",
        "dimension": getattr(anchor, "dimension"),
        "outcomes": {
            "passed": count,
            "failed": 0,
            "timeout": 0,
            "fallback": 0,
            "aborted": 0,
            "skipped": 0,
        },
        "denominator": count,
        "case_total": count,
        "gate_results": [{"name": "content_quality", "required": True, "passed": True}],
        "actual_cost_cny_micros": count,
        "logical_dispatches": count,
        "physical_dispatches": count,
    }
    report["report_sha256"] = canonical_sha256(report)
    report["signature"] = build_formal_v2_report_signature(report, custodian_private_key)
    return report


def test_v2_terminal_report_requires_exact_schema_hash_and_reserved_dispatch_limits() -> None:
    custodian = Ed25519PrivateKey.generate()
    receipt_key = Ed25519PrivateKey.generate()
    with SessionLocal() as db:
        anchor = register_evaluation_trust_anchor(
            db,
            anchor_id="strict-schema-v2",
            dataset_id="strict-schema-v2",
            dataset_version="v2",
            dataset_manifest_sha256="b" * 64,
            threshold_contract_sha256="c" * 64,
            case_count=1,
            custodian_key_id="custodian-strict-v2",
            custodian_public_key=_public_key_b64(custodian),
            allowed_runner_sha256="8" * 64,
            allowed_producer_version="formal-v2-runner.v1",
        )
        db.commit()
        with pytest.raises(FormalEvidenceError, match="physical_dispatch_limit <= 200"):
            reserve_v2_holdout(
                db,
                anchor_id=anchor.anchor_id,
                candidate_sha=CANDIDATE_SHA,
                candidate_branch="codex/formal-delivery-preprod",
                session_id="formal-v2-over-limit",
                runner_sha256="8" * 64,
                config_sha256="9" * 64,
                budget_limit_cny_micros=100,
                logical_dispatch_limit=201,
                physical_dispatch_limit=201,
                ticket_secret=TICKET_SECRET,
                receipt_signing_private_key=receipt_key,
            )
        reservation = reserve_v2_holdout(
            db,
            anchor_id=anchor.anchor_id,
            candidate_sha=CANDIDATE_SHA,
            candidate_branch="codex/formal-delivery-preprod",
            session_id="formal-v2-strict-schema",
            runner_sha256="8" * 64,
            config_sha256="9" * 64,
            budget_limit_cny_micros=100,
            logical_dispatch_limit=1,
            physical_dispatch_limit=1,
            ticket_secret=TICKET_SECRET,
            receipt_signing_private_key=receipt_key,
        )
        report = _safe_v2_report(
            reservation=reservation,
            anchor=anchor,
            custodian_private_key=custodian,
            run_id="formal-v2-strict-schema-report",
            session_id="formal-v2-strict-schema",
            count=1,
        )
        report.pop("report_sha256")
        report["signature"] = "placeholder"
        with pytest.raises(FormalEvidenceError, match="schema mismatch"):
            import_signed_v2_terminal_report(
                db,
                report=report,
                execution_ticket=str(reservation["execution_ticket"]),
                ticket_secret=TICKET_SECRET,
            )

def test_v2_terminal_report_exceeding_signed_dispatch_limits_is_rejected_and_consumed() -> None:
    """A valid custodian signature cannot raise the one-time dispatch caps."""

    custodian = Ed25519PrivateKey.generate()
    receipt_key = Ed25519PrivateKey.generate()
    with SessionLocal() as db:
        anchor = register_evaluation_trust_anchor(
            db,
            anchor_id="dispatch-cap-v2",
            dataset_id="dispatch-cap-v2",
            dataset_version="v2",
            dataset_manifest_sha256="b" * 64,
            threshold_contract_sha256="c" * 64,
            case_count=1,
            custodian_key_id="custodian-dispatch-cap-v2",
            custodian_public_key=_public_key_b64(custodian),
            allowed_runner_sha256="8" * 64,
            allowed_producer_version="formal-v2-runner.v1",
        )
        db.commit()
        reservation = reserve_v2_holdout(
            db,
            anchor_id=anchor.anchor_id,
            candidate_sha=CANDIDATE_SHA,
            candidate_branch="codex/formal-delivery-preprod",
            session_id="formal-v2-dispatch-limit",
            runner_sha256="8" * 64,
            config_sha256="9" * 64,
            budget_limit_cny_micros=100,
            logical_dispatch_limit=1,
            physical_dispatch_limit=1,
            ticket_secret=TICKET_SECRET,
            receipt_signing_private_key=receipt_key,
        )
        report = _safe_v2_report(
            reservation=reservation,
            anchor=anchor,
            custodian_private_key=custodian,
            run_id="formal-v2-dispatch-limit-report",
            session_id="formal-v2-dispatch-limit",
            count=1,
        )
        report["physical_dispatches"] = 2
        unsigned = {
            key: value
            for key, value in report.items()
            if key not in {"report_sha256", "signature"}
        }
        report["report_sha256"] = canonical_sha256(unsigned)
        report["signature"] = build_formal_v2_report_signature(report, custodian)
        with pytest.raises(FormalEvidenceError, match="physical dispatches exceed reserved limit"):
            import_signed_v2_terminal_report(
                db,
                report=report,
                execution_ticket=str(reservation["execution_ticket"]),
                ticket_secret=TICKET_SECRET,
            )
        status = db.execute(
            text("SELECT status FROM eval_split_reservation WHERE run_id = :run_id"),
            {"run_id": reservation["reservation_id"]},
        ).scalar_one()
        assert status == "FAILED"


def test_internal_v2_terminal_import_is_capability_only_and_one_time(
    client: TestClient,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """No admin/client PASS endpoint exists; only a one-time ticket imports it."""

    custodian = Ed25519PrivateKey.generate()
    receipt_key = Ed25519PrivateKey.generate()
    secret_path = tmp_path / "formal-v2-execution-ticket.secret"
    secret_path.write_text(TICKET_SECRET, encoding="utf-8")
    monkeypatch.setenv("FORMAL_V2_EXECUTION_TICKET_SECRET_FILE", str(secret_path))
    assert load_formal_v2_execution_ticket_secret() == TICKET_SECRET
    with SessionLocal() as db:
        anchor = register_evaluation_trust_anchor(
            db,
            anchor_id="internal-import-v2",
            dataset_id="internal-import-v2",
            dataset_version="v2",
            dataset_manifest_sha256="b" * 64,
            threshold_contract_sha256="c" * 64,
            case_count=1,
            custodian_key_id="custodian-internal-v2",
            custodian_public_key=_public_key_b64(custodian),
            allowed_runner_sha256="8" * 64,
            allowed_producer_version="formal-v2-runner.v1",
        )
        db.commit()
        reservation = reserve_v2_holdout(
            db,
            anchor_id=anchor.anchor_id,
            candidate_sha=CANDIDATE_SHA,
            candidate_branch="codex/formal-delivery-preprod",
            session_id="formal-v2-internal-import",
            runner_sha256="8" * 64,
            config_sha256="9" * 64,
            budget_limit_cny_micros=100,
            logical_dispatch_limit=1,
            physical_dispatch_limit=1,
            ticket_secret=TICKET_SECRET,
            receipt_signing_private_key=receipt_key,
        )
        report = _safe_v2_report(
            reservation=reservation,
            anchor=anchor,
            custodian_private_key=custodian,
            run_id="formal-v2-internal-import-report",
            session_id="formal-v2-internal-import",
            count=1,
        )

    response = client.post(
        "/api/v1/internal/formal-v2/terminal-report",
        json={"execution_ticket": reservation["execution_ticket"], "report": report},
    )
    assert response.status_code == 200, response.text
    assert response.json()["data"]["status"] == "SEALED_PASS"
    replay = client.post(
        "/api/v1/internal/formal-v2/terminal-report",
        json={"execution_ticket": reservation["execution_ticket"], "report": report},
    )
    assert replay.status_code == 409
    assert client.post("/api/v1/internal/formal-v2/reserve", json={}).status_code == 404

    # A plaintext env value is deliberately ignored: only the mounted secret
    # file may authorize the capability importer.  Neither input secret nor
    # ticket can be reflected in its generic rejection body.
    monkeypatch.delenv("FORMAL_V2_EXECUTION_TICKET_SECRET_FILE", raising=False)
    monkeypatch.setenv("FORMAL_V2_EXECUTION_TICKET_SECRET", "plaintext-secret-must-not-work")
    rejected_ticket = "ticket-must-not-appear-in-response"
    missing_secret = client.post(
        "/api/v1/internal/formal-v2/terminal-report",
        json={"execution_ticket": rejected_ticket, "report": {}},
    )
    assert missing_secret.status_code == 409
    assert rejected_ticket not in missing_secret.text
    assert "plaintext-secret-must-not-work" not in missing_secret.text


def test_provider_terminal_reader_returns_only_safe_terminal_receipt() -> None:
    with SessionLocal() as db:
        run = _sealed_provider_run(db, run_id="terminal-reader-provider")
        reservation = db.scalar(
            text(
                "SELECT reservation_id FROM formal_session_reservation "
                "WHERE id = :reservation_id"
            ).bindparams(reservation_id=run.provider_session_reservation_id)
        )
        receipt = resolve_formal_provider_session_terminal(
            db,
            reservation_id=str(reservation),
        )
    assert receipt == {
        "reservation_id": reservation,
        "run_id": "terminal-reader-provider",
        "run_kind": "provider_acceptance",
        "candidate_sha": CANDIDATE_SHA,
        "session_id": "formal-accept-terminal-reader-provider",
        "terminal_status": "COMPLETED",
        "reason_code": "sealed_pass",
        "formal_acceptance_run_id": run.id,
        "formal_run_status": "SEALED_PASS",
        "report_sha256": "4" * 64,
        "actual_cost_cny_micros": 1,
        "logical_dispatches": 1,
        "physical_dispatches": 1,
        "trace_sha256": None,
    }


def test_current_projection_rejects_historical_knowledge_artifact_without_live_bindings() -> None:
    with SessionLocal() as db:
        run = record_formal_acceptance_run(
            db,
            run_id="historical-kb-run",
            run_kind="knowledge_release",
            candidate_sha=CANDIDATE_SHA,
            candidate_branch="codex/formal-delivery-preprod",
            session_id="historical-kb-session",
            runner_sha256="1" * 64,
            contract_sha256="2" * 64,
            config_sha256="3" * 64,
            report_sha256="4" * 64,
            budget_limit_cny_micros=0,
            actual_cost_cny_micros=0,
            logical_dispatches=0,
            physical_dispatches=0,
            execution_mode="human_authored",
            provider_role="none",
            status="SEALED_PASS",
        )
        record_formal_gate_artifact(
            db,
            formal_acceptance_run_id=run.id,
            gate="knowledge_release",
            course_id=None,
            block_id=None,
            block_revision_hash=None,
            artifact_hash="5" * 64,
            session_id=run.session_id,
            subject_type="knowledge_release",
            subject_identity={
                "knowledge_base_id": "rag-formal-kb",
                "knowledge_base_version": "v1",
                "index_version_id": 1,
                "course_id": None,
            },
            execution_mode="human_authored",
            provider_role="none",
        )
        db.commit()
        projection = get_current_formal_gate_projection(db)
    assert projection["gates"]["formal_knowledge_base"]["status"] == "NOT_VERIFIED"


def _provider_acceptance_reservation(*, reservation_id: str) -> FormalSessionReservation:
    return FormalSessionReservation(
        reservation_id=reservation_id,
        run_id=f"run-{reservation_id}",
        run_kind="provider_acceptance",
        candidate_sha=CANDIDATE_SHA,
        candidate_branch="codex/formal-delivery-preprod",
        session_id=f"session-{reservation_id}",
        runner_sha256="1" * 64,
        contract_sha256="2" * 64,
        config_sha256="3" * 64,
        budget_limit_cny_micros=100,
        logical_dispatch_limit=3,
        physical_dispatch_limit=3,
        data_scope="formal",
        expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
    )


def test_preflight_authorization_is_server_derived_immutable_and_consumed_by_reservation(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A live Provider reservation cannot be created from plan fields alone."""

    import app.services.formal_evidence_service as evidence

    derived_targets_sha = "e" * 64
    derived_release_sha = "c" * 64
    derived_binding_sha = "d" * 64
    monkeypatch.setattr(
        evidence,
        "_derive_formal_preflight_target_facts",
        lambda *_args, **_kwargs: {
            "prepared_targets_sha256": derived_targets_sha,
            "formal_release_sha256": derived_release_sha,
            "formal_binding_sha256": derived_binding_sha,
        },
    )
    with SessionLocal() as db:
        with pytest.raises(FormalEvidenceError, match="preflight_authorization_id"):
            reserve_formal_provider_session(
                db,
                run_kind="provider_acceptance",
                run_id="formal-preflight-provider-run-001",
                candidate_sha=CANDIDATE_SHA,
                candidate_branch="codex/formal-delivery-preprod",
                session_id="formal-accept-aaaaaaaa-001",
                runner_sha256="1" * 64,
                contract_sha256="2" * 64,
                config_sha256="3" * 64,
                budget_limit_cny_micros=80_000_000,
                logical_dispatch_limit=160,
                physical_dispatch_limit=160,
                ticket_secret=PROVIDER_TICKET_SECRET,
            )
        # The coordinator may submit hashes it observed during zero-call
        # preflight, but cannot mint release/binding authority itself.  A
        # stale or fabricated value must be rejected against the live,
        # server-derived target bundle before a reservation can exist.
        with pytest.raises(FormalEvidenceError, match="formal_release_sha256"):
            record_formal_preflight_authorization(
                db,
                authorization_id="preflight-auth-rejected-release",
                candidate_sha=CANDIDATE_SHA,
                candidate_branch="codex/formal-delivery-preprod",
                session_id="formal-accept-aaaaaaaa-rejected",
                run_id="formal-preflight-provider-run-rejected",
                runner_sha256="1" * 64,
                contract_sha256="2" * 64,
                config_sha256="3" * 64,
                budget_limit_cny_micros=80_000_000,
                logical_dispatch_limit=160,
                physical_dispatch_limit=160,
                manifest_sha256="4" * 64,
                preflight_sha256="5" * 64,
                formal_release_sha256="6" * 64,
                formal_binding_sha256=derived_binding_sha,
                clean_worktree_sha256="8" * 64,
                targets=[
                    {"persona": "beginner", "generation_task_id": 101},
                    {"persona": "backend_developer", "generation_task_id": 102},
                    {"persona": "knowledge_operator", "generation_task_id": 103},
                ],
            )
        with pytest.raises(FormalEvidenceError, match="formal_binding_sha256"):
            record_formal_preflight_authorization(
                db,
                authorization_id="preflight-auth-rejected-binding",
                candidate_sha=CANDIDATE_SHA,
                candidate_branch="codex/formal-delivery-preprod",
                session_id="formal-accept-aaaaaaaa-rejected-2",
                run_id="formal-preflight-provider-run-rejected-2",
                runner_sha256="1" * 64,
                contract_sha256="2" * 64,
                config_sha256="3" * 64,
                budget_limit_cny_micros=80_000_000,
                logical_dispatch_limit=160,
                physical_dispatch_limit=160,
                manifest_sha256="4" * 64,
                preflight_sha256="5" * 64,
                formal_release_sha256=derived_release_sha,
                formal_binding_sha256="7" * 64,
                clean_worktree_sha256="8" * 64,
                targets=[
                    {"persona": "beginner", "generation_task_id": 101},
                    {"persona": "backend_developer", "generation_task_id": 102},
                    {"persona": "knowledge_operator", "generation_task_id": 103},
                ],
            )
        authorization = record_formal_preflight_authorization(
            db,
            authorization_id="preflight-auth-001",
            candidate_sha=CANDIDATE_SHA,
            candidate_branch="codex/formal-delivery-preprod",
            session_id="formal-accept-aaaaaaaa-001",
            run_id="formal-preflight-provider-run-001",
            runner_sha256="1" * 64,
            contract_sha256="2" * 64,
            config_sha256="3" * 64,
            budget_limit_cny_micros=80_000_000,
            logical_dispatch_limit=160,
            physical_dispatch_limit=160,
            manifest_sha256="4" * 64,
            preflight_sha256="5" * 64,
            formal_release_sha256=derived_release_sha,
            formal_binding_sha256=derived_binding_sha,
            clean_worktree_sha256="8" * 64,
            targets=[
                {"persona": "beginner", "generation_task_id": 101},
                {"persona": "backend_developer", "generation_task_id": 102},
                {"persona": "knowledge_operator", "generation_task_id": 103},
            ],
        )
        assert authorization["status"] == "AUTHORIZED"
        assert authorization["prepared_targets_sha256"] == derived_targets_sha
        auth_row = db.scalar(
            text(
                "SELECT id FROM formal_preflight_authorization "
                "WHERE authorization_id = 'preflight-auth-001'"
            )
        )
        assert auth_row is not None
        with pytest.raises(FormalEvidenceError, match="preflight authorization binding mismatch"):
            reserve_formal_provider_session(
                db,
                run_kind="provider_acceptance",
                run_id="formal-preflight-provider-run-001",
                candidate_sha=CANDIDATE_SHA,
                candidate_branch="codex/formal-delivery-preprod",
                session_id="formal-accept-aaaaaaaa-001",
                runner_sha256="1" * 64,
                contract_sha256="2" * 64,
                config_sha256="f" * 64,
                budget_limit_cny_micros=80_000_000,
                logical_dispatch_limit=160,
                physical_dispatch_limit=160,
                ticket_secret=PROVIDER_TICKET_SECRET,
                preflight_authorization_id="preflight-auth-001",
            )
        reservation = reserve_formal_provider_session(
            db,
            run_kind="provider_acceptance",
            run_id="formal-preflight-provider-run-001",
            candidate_sha=CANDIDATE_SHA,
            candidate_branch="codex/formal-delivery-preprod",
            session_id="formal-accept-aaaaaaaa-001",
            runner_sha256="1" * 64,
            contract_sha256="2" * 64,
            config_sha256="3" * 64,
            budget_limit_cny_micros=80_000_000,
            logical_dispatch_limit=160,
            physical_dispatch_limit=160,
            ticket_secret=PROVIDER_TICKET_SECRET,
            preflight_authorization_id="preflight-auth-001",
        )
        row = db.scalar(
            text(
                "SELECT preflight_authorization_id FROM formal_session_reservation "
                "WHERE reservation_id = :reservation_id"
            ),
            {"reservation_id": reservation["reservation_id"]},
        )
        assert row == auth_row
        immutable = db.get(FormalPreflightAuthorization, auth_row)
        assert immutable is not None
        immutable.status = "REVOKED"
        with pytest.raises(RuntimeError, match="append-only"):
            db.commit()
        db.rollback()


def _opaque_task_binding(
    *,
    reservation_id: int,
    bundle_id: str,
    persona: str,
    generation_task_id: int,
) -> FormalSessionTaskBinding:
    """Minimal FK-free fixture for ledger-shape tests; resolver is mocked."""

    return FormalSessionTaskBinding(
        reservation_id=reservation_id,
        bundle_id=bundle_id,
        persona=persona,
        generation_task_id=generation_task_id,
        # A provider-acceptance bundle must have one distinct server-derived
        # profile and course per persona.  These are deliberately opaque here:
        # resolver-shape tests do not need real FK rows, but must still honor
        # the ledger's uniqueness contract.
        learner_profile_id=generation_task_id,
        course_id=generation_task_id,
        course_knowledge_binding_id=generation_task_id,
        candidate_sha=CANDIDATE_SHA,
        initial_task_status="created",
        initial_provider_request_count=0,
        initial_model_repair_count=0,
        data_scope="formal",
        binding_sha256="0" * 64,
    )


def test_three_persona_bundle_is_atomic_and_rejects_extra_client_target_fields(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.services.formal_evidence_service as evidence

    # This unit isolates all-or-nothing row insertion; receipt/target authority
    # is covered by the preflight bridge regressions below.
    monkeypatch.setattr(
        evidence,
        "_assert_preflight_authorization_targets_for_bundle",
        lambda *_args, **_kwargs: None,
    )

    with SessionLocal() as db:
        reservation = _provider_acceptance_reservation(reservation_id="bundle-atomic")
        db.add(reservation)
        db.commit()

        def fail_second(*_args, target, **kwargs):
            if target["persona"] == "backend_developer":
                raise FormalEvidenceError("synthetic_target_failure")
            return _opaque_task_binding(
                reservation_id=kwargs["reservation"].id,
                bundle_id=kwargs["bundle_id"],
                persona=str(target["persona"]),
                generation_task_id=int(target["generation_task_id"]),
            )

        monkeypatch.setattr(evidence, "_prepare_formal_session_task_binding", fail_second)
        targets = [
            {"persona": "beginner", "generation_task_id": 11},
            {"persona": "backend_developer", "generation_task_id": 12},
            {"persona": "knowledge_operator", "generation_task_id": 13},
        ]
        with pytest.raises(FormalEvidenceError, match="synthetic_target_failure"):
            bind_formal_session_task_bundle(
                db, reservation_id=reservation.reservation_id, targets=targets
            )
        assert db.query(FormalSessionTaskBinding).count() == 0
        with pytest.raises(FormalEvidenceError, match="target shape"):
            bind_formal_session_task_bundle(
                db,
                reservation_id=reservation.reservation_id,
                targets=[
                    {
                        "persona": "beginner",
                        "generation_task_id": 11,
                        "course_id": 999,
                    }
                ],
            )

        def succeed(*_args, target, **kwargs):
            return _opaque_task_binding(
                reservation_id=kwargs["reservation"].id,
                bundle_id=kwargs["bundle_id"],
                persona=str(target["persona"]),
                generation_task_id=int(target["generation_task_id"]),
            )

        monkeypatch.setattr(evidence, "_prepare_formal_session_task_binding", succeed)
        result = bind_formal_session_task_bundle(
            db, reservation_id=reservation.reservation_id, targets=targets
        )
        assert set(result) == {"beginner", "backend_developer", "knowledge_operator"}
        assert len({binding.bundle_id for binding in result.values()}) == 1
        assert db.query(FormalSessionTaskBinding).count() == 3


def test_single_persona_binding_writer_is_retired_to_prevent_partial_dispatch_plan() -> None:
    """Only the exact three-persona batch writer may create formal bindings."""

    with SessionLocal() as db:
        reservation = _provider_acceptance_reservation(reservation_id="no-single-bind")
        db.add(reservation)
        db.commit()
        with pytest.raises(FormalEvidenceError, match="atomic three-persona bundle"):
            bind_formal_session_task(
                db,
                reservation_id=reservation.reservation_id,
                persona="beginner",
                generation_task_id=77,
            )
        assert db.query(FormalSessionTaskBinding).count() == 0


def test_post_seal_binding_resolution_requires_the_exact_three_persona_bundle() -> None:
    """One forged sealed binding cannot authorize post-seal promotion alone."""

    with SessionLocal() as db:
        run = _sealed_provider_run(db, run_id="sealed-bundle-shape")
        reservation = db.get(FormalSessionReservation, run.provider_session_reservation_id)
        assert reservation is not None
        db.add(
            _opaque_task_binding(
                reservation_id=reservation.id,
                bundle_id="incomplete-sealed-bundle",
                persona="beginner",
                generation_task_id=9901,
            )
        )
        db.commit()
        with pytest.raises(FormalEvidenceError, match="exactly three persona bindings"):
            resolve_sealed_formal_session_task_binding(
                db,
                formal_acceptance_run_id=run.id,
                persona="beginner",
                generation_task_id=9901,
            )


def test_predispatch_resolver_requires_current_stage4_guard_and_zero_counters(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import app.services.formal_evidence_service as evidence

    with SessionLocal() as db:
        user = UserAccount(
            username="guarded-formal-user",
            password_hash=hash_password("123456"),
            role="user",
            status="active",
        )
        db.add(user)
        db.flush()
        task = GenerationTask(
            user_id=user.id,
            status="running",
            generation_options={},
            worker_owner="formal-worker",
            lease_epoch=1,
            lease_token="current-lease-token",
            lease_expires_at=datetime.now(timezone.utc) + timedelta(minutes=5),
            deadline_at=datetime.now(timezone.utc) + timedelta(minutes=5),
            provider_request_count=0,
            model_repair_count=0,
        )
        reservation = _provider_acceptance_reservation(reservation_id="guarded-dispatch")
        db.add_all([task, reservation])
        db.flush()
        bindings = [
            _opaque_task_binding(
                reservation_id=reservation.id,
                bundle_id="atomic-bundle",
                persona="beginner",
                generation_task_id=task.id,
            ),
            _opaque_task_binding(
                reservation_id=reservation.id,
                bundle_id="atomic-bundle",
                persona="backend_developer",
                generation_task_id=901,
            ),
            _opaque_task_binding(
                reservation_id=reservation.id,
                bundle_id="atomic-bundle",
                persona="knowledge_operator",
                generation_task_id=902,
            ),
        ]
        db.add_all(bindings)
        db.commit()

        observed: dict[str, object] = {}

        def verify(*_args, binding, reservation, allow_sealed, claimed_task_id=None):
            observed.update(
                {
                    "binding": binding,
                    "reservation": reservation,
                    "allow_sealed": allow_sealed,
                    "claimed_task_id": claimed_task_id,
                }
            )
            return binding

        monkeypatch.setattr(evidence, "_load_and_verify_formal_task_binding", verify)
        guard = GenerationRuntimeGuard(
            task_id=task.id,
            worker_owner="formal-worker",
            lease_epoch=1,
            lease_token="current-lease-token",
        )
        resolved = resolve_formal_session_task_binding_for_dispatch(
            db,
            reservation_id=reservation.reservation_id,
            persona="beginner",
            runtime_guard=guard,
        )
        assert resolved.persona == "beginner"
        assert observed["allow_sealed"] is False
        assert observed["claimed_task_id"] == task.id

        with pytest.raises(FormalEvidenceError, match="runtime guard"):
            resolve_formal_session_task_binding_for_dispatch(
                db,
                reservation_id=reservation.reservation_id,
                persona="beginner",
                runtime_guard=GenerationRuntimeGuard(
                    task_id=task.id,
                    worker_owner="formal-worker",
                    lease_epoch=1,
                    lease_token="wrong-token",
                ),
            )
