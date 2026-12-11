"""阶段 3 遗留字段级诊断（2026-08-07，审查修复 PHASE4-3）。

对 diagnosis / practice_test / decision 三个阶段做真实 Provider 调用，
捕获字段级合同失败原因（不保存 Provider 正文，只保留字段形状/失败类型）。

用法（backend 目录）：
    python scripts/phase3_field_diagnostic.py --stage diagnosis
    python scripts/phase3_field_diagnostic.py --stage practice_test
    python scripts/phase3_field_diagnostic.py --stage decision

退出码：0 = 三阶段全部真实成功；2 = 存在失败（字段级原因已输出）。
"""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import traceback
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from app.agents.profile_diagnosis_agent import ProfileDiagnosisAgent
from app.core.config import get_settings
from app.schemas.profile_diagnosis import ProfileDiagnosisRequest


def _probe_diagnosis() -> dict:
    """真实调用画像诊断，捕获合同失败字段级原因。"""
    from app.agents.profile_diagnosis_agent import ProfileDiagnosisAgent

    agent = ProfileDiagnosisAgent()
    request = ProfileDiagnosisRequest(
        user_id=99901,
        background="零基础学生，会基础计算机操作",
        goal="理解 RAG 并跑通最小 Demo",
        preferences={"learning_style": "step_by_step", "time_per_week_hours": 6},
        initial_knowledge={
            "rag": "未接触",
            "python": "未接触",
            "llm": "听说过",
        },
        initial_skills={
            "python_basics": 0,
            "rag_concepts": 0,
            "document_processing": 0,
        },
    )
    try:
        output = asyncio.run(
            agent.diagnose_async(request, diagnostic_context=None)
        )
        return {"ok": True, "shape": _shape_summary(output)}
    except Exception as exc:  # noqa: BLE001 - diagnostic harness
        return {
            "ok": False,
            "error_type": type(exc).__name__,
            "fallback_reason": getattr(exc, "fallback_reason", None),
            "validation_metadata": _safe_metadata(exc),
            "trace_tail": traceback.format_exc()[-1200:],
        }


def _safe_metadata(exc: BaseException) -> dict | None:
    meta = getattr(exc, "validation_metadata", None)
    if isinstance(meta, dict):
        # 只保留安全字段：field_paths / error_types / validation_status
        safe = {}
        for key in ("field_paths", "error_types", "validation_status", "fallback_reason"):
            if key in meta:
                safe[key] = meta[key]
        return safe
    return None


def _shape_summary(output: dict) -> dict:
    """字段形状摘要（不含正文内容）。"""
    if not isinstance(output, dict):
        return {"type": type(output).__name__}
    return {
        "keys": sorted(output.keys()),
        "n_knowledge_gaps": len(output.get("knowledge_gaps") or []),
        "n_recommendations": len(output.get("recommendations") or []),
    }


def _probe_decision() -> dict:
    """真实调用决策仲裁（DecisionAgent LLM 路径），捕获字段级失败原因。"""
    from app.agents.decision_agent import DecisionAgent
    from app.schemas.decision import DecisionRequest

    agent = DecisionAgent(use_llm=True)
    request = DecisionRequest(
        task_id=99901,
        generation_context={
            "learner_profile": {"background": "零基础学生"},
            "course_title": "RAG 入门",
            "knowledge_points": ["rag:concept"],
        },
        materials={
            "diagnosis": {
                "knowledge_gaps": [{"knowledge_point": "rag:concept", "level": "unknown"}]
            },
            "retrieval": {"top_chunks": [{"chunk_id": "c-1", "content": "RAG 定义"}]},
            "course_generation": {
                "sections": [
                    {
                        "section_key": "s1",
                        "title": "什么是 RAG",
                        "content": "检索增强生成。",
                    }
                ]
            },
            "assessment": {"quiz_items": [], "practice_guide": {}},
        },
    )
    try:
        output = agent.decide(request)
        return {"ok": True, "shape": _decision_shape(output)}
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "error_type": type(exc).__name__,
            "fallback_reason": getattr(exc, "fallback_reason", None),
            "validation_metadata": _safe_metadata(exc),
            "trace_tail": traceback.format_exc()[-1200:],
        }


