from __future__ import annotations

import argparse
import asyncio
import hashlib
import inspect
import json
import os
from collections.abc import Mapping, Sequence
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, ROUND_CEILING
from pathlib import Path
import re
import subprocess
import sys
from time import perf_counter
from typing import Any, Literal

import httpx


def _configure_machine_stdout() -> None:
    """Keep CLI JSON decodable when Python starts with ``-I`` on Windows.

    Isolated mode deliberately ignores ``PYTHONUTF8``.  The runner is invoked
    by audit tooling from arbitrary working directories with
    ``text=True``/UTF-8 decoding, so letting the inherited console code page
    choose the pipe encoding can make an otherwise successful zero-dispatch
    preflight appear to have no stdout at all.  This affects only the
    machine-readable CLI stream; files retain their explicit UTF-8 handling.
    """
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if callable(reconfigure):
        reconfigure(encoding="utf-8", errors="strict")


_configure_machine_stdout()


def _bootstrap_backend() -> Path:
    try:
        runner_path = Path(__file__).resolve(strict=True)
    except OSError as exc:  # pragma: no cover - startup invariant
        raise RuntimeError("thinking_ab_runner_path_invalid") from exc
    backend_dir = runner_path.parents[1]
    if runner_path.parent.name != "scripts" or not (backend_dir / "app").is_dir():
        raise RuntimeError("thinking_ab_runner_layout_invalid")
    backend_text = str(backend_dir)
    if backend_text not in sys.path:
        sys.path.insert(0, backend_text)
    return backend_dir


BACKEND_DIR = _bootstrap_backend()
WORKTREE_ROOT = BACKEND_DIR.parent
DEFAULT_FIXTURE_PATH = (
    BACKEND_DIR / "tests" / "fixtures" / "course_generation_thinking_ab_input.json"
)

from app.agents import course_content_agent as course_content_agent_module
from app.agents.course_content_agent import (
    PHASE4_RAG_CONTENT_PROMPT,
    PHASE4_RAG_MAX_ESTIMATED_PAYLOAD_TOKENS,
    _content_prompt_for,
    _content_request_payload,
    _parse_content_for_request,
)
from app.core.config import Settings, get_settings
from app.schemas.course_content import CourseContentRequest, RagCourseContentResponse
from app.services import llm_service
from app.services.canonical_hash_service import canonical_json_bytes, canonical_sha256
from app.services.generation_budget import (
    ProviderDispatchScope,
    activate_provider_dispatch_scope,
    get_active_provider_dispatch_scope,
    reset_provider_dispatch_scope,
)
from app.services.grounding_transport_service import build_grounding_transport
from app.services.knowledge_evidence_identity import (
    CHUNK_IDENTITY_VERSION,
    compute_chunk_id,
    compute_chunk_version,
    compute_content_sha256,
    normalize_chunk_content,
)
from app.services.markdown_knowledge_service import PARSER_VERSION


EXPECTED_PROVIDER = "openai_compatible"
EXPECTED_PROVIDER_BASE_URL = "https://api.xiaomimimo.com/v1"
EXPECTED_MODEL = "mimo-v2.5-pro"
EXPECTED_CHAT_COMPLETIONS_URL = f"{EXPECTED_PROVIDER_BASE_URL}/chat/completions"
# Provider .env and scratch roots: overridable via EDUAGENT_PROVIDER_ENV_FILE /
# EDUAGENT_CODEX_HOME so the acceptance run is not bound to one operator's
# local absolute paths.
_PROVIDER_ENV_OVERRIDE = os.environ.get("EDUAGENT_PROVIDER_ENV_FILE", "").strip()
EXPECTED_PROVIDER_ENV = (
    Path(_PROVIDER_ENV_OVERRIDE).expanduser()
    if _PROVIDER_ENV_OVERRIDE
    else Path(__file__).resolve().parents[1] / ".env"
)
DEFAULT_SESSION_ID = "course-thinking-ab-20260724-01"
_CODEX_HOME_OVERRIDE = os.environ.get("EDUAGENT_CODEX_HOME", "").strip()
_CODEX_HOME = (
    Path(_CODEX_HOME_OVERRIDE).expanduser()
    if _CODEX_HOME_OVERRIDE
    else Path.home() / ".codex"
)
DEFAULT_TMP_ROOT = _CODEX_HOME / "tmp"
DEFAULT_AUDIT_ROOT = _CODEX_HOME / "audits"
GENERATION_UNIT_ID = "phase4.content.chapter.01.v1"
MAX_TOKENS = 3600
TEMPERATURE = 0.1
RESPONSE_FORMAT = "json_object"
DISPATCH_CAP = 2
REPAIR_COUNT = 0
RETRY_COUNT = 0
SDK_MAX_ATTEMPTS = 1
STREAM = False
CONTEXT_LIMIT_TOKENS = 1_000_000
INPUT_PRICE_CNY_PER_MILLION = Decimal("1")
OUTPUT_PRICE_CNY_PER_MILLION = Decimal("2")
PRICE_SOURCE_URL = "https://www.xiaomimimo.com/pricing"
FIXTURE_SIZE_LIMIT_BYTES = 96 * 1024
CONTROLLED_RESPONSE_SIZE_LIMIT_BYTES = 512 * 1024

