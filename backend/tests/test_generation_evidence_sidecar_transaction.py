from __future__ import annotations

from dataclasses import replace
from decimal import Decimal
from importlib import import_module
from pathlib import Path
import shutil

import pytest
from sqlalchemy import create_engine, event, func, select, update
from sqlalchemy.orm import Session, sessionmaker
from sqlalchemy.pool import StaticPool

from app.core.config import get_settings
from app.db.base import Base
from app.models.course import (
    Course,
    CourseSlide,
    CourseTestItem,
    LearningPath,
    PracticeGuide,
    UserCourse,
)
from app.models.generation import AgentLog, GenerationTask, LearningGoal, ReviewReport
from app.models.knowledge import ArtifactSourceLineage
from app.models.user import UserAccount
from app.schemas.evidence_sidecar import EvidenceSidecar
from app.schemas.personalized_rag import RagQualityGateResult
from app.services.canonical_hash_service import canonical_sha256


@pytest.fixture(autouse=True)
def _disable_paid_provider(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "none")
    get_settings.cache_clear()
    try:
        yield
    finally:
        get_settings.cache_clear()


def _session_factory():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
        future=True,
    )
    Base.metadata.create_all(bind=engine)
    return engine, sessionmaker(bind=engine, class_=Session, future=True)


def _formal_task(db: Session) -> tuple[GenerationTask, LearningGoal]:
    user = UserAccount(
        username="task3-sidecar-owner",
        password_hash="not-used",
        role="user",
        status="active",
    )
    db.add(user)
    db.flush()
    goal = LearningGoal(
        user_id=user.id,
        raw_input="Build a deployable RAG knowledge-base Q&A service",
        domain="AI",
        topic="RAG",
        confirmed=True,
    )
    db.add(goal)
    db.flush()
    task = GenerationTask(
        user_id=user.id,
        learning_goal_id=goal.id,
        status="running",
        current_stage="target_recognition",
        progress=Decimal("0.00"),
        generation_options={
            "generation_mode": "full",
            "course_variant": "formal",
            "is_preview": False,
            "rag_seed_enabled": False,
            "_task_meta": {
                "contract_version": "1.0",
                "current_stage": "target_recognition",
                "execution_mode": "live",
                "profile_source": "unknown",
                "metrics_status": "not_measured",
            },
        },
    )
    db.add(task)
    db.commit()
    db.refresh(task)
    db.refresh(goal)
    return task, goal


def _prepared_formal_generation(db: Session):
    orchestrator = import_module("app.agents.mock_orchestrator")
    source_service = import_module("app.services.generation_source_service")
    task, goal = _formal_task(db)
    context: dict[str, object] = {}
    evidence_trace = None
    for stage in orchestrator.STAGES:
        evidence_trace = orchestrator._execute_stage(
            db,
            task=task,
            goal=goal,
            stage=stage,
            context=context,
            evidence_trace=evidence_trace,
        )
    course_generation = context.get("course_generation")
    assert isinstance(course_generation, dict)
    assert "evidence_bundle" not in course_generation
    assert evidence_trace is not None
    evidence_trace = evidence_trace.seal_final_artifact_outputs(
        orchestrator._final_artifact_sha256_by_generation_unit(context)
    )
    evidence_trace.assert_complete(
        tuple(
            unit.generation_unit_id
            for unit in orchestrator.build_formal_generation_unit_manifest()
        )
    )
    source_summary = source_service.generation_source_for_task(
        db,
        task,
        output_complete=True,
    )
    source_summary.update(
        {
            "current_stage": "completed",
            "resource_contract_version": "phase4.rag.v1",
            "quality_gate_version": "phase4.rag.quality.v1",
        }
    )
    source_summary = source_service.validate_generation_source_summary_for_write(
        source_summary
    )
    return orchestrator, task, goal, context, evidence_trace, source_summary


def _finalize(
    db: Session,
    *,
    orchestrator,
    task: GenerationTask,
    goal: LearningGoal,
    context,
    evidence_trace,
    source_summary,
    precommit_audit,
):
    artifact_service = import_module("app.services.generation_artifact_service")
    return artifact_service.finalize_generation_transaction(
        db,
        task_id=task.id,
        build_artifacts=lambda session, running_task: (
            orchestrator._persist_generation_artifacts(
                session,
                task=running_task,
                goal=goal,
                context=context,
                generation_source=source_summary,
                evidence_trace=evidence_trace,
            )
        ),
        source_summary=source_summary,
        precommit_audit=precommit_audit,
    )