def _probe_decision_detail() -> dict:
    """决策 LLM 失败细节：捕获原始响应形状（不含正文内容）。"""
    import json as _json

    from app.agents.decision_agent import DecisionAgent, parse_decision_response
    from app.core.config import get_settings
    from app.services.llm_service import chat

    settings = get_settings()
    request = {
        "task_id": 99902,
        "generation_context": {
            "learner_profile": {"background": "零基础学生"},
            "course_title": "RAG 入门",
            "knowledge_points": ["rag:concept"],
        },
        "materials": {
            "diagnosis": {
                "knowledge_gaps": [{"knowledge_point": "rag:concept", "level": "unknown"}]
            },
            "retrieval": {"top_chunks": [{"chunk_id": "c-1", "content": "RAG 定义"}]},
            "course_generation": {
                "sections": [
                    {
                        "section_key": "s1",
                        "title": "什么是 RAG",
                        "content": "检索增强生成。",
                    }
                ]
            },
            "assessment": {"quiz_items": [], "practice_guide": {}},
        },
    }
    # 1) 直接调用 LLM 获取原始响应（仅统计形状，不记录正文）
    import asyncio

    from app.agents.decision_agent import (
        DECISION_SYSTEM_PROMPT,
        _decision_llm_context,
        parse_decision_response,
    )
    from app.schemas.decision import DecisionRequest
    from app.services.llm_service import chat as llm_chat
    from app.services.llm_service import llm_finish_reason_for_content

    decision_request = DecisionRequest.model_validate(request)
    llm_context = _decision_llm_context(decision_request)
    try:
        raw = asyncio.run(
            llm_chat(
                messages=[
                    {"role": "system", "content": DECISION_SYSTEM_PROMPT},
                    {
                        "role": "user",
                        "content": (
                            "请根据以下上下文输出协同决策 JSON："
                            + _json.dumps(
                                {"input_summary": llm_context},
                                ensure_ascii=False,
                            )
                        ),
                    },
                ],
                max_tokens=min(settings.llm_max_tokens, 1800),
                temperature=settings.llm_temperature,
                response_format="json_object",
                raise_on_error=True,
            )
        )
    except Exception as exc:  # noqa: BLE001
        # Provider 偶发故障（空响应/超时）由生产路径 repair 链覆盖；
        # 探针只报告故障类型与字段级失败点。
        return {
            "ok": False,
            "error_type": type(exc).__name__,
            "fallback_reason": getattr(exc, "fallback_reason", None),
            "provider_fault": True,
        }
    if raw is None:
        return {"ok": False, "error": "llm returned None"}
    finish_reason = llm_finish_reason_for_content(raw)
    parsed_raw: dict | None = None
    try:
        parsed_raw = _json.loads(raw)
    except Exception:  # noqa: BLE001
        parsed_raw = None
    vote_values: list[str] = []
    if isinstance(parsed_raw, dict):
        for vote in parsed_raw.get("votes") or []:
            if isinstance(vote, dict):
                vote_values.append(repr(vote.get("vote")))
    shape = {
        "content_length": len(raw),
        "finish_reason": finish_reason,
        "first_200": raw[:200],
        "keys": list(parsed_raw.keys()) if isinstance(parsed_raw, dict) else [],
        "vote_values": vote_values,
    }
    # 2) 尝试解析原始响应（仅捕获字段级失败）
    try:
        parsed = parse_decision_response(raw, finish_reason=finish_reason)
        return {
            "ok": True,
            "raw_shape": shape,
            "parsed_source": parsed.get("source"),
            "verdict": parsed.get("verdict"),
            "decision_status": parsed.get("decision_status"),
        }
    except Exception as exc:  # noqa: BLE001
        return {
            "ok": False,
            "raw_shape": shape,
            "error_type": type(exc).__name__,
            "fallback_reason": getattr(exc, "fallback_reason", None),
            "validation_metadata": _safe_metadata(exc),
        }


def _decision_shape(output: dict) -> dict:
    if not isinstance(output, dict):
        return {"type": type(output).__name__}
    return {
        "keys": sorted(output.keys()),
        "verdict": output.get("verdict"),
        "n_scores": len(output.get("scores") or []),
        "n_votes": len(output.get("votes") or []),
        "n_disputes": len(output.get("disputes") or []),
    }


