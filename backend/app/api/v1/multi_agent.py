"""Stage 11B multi-agent dispute protocol API（离线只读 + 受控模拟）。

端点：
- `POST /multi-agent/tasks`：从生成任务创建协作任务（Idempotency-Key 幂等）；
- `POST /multi-agent/tasks/{task_id}/start`：开始协作（NOT_STARTED -> PROPOSING）；
- `POST /multi-agent/tasks/{task_id}/simulate`：mock 替身模拟多角色独立调用
  （**仅 demo/test 作用域**；正式作用域拒绝，防止模拟结果进入正式产物）；
- `GET /multi-agent/tasks/{task_id}/collaboration`：协作过程只读快照（trace）。

可见性：任务属主/管理员可读；匿名无权 404；响应统一 success_response。
本 API 不发起任何真实 Provider 调用（11B 正式接入 FORMAL_BLOCKED）。
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, Request
from pydantic import BaseModel, Field, ConfigDict
from sqlalchemy.orm import Session

from app.core.deps import get_current_user
from app.core.response import success_response
from app.db.session import get_db
from app.models.generation import GenerationTask
from app.models.user import UserAccount
from app.services import multi_agent_service as svc

router = APIRouter(prefix="/multi-agent", tags=["multi-agent"])

_SIMULATABLE_SCOPES = ("demo", "test")


class CreateMultiAgentTaskRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    generation_task_id: int = Field(ge=1)


class SimulateRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_intervention_round: int | None = Field(default=None, ge=1, le=3)


class CollaborationEnvelopeV1(BaseModel):
    code: int
    message: str
    data: dict[str, Any]
    trace_id: str | None = None


def _raise_protocol_conflict(
    db: Session,
    exc: svc.MultiAgentProtocolError,
) -> None:
    """Return protocol/runtime fences as an explicit client-visible conflict.

    The API never exposes a worker lease or accepts a client-supplied truth
    label.  When the service rejects the linked GenerationTask state, rolling
    back this request and returning 409 makes the refusal visible instead of
    turning it into an unhandled 500 or silently proceeding with a mock trace.
    """
    db.rollback()
    raise HTTPException(status_code=409, detail=str(exc)) from exc


def _get_task_for_user(
    db: Session,
    user_id: int,
    task_id: int,
) -> GenerationTask:
    task = db.get(GenerationTask, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="generation task not found")
    if task.user_id != user_id:
        raise HTTPException(status_code=404, detail="generation task not found")
    return task


def _get_multi_agent_task_for_user(
    db: Session,
    user: UserAccount,
    task_id: int,
) -> svc.MultiAgentTask:
    """多智能体任务属主校验（审查 #5 P0 修复）。

    start/simulate/collaboration 此前无属主校验，任何登录用户可驱动他人任务。
    这里通过 generation_task.user_id 判定属主；admin 可读；非属主一律 404
    （防枚举）。
    """
    task = db.get(svc.MultiAgentTask, task_id)
    if task is None:
        raise HTTPException(status_code=404, detail="multi-agent task not found")
    if user.role == "admin":
        return task
    generation = db.get(GenerationTask, task.generation_task_id)
    if generation is None or generation.user_id != user.id:
        raise HTTPException(status_code=404, detail="multi-agent task not found")
    return task


@router.post("/tasks", response_model=CollaborationEnvelopeV1)
def create_multi_agent_task(
    payload: CreateMultiAgentTaskRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(get_current_user),
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key"),
):
    _get_task_for_user(db, current_user.id, payload.generation_task_id)
    try:
        task = svc.create_multi_agent_task(
            db,
            generation_task_id=payload.generation_task_id,
            # Stage 11B has no authorized Provider executor.  Truth is server-owned
            # and deliberately remains demo/offline; clients cannot claim formal or
            # real_provider through this API.
            data_scope="demo",
            execution_mode="offline_rule",
            provider_role="none",
            idempotency_key=idempotency_key,
        )
    except svc.MultiAgentProtocolError as exc:
        _raise_protocol_conflict(db, exc)
    db.commit()
    db.refresh(task)
    return success_response(
        data={
            "task_id": task.id,
            "contract_version": task.contract_version,
            "state": task.state,
            "generation_task_id": task.generation_task_id,
            "data_scope": task.data_scope,
        },
        trace_id=request.state.trace_id,
    )


@router.post("/tasks/{task_id}/start", response_model=CollaborationEnvelopeV1)
def start_multi_agent_task(
    task_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(get_current_user),
):
    task = _get_multi_agent_task_for_user(db, current_user, task_id)
    try:
        task = svc.start_collaboration(db, task.id)
    except svc.MultiAgentProtocolError as exc:
        _raise_protocol_conflict(db, exc)
    db.commit()
    db.refresh(task)
    return success_response(
        data={"task_id": task.id, "state": task.state, "current_round": task.current_round},
        trace_id=request.state.trace_id,
    )


@router.post("/tasks/{task_id}/simulate", response_model=CollaborationEnvelopeV1)
def simulate_multi_agent_task(
    task_id: int,
    payload: SimulateRequest,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(get_current_user),
):
    """mock 替身模拟多角色独立调用（仅 demo/test；formal 拒绝）。

    模拟结果只用于演示协作过程与 trace 可审计性，不得进入正式产物。
    """
    existing = _get_multi_agent_task_for_user(db, current_user, task_id)
    if existing.data_scope == "formal":
        raise HTTPException(
            status_code=403,
            detail="simulate is not allowed in formal scope",
        )
    try:
        task = svc.simulate_collaboration(
            db,
            generation_task_id=existing.generation_task_id,
            data_scope=existing.data_scope,
            execution_mode=existing.execution_mode,
            user_intervention_round=payload.user_intervention_round,
            task_id=existing.id,
        )
    except svc.MultiAgentProtocolError as exc:
        _raise_protocol_conflict(db, exc)
    db.commit()
    snapshot = svc.collaboration_snapshot(db, task.id)
    return success_response(
        data={
            "task_id": task.id,
            "state": task.state,
            "current_round": task.current_round,
            "trace": snapshot,
        },
        trace_id=request.state.trace_id,
    )


@router.get("/tasks/{task_id}/collaboration", response_model=CollaborationEnvelopeV1)
def get_collaboration_trace(
    task_id: int,
    request: Request,
    db: Session = Depends(get_db),
    current_user: UserAccount = Depends(get_current_user),
):
    task = _get_multi_agent_task_for_user(db, current_user, task_id)
    snapshot = svc.collaboration_snapshot(db, task.id)
    return success_response(
        data={
            "task_id": task.id,
            "contract_version": task.contract_version,
            "state": task.state,
            "current_round": task.current_round,
            "execution_mode": task.execution_mode,
            "provider_role": task.provider_role,
            "data_scope": task.data_scope,
            "trace": snapshot,
        },
        trace_id=request.state.trace_id,
    )
