"""Stage 14C PBL service（docs/designs/stage14-14c-pbl-storm-rfc.md §3.1）。

流程：模板 → 会话 → 提交 → 规则评分（确定性，无 LLM/无代码执行）→
LearningEvent + LearningEventTruth（append-only 事实）→ 掌握度确定性重放
（replay_mastery_projection，幂等 run_key；课程未配置题目映射时返回 None，
不报错、不伪造分数影响）。
"""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models.knowledge import ArtifactSourceLineage
from app.models.mastery import (
    CourseKnowledgePointMapping,
    KnowledgePoint,
    LearningEventTruth,
)
from app.models.pbl import (
    PblEvaluation,
    PblEvaluationEvidenceBinding,
    PblEvidenceDecision,
    PblSession,
    PblSubmission,
    PblTemplate,
)
from app.models.task7 import LearningEvent as Task7LearningEvent

PBL_LEARNING_EVENT_CONTRACT = "stage14.pbl.event.v1"
PBL_EVENT_KIND = "pbl_artifact_evaluated"


class PblError(Exception):
    """PBL 业务错误（携带可读 message）。"""


def _sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


# ---------------------------------------------------------------------------
# 模板种子（RAG 主课程 demo 模板，data_scope=demo，human_authored 结构）
# ---------------------------------------------------------------------------

RAG_PBL_TEMPLATE = {
    "template_id": "pbl-rag-service",
    "title": "RAG 问答服务开发实战",
    "tool_whitelist": ["artifact", "review", "checklist"],
    "ruleset_version": "pbl.rule.v1",
    "milestone_schema": [
        {
            "milestone": "m1",
            "title": "最小可运行 RAG 服务",
            "microtasks": [
                {
                    "key": "m1-t1",
                    "title": "设计检索流程",
                    "knowledge_point_key": "rag-core",
                    "max_score": 5,
                    "expected_keys": ["flow", "components"],
                    "criteria": [
                        {"name": "flow_present", "weight": 3},
                        {"name": "components_listed", "weight": 2},
                    ],
                },
                {
                    "key": "m1-t2",
                    "title": "实现检索函数",
                    "knowledge_point_key": "rag-retrieval",
                    "max_score": 5,
                    "expected_keys": ["code_summary", "verified"],
                    "criteria": [
                        {"name": "code_summary_present", "weight": 3},
                        {"name": "verified_flag", "weight": 2},
                    ],
                },
            ],
        },
        {
            "milestone": "m2",
            "title": "引用与质量检查",
            "microtasks": [
                {
                    "key": "m2-t1",
                    "title": "引用校验清单",
                    "knowledge_point_key": "rag-evidence",
                    "max_score": 5,
                    "expected_keys": ["citations", "checked"],
                    "criteria": [
                        {"name": "citations_present", "weight": 3},
                        {"name": "checked_flag", "weight": 2},
                    ],
                }
            ],
        },
    ],
}


def _nonempty_text_list(value: object) -> bool:
    return isinstance(value, list) and any(
        isinstance(item, str) and bool(item.strip()) for item in value
    )


_CRITERION_PREDICATES = {
    "flow_present": lambda value: isinstance(value, str) and bool(value.strip()),
    "components_listed": _nonempty_text_list,
    "code_summary_present": lambda value: isinstance(value, str) and bool(value.strip()),
    "verified_flag": lambda value: value is True,
    "citations_present": _nonempty_text_list,
    "checked_flag": lambda value: value is True,
}
_CRITERION_KEYS = {
    "flow_present": "flow",
    "components_listed": "components",
    "code_summary_present": "code_summary",
    "verified_flag": "verified",
    "citations_present": "citations",
    "checked_flag": "checked",
}


def _validate_ruleset_microtask(mt: dict) -> None:
    """Compile a microtask ruleset before accepting any user payload.

    A criterion that the evaluator cannot execute is a configuration error;
    it must never receive its weight by default.
    """
    expected = mt.get("expected_keys")
    if not isinstance(expected, list) or not expected or any(
        not isinstance(key, str) or not key for key in expected
    ):
        raise PblError("microtask expected_keys must be a non-empty string list")
    if len(set(expected)) != len(expected):
        raise PblError("microtask expected_keys contains duplicates")
    max_score = mt.get("max_score")
    if not isinstance(max_score, int) or isinstance(max_score, bool) or max_score <= 0:
        raise PblError("microtask max_score must be a positive integer")
    criteria = mt.get("criteria")
    if not isinstance(criteria, list) or not criteria:
        raise PblError("microtask criteria must be a non-empty list")
    total_weight = 0
    seen: set[str] = set()
    for criterion in criteria:
        if not isinstance(criterion, dict):
            raise PblError("microtask criterion must be an object")
        name = criterion.get("name")
        weight = criterion.get("weight")
        if name not in _CRITERION_PREDICATES:
            raise PblError(f"unsupported PBL criterion {name!r}")
        if name in seen:
            raise PblError(f"duplicate PBL criterion {name!r}")
        if not isinstance(weight, int) or isinstance(weight, bool) or weight <= 0:
            raise PblError(f"PBL criterion {name!r} weight must be a positive integer")
        if _CRITERION_KEYS[name] not in expected:
            raise PblError(
                f"PBL criterion {name!r} requires expected key {_CRITERION_KEYS[name]!r}"
            )
        seen.add(name)
        total_weight += weight
    if total_weight != max_score:
        raise PblError("PBL criterion weights must equal max_score")


