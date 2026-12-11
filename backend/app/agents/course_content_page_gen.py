"""Page-level chapter generation driver (Phase 1.2).

Whole-chapter non-streaming LLM calls hang on SiliconFlow (600s and 1800s
ReadTimeout evidence, task 39/40).  Planning-scale calls (~18KB response in
~185s) succeed reliably.  This module assembles one chapter out of several
small validated part-calls:

  1. framing      -> objectives / intro / summary / check questions
  2. pages 1..N   -> one section per key point (N capped at 5)
  3. application  -> case study + hands-on task + lecture notes

Every part falls back to deterministic rules independently; a single failed
call degrades only that part, never the chapter.
"""

from __future__ import annotations

import hashlib
import inspect
import logging
from typing import TYPE_CHECKING, Any

from pydantic import ValidationError

logger = logging.getLogger(__name__)


def others_of(points: list[str], point: str) -> list[str]:
    return [p for p in points if p != point]

# Process-level page-event buffer. Worker threads only append dicts (GIL-safe);
# the stage owner drains after the chapter pool joins and persists the events
# with its own db session. Single embedded worker assumed in development.
_page_event_buffer: list[dict[str, Any]] = []

# Phase 2 audit-ledger buffer (Plan 2.3). Same threading contract as the page
# event buffer. Entries carry corrective instructions only as a truncated
# excerpt plus sha256 — never the full text (D5 boundary).
_page_audit_buffer: list[dict[str, Any]] = []


def emit_page_ready(**info: Any) -> None:
    _page_event_buffer.append(dict(info))


def drain_page_events() -> list[dict[str, Any]]:
    items = list(_page_event_buffer)
    _page_event_buffer.clear()
    return items


def emit_page_audit(**info: Any) -> None:
    _page_audit_buffer.append(dict(info))


def drain_page_audits() -> list[dict[str, Any]]:
    items = list(_page_audit_buffer)
    _page_audit_buffer.clear()
    return items

if TYPE_CHECKING:  # pragma: no cover - type hints only
    from app.agents.course_content_agent import CourseContentAgent
    from app.schemas.course_content import CourseContentRequest


def generate_page_level(agent: "CourseContentAgent", payload: Any) -> dict[str, Any]:
    """Sync entry point delegated to from CourseContentAgent.generate_page_level."""
    # Lazy imports keep this module free of import cycles with the agent.
    from app.agents.course_content_agent import (
        CourseContentRequest,
        _run_async_from_sync,
        generate_course_content_by_rules,
        is_fail_closed_provider_observer_error,
        logger,
        _safe_course_content_failure_code,
    )

    request = CourseContentRequest.model_validate(payload)
    try:
        return _run_async_from_sync(_generate_pages(agent, request))
    except Exception as exc:
        from app.services.generation_budget import (
            GenerationBudgetExceeded,
            GenerationCancelled,
            ProviderDispatchClassificationError,
        )
        from app.services.grounding_transport_service import GroundingTransportError

        if isinstance(
            exc,
            (
                GenerationBudgetExceeded,
                GenerationCancelled,
                ProviderDispatchClassificationError,
                GroundingTransportError,
            ),
        ) or is_fail_closed_provider_observer_error(exc):
            raise
        logger.warning(
            "Page-level content generation failed; falling back to rules",
            extra={"error_code": _safe_course_content_failure_code(exc)},
            exc_info=True,
        )
    fallback = generate_course_content_by_rules(request)
    fallback["fallback_reason"] = "page_level_failed"
    fallback["error_message"] = "page_level_failed"
    return fallback


def _field_max_len(field: Any) -> int | None:
    import annotated_types

    for meta in getattr(field, "metadata", []) or []:
        if isinstance(meta, annotated_types.MaxLen):
            return int(meta.max_length)
    return None


def _fit_value(value: Any, field: Any) -> Any:
    max_len = _field_max_len(field)
    if max_len is None:
        return value
    if isinstance(value, str):
        return value[:max_len]
    if isinstance(value, list):
        return value[:max_len]
    return value


