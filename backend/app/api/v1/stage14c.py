"""Stage 14C PBL + STORM API（docs/designs/stage14-14c-... §3.3）。

端点：
- PBL：`POST /pbl/templates/{course_id}/seed`、`POST /pbl/sessions`、`POST /pbl/sessions/{uuid}/submissions`、`GET /pbl/sessions/{uuid}`；
- STORM：`POST /storm/notes`（course_id + topic → 研究笔记，含引用证据）。

所有端点受 pbl_enabled / storm_enabled 开关控制；关闭时返回明确 feature_disabled。
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.deps import get_current_user
from app.core.response import success_response
from app.db.session import get_db
from app.models.course import Course, UserCourse
from app.models.pbl import PblEvaluation, PblSession, PblSubmission, PblTemplate
from app.models.storm import CourseKnowledgeBinding
from app.models.user import UserAccount
from app.schemas.scene import DataScope
from app.services.pbl_service import (
    PblError,
    create_pbl_session,
    seed_pbl_templates,
    submit_pbl_artifact,
)
from app.services.course_knowledge_binding_service import (
    resolve_active_course_knowledge_binding,
)
from app.services.storm_lite_service import (
    StormDisabledError,
    generate_storm_note,
    persist_storm_note,
)

router = APIRouter(prefix="", tags=["stage14c"])


class PblCreateSessionRequest(BaseModel):
    model_config = {"extra": "forbid"}

    template_id: int = Field(ge=1)


class PblSubmitRequest(BaseModel):
    model_config = {"extra": "forbid"}

    microtask_key: str = Field(min_length=2, max_length=64)
    payload: dict


class PblEnvelopeV1(BaseModel):
    code: int
    message: str
    data: dict
    trace_id: str | None = None


def _require_pbl_enabled() -> None:
    if not get_settings().pbl_enabled:
        raise HTTPException(status_code=400, detail="feature_disabled: pbl_enabled=false")


def _require_storm_enabled() -> None:
    if not get_settings().storm_enabled:
        raise HTTPException(
            status_code=400, detail="feature_disabled: storm_enabled=false"
        )


def _get_owned_session(db: Session, session_uuid: str, user: UserAccount) -> PblSession:
    session = db.scalar(
        select(PblSession).where(PblSession.session_uuid == session_uuid)
    )
    if session is None or session.user_id != user.id:
        raise HTTPException(status_code=404, detail="pbl session not found")
    return session


def _require_course_owner_or_admin(course: Course, user: UserAccount) -> None:
    """审查 #10（P0）修复：课程级写操作（seed/STORM）仅限属主或 admin。"""
    if user.role == "admin" or course.user_id == user.id:
        return
    raise HTTPException(status_code=403, detail="course write access denied")


def _require_template_course_access(
    db: Session, *, template: PblTemplate, user: UserAccount
) -> Course:
    """Session creation is a course access operation, not a global template lookup."""
    course = db.get(Course, template.course_id)
    if course is None:
        raise HTTPException(status_code=404, detail="pbl template not found")
    _require_course_access(db, course=course, user=user)
    return course


def _require_course_access(
    db: Session, *, course: Course, user: UserAccount
) -> None:
    """Use the same enrolled/published course visibility rule for template reads.

    A PBL template contains the course's assignment structure, so knowing a
    numeric course id must not reveal it to an unrelated signed-in account.
    """
    if user.role == "admin" or course.user_id == user.id:
        return
    enrolled = db.scalar(
        select(UserCourse.id).where(
            UserCourse.user_id == user.id,
            UserCourse.course_id == course.id,
        )
    )
    if course.status == "published" or enrolled is not None:
        return
    raise HTTPException(status_code=403, detail="pbl template course access denied")