def _validate_milestone_schema(milestone_schema: object) -> None:
    if not isinstance(milestone_schema, list) or not milestone_schema:
        raise PblError("PBL template milestone_schema must be a non-empty list")
    seen_microtasks: set[str] = set()
    for milestone in milestone_schema:
        if not isinstance(milestone, dict):
            raise PblError("PBL milestone must be an object")
        tasks = milestone.get("microtasks")
        if not isinstance(tasks, list) or not tasks:
            raise PblError("PBL milestone must contain microtasks")
        for mt in tasks:
            if not isinstance(mt, dict) or not isinstance(mt.get("key"), str):
                raise PblError("PBL microtask key is invalid")
            if mt["key"] in seen_microtasks:
                raise PblError(f"duplicate PBL microtask key {mt['key']!r}")
            seen_microtasks.add(mt["key"])
            _validate_ruleset_microtask(mt)


def _validate_template_ruleset(template: PblTemplate) -> None:
    _validate_milestone_schema(template.milestone_schema)


def _storage_template_id(course_id: int) -> str:
    """Return the public template ID; identity is now course + ruleset scoped."""
    del course_id
    return str(RAG_PBL_TEMPLATE["template_id"])


def seed_pbl_templates(db: Session, course_id: int) -> PblTemplate:
    """写入/幂等刷新 RAG 课程 PBL 模板（同 course 重复调用不产生多行）。"""
    # Validate the authored ruleset before it can become an active template.
    _validate_milestone_schema(RAG_PBL_TEMPLATE["milestone_schema"])
    storage_template_id = _storage_template_id(course_id)
    existing = db.scalar(
        select(PblTemplate).where(
            PblTemplate.template_id == storage_template_id,
            PblTemplate.course_id == course_id,
            PblTemplate.ruleset_version == RAG_PBL_TEMPLATE["ruleset_version"],
        )
    )
    if existing is not None:
        return existing
    row = PblTemplate(
        template_id=storage_template_id,
        course_id=course_id,
        title=RAG_PBL_TEMPLATE["title"],
        milestone_schema=RAG_PBL_TEMPLATE["milestone_schema"],
        tool_whitelist=RAG_PBL_TEMPLATE["tool_whitelist"],
        ruleset_version=RAG_PBL_TEMPLATE["ruleset_version"],
        status="active",
        data_scope="demo",
    )
    db.add(row)
    db.flush()
    return row


def _microtask_schema(template: PblTemplate, microtask_key: str) -> dict:
    _validate_template_ruleset(template)
    for milestone in template.milestone_schema:
        for mt in milestone.get("microtasks", []):
            if mt.get("key") == microtask_key:
                return mt
    raise PblError(f"microtask {microtask_key!r} not found in template")


def _validate_payload(mt: dict, payload: dict) -> None:
    if not isinstance(payload, dict):
        raise PblError("payload must be a JSON object")
    expected = set(mt.get("expected_keys", []))
    if not expected:
        raise PblError("microtask has no expected_keys in schema")
    for key, value in payload.items():
        if key not in expected:
            raise PblError(f"payload key {key!r} not in whitelist {sorted(expected)}")
        if isinstance(value, str):
            if len(value) > 2000:
                raise PblError(f"payload key {key!r} too long")
        elif isinstance(value, bool):
            continue
        elif isinstance(value, (int, float)):
            if not (-1e9 <= value <= 1e9):
                raise PblError(f"payload key {key!r} out of range")
        elif isinstance(value, list):
            if len(value) > 50 or any(not isinstance(v, str) or len(v) > 500 for v in value):
                raise PblError(f"payload key {key!r} list constraint violated")
        else:
            raise PblError(f"payload key {key!r} unsupported type")