def _fit_to_schema(data: Any, schema_model: Any) -> Any:
    """Defensively coerce LLM output into the part schema bounds.

    Repeated over-length responses (e.g. explanation beyond its Field cap)
    burned the whole retry budget and degraded pages to rules; trimming to the
    declared Field bounds converts the common case into an auto-compliant
    part while keeping the LLM content.
    """
    if not isinstance(data, dict):
        return data
    fields = schema_model.model_fields
    out: dict[str, Any] = {}
    for key, value in data.items():
        field = fields.get(key)
        if field is None:
            out[key] = value
            continue
        sub_model = getattr(field.annotation, "model_fields", None)
        if isinstance(value, dict) and sub_model is not None:
            out[key] = _fit_to_schema(value, field.annotation)
            continue
        if isinstance(value, list) and value:
            ann = field.annotation
            if getattr(ann, "__origin__", None) is list and getattr(ann, "__args__", None):
                item_model = ann.__args__[0]
                if hasattr(item_model, "model_fields"):
                    value = [
                        _fit_to_schema(v, item_model) if isinstance(v, dict) else v
                        for v in value
                    ]
        out[key] = _fit_value(value, field)
    return out


async def _llm_small_part(agent: "CourseContentAgent", *, user_prompt: str, schema_model: Any, max_tokens: int) -> dict[str, Any]:
    from app.agents.course_content_agent import (
        CourseContentError,
        _extract_json_object,
    )
    from app.core.config import get_settings

    settings = get_settings()
    response_text = await agent.llm_chat(
        messages=[
            {"role": "system", "content": page_system_prompt()},
            {"role": "user", "content": user_prompt},
        ],
        max_tokens=max_tokens,
        temperature=settings.llm_temperature,
        response_format="json_object",
        raise_on_error=True,
    )
    if not response_text:
        raise CourseContentError("page part LLM returned no content")
    try:
        raw = _extract_json_object(response_text)
    except Exception as exc:
        raise CourseContentError("page part JSON parse failed") from exc
    # Tolerate wrapper objects: some responses nest the part under a single
    # key (application/data/result); unwrap when that key holds the part.
    if isinstance(raw, dict) and len(raw) == 1:
        only = next(iter(raw.values()))
        if isinstance(only, dict):
            raw = only
    fitted = _fit_to_schema(raw, schema_model)
    return schema_model.model_validate(fitted).model_dump()


def page_system_prompt() -> str:
    from app.agents.course_content_page_parts import system_prompt

    return system_prompt()


async def _llm_small_part_with_retry(agent: "CourseContentAgent", **kwargs: Any) -> dict[str, Any] | None:
    """Return a parsed part dict, or None when the single retry also fails."""
    from app.agents.course_content_agent import CourseContentError

    try:
        return await _llm_small_part(agent, **kwargs)
    except (CourseContentError, ValidationError):
        pass
    # Two bounded retries: at course scale (dozens of part calls) a transient
    # schema miss should not cost a whole page to rule degradation.
    for _attempt in range(2):
        retry_kwargs = dict(kwargs)
        retry_kwargs["user_prompt"] = str(kwargs["user_prompt"]) + (
            "\n\n上一次输出未通过字段或长度校验。请严格按约束重新返回唯一的 JSON 对象。"
        )
        try:
            return await _llm_small_part(agent, **retry_kwargs)
        except (CourseContentError, ValidationError) as exc:
            logger.warning(
                "page part failed after retry: kind=%s err=%s",
                type(exc).__name__,
                str(exc)[:300],
            )
            continue
    return None


