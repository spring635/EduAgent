from __future__ import annotations

from decimal import Decimal

import pytest
from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.db.base import Base
from app.models.course import Course
from app.models.generation import AgentLog, GenerationTask
from app.models.user import UserAccount
from app.services.canonical_hash_service import canonical_sha256
from app.services.courseware_evidence_adapter import read_task_owned_evidence_sidecar
from app.services.evidence_sidecar_service import EvidenceSidecarIntegrityError
from app.services.personalized_rag_resource_service import build_rule_rag_package


@pytest.fixture
def session_factory():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(bind=engine)
    return engine, sessionmaker(bind=engine, class_=Session, future=True)


def _owned_course(db: Session, *, options=None):
    user = UserAccount(
        username=f"task4-owner-{id(db)}",
        password_hash="not-used",
        role="user",
        status="active",
    )
    db.add(user)
    db.flush()
    course = Course(
        user_id=user.id,
        title="Task-owned evidence course",
        domain="AI",
        topic="RAG",
        status="published",
        review_status="approved",
    )
    db.add(course)
    db.flush()
    task = GenerationTask(
        user_id=user.id,
        status="completed",
        current_stage="completed",
        progress=Decimal("100.00"),
        generation_options=dict(options or {}),
        result_course_id=course.id,
    )
    db.add(task)
    db.flush()
    course.generation_task_id = task.id
    db.commit()
    db.refresh(course)
    db.refresh(task)
    return course, task


def _phase4_package(segment: str = "backend_developer"):
    return build_rule_rag_package(segment)


def _add_pointer_and_log(
    db: Session,
    task: GenerationTask,
    course: Course,
    *,
    package,
):
    zeros = "0" * 64
    policy = {
        "contract_version": "phase6.evidence-sidecar.v1",
        "required": True,
        "task_id": task.id,
        "course_id": course.id,
        "phase4_package_sha256": canonical_sha256(package),
        "artifact_binding_set_sha256": zeros,
    }
    log = AgentLog(
        task_id=task.id,
        agent_key="evidence_sidecar",
        agent_name="EvidenceSidecarBuilder",
        status="success",
        input_data={"policy": policy},
        output_data={"evidence_sidecar": {"safe": "sentinel"}},
        summary="Deterministic task-owned evidence sidecar committed.",
    )
    db.add(log)
    db.flush()
    task.generation_options = {
        "_evidence_sidecar_policy": policy,
        "_evidence_sidecar_meta": {
            "contract_version": "phase6.evidence-sidecar.v1",
            "task_id": task.id,
            "course_id": course.id,
            "agent_log_id": log.id,
            "sidecar_sha256": zeros,
        },
    }
    db.commit()
    db.refresh(task)
    return log


def _add_historical_isolate(db: Session, task: GenerationTask, course: Course):
    operation_id = "task4-historical-isolate"
    occurred_at = "2026-07-19T00:00:00+00:00"
    output_data = {
        "contract_version": "phase6.isolate.v1",
        "operation_id": operation_id,
        "validation_status": "isolated",
        "task_id": task.id,
        "course_id": course.id,
        "isolated_references": [
            {
                "chunk_id": "knowledge://historical/rag/chunk-01",
                "occurrence_count": 1,
                "slide_ids": [1],
                "reason": "missing_immutable_evidence_snapshot",
                "original_reference_preserved": True,
                "replacement_chunk_id": None,
            }
        ],
        "similarity_backfill_used": False,
        "source_replacement_performed": False,
    }
    output_sha256 = canonical_sha256(output_data)
    input_data = {
        "contract_version": "phase6.isolate.v1",
        "operation_id": operation_id,
        "mode": "historical_isolate",
        "task_id": task.id,
        "course_id": course.id,
        "candidate_set_sha256": "1" * 64,
        "backup_sha256": "2" * 64,
        "occurred_at": occurred_at,
        "output_sha256": output_sha256,
    }
    log = AgentLog(
        task_id=task.id,
        agent_key="evidence_validation",
        agent_name="EvidenceValidator",
        status="success",
        input_data=input_data,
        output_data=output_data,
        summary="Phase6 historical evidence isolate: 1 invalid references retained.",
    )
    db.add(log)
    db.flush()
    task.generation_options = {
        "_evidence_meta": {
            "contract_version": "phase6.isolate.v1",
            "operation_id": operation_id,
            "status": "isolated",
            "validation_log_id": log.id,
            "occurred_at": occurred_at,
            "output_sha256": output_sha256,
        },
        "_evidence_sidecar_policy": {"malformed": True},
        "_evidence_sidecar_meta": {"malformed": True},
    }
    db.commit()