ThinkingMode = Literal["provider_default", "disabled_if_supported"]
GROUP_MODES: dict[str, ThinkingMode] = {
    "A": "provider_default",
    "B": "disabled_if_supported",
}
SAFE_USAGE_KEYS = (
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "cached_tokens",
    "reasoning_tokens",
)
_FORBIDDEN_EXACT_FIELD_NAMES = frozenset(
    {
        "authorization",
        "authorization_header",
        "headers",
        "request_headers",
        "api_key",
        "openai_compatible_api_key",
        "provider_api_key",
        "messages",
        "raw_messages",
        "request_messages",
        "prompt",
        "raw_prompt",
        "system_prompt",
        "user_prompt",
        "full_prompt",
        "request_body",
        "raw_request",
        "request_payload",
        "grounding_context",
        "full_grounding",
        "raw_response",
        "raw_response_body",
        "response_body",
    }
)
_FORBIDDEN_FIELD_FRAGMENTS = ("api_key",)
_FORBIDDEN_VALUE_MARKERS = (
    "Authorization:",
    "Bearer ",
    "raw_prompt",
    "full_grounding",
    "grounding_context",
    "raw_response",
    "response_body",
)
_ALLOWED_STRING_VALUES: dict[tuple[str, ...], frozenset[str]] = {
    ("response_file_mode",): frozenset({"controlled_raw_provider_response_body"}),
    ("request_retention_mode",): frozenset({"redacted_hash_only"}),
}
_API_KEY_VALUE_RE = re.compile(r"\b(?:sk|rk|dk)-[A-Za-z0-9][A-Za-z0-9_-]{8,}\b")


class ThinkingABSafeError(RuntimeError):
    """Fixed safe code for retained diagnostics and stdout."""


@dataclass(frozen=True)
class DiagnosticMaterial:
    fixture: dict[str, Any]
    request: CourseContentRequest
    messages: list[dict[str, str]]
    grounding_identity: dict[str, Any]
    input_identity: dict[str, Any]
    knowledge_base_manifest: dict[str, Any]


def _assert_loaded_from_backend(module: Any, *, module_name: str) -> None:
    module_file = Path(getattr(module, "__file__", "")).resolve()
    if not module_file.is_relative_to(BACKEND_DIR):
        raise ThinkingABSafeError(f"thinking_ab_shadow_module_detected_{module_name}")


_assert_loaded_from_backend(
    course_content_agent_module,
    module_name="course_content_agent",
)
_assert_loaded_from_backend(llm_service, module_name="llm_service")


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_text(value: str) -> str:
    return sha256_bytes(value.encode("utf-8"))


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(block)
    except OSError as exc:
        raise ThinkingABSafeError("thinking_ab_file_hash_failed") from exc
    return digest.hexdigest()


def _field_name_forbidden(name: object) -> bool:
    lowered = str(name).lower()
    return lowered in _FORBIDDEN_EXACT_FIELD_NAMES or any(
        fragment in lowered for fragment in _FORBIDDEN_FIELD_FRAGMENTS
    )


def _string_value_allowed(path: tuple[str, ...], value: str) -> bool:
    return value in _ALLOWED_STRING_VALUES.get(path, frozenset())


def privacy_issues(
    value: Any,
    *,
    privacy_values: Sequence[str] = (),
    path: tuple[str, ...] = (),
) -> list[str]:
    issues: list[str] = []
    if isinstance(value, Mapping):
        for key, child in value.items():
            child_path = (*path, str(key).lower())
            if _field_name_forbidden(key):
                issues.append("forbidden_field")
            issues.extend(
                privacy_issues(
                    child,
                    privacy_values=privacy_values,
                    path=child_path,
                )
            )
    elif isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        for child in value:
            issues.extend(
                privacy_issues(
                    child,
                    privacy_values=privacy_values,
                    path=(*path, "[]"),
                )
            )
    elif isinstance(value, str):
        if not _string_value_allowed(path, value):
            if any(secret and secret in value for secret in privacy_values):
                issues.append("forbidden_value")
            elif _API_KEY_VALUE_RE.search(value):
                issues.append("forbidden_value")
            elif any(marker in value for marker in _FORBIDDEN_VALUE_MARKERS):
                issues.append("forbidden_value")
    return issues[:16]


def assert_safe_payload(
    payload: Mapping[str, Any],
    *,
    privacy_values: Sequence[str] = (),
) -> None:
    if privacy_issues(payload, privacy_values=privacy_values):
        raise ThinkingABSafeError("thinking_ab_privacy_scan_failed")
    if len(canonical_json_bytes(payload)) > FIXTURE_SIZE_LIMIT_BYTES:
        raise ThinkingABSafeError("thinking_ab_safe_payload_too_large")


def load_fixture(path: Path = DEFAULT_FIXTURE_PATH) -> dict[str, Any]:
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except OSError as exc:
        raise ThinkingABSafeError("thinking_ab_fixture_read_failed") from exc
    except json.JSONDecodeError as exc:
        raise ThinkingABSafeError("thinking_ab_fixture_json_invalid") from exc
    if not isinstance(payload, dict):
        raise ThinkingABSafeError("thinking_ab_fixture_shape_invalid")
    return payload