def _public_pbl_template(template: PblTemplate) -> dict:
    """Return only the executable learner-facing template contract.

    Database JSON is treated as untrusted at this boundary.  The client needs
    names, whitelisted payload keys and deterministic scoring rules in order to
    construct a valid submission; it never receives internal mapping/decision
    data and malformed stored rules fail closed rather than being rendered.
    """
    schema = template.milestone_schema
    whitelist = template.tool_whitelist
    if (
        not isinstance(schema, list)
        or not isinstance(whitelist, list)
        or any(not isinstance(item, str) or not item.strip() for item in whitelist)
        or template.data_scope not in {"demo", "formal", "test"}
    ):
        raise HTTPException(status_code=409, detail="pbl template contract invalid")

    milestones: list[dict] = []
    for milestone in schema:
        if not isinstance(milestone, dict):
            raise HTTPException(status_code=409, detail="pbl template contract invalid")
        milestone_key = milestone.get("milestone")
        title = milestone.get("title")
        microtasks = milestone.get("microtasks")
        if (
            not isinstance(milestone_key, str)
            or not milestone_key.strip()
            or not isinstance(title, str)
            or not title.strip()
            or not isinstance(microtasks, list)
            or not microtasks
        ):
            raise HTTPException(status_code=409, detail="pbl template contract invalid")
        public_microtasks: list[dict] = []
        for microtask in microtasks:
            if not isinstance(microtask, dict):
                raise HTTPException(status_code=409, detail="pbl template contract invalid")
            key = microtask.get("key")
            microtask_title = microtask.get("title")
            expected_keys = microtask.get("expected_keys")
            max_score = microtask.get("max_score")
            criteria = microtask.get("criteria")
            if (
                not isinstance(key, str)
                or not key.strip()
                or not isinstance(microtask_title, str)
                or not microtask_title.strip()
                or not isinstance(expected_keys, list)
                or not expected_keys
                or any(
                    not isinstance(expected_key, str) or not expected_key.strip()
                    for expected_key in expected_keys
                )
                or not isinstance(max_score, int)
                or isinstance(max_score, bool)
                or max_score <= 0
                or not isinstance(criteria, list)
                or not criteria
            ):
                raise HTTPException(status_code=409, detail="pbl template contract invalid")
            public_criteria: list[dict] = []
            for criterion in criteria:
                if not isinstance(criterion, dict):
                    raise HTTPException(status_code=409, detail="pbl template contract invalid")
                name = criterion.get("name")
                weight = criterion.get("weight")
                if (
                    not isinstance(name, str)
                    or not name.strip()
                    or not isinstance(weight, int)
                    or isinstance(weight, bool)
                    or weight <= 0
                ):
                    raise HTTPException(status_code=409, detail="pbl template contract invalid")
                public_criteria.append({"name": name, "weight": weight})
            public_microtasks.append(
                {
                    "key": key,
                    "title": microtask_title,
                    "expected_keys": list(expected_keys),
                    "max_score": max_score,
                    "criteria": public_criteria,
                }
            )
        milestones.append(
            {
                "milestone": milestone_key,
                "title": title,
                "microtasks": public_microtasks,
            }
        )
    return {
        "template_id": template.id,
        "template_uuid": template.template_id,
        "title": template.title,
        "ruleset_version": template.ruleset_version,
        "data_scope": template.data_scope,
        "tool_whitelist": list(whitelist),
        "milestone_schema": milestones,
    }


def _resolve_course_knowledge_binding(
    db: Session, course: Course, *, data_scope: DataScope
) -> CourseKnowledgeBinding | None:
    """Return an active binding only while its release/index lineage holds.

    A persisted ``active`` status alone is not retrieval truth: an index
    pointer can move and a content release can be revoked after binding.
    The shared service rechecks both transitions and returns ``None`` so the
    learner-facing endpoint fails closed as ``knowledge_insufficient``.
    """

    return resolve_active_course_knowledge_binding(
        db,
        course_id=course.id,
        data_scope=data_scope,
    )