def test_legacy_seed_or_unowned_course_is_not_available(session_factory):
    _, factory = session_factory
    with factory() as db:
        course, _ = _owned_course(db)
        result = read_task_owned_evidence_sidecar(
            db,
            course=course,
            phase4_package=None,
        )
        assert result.status == "not_available"
        assert result.sidecar is None

        course.generation_task_id = None
        db.commit()
        result = read_task_owned_evidence_sidecar(
            db,
            course=course,
            phase4_package=None,
        )
        assert result.status == "not_available"


def test_historical_isolate_precedes_current_sidecar(monkeypatch, session_factory):
    _, factory = session_factory
    with factory() as db:
        course, task = _owned_course(db)
        _add_historical_isolate(db, task, course)
        monkeypatch.setattr(
            "app.services.courseware_evidence_adapter.audit_connection",
            lambda *args, **kwargs: pytest.fail("isolated evidence must not be read"),
        )

        result = read_task_owned_evidence_sidecar(
            db,
            course=course,
            phase4_package=object(),
        )

        assert result.status == "isolated"
        assert result.sidecar is None

        task.generation_options = {"_evidence_meta": None}
        db.commit()
        assert read_task_owned_evidence_sidecar(
            db,
            course=course,
            phase4_package=object(),
        ).status == "tampered"


def test_historical_isolate_requires_exact_log_output_hash(session_factory):
    _, factory = session_factory
    with factory() as db:
        course, task = _owned_course(db)
        _add_historical_isolate(db, task, course)
        log = db.query(AgentLog).filter_by(
            task_id=task.id,
            agent_key="evidence_validation",
        ).one()
        log.output_data = {
            **log.output_data,
            "source_replacement_performed": True,
        }
        db.commit()

        result = read_task_owned_evidence_sidecar(
            db,
            course=course,
            phase4_package=object(),
        )

        assert result.status == "tampered"
        assert result.sidecar is None


def test_historical_isolate_rejects_malformed_reference_even_with_matching_hash(
    session_factory,
):
    _, factory = session_factory
    with factory() as db:
        course, task = _owned_course(db)
        _add_historical_isolate(db, task, course)
        log = db.query(AgentLog).filter_by(
            task_id=task.id,
            agent_key="evidence_validation",
        ).one()
        output_data = {
            **log.output_data,
            "isolated_references": [{"prompt": "must never be trusted"}],
        }
        output_sha256 = canonical_sha256(output_data)
        log.output_data = output_data
        log.input_data = {
            **log.input_data,
            "output_sha256": output_sha256,
        }
        log.summary = (
            "Phase6 historical evidence isolate: 1 invalid references retained."
        )
        options = dict(task.generation_options)
        options["_evidence_meta"] = {
            **options["_evidence_meta"],
            "output_sha256": output_sha256,
        }
        task.generation_options = options
        db.commit()

        assert read_task_owned_evidence_sidecar(
            db,
            course=course,
            phase4_package=object(),
        ).status == "tampered"


def test_historical_isolate_preserves_duplicate_slide_occurrences(session_factory):
    _, factory = session_factory
    with factory() as db:
        course, task = _owned_course(db)
        _add_historical_isolate(db, task, course)
        log = db.query(AgentLog).filter_by(
            task_id=task.id,
            agent_key="evidence_validation",
        ).one()
        reference = {
            **log.output_data["isolated_references"][0],
            "occurrence_count": 2,
            "slide_ids": [1, 1],
        }
        output_data = {
            **log.output_data,
            "isolated_references": [reference],
        }
        output_sha256 = canonical_sha256(output_data)
        log.output_data = output_data
        log.input_data = {
            **log.input_data,
            "output_sha256": output_sha256,
        }
        options = dict(task.generation_options)
        options["_evidence_meta"] = {
            **options["_evidence_meta"],
            "output_sha256": output_sha256,
        }
        task.generation_options = options
        db.commit()

        assert read_task_owned_evidence_sidecar(
            db,
            course=course,
            phase4_package=object(),
        ).status == "isolated"