def _phase4_package(db: Session, orchestrator, course: Course):
    package = orchestrator.load_personalized_rag_package(db, course=course)
    assert package is not None
    return package


def _lineage_count(db: Session) -> int:
    return int(
        db.scalar(
            select(func.count()).select_from(ArtifactSourceLineage)
        )
        or 0
    )


def test_phase4_package_sidecar_pointer_and_completion_share_begin_immediate(
    monkeypatch,
    tmp_path,
):
    sidecar_service = import_module("app.services.evidence_sidecar_service")
    read_service = import_module("app.services.courseware_evidence_adapter")
    courseware_service = import_module("app.services.courseware_service")
    knowledge_root = tmp_path / "knowledge"
    shutil.copytree(
        Path(__file__).resolve().parents[1]
        / "app"
        / "data"
        / "knowledge_base",
        knowledge_root,
    )
    monkeypatch.setenv("KNOWLEDGE_BASE_PATH", str(knowledge_root))
    engine, SessionLocal = _session_factory()
    statements: list[str] = []
    event.listen(
        engine,
        "before_cursor_execute",
        lambda _conn, _cursor, statement, _params, _context, _many: statements.append(
            statement.strip().upper()
        ),
    )
    projection_calls = 0

    def forbidden_projection(*args, **kwargs):
        nonlocal projection_calls
        projection_calls += 1
        raise AssertionError("Phase5 projection entered the Phase4 transaction")

    monkeypatch.setattr(
        courseware_service,
        "build_courseware_deck",
        forbidden_projection,
    )
    try:
        with SessionLocal() as db:
            prepared = _prepared_formal_generation(db)
            orchestrator, task, goal, context, trace, source_summary = prepared
            statements.clear()
            audited_driver_connection = None

            def audit_same_connection(connection, running_task, course):
                nonlocal audited_driver_connection
                audited_driver_connection = connection.connection.driver_connection
                assert audited_driver_connection.in_transaction is True
                package = _phase4_package(db, orchestrator, course)
                with pytest.raises(
                    sidecar_service.EvidenceSidecarIntegrityError,
                    match="requirement does not match",
                ):
                    sidecar_service.audit_connection(
                        connection,
                        task_id=running_task.id,
                        course_id=course.id,
                        phase4_package=package,
                        sidecar_required=False,
                    )
                sidecar = sidecar_service.audit_connection(
                    connection,
                    task_id=running_task.id,
                    course_id=course.id,
                    phase4_package=package,
                )
                assert sidecar is not None
                assert sidecar.missing_point_ids

            course = _finalize(
                db,
                orchestrator=orchestrator,
                task=task,
                goal=goal,
                context=context,
                evidence_trace=trace,
                source_summary=source_summary,
                precommit_audit=audit_same_connection,
            )
            task_id = task.id
            course_id = course.id

        assert projection_calls == 0
        assert audited_driver_connection is not None
        begin_index = statements.index("BEGIN IMMEDIATE")
        first_insert_after_begin = next(
            index
            for index, statement in enumerate(statements)
            if index > begin_index and statement.startswith("INSERT INTO COURSE ")
        )
        assert begin_index < first_insert_after_begin
        with SessionLocal() as verify_db:
            saved_task = verify_db.get(GenerationTask, task_id)
            saved_course = verify_db.get(Course, course_id)
            assert saved_task is not None and saved_task.status == "completed"
            assert saved_course is not None
            assert saved_task.result_course_id == saved_course.id
            assert saved_course.generation_task_id == saved_task.id
            assert "_evidence_sidecar_policy" in saved_task.generation_options
            assert "_evidence_sidecar_meta" in saved_task.generation_options
            logs = verify_db.scalars(
                select(AgentLog).where(
                    AgentLog.task_id == task_id,
                    AgentLog.agent_key == "evidence_sidecar",
                )
            ).all()
            assert len(logs) == 1
            assert set(logs[0].output_data) == {
                "evidence_sidecar",
                "_evidence_sidecar_meta",
            }
            package = _phase4_package(verify_db, orchestrator, saved_course)
            read = read_service.read_task_owned_evidence_sidecar(
                verify_db,
                course=saved_course,
                phase4_package=package,
            )
            assert read.status == "available"
            assert read.sidecar is not None
            assert read.sidecar.sidecar_sha256 == (
                saved_task.generation_options["_evidence_sidecar_meta"][
                    "sidecar_sha256"
                ]
            )
            assert read.sidecar.receipt_summaries
            assert all(
                receipt.physical_dispatch_count == 0
                for receipt in read.sidecar.receipt_summaries
            )
            assert _lineage_count(verify_db) == len(
                read.sidecar.artifact_bindings
            )

            from app.services.knowledge_authority import (
                DatabaseKnowledgeAuthority,
            )
            from app.services.knowledge_lifecycle_service import (
                KnowledgeLifecycleService,
            )
            from app.services.knowledge_parsers import SourceSnapshot

            initial_lineages = list(
                verify_db.scalars(select(ArtifactSourceLineage))
            )
            assert initial_lineages
            knowledge_base_ids = {
                lineage.knowledge_base_id for lineage in initial_lineages
            }
            assert len(knowledge_base_ids) == 1
            knowledge_base_id = knowledge_base_ids.pop()
            authority = DatabaseKnowledgeAuthority(
                verify_db,
                knowledge_base_id=knowledge_base_id,
            )
            before_drift = authority.search(query="RAG")
            assert before_drift.knowledge_insufficient is False
            historical = before_drift.retrieved_chunks[0]
            historical_selector = {
                **historical.selector(),
                "knowledge_base_id": historical.knowledge_base_id,
                "knowledge_base_version": historical.knowledge_base_version,
                "source_sha256": historical.source_sha256,
            }
            source_path = knowledge_root / historical.source_path
            source_path.write_text(
                source_path.read_text(encoding="utf-8")
                + "\n\n## Stage 5 E2E\n\nReindexed local rule evidence.\n",
                encoding="utf-8",
            )
            lifecycle = KnowledgeLifecycleService(verify_db)
            drift = lifecycle.detect_source_drift(
                knowledge_root,
                knowledge_base_id=knowledge_base_id,
            )
            assert drift.changed_document_ids
            rejected = authority.search(query="RAG")
            assert rejected.knowledge_insufficient is True
            assert "index_needs_reindex" in rejected.insufficiency_reasons
            assert authority.resolve_selector(historical_selector) is not None
            persisted_lineages = list(
                verify_db.scalars(select(ArtifactSourceLineage))
            )
            assert persisted_lineages
            assert all(
                lineage.freshness_status == "stale"
                and lineage.review_status == "needs_review"
                for lineage in persisted_lineages
            )

            lifecycle.register_snapshot(
                knowledge_base_id=knowledge_base_id,
                knowledge_base_version="rag-demo-kb-stage5-v2",
                snapshot=SourceSnapshot.from_file(
                    source_path,
                    source_path=historical.source_path,
                    source_version="rag-demo-source-stage5-v2",
                ),
            )
            replacement = lifecycle.build_index(knowledge_base_id)
            assert lifecycle.validate_index(
                replacement.index_version_id
            ).valid
            status = lifecycle.get_status(
                knowledge_base_id=knowledge_base_id,
                mark_drift=False,
            )
            lifecycle.activate_index(
                knowledge_base_id=knowledge_base_id,
                index_version_id=replacement.index_version_id,
                expected_revision=status.pointer_revision,
                reason_code="stage5_provider_disabled_e2e",
            )
            verify_db.commit()
            restored_authority = DatabaseKnowledgeAuthority(
                verify_db,
                knowledge_base_id=knowledge_base_id,
            )
            restored = restored_authority.search(query="RAG")
            assert restored.knowledge_insufficient is False
            assert restored.retrieved_chunks
            assert (
                restored_authority.resolve_selector(historical_selector)
                is not None
            )
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_precommit_sidecar_hash_failure_rolls_back_package_pointer_and_completion():
    sidecar_service = import_module("app.services.evidence_sidecar_service")
    engine, SessionLocal = _session_factory()
    try:
        with SessionLocal() as db:
            orchestrator, task, goal, context, trace, source_summary = (
                _prepared_formal_generation(db)
            )
            task_id = task.id

            def tamper_uncommitted_sidecar(connection, running_task, course):
                assert sidecar_service.audit_connection(
                    connection,
                    task_id=running_task.id,
                    course_id=course.id,
                    phase4_package=_phase4_package(
                        db, orchestrator, course
                    ),
                ) is not None
                row = connection.execute(
                    select(AgentLog.id, AgentLog.output_data).where(
                        AgentLog.task_id == running_task.id,
                        AgentLog.agent_key == "evidence_sidecar",
                    )
                ).mappings().one()
                output = dict(row["output_data"])
                sidecar_payload = dict(output["evidence_sidecar"])
                sidecar_payload["sidecar_sha256"] = "f" * 64
                output["evidence_sidecar"] = sidecar_payload
                connection.execute(
                    update(AgentLog)
                    .where(AgentLog.id == row["id"])
                    .values(output_data=output)
                )
                sidecar_service.audit_connection(
                    connection,
                    task_id=running_task.id,
                    course_id=course.id,
                    phase4_package=_phase4_package(
                        db, orchestrator, course
                    ),
                )

            with pytest.raises(
                sidecar_service.EvidenceSidecarIntegrityError,
                match="sidecar hash",
            ):
                _finalize(
                    db,
                    orchestrator=orchestrator,
                    task=task,
                    goal=goal,
                    context=context,
                    evidence_trace=trace,
                    source_summary=source_summary,
                    precommit_audit=tamper_uncommitted_sidecar,
                )

        with SessionLocal() as verify_db:
            assert _lineage_count(verify_db) == 0
            for model in (
                Course,
                CourseSlide,
                PracticeGuide,
                CourseTestItem,
                LearningPath,
                ReviewReport,
                UserCourse,
            ):
                assert verify_db.scalar(select(func.count()).select_from(model)) == 0
            assert verify_db.scalar(
                select(func.count())
                .select_from(AgentLog)
                .where(
                    AgentLog.task_id == task_id,
                    AgentLog.agent_key == "evidence_sidecar",
                )
            ) == 0
            saved_task = verify_db.get(GenerationTask, task_id)
            assert saved_task is not None and saved_task.status == "running"
            assert saved_task.result_course_id is None
            assert "_evidence_sidecar_policy" not in saved_task.generation_options
            assert "_evidence_sidecar_meta" not in saved_task.generation_options
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_precommit_package_identity_failure_rolls_back_entire_final_transaction():
    engine, SessionLocal = _session_factory()
    try:
        with SessionLocal() as db:
            orchestrator, task, goal, context, trace, source_summary = (
                _prepared_formal_generation(db)
            )
            task_id = task.id

            def tamper_uncommitted_package(connection, running_task, course):
                connection.execute(
                    update(CourseSlide)
                    .where(CourseSlide.course_id == course.id)
                    .values(title="tampered inside the final transaction")
                )
                db.expire_all()
                orchestrator._audit_phase4_rag_final_transaction(
                    db,
                    connection,
                    task=running_task,
                    course=course,
                )

            with pytest.raises(
                ValueError,
                match="sidecar policy or pointer mismatch",
            ):
                _finalize(
                    db,
                    orchestrator=orchestrator,
                    task=task,
                    goal=goal,
                    context=context,
                    evidence_trace=trace,
                    source_summary=source_summary,
                    precommit_audit=tamper_uncommitted_package,
                )

        with SessionLocal() as verify_db:
            assert _lineage_count(verify_db) == 0
            assert verify_db.scalar(select(func.count()).select_from(Course)) == 0
            assert verify_db.scalar(
                select(func.count())
                .select_from(AgentLog)
                .where(
                    AgentLog.task_id == task_id,
                    AgentLog.agent_key == "evidence_sidecar",
                )
            ) == 0
            saved_task = verify_db.get(GenerationTask, task_id)
            assert saved_task is not None and saved_task.status == "running"
            assert saved_task.result_course_id is None
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_precommit_exact_artifact_binding_mismatch_rolls_back_transaction():
    engine, SessionLocal = _session_factory()
    try:
        with SessionLocal() as db:
            orchestrator, task, goal, context, trace, source_summary = (
                _prepared_formal_generation(db)
            )
            task_id = task.id

            def tamper_binding_with_consistent_hashes(
                connection, running_task, course
            ):
                row = connection.execute(
                    select(AgentLog.id, AgentLog.input_data, AgentLog.output_data).where(
                        AgentLog.task_id == running_task.id,
                        AgentLog.agent_key == "evidence_sidecar",
                    )
                ).mappings().one()
                output = dict(row["output_data"])
                sidecar = EvidenceSidecar.model_validate(output["evidence_sidecar"])
                bindings = list(sidecar.artifact_bindings)
                bindings[0] = bindings[0].model_copy(
                    update={"artifact_selector": "learning_path:forged"}
                )
                binding_set_sha256 = canonical_sha256(
                    {
                        "contract_version": "phase6.artifact-binding-set.v1",
                        "artifact_bindings": [
                            binding.model_dump(mode="json")
                            for binding in bindings
                        ],
                    }
                )
                updated = sidecar.model_copy(
                    update={
                        "artifact_bindings": tuple(bindings),
                        "artifact_binding_set_sha256": binding_set_sha256,
                    }
                )
                sidecar_payload = updated.model_dump(mode="python")
                sidecar_payload.pop("sidecar_sha256")
                updated = updated.model_copy(
                    update={"sidecar_sha256": canonical_sha256(sidecar_payload)}
                )
                options = dict(
                    connection.execute(
                        select(GenerationTask.generation_options).where(
                            GenerationTask.id == running_task.id
                        )
                    ).scalar_one()
                )
                policy = dict(options["_evidence_sidecar_policy"])
                policy["artifact_binding_set_sha256"] = binding_set_sha256
                pointer = dict(options["_evidence_sidecar_meta"])
                pointer["sidecar_sha256"] = updated.sidecar_sha256
                options["_evidence_sidecar_policy"] = policy
                options["_evidence_sidecar_meta"] = pointer
                log_input = dict(row["input_data"])
                log_input["policy"] = policy
                output["evidence_sidecar"] = updated.model_dump(mode="json")
                connection.execute(
                    update(AgentLog)
                    .where(AgentLog.id == row["id"])
                    .values(input_data=log_input, output_data=output)
                )
                connection.execute(
                    update(GenerationTask)
                    .where(GenerationTask.id == running_task.id)
                    .values(generation_options=options)
                )
                db.expire_all()
                orchestrator._audit_phase4_rag_final_transaction(
                    db,
                    connection,
                    task=running_task,
                    course=course,
                )

            with pytest.raises(
                ValueError,
                match="do not match the Phase4 package",
            ):
                _finalize(
                    db,
                    orchestrator=orchestrator,
                    task=task,
                    goal=goal,
                    context=context,
                    evidence_trace=trace,
                    source_summary=source_summary,
                    precommit_audit=tamper_binding_with_consistent_hashes,
                )

        with SessionLocal() as verify_db:
            assert _lineage_count(verify_db) == 0
            assert verify_db.scalar(select(func.count()).select_from(Course)) == 0
            saved_task = verify_db.get(GenerationTask, task_id)
            assert saved_task is not None and saved_task.status == "running"
            assert saved_task.result_course_id is None
            assert verify_db.scalar(
                select(func.count())
                .select_from(AgentLog)
                .where(
                    AgentLog.task_id == task_id,
                    AgentLog.agent_key == "evidence_sidecar",
                )
            ) == 0
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


@pytest.mark.parametrize(
    "failure",
    [
        "missing_trace",
        "task_mismatch",
        "retrieval_mismatch",
        "authority_manifest",
        "receipt_hash",
        "chain_hash",
        "final_output_mismatch",
    ],
)
def test_trace_and_chain_integrity_failures_leave_no_final_artifacts(failure):
    engine, SessionLocal = _session_factory()
    try:
        with SessionLocal() as db:
            orchestrator, task, goal, context, trace, source_summary = (
                _prepared_formal_generation(db)
            )
            task_id = task.id
            if failure == "missing_trace":
                invalid_trace = None
            elif failure == "task_mismatch":
                invalid_trace = replace(trace, task_id=task.id + 1)
            elif failure == "retrieval_mismatch":
                invalid_trace = replace(
                    trace,
                    retrieval_identity_set=(
                        *trace.retrieval_identity_set,
                        "chunk:forged@" + "a" * 64,
                    ),
                )
            elif failure == "authority_manifest":
                assert trace.retrieval_authority is not None
                invalid_trace = replace(
                    trace,
                    retrieval_authority=replace(
                        trace.retrieval_authority,
                        manifest_status="unverified",
                        manifest_reasons=("manifest_tampered",),
                    ),
                )
            elif failure == "receipt_hash":
                object.__setattr__(
                    trace.receipts[0],
                    "final_request_sha256",
                    "f" * 64,
                )
                invalid_trace = trace
            elif failure == "chain_hash":
                invalid_trace = replace(
                    trace,
                    attempt_chains=(
                        trace.attempt_chains[0].model_copy(
                            update={"chain_sha256": "a" * 64}
                        ),
                        *trace.attempt_chains[1:],
                    ),
                )
            else:
                planning = context["planning"]
                assert isinstance(planning, dict)
                planning["course_title"] = "tampered after the trace was sealed"
                invalid_trace = trace
            with pytest.raises((TypeError, ValueError)):
                _finalize(
                    db,
                    orchestrator=orchestrator,
                    task=task,
                    goal=goal,
                    context=context,
                    evidence_trace=invalid_trace,
                    source_summary=source_summary,
                    precommit_audit=None,
                )

        with SessionLocal() as verify_db:
            assert _lineage_count(verify_db) == 0
            assert verify_db.scalar(select(func.count()).select_from(Course)) == 0
            assert verify_db.scalar(
                select(func.count())
                .select_from(AgentLog)
                .where(
                    AgentLog.task_id == task_id,
                    AgentLog.agent_key == "evidence_sidecar",
                )
            ) == 0
            saved_task = verify_db.get(GenerationTask, task_id)
            assert saved_task is not None and saved_task.status == "running"
            assert saved_task.result_course_id is None
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_rejected_phase4_gate_rolls_back_package_completion_and_sidecar(
    monkeypatch,
):
    engine, SessionLocal = _session_factory()
    try:
        with SessionLocal() as db:
            orchestrator, task, goal, context, trace, source_summary = (
                _prepared_formal_generation(db)
            )
            monkeypatch.setattr(
                orchestrator,
                "evaluate_personalized_rag_quality",
                lambda _package: RagQualityGateResult(
                    status="rejected",
                    can_start=False,
                    error_codes=["schema_validation_failed"],
                    message="Phase4 gate rejected this complete package.",
                ),
            )

            task_id = task.id
            with pytest.raises(ValueError, match="phase4_rag_quality_rejected"):
                _finalize(
                    db,
                    orchestrator=orchestrator,
                    task=task,
                    goal=goal,
                    context=context,
                    evidence_trace=trace,
                    source_summary=source_summary,
                    precommit_audit=None,
                )

        with SessionLocal() as verify_db:
            assert _lineage_count(verify_db) == 0
            saved_task = verify_db.get(GenerationTask, task_id)
            assert saved_task is not None and saved_task.status == "running"
            assert saved_task.result_course_id is None
            assert verify_db.scalar(select(func.count()).select_from(Course)) == 0
            assert "_evidence_sidecar_policy" not in saved_task.generation_options
            assert "_evidence_sidecar_meta" not in saved_task.generation_options
            assert verify_db.scalar(
                select(func.count())
                .select_from(AgentLog)
                .where(
                    AgentLog.task_id == task_id,
                    AgentLog.agent_key == "evidence_sidecar",
                )
            ) == 0
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_same_transaction_phase4_package_hash_mismatch_rolls_back(monkeypatch):
    engine, SessionLocal = _session_factory()
    try:
        with SessionLocal() as db:
            orchestrator, task, goal, context, trace, source_summary = (
                _prepared_formal_generation(db)
            )
            task_id = task.id
            real_loader = orchestrator.load_personalized_rag_package

            def mismatched_loader(session, *, course):
                package = real_loader(session, course=course)
                assert package is not None
                return package.model_copy(
                    update={
                        "handout": package.handout.model_copy(
                            update={"title": package.handout.title + " changed"}
                        )
                    }
                )

            monkeypatch.setattr(
                orchestrator,
                "load_personalized_rag_package",
                mismatched_loader,
            )
            with pytest.raises(ValueError, match="phase4_rag_package_hash_mismatch"):
                _finalize(
                    db,
                    orchestrator=orchestrator,
                    task=task,
                    goal=goal,
                    context=context,
                    evidence_trace=trace,
                    source_summary=source_summary,
                    precommit_audit=None,
                )

        with SessionLocal() as verify_db:
            assert _lineage_count(verify_db) == 0
            assert verify_db.scalar(select(func.count()).select_from(Course)) == 0
            assert verify_db.scalar(
                select(func.count())
                .select_from(AgentLog)
                .where(
                    AgentLog.task_id == task_id,
                    AgentLog.agent_key == "evidence_sidecar",
                )
            ) == 0
            saved_task = verify_db.get(GenerationTask, task_id)
            assert saved_task is not None and saved_task.status == "running"
            assert saved_task.result_course_id is None
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_completed_task_cannot_overwrite_existing_sidecar_pointer():
    artifact_service = import_module("app.services.generation_artifact_service")
    engine, SessionLocal = _session_factory()
    built = False
    try:
        with SessionLocal() as db:
            task, _goal = _formal_task(db)
            task.status = "completed"
            task.generation_options = {
                **task.generation_options,
                "_evidence_sidecar_meta": {"sentinel": "existing"},
            }
            db.commit()
            task_id = task.id

            def build(_db, _task):
                nonlocal built
                built = True
                raise AssertionError("terminal task reached artifact build")

            with pytest.raises(artifact_service.GenerationCompletionConflict):
                artifact_service.finalize_generation_transaction(
                    db,
                    task_id=task_id,
                    build_artifacts=build,
                    source_summary={"output_complete": True},
                )

        assert built is False
        with SessionLocal() as verify_db:
            assert _lineage_count(verify_db) == 0
            saved_task = verify_db.get(GenerationTask, task_id)
            assert saved_task is not None and saved_task.status == "completed"
            assert saved_task.generation_options["_evidence_sidecar_meta"] == {
                "sentinel": "existing"
            }
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_cancellation_winning_before_final_boundary_leaves_no_sidecar_or_package():
    artifact_service = import_module("app.services.generation_artifact_service")
    engine, SessionLocal = _session_factory()
    try:
        with SessionLocal() as db:
            orchestrator, task, goal, context, trace, source_summary = (
                _prepared_formal_generation(db)
            )
            task.status = "cancelled"
            task.error_message = "cancelled_by_user"
            db.commit()
            task_id = task.id

            with pytest.raises(artifact_service.GenerationCompletionConflict):
                _finalize(
                    db,
                    orchestrator=orchestrator,
                    task=task,
                    goal=goal,
                    context=context,
                    evidence_trace=trace,
                    source_summary=source_summary,
                    precommit_audit=None,
                )

        with SessionLocal() as verify_db:
            assert _lineage_count(verify_db) == 0
            saved_task = verify_db.get(GenerationTask, task_id)
            assert saved_task is not None and saved_task.status == "cancelled"
            assert saved_task.result_course_id is None
            assert verify_db.scalar(select(func.count()).select_from(Course)) == 0
            assert verify_db.scalar(
                select(func.count())
                .select_from(AgentLog)
                .where(
                    AgentLog.task_id == task_id,
                    AgentLog.agent_key == "evidence_sidecar",
                )
            ) == 0
            assert "_evidence_sidecar_policy" not in saved_task.generation_options
            assert "_evidence_sidecar_meta" not in saved_task.generation_options
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_failed_final_transaction_retry_rebuilds_trace_and_commits_one_sidecar():
    source_service = import_module("app.services.generation_source_service")
    engine, SessionLocal = _session_factory()
    try:
        with SessionLocal() as db:
            orchestrator, task, goal, context, trace, source_summary = (
                _prepared_formal_generation(db)
            )
            task_id = task.id
            first_execution_id = trace.execution_id

            def fail_precommit(_connection, _running_task, _course):
                raise RuntimeError("forced precommit failure")

            with pytest.raises(RuntimeError, match="forced precommit failure"):
                _finalize(
                    db,
                    orchestrator=orchestrator,
                    task=task,
                    goal=goal,
                    context=context,
                    evidence_trace=trace,
                    source_summary=source_summary,
                    precommit_audit=fail_precommit,
                )

            db.expire_all()
            task = db.get(GenerationTask, task_id)
            assert task is not None and task.status == "running"
            retry_context: dict[str, object] = {}
            retry_trace = None
            for stage in orchestrator.STAGES:
                retry_trace = orchestrator._execute_stage(
                    db,
                    task=task,
                    goal=goal,
                    stage=stage,
                    context=retry_context,
                    evidence_trace=retry_trace,
                )
            assert retry_trace is not None
            retry_trace = retry_trace.seal_final_artifact_outputs(
                orchestrator._final_artifact_sha256_by_generation_unit(
                    retry_context
                )
            )
            assert retry_trace is not trace
            assert retry_trace.execution_id != first_execution_id
            retry_summary = source_service.generation_source_for_task(
                db,
                task,
                output_complete=True,
            )
            retry_summary.update(
                {
                    "current_stage": "completed",
                    "resource_contract_version": "phase4.rag.v1",
                    "quality_gate_version": "phase4.rag.quality.v1",
                }
            )
            retry_summary = (
                source_service.validate_generation_source_summary_for_write(
                    retry_summary
                )
            )
            course = _finalize(
                db,
                orchestrator=orchestrator,
                task=task,
                goal=goal,
                context=retry_context,
                evidence_trace=retry_trace,
                source_summary=retry_summary,
                precommit_audit=(
                    lambda connection, running_task, saved_course: (
                        orchestrator._audit_phase4_rag_final_transaction(
                            db,
                            connection,
                            task=running_task,
                            course=saved_course,
                        )
                    )
                ),
            )
            course_id = course.id

        with SessionLocal() as verify_db:
            saved_task = verify_db.get(GenerationTask, task_id)
            assert saved_task is not None and saved_task.status == "completed"
            assert saved_task.result_course_id == course_id
            assert verify_db.scalar(select(func.count()).select_from(Course)) == 1
            assert verify_db.scalar(
                select(func.count())
                .select_from(AgentLog)
                .where(
                    AgentLog.task_id == task_id,
                    AgentLog.agent_key == "evidence_sidecar",
                )
            ) == 1
            assert _lineage_count(verify_db) == 22
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()