@router.post("/pbl/templates/{course_id}/seed", response_model=PblEnvelopeV1)
def seed_pbl(
    course_id: int,
    user: UserAccount = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    _require_pbl_enabled()
    course = db.get(Course, course_id)
    if course is None:
        raise HTTPException(status_code=404, detail="course not found")
    _require_course_owner_or_admin(course, user)  # 审查 #10（P0）修复
    template = seed_pbl_templates(db, course_id)
    db.commit()
    public_template = _public_pbl_template(template)
    return success_response(
        data={
            "template_id": template.id,
            "template_uuid": template.template_id,
            "title": template.title,
            "tool_whitelist": template.tool_whitelist,
            "template": public_template,
        }
    )


@router.get("/pbl/templates/{course_id}", response_model=PblEnvelopeV1)
def list_pbl_templates(
    course_id: int,
    user: UserAccount = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    """List active PBL templates for a course the current user can access."""
    _require_pbl_enabled()
    course = db.get(Course, course_id)
    if course is None:
        raise HTTPException(status_code=404, detail="course not found")
    _require_course_access(db, course=course, user=user)
    templates = db.scalars(
        select(PblTemplate)
        .where(PblTemplate.course_id == course_id, PblTemplate.status == "active")
        .order_by(PblTemplate.created_at.desc(), PblTemplate.id.desc())
    ).all()
    return success_response(
        data={
            "course_id": course_id,
            "items": [_public_pbl_template(template) for template in templates],
        }
    )


@router.post("/pbl/sessions", response_model=PblEnvelopeV1)
def start_pbl_session(
    payload: PblCreateSessionRequest,
    user: UserAccount = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    _require_pbl_enabled()
    template = db.get(PblTemplate, payload.template_id)
    if template is None or template.status != "active":
        raise HTTPException(status_code=404, detail="pbl template not found")
    _require_template_course_access(db, template=template, user=user)
    try:
        session = create_pbl_session(
            db, user_id=user.id, template_id=payload.template_id
        )
    except PblError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    return success_response(
        data={
            "session_uuid": session.session_uuid,
            "status": session.status,
            "milestone_index": session.milestone_index,
        }
    )


@router.post("/pbl/sessions/{session_uuid}/submissions", response_model=PblEnvelopeV1)
def submit_pbl(
    session_uuid: str,
    payload: PblSubmitRequest,
    user: UserAccount = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    _require_pbl_enabled()
    session = _get_owned_session(db, session_uuid, user)
    try:
        evaluation = submit_pbl_artifact(
            db,
            session=session,
            microtask_key=payload.microtask_key,
            payload=payload.payload,
        )
    except PblError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.commit()
    return success_response(
        data={
            "submission_id": evaluation.submission_id,
            "score": evaluation.score,
            "max_score": evaluation.max_score,
            "passed": evaluation.passed,
            "criteria": evaluation.criteria,
            "evaluator": evaluation.evaluator,
        }
    )


@router.get("/pbl/sessions/{session_uuid}", response_model=PblEnvelopeV1)
def get_pbl_session(
    session_uuid: str,
    user: UserAccount = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    _require_pbl_enabled()
    session = _get_owned_session(db, session_uuid, user)
    submissions = db.scalars(
        select(PblSubmission)
        .where(PblSubmission.session_id == session.id)
        .order_by(PblSubmission.id)
    ).all()
    evaluation_ids = [s.id for s in submissions]
    evaluations = (
        db.scalars(
            select(PblEvaluation).where(PblEvaluation.submission_id.in_(evaluation_ids))
        ).all()
        if evaluation_ids
        else []
    )
    eval_by_submission = {e.submission_id: e for e in evaluations}
    items = []
    for sub in submissions:
        ev = eval_by_submission.get(sub.id)
        items.append(
            {
                "microtask_key": sub.microtask_key,
                "submitted_at": sub.submitted_at.isoformat(),
                "score": ev.score if ev else None,
                "max_score": ev.max_score if ev else None,
                "passed": ev.passed if ev else None,
                "checksum": sub.checksum_sha256,
            }
        )
    return success_response(
        data={
            "session_uuid": session.session_uuid,
            "status": session.status,
            "milestone_index": session.milestone_index,
            "submissions": items,
        }
    )


class StormNoteRequest(BaseModel):
    model_config = {"extra": "forbid"}

    course_id: int = Field(ge=1)
    topic: str = Field(min_length=2, max_length=200)
    data_scope: DataScope = "demo"


@router.post("/storm/notes", response_model=PblEnvelopeV1)
def create_storm_note(
    payload: StormNoteRequest,
    user: UserAccount = Depends(get_current_user),
    db: Session = Depends(get_db),
) -> dict:
    _require_storm_enabled()
    course = db.get(Course, payload.course_id)
    if course is None:
        raise HTTPException(status_code=404, detail="course not found")
    _require_course_owner_or_admin(course, user)  # 审查 #10（P0）修复
    if payload.data_scope == "test" and user.role != "admin":
        raise HTTPException(status_code=403, detail="test scope requires admin")
    if payload.data_scope == "formal":
        raise HTTPException(
            status_code=409,
            detail="formal_scope_not_available: STORM is Pilot/Test-Demo only",
        )
    binding = _resolve_course_knowledge_binding(
        db, course, data_scope=payload.data_scope
    )
    try:
        note = generate_storm_note(
            db, topic=payload.topic, binding=binding
        )
    except StormDisabledError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    artifact = persist_storm_note(
        db,
        course_id=payload.course_id,
        topic=payload.topic,
        note=note,
        owner_user_id=user.id,
        binding=binding,
    )
    db.commit()
    return success_response(
        data={
            "note": note,
            "artifact_uuid": artifact.artifact_uuid,
            "execution_mode": note.get("execution_mode"),
        }
    )