def test_required_policy_without_exact_pointer_or_log_is_missing(session_factory):
    _, factory = session_factory
    zeros = "0" * 64
    with factory() as db:
        course, task = _owned_course(db)
        package = _phase4_package()
        task.generation_options = {
            "_evidence_sidecar_policy": {
                "contract_version": "phase6.evidence-sidecar.v1",
                "required": True,
                "task_id": task.id,
                "course_id": course.id,
                "phase4_package_sha256": canonical_sha256(package),
                "artifact_binding_set_sha256": zeros,
            }
        }
        db.commit()

        missing_pointer = read_task_owned_evidence_sidecar(
            db,
            course=course,
            phase4_package=package,
        )
        assert missing_pointer.status == "missing"
        assert read_task_owned_evidence_sidecar(
            db,
            course=course,
            phase4_package=None,
        ).status == "tampered"
        assert read_task_owned_evidence_sidecar(
            db,
            course=course,
            phase4_package=_phase4_package("beginner"),
        ).status == "tampered"

        task.generation_options = {
            **task.generation_options,
            "_evidence_sidecar_meta": {
                "contract_version": "phase6.evidence-sidecar.v1",
                "task_id": task.id,
                "course_id": course.id,
                "agent_log_id": 999999,
                "sidecar_sha256": zeros,
            },
        }
        db.commit()
        missing_log = read_task_owned_evidence_sidecar(
            db,
            course=course,
            phase4_package=package,
        )
        assert missing_log.status == "missing"


def test_exact_log_with_absent_payload_is_missing_but_null_is_tampered(
    session_factory,
):
    _, factory = session_factory
    with factory() as db:
        course, task = _owned_course(db)
        package = _phase4_package()
        log = _add_pointer_and_log(db, task, course, package=package)
        exact_meta = {
            "contract_version": "phase6.evidence-sidecar.v1",
            "deterministic": True,
            "contributes_to_result": False,
            "attempt_count": 0,
            "retry_count": 0,
            "repair_count": 0,
            "physical_dispatch_count": 0,
            "fallback_used": False,
            "synthetic_trace": False,
        }
        log.output_data = {"_evidence_sidecar_meta": exact_meta}
        db.commit()
        assert read_task_owned_evidence_sidecar(
            db,
            course=course,
            phase4_package=package,
        ).status == "missing"

        log.agent_name = "MalformedSidecarWriter"
        db.commit()
        assert read_task_owned_evidence_sidecar(
            db,
            course=course,
            phase4_package=package,
        ).status == "tampered"

        log.agent_name = "EvidenceSidecarBuilder"
        log.output_data = {"_evidence_sidecar_meta": {"safe": True}}
        db.commit()
        assert read_task_owned_evidence_sidecar(
            db,
            course=course,
            phase4_package=package,
        ).status == "tampered"

        log.output_data = {"evidence_sidecar": None}
        db.commit()
        assert read_task_owned_evidence_sidecar(
            db,
            course=course,
            phase4_package=package,
        ).status == "tampered"


def test_null_current_pointer_and_orphan_sidecar_are_tampered(session_factory):
    _, factory = session_factory
    with factory() as db:
        course, task = _owned_course(db)
        task.generation_options = {"_evidence_sidecar_policy": None}
        db.commit()
        assert read_task_owned_evidence_sidecar(
            db,
            course=course,
            phase4_package=None,
        ).status == "tampered"


def test_pointer_to_other_task_and_duplicate_sidecars_are_tampered(session_factory):
    _, factory = session_factory
    zeros = "0" * 64
    with factory() as db:
        course, task = _owned_course(db)
        package = _phase4_package()
        other_task = GenerationTask(
            user_id=course.user_id,
            status="completed",
            current_stage="completed",
            progress=Decimal("100.00"),
            generation_options={},
            result_course_id=course.id,
        )
        db.add(other_task)
        db.flush()
        foreign_log = AgentLog(
            task_id=other_task.id,
            agent_key="evidence_sidecar",
            agent_name="EvidenceSidecarBuilder",
            status="success",
            output_data={"evidence_sidecar": {"foreign": True}},
        )
        db.add(foreign_log)
        db.flush()
        task.generation_options = {
            "_evidence_sidecar_policy": {
                "contract_version": "phase6.evidence-sidecar.v1",
                "required": True,
                "task_id": task.id,
                "course_id": course.id,
                "phase4_package_sha256": canonical_sha256(package),
                "artifact_binding_set_sha256": zeros,
            },
            "_evidence_sidecar_meta": {
                "contract_version": "phase6.evidence-sidecar.v1",
                "task_id": task.id,
                "course_id": course.id,
                "agent_log_id": foreign_log.id,
                "sidecar_sha256": zeros,
            },
        }
        db.commit()
        assert read_task_owned_evidence_sidecar(
            db,
            course=course,
            phase4_package=package,
        ).status == "tampered"

        exact_log = AgentLog(
            task_id=task.id,
            agent_key="evidence_sidecar",
            agent_name="EvidenceSidecarBuilder",
            status="success",
            output_data={"evidence_sidecar": {"exact": True}},
        )
        duplicate_log = AgentLog(
            task_id=task.id,
            agent_key="evidence_sidecar",
            agent_name="EvidenceSidecarBuilder",
            status="success",
            output_data={"evidence_sidecar": {"duplicate": True}},
        )
        db.add_all((exact_log, duplicate_log))
        db.flush()
        options = dict(task.generation_options)
        options["_evidence_sidecar_meta"] = {
            **options["_evidence_sidecar_meta"],
            "agent_log_id": exact_log.id,
        }
        task.generation_options = options
        db.commit()
        assert read_task_owned_evidence_sidecar(
            db,
            course=course,
            phase4_package=package,
        ).status == "tampered"

        task.generation_options = {}
        db.add(
            AgentLog(
                task_id=task.id,
                agent_key="evidence_sidecar",
                agent_name="EvidenceSidecarBuilder",
                status="success",
                output_data={"evidence_sidecar": {"orphan": True}},
            )
        )
        db.commit()
        assert read_task_owned_evidence_sidecar(
            db,
            course=course,
            phase4_package=None,
        ).status == "tampered"