async def _generate_pages(agent: "CourseContentAgent", request: "CourseContentRequest") -> dict[str, Any]:
    from app.agents.course_content_agent import (
        CourseContentError,
        CourseContentResponse,
    )
    from app.agents.course_content_page_parts import (
        build_application_user_prompt,
        build_framing_user_prompt,
        build_page_user_prompt,
        chapter_application_by_rules,
        chapter_framing_by_rules,
        page_section_by_rules,
    )
    from app.schemas.course_content import (
        ChapterApplicationPart,
        ChapterFramingPart,
        ChapterPageSectionPart,
    )

    points = [str(p).strip() for p in (request.key_points or []) if str(p).strip()]
    while len(points) < 3:
        points.append("综合应用与常见误区")
    page_points = points[:5]
    page_total = len(page_points)

    framing = await _llm_small_part_with_retry(
        agent,
        user_prompt=build_framing_user_prompt(request),
        schema_model=ChapterFramingPart,
        max_tokens=2048,
    )
    framing_llm = framing is not None
    if framing is None:
        framing = chapter_framing_by_rules(request)

    # Phase 2: per-page audit (D4/D6). The review-model client is built once
    # per chapter run; offline/dev (audit provider "none") resolves to None
    # and every audit deterministically uses the rules auditor.
    from app.agents.course_page_audit import (
        build_audit_llm_chat,
        content_sha256,
        correction_suffix,
        llm_audit_page,
        page_text as audit_page_text,
        rule_audit_page,
        summarize_page,
        truncate_for_ledger,
    )
    from app.core.config import get_settings

    _settings = get_settings()
    try:
        audit_chat = build_audit_llm_chat()
    except Exception:  # pragma: no cover - defensive; builder is side-effect free
        audit_chat = None

    anchors = {
        "chapter_title": request.chapter_title,
        "chapter_goal": request.chapter_goal[:300],
        "key_points": list(page_points),
        "difficulty": request.difficulty,
        # Gap 2: surface the injected knowledge basis to the auditor so the
        # knowledge_grounding dimension can be checked (not left 未评估).
        "knowledge_grounding": str(request.knowledge_grounding or "")[:6000],
    }
    corrective_notes: list[str] = []
    prior_summaries: list[dict[str, Any]] = []
    audit_minor_count = 0
    audit_regenerate_count = 0
    knowledge_gap_pages = 0

    sections: list[dict[str, Any]] = []
    pages_llm = 0
    for index, point in enumerate(page_points, start=1):
        attempts = 0
        regenerate_budget = 2  # Plan 2.5 / D7: ≤2 regenerations per page.
        final_outcome = "ok"
        while True:
            extra = correction_suffix(corrective_notes)
            part = await _llm_small_part_with_retry(
                agent,
                user_prompt=build_page_user_prompt(
                    request, point=point, index=index, total=page_total, others=others_of(page_points, point),
                ) + extra,
                schema_model=ChapterPageSectionPart,
                max_tokens=3072,
            )
            section_is_rules = part is None
            if part is None:
                part = page_section_by_rules(point, index)

            page_id = f"page-{index}"
            summary = summarize_page(
                page_id=page_id,
                chapter_title=request.chapter_title,
                key_point=point,
                section=part,
            )
            full_text = audit_page_text(part)
            verdict = None
            if audit_chat is not None:
                try:
                    outcome = llm_audit_page(
                        audit_chat,
                        anchors=anchors,
                        prior_summaries=prior_summaries,
                        current_summary=summary,
                        current_full_text=full_text,
                        max_tokens=min(int(_settings.audit_max_tokens), 1800),
                        temperature=float(_settings.audit_temperature),
                    )
                    # Production clients are awaitable; tolerate sync doubles.
                    if inspect.isawaitable(outcome):
                        outcome = await outcome
                    verdict = outcome
                except Exception:  # pragma: no cover - defensive around client
                    verdict = None
            if verdict is None:
                verdict = rule_audit_page(
                    page_id=page_id,
                    chapter_title=request.chapter_title,
                    chapter_goal=request.chapter_goal,
                    key_point=point,
                    section=part,
                    difficulty=request.difficulty,
                )

            instruction = str(verdict.corrective_instruction or "").strip()
            emit_page_audit(
                contract_version="course.page_audit.v1",
                chapter_title=request.chapter_title,
                page_id=page_id,
                attempt=attempts,
                verdict=verdict.verdict,
                severity=verdict.severity,
                reasons=list(verdict.reasons)[:8],
                source=verdict.source,
                controlled_deviation=bool(verdict.controlled_deviation),
                content_sha256=content_sha256(full_text),
                corrective_instruction_excerpt=truncate_for_ledger(instruction),
                corrective_instruction_sha256=(
                    hashlib.sha256(instruction.encode("utf-8")).hexdigest()
                    if instruction
                    else ""
                ),
                final_outcome="pending",
            )

            if verdict.verdict == "minor":
                audit_minor_count += 1
                final_outcome = "minor_accepted"
                if instruction and not section_is_rules:
                    corrective_notes.append(instruction)
            elif verdict.verdict == "regenerate":
                audit_regenerate_count += 1
                if not section_is_rules and attempts < regenerate_budget:
                    attempts += 1
                    if instruction:
                        corrective_notes.append(instruction)
                    continue  # D7: bounded regeneration of this page only.
                # Budget exhausted -> degrade this page to the rules version,
                # annotate the knowledge gap, never block the pipeline (D7).
                if not section_is_rules:
                    part = page_section_by_rules(point, index)
                    section_is_rules = True
                final_outcome = "degraded_rule_page_knowledge_gap"
                knowledge_gap_pages += 1
            else:
                final_outcome = (
                    "controlled_deviation_passed"
                    if verdict.controlled_deviation else "pass"
                )

            # Amend the just-emitted ledger entry with the resolved outcome.
            if _page_audit_buffer:
                _page_audit_buffer[-1]["final_outcome"] = final_outcome

            prior_summaries.append(summary)
            break

        if not section_is_rules:
            pages_llm += 1
        sections.append(part)
        emit_page_ready(page_index=index, page_total=page_total)

    application = await _llm_small_part_with_retry(
        agent,
        user_prompt=build_application_user_prompt(request),
        schema_model=ChapterApplicationPart,
        max_tokens=4096,
    )
    app_llm = application is not None
    if application is None:
        application = chapter_application_by_rules(request)

    core = {
        "chapter_title": request.chapter_title,
        "content_type": "full",
        "learning_objectives": framing["learning_objectives"],
        "intro": framing["intro"],
        "sections": sections,
        "examples": [],
        "case_study": application["case_study"],
        "hands_on_task": application["hands_on_task"],
        "check_questions": framing["check_questions"],
        "summary": framing["summary"],
        "common_misunderstandings": [],
        "next_step_suggestion": framing["next_step_suggestion"],
        "lecture_notes": application["lecture_notes"],
    }
    try:
        validated = CourseContentResponse.model_validate(core).model_dump()
    except ValidationError as exc:
        raise CourseContentError(
            f"page assembly failed schema validation: {exc}"
        ) from exc

    parts_llm = pages_llm + int(framing_llm) + int(app_llm)
    parts_total = page_total + 2
    all_fallback = parts_llm == 0
    validated["source"] = "fallback" if all_fallback else "llm"
    validated["fallback_used"] = parts_llm < parts_total
    audit_on = audit_chat is not None
    events = validated.get("generation_events")
    if not isinstance(events, list):
        events = []
    events.extend([
        "page_level_generation",
        f"page_parts_llm:{parts_llm}",
        f"page_parts_fallback:{parts_total - parts_llm}",
        f"page_count:{page_total}",
        # Phase 2 counters only — never corrective text (D5).
        "page_audit_on" if audit_on else "page_audit_rules_only",
        f"page_audit_minor:{audit_minor_count}",
        f"page_audit_regenerate:{audit_regenerate_count}",
        f"page_knowledge_gap_pages:{knowledge_gap_pages}",
    ])
    validated["generation_events"] = [str(e) for e in events]
    validated["page_generation"] = {
        "page_count": page_total,
        "pages_llm": pages_llm,
        "framing_llm": framing_llm,
        "application_llm": app_llm,
        "parts_llm": parts_llm,
        "parts_total": parts_total,
        "audit_enabled": audit_on,
        "audit_minor": audit_minor_count,
        "audit_regenerate": audit_regenerate_count,
        "knowledge_gap_pages": knowledge_gap_pages,
    }
    return validated