def _rule_score(mt: dict, payload: dict) -> tuple[int, int, bool, dict]:
    """确定性规则评分（无 LLM；criteria 权重求和，>=60% 即通过）。"""
    _validate_ruleset_microtask(mt)
    total = 0
    for criterion in mt.get("criteria", []):
        name = criterion["name"]
        weight = int(criterion["weight"])
        key = _CRITERION_KEYS[name]
        total += weight if _CRITERION_PREDICATES[name](payload.get(key)) else 0
    max_score = int(mt.get("max_score", 0))
    passed = max_score > 0 and total >= max_score * 0.6
    criteria_detail = {
        "max_score": max_score,
        "earned": total,
        "passed_threshold": max_score * 0.6 if max_score > 0 else 0,
    }
    return total, max_score, passed, criteria_detail


def create_pbl_session(db: Session, *, user_id: int, template_id: int) -> PblSession:
    template = db.get(PblTemplate, template_id)
    if template is None or template.status != "active":
        raise PblError("pbl template not found or inactive")
    if template.data_scope not in {"demo", "test"}:
        raise PblError("formal_scope_not_available: PBL is Pilot/Test-Demo only")
    _validate_template_ruleset(template)
    session = PblSession(
        session_uuid=uuid.uuid4().hex,
        user_id=user_id,
        template_id=template.id,
        milestone_index=0,
        status="in_progress",
        data_scope=template.data_scope,
    )
    db.add(session)
    db.flush()
    return session


def _pbl_evidence_decision_key(
    *,
    template: PblTemplate,
    microtask_key: str,
    mapping: CourseKnowledgePointMapping,
) -> str:
    """Stable administrative Decision identity for one PBL mapping revision."""
    return (
        f"pbl:{template.course_id}:{template.template_id}:{template.ruleset_version}:"
        f"{microtask_key}:{mapping.id}:{mapping.mapping_version}"
    )


def _create_approved_evidence_binding(
    db: Session,
    *,
    evaluation: PblEvaluation,
    template: PblTemplate,
    microtask: dict,
) -> tuple[PblEvaluationEvidenceBinding | None, str]:
    """Create an eligibility binding only from one fully approved evidence chain.

    A PBL rule score is merely an observation unless the active course mapping,
    its resolved/fresh lineage, and the latest versioned administrative Decision
    all agree on the same course, scope and microtask knowledge point.
    """
    knowledge_key = microtask.get("knowledge_point_key")
    if not isinstance(knowledge_key, str) or not knowledge_key:
        return None, "pbl_mapping_not_available"
    candidates = db.execute(
        select(CourseKnowledgePointMapping, KnowledgePoint)
        .join(KnowledgePoint, KnowledgePoint.id == CourseKnowledgePointMapping.knowledge_point_id)
        .where(
            CourseKnowledgePointMapping.course_id == template.course_id,
            CourseKnowledgePointMapping.data_scope == template.data_scope,
            CourseKnowledgePointMapping.review_status == "approved",
            KnowledgePoint.data_scope == template.data_scope,
            KnowledgePoint.status == "active",
            KnowledgePoint.knowledge_key == knowledge_key,
        )
        .order_by(
            CourseKnowledgePointMapping.mapping_version.desc(),
            CourseKnowledgePointMapping.id.desc(),
        )
    ).all()
    if not candidates:
        return None, "pbl_mapping_not_available"

    latest_version = candidates[0][0].mapping_version
    latest = [mapping for mapping, _point in candidates if mapping.mapping_version == latest_version]
    if len(latest) != 1:
        return None, "pbl_mapping_ambiguous"
    mapping = latest[0]
    if mapping.source_lineage_id is None:
        return None, "pbl_mapping_lineage_missing"
    lineage = db.get(ArtifactSourceLineage, mapping.source_lineage_id)
    if (
        lineage is None
        or lineage.data_scope != template.data_scope
        or lineage.resolution_status != "resolved"
        or lineage.freshness_status != "fresh"
        or lineage.review_status != "reviewed"
    ):
        return None, "pbl_mapping_lineage_unverified"

    decision_key = _pbl_evidence_decision_key(
        template=template, microtask_key=microtask["key"], mapping=mapping
    )
    decision = db.scalar(
        select(PblEvidenceDecision)
        .where(PblEvidenceDecision.decision_key == decision_key)
        .order_by(PblEvidenceDecision.decision_revision.desc())
        .limit(1)
    )
    if (
        decision is None
        or decision.status != "approved"
        or decision.course_id != template.course_id
        or decision.data_scope != template.data_scope
    ):
        return None, "pbl_evidence_decision_missing_or_revoked"

    binding = PblEvaluationEvidenceBinding(
        pbl_evaluation_id=evaluation.id,
        course_id=template.course_id,
        approved_mapping_id=mapping.id,
        decision_id=decision.id,
        source_lineage_id=lineage.id,
        mapping_version=mapping.mapping_version,
        data_scope=template.data_scope,
        status="approved",
    )
    db.add(binding)
    db.flush()
    return binding, "pbl_evidence_binding_approved"