def test_pointer_without_policy_or_wrong_exact_owner_is_tampered(session_factory):
    _, factory = session_factory
    zeros = "0" * 64
    with factory() as db:
        course, task = _owned_course(db)
        task.generation_options = {
            "_evidence_sidecar_meta": {
                "contract_version": "phase6.evidence-sidecar.v1",
                "task_id": task.id,
                "course_id": course.id,
                "agent_log_id": 1,
                "sidecar_sha256": zeros,
            }
        }
        db.commit()
        assert read_task_owned_evidence_sidecar(
            db,
            course=course,
            phase4_package=object(),
        ).status == "tampered"

        task.result_course_id = course.id
        task.user_id = course.user_id + 1000
        db.commit()
        assert read_task_owned_evidence_sidecar(
            db,
            course=course,
            phase4_package=None,
        ).status == "tampered"

        task.generation_options = {}
        task.result_course_id = course.id + 1000
        db.commit()
        assert read_task_owned_evidence_sidecar(
            db,
            course=course,
            phase4_package=None,
        ).status == "tampered"


def test_service_never_falls_back_to_a_newer_or_other_task(
    monkeypatch,
    session_factory,
):
    _, factory = session_factory
    with factory() as db:
        course, exact_task = _owned_course(db)
        other_task = GenerationTask(
            user_id=course.user_id,
            status="completed",
            current_stage="completed",
            progress=Decimal("100.00"),
            generation_options={"_evidence_sidecar_policy": {"other": True}},
            result_course_id=course.id,
        )
        db.add(other_task)
        db.commit()
        assert other_task.id > exact_task.id
        monkeypatch.setattr(
            "app.services.courseware_evidence_adapter.audit_connection",
            lambda *args, **kwargs: pytest.fail("another task must not be inspected"),
        )

        result = read_task_owned_evidence_sidecar(
            db,
            course=course,
            phase4_package=None,
        )

        assert result.status == "not_available"


def test_exact_pointer_is_read_only_and_audit_failure_is_fail_closed(
    monkeypatch,
    session_factory,
):
    engine, factory = session_factory
    with factory() as db:
        course, task = _owned_course(db)
        package = _phase4_package()
        _add_pointer_and_log(db, task, course, package=package)
        sentinel = object()
        observed = {}

        def audit(connection, **kwargs):
            observed.update(kwargs)
            observed["connection"] = connection
            return sentinel

        monkeypatch.setattr(
            "app.services.courseware_evidence_adapter.audit_connection",
            audit,
        )
        statements = []

        def capture_statement(_conn, _cursor, statement, *_args):
            statements.append(statement.strip().upper())

        event.listen(engine, "before_cursor_execute", capture_statement)
        result = read_task_owned_evidence_sidecar(
            db,
            course=course,
            phase4_package=package,
        )
        event.remove(engine, "before_cursor_execute", capture_statement)

        assert result.status == "available"
        assert result.sidecar is sentinel
        assert observed["task_id"] == task.id
        assert observed["course_id"] == course.id
        assert observed["sidecar_required"] is True
        assert statements
        assert all(statement.startswith("SELECT") for statement in statements)
        assert not db.new
        assert not db.dirty
        assert not db.deleted

        def fail_audit(*_args, **_kwargs):
            raise EvidenceSidecarIntegrityError("internal package mismatch detail")

        monkeypatch.setattr(
            "app.services.courseware_evidence_adapter.audit_connection",
            fail_audit,
        )
        failed = read_task_owned_evidence_sidecar(
            db,
            course=course,
            phase4_package=package,
        )
        assert failed.status == "tampered"
        assert failed.sidecar is None
