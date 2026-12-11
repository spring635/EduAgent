"""Phase 2 page-audit agent (Plan 2.1/2.2/2.4; decisions D4/D5/D6).

Pure module: no imports from the content driver, so the driver can call into
it while the audit itself never calls back into generation.  The audit client
uses the AUDIT_* settings group (review model R1) via the established
``get_llm_client(settings=model_copy(update={...}))`` paradigm.

D5 hard boundary honored here: this module produces verdicts and corrective
instructions, but nothing it returns is stored on content payloads or public
events.  The ledger keeps only a truncated instruction excerpt plus sha256.
"""

from __future__ import annotations

import hashlib
import json
import logging
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

if TYPE_CHECKING:  # pragma: no cover
    from app.schemas.course_page_audit import PageAuditVerdictV1

logger = logging.getLogger(__name__)

AUDIT_SYSTEM_PROMPT = (
    "你是课程页面质量审计器。输入是大纲锚点、已审页面的累积摘要数组和当前页全文。"
    "只返回一个紧凑完整的单一 JSON 对象；禁止 Markdown、代码围栏、解释文字或多对象包装。"
)


def content_sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def truncate_for_ledger(instruction: str, limit: int = 160) -> str:
    cleaned = " ".join(str(instruction or "").split())
    return cleaned[:limit]


def summarize_page(
    *,
    page_id: str,
    chapter_title: str,
    key_point: str,
    section: dict[str, Any],
    covered_points: list[str] | None = None,
    deviations_noted: list[str] | None = None,
    difficulty_mark: str = "",
) -> dict[str, Any]:
    """Build one cumulative-array element (Plan 2.1); rules-only cost."""

    from app.schemas.course_page_audit import PageSummaryV1

    text = page_text(section)
    summary = PageSummaryV1(
        page_id=page_id,
        chapter_title=str(chapter_title or "")[:200],
        section_title=str(section.get("section_title") or "")[:160],
        key_point=str(key_point or "")[:200],
        covered_points=[str(p)[:120] for p in (covered_points or [])][:8],
        difficulty_mark=str(difficulty_mark or "")[:32],
        content_sha256=content_sha256(text),
        char_count=len(text),
        deviations_noted=[str(d)[:200] for d in (deviations_noted or [])][:6],
    )
    return summary.model_dump()


def page_text(section: dict[str, Any]) -> str:
    parts = [
        str(section.get(key) or "")
        for key in (
            "section_title",
            "explanation",
            "why_it_matters",
            "usage_scenario",
            "example",
        )
    ]
    for key in ("common_mistakes", "key_terms"):
        value = section.get(key)
        if isinstance(value, list):
            parts.extend(str(item) for item in value)
    return "\n".join(part for part in parts if part.strip())


def _dimension(status: str, severity: str, note: str = "") -> dict[str, Any]:
    return {"status": status, "severity": severity, "note": note[:300]}