def submit_pbl_artifact(
    db: Session,
    *,
    session: PblSession,
    microtask_key: str,
    payload: dict,
) -> PblEvaluation:
    """提交微任务 → 规则评分 → 事实事件 → 掌握度重放。返回评估结果。"""
    settings = get_settings()
    template = db.get(PblTemplate, session.template_id)
    if template is None:
        raise PblError("pbl template missing")
    if template.data_scope not in {"demo", "test"} or session.data_scope not in {"demo", "test"}:
        raise PblError("formal_scope_not_available: PBL is Pilot/Test-Demo only")
    if session.status in {"completed", "abandoned"}:
        raise PblError(f"session status {session.status!r} does not accept submissions")
    existing = db.scalar(
        select(PblSubmission).where(
            PblSubmission.session_id == session.id,
            PblSubmission.microtask_key == microtask_key,
        )
    )
    if existing is not None:
        raise PblError(f"microtask {microtask_key!r} already submitted")
    submission_count = db.scalar(
        select(func.count(PblSubmission.id)).where(PblSubmission.session_id == session.id)
    )
    if int(submission_count or 0) >= settings.pbl_max_submissions_per_session:
        raise PblError("PBL submission budget exhausted for this session")

    mt = _microtask_schema(template, microtask_key)
    _validate_payload(mt, payload)

    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    checksum = _sha256(canonical)
    submission = PblSubmission(
        session_id=session.id,
        microtask_key=microtask_key,
        payload=payload,
        checksum_sha256=checksum,
    )
    db.add(submission)
    db.flush()

    score, max_score, passed, criteria_detail = _rule_score(mt, payload)
    evaluation = PblEvaluation(
        submission_id=submission.id,
        evaluator="rule",
        score=score,
        max_score=max_score,
        passed=passed,
        criteria=criteria_detail,
    )
    db.add(evaluation)
    db.flush()

    evidence_binding, eligibility_reason_code = _create_approved_evidence_binding(
        db, evaluation=evaluation, template=template, microtask=mt
    )
    qualification_status = (
        "eligible" if evidence_binding is not None else "observation_only"
    )

    # LearningEvent + LearningEventTruth（append-only 事实链；幂等 key 防止重复）
    idempotency_key = f"pbl:{session.session_uuid}:{microtask_key}:{checksum}"
    event = Task7LearningEvent(
        user_id=session.user_id,
        course_id=template.course_id,
        event_type=PBL_EVENT_KIND,
        contract_version=PBL_LEARNING_EVENT_CONTRACT,
        source_entity_type="pbl_submission",
        source_entity_id=str(submission.id),
        reason="pbl rule evaluation",
        evidence_payload={
            "evaluation_id": evaluation.id,
            "pbl_evaluation_evidence_binding_id": (
                evidence_binding.id if evidence_binding is not None else None
            ),
            "score": score,
            "max_score": max_score,
        },
        event_payload={
            "contract_version": PBL_LEARNING_EVENT_CONTRACT,
            "event_type": PBL_EVENT_KIND,
            "microtask_key": microtask_key,
            "knowledge_point_key": mt.get("knowledge_point_key"),
            "passed": passed,
            "payload_checksum": checksum,
        },
        source="offline_rule",
        execution_mode="offline_rule",
        fallback_used=False,
        idempotency_key=idempotency_key,
    )
    db.add(event)
    db.flush()

    # The default remains observation-only.  Only the typed binding created
    # above is allowed to make this PBL evidence eligible for a later mastery
    # projection; a raw rule score never promotes itself.
    truth = LearningEventTruth(
        learning_event_id=event.id,
        user_id=session.user_id,
        course_id=template.course_id,
        data_scope=template.data_scope,
        execution_mode="offline_rule",
        provider_role="none",
        event_kind="assessment",
        occurred_at=datetime.now(timezone.utc),
        stable_event_key=idempotency_key,
        is_correct=passed,
        eligibility_contract_version="mastery.eligibility.v1",
        qualification_status=qualification_status,
        eligibility_reason_code=eligibility_reason_code,
    )
    db.add(truth)
    db.flush()

    # Do not replay an observation-only PBL score as mastery evidence.
    db.flush()
    return evaluation