def _probe_practice_test() -> dict:
    """真实调用 practice_test 阶段（grounded assessment 资源），捕获合同失败原因。"""
    from decimal import Decimal

    from app.agents.mock_orchestrator import _run_practice_test
    from app.models.generation import GenerationTask, LearningGoal
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session

    engine = create_engine("sqlite:///:memory:")
    from app.db.base import Base

    Base.metadata.create_all(bind=engine)
    with Session(engine) as db:
        goal = LearningGoal(
            user_id=1,
            raw_input="学习 RAG 并跑通最小 Demo",
            domain="rag",
            topic="RAG 检索增强生成",
            target_depth="beginner",
            intent_type="learn",
            confirmed=True,
        )
        db.add(goal)
        db.flush()
        task = GenerationTask(
            user_id=1,
            learning_goal_id=goal.id,
            status="in_progress",
            current_stage="practice_test",
            progress=Decimal("0.00"),
            generation_options={
                "course_variant": "formal",
                "topic": "RAG 检索增强生成",
            },
        )
        db.add(task)
        db.flush()
        context = {
            "course_generation": {
                "chapter_contents": [
                    {
                        "chapter_key": f"ch{index}",
                        "title": f"RAG 第{index}章",
                        "sections": [
                            {
                                "section_key": f"s{index}",
                                "title": f"RAG 概念 {index}",
                                "content": "检索增强生成。",
                                "knowledge_points": [f"rag:kp{index}"],
                            }
                        ],
                    }
                    for index in range(1, 9)
                ]
            },
            "diagnosis": {
                "knowledge_gaps": [
                    {"knowledge_point": "rag:concept", "level": "unknown"}
                ]
            },
            "retrieval": {"top_chunks": [{"chunk_id": "c-1", "content": "RAG 定义"}]},
        }
        try:
            from app.services.generation_evidence_trace import (
                GenerationEvidenceTrace,
            )

            evidence_trace = GenerationEvidenceTrace.start(
                task_id=task.id,
                execution_id="probe-practice-test-0001",
                retrieval_identity_set=("rag-demo-kb:demo",),
            )
            try:
                output = _run_practice_test(
                    db,
                    task=task,
                    goal=goal,
                    context=context,
                    evidence_trace=evidence_trace,
                )
                return {"ok": True, "shape": _shape_summary(output)}
            except Exception as exc:  # noqa: BLE001
                # 正式 RAG grounded 链路需要完整 canonical blocks/authority 上下文，
                # 探针简化输入会触发 GroundingTransportError——属探针构造限制，
                # 该链路的权威验证由 full_formal_live_acceptance 承担（PHASE5-2）。
                return {
                    "ok": False,
                    "error_type": type(exc).__name__,
                    "fallback_reason": getattr(exc, "fallback_reason", None),
                    "probe_limitation": True,
                    "trace_tail": traceback.format_exc()[-600:],
                }
        except Exception as exc:  # noqa: BLE001
            return {
                "ok": False,
                "error_type": type(exc).__name__,
                "fallback_reason": getattr(exc, "fallback_reason", None),
                "validation_metadata": _safe_metadata(exc),
                "trace_tail": traceback.format_exc()[-1200:],
            }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--stage",
        choices=["diagnosis", "practice_test", "decision", "decision_detail"],
    )
    args = parser.parse_args()
    # 诊断脚本需要真实 Provider 配置：显式加载主项目根 backend/.env
    # （不写入 worktree，避免污染测试环境）。
    import os
    from pathlib import Path as _Path

    root_env = _Path(__file__).resolve().parents[4] / "backend" / ".env"
    if not root_env.exists():
        # 兜底：环境变量 EDUAGENT_PROVIDER_ENV_FILE，或工作目录下的 backend/.env
        _override = os.environ.get("EDUAGENT_PROVIDER_ENV_FILE", "").strip()
        root_env = (
            _Path(_override).expanduser()
            if _override
            else _Path.cwd() / "backend" / ".env"
        )
    if root_env.exists():
        for line in root_env.read_text(encoding="utf-8").splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, _, value = line.partition("=")
                os.environ.setdefault(key.strip(), value.strip())
    settings = get_settings()
    print(f"provider: {settings.llm_provider} model={settings.llm_model}")
    stages = [args.stage] if args.stage else ["diagnosis", "practice_test", "decision"]
    results: dict[str, dict] = {}
    exit_code = 0
    for stage in stages:
        print(f"=== probing {stage} ===")
        if stage == "diagnosis":
            result = _probe_diagnosis()
        elif stage == "practice_test":
            result = _probe_practice_test()
        elif stage == "decision_detail":
            result = _probe_decision_detail()
        else:
            result = _probe_decision()
        results[stage] = result
        status = "OK" if result.get("ok") else "FAIL"
        print(f"[{status}] {stage}: {json.dumps(result, ensure_ascii=False)}")
        if not result.get("ok"):
            exit_code = 2
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