def rule_audit_page(
    *,
    page_id: str,
    chapter_title: str,
    chapter_goal: str,
    key_point: str,
    section: dict[str, Any],
    difficulty: str = "",
) -> "PageAuditVerdictV1":
    """Deterministic audit (D8 last-resort): coverage/format only, never
    ``regenerate`` — a rules audit must not trigger regeneration loops.

    Honest scope: rules evaluate topic anchoring, key-point coverage and
    contract format; every other dimension stays ``not_evaluated``.
    """

    from app.schemas.course_page_audit import (
        AUDIT_DIMENSIONS,
        AuditDimensionVerdict,
        PageAuditVerdictV1,
    )

    text = page_text(section)
    reasons: list[str] = []
    instruction_parts: list[str] = []
    severity_rank = {"none": 0, "low": 1, "medium": 2, "high": 3}
    top_severity = "none"

    def bump(severity: str) -> None:
        nonlocal top_severity
        if severity_rank[severity] > severity_rank[top_severity]:
            top_severity = severity

    dimensions: dict[str, dict[str, Any]] = {}

    # 主题锚定：章节标题关键词应在本页出现（至少一个长度≥2的词元）。
    anchor_tokens = [
        token
        for token in _anchor_tokens(chapter_title)
        if len(token) >= 2
    ]
    anchor_hit = any(token in text for token in anchor_tokens) if anchor_tokens else True
    if anchor_hit:
        dimensions["topic_anchor"] = _dimension("pass", "none")
    else:
        dimensions["topic_anchor"] = _dimension(
            "warn", "low", f"本页未出现章标题关键词条目：{anchor_tokens[:3]}"
        )
        reasons.append("topic_anchor_weak")
        bump("low")
        instruction_parts.append(f"行文中自然关联本章主题「{str(chapter_title)[:40]}」。")

    # 要点覆盖：本页要点必须被显式覆盖。
    point_clean = str(key_point or "").strip()
    if not point_clean:
        dimensions["key_point_coverage"] = _dimension("pass", "none")
    elif point_clean in text or _fuzzy_contains(text, point_clean):
        dimensions["key_point_coverage"] = _dimension("pass", "none")
    else:
        dimensions["key_point_coverage"] = _dimension(
            "fail", "medium", f"本页未覆盖对应要点「{point_clean[:40]}」"
        )
        reasons.append("key_point_not_covered")
        bump("medium")
        instruction_parts.append(
            f"必须完整覆盖要点「{point_clean[:60]}」，给出定义、示例与常见误区。"
        )

    # 契约合规：篇幅下限（解释段过短无法支撑一页教学）。
    explanation_len = len(str(section.get("explanation") or "").strip())
    if explanation_len >= 200:
        dimensions["contract_compliance"] = _dimension("pass", "none")
    else:
        dimensions["contract_compliance"] = _dimension(
            "warn", "low", f"explanation 仅 {explanation_len} 字，低于一页教学篇幅"
        )
        reasons.append("page_too_thin")
        bump("low")
        instruction_parts.append("扩充讲解至 400-700 字，含至少一个具体示例。")

    for key in AUDIT_DIMENSIONS:
        dimensions.setdefault(key, _dimension("not_evaluated", "none", "规则审计未评估"))

    verdict = "minor" if reasons else "pass"
    return PageAuditVerdictV1(
        page_id=page_id,
        chapter_title=str(chapter_title or "")[:200],
        verdict=verdict,  # type: ignore[arg-type]
        severity=top_severity,  # type: ignore[arg-type]
        reasons=reasons[:8],
        corrective_instruction=" ".join(instruction_parts)[:600],
        controlled_deviation=False,
        dimensions=dimensions,  # type: ignore[arg-type]
        source="rules",
        content_sha256=content_sha256(text),
    )


def _anchor_tokens(title: str) -> list[str]:
    import re

    cleaned = re.sub(r"[^\w\u4e00-\u9fff]+", " ", str(title or ""))
    return [token for token in cleaned.split() if token.strip()]


