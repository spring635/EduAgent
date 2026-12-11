import asyncio
from collections.abc import Callable, Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
from html import escape
import json
from itertools import combinations
import logging
from pathlib import Path
import re
from typing import Any

from pydantic import ValidationError
from sqlalchemy import Connection, delete, func, select, update
from sqlalchemy.orm import Session

from app.agents.assessment_agent import (
    AssessmentAgent,
    PHASE4_RAG_TAG_ALIASES,
    generate_assessment_by_rules,
)
from app.agents.course_content_agent import CourseContentAgent, generate_course_content_by_rules
from app.agents.course_planning_agent import CoursePlanningAgent, plan_course_by_rules
from app.agents.decision_agent import DecisionAgent
from app.agents.profile_diagnosis_agent import ProfileDiagnosisAgent
from app.agents.quality_audit_agent import QualityAuditAgent
from app.core.config import get_settings
from app.models.course import (
    Course,
    CourseSlide,
    CourseTestItem,
    LearningPath,
    PracticeGuide,
    UserCourse,
)
from app.models.generation import AgentLog, GenerationTask, LearningGoal, ReviewReport
from app.models.mastery import CourseKnowledgePointMapping, KnowledgePoint
from app.models.profile import LearnerProfile, QuestionnaireAnswer
from app.schemas.personalized_rag import (
    COMMON_RAG_TAGS,
    PERSONA_COMPLETION_TAGS,
    PERSONALIZED_RAG_CONTRACT_VERSION,
    PERSONALIZED_RAG_QUALITY_GATE_VERSION,
    REQUIRED_ASSESSMENT_DIMENSIONS,
    RagAgentAuditRecord,
    RagAuditInputSummary,
    RagSchemaValidationSummary,
)
from app.services.course_variant import FORMAL_GENERATION_MODE
from app.services.course_variant import FORMAL_VARIANT
from app.services.course_variant import PERSONAL_VARIANT
from app.services.course_variant import PREVIEW_GENERATION_MODE
from app.services.course_variant import PREVIEW_VARIANT
from app.services.course_variant import metadata_from_task
from app.services.course_variant import normalized_generation_options
from app.services.canonical_hash_service import canonical_sha256
from app.services.planning_outline_service import (
    FROZEN_OUTLINE_CONTRACT_VERSION,
    outline_hash_for_plan,
)
from app.services.competition_planning_evidence_service import (
    CompetitionPlanningEvidenceError,
    bind_competition_planning_evidence,
    verify_competition_planning_evidence,
)
from app.services.competition_assessment_evidence_service import (
    CompetitionAssessmentEvidenceError,
    bind_competition_assessment_evidence,
)
from app.services.evidence_validator import EvidenceValidator
from app.services.evidence_generation_manifest import (
    GenerationUnitDefinition,
    build_formal_generation_unit_manifest,
)
from app.schemas.course_planning import (
    RagCoursePlanningChapter,
    RagCoursePlanningResponse,
)
from app.schemas.assessment import RagAssessmentAgentResponse
from app.services.generation_evidence_trace import (
    EvidenceTraceIntegrityError,
    GenerationEvidenceTrace,
    build_retrieval_authority_snapshot,
)
from app.services.evidence_sidecar_service import (
    audit_connection as audit_evidence_sidecar_connection,
    build_evidence_sidecar,
    persist_task_evidence_sidecar,
)
from app.services.grounding_transport_service import (
    GroundingConsumptionReceipt,
    GroundingTransport,
    GroundingTransportError,
    RuleGroundingReader,
    activate_grounding_invocation,
    build_grounding_transport,
    execute_grounded_rule_fallback,
    get_active_grounding_invocation,
    record_observed_provider_consumption,
    reset_grounding_invocation,
)
from app.services.knowledge_term_policy import classify_required_points
from app.services.knowledge_authority import (
    DatabaseKnowledgeAuthority,
    KnowledgeAuthority,
)
from app.services.knowledge_lifecycle_service import DEFAULT_FORMAL_GATE_REFS
from app.services.knowledge_runtime_service import (
    database_knowledge_authority,
    search_knowledge,
)
from app.services.mastery_projection_service import materialize_formal_sidecar_mappings
from app.services.profile_fusion_service import build_fused_profile
from app.services.generation_source_service import (
    CONTRACT_VERSION,
    REQUIRED_LLM_STAGES,
    canonical_stage_code,
    generation_source_for_task,
    stage_display_name,
    validate_generation_source_summary_for_write,
)
from app.services.generation_budget import (
    GenerationBudget,
    GenerationBudgetExceeded,
    GenerationCancelled,
    ProviderDispatchScope,
    ProviderDispatchClassificationError,
    activate_generation_budget,
    activate_provider_dispatch_scope,
    reset_generation_budget,
    reset_provider_dispatch_scope,
)
from app.services.generation_artifact_service import (
    GenerationCompletionConflict,
    conditional_transition_task,
    finalize_generation_transaction,
)
from app.services.generation_runtime import (append_generation_event,
    GENERATION_STAGE_CODES,
    GenerationRuntimeBudgetExceeded,
    GenerationRuntimeFenceError,
    GenerationRuntimeGuard,
    assert_runtime_guard,
    deserialize_generation_evidence_trace,
    load_latest_checkpoint,
    record_stage_started,
    record_terminal_event,
    reserve_runtime_budget,
    serialize_generation_evidence_trace,
    write_stage_checkpoint,
)
from app.services.llm_service import (
    activate_llm_trace_collection,
    reset_llm_trace_collection,
)
from app.services.personalized_rag_quality_service import (
    evaluate_personalized_rag_quality,
)
from app.services.personalized_rag_resource_service import (
    build_rag_package_from_agent_outputs,
    is_rag_topic,
    resolve_rag_learner_segment,
)
from app.services.personalized_rag_storage_service import (
    load_personalized_rag_package,
    persist_personalized_rag_package,
)
from app.services.planning_diagnostic_observability import (
    PlanningDiagnosticError,
    PlanningDiagnosticSession,
)


StageHandler = Callable[..., Any]
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _GroundedStageResult:
    output: dict[str, Any]
    evidence_trace: GenerationEvidenceTrace


@dataclass(frozen=True)
class _GroundedUnitResult:
    response: dict[str, Any]
    artifact_output: Any
    evidence_trace: GenerationEvidenceTrace


@dataclass
class _PlanningStageAuditObservation:
    task_id: int
    fallback_generation_unit_ids: list[str] = field(default_factory=list)
    fallback_reason: str = ""

    @property
    def fallback_used(self) -> bool:
        return bool(self.fallback_generation_unit_ids)

    def assert_task(self, task_id: int) -> None:
        if task_id != self.task_id:
            raise ValueError("planning_stage_audit_scope_mismatch")

    def record_rule_fallback(
        self,
        task_id: int,
        generation_unit_id: str,
        fallback_reason: str,
    ) -> None:
        self.assert_task(task_id)
        if generation_unit_id not in PLANNING_GENERATION_UNIT_IDS:
            raise ValueError("planning_stage_audit_scope_mismatch")
        if generation_unit_id not in self.fallback_generation_unit_ids:
            self.fallback_generation_unit_ids.append(generation_unit_id)
        if not self.fallback_reason:
            self.fallback_reason = _safe_planning_audit_fallback_reason(
                fallback_reason
            )


STAGES: list[dict[str, Any]] = [
    {
        "key": "target_recognition",
        "name": "目标识别 Agent",
        "progress": Decimal("10.00"),
        "handler": "_run_target_recognition",
    },
    {
        "key": "diagnosis",
        "name": "画像诊断 Agent",
        "progress": Decimal("25.00"),
        "handler": "_run_diagnosis",
    },
    {
        "key": "retrieval",
        "name": "知识整理 Agent",
        "progress": Decimal("40.00"),
        "handler": "_run_retrieval",
    },
    {
        "key": "planning",
        "name": "课程规划 Agent",
        "progress": Decimal("55.00"),
        "handler": "_run_planning",
    },
    {
        "key": "course_generation",
        "name": "课程内容生成 Agent",
        "progress": Decimal("72.00"),
        "handler": "_run_course_generation",
    },
    {
        "key": "practice_test",
        "name": "练习测评 Agent",
        "progress": Decimal("88.00"),
        "handler": "_run_practice_test",
    },
    {
        "key": "review",
        "name": "质量审核 Agent",
        "progress": Decimal("96.00"),
        "handler": "_run_review",
    },
    {
        "key": "decision",
        "name": "决策 Agent",
        "progress": Decimal("100.00"),
        "handler": "_run_decision",
    },
]

QUALITY_REJECTED_MESSAGE = "课程质量审核未通过，不建议直接学习。建议重新生成或补全章节后再学习。"
QUALITY_WARNING_MESSAGE = "课程质量审核存在风险，建议先查看审核原因并优化后学习。"
QUALITY_PASSED_MESSAGE = "课程质量审核通过，可以开始学习。"
PROJECT_FAST_FULL_CHAPTERS = 2
MAX_REVISION_ROUNDS = 1
PHASE4_AUDIT_STAGE_KEYS = frozenset(
    {
        "target_recognition",
        "diagnosis",
        "retrieval",
        "planning",
        "course_generation",
        "practice_test",
        "review",
        "decision",
    }
)
FINALIZER_OBSERVABILITY_CONTRACT_VERSION = (
    "phase4-6.finalizer.failure-observability.v1"
)
PACKAGE_BUILD_VALIDATION_CONTRACT_VERSION = "phase4.rag.package-build.validation.v1"
FINALIZER_OBSERVABILITY_CONTEXT_KEY = "_finalizer_observability"
SAFE_PHASE4_QUALITY_ERROR_CODES = frozenset(
    {
        "schema_validation_failed",
        "missing_handout",
        "missing_practice",
        "missing_assessment",
        "missing_learning_path",
        "missing_common_rag_tag",
        "missing_persona_completion_tag",
        "incomplete_practice",
        "missing_assessment_dimension",
        "inconsistent_contract_version",
        "inconsistent_learner_segment",
        "inconsistent_resource_source",
        "duplicate_core_content",
        "missing_persona_anchor",
        "forbidden_evidence_field",
    }
)
SAFE_PHASE4_QUALITY_WARNING_CODES = frozenset(
    {
        "limited_error_variety",
        "limited_troubleshooting_variety",
        "limited_optional_depth",
    }
)
SAFE_FINALIZER_STEP_CODES = frozenset(
    {
        "not_started",
        "phase4_final_artifact_hashes_seal",
        "phase4_evidence_trace_complete_check",
        "provider_dispatch_ledger_balance_check",
        "generation_source_summary_build",
        "generation_source_summary_validate",
        "final_transaction_start",
        "final_transaction_build_artifacts",
        "phase4_course_shell_create",
        "phase4_artifact_inputs_validate",
        "phase4_artifact_evidence_trace_validate",
        "phase4_learner_segment_resolve",
        "phase4_resource_sources_resolve",
        "phase4_package_build",
        "phase4_quality_gate_evaluate",
        "phase4_package_persist",
        "phase4_package_same_transaction_load",
        "phase4_package_hash_verify",
        "phase4_user_course_link",
        "phase4_review_report_persist",
        "phase4_preview_link",
        "phase4_audit_logs_finalize",
        "phase4_sidecar_build",
        "phase4_sidecar_persist",
        "phase9_formal_publish_gate_evaluate",
        "final_transaction_precommit_audit",
        "phase4_precommit_connection_check",
        "phase4_precommit_package_load",
        "phase4_precommit_sidecar_audit",
        "final_transaction_committed",
    }
)
PLANNING_AUDIT_FALLBACK_REASONS = frozenset(
    {
        "grounded_provider_failed",
        "json_parse_failed",
        "llm_empty_response",
        "llm_invalid_json",
        "llm_timeout",
        "llm_unavailable",
        "model_repair_failed",
        "partial_output_incomplete",
        "provider_disabled",
        "rule_fallback",
        "schema_validation_failed",
    }
)
PLANNING_GENERATION_UNIT_IDS = frozenset(
    {
        "phase4.planning.structure.v1",
        *(f"phase4.planning.node.{ordinal:02d}.v1" for ordinal in range(1, 9)),
    }
)
PROJECT_KEYWORDS = (
    "demo",
    "项目",
    "实战",
    "完成一次测试",
    "知识库问答",
    "爬虫测试",
    "项目实操",
    "实操",
    "测试",
    "rag",
    "爬虫",
)
INTERMEDIATE_DIFFICULTY_KEYWORDS = (
    "中级",
    "进阶",
    "高级",
    "intermediate",
    "medium",
    "advanced",
    "hard",
)


def run_generation_task(
    db: Session,
    *,
    task_id: int,
    diagnostic_session: PlanningDiagnosticSession | None = None,
    runtime_guard: GenerationRuntimeGuard | None = None,
    strict_formal_execution: bool = False,
    formal_reservation_id: str | None = None,
    formal_persona: str | None = None,
    formal_knowledge_target: Any | None = None,
    competition_decision_hook: Callable[..., Mapping[str, Any]] | None = None,
) -> GenerationTask:
    task = db.get(GenerationTask, task_id)
    if task is None:
        raise ValueError(f"Generation task {task_id} does not exist")

    goal = db.get(LearningGoal, task.learning_goal_id)
    if goal is None:
        raise ValueError(f"Learning goal {task.learning_goal_id} does not exist")
    if diagnostic_session is not None:
        if runtime_guard is not None:
            raise PlanningDiagnosticError(
                "planning_diagnostic_runtime_guard_forbidden"
            )
        diagnostic_session.bind(
            task_id=task.id,
            generation_unit_id="profile_diagnosis",
        )
        if not _is_formal_rag_task(task=task, goal=goal):
            raise PlanningDiagnosticError(
                "planning_diagnostic_task_session_mismatch"
            )
    if competition_decision_hook is not None:
        # The competition multi-agent executor is a server-owned Stage 4
        # decision hook.  It may never be supplied by HTTP, replayed against
        # the completed/demo path, or combined with the formal gateway.
        if runtime_guard is None:
            raise ValueError("competition_multi_agent_runtime_guard_required")
        if strict_formal_execution:
            raise ValueError("competition_multi_agent_formal_execution_forbidden")
        if metadata_from_task(task)["course_variant"] != PREVIEW_VARIANT:
            raise ValueError("competition_multi_agent_demo_variant_required")
    if strict_formal_execution:
        # The server-only formal gateway repeats its preflight before calling
        # here.  Keep this second assertion close to orchestration so a future
        # internal caller cannot opt into strict mode and then bypass it.
        from app.services.formal_generation_service import (
            assert_formal_generation_task_preconditions,
        )

        assert_formal_generation_task_preconditions(
            task,
            settings=get_settings(),
            db=db,
            reservation_id=formal_reservation_id,
            persona=formal_persona,
            formal_knowledge_target=formal_knowledge_target,
        )

    context: dict[str, Any] = {}
    completed_checkpoint_sequence = 0
    current_stage: dict[str, Any] | None = None
    evidence_trace: GenerationEvidenceTrace | None = None
    finalizer_observability = _new_finalizer_observability_state()

    try:
        if runtime_guard is not None:
            if runtime_guard.task_id != task.id:
                raise GenerationRuntimeFenceError("generation_runtime_fenced")
            assert_runtime_guard(db, guard=runtime_guard)
            checkpoint = load_latest_checkpoint(
                db,
                task_id=task.id,
                stage_codes=GENERATION_STAGE_CODES,
            )
            if checkpoint is not None:
                context = dict(checkpoint.context)
                evidence_trace = deserialize_generation_evidence_trace(
                    checkpoint.evidence_trace
                )
                completed_checkpoint_sequence = checkpoint.sequence
        elif task.status == "created":
            transitioned = conditional_transition_task(
                db,
                task_id=task.id,
                from_statuses={"created"},
                to_status="running",
                values={"error_message": None},
            )
            if not transitioned:
                db.rollback()
                db.refresh(task)
                return task
        elif task.status != "running":
            return task
        if strict_formal_execution:
            # Server-only execution state; it is not copied from task request
            # JSON and persists with checkpoints so resumed strict work cannot
            # regress to the database-wide default knowledge authority.
            context["_strict_formal_execution"] = True
            # These values originate only from the server-only gateway
            # parameters.  Always overwrite checkpoint values so a stale or
            # tampered context cannot substitute a reservation/persona after
            # the formal binding was re-verified above.
            context["_formal_reservation_id"] = formal_reservation_id
            context["_formal_persona"] = formal_persona
            if formal_knowledge_target is None:
                raise ValueError("formal_generation_target_context_missing")
            from app.services.formal_generation_service import (
                formal_generation_target_context,
            )

            # Checkpoint only a server-issued identity snapshot.  Every
            # retrieval/materialisation revalidates it against the immutable
            # evidence binding and current active formal CourseKnowledgeBinding.
            context["_formal_generation_target"] = formal_generation_target_context(
                formal_knowledge_target
            )
            initial_provider_count = int(task.provider_request_count or 0)
            if initial_provider_count != 0:
                raise ValueError("formal_generation_task_already_dispatched")
            context["_formal_provider_request_count_before"] = initial_provider_count
        db.commit()

        with _generation_budget_context(
            db,
            task_id=task.id,
            diagnostic_session=diagnostic_session,
            runtime_guard=runtime_guard,
        ) as budget:
            for sequence, stage in enumerate(STAGES, start=1):
                if sequence <= completed_checkpoint_sequence:
                    continue
                budget.checkpoint("between_stages")
                current_stage = stage
                if (
                    competition_decision_hook is not None
                    and str(stage["key"]) == "decision"
                ):
                    # The hook owns the whole decision phase: it creates the
                    # Stage 11 protocol records and seals the ordinary Stage 4
                    # decision checkpoint.  Do not run the historical single
                    # DecisionAgent as well, otherwise a duplicate checkpoint
                    # could hide which decision path released the course.
                    task.current_stage = canonical_stage_code("decision")
                    record_stage_started(
                        db,
                        guard=runtime_guard,
                        stage_code="decision",
                    )
                    db.commit()
                    decision_output = competition_decision_hook(
                        db,
                        task=task,
                        checkpoint_context=context,
                        guard=runtime_guard,
                    )
                    if not isinstance(decision_output, Mapping):
                        raise ValueError("competition_multi_agent_decision_invalid")
                    context["decision"] = dict(decision_output)
                    task.progress = stage["progress"]
                    db.commit()
                    continue
                evidence_trace = _execute_stage(
                    db,
                    task=task,
                    goal=goal,
                    stage=stage,
                    context=context,
                    evidence_trace=evidence_trace,
                    diagnostic_session=diagnostic_session,
                    runtime_guard=runtime_guard,
                    checkpoint_sequence=sequence,
                )
                # Early publish: after course_generation succeeds, create
                # Course + UserCourse + LearningPath so the user can start
                # learning immediately while assessment/review/decision
                # continue in the remaining stages (background generation).
                if sequence == 5 and task.result_course_id is None:
                    course = _publish_content_now(
                        db, task=task, goal=goal, context=context,
                    )
                    if course is not None:
                        task.result_course_id = course.id
                        task.progress = stage["progress"]
                        db.commit()
            if _is_formal_rag_task(task=task, goal=goal):
                if evidence_trace is None:
                    raise ValueError("generation_evidence_trace_missing")
                context[FINALIZER_OBSERVABILITY_CONTEXT_KEY] = finalizer_observability
                finalizer_observability["finalizer_started"] = True
                _record_finalizer_step(
                    finalizer_observability,
                    "phase4_final_artifact_hashes_seal",
                )
                evidence_trace = evidence_trace.seal_final_artifact_outputs(
                    _final_artifact_sha256_by_generation_unit(context)
                )
                _record_finalizer_step(
                    finalizer_observability,
                    "phase4_evidence_trace_complete_check",
                )
                evidence_trace.assert_complete(
                    tuple(
                        unit.generation_unit_id
                        for unit in build_formal_generation_unit_manifest()
                    )
                )
                _record_finalizer_step(
                    finalizer_observability,
                    "provider_dispatch_ledger_balance_check",
                )
                budget.assert_dispatch_ledger_balanced()
            budget.checkpoint("before_final_commit")
            _record_finalizer_step(
                finalizer_observability,
                "generation_source_summary_build",
            )
            source_summary = generation_source_for_task(
                db,
                task,
                output_complete=True,
            )
            source_summary["current_stage"] = "completed"
            if _is_formal_rag_task(task=task, goal=goal):
                source_summary["resource_contract_version"] = (
                    PERSONALIZED_RAG_CONTRACT_VERSION
                )
                source_summary["quality_gate_version"] = (
                    PERSONALIZED_RAG_QUALITY_GATE_VERSION
                )
            _record_finalizer_step(
                finalizer_observability,
                "generation_source_summary_validate",
            )
            source_summary = validate_generation_source_summary_for_write(
                source_summary
            )
            if strict_formal_execution:
                # This check is deliberately before the final artifact
                # transaction.  A fallback/mock/seed/missing Provider trace
                # can leave terminal evidence, but it cannot publish a course
                # or materialize partial Scene/Action output.
                from app.services.formal_generation_service import (
                    assert_formal_generation_completion,
                    collect_formal_provider_cost,
                )

                assert_formal_generation_completion(source_summary)
                # Formal output cannot be materialized until all actual
                # Provider dispatches are priceable from server-written safe
                # usage envelopes.  This is intentionally before the final
                # transaction so no partial Block/Scene/Action survives a
                # missing usage or retry/repair violation.
                db.flush()
                db.refresh(task)
                initial_provider_count = context.get(
                    "_formal_provider_request_count_before"
                )
                if (
                    isinstance(initial_provider_count, bool)
                    or not isinstance(initial_provider_count, int)
                    or initial_provider_count != 0
                    or int(task.provider_request_count or 0) < initial_provider_count
                ):
                    raise ValueError("formal_provider_dispatch_baseline_invalid")
                dispatch_delta = int(task.provider_request_count or 0) - initial_provider_count
                source_summary["formal_provider_cost"] = collect_formal_provider_cost(
                    db,
                    task_id=task.id,
                    settings=get_settings(),
                    expected_physical_dispatches=dispatch_delta,
                )
                source_summary["formal_provider_dispatch_ledger"] = {
                    "initial_provider_request_count": initial_provider_count,
                    "final_provider_request_count": int(task.provider_request_count or 0),
                    # Strict formal mode permits neither transport retries nor
                    # model repairs, so logical and physical dispatch counts
                    # must be the same task-local delta.
                    "logical_dispatches": dispatch_delta,
                    "physical_dispatches": dispatch_delta,
                }
            _record_finalizer_decision_state(
                finalizer_observability,
                context.get("decision"),
            )
            _record_finalizer_step(
                finalizer_observability,
                "final_transaction_start",
            )

            def build_final_artifacts(
                session: Session,
                running_task: GenerationTask,
            ) -> Course:
                _record_finalizer_step(
                    finalizer_observability,
                    "final_transaction_build_artifacts",
                )
                return _persist_generation_artifacts(
                    session,
                    task=running_task,
                    goal=goal,
                    context=context,
                    generation_source=source_summary,
                    evidence_trace=evidence_trace,
                    strict_formal_execution=strict_formal_execution,
                )

            def audit_final_transaction(
                connection: Connection,
                running_task: GenerationTask,
                course: Course,
            ) -> None:
                _record_finalizer_step(
                    finalizer_observability,
                    "final_transaction_precommit_audit",
                )
                _audit_phase4_rag_final_transaction(
                    db,
                    connection,
                    task=running_task,
                    course=course,
                    finalizer_observability=finalizer_observability,
                )

            finalize_generation_transaction(
                db,
                task_id=task.id,
                build_artifacts=build_final_artifacts,
                source_summary=source_summary,
                precommit_audit=(
                    audit_final_transaction
                    if _is_formal_rag_task(task=task, goal=goal)
                    else None
                ),
                runtime_guard=runtime_guard,
            )
            _record_finalizer_step(
                finalizer_observability,
                "final_transaction_committed",
            )

        completed_task = db.get(GenerationTask, task_id)
        if completed_task is None:
            raise ValueError("generation_task_missing_after_completion")
        db.refresh(completed_task)
        return completed_task
    except (
        GenerationCancelled,
        GenerationCompletionConflict,
        GenerationRuntimeFenceError,
    ):
        db.rollback()
        cancelled_task = db.get(GenerationTask, task_id)
        if cancelled_task is None:
            raise
        db.refresh(cancelled_task)
        return cancelled_task
    except Exception as exc:
        safe_error = _safe_generation_failure(exc)
        logger.error(
            "generation task %s failed with safe code %s (%s)",
            task_id,
            safe_error,
            _safe_exception_type(exc),
            exc_info=True,
        )
        db.rollback()
        if finalizer_observability.get("transaction_started"):
            finalizer_observability["transaction_rolled_back"] = True
            finalizer_observability["rollback_completed"] = True
        if finalizer_observability.get("finalizer_started"):
            finalizer_observability["first_failed_finalizer_step"] = (
                _safe_finalizer_step_code(
                    str(finalizer_observability.get("last_observed_step") or "")
                )
            )
        failed_task = db.get(GenerationTask, task_id)
        if failed_task is None:
            raise

        finalizer_failure_observability = _finalizer_failure_observability(
            exc,
            safe_error=safe_error,
            state=finalizer_observability,
            current_stage=current_stage,
        )
        transitioned = conditional_transition_task(
            db,
            task_id=failed_task.id,
            from_statuses={"running"},
            to_status="failed",
            values={
                "error_message": safe_error,
                **(
                    {
                        "current_stage": "failed",
                        "safe_failure_code": safe_error,
                        "terminal_at": func.now(),
                        "worker_owner": None,
                        "lease_token": None,
                        "lease_expires_at": None,
                    }
                    if runtime_guard is not None
                    else {}
                ),
            },
            runtime_guard=runtime_guard,
        )
        if not transitioned:
            db.rollback()
            db.refresh(failed_task)
            return failed_task
        # Progressive early publish may have committed Course/UserCourse/
        # CourseSlide rows before the stage failed; a failed task must not
        # leave learnable artifacts behind (atomicity invariant).
        _cleanup_early_published_course(db, task_id=failed_task.id)
        failed_task.result_course_id = None
        existing_log = None
        if current_stage is not None:
            existing_log = db.scalar(
                select(AgentLog)
                .where(
                    AgentLog.task_id == failed_task.id,
                    AgentLog.agent_key == str(current_stage["key"]),
                )
                .order_by(AgentLog.id.desc())
            )
        failed_task.current_stage = "failed"
        if existing_log is None or existing_log.status != "failed":
            ended_at = _now()
            failed_meta = {
                "contract_version": CONTRACT_VERSION,
                "stage_code": "failed",
                "agent_name": "GenerationFinalizer",
                "display_name": stage_display_name("failed"),
                "source": "",
                "fallback_used": False,
                "fallback_reason": "",
                "input_summary": f"task_id={failed_task.id}",
                "output_summary": "",
                "error_message": safe_error,
                "model_provider": "",
                "model_name": "",
                "duration_ms": 0,
                "attempt_count": 0,
                "retry_count": 0,
                "repair_count": 0,
                "partial_output": False,
                "partial_recovered": False,
                "output_complete": False,
                "validation_observability": finalizer_failure_observability,
                "contributes_to_result": False,
                "synthetic_trace": False,
                "execution_mode": "live",
            }
            failed_input: dict[str, Any] = {"task_id": failed_task.id}
            failed_output: dict[str, Any] = {"_agent_meta": failed_meta}
            if _is_formal_rag_task(task=failed_task, goal=goal):
                failed_input = _phase4_audit_input_summary(
                    db,
                    task=failed_task,
                    goal=goal,
                    context=context,
                ).model_dump(mode="json")
                audit = _phase4_agent_audit_record(
                    db,
                    task=failed_task,
                    goal=goal,
                    context=context,
                    output={},
                    meta=failed_meta,
                    audit_events=["rejected"],
                    schema_status="failed",
                    schema_errors=[safe_error],
                )
                failed_output = {
                    **audit.model_dump(mode="json"),
                    "_agent_meta": _phase4_sanitized_agent_meta(failed_meta),
                }
            db.add(
                AgentLog(
                    task_id=failed_task.id,
                    agent_key="failed",
                    agent_name="GenerationFinalizer",
                    status="failed",
                    input_data=failed_input,
                    output_data=failed_output,
                    summary="课程生成失败。",
                    error_message=safe_error,
                    started_at=ended_at,
                    ended_at=ended_at,
                )
            )
        if runtime_guard is not None:
            db.flush()
            db.refresh(failed_task)
            record_terminal_event(
                db,
                task_id=failed_task.id,
                terminal_status="failed",
                reason_code=safe_error,
                lease_epoch=runtime_guard.lease_epoch,
            )
        db.commit()
        db.refresh(failed_task)
        return failed_task


def run_mock_generation_task(
    db: Session,
    *,
    task_id: int,
    diagnostic_session: PlanningDiagnosticSession | None = None,
    runtime_guard: GenerationRuntimeGuard | None = None,
) -> GenerationTask:
    """Legacy/demo compatibility wrapper around the generic executor.

    Formal delivery code must call ``formal_generation_service`` instead;
    retaining this name prevents unrelated offline regression fixtures from
    silently changing their declared source mode.
    """

    return run_generation_task(
        db,
        task_id=task_id,
        diagnostic_session=diagnostic_session,
        runtime_guard=runtime_guard,
        strict_formal_execution=False,
    )


def run_planning_diagnostic_task(
    db: Session,
    *,
    task_id: int,
    diagnostic_session: PlanningDiagnosticSession,
) -> tuple[GenerationTask, Path]:
    """Run one explicitly authorized task and export only reconciled safe metadata."""

    task = run_generation_task(
        db,
        task_id=task_id,
        diagnostic_session=diagnostic_session,
    )
    logs = db.scalars(
        select(AgentLog)
        .where(
            AgentLog.task_id == task_id,
            AgentLog.agent_key.in_(("diagnosis", "planning")),
        )
        .order_by(AgentLog.id)
    ).all()
    agent_log_attempt_count = 0
    for log in logs:
        output = log.output_data if isinstance(log.output_data, Mapping) else {}
        meta = output.get("_agent_meta") if isinstance(output, Mapping) else None
        if isinstance(meta, Mapping):
            value = meta.get("attempt_count")
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                agent_log_attempt_count += value
    course_artifact_count = int(
        db.scalar(
            select(func.count())
            .select_from(Course)
            .where(Course.generation_task_id == task_id)
        )
        or 0
    )
    sidecar_artifact_count = int(
        db.scalar(
            select(func.count())
            .select_from(AgentLog)
            .where(
                AgentLog.task_id == task_id,
                AgentLog.agent_key == "evidence_sidecar",
            )
        )
        or 0
    )
    budget_provider_request_count = diagnostic_session.budget_provider_request_count
    if budget_provider_request_count is None:
        raise PlanningDiagnosticError("planning_diagnostic_reconciliation_failed")
    diagnostic_session.reconcile(
        budget_provider_request_count=budget_provider_request_count,
        agent_log_attempt_count=agent_log_attempt_count,
        transport_dispatch_count=diagnostic_session.transport_dispatch_count,
        course_artifact_count=course_artifact_count,
        sidecar_artifact_count=sidecar_artifact_count,
    )
    return task, diagnostic_session.export_fixture()


def _execute_stage(
    db: Session,
    *,
    task: GenerationTask,
    goal: LearningGoal,
    stage: dict[str, Any],
    context: dict[str, Any],
    evidence_trace: GenerationEvidenceTrace | None = None,
    diagnostic_session: PlanningDiagnosticSession | None = None,
    runtime_guard: GenerationRuntimeGuard | None = None,
    checkpoint_sequence: int | None = None,
) -> GenerationEvidenceTrace | None:
    _assert_generation_task_running(
        db,
        task_id=task.id,
        runtime_guard=runtime_guard,
    )
    task.current_stage = canonical_stage_code(stage["key"])
    stage_key = str(stage["key"])
    planning_audit_observation = (
        _PlanningStageAuditObservation(task_id=task.id)
        if stage_key == "planning" and _is_formal_rag_task(task=task, goal=goal)
        else None
    )
    phase4_audit_only = _is_phase4_audit_stage(
        task=task,
        goal=goal,
        stage_key=stage_key,
    )
    input_data = _stage_input(task=task, goal=goal, context=context)
    if phase4_audit_only:
        input_data = _phase4_audit_input_summary(
            db,
            task=task,
            goal=goal,
            context=context,
            raw_input=input_data,
        ).model_dump(mode="json")

    log = AgentLog(
        task_id=task.id,
        agent_key=stage_key,
        agent_name=str(stage["name"]),
        status="running",
        input_data=input_data,
        started_at=_now(),
    )
    db.add(log)
    if runtime_guard is not None:
        record_stage_started(
            db,
            guard=runtime_guard,
            stage_code=stage_key,
        )
    db.commit()
    db.refresh(log)

    handler = _stage_handler(str(stage["handler"]))
    llm_traces: list[dict[str, Any]] = []
    trace_token = activate_llm_trace_collection(llm_traces)
    try:
        if _is_formal_rag_task(task=task, goal=goal):
            if stage_key in {"planning", "course_generation", "practice_test", "review"}:
                if evidence_trace is None:
                    raise ValueError("generation_evidence_trace_missing")
                handler_kwargs: dict[str, Any] = {
                    "evidence_trace": evidence_trace,
                }
                if stage_key == "planning":
                    handler_kwargs["diagnostic_session"] = diagnostic_session
                    handler_kwargs["planning_audit_observation"] = (
                        planning_audit_observation
                    )
                grounded_result = handler(
                    db,
                    task,
                    goal,
                    context,
                    **handler_kwargs,
                )
                if not isinstance(grounded_result, _GroundedStageResult):
                    raise ValueError("grounded_stage_result_invalid")
                output = grounded_result.output
                evidence_trace = grounded_result.evidence_trace
            elif stage_key in {"diagnosis", "decision"}:
                with _provider_dispatch_context(
                    ProviderDispatchScope(
                        classification="non_evidence",
                        agent_key=stage_key,
                        logical_call_id=f"task:{task.id}:{stage_key}:01",
                    )
                ):
                    if stage_key == "diagnosis":
                        output = handler(
                            db,
                            task,
                            goal,
                            context,
                            diagnostic_session=diagnostic_session,
                        )
                    else:
                        output = handler(db, task, goal, context)
            else:
                with _provider_dispatch_context(
                    ProviderDispatchScope(
                        classification="zero_dispatch",
                        agent_key=stage_key,
                        logical_call_id=f"task:{task.id}:{stage_key}:zero",
                    )
                ):
                    output = handler(db, task, goal, context)
                if stage_key == "retrieval":
                    evidence_trace = _start_generation_evidence_trace(
                        task=task,
                        retrieval=output,
                        execution_id=f"task:{task.id}:retrieval-log:{log.id}",
                    )
        else:
            output = handler(db, task, goal, context)
        _assert_generation_task_running(
            db,
            task_id=task.id,
            runtime_guard=runtime_guard,
        )
        context[str(stage["key"])] = output
    except GenerationCancelled:
        if runtime_guard is not None:
            assert_runtime_guard(
                db,
                guard=runtime_guard,
                allow_expired_deadline=True,
            )
        ended_at = _now()
        trace_meta = _aggregate_llm_traces(llm_traces)
        log.status = "cancelled"
        log.summary = "generation cancelled"
        log.error_message = "cancelled_by_user"
        log.ended_at = ended_at
        cancel_meta = {
            "contract_version": CONTRACT_VERSION,
            "stage_code": canonical_stage_code(stage["key"]),
            "source": (
                "rule_fallback"
                if planning_audit_observation is not None
                and planning_audit_observation.fallback_used
                else ""
            ),
            "fallback_used": (
                planning_audit_observation is not None
                and planning_audit_observation.fallback_used
            ),
            "fallback_reason": (
                planning_audit_observation.fallback_reason
                if planning_audit_observation is not None
                and planning_audit_observation.fallback_used
                else ""
            ),
            "input_summary": _summarize_stage_input(log.input_data),
            "output_summary": "",
            "error_message": "cancelled_by_user",
            "model_provider": trace_meta["provider"],
            "model_name": trace_meta["model"],
            "duration_ms": _duration_ms(log.started_at, ended_at),
            "attempt_count": trace_meta["attempt_count"],
            "retry_count": trace_meta["retry_count"],
            "repair_count": trace_meta["repair_count"],
            "local_repair_count": trace_meta["local_repair_count"],
            "partial_output": trace_meta["partial_output"],
            "partial_recovered": trace_meta["partial_recovered"],
            "output_complete": False,
            "formal_usage_traces": trace_meta["formal_usage_traces"],
            "usage_complete": trace_meta["usage_complete"],
            "input_tokens": trace_meta["input_tokens"],
            "output_tokens": trace_meta["output_tokens"],
            "total_tokens": trace_meta["total_tokens"],
            "validation_observability": trace_meta["validation_observability"],
            "contributes_to_result": False,
            "synthetic_trace": False,
            "execution_mode": "live",
        }
        if phase4_audit_only:
            audit = _phase4_agent_audit_record(
                db,
                task=task,
                goal=goal,
                context=context,
                output={},
                meta=cancel_meta,
                audit_events=(
                    ["fallback", "rejected"]
                    if cancel_meta["fallback_used"]
                    else ["rejected"]
                ),
                schema_status="failed",
                schema_errors=["cancelled_by_user"],
            )
            log.output_data = {
                **audit.model_dump(mode="json"),
                "_agent_meta": _phase4_sanitized_agent_meta(cancel_meta),
            }
        else:
            log.output_data = {"_agent_meta": cancel_meta}
        if not task.error_message:
            task.error_message = "cancelled_by_user"
        db.commit()
        raise
    except Exception as exc:
        if runtime_guard is not None:
            assert_runtime_guard(
                db,
                guard=runtime_guard,
                allow_expired_deadline=True,
            )
        safe_error = _safe_generation_failure(exc)
        logger.error(
            "generation stage %s failed with safe code %s (%s)",
            stage_key,
            safe_error,
            _safe_exception_type(exc),
            exc_info=True,
        )
        ended_at = _now()
        log.status = "failed"
        log.summary = "课程生成失败。"
        log.error_message = safe_error
        log.ended_at = ended_at
        trace_meta = _aggregate_llm_traces(llm_traces)
        failure_meta = {
            "contract_version": CONTRACT_VERSION,
            "stage_code": canonical_stage_code(stage["key"]),
            "source": (
                "rule_fallback"
                if planning_audit_observation is not None
                and planning_audit_observation.fallback_used
                else ""
            ),
            "fallback_used": (
                planning_audit_observation is not None
                and planning_audit_observation.fallback_used
            ),
            "fallback_reason": (
                planning_audit_observation.fallback_reason
                if planning_audit_observation is not None
                and planning_audit_observation.fallback_used
                else ""
            ),
            "input_summary": _summarize_stage_input(log.input_data),
            "output_summary": "",
            "error_message": safe_error,
            "model_provider": trace_meta["provider"],
            "model_name": trace_meta["model"],
            "duration_ms": _duration_ms(log.started_at, ended_at),
            "attempt_count": trace_meta["attempt_count"],
            "retry_count": trace_meta["retry_count"],
            "repair_count": trace_meta["repair_count"],
            "local_repair_count": trace_meta["local_repair_count"],
            "partial_output": trace_meta["partial_output"],
            "partial_recovered": trace_meta["partial_recovered"],
            "output_complete": False,
            "formal_usage_traces": trace_meta["formal_usage_traces"],
            "usage_complete": trace_meta["usage_complete"],
            "input_tokens": trace_meta["input_tokens"],
            "output_tokens": trace_meta["output_tokens"],
            "total_tokens": trace_meta["total_tokens"],
            "validation_observability": trace_meta["validation_observability"],
            "contributes_to_result": False,
            "synthetic_trace": False,
            "execution_mode": "live",
        }
        if phase4_audit_only:
            audit = _phase4_agent_audit_record(
                db,
                task=task,
                goal=goal,
                context=context,
                output={},
                meta=failure_meta,
                audit_events=(
                    ["fallback", "rejected"]
                    if failure_meta["fallback_used"]
                    else ["rejected"]
                ),
                schema_status="failed",
                schema_errors=[safe_error],
            )
            log.output_data = {
                **audit.model_dump(mode="json"),
                "_agent_meta": _phase4_sanitized_agent_meta(failure_meta),
            }
        else:
            log.output_data = {"_agent_meta": failure_meta}
        task.error_message = safe_error
        db.commit()
        raise
    finally:
        reset_llm_trace_collection(trace_token)

    ended_at = _now()
    meta = _agent_meta(
        stage_key=str(stage["key"]),
        input_data=log.input_data,
        output=output,
        started_at=log.started_at,
        ended_at=ended_at,
        llm_traces=llm_traces,
    )
    output.pop("_reuse_meta", None)
    log.status = "fallback" if meta["fallback_used"] else "success"
    if phase4_audit_only:
        audit = _phase4_agent_audit_record(
            db,
            task=task,
            goal=goal,
            context=context,
            output=output,
            meta=meta,
            audit_events=["adapted", "validated"],
        )
        log.output_data = {
            **audit.model_dump(mode="json"),
            "_agent_meta": _phase4_sanitized_agent_meta(meta),
        }
    else:
        log.output_data = {**output, "_agent_meta": meta}
    log.summary = _stage_summary(stage_key, output)
    log.ended_at = ended_at
    task.progress = stage["progress"]
    if runtime_guard is not None:
        if checkpoint_sequence is None:
            raise ValueError("generation_checkpoint_sequence_missing")
        write_stage_checkpoint(
            db,
            guard=runtime_guard,
            stage_code=stage_key,
            sequence=checkpoint_sequence,
            context=context,
            evidence_trace=serialize_generation_evidence_trace(evidence_trace),
        )
    db.commit()
    db.refresh(task)
    return evidence_trace


def _stage_handler(name: str) -> StageHandler:
    handler = globals().get(name)
    if handler is None:
        raise ValueError(f"阶段处理器 {name} 未配置")
    return handler


@contextmanager
def _provider_dispatch_context(scope: ProviderDispatchScope):
    token = activate_provider_dispatch_scope(scope)
    try:
        yield
    finally:
        reset_provider_dispatch_scope(token)


def _start_generation_evidence_trace(
    *,
    task: GenerationTask,
    retrieval: Mapping[str, Any],
    execution_id: str | None = None,
) -> GenerationEvidenceTrace:
    authority_snapshot = build_retrieval_authority_snapshot(retrieval)
    return GenerationEvidenceTrace.start(
        task_id=task.id,
        execution_id=(
            str(execution_id or "").strip()
            or f"task:{task.id}:formal-generation:01"
        ),
        retrieval_identity_set=authority_snapshot.retrieval_identity_set,
        retrieval_authority=authority_snapshot,
    )


_ARTIFACT_KIND_BY_UNIT_KIND = {
    "planning_structure": "learning_path",
    "planning_node": "learning_path_node",
    "content_chapter": "handout_chapter",
    "assessment_item": "assessment_item",
    "practice_guide": "practice_guide",
}


def _generation_unit_definition(generation_unit_id: str) -> GenerationUnitDefinition:
    definition = next(
        (
            item
            for item in build_formal_generation_unit_manifest()
            if item.generation_unit_id == generation_unit_id
        ),
        None,
    )
    if definition is None:
        raise ValueError("generation_unit_not_manifested")
    return definition


def _task_invocation_mode(task: GenerationTask) -> str:
    options = task.generation_options if isinstance(task.generation_options, dict) else {}
    task_meta = options.get("_task_meta") if isinstance(options.get("_task_meta"), dict) else {}
    return "test_double" if task_meta.get("execution_mode") == "test_double" else "live"


def _unit_grounding_transport(
    *,
    task: GenerationTask,
    trace: GenerationEvidenceTrace,
    retrieval: Mapping[str, Any],
    definition: GenerationUnitDefinition,
    required_point_texts: Sequence[Any],
) -> tuple[GroundingTransport, GenerationEvidenceTrace]:
    texts = tuple(
        _dedupe(
            [
                str(value).strip()
                for value in required_point_texts
                if str(value or "").strip()
            ]
        )[:8]
    )
    point_ids = tuple(
        f"{definition.generation_unit_id}.point.{index:02d}"
        for index in range(1, len(texts) + 1)
    )
    text_by_id = dict(zip(point_ids, texts, strict=True))
    canonical_chunks = tuple(
        chunk
        for chunk in (retrieval.get("retrieved_chunks") or ())
        if isinstance(chunk, Mapping)
        and str(chunk.get("verification_status") or "") == "verified"
    )
    classification = classify_required_points(texts, canonical_chunks)
    supporting_by_id = {
        point_id: classification.supporting_chunk_ids_by_required_point.get(text, ())
        for point_id, text in text_by_id.items()
    }
    transport = build_grounding_transport(
        task_id=task.id,
        retrieval_identity_sha256=trace.retrieval_identity_sha256,
        generation_unit_id=definition.generation_unit_id,
        artifact_selector=definition.artifact_selector,
        artifact_intent=definition.artifact_intent,
        required_point_ids=point_ids,
        required_point_text_by_id=text_by_id,
        supporting_chunk_ids_by_required_point=supporting_by_id,
        canonical_chunks=canonical_chunks,
    )
    existing = next(
        (
            unit
            for unit in trace.generation_units
            if unit.generation_unit_id == definition.generation_unit_id
        ),
        None,
    )
    if existing is None:
        trace = trace.register_generation_unit(
            agent_key=definition.agent_key,
            artifact_kind=_ARTIFACT_KIND_BY_UNIT_KIND[definition.unit_kind],
            artifact_selector=definition.artifact_selector,
            artifact_intent=definition.artifact_intent,
            projection=transport.projection,
        )
    elif existing.projection != transport.projection:
        raise ValueError("generation_unit_grounding_projection_changed")
    return transport, trace


def _unit_receipts(
    trace: GenerationEvidenceTrace,
    generation_unit_id: str,
) -> tuple[GroundingConsumptionReceipt, ...]:
    return tuple(
        receipt
        for receipt in trace.receipts
        if receipt.generation_unit_id == generation_unit_id
    )


def _execute_grounded_generation_unit(
    *,
    task: GenerationTask,
    trace: GenerationEvidenceTrace,
    retrieval: Mapping[str, Any],
    definition: GenerationUnitDefinition,
    required_point_texts: Sequence[Any],
    base_payload: Mapping[str, Any],
    provider_call: Callable[[dict[str, Any]], dict[str, Any]],
    rule_call: Callable[[RuleGroundingReader, tuple[str, ...]], dict[str, Any]],
    artifact_selector: Callable[[dict[str, Any]], Any],
    correction: bool = False,
    on_rule_fallback: Callable[[int, str, str], None] | None = None,
) -> _GroundedUnitResult:
    transport, trace = _unit_grounding_transport(
        task=task,
        trace=trace,
        retrieval=retrieval,
        definition=definition,
        required_point_texts=required_point_texts,
    )
    payload = {
        **dict(base_payload),
        "evidence_generation": transport.runtime_grounding.model_dump(mode="json"),
    }
    invocation_kind = "correction" if correction else "initial"
    receipt_offset = len(_unit_receipts(trace, definition.generation_unit_id))
    invocation_prefix = (
        f"task:{task.id}:{definition.generation_unit_id}:{invocation_kind}:"
        f"{receipt_offset + 1:02d}"
    )
    agent_key = "quality_correction" if correction else definition.agent_key
    capture_token = activate_grounding_invocation(
        transport=transport,
        invocation_prefix=invocation_prefix,
        invocation_kind=invocation_kind,
    )
    response: dict[str, Any] = {}
    provider_error: Exception | None = None
    try:
        with _provider_dispatch_context(
            ProviderDispatchScope(
                classification="evidence",
                agent_key=agent_key,
                logical_call_id=invocation_prefix,
                generation_unit_id=definition.generation_unit_id,
                artifact_correction=correction,
            )
        ):
            response = provider_call(payload)
        capture = get_active_grounding_invocation()
        observations = tuple(capture.observations if capture is not None else ())
    except (
        GenerationCancelled,
        GenerationBudgetExceeded,
        ProviderDispatchClassificationError,
        GroundingTransportError,
        EvidenceTraceIntegrityError,
        PlanningDiagnosticError,
    ) as exc:
        logger.error(
            "grounded generation integrity failure with safe code %s (%s)",
            _safe_generation_failure(exc),
            _safe_exception_type(exc),
        )
        raise
    except Exception as exc:
        provider_error = exc
        capture = get_active_grounding_invocation()
        observations = tuple(capture.observations if capture is not None else ())
    finally:
        reset_grounding_invocation(capture_token)

    artifact_output: Any | None = None
    try:
        artifact_output = artifact_selector(response)
    except (KeyError, IndexError, TypeError, ValueError):
        artifact_output = None
    trusted_provider_output = bool(
        response.get("source") == "llm"
        and response.get("fallback_used") is not True
        and artifact_output is not None
        and observations
        and observations[-1].output_complete
    )
    for index, observation in enumerate(observations):
        if observation.physical_dispatch_count < 1:
            continue
        accepts_artifact = trusted_provider_output and index == len(observations) - 1
        outcome = (
            "accepted"
            if accepts_artifact
            else "rejected"
            if observation.output_complete
            else "failed"
        )
        previous = _unit_receipts(trace, definition.generation_unit_id)
        receipt = record_observed_provider_consumption(
            transport=transport,
            observation=observation,
            agent_key=agent_key,
            invocation_mode=_task_invocation_mode(task),
            logical_attempt_index=len(previous) + 1,
            accepted_output=artifact_output if accepts_artifact else None,
            outcome=outcome,
            previous_receipt_sha256=(previous[-1].receipt_sha256 if previous else None),
        )
        trace = trace.append_receipt(receipt)

    if trusted_provider_output:
        return _GroundedUnitResult(
            response=response,
            artifact_output=artifact_output,
            evidence_trace=trace,
        )

    previous = _unit_receipts(trace, definition.generation_unit_id)
    rule_execution = execute_grounded_rule_fallback(
        transport=transport,
        agent_key=agent_key,
        invocation_id=f"{invocation_prefix}:rule",
        invocation_kind="correction" if correction else "fallback",
        logical_attempt_index=len(previous) + 1,
        rule=lambda reader: rule_call(
            reader,
            transport.projection.required_point_ids,
        ),
        accepted_output_selector=artifact_selector,
        previous_receipt_sha256=(previous[-1].receipt_sha256 if previous else None),
    )
    trace = trace.append_receipt(rule_execution.receipt)
    rule_response = dict(rule_execution.output)
    if provider_error is not None:
        rule_response.setdefault("fallback_reason", "grounded_provider_failed")
        rule_response.setdefault(
            "error_message",
            _safe_generation_failure(provider_error),
        )
    rule_artifact_output = artifact_selector(rule_response)
    if on_rule_fallback is not None:
        on_rule_fallback(
            task.id,
            definition.generation_unit_id,
            _fallback_reason(rule_response) or "rule_fallback",
        )
    return _GroundedUnitResult(
        response=rule_response,
        artifact_output=rule_artifact_output,
        evidence_trace=trace,
    )


def _read_all_unit_grounding(reader: RuleGroundingReader, point_ids: Sequence[str]) -> list[str]:
    evidence_texts: list[str] = []
    for point_id in point_ids:
        chunks = reader.read_required_point(point_id)
        evidence_texts.extend(chunk.content for chunk in chunks)
    return _dedupe(evidence_texts)


def _frozen_outline_planning_output(task: GenerationTask) -> dict[str, Any] | None:
    """Replay the user-confirmed frozen outline as the planning output.

    Phase 1.1 (decision B): tasks created after POST /goals/{id}/confirm-plan
    snapshot the frozen outline in generation_options['_frozen_plan']. The
    anchor hash is re-verified at replay time; a mismatch fails closed so a
    tampered or drifted snapshot can never silently become the course plan.
    """

    options = task.generation_options if isinstance(task.generation_options, dict) else {}
    entry = options.get("_frozen_plan")
    if not isinstance(entry, dict):
        return None
    plan = entry.get("plan")
    if not isinstance(plan, dict):
        return None
    recomputed = outline_hash_for_plan(plan)
    stored_hash = str(entry.get("outline_hash") or "")
    if stored_hash != recomputed:
        raise ValueError("frozen_outline_hash_mismatch")
    contract_version = str(entry.get("contract_version") or "")
    if contract_version and contract_version != FROZEN_OUTLINE_CONTRACT_VERSION:
        raise ValueError("frozen_outline_contract_unsupported")
    output = dict(plan)
    events = output.get("generation_events")
    output["generation_events"] = _string_list(events) + [
        "planning_replayed_from_frozen_outline",
    ]
    output["outline_hash"] = recomputed
    output["planning_replayed_from_frozen_outline"] = True
    # Honest stage semantics: THIS run deterministically replayed a
    # user-confirmed outline; it must not count as an LLM fallback.
    output["source"] = "deterministic"
    output["fallback_used"] = False
    output.pop("fallback_reason", None)
    output.pop("error_message", None)
    return output


def _reused_preview_stage_output(
    db: Session,
    *,
    task: GenerationTask,
    agent_key: str,
) -> dict[str, Any]:
    metadata = metadata_from_task(task)
    if metadata["course_variant"] != FORMAL_VARIANT or not metadata["source_preview_course_id"]:
        return {}
    preview_course = db.get(Course, metadata["source_preview_course_id"])
    if preview_course is None or preview_course.generation_task_id is None:
        return {}
    log = db.scalar(
        select(AgentLog)
        .where(
            AgentLog.task_id == preview_course.generation_task_id,
            AgentLog.agent_key == agent_key,
        )
        .order_by(AgentLog.id.desc())
    )
    if log is None or not isinstance(log.output_data, dict):
        return {}
    output = {
        key: value
        for key, value in log.output_data.items()
        if key
        not in {
            "_agent_meta",
            "_reuse_meta",
            "reused_from_preview_course_id",
            "reused_from_preview_task_id",
        }
    }
    if not output:
        return {}
    reuse_meta = _preview_reuse_metadata(
        log=log,
        origin_task_id=preview_course.generation_task_id,
        reused_output=output,
    )
    if reuse_meta["output_complete"] is not True:
        return {}
    output["_reuse_meta"] = reuse_meta
    output["reused_from_preview_course_id"] = preview_course.id
    output["reused_from_preview_task_id"] = preview_course.generation_task_id
    return output


def _preview_reuse_metadata(
    *,
    log: AgentLog,
    origin_task_id: int,
    reused_output: Mapping[str, Any],
) -> dict[str, Any]:
    original_output = log.output_data if isinstance(log.output_data, dict) else {}
    original_meta = original_output.get("_agent_meta")
    if not isinstance(original_meta, Mapping):
        original_meta = {}
    origin_source, origin_stage_source, output_complete = _trusted_origin_source(
        original_meta
    )
    return {
        "contract_version": CONTRACT_VERSION,
        "origin_task_id": origin_task_id,
        "origin_source": origin_source,
        "origin_stage_source": origin_stage_source,
        "origin_content_sha256": _stable_hash(dict(reused_output)),
        "fallback_reason": (
            str(original_meta.get("fallback_reason") or "")
            if origin_source == "rule_fallback"
            else ""
        ),
        "output_complete": output_complete,
        "synthetic_trace": (
            original_meta.get("synthetic_trace") is True
            or origin_source == "seed"
        ),
    }


def _trusted_origin_source(
    meta: Mapping[str, Any],
) -> tuple[str, str, bool]:
    if (
        meta.get("contract_version") != CONTRACT_VERSION
        or meta.get("output_complete") is not True
    ):
        return "unknown", "unknown", False

    execution_mode = str(meta.get("execution_mode") or "").strip().lower()
    stage_source = str(meta.get("source") or "").strip().lower()
    fallback_used = meta.get("fallback_used") is True
    synthetic_trace = meta.get("synthetic_trace") is True

    if execution_mode in {"live", "deterministic"} and stage_source == "deterministic":
        return "unknown", "deterministic", True
    if (
        execution_mode == "live"
        and stage_source == "rule_fallback"
        and fallback_used
    ):
        return "rule_fallback", "rule_fallback", True
    if execution_mode == "seed_fixture" and stage_source == "seed":
        return "seed", "seed", True
    if execution_mode == "test_double" and stage_source == "mock":
        return "mock", "mock", True
    if execution_mode == "live" and stage_source == "llm":
        attempt_count = meta.get("attempt_count")
        provider = meta.get("model_provider")
        model = meta.get("model_name")
        if (
            not isinstance(attempt_count, bool)
            and isinstance(attempt_count, int)
            and attempt_count > 0
            and isinstance(provider, str)
            and bool(provider.strip())
            and isinstance(model, str)
            and bool(model.strip())
            and not fallback_used
            and not synthetic_trace
        ):
            return "real_llm", "llm", True
        return "unknown", "unknown", True
    if execution_mode == "reused":
        inherited_task_id = meta.get("origin_task_id")
        inherited_source = _trusted_content_source(meta.get("origin_source"))
        inherited_hash = _trusted_sha256(meta.get("origin_content_sha256"))
        if (
            _positive_metadata_int(inherited_task_id) is not None
            and inherited_hash is not None
            and inherited_source in {"real_llm", "rule_fallback", "seed", "mock"}
        ):
            return inherited_source, _stage_source_for_origin(inherited_source), True
    return "unknown", "unknown", True


def _positive_metadata_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        parsed = int(value)
    except (TypeError, ValueError):
        return None
    return parsed if parsed > 0 else None


def _trusted_content_source(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = value.strip().lower()
    return (
        normalized
        if normalized in {"real_llm", "rule_fallback", "seed", "mock", "unknown"}
        else None
    )


def _trusted_sha256(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    normalized = value.strip().lower()
    if len(normalized) != 64 or not set(normalized) <= set("0123456789abcdef"):
        return None
    return normalized


def _stage_source_for_origin(origin_source: str) -> str:
    return {
        "real_llm": "llm",
        "rule_fallback": "rule_fallback",
        "seed": "seed",
        "mock": "mock",
    }.get(origin_source, "unknown")


def _run_target_recognition(
    db: Session,
    task: GenerationTask,
    goal: LearningGoal,
    context: dict[str, Any],
) -> dict[str, Any]:
    reused = _reused_preview_stage_output(db, task=task, agent_key="target_recognition")
    if reused:
        return reused
    return _goal_recognition_result(goal)


def _run_diagnosis(
    db: Session,
    task: GenerationTask,
    goal: LearningGoal,
    context: dict[str, Any],
    *,
    diagnostic_session: PlanningDiagnosticSession | None = None,
) -> dict[str, Any]:
    reused = _reused_preview_stage_output(db, task=task, agent_key="diagnosis")
    if reused:
        return reused
    goal_context = context.get("target_recognition") or _goal_recognition_result(goal)
    fused_profile = build_fused_profile(
        db,
        user_id=task.user_id,
        goal_context=goal_context,
    )
    diagnostic_context = (
        diagnostic_session.bind(
            task_id=task.id,
            generation_unit_id="profile_diagnosis",
        )
        if diagnostic_session is not None
        else None
    )
    output = ProfileDiagnosisAgent().diagnose(
        {
            "user_basic_info": fused_profile["user_basic_info"],
            "questionnaire_answers": fused_profile["questionnaire_answers"],
            "learning_background": fused_profile["learning_background"],
            "goal_recognition_result": goal_context,
            "raw_learning_goal": goal.raw_input,
        },
        diagnostic_context=diagnostic_context,
    )
    profile_summary = fused_profile["summary"]
    fused_weak_points = profile_summary.get("weak_points") or []
    output["profile_summary"] = profile_summary
    output["profile_evidence"] = fused_profile["evidence"]
    output["profile_evidence_sources"] = fused_profile["evidence_sources"]
    output["ability_scores"] = fused_profile["ability_scores"]
    output["current_level"] = profile_summary.get("current_level") or output.get("baseline_level")
    output["recommended_difficulty"] = profile_summary.get("recommended_difficulty") or output.get(
        "recommended_difficulty"
    )
    if fused_weak_points:
        output["weaknesses"] = fused_weak_points
        output["knowledge_gaps"] = fused_weak_points
    output["diagnosis_summary"] = profile_summary.get("diagnosis_summary") or output.get(
        "diagnosis_summary"
    )
    return output


def _run_retrieval(
    db: Session,
    task: GenerationTask,
    goal: LearningGoal,
    context: dict[str, Any],
) -> dict[str, Any]:
    topic = _topic(goal)
    diagnosis = context.get("diagnosis") or {}
    weaknesses = _string_list(diagnosis.get("weaknesses"))
    points = _rule_retrieval_points(topic=topic, weaknesses=weaknesses)
    # Keep the retrieval expression faithful and compact. Difficulty,
    # weaknesses, and rule-derived planning labels are downstream planning
    # context rather than source-search terms.
    query = " ".join(
        _dedupe(
            [
                goal.topic or goal.raw_input,
                goal.domain or "",
            ]
        )
    )
    authority = _generation_knowledge_authority(db, task=task, context=context)
    search_result = search_knowledge(
        authority,
        query=query,
        # Rule-derived planning labels are not source claims. Treating them as
        # strict evidence anchors would make a valid retrieval fail closed for
        # labels such as “学习流程” that do not occur verbatim in canonical
        # chunks. Explicit hard evidence requirements can be added to this
        # contract later; the current learning-goal contract has none.
        required_points=[],
        top_k=8,
        purpose="generation",
        subject_type="generation_task",
        subject_id=task.id,
    )
    output = search_result.to_output()
    if _is_competition_demo_task(task=task, goal=goal):
        authority_scope = str(getattr(authority, "data_scope", "") or "").strip()
        if authority_scope != "demo":
            raise ValueError("competition_retrieval_demo_scope_required")
        output["data_scope"] = authority_scope
    output["knowledge_points"] = _dedupe(
        _string_list(output.get("knowledge_points")) + points
    )[:12]
    return output


def _generation_knowledge_authority(
    db: Session,
    *,
    task: GenerationTask,
    context: Mapping[str, Any],
) -> DatabaseKnowledgeAuthority:
    """Choose a retrieval authority without letting strict formal runs drift.

    The normal historical pipeline may continue to use the configured default
    authority.  A strict formal run is different: its target is resolved from
    the server-owned formal-session binding and active CourseKnowledgeBinding
    on every read; it may never bootstrap or query the global demo authority.
    """
    if context.get("_strict_formal_execution") is True:
        from app.services.formal_generation_service import (
            formal_generation_knowledge_authority,
        )

        return formal_generation_knowledge_authority(
            db,
            task=task,
            reservation_id=context.get("_formal_reservation_id"),
            persona=context.get("_formal_persona"),
            target_context=context.get("_formal_generation_target"),
        )
    return database_knowledge_authority(db)


def _rule_retrieval_points(*, topic: str, weaknesses: list[str]) -> list[str]:
    points = [
        f"{topic}核心概念",
        f"{topic}学习流程",
        f"{topic}实践清单",
        "质量复盘与迭代",
    ]
    points.extend(weaknesses[:2])
    return _dedupe(points)[:6]


def _attach_knowledge_references_to_chapter_refs(
    chapter_refs: list[dict[str, Any]],
    *,
    retrieval: dict[str, Any],
    authority: KnowledgeAuthority | None = None,
    competition_tag_alias_selection: bool = False,
) -> list[dict[str, Any]]:
    chunks = [
        chunk
        for chunk in retrieval.get("retrieved_chunks") or []
        if isinstance(chunk, dict)
        and (
            not competition_tag_alias_selection
            or chunk.get("verification_status") == "verified"
        )
    ]
    if competition_tag_alias_selection:
        return _attach_competition_receipt_references(
            chapter_refs,
            retrieval=retrieval,
            chunks=chunks,
        )
    if not chunks:
        return [
            {
                **reference,
                "knowledge_references": [],
                "used_chunk_ids": [],
                "knowledge_insufficient": bool(retrieval.get("knowledge_insufficient", True)),
            }
            for reference in chapter_refs
        ]

    normalized_refs: list[dict[str, Any]] = []
    evidence_validator = EvidenceValidator(knowledge_base=authority)
    for reference in chapter_refs:
        ref = dict(reference)
        selected = evidence_validator.select_used_chunks(
            reference=reference,
            retrieved_chunks=chunks,
            limit=3,
        )
        ref["knowledge_references"] = [_knowledge_reference_from_chunk(chunk) for chunk in selected]
        ref["used_chunk_ids"] = [
            str(chunk.get("chunk_id") or "")
            for chunk in selected
            if chunk.get("chunk_id")
        ]
        ref["knowledge_insufficient"] = bool(retrieval.get("knowledge_insufficient")) or not selected
        normalized_refs.append(ref)
    return normalized_refs


def _attach_competition_receipt_references(
    chapter_refs: list[dict[str, Any]],
    *,
    retrieval: Mapping[str, Any],
    chunks: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Consume only server-selected identities from the sealed tag-cover receipt.

    Competition planning evidence is selected before the first content-model
    dispatch.  This attachment step deliberately does not rerun a broad lexical
    selector: doing so could add a chunk that supports only one of a chapter's
    controlled tags or an unrelated spare reference.  The Provider-authored
    key points are copied through unchanged.
    """

    receipt = retrieval.get("competition_evidence_coverage")
    if (
        not isinstance(receipt, Mapping)
        or receipt.get("contract_version")
        != "competition.planning-evidence-cover.v1"
        or receipt.get("status") != "covered"
        or _string_list(receipt.get("missing_tags"))
    ):
        raise ValueError("competition_planning_canonical_tag_coverage_missing")
    raw_bindings = receipt.get("chapter_bindings")
    if not isinstance(raw_bindings, list):
        raise ValueError("competition_planning_canonical_tag_coverage_missing")
    bindings: dict[str, Mapping[str, Any]] = {}
    for raw_binding in raw_bindings:
        if not isinstance(raw_binding, Mapping):
            raise ValueError("competition_planning_canonical_tag_coverage_missing")
        chapter_id = str(raw_binding.get("chapter_id") or "").strip()
        if not chapter_id or chapter_id in bindings:
            raise ValueError("competition_planning_canonical_tag_coverage_missing")
        bindings[chapter_id] = raw_binding

    chunks_by_identity: dict[tuple[str, str, str], dict[str, Any]] = {}
    for chunk in chunks:
        identity = (
            str(chunk.get("chunk_id") or "").strip(),
            str(chunk.get("chunk_version") or "").strip(),
            str(chunk.get("content_sha256") or "").strip(),
        )
        if not all(identity) or identity in chunks_by_identity:
            raise ValueError("competition_planning_canonical_tag_coverage_missing")
        chunks_by_identity[identity] = chunk

    normalized_refs: list[dict[str, Any]] = []
    for reference in chapter_refs:
        chapter_id = str(reference.get("chapter_id") or "").strip()
        binding = bindings.get(chapter_id)
        required_tags = _string_list(reference.get("knowledge_tags"))
        if binding is None or not required_tags:
            raise ValueError("competition_planning_canonical_tag_coverage_missing")
        if (
            _string_list(binding.get("required_tags")) != required_tags
            or set(_string_list(binding.get("covered_tags"))) != set(required_tags)
            or _string_list(binding.get("missing_tags"))
        ):
            raise ValueError("competition_planning_canonical_tag_coverage_missing")
        raw_selected = binding.get("selected_refs")
        if not isinstance(raw_selected, list) or not 1 <= len(raw_selected) <= 3:
            raise ValueError("competition_planning_canonical_tag_coverage_missing")
        selected: list[dict[str, Any]] = []
        supported_tags: set[str] = set()
        seen_identities: set[tuple[str, str, str]] = set()
        for raw_reference in raw_selected:
            if not isinstance(raw_reference, Mapping):
                raise ValueError("competition_planning_canonical_tag_coverage_missing")
            identity = (
                str(raw_reference.get("chunk_id") or "").strip(),
                str(raw_reference.get("chunk_version") or "").strip(),
                str(raw_reference.get("content_sha256") or "").strip(),
            )
            chunk = chunks_by_identity.get(identity)
            if chunk is None or identity in seen_identities:
                raise ValueError("competition_planning_canonical_tag_coverage_missing")
            raw_supported = set(_string_list(raw_reference.get("supported_tags")))
            if not raw_supported or not raw_supported <= set(required_tags):
                raise ValueError("competition_planning_canonical_tag_coverage_missing")
            supported_tags.update(raw_supported)
            seen_identities.add(identity)
            selected.append(chunk)
        if supported_tags != set(required_tags):
            raise ValueError("competition_planning_canonical_tag_coverage_missing")
        ref = dict(reference)
        ref["knowledge_references"] = [
            _knowledge_reference_from_chunk(chunk) for chunk in selected
        ]
        ref["used_chunk_ids"] = [str(chunk.get("chunk_id")) for chunk in selected]
        ref["knowledge_insufficient"] = bool(
            retrieval.get("knowledge_insufficient", True)
        ) or not selected
        if ref["knowledge_insufficient"]:
            raise ValueError("competition_planning_canonical_tag_coverage_missing")
        normalized_refs.append(ref)
    if set(bindings) != {
        str(reference.get("chapter_id") or "").strip() for reference in chapter_refs
    }:
        raise ValueError("competition_planning_canonical_tag_coverage_missing")
    return normalized_refs


def _knowledge_reference_from_chunk(chunk: dict[str, Any]) -> dict[str, Any]:
    return {
        "knowledge_base_id": str(chunk.get("knowledge_base_id") or ""),
        "knowledge_base_version": str(chunk.get("knowledge_base_version") or ""),
        "chunk_id": str(chunk.get("chunk_id") or ""),
        "chunk_version": str(chunk.get("chunk_version") or ""),
        "title": str(chunk.get("heading") or chunk.get("document_title") or "知识片段"),
        "document_title": str(chunk.get("document_title") or ""),
        "source_path": str(chunk.get("source_path") or ""),
        "heading_path": _string_list(chunk.get("heading_path")),
        "occurrence_index": int(chunk.get("occurrence_index") or 1),
        "parser_version": str(chunk.get("parser_version") or ""),
        "source_version": str(chunk.get("source_version") or ""),
        "content_sha256": str(chunk.get("content_sha256") or ""),
        "verification_status": str(chunk.get("verification_status") or "unverified"),
        "verification_reasons": _string_list(chunk.get("verification_reasons")),
        "knowledge_tags": _string_list(chunk.get("knowledge_tags")),
        "excerpt": str(chunk.get("excerpt") or ""),
    }


def _knowledge_references(value: dict[str, Any]) -> list[dict[str, Any]]:
    references = value.get("knowledge_references")
    if not isinstance(references, list):
        return []
    return [item for item in references if isinstance(item, dict)]


def _knowledge_chunk_ids(value: dict[str, Any]) -> list[str]:
    ids = value.get("used_chunk_ids")
    if isinstance(ids, list):
        return [str(item) for item in ids if str(item).strip()]
    return [
        str(reference.get("chunk_id"))
        for reference in _knowledge_references(value)
        if reference.get("chunk_id")
    ]


def _knowledge_grounding_text(chapter_ref: dict[str, Any] | None) -> str:
    """Build the grounded-writing basis for a chapter from its knowledge refs.

    Gap 2: the retrieved chunk ORIGINAL text (source/heading/excerpt) is what
    the page-level writing prompt is grounded on, so the model writes from
    real knowledge instead of inventing facts. Empty string = no knowledge hit.
    """
    references = _knowledge_references(chapter_ref or {})
    if not references:
        return ""
    segments: list[str] = []
    for reference in references:
        source = str(
            reference.get("source_path")
            or reference.get("document_title")
            or reference.get("title")
            or ""
        ).strip()
        heading = str(reference.get("heading_path") or reference.get("heading") or "").strip()
        excerpt = str(reference.get("excerpt") or "").strip()
        prefix = reference.get("chunk_id") if reference.get("chunk_id") else ""
        line = prefix and f"[{prefix}]" or ""
        if source:
            line += f"来源:{source}"
        if heading:
            line += f"·{heading}"
        if excerpt:
            line += f": {excerpt[:600]}"
        if line:
            segments.append(line.strip())
    return "\n".join(segments)[:8000]


def _knowledge_tags_from_references(references: list[dict[str, Any]]) -> list[str]:
    tags: list[str] = []
    for reference in references:
        tags.extend(_string_list(reference.get("knowledge_tags")))
        if reference.get("title"):
            tags.append(str(reference["title"]))
    return _dedupe(tags)


def _chapter_key_points_with_knowledge(chapter_ref: dict[str, Any]) -> list[str]:
    return _dedupe(
        _string_list(chapter_ref.get("key_points"))
        + _knowledge_tags_from_references(_knowledge_references(chapter_ref))
    )[:8]


_COMPETITION_MAX_RAG_CHAPTERS = 6
_COMPETITION_RAG_SEGMENTS = frozenset(
    {"beginner", "backend_developer", "knowledge_operator"}
)
_COMPETITION_PERSONA_SEGMENTS = {
    "beginner_student": "beginner",
    "backend_developer": "backend_developer",
    "knowledge_operator": "knowledge_operator",
}


def _competition_demo_provenance(task: GenerationTask) -> Mapping[str, Any] | None:
    """Return a verified competition-local marker, never a generic request flag.

    The marker is created only by the server-side competition runner.  A
    malformed marker deliberately remains visible to the finalizer, where the
    materializer rejects it rather than silently returning to the historical
    preview route.  This narrower predicate is used only to opt into the
    compact live-demo generation contract before the decision hook runs.
    """

    options = task.generation_options
    if not isinstance(options, Mapping):
        return None
    provenance = options.get("_competition_demo")
    if not isinstance(provenance, Mapping):
        return None
    from app.services.competition_materialization_service import (
        build_competition_task_provenance,
    )

    expected = build_competition_task_provenance()
    if any(provenance.get(key) != value for key, value in expected.items()):
        return None
    return provenance


def _is_competition_demo_task(
    *,
    task: GenerationTask,
    goal: LearningGoal,
) -> bool:
    """Identify the non-formal, server-owned RAG demonstration route."""

    metadata = metadata_from_task(task)
    return bool(
        _competition_demo_provenance(task)
        and metadata["course_variant"] == PREVIEW_VARIANT
        and metadata["generation_mode"] == PREVIEW_GENERATION_MODE
        and is_rag_topic(goal.raw_input, goal.topic, goal.domain)
    )


def _competition_demo_learner_segment(task: GenerationTask) -> str:
    provenance = _competition_demo_provenance(task)
    if provenance is None:
        raise ValueError("competition_provenance_invalid")
    persona = provenance.get("persona")
    if not isinstance(persona, str):
        raise ValueError("competition_persona_invalid")
    learner_segment = _COMPETITION_PERSONA_SEGMENTS.get(persona)
    if learner_segment is None:
        raise ValueError("competition_persona_invalid")
    return learner_segment


def _compact_competition_planning_output(
    output: Mapping[str, Any],
    *,
    learner_segment: str,
) -> dict[str, Any]:
    """Select the smallest usable RAG chapter cover for one local demo run.

    The normal Phase-4 schema intentionally has eight chapters.  Reusing all
    of them would make the preview/demo path exceed its provider-call ceiling
    once the independently persisted multi-agent deliberation is included.
    This compaction preserves only provider-produced chapters that jointly
    cover every common RAG tag plus the declared persona completion tags.
    Six chapters remain the largest permitted cover: diagnosis + planning +
    six contents + one assessment + one audit + ten protocol calls use twenty
    calls and leave four of the twenty-four-call envelope for schema repair.
    """

    if learner_segment not in _COMPETITION_RAG_SEGMENTS:
        raise ValueError("competition_planning_learner_segment_invalid")
    raw_modules = output.get("modules")
    if not isinstance(raw_modules, list):
        raise ValueError("competition_planning_modules_missing")

    candidates: list[tuple[int, int, dict[str, Any], set[str]]] = []
    for module_position, raw_module in enumerate(raw_modules):
        if not isinstance(raw_module, Mapping):
            raise ValueError("competition_planning_modules_invalid")
        raw_chapters = raw_module.get("chapters")
        if not isinstance(raw_chapters, list):
            raise ValueError("competition_planning_chapters_invalid")
        for chapter_position, raw_chapter in enumerate(raw_chapters):
            if not isinstance(raw_chapter, Mapping):
                raise ValueError("competition_planning_chapters_invalid")
            chapter = dict(raw_chapter)
            if chapter.get("learner_segment") != learner_segment:
                raise ValueError("competition_planning_learner_segment_mismatch")
            tags = set(_string_list(chapter.get("knowledge_tags")))
            if not tags:
                raise ValueError("competition_planning_knowledge_tags_missing")
            candidates.append((module_position, chapter_position, chapter, tags))

    required_tags = set(COMMON_RAG_TAGS) | set(
        PERSONA_COMPLETION_TAGS[learner_segment]
    )
    selected_indexes = next(
        (
            indexes
            for count in range(
                1,
                min(_COMPETITION_MAX_RAG_CHAPTERS, len(candidates)) + 1,
            )
            for indexes in combinations(range(len(candidates)), count)
            if required_tags
            <= set().union(*(candidates[index][3] for index in indexes))
        ),
        None,
    )
    if selected_indexes is None:
        raise ValueError("competition_planning_required_tag_cover_missing")
    selected = [candidates[index] for index in selected_indexes]

    seen_goal_keys: set[str] = set()
    disambiguated_goal_count = 0
    for _module_position, _chapter_position, chapter, _tags in selected:
        original_goal = str(chapter.get("chapter_goal") or "").strip()
        goal_key = " ".join(original_goal.split()).casefold()
        if not goal_key:
            raise ValueError("competition_planning_chapter_goal_missing")
        if goal_key in seen_goal_keys:
            chapter_title = str(chapter.get("chapter_title") or "").strip()
            candidate = f"{chapter_title}: {original_goal}".strip(": ")
            candidate_key = " ".join(candidate.split()).casefold()
            if (
                not chapter_title
                or len(candidate) > 1200
                or candidate_key in seen_goal_keys
            ):
                raise ValueError("competition_planning_chapter_goal_duplicate")
            chapter["chapter_goal"] = candidate
            goal_key = candidate_key
            disambiguated_goal_count += 1
        seen_goal_keys.add(goal_key)

    selected_by_module: dict[int, list[dict[str, Any]]] = {}
    for module_position, _chapter_position, chapter, _tags in selected:
        selected_by_module.setdefault(module_position, []).append(chapter)
    compact_modules: list[dict[str, Any]] = []
    for module_position, raw_module in enumerate(raw_modules):
        chapters = selected_by_module.get(module_position)
        if not chapters:
            continue
        module = dict(raw_module)
        module["chapters"] = chapters
        compact_modules.append(module)
    if not compact_modules:
        raise ValueError("competition_planning_chapters_missing")

    compact = dict(output)
    compact["modules"] = compact_modules
    compact["learner_segment"] = learner_segment
    compact["competition_compaction"] = {
        "disambiguated_chapter_goal_count": disambiguated_goal_count,
    }
    compact["estimated_total_hours"] = max(
        round(
            sum(
                _safe_int(chapter.get("estimated_minutes"), 0)
                for _module_position, _chapter_position, chapter, _tags in selected
            )
            / 60,
            1,
        ),
        0.1,
    )
    return compact


def _apply_knowledge_references_to_content(content: dict[str, Any]) -> None:
    references = _knowledge_references(content)
    if references:
        source_text = "；".join(
            f"{reference.get('title') or '知识片段'}（{reference.get('source_path') or 'Markdown'}）"
            for reference in references[:3]
        )
        content["summary"] = (
            f"{str(content.get('summary') or '').rstrip()} 知识依据：{source_text}。"
        ).strip()
        content["generation_events"] = _dedupe(
            _string_list(content.get("generation_events")) + ["knowledge_grounded"]
        )
    content["used_chunk_ids"] = _knowledge_chunk_ids(content)
    content["knowledge_reference_count"] = len(references)


def _slide_used_chunk_ids(content: dict[str, Any], *, fallback_order: int) -> list[str]:
    # 优先使用 content["order"]（来自 chapter_ref，由 _finalize_phase4_chapter_content
    # 写入，是该章节的稳定顺序）。fallback_order 应当仅在 content.order 缺失时
    # 作为兜底——之前传入的 len(slides)+1 是全局 slide 编号，
    # 会让同一章节的 slide 全被错标成相同的 chapter-order，
    # 进而让前端的 displaySlideGroups 把"本属于不同章节的 slide"折叠到同一组。
    order = _safe_int(content.get("order"), 0)
    if order <= 0:
        order = fallback_order
    return _dedupe([f"chapter-order:{order}", *_knowledge_chunk_ids(content)])


def _run_planning(
    db: Session,
    task: GenerationTask,
    goal: LearningGoal,
    context: dict[str, Any],
    *,
    evidence_trace: GenerationEvidenceTrace | None = None,
    diagnostic_session: PlanningDiagnosticSession | None = None,
    planning_audit_observation: _PlanningStageAuditObservation | None = None,
) -> dict[str, Any] | _GroundedStageResult:
    is_phase4_rag = _is_formal_rag_task(task=task, goal=goal)
    is_competition_demo = _is_competition_demo_task(task=task, goal=goal)
    if not is_phase4_rag and not is_competition_demo:
        reused = _reused_preview_stage_output(db, task=task, agent_key="planning")
        if reused:
            return reused
    profile = _get_profile(db, user_id=task.user_id)
    payload = {
        "raw_learning_goal": goal.raw_input,
        "goal_recognition_result": context.get("target_recognition")
        or _goal_recognition_result(goal),
        "profile_diagnosis_result": context.get("diagnosis") or {},
        "knowledge_retrieval_result": context.get("retrieval") or {},
        "learning_preferences": _normalize_preference_value(
            profile.learning_preference if profile is not None else None
        ),
        "estimated_learning_time": _estimated_learning_time(task),
    }
    if is_phase4_rag or is_competition_demo:
        if is_competition_demo and profile is None:
            raise ValueError("competition_planning_profile_missing")
        if is_competition_demo:
            learner_segment = _competition_demo_learner_segment(task)
        else:
            learner_segment = resolve_rag_learner_segment(
                profile,
                diagnosis=(
                    context.get("diagnosis")
                    if isinstance(context.get("diagnosis"), Mapping)
                    else None
                ),
            )
        payload["learner_segment"] = learner_segment
    if is_competition_demo:
        plan = CoursePlanningAgent().plan(payload, competition_compact=True)
        if plan.get("source") != "llm" or plan.get("fallback_used") is True:
            raise ValueError("competition_planning_provider_fallback")
        return _compact_competition_planning_output(
            plan,
            learner_segment=learner_segment,
        )
    if not is_phase4_rag:
        frozen = _frozen_outline_planning_output(task=task)
        if frozen is not None:
            # Phase 1.1 plan-first: the user confirmed this outline; replay it
            # instead of re-planning so anchors cannot drift mid-task.
            return frozen
        return CoursePlanningAgent().plan(payload)
    if evidence_trace is None:
        raise ValueError("generation_evidence_trace_missing")
    if planning_audit_observation is None:
        raise ValueError("planning_stage_audit_scope_missing")
    planning_audit_observation.assert_task(task.id)

    retrieval = context.get("retrieval") if isinstance(context.get("retrieval"), Mapping) else {}
    agent = CoursePlanningAgent()
    structure_definition = _generation_unit_definition(
        "phase4.planning.structure.v1"
    )
    structure_points = _dedupe(
        [
            *_string_list(retrieval.get("supported_required_points")),
            *_string_list(retrieval.get("missing_required_points")),
        ]
    )[:8]

    def structure_rule(
        reader: RuleGroundingReader,
        point_ids: tuple[str, ...],
    ) -> dict[str, Any]:
        result = plan_course_by_rules(payload)
        evidence_texts = _read_all_unit_grounding(reader, point_ids)
        if evidence_texts:
            result["course_summary"] = (
                f"{result['course_summary']} {evidence_texts[0][:160]}"
            )
        return result

    structure_result = _execute_grounded_generation_unit(
        task=task,
        trace=evidence_trace,
        retrieval=retrieval,
        definition=structure_definition,
        required_point_texts=structure_points,
        base_payload=payload,
        provider_call=(
            (
                lambda request_payload: agent.plan(
                    request_payload,
                    diagnostic_context=diagnostic_session.bind(
                        task_id=task.id,
                        generation_unit_id=structure_definition.generation_unit_id,
                    ),
                )
            )
            if diagnostic_session is not None
            else agent.plan
        ),
        rule_call=structure_rule,
        artifact_selector=_planning_structure_artifact,
        on_rule_fallback=planning_audit_observation.record_rule_fallback,
    )
    evidence_trace = structure_result.evidence_trace
    final_plan = dict(structure_result.response)
    fallback_used = final_plan.get("fallback_used") is True
    if diagnostic_session is not None:
        structure_source = str(structure_result.response.get("source") or "")
        if structure_source == "llm" and not fallback_used:
            diagnostic_outcome = "provider_accepted"
        elif structure_source in {"fallback", "rule_fallback"} and fallback_used:
            diagnostic_outcome = "rule_fallback"
        else:
            raise PlanningDiagnosticError("planning_diagnostic_observation_failed")
        diagnostic_session.stop_after_planning_structure(
            task_id=task.id,
            generation_unit_id=structure_definition.generation_unit_id,
            outcome=diagnostic_outcome,
        )

    for ordinal in range(1, 9):
        definition = _generation_unit_definition(
            f"phase4.planning.node.{ordinal:02d}.v1"
        )
        structure_node = _planning_chapter_by_ordinal(final_plan, ordinal)
        module_index = (ordinal - 1) // 2 + 1
        chapter_index = (ordinal - 1) % 2 + 1
        node_points = _dedupe(
            _string_list(structure_node.get("key_points"))
        )[:8]

        def node_rule(
            reader: RuleGroundingReader,
            point_ids: tuple[str, ...],
            *,
            selected_ordinal: int = ordinal,
            selected_chapter_id: str = str(structure_node.get("chapter_id") or ""),
            selected_segment: str = str(structure_node.get("learner_segment") or ""),
        ) -> dict[str, Any]:
            result = plan_course_by_rules(payload)
            node = _planning_chapter_by_ordinal(result, selected_ordinal)
            node["chapter_id"] = selected_chapter_id
            node["chapter_index"] = (selected_ordinal - 1) % 2 + 1
            node["learner_segment"] = selected_segment
            evidence_texts = _read_all_unit_grounding(reader, point_ids)
            if evidence_texts:
                node["key_points"] = _dedupe(
                    [*node.get("key_points", ()), evidence_texts[0][:160]]
                )[:8]
            return {
                "chapter": node,
                "source": "fallback",
                "fallback_used": True,
            }

        def node_provider_call(
            request_payload: dict[str, Any],
            *,
            selected_seed: dict[str, Any] = dict(structure_node),
            selected_module_index: int = module_index,
            selected_chapter_index: int = chapter_index,
            selected_definition: GenerationUnitDefinition = definition,
        ) -> dict[str, Any]:
            return agent.plan_node(
                request_payload,
                module_index=selected_module_index,
                chapter_index=selected_chapter_index,
                expected_node=selected_seed,
                diagnostic_context=(
                    diagnostic_session.bind(
                        task_id=task.id,
                        generation_unit_id=selected_definition.generation_unit_id,
                    )
                    if diagnostic_session is not None
                    else None
                ),
            )

        node_result = _execute_grounded_generation_unit(
            task=task,
            trace=evidence_trace,
            retrieval=retrieval,
            definition=definition,
            required_point_texts=node_points,
            base_payload=payload,
            provider_call=node_provider_call,
            rule_call=node_rule,
            artifact_selector=_planning_node_artifact,
            on_rule_fallback=planning_audit_observation.record_rule_fallback,
        )
        evidence_trace = node_result.evidence_trace
        _replace_planning_chapter_by_ordinal(
            final_plan,
            ordinal,
            dict(node_result.artifact_output),
        )
        fallback_used = fallback_used or node_result.response.get("fallback_used") is True

    final_plan["fallback_used"] = fallback_used
    final_plan["source"] = "fallback" if fallback_used else "llm"
    validated = RagCoursePlanningResponse.model_validate(final_plan).model_dump(
        mode="json"
    )
    return _GroundedStageResult(
        output=validated,
        evidence_trace=evidence_trace,
    )


def _planning_structure_artifact(response: dict[str, Any]) -> dict[str, Any]:
    modules = response.get("modules")
    if not isinstance(modules, list) or len(modules) != 4:
        raise ValueError("planning_structure_invalid")
    return {
        key: value
        for key, value in response.items()
        if key not in {"modules", "source", "fallback_used"}
    } | {
        "modules": [
            {
                **{
                    key: value
                    for key, value in module.items()
                    if key != "chapters"
                },
                "chapters": [
                    {
                        "chapter_index": chapter_ordinal,
                        "chapter_id": chapter.get("chapter_id"),
                    }
                    for chapter_ordinal, chapter in enumerate(
                        module.get("chapters") or (),
                        start=1,
                    )
                    if isinstance(chapter, dict)
                ],
            }
            for module in modules
            if isinstance(module, dict)
        ]
    }


def _planning_chapter_by_ordinal(
    response: dict[str, Any],
    ordinal: int,
) -> dict[str, Any]:
    modules = response.get("modules")
    if not isinstance(modules, list) or not 1 <= ordinal <= 8:
        raise ValueError("planning_node_selector_invalid")
    module_index = (ordinal - 1) // 2
    chapter_index = (ordinal - 1) % 2
    module = modules[module_index]
    if not isinstance(module, dict) or not isinstance(module.get("chapters"), list):
        raise ValueError("planning_node_selector_invalid")
    chapter = module["chapters"][chapter_index]
    if not isinstance(chapter, dict):
        raise ValueError("planning_node_selector_invalid")
    return chapter


def _planning_node_artifact(response: dict[str, Any]) -> dict[str, Any]:
    chapter = response.get("chapter")
    return RagCoursePlanningChapter.model_validate(chapter).model_dump(mode="json")


def _replace_planning_chapter_by_ordinal(
    response: dict[str, Any],
    ordinal: int,
    chapter: dict[str, Any],
) -> None:
    modules = response.get("modules")
    if not isinstance(modules, list):
        raise ValueError("planning_node_selector_invalid")
    module_index = (ordinal - 1) // 2
    chapter_index = (ordinal - 1) % 2
    module = modules[module_index]
    if not isinstance(module, dict) or not isinstance(module.get("chapters"), list):
        raise ValueError("planning_node_selector_invalid")
    current = module["chapters"][chapter_index]
    if not isinstance(current, dict) or str(current.get("chapter_id") or "") != str(
        chapter.get("chapter_id") or ""
    ):
        raise ValueError("planning_node_stable_id_mismatch")
    module["chapters"][chapter_index] = chapter


def _run_course_generation(
    db: Session,
    task: GenerationTask,
    goal: LearningGoal,
    context: dict[str, Any],
    *,
    evidence_trace: GenerationEvidenceTrace | None = None,
) -> dict[str, Any] | _GroundedStageResult:
    knowledge_authority = _generation_knowledge_authority(
        db,
        task=task,
        context=context,
    )
    is_phase4_rag = _is_formal_rag_task(task=task, goal=goal)
    is_competition_demo = _is_competition_demo_task(task=task, goal=goal)
    before_competition_content_dispatch: Callable[[], None] | None = None
    if is_competition_demo:
        try:
            planning, retrieval = bind_competition_planning_evidence(
                db,
                task=task,
                planning=(
                    context.get("planning")
                    if isinstance(context.get("planning"), Mapping)
                    else {}
                ),
                retrieval=(
                    context.get("retrieval")
                    if isinstance(context.get("retrieval"), Mapping)
                    else {}
                ),
                authority=knowledge_authority,
            )
        except CompetitionPlanningEvidenceError as exc:
            raise ValueError(str(exc)) from None
        context["planning"] = planning
        context["retrieval"] = retrieval

        def before_competition_content_dispatch() -> None:
            try:
                verify_competition_planning_evidence(
                    db,
                    task=task,
                    planning=planning,
                    retrieval=retrieval,
                    authority=knowledge_authority,
                )
            except CompetitionPlanningEvidenceError as exc:
                raise ValueError(str(exc)) from None

    trace_holder: list[GenerationEvidenceTrace] = []
    chapter_generator = None
    if is_phase4_rag:
        if evidence_trace is None:
            raise ValueError("generation_evidence_trace_missing")
        trace_holder.append(evidence_trace)

        def chapter_generator(
            *,
            course: Course,
            chapter_refs: list[dict[str, Any]],
            diagnosis: dict[str, Any],
            generation_mode: str,
        ) -> list[dict[str, Any]]:
            contents, updated_trace = _generate_grounded_chapter_contents(
                task=task,
                course=course,
                chapter_refs=chapter_refs,
                diagnosis=diagnosis,
                generation_mode=generation_mode,
                retrieval=(
                    context.get("retrieval")
                    if isinstance(context.get("retrieval"), Mapping)
                    else {}
                ),
                evidence_trace=trace_holder[0],
            )
            trace_holder[0] = updated_trace
            return contents

    # Phase 1.2: persist per-page events collected by the page-level driver.
    # Phase 2: the audit ledger is drained alongside; it lands only in this
    # internal stage output (AgentLog), never on public events or content.
    from app.agents.course_content_page_gen import drain_page_audits
    from app.agents.course_content_page_gen import drain_page_events

    course, chapter_contents, blueprint = _prepare_course_generation(
        task=task,
        goal=goal,
        context=context,
        chapter_generator=chapter_generator,
        knowledge_authority=knowledge_authority,
        before_competition_content_dispatch=before_competition_content_dispatch,
        db=db,
        early_publish=not is_phase4_rag and not is_competition_demo,
    )
    page_events = drain_page_events()
    for event in page_events:
        append_generation_event(
            db,
            task_id=task.id,
            event_type="page_ready",
            stage_code="course_generation",
            metadata=event,
        )
    if page_events:
        db.flush()
    page_audit_ledger = drain_page_audits()
    metadata = metadata_from_task(task)
    stats = _course_generation_stats(chapter_contents)
    slides_count = (
        0
        if is_phase4_rag
        else len(
            _build_course_slides(
                course=course,
                planning=context.get("planning") or {},
                summary=course.summary or "",
                chapter_contents=chapter_contents,
                is_preview=metadata["course_variant"] == PREVIEW_VARIANT,
            )
        )
    )
    output = {
        "title": course.title,
        "slides_count": slides_count,
        "generation_mode": _first_generation_mode(chapter_contents),
        "course_variant": metadata["course_variant"],
        "is_preview": metadata["is_preview"],
        "source_preview_course_id": metadata["source_preview_course_id"],
        "content_generation_stats": stats,
        "chapter_contents": chapter_contents,
        "course_blueprint": blueprint,
    }
    # Phase 2.3: append-only audit ledger (internal stage output only; D5 —
    # instructions appear solely as truncated excerpts plus sha256 references).
    if page_audit_ledger:
        output["page_audit_ledger"] = page_audit_ledger
    if is_competition_demo:
        output["competition_evidence_coverage"] = dict(
            planning.get("competition_evidence_coverage") or {}
        )
    # Formal Phase4 evidence is finalized only from the sealed task trace.
    if not is_phase4_rag:
        output["evidence_bundle"] = _course_evidence_bundle(
            retrieval=context.get("retrieval") or {},
            chapter_contents=chapter_contents,
            authority=knowledge_authority,
        )
    if stats["full_chapters"] > 0 and stats["llm_generated_content"] == 0:
        output["fallback_used"] = True
        output["fallback_reason"] = "all_full_chapter_content_failed"
    if is_phase4_rag:
        return _GroundedStageResult(
            output=output,
            evidence_trace=trace_holder[0],
        )
    return output


def _course_evidence_bundle(
    *,
    retrieval: dict[str, Any],
    chapter_contents: list[dict[str, Any]],
    authority: KnowledgeAuthority | None = None,
) -> dict[str, Any]:
    validator = EvidenceValidator(knowledge_base=authority)
    used_ids = _dedupe(
        [
            chunk_id
            for content in chapter_contents
            for chunk_id in _string_list(content.get("used_chunk_ids"))
        ]
    )
    retrieved_chunks = [
        chunk
        for chunk in retrieval.get("retrieved_chunks") or []
        if isinstance(chunk, dict)
    ]
    chunks_by_id = {
        str(chunk.get("chunk_id") or ""): chunk
        for chunk in retrieved_chunks
        if chunk.get("chunk_id")
    }
    used_chunks = [chunks_by_id[chunk_id] for chunk_id in used_ids if chunk_id in chunks_by_id]
    bundle = validator.build_bundle(retrieval=retrieval, used_chunks=used_chunks)

    for content in chapter_contents:
        references = _knowledge_references(content)
        for reference in references:
            verified = validator.verify_citation(reference, evidence_bundle=bundle)
            reference["verification_status"] = verified.verification_status
            reference["verification_reasons"] = list(verified.verification_reasons)
        if references:
            content["knowledge_references"] = references
    return bundle.model_dump(mode="json")


def _run_practice_test(
    db: Session,
    task: GenerationTask,
    goal: LearningGoal,
    context: dict[str, Any],
    *,
    evidence_trace: GenerationEvidenceTrace | None = None,
) -> dict[str, Any] | _GroundedStageResult:
    course = _course_from_generation_context(task=task, goal=goal, context=context)
    if _is_competition_demo_task(task=task, goal=goal):
        planning_context = (
            context.get("planning")
            if isinstance(context.get("planning"), Mapping)
            else {}
        )
        planning_receipt = planning_context.get("competition_evidence_coverage")
        allowed_knowledge_tags = (
            _string_list(planning_receipt.get("required_tags"))
            if isinstance(planning_receipt, Mapping)
            else []
        )
        if not allowed_knowledge_tags:
            raise ValueError("competition_assessment_canonical_tag_coverage_missing")
        course_generation = (
            context.get("course_generation")
            if isinstance(context.get("course_generation"), Mapping)
            else {}
        )
        chapter_contents = [
            dict(item)
            for item in (course_generation.get("chapter_contents") or ())
            if isinstance(item, Mapping)
        ]
        if not chapter_contents:
            raise ValueError("competition_assessment_chapter_contents_missing")
        output = _generate_phase4_rag_assessment_resource(
            course=course,
            chapter_contents=chapter_contents,
            diagnosis=(
                context.get("diagnosis")
                if isinstance(context.get("diagnosis"), Mapping)
                else {}
            ),
            disable_thinking=True,
            competition_mode=True,
            allowed_knowledge_tags=allowed_knowledge_tags,
        )
        assessment = output.get("assessment")
        if not isinstance(assessment, dict):
            raise ValueError("competition_assessment_output_missing")
        if assessment.get("fallback_used") is True or output.get("fallback_used") is True:
            raise ValueError("competition_assessment_provider_fallback")
        _attach_competition_canonical_references_to_assessment(
            assessment=assessment,
            planning=planning_context,
            retrieval=(
                context.get("retrieval")
                if isinstance(context.get("retrieval"), Mapping)
                else {}
            ),
        )
        return output
    if _is_formal_rag_task(task=task, goal=goal):
        if evidence_trace is None:
            raise ValueError("generation_evidence_trace_missing")
        course_generation = (
            context.get("course_generation")
            if isinstance(context.get("course_generation"), Mapping)
            else {}
        )
        chapter_contents = [
            item
            for item in (course_generation.get("chapter_contents") or ())
            if isinstance(item, dict)
        ]
        output, evidence_trace = _generate_grounded_phase4_rag_assessment_resource(
            task=task,
            course=course,
            chapter_contents=chapter_contents,
            diagnosis=(
                context.get("diagnosis")
                if isinstance(context.get("diagnosis"), dict)
                else {}
            ),
            retrieval=(
                context.get("retrieval")
                if isinstance(context.get("retrieval"), Mapping)
                else {}
            ),
            evidence_trace=evidence_trace,
        )
        return _GroundedStageResult(
            output=output,
            evidence_trace=evidence_trace,
        )
    return _generate_assessment_resources(
        db,
        task=task,
        goal=goal,
        context=context,
        replace_existing=False,
        create_learning_path_record=True,
        create_user_course_record=True,
        course=course,
        persist_artifacts=False,
    )


def _run_review(
    db: Session,
    task: GenerationTask,
    goal: LearningGoal,
    context: dict[str, Any],
    *,
    evidence_trace: GenerationEvidenceTrace | None = None,
) -> dict[str, Any] | _GroundedStageResult:
    course = _course_from_generation_context(task=task, goal=goal, context=context)
    if _is_competition_demo_task(task=task, goal=goal):
        return _run_competition_demo_review(
            task=task,
            goal=goal,
            course=course,
            context=context,
        )
    if _course_variant(task) == PREVIEW_VARIANT:
        return _run_preview_review(
            db,
            task=task,
            goal=goal,
            course=course,
            context=context,
            persist_report=False,
        )

    formal_rag = _is_formal_rag_task(task=task, goal=goal)
    if formal_rag and evidence_trace is None:
        raise ValueError("generation_evidence_trace_missing")
    with _provider_dispatch_context(
        ProviderDispatchScope(
            classification="non_evidence",
            agent_key="review",
            logical_call_id=f"task:{task.id}:review:initial",
        )
    ):
        initial_audit = _audit_course_quality(goal=goal, context=context)
    initial_review_status = _review_status_from_audit(initial_audit)
    correction_result = _run_quality_correction_if_needed(
        db,
        task=task,
        goal=goal,
        context=context,
        initial_audit=initial_audit,
        initial_review_status=initial_review_status,
        course=course,
        persist_artifacts=False,
        evidence_trace=evidence_trace if formal_rag else None,
    )
    if formal_rag:
        if not isinstance(correction_result, tuple):
            raise ValueError("grounded_quality_correction_result_invalid")
        quality_correction, evidence_trace = correction_result
    else:
        if not isinstance(correction_result, dict):
            raise ValueError("quality_correction_result_invalid")
        quality_correction = correction_result
    audit = (
        quality_correction.get("audit")
        if isinstance(quality_correction.get("audit"), dict)
        else initial_audit
    )
    review_status = _review_status_from_audit(audit)
    risk_level = str(audit.get("risk_level") or "low")
    coverage_value = (
        audit.get("knowledge_source_coverage")
        if audit.get("knowledge_source_coverage") is not None
        else audit.get("topic_alignment")
    )
    topic_alignment = _clamp_ratio(coverage_value, default=0.86)
    difficulty_match = _clamp_ratio(audit.get("difficulty_match"), default=0.86)
    quality_gate = _quality_gate(review_status=review_status, risk_level=risk_level)
    course.review_status = review_status

    output = {
        "review_report_id": None,
        "review_status": review_status,
        "risk_level": risk_level,
        "hallucination_risk": 1 - topic_alignment,
        "knowledge_coverage": topic_alignment,
        "difficulty_match": difficulty_match,
        "review_summary": _audit_summary(audit),
        "audit": audit,
        "quality_status": quality_gate["quality_status"],
        "quality_risk_level": quality_gate["quality_risk_level"],
        "quality_message": quality_gate["quality_message"],
        "can_start_learning": quality_gate["can_start_learning"],
        "quality_correction": quality_correction,
    }
    # Gap 3 (personal path only): a residual high-risk course stiffness must not
    # hard-fail the whole task when there IS delivered (audit-passed) content.
    # If no delivered content exists it remains a true blocked/insufficient
    # state (blocks_learning=True). The formal path is untouched below.
    if not formal_rag and quality_gate["can_start_learning"] is not True:
        if _delivered_content_exists(context):
            output["can_start_learning"] = True
            output["quality_status"] = "warning"
            output["knowledge_gap"] = _knowledge_gap_summary_from_context(
                context,
                blocks_learning=False,
            )
        else:
            output["knowledge_gap"] = _knowledge_gap_summary_from_context(
                context,
                blocks_learning=True,
            )
    if formal_rag:
        if evidence_trace is None:
            raise ValueError("generation_evidence_trace_missing")
        return _GroundedStageResult(
            output=output,
            evidence_trace=evidence_trace,
        )
    return output


def _run_competition_demo_review(
    *,
    task: GenerationTask,
    goal: LearningGoal,
    course: Course,
    context: dict[str, Any],
) -> dict[str, Any]:
    """Run one live quality audit for the local competition route.

    Preview reviews are deterministic direction checks and therefore cannot
    prove the real-Provider receipt required by the competition materializer.
    This audit is intentionally single-pass: a warning, rejection, schema
    problem, or Provider error must terminate the live demo instead of
    automatically correcting or silently falling back.
    """

    with _provider_dispatch_context(
        ProviderDispatchScope(
            classification="non_evidence",
            agent_key="review",
            logical_call_id=f"task:{task.id}:competition-review:01",
        )
    ):
        audit = _audit_course_quality(
            goal=goal,
            context=context,
            disable_thinking=True,
            competition_mode=True,
        )
    if audit.get("source") != "llm" or audit.get("fallback_used") is True:
        raise ValueError("competition_review_provider_fallback")
    review_status = _review_status_from_audit(audit)
    risk_level = str(audit.get("risk_level") or "low")
    quality_gate = _quality_gate(
        review_status=review_status,
        risk_level=risk_level,
    )
    if (
        quality_gate["can_start_learning"] is not True
        or quality_gate["quality_status"] not in {"passed", "approved"}
    ):
        raise ValueError("competition_review_not_approved")
    course.review_status = review_status
    coverage_value = (
        audit.get("knowledge_source_coverage")
        if audit.get("knowledge_source_coverage") is not None
        else audit.get("topic_alignment")
    )
    topic_alignment = _clamp_ratio(coverage_value, default=0.0)
    difficulty_match = _clamp_ratio(audit.get("difficulty_match"), default=0.0)
    return {
        "review_report_id": None,
        "review_status": review_status,
        "risk_level": risk_level,
        "hallucination_risk": 1 - topic_alignment,
        "knowledge_coverage": topic_alignment,
        "difficulty_match": difficulty_match,
        "review_summary": _audit_summary(audit),
        "audit": audit,
        "quality_status": quality_gate["quality_status"],
        "quality_risk_level": quality_gate["quality_risk_level"],
        "quality_message": quality_gate["quality_message"],
        "can_start_learning": True,
        "quality_correction": {
            "triggered": False,
            "status": "not_attempted",
            "reason": "competition_local_no_automatic_retry",
        },
    }


def _run_preview_review(
    db: Session,
    *,
    task: GenerationTask,
    goal: LearningGoal,
    course: Course,
    context: dict[str, Any],
    persist_report: bool = True,
) -> dict[str, Any]:
    audit = _audit_course_preview(goal=goal, context=context)
    review_status = str(audit["preview_status"])
    risk_level = str(audit["preview_risk_level"])
    hallucination_risk = 0.12 if risk_level == "low" else 0.28 if risk_level == "medium" else 0.62
    knowledge_coverage = float(
        audit.get("knowledge_source_coverage")
        if audit.get("knowledge_source_coverage") is not None
        else audit.get("planning_coverage_score") or 0.72
    )
    difficulty_match = 0.78 if risk_level != "high" else 0.45
    report: ReviewReport | None = None
    if persist_report:
        report = ReviewReport(
            course_id=course.id,
            task_id=task.id,
            review_status=review_status,
            risk_level=risk_level,
            hallucination_risk=_to_ratio_decimal(hallucination_risk),
            knowledge_coverage=_to_ratio_decimal(knowledge_coverage),
            difficulty_match=_to_ratio_decimal(difficulty_match),
            summary=str(audit["preview_message"]),
        )
        db.add(report)
        db.flush()
    course.review_status = review_status

    quality_gate = _preview_quality_gate(audit)
    return {
        "review_report_id": report.id if report is not None else None,
        "review_status": review_status,
        "preview_status": review_status,
        "risk_level": risk_level,
        "preview_risk_level": risk_level,
        "hallucination_risk": hallucination_risk,
        "knowledge_coverage": knowledge_coverage,
        "difficulty_match": difficulty_match,
        "review_summary": str(audit["preview_message"]),
        "audit": audit,
        "preview_message": audit["preview_message"],
        "full_generation_recommendation": audit["full_generation_recommendation"],
        "can_generate_full": audit["can_generate_full"],
        "quality_status": quality_gate["quality_status"],
        "quality_risk_level": quality_gate["quality_risk_level"],
        "quality_message": quality_gate["quality_message"],
        "can_start_learning": quality_gate["can_start_learning"],
        "quality_correction": {
            "triggered": False,
            "status": "skipped",
            "summary": "当前为课程预览版，不执行正式课程质量修正；完整正文将在生成正式课程时补齐。",
        },
    }


def _run_decision(
    db: Session,
    task: GenerationTask,
    goal: LearningGoal,
    context: dict[str, Any],
) -> dict[str, Any]:
    review = context.get("review") if isinstance(context.get("review"), dict) else {}
    audit = review.get("audit") if isinstance(review.get("audit"), dict) else {}
    quality_correction = (
        review.get("quality_correction")
        if isinstance(review.get("quality_correction"), dict)
        else {}
    )
    formal_generation = _is_formal_rag_task(task=task, goal=goal)
    return DecisionAgent(use_llm=_llm_configured()).decide(
        {
            "raw_learning_goal": goal.raw_input,
            "goal_recognition_result": context.get("target_recognition") or _goal_recognition_result(goal),
            "profile_diagnosis_result": context.get("diagnosis") or {},
            "knowledge_retrieval_result": context.get("retrieval") or {},
            "course_planning_result": context.get("planning") or {},
            "course_generation_result": context.get("course_generation") or {},
            "assessment_result": context.get("practice_test") or {},
            "audit_result": audit,
            "review_status": review.get("review_status") or "",
            "risk_level": review.get("risk_level") or audit.get("risk_level") or "",
            "quality_status": review.get("quality_status") or "",
            "quality_message": review.get("quality_message") or "",
            "can_start_learning": review.get("can_start_learning"),
            "quality_correction": quality_correction,
            "formal_generation": formal_generation,
            # 11A: 决策产物继承生成任务的数据作用域。
            "data_scope": "formal" if formal_generation else "demo",
        }
    )


def _persist_generation_artifacts(
    db: Session,
    *,
    task: GenerationTask,
    goal: LearningGoal,
    context: dict[str, Any],
    generation_source: Mapping[str, Any] | None = None,
    evidence_trace: GenerationEvidenceTrace | None = None,
    strict_formal_execution: bool = False,
) -> Course:
    _record_context_finalizer_step(context, "phase4_course_shell_create")

    # Early-publish support: if content was already published after
    # course_generation, reload the existing course instead of creating
    # a new record.  The early Course + UserCourse + LearningPath rows
    # are updated with assessment/review/decision data from remaining stages.
    existing_course: Course | None = None
    if task.result_course_id is not None:
        existing_course = db.get(Course, task.result_course_id)
    if existing_course is not None:
        course = existing_course
        _record_context_finalizer_step(context, "phase4_course_shell_reuse")
    else:
        course = _course_from_generation_context(
            db=db,
            task=task,
            goal=goal,
            context=context,
        )
        db.add(course)
        db.flush()
    if _competition_demo_materialization_requested(task):
        # The marker is issued only by the competition runner.  The service
        # repeats the exact provenance, scope, stage-source, retrieval,
        # citation, review, and multi-agent-decision checks before writing.
        # Keep this ahead of the historical preview branch so the old rows and
        # its ReviewReport cannot coexist with the typed Block/Scene projection.
        from app.services.competition_materialization_service import (
            materialize_competition_demo_artifacts,
        )

        materialization = materialize_competition_demo_artifacts(
            db,
            task=task,
            goal=goal,
            course=course,
            context=context,
        )
        _create_user_course(db, course=course, task=task)
        _record_competition_materialization_outputs(
            db,
            task=task,
            course=course,
            context=context,
            materialization=materialization,
        )
        return course
    if _is_formal_rag_task(task=task, goal=goal):
        return _persist_phase4_rag_artifacts(
            db,
            task=task,
            goal=goal,
            course=course,
            context=context,
            generation_source=(
                generation_source
                if generation_source is not None
                else generation_source_for_task(db, task, output_complete=True)
            ),
            evidence_trace=evidence_trace,
            strict_formal_execution=strict_formal_execution,
        )

    course_generation = context.get("course_generation")
    if not isinstance(course_generation, dict):
        course_generation = {}
        context["course_generation"] = course_generation
    chapter_contents = [
        item
        for item in course_generation.get("chapter_contents") or []
        if isinstance(item, dict)
    ]
    metadata = metadata_from_task(task)
    # Phase 1.4 idempotency (decision C): Early Publish already materialized
    # slides for this course; replacing them keeps the final transaction from
    # hitting UNIQUE(course_id, slide_no).
    stale_slides = db.scalars(
        select(CourseSlide).where(CourseSlide.course_id == course.id)
    ).all()
    for stale in stale_slides:
        db.delete(stale)
    if stale_slides:
        db.flush()
    slides = _build_course_slides(
        course=course,
        planning=context.get("planning") or {},
        summary=course.summary or "",
        chapter_contents=chapter_contents,
        is_preview=metadata["course_variant"] == PREVIEW_VARIANT,
    )
    db.add_all(slides)
    db.flush()

    practice_test = context.get("practice_test")
    if not isinstance(practice_test, dict):
        practice_test = {}
        context["practice_test"] = practice_test
    assessment = (
        practice_test.get("assessment")
        if isinstance(practice_test.get("assessment"), dict)
        else {}
    )
    practice = _create_practice_guide(
        db,
        course=course,
        goal=goal,
        assessment=assessment,
    )
    test_items = _create_test_items(
        db,
        course=course,
        goal=goal,
        assessment=assessment,
    )
    path = _create_learning_path(
        db,
        course=course,
        task=task,
        goal=goal,
        context=context,
    )
    _create_user_course(db, course=course, task=task)

    review = context.get("review")
    if not isinstance(review, dict):
        review = {}
        context["review"] = review
    review_status = str(review.get("review_status") or "passed")
    risk_level = str(review.get("risk_level") or "low")
    course.review_status = review_status
    report = ReviewReport(
        course_id=course.id,
        task_id=task.id,
        review_status=review_status,
        risk_level=risk_level,
        hallucination_risk=_to_ratio_decimal(review.get("hallucination_risk") or 0),
        knowledge_coverage=_to_ratio_decimal(review.get("knowledge_coverage") or 0),
        difficulty_match=_to_ratio_decimal(review.get("difficulty_match") or 0),
        summary=str(
            review.get("review_summary")
            or review.get("quality_message")
            or "generation review completed"
        ),
    )
    db.add(report)
    db.flush()

    _link_preview_to_formal_course_if_needed(
        db,
        task=task,
        formal_course_id=course.id,
    )
    course_generation.update(
        {
            "course_id": course.id,
            "slides_count": len(slides),
        }
    )
    practice_test.update(
        {
            "practice_guide_id": practice.id,
            "test_item_ids": [item.id for item in test_items],
            "learning_path_id": path.id,
        }
    )
    review["review_report_id"] = report.id
    _replace_stage_log_output(db, task_id=task.id, stage_key="course_generation", output=course_generation)
    _replace_stage_log_output(db, task_id=task.id, stage_key="practice_test", output=practice_test)
    _replace_stage_log_output(db, task_id=task.id, stage_key="review", output=review)
    return course


def _competition_demo_materialization_requested(task: GenerationTask) -> bool:
    """Return true only when server-owned competition provenance is present.

    A malformed marker is deliberately still routed to the materializer, which
    fails closed instead of silently falling back to historical preview output.
    """

    options = task.generation_options
    return isinstance(options, Mapping) and "_competition_demo" in options


def _record_competition_materialization_outputs(
    db: Session,
    *,
    task: GenerationTask,
    course: Course,
    context: dict[str, Any],
    materialization: Mapping[str, Any],
) -> None:
    """Store only safe resource identifiers/proofs in existing stage logs."""

    resource_ids = materialization.get("resource_ids")
    if not isinstance(resource_ids, Mapping):
        raise ValueError("competition_materialization_resource_ids_missing")
    course_generation = context.get("course_generation")
    practice_test = context.get("practice_test")
    review = context.get("review")
    if not isinstance(course_generation, dict):
        raise ValueError("competition_materialization_course_generation_missing")
    if not isinstance(practice_test, dict):
        raise ValueError("competition_materialization_practice_test_missing")
    if not isinstance(review, dict):
        raise ValueError("competition_materialization_review_missing")
    slide_ids = resource_ids.get("slide_ids")
    practice_guide_ids = resource_ids.get("practice_guide_ids")
    test_item_ids = resource_ids.get("test_item_ids")
    learning_path_id = resource_ids.get("learning_path_id")
    review_report_id = materialization.get("review_report_id")
    if (
        not isinstance(slide_ids, list)
        or not isinstance(practice_guide_ids, list)
        or not isinstance(test_item_ids, list)
        or not isinstance(learning_path_id, int)
        or not isinstance(review_report_id, int)
    ):
        raise ValueError("competition_materialization_resource_ids_invalid")

    course_generation.update(
        {
            "course_id": course.id,
            "slides_count": len(slide_ids),
            "competition_materialization": dict(materialization),
        }
    )
    practice_test.update(
        {
            "practice_guide_id": practice_guide_ids[0] if practice_guide_ids else None,
            "practice_guide_ids": list(practice_guide_ids),
            "test_item_ids": list(test_item_ids),
            "learning_path_id": learning_path_id,
        }
    )
    review["review_report_id"] = review_report_id
    _replace_stage_log_output(
        db,
        task_id=task.id,
        stage_key="course_generation",
        output=course_generation,
    )
    _replace_stage_log_output(
        db,
        task_id=task.id,
        stage_key="practice_test",
        output=practice_test,
    )
    _replace_stage_log_output(
        db,
        task_id=task.id,
        stage_key="review",
        output=review,
    )


def _persist_phase4_rag_artifacts(
    db: Session,
    *,
    task: GenerationTask,
    goal: LearningGoal,
    course: Course,
    context: dict[str, Any],
    generation_source: Mapping[str, Any],
    evidence_trace: GenerationEvidenceTrace | None,
    strict_formal_execution: bool = False,
) -> Course:
    _record_context_finalizer_step(context, "phase4_artifact_inputs_validate")
    planning = context.get("planning")
    course_generation = context.get("course_generation")
    practice_test = context.get("practice_test")
    if not isinstance(planning, Mapping):
        raise ValueError("phase4_rag_planning_output_missing")
    if not isinstance(course_generation, Mapping):
        raise ValueError("phase4_rag_content_output_missing")
    if not isinstance(practice_test, Mapping):
        raise ValueError("phase4_rag_assessment_output_missing")
    chapter_contents = [
        item
        for item in course_generation.get("chapter_contents") or []
        if isinstance(item, Mapping)
    ]
    assessment = practice_test.get("assessment")
    if not isinstance(assessment, Mapping):
        raise ValueError("phase4_rag_assessment_output_missing")
    if evidence_trace is None:
        raise ValueError("generation_evidence_trace_missing")
    _record_context_finalizer_step(
        context,
        "phase4_artifact_evidence_trace_validate",
    )
    evidence_trace.assert_identity(
        task_id=task.id,
        retrieval_identity_set=evidence_trace.retrieval_identity_set,
    )
    evidence_trace.assert_complete(
        tuple(
            unit.generation_unit_id
            for unit in build_formal_generation_unit_manifest()
        )
    )
    evidence_trace.assert_final_artifact_outputs(
        _final_artifact_sha256_by_generation_unit(context)
    )

    _record_context_finalizer_step(context, "phase4_learner_segment_resolve")
    segment = _resolve_phase4_learner_segment(
        db,
        task=task,
        context=context,
    )
    _record_context_finalizer_step(context, "phase4_resource_sources_resolve")
    handout_sources = {
        _phase4_resource_source(
            payload=item,
            stage_code="content_generation",
            generation_source=generation_source,
        )
        for item in chapter_contents
    }
    if len(handout_sources) != 1:
        raise ValueError("phase4_rag_handout_source_mixed_within_resource")
    resource_sources = {
        "handout": next(iter(handout_sources)),
        "practice": _phase4_resource_source(
            payload=assessment,
            stage_code="assessment",
            generation_source=generation_source,
        ),
        "assessment": _phase4_resource_source(
            payload=assessment,
            stage_code="assessment",
            generation_source=generation_source,
        ),
        "learning_path": _phase4_resource_source(
            payload=planning,
            stage_code="planning",
            generation_source=generation_source,
        ),
    }
    _record_context_finalizer_step(context, "phase4_package_build")
    _record_context_package_build_started(context)
    assessment_reference_observations: list[dict[str, Any]] = []
    try:
        package = build_rag_package_from_agent_outputs(
            learner_segment=segment,
            planning_output=planning,
            chapter_content_outputs=chapter_contents,
            assessment_output=assessment,
            resource_sources=resource_sources,
            generation_source=generation_source,
            assessment_reference_observations=assessment_reference_observations,
        )
    except ValidationError as exc:
        _record_context_package_reference_observations(
            context,
            assessment_reference_observations,
        )
        _record_context_finalizer_validation_error(
            context,
            exc,
            contract_version=PACKAGE_BUILD_VALIDATION_CONTRACT_VERSION,
        )
        raise
    _record_context_package_reference_observations(
        context,
        assessment_reference_observations,
    )
    _record_context_package_build_completed(context)
    _record_context_finalizer_step(context, "phase4_quality_gate_evaluate")
    quality = evaluate_personalized_rag_quality(package)
    _record_context_quality_gate_observability(context, quality)
    if quality.status == "rejected":
        raise ValueError("phase4_rag_quality_rejected")
    _record_context_finalizer_step(context, "phase4_package_persist")
    persist_personalized_rag_package(
        db,
        course=course,
        user_id=task.user_id,
        package=package,
        materialization_mode=(
            "defer_formal" if strict_formal_execution else "legacy"
        ),
    )
    db.flush()
    _record_context_finalizer_step(context, "phase4_package_same_transaction_load")
    persisted_package = load_personalized_rag_package(db, course=course)
    if persisted_package is None:
        raise ValueError("phase4_rag_package_same_transaction_read_failed")
    _record_context_finalizer_step(context, "phase4_package_hash_verify")
    if canonical_sha256(persisted_package) != canonical_sha256(package):
        raise ValueError("phase4_rag_package_hash_mismatch")
    course.review_status = quality.status
    _record_context_finalizer_step(context, "phase4_user_course_link")
    _create_user_course(db, course=course, task=task)

    _record_context_finalizer_step(context, "phase4_review_report_persist")
    report = ReviewReport(
        course_id=course.id,
        task_id=task.id,
        review_status=quality.status,
        risk_level={
            "approved": "low",
            "warning": "medium",
            "rejected": "high",
        }[quality.status],
        hallucination_risk=None,
        knowledge_coverage=None,
        difficulty_match=None,
        summary=quality.message,
    )
    db.add(report)
    db.flush()
    _record_context_finalizer_step(context, "phase4_preview_link")
    _link_preview_to_formal_course_if_needed(
        db,
        task=task,
        formal_course_id=course.id,
    )
    _record_context_finalizer_step(context, "phase4_audit_logs_finalize")
    _finalize_phase4_resource_audit_logs(
        db,
        task=task,
        goal=goal,
        context=context,
        package=package,
        quality_status=quality.status,
        generation_source=generation_source,
    )
    _record_context_finalizer_step(context, "phase4_sidecar_build")
    knowledge_authority = _generation_knowledge_authority(
        db,
        task=task,
        context=context,
    )
    if not knowledge_authority.list_chunks():
        raise ValueError("knowledge_index_needs_reindex")
    sidecar_build = build_evidence_sidecar(
        task_id=task.id,
        course_id=course.id,
        package=persisted_package,
        trace=evidence_trace,
        authority=knowledge_authority,
    )
    _record_context_finalizer_step(context, "phase4_sidecar_persist")
    sidecar_pointer = persist_task_evidence_sidecar(
        db,
        task=task,
        course=course,
        build=sidecar_build,
    )
    _persist_phase5_sidecar_lineage(
        authority=knowledge_authority,
        sidecar_log_id=sidecar_pointer.agent_log_id,
        sidecar=sidecar_build.sidecar,
    )
    # Sidecar persistence only establishes provenance.  Stage 7 records the
    # unreviewed mapping now; it cannot make this offline/failed-gate course a
    # formal mastery source.
    materialize_formal_sidecar_mappings(
        db,
        course_id=course.id,
        sidecar_log_id=sidecar_pointer.agent_log_id,
    )
    _record_context_finalizer_step(context, "phase9_formal_publish_gate_evaluate")
    _apply_formal_course_publish_gate(db, course=course, context=context)
    return course


def _persist_phase5_sidecar_lineage(
    *,
    authority: DatabaseKnowledgeAuthority,
    sidecar_log_id: int,
    sidecar: Any,
) -> None:
    """Bind each persisted sidecar artifact to its exact canonical inputs."""

    receipt_by_hash = {
        receipt.raw_receipt_sha256: receipt
        for receipt in sidecar.receipt_summaries
    }
    for binding in sidecar.artifact_bindings:
        receipt = receipt_by_hash.get(binding.contributing_receipt_sha256)
        if receipt is None:
            raise ValueError("sidecar_lineage_receipt_missing")
        if receipt.invocation_mode == "live":
            execution_mode = "real_provider"
            provider_role = "generation"
        elif receipt.invocation_mode == "test_double":
            execution_mode = "mock"
            provider_role = "generation"
        else:
            execution_mode = "fallback"
            provider_role = "none"
        canonical_refs = binding.canonical_chunk_refs or (
            {
                "knowledge_base_id": authority.knowledge_base_id,
                "knowledge_base_version": "unresolved",
                "artifact_selector": binding.artifact_selector,
                "generation_unit_id": binding.generation_unit_id,
                "reason_code": "knowledge_insufficient",
            },
        )
        authority.record_lineage(
            artifact_type=f"evidence_sidecar_{binding.artifact_kind}",
            artifact_id=f"{sidecar_log_id}:{binding.artifact_selector}",
            artifact_version=binding.artifact_version,
            canonical_refs=canonical_refs,
            execution_mode=execution_mode,
            provider_role=provider_role,
            formal_gate_refs=DEFAULT_FORMAL_GATE_REFS,
        )


def _audit_phase4_rag_final_transaction(
    db: Session,
    connection: Connection,
    *,
    task: GenerationTask,
    course: Course,
    finalizer_observability: dict[str, Any] | None = None,
) -> None:
    _record_finalizer_step(
        finalizer_observability,
        "phase4_precommit_connection_check",
    )
    if db.connection() is not connection:
        raise ValueError("phase4_rag_precommit_connection_mismatch")
    _record_finalizer_step(
        finalizer_observability,
        "phase4_precommit_package_load",
    )
    persisted_package = load_personalized_rag_package(db, course=course)
    if persisted_package is None:
        raise ValueError("phase4_rag_package_precommit_read_failed")
    _record_finalizer_step(
        finalizer_observability,
        "phase4_precommit_sidecar_audit",
    )
    audit_evidence_sidecar_connection(
        connection,
        task_id=task.id,
        course_id=course.id,
        phase4_package=persisted_package,
        sidecar_required=course.review_status != "rejected",
    )


def _replace_stage_log_output(
    db: Session,
    *,
    task_id: int,
    stage_key: str,
    output: dict[str, Any],
) -> None:
    log = db.scalar(
        select(AgentLog)
        .where(AgentLog.task_id == task_id, AgentLog.agent_key == stage_key)
        .order_by(AgentLog.id.desc())
    )
    if log is None:
        return
    previous = log.output_data if isinstance(log.output_data, dict) else {}
    meta = previous.get("_agent_meta") if isinstance(previous.get("_agent_meta"), dict) else {}
    log.output_data = {**output, "_agent_meta": dict(meta)}


def _is_formal_rag_task(*, task: GenerationTask, goal: LearningGoal) -> bool:
    metadata = metadata_from_task(task)
    return metadata["course_variant"] == FORMAL_VARIANT and is_rag_topic(
        goal.raw_input,
        goal.topic,
        goal.domain,
    )


def _approved_formal_course_goals(db: Session, *, course_id: int) -> list[str]:
    """Return only server-owned, approved formal goals for the publish decision."""
    rows = db.execute(
        select(KnowledgePoint.namespace, KnowledgePoint.knowledge_key)
        .join(
            CourseKnowledgePointMapping,
            CourseKnowledgePointMapping.knowledge_point_id == KnowledgePoint.id,
        )
        .where(
            CourseKnowledgePointMapping.course_id == course_id,
            CourseKnowledgePointMapping.data_scope == "formal",
            CourseKnowledgePointMapping.review_status == "approved",
        )
    ).all()
    return sorted(
        {
            f"{namespace}:{knowledge_key}"
            for namespace, knowledge_key in rows
            if str(namespace).strip() and str(knowledge_key).strip()
        }
    )


def _apply_formal_course_publish_gate(
    db: Session,
    *,
    course: Course,
    context: dict[str, Any],
) -> dict[str, Any]:
    """Make the sole formal RAG publication transition from the typed-block gate.

    Quality reports, Provider request counts, sidecar existence, and a legacy
    ``course.status`` value are observability/provenance inputs only.  They may
    never promote a course outside the Stage 9 authoritative course verdict.
    """
    if course.id is None:
        verdict: dict[str, Any] = {
            "course_publishable": False,
            "course_publish_blockers": ["course must be persisted before publication"],
        }
    else:
        from app.services.content_block_persistence_service import (
            evaluate_course_publishability,
        )

        verdict = evaluate_course_publishability(
            db,
            course.id,
            _approved_formal_course_goals(db, course_id=course.id),
        )

    publishable = verdict.get("course_publishable") is True
    blockers = verdict.get("course_publish_blockers")
    blocker_count = len(blockers) if isinstance(blockers, list) else 0
    course.status = "published" if publishable else "draft"
    context["formal_publication"] = {
        "contract_version": "typed.block.publication.v1",
        "status": "published" if publishable else "blocked",
        "course_publishable": publishable,
        "blocker_count": blocker_count,
    }
    return verdict


def _is_phase4_audit_stage(
    *,
    task: GenerationTask,
    goal: LearningGoal,
    stage_key: str,
) -> bool:
    return (
        stage_key in PHASE4_AUDIT_STAGE_KEYS
        and _is_formal_rag_task(task=task, goal=goal)
    )


def _resolve_phase4_learner_segment(
    db: Session,
    *,
    task: GenerationTask,
    context: Mapping[str, Any],
):
    planning = context.get("planning")
    if isinstance(planning, Mapping):
        explicit_segment = planning.get("learner_segment")
        if explicit_segment in {
            "beginner",
            "backend_developer",
            "knowledge_operator",
        }:
            return explicit_segment
        for module in planning.get("modules") or []:
            if not isinstance(module, Mapping):
                continue
            for chapter in module.get("chapters") or []:
                if not isinstance(chapter, Mapping):
                    continue
                explicit_segment = chapter.get("learner_segment")
                if explicit_segment in {
                    "beginner",
                    "backend_developer",
                    "knowledge_operator",
                }:
                    return explicit_segment
    profile = db.scalar(
        select(LearnerProfile).where(LearnerProfile.user_id == task.user_id)
    )
    diagnosis = context.get("diagnosis")
    return resolve_rag_learner_segment(
        profile,
        diagnosis=diagnosis if isinstance(diagnosis, Mapping) else None,
    )


def _phase4_audit_input_summary(
    db: Session,
    *,
    task: GenerationTask,
    goal: LearningGoal,
    context: Mapping[str, Any],
    raw_input: Mapping[str, Any] | None = None,
) -> RagAuditInputSummary:
    planning = context.get("planning")
    chapter_count = 0
    if isinstance(planning, Mapping):
        chapter_count = sum(
            len(module.get("chapters") or [])
            for module in planning.get("modules") or []
            if isinstance(module, Mapping)
        )
    return RagAuditInputSummary(
        learner_segment=_resolve_phase4_learner_segment(
            db,
            task=task,
            context=context,
        ),
        task_id=task.id,
        input_character_count=len(str(goal.raw_input or "")),
        requested_resource_count=min(16, max(1, chapter_count)),
    )


def _phase4_agent_audit_record(
    db: Session,
    *,
    task: GenerationTask,
    goal: LearningGoal,
    context: Mapping[str, Any],
    output: Mapping[str, Any],
    meta: Mapping[str, Any],
    audit_events: list[str],
    schema_status: str = "passed",
    schema_errors: list[str] | None = None,
) -> RagAgentAuditRecord:
    return RagAgentAuditRecord.model_validate(
        {
            "input_summary": _phase4_audit_input_summary(
                db,
                task=task,
                goal=goal,
                context=context,
            ).model_dump(mode="json"),
            "resource_source": _phase4_resource_source_from_meta(
                output=output,
                meta=meta,
            ),
            "schema_validation": RagSchemaValidationSummary(
                status=schema_status,
                errors=schema_errors or [],
            ).model_dump(mode="json"),
            "audit_events": audit_events,
        }
    )


def _phase4_sanitized_agent_meta(meta: Mapping[str, Any]) -> dict[str, Any]:
    sanitized = dict(meta)
    sanitized["input_summary"] = "formal RAG audit input summary"
    sanitized["output_summary"] = "formal RAG audit record"
    if sanitized.get("fallback_reason"):
        sanitized["fallback_reason"] = "formal_rag_stage_fallback"
    if sanitized.get("error_message"):
        sanitized["error_message"] = "formal_rag_stage_failed"
    return sanitized


def _phase4_resource_source_from_meta(
    *,
    output: Mapping[str, Any],
    meta: Mapping[str, Any],
) -> str:
    meta_source = str(meta.get("source") or "").strip().lower()
    if meta_source == "llm":
        return "real_llm"
    if meta_source in {"rule_fallback", "fallback"}:
        return "rule_fallback"
    if meta_source == "mock":
        return "mock"
    raw_source = _first_nested_source(output)
    if raw_source == "llm":
        return "mock"
    if _is_fallback_output(output) or raw_source in {"rules", "fallback"}:
        return "rule_fallback"
    return "mock"


def _phase4_resource_source(
    *,
    payload: Mapping[str, Any],
    stage_code: str,
    generation_source: Mapping[str, Any],
) -> str:
    if (
        generation_source.get("execution_mode") == "test_double"
        or generation_source.get("content_source") == "mock"
    ):
        return "mock"
    if _is_fallback_output(payload):
        return "rule_fallback"
    raw_source = _first_nested_source(payload)
    breakdown = generation_source.get("source_breakdown")
    record = breakdown.get(stage_code) if isinstance(breakdown, Mapping) else None
    record = record if isinstance(record, Mapping) else {}
    stage_source = str(record.get("source") or "").strip().lower()
    execution_mode = str(record.get("execution_mode") or "").strip().lower()
    if raw_source == "mock" or stage_source == "mock" or execution_mode == "test_double":
        return "mock"
    if raw_source == "llm":
        live_evidence = (
            stage_source == "llm"
            and execution_mode == "live"
            and bool(record.get("provider"))
            and bool(record.get("model"))
            and int(record.get("final_attempt_count") or record.get("attempt_count") or 0)
            > 0
            and record.get("output_complete") is True
            and record.get("fallback_used") is not True
        )
        reused_evidence = (
            stage_source == "llm"
            and execution_mode == "reused"
            and record.get("origin_source") == "real_llm"
            and bool(record.get("origin_task_id"))
            and bool(record.get("origin_content_sha256"))
            and record.get("output_complete") is True
        )
        return "real_llm" if live_evidence or reused_evidence else "mock"
    if stage_source == "rule_fallback" or raw_source in {"rules", "fallback"}:
        return "rule_fallback"
    return "mock"


def _finalize_phase4_resource_audit_logs(
    db: Session,
    *,
    task: GenerationTask,
    goal: LearningGoal,
    context: Mapping[str, Any],
    package: Any,
    quality_status: str,
    generation_source: Mapping[str, Any],
) -> None:
    stage_sources = {
        "planning": package.sources.learning_path,
        "course_generation": package.sources.handout,
        "practice_test": package.sources.assessment,
    }
    logs = db.scalars(select(AgentLog).where(AgentLog.task_id == task.id)).all()
    for log in logs:
        previous = log.output_data if isinstance(log.output_data, Mapping) else {}
        meta = previous.get("_agent_meta")
        meta = dict(meta) if isinstance(meta, Mapping) else {}
        previous_source = previous.get("resource_source")
        resource_source = stage_sources.get(log.agent_key, previous_source)
        if resource_source not in {"real_llm", "rule_fallback", "seed", "mock"}:
            resource_source = _phase4_resource_source_from_meta(
                output=previous,
                meta=meta,
            )
        input_summary = _phase4_audit_input_summary(
            db,
            task=task,
            goal=goal,
            context=context,
        )
        log_failed = log.status in {"failed", "cancelled"}
        previous_validation = previous.get("schema_validation")
        previous_validation = (
            previous_validation
            if isinstance(previous_validation, Mapping)
            else {}
        )
        previous_errors = previous_validation.get("errors")
        schema_errors = (
            [
                _safe_generation_error_code_value(error)
                for error in previous_errors
                if str(error).strip()
            ]
            if isinstance(previous_errors, Sequence)
            and not isinstance(previous_errors, str | bytes | bytearray)
            else []
        )
        if log_failed:
            events = [
                str(event)
                for event in previous.get("audit_events") or []
                if event in {"adapted", "validated", "fallback", "rejected"}
            ]
            if "rejected" not in events:
                events.append("rejected")
            if not schema_errors:
                schema_errors = [f"{log.agent_key}_failed"]
        else:
            events = ["adapted", "validated", "quality_checked"]
            if quality_status == "rejected":
                events.append("rejected")
            events.append("persisted")
        audit = RagAgentAuditRecord.model_validate(
            {
                "input_summary": input_summary.model_dump(mode="json"),
                "resource_source": resource_source,
                "schema_validation": {
                    "status": "failed" if log_failed else "passed",
                    "errors": schema_errors if log_failed else [],
                },
                "audit_events": events,
            }
        )
        log.input_data = input_summary.model_dump(mode="json")
        log.output_data = {
            **audit.model_dump(mode="json"),
            "_agent_meta": _phase4_sanitized_agent_meta(meta),
        }


def _create_course_bundle(
    db: Session,
    *,
    task: GenerationTask,
    goal: LearningGoal,
    context: dict[str, Any],
) -> tuple[Course, list[dict[str, Any]]]:
    course, chapter_contents, _ = _prepare_course_generation(
        task=task,
        goal=goal,
        context=context,
        knowledge_authority=database_knowledge_authority(db),
    )
    db.add(course)
    db.flush()
    planning = context.get("planning") or {}
    task_metadata = metadata_from_task(task)
    slides = _build_course_slides(
        course=course,
        planning=planning,
        summary=course.summary or "",
        chapter_contents=chapter_contents,
        is_preview=task_metadata["course_variant"] == PREVIEW_VARIANT,
    )
    db.add_all(slides)
    db.flush()
    return course, chapter_contents


def _prepare_course_generation(
    *,
    task: GenerationTask,
    goal: LearningGoal,
    context: dict[str, Any],
    chapter_generator: Callable[..., list[dict[str, Any]]] | None = None,
    knowledge_authority: KnowledgeAuthority | None = None,
    before_competition_content_dispatch: Callable[[], None] | None = None,
    db: Session | None = None,
    early_publish: bool = False,
) -> tuple[Course, list[dict[str, Any]], dict[str, Any]]:
    topic = _topic(goal)
    planning = context.get("planning") or {}
    diagnosis = context.get("diagnosis") or {}
    title = str(planning.get("course_title") or f"{topic}系统学习课程")
    summary = str(
        planning.get("course_summary")
        or f"围绕{topic}生成的个性化课程，覆盖概念理解、学习路径和实践任务。"
    )
    desired_difficulty = _desired_difficulty(goal=goal, diagnosis=diagnosis, planning=planning)
    task_metadata = metadata_from_task(task)
    is_preview = task_metadata["course_variant"] == PREVIEW_VARIANT
    is_personal = task_metadata["course_variant"] == PERSONAL_VARIANT
    is_phase4_rag = _is_formal_rag_task(task=task, goal=goal)
    is_competition_demo = _is_competition_demo_task(task=task, goal=goal)
    course = Course(
        user_id=task.user_id,
        generation_task_id=task.id,
        title=title,
        domain=goal.domain or "通用学习",
        topic=topic,
        difficulty=desired_difficulty,
        summary=summary,
        target_level=goal.target_depth or "形成可执行学习路径",
        # A formal RAG course remains draft until its persisted formal blocks
        # pass the authoritative Stage 9 course gate in the finalizer.
        status="draft" if (is_preview or is_personal or is_phase4_rag) else "published",
        review_status=None,
    )
    chapter_refs = _chapter_references(planning) or [
        {
            "chapter_id": "chapter-1-1",
            "chapter_index": 1,
            "module_index": 1,
            "module_title": "项目目标与基础认知",
            "chapter_title": f"{topic}核心概念",
            "chapter_goal": f"理解{topic}的核心概念和学习边界",
            "key_points": [topic, "核心概念", "学习边界"],
            "difficulty": course.difficulty or "入门",
            "estimated_minutes": 45,
        }
    ]
    generation_mode = _generation_mode(task, goal=goal, context=context)
    if is_phase4_rag or is_competition_demo:
        chapter_refs = _normalize_chapter_orders(chapter_refs)
        if is_competition_demo:
            chapter_refs = _attach_knowledge_references_to_chapter_refs(
                chapter_refs,
                retrieval=context.get("retrieval") or {},
                authority=knowledge_authority,
                competition_tag_alias_selection=True,
            )
    else:
        chapter_refs = _adapt_chapter_refs_for_generation(
            goal=goal,
            course=course,
            chapter_refs=chapter_refs,
            generation_mode=generation_mode,
            honor_frozen_outline=(
                isinstance(planning, dict)
                and bool(planning.get("planning_replayed_from_frozen_outline"))
            ),
        )
        chapter_refs = _attach_knowledge_references_to_chapter_refs(
            chapter_refs,
            retrieval=context.get("retrieval") or {},
            authority=knowledge_authority,
        )
    if is_competition_demo and before_competition_content_dispatch is not None:
        before_competition_content_dispatch()
    if chapter_generator is None:
        on_chapter_completed: Callable[[dict[str, Any]], None] | None = None
        if early_publish and db is not None:
            on_chapter_completed = _make_chapter_publish_callback(
                db,
                task=task,
                context=context,
                course=course,
                planning=planning,
            )
        chapter_contents = _generate_chapter_contents(
            course=course,
            chapter_refs=chapter_refs,
            diagnosis=diagnosis,
            generation_mode=generation_mode,
            disable_thinking=is_competition_demo,
            competition_mode=is_competition_demo,
            on_chapter_completed=on_chapter_completed,
        )
    else:
        chapter_contents = chapter_generator(
            course=course,
            chapter_refs=chapter_refs,
            diagnosis=diagnosis,
            generation_mode=generation_mode,
        )
    if is_competition_demo:
        _attach_competition_canonical_references_to_contents(
            chapter_contents=chapter_contents,
            chapter_refs=chapter_refs,
        )

    blueprint = {
        "title": course.title,
        "domain": course.domain,
        "topic": course.topic,
        "difficulty": course.difficulty,
        "summary": course.summary,
        "target_level": course.target_level,
        "status": course.status,
        "review_status": course.review_status,
    }
    return course, chapter_contents, blueprint


def _attach_competition_canonical_references_to_contents(
    *,
    chapter_contents: list[dict[str, Any]],
    chapter_refs: list[dict[str, Any]],
) -> None:
    """Attach only server-selected canonical references after RAG DTO parsing.

    The Provider schemas intentionally forbid citations.  The current
    retrieval receipt is therefore attached by the server after successful
    parsing, rather than being requested from (or trusted from) model output.
    """

    if len(chapter_contents) != len(chapter_refs) or not chapter_contents:
        raise ValueError("competition_content_chapter_alignment_invalid")
    for content, chapter_ref in zip(chapter_contents, chapter_refs, strict=True):
        references = _knowledge_references(chapter_ref)
        if chapter_ref.get("knowledge_insufficient") is True or not references:
            raise ValueError("competition_content_canonical_reference_missing")
        content["knowledge_references"] = [dict(reference) for reference in references]
        content["used_chunk_ids"] = _knowledge_chunk_ids(chapter_ref)
        content["knowledge_insufficient"] = False
        _apply_knowledge_references_to_content(content)


def _cover_slide(course: Course, planning: dict[str, Any], summary: str) -> CourseSlide:
    return CourseSlide(
        course_id=course.id,
        slide_no=1,
        title="课程目标",
        content_md=(
            f"# {course.title}\n\n{summary}\n\n"
            f"目标学习者：{planning.get('target_audience') or '希望系统学习该主题的学习者'}"
        ),
        content_html=(
            f"<section><h1>{escape(course.title)}</h1><p>{escape(summary)}</p>"
            f"<p>{escape(str(planning.get('target_audience') or '适合希望系统学习该主题的学习者。'))}</p></section>"
        ),
        layout_type="cover",
        used_chunk_ids=[],
    )


def _summary_tail_slide(course: Course, planning: dict[str, Any], *, slide_no: int) -> CourseSlide:
    return CourseSlide(
        course_id=course.id,
        slide_no=slide_no,
        title="学习路径与复盘",
        content_md=(
            f"## 学习路径与复盘\n\n"
            f"{planning.get('learning_path_summary') or '按章节顺序完成学习，并在每个阶段记录问题和成果。'}"
        ),
        content_html=(
            "<section><h2>学习路径与复盘</h2>"
            f"<p>{escape(str(planning.get('learning_path_summary') or '按章节顺序完成学习，并在每个阶段记录问题和成果。'))}</p></section>"
        ),
        layout_type="summary",
        used_chunk_ids=[],
    )


def _build_course_slides(
    *,
    course: Course,
    planning: dict[str, Any],
    summary: str,
    chapter_contents: list[dict[str, Any]],
    is_preview: bool,
) -> list[CourseSlide]:
    slides: list[CourseSlide] = [_cover_slide(course, planning, summary)]

    if is_preview:
        for content in chapter_contents[:3]:
            slides.append(
                CourseSlide(
                    course_id=course.id,
                    slide_no=len(slides) + 1,
                    title=str(content.get("chapter_title") or "章节样例"),
                    content_md=_chapter_content_markdown(content),
                    content_html=_chapter_content_html(content),
                    layout_type="content",
                    used_chunk_ids=_slide_used_chunk_ids(
                        content,
                        fallback_order=len(slides) + 1,
                    ),
                )
            )
    else:
        for content in chapter_contents:
            for slide in _slides_from_chapter_content(content, formal=True):
                slides.append(
                    CourseSlide(
                        course_id=course.id,
                        slide_no=len(slides) + 1,
                        title=slide["title"],
                        content_md=_slide_outline_markdown(slide, content),
                        content_html=_slide_outline_html(slide, content),
                        layout_type=slide["layout"],
                        used_chunk_ids=_slide_used_chunk_ids(
                            content,
                            fallback_order=len(slides) + 1,
                        ),
                    )
                )

    slides.append(_summary_tail_slide(course, planning, slide_no=len(slides) + 1))
    return slides


def _slides_from_chapter_content(
    content: dict[str, Any],
    *,
    formal: bool,
) -> list[dict[str, Any]]:
    raw_outline = content.get("slide_outline")
    slides: list[dict[str, Any]] = []
    rule_courseware_used = False
    if isinstance(raw_outline, list):
        for index, raw_slide in enumerate(raw_outline[:8], start=1):
            if not isinstance(raw_slide, dict):
                rule_courseware_used = True
                continue
            if (
                not raw_slide.get("title")
                or not raw_slide.get("layout")
                or not _string_list(raw_slide.get("bullet_points"))
                or not raw_slide.get("visual_hint")
                or not raw_slide.get("speaker_notes")
            ):
                rule_courseware_used = True
            slides.append(
                {
                    "slide_index": _safe_int(raw_slide.get("slide_index"), index),
                    "title": str(raw_slide.get("title") or content.get("chapter_title") or "章节课件"),
                    "layout": str(raw_slide.get("layout") or "content"),
                    "bullet_points": _string_list(
                        raw_slide.get("bullet_points")
                        or raw_slide.get("points")
                        or raw_slide.get("bullets")
                    )[:6],
                    "visual_hint": str(raw_slide.get("visual_hint") or "使用本章讲义中的流程或示例辅助展示。"),
                    "speaker_notes": str(raw_slide.get("speaker_notes") or "讲解时关联本章讲义、章节目标和实操要求。"),
                }
            )

    min_count = 4 if formal else 1
    if len(slides) < min_count:
        rule_courseware_used = True
        slides.extend(
            _fallback_slide_outline_for_content(
                content,
                start_index=len(slides) + 1,
                target_count=min_count,
            )
        )
    if rule_courseware_used:
        # Slide-outline top-up is presentation-layer fallback, NOT content
        # regression: it must never flip a fully-LLM chapter's source /
        # fallback flags (Plan 4.4 measures the CONTENT fallback rate).
        # Observability stays via a generation-event marker.
        events = content.get("generation_events")
        events = [str(e) for e in events] if isinstance(events, list) else []
        marker = "courseware_outline_rules_topup"
        if marker not in events:
            events.append(marker)
        content["generation_events"] = events
    return slides[:8]


def _fallback_slide_outline_for_content(
    content: dict[str, Any],
    *,
    start_index: int,
    target_count: int,
) -> list[dict[str, Any]]:
    title = str(content.get("chapter_title") or "章节内容")
    intro = str(content.get("intro") or "")
    summary = str(content.get("summary") or "")
    sections = content.get("sections") if isinstance(content.get("sections"), list) else []
    base: list[dict[str, Any]] = [
        {
            "title": title,
            "layout": "cover",
            "bullet_points": _string_list(content.get("learning_objectives"))[:4] or [intro or title],
            "visual_hint": "展示章节目标、关键问题和预期交付物。",
            "speaker_notes": "本页说明章节目标，并提示后续讲义、实操和测验如何衔接。",
        }
    ]
    for section in sections[: max(1, target_count - 2)]:
        if not isinstance(section, dict):
            continue
        base.append(
            {
                "title": str(section.get("section_title") or "核心讲解"),
                "layout": "content",
                "bullet_points": [
                    item
                    for item in (
                        str(section.get("explanation") or ""),
                        str(section.get("why_it_matters") or ""),
                        str(section.get("example") or ""),
                    )
                    if item
                ][:4],
                "visual_hint": "从本章讲义提取流程图、字段示例或步骤清单。",
                "speaker_notes": "本页内容来自章节讲义，不扩展无关主题。",
            }
        )
    hands_on = content.get("hands_on_task") if isinstance(content.get("hands_on_task"), dict) else {}
    base.append(
        {
            "title": "实操与验收",
            "layout": "practice",
            "bullet_points": _string_list(hands_on.get("steps"))[:4]
            or _string_list(hands_on.get("deliverables"))[:4]
            or ["完成配套实操", "对照验收标准检查"],
            "visual_hint": "展示实操步骤、交付物和验收标准。",
            "speaker_notes": "引导学习者从讲义进入实操指南。",
        }
    )
    base.append(
        {
            "title": "章节小结与测验",
            "layout": "summary",
            "bullet_points": [summary or "复盘本章关键知识点", "进入分阶练习和章节测验"],
            "visual_hint": "展示知识点检查清单和下一步学习路径。",
            "speaker_notes": "收束本章，并提示完成分阶练习与章节测验。",
        }
    )
    while len(base) < target_count:
        base.insert(
            -1,
            {
                "title": f"{title}补充讲解",
                "layout": "content",
                "bullet_points": [intro or title, "结合讲义正文理解本页内容"],
                "visual_hint": "使用本章讲义中的示例或流程。",
                "speaker_notes": "补足正式课程每章 4-8 页 PPT式课件要求。",
            },
        )
    return [
        {
            "slide_index": start_index + index - 1,
            "title": str(item["title"]),
            "layout": str(item["layout"]),
            "bullet_points": _string_list(item["bullet_points"])[:6] or [title],
            "visual_hint": str(item["visual_hint"]),
            "speaker_notes": str(item["speaker_notes"]),
        }
        for index, item in enumerate(base[:target_count], start=1)
    ]


def _slide_outline_markdown(slide: dict[str, Any], content: dict[str, Any]) -> str:
    references = _knowledge_references(content)
    lines = [
        f"## {slide['title']}",
        "",
        *[f"- {point}" for point in _string_list(slide.get("bullet_points"))],
        "",
        f"视觉提示：{slide.get('visual_hint') or '使用章节讲义内容辅助展示。'}",
        f"讲者备注：{slide.get('speaker_notes') or '讲解时关联章节目标。'}",
        f"来源章节：{content.get('chapter_title') or '章节内容'}",
    ]
    if references:
        lines.extend(
            [
                "",
                "知识来源：",
                *[
                    f"- {reference.get('title') or '知识片段'}：{reference.get('source_path') or 'Markdown'}"
                    for reference in references[:3]
                ],
            ]
        )
    return "\n".join(lines).strip()


def _slide_outline_html(slide: dict[str, Any], content: dict[str, Any]) -> str:
    points = "".join(
        f"<li>{escape(point)}</li>" for point in _string_list(slide.get("bullet_points"))
    )
    references = _knowledge_references(content)
    references_html = ""
    if references:
        references_html = "".join(
            "<li>"
            f"{escape(str(reference.get('title') or '知识片段'))}"
            f"：{escape(str(reference.get('source_path') or 'Markdown'))}"
            "</li>"
            for reference in references[:3]
        )
        references_html = f"<p><strong>知识来源：</strong></p><ul>{references_html}</ul>"
    return (
        f"<section><h2>{escape(str(slide['title']))}</h2>"
        f"<ul>{points}</ul>"
        f"<p><strong>视觉提示：</strong>{escape(str(slide.get('visual_hint') or ''))}</p>"
        f"<p><strong>讲者备注：</strong>{escape(str(slide.get('speaker_notes') or ''))}</p>"
        f"<p><small>来源章节：{escape(str(content.get('chapter_title') or '章节内容'))}</small></p>"
        f"{references_html}"
        "</section>"
    )


def _generate_assessment_resources(
    db: Session,
    *,
    task: GenerationTask,
    goal: LearningGoal,
    context: dict[str, Any],
    replace_existing: bool,
    create_learning_path_record: bool,
    create_user_course_record: bool,
    course: Course | None = None,
    persist_artifacts: bool = True,
) -> dict[str, Any]:
    course = course or _require_generated_course(db, task)
    if replace_existing and persist_artifacts:
        _delete_assessment_resources(db, course_id=course.id)

    course_generation = context.get("course_generation") or {}
    chapter_contents = [
        content
        for content in course_generation.get("chapter_contents") or []
        if isinstance(content, dict)
    ]
    if not chapter_contents:
        chapter_contents = [
            {
                "chapter_id": "chapter-1-1",
                "chapter_title": course.title,
                "chapter_goal": f"理解{course.topic or course.title}的核心内容",
                "key_points": [course.topic or course.title],
                "difficulty": course.difficulty or "入门",
                "content_type": "full",
            }
        ]

    full_chapter_contents = [
        content for content in chapter_contents if content.get("content_type") != "summary"
    ]
    if not full_chapter_contents:
        full_chapter_contents = [chapter_contents[0]]
    if _is_formal_rag_task(task=task, goal=goal):
        return _generate_phase4_rag_assessment_resource(
            course=course,
            chapter_contents=full_chapter_contents,
            diagnosis=context.get("diagnosis") or {},
        )

    chapter_assessments: list[dict[str, Any]] = []
    summary_checks: list[dict[str, Any]] = []
    aggregated: dict[str, Any] = {
        "quiz_questions": [],
        "short_answer_questions": [],
        "practice_tasks": [],
        "reference_answers": [],
        "rubrics": [],
        "tiered_practices": {"basic": [], "advanced": [], "challenge": []},
        "chapter_quizzes": [],
        "estimated_minutes": 0,
        "difficulty": course.difficulty or "入门",
        "confidence": 0.0,
        "source": "rules",
        "fallback_used": False,
    }
    covered_chapter_ids: set[str] = set()

    for content in chapter_contents:
        if content.get("content_type") == "summary":
            summary_checks.append(
                {
                    "chapter_id": str(content.get("chapter_id") or ""),
                    "chapter_title": str(content.get("chapter_title") or "摘要章节"),
                    "check_questions": _string_list(content.get("check_questions"))[:3],
                    "coverage_type": "summary_check",
                }
            )

    agent = AssessmentAgent()
    assessment_started_at = _now()
    generation_stats = {
        "total_full_chapters": len(full_chapter_contents),
        "llm_success_chapters": 0,
        "fallback_chapters": 0,
        "timeout_chapters": 0,
        "total_duration_ms": 0,
    }
    for index, chapter_content in enumerate(full_chapter_contents, start=1):
        assessment_payload = _assessment_payload_for_chapter(
            course=course,
            chapter_content=chapter_content,
            diagnosis=context.get("diagnosis") or {},
        )
        try:
            assessment = agent.generate(assessment_payload)
        except Exception as exc:
            assessment = generate_assessment_by_rules(assessment_payload)
            assessment["fallback_reason"] = "chapter_assessment_failed"
            assessment["error_message"] = _safe_generation_failure(exc)
            if isinstance(exc, (TimeoutError, asyncio.TimeoutError)):
                generation_stats["timeout_chapters"] += 1
        if assessment.get("fallback_used"):
            generation_stats["fallback_chapters"] += 1
        else:
            generation_stats["llm_success_chapters"] += 1
        prefix = f"chapter{int(chapter_content.get('order') or index)}"
        assessment = _prefix_assessment_ids(assessment, prefix=prefix)
        _apply_knowledge_references_to_assessment(assessment, chapter_content)
        chapter_id = str(chapter_content.get("chapter_id") or prefix)
        covered_chapter_ids.add(chapter_id)
        chapter_assessments.append(
            {
                "chapter_id": chapter_id,
                "chapter_title": str(chapter_content.get("chapter_title") or course.title),
                "assessment": assessment,
            }
        )
        for key in ("quiz_questions", "short_answer_questions", "practice_tasks"):
            aggregated[key].extend(assessment.get(key) or [])
        for key in ("reference_answers", "rubrics"):
            aggregated[key].extend(assessment.get(key) or [])
        tiered = assessment.get("tiered_practices") if isinstance(assessment, dict) else {}
        if isinstance(tiered, dict):
            for tier_key in ("basic", "advanced", "challenge"):
                aggregated["tiered_practices"][tier_key].extend(tiered.get(tier_key) or [])
        chapter_quiz = assessment.get("chapter_quiz")
        if isinstance(chapter_quiz, dict):
            aggregated["chapter_quizzes"].append(
                {
                    "chapter_id": chapter_id,
                    "chapter_title": str(chapter_content.get("chapter_title") or course.title),
                    **chapter_quiz,
                }
            )
        aggregated["estimated_minutes"] += int(assessment.get("estimated_minutes") or 0)
        aggregated["confidence"] = max(float(aggregated["confidence"]), float(assessment.get("confidence") or 0))
        if assessment.get("fallback_used"):
            aggregated.setdefault("chapter_fallback_reason", assessment.get("fallback_reason") or "")
            aggregated.setdefault("chapter_error_message", assessment.get("error_message") or "")

    generation_stats["total_duration_ms"] = _duration_ms(assessment_started_at, _now())
    aggregated["assessment_generation_stats"] = generation_stats
    if generation_stats["fallback_chapters"] >= generation_stats["total_full_chapters"] > 0:
        aggregated["fallback_used"] = True
        aggregated["source"] = "fallback"
        aggregated["fallback_reason"] = aggregated.get("chapter_fallback_reason") or "all_chapter_assessments_failed"
        aggregated["error_message"] = aggregated.get("chapter_error_message") or ""
    elif generation_stats["llm_success_chapters"] > 0:
        aggregated["source"] = "llm"
    coverage = {
        "full_chapters": len(full_chapter_contents),
        "covered_chapters": len(covered_chapter_ids),
        "summary_chapters": len(
            [content for content in chapter_contents if content.get("content_type") == "summary"]
        ),
    }
    aggregated["assessment_coverage"] = coverage
    aggregated["chapter_assessments"] = chapter_assessments
    aggregated["summary_checks"] = summary_checks
    if aggregated["estimated_minutes"] <= 0:
        aggregated["estimated_minutes"] = 60

    output = {
        "assessment": aggregated,
        "assessment_coverage": coverage,
        "assessment_generation_stats": generation_stats,
    }
    if not persist_artifacts:
        if aggregated.get("fallback_used"):
            output["fallback_used"] = True
            output["fallback_reason"] = aggregated.get("fallback_reason") or ""
            output["error_message"] = aggregated.get("error_message") or ""
        return output

    practice = _create_practice_guide(db, course=course, goal=goal, assessment=aggregated)
    test_items = _create_test_items(db, course=course, goal=goal, assessment=aggregated)
    path_id: int | None = None
    if create_learning_path_record:
        path = _create_learning_path(db, course=course, task=task, goal=goal, context=context)
        path_id = path.id
    if create_user_course_record:
        _create_user_course(db, course=course, task=task)

    output.update({
        "practice_guide_id": practice.id,
        "test_item_ids": [item.id for item in test_items],
    })
    if aggregated.get("fallback_used"):
        output["fallback_used"] = True
        output["fallback_reason"] = aggregated.get("fallback_reason") or ""
        output["error_message"] = aggregated.get("error_message") or ""
    if path_id is not None:
        output["learning_path_id"] = path_id
    return output


def _generate_phase4_rag_assessment_resource(
    *,
    course: Course,
    chapter_contents: list[dict[str, Any]],
    diagnosis: dict[str, Any],
    disable_thinking: bool = False,
    competition_mode: bool = False,
    allowed_knowledge_tags: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Generate the single course-level assessment required by the V1 contract."""

    representative = chapter_contents[0]
    payload = _assessment_payload_for_chapter(
        course=course,
        chapter_content=representative,
        diagnosis=diagnosis,
    )
    payload["course_title"] = course.title
    if competition_mode:
        normalized_allowed_tags = _dedupe(_string_list(allowed_knowledge_tags))
        if not normalized_allowed_tags:
            raise ValueError("competition_assessment_canonical_tag_coverage_missing")
        payload["evidence_generation"] = {
            "competition_allowed_knowledge_tags": normalized_allowed_tags,
        }
    started_at = _now()
    assessment = AssessmentAgent(
        disable_thinking=disable_thinking,
        competition_mode=competition_mode,
    ).generate(payload)
    fallback_used = assessment.get("fallback_used") is True
    coverage = {
        "full_chapters": len(chapter_contents),
        "covered_chapters": len(chapter_contents),
        "summary_chapters": 0,
    }
    generation_stats = {
        "total_full_chapters": len(chapter_contents),
        "assessment_resource_calls": 1,
        "llm_success_chapters": 0 if fallback_used else len(chapter_contents),
        "fallback_chapters": len(chapter_contents) if fallback_used else 0,
        "timeout_chapters": 0,
        "total_duration_ms": _duration_ms(started_at, _now()),
    }
    output = {
        "assessment": assessment,
        "assessment_coverage": coverage,
        "assessment_generation_stats": generation_stats,
    }
    if fallback_used:
        output["fallback_used"] = True
        output["fallback_reason"] = assessment.get("fallback_reason") or ""
        output["error_message"] = assessment.get("error_message") or ""
    return output


def _generate_grounded_phase4_rag_assessment_resource(
    *,
    task: GenerationTask,
    course: Course,
    chapter_contents: list[dict[str, Any]],
    diagnosis: dict[str, Any],
    retrieval: Mapping[str, Any],
    evidence_trace: GenerationEvidenceTrace,
    correction: bool = False,
) -> tuple[dict[str, Any], GenerationEvidenceTrace]:
    if len(chapter_contents) != 8:
        raise ValueError("formal_rag_chapter_count_invalid")
    agent = AssessmentAgent()
    trace = evidence_trace
    selected_items: list[dict[str, Any]] = []
    unit_responses: list[dict[str, Any]] = []
    dimensions = (
        "concept_understanding",
        "implementation_configuration",
        "troubleshooting",
        "effect_evaluation",
    )
    started_at = _now()

    for index, dimension in enumerate(dimensions, start=1):
        definition = _generation_unit_definition(
            f"phase4.assessment.item.{index:02d}.v1"
        )
        chapter_content = chapter_contents[(index - 1) * 2]
        payload = _assessment_payload_for_chapter(
            course=course,
            chapter_content=chapter_content,
            diagnosis=diagnosis,
        )
        payload["course_title"] = course.title

        def select_item(
            response: dict[str, Any],
            *,
            selected_dimension: str = dimension,
        ) -> dict[str, Any]:
            return _assessment_dimension_artifact(
                response,
                dimension=selected_dimension,
            )

        def rule_call(
            reader: RuleGroundingReader,
            point_ids: tuple[str, ...],
            *,
            rule_payload: dict[str, Any] = payload,
            selected_dimension: str = dimension,
        ) -> dict[str, Any]:
            result = generate_assessment_by_rules(rule_payload)
            evidence_texts = _read_all_unit_grounding(reader, point_ids)
            if evidence_texts:
                _, item = _assessment_dimension_item_ref(
                    result,
                    dimension=selected_dimension,
                )
                if "explanation" in item:
                    item["explanation"] = (
                        f"{item['explanation']} {evidence_texts[0][:120]}"
                    )[:1600]
                else:
                    item["expected_capability"] = (
                        f"{item.get('expected_capability') or ''} "
                        f"{evidence_texts[0][:120]}"
                    )[:800]
            return result

        result = _execute_grounded_generation_unit(
            task=task,
            trace=trace,
            retrieval=retrieval,
            definition=definition,
            required_point_texts=_string_list(chapter_content.get("key_points")),
            base_payload=payload,
            provider_call=agent.generate,
            rule_call=rule_call,
            artifact_selector=select_item,
            correction=correction,
        )
        trace = result.evidence_trace
        selected_items.append(dict(result.artifact_output))
        unit_responses.append(result.response)

    practice_definition = _generation_unit_definition(
        "phase4.practice.guide.01.v1"
    )
    practice_chapter = chapter_contents[-1]
    practice_payload = _assessment_payload_for_chapter(
        course=course,
        chapter_content=practice_chapter,
        diagnosis=diagnosis,
    )
    practice_payload["course_title"] = course.title

    def practice_rule(
        reader: RuleGroundingReader,
        point_ids: tuple[str, ...],
    ) -> dict[str, Any]:
        result = generate_assessment_by_rules(practice_payload)
        evidence_texts = _read_all_unit_grounding(reader, point_ids)
        if evidence_texts:
            practices = result.get("practice_tasks")
            if not isinstance(practices, list) or len(practices) != 1:
                raise ValueError("practice_selector_ambiguous")
            task_output = practices[0]
            task_output["expected_capability"] = (
                f"{task_output.get('expected_capability') or ''} "
                f"{evidence_texts[0][:120]}"
            )[:800]
        return result

    practice_result = _execute_grounded_generation_unit(
        task=task,
        trace=trace,
        retrieval=retrieval,
        definition=practice_definition,
        required_point_texts=_dedupe(
            [
                point
                for content in chapter_contents
                for point in _string_list(content.get("key_points"))[:1]
            ]
        )[:8],
        base_payload=practice_payload,
        provider_call=agent.generate,
        rule_call=practice_rule,
        artifact_selector=_practice_artifact,
        correction=correction,
    )
    trace = practice_result.evidence_trace
    selected_practice = dict(practice_result.artifact_output)
    unit_responses.append(practice_result.response)

    quiz_questions: list[dict[str, Any]] = []
    short_answer_questions: list[dict[str, Any]] = []
    reference_answers: list[dict[str, Any]] = []
    rubrics: list[dict[str, Any]] = []
    for artifact in selected_items:
        item = dict(artifact["item"])
        target = quiz_questions if artifact["item_type"] == "quiz" else short_answer_questions
        target.append(item)
        reference_answers.append(dict(artifact["reference_answer"]))
        rubrics.append(dict(artifact["rubric"]))
    reference_answers.append(dict(selected_practice["reference_answer"]))
    rubrics.append(dict(selected_practice["rubric"]))
    selected_ids = [
        str(item.get("question_id") or "")
        for item in [*quiz_questions, *short_answer_questions]
    ]
    if len(selected_ids) != len(set(selected_ids)) or any(not item for item in selected_ids):
        raise ValueError("assessment_item_ids_not_unique")

    fallback_used = any(
        response.get("fallback_used") is True for response in unit_responses
    )
    template = unit_responses[0]
    assessment = RagAssessmentAgentResponse.model_validate(
        {
            "quiz_questions": quiz_questions,
            "short_answer_questions": short_answer_questions,
            "practice_tasks": [dict(selected_practice["item"])],
            "reference_answers": reference_answers,
            "rubrics": rubrics,
            "estimated_minutes": int(template.get("estimated_minutes") or 60),
            "difficulty": template.get("difficulty") or course.difficulty,
            "confidence": float(template.get("confidence") or 0.0),
            "learner_segment": template.get("learner_segment"),
            "source": "fallback" if fallback_used else "llm",
            "fallback_used": fallback_used,
        }
    ).model_dump(mode="json")
    coverage = {
        "full_chapters": len(chapter_contents),
        "covered_chapters": len(chapter_contents),
        "summary_chapters": 0,
    }
    output = {
        "assessment": assessment,
        "assessment_coverage": coverage,
        "assessment_generation_stats": {
            "total_full_chapters": len(chapter_contents),
            "assessment_resource_calls": 5,
            "llm_success_chapters": (
                0 if fallback_used else len(chapter_contents)
            ),
            "fallback_chapters": (
                len(chapter_contents) if fallback_used else 0
            ),
            "timeout_chapters": 0,
            "total_duration_ms": _duration_ms(started_at, _now()),
        },
    }
    if fallback_used:
        output["fallback_used"] = True
        output["fallback_reason"] = "grounded_assessment_unit_fallback"
    return output, trace


def _assessment_dimension_artifact(
    response: Mapping[str, Any],
    *,
    dimension: str,
) -> dict[str, Any]:
    item_type, item = _assessment_dimension_item_ref(
        response,
        dimension=dimension,
    )
    item_id = str(item.get("question_id") or "")
    reference_answers = [
        value
        for value in (response.get("reference_answers") or ())
        if isinstance(value, dict) and str(value.get("item_id") or "") == item_id
    ]
    rubrics = [
        value
        for value in (response.get("rubrics") or ())
        if isinstance(value, dict) and str(value.get("item_id") or "") == item_id
    ]
    if len(reference_answers) != 1 or len(rubrics) != 1:
        raise ValueError("assessment_item_companion_ambiguous")
    return {
        "item_type": item_type,
        "item": dict(item),
        "reference_answer": dict(reference_answers[0]),
        "rubric": dict(rubrics[0]),
    }


def _assessment_dimension_item_ref(
    response: Mapping[str, Any],
    *,
    dimension: str,
) -> tuple[str, dict[str, Any]]:
    matches: list[tuple[str, dict[str, Any]]] = []
    for item in response.get("quiz_questions") or ():
        if isinstance(item, dict) and item.get("assessment_dimension") == dimension:
            matches.append(("quiz", item))
    for item in response.get("short_answer_questions") or ():
        if isinstance(item, dict) and item.get("assessment_dimension") == dimension:
            matches.append(("short_answer", item))
    if len(matches) != 1:
        raise ValueError("assessment_dimension_selector_ambiguous")
    item_type, item = matches[0]
    expected_type = "short_answer" if dimension == "effect_evaluation" else "quiz"
    if item_type != expected_type:
        raise ValueError("assessment_dimension_item_type_mismatch")
    return item_type, item


def _practice_artifact(response: Mapping[str, Any]) -> dict[str, Any]:
    practices = [
        item for item in (response.get("practice_tasks") or ()) if isinstance(item, dict)
    ]
    if len(practices) != 1:
        raise ValueError("practice_selector_ambiguous")
    item = practices[0]
    item_id = str(item.get("task_id") or "")
    reference_answers = [
        value
        for value in (response.get("reference_answers") or ())
        if isinstance(value, dict) and str(value.get("item_id") or "") == item_id
    ]
    rubrics = [
        value
        for value in (response.get("rubrics") or ())
        if isinstance(value, dict) and str(value.get("item_id") or "") == item_id
    ]
    if len(reference_answers) != 1 or len(rubrics) != 1:
        raise ValueError("practice_companion_ambiguous")
    return {
        "item_type": "practice_task",
        "item": dict(item),
        "reference_answer": dict(reference_answers[0]),
        "rubric": dict(rubrics[0]),
    }


def _final_artifact_sha256_by_generation_unit(
    context: Mapping[str, Any],
) -> dict[str, str]:
    planning = context.get("planning")
    course_generation = context.get("course_generation")
    practice_test = context.get("practice_test")
    if not isinstance(planning, dict):
        raise ValueError("phase4_rag_planning_output_missing")
    if not isinstance(course_generation, Mapping):
        raise ValueError("phase4_rag_content_output_missing")
    if not isinstance(practice_test, Mapping):
        raise ValueError("phase4_rag_assessment_output_missing")
    chapter_contents = [
        item
        for item in (course_generation.get("chapter_contents") or ())
        if isinstance(item, dict)
    ]
    assessment = practice_test.get("assessment")
    if len(chapter_contents) != 8 or not isinstance(assessment, dict):
        raise ValueError("phase4_rag_final_artifact_set_invalid")

    result = {
        "phase4.planning.structure.v1": canonical_sha256(
            _planning_structure_artifact(planning)
        )
    }
    for index in range(1, 9):
        result[f"phase4.planning.node.{index:02d}.v1"] = canonical_sha256(
            _planning_chapter_by_ordinal(planning, index)
        )
        result[f"phase4.content.chapter.{index:02d}.v1"] = canonical_sha256(
            chapter_contents[index - 1]
        )
    for index, dimension in enumerate(
        (
            "concept_understanding",
            "implementation_configuration",
            "troubleshooting",
            "effect_evaluation",
        ),
        start=1,
    ):
        result[f"phase4.assessment.item.{index:02d}.v1"] = canonical_sha256(
            _assessment_dimension_artifact(assessment, dimension=dimension)
        )
    result["phase4.practice.guide.01.v1"] = canonical_sha256(
        _practice_artifact(assessment)
    )
    return result


def _assessment_payload_for_chapter(
    *,
    course: Course,
    chapter_content: dict[str, Any],
    diagnosis: dict[str, Any],
) -> dict[str, Any]:
    key_points = _dedupe(
        _string_list(chapter_content.get("key_points"))
        + _knowledge_tags_from_references(_knowledge_references(chapter_content))
    )[:10]
    payload = {
        "chapter_content": json.dumps(chapter_content, ensure_ascii=False),
        "chapter_goal": str(
            chapter_content.get("chapter_goal")
            or f"理解{course.topic or course.title}的核心内容"
        ),
        "difficulty": str(chapter_content.get("difficulty") or course.difficulty or "入门"),
        "chapter_title": str(chapter_content.get("chapter_title") or course.title),
        "key_points": key_points or [course.topic or course.title],
        "profile_diagnosis_result": diagnosis,
    }
    learner_segment = chapter_content.get("learner_segment")
    if learner_segment in {
        "beginner",
        "backend_developer",
        "knowledge_operator",
    }:
        payload["learner_segment"] = learner_segment
    return payload


def _apply_knowledge_references_to_assessment(
    assessment: dict[str, Any],
    chapter_content: dict[str, Any],
) -> None:
    chunk_ids = _knowledge_chunk_ids(chapter_content)
    tags = _knowledge_tags_from_references(_knowledge_references(chapter_content))
    if not chunk_ids and not tags:
        return

    def enrich_items(items: Any) -> None:
        if not isinstance(items, list):
            return
        for item in items:
            if not isinstance(item, dict):
                continue
            item["related_knowledge_points"] = _dedupe(
                _string_list(item.get("related_knowledge_points")) + tags
            )[:8]
            if chunk_ids:
                item["used_chunk_ids"] = _dedupe(
                    _string_list(item.get("used_chunk_ids")) + chunk_ids
                )

    for key in ("quiz_questions", "short_answer_questions", "practice_tasks"):
        enrich_items(assessment.get(key))

    tiered = assessment.get("tiered_practices")
    if isinstance(tiered, dict):
        for tier_key in ("basic", "advanced", "challenge"):
            enrich_items(tiered.get(tier_key))

    chapter_quiz = assessment.get("chapter_quiz")
    if isinstance(chapter_quiz, dict):
        enrich_items(chapter_quiz.get("quiz_questions"))
        enrich_items(chapter_quiz.get("short_answer_questions"))

    assessment["used_chunk_ids"] = _dedupe(
        _string_list(assessment.get("used_chunk_ids")) + chunk_ids
    )
    assessment["knowledge_references"] = _knowledge_references(chapter_content)


def _attach_competition_canonical_references_to_assessment(
    *,
    assessment: dict[str, Any],
    planning: Mapping[str, Any],
    retrieval: Mapping[str, Any],
) -> None:
    """Bind each assessment item to a minimal planned canonical evidence cover."""

    planning_receipt = planning.get("competition_evidence_coverage")
    verified_chunks = retrieval.get("retrieved_chunks")
    if not isinstance(planning_receipt, Mapping) or not isinstance(
        verified_chunks, Sequence
    ):
        raise ValueError("competition_assessment_canonical_reference_missing")
    try:
        bound = bind_competition_assessment_evidence(
            assessment=assessment,
            planning_receipt=planning_receipt,
            verified_chunks=verified_chunks,
        )
    except CompetitionAssessmentEvidenceError as exc:
        raise ValueError(str(exc)) from None
    assessment.clear()
    assessment.update(bound)


def _prefix_assessment_ids(assessment: dict[str, Any], *, prefix: str) -> dict[str, Any]:
    normalized = dict(assessment)
    id_map: dict[str, str] = {}
    for key, id_key in (
        ("quiz_questions", "question_id"),
        ("short_answer_questions", "question_id"),
        ("practice_tasks", "task_id"),
    ):
        items = []
        for index, item in enumerate(normalized.get(key) or [], start=1):
            if not isinstance(item, dict):
                continue
            updated = dict(item)
            old_id = str(updated.get(id_key) or f"{key}-{index}")
            new_id = old_id if old_id.startswith(f"{prefix}-") else f"{prefix}-{old_id}"
            updated[id_key] = new_id
            id_map[old_id] = new_id
            items.append(updated)
        normalized[key] = items

    for key in ("reference_answers", "rubrics"):
        items = []
        for item in normalized.get(key) or []:
            if not isinstance(item, dict):
                continue
            updated = dict(item)
            item_id = str(updated.get("item_id") or "")
            if item_id in id_map:
                updated["item_id"] = id_map[item_id]
            elif item_id and not item_id.startswith(f"{prefix}-"):
                updated["item_id"] = f"{prefix}-{item_id}"
            items.append(updated)
        normalized[key] = items
    tiered = normalized.get("tiered_practices")
    if isinstance(tiered, dict):
        prefixed_tiered: dict[str, list[dict[str, Any]]] = {}
        for tier_key in ("basic", "advanced", "challenge"):
            prefixed_items: list[dict[str, Any]] = []
            for index, item in enumerate(tiered.get(tier_key) or [], start=1):
                if not isinstance(item, dict):
                    continue
                updated = dict(item)
                old_id = str(updated.get("task_id") or f"tiered-{tier_key}-{index}")
                new_id = old_id if old_id.startswith(f"{prefix}-") else f"{prefix}-{old_id}"
                updated["task_id"] = new_id
                prefixed_items.append(updated)
            prefixed_tiered[tier_key] = prefixed_items
        normalized["tiered_practices"] = prefixed_tiered
    chapter_quiz = normalized.get("chapter_quiz")
    if isinstance(chapter_quiz, dict):
        updated_quiz = dict(chapter_quiz)
        for key, id_key in (
            ("quiz_questions", "question_id"),
            ("short_answer_questions", "question_id"),
        ):
            prefixed_items = []
            for index, item in enumerate(updated_quiz.get(key) or [], start=1):
                if not isinstance(item, dict):
                    continue
                updated = dict(item)
                old_id = str(updated.get(id_key) or f"{key}-{index}")
                updated[id_key] = old_id if old_id.startswith(f"{prefix}-") else f"{prefix}-{old_id}"
                prefixed_items.append(updated)
            updated_quiz[key] = prefixed_items
        normalized["chapter_quiz"] = updated_quiz
    return normalized


def _delete_assessment_resources(db: Session, *, course_id: int) -> None:
    for item in db.scalars(select(CourseTestItem).where(CourseTestItem.course_id == course_id)).all():
        db.delete(item)
    for guide in db.scalars(select(PracticeGuide).where(PracticeGuide.course_id == course_id)).all():
        db.delete(guide)
    db.flush()


def _create_practice_guide(
    db: Session,
    *,
    course: Course,
    goal: LearningGoal,
    assessment: dict[str, Any],
) -> PracticeGuide:
    topic = _topic(goal)
    practice_tasks = assessment.get("practice_tasks") or []
    first_task = practice_tasks[0] if practice_tasks else {}
    combined_steps: list[dict[str, Any]] = []
    acceptance_criteria: list[str] = []
    for task_index, raw_task in enumerate(practice_tasks, start=1):
        if not isinstance(raw_task, dict):
            continue
        task_title = str(raw_task.get("title") or f"第 {task_index} 个实操任务")
        raw_steps = _string_list(raw_task.get("steps")) or [str(raw_task.get("description") or task_title)]
        combined_steps.append(
            {
                "order": task_index,
                "title": task_title,
                "description": "；".join(raw_steps),
            }
        )
        acceptance_criteria.extend(_string_list(raw_task.get("deliverables")))
        if raw_task.get("reference_answer"):
            acceptance_criteria.append(str(raw_task["reference_answer"]))
    if not combined_steps:
        combined_steps = [
            {"order": index, "title": step, "description": step}
            for index, step in enumerate(
                _string_list(first_task.get("steps"))
                or ["复述目标", "完成最小任务", "记录验证结果"],
                start=1,
            )
        ]
    guide = PracticeGuide(
        course_id=course.id,
        title=(
            "全章节实操任务包"
            if len(practice_tasks) > 1
            else str(first_task.get("title") or f"完成{topic}最小实践任务")
        ),
        objective=str(
            first_task.get("description")
            or f"覆盖所有完整章节，完成可检查的{topic}学习产出。"
        ),
        prerequisites=["已阅读课程课件", "能用自己的话复述章节目标"],
        steps=combined_steps,
        example_code=None,
        acceptance_criteria=_dedupe(acceptance_criteria)
        or ["形成一份可检查的学习成果", "说明成果与章节目标的对应关系"],
        common_errors=[
            {"error": "目标过宽", "hint": "先缩小到一个可在本次学习中完成的小任务。"},
            {"error": "缺少验证", "hint": "为产出补充一个可观察的验收标准。"},
        ],
        troubleshooting=[],
    )
    db.add(guide)
    db.flush()
    return guide


def _create_test_items(
    db: Session,
    *,
    course: Course,
    goal: LearningGoal,
    assessment: dict[str, Any],
) -> list[CourseTestItem]:
    topic = _topic(goal)
    items: list[CourseTestItem] = []
    for question in assessment.get("quiz_questions") or []:
        items.append(
            CourseTestItem(
                course_id=course.id,
                question_type="single_choice",
                question=str(question.get("question") or f"关于{topic}的选择题"),
                options=question.get("options") or [],
                answer=str(question.get("answer") or ""),
                explanation=str(question.get("explanation") or ""),
                knowledge_tags=_knowledge_tags_for_assessment_item(question, topic),
                difficulty=str(question.get("difficulty") or course.difficulty or "入门"),
                score=int(question.get("score") or 10),
            )
        )
    for question in assessment.get("short_answer_questions") or []:
        items.append(
            CourseTestItem(
                course_id=course.id,
                question_type="short_answer",
                question=str(question.get("question") or f"请说明{topic}的一个关键点。"),
                options=[],
                answer=str(question.get("reference_answer") or ""),
                explanation=str(question.get("reference_answer") or ""),
                knowledge_tags=_knowledge_tags_for_assessment_item(question, topic),
                difficulty=str(question.get("difficulty") or course.difficulty or "入门"),
                score=int(question.get("score") or 15),
            )
        )

    if not items:
        items.append(
            CourseTestItem(
                course_id=course.id,
                question_type="short_answer",
                question=f"请用 2-3 句话说明{topic}的核心学习目标。",
                options=[],
                answer=f"应能说明{topic}的核心概念、学习路径和一个可检查的实践产出。",
                explanation="用于确认学习者是否理解课程目标。",
                knowledge_tags=[topic, "课程目标"],
                difficulty=course.difficulty or "入门",
                score=15,
            )
        )
    db.add_all(items)
    db.flush()
    return items


def _knowledge_tags_for_assessment_item(item: dict[str, Any], topic: str) -> list[str]:
    tags = _string_list(item.get("related_knowledge_points"))
    tags.extend(
        value
        for value in _string_list(item.get("knowledge_tags"))
        if not str(value).startswith("knowledge://")
    )
    return _dedupe(tags)[:10] or [topic]


def _create_learning_path(
    db: Session,
    *,
    course: Course,
    task: GenerationTask,
    goal: LearningGoal,
    context: dict[str, Any],
) -> LearningPath:
    outline = _path_nodes_from_planning(context.get("planning") or {})
    nodes = [
        {
            "order": item.get("order") or index,
            "title": item.get("title") or f"第 {index} 步",
            "status": "current" if index == 1 else "pending",
        }
        for index, item in enumerate(outline, start=1)
    ]
    path = LearningPath(
        course_id=course.id,
        user_id=task.user_id,
        path_nodes=nodes,
        current_node=nodes[0]["title"] if nodes else None,
        next_recommendation=f"建议先学习第一份课件，并完成{course.topic or _topic(goal)}的最小实践任务。",
    )
    db.add(path)
    db.flush()
    return path


def _chapter_order_from_content(content: dict[str, Any]) -> int:
    return _safe_int(content.get("order"), 0)


def _existing_chapter_orders(db: Session, *, course_id: int) -> set[int]:
    """Chapter orders already materialized as slides.

    The frontend unlocks a directory entry only when its ``chapter-order:N``
    marker (written by ``_slide_used_chunk_ids``) is present, so skipping
    already-materialized chapters keeps the progressive publish idempotent.
    """
    orders: set[int] = set()
    rows = db.scalars(
        select(CourseSlide.used_chunk_ids).where(CourseSlide.course_id == course_id)
    ).all()
    for chunk_ids in rows:
        for value in _string_list(chunk_ids):
            match = re.match(r"^chapter-order:(\d+)$", str(value))
            if match:
                orders.add(int(match.group(1)))
    return orders


def _append_chapter_slides(
    db: Session,
    *,
    course: Course,
    content: dict[str, Any],
) -> list[CourseSlide]:
    """Materialize one chapter's slides onto the early-published course.

    Slide numbers continue from the current max so the UNIQUE(course_id,
    slide_no) constraint holds while chapters land one by one.
    """
    order = _chapter_order_from_content(content)
    if order > 0 and order in _existing_chapter_orders(db, course_id=course.id):
        return []
    start_no = int(
        db.scalar(
            select(func.max(CourseSlide.slide_no)).where(
                CourseSlide.course_id == course.id
            )
        )
        or 0
    )
    slides: list[CourseSlide] = []
    for slide in _slides_from_chapter_content(content, formal=True):
        start_no += 1
        slides.append(
            CourseSlide(
                course_id=course.id,
                slide_no=start_no,
                title=slide["title"],
                content_md=_slide_outline_markdown(slide, content),
                content_html=_slide_outline_html(slide, content),
                layout_type=slide["layout"],
                used_chunk_ids=_slide_used_chunk_ids(
                    content,
                    fallback_order=start_no,
                ),
            )
        )
    db.add_all(slides)
    return slides


def _publish_chapter_progress(
    db: Session,
    *,
    task: GenerationTask,
    course: Course,
    planning: dict[str, Any],
    content: dict[str, Any],
    pending: list[dict[str, Any]],
) -> Course:
    """Progressive early publish: first full chapter publishes the course,
    later chapters append their slides as they land.

    Commits independently of the surrounding stage so a running task exposes
    ``result_course_id`` (surfaced as ``early_publish_course_id``) while the
    remaining chapters are still generating. Idempotent under checkpoint
    crash-recovery re-runs: an existing course row for this task is adopted
    instead of re-created, and already-materialized chapters are skipped via
    their chapter-order markers.
    """
    target = db.scalar(
        select(Course)
        .where(Course.generation_task_id == task.id)
        .order_by(Course.id)
        .limit(1)
    )
    adopted = target is not None
    if not adopted:
        target = course
    with db.begin_nested():
        if not adopted:
            db.add(target)
            db.flush()
            _create_user_course(db, course=target, task=task)
            task.result_course_id = target.id
        else:
            if task.result_course_id is None:
                task.result_course_id = target.id
            if db.scalar(
                select(func.max(CourseSlide.slide_no)).where(
                    CourseSlide.course_id == target.id
                )
            ) is None:
                # Adopted course never got its cover slide.
                db.add(_cover_slide(target, planning, target.summary or ""))
        for chapter_content in [*pending, content]:
            _append_chapter_slides(db, course=target, content=chapter_content)
        db.flush()
    db.commit()
    return target


def _make_chapter_publish_callback(
    db: Session,
    *,
    task: GenerationTask,
    context: dict[str, Any],
    course: Course,
    planning: dict[str, Any],
) -> Callable[[dict[str, Any]], None]:
    """Factory for the per-chapter progressive publish callback.

    The first full chapter (preceded by any buffered summary chapters)
    publishes Course + UserCourse + its slides immediately so the user can
    start learning while later chapters generate; every later chapter appends
    its slides as it lands. Any failure disables further progressive
    publishing for the rest of the stage — the sequence==5 fallback publish
    then covers the whole course exactly as before.
    """
    state: dict[str, Any] = {
        "course": course,
        "published": False,
        "disabled": False,
        "pending": [],
    }

    def _on_chapter_completed(content: dict[str, Any]) -> None:
        if state["disabled"]:
            return
        if not state["published"] and content.get("content_type") != "full":
            # Buffer summary chapters until the first publishable full chapter.
            state["pending"].append(content)
            return
        try:
            state["course"] = _publish_chapter_progress(
                db,
                task=task,
                course=state["course"],
                planning=planning,
                content=content,
                pending=state["pending"],
            )
            state["published"] = True
            state["pending"] = []
        except Exception as exc:
            state["disabled"] = True
            logger.warning(
                "progressive chapter publish failed (%s); "
                "falling back to stage-end early publish",
                exc,
            )

    return _on_chapter_completed


def _cleanup_early_published_course(db: Session, *, task_id: int) -> None:
    """Drop artifacts of a progressive early publish after task failure.

    A failed task must not leave learnable artifacts behind (atomicity
    invariant). The finalizer never ran, so at most Course/UserCourse/
    CourseSlide rows exist from the progressive publish commits.

    Deletes use explicit bulk statements in child-before-parent order:
    these mappers declare no ``relationship()`` between each other, so the
    ORM unit of work has no dependency edge between them and can emit the
    parent Course DELETE before its children — a FK violation on PostgreSQL
    that SQLite silently tolerated with FK enforcement off.
    """
    course_ids = db.scalars(
        select(Course.id).where(Course.generation_task_id == task_id)
    ).all()
    task = db.get(GenerationTask, task_id)
    if task is not None and task.result_course_id in course_ids:
        task.result_course_id = None
    if not course_ids:
        if task is not None:
            db.flush()
        return

    # Assessment/review stages may have persisted artifacts before the
    # failure; clear every child that references the doomed course rows.
    for table in (
        ReviewReport,
        CourseSlide,
        CourseTestItem,
        PracticeGuide,
        LearningPath,
        UserCourse,
    ):
        db.execute(delete(table).where(table.course_id.in_(course_ids)))
    db.execute(delete(Course).where(Course.id.in_(course_ids)))
    db.flush()
    logger.warning(
        "cleaned up %d early-published course(s) for failed task %s",
        len(course_ids),
        task_id,
    )


def _publish_content_now(
    db: Session,
    *,
    task: GenerationTask,
    goal: LearningGoal,
    context: dict[str, Any],
) -> Course | None:
    """After course_generation stage completes, create Course + UserCourse
    immediately so the frontend can show course in "My Courses" and user
    can start learning while assessment/review/decision continue in
    background. Slides, learning path, practice, review report are fully
    materialized by the final _persist_generation_artifacts call."""
    try:
        course = _course_from_generation_context(
            db=db, task=task, goal=goal, context=context,
        )
        db.add(course)
        db.flush()

        # Create UserCourse so the course appears in "My Courses"
        _create_user_course(db, course=course, task=task)

        # Phase 1.4: materialize slides NOW so live-preview / immersive
        # learning have real pages while assessment/review/correction still
        # run. Failure here must not undo the early publish itself.
        skip_early_slides = _is_formal_rag_task(task=task, goal=goal)
        slides: list[CourseSlide] | None = None
        try:
            if skip_early_slides:
                raise RuntimeError("formal_rag_skips_early_slides")
            planning = (
                context.get("planning")
                if isinstance(context.get("planning"), dict)
                else {}
            )
            generation_ctx = (
                context.get("course_generation")
                if isinstance(context.get("course_generation"), dict)
                else {}
            )
            slides = _build_course_slides(
                course=course,
                planning=planning,
                summary=course.summary or "",
                chapter_contents=generation_ctx.get("chapter_contents") or [],
                is_preview=False,
            )
            db.add_all(slides)
            db.flush()
        except Exception as slide_exc:
            for pending in slides or []:
                db.expunge(pending)
            slides = None
            logger.warning(
                "early slides build failed (%s); publishing without slides",
                slide_exc,
            )

        db.flush()
        return course
    except Exception as exc:
        logger.warning(
            "early content publish failed (%s); continuing with remaining stages",
            exc,
        )
        db.rollback()
        return None


def _create_user_course(db: Session, *, course: Course, task: GenerationTask) -> UserCourse:
    existing = db.scalar(
        select(UserCourse).where(
            UserCourse.user_id == task.user_id,
            UserCourse.course_id == course.id,
        )
    )
    if existing is not None:
        return existing

    user_course = UserCourse(
        user_id=task.user_id,
        course_id=course.id,
        status="saved",
        progress=Decimal("0.00"),
        current_slide_no=1,
    )
    db.add(user_course)
    db.flush()
    return user_course


def _audit_course_quality(
    *,
    goal: LearningGoal,
    context: dict[str, Any],
    disable_thinking: bool = False,
    competition_mode: bool = False,
) -> dict[str, Any]:
    course_generation = context.get("course_generation") or {}
    practice_test = context.get("practice_test") or {}
    # The audit must judge the aggregated assessment package, not per-chapter
    # internal fallback details; strip the raw chapter array to avoid
    # design-intended per-chapter fallbacks being misread as whole-package
    # quality failures by the audit model.
    assessment_for_audit: dict[str, Any] = {}
    if isinstance(practice_test, dict):
        assessment_for_audit = {key: value for key, value in practice_test.items() if key != "chapter_assessments"}
        agg = practice_test.get("assessment")
        if isinstance(agg, dict):
            assessment_for_audit["assessment"] = {
                key: value for key, value in agg.items() if key != "chapter_assessments"
            }
    audit = QualityAuditAgent(
        use_llm=_llm_configured(),
        disable_thinking=disable_thinking,
        competition_mode=competition_mode,
    ).audit(
        {
            "raw_learning_goal": goal.raw_input,
            "goal_recognition_result": context.get("target_recognition")
            or _goal_recognition_result(goal),
            "profile_diagnosis_result": context.get("diagnosis") or {},
            "course_planning_result": context.get("planning") or {},
            "chapter_content_result": (
                (course_generation.get("chapter_contents") or [])
                + [_audit_coverage_note(context.get("planning") or {}, course_generation)]
            ),
            "assessment_result": assessment_for_audit,
        }
    )
    return _apply_knowledge_audit(audit, context=context)


def _audit_course_preview(*, goal: LearningGoal, context: dict[str, Any]) -> dict[str, Any]:
    planning = context.get("planning") if isinstance(context.get("planning"), dict) else {}
    course_generation = (
        context.get("course_generation")
        if isinstance(context.get("course_generation"), dict)
        else {}
    )
    chapter_contents = course_generation.get("chapter_contents")
    counts = _chapter_content_counts(chapter_contents)
    chapter_refs = _chapter_references(planning)
    topic = _topic(goal)
    issues: list[dict[str, Any]] = []

    if not planning or not chapter_refs:
        issues.append(
            _preview_issue(
                issue_type="planning_missing",
                severity="high",
                description="课程规划缺失，无法可靠生成正式课程。",
                suggestion="重新生成预览，确保课程规划 Agent 输出模块和章节。",
                evidence="modules=0",
            )
        )

    searchable_text = _preview_searchable_text(goal=goal, planning=planning, chapter_contents=chapter_contents)
    if topic and topic.lower() not in searchable_text.lower():
        issues.append(
            _preview_issue(
                issue_type="topic_alignment_warning",
                severity="medium",
                description="预览内容与学习主题的显式匹配度不足。",
                suggestion="生成正式课程前，建议确认课程标题和章节是否围绕目标主题。",
                evidence=f"topic={topic}",
            )
        )

    core_coverage = _preview_core_coverage(goal=goal, planning=planning, chapter_contents=chapter_contents)
    if core_coverage["required"] and core_coverage["covered"] < max(2, core_coverage["required"] // 2):
        issues.append(
            _preview_issue(
                issue_type="core_chapters_insufficient",
                severity="high",
                description="预览课程未覆盖足够的核心项目章节。",
                suggestion="重新生成预览或调整学习目标后再生成正式课程。",
                evidence=f"covered={core_coverage['covered']}/{core_coverage['required']}",
            )
        )
    elif core_coverage["required"] and core_coverage["covered"] < core_coverage["required"]:
        issues.append(
            _preview_issue(
                issue_type="core_chapters_partial",
                severity="medium",
                description="预览课程已覆盖部分核心项目章节，但正式课程生成前仍建议确认方向。",
                suggestion="确认预览方向后生成正式课程，正式生成会补齐完整正文。",
                evidence=f"covered={core_coverage['covered']}/{core_coverage['required']}",
            )
        )

    if counts["full"] <= 0:
        issues.append(
            _preview_issue(
                issue_type="sample_chapter_missing",
                severity="high",
                description="预览课程缺少完整章节样例。",
                suggestion="重新生成预览，至少保留核心章节样例用于判断课程方向。",
                evidence=f"full_chapters={counts['full']}",
            )
        )

    high_issues = [issue for issue in issues if issue["severity"] == "high"]
    medium_issues = [issue for issue in issues if issue["severity"] == "medium"]
    preview_status = "preview_failed" if high_issues else "preview_warning" if medium_issues else "preview_ready"
    risk_level = "high" if high_issues else "medium" if medium_issues or counts["summary"] else "low"
    can_generate_full = not high_issues
    message = (
        "课程预览检查未通过，当前规划不足以生成正式课程。"
        if preview_status == "preview_failed"
        else "课程预览已生成，可用于确认课程方向；正式课程会生成完整章节正文。"
    )
    recommendation = (
        "请先重新生成预览或补充学习目标。"
        if not can_generate_full
        else "建议确认课程方向后生成 full 正式课程，系统将补齐所有核心章节正文并执行正式质量审核。"
    )
    audit = {
        "audit_status": "failed" if high_issues else "warning" if medium_issues else "pass",
        "preview_status": preview_status,
        "risk_level": risk_level,
        "preview_risk_level": risk_level,
        "preview_message": message,
        "can_generate_full": can_generate_full,
        "full_generation_recommendation": recommendation,
        "planning_coverage_score": _preview_coverage_score(core_coverage),
        "topic_alignment": 0.72 if any(issue["issue_type"] == "topic_alignment_warning" for issue in issues) else 0.9,
        "difficulty_match": 0.82,
        "should_regenerate": False,
        "issues": issues,
        "revision_suggestions": [issue["suggestion"] for issue in issues[:3]],
        "chapter_counts": counts,
        "core_coverage": core_coverage,
        "source": "rules",
        "fallback_used": False,
    }
    return _apply_knowledge_audit(audit, context=context)


def _apply_knowledge_audit(
    audit: dict[str, Any],
    *,
    context: dict[str, Any],
) -> dict[str, Any]:
    updated = dict(audit)
    retrieval = context.get("retrieval") if isinstance(context.get("retrieval"), dict) else {}
    retrieved_chunks = [
        chunk
        for chunk in retrieval.get("retrieved_chunks") or []
        if isinstance(chunk, dict)
    ]
    retrieved_ids = {
        str(chunk.get("chunk_id"))
        for chunk in retrieved_chunks
        if chunk.get("chunk_id")
    }
    used_ids = _used_knowledge_chunk_ids_from_context(context)
    missing_points = _string_list(retrieval.get("missing_points"))
    knowledge_insufficient = bool(retrieval.get("knowledge_insufficient")) or not retrieved_chunks
    if retrieved_ids:
        coverage = len(used_ids & retrieved_ids) / len(retrieved_ids)
    else:
        coverage = 0.0
    coverage = _clamp_ratio(coverage, default=0.0)

    issues = [
        issue
        for issue in updated.get("issues") or []
        if isinstance(issue, dict)
    ]
    revision_suggestions = _string_list(updated.get("revision_suggestions"))

    if knowledge_insufficient:
        issue = {
            "issue_type": "knowledge_insufficient",
            "severity": "high" if not retrieved_chunks else "medium",
            "location": "retrieval.retrieved_chunks",
            "description": "Markdown 知识库未提供足够片段支撑当前课程生成。",
            "suggestion": "补充对应主题的 Markdown 知识文件，或调整学习目标后重新生成。",
            "evidence": "missing_points=" + "、".join(missing_points[:6]),
            "requires_regeneration": not retrieved_chunks,
        }
        issues.append(issue)
        revision_suggestions.append(issue["suggestion"])
        if not retrieved_chunks:
            updated["risk_level"] = "high"
            updated["audit_status"] = "failed"
            updated["should_regenerate"] = True
        elif updated.get("audit_status") == "pass":
            updated["audit_status"] = "warning"
            updated["risk_level"] = "medium"
    elif coverage < 0.5:
        issue = {
            "issue_type": "knowledge_reference_missing",
            "severity": "medium",
            "location": "course_generation.chapter_contents",
            "description": "已检索到 Markdown 片段，但生成内容使用的引用覆盖不足。",
            "suggestion": "让课程内容、课件和测评题显式引用更多相关知识片段。",
            "evidence": f"used_chunks={len(used_ids)}, retrieved_chunks={len(retrieved_ids)}",
            "requires_regeneration": False,
        }
        issues.append(issue)
        revision_suggestions.append(issue["suggestion"])
        if updated.get("audit_status") == "pass":
            updated["audit_status"] = "warning"
            updated["risk_level"] = "medium"

    updated["issues"] = issues
    updated["revision_suggestions"] = _dedupe(revision_suggestions)[:10]
    updated["knowledge_source_coverage"] = round(coverage, 4)
    updated["knowledge_insufficient"] = knowledge_insufficient
    updated["knowledge_missing_points"] = missing_points
    updated["retrieved_chunk_count"] = len(retrieved_ids)
    updated["used_chunk_ids"] = sorted(used_ids)
    return updated


def _used_knowledge_chunk_ids_from_context(context: dict[str, Any]) -> set[str]:
    ids: set[str] = set()

    def collect(value: Any) -> None:
        if isinstance(value, dict):
            for key, raw_value in value.items():
                if key == "used_chunk_ids" and isinstance(raw_value, list):
                    ids.update(
                        str(item)
                        for item in raw_value
                        if str(item).startswith("knowledge://")
                    )
                else:
                    collect(raw_value)
        elif isinstance(value, list):
            for item in value:
                collect(item)

    collect(context.get("course_generation") or {})
    collect(context.get("practice_test") or {})
    return ids


def _preview_quality_gate(audit: dict[str, Any]) -> dict[str, Any]:
    status = str(audit.get("preview_status") or "preview_warning")
    risk_level = str(audit.get("preview_risk_level") or audit.get("risk_level") or "medium")
    return {
        "quality_status": status,
        "quality_risk_level": risk_level,
        "quality_message": str(audit.get("preview_message") or "课程预览已生成。"),
        "can_start_learning": False,
        "can_generate_full": bool(audit.get("can_generate_full")),
    }


def _preview_issue(
    *,
    issue_type: str,
    severity: str,
    description: str,
    suggestion: str,
    evidence: str,
) -> dict[str, Any]:
    return {
        "issue_type": issue_type,
        "severity": severity,
        "location": "preview_audit",
        "description": description,
        "suggestion": suggestion,
        "evidence": evidence,
        "requires_regeneration": severity == "high",
    }


def _preview_core_coverage(
    *,
    goal: LearningGoal,
    planning: dict[str, Any],
    chapter_contents: Any,
) -> dict[str, int]:
    course = Course(
        user_id=goal.user_id,
        title=str(planning.get("course_title") or ""),
        domain=goal.domain or "",
        topic=_topic(goal),
        difficulty=_difficulty(goal),
        summary=str(planning.get("course_summary") or ""),
        status="draft",
    )
    anchors = _project_anchor_chapters(goal=goal, course=course)
    if not anchors:
        return {"required": 0, "covered": 0}
    text = _preview_searchable_text(goal=goal, planning=planning, chapter_contents=chapter_contents).lower()
    covered = 0
    for anchor in anchors:
        terms = [str(anchor.get("chapter_title") or ""), *[str(item) for item in anchor.get("key_points") or []]]
        if any(term and term.lower() in text for term in terms):
            covered += 1
    return {"required": len(anchors), "covered": covered}


def _preview_coverage_score(coverage: dict[str, int]) -> float:
    required = _safe_int(coverage.get("required"), 0)
    if required <= 0:
        return 0.72
    return max(0.0, min(1.0, _safe_int(coverage.get("covered"), 0) / required))


def _preview_searchable_text(
    *,
    goal: LearningGoal,
    planning: dict[str, Any],
    chapter_contents: Any,
) -> str:
    return " ".join(
        [
            goal.raw_input or "",
            goal.topic or "",
            goal.domain or "",
            _short_json(planning, 6000),
            _short_json(chapter_contents, 6000),
        ]
    )


def _run_quality_correction_if_needed(
    db: Session,
    *,
    task: GenerationTask,
    goal: LearningGoal,
    context: dict[str, Any],
    initial_audit: dict[str, Any],
    initial_review_status: str,
    course: Course | None = None,
    persist_artifacts: bool = True,
    evidence_trace: GenerationEvidenceTrace | None = None,
) -> dict[str, Any] | tuple[dict[str, Any], GenerationEvidenceTrace]:
    if not _should_trigger_quality_correction(
        audit=initial_audit,
        review_status=initial_review_status,
    ):
        output = {
            "initial_review_status": initial_review_status,
            "triggered": False,
            "status": "skipped",
            "revision_round": 0,
            "max_revision_rounds": MAX_REVISION_ROUNDS,
            "summary": "质量审核未达到自动修正触发条件。",
            "final_review_status": initial_review_status,
            "assessment_coverage": _assessment_coverage_from_context(context),
        }
        return (output, evidence_trace) if evidence_trace is not None else output

    started_at = _now()
    formal_rag_audit = _is_formal_rag_task(task=task, goal=goal)
    if formal_rag_audit and evidence_trace is None:
        raise ValueError("generation_evidence_trace_missing")
    correction_input = {
        "task_id": task.id,
        "initial_review_status": initial_review_status,
        "risk_level": initial_audit.get("risk_level"),
        "issues": initial_audit.get("issues") or [],
        "max_revision_rounds": MAX_REVISION_ROUNDS,
    }
    if formal_rag_audit:
        correction_input = _phase4_audit_input_summary(
            db,
            task=task,
            goal=goal,
            context=context,
        ).model_dump(mode="json")
    log = AgentLog(
        task_id=task.id,
        agent_key="quality_correction",
        agent_name="质量修正 Agent",
        status="running",
        input_data=correction_input,
        started_at=started_at,
    )

    correction_llm_traces: list[dict[str, Any]] = []
    correction_trace_token = activate_llm_trace_collection(correction_llm_traces)
    correction_trace_active = True
    try:
        # Signal frontend that correction phase has started
        task.current_stage = "correction"
        db.commit()

        course = course or _require_generated_course(db, task)
        course_generation = context.get("course_generation") or {}
        chapter_contents = [
            item
            for item in course_generation.get("chapter_contents") or []
            if isinstance(item, dict)
        ]
        before_snapshot = _quality_correction_snapshot(
            context=context,
            audit=initial_audit,
            review_status=initial_review_status,
        )
        correction_plan = _build_quality_correction_plan(
            audit=initial_audit,
            context=context,
            revision_round=1,
        )
        if not formal_rag_audit:
            log.input_data = {
                **(log.input_data or {}),
                "correction_plan": correction_plan,
            }

        expanded_chapters = 0
        expanded_chapter_refs: list[dict[str, Any]] = []
        regenerated_assessments = False
        final_audit = initial_audit
        final_review_status = initial_review_status

        if correction_plan["should_retry"]:
            if (
                _plan_has_action(correction_plan, agent="course_content")
                and not formal_rag_audit
            ):
                expanded_chapter_refs = _expand_summary_chapters_for_quality(
                    course=course,
                    chapter_contents=chapter_contents,
                    diagnosis=context.get("diagnosis") or {},
                    target_full_chapters=_safe_int(
                        correction_plan.get("expected_change", {}).get("min_full_chapters"),
                        PROJECT_FAST_FULL_CHAPTERS,
                    ),
                )
                expanded_chapters = len(expanded_chapter_refs)
                course_generation["chapter_contents"] = chapter_contents
                context["course_generation"] = course_generation
                if expanded_chapters > 0 and persist_artifacts:
                    _sync_content_slides(db, course=course, chapter_contents=chapter_contents)

            if (
                _plan_has_action(correction_plan, agent="practice_test")
                or expanded_chapters > 0
                or _assessment_coverage_is_incomplete(context)
            ):
                if formal_rag_audit:
                    if evidence_trace is None:
                        raise ValueError("generation_evidence_trace_missing")
                    context["practice_test"], evidence_trace = (
                        _generate_grounded_phase4_rag_assessment_resource(
                            task=task,
                            course=course,
                            chapter_contents=chapter_contents,
                            diagnosis=(
                                context.get("diagnosis")
                                if isinstance(context.get("diagnosis"), dict)
                                else {}
                            ),
                            retrieval=(
                                context.get("retrieval")
                                if isinstance(context.get("retrieval"), Mapping)
                                else {}
                            ),
                            evidence_trace=evidence_trace,
                            correction=True,
                        )
                    )
                else:
                    context["practice_test"] = _generate_assessment_resources(
                        db,
                        task=task,
                        goal=goal,
                        context=context,
                        replace_existing=True,
                        create_learning_path_record=False,
                        create_user_course_record=False,
                        course=course,
                        persist_artifacts=persist_artifacts,
                    )
                regenerated_assessments = True

            reset_llm_trace_collection(correction_trace_token)
            correction_trace_active = False
            if formal_rag_audit:
                with _provider_dispatch_context(
                    ProviderDispatchScope(
                        classification="non_evidence",
                        agent_key="review",
                        logical_call_id=f"task:{task.id}:review:final",
                    )
                ):
                    final_audit = _audit_course_quality(goal=goal, context=context)
            else:
                final_audit = _audit_course_quality(goal=goal, context=context)
            final_review_status = _review_status_from_audit(final_audit)

        after_snapshot = _quality_correction_snapshot(
            context=context,
            audit=final_audit,
            review_status=final_review_status,
        )
        content_changed = before_snapshot["content_hash"] != after_snapshot["content_hash"]
        assessment_coverage_changed = (
            before_snapshot["assessment_coverage"] != after_snapshot["assessment_coverage"]
        )
        data_changed = bool(
            content_changed
            or assessment_coverage_changed
            or expanded_chapters > 0
            or regenerated_assessments
        )
        repeated_high_issue = _same_high_risk_issue_repeats(initial_audit, final_audit)
        correction_status = _quality_correction_status(
            plan=correction_plan,
            data_changed=data_changed,
            final_review_status=final_review_status,
            final_risk_level=str(final_audit.get("risk_level") or ""),
            repeated_high_issue=repeated_high_issue,
            delivered_content=_delivered_content_exists(context),
        )
        failure_reason = _quality_correction_failure_reason(
            status=correction_status,
            plan=correction_plan,
            data_changed=data_changed,
            repeated_high_issue=repeated_high_issue,
            final_review_status=final_review_status,
            final_risk_level=str(final_audit.get("risk_level") or ""),
            delivered_content=_delivered_content_exists(context),
        )
        coverage = after_snapshot["assessment_coverage"]
        correction_inputs: list[Any] = []
        if expanded_chapter_refs:
            expanded_ids = {
                str(item.get("chapter_id") or "")
                for item in expanded_chapter_refs
                if isinstance(item, dict)
            }
            correction_inputs.extend(
                item
                for item in chapter_contents
                if str(item.get("chapter_id") or "") in expanded_ids
            )
        if regenerated_assessments:
            correction_inputs.append(context.get("practice_test") or {})
        correction_fallback_used = _is_fallback_output(correction_inputs)
        correction_fallback_reason = (
            _fallback_reason(correction_inputs) if correction_fallback_used else ""
        )
        correction_trace_meta = _aggregate_llm_traces(correction_llm_traces)
        correction_has_live_llm_evidence = (
            correction_trace_meta["attempt_count"] > 0
            and bool(correction_trace_meta["provider"])
            and bool(correction_trace_meta["model"])
            and correction_trace_meta["output_complete"] is True
        )
        if (
            data_changed
            and correction_trace_meta["attempt_count"] > 0
            and not correction_has_live_llm_evidence
        ):
            correction_fallback_used = True
            if not correction_fallback_reason:
                correction_fallback_reason = (
                    "partial_output_incomplete"
                    if correction_trace_meta["partial_output"]
                    and not correction_trace_meta["partial_recovered"]
                    else next(
                        (
                            str(trace.get("error_code"))
                            for trace in reversed(correction_llm_traces)
                            if trace.get("error_code")
                        ),
                        "quality_correction_failed",
                    )
                )
        correction_source = (
            "fallback"
            if correction_fallback_used
            else "llm"
            if data_changed and correction_has_live_llm_evidence
            else "rules"
        )
        output = {
            "initial_review_status": initial_review_status,
            "initial_risk_level": str(initial_audit.get("risk_level") or ""),
            "triggered": True,
            "status": correction_status,
            "revision_round": correction_plan["revision_round"],
            "max_revision_rounds": MAX_REVISION_ROUNDS,
            "correction_plan": correction_plan,
            "expanded_chapters": expanded_chapters,
            "expanded_chapter_refs": expanded_chapter_refs,
            "full_chapters_before": before_snapshot["full_chapters"],
            "full_chapters_after": after_snapshot["full_chapters"],
            "summary_chapters_before": before_snapshot["summary_chapters"],
            "summary_chapters_after": after_snapshot["summary_chapters"],
            "before_full_chapters": before_snapshot["full_chapters"],
            "after_full_chapters": after_snapshot["full_chapters"],
            "regenerated_assessments": regenerated_assessments,
            "assessment_coverage_before": before_snapshot["assessment_coverage"],
            "assessment_coverage_after": after_snapshot["assessment_coverage"],
            "assessment_coverage": coverage,
            "content_hash_before": before_snapshot["content_hash"],
            "content_hash_after": after_snapshot["content_hash"],
            "content_changed": content_changed,
            "assessment_coverage_changed": assessment_coverage_changed,
            "review_status_before": initial_review_status,
            "review_status_after": final_review_status,
            "risk_level_before": str(initial_audit.get("risk_level") or ""),
            "risk_level_after": str(final_audit.get("risk_level") or ""),
            "same_high_risk_issue_repeats": repeated_high_issue,
            "failure_reason": failure_reason,
            "summary": _quality_correction_summary(
                status=correction_status,
                expanded_chapters=expanded_chapters,
                regenerated_assessments=regenerated_assessments,
                coverage=coverage,
                failure_reason=failure_reason,
            ),
            "final_review_status": final_review_status,
            "final_risk_level": str(final_audit.get("risk_level") or ""),
            "audit": final_audit,
            "source": correction_source,
            "fallback_used": correction_fallback_used,
            "fallback_reason": correction_fallback_reason,
        }
        ended_at = _now()
        log.status = (
            "failed"
            if correction_status == "failed"
            else "skipped"
            if correction_status == "skipped"
            else "success"
        )
        log.summary = output["summary"]
        meta = _agent_meta(
            stage_key="quality_correction",
            input_data=log.input_data,
            output=output,
            started_at=started_at,
            ended_at=ended_at,
            llm_traces=correction_llm_traces,
        )
        meta["contributes_to_result"] = data_changed
        if formal_rag_audit:
            audit_events = ["adapted", "validated"]
            if correction_fallback_used:
                audit_events.append("fallback")
            audit = _phase4_agent_audit_record(
                db,
                task=task,
                goal=goal,
                context=context,
                output=output,
                meta=meta,
                audit_events=audit_events,
            )
            log.output_data = {
                **audit.model_dump(mode="json"),
                "_agent_meta": _phase4_sanitized_agent_meta(meta),
            }
        else:
            log.output_data = {**output, "_agent_meta": meta}
        log.ended_at = ended_at
        db.add(log)
        db.flush()
    except (
        GenerationCancelled,
        GenerationBudgetExceeded,
        ProviderDispatchClassificationError,
        GroundingTransportError,
        EvidenceTraceIntegrityError,
    ):
        raise
    except Exception as exc:
        ended_at = _now()
        safe_error = _safe_generation_failure(exc)
        output = {
            "initial_review_status": initial_review_status,
            "triggered": True,
            "status": "failed",
            "revision_round": 1,
            "max_revision_rounds": MAX_REVISION_ROUNDS,
            "summary": "质量修正失败，保留原审核结果。",
            "final_review_status": initial_review_status,
            "audit": initial_audit,
            "source": "rules",
            "fallback_used": True,
            "fallback_reason": "quality_correction_failed",
            "error_message": safe_error,
            "assessment_coverage": _assessment_coverage_from_context(context),
            "content_changed": False,
            "regenerated_assessments": False,
            "expanded_chapters": 0,
            "failure_reason": safe_error,
        }
        log.status = "failed"
        log.summary = "质量修正失败。"
        log.error_message = safe_error
        meta = _agent_meta(
            stage_key="quality_correction",
            input_data=log.input_data,
            output=output,
            started_at=started_at,
            ended_at=ended_at,
            llm_traces=correction_llm_traces,
        )
        meta["contributes_to_result"] = False
        if formal_rag_audit:
            audit = _phase4_agent_audit_record(
                db,
                task=task,
                goal=goal,
                context=context,
                output=output,
                meta=meta,
                audit_events=["fallback", "rejected"],
                schema_status="failed",
                schema_errors=[safe_error],
            )
            log.output_data = {
                **audit.model_dump(mode="json"),
                "_agent_meta": _phase4_sanitized_agent_meta(meta),
            }
        else:
            log.output_data = {**output, "_agent_meta": meta}
        log.ended_at = ended_at
        db.add(log)
        db.flush()
    finally:
        if correction_trace_active:
            reset_llm_trace_collection(correction_trace_token)
    if evidence_trace is not None:
        return output, evidence_trace
    return output


def _should_trigger_quality_correction(
    *,
    audit: dict[str, Any],
    review_status: str,
) -> bool:
    risk_level = str(audit.get("risk_level") or "").strip().lower()
    if review_status == "rejected" or risk_level == "high":
        return True
    for issue in audit.get("issues") or []:
        if not isinstance(issue, dict):
            continue
        requires_regeneration = bool(
            issue.get("requires_regeneration") or issue.get("requiresRegeneration")
        )
        if requires_regeneration:
            return True
    return False


def _build_quality_correction_plan(
    *,
    audit: dict[str, Any],
    context: dict[str, Any],
    revision_round: int,
) -> dict[str, Any]:
    issues = [issue for issue in audit.get("issues") or [] if isinstance(issue, dict)]
    if revision_round > MAX_REVISION_ROUNDS:
        return {
            "revision_round": revision_round,
            "should_retry": False,
            "stop_reason": "max_revision_rounds_exceeded",
            "target_agents": [],
            "correction_reason": "已达到最大自动修正轮数。",
            "actions": [],
            "expected_change": {},
        }

    course_generation = context.get("course_generation") or {}
    chapter_contents = [
        item
        for item in course_generation.get("chapter_contents") or []
        if isinstance(item, dict)
    ]
    counts = _chapter_content_counts(chapter_contents)
    coverage = _assessment_coverage_from_context(context)
    action_map: dict[tuple[str, str], dict[str, Any]] = {}
    target_agents: list[str] = []
    reasons: list[str] = []

    def add_target(agent: str) -> None:
        if agent not in target_agents:
            target_agents.append(agent)

    def add_action(
        *,
        agent: str,
        action: str,
        target_chapters: list[Any],
        requirements: list[str],
    ) -> None:
        add_target(agent)
        action_map[(agent, action)] = {
            "agent": agent,
            "action": action,
            "target_chapters": target_chapters,
            "requirements": requirements,
        }

    for issue in issues:
        category = _quality_issue_category(issue)
        if not category:
            continue
        reasons.append(_quality_issue_reason(issue))
        if category in {"knowledge_points_missing"}:
            add_target("knowledge_organization")
            add_target("course_planning")
        elif category == "course_path_unreasonable":
            add_target("course_planning")
        elif category in {
            "summary_chapters_too_many",
            "chapter_content_too_thin",
            "difficulty_mismatch",
        }:
            if category == "difficulty_mismatch":
                add_target("course_planning")
            summary_targets = _summary_chapter_targets(chapter_contents)
            add_action(
                agent="course_content",
                action="expand_summary_chapters",
                target_chapters=summary_targets,
                requirements=[
                    "扩展为完整正文",
                    "补充代码示例或可执行示例",
                    "补充实操任务",
                    "补充检查问题",
                    "匹配用户期望难度",
                ],
            )
        elif category in {"assessment_coverage_insufficient", "practice_tasks_missing"}:
            add_action(
                agent="practice_test",
                action="regenerate_assessment",
                target_chapters=_full_chapter_targets(chapter_contents),
                requirements=[
                    "覆盖所有完整章节",
                    "每个完整章节包含选择题、简答题和实操任务",
                    "输出真实 assessment_coverage",
                ],
            )
        elif category == "schema_validation_failed":
            add_target(_schema_issue_target_agent(issue))
        elif category == "quality_audit_schema_failed":
            add_target("quality_audit")

    if counts["summary"] >= 3 and counts["full"] < PROJECT_FAST_FULL_CHAPTERS:
        add_action(
            agent="course_content",
            action="expand_summary_chapters",
            target_chapters=_summary_chapter_targets(chapter_contents),
            requirements=[
                "将项目关键路径摘要章节扩展为完整正文",
                "补齐案例、实操和验收标准",
            ],
        )
        reasons.append("摘要章节过多，完整正文不足。")
    if coverage["full_chapters"] and coverage["covered_chapters"] < coverage["full_chapters"]:
        add_action(
            agent="practice_test",
            action="regenerate_assessment",
            target_chapters=_full_chapter_targets(chapter_contents),
            requirements=[
                "为每个完整章节生成测评",
                "更新 covered_chapters 至 full_chapters",
            ],
        )
        reasons.append("练习测评未覆盖所有完整章节。")

    actions = list(action_map.values())
    actionable_agents = {action["agent"] for action in actions}
    should_retry = bool(actions) and bool(actionable_agents & {"course_content", "practice_test"})
    stop_reason = "" if should_retry else "no_actionable_correction_route"
    return {
        "revision_round": revision_round,
        "should_retry": should_retry,
        "stop_reason": stop_reason,
        "target_agents": target_agents,
        "correction_reason": "；".join(_dedupe(reasons)) or "质量审核未通过，需要进行一次受控修正。",
        "actions": actions,
        "expected_change": {
            "min_full_chapters": min(
                PROJECT_FAST_FULL_CHAPTERS,
                counts["full"] + max(0, min(counts["summary"], PROJECT_FAST_FULL_CHAPTERS)),
            ),
            "assessment_coverage_required": any(
                action["agent"] == "practice_test" for action in actions
            ),
            "risk_level_should_not_be_high": True,
        },
        "safety": {
            "max_revision_rounds": MAX_REVISION_ROUNDS,
            "stop_if_same_high_risk_issue_repeats": True,
            "stop_if_no_content_changed": True,
            "quality_correction_must_change_data": True,
            "rejected_course_can_start_learning": False,
        },
    }


def _quality_issue_category(issue: dict[str, Any]) -> str:
    issue_type = str(issue.get("issue_type") or issue.get("issueType") or "").strip().lower()
    blob = " ".join(
        str(issue.get(key) or "")
        for key in ("issue_type", "issueType", "description", "suggestion", "evidence", "location")
    ).lower()
    if issue_type in {"missing_key_point", "knowledge_points_missing"}:
        return "knowledge_points_missing"
    if issue_type in {"course_path_unreasonable"}:
        return "course_path_unreasonable"
    if issue_type in {"summary_chapters_too_many", "project_full_chapters_insufficient"}:
        return "summary_chapters_too_many"
    if issue_type in {"thin_content", "chapter_content_too_thin"} and "assessment" not in blob:
        return "chapter_content_too_thin"
    if issue_type == "difficulty_mismatch":
        return "difficulty_mismatch"
    if issue_type in {
        "assessment_coverage_incomplete",
        "practice_only_covers_first_chapter",
        "assessment_misalignment",
    }:
        return "assessment_coverage_insufficient"
    if issue_type in {"practice_tasks_missing"} or "实操任务" in blob and "不足" in blob:
        return "practice_tasks_missing"
    if issue_type in {"quality_audit_schema_failed"}:
        return "quality_audit_schema_failed"
    if issue_type in {"schema_validation_failed"} or "schema" in blob:
        return "schema_validation_failed"
    if "摘要章节过多" in blob:
        return "summary_chapters_too_many"
    if "练习覆盖不足" in blob or "测评覆盖不足" in blob:
        return "assessment_coverage_insufficient"
    if "难度不匹配" in blob:
        return "difficulty_mismatch"
    if "内容太薄" in blob or "正文太薄" in blob:
        return "chapter_content_too_thin"
    return ""


def _quality_issue_reason(issue: dict[str, Any]) -> str:
    return str(
        issue.get("description")
        or issue.get("issue_type")
        or issue.get("issueType")
        or "质量审核发现问题"
    )


def _schema_issue_target_agent(issue: dict[str, Any]) -> str:
    location = str(issue.get("location") or issue.get("description") or "").lower()
    if "assessment" in location or "practice" in location:
        return "practice_test"
    if "quality" in location or "audit" in location:
        return "quality_audit"
    if "course_content" in location or "chapter" in location or "content" in location:
        return "course_content"
    return "course_content"


def _summary_chapter_targets(chapter_contents: list[dict[str, Any]]) -> list[Any]:
    targets: list[Any] = []
    for content in chapter_contents:
        if content.get("content_type") != "summary":
            continue
        targets.append(content.get("order") or content.get("chapter_id") or content.get("chapter_title"))
        if len(targets) >= PROJECT_FAST_FULL_CHAPTERS:
            break
    return targets


def _full_chapter_targets(chapter_contents: list[dict[str, Any]]) -> list[Any]:
    targets: list[Any] = []
    for content in chapter_contents:
        if content.get("content_type") == "summary":
            continue
        targets.append(content.get("order") or content.get("chapter_id") or content.get("chapter_title"))
    return targets


def _plan_has_action(plan: dict[str, Any], *, agent: str) -> bool:
    return any(
        isinstance(action, dict) and action.get("agent") == agent
        for action in plan.get("actions") or []
    )


def _quality_correction_snapshot(
    *,
    context: dict[str, Any],
    audit: dict[str, Any],
    review_status: str,
) -> dict[str, Any]:
    course_generation = context.get("course_generation") or {}
    chapter_contents = [
        item
        for item in course_generation.get("chapter_contents") or []
        if isinstance(item, dict)
    ]
    counts = _chapter_content_counts(chapter_contents)
    coverage = _assessment_coverage_from_context(context)
    return {
        "full_chapters": counts["full"],
        "summary_chapters": counts["summary"],
        "assessment_coverage": coverage,
        "content_hash": _stable_hash(chapter_contents),
        "review_status": review_status,
        "risk_level": str(audit.get("risk_level") or ""),
    }


def _stable_hash(value: Any) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _same_high_risk_issue_repeats(
    before_audit: dict[str, Any],
    after_audit: dict[str, Any],
) -> bool:
    before = _high_risk_issue_keys(before_audit)
    after = _high_risk_issue_keys(after_audit)
    return bool(before and before & after)


def _high_risk_issue_keys(audit: dict[str, Any]) -> set[str]:
    keys: set[str] = set()
    for issue in audit.get("issues") or []:
        if not isinstance(issue, dict):
            continue
        severity = str(issue.get("severity") or "").strip().lower()
        requires = bool(issue.get("requires_regeneration") or issue.get("requiresRegeneration"))
        if severity != "high" and not requires:
            continue
        issue_type = str(issue.get("issue_type") or issue.get("issueType") or "").strip()
        location = str(issue.get("location") or "").strip()
        keys.add(f"{issue_type}:{location}")
    return keys


def _quality_correction_status(
    *,
    plan: dict[str, Any],
    data_changed: bool,
    final_review_status: str,
    final_risk_level: str,
    repeated_high_issue: bool,
    delivered_content: bool = False,
) -> str:
    if not plan.get("should_retry"):
        return "skipped"
    if not data_changed:
        return "skipped"
    rejected_high = (
        final_review_status == "rejected" and str(final_risk_level).lower() == "high"
    )
    if rejected_high and delivered_content:
        # Residual high-risk with delivered content -> partial delivery + gaps,
        # not a whole-course failure.
        return "partial"
    if repeated_high_issue and final_review_status == "rejected":
        return "failed"
    if rejected_high:
        return "partial"
    return "success"


def _quality_correction_failure_reason(
    *,
    status: str,
    plan: dict[str, Any],
    data_changed: bool,
    repeated_high_issue: bool,
    final_review_status: str,
    final_risk_level: str,
    delivered_content: bool = False,
) -> str:
    if status == "skipped":
        if plan.get("should_retry") and not data_changed:
            return "质量修正没有产生实际内容或测评变更，已跳过。"
        return str(plan.get("stop_reason") or "未满足自动修正条件。")
    if status == "success":
        return ""
    if not data_changed:
        return "质量修正未实际改变课程内容或测评覆盖。"
    if repeated_high_issue:
        if delivered_content:
            return "修正前后仍存在相同高风险问题；已通过审计的内容已部分交付并标记知识缺口，已停止自动重试。"
        return "修正前后仍出现相同高风险问题，已停止自动重试。"
    if final_review_status == "rejected" and str(final_risk_level).lower() == "high":
        if delivered_content:
            return "修正后仍存在残留高风险/知识不足内容；通过审计的内容已正常交付并标记知识缺口。"
        return "修正后课程仍为 rejected/high 且无已交付内容，需要人工查看审核 issue 后处理。"
    return ""


def _quality_correction_summary(
    *,
    status: str,
    expanded_chapters: int,
    regenerated_assessments: bool,
    coverage: dict[str, int],
    failure_reason: str,
) -> str:
    if status == "skipped":
        return f"质量修正已跳过：{failure_reason}"
    prefix = {
        "success": "质量修正已完成",
        "partial": "质量修正部分完成",
        "failed": "质量修正未完成",
    }.get(status, "质量修正已处理")
    detail = (
        f"扩展章节 {expanded_chapters} 个，"
        f"重建测评={'是' if regenerated_assessments else '否'}，"
        f"测评覆盖 {coverage.get('covered_chapters', 0)}/{coverage.get('full_chapters', 0)} 个完整章节。"
    )
    if failure_reason:
        return f"{prefix}：{detail}失败原因：{failure_reason}"
    return f"{prefix}：{detail}"


def _expand_summary_chapters_for_quality(
    *,
    course: Course,
    chapter_contents: list[dict[str, Any]],
    diagnosis: dict[str, Any],
    target_full_chapters: int,
) -> list[dict[str, Any]]:
    full_count = _chapter_content_counts(chapter_contents)["full"]
    if full_count >= target_full_chapters:
        return []

    agent = CourseContentAgent()
    expanded: list[dict[str, Any]] = []
    for content in chapter_contents:
        if full_count >= target_full_chapters:
            break
        if content.get("content_type") != "summary":
            continue
        payload = {
            "course_title": course.title,
            "module_title": str(content.get("module_title") or "课程模块"),
            "chapter_title": str(content.get("chapter_title") or "章节内容"),
            "chapter_goal": str(content.get("chapter_goal") or "完成本章学习目标"),
            "key_points": _string_list(content.get("key_points")) or [course.topic or course.title],
            "difficulty": str(content.get("difficulty") or course.difficulty or "中级"),
            "profile_diagnosis_result": diagnosis,
            "content_type": "full",
            "lecture_note_requirements": content.get("lecture_note_requirements") or [],
            "slide_requirements": content.get("slide_requirements") or [],
            "hands_on_requirements": content.get("hands_on_requirements") or [],
            "tiered_practice_requirements": content.get("tiered_practice_requirements") or [],
            "quiz_requirements": content.get("quiz_requirements") or [],
            "expected_deliverable": content.get("expected_deliverable") or "",
            "acceptance_criteria": content.get("acceptance_criteria") or [],
        }
        replacement = agent.generate(payload)
        replacement.update(
            {
                "chapter_id": content.get("chapter_id"),
                "order": content.get("order"),
                "module_index": content.get("module_index"),
                "chapter_index": content.get("chapter_index"),
                "module_title": content.get("module_title"),
                "chapter_goal": content.get("chapter_goal"),
                "key_points": content.get("key_points"),
                "estimated_minutes": content.get("estimated_minutes"),
                "generation_mode": content.get("generation_mode") or "project_fast",
            }
        )
        content.clear()
        content.update(replacement)
        full_count += 1
        expanded.append(
            {
                "chapter_id": content.get("chapter_id"),
                "order": content.get("order"),
                "chapter_title": content.get("chapter_title"),
            }
        )
    return expanded


def _sync_content_slides(
    db: Session,
    *,
    course: Course,
    chapter_contents: list[dict[str, Any]],
) -> None:
    slides = db.scalars(
        select(CourseSlide)
        .where(CourseSlide.course_id == course.id)
        .order_by(CourseSlide.slide_no)
    ).all()
    content_by_order = {
        _safe_int(content.get("order"), index): content
        for index, content in enumerate(chapter_contents, start=1)
    }
    content_slides = [
        slide for slide in slides if _slide_content_order(slide) in content_by_order
    ]
    if len(content_slides) > len(content_by_order):
        for slide in slides:
            db.delete(slide)
        db.flush()
        db.add_all(
            _build_course_slides(
                course=course,
                planning={},
                summary=course.summary or "",
                chapter_contents=chapter_contents,
                is_preview=False,
            )
        )
        db.flush()
        return

    for slide in content_slides:
        content = content_by_order[_slide_content_order(slide)]
        slide.title = str(content.get("chapter_title") or slide.title)
        slide.content_md = _chapter_content_markdown(content)
        slide.content_html = _chapter_content_html(content)
        slide.layout_type = "content"
        slide.used_chunk_ids = _slide_used_chunk_ids(
            content,
            fallback_order=_slide_content_order(slide),
        )
    db.flush()


def _slide_content_order(slide: CourseSlide) -> int:
    chunk_ids = slide.used_chunk_ids if isinstance(slide.used_chunk_ids, list) else []
    for chunk_id in chunk_ids:
        text = str(chunk_id)
        if text.startswith("chapter-order:"):
            return _safe_int(text.split(":", 1)[1], 0)
        parsed = _safe_int(text, 0)
        if parsed > 0:
            return parsed
    return 0


def _assessment_coverage_from_context(context: dict[str, Any]) -> dict[str, int]:
    practice_test = context.get("practice_test") or {}
    coverage = (
        practice_test.get("assessment_coverage")
        if isinstance(practice_test, dict)
        else None
    )
    if not isinstance(coverage, dict):
        assessment = practice_test.get("assessment") if isinstance(practice_test, dict) else {}
        coverage = assessment.get("assessment_coverage") if isinstance(assessment, dict) else None
    if isinstance(coverage, dict):
        return {
            "full_chapters": _safe_int(coverage.get("full_chapters"), 0),
            "covered_chapters": _safe_int(coverage.get("covered_chapters"), 0),
            "summary_chapters": _safe_int(coverage.get("summary_chapters"), 0),
        }
    return {"full_chapters": 0, "covered_chapters": 0, "summary_chapters": 0}


def _assessment_coverage_is_incomplete(context: dict[str, Any]) -> bool:
    coverage = _assessment_coverage_from_context(context)
    return bool(coverage["full_chapters"] and coverage["covered_chapters"] < coverage["full_chapters"])


def _quality_gate(*, review_status: str, risk_level: str) -> dict[str, Any]:
    normalized_status = str(review_status or "").strip().lower()
    normalized_risk = str(risk_level or "").strip().lower()
    if normalized_status == "rejected" or normalized_risk == "high":
        return {
            "quality_status": "rejected",
            "quality_risk_level": "high",
            "quality_message": QUALITY_REJECTED_MESSAGE,
            "can_start_learning": False,
        }
    if normalized_status == "warning" or normalized_risk == "medium":
        return {
            "quality_status": "warning",
            "quality_risk_level": normalized_risk or "medium",
            "quality_message": QUALITY_WARNING_MESSAGE,
            "can_start_learning": True,
        }
    return {
        "quality_status": "passed",
        "quality_risk_level": normalized_risk or "low",
        "quality_message": QUALITY_PASSED_MESSAGE,
        "can_start_learning": True,
    }


def _chapter_has_delivered_page_content(content: dict[str, Any]) -> bool:
    """A chapter counts as delivered when it carries published page content.

    A wholely knowledge-insufficient chapter that produced no pages counts as
    NOT delivered (page_count == 0). A chapter with at least one page — even if
    it still reports residual gaps — is delivered content.
    """
    page_generation = content.get("page_generation")
    if isinstance(page_generation, dict):
        if _safe_int(page_generation.get("page_count"), 0) > 0:
            return True
    pages = content.get("pages")
    if isinstance(pages, list) and pages:
        return True
    return False


def _delivered_content_exists(context: dict[str, Any]) -> bool:
    """Return True when chapter_contents contains at least one delivered chapter.

    Deliverable content means published page content. A knowledge_insufficient
    chapter with no pages is NOT delivered.
    """
    generation = context.get("course_generation")
    if not isinstance(generation, dict):
        return False
    contents = generation.get("chapter_contents")
    if not isinstance(contents, list):
        return False
    for content in contents:
        if isinstance(content, dict) and _chapter_has_delivered_page_content(content):
            return True
    return False


def _knowledge_gap_summary_from_context(
    context: dict[str, Any],
    *,
    blocks_learning: bool,
) -> dict[str, Any]:
    """Deterministic knowledge-gap summary surfaced on the task read contract.

    - searched_topics   : topics actually searched (from retrieval receipts).
    - supported_topics  : titles of delivered chapters (with page content).
    - missing_topics    : titles/goals of knowledge-insufficient chapters plus
                          retrieval `missing_points`.
    - retrieved_evidence_count : number of retrieved knowledge chunks.
    """
    retrieval = (
        context.get("retrieval") if isinstance(context.get("retrieval"), dict) else {}
    )
    retrieved_chunks = [
        chunk
        for chunk in retrieval.get("retrieved_chunks") or []
        if isinstance(chunk, dict)
    ]

    searched_topics = list(
        dict.fromkeys(
            _string_list(retrieval.get("searched_topics"))
            or _string_list(retrieval.get("searched_keywords"))
        )
    )
    if not searched_topics:
        searched_topics = list(
            dict.fromkeys(
                [
                    *_string_list(retrieval.get("supported_required_points")),
                    *_string_list(retrieval.get("missing_required_points")),
                ]
            )
        )

    generation = context.get("course_generation")
    contents: list[dict[str, Any]] = []
    if isinstance(generation, dict) and isinstance(
        generation.get("chapter_contents"), list
    ):
        contents = [
            content
            for content in generation["chapter_contents"]
            if isinstance(content, dict)
        ]

    supported_topics = [
        str(content.get("chapter_title")).strip()
        for content in contents
        if str(content.get("chapter_title") or "").strip()
        and _chapter_has_delivered_page_content(content)
    ]
    missing_topics = [
        str(content.get("chapter_title") or content.get("chapter_goal") or "").strip()
        for content in contents
        if content.get("knowledge_insufficient") is True
        and str(content.get("chapter_title") or content.get("chapter_goal") or "").strip()
    ]
    missing_topics.extend(_string_list(retrieval.get("missing_points")))

    return {
        "blocks_learning": bool(blocks_learning),
        "searched_topics": searched_topics,
        "supported_topics": list(dict.fromkeys(supported_topics)),
        "missing_topics": list(dict.fromkeys(missing_topics)),
        "retrieved_evidence_count": len(retrieved_chunks),
    }


def _require_generated_course(db: Session, task: GenerationTask) -> Course:
    if task.result_course_id is None:
        raise ValueError("课程尚未生成")
    course = db.get(Course, task.result_course_id)
    if course is None:
        raise ValueError(f"Course {task.result_course_id} does not exist")
    return course


def _course_from_generation_context(
    db: Session | None = None,
    *,
    task: GenerationTask,
    goal: LearningGoal,
    context: dict[str, Any],
) -> Course:
    generation = context.get("course_generation")
    blueprint = (
        generation.get("course_blueprint")
        if isinstance(generation, dict)
        and isinstance(generation.get("course_blueprint"), dict)
        else {}
    )
    metadata = metadata_from_task(task)
    is_formal_rag = _is_formal_rag_task(task=task, goal=goal)
    initial_status = (
        "draft"
        if metadata["course_variant"] in {PREVIEW_VARIANT, PERSONAL_VARIANT}
        or is_formal_rag
        else str(blueprint.get("status") or "published")
    )
    if is_formal_rag and context.get("_strict_formal_execution") is True:
        if db is None:
            raise ValueError("strict_formal_course_shell_requires_session")
        from app.services.formal_generation_service import (
            resolve_formal_generation_course_shell,
        )

        # Reuse only the server-created, target-bound draft shell.  The
        # request/LLM output supplies display fields, never course ownership,
        # scope, or knowledge authority.
        course = resolve_formal_generation_course_shell(
            db,
            task=task,
            reservation_id=context.get("_formal_reservation_id"),
            persona=context.get("_formal_persona"),
            target_context=context.get("_formal_generation_target"),
        )
        course.title = str(blueprint.get("title") or _topic(goal))
        course.domain = str(blueprint.get("domain") or goal.domain or "general")
        course.topic = str(blueprint.get("topic") or _topic(goal))
        course.difficulty = str(blueprint.get("difficulty") or _difficulty(goal))
        course.summary = str(blueprint.get("summary") or "")
        course.target_level = str(
            blueprint.get("target_level") or goal.target_depth or ""
        )
        course.review_status = (
            str(blueprint["review_status"])
            if blueprint.get("review_status") is not None
            else None
        )
        course.status = "draft"
        return course
    return Course(
        user_id=task.user_id,
        generation_task_id=task.id,
        title=str(blueprint.get("title") or _topic(goal)),
        domain=str(blueprint.get("domain") or goal.domain or "通用学习"),
        topic=str(blueprint.get("topic") or _topic(goal)),
        difficulty=str(blueprint.get("difficulty") or _difficulty(goal)),
        summary=str(blueprint.get("summary") or ""),
        target_level=str(blueprint.get("target_level") or goal.target_depth or ""),
        status=initial_status,
        review_status=(
            str(blueprint["review_status"])
            if blueprint.get("review_status") is not None
            else None
        ),
    )


def _stage_input(
    *,
    task: GenerationTask,
    goal: LearningGoal,
    context: dict[str, Any],
) -> dict[str, Any]:
    return {
        "task_id": task.id,
        "learning_goal_id": goal.id,
        "raw_input": goal.raw_input,
        "known_context_keys": list(context.keys()),
    }


def _stage_summary(stage_key: str, output: dict[str, Any]) -> str:
    if stage_key == "target_recognition":
        return f"已识别学习主题：{output.get('topic') or '个性化学习主题'}。"
    if stage_key == "diagnosis":
        profile_summary = output.get("profile_summary") if isinstance(output.get("profile_summary"), dict) else {}
        weak_points = profile_summary.get("weak_points") or output.get("weaknesses") or []
        weakness_text = f"，短板：{'、'.join(weak_points[:3])}" if weak_points else ""
        return (
            f"已完成画像诊断：当前基础为"
            f"{profile_summary.get('current_level') or output.get('baseline_level') or output.get('current_level') or '入门基础'}"
            f"，推荐难度为{profile_summary.get('recommended_difficulty') or output.get('recommended_difficulty') or '入门到中级'}"
            f"{weakness_text}。"
        )
    if stage_key == "retrieval":
        chunk_count = len(output.get("retrieved_chunks") or [])
        if output.get("knowledge_insufficient"):
            return f"Markdown 知识库依据不足，已标记 {len(output.get('missing_points') or [])} 个缺失点。"
        return (
            f"已从 Markdown 知识库检索 {chunk_count} 个片段，"
            f"整理 {len(output.get('knowledge_points') or [])} 个候选知识点。"
        )
    if stage_key == "planning":
        return f"已规划 {len(output.get('modules') or [])} 个课程模块。"
    if stage_key == "course_generation":
        counts = _chapter_content_counts(output.get("chapter_contents"))
        variant_label = {
            PREVIEW_VARIANT: "预览版",
            PERSONAL_VARIANT: "个人学习课程",
        }.get(output.get("course_variant"), "正式课程")
        return (
            f"已生成{variant_label} {output.get('course_id')}，包含 {output.get('slides_count')} 页课件、"
            f"{counts['full']} 章完整正文、{counts['summary']} 章摘要。"
        )
    if stage_key == "practice_test":
        coverage = output.get("assessment_coverage") if isinstance(output.get("assessment_coverage"), dict) else {}
        if coverage:
            return (
                f"已生成实操指南和 {len(output.get('test_item_ids') or [])} 道测评题，"
                f"覆盖 {coverage.get('covered_chapters')}/{coverage.get('full_chapters')} 个完整章节。"
            )
        return f"已生成实操指南和 {len(output.get('test_item_ids') or [])} 道测评题。"
    if stage_key == "review":
        return _review_stage_summary(output)
    if stage_key == "decision":
        arbitration = (
            output.get("arbitration")
            if isinstance(output.get("arbitration"), dict)
            else {}
        )
        return (
            "决策 Agent 仲裁："
            f"{arbitration.get('action_label') or arbitration.get('final_action') or '已形成结论'}。"
            f"{arbitration.get('reason') or ''}"
        ).strip()
    return "阶段处理完成。"


def _agent_meta(
    *,
    stage_key: str,
    input_data: dict[str, Any] | None,
    output: dict[str, Any],
    started_at: datetime | None,
    ended_at: datetime | None,
    llm_traces: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    reuse_meta = output.get("_reuse_meta")
    if isinstance(reuse_meta, Mapping):
        return _reused_agent_meta(
            stage_key=stage_key,
            input_data=input_data,
            output=output,
            started_at=started_at,
            ended_at=ended_at,
            reuse_meta=reuse_meta,
        )

    fallback_used = _stage_fallback_used(stage_key, output)
    source = _stage_source(stage_key, output, fallback_used=fallback_used)
    trace_meta = _aggregate_llm_traces(llm_traces or [])
    if _review_final_llm_audit_trace_complete(
        stage_key=stage_key,
        output=output,
        traces=llm_traces or [],
    ):
        trace_meta = {
            **trace_meta,
            "partial_recovered": (
                trace_meta["partial_recovered"] or trace_meta["partial_output"]
            ),
            "output_complete": True,
        }
    provider = str(trace_meta["provider"] or "")
    model = str(trace_meta["model"] or "")
    stage_code = canonical_stage_code(stage_key)
    normalized_source = _contract_source(stage_code, source, fallback_used)
    llm_evidence_complete = (
        trace_meta["attempt_count"] > 0
        and bool(provider)
        and bool(model)
        and trace_meta["output_complete"] is True
    )
    unproven_llm = normalized_source == "llm" and not llm_evidence_complete
    if unproven_llm:
        normalized_source = "unknown"
    effective_fallback_used = normalized_source == "rule_fallback"
    if normalized_source == "rule_fallback" and not provider and not model:
        provider, model = _llm_model_info()
    if normalized_source not in {"llm", "rule_fallback"}:
        provider = ""
        model = ""
    unresolved_provider_output = (
        trace_meta["attempt_count"] > 0
        and trace_meta["output_complete"] is not True
        and normalized_source != "rule_fallback"
    )
    return {
        "contract_version": CONTRACT_VERSION,
        "stage_code": stage_code,
        "agent_name": _agent_technical_name(stage_code),
        "display_name": stage_display_name(stage_code),
        "source": normalized_source,
        "execution_mode": "live",
        "fallback_used": effective_fallback_used,
        "fallback_reason": (
            _fallback_reason(output) or "rule_fallback"
            if effective_fallback_used
            else ""
        ),
        "input_summary": _summarize_stage_input(input_data),
        "output_summary": _summarize_stage_output(stage_key, output),
        "error_message": _error_message(output) if effective_fallback_used else "",
        "model_provider": provider,
        "model_name": model,
        "duration_ms": _duration_ms(started_at, ended_at),
        "attempt_count": trace_meta["attempt_count"],
        "retry_count": trace_meta["retry_count"],
        "repair_count": trace_meta["repair_count"],
        "local_repair_count": trace_meta["local_repair_count"],
        "partial_output": trace_meta["partial_output"],
        "partial_recovered": trace_meta["partial_recovered"],
        "output_complete": (
            trace_meta["output_complete"]
            if normalized_source == "llm"
            else False
            if (
                unproven_llm
                or normalized_source == "unknown"
                or unresolved_provider_output
            )
            else True
        ),
        # Deliberately usage-only, one entry per physical transport attempt.
        # No prompt, output, endpoint, headers, or Provider response body is
        # persisted here.  The formal coordinator uses this safe ledger to
        # prove a price calculation before it can seal an acceptance run.
        "formal_usage_traces": trace_meta["formal_usage_traces"],
        "usage_complete": trace_meta["usage_complete"],
        "input_tokens": trace_meta["input_tokens"],
        "output_tokens": trace_meta["output_tokens"],
        "total_tokens": trace_meta["total_tokens"],
        "validation_observability": trace_meta["validation_observability"],
        "contributes_to_result": stage_code in REQUIRED_LLM_STAGES,
        "synthetic_trace": False,
    }


def _reused_agent_meta(
    *,
    stage_key: str,
    input_data: dict[str, Any] | None,
    output: dict[str, Any],
    started_at: datetime | None,
    ended_at: datetime | None,
    reuse_meta: Mapping[str, Any],
) -> dict[str, Any]:
    stage_code = canonical_stage_code(stage_key)
    origin_task_id = _positive_metadata_int(reuse_meta.get("origin_task_id"))
    origin_source = _trusted_content_source(reuse_meta.get("origin_source"))
    origin_hash = _trusted_sha256(reuse_meta.get("origin_content_sha256"))
    provenance_complete = (
        reuse_meta.get("contract_version") == CONTRACT_VERSION
        and reuse_meta.get("output_complete") is True
        and origin_task_id is not None
        and origin_hash is not None
        and origin_source is not None
    )
    raw_stage_source = str(reuse_meta.get("origin_stage_source") or "").strip().lower()
    expected_stage_source = _stage_source_for_origin(origin_source or "unknown")
    if origin_source == "unknown" and raw_stage_source == "deterministic":
        normalized_source = "deterministic"
    elif raw_stage_source == expected_stage_source:
        normalized_source = expected_stage_source
    else:
        normalized_source = "unknown"
    if not provenance_complete:
        normalized_source = "unknown"

    fallback_used = normalized_source == "rule_fallback"
    return {
        "contract_version": CONTRACT_VERSION,
        "stage_code": stage_code,
        "agent_name": _agent_technical_name(stage_code),
        "display_name": stage_display_name(stage_code),
        "source": normalized_source,
        "execution_mode": "reused",
        "fallback_used": fallback_used,
        "fallback_reason": (
            str(reuse_meta.get("fallback_reason") or "")
            if fallback_used
            else ""
        ),
        "input_summary": _summarize_stage_input(input_data),
        "output_summary": _summarize_stage_output(stage_key, output),
        "error_message": "",
        "model_provider": "",
        "model_name": "",
        "duration_ms": _duration_ms(started_at, ended_at),
        "attempt_count": 0,
        "retry_count": 0,
        "repair_count": 0,
        "partial_output": False,
        "partial_recovered": False,
        "output_complete": provenance_complete,
        "formal_usage_traces": [],
        "usage_complete": False,
        "input_tokens": None,
        "output_tokens": None,
        "total_tokens": None,
        "contributes_to_result": stage_code in REQUIRED_LLM_STAGES,
        "synthetic_trace": (
            reuse_meta.get("synthetic_trace") is True
            or origin_source == "seed"
        ),
        "origin_task_id": origin_task_id,
        "origin_source": origin_source,
        "origin_content_sha256": origin_hash,
    }


def _aggregate_llm_traces(traces: list[dict[str, Any]]) -> dict[str, Any]:
    provider = ""
    model = ""
    for trace in traces:
        if trace.get("provider"):
            provider = str(trace["provider"])
        if trace.get("model"):
            model = str(trace["model"])
    effective_completion: list[bool] = []
    for index, trace in enumerate(traces):
        complete = bool(trace.get("output_complete"))
        if not complete and index + 1 < len(traces):
            repair_trace = traces[index + 1]
            complete = (
                int(repair_trace.get("repair_count") or 0) > 0
                and bool(repair_trace.get("output_complete"))
            )
        effective_completion.append(complete)
    formal_usage_traces = _formal_usage_traces(traces)
    usage_complete = bool(formal_usage_traces) and all(
        item["usage_complete"] is True for item in formal_usage_traces
    )
    return {
        "provider": provider,
        "model": model,
        "attempt_count": sum(max(0, int(item.get("attempt_count") or 0)) for item in traces),
        "retry_count": sum(max(0, int(item.get("retry_count") or 0)) for item in traces),
        "repair_count": sum(max(0, int(item.get("repair_count") or 0)) for item in traces),
        "local_repair_count": sum(
            max(0, int(item.get("local_repair_count") or 0)) for item in traces
        ),
        "partial_output": any(bool(item.get("partial_output")) for item in traces),
        "partial_recovered": any(bool(item.get("partial_recovered")) for item in traces),
        "output_complete": bool(traces) and all(effective_completion),
        "formal_usage_traces": formal_usage_traces,
        "usage_complete": usage_complete,
        "input_tokens": (
            sum(int(item["input_tokens"]) for item in formal_usage_traces)
            if usage_complete
            else None
        ),
        "output_tokens": (
            sum(int(item["output_tokens"]) for item in formal_usage_traces)
            if usage_complete
            else None
        ),
        "total_tokens": (
            sum(int(item["total_tokens"]) for item in formal_usage_traces)
            if usage_complete
            else None
        ),
        "validation_observability": _validation_observability_from_traces(traces),
    }


def _formal_usage_traces(
    traces: Sequence[Mapping[str, Any]],
) -> list[dict[str, int | bool | None]]:
    """Return safe token envelopes for actual provider dispatches only."""

    safe: list[dict[str, int | bool | None]] = []
    for trace in traces:
        attempts = _safe_usage_integer(trace.get("attempt_count"))
        if attempts is None or attempts < 1:
            continue
        input_tokens = _safe_usage_integer(trace.get("input_tokens"))
        output_tokens = _safe_usage_integer(trace.get("output_tokens"))
        total_tokens = _safe_usage_integer(trace.get("total_tokens"))
        complete = bool(trace.get("usage_complete") is True)
        # Preserve a malformed/missing value as None rather than silently
        # normalising it to zero; formal cost accounting then rejects it.
        if (
            input_tokens is None
            or output_tokens is None
            or total_tokens is None
            or total_tokens != input_tokens + output_tokens
        ):
            complete = False
        safe.append(
            {
                "attempt_count": attempts,
                "usage_complete": complete,
                "input_tokens": input_tokens if complete else None,
                "output_tokens": output_tokens if complete else None,
                "total_tokens": total_tokens if complete else None,
            }
        )
    return safe


def _safe_usage_integer(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return None
    return value


def _review_final_llm_audit_trace_complete(
    *,
    stage_key: str,
    output: Mapping[str, Any],
    traces: Sequence[Mapping[str, Any]],
) -> bool:
    if stage_key != "review":
        return False
    audit = output.get("audit") if isinstance(output.get("audit"), Mapping) else {}
    if _first_nested_source(audit) != "llm" or _is_fallback_output(audit):
        return False
    provider_traces = [
        trace
        for trace in traces
        if int(trace.get("attempt_count") or 0) > 0
    ]
    if not provider_traces:
        return False
    final_trace = provider_traces[-1]
    return (
        bool(final_trace.get("provider"))
        and bool(final_trace.get("model"))
        and final_trace.get("output_complete") is True
    )


def _validation_observability_from_traces(
    traces: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    candidates = [
        (item, item.get("structured_output_metadata"))
        for item in traces
        if isinstance(item.get("structured_output_metadata"), Mapping)
    ]
    if not candidates:
        return {}
    course_validation = _course_validation_observability_from_traces(candidates)
    if course_validation:
        return course_validation
    selected = next(
        (
            metadata
            for _, metadata in reversed(candidates)
            if metadata.get("validation_status") == "failed"
        ),
        candidates[-1][1],
    )
    try:
        return json.loads(
            json.dumps(
                dict(selected),
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
        )
    except (TypeError, ValueError):
        return {}


def _course_validation_observability_from_traces(
    candidates: Sequence[tuple[Mapping[str, Any], Mapping[str, Any]]],
) -> dict[str, Any]:
    course_items = [
        (trace, metadata)
        for trace, metadata in candidates
        if str(metadata.get("contract_version") or "").startswith(
            "phase4.rag.course_content.validation."
        )
    ]
    if not course_items:
        return {}
    primary_metadata, repair_metadata = _select_course_validation_metadata_pair(
        course_items
    )
    primary_validation = _course_validation_record(primary_metadata)
    repair_validation = (
        _course_validation_record(repair_metadata)
        if isinstance(repair_metadata, Mapping)
        else None
    )
    final_validation = repair_validation or primary_validation
    repair_error_delta = (
        _course_repair_error_delta(primary_validation, repair_validation)
        if repair_validation is not None
        else None
    )
    state_source = repair_metadata if isinstance(repair_metadata, Mapping) else primary_metadata
    result = {
        "contract_version": "phase4.rag.course_content.validation.v2",
        "generation_unit_id": _safe_observability_string(
            state_source.get("generation_unit_id")
        ),
        "primary_validation": primary_validation,
        "repair_validation": repair_validation,
        "final_validation": final_validation,
        "repair_error_delta": repair_error_delta,
        "repair_eligible": bool(primary_metadata.get("repair_eligible")),
        "repair_requested": bool(
            primary_metadata.get("repair_requested")
            or state_source.get("repair_requested")
        ),
        "repair_budget_authorized": bool(state_source.get("repair_budget_authorized")),
        "repair_dispatch_attempted": bool(
            state_source.get("repair_dispatch_attempted")
        ),
        "repair_dispatch_observed": bool(state_source.get("repair_dispatch_observed")),
        "repair_response_received": bool(state_source.get("repair_response_received")),
        "repair_response_valid": bool(state_source.get("repair_response_valid")),
        "repair_applied": bool(state_source.get("repair_applied")),
        "repair_invoked": bool(state_source.get("repair_dispatch_observed")),
        "repair_decision_reason": _safe_observability_string(
            state_source.get("repair_decision_reason")
        )
        or "unknown",
    }
    try:
        return json.loads(
            json.dumps(
                result,
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            )
        )
    except (TypeError, ValueError):
        return {}


def _select_course_validation_metadata_pair(
    course_items: Sequence[tuple[Mapping[str, Any], Mapping[str, Any]]],
) -> tuple[Mapping[str, Any], Mapping[str, Any] | None]:
    def generation_unit(metadata: Mapping[str, Any]) -> str:
        return _safe_observability_string(metadata.get("generation_unit_id"))

    def is_repair(trace: Mapping[str, Any]) -> bool:
        return int(trace.get("repair_count") or 0) > 0

    def latest_primary_before(index: int, unit: str) -> Mapping[str, Any] | None:
        for trace, metadata in reversed(course_items[:index]):
            if is_repair(trace):
                continue
            if generation_unit(metadata) == unit:
                return metadata
        return None

    for index in range(len(course_items) - 1, -1, -1):
        trace, metadata = course_items[index]
        if is_repair(trace) and metadata.get("validation_status") == "failed":
            unit = generation_unit(metadata)
            return latest_primary_before(index, unit) or metadata, metadata

    for index in range(len(course_items) - 1, -1, -1):
        trace, metadata = course_items[index]
        if is_repair(trace) or metadata.get("validation_status") != "failed":
            continue
        unit = generation_unit(metadata)
        has_later_repair = any(
            is_repair(later_trace) and generation_unit(later_metadata) == unit
            for later_trace, later_metadata in course_items[index + 1 :]
        )
        if not has_later_repair:
            return metadata, None

    for index in range(len(course_items) - 1, -1, -1):
        trace, metadata = course_items[index]
        if is_repair(trace):
            unit = generation_unit(metadata)
            return latest_primary_before(index, unit) or metadata, metadata

    return course_items[-1][1], None


def _course_validation_record(metadata: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "assistant_content_sha256": _safe_observability_string(
            metadata.get("assistant_content_sha256")
        ),
        "assistant_content_bytes": _safe_non_negative_int(
            metadata.get("assistant_content_bytes")
        ),
        "finish_reason": _safe_observability_string(metadata.get("finish_reason")),
        "validation_status": _safe_observability_string(
            metadata.get("validation_status")
        )
        or "unknown",
        "error_count": _safe_non_negative_int(
            metadata.get("validation_error_count")
        ),
        "error_types": _safe_observability_mapping(
            metadata.get("validation_error_types")
        ),
        "field_paths": _safe_observability_list(
            metadata.get("validation_field_paths")
        ),
        "observed_lengths": _safe_observability_list(
            metadata.get("validation_observed_sizes")
        ),
        "contract_limits": _safe_observability_list(
            metadata.get("validation_contract_limits")
        ),
        "normalizer_transformations": _safe_observability_list(
            metadata.get("normalizer_transformations")
        ),
    }


def _course_repair_error_delta(
    primary_validation: Mapping[str, Any],
    repair_validation: Mapping[str, Any],
) -> dict[str, list[str]]:
    primary_paths = {
        str(path)
        for path in primary_validation.get("field_paths", [])
        if isinstance(path, str) and path
    }
    repair_paths = {
        str(path)
        for path in repair_validation.get("field_paths", [])
        if isinstance(path, str) and path
    }
    return {
        "fixed_field_paths": sorted(primary_paths - repair_paths),
        "persisted_field_paths": sorted(primary_paths & repair_paths),
        "introduced_field_paths": sorted(repair_paths - primary_paths),
    }


def _safe_non_negative_int(value: Any) -> int:
    if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
        return value
    return 0


def _safe_observability_string(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    if re.fullmatch(r"[A-Za-z0-9_.:-]{1,128}", text):
        return text
    return None


def _safe_observability_list(value: Any) -> list[Any]:
    if not isinstance(value, Sequence) or isinstance(value, str | bytes | bytearray):
        return []
    safe: list[Any] = []
    for item in value[:20]:
        if isinstance(item, str):
            text = _safe_observability_string(item)
            if text is not None:
                safe.append(text)
        elif isinstance(item, Mapping):
            safe_item: dict[str, Any] = {}
            for key, nested in item.items():
                safe_key = _safe_observability_string(key)
                if safe_key is None:
                    continue
                if isinstance(nested, int) and not isinstance(nested, bool):
                    safe_item[safe_key] = max(0, nested)
                elif isinstance(nested, str):
                    safe_value = _safe_observability_string(nested)
                    if safe_value is not None:
                        safe_item[safe_key] = safe_value
            if safe_item:
                safe.append(safe_item)
    return safe


def _safe_observability_mapping(value: Any) -> dict[str, int]:
    if not isinstance(value, Mapping):
        return {}
    safe: dict[str, int] = {}
    for key, nested in value.items():
        safe_key = _safe_observability_string(key)
        if (
            safe_key is not None
            and isinstance(nested, int)
            and not isinstance(nested, bool)
            and nested >= 0
        ):
            safe[safe_key] = nested
    return dict(sorted(safe.items()))


@contextmanager
def _generation_budget_context(
    db: Any,
    *,
    task_id: int,
    diagnostic_session: PlanningDiagnosticSession | None = None,
    runtime_guard: GenerationRuntimeGuard | None = None,
):
    settings = get_settings()
    initial_provider_request_count = 0
    initial_model_repair_count = 0
    max_provider_requests = settings.llm_task_max_provider_requests
    max_model_repairs = settings.llm_task_max_model_repairs
    runtime_seconds = (
        min(
            settings.llm_task_max_seconds,
            diagnostic_session.task_timeout_seconds,
        )
        if diagnostic_session is not None
        else settings.llm_task_max_seconds
    )
    reserve_provider_request = None
    reserve_model_repair = None
    if runtime_guard is not None:
        runtime_task = assert_runtime_guard(db, guard=runtime_guard)
        initial_provider_request_count = int(
            runtime_task.provider_request_count or 0
        )
        initial_model_repair_count = int(runtime_task.model_repair_count or 0)
        max_provider_requests = int(
            runtime_task.provider_request_limit
            if runtime_task.provider_request_limit is not None
            else settings.llm_task_max_provider_requests
        )
        max_model_repairs = int(
            runtime_task.model_repair_limit
            if runtime_task.model_repair_limit is not None
            else settings.llm_task_max_model_repairs
        )
        if runtime_task.deadline_at is not None:
            deadline = runtime_task.deadline_at
            if deadline.tzinfo is None:
                deadline = deadline.replace(tzinfo=timezone.utc)
            runtime_seconds = max(
                0.0,
                min(
                    float(runtime_seconds),
                    (deadline - _now()).total_seconds(),
                ),
            )

        def reserve_provider_request() -> int:
            try:
                return reserve_runtime_budget(
                    db,
                    guard=runtime_guard,
                    kind="provider_request",
                )
            except GenerationRuntimeBudgetExceeded as exc:
                raise GenerationBudgetExceeded(str(exc)) from exc

        def reserve_model_repair() -> int:
            try:
                return reserve_runtime_budget(
                    db,
                    guard=runtime_guard,
                    kind="model_repair",
                )
            except GenerationRuntimeBudgetExceeded as exc:
                raise GenerationBudgetExceeded(str(exc)) from exc

        # The snapshot above is guarded, but later stage/finalizer writes each
        # perform their own conditional fence. Release this short transaction
        # so a recovered task whose final stage is already checkpointed does
        # not carry an earlier no-op UPDATE into the final artifact boundary.
        db.commit()

    budget = GenerationBudget(
        max_provider_requests=max_provider_requests,
        max_runtime_seconds=runtime_seconds,
        max_model_repairs=max_model_repairs,
        is_cancelled=lambda: _generation_task_is_cancelled(db, task_id=task_id),
        initial_provider_request_count=initial_provider_request_count,
        initial_model_repair_count=initial_model_repair_count,
        reserve_provider_request=reserve_provider_request,
        reserve_model_repair=reserve_model_repair,
    )
    token = activate_generation_budget(budget)
    try:
        yield budget
    finally:
        try:
            if diagnostic_session is not None:
                diagnostic_session.record_budget_snapshot(
                    task_id=task_id,
                    provider_request_count=budget.provider_request_count,
                )
        finally:
            reset_generation_budget(token)


def _generation_task_is_cancelled(db: Any, *, task_id: int) -> bool:
    if not hasattr(db, "get_bind"):
        return False
    # Cancellation is committed by a separate request/session.  Probe through a
    # fresh session so a long-running worker transaction cannot keep reading an
    # older snapshot (and so the probe never flushes worker-owned changes).
    with Session(bind=db.get_bind(), future=True) as cancellation_probe:
        status = cancellation_probe.scalar(
            select(GenerationTask.status).where(GenerationTask.id == task_id)
        )
    return status == "cancelled"


def _assert_generation_task_running(
    db: Session,
    *,
    task_id: int,
    runtime_guard: GenerationRuntimeGuard | None = None,
) -> None:
    if runtime_guard is not None:
        assert_runtime_guard(db, guard=runtime_guard)
        return
    status = db.scalar(
        select(GenerationTask.status).where(GenerationTask.id == task_id)
    )
    if status != "running":
        raise GenerationCancelled("generation_cancelled")


_SAFE_FALLBACK_FAILURE_REASONS = {
    "provider_disabled",
    "llm_unavailable",
    "llm_timeout",
    "llm_empty_response",
    "llm_invalid_json",
    "schema_validation_failed",
    "decision_missing_required_materials",
    "partial_output_incomplete",
    "grounded_provider_failed",
    "chapter_assessment_failed",
    "chapter_content_failed",
    "quality_correction_failed",
}

_SAFE_GENERATION_FAILURE_MESSAGES = {
    "provider_requests_budget_exceeded",
    "runtime_budget_exceeded",
    "model_repairs_budget_exceeded",
    "provider_requests_budget_conflict",
    "model_repairs_budget_conflict",
    "generation_checkpoint_invalid",
    "generation_checkpoint_conflict",
    "generation_checkpoint_gap",
    "generation_checkpoint_stage_mismatch",
    "generation_checkpoint_contract_mismatch",
    "generation_checkpoint_hash_mismatch",
    "generation_checkpoint_payload_missing",
    "generation_checkpoint_payload_not_serializable",
    "generation_evidence_trace_invalid",
    "generation_final_transaction_requires_a_clean_session",
    "planning_diagnostic_feature_not_allowed",
    "planning_diagnostic_session_invalid",
    "planning_diagnostic_task_session_mismatch",
    "planning_diagnostic_physical_dispatch_cap_exceeded",
    "planning_diagnostic_output_path_forbidden",
    "planning_diagnostic_fixture_too_large",
    "planning_diagnostic_export_failed",
    "planning_diagnostic_observation_failed",
    "planning_diagnostic_reconciliation_failed",
    "planning_diagnostic_failure_not_reproduced",
    "planning_diagnostic_artifact_boundary_failed",
    "planning_diagnostic_diagnosis_dispatch_cap_exceeded",
    "planning_diagnostic_generation_unit_not_allowed",
    "planning_diagnostic_structure_repair_accepted",
    "planning_diagnostic_structure_fallback_observed",
    "planning_stage_audit_scope_mismatch",
    "planning_stage_audit_scope_missing",
    "generation_evidence_trace_missing",
    "grounded_stage_result_invalid",
    "generation_task_missing_after_completion",
    "generation_unit_not_manifested",
    "generation_unit_grounding_projection_changed",
    "planning_structure_invalid",
    "planning_node_selector_invalid",
    "planning_node_stable_id_mismatch",
    "competition_knowledge_authority_binding_invalid",
    "competition_knowledge_authority_drift",
    "competition_planning_canonical_tag_coverage_missing",
    "competition_planning_evidence_receipt_invalid",
    "competition_content_canonical_reference_missing",
    "competition_assessment_canonical_reference_missing",
    "competition_assessment_canonical_tag_coverage_missing",
    "competition_assessment_evidence_receipt_invalid",
    "competition_assessment_provider_fallback",
    "competition_review_provider_fallback",
    "competition_review_not_approved",
    "competition_materialization_package_invalid",
    "competition_multi_agent_schema_invalid",
    "grounded_quality_correction_result_invalid",
    "quality_correction_result_invalid",
    "phase4_rag_planning_output_missing",
    "phase4_rag_content_output_missing",
    "phase4_rag_assessment_output_missing",
    "decision_missing_required_materials",
    "phase4_rag_handout_source_mixed_within_resource",
    "phase4_rag_quality_rejected",
    "phase4_rag_package_same_transaction_read_failed",
    "phase4_rag_package_hash_mismatch",
    "phase4_rag_precommit_connection_mismatch",
    "phase4_rag_package_precommit_read_failed",
    "formal_rag_chapter_count_invalid",
    "practice_selector_ambiguous",
    "assessment_item_ids_not_unique",
    "assessment_item_companion_ambiguous",
    "assessment_dimension_selector_ambiguous",
    "assessment_dimension_item_type_mismatch",
    "practice_companion_ambiguous",
    "phase4_rag_final_artifact_set_invalid",
}


def _new_finalizer_observability_state() -> dict[str, Any]:
    return {
        "last_observed_step": "not_started",
        "last_successful_finalizer_step": "not_started",
        "first_failed_finalizer_step": "",
        "finalizer_started": False,
        "transaction_started": False,
        "transaction_committed": False,
        "transaction_rolled_back": False,
        "package_build_started": False,
        "package_build_completed": False,
        "package_build_failed": False,
        "artifact_write_started": False,
        "artifact_write_count": 0,
        "rollback_completed": False,
    }


def _record_finalizer_step(state: dict[str, Any] | None, step_code: str) -> None:
    if not isinstance(state, dict):
        return
    previous = _safe_finalizer_step_code(str(state.get("last_observed_step") or ""))
    current = _safe_finalizer_step_code(step_code)
    if previous != "not_started":
        state["last_successful_finalizer_step"] = previous
    state["last_observed_step"] = current
    if step_code == "final_transaction_start":
        state["transaction_started"] = True
    elif step_code == "final_transaction_committed":
        state["transaction_committed"] = True


def _record_context_finalizer_step(
    context: Mapping[str, Any],
    step_code: str,
) -> None:
    state = context.get(FINALIZER_OBSERVABILITY_CONTEXT_KEY)
    if isinstance(state, dict):
        _record_finalizer_step(state, step_code)
        if step_code == "phase4_course_shell_create":
            state["artifact_write_started"] = True
            state["artifact_write_count"] = int(
                state.get("artifact_write_count") or 0
            ) + 1


def _record_finalizer_decision_state(
    state: dict[str, Any],
    decision_output: Any,
) -> None:
    decision = decision_output if isinstance(decision_output, Mapping) else {}
    fallback_used = decision.get("fallback_used") is True
    state["decision_terminal_observation"] = {
        "output_present": bool(decision),
        "fallback_used": fallback_used,
        "source_class": _safe_decision_source_class(decision.get("source")),
        "terminal_status": (
            "fallback" if fallback_used else "completed" if decision else "not_observed"
        ),
    }
    state["decision_primary_failed"] = fallback_used
    state["decision_fallback_created"] = fallback_used
    state["decision_stage_terminal_status"] = state[
        "decision_terminal_observation"
    ]["terminal_status"]


def _safe_decision_source_class(value: Any) -> str:
    source = str(value or "").strip().lower()
    if source in {"llm", "rules", "rule_fallback", "fallback", "mock", "seed"}:
        return source
    return "unknown"


def _record_context_package_build_started(context: Mapping[str, Any]) -> None:
    state = context.get(FINALIZER_OBSERVABILITY_CONTEXT_KEY)
    if isinstance(state, dict):
        state["package_build_started"] = True


def _record_context_package_build_completed(context: Mapping[str, Any]) -> None:
    state = context.get(FINALIZER_OBSERVABILITY_CONTEXT_KEY)
    if isinstance(state, dict):
        state["package_build_completed"] = True


def _record_context_quality_gate_observability(
    context: Mapping[str, Any],
    quality: Any,
) -> None:
    """Persist only contract-level quality findings before a rejection rolls back.

    The quality result contains a human-facing message which can include generated
    material.  The finalizer failure record intentionally retains only fixed
    codes and enum values so it remains useful after the transaction is rolled
    back without becoming another provider-output sink.
    """

    state = context.get(FINALIZER_OBSERVABILITY_CONTEXT_KEY)
    if isinstance(state, dict):
        state["quality_gate_observability"] = _safe_quality_gate_observability(
            quality
        )


def _safe_quality_gate_observability(quality: Any) -> dict[str, Any]:
    status = str(getattr(quality, "status", "") or "").strip().lower()
    if status not in {"approved", "warning", "rejected"}:
        status = "unknown"
    quality_gate_version = str(
        getattr(quality, "quality_gate_version", "") or ""
    ).strip()
    if quality_gate_version != PERSONALIZED_RAG_QUALITY_GATE_VERSION:
        quality_gate_version = ""
    return {
        "contract_version": "phase4.rag.quality.observability.v1",
        "quality_gate_version": quality_gate_version,
        "status": status,
        "can_start": getattr(quality, "can_start", None) is True,
        "error_codes": _safe_quality_code_list(
            getattr(quality, "error_codes", ()),
            allowed=SAFE_PHASE4_QUALITY_ERROR_CODES,
            limit=20,
        ),
        "warning_codes": _safe_quality_code_list(
            getattr(quality, "warning_codes", ()),
            allowed=SAFE_PHASE4_QUALITY_WARNING_CODES,
            limit=20,
        ),
        "missing_tags": _safe_quality_code_list(
            getattr(quality, "missing_tags", ()),
            allowed=frozenset(COMMON_RAG_TAGS),
            limit=12,
        ),
        "missing_dimensions": _safe_quality_code_list(
            getattr(quality, "missing_dimensions", ()),
            allowed=frozenset(REQUIRED_ASSESSMENT_DIMENSIONS),
            limit=4,
        ),
    }


def _safe_quality_code_list(
    value: Any,
    *,
    allowed: frozenset[str],
    limit: int,
) -> list[str]:
    if not isinstance(value, Sequence) or isinstance(value, str | bytes | bytearray):
        return []
    result: list[str] = []
    for raw in value:
        code = str(raw or "").strip()
        if code in allowed and code not in result:
            result.append(code)
        if len(result) >= limit:
            break
    return result


def _record_context_package_reference_observations(
    context: Mapping[str, Any],
    observations: Sequence[Mapping[str, Any]],
) -> None:
    state = context.get(FINALIZER_OBSERVABILITY_CONTEXT_KEY)
    if not isinstance(state, dict):
        return
    state["package_reference_observations"] = [
        _safe_package_reference_observation(observation)
        for observation in observations[:20]
    ]
    state["package_reference_observations_truncated"] = len(observations) > 20
    if any(
        str(observation.get("validation_error_type") or "")
        for observation in observations
    ):
        state["package_build_failed"] = True


def _safe_package_reference_observation(
    observation: Mapping[str, Any],
) -> dict[str, Any]:
    string_keys = {
        "contract_version",
        "question_type",
        "direct_source_value_type",
        "direct_validation_reason",
        "companion_source_value_type",
        "companion_validation_reason",
        "selected_source_field",
        "selected_source_reason",
        "selected_source_value_type",
        "selected_raw_type",
        "adapter_reference_answer_type",
        "adapter_action",
        "filter_reason",
        "validation_error_type",
        "validation_field_path",
        "validation_expected_type",
        "validation_actual_type",
    }
    integer_keys = {
        "item_index",
        "direct_source_string_length",
        "direct_source_list_count",
        "direct_source_dict_key_count",
        "companion_source_string_length",
        "companion_source_list_count",
        "companion_source_dict_key_count",
        "selected_source_string_length",
        "selected_source_list_count",
        "selected_source_dict_key_count",
        "selected_string_length",
        "selected_list_count",
        "selected_dict_key_count",
        "adapter_reference_answer_length",
        "validation_observed_length",
        "validation_observed_count",
    }
    boolean_keys = {
        "item_id_present",
        "object_field_names_truncated",
        "normalizer_applied",
        "package_included",
        "package_filtered",
    }
    safe: dict[str, Any] = {
        key: str(observation.get(key) or "")[:160] for key in string_keys
    }
    safe.update(
        {
            key: int(observation.get(key) or 0)
            for key in integer_keys
            if isinstance(observation.get(key), int)
            and not isinstance(observation.get(key), bool)
        }
    )
    safe.update({key: observation.get(key) is True for key in boolean_keys})
    field_names = observation.get("object_field_names")
    safe["object_field_names"] = [
        str(name)
        for name in field_names[:20]
        if isinstance(name, str)
        and re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,79}", name)
    ] if isinstance(field_names, list) else []
    candidates = observation.get("candidate_source_fields_present")
    safe["candidate_source_fields_present"] = {
        key: bool(candidates.get(key))
        for key in ("answer", "reference_answer", "options", "reference_answers")
    } if isinstance(candidates, Mapping) else {}
    return safe


def _record_context_finalizer_validation_error(
    context: Mapping[str, Any],
    exc: ValidationError,
    *,
    contract_version: str,
) -> None:
    state = context.get(FINALIZER_OBSERVABILITY_CONTEXT_KEY)
    if isinstance(state, dict):
        state["validation_error"] = _safe_pydantic_validation_observability(
            exc,
            contract_version=contract_version,
        )


def _finalizer_failure_observability(
    exc: BaseException,
    *,
    safe_error: str,
    state: Mapping[str, Any],
    current_stage: Mapping[str, Any] | None,
) -> dict[str, Any]:
    message = str(exc)
    stage_key = ""
    if isinstance(current_stage, Mapping):
        stage_key = canonical_stage_code(str(current_stage.get("key") or ""))
    result: dict[str, Any] = {
        "contract_version": FINALIZER_OBSERVABILITY_CONTRACT_VERSION,
        "status": "failed",
        "last_observed_step": _safe_finalizer_step_code(
            str(state.get("last_observed_step") or "")
        ),
        "safe_error_code": safe_error,
        "exception_type": _safe_exception_type(exc),
        "exception_message_sha256": hashlib.sha256(
            message.encode("utf-8")
        ).hexdigest(),
        "exception_message_bytes": len(message.encode("utf-8")),
        "last_successful_stage_key": stage_key,
        "post_stage_boundary": stage_key == "decision",
    }
    validation_error = state.get("validation_error")
    if isinstance(validation_error, Mapping):
        result["validation_error"] = dict(validation_error)
    quality_gate_observability = state.get("quality_gate_observability")
    if isinstance(quality_gate_observability, Mapping):
        result["quality_gate_observability"] = dict(quality_gate_observability)
    for key in (
        "finalizer_started",
        "transaction_started",
        "transaction_committed",
        "transaction_rolled_back",
        "package_build_started",
        "package_build_completed",
        "package_build_failed",
        "artifact_write_started",
        "rollback_completed",
        "package_reference_observations_truncated",
        "decision_primary_failed",
        "decision_fallback_created",
    ):
        if isinstance(state.get(key), bool):
            result[key] = state[key]
    for key in (
        "last_successful_finalizer_step",
        "first_failed_finalizer_step",
        "decision_stage_terminal_status",
    ):
        if isinstance(state.get(key), str):
            result[key] = state[key]
    if isinstance(state.get("artifact_write_count"), int):
        result["artifact_write_count"] = state["artifact_write_count"]
    decision_terminal = state.get("decision_terminal_observation")
    if isinstance(decision_terminal, Mapping):
        result["decision_terminal_observation"] = dict(decision_terminal)
    package_observations = state.get("package_reference_observations")
    if isinstance(package_observations, list):
        result["package_reference_observations"] = [
            dict(observation)
            for observation in package_observations
            if isinstance(observation, Mapping)
        ]
    return result


def _safe_exception_type(exc: BaseException) -> str:
    name = type(exc).__name__
    if re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,79}", name):
        return name
    return "Exception"


def _safe_finalizer_step_code(step_code: str) -> str:
    value = str(step_code or "").strip()
    if value in SAFE_FINALIZER_STEP_CODES:
        return value
    return "not_started"


def _safe_pydantic_validation_observability(
    exc: ValidationError,
    *,
    contract_version: str,
) -> dict[str, Any]:
    try:
        errors = exc.errors(include_url=False, include_input=False)
    except TypeError:
        errors = exc.errors()
    error_types: dict[str, int] = {}
    field_paths: list[str] = []
    for error in errors:
        if not isinstance(error, Mapping):
            continue
        error_type = _safe_validation_error_type(error.get("type"))
        error_types[error_type] = error_types.get(error_type, 0) + 1
        field_path = _safe_validation_field_path(error.get("loc"))
        if field_path and field_path not in field_paths:
            field_paths.append(field_path)
    return {
        "contract_version": contract_version,
        "validation_status": "failed",
        "error_count": sum(error_types.values()),
        "error_types": error_types,
        "field_paths": field_paths[:20],
    }


def _safe_validation_error_type(value: Any) -> str:
    error_type = str(value or "").strip()
    if re.fullmatch(r"[A-Za-z0-9_]{1,80}", error_type):
        return error_type
    return "unknown"


def _safe_validation_field_path(value: Any) -> str:
    if isinstance(value, str | int):
        parts: Sequence[Any] = (value,)
    elif isinstance(value, Sequence) and not isinstance(
        value,
        str | bytes | bytearray,
    ):
        parts = value
    else:
        return ""
    safe_parts: list[str] = []
    for part in parts:
        if isinstance(part, int):
            safe_parts.append(str(part))
            continue
        text = str(part or "").strip()
        if not text:
            continue
        if re.fullmatch(r"[A-Za-z0-9_\\-]{1,80}", text):
            safe_parts.append(text)
        else:
            safe_parts.append("field")
    return ".".join(safe_parts)


def _safe_generation_failure(exc: BaseException) -> str:
    reason = str(getattr(exc, "fallback_reason", "") or "").strip()
    if reason in _SAFE_FALLBACK_FAILURE_REASONS:
        return reason
    message = str(exc).strip()
    if message in _SAFE_GENERATION_FAILURE_MESSAGES:
        return message
    return "generation_failed"


def _safe_generation_error_code_value(value: Any) -> str:
    """Normalize persisted audit errors without retaining exception prose."""

    candidate = str(value or "").strip()
    if candidate in _SAFE_FALLBACK_FAILURE_REASONS:
        return candidate
    if candidate in _SAFE_GENERATION_FAILURE_MESSAGES:
        return candidate
    return "schema_validation_failed"


def _contract_source(stage_code: str, source: str, fallback_used: bool) -> str:
    normalized = str(source or "").strip().lower()
    if fallback_used or normalized in {"fallback", "rule_fallback"}:
        return "rule_fallback"
    if normalized == "deterministic":
        # Explicit deterministic replay (e.g. Phase 1.1 frozen-outline
        # planning): an honest non-LLM, non-fallback contract label.
        return "deterministic"
    if normalized in {"mock", "mocked", "local-simulated"}:
        return "mock"
    if normalized in {"seed", "seed_fixture"}:
        return "seed"
    if stage_code in {"target_recognition", "retrieval"}:
        return "deterministic"
    if normalized == "llm":
        return "llm"
    if stage_code == "correction":
        return "deterministic"
    if normalized in {"rule", "rules", "rule_context", "none"}:
        return "rule_fallback"
    return "unknown"


def _agent_technical_name(stage_code: str) -> str:
    return {
        "target_recognition": "TargetRecognitionRules",
        "profile_diagnosis": "ProfileDiagnosisAgent",
        "retrieval": "MarkdownKnowledgeBase",
        "planning": "CoursePlanningAgent",
        "content_generation": "CourseContentAgent",
        "assessment": "AssessmentAgent",
        "review": "QualityAuditAgent",
        "decision": "DecisionAgent",
        "correction": "QualityCorrection",
    }.get(stage_code, stage_code)


def _stage_fallback_used(stage_key: str, output: dict[str, Any]) -> bool:
    if stage_key == "review":
        output = {
            key: value
            for key, value in output.items()
            if key != "quality_correction"
        }
    if stage_key == "course_generation":
        # Design-intended summary chapters (full mode generates a bounded set
        # of full chapters and preview summaries for the rest) must not mark
        # the whole stage as fallback; only failed full chapters do.
        chapter_contents = output.get("chapter_contents")
        if isinstance(chapter_contents, list):
            full_contents = [
                item
                for item in chapter_contents
                if isinstance(item, dict) and item.get("content_type") != "summary"
            ]
            if _has_rule_generated_chapter(full_contents):
                return True
            output = {"chapter_contents": full_contents}
    if stage_key == "practice_test":
        # Per-chapter assessment failures must not mark the whole stage as
        # fallback while the aggregated package is LLM-sourced; the aggregate
        # source is the authoritative signal.
        assessment = output.get("assessment")
        if isinstance(assessment, dict):
            return (
                str(assessment.get("source") or "").strip().lower() == "fallback"
                or assessment.get("fallback_used") is True
            )
    return _is_fallback_output(output)


def _has_rule_generated_chapter(value: Any) -> bool:
    if not isinstance(value, list):
        return False
    return any(
        isinstance(item, dict)
        and str(item.get("source") or "").strip().lower()
        in {"rule", "rules", "rule_context"}
        for item in value
    )


def _stage_source(
    stage_key: str,
    output: dict[str, Any],
    *,
    fallback_used: bool,
) -> str:
    if fallback_used:
        return "fallback"
    direct_source = _first_source(output)
    if direct_source:
        return direct_source
    if stage_key == "target_recognition":
        return "rules"
    if stage_key == "course_generation":
        return _first_nested_source(output.get("chapter_contents")) or "rules"
    if stage_key == "practice_test":
        return _first_nested_source(output.get("assessment")) or "rules"
    if stage_key == "review":
        return _first_nested_source(output.get("audit")) or "rules"
    return "llm" if _stage_uses_llm(stage_key) else "rules"


def _first_source(value: Any) -> str:
    if isinstance(value, dict):
        source = value.get("source")
        if isinstance(source, str) and source:
            return _normalize_source(source)
    return ""


def _first_nested_source(value: Any) -> str:
    if isinstance(value, dict):
        source = _first_source(value)
        if source:
            return source
        for nested in value.values():
            source = _first_nested_source(nested)
            if source:
                return source
    if isinstance(value, list):
        for item in value:
            source = _first_nested_source(item)
            if source:
                return source
    return ""


def _normalize_source(source: str) -> str:
    normalized = source.strip().lower()
    if normalized in {"rule", "rules", "rule_context", "none"}:
        return "rules"
    if normalized in {"mock", "mocked", "local-simulated"}:
        return "mock"
    if normalized == "fallback":
        return "fallback"
    return "llm" if normalized == "llm" else normalized


def _is_fallback_output(value: Any) -> bool:
    if isinstance(value, dict):
        if bool(value.get("fallback") or value.get("fallback_used")):
            return True
        source = str(value.get("source") or "").strip().lower()
        status = str(value.get("status") or "").strip().lower()
        if source == "fallback" or status == "failed_fallback":
            return True
        return any(_is_fallback_output(item) for item in value.values())
    if isinstance(value, list):
        return any(_is_fallback_output(item) for item in value)
    return False


def _fallback_reason(value: Any) -> str:
    if isinstance(value, dict):
        reason = value.get("fallback_reason")
        if isinstance(reason, str) and reason:
            return reason
        for item in value.values():
            reason = _fallback_reason(item)
            if reason:
                return reason
    if isinstance(value, list):
        for item in value:
            reason = _fallback_reason(item)
            if reason:
                return reason
    return ""


def _safe_planning_audit_fallback_reason(value: Any) -> str:
    reason = str(value or "").strip()
    return (
        reason
        if reason in PLANNING_AUDIT_FALLBACK_REASONS
        else "rule_fallback"
    )


def _error_message(value: Any) -> str:
    if isinstance(value, dict):
        message = value.get("error_message")
        if isinstance(message, str) and message:
            return message
        for item in value.values():
            message = _error_message(item)
            if message:
                return message
    if isinstance(value, list):
        for item in value:
            message = _error_message(item)
            if message:
                return message
    return ""


def _summarize_stage_input(input_data: dict[str, Any] | None) -> str:
    if not input_data:
        return ""
    raw_input = input_data.get("raw_input")
    if isinstance(raw_input, str) and raw_input:
        return _limit_text(raw_input, 200)
    keys = input_data.get("known_context_keys")
    if isinstance(keys, list):
        return f"context={','.join(str(item) for item in keys[:8])}"
    return _short_json(input_data, 240)


def _summarize_stage_output(stage_key: str, output: dict[str, Any]) -> str:
    if stage_key == "target_recognition":
        return f"topic={output.get('topic') or ''}, domain={output.get('domain') or ''}"
    if stage_key == "diagnosis":
        profile_summary = output.get("profile_summary") if isinstance(output.get("profile_summary"), dict) else {}
        weak_points = profile_summary.get("weak_points") or output.get("weaknesses") or []
        sources = output.get("profile_evidence_sources") if isinstance(output.get("profile_evidence_sources"), list) else []
        return (
            f"level={profile_summary.get('current_level') or output.get('baseline_level') or output.get('current_level') or ''}, "
            f"recommended_difficulty={profile_summary.get('recommended_difficulty') or output.get('recommended_difficulty') or ''}, "
            f"weak_points={','.join(str(item) for item in weak_points[:5])}, "
            f"evidence_sources={','.join(str(item) for item in sources[:6])}"
        )
    if stage_key == "retrieval":
        return (
            f"knowledge_points={len(output.get('knowledge_points') or [])}, "
            f"retrieved_chunks={len(output.get('retrieved_chunks') or [])}, "
            f"coverage={output.get('knowledge_coverage') or 0}, "
            f"knowledge_insufficient={str(bool(output.get('knowledge_insufficient'))).lower()}"
        )
    if stage_key == "planning":
        return f"modules={len(output.get('modules') or [])}, title={output.get('course_title') or ''}"
    if stage_key == "course_generation":
        counts = _chapter_content_counts(output.get("chapter_contents"))
        stats = (
            output.get("content_generation_stats")
            if isinstance(output.get("content_generation_stats"), dict)
            else {}
        )
        content_stats = (
            f", llm_generated_content={stats.get('llm_generated_content')}, "
            f"derived_lecture_notes={stats.get('derived_lecture_notes')}, "
            f"derived_slide_outline={stats.get('derived_slide_outline')}, "
            f"derived_hands_on_guide={stats.get('derived_hands_on_guide')}, "
            f"fallback_content={stats.get('fallback_content')}"
            if stats
            else ""
        )
        return (
            f"course_id={output.get('course_id') or ''}, "
            f"full_chapters={counts['full']}, summary_chapters={counts['summary']}, "
            f"slides={output.get('slides_count') or 0}, "
            f"mode={output.get('generation_mode') or _first_generation_mode(output.get('chapter_contents'))}, "
            f"variant={output.get('course_variant') or ''}"
            f"{content_stats}"
        )
    if stage_key == "practice_test":
        coverage = output.get("assessment_coverage") if isinstance(output.get("assessment_coverage"), dict) else {}
        stats = (
            output.get("assessment_generation_stats")
            if isinstance(output.get("assessment_generation_stats"), dict)
            else {}
        )
        coverage_text = (
            f", covered_chapters={coverage.get('covered_chapters')}/{coverage.get('full_chapters')}"
            if coverage
            else ""
        )
        stats_text = (
            f", total_full_chapters={stats.get('total_full_chapters')}, "
            f"llm_success_chapters={stats.get('llm_success_chapters')}, "
            f"fallback_chapters={stats.get('fallback_chapters')}, "
            f"timeout_chapters={stats.get('timeout_chapters')}, "
            f"total_duration_ms={stats.get('total_duration_ms')}"
            if stats
            else ""
        )
        return f"practice_guide_id={output.get('practice_guide_id') or ''}, tests={len(output.get('test_item_ids') or [])}{coverage_text}{stats_text}"
    if stage_key == "review":
        return (
            f"review_status={output.get('review_status') or ''}, "
            f"risk={output.get('risk_level') or ''}, "
            f"quality_status={output.get('quality_status') or ''}"
        )
    if stage_key == "decision":
        arbitration = (
            output.get("arbitration")
            if isinstance(output.get("arbitration"), dict)
            else {}
        )
        return (
            f"scores={len(output.get('scores') or [])}, "
            f"disputes={len(output.get('disputes') or [])}, "
            f"votes={len(output.get('votes') or [])}, "
            f"arbitration={arbitration.get('final_action') or ''}, "
            f"quality_status={arbitration.get('quality_status') or ''}"
        )
    return _short_json(output, 300)


def _duration_ms(started_at: datetime | None, ended_at: datetime | None) -> int:
    if started_at is None or ended_at is None:
        return 0
    if (started_at.tzinfo is None) != (ended_at.tzinfo is None):
        started_at = started_at.replace(tzinfo=None)
        ended_at = ended_at.replace(tzinfo=None)
    return max(0, int((ended_at - started_at).total_seconds() * 1000))


def _stage_uses_llm(stage_key: str) -> bool:
    return stage_key in {
        "diagnosis",
        "planning",
        "course_generation",
        "practice_test",
        "review",
        "decision",
    }


def _llm_model_info() -> tuple[str, str]:
    settings = get_settings()
    provider = settings.llm_provider or ""
    if not settings.llm_enabled:
        return provider, ""
    model = settings.llm_model or settings.ollama_model or settings.openai_compatible_model or ""
    return provider, model


def _short_json(value: Any, limit: int) -> str:
    try:
        text = json.dumps(value, ensure_ascii=False, default=str)
    except TypeError:
        text = str(value)
    return _limit_text(text, limit)


def _chapter_content_counts(value: Any) -> dict[str, int]:
    contents = value if isinstance(value, list) else []
    full_count = 0
    summary_count = 0
    for item in contents:
        if not isinstance(item, dict):
            continue
        if item.get("content_type") == "summary":
            summary_count += 1
        else:
            full_count += 1
    return {"full": full_count, "summary": summary_count}


def _first_generation_mode(value: Any) -> str:
    if isinstance(value, list):
        for item in value:
            if isinstance(item, dict) and item.get("generation_mode"):
                return str(item["generation_mode"])
    return "fast"


def _limit_text(value: Any, limit: int) -> str:
    text = str(value or "").strip()
    if len(text) <= limit:
        return text
    return f"{text[:limit]}..."


def _goal_recognition_result(goal: LearningGoal) -> dict[str, Any]:
    return {
        "domain": goal.domain or "通用学习",
        "topic": goal.topic or _fallback_topic(goal.raw_input),
        "target_depth": goal.target_depth or "形成可执行学习路径",
        "intent_type": goal.intent_type or "系统学习",
        "clarification_needed": bool(goal.clarification_needed),
        "clarification_questions": goal.clarification_questions or [],
        "confidence": float(goal.confidence or Decimal("0.75")),
    }


def _get_profile(db: Session, *, user_id: int) -> LearnerProfile | None:
    return db.scalar(select(LearnerProfile).where(LearnerProfile.user_id == user_id))


def _latest_questionnaire_answers(db: Session, *, user_id: int) -> dict[str, Any]:
    questionnaire = db.scalar(
        select(QuestionnaireAnswer)
        .where(QuestionnaireAnswer.user_id == user_id)
        .order_by(QuestionnaireAnswer.submitted_at.desc(), QuestionnaireAnswer.id.desc())
    )
    if questionnaire is None:
        return {}
    return questionnaire.answers or {}


def _profile_basic_info(profile: LearnerProfile | None) -> dict[str, Any]:
    if profile is None:
        return {}
    return {
        "education_level": profile.education_level,
        "major": profile.major,
        "grade": profile.grade,
        "skill_tags": profile.skill_tags or [],
        "project_experience": profile.project_experience,
        "learning_preference": _normalize_preference_value(profile.learning_preference),
        "weekly_time": profile.weekly_time,
    }


def _profile_learning_background(profile: LearnerProfile | None) -> dict[str, Any]:
    if profile is None:
        return {}
    return {
        "current_level": profile.current_level,
        "ability_scores": profile.ability_scores or {},
        "weak_points": profile.weak_points or [],
        "strong_points": profile.strong_points or [],
        "recommended_difficulty": profile.recommended_difficulty,
        "profile_source": profile.profile_source,
    }


def _normalize_preference_value(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, dict):
        preferences: list[str] = []
        for key, item in value.items():
            if key == "_profile_meta":
                continue
            preferences.extend(_normalize_preference_value(item))
        return preferences
    if isinstance(value, list):
        return [str(item) for item in value if item is not None]
    if isinstance(value, tuple | set):
        return [str(item) for item in value if item is not None]
    return [str(value)]


def _estimated_learning_time(task: GenerationTask) -> str | None:
    options = task.generation_options or {}
    for key in ("estimated_learning_time", "duration", "learning_time"):
        value = options.get(key)
        if value:
            return str(value)
    return None


def _generation_mode(
    task: GenerationTask,
    *,
    goal: LearningGoal | None = None,
    context: dict[str, Any] | None = None,
) -> str:
    options = task.generation_options or {}
    raw_mode_value = options.get("generation_mode")
    raw_mode = str(raw_mode_value or "").strip().lower()
    if raw_mode in {"full", "project_fast", "fast"}:
        return raw_mode
    if raw_mode in {"project", "practice", "hands_on"}:
        return "project_fast"
    if goal is not None and _is_project_practice_goal(goal=goal, context=context or {}):
        return "project_fast"
    return "fast"


def _course_variant(task: GenerationTask) -> str:
    return str(metadata_from_task(task)["course_variant"])


def _link_preview_to_formal_course_if_needed(
    db: Session,
    *,
    task: GenerationTask,
    formal_course_id: int,
) -> None:
    options = normalized_generation_options(task.generation_options)
    if options.get("course_variant") != FORMAL_VARIANT:
        return
    source_preview_course_id = _safe_int(options.get("source_preview_course_id"), 0)
    if source_preview_course_id <= 0:
        return

    preview_course = db.get(Course, source_preview_course_id)
    if preview_course is None or preview_course.generation_task_id is None:
        return
    preview_task = db.get(GenerationTask, preview_course.generation_task_id)
    if preview_task is None:
        return
    preview_options = normalized_generation_options(preview_task.generation_options)
    if preview_options.get("course_variant") != PREVIEW_VARIANT:
        return
    preview_options["formal_course_id"] = formal_course_id
    preview_options["formal_generation_task_id"] = task.id
    preview_task.generation_options = preview_options
    db.add(preview_task)


def _desired_difficulty(
    *,
    goal: LearningGoal,
    diagnosis: dict[str, Any],
    planning: dict[str, Any],
) -> str:
    for value in (
        goal.target_depth,
        planning.get("target_difficulty"),
        planning.get("difficulty"),
        diagnosis.get("recommended_difficulty"),
    ):
        text = str(value or "").strip()
        if not text:
            continue
        if any(keyword in text.lower() for keyword in INTERMEDIATE_DIFFICULTY_KEYWORDS):
            return "中级" if "高级" not in text and "advanced" not in text.lower() else "高级"
        if any(keyword in text for keyword in ("入门", "基础", "beginner", "easy")):
            return "入门"
    return _difficulty(goal)


def _is_project_practice_goal(
    *,
    goal: LearningGoal,
    context: dict[str, Any],
) -> bool:
    profile = context.get("diagnosis") if isinstance(context.get("diagnosis"), dict) else {}
    options_text = " ".join(str(item) for item in (context.get("learning_preferences") or []))
    combined = " ".join(
        [
            goal.raw_input or "",
            goal.topic or "",
            goal.domain or "",
            goal.target_depth or "",
            goal.intent_type or "",
            options_text,
            str(profile.get("recommended_difficulty") or ""),
            str(profile.get("learning_style_suggestions") or ""),
        ]
    ).lower()
    return any(keyword.lower() in combined for keyword in PROJECT_KEYWORDS) or any(
        keyword.lower() in combined for keyword in INTERMEDIATE_DIFFICULTY_KEYWORDS
    )


def _adapt_chapter_refs_for_generation(
    *,
    goal: LearningGoal,
    course: Course,
    chapter_refs: list[dict[str, Any]],
    generation_mode: str,
    honor_frozen_outline: bool = False,
) -> list[dict[str, Any]]:
    normalized_refs = [dict(reference) for reference in chapter_refs]
    if generation_mode not in {"project_fast", "full"}:
        return _normalize_chapter_difficulties(normalized_refs, difficulty=course.difficulty)

    # Gap 1 fix: when this task replayed a user-confirmed frozen outline, the
    # planning-derived chapter refs ARE the locked structure. Do not overwrite
    # them with hard-coded project anchor chapters — that overwrite was the root
    # cause of "outline drift" (a frozen数据分析 outline turned into a canned
    # 爬虫 course). Structure stays locked; only difficulty/order normalization run.
    if honor_frozen_outline:
        return _normalize_chapter_orders(
            _normalize_chapter_difficulties(normalized_refs, difficulty=course.difficulty)
        )

    anchors = _project_anchor_chapters(goal=goal, course=course)
    if anchors:
        normalized_refs = _merge_project_anchor_refs(
            chapter_refs=normalized_refs,
            anchors=anchors,
            difficulty=course.difficulty or "中级",
        )
    while generation_mode == "project_fast" and len(normalized_refs) < PROJECT_FAST_FULL_CHAPTERS:
        index = len(normalized_refs) + 1
        normalized_refs.append(
            {
                "order": index,
                "module_index": index,
                "chapter_index": 1,
                "chapter_id": f"chapter-{index}-1",
                "module_title": "项目实操闭环",
                "chapter_title": f"{course.topic or course.title}实操节点 {index}",
                "chapter_goal": "完成项目闭环中的一个可验收节点",
                "key_points": [course.topic or course.title, "实操步骤", "验收标准"],
                "difficulty": course.difficulty or "中级",
                "estimated_minutes": 55,
            }
        )
    return _normalize_chapter_orders(
        _normalize_chapter_difficulties(normalized_refs, difficulty=course.difficulty)
    )


def _project_anchor_chapters(*, goal: LearningGoal, course: Course) -> list[dict[str, Any]]:
    combined = f"{goal.raw_input} {goal.topic or ''} {course.title}".lower()
    if "rag" in combined or "知识库问答" in combined or "向量" in combined:
        return [
            {
                "module_title": "RAG 项目基础",
                "chapter_title": "环境搭建与 RAG 基础",
                "chapter_goal": "搭建最小 RAG 项目环境，并说明检索增强生成的输入输出边界",
                "key_points": ["RAG 流程", "项目环境", "输入输出边界", "验收标准"],
            },
            {
                "module_title": "RAG 核心实现",
                "chapter_title": "核心实现：文档处理与向量检索",
                "chapter_goal": "完成文档加载、切分、embedding 生成和 Top-K 检索的核心链路",
                "key_points": ["文档加载", "文本切分", "embedding", "向量库", "Top-K 检索"],
            },
            {
                "module_title": "接口与页面",
                "chapter_title": "前后端接口与问答页面",
                "chapter_goal": "实现问答接口和最小前端页面，串联用户问题、检索上下文与 LLM 回答",
                "key_points": ["后端 API", "前端问答页", "Prompt 组装", "LLM 回答", "联调"],
            },
            {
                "module_title": "Demo 验收",
                "chapter_title": "测试验收与效果优化",
                "chapter_goal": "准备问题样例，验收回答是否引用正确片段，并整理优化清单",
                "key_points": ["测试问题", "引用片段", "回答质量", "效果优化", "项目验收"],
            },
        ]
    if "python" in combined or "爬虫" in combined or "requests" in combined:
        return [
            {
                "module_title": "爬虫环境与请求",
                "chapter_title": "环境搭建与 requests",
                "chapter_goal": "搭建 Python 爬虫环境，并用 requests 完成一次可检查的网页请求",
                "key_points": ["Python 环境", "requests", "HTTP 状态码", "请求头", "调试方法"],
            },
            {
                "module_title": "网页解析",
                "chapter_title": "HTML 解析与 BeautifulSoup",
                "chapter_goal": "使用 BeautifulSoup 定位页面元素，并识别解析中的常见坑",
                "key_points": ["HTML 结构", "BeautifulSoup", "选择器", "缺失字段", "常见坑"],
            },
            {
                "module_title": "数据处理",
                "chapter_title": "数据提取与保存",
                "chapter_goal": "提取目标字段并保存为可验收的数据文件",
                "key_points": ["字段提取", "数据清洗", "CSV", "异常处理", "验收标准"],
            },
            {
                "module_title": "测试验收",
                "chapter_title": "简单爬虫测试与验收",
                "chapter_goal": "完成一次简单爬虫测试，记录结果、失败原因和修正方法",
                "key_points": ["爬虫测试", "结果校验", "错误排查", "边界情况", "项目验收"],
            },
        ]
    return [
        {
            "module_title": "项目启动",
            "chapter_title": "项目目标与环境准备",
            "chapter_goal": "明确项目交付物、搭建环境并定义验收标准",
            "key_points": ["项目目标", "环境准备", "交付物", "验收标准"],
        },
        {
            "module_title": "核心实现",
            "chapter_title": "核心功能拆解与实现",
            "chapter_goal": "完成项目核心功能的最小实现，并保留调试记录",
            "key_points": ["核心流程", "参数选择", "调试方法", "常见坑"],
        },
        {
            "module_title": "综合实操",
            "chapter_title": "项目实操与效果优化",
            "chapter_goal": "完成一轮完整实操，并根据结果进行基础优化",
            "key_points": ["完整流程", "效果优化", "问题定位", "复盘"],
        },
        {
            "module_title": "验收复盘",
            "chapter_title": "项目测试与验收",
            "chapter_goal": "依据验收标准完成测试，并整理下一步改进建议",
            "key_points": ["测试", "验收标准", "问题修正", "改进建议"],
        },
    ]


def _merge_project_anchor_refs(
    *,
    chapter_refs: list[dict[str, Any]],
    anchors: list[dict[str, Any]],
    difficulty: str,
) -> list[dict[str, Any]]:
    refs = [dict(reference) for reference in chapter_refs]
    for index, anchor in enumerate(anchors, start=1):
        if index <= len(refs):
            ref = refs[index - 1]
            ref.update(
                {
                    "module_title": anchor["module_title"],
                    "chapter_title": anchor["chapter_title"],
                    "chapter_goal": anchor["chapter_goal"],
                    "key_points": anchor["key_points"],
                    "difficulty": difficulty,
                    "estimated_minutes": max(_safe_int(ref.get("estimated_minutes"), 55), 50),
                }
            )
            refs[index - 1] = ref
        else:
            refs.append(
                {
                    "order": index,
                    "module_index": index,
                    "chapter_index": 1,
                    "chapter_id": f"chapter-{index}-1",
                    "module_title": anchor["module_title"],
                    "chapter_title": anchor["chapter_title"],
                    "chapter_goal": anchor["chapter_goal"],
                    "key_points": anchor["key_points"],
                    "difficulty": difficulty,
                    "estimated_minutes": 55,
                }
            )
    return refs


def _normalize_chapter_difficulties(
    chapter_refs: list[dict[str, Any]],
    *,
    difficulty: str | None,
) -> list[dict[str, Any]]:
    if not difficulty:
        return chapter_refs
    target_level = _difficulty_level(difficulty)
    if target_level is None or target_level < 2:
        return chapter_refs
    normalized: list[dict[str, Any]] = []
    for reference in chapter_refs:
        ref = dict(reference)
        current_level = _difficulty_level(ref.get("difficulty"))
        if current_level is None or current_level < target_level:
            ref["difficulty"] = difficulty
        normalized.append(ref)
    return normalized


def _normalize_chapter_orders(chapter_refs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    normalized: list[dict[str, Any]] = []
    for order, reference in enumerate(chapter_refs, start=1):
        ref = dict(reference)
        ref["order"] = order
        ref["module_index"] = _safe_int(ref.get("module_index"), order)
        ref["chapter_index"] = _safe_int(ref.get("chapter_index"), 1)
        ref["chapter_id"] = str(
            ref.get("chapter_id") or f"chapter-{ref['module_index']}-{ref['chapter_index']}"
        )
        normalized.append(ref)
    return normalized


def _course_slide_count(db: Session, *, course_id: int) -> int:
    return len(
        db.scalars(select(CourseSlide).where(CourseSlide.course_id == course_id)).all()
    )


def _first_chapter_reference(course_plan: dict[str, Any] | None) -> dict[str, Any] | None:
    if not course_plan:
        return None
    references = _chapter_references(course_plan)
    return references[0] if references else None


def _chapter_references(planning: dict[str, Any]) -> list[dict[str, Any]]:
    modules = planning.get("modules")
    if not isinstance(modules, list):
        return []

    references: list[dict[str, Any]] = []
    order = 0
    for module_index, module in enumerate(modules, start=1):
        if not isinstance(module, dict):
            continue
        module_title = str(module.get("module_title") or "课程模块")
        normalized_module_index = _safe_int(module.get("module_index"), module_index)
        chapters = module.get("chapters")
        if not isinstance(chapters, list):
            continue
        for chapter_index, chapter in enumerate(chapters, start=1):
            if not isinstance(chapter, dict):
                continue
            order += 1
            normalized_chapter_index = _safe_int(chapter.get("chapter_index"), chapter_index)
            references.append(
                {
                    "order": order,
                    "module_index": normalized_module_index,
                    "chapter_index": normalized_chapter_index,
                    "chapter_id": str(
                        chapter.get("chapter_id")
                        or f"chapter-{normalized_module_index}-{normalized_chapter_index}"
                    ),
                    "module_title": module_title,
                    "chapter_title": str(chapter.get("chapter_title") or "章节内容"),
                    "chapter_goal": str(chapter.get("chapter_goal") or "完成本章学习目标"),
                    "key_points": _string_list(chapter.get("key_points")),
                    "difficulty": str(chapter.get("difficulty") or "入门"),
                    "estimated_minutes": _safe_int(chapter.get("estimated_minutes"), 45),
                    "lecture_note_requirements": _string_list(
                        chapter.get("lecture_note_requirements")
                    ),
                    "slide_requirements": _string_list(chapter.get("slide_requirements")),
                    "hands_on_requirements": _string_list(
                        chapter.get("hands_on_requirements")
                    ),
                    "tiered_practice_requirements": _string_list(
                        chapter.get("tiered_practice_requirements")
                    ),
                    "quiz_requirements": _string_list(chapter.get("quiz_requirements")),
                    "expected_deliverable": str(chapter.get("expected_deliverable") or ""),
                    "acceptance_criteria": _string_list(chapter.get("acceptance_criteria")),
                    "learner_segment": chapter.get("learner_segment"),
                    "knowledge_tags": _string_list(chapter.get("knowledge_tags")),
                }
            )
    return references


def _generate_grounded_chapter_contents(
    *,
    task: GenerationTask,
    course: Course,
    chapter_refs: list[dict[str, Any]],
    diagnosis: dict[str, Any],
    generation_mode: str,
    retrieval: Mapping[str, Any],
    evidence_trace: GenerationEvidenceTrace,
) -> tuple[list[dict[str, Any]], GenerationEvidenceTrace]:
    if len(chapter_refs) != 8:
        raise ValueError("formal_rag_chapter_count_invalid")
    agent = CourseContentAgent()
    contents: list[dict[str, Any]] = []
    trace = evidence_trace
    for index, chapter_ref in enumerate(chapter_refs, start=1):
        definition = _generation_unit_definition(
            f"phase4.content.chapter.{index:02d}.v1"
        )
        payload = {
            "course_title": course.title,
            "module_title": chapter_ref["module_title"],
            "chapter_title": chapter_ref["chapter_title"],
            "chapter_goal": chapter_ref["chapter_goal"],
            "key_points": _chapter_key_points_with_knowledge(chapter_ref),
            "difficulty": chapter_ref["difficulty"],
            "profile_diagnosis_result": diagnosis,
            "content_type": "full",
            "lecture_note_requirements": chapter_ref.get("lecture_note_requirements") or [],
            "slide_requirements": chapter_ref.get("slide_requirements") or [],
            "hands_on_requirements": chapter_ref.get("hands_on_requirements") or [],
            "tiered_practice_requirements": (
                chapter_ref.get("tiered_practice_requirements") or []
            ),
            "quiz_requirements": chapter_ref.get("quiz_requirements") or [],
            "expected_deliverable": chapter_ref.get("expected_deliverable") or "",
            "acceptance_criteria": chapter_ref.get("acceptance_criteria") or [],
            "learner_segment": chapter_ref.get("learner_segment"),
            "knowledge_tags": chapter_ref.get("knowledge_tags") or [],
        }

        def rule_call(
            reader: RuleGroundingReader,
            point_ids: tuple[str, ...],
            *,
            rule_payload: dict[str, Any] = payload,
        ) -> dict[str, Any]:
            result = generate_course_content_by_rules(rule_payload)
            evidence_texts = _read_all_unit_grounding(reader, point_ids)
            if evidence_texts:
                result["summary"] = (
                    f"{result['summary']} {evidence_texts[0][:160]}"
                )[:1000]
            return result

        def select_artifact(
            response: dict[str, Any],
            *,
            reference: dict[str, Any] = chapter_ref,
        ) -> dict[str, Any]:
            return _finalize_phase4_chapter_content(
                response,
                chapter_ref=reference,
                generation_mode=generation_mode,
            )

        result = _execute_grounded_generation_unit(
            task=task,
            trace=trace,
            retrieval=retrieval,
            definition=definition,
            required_point_texts=_string_list(chapter_ref.get("key_points")),
            base_payload=payload,
            provider_call=agent.generate,
            rule_call=rule_call,
            artifact_selector=select_artifact,
        )
        trace = result.evidence_trace
        contents.append(dict(result.artifact_output))
    return contents, trace


def _finalize_phase4_chapter_content(
    response: Mapping[str, Any],
    *,
    chapter_ref: Mapping[str, Any],
    generation_mode: str,
) -> dict[str, Any]:
    content = dict(response)
    content.update(
        {
            "chapter_id": chapter_ref["chapter_id"],
            "order": chapter_ref["order"],
            "module_index": chapter_ref["module_index"],
            "chapter_index": chapter_ref["chapter_index"],
            "module_title": chapter_ref["module_title"],
            "chapter_goal": chapter_ref["chapter_goal"],
            "key_points": _chapter_key_points_with_knowledge(dict(chapter_ref)),
            "difficulty": chapter_ref["difficulty"],
            "estimated_minutes": chapter_ref["estimated_minutes"],
            "lecture_note_requirements": (
                chapter_ref.get("lecture_note_requirements") or []
            ),
            "slide_requirements": chapter_ref.get("slide_requirements") or [],
            "hands_on_requirements": chapter_ref.get("hands_on_requirements") or [],
            "tiered_practice_requirements": (
                chapter_ref.get("tiered_practice_requirements") or []
            ),
            "quiz_requirements": chapter_ref.get("quiz_requirements") or [],
            "expected_deliverable": chapter_ref.get("expected_deliverable") or "",
            "acceptance_criteria": chapter_ref.get("acceptance_criteria") or [],
            "generation_mode": generation_mode,
        }
    )
    _ensure_content_generation_events(content)
    return content


def _assemble_chapter_item(
    item: dict[str, Any],
    raw: dict[str, Any],
) -> dict[str, Any]:
    """Merge a raw chapter generation result with its planning metadata.

    Shared by the batch (no-callback) and progressive (on_chapter_completed)
    paths so the callback receives exactly the same object shape that ends up
    in the stage output's chapter_contents list.
    """
    assembled = raw.copy()
    assembled.update(item["metadata"])
    _apply_knowledge_references_to_content(assembled)
    _ensure_content_generation_events(assembled)
    return assembled


def _generate_chapter_contents(
    *,
    course: Course,
    chapter_refs: list[dict[str, Any]],
    diagnosis: dict[str, Any],
    generation_mode: str,
    disable_thinking: bool = False,
    competition_mode: bool = False,
    on_chapter_completed: Callable[[dict[str, Any]], None] | None = None,
) -> list[dict[str, Any]]:
    """Generate chapter content, with LLM calls for full chapters in parallel."""
    import concurrent.futures
    from functools import partial

    agent = CourseContentAgent(
        disable_thinking=disable_thinking,
        competition_mode=competition_mode,
    )
    is_phase4_rag = bool(chapter_refs) and all(
        reference.get("learner_segment")
        in {"beginner", "backend_developer", "knowledge_operator"}
        for reference in chapter_refs
    )
    full_orders = (
        {_safe_int(reference.get("order"), index) for index, reference in enumerate(chapter_refs, start=1)}
        if is_phase4_rag
        else _full_chapter_orders(generation_mode, chapter_refs=chapter_refs)
    )

    # Pre-build all payloads and metadata first (sequential, fast)
    items: list[dict[str, Any]] = []
    for index, chapter_ref in enumerate(chapter_refs):
        content_type = "full" if _safe_int(chapter_ref.get("order"), index + 1) in full_orders else "summary"
        payload = {
            "course_title": course.title,
            "module_title": chapter_ref["module_title"],
            "chapter_title": chapter_ref["chapter_title"],
            "chapter_goal": chapter_ref["chapter_goal"],
            "key_points": _chapter_key_points_with_knowledge(chapter_ref),
            "difficulty": chapter_ref["difficulty"],
            "profile_diagnosis_result": diagnosis,
            "content_type": content_type,
            "knowledge_grounding": _knowledge_grounding_text(chapter_ref),
            "lecture_note_requirements": chapter_ref.get("lecture_note_requirements") or [],
            "slide_requirements": chapter_ref.get("slide_requirements") or [],
            "hands_on_requirements": chapter_ref.get("hands_on_requirements") or [],
            "tiered_practice_requirements": (
                chapter_ref.get("tiered_practice_requirements") or []
            ),
            "quiz_requirements": chapter_ref.get("quiz_requirements") or [],
            "expected_deliverable": chapter_ref.get("expected_deliverable") or "",
            "acceptance_criteria": chapter_ref.get("acceptance_criteria") or [],
        }
        learner_segment = chapter_ref.get("learner_segment")
        if learner_segment in {
            "beginner",
            "backend_developer",
            "knowledge_operator",
        }:
            payload["learner_segment"] = learner_segment
            payload["knowledge_tags"] = chapter_ref.get("knowledge_tags") or []
        content_metadata = {
            "chapter_id": chapter_ref["chapter_id"],
            "order": chapter_ref["order"],
            "module_index": chapter_ref["module_index"],
            "chapter_index": chapter_ref["chapter_index"],
            "module_title": chapter_ref["module_title"],
            "chapter_goal": chapter_ref["chapter_goal"],
            "key_points": _chapter_key_points_with_knowledge(chapter_ref),
            "difficulty": chapter_ref["difficulty"],
            "estimated_minutes": chapter_ref["estimated_minutes"],
            "lecture_note_requirements": chapter_ref.get("lecture_note_requirements") or [],
            "slide_requirements": chapter_ref.get("slide_requirements") or [],
            "hands_on_requirements": chapter_ref.get("hands_on_requirements") or [],
            "tiered_practice_requirements": (
                chapter_ref.get("tiered_practice_requirements") or []
            ),
            "quiz_requirements": chapter_ref.get("quiz_requirements") or [],
            "expected_deliverable": chapter_ref.get("expected_deliverable") or "",
            "acceptance_criteria": chapter_ref.get("acceptance_criteria") or [],
            "generation_mode": generation_mode,
        }
        content_knowledge = {
            "knowledge_references": _knowledge_references(chapter_ref),
            "used_chunk_ids": _knowledge_chunk_ids(chapter_ref),
            "knowledge_insufficient": bool(
                chapter_ref.get("knowledge_insufficient")
            ),
        }
        content_metadata.update(content_knowledge)
        items.append({
            "content_type": content_type,
            "payload": payload,
            "metadata": content_metadata,
            "index": index,
        })

    # Generate content: summary chapters inline (instant), full chapters in parallel
    def _generate_one(item: dict[str, Any]) -> dict[str, Any]:
        if item["content_type"] == "full":
            try:
                return agent.generate_page_level(item["payload"])
            except Exception as exc:
                content = generate_course_content_by_rules(item["payload"])
                content["fallback_reason"] = "chapter_content_failed"
                content["error_message"] = _safe_generation_failure(exc)
                return content
        else:
            content = generate_course_content_by_rules(item["payload"])
            content["source"] = "fallback"
            content["fallback_used"] = True
            content["fallback_reason"] = "summary_generated_by_rules"
            content.pop("error_message", None)
            content["generation_events"] = _structured_summary_events(content)
            return content

    # Separate full vs summary indices for parallel dispatch
    full_items = [item for item in items if item["content_type"] == "full"]
    summary_items = [item for item in items if item["content_type"] == "summary"]

    # Each submitted task carries a snapshot of the submitting context so the
    # stage's LLM-trace collector (a ContextVar) is visible inside pool
    # threads — without this, part calls succeed but their evidence never
    # reaches the stage meta and an all-LLM run is misjudged as "unproven"
    # by the release gate.
    import contextvars

    if on_chapter_completed is None:
        # Legacy batch path (unchanged): drain every future, then reassemble.
        full_results: list[dict[str, Any]] = []
        if full_items:
            with concurrent.futures.ThreadPoolExecutor(max_workers=min(len(full_items), 8)) as pool:
                futures = [
                    pool.submit(contextvars.copy_context().run, _generate_one, item)
                    for item in full_items
                ]
                full_results = [future.result() for future in futures]

        # Summary chapters are instant (rule-based), do them sequentially
        summary_results = [_generate_one(item) for item in summary_items]

        contents: list[dict[str, Any]] = [None] * len(items)  # type: ignore[list-item]
        for item, content in zip(full_items, full_results):
            contents[item["index"]] = _assemble_chapter_item(item, content)
        for item, content in zip(summary_items, summary_results):
            contents[item["index"]] = _assemble_chapter_item(item, content)
        return contents

    # Progressive path: all full chapters still run concurrently, but each
    # assembled chapter is handed to on_chapter_completed in planning order as
    # soon as its future is drained (later futures keep running in the pool).
    # Ordered draining keeps slide_no assignment aligned with chapter order —
    # UNIQUE(course_id, slide_no) guarantees uniqueness, not ordering.
    full_futures: dict[int, "concurrent.futures.Future"] = {}
    with concurrent.futures.ThreadPoolExecutor(
        max_workers=min(max(len(full_items), 1), 8)
    ) as pool:
        for item in full_items:
            full_futures[item["index"]] = pool.submit(
                contextvars.copy_context().run, _generate_one, item
            )
        progressive_contents: list[dict[str, Any]] = [None] * len(items)  # type: ignore[list-item]
        for item in items:
            if item["content_type"] == "full":
                raw = full_futures[item["index"]].result()
            else:
                # Summary chapters are instant (rule-based); generate inline
                # when their turn arrives so ordering matches planning order.
                raw = _generate_one(item)
            assembled = _assemble_chapter_item(item, raw)
            progressive_contents[item["index"]] = assembled
            try:
                on_chapter_completed(assembled)
            except Exception as exc:
                logger.warning(
                    "chapter progress callback failed for order %s (%s); "
                    "remaining chapters continue without early publish",
                    item["metadata"].get("order"),
                    exc,
                )
    return progressive_contents


def _full_chapter_target(generation_mode: str, *, total_chapters: int) -> int:
    if generation_mode == "full":
        if total_chapters <= PROJECT_FAST_FULL_CHAPTERS:
            return total_chapters
        return PROJECT_FAST_FULL_CHAPTERS
    if generation_mode == "project_fast":
        return min(total_chapters, PROJECT_FAST_FULL_CHAPTERS)
    return min(total_chapters, 1)


def _full_chapter_orders(
    generation_mode: str,
    *,
    chapter_refs: list[dict[str, Any]],
) -> set[int]:
    total_chapters = len(chapter_refs)
    target = _full_chapter_target(generation_mode, total_chapters=total_chapters)
    if target <= 0:
        return set()
    if generation_mode == "fast":
        return {
            _safe_int(chapter_refs[0].get("order"), 1)
        } if chapter_refs else set()
    if generation_mode == "full" and total_chapters > PROJECT_FAST_FULL_CHAPTERS:
        return _prioritized_project_chapter_orders(chapter_refs, target=target)
    return {
        _safe_int(chapter_ref.get("order"), index + 1)
        for index, chapter_ref in enumerate(chapter_refs[:target])
    }


def _prioritized_project_chapter_orders(
    chapter_refs: list[dict[str, Any]],
    *,
    target: int,
) -> set[int]:
    categories = (
        ("environment", ("环境", "准备", "搭建", "安装", "setup", "install")),
        ("core", ("核心", "实现", "文档", "向量", "检索", "embedding", "chunk")),
        ("interface", ("前端", "后端", "接口", "api", "页面", "联调")),
        ("testing", ("测试", "验收", "评估", "复盘", "优化")),
    )
    selected: list[int] = []
    for _, keywords in categories:
        best_ref: dict[str, Any] | None = None
        best_score = 0
        for chapter_ref in chapter_refs:
            order = _safe_int(chapter_ref.get("order"), len(selected) + 1)
            if order in selected:
                continue
            blob = _chapter_ref_blob(chapter_ref)
            score = sum(1 for keyword in keywords if keyword.lower() in blob)
            if score > best_score:
                best_ref = chapter_ref
                best_score = score
        if best_ref is not None and best_score > 0:
            selected.append(_safe_int(best_ref.get("order"), len(selected) + 1))
        if len(selected) >= target:
            break

    for index, chapter_ref in enumerate(chapter_refs, start=1):
        if len(selected) >= target:
            break
        order = _safe_int(chapter_ref.get("order"), index)
        if order not in selected:
            selected.append(order)
    return set(selected[:target])


def _chapter_ref_blob(chapter_ref: dict[str, Any]) -> str:
    parts = [
        str(chapter_ref.get("module_title") or ""),
        str(chapter_ref.get("chapter_title") or ""),
        str(chapter_ref.get("chapter_goal") or ""),
        " ".join(_string_list(chapter_ref.get("key_points"))),
    ]
    return " ".join(parts).lower()


def _structured_summary_events(content: dict[str, Any]) -> list[str]:
    events = ["structured_summary"]
    derived = content.get("derived_fields") if isinstance(content.get("derived_fields"), dict) else {}
    if derived.get("lecture_notes"):
        events.append("derived_lecture_notes")
    if derived.get("slide_outline"):
        events.append("derived_slide_outline")
    if derived.get("hands_on_guide"):
        events.append("derived_hands_on_guide")
    return events


def _ensure_content_generation_events(content: dict[str, Any]) -> None:
    events = content.get("generation_events")
    if not isinstance(events, list) or not events:
        events = ["fallback_content" if content.get("fallback_used") else "llm_generated_content"]
    if content.get("fallback_used") and "fallback_content" not in events:
        events = ["fallback_content", *[str(event) for event in events]]
    content["generation_events"] = [str(event) for event in events]


def _course_generation_stats(chapter_contents: list[dict[str, Any]]) -> dict[str, int]:
    stats = {
        "total_chapters": len(chapter_contents),
        "full_chapters": 0,
        "summary_chapters": 0,
        "llm_generated_content": 0,
        "derived_lecture_notes": 0,
        "derived_slide_outline": 0,
        "derived_hands_on_guide": 0,
        "fallback_content": 0,
    }
    for content in chapter_contents:
        if content.get("content_type") == "summary":
            stats["summary_chapters"] += 1
        else:
            stats["full_chapters"] += 1
        if str(content.get("source") or "").strip().lower() == "llm":
            stats["llm_generated_content"] += 1
        if content.get("fallback_used") is True:
            stats["fallback_content"] += 1
        events = {
            str(event)
            for event in content.get("generation_events") or []
        }
        for key in (
            "derived_lecture_notes",
            "derived_slide_outline",
            "derived_hands_on_guide",
        ):
            if key in events:
                stats[key] += 1
    return stats


def _audit_coverage_note(
    planning: dict[str, Any],
    course_generation: dict[str, Any] | None = None,
) -> dict[str, Any]:
    references = _chapter_references(planning)
    key_points: list[str] = []
    chapter_titles: list[str] = []
    for reference in references:
        key_points.extend(_string_list(reference.get("key_points")))
        chapter_titles.append(str(reference.get("chapter_title") or "章节内容"))
    counts = _chapter_content_counts(
        course_generation.get("chapter_contents")
        if isinstance(course_generation, dict)
        else []
    )
    return {
        "coverage_type": "course_slide_outline",
        "description": (
            f"当前课程生成 {counts['full']} 章完整正文、{counts['summary']} 章摘要。"
            "摘要章节只作为预览，不应被视为完整可学习正文。"
        ),
        "full_chapters": counts["full"],
        "summary_chapters": counts["summary"],
        "chapter_titles": chapter_titles,
        "key_points": _dedupe(key_points),
    }


def _chapter_content_markdown(content: dict[str, Any]) -> str:
    title = str(content.get("chapter_title") or "章节内容")
    objectives = _string_list(content.get("learning_objectives"))
    sections = content.get("sections") if isinstance(content.get("sections"), list) else []
    content_type = str(content.get("content_type") or "full")
    lines = [f"## {title}", "", str(content.get("intro") or "")]
    if content_type == "summary":
        lines.extend(["", "> 当前章节为摘要内容，完整正文尚未生成。"])
    if objectives:
        lines.extend(["", "### 学习目标", *[f"- {item}" for item in objectives]])
    for section in sections:
        if not isinstance(section, dict):
            continue
        lines.extend(
            [
                "",
                f"### {section.get('section_title') or '小节'}",
                str(section.get("explanation") or ""),
            ]
        )
        if section.get("why_it_matters"):
            lines.append(f"为什么重要：{section.get('why_it_matters')}")
        if section.get("usage_scenario"):
            lines.append(f"使用场景：{section.get('usage_scenario')}")
        if section.get("example"):
            lines.append(f"示例：{section.get('example')}")
    hands_on = content.get("hands_on_task") if isinstance(content.get("hands_on_task"), dict) else {}
    if hands_on:
        lines.extend(
            [
                "",
                "### 实操任务",
                str(hands_on.get("title") or ""),
                str(hands_on.get("description") or ""),
            ]
        )
        for step in _string_list(hands_on.get("steps")):
            lines.append(f"- {step}")
    questions = _string_list(content.get("check_questions"))
    if questions:
        lines.extend(["", "### 检查问题", *[f"- {item}" for item in questions]])
    references = _knowledge_references(content)
    if references:
        lines.extend(
            [
                "",
                "### 知识来源",
                *[
                    f"- {reference.get('title') or '知识片段'}：{reference.get('source_path') or 'Markdown'}"
                    for reference in references[:5]
                ],
            ]
        )
    lines.extend(["", "### 小结", str(content.get("summary") or "")])
    return "\n".join(lines).strip()


def _chapter_content_html(content: dict[str, Any]) -> str:
    title = escape(str(content.get("chapter_title") or "章节内容"))
    intro = escape(str(content.get("intro") or ""))
    summary = escape(str(content.get("summary") or ""))
    content_type = str(content.get("content_type") or "full")
    summary_notice = (
        "<p><strong>当前章节为摘要内容，完整正文尚未生成。</strong></p>"
        if content_type == "summary"
        else ""
    )
    objectives = "".join(
        f"<li>{escape(item)}</li>" for item in _string_list(content.get("learning_objectives"))
    )
    sections_html = []
    sections = content.get("sections") if isinstance(content.get("sections"), list) else []
    for section in sections:
        if not isinstance(section, dict):
            continue
        section_title = escape(str(section.get("section_title") or "小节"))
        explanation = escape(str(section.get("explanation") or ""))
        why = escape(str(section.get("why_it_matters") or ""))
        scenario = escape(str(section.get("usage_scenario") or ""))
        example = escape(str(section.get("example") or ""))
        sections_html.append(
            f"<h3>{section_title}</h3><p>{explanation}</p>"
            f"{f'<p>为什么重要：{why}</p>' if why else ''}"
            f"{f'<p>使用场景：{scenario}</p>' if scenario else ''}"
            f"{f'<p>示例：{example}</p>' if example else ''}"
        )
    hands_on = content.get("hands_on_task") if isinstance(content.get("hands_on_task"), dict) else {}
    hands_on_html = ""
    if hands_on:
        steps = "".join(f"<li>{escape(item)}</li>" for item in _string_list(hands_on.get("steps")))
        hands_on_html = (
            f"<h3>实操任务：{escape(str(hands_on.get('title') or ''))}</h3>"
            f"<p>{escape(str(hands_on.get('description') or ''))}</p><ol>{steps}</ol>"
        )
    questions = "".join(
        f"<li>{escape(item)}</li>" for item in _string_list(content.get("check_questions"))
    )
    questions_html = f"<h3>检查问题</h3><ul>{questions}</ul>" if questions else ""
    references = _knowledge_references(content)
    references_html = ""
    if references:
        reference_items = "".join(
            "<li>"
            f"{escape(str(reference.get('title') or '知识片段'))}"
            f"：{escape(str(reference.get('source_path') or 'Markdown'))}"
            "</li>"
            for reference in references[:5]
        )
        references_html = f"<h3>知识来源</h3><ul>{reference_items}</ul>"
    return (
        f"<section><h2>{title}</h2>{summary_notice}<p>{intro}</p>"
        f"<ul>{objectives}</ul>{''.join(sections_html)}"
        f"{hands_on_html}{questions_html}{references_html}<p>{summary}</p></section>"
    )


def _path_nodes_from_planning(planning: dict[str, Any]) -> list[dict[str, Any]]:
    if isinstance(planning.get("outline"), list):
        return planning["outline"]

    modules = planning.get("modules")
    if not isinstance(modules, list):
        return []
    nodes: list[dict[str, Any]] = []
    for index, module in enumerate(modules, start=1):
        if not isinstance(module, dict):
            continue
        nodes.append(
            {
                "order": index,
                "title": str(module.get("module_title") or f"模块 {index}"),
            }
        )
    return nodes


def _llm_configured() -> bool:
    settings = get_settings()
    return bool(settings.llm_enabled and settings.llm_base_url and settings.llm_model)


def _review_status_from_audit(audit: dict[str, Any]) -> str:
    audit_status = str(audit.get("audit_status") or "").strip().lower()
    risk_level = str(audit.get("risk_level") or "low").strip().lower()
    if audit_status == "failed" or risk_level == "high":
        return "rejected"
    if audit_status == "warning" or risk_level in {"medium", "high"}:
        return "warning"
    return "passed"


def _review_status_label(value: Any) -> str:
    if value == "rejected":
        return "未通过"
    if value == "warning":
        return "存在风险"
    if value == "passed":
        return "通过"
    return str(value or "已完成")


def _review_stage_summary(output: dict[str, Any]) -> str:
    risk_level = str(output.get("risk_level") or "low").strip().lower()
    review_status = str(output.get("review_status") or "").strip().lower()
    if review_status.startswith("preview_"):
        if review_status == "preview_failed":
            return "预览检查未通过，建议重新生成预览。"
        if review_status == "preview_warning":
            return "预览检查存在风险，可确认方向后生成正式课程。"
        return "预览检查通过，可生成正式课程。"
    audit = output.get("audit") if isinstance(output.get("audit"), dict) else {}
    should_regenerate = bool(audit.get("should_regenerate")) if isinstance(audit, dict) else False
    if review_status == "rejected" or (risk_level == "high" and should_regenerate):
        return "质量审核不通过，建议重新生成。"
    if risk_level == "high":
        return "质量审核发现高风险问题，建议修正。"
    if review_status == "warning" or risk_level == "medium":
        return "质量审核存在中等风险，建议优化。"
    return "质量审核通过。"


def _clamp_ratio(value: Any, *, default: float) -> float:
    try:
        ratio = float(value)
    except (TypeError, ValueError):
        ratio = default
    return max(0.0, min(ratio, 1.0))


def _to_ratio_decimal(value: float) -> Decimal:
    return Decimal(str(_clamp_ratio(value, default=0.0))).quantize(Decimal("0.0001"))


def _audit_summary(audit: dict[str, Any]) -> str:
    suggestions = _string_list(audit.get("revision_suggestions"))
    audit_status = str(audit.get("audit_status") or "").strip().lower()
    risk_level = str(audit.get("risk_level") or "low").strip().lower()
    should_regenerate = bool(audit.get("should_regenerate"))
    if audit_status == "pass" and risk_level == "low":
        return "课程内容与学习目标匹配，难度和知识覆盖基本符合当前学习者。"
    if audit_status == "failed" or (risk_level == "high" and should_regenerate):
        return "质量审核不通过，建议重新生成后再发布。"
    if risk_level == "high":
        return "质量审核发现高风险问题，建议修正后再发布。"
    if risk_level == "medium":
        return "质量审核存在中等风险，建议优化后发布。"
    if suggestions:
        return f"质量审核完成，建议优化：{'；'.join(suggestions[:3])}"
    return "质量审核完成，建议发布前人工复核重点章节与测评题。"


def _string_list(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, list):
        return [str(item) for item in value if item is not None and str(item).strip()]
    if isinstance(value, tuple | set):
        return [str(item) for item in value if item is not None and str(item).strip()]
    text = str(value).strip()
    return [text] if text else []


def _safe_int(value: Any, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _dedupe(values: list[str]) -> list[str]:
    result: list[str] = []
    seen: set[str] = set()
    for value in values:
        normalized = value.strip()
        if not normalized or normalized in seen:
            continue
        result.append(normalized)
        seen.add(normalized)
    return result


def _topic(goal: LearningGoal) -> str:
    return goal.topic or _fallback_topic(goal.raw_input)


def _fallback_topic(raw_input: str) -> str:
    normalized = " ".join(raw_input.strip().split())
    if not normalized:
        return "个性化学习主题"
    for marker in ("当前基础：", "期望难度：", "预计时长：", "偏好方式："):
        marker_index = normalized.find(marker)
        if marker_index > 0:
            normalized = normalized[:marker_index].strip()
    return normalized[:40] or "个性化学习主题"


def _difficulty(goal: LearningGoal) -> str:
    depth = goal.target_depth or ""
    if "深入" in depth or "advanced" in depth.lower():
        return "进阶"
    if "概念" in depth or "concept" in depth.lower():
        return "入门"
    return "中级"


def _difficulty_level(value: Any) -> int | None:
    text = str(value or "").strip().lower()
    if not text:
        return None
    if any(keyword in text for keyword in ("高级", "进阶", "advanced", "hard", "深入")):
        return 3
    if any(keyword in text for keyword in ("中级", "intermediate", "medium", "项目", "实操")):
        return 2
    if any(keyword in text for keyword in ("入门", "基础", "beginner", "easy", "概念")):
        return 1
    return None


def _default_weak_points(goal: LearningGoal) -> list[str]:
    topic = _topic(goal)
    return [f"{topic}基础概念", f"{topic}项目实践"]


def _now() -> datetime:
    return datetime.now(timezone.utc)