def _canonical_chunk(raw: Mapping[str, Any], grounding: Mapping[str, Any]) -> dict[str, Any]:
    content = normalize_chunk_content(str(raw.get("content") or ""))
    if not content:
        raise ThinkingABSafeError("thinking_ab_grounding_chunk_empty")
    source_path = str(raw.get("source_path") or "")
    heading_path = tuple(str(item) for item in raw.get("heading_path") or ())
    occurrence_index = int(raw.get("occurrence_index") or 1)
    content_sha256 = compute_content_sha256(content)
    chunk_id = compute_chunk_id(
        source_path=source_path,
        heading_path=heading_path,
        occurrence_index=occurrence_index,
        identity_version=CHUNK_IDENTITY_VERSION,
    )
    chunk_version = compute_chunk_version(
        chunk_id=chunk_id,
        parser_version=PARSER_VERSION,
        source_version=str(grounding["source_version"]),
        content_sha256=content_sha256,
    )
    return {
        "local_id": str(raw.get("local_id") or ""),
        "knowledge_base_id": str(grounding["knowledge_base_id"]),
        "knowledge_base_version": str(grounding["knowledge_base_version"]),
        "chunk_id": chunk_id,
        "chunk_version": chunk_version,
        "source_path": source_path,
        "heading_path": heading_path,
        "occurrence_index": occurrence_index,
        "identity_version": CHUNK_IDENTITY_VERSION,
        "parser_version": PARSER_VERSION,
        "source_version": str(grounding["source_version"]),
        "content_sha256": content_sha256,
        "verification_status": "verified",
        "content": content,
    }


def build_diagnostic_material(fixture: Mapping[str, Any]) -> DiagnosticMaterial:
    identity = dict(fixture.get("identity") or {})
    if identity.get("generation_unit_id") != GENERATION_UNIT_ID:
        raise ThinkingABSafeError("thinking_ab_generation_unit_mismatch")
    grounding = dict(fixture.get("grounding") or {})
    raw_chunks = grounding.get("chunks")
    raw_points = grounding.get("required_points")
    if not isinstance(raw_chunks, list) or not isinstance(raw_points, list):
        raise ThinkingABSafeError("thinking_ab_grounding_shape_invalid")

    chunks = [_canonical_chunk(chunk, grounding) for chunk in raw_chunks]
    local_to_chunk = {
        chunk["local_id"]: chunk["chunk_id"] for chunk in chunks if chunk["local_id"]
    }
    required_point_ids = tuple(str(point["required_point_id"]) for point in raw_points)
    required_text = {
        str(point["required_point_id"]): str(point["text"]) for point in raw_points
    }
    support_map = {
        str(point["required_point_id"]): tuple(
            local_to_chunk[str(local_id)]
            for local_id in point.get("supporting_chunks") or ()
        )
        for point in raw_points
    }
    knowledge_base_manifest = {
        "manifest_id": "course_generation_thinking_ab_input.v1",
        "knowledge_base_id": str(grounding["knowledge_base_id"]),
        "knowledge_base_version": str(grounding["knowledge_base_version"]),
        "source_version": str(grounding["source_version"]),
        "chunk_count": len(chunks),
        "required_point_count": len(required_point_ids),
        "canonical_chunk_refs": [
            {
                "chunk_id": chunk["chunk_id"],
                "chunk_version": chunk["chunk_version"],
                "content_sha256": chunk["content_sha256"],
            }
            for chunk in chunks
        ],
    }
    knowledge_base_manifest["sha256"] = canonical_sha256(knowledge_base_manifest)
    retrieval_identity_sha256 = canonical_sha256(
        {
            "identity": identity,
            "knowledge_base_manifest_sha256": knowledge_base_manifest["sha256"],
            "required_point_ids": required_point_ids,
        }
    )
    transport = build_grounding_transport(
        task_id=int(grounding.get("task_id") or 1),
        retrieval_identity_sha256=retrieval_identity_sha256,
        generation_unit_id=GENERATION_UNIT_ID,
        artifact_selector=str(grounding["artifact_selector"]),
        artifact_intent=str(grounding["artifact_intent"]),
        required_point_ids=required_point_ids,
        required_point_text_by_id=required_text,
        supporting_chunk_ids_by_required_point=support_map,
        canonical_chunks=chunks,
    )
    request_payload = dict(fixture.get("course_content_request") or {})
    request_payload["evidence_generation"] = transport.runtime_grounding.model_dump(
        mode="json"
    )
    request = CourseContentRequest.model_validate(request_payload)
    request_json = json.dumps(_content_request_payload(request), ensure_ascii=False)
    messages = [
        {"role": "system", "content": _content_prompt_for(request)},
        {
            "role": "user",
            "content": f"请生成以下单个章节内容，并只返回 JSON：{request_json}",
        },
    ]
    grounding_identity = {
        "generation_unit_id": transport.runtime_grounding.generation_unit_id,
        "request_grounding_sha256": transport.request_grounding_sha256,
        "grounding_context_sha256": transport.projection.grounding_context_sha256,
        "retrieval_identity_sha256": retrieval_identity_sha256,
        "canonical_chunk_count": len(chunks),
    }
    input_identity = {
        **identity,
        "fixture_sha256": canonical_sha256(fixture),
        "course_content_request_sha256": canonical_sha256(request_payload),
    }
    return DiagnosticMaterial(
        fixture=dict(fixture),
        request=request,
        messages=messages,
        grounding_identity=grounding_identity,
        input_identity=input_identity,
        knowledge_base_manifest=knowledge_base_manifest,
    )