def _fuzzy_contains(text: str, point: str) -> bool:
    # 长要点按 4 字滑窗抽样匹配，容忍模型改写措辞。
    import re as _re

    compact = _re.sub(r"\s+", "", text)
    compact_point = _re.sub(r"\s+", "", point)
    if len(compact_point) < 6:
        return False
    step = max(2, len(compact_point) // 8)
    window = min(6, max(3, step))
    hits = sum(
        1
        for start in range(0, max(1, len(compact_point) - window), step)
        if compact_point[start : start + window] in compact
    )
    total = max(1, len(range(0, max(1, len(compact_point) - window), step)))
    return hits / total >= 0.5


def build_audit_user_prompt(
    *,
    anchors: dict[str, Any],
    prior_summaries: list[dict[str, Any]],
    current_summary: dict[str, Any],
    current_full_text: str,
) -> str:
    """Cumulative-array input (D4): anchors + prior summaries + full text."""

    payload = {
        "anchors": anchors,
        "audited_pages": prior_summaries[-12:],
        "current_page_summary": current_summary,
        "current_page_full_text": current_full_text[:4000],
        "verdict_rules": (
            "verdict ∈ pass|minor|regenerate；仅当页面严重偏题/要点完全缺失/"
            "事实性错误时用 regenerate；可补救的小缺陷用 minor 并给出"
            "corrective_instruction（具体、可执行、不超过120字）；"
            "超大纲但教学价值明确→controlled_deviation=true 且 verdict=pass。"
            "dimensions 十维各给 status∈pass|warn|fail 与 severity。"
        ),
    }
    # Gap 2: expose the knowledge basis so the knowledge_grounding dimension
    # can be assessed against actual facts (skip when there is no basis).
    basis = str((anchors or {}).get("knowledge_grounding") or "").strip()
    if basis:
        payload["knowledge_basis"] = (
            "本章依据的知识库原文（写作与核查同一事实来源）：\n" + basis[:4000]
        )
    return json.dumps(payload, ensure_ascii=False)


_VERDICT_ALIASES = {
    "pass": "pass",
    "通过": "pass",
    "合格": "pass",
    "minor": "minor",
    "轻微": "minor",
    "小问题": "minor",
    "需修正": "minor",
    "regenerate": "regenerate",
    "重新生成": "regenerate",
    "重写": "regenerate",
    "严重": "regenerate",
}
_SEVERITY_ALIASES = {
    "none": "none", "无": "none", "-": "none",
    "low": "low", "低": "low",
    "medium": "medium", "中": "medium", "中等": "medium",
    "high": "high", "高": "high", "严重": "high",
}
_STATUS_ALIASES = {
    "pass": "pass", "通过": "pass", "合格": "pass",
    "warn": "warn", "警告": "warn", "提示": "warn",
    "fail": "fail", "不合格": "fail", "失败": "fail",
    "not_evaluated": "not_evaluated", "未评估": "not_evaluated",
}


def _normalize_verdict_aliases(raw: Any) -> Any:
    """Map common Chinese/alias enum renderings onto the contract enums.

    R1 occasionally answers with 「通过/无/中」 style values; rejecting those
    burned the whole retry budget and silently degraded audits to rules.
    """

    if not isinstance(raw, dict):
        return raw
    out = dict(raw)
    verdict = str(out.get("verdict") or "").strip().lower()
    if verdict in _VERDICT_ALIASES:
        out["verdict"] = _VERDICT_ALIASES[verdict]
    severity = str(out.get("severity") or "").strip().lower()
    if severity in _SEVERITY_ALIASES:
        out["severity"] = _SEVERITY_ALIASES[severity]
    if isinstance(out.get("reasons"), str):
        text = out["reasons"].strip()
        out["reasons"] = [text] if text else []
    dimensions = out.get("dimensions")
    if isinstance(dimensions, dict):
        normalized_dims: dict[str, Any] = {}
        for key, value in dimensions.items():
            norm_key = str(key).strip()
            mapped_key = norm_key
            for candidate in AUDIT_DIMENSION_ALIASES:
                if norm_key == candidate or norm_key in candidate:
                    mapped_key = candidate
                    break
            if isinstance(value, dict):
                entry = dict(value)
                status = str(entry.get("status") or "").strip().lower()
                if status in _STATUS_ALIASES:
                    entry["status"] = _STATUS_ALIASES[status]
                sev = str(entry.get("severity") or "").strip().lower()
                if sev in _SEVERITY_ALIASES:
                    entry["severity"] = _SEVERITY_ALIASES[sev]
                normalized_dims[mapped_key] = entry
        out["dimensions"] = normalized_dims
    return out


AUDIT_DIMENSION_ALIASES = (
    "topic_anchor",
    "key_point_coverage",
    "difficulty_fit",
    "pedagogy_alignment",
    "knowledge_grounding",
    "redundancy",
    "cohesion",
    "contract_compliance",
    "learner_profile_fit",
    "cognitive_load",
)


async def llm_audit_page(
    llm_chat: Any,
    *,
    anchors: dict[str, Any],
    prior_summaries: list[dict[str, Any]],
    current_summary: dict[str, Any],
    current_full_text: str,
    max_tokens: int,
    temperature: float,
) -> "PageAuditVerdictV1 | None":
    """One R1 audit call with a single bounded repair retry; None on failure.

    Server-owned identity fields (page_id / chapter_title / content_sha256)
    are stamped here from the summary the driver built — the model must never
    be trusted to echo identifiers it cannot know.
    """

    from app.agents.course_content_agent import _extract_json_object
    from app.agents.course_content_page_gen import _fit_to_schema
    from app.core.config import get_settings
    from app.schemas.course_page_audit import PageAuditVerdictV1

    user_prompt = build_audit_user_prompt(
        anchors=anchors,
        prior_summaries=prior_summaries,
        current_summary=current_summary,
        current_full_text=current_full_text,
    )
    last_error: Exception | None = None
    for attempt in range(2):
        suffix = (
            "\n\n上一次输出未通过字段校验。请严格按 verdict_rules 重新返回唯一 JSON。"
            if attempt
            else ""
        )
        try:
            response_text = await llm_chat(
                messages=[
                    {"role": "system", "content": AUDIT_SYSTEM_PROMPT},
                    {"role": "user", "content": user_prompt + suffix},
                ],
                max_tokens=max_tokens,
                temperature=temperature,
                response_format="json_object",
                raise_on_error=True,
            )
            if not response_text:
                raise ValueError("audit llm returned no content")
            raw = _extract_json_object(response_text)
            if isinstance(raw, dict):
                raw.setdefault("page_id", current_summary.get("page_id") or "page")
                raw.setdefault("chapter_title", anchors.get("chapter_title") or "")
                raw.setdefault("content_sha256", current_summary.get("content_sha256") or "")
                raw["source"] = "llm"  # server-owned provenance for this path
                raw = _normalize_verdict_aliases(raw)
            fitted = _fit_to_schema(raw, PageAuditVerdictV1)
            return PageAuditVerdictV1.model_validate(fitted)
        except (ValueError, ValidationError) as exc:
            last_error = exc
            continue
        except Exception as exc:  # provider disabled / transport — no retry
            logger.warning(
                "page audit llm unavailable; falling back to rules: %s",
                type(exc).__name__,
            )
            return None
    logger.warning(
        "page audit llm schema failed after retry: %s",
        str(last_error)[:200],
    )
    return None


def build_audit_llm_chat() -> Any:
    """Review-model client per D6 (AUDIT_* group via model_copy), or None.

    Returns an async ``llm_chat`` compatible callable, or ``None`` when the
    audit provider is not configured.  Offline guarantee: when the MAIN
    provider is disabled (``LLM_PROVIDER=none``, the offline test/dev mode)
    the audit never touches the network either — rules audit only.
    """

    from app.core.config import get_settings
    from app.llm.factory import get_llm_client

    settings = get_settings()
    if settings.llm_provider in {"", "none"}:
        return None
    if settings.audit_provider in {"", "none"}:
        return None
    if not settings.audit_model or not settings.audit_api_key:
        return None
    audit_settings = settings.model_copy(
        update={
            "llm_provider": settings.audit_provider,
            "llm_model": settings.audit_model,
            "llm_base_url": settings.audit_base_url,
            "llm_api_key": settings.audit_api_key,
            "llm_max_tokens": settings.audit_max_tokens,
            "llm_num_ctx": settings.audit_num_ctx,
            "llm_temperature": settings.audit_temperature,
            "llm_timeout_seconds": settings.audit_timeout_seconds,
        }
    )

    client = get_llm_client(settings=audit_settings)

    async def audit_llm_chat(**kwargs: Any):
        return client.chat_text(
            kwargs.get("messages"),
            max_tokens=kwargs.get("max_tokens"),
            temperature=kwargs.get("temperature"),
        )

    return audit_llm_chat


def correction_suffix(instructions: list[str]) -> str:
    """Silent prompt injection (D5): neutral phrasing, no meta commentary."""

    cleaned = [str(item).strip() for item in instructions if str(item).strip()]
    if not cleaned:
        return ""
    joined = "；".join(cleaned)[-600:]
    return f"\n\n额外写作要求（务必落实）：{joined}。"