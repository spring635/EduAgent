"""Stage 10 Scene/Action/Player Progress API（docs/designs/stage10-... §12 实施顺序 3）。

端点：
- `GET /courses/{course_id}/scenes?scope=`：课程 Scene 列表（含 actions 引用与发布状态）；
- `GET /courses/{course_id}/scenes/{scene_id}?scope=`：单个 Scene（含 Actions 详情与 blocker）；
- `PUT /courses/{course_id}/scenes/{scene_id}/progress`：保存播放进度（幂等 + generation）；
- `GET /courses/{course_id}/scenes/{scene_id}/progress`：恢复播放进度（revision 匹配判断）。

可见性：与 content-blocks 一致（published 公开 / admin / 属主 / user_course），
匿名无权 404、登录无权 403、课程不存在 404；`scope` 必传；`test` scope 仅管理员。
响应统一走 success_response 包装（前端 request.ts 依赖 code=200）。
本接口不提供 Scene/Action 写入口（物化由生成链服务层完成，本阶段只读 + 进度写入）。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy.orm import Session

from app.core.deps import get_current_user, get_optional_current_user
from app.core.response import success_response
from app.db.session import get_db
from app.models.course import Course, UserCourse
from app.models.user import UserAccount
from app.schemas.scene import DataScope, PlayerProgress, TypedScene, TypedSceneAction
from app.services.player_progress_service import (
    load_latest_progress,
    resume_available,
    save_progress,
)
from app.services.scene_player_outbox_service import (
    current_scene_generation,
    dispatch_scene_player_outbox,
    enqueue_scene_learning_event_outbox,
)
from app.services.scene_service import (
    load_active_scene,
    scene_publishable,
    validate_action_executable,
)

router = APIRouter(prefix="/courses", tags=["scenes"])


class SceneSummary(BaseModel):
    """Scene 列表项（不含 Actions 详情，避免大载荷）。"""

    model_config = {"extra": "forbid"}

    scene_id: str
    course_id: int
    position: int
    title: str
    scene_type: str
    chapter_key: str | None = None
    data_scope: str
    execution_mode: str
    provider_role: str
    legacy: bool
    content_revision_hash: str | None = None
    publishable: bool
    blockers: list[str] = Field(default_factory=list)


class SceneDetail(BaseModel):
    """单个 Scene 详情：Scene + Actions（解码失败 Action 进入 blockers）。"""

    model_config = {"extra": "forbid"}

    scene: TypedScene
    actions: list[TypedSceneAction]
    blockers: list[str] = Field(default_factory=list)
    resume_available: bool = False
    resume_status: str | None = None
    last_action_position: int = 0
    # 与 progress.generation 同源。客户端重开时必须基于此代际递增，不能把
    # 已终态的旧进度误写回 generation=0。
    resume_generation: int = 0


class SceneListEnvelopeV1(BaseModel):
    code: int
    message: str
    data: list[SceneSummary]
    trace_id: str | None = None


class SceneDetailEnvelopeV1(BaseModel):
    code: int
    message: str
    data: SceneDetail
    trace_id: str | None = None


class ProgressEnvelopeV1(BaseModel):
    code: int
    message: str
    data: dict[str, Any]
    trace_id: str | None = None


def _can_access_course(db: Session, course: Course, user: UserAccount | None) -> bool:
    """可见性校验（与 content_blocks 一致）：published 公开 / admin / 属主 / user_course。"""
    if course.status == "published":
        return True
    if user is None:
        return False
    if user.role == "admin":
        return True
    if course.user_id == user.id:
        return True
    return (
        db.query(UserCourse.id)
        .filter(UserCourse.course_id == course.id, UserCourse.user_id == user.id)
        .first()
        is not None
    )


def _enforce_course_access(db: Session, course_id: int, user: UserAccount | None) -> Course:
    course = db.get(Course, course_id)
    if course is None:
        raise HTTPException(status_code=404, detail="course not found")
    if not _can_access_course(db, course, user):
        if user is None:
            raise HTTPException(status_code=404, detail="course not found")
        raise HTTPException(status_code=403, detail="course access denied")
    return course


def _has_private_course_access(
    db: Session, course: Course, user: UserAccount | None
) -> bool:
    """Return diagnostic access for blocked formal content only.

    与 content_blocks 一致：仅属主与 admin 可查看未通过发布门禁的 formal
    Scene 的 blocker（用于整改），普通用户与匿名不得读取未过门禁内容。
    """
    if user is None:
        return False
    return user.role == "admin" or course.user_id == user.id


def _enforce_scope(scope: DataScope, user: UserAccount | None) -> None:
    if scope == "test" and (user is None or user.role != "admin"):
        raise HTTPException(status_code=403, detail="test scope requires admin")


def _storage_available(db: Session) -> bool:
    from sqlalchemy import inspect as sqlalchemy_inspect

    from app.models.scene import Scene as SceneRow

    return sqlalchemy_inspect(db.get_bind()).has_table(SceneRow.__tablename__)


@router.get("/{course_id}/scenes", response_model=SceneListEnvelopeV1)
def read_course_scenes(
    course_id: int,
    request: Request,
    scope: DataScope = Query(...),
    db: Session = Depends(get_db),
    user: UserAccount | None = Depends(get_optional_current_user),
) -> dict[str, Any]:
    """课程 Scene 列表（只读；scope 必传，formal 只返回 formal 持久化行）。"""
    _enforce_scope(scope, user)
    course = _enforce_course_access(db, course_id, user)
    if not _storage_available(db):
        return success_response(data=[], trace_id=request.state.trace_id)

    from app.models.scene import Scene as SceneRow
    from app.models.scene import SceneRevision as SceneRevisionRow
    from app.services.scene_service import scene_publishable

    rows = (
        db.query(SceneRow)
        .filter(SceneRow.course_id == course_id, SceneRow.data_scope == scope)
        .order_by(SceneRow.id)
        .all()
    )
    summaries: list[SceneSummary] = []
    for row in rows:
        revision = db.get(SceneRevisionRow, row.active_revision_id) if row.active_revision_id else None
        # 审查 #2（P0）修复：revision 身份（course/scene/scope）必须与 scene 行一致，
        # 否则视为跨课程/跨身份指针，按无有效 active revision 处理（不泄漏他课元数据）。
        revision_identity_ok = revision is not None and (
            revision.course_id == row.course_id
            and revision.scene_id == row.scene_id
            and revision.data_scope == row.data_scope
        )
        if revision is None or not revision_identity_ok:
            summaries.append(
                SceneSummary(
                    scene_id=row.scene_id,
                    course_id=row.course_id,
                    position=row.position if hasattr(row, "position") else 0,
                    title=row.scene_id,
                    scene_type="lecture",
                    data_scope=row.data_scope,
                    execution_mode="unknown",
                    provider_role="none",
                    legacy=row.legacy,
                    publishable=False,
                    blockers=["scene has no active revision"]
                    if revision is None
                    else ["scene active revision identity mismatch"],
                )
            )
            continue
        scene, actions, blockers = load_active_scene(
            db, course_id, row.scene_id, data_scope=scope
        )
        if scene is None:
            summaries.append(
                SceneSummary(
                    scene_id=row.scene_id,
                    course_id=row.course_id,
                    position=revision.position,
                    title=revision.title,
                    scene_type=revision.scene_type,
                    chapter_key=revision.chapter_key,
                    data_scope=revision.data_scope,
                    execution_mode=revision.execution_mode,
                    provider_role=revision.provider_role,
                    legacy=revision.legacy,
                    content_revision_hash=revision.revision_hash,
                    publishable=False,
                    blockers=blockers,
                )
            )
            continue
        publishable, pub_blockers = scene_publishable(db, scene, actions)
        summaries.append(
            SceneSummary(
                scene_id=scene.scene_id,
                course_id=scene.course_id,
                position=scene.position,
                title=scene.title,
                scene_type=scene.scene_type,
                chapter_key=scene.chapter_key,
                data_scope=scene.data_scope,
                execution_mode=scene.execution_mode,
                provider_role=scene.provider_role,
                legacy=scene.legacy,
                content_revision_hash=scene.content_revision_hash,
                publishable=publishable,
                blockers=blockers + pub_blockers,
            )
        )
    # 审查 #1（P0）修复：formal scope 存在未过门禁 scene 时 fail-closed——
    # 匿名 404（防枚举）、登录无权 403，仅属主/admin 可见 blocker 用于整改。
    if scope == "formal" and any(not s.publishable for s in summaries):
        if not _has_private_course_access(db, course, user):
            if user is None:
                raise HTTPException(status_code=404, detail="course not found")
            raise HTTPException(
                status_code=403, detail="formal course publication blocked"
            )
    return success_response(data=[s.model_dump() for s in summaries], trace_id=request.state.trace_id)


@router.get("/{course_id}/scenes/{scene_id}", response_model=SceneDetailEnvelopeV1)
def read_course_scene_detail(
    course_id: int,
    scene_id: str,
    request: Request,
    scope: DataScope = Query(...),
    db: Session = Depends(get_db),
    user: UserAccount | None = Depends(get_optional_current_user),
) -> dict[str, Any]:
    """单个 Scene 详情（含 Actions 与 blocker；不续播判断在此端点给出）。"""
    _enforce_scope(scope, user)
    course = _enforce_course_access(db, course_id, user)
    if not _storage_available(db):
        raise HTTPException(status_code=404, detail="scene not found")

    scene, actions, blockers = load_active_scene(db, course_id, scene_id, data_scope=scope)
    if scene is None:
        raise HTTPException(status_code=404, detail="scene not found")

    # 审查 #1（P0）修复：formal 场景未过发布门禁时 fail-closed——
    # 匿名 404、登录无权 403，仅属主/admin 可见 blocker 用于整改。
    if scope == "formal":
        publishable, pub_blockers = scene_publishable(db, scene, actions)
        if not publishable and not _has_private_course_access(db, course, user):
            if user is None:
                raise HTTPException(status_code=404, detail="course not found")
            raise HTTPException(
                status_code=403, detail="formal course publication blocked"
            )
        blockers = blockers + pub_blockers

    detail = SceneDetail(scene=scene, actions=actions, blockers=blockers)
    # 播放进度（登录用户才读；匿名只读公开场景时跳过）
    if user is not None:
        progress = load_latest_progress(
            db,
            user_id=user.id,
            course_id=course_id,
            scene_id=scene_id,
            data_scope=scope,
            scene_revision_hash=scene.content_revision_hash or "",
        )
        if progress is not None:
            detail.resume_available = resume_available(
                progress, scene.content_revision_hash or ""
            )
            detail.resume_status = progress["status"]
            detail.last_action_position = progress["last_action_position"]
            detail.resume_generation = progress["generation"]
    return success_response(data=detail.model_dump(mode="json"), trace_id=request.state.trace_id)


@router.put("/{course_id}/scenes/{scene_id}/progress", response_model=ProgressEnvelopeV1)
def save_course_scene_progress(
    course_id: int,
    scene_id: str,
    request: Request,
    payload: PlayerProgress,
    scope: DataScope = Query(...),
    db: Session = Depends(get_db),
    user: UserAccount = Depends(get_current_user),
) -> dict[str, Any]:
    """保存播放进度（幂等 + generation 防旧响应；终态不可逆）。

    真值继承（服务端强制，客户端不可控）：
    - user_id 一律取当前认证用户（忽略 payload.user_id，防替他人写进度）；
    - scene_revision_hash 必须等于场景当前内容 hash（旧 revision 409）；
    - execution_mode/provider_role/data_scope 从场景继承，忽略客户端值。
    """
    _enforce_scope(scope, user)
    _enforce_course_access(db, course_id, user)
    if payload.course_id != course_id:
        raise HTTPException(status_code=422, detail="payload course_id mismatch")
    if payload.scene_id != scene_id:
        raise HTTPException(status_code=422, detail="payload scene_id mismatch")

    scene, _, _ = load_active_scene(db, course_id, scene_id, data_scope=scope)
    if scene is None:
        raise HTTPException(status_code=404, detail="scene not found")
    # revision 绑定：旧 revision 进度拒绝（防旧响应覆盖当前内容进度）
    if payload.scene_revision_hash != scene.content_revision_hash:
        raise HTTPException(
            status_code=409,
            detail="scene_revision_hash does not match current scene revision",
        )

    try:
        saved, created = save_progress(
            db,
            user_id=user.id,
            course_id=course_id,
            scene_id=scene_id,
            scene_revision_hash=scene.content_revision_hash or "",
            status=payload.status,
            last_action_position=payload.last_action_position,
            last_block_id=payload.last_block_id,
            generation=payload.generation,
            idempotency_key=payload.idempotency_key,
            # 真值继承：以场景为准，客户端提供的 execution_mode/provider_role/data_scope 被忽略
            execution_mode=scene.execution_mode,
            provider_role=scene.provider_role,
            data_scope=scene.data_scope,
        )
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    db.commit()
    return success_response(
        data={"saved": saved, "created": created}, trace_id=request.state.trace_id
    )


@router.get("/{course_id}/scenes/{scene_id}/progress", response_model=ProgressEnvelopeV1)
def read_course_scene_progress(
    course_id: int,
    scene_id: str,
    request: Request,
    scope: DataScope = Query(...),
    db: Session = Depends(get_db),
    user: UserAccount = Depends(get_current_user),
) -> dict[str, Any]:
    """恢复播放进度：返回进度与 resume_available（revision 匹配判断）。"""
    _enforce_scope(scope, user)
    _enforce_course_access(db, course_id, user)

    scene, _, _ = load_active_scene(db, course_id, scene_id, data_scope=scope)
    if scene is None:
        raise HTTPException(status_code=404, detail="scene not found")

    progress = load_latest_progress(
        db,
        user_id=user.id,
        course_id=course_id,
        scene_id=scene_id,
        data_scope=scope,
        scene_revision_hash=scene.content_revision_hash or "",
    )
    return success_response(
        data={
            "progress": progress,
            "resume_available": resume_available(
                progress, scene.content_revision_hash or ""
            )
            if progress is not None
            else False,
        },
        trace_id=request.state.trace_id,
    )


class SceneEventIn(BaseModel):
    """场景互动事件入参（§6 LearningEvent 映射；幂等键必传防重复）。"""

    model_config = {"extra": "forbid"}

    event_type: str = Field(min_length=1, max_length=64)
    idempotency_key: str = Field(min_length=1, max_length=160)
    scene_revision_hash: str = Field(min_length=64, max_length=64)
    action_id: str | None = Field(default=None, min_length=1, max_length=64)
    action_type: str | None = Field(default=None, min_length=1, max_length=32)
    position: int | None = Field(default=None, ge=1)
    widget_type: str | None = Field(default=None, min_length=1, max_length=32)
    block_id: str | None = Field(default=None, min_length=1, max_length=64)
    step_count: int | None = Field(default=None, ge=1)
    correct: bool | None = None
    attempts: int | None = Field(default=None, ge=1)


class SceneEventEnvelopeV1(BaseModel):
    code: int
    message: str
    data: dict[str, Any]
    trace_id: str | None = None


@router.post("/{course_id}/scenes/{scene_id}/events", response_model=SceneEventEnvelopeV1)
def record_course_scene_event(
    course_id: int,
    scene_id: str,
    request: Request,
    payload: SceneEventIn,
    scope: DataScope = Query(...),
    db: Session = Depends(get_db),
    user: UserAccount = Depends(get_current_user),
) -> dict[str, Any]:
    """记录场景互动学习事件（观察事件，不投影掌握；幂等键防重复）。"""
    _enforce_scope(scope, user)
    _enforce_course_access(db, course_id, user)

    scene, actions, action_blockers = load_active_scene(
        db, course_id, scene_id, data_scope=scope
    )
    if scene is None:
        raise HTTPException(status_code=404, detail="scene not found")
    # revision 绑定：事件必须携带当前场景内容 hash（旧 revision 事件拒绝）
    if payload.scene_revision_hash != scene.content_revision_hash:
        raise HTTPException(
            status_code=409,
            detail="scene_revision_hash does not match current scene revision",
        )

    from app.schemas.scene import is_action_type

    # 白名单校验：action_type/widget_type 必须 ∈ 冻结集合（非可选降级）
    if payload.event_type == "scene_action_executed":
        if not payload.action_type or not is_action_type(payload.action_type):
            raise HTTPException(
                status_code=422, detail=f"action_type {payload.action_type!r} not in ACTION_TYPES whitelist"
            )
        if not payload.action_id:
            raise HTTPException(status_code=422, detail="action_id required")
        active_action = next(
            (item for item in actions if item.action_id == payload.action_id),
            None,
        )
        if active_action is None:
            # ``load_active_scene`` has already filtered action rows whose
            # scene/revision/truth/Block binding does not hold.  Do not let a
            # client turn an arbitrary whitelisted action into a learning
            # event merely by naming the current scene.
            detail = "action is not an active action of the current scene"
            if action_blockers:
                detail += "; active scene contains blocked action references"
            raise HTTPException(status_code=422, detail=detail)
        declared_action = next(
            (item for item in scene.actions if item.action_id == active_action.action_id),
            None,
        )
        if (
            declared_action is None
            or declared_action.position != active_action.position
            or declared_action.content_hash != active_action.content_hash
        ):
            raise HTTPException(
                status_code=409,
                detail="active action does not match the current scene revision",
            )
        if payload.action_type != active_action.action_type:
            raise HTTPException(
                status_code=422,
                detail="action_type does not match the active action",
            )
        if payload.position is not None and payload.position != active_action.position:
            raise HTTPException(
                status_code=422,
                detail="position does not match the active action",
            )
        executable_blockers = validate_action_executable(active_action, scene=scene)
        if executable_blockers:
            raise HTTPException(
                status_code=409,
                detail="active action is blocked: " + "; ".join(executable_blockers),
            )
    if payload.event_type in ("widget_completed", "widget_attempt"):
        allowed_widgets = {"concept_demo", "retrieval_flow_sort", "citation_check"}
        if payload.widget_type not in allowed_widgets:
            raise HTTPException(
                status_code=422, detail=f"widget_type {payload.widget_type!r} not in widget whitelist"
            )
        if payload.block_id not in {ref.block_id for ref in scene.blocks}:
            raise HTTPException(
                status_code=422,
                detail="widget block_id is not declared by current scene",
            )

    # 事件意图先入持久化 outbox。generation 与 attempt 由服务端从当前
    # Scene revision 分配，客户端只能提供自己的重放键，不能声明真值。
    generation = current_scene_generation(
        db,
        user_id=user.id,
        course_id=course_id,
        scene_id=scene_id,
        scene_revision_hash=scene.content_revision_hash or "",
        data_scope=scene.data_scope,
    )
    if payload.event_type == "scene_started":
        event_payload: dict[str, Any] = {"position": 0}
    elif payload.event_type == "scene_action_executed":
        if not payload.action_id or not payload.action_type:
            raise HTTPException(status_code=422, detail="action_id and action_type required")
        event_payload = {
            "action_id": payload.action_id,
            "action_type": payload.action_type,
            "position": payload.position or 1,
        }
    elif payload.event_type == "widget_completed":
        if not payload.widget_type or not payload.block_id:
            raise HTTPException(status_code=422, detail="widget_type and block_id required")
        event_payload = {
            "widget_type": payload.widget_type,
            "block_id": payload.block_id,
            "step_count": payload.step_count or 1,
        }
    elif payload.event_type == "widget_attempt":
        if not payload.widget_type or not payload.block_id:
            raise HTTPException(status_code=422, detail="widget_type and block_id required")
        if payload.correct is None:
            raise HTTPException(
                status_code=422, detail="widget_attempt requires explicit correct flag"
            )
        event_payload = {
            "widget_type": payload.widget_type,
            "block_id": payload.block_id,
            "correct": bool(payload.correct),
            "attempts": payload.attempts or 1,
        }
    elif payload.event_type == "scene_completed":
        event_payload = {}
    else:
        raise HTTPException(status_code=422, detail=f"unknown scene event_type {payload.event_type!r}")

    outbox, outbox_created = enqueue_scene_learning_event_outbox(
        db,
        user_id=user.id,
        course_id=course_id,
        scene_id=scene_id,
        scene_revision_hash=scene.content_revision_hash or "",
        generation=generation,
        event_type=payload.event_type,
        client_idempotency_key=payload.idempotency_key,
        event_payload=event_payload,
        execution_mode=scene.execution_mode,
        provider_role=scene.provider_role,
        data_scope=scene.data_scope,
    )
    # 同步 consumer 只是降低观察事件的延迟；任何失败仍被 dispatcher 写成
    # failed，并在响应中透明返回，不能被直写 LearningEvent 或异常吞掉。
    delivery = dispatch_scene_player_outbox(db, outbox_id=outbox.id)
    db.commit()
    return success_response(
        data={
            "event_id": delivery["event_id"],
            "event_type": payload.event_type,
            "outbox_id": outbox.id,
            "outbox_created": outbox_created,
            "generation": generation,
            "attempt_no": delivery["attempt_no"],
            "delivery_status": delivery["delivery_status"],
            "delivery_attempts": delivery["delivery_attempts"],
            "delivery_error": delivery["last_error"],
        },
        trace_id=request.state.trace_id,
    )