def _provider_config(settings: Settings) -> tuple[str, str, str, str]:
    resolved = llm_service._resolve_provider_config(settings)  # reuse production resolver
    if resolved is None:
        raise ThinkingABSafeError("thinking_ab_provider_config_incomplete")
    base_url, model, api_key = resolved
    provider = settings.llm_provider
    if provider != EXPECTED_PROVIDER:
        raise ThinkingABSafeError("thinking_ab_provider_mismatch")
    if base_url != EXPECTED_PROVIDER_BASE_URL:
        raise ThinkingABSafeError("thinking_ab_provider_base_url_mismatch")
    if model != EXPECTED_MODEL:
        raise ThinkingABSafeError("thinking_ab_model_mismatch")
    if not api_key:
        raise ThinkingABSafeError("thinking_ab_provider_credential_missing")
    return provider, base_url, model, api_key


def load_provider_env(path: Path = EXPECTED_PROVIDER_ENV) -> dict[str, Any]:
    if not path.exists():
        return {"path": str(path), "exists": False, "loaded_keys": []}
    loaded: list[str] = []
    try:
        for raw_line in path.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#") or "=" not in line:
                continue
            key, value = line.split("=", 1)
            key = key.strip()
            if key in {
                "LLM_PROVIDER",
                "LLM_BASE_URL",
                "LLM_MODEL",
                "OPENAI_COMPATIBLE_BASE_URL",
                "OPENAI_COMPATIBLE_MODEL",
                "OPENAI_COMPATIBLE_API_KEY",
                "LLM_API_KEY",
                "LLM_TEMPERATURE",
                "LLM_MAX_TOKENS",
            }:
                os.environ.setdefault(key, value.strip().strip("\"'"))
                loaded.append(key)
    except OSError as exc:
        raise ThinkingABSafeError("thinking_ab_provider_env_read_failed") from exc
    cache_clear = getattr(get_settings, "cache_clear", None)
    if callable(cache_clear):
        cache_clear()
    return {"path": str(path), "exists": True, "loaded_keys": sorted(set(loaded))}


def _execution_settings(settings: Settings) -> Settings:
    return settings.model_copy(update={"llm_max_attempts": SDK_MAX_ATTEMPTS})


def provider_payload_for_group(
    *,
    material: DiagnosticMaterial,
    group: str,
    settings: Settings,
) -> dict[str, Any]:
    thinking_mode = GROUP_MODES[group]
    provider, base_url, model, _api_key = _provider_config(settings)
    payload: dict[str, Any] = {
        "model": model,
        "messages": llm_service._normalize_messages(material.messages),
        "temperature": TEMPERATURE,
        "max_tokens": MAX_TOKENS,
        "stream": STREAM,
        "response_format": {"type": RESPONSE_FORMAT},
    }
    if thinking_mode == "disabled_if_supported" and llm_service._supports_thinking_control(
        provider=provider,
        base_url=base_url,
        model=model,
    ):
        payload["thinking"] = {"type": "disabled"}
    return payload


def request_projection(
    *,
    provider_payload: Mapping[str, Any],
    material: DiagnosticMaterial,
    group: str,
    include_thinking: bool,
) -> dict[str, Any]:
    projection = {
        "group": group,
        "model": provider_payload.get("model"),
        "messages_sha256": canonical_sha256(provider_payload.get("messages")),
        "max_tokens": provider_payload.get("max_tokens"),
        "temperature": provider_payload.get("temperature"),
        "response_format": provider_payload.get("response_format"),
        "stream": provider_payload.get("stream"),
        "grounding_identity": material.grounding_identity,
        "generation_unit_id": GENERATION_UNIT_ID,
    }
    if include_thinking:
        projection["thinking"] = provider_payload.get("thinking", "provider_default")
    return projection


def build_group_request_summaries(
    *,
    material: DiagnosticMaterial,
    settings: Settings,
) -> dict[str, Any]:
    groups: dict[str, Any] = {}
    excluding_hashes: set[str] = set()
    for group in ("A", "B"):
        payload = provider_payload_for_group(
            material=material,
            group=group,
            settings=settings,
        )
        projection = request_projection(
            provider_payload=payload,
            material=material,
            group=group,
            include_thinking=True,
        )
        excluding_projection = request_projection(
            provider_payload=payload,
            material=material,
            group="AB",
            include_thinking=False,
        )
        excluding_hash = canonical_sha256(excluding_projection)
        excluding_hashes.add(excluding_hash)
        groups[group] = {
            "thinking_mode": GROUP_MODES[group],
            "thinking_payload": (
                "disabled"
                if payload.get("thinking") == {"type": "disabled"}
                else "provider_default"
            ),
            "request_hash": canonical_sha256(projection),
            "request_hash_excluding_thinking": excluding_hash,
            "request_projection": projection,
        }
    if len(excluding_hashes) != 1:
        raise ThinkingABSafeError("thinking_ab_request_projection_drift")
    return {
        "groups": groups,
        "request_hash_excluding_thinking": next(iter(excluding_hashes)),
        "identical_excluding_thinking": True,
    }