def test_preview_to_formal_strips_historical_and_sidecar_pointers():
    generation_service = import_module("app.services.generation_service")
    engine, SessionLocal = _session_factory()
    try:
        with SessionLocal() as db:
            user = UserAccount(
                username="task3-preview-owner",
                password_hash="not-used",
                role="user",
                status="active",
            )
            db.add(user)
            db.flush()
            goal = LearningGoal(
                user_id=user.id,
                raw_input="RAG preview",
                topic="RAG",
                confirmed=True,
            )
            db.add(goal)
            db.flush()
            preview_task = GenerationTask(
                user_id=user.id,
                learning_goal_id=goal.id,
                status="completed",
                current_stage="completed",
                progress=Decimal("100.00"),
                generation_options={
                    "generation_mode": "fast_preview",
                    "course_variant": "preview",
                    "is_preview": True,
                    "preserved_option": "yes",
                    "_evidence_meta": {"historical": True},
                    "_evidence_sidecar_policy": {"required": True},
                    "_evidence_sidecar_meta": {"agent_log_id": 99},
                    "_task_meta": {
                        "contract_version": "1.0",
                        "current_stage": "completed",
                        "execution_mode": "live",
                        "profile_source": "unknown",
                        "metrics_status": "not_measured",
                    },
                },
            )
            db.add(preview_task)
            db.flush()
            preview_course = Course(
                user_id=user.id,
                generation_task_id=preview_task.id,
                title="RAG preview",
                domain="AI",
                topic="RAG",
                status="draft",
                review_status="preview_ready",
            )
            db.add(preview_course)
            db.flush()
            preview_task.result_course_id = preview_course.id
            db.commit()

            created = generation_service.create_full_generation_task_from_preview(
                db,
                user_id=user.id,
                preview_course_id=preview_course.id,
            )
            formal_task = db.get(GenerationTask, created["task_id"])
            assert formal_task is not None
            options = formal_task.generation_options
            assert options["preserved_option"] == "yes"
            assert options["generation_mode"] == "full"
            assert options["course_variant"] == "formal"
            assert options["source_preview_course_id"] == preview_course.id
            assert "_evidence_meta" not in options
            assert "_evidence_sidecar_policy" not in options
            assert "_evidence_sidecar_meta" not in options
    finally:
        Base.metadata.drop_all(bind=engine)
        engine.dispose()