def output_metrics(value: Mapping[str, Any]) -> dict[str, int | bool]:
    strings = _strings_in(value)
    payload_bytes = len(canonical_json_bytes(value))
    estimated_tokens = (payload_bytes + 3) // 4
    return {
        "canonical_utf8_bytes": payload_bytes,
        "estimated_tokens": estimated_tokens,
        "max_single_string_bytes": max(
            (len(item.encode("utf-8")) for item in strings),
            default=0,
        ),
        "total_narrative_string_bytes": sum(
            len(item.encode("utf-8")) for item in strings
        ),
        "under_offline_gate": estimated_tokens <= PHASE4_RAG_MAX_ESTIMATED_PAYLOAD_TOKENS,
    }


def _strings_in(value: Any) -> list[str]:
    if isinstance(value, str):
        return [value]
    if isinstance(value, Mapping):
        result: list[str] = []
        for item in value.values():
            result.extend(_strings_in(item))
        return result
    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        result = []
        for item in value:
            result.extend(_strings_in(item))
        return result
    return []


def evaluate_assistant_content(
    response_text: str,
    *,
    request: CourseContentRequest,
) -> dict[str, Any]:
    try:
        parsed = _parse_content_for_request(response_text, request)
        RagCourseContentResponse.model_validate(parsed)
    except Exception as exc:
        return {
            "json_parse_status": "invalid",
            "schema_status": "invalid",
            "validation_error_summary": _safe_error_summary(exc),
            "required_fields_complete": False,
            "quality": {"status": "invalid"},
        }
    required_fields = tuple(RagCourseContentResponse.model_fields)
    missing = [field for field in required_fields if field not in parsed]
    quality = deterministic_quality_summary(parsed, request=request)
    return {
        "json_parse_status": "valid",
        "schema_status": "valid",
        "validation_error_summary": "",
        "required_fields_complete": not missing,
        "required_field_count": len(required_fields),
        "missing_required_fields": missing,
        "output_metrics": output_metrics(parsed),
        "quality": quality,
    }


def deterministic_quality_summary(
    parsed: Mapping[str, Any],
    *,
    request: CourseContentRequest,
) -> dict[str, Any]:
    text_blob = json.dumps(parsed, ensure_ascii=False)
    sections = parsed.get("sections") if isinstance(parsed.get("sections"), list) else []
    checks = {
        "learning_objective_count": len(parsed.get("learning_objectives") or []) == 2,
        "section_count": len(sections) == 3,
        "example_count": len(parsed.get("examples") or []) == 1,
        "case_study_present": isinstance(parsed.get("case_study"), Mapping),
        "hands_on_task_present": isinstance(parsed.get("hands_on_task"), Mapping),
        "check_question_count": len(parsed.get("check_questions") or []) == 2,
        "lecture_notes_present": isinstance(parsed.get("lecture_notes"), Mapping),
        "hands_on_guide_present": isinstance(parsed.get("hands_on_guide"), Mapping),
        "learner_segment_matches": parsed.get("learner_segment") == request.learner_segment,
        "knowledge_tags_match": parsed.get("knowledge_tags") == request.knowledge_tags,
        "slide_outline_empty": parsed.get("slide_outline") == [],
        "source_and_fallback_correct": parsed.get("source") == "llm"
        and parsed.get("fallback_used") is False,
        "no_obvious_placeholder": not re.search(r"\b(TODO|TBD|PLACEHOLDER)\b|占位", text_blob),
        "no_duplicate_section_explanations": len(
            {
                str(section.get("explanation") or "")
                for section in sections
                if isinstance(section, Mapping)
            }
        )
        == len(sections),
    }
    return {
        "status": "pass" if all(checks.values()) else "review",
        "checks": checks,
    }


def _safe_error_summary(exc: BaseException) -> str:
    text = re.sub(r"[^a-zA-Z0-9_.;:=, <>\\[\\]-]+", "_", str(exc))
    return text[:1200]


def safe_usage(value: Any) -> dict[str, int]:
    if not isinstance(value, Mapping):
        return {}
    return {
        key: int(value[key])
        for key in SAFE_USAGE_KEYS
        if isinstance(value.get(key), int)
        and not isinstance(value.get(key), bool)
        and int(value[key]) >= 0
    }


def assistant_content_from_response(response: httpx.Response) -> str:
    try:
        payload = response.json()
    except ValueError:
        return ""
    try:
        content = payload["choices"][0]["message"].get("content")
    except (KeyError, IndexError, TypeError, AttributeError):
        return ""
    return content if isinstance(content, str) else ""


def finish_reason_from_response(response: httpx.Response) -> str:
    try:
        payload = response.json()
        finish = payload["choices"][0].get("finish_reason")
    except (ValueError, KeyError, IndexError, TypeError, AttributeError):
        return "unknown"
    return str(finish or "unknown")


def usage_from_response(response: httpx.Response) -> dict[str, int]:
    try:
        payload = response.json()
    except ValueError:
        return {}
    usage = safe_usage(payload.get("usage"))
    details = payload.get("usage", {}).get("prompt_tokens_details")
    if isinstance(details, Mapping) and isinstance(details.get("cached_tokens"), int):
        usage["cached_tokens"] = int(details["cached_tokens"])
    completion_details = payload.get("usage", {}).get("completion_tokens_details")
    if isinstance(completion_details, Mapping) and isinstance(
        completion_details.get("reasoning_tokens"),
        int,
    ):
        usage["reasoning_tokens"] = int(completion_details["reasoning_tokens"])
    return usage


def write_controlled_response_file(
    *,
    audit_directory: Path,
    session_id: str,
    sequence: int,
    text: str,
    privacy_values: Sequence[str] = (),
) -> dict[str, Any]:
    payload = text.encode("utf-8")
    if len(payload) > CONTROLLED_RESPONSE_SIZE_LIMIT_BYTES:
        raise ThinkingABSafeError("thinking_ab_response_too_large")
    if privacy_issues({"controlled": text}, privacy_values=privacy_values):
        raise ThinkingABSafeError("thinking_ab_response_privacy_scan_failed")
    target = audit_directory / f"{session_id}-response-{sequence:03d}.json"
    temporary = audit_directory / f".{session_id}-response-{sequence:03d}.tmp"
    if target.exists() or target.is_symlink() or temporary.exists():
        raise ThinkingABSafeError("thinking_ab_response_file_exists")
    try:
        with temporary.open("xb") as handle:
            handle.write(payload)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    except OSError as exc:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise ThinkingABSafeError("thinking_ab_response_write_failed") from exc
    return {
        "name": target.name,
        "size_bytes": target.stat().st_size,
        "sha256": sha256_file(target),
    }


class ThinkingABTransportObserver:
    def __init__(
        self,
        *,
        session_id: str,
        records: list[dict[str, Any]],
        hard_cap: int = DISPATCH_CAP,
        response_audit_directory: Path | None = None,
        privacy_values: Sequence[str] = (),
    ) -> None:
        self.session_id = session_id
        self.records = records
        self.hard_cap = hard_cap
        self.response_audit_directory = response_audit_directory
        self.privacy_values = tuple(value for value in privacy_values if value)

    @contextmanager
    def install(self):
        original_post = httpx.AsyncClient.post
        observer = self

        async def observed_post(client, url, *args, **kwargs):
            if len(observer.records) >= observer.hard_cap:
                raise ThinkingABSafeError("thinking_ab_physical_dispatch_cap_exceeded")
            scope = get_active_provider_dispatch_scope()
            if scope is None:
                raise ThinkingABSafeError("thinking_ab_dispatch_scope_missing")
            if scope.agent_key != "course_generation":
                raise ThinkingABSafeError("thinking_ab_dispatch_scope_agent_mismatch")
            if scope.generation_unit_id != GENERATION_UNIT_ID:
                raise ThinkingABSafeError("thinking_ab_generation_unit_mismatch")
            if scope.logical_call_kind != "primary":
                raise ThinkingABSafeError("thinking_ab_repair_forbidden")
            payload = kwargs.get("json")
            if not isinstance(payload, Mapping):
                raise ThinkingABSafeError("thinking_ab_provider_payload_missing")
            if url != EXPECTED_CHAT_COMPLETIONS_URL:
                raise ThinkingABSafeError("thinking_ab_provider_url_mismatch")
            sequence = len(observer.records) + 1
            started = perf_counter()
            response = await original_post(client, url, *args, **kwargs)
            latency_ms = int((perf_counter() - started) * 1000)
            content = assistant_content_from_response(response)
            record: dict[str, Any] = {
                "sequence": sequence,
                "group": "B"
                if payload.get("thinking") == {"type": "disabled"}
                else "A",
                "thinking": "disabled"
                if payload.get("thinking") == {"type": "disabled"}
                else "provider_default",
                "agent_key": scope.agent_key,
                "generation_unit_id": scope.generation_unit_id,
                "logical_call_kind": scope.logical_call_kind,
                "model": payload.get("model"),
                "max_tokens": payload.get("max_tokens"),
                "temperature": payload.get("temperature"),
                "response_format": payload.get("response_format"),
                "stream": payload.get("stream"),
                "request_sha256": canonical_sha256(payload),
                "request_sha256_excluding_thinking": canonical_sha256(
                    {key: value for key, value in payload.items() if key != "thinking"}
                ),
                "finish_reason": finish_reason_from_response(response),
                "usage": usage_from_response(response),
                "assistant_content_sha256": sha256_text(content),
                "assistant_content_bytes": len(content.encode("utf-8")),
                "latency_ms": latency_ms,
                "transport_error_code": None,
            }
            if observer.response_audit_directory is not None:
                record["controlled_response_file"] = write_controlled_response_file(
                    audit_directory=observer.response_audit_directory,
                    session_id=observer.session_id,
                    sequence=sequence,
                    text=response.text,
                    privacy_values=observer.privacy_values,
                )
            observer.records.append(record)
            return response

        httpx.AsyncClient.post = observed_post
        try:
            yield
        finally:
            httpx.AsyncClient.post = original_post


@contextmanager
def provider_dispatch_context(scope: ProviderDispatchScope):
    token = activate_provider_dispatch_scope(scope)
    try:
        yield
    finally:
        reset_provider_dispatch_scope(token)


async def run_group(
    *,
    group: str,
    material: DiagnosticMaterial,
    settings: Settings,
) -> dict[str, Any]:
    mode = GROUP_MODES[group]
    scope = ProviderDispatchScope(
        classification="evidence",
        agent_key="course_generation",
        logical_call_id=f"thinking-ab:{group}:{GENERATION_UNIT_ID}:primary:01",
        generation_unit_id=GENERATION_UNIT_ID,
        logical_call_kind="primary",
    )
    with provider_dispatch_context(scope):
        response_text = await llm_service.chat(
            messages=material.messages,
            max_tokens=MAX_TOKENS,
            temperature=TEMPERATURE,
            response_format=RESPONSE_FORMAT,
            settings=_execution_settings(settings),
            thinking_mode=mode,
            raise_on_error=True,
        )
    if response_text is None:
        raise ThinkingABSafeError("thinking_ab_empty_provider_response")
    return evaluate_assistant_content(response_text, request=material.request)


def execute_diagnostic(
    *,
    session_id: str,
    fixture_path: Path,
    audit_directory: Path,
    provider_env_path: Path = EXPECTED_PROVIDER_ENV,
    settings: Settings | None = None,
) -> dict[str, Any]:
    material = build_diagnostic_material(load_fixture(fixture_path))
    provider_env = load_provider_env(provider_env_path) if settings is None else {}
    resolved_settings = settings or get_settings()
    _provider_config(resolved_settings)
    records: list[dict[str, Any]] = []
    if audit_directory.exists():
        if not audit_directory.is_dir() or any(audit_directory.iterdir()):
            raise ThinkingABSafeError("thinking_ab_audit_directory_not_empty")
    else:
        audit_directory.mkdir(parents=True, exist_ok=False)
    observer = ThinkingABTransportObserver(
        session_id=session_id,
        records=records,
        response_audit_directory=audit_directory,
        privacy_values=(_provider_config(resolved_settings)[3],),
    )
    evaluations: dict[str, Any] = {}
    with observer.install():
        for group in ("A", "B"):
            evaluations[group] = asyncio.run(
                run_group(group=group, material=material, settings=resolved_settings)
            )
    return {
        "mode": "execute",
        "session_id": session_id,
        "dispatch_cap": DISPATCH_CAP,
        "repair": REPAIR_COUNT,
        "retry": RETRY_COUNT,
        "records": records,
        "evaluations": evaluations,
        "provider_called": True,
        "http_dispatches": len(records),
        "provider_env": {
            "path": provider_env.get("path", ""),
            "exists": provider_env.get("exists", False),
            "loaded_key_count": len(provider_env.get("loaded_keys", [])),
        },
    }


def prompt_sha256() -> str:
    return sha256_text(PHASE4_RAG_CONTENT_PROMPT)


def schema_contract_sha256() -> str:
    return canonical_sha256(RagCourseContentResponse.model_json_schema())


def normalizer_sha256() -> str:
    functions = [
        course_content_agent_module._normalize_phase4_rag_content,
        course_content_agent_module._normalize_phase4_rag_section_aliases,
        course_content_agent_module._normalize_phase4_rag_example_aliases,
        course_content_agent_module._normalize_phase4_rag_check_questions,
        course_content_agent_module._normalize_phase4_rag_slide_outline_alias,
        _parse_content_for_request,
    ]
    source = "\n\n".join(inspect.getsource(func) for func in functions)
    return sha256_text(source)


def git_head() -> str:
    try:
        return subprocess.check_output(
            ["git", "rev-parse", "HEAD"],
            cwd=WORKTREE_ROOT,
            text=True,
            encoding="utf-8",
            stderr=subprocess.DEVNULL,
        ).strip()
    except (OSError, subprocess.CalledProcessError) as exc:
        raise ThinkingABSafeError("thinking_ab_git_head_failed") from exc


def python_sha256() -> str:
    return sha256_file(Path(sys.executable))


def conservative_cost() -> dict[str, Any]:
    per_call = (
        Decimal(CONTEXT_LIMIT_TOKENS) / Decimal(1_000_000)
    ) * INPUT_PRICE_CNY_PER_MILLION + (
        Decimal(MAX_TOKENS) / Decimal(1_000_000)
    ) * OUTPUT_PRICE_CNY_PER_MILLION
    total = per_call * Decimal(2)
    rounded = total.quantize(Decimal("0.01"), rounding=ROUND_CEILING)
    return {
        "input_price_cny_per_million": str(INPUT_PRICE_CNY_PER_MILLION),
        "output_price_cny_per_million": str(OUTPUT_PRICE_CNY_PER_MILLION),
        "context_limit_tokens": CONTEXT_LIMIT_TOKENS,
        "max_output_tokens_per_call": MAX_TOKENS,
        "dispatches": DISPATCH_CAP,
        "formula": (
            "ceil_cent(2 * ((1000000/1000000*1) + "
            "(3600/1000000*2)))"
        ),
        "conservative_worst_case_cost_cny": format(rounded, ".2f"),
        "recommended_authorization_cap_cny": format(rounded, ".2f"),
        "price_source": PRICE_SOURCE_URL,
    }


def prepare_session_dirs(
    *,
    session_id: str,
    tmp_root: Path,
    audit_root: Path,
    create: bool,
) -> dict[str, Any]:
    tmp_dir = tmp_root / session_id
    audit_dir = audit_root / session_id
    if tmp_dir.exists() or audit_dir.exists():
        raise ThinkingABSafeError("thinking_ab_session_directory_exists")
    if create:
        tmp_root.mkdir(parents=True, exist_ok=True)
        audit_root.mkdir(parents=True, exist_ok=True)
        tmp_dir.mkdir()
        audit_dir.mkdir()
    return {
        "session": session_id,
        "tmp_directory": str(tmp_dir),
        "audit_directory": str(audit_dir),
        "tmp_created": tmp_dir.exists(),
        "audit_created": audit_dir.exists(),
        "audit_empty": (not audit_dir.exists()) or not any(audit_dir.iterdir()),
    }


def build_preflight_summary(
    *,
    session_id: str = DEFAULT_SESSION_ID,
    fixture_path: Path = DEFAULT_FIXTURE_PATH,
    tmp_root: Path = DEFAULT_TMP_ROOT,
    audit_root: Path = DEFAULT_AUDIT_ROOT,
    create_session_dirs: bool = True,
    provider_env_path: Path = EXPECTED_PROVIDER_ENV,
    settings: Settings | None = None,
) -> dict[str, Any]:
    material = build_diagnostic_material(load_fixture(fixture_path))
    provider_env = load_provider_env(provider_env_path) if settings is None else {}
    resolved_settings = settings or get_settings()
    provider, _base_url, model, api_key = _provider_config(resolved_settings)
    request_summary = build_group_request_summaries(
        material=material,
        settings=resolved_settings,
    )
    session = prepare_session_dirs(
        session_id=session_id,
        tmp_root=tmp_root,
        audit_root=audit_root,
        create=create_session_dirs,
    )
    summary = {
        "result": "PASS",
        "status": "READY_FOR_AUTHORIZED_AB",
        "mode": "preflight",
        "session_id": session_id,
        "candidate_head": git_head(),
        "runner_sha256": sha256_file(Path(__file__).resolve()),
        "python_sha256": python_sha256(),
        "prompt_sha256": prompt_sha256(),
        "schema_contract_sha256": schema_contract_sha256(),
        "normalizer_sha256": normalizer_sha256(),
        "knowledge_base_manifest": {
            key: material.knowledge_base_manifest[key]
            for key in (
                "manifest_id",
                "knowledge_base_id",
                "knowledge_base_version",
                "source_version",
                "chunk_count",
                "required_point_count",
                "sha256",
            )
        },
        "input_identity": material.input_identity,
        "grounding_identity": material.grounding_identity,
        "request_comparison": request_summary,
        "only_changed_variable": "thinking",
        "dispatch_cap": DISPATCH_CAP,
        "repair": REPAIR_COUNT,
        "retry": RETRY_COUNT,
        "sdk_retry_disabled": True,
        "automatic_rerun": False,
        "formal_artifacts": "none",
        "database": "NOT_REQUIRED",
        "database_empty": "NOT_REQUIRED",
        "session_directories": session,
        "provider": provider,
        "model": model,
        "credential": "present_not_printed" if api_key else "missing",
        "provider_env": {
            "path": provider_env.get("path", ""),
            "exists": provider_env.get("exists", False),
            "loaded_key_count": len(provider_env.get("loaded_keys", [])),
        },
        "max_tokens": MAX_TOKENS,
        "temperature": TEMPERATURE,
        "response_format": RESPONSE_FORMAT,
        "stream": STREAM,
        "cost": conservative_cost(),
        "provider_called": False,
        "http_dispatches": 0,
        "formal_orchestrator_loaded": "app.agents.mock_orchestrator" in sys.modules,
        "generated_at_utc": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
    }
    assert_safe_payload(summary, privacy_values=(api_key,))
    return summary


def _safe_failure(code: str) -> dict[str, Any]:
    return {
        "result": "FAIL",
        "status": "AB_BLOCKED",
        "error_code": code,
        "provider_called": False,
        "http_dispatches": 0,
    }


def _parse_args(argv: Sequence[str]) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Course Generation thinking A/B runner")
    subparsers = parser.add_subparsers(dest="command", required=True)
    for name in ("preflight", "execute"):
        subparser = subparsers.add_parser(name)
        subparser.add_argument("--session-id", default=DEFAULT_SESSION_ID)
        subparser.add_argument("--fixture", type=Path, default=DEFAULT_FIXTURE_PATH)
        subparser.add_argument("--tmp-root", type=Path, default=DEFAULT_TMP_ROOT)
        subparser.add_argument("--audit-root", type=Path, default=DEFAULT_AUDIT_ROOT)
        subparser.add_argument("--provider-env", type=Path, default=EXPECTED_PROVIDER_ENV)
    subparsers.choices["preflight"].add_argument(
        "--no-create-session-dirs",
        action="store_true",
    )
    subparsers.choices["execute"].add_argument(
        "--allow-live-provider",
        action="store_true",
    )
    return parser.parse_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args = _parse_args(tuple(sys.argv[1:] if argv is None else argv))
    try:
        if args.command == "preflight":
            payload = build_preflight_summary(
                session_id=args.session_id,
                fixture_path=args.fixture,
                tmp_root=args.tmp_root,
                audit_root=args.audit_root,
                create_session_dirs=not args.no_create_session_dirs,
                provider_env_path=args.provider_env,
            )
        elif not args.allow_live_provider:
            payload = _safe_failure("thinking_ab_execute_requires_live_authorization")
        else:
            payload = execute_diagnostic(
                session_id=args.session_id,
                fixture_path=args.fixture,
                audit_directory=args.audit_root / args.session_id,
                provider_env_path=args.provider_env,
            )
        print(canonical_json_bytes(payload).decode("utf-8"))
        return 0 if payload.get("result") == "PASS" else 2
    except ThinkingABSafeError as exc:
        payload = _safe_failure(str(exc))
        print(canonical_json_bytes(payload).decode("utf-8"))
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
