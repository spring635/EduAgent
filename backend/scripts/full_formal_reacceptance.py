from __future__ import annotations

import argparse
import asyncio
from collections.abc import Callable, Mapping, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from decimal import Decimal
import hashlib
import importlib.util
import json
import logging
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
from time import perf_counter
from typing import Any

import httpx


EXPECTED_PROVIDER = "openai_compatible"
EXPECTED_MODEL = "mimo-v2.5-pro"
EXPECTED_PROVIDER_BASE_URL = "https://api.xiaomimimo.com/v1"
EXPECTED_CHAT_COMPLETIONS_URL = f"{EXPECTED_PROVIDER_BASE_URL}/chat/completions"
EXPECTED_BRANCH = "codex/handoff-preparation"
# Provider .env location: overridable via EDUAGENT_PROVIDER_ENV_FILE so the
# acceptance run is not bound to one operator's local absolute path.
_PROVIDER_ENV_OVERRIDE = os.environ.get("EDUAGENT_PROVIDER_ENV_FILE", "").strip()
EXPECTED_PROVIDER_ENV = (
    Path(_PROVIDER_ENV_OVERRIDE).expanduser()
    if _PROVIDER_ENV_OVERRIDE
    else Path(__file__).resolve().parents[1] / ".env"
)
EXPECTED_SESSION_ID = "phase3-reaccept-20260806-01"
AUTHORIZED_SCOPE = EXPECTED_SESSION_ID

MAX_LOGICAL_REQUESTS = 37
MAX_PHYSICAL_DISPATCHES = 37
MAX_PRIMARY_LOGICAL_CALLS = 31
MAX_MODEL_REPAIRS = 6
MAX_MODEL_REPAIRS_PER_INVOCATION = 1
MAX_LOCAL_REPAIRS_PER_INVOCATION = 1
FORMAL_TASK_PROVIDER_DISPATCH_HARD_CAP = 48
FORMAL_TRANSPORT_RETRY_ALLOCATION = 11
TRANSPORT_RETRY_LIMIT = 0
TASK_TIMEOUT_SECONDS = 1200
TRANSPORT_TIMEOUT_SECONDS = 180
MAX_REQUESTED_TOKENS = 4096
FIXTURE_SIZE_LIMIT_BYTES = 256 * 1024
CONTROLLED_RESPONSE_SIZE_LIMIT_BYTES = 512 * 1024
CONTROLLED_RESPONSE_RETENTION_MODE = "controlled_provider_response_observation_v1"
INPUT_PRICE_CNY_PER_MILLION = Decimal("1")
OUTPUT_PRICE_CNY_PER_MILLION = Decimal("2")
APPROVED_COST_LIMIT_CNY = Decimal("1.00")

REQUIRED_STAGE_KEYS: tuple[str, ...] = (
    "target_recognition",
    "diagnosis",
    "retrieval",
    "planning",
    "course_generation",
    "practice_test",
    "review",
    "decision",
)
ARTIFACT_COUNT_KEYS: tuple[str, ...] = (
    "courses",
    "course_slides",
    "practice_guides",
    "test_items",
    "learning_paths",
    "review_reports",
    "user_courses",
    "evidence_sidecars",
)
SAFE_USAGE_KEYS: tuple[str, ...] = (
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "cached_tokens",
    "reasoning_tokens",
)
EXPECTED_ARTIFACT_COUNTS: dict[str, int] = {
    "courses": 1,
    "course_slides": 8,
    "practice_guides": 1,
    "test_items": 4,
    "learning_paths": 1,
    "review_reports": 1,
    "user_courses": 1,
    "evidence_sidecars": 1,
}
PROVIDER_DEFAULT_THINKING_AGENT_KEYS: frozenset[str] = frozenset(
    {"diagnosis", "practice_test", "review", "decision"}
)
SESSION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
HEAD_RE = re.compile(r"^[0-9a-f]{40}$")
SAFE_CODE_RE = re.compile(r"^[a-z0-9_]{1,96}$")
_FIXED_PRIVACY_MARKERS: tuple[str, ...] = (
    "Authorization",
    "Bearer ",
    "api_key",
    "authorization_header",
    "full_grounding",
    "grounding_context",
    "messages",
    "prompt",
    "raw_prompt",
    "raw_response",
    "response_body",
)
_FIXTURE_FORBIDDEN_EXACT_FIELD_NAMES: frozenset[str] = frozenset(
    {
        "authorization",
        "authorization_header",
        "headers",
        "request_headers",
        "api_key",
        "openai_compatible_api_key",
        "provider_api_key",
        "provider_env_secret",
        "messages",
        "raw_messages",
        "request_messages",
        "prompt",
        "raw_prompt",
        "system_prompt",
        "user_prompt",
        "full_prompt",
        "request_prompt",
        "full_grounding",
        "grounding_context",
        "raw_response",
        "raw_response_body",
        "response_body",
        "request_body",
        "raw_request",
        "request_payload",
        "full_request",
    }
)
_FIXTURE_FORBIDDEN_FIELD_NAME_FRAGMENTS: tuple[str, ...] = ("api_key",)
_FIXTURE_FORBIDDEN_VALUE_MARKERS: tuple[str, ...] = (
    "Authorization:",
    "Bearer ",
    "raw_prompt",
    "full_grounding",
    "grounding_context",
    "raw_response",
    "response_body",
)
_FIXTURE_ALLOWED_STRING_VALUES: dict[tuple[str, ...], frozenset[str]] = {
    ("evidence_retention", "response_file_mode"): frozenset(
        {CONTROLLED_RESPONSE_RETENTION_MODE}
    ),
    ("evidence_retention", "request_retention_mode"): frozenset(
        {"redacted_hash_only"}
    ),
}
_API_KEY_VALUE_RE = re.compile(r"\b(?:sk|rk|dk)-[A-Za-z0-9][A-Za-z0-9_-]{8,}\b")
_CONTROLLED_RESPONSE_PRIVACY_MARKERS: tuple[str, ...] = (
    "Authorization",
    "Bearer ",
    "api_key",
    "OPENAI_COMPATIBLE_API_KEY",
)


class FullLiveSafeError(RuntimeError):
    """A fixed safe code suitable for console output and retained audit."""


class FullLiveAuditPersistenceError(RuntimeError):
    """Audit write failed after a business execution summary was available."""

    def __init__(self, code: str, business_summary: Mapping[str, Any]) -> None:
        super().__init__(code)
        self.business_summary = dict(business_summary)


def _path_is_reparse_point(path: Path) -> bool:
    try:
        return bool(path.stat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT)
    except AttributeError:
        return False
    except OSError as exc:
        raise FullLiveSafeError("full_live_planning_helper_bootstrap_failed") from exc


def _load_sibling_planning_helper() -> Any:
    try:
        runner_path = Path(__file__).resolve(strict=True)
        helper_path = runner_path.with_name(
            "planning_only_live_acceptance.py"
        ).resolve(strict=True)
    except OSError as exc:
        raise FullLiveSafeError("full_live_planning_helper_bootstrap_failed") from exc
    if (
        helper_path.parent != runner_path.parent
        or helper_path.name != "planning_only_live_acceptance.py"
        or not helper_path.is_file()
        or _path_is_reparse_point(helper_path)
    ):
        raise FullLiveSafeError("full_live_planning_helper_bootstrap_failed")
    spec = importlib.util.spec_from_file_location(
        "_eduagent_full_formal_planning_only_live_acceptance",
        helper_path,
    )
    if spec is None or spec.loader is None:
        raise FullLiveSafeError("full_live_planning_helper_bootstrap_failed")
    module = importlib.util.module_from_spec(spec)
    previous = sys.modules.get(spec.name)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        if previous is None:
            sys.modules.pop(spec.name, None)
        else:
            sys.modules[spec.name] = previous
        raise FullLiveSafeError("full_live_planning_helper_bootstrap_failed") from exc
    return module


def _load_sibling_frozen_hash_helpers() -> Any:
    try:
        runner_path = Path(__file__).resolve(strict=True)
        helper_path = runner_path.with_name(
            "full_formal_frozen_hashes.py"
        ).resolve(strict=True)
    except OSError as exc:
        raise FullLiveSafeError("full_live_frozen_hash_helper_unavailable") from exc
    if (
        helper_path.parent != runner_path.parent
        or helper_path.name != "full_formal_frozen_hashes.py"
        or not helper_path.is_file()
        or _path_is_reparse_point(helper_path)
    ):
        raise FullLiveSafeError("full_live_frozen_hash_helper_unavailable")
    spec = importlib.util.spec_from_file_location(
        "_eduagent_full_formal_frozen_hashes",
        helper_path,
    )
    if spec is None or spec.loader is None:
        raise FullLiveSafeError("full_live_frozen_hash_helper_unavailable")
    module = importlib.util.module_from_spec(spec)
    previous = sys.modules.get(spec.name)
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    except Exception as exc:
        if previous is None:
            sys.modules.pop(spec.name, None)
        else:
            sys.modules[spec.name] = previous
        raise FullLiveSafeError("full_live_frozen_hash_helper_unavailable") from exc
    return module


_PLANNING_HELPER_BOOTSTRAP_ERROR: str | None = None
try:
    planning_helpers = _load_sibling_planning_helper()
except FullLiveSafeError as exc:
    planning_helpers = None
    _PLANNING_HELPER_BOOTSTRAP_ERROR = str(exc)

_FROZEN_HASH_HELPER_BOOTSTRAP_ERROR: str | None = None
try:
    frozen_hash_helpers = _load_sibling_frozen_hash_helpers()
except FullLiveSafeError as exc:
    frozen_hash_helpers = None
    _FROZEN_HASH_HELPER_BOOTSTRAP_ERROR = str(exc)


def canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def canonical_sha256(value: Any) -> str:
    return hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def sha256_text(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as handle:
            for block in iter(lambda: handle.read(1024 * 1024), b""):
                digest.update(block)
    except OSError as exc:
        raise FullLiveSafeError("full_live_file_hash_failed") from exc
    return digest.hexdigest()


def _safe_usage(value: Any) -> dict[str, int]:
    if not isinstance(value, Mapping):
        return {}
    result = {
        key: int(value[key])
        for key in ("prompt_tokens", "completion_tokens", "total_tokens")
        if isinstance(value.get(key), int)
        and not isinstance(value.get(key), bool)
        and int(value[key]) >= 0
    }
    prompt_details = value.get("prompt_tokens_details")
    if isinstance(prompt_details, Mapping):
        cached = prompt_details.get("cached_tokens")
        if isinstance(cached, int) and not isinstance(cached, bool) and cached >= 0:
            result["cached_tokens"] = int(cached)
    completion_details = value.get("completion_tokens_details")
    if isinstance(completion_details, Mapping):
        reasoning = completion_details.get("reasoning_tokens")
        if (
            isinstance(reasoning, int)
            and not isinstance(reasoning, bool)
            and reasoning >= 0
        ):
            result["reasoning_tokens"] = int(reasoning)
    return result


def _response_observation(response: httpx.Response) -> dict[str, Any]:
    result: dict[str, Any] = {
        "status_code": int(response.status_code),
        "finish_reason": None,
        "usage": {},
        "raw_content_sha256": None,
        "raw_content_length": 0,
    }
    try:
        body = response.json()
    except (TypeError, ValueError):
        return result
    if not isinstance(body, Mapping):
        return result
    choices = body.get("choices")
    choice = (
        choices[0]
        if isinstance(choices, list)
        and choices
        and isinstance(choices[0], Mapping)
        else {}
    )
    message = choice.get("message") if isinstance(choice, Mapping) else {}
    raw_content = (
        message.get("content") if isinstance(message, Mapping) else None
    )
    content = raw_content if isinstance(raw_content, str) else ""
    finish_reason = choice.get("finish_reason") if isinstance(choice, Mapping) else None
    result.update(
        {
            "finish_reason": (
                str(finish_reason) if isinstance(finish_reason, str) else None
            ),
            "usage": _safe_usage(body.get("usage")),
            "raw_content_sha256": sha256_text(content),
            "raw_content_length": len(content.encode("utf-8")),
        }
    )
    return result


def _safe_transport_error_code(exc: BaseException) -> str:
    if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
        return "transport_timeout"
    if isinstance(exc, httpx.ConnectError):
        return "transport_connection_error"
    if isinstance(exc, httpx.TransportError):
        return "transport_error"
    return "transport_call_failed"


def _safe_timeout_value(value: Any) -> int | float | None:
    if value is None or isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    numeric = float(value)
    if numeric.is_integer():
        return int(numeric)
    return numeric


def _safe_timeout_config(client: httpx.AsyncClient) -> dict[str, int | float | None]:
    timeout = getattr(client, "timeout", None)
    summary = {
        "connect_seconds": _safe_timeout_value(getattr(timeout, "connect", None)),
        "read_seconds": _safe_timeout_value(getattr(timeout, "read", None)),
        "write_seconds": _safe_timeout_value(getattr(timeout, "write", None)),
        "pool_seconds": _safe_timeout_value(getattr(timeout, "pool", None)),
    }
    return summary


def _safe_timeout_phase(exc: BaseException) -> str | None:
    if isinstance(exc, TimeoutError):
        return "total"
    if isinstance(exc, httpx.ConnectTimeout):
        return "connect"
    if isinstance(exc, httpx.ReadTimeout):
        return "read"
    if isinstance(exc, httpx.WriteTimeout):
        return "write"
    if isinstance(exc, httpx.PoolTimeout):
        return "pool"
    if isinstance(exc, httpx.TimeoutException):
        return "unknown"
    return None


def _safe_timeout_class(exc: BaseException) -> str | None:
    if isinstance(exc, (TimeoutError, httpx.TimeoutException)):
        return exc.__class__.__name__
    return None


def _safe_exception_hash(exc: BaseException) -> str:
    return sha256_text(f"{exc.__class__.__module__}.{exc.__class__.__qualname__}")


def _safe_exception_request_started(exc: BaseException) -> bool:
    try:
        request = getattr(exc, "request", None)
    except RuntimeError:
        return False
    return isinstance(request, httpx.Request)


def _safe_exception_response(exc: BaseException) -> httpx.Response | None:
    try:
        response = getattr(exc, "response", None)
    except RuntimeError:
        return None
    return response if isinstance(response, httpx.Response) else None


def _safe_response_bytes_received(response: httpx.Response | None) -> int | None:
    if response is None:
        return 0
    try:
        return len(response.content)
    except Exception:
        return None


def _transport_exception_observation(
    *,
    client: httpx.AsyncClient,
    exc: BaseException,
    elapsed_ms: float,
) -> dict[str, Any]:
    response = _safe_exception_response(exc)
    return {
        "transport_timeout_phase": _safe_timeout_phase(exc),
        "transport_timeout_class": _safe_timeout_class(exc),
        "transport_elapsed_ms": elapsed_ms,
        "transport_timeout_config": _safe_timeout_config(client),
        "transport_request_started": _safe_exception_request_started(exc),
        "transport_headers_received": response is not None,
        "transport_response_bytes_received": _safe_response_bytes_received(response),
        "transport_safe_exception_hash": _safe_exception_hash(exc),
    }


def _transport_success_observation(
    *,
    client: httpx.AsyncClient,
    response: httpx.Response,
    elapsed_ms: float,
) -> dict[str, Any]:
    return {
        "transport_timeout_phase": None,
        "transport_timeout_class": None,
        "transport_elapsed_ms": elapsed_ms,
        "transport_timeout_config": _safe_timeout_config(client),
        "transport_request_started": True,
        "transport_headers_received": True,
        "transport_response_bytes_received": _safe_response_bytes_received(response),
        "transport_safe_exception_hash": None,
    }


class FullLiveTransportObserver:
    """One-task hard gate and privacy-safe observer around the real HTTP call."""

    def __init__(
        self,
        *,
        task_id: int,
        session_id: str,
        records: list[dict[str, Any]],
        hard_cap: int = MAX_PHYSICAL_DISPATCHES,
        response_audit_directory: Path | None = None,
        privacy_values: Sequence[str] = (),
        task_started_monotonic: float | None = None,
    ) -> None:
        if task_id < 1:
            raise FullLiveSafeError("full_live_task_id_invalid")
        if SESSION_ID_RE.fullmatch(session_id or "") is None:
            raise FullLiveSafeError("full_live_session_id_invalid")
        if not 1 <= int(hard_cap) <= MAX_PHYSICAL_DISPATCHES:
            raise FullLiveSafeError("full_live_physical_dispatch_cap_invalid")
        self.task_id = int(task_id)
        self.session_id = session_id
        self.records = records
        self.hard_cap = int(hard_cap)
        self.response_audit_directory = response_audit_directory
        self.privacy_values = tuple(privacy_values)
        self.task_started_monotonic = (
            float(task_started_monotonic)
            if task_started_monotonic is not None
            else perf_counter()
        )
        self.cumulative_reserved_cost_cny = Decimal("0")
        self.budget_exhausted = False
        self.denied_reservation: dict[str, Any] | None = None
        self.request_deadline_exhausted = False

    def reservation_summary(self) -> dict[str, Any]:
        accepted = _budget_reservation_summary(self.records)
        return {
            **accepted,
            "budget_exhausted": self.budget_exhausted,
            "request_deadline_exhausted": (
                self.request_deadline_exhausted
            ),
            "denied_reservation": (
                dict(self.denied_reservation)
                if self.denied_reservation is not None
                else None
            ),
        }

    @contextmanager
    def install(self):
        from app.services.generation_budget import get_active_provider_dispatch_scope

        original_post = httpx.AsyncClient.post

        async def observed_post(
            client: httpx.AsyncClient,
            url: Any,
            *args: Any,
            **kwargs: Any,
        ) -> httpx.Response:
            if (
                perf_counter() - self.task_started_monotonic
                + TRANSPORT_TIMEOUT_SECONDS
                > TASK_TIMEOUT_SECONDS
            ):
                self.request_deadline_exhausted = True
                raise FullLiveSafeError(
                    "full_live_task_request_deadline_exhausted"
                )
            if self.budget_exhausted:
                raise FullLiveSafeError(
                    "full_live_cost_reservation_budget_exhausted"
                )
            if len(self.records) >= self.hard_cap:
                raise FullLiveSafeError(
                    "full_live_physical_dispatch_cap_exceeded"
                )
            if str(url).rstrip("/") != EXPECTED_CHAT_COMPLETIONS_URL:
                raise FullLiveSafeError("full_live_transport_endpoint_mismatch")
            scope = get_active_provider_dispatch_scope()
            if scope is None:
                raise FullLiveSafeError("full_live_dispatch_scope_missing")
            logical_call_id = str(scope.logical_call_id or "")
            if not logical_call_id.startswith(f"task:{self.task_id}:"):
                raise FullLiveSafeError("full_live_dispatch_task_mismatch")
            payload = kwargs.get("json")
            if not isinstance(payload, Mapping):
                raise FullLiveSafeError("full_live_request_body_invalid")
            request_size_bytes = len(canonical_json_bytes(payload))
            requested_output_tokens = payload.get("max_tokens")
            if (
                not isinstance(requested_output_tokens, int)
                or isinstance(requested_output_tokens, bool)
                or requested_output_tokens < 1
            ):
                raise FullLiveSafeError("full_live_request_max_tokens_invalid")
            reserved_input_tokens = request_size_bytes
            reserved_output_tokens = requested_output_tokens
            reserved_cost = (
                Decimal(reserved_input_tokens)
                * INPUT_PRICE_CNY_PER_MILLION
                + Decimal(reserved_output_tokens)
                * OUTPUT_PRICE_CNY_PER_MILLION
            ) / Decimal(1_000_000)
            projected_reserved_cost = (
                self.cumulative_reserved_cost_cny + reserved_cost
            )
            reservation = {
                "request_size_bytes": request_size_bytes,
                "reserved_input_tokens": reserved_input_tokens,
                "reserved_output_tokens": reserved_output_tokens,
                "reserved_cost_cny": format(reserved_cost, ".6f"),
                "cumulative_reserved_cost_cny": format(
                    projected_reserved_cost,
                    ".6f",
                ),
            }
            if projected_reserved_cost > APPROVED_COST_LIMIT_CNY:
                self.budget_exhausted = True
                self.denied_reservation = reservation
                raise FullLiveSafeError(
                    "full_live_cost_reservation_cap_exceeded"
                )
            self.cumulative_reserved_cost_cny = projected_reserved_cost
            sequence = len(self.records) + 1
            started_at_utc = datetime.now(UTC).isoformat().replace("+00:00", "Z")
            started = perf_counter()
            response_format = payload.get("response_format")
            response_format_type = (
                response_format.get("type")
                if isinstance(response_format, Mapping)
                else response_format
            )
            record: dict[str, Any] = {
                "sequence": sequence,
                "session_id": self.session_id,
                "task_id": self.task_id,
                "classification": str(scope.classification),
                "agent_key": str(scope.agent_key),
                "logical_call_id": logical_call_id,
                "logical_call_kind": str(scope.logical_call_kind),
                "generation_unit_id": (
                    str(scope.generation_unit_id)
                    if scope.generation_unit_id is not None
                    else None
                ),
                "artifact_correction": bool(scope.artifact_correction),
                "request_sha256": canonical_sha256(payload),
                **reservation,
                "started_at_utc": started_at_utc,
                "ended_at_utc": None,
                "latency_ms": None,
                "transport_attempt_number": 1,
                "model": str(payload.get("model") or ""),
                "max_tokens": (
                    int(payload["max_tokens"])
                    if isinstance(payload.get("max_tokens"), int)
                    and not isinstance(payload.get("max_tokens"), bool)
                    else None
                ),
                "temperature": (
                    float(payload["temperature"])
                    if isinstance(payload.get("temperature"), (int, float))
                    and not isinstance(payload.get("temperature"), bool)
                    else None
                ),
                "response_format": (
                    str(response_format_type)
                    if isinstance(response_format_type, str)
                    else None
                ),
                "thinking": (
                    "disabled"
                    if payload.get("thinking") == {"type": "disabled"}
                    else "provider_default"
                ),
                "status_code": None,
                "finish_reason": None,
                "usage": {},
                "raw_content_sha256": None,
                "raw_content_length": 0,
                "controlled_response_file": None,
                "transport_error_code": None,
                "transport_timeout_phase": None,
                "transport_timeout_class": None,
                "transport_elapsed_ms": None,
                "transport_timeout_config": _safe_timeout_config(client),
                "transport_request_started": False,
                "transport_headers_received": False,
                "transport_response_bytes_received": 0,
                "transport_safe_exception_hash": None,
            }
            # Reservation and safe metadata creation happen before transport.
            self.records.append(record)
            try:
                response = await asyncio.wait_for(
                    original_post(client, url, *args, **kwargs),
                    timeout=TRANSPORT_TIMEOUT_SECONDS,
                )
            except BaseException as exc:
                # Never retain the exception message, request, headers, or body.
                elapsed_ms = round(max(0.0, perf_counter() - started) * 1000, 3)
                record["ended_at_utc"] = (
                    datetime.now(UTC).isoformat().replace("+00:00", "Z")
                )
                record["latency_ms"] = elapsed_ms
                record["transport_error_code"] = _safe_transport_error_code(exc)
                record.update(
                    _transport_exception_observation(
                        client=client,
                        exc=exc,
                        elapsed_ms=elapsed_ms,
                    )
                )
                raise
            record.update(_response_observation(response))
            elapsed_ms = round(max(0.0, perf_counter() - started) * 1000, 3)
            record["ended_at_utc"] = (
                datetime.now(UTC).isoformat().replace("+00:00", "Z")
            )
            record["latency_ms"] = elapsed_ms
            record.update(
                _transport_success_observation(
                    client=client,
                    response=response,
                    elapsed_ms=elapsed_ms,
                )
            )
            if self.response_audit_directory is not None:
                record["controlled_response_file"] = write_controlled_response_file(
                    audit_directory=self.response_audit_directory,
                    session_id=self.session_id,
                    sequence=sequence,
                    text=response.text,
                    privacy_values=self.privacy_values,
                )
            return response

        httpx.AsyncClient.post = observed_post
        try:
            yield self
        finally:
            httpx.AsyncClient.post = original_post


def _usage_totals(calls: Sequence[Mapping[str, Any]]) -> dict[str, int]:
    return {
        key: sum(
            int(call.get("usage", {}).get(key) or 0)
            for call in calls
            if isinstance(call.get("usage"), Mapping)
        )
        for key in SAFE_USAGE_KEYS
    }


def _usage_observation_summary(
    calls: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    observed_count = 0
    invalid_sequences: list[int] = []
    reservation_covered_count = 0
    reservation_uncovered_sequences: list[int] = []
    for index, call in enumerate(calls, start=1):
        usage = call.get("usage")
        valid = isinstance(usage, Mapping)
        values: dict[str, int] = {}
        if valid:
            for key in ("prompt_tokens", "completion_tokens", "total_tokens"):
                raw = usage.get(key)
                if (
                    not isinstance(raw, int)
                    or isinstance(raw, bool)
                    or raw < 0
                ):
                    valid = False
                    break
                values[key] = raw
        if valid and values["total_tokens"] != (
            values["prompt_tokens"] + values["completion_tokens"]
        ):
            valid = False
        if valid:
            for key in ("cached_tokens", "reasoning_tokens"):
                raw = usage.get(key)
                if raw is not None and (
                    not isinstance(raw, int)
                    or isinstance(raw, bool)
                    or raw < 0
                ):
                    valid = False
                    break
        if valid and (
            int(usage.get("cached_tokens") or 0) > values["prompt_tokens"]
            or int(usage.get("reasoning_tokens") or 0)
            > values["completion_tokens"]
        ):
            valid = False
        raw_sequence = call.get("sequence")
        sequence = (
            int(raw_sequence)
            if isinstance(raw_sequence, int)
            and not isinstance(raw_sequence, bool)
            and raw_sequence > 0
            else index
        )
        if valid:
            observed_count += 1
        else:
            invalid_sequences.append(sequence)
        reservation_covered = valid and all(
            isinstance(call.get(key), int)
            and not isinstance(call.get(key), bool)
            and int(call.get(key)) >= 0
            for key in ("reserved_input_tokens", "reserved_output_tokens")
        )
        if reservation_covered:
            reservation_covered = (
                values["prompt_tokens"]
                <= int(call["reserved_input_tokens"])
                and values["completion_tokens"]
                <= int(call["reserved_output_tokens"])
            )
        if reservation_covered:
            reservation_covered_count += 1
        else:
            reservation_uncovered_sequences.append(sequence)
    return {
        "contract": "provider_usage_required_per_dispatch_v1",
        "expected_dispatch_count": len(calls),
        "observed_valid_usage_count": observed_count,
        "invalid_sequences": invalid_sequences[:37],
        "complete": observed_count == len(calls),
        "reservation_covered_usage_count": reservation_covered_count,
        "reservation_uncovered_sequences": (
            reservation_uncovered_sequences[:37]
        ),
        "reservation_coverage_complete": (
            reservation_covered_count == len(calls)
        ),
    }


def _actual_cost_cny(usage: Mapping[str, int]) -> Decimal:
    return (
        Decimal(int(usage.get("prompt_tokens") or 0))
        * INPUT_PRICE_CNY_PER_MILLION
        + Decimal(int(usage.get("completion_tokens") or 0))
        * OUTPUT_PRICE_CNY_PER_MILLION
    ) / Decimal(1_000_000)


def _budget_reservation_summary(
    calls: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    request_count = 0
    request_size_bytes = 0
    reserved_input_tokens = 0
    reserved_output_tokens = 0
    reserved_cost = Decimal("0")
    cumulative_reserved_cost = Decimal("0")
    metadata_valid = True
    reservation_keys = (
        "request_size_bytes",
        "reserved_input_tokens",
        "reserved_output_tokens",
        "reserved_cost_cny",
        "cumulative_reserved_cost_cny",
    )
    for call in calls:
        present = [key in call for key in reservation_keys]
        if not any(present):
            continue
        if not all(present):
            metadata_valid = False
            continue
        try:
            call_request_size = int(call["request_size_bytes"])
            call_input_tokens = int(call["reserved_input_tokens"])
            call_output_tokens = int(call["reserved_output_tokens"])
            call_reserved_cost = Decimal(str(call["reserved_cost_cny"]))
            call_cumulative_cost = Decimal(
                str(call["cumulative_reserved_cost_cny"])
            )
        except (TypeError, ValueError, ArithmeticError):
            metadata_valid = False
            continue
        if (
            call_request_size < 0
            or call_input_tokens != call_request_size
            or call_output_tokens < 1
            or call_reserved_cost < 0
            or call_cumulative_cost < 0
        ):
            metadata_valid = False
            continue
        expected_cost = (
            Decimal(call_input_tokens) * INPUT_PRICE_CNY_PER_MILLION
            + Decimal(call_output_tokens) * OUTPUT_PRICE_CNY_PER_MILLION
        ) / Decimal(1_000_000)
        expected_cumulative = reserved_cost + expected_cost
        if (
            call_reserved_cost != expected_cost
            or call_cumulative_cost != expected_cumulative
        ):
            metadata_valid = False
        request_count += 1
        request_size_bytes += call_request_size
        reserved_input_tokens += call_input_tokens
        reserved_output_tokens += call_output_tokens
        reserved_cost += call_reserved_cost
        cumulative_reserved_cost = call_cumulative_cost
    if request_count != len(calls):
        metadata_valid = False
    if request_count and cumulative_reserved_cost != reserved_cost:
        metadata_valid = False
    return {
        "policy": "canonical_json_request_bytes_as_input_tokens_v1",
        "accepted_request_count": request_count,
        "request_size_bytes": request_size_bytes,
        "reserved_input_tokens": reserved_input_tokens,
        "reserved_output_tokens": reserved_output_tokens,
        "reserved_cost_cny": format(reserved_cost, ".6f"),
        "cumulative_reserved_cost_cny": format(
            cumulative_reserved_cost,
            ".6f",
        ),
        "approved_cost_limit_cny": format(APPROVED_COST_LIMIT_CNY, ".2f"),
        "metadata_valid": metadata_valid,
    }


def _formal_generation_unit_ids(*unit_kinds: str) -> frozenset[str]:
    from app.services.evidence_generation_manifest import (
        build_formal_generation_unit_manifest,
    )

    wanted = frozenset(unit_kinds)
    return frozenset(
        unit.generation_unit_id
        for unit in build_formal_generation_unit_manifest()
        if unit.unit_kind in wanted
    )


def _call_agent_key(call: Mapping[str, Any]) -> str:
    return str(call.get("agent_key") or "").strip()


def _call_generation_unit_id(call: Mapping[str, Any]) -> str:
    return str(call.get("generation_unit_id") or "").strip()


def _planning_disabled_thinking_unit_ids() -> frozenset[str]:
    return _formal_generation_unit_ids("planning_structure", "planning_node")


def _course_generation_disabled_thinking_unit_ids() -> frozenset[str]:
    return _formal_generation_unit_ids("content_chapter")


def _quality_correction_disabled_thinking_unit_ids() -> frozenset[str]:
    return _formal_generation_unit_ids("assessment_item", "practice_guide")


def _is_planning_disabled_thinking_call(call: Mapping[str, Any]) -> bool:
    return (
        _call_agent_key(call) == "planning"
        and _call_generation_unit_id(call) in _planning_disabled_thinking_unit_ids()
    )


def _is_course_generation_disabled_thinking_call(call: Mapping[str, Any]) -> bool:
    return (
        _call_agent_key(call) == "course_generation"
        and _call_generation_unit_id(call)
        in _course_generation_disabled_thinking_unit_ids()
    )


def _is_quality_correction_disabled_thinking_call(
    call: Mapping[str, Any],
) -> bool:
    return (
        _call_agent_key(call) == "quality_correction"
        and call.get("artifact_correction") is True
        and _call_generation_unit_id(call)
        in _quality_correction_disabled_thinking_unit_ids()
    )


def _is_expected_disabled_thinking_call(call: Mapping[str, Any]) -> bool:
    return _is_planning_disabled_thinking_call(
        call
    ) or _is_course_generation_disabled_thinking_call(
        call
    ) or _is_quality_correction_disabled_thinking_call(call)


def _thinking_policy_summary(
    calls: Sequence[Mapping[str, Any]],
) -> dict[str, int]:
    planning_disabled = sum(
        1
        for call in calls
        if _is_planning_disabled_thinking_call(call)
        and call.get("thinking") == "disabled"
    )
    course_generation_disabled = sum(
        1
        for call in calls
        if _is_course_generation_disabled_thinking_call(call)
        and call.get("thinking") == "disabled"
    )
    quality_correction_disabled = sum(
        1
        for call in calls
        if _is_quality_correction_disabled_thinking_call(call)
        and call.get("thinking") == "disabled"
    )
    unexpected_disabled = sum(
        1
        for call in calls
        if call.get("thinking") == "disabled"
        and not _is_expected_disabled_thinking_call(call)
    )
    provider_default = sum(
        1 for call in calls if call.get("thinking") == "provider_default"
    )
    return {
        "planning_disabled_thinking_dispatches": planning_disabled,
        "course_generation_disabled_thinking_dispatches": (
            course_generation_disabled
        ),
        "quality_correction_disabled_thinking_dispatches": (
            quality_correction_disabled
        ),
        "unexpected_disabled_thinking_dispatches": unexpected_disabled,
        "provider_default_dispatches": provider_default,
        "expected_course_generation_disabled_thinking_dispatches_minimum": len(
            _course_generation_disabled_thinking_unit_ids()
        ),
    }


def _normalized_artifact_counts(value: Mapping[str, Any]) -> dict[str, int]:
    return {
        key: (
            int(value.get(key) or 0)
            if isinstance(value.get(key, 0), int)
            and not isinstance(value.get(key, 0), bool)
            and int(value.get(key) or 0) >= 0
            else 0
        )
        for key in ARTIFACT_COUNT_KEYS
    }


def _validation_observability_summary(
    stage_ledger: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    summary: dict[str, Any] = {}
    for item in stage_ledger:
        metadata = item.get("validation_observability")
        if not isinstance(metadata, Mapping) or not metadata:
            continue
        agent_key = str(item.get("agent_key") or "").strip()
        if not agent_key:
            continue
        summary[agent_key] = dict(metadata)
    return summary


def _physical_repair_calls(calls: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    return [
        call
        for call in calls
        if str(call.get("logical_call_kind") or "") == "repair"
    ]


def _dispatch_contract_summary(
    calls: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    from app.services.generation_budget import (
        GenerationBudget,
        ProviderDispatchScope,
    )

    primary_count = 0
    repair_count = 0
    unknown_kind_sequences: list[int] = []
    invalid_identity_sequences: list[int] = []
    logical_id_counts: dict[str, int] = {}
    primary_logical_ids: set[str] = set()
    seen_primary_scopes: dict[str, tuple[str, str, str | None, bool]] = {}
    repair_parent_counts: dict[str, int] = {}
    repair_logical_ids: list[str] = []
    repair_before_primary_ids: list[str] = []
    repair_scope_mismatch_ids: list[str] = []
    for index, call in enumerate(calls, start=1):
        raw_sequence = call.get("sequence")
        sequence = (
            int(raw_sequence)
            if isinstance(raw_sequence, int)
            and not isinstance(raw_sequence, bool)
            and raw_sequence > 0
            else index
        )
        kind = str(call.get("logical_call_kind") or "")
        if kind == "primary":
            primary_count += 1
        elif kind == "repair":
            repair_count += 1
        else:
            unknown_kind_sequences.append(sequence)
        logical_call_id = str(call.get("logical_call_id") or "").strip()
        generation_unit_id = (
            str(call["generation_unit_id"])
            if call.get("generation_unit_id") is not None
            else None
        )
        scope_identity = (
            str(call.get("classification") or ""),
            str(call.get("agent_key") or ""),
            generation_unit_id,
            call.get("artifact_correction") is True,
        )
        scope_valid = False
        if not logical_call_id:
            invalid_identity_sequences.append(sequence)
        else:
            try:
                GenerationBudget._validate_dispatch_scope(
                    ProviderDispatchScope(
                        classification=str(
                            call.get("classification") or ""
                        ),
                        agent_key=str(call.get("agent_key") or ""),
                        logical_call_id=logical_call_id,
                        generation_unit_id=generation_unit_id,
                        logical_call_kind=kind,
                        artifact_correction=(
                            call.get("artifact_correction") is True
                        ),
                    )
                )
                scope_valid = True
            except Exception:
                invalid_identity_sequences.append(sequence)
        if logical_call_id:
            logical_id_counts[logical_call_id] = (
                logical_id_counts.get(logical_call_id, 0) + 1
            )
        if kind == "primary" and logical_call_id:
            primary_logical_ids.add(logical_call_id)
            if scope_valid:
                seen_primary_scopes[logical_call_id] = scope_identity
        if kind == "repair" and logical_call_id:
            repair_logical_ids.append(logical_call_id)
            parent_id = (
                logical_call_id[:-len(":repair")]
                if logical_call_id.endswith(":repair")
                else ""
            )
            if not parent_id:
                invalid_identity_sequences.append(sequence)
            else:
                repair_parent_counts[parent_id] = (
                    repair_parent_counts.get(parent_id, 0) + 1
                )
                parent_scope = seen_primary_scopes.get(parent_id)
                if parent_scope is None:
                    repair_before_primary_ids.append(logical_call_id)
                elif parent_scope != scope_identity:
                    repair_scope_mismatch_ids.append(logical_call_id)
    duplicate_ids = sorted(
        logical_id
        for logical_id, count in logical_id_counts.items()
        if count > 1
    )
    repair_parents_over_limit = sorted(
        parent_id
        for parent_id, count in repair_parent_counts.items()
        if count > MAX_MODEL_REPAIRS_PER_INVOCATION
    )
    orphan_repair_ids = sorted(
        logical_id
        for logical_id in repair_logical_ids
        if logical_id[:-len(":repair")] not in primary_logical_ids
    )
    return {
        "primary_logical_requests": primary_count,
        "model_repair_requests": repair_count,
        "unknown_logical_call_kind_sequences": (
            unknown_kind_sequences[:MAX_PHYSICAL_DISPATCHES]
        ),
        "invalid_logical_call_identity_sequences": (
            invalid_identity_sequences[:MAX_PHYSICAL_DISPATCHES]
        ),
        "duplicate_logical_call_ids": (
            duplicate_ids[:MAX_PHYSICAL_DISPATCHES]
        ),
        "repair_invocation_roots_over_limit": (
            repair_parents_over_limit[:MAX_MODEL_REPAIRS + 1]
        ),
        "orphan_repair_logical_call_ids": (
            orphan_repair_ids[:MAX_MODEL_REPAIRS + 1]
        ),
        "repair_before_primary_logical_call_ids": (
            repair_before_primary_ids[:MAX_MODEL_REPAIRS + 1]
        ),
        "repair_scope_mismatch_logical_call_ids": (
            repair_scope_mismatch_ids[:MAX_MODEL_REPAIRS + 1]
        ),
        "complete": (
            primary_count + repair_count == len(calls)
            and not unknown_kind_sequences
            and not invalid_identity_sequences
            and not duplicate_ids
            and not repair_parents_over_limit
            and not orphan_repair_ids
            and not repair_before_primary_ids
            and not repair_scope_mismatch_ids
        ),
    }


def _course_repair_calls(calls: Sequence[Mapping[str, Any]]) -> list[Mapping[str, Any]]:
    return [
        call
        for call in _physical_repair_calls(calls)
        if str(call.get("agent_key") or "") == "course_generation"
    ]


def _course_repair_invoked_without_dispatch(
    *,
    stage_ledger: Sequence[Mapping[str, Any]],
    calls: Sequence[Mapping[str, Any]],
) -> bool:
    course_repair_calls = _course_repair_calls(calls)
    course_repair_units = {
        str(call.get("generation_unit_id") or "")
        for call in course_repair_calls
        if call.get("generation_unit_id")
    }
    for item in stage_ledger:
        if str(item.get("agent_key") or "") != "course_generation":
            continue
        metadata = item.get("validation_observability")
        if not isinstance(metadata, Mapping):
            continue
        if not _metadata_repair_invoked(metadata):
            continue
        generation_unit_id = str(metadata.get("generation_unit_id") or "")
        if generation_unit_id:
            if generation_unit_id not in course_repair_units:
                return True
        elif not course_repair_calls:
            return True
    return False


def _course_repair_dispatch_not_accounted(
    *,
    stage_ledger: Sequence[Mapping[str, Any]],
    calls: Sequence[Mapping[str, Any]],
) -> bool:
    if not _course_repair_calls(calls):
        return False
    return all(
        str(item.get("agent_key") or "") != "course_generation"
        or int(item.get("repair_count") or 0) == 0
        for item in stage_ledger
    )


def _course_repair_prehttp_failure_without_category(
    *,
    stage_ledger: Sequence[Mapping[str, Any]],
) -> bool:
    for item in stage_ledger:
        if str(item.get("agent_key") or "") != "course_generation":
            continue
        metadata = item.get("validation_observability")
        if not isinstance(metadata, Mapping):
            continue
        if _metadata_course_repair_prehttp_failure_unclassified(metadata):
            return True
    return False


def _metadata_repair_invoked(value: Any) -> bool:
    if isinstance(value, Mapping):
        if value.get("repair_invoked") is True:
            return True
        return any(_metadata_repair_invoked(item) for item in value.values())
    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        return any(_metadata_repair_invoked(item) for item in value)
    return False


def _metadata_course_repair_prehttp_failure_unclassified(value: Any) -> bool:
    if isinstance(value, Mapping):
        attempted = value.get("repair_dispatch_attempted") is True
        observed = value.get("repair_dispatch_observed") is True
        invoked = value.get("repair_invoked") is True
        if attempted and not observed and not invoked:
            category = str(value.get("pre_http_exception_category") or "").strip()
            if (
                not category
                or "repair_validation" not in value
                or "repair_error_delta" not in value
                or value.get("repair_validation") is not None
                or value.get("repair_error_delta") is not None
            ):
                return True
        return any(
            _metadata_course_repair_prehttp_failure_unclassified(item)
            for item in value.values()
        )
    if isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        return any(
            _metadata_course_repair_prehttp_failure_unclassified(item)
            for item in value
        )
    return False


def _fixture_field_name_forbidden(name: object) -> bool:
    lowered = str(name).lower()
    if lowered in _FIXTURE_FORBIDDEN_EXACT_FIELD_NAMES:
        return True
    return any(fragment in lowered for fragment in _FIXTURE_FORBIDDEN_FIELD_NAME_FRAGMENTS)


def _fixture_string_value_allowed(path: tuple[str, ...], value: str) -> bool:
    return value in _FIXTURE_ALLOWED_STRING_VALUES.get(path, frozenset())


def _fixture_string_value_forbidden(
    value: str,
    *,
    path: tuple[str, ...],
    privacy_values: Sequence[str],
) -> bool:
    if _fixture_string_value_allowed(path, value):
        return False
    if any(secret and secret in value for secret in privacy_values):
        return True
    if _API_KEY_VALUE_RE.search(value):
        return True
    return any(marker in value for marker in _FIXTURE_FORBIDDEN_VALUE_MARKERS)


def _fixture_privacy_issues(
    value: Any,
    *,
    privacy_values: Sequence[str],
    path: tuple[str, ...] = (),
) -> list[str]:
    issues: list[str] = []
    if isinstance(value, Mapping):
        for key, child in value.items():
            child_path = (*path, str(key).lower())
            if _fixture_field_name_forbidden(key):
                issues.append("forbidden_field")
            issues.extend(
                _fixture_privacy_issues(
                    child,
                    privacy_values=privacy_values,
                    path=child_path,
                )
            )
    elif isinstance(value, Sequence) and not isinstance(value, str | bytes | bytearray):
        for child in value:
            issues.extend(
                _fixture_privacy_issues(
                    child,
                    privacy_values=privacy_values,
                    path=(*path, "[]"),
                )
            )
    elif isinstance(value, str) and _fixture_string_value_forbidden(
        value,
        path=path,
        privacy_values=privacy_values,
    ):
        issues.append("forbidden_value")
    return issues[:16]


def build_acceptance_summary(
    *,
    session_id: str,
    candidate_commit: str,
    task: Mapping[str, Any],
    source: Mapping[str, Any],
    stage_ledger: Sequence[Mapping[str, Any]],
    calls: Sequence[Mapping[str, Any]],
    artifact_counts: Mapping[str, Any],
    sidecar: Mapping[str, Any],
    courseware: Mapping[str, Any],
    reservation_state: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    counts = _normalized_artifact_counts(artifact_counts)
    task_status = str(task.get("status") or "")
    course_id = task.get("course_id")
    completed = task_status == "completed" and isinstance(course_id, int)
    thinking_policy = _thinking_policy_summary(calls)
    issues: list[str] = []

    def issue(code: str) -> None:
        if code not in issues:
            issues.append(code)

    if task_status != "completed":
        issue("task_not_completed")
    if not isinstance(course_id, int):
        issue("course_missing")
    if bool(source.get("fallback_used")):
        issue("fallback_observed")
    if any(call.get("transport_error_code") for call in calls):
        issue("transport_failure_observed")
    if len(calls) > MAX_PHYSICAL_DISPATCHES:
        issue("physical_dispatch_cap_exceeded")
    if int(source.get("attempt_count") or 0) != len(calls):
        issue("attempt_transport_mismatch")
    if int(source.get("attempt_count") or 0) > MAX_LOGICAL_REQUESTS:
        issue("logical_request_cap_exceeded")
    if int(source.get("retry_count") or 0) != TRANSPORT_RETRY_LIMIT:
        issue("transport_retry_observed")
    if int(source.get("repair_count") or 0) > MAX_MODEL_REPAIRS:
        issue("repair_cap_exceeded")
    dispatch_contract = _dispatch_contract_summary(calls)
    if (
        int(dispatch_contract["primary_logical_requests"])
        > MAX_PRIMARY_LOGICAL_CALLS
    ):
        issue("primary_call_cap_exceeded")
    if (
        int(dispatch_contract["model_repair_requests"])
        > MAX_MODEL_REPAIRS
    ):
        issue("repair_cap_exceeded")
    if dispatch_contract["complete"] is not True:
        issue("dispatch_contract_invalid")
    physical_repair_count = len(_physical_repair_calls(calls))
    if int(source.get("repair_count") or 0) != physical_repair_count:
        issue("model_repair_count_mismatch")
    if _course_repair_invoked_without_dispatch(
        stage_ledger=stage_ledger,
        calls=calls,
    ):
        issue("course_repair_invoked_without_dispatch")
    if _course_repair_dispatch_not_accounted(
        stage_ledger=stage_ledger,
        calls=calls,
    ):
        issue("course_repair_dispatch_not_accounted")
    if _course_repair_prehttp_failure_without_category(stage_ledger=stage_ledger):
        issue("course_repair_prehttp_exception_unclassified")
    if not completed and any(counts.values()):
        issue("failed_task_left_artifacts")

    if completed:
        by_stage = {
            str(item.get("agent_key") or ""): item for item in stage_ledger
        }
        if any(
            stage not in by_stage
            or str(by_stage[stage].get("status") or "") != "success"
            for stage in REQUIRED_STAGE_KEYS
        ):
            issue("required_stage_incomplete")
        if any(
            by_stage.get(stage, {}).get("fallback_used") is True
            for stage in REQUIRED_STAGE_KEYS
        ):
            issue("stage_fallback_observed")
        if (
            source.get("content_source") != "real_llm"
            or source.get("execution_mode") != "live"
            or source.get("output_complete") is not True
            or source.get("provider") != EXPECTED_PROVIDER
            or source.get("model") != EXPECTED_MODEL
        ):
            issue("real_llm_source_invalid")
        if (
            source.get("seed_involved") is True
            or source.get("synthetic_trace") is True
        ):
            issue("non_live_source_observed")
        if counts != EXPECTED_ARTIFACT_COUNTS:
            issue("artifact_count_mismatch")
        if sidecar.get("status") != "available":
            issue("sidecar_not_available")
        if int(sidecar.get("artifact_binding_count") or 0) != 22:
            issue("sidecar_manifest_incomplete")
        if int(sidecar.get("receipt_count") or 0) < 22:
            issue("sidecar_receipt_incomplete")
        if int(sidecar.get("receipt_transport_retry_count") or 0) != TRANSPORT_RETRY_LIMIT:
            issue("sidecar_transport_retry_observed")
        receipt_dispatches = int(sidecar.get("receipt_physical_dispatch_count") or 0)
        if receipt_dispatches < 1 or receipt_dispatches > len(calls):
            issue("sidecar_receipt_dispatch_invalid")
        if (
            sidecar.get("used_subset_consumed") is not True
            or sidecar.get("consumed_subset_retrieved") is not True
        ):
            issue("evidence_subset_invalid")
        if any(call.get("model") != EXPECTED_MODEL for call in calls):
            issue("provider_model_mismatch")
        if any(int(call.get("max_tokens") or 0) > MAX_REQUESTED_TOKENS for call in calls):
            issue("requested_tokens_cap_exceeded")
        if any(
            call.get("agent_key") == "planning" and call.get("thinking") != "disabled"
            for call in calls
        ):
            issue("planning_thinking_not_disabled")
        if any(
            _is_course_generation_disabled_thinking_call(call)
            and call.get("thinking") != "disabled"
            for call in calls
        ):
            issue("course_generation_thinking_not_disabled")
        if (
            thinking_policy["course_generation_disabled_thinking_dispatches"]
            < thinking_policy[
                "expected_course_generation_disabled_thinking_dispatches_minimum"
            ]
        ):
            issue("course_generation_disabled_thinking_incomplete")
        if any(
            _call_agent_key(call) in PROVIDER_DEFAULT_THINKING_AGENT_KEYS
            and call.get("thinking") == "disabled"
            for call in calls
        ):
            issue("unexpected_disabled_thinking")
        if thinking_policy["unexpected_disabled_thinking_dispatches"] > 0:
            issue("unexpected_disabled_thinking")
        if any(
            not isinstance(call.get("controlled_response_file"), Mapping)
            for call in calls
        ):
            issue("controlled_response_file_missing")
        if (
            courseware.get("status") != "ready"
            or int(courseware.get("slide_count") or 0) != 14
        ):
            issue("courseware_projection_invalid")
        if int(courseware.get("deck_inline_citation_count") or 0) != 0:
            issue("legacy_citation_surface_nonempty")
        if (
            int(courseware.get("overlay_citation_count") or 0) < 1
            or courseware.get("all_citations_canonical_verified") is not True
        ):
            issue("canonical_verified_citation_missing")

    usage_observability = _usage_observation_summary(calls)
    if usage_observability["complete"] is not True:
        issue("usage_metadata_invalid")
    if usage_observability["reservation_coverage_complete"] is not True:
        issue("usage_reservation_coverage_invalid")
    usage = _usage_totals(calls)
    actual_cost = _actual_cost_cny(usage)
    if actual_cost > APPROVED_COST_LIMIT_CNY:
        issue("cost_cap_exceeded")
    budget_reservation = _budget_reservation_summary(calls)
    if isinstance(reservation_state, Mapping):
        budget_reservation["budget_exhausted"] = bool(
            reservation_state.get("budget_exhausted")
        )
        budget_reservation["request_deadline_exhausted"] = bool(
            reservation_state.get("request_deadline_exhausted")
        )
        denied = reservation_state.get("denied_reservation")
        budget_reservation["denied_reservation"] = (
            {
                key: denied.get(key)
                for key in (
                    "request_size_bytes",
                    "reserved_input_tokens",
                    "reserved_output_tokens",
                    "reserved_cost_cny",
                    "cumulative_reserved_cost_cny",
                )
            }
            if isinstance(denied, Mapping)
            else None
        )
    else:
        budget_reservation["budget_exhausted"] = False
        budget_reservation["request_deadline_exhausted"] = False
        budget_reservation["denied_reservation"] = None
    try:
        cumulative_reserved_cost = Decimal(
            str(budget_reservation["cumulative_reserved_cost_cny"])
        )
    except (TypeError, ValueError, ArithmeticError):
        cumulative_reserved_cost = APPROVED_COST_LIMIT_CNY + Decimal("1")
        budget_reservation["metadata_valid"] = False
    if not budget_reservation["metadata_valid"]:
        issue("cost_reservation_metadata_invalid")
    if actual_cost > cumulative_reserved_cost:
        issue("actual_cost_exceeds_reservation")
    if (
        budget_reservation["budget_exhausted"]
        or cumulative_reserved_cost > APPROVED_COST_LIMIT_CNY
    ):
        issue("cost_reservation_cap_exceeded")
    if budget_reservation["request_deadline_exhausted"]:
        issue("task_request_deadline_exhausted")
    validation_observability = _validation_observability_summary(stage_ledger)
    summary = {
        "report_version": "phase4-6.full-formal-live-acceptance.v2",
        "session_id": session_id,
        "candidate_commit": candidate_commit,
        "provider": EXPECTED_PROVIDER,
        "model": EXPECTED_MODEL,
        "profile": "questionnaire-authored Python/backend",
        "request_type": "full/formal",
        "result": "PASS" if completed and not issues else "FAIL",
        "issues": issues,
        "task_id": task.get("id"),
        "task_status": task_status,
        "task_current_stage": task.get("current_stage"),
        "course_id": course_id,
        "source_summary": dict(source),
        "stage_ledger": [dict(item) for item in stage_ledger],
        "validation_observability": validation_observability,
        "dispatch": {
            "maximum_logical_requests": MAX_LOGICAL_REQUESTS,
            "maximum_physical_dispatches": MAX_PHYSICAL_DISPATCHES,
            "actual_logical_requests": len(calls),
            "actual_physical_dispatches": len(calls),
            "transport_retries": int(source.get("retry_count") or 0),
            "model_repairs": int(source.get("repair_count") or 0),
            **dispatch_contract,
            "calls": [dict(item) for item in calls],
        },
        "thinking_policy": thinking_policy,
        "budget_contract": {
            "formal_evidence_generation_units": 22,
            "formal_primary_logical_call_cap": MAX_PRIMARY_LOGICAL_CALLS,
            "formal_model_repair_cap": MAX_MODEL_REPAIRS,
            "formal_transport_retry_allocation": FORMAL_TRANSPORT_RETRY_ALLOCATION,
            "formal_task_provider_dispatch_hard_cap": (
                FORMAL_TASK_PROVIDER_DISPATCH_HARD_CAP
            ),
            "acceptance_logical_call_cap": MAX_LOGICAL_REQUESTS,
            "acceptance_physical_dispatch_cap": MAX_PHYSICAL_DISPATCHES,
            "acceptance_transport_retry_limit": TRANSPORT_RETRY_LIMIT,
            "acceptance_llm_max_attempts": 1,
        },
        "usage": usage,
        "usage_observability": usage_observability,
        "budget_reservation": budget_reservation,
        "actual_cost_cny": format(actual_cost, ".6f"),
        "approved_cost_limit_cny": format(APPROVED_COST_LIMIT_CNY, ".2f"),
        "artifact_counts": counts,
        "sidecar": dict(sidecar),
        "courseware": dict(courseware),
            "evidence_retention": {
                "controlled_response_file_count": sum(
                1
                for call in calls
                if isinstance(call.get("controlled_response_file"), Mapping)
                ),
            "response_file_mode": CONTROLLED_RESPONSE_RETENTION_MODE,
            "request_retention_mode": "redacted_hash_only",
        },
        "browser_acceptance": "PENDING" if completed and not issues else "NOT_REACHED",
        "gate_state": {
            "REAL_LLM": "NOT_VERIFIED",
            "overall_exit_gate": "FAIL",
            "phase7": "BLOCKED",
        },
    }
    summary["report_facts"] = build_report_fixture_facts(summary)
    return summary


def build_report_fixture_facts(summary: Mapping[str, Any]) -> dict[str, Any]:
    """Project report-safe facts directly from the canonical fixture summary."""

    stage_ledger = [
        dict(item)
        for item in summary.get("stage_ledger") or ()
        if isinstance(item, Mapping)
    ]
    first_failed_stage = next(
        (
            str(item.get("agent_key") or "")
            for item in stage_ledger
            if str(item.get("status") or "") not in {"success", ""}
        ),
        "",
    )
    fallback_stages = [
        str(item.get("agent_key") or "")
        for item in stage_ledger
        if item.get("fallback_used") is True
    ]
    source_summary = dict(summary.get("source_summary") or {})

    return {
        "contract_version": "phase4-6.full-formal.report-fixture-facts.v1",
        "session_id": summary.get("session_id"),
        "candidate_commit": summary.get("candidate_commit"),
        "result": summary.get("result"),
        "issues": list(summary.get("issues") or ()),
        "task_status": summary.get("task_status"),
        "task_current_stage": summary.get("task_current_stage"),
        "source_summary": source_summary,
        "stage_ledger": stage_ledger,
        "first_failed_stage": first_failed_stage,
        "fallback_stages": fallback_stages,
        "repair_count": int(source_summary.get("repair_count") or 0),
        "validation_observability": dict(
            summary.get("validation_observability") or {}
        ),
        "artifact_counts": dict(summary.get("artifact_counts") or {}),
        "gate_state": dict(summary.get("gate_state") or {}),
    }


def assert_report_fixture_consistency(summary: Mapping[str, Any]) -> None:
    report_facts = summary.get("report_facts")
    if not isinstance(report_facts, Mapping):
        raise FullLiveSafeError("full_live_report_fixture_inconsistent")
    if dict(report_facts) != build_report_fixture_facts(summary):
        raise FullLiveSafeError("full_live_report_fixture_inconsistent")


def write_safe_fixture(
    *,
    audit_directory: Path,
    session_id: str,
    payload: Mapping[str, Any],
    privacy_values: Sequence[str] = (),
) -> Path:
    if SESSION_ID_RE.fullmatch(session_id or "") is None:
        raise FullLiveSafeError("full_live_session_id_invalid")
    try:
        audit_directory = audit_directory.resolve(strict=True)
    except OSError as exc:
        raise FullLiveSafeError("full_live_audit_directory_invalid") from exc
    if not audit_directory.is_dir() or _is_reparse_point(audit_directory):
        raise FullLiveSafeError("full_live_audit_directory_invalid")
    if payload.get("report_version") == "phase4-6.full-formal-live-acceptance.v2":
        assert_report_fixture_consistency(payload)
    serialized = canonical_json_bytes(payload)
    if len(serialized) > FIXTURE_SIZE_LIMIT_BYTES:
        raise FullLiveSafeError("full_live_fixture_too_large")
    if _fixture_privacy_issues(payload, privacy_values=privacy_values):
        raise FullLiveSafeError("full_live_fixture_privacy_scan_failed")
    target = audit_directory / f"{session_id}.json"
    temporary = audit_directory / f".{session_id}.tmp"
    if target.exists() or target.is_symlink() or temporary.exists() or temporary.is_symlink():
        raise FullLiveSafeError("full_live_fixture_already_exists")
    try:
        with temporary.open("xb") as handle:
            handle.write(serialized)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    except OSError as exc:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise FullLiveSafeError("full_live_fixture_write_failed") from exc
    return target


def write_controlled_response_file(
    *,
    audit_directory: Path,
    session_id: str,
    sequence: int,
    text: str,
    privacy_values: Sequence[str] = (),
) -> dict[str, Any]:
    if SESSION_ID_RE.fullmatch(session_id or "") is None:
        raise FullLiveSafeError("full_live_session_id_invalid")
    if sequence < 1:
        raise FullLiveSafeError("full_live_response_sequence_invalid")
    try:
        audit_directory = audit_directory.resolve(strict=True)
    except OSError as exc:
        raise FullLiveSafeError("full_live_audit_directory_invalid") from exc
    if not audit_directory.is_dir() or _is_reparse_point(audit_directory):
        raise FullLiveSafeError("full_live_audit_directory_invalid")
    provider_body = text.encode("utf-8")
    if len(provider_body) > CONTROLLED_RESPONSE_SIZE_LIMIT_BYTES:
        raise FullLiveSafeError("full_live_response_fixture_too_large")
    payload = _controlled_response_observation_payload(
        session_id=session_id,
        sequence=sequence,
        text=text,
    )
    if _fixture_privacy_issues(payload, privacy_values=privacy_values):
        raise FullLiveSafeError("full_live_response_privacy_scan_failed")
    serialized = canonical_json_bytes(payload)
    target = audit_directory / f"{session_id}-response-{sequence:03d}.json"
    temporary = audit_directory / f".{session_id}-response-{sequence:03d}.tmp"
    if target.exists() or target.is_symlink() or temporary.exists() or temporary.is_symlink():
        raise FullLiveSafeError("full_live_response_fixture_already_exists")
    try:
        with temporary.open("xb") as handle:
            handle.write(serialized)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    except OSError as exc:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise FullLiveSafeError("full_live_response_fixture_write_failed") from exc
    return {
        "name": target.name,
        "size_bytes": target.stat().st_size,
        "sha256": sha256_file(target),
        "retention_mode": CONTROLLED_RESPONSE_RETENTION_MODE,
        "provider_body_sha256": sha256_text(text),
        "provider_body_size_bytes": len(provider_body),
    }


def _controlled_response_observation_payload(
    *,
    session_id: str,
    sequence: int,
    text: str,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "contract_version": "phase4-6.full-live.provider-response-observation.v1",
        "session_id": session_id,
        "sequence": int(sequence),
        "retention_mode": CONTROLLED_RESPONSE_RETENTION_MODE,
        "provider_body_retained": False,
        "provider_body_sha256": sha256_text(text),
        "provider_body_size_bytes": len(text.encode("utf-8")),
        "json_parse_status": "failed",
        "top_level_type": None,
        "choices_count": 0,
        "finish_reason": None,
        "usage": {},
        "assistant_text": _safe_text_observation(None),
        "assistant_reasoning_text": _safe_text_observation(None),
    }
    try:
        body = json.loads(text)
    except (TypeError, ValueError):
        return payload
    payload["json_parse_status"] = "passed"
    payload["top_level_type"] = type(body).__name__
    if not isinstance(body, Mapping):
        return payload
    choices = body.get("choices")
    payload["choices_count"] = len(choices) if isinstance(choices, list) else 0
    choice = (
        choices[0]
        if isinstance(choices, list)
        and choices
        and isinstance(choices[0], Mapping)
        else {}
    )
    finish_reason = choice.get("finish_reason") if isinstance(choice, Mapping) else None
    payload["finish_reason"] = (
        str(finish_reason) if isinstance(finish_reason, str) else None
    )
    payload["usage"] = _safe_usage(body.get("usage"))
    message = choice.get("message") if isinstance(choice, Mapping) else {}
    assistant_text = message.get("content") if isinstance(message, Mapping) else None
    reasoning_text = (
        message.get("reasoning_content") if isinstance(message, Mapping) else None
    )
    payload["assistant_text"] = _safe_text_observation(assistant_text)
    payload["assistant_reasoning_text"] = _safe_text_observation(reasoning_text)
    return payload


def _safe_text_observation(value: Any) -> dict[str, Any]:
    if not isinstance(value, str):
        return {"present": False, "size_bytes": 0, "sha256": None}
    return {
        "present": True,
        "size_bytes": len(value.encode("utf-8")),
        "sha256": sha256_text(value),
    }


def _is_reparse_point(path: Path) -> bool:
    try:
        metadata = path.lstat()
    except OSError as exc:
        raise FullLiveSafeError("full_live_path_validation_failed") from exc
    return path.is_symlink() or bool(
        getattr(metadata, "st_file_attributes", 0)
        & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    )


def _assert_no_reparse_ancestors(path: Path) -> None:
    current = path
    while True:
        if _is_reparse_point(current):
            raise FullLiveSafeError("full_live_reparse_forbidden")
        if current.parent == current:
            break
        current = current.parent


def _validate_runtime_paths(
    *,
    worktree: Path,
    database: Path,
    temporary_audit: Path,
    session_id: str,
) -> tuple[Path, Path, Path]:
    if SESSION_ID_RE.fullmatch(session_id or "") is None:
        raise FullLiveSafeError("full_live_session_id_invalid")
    try:
        resolved_worktree = worktree.resolve(strict=True)
        resolved_database = database.resolve(strict=True)
        resolved_audit = temporary_audit.resolve(strict=True)
        expected_tmp = (Path.home() / ".codex" / "tmp").resolve(strict=True)
    except OSError as exc:
        raise FullLiveSafeError("full_live_path_invalid") from exc
    if (
        not resolved_worktree.is_dir()
        or not resolved_database.is_file()
        or not resolved_audit.is_dir()
    ):
        raise FullLiveSafeError("full_live_path_type_invalid")
    session_root = resolved_database.parent.parent
    if (
        session_root.name != session_id
        or session_root.parent != expected_tmp
        or resolved_database.parent.name != "database"
        or resolved_database.name != "runtime.sqlite3"
        or resolved_audit != session_root / "audit"
    ):
        raise FullLiveSafeError("full_live_session_layout_invalid")
    for path in (
        resolved_worktree,
        expected_tmp,
        session_root,
        resolved_database.parent,
        resolved_database,
        resolved_audit,
    ):
        _assert_no_reparse_ancestors(path)
    for root in (session_root, resolved_audit, resolved_database.parent):
        for descendant in root.rglob("*"):
            if _is_reparse_point(descendant):
                raise FullLiveSafeError("full_live_reparse_forbidden")
    return resolved_worktree, resolved_database, resolved_audit


def _git_output(worktree: Path, *arguments: str) -> str:
    try:
        return subprocess.run(
            ["git", "-C", str(worktree), *arguments],
            check=True,
            capture_output=True,
            text=True,
            encoding="utf-8",
        ).stdout.strip()
    except (OSError, subprocess.SubprocessError) as exc:
        raise FullLiveSafeError("full_live_git_preflight_failed") from exc


def _validate_candidate(
    *,
    worktree: Path,
    expected_head: str,
    expected_runner_sha256: str,
) -> None:
    if HEAD_RE.fullmatch(expected_head or "") is None:
        raise FullLiveSafeError("full_live_expected_head_invalid")
    if SHA256_RE.fullmatch(expected_runner_sha256 or "") is None:
        raise FullLiveSafeError("full_live_expected_runner_sha_invalid")
    if _git_output(worktree, "rev-parse", "HEAD") != expected_head:
        raise FullLiveSafeError("full_live_head_mismatch")
    if _git_output(worktree, "branch", "--show-current") != EXPECTED_BRANCH:
        raise FullLiveSafeError("full_live_branch_mismatch")
    if _git_output(worktree, "status", "--porcelain"):
        raise FullLiveSafeError("full_live_worktree_dirty")
    actual_sha = sha256_file(Path(__file__).resolve(strict=True))
    if actual_sha != expected_runner_sha256:
        raise FullLiveSafeError("full_live_runner_hash_mismatch")


def _prepare_backend_path(worktree: Path) -> Path:
    if any(name == "app" or name.startswith("app.") for name in sys.modules):
        raise FullLiveSafeError("full_live_application_module_preloaded")
    backend = (worktree / "backend").resolve(strict=True)
    sys.path[:] = [str(backend), *[item for item in sys.path if item != str(backend)]]
    return backend


def _validate_generation_budget_constants() -> None:
    from app.services import generation_budget

    if (
        generation_budget.FROZEN_PROVIDER_DISPATCH_CAP
        != FORMAL_TASK_PROVIDER_DISPATCH_HARD_CAP
        or generation_budget.FROZEN_PRIMARY_LOGICAL_CALL_CAP
        != MAX_PRIMARY_LOGICAL_CALLS
        or generation_budget.FROZEN_MODEL_REPAIR_LOGICAL_CALL_CAP
        != MAX_MODEL_REPAIRS
        or generation_budget.FROZEN_PROVIDER_RETRY_CAP
        != FORMAL_TRANSPORT_RETRY_ALLOCATION
    ):
        raise FullLiveSafeError("full_live_generation_budget_contract_drift")


def _configure_setup(*, database: Path, knowledge_base: Path) -> None:
    planning_helpers._configure_common_environment(
        database_path=database,
        knowledge_base_path=knowledge_base,
    )
    os.environ.update(
        {
            "LLM_PROVIDER": "none",
            "OPENAI_COMPATIBLE_BASE_URL": "",
            "OPENAI_COMPATIBLE_MODEL": "",
            "OPENAI_COMPATIBLE_API_KEY": "",
            "PLANNING_DIAGNOSTIC_OBSERVABILITY_ALLOWED": "false",
            "ENABLE_RAG_DEMO_SEED": "false",
        }
    )


def _configure_live(
    *,
    database: Path,
    knowledge_base: Path,
    provider_values: Mapping[str, str],
) -> None:
    planning_helpers._configure_common_environment(
        database_path=database,
        knowledge_base_path=knowledge_base,
    )
    for key in planning_helpers.PROVIDER_ENV_KEYS:
        os.environ[key] = str(provider_values[key])
    os.environ.update(
        {
            "LLM_MAX_ATTEMPTS": "1",
            "LLM_TASK_MAX_PROVIDER_REQUESTS": str(MAX_PHYSICAL_DISPATCHES),
            "LLM_TASK_MAX_SECONDS": str(TASK_TIMEOUT_SECONDS),
            "LLM_TASK_MAX_MODEL_REPAIRS": str(MAX_MODEL_REPAIRS),
            "LLM_STRUCTURED_MAX_MODEL_REPAIRS": str(
                MAX_MODEL_REPAIRS_PER_INVOCATION
            ),
            "LLM_STRUCTURED_MAX_LOCAL_REPAIRS": str(
                MAX_LOCAL_REPAIRS_PER_INVOCATION
            ),
            "LLM_TIMEOUT": str(TRANSPORT_TIMEOUT_SECONDS),
            "LLM_MAX_TOKENS": str(MAX_REQUESTED_TOKENS),
            "PLANNING_DIAGNOSTIC_OBSERVABILITY_ALLOWED": "false",
            "ENABLE_RAG_DEMO_SEED": "false",
        }
    )


def _create_acceptance_task(*, session_id: str) -> tuple[int, int, tuple[str, ...]]:
    from app.core.security import hash_password
    from app.db.session import SessionLocal
    from app.models.generation import LearningGoal
    from app.models.profile import LearnerProfile, QuestionnaireAnswer
    from app.models.user import UserAccount
    from app.services import generation_service

    session_hash = hashlib.sha256(session_id.encode("utf-8")).hexdigest()[:12]
    user_canary = f"FULL_LIVE_USER_PRIVACY_CANARY_{session_hash}"
    goal_canary = f"FULL_LIVE_GOAL_PRIVACY_CANARY_{session_hash}"
    password_canary = f"FullLive-{session_hash}-Only!"
    with SessionLocal() as db:
        user = UserAccount(
            username=f"full-live-{session_hash}",
            password_hash=hash_password(password_canary),
            nickname="full live acceptance",
        )
        db.add(user)
        db.flush()
        answers = {
            "education_level": "bachelor",
            "major": "computer science",
            "grade": "professional",
            "skill_tags": ["Python", "FastAPI", "backend"],
            "project_experience": user_canary,
            "learning_goal": "build a deployable RAG service",
            "target_level": "production backend delivery",
            "learning_preference": ["hands_on", "project"],
            "weekly_time": "5-10 hours",
        }
        db.add(
            QuestionnaireAnswer(
                user_id=user.id,
                questionnaire_version="v1.0",
                answers=answers,
            )
        )
        db.add(
            LearnerProfile(
                user_id=user.id,
                education_level="bachelor",
                major="computer science",
                grade="professional",
                skill_tags=["Python", "FastAPI", "backend"],
                project_experience=user_canary,
                learning_goal="build a deployable RAG service",
                target_level="production backend delivery",
                learning_preference={"modes": ["hands_on", "project"]},
                weekly_time="5-10 hours",
                profile_source="questionnaire",
            )
        )
        goal = LearningGoal(
            user_id=user.id,
            raw_input=(
                "Build a deployable RAG service with Python and FastAPI. "
                + goal_canary
            ),
            domain="artificial intelligence",
            topic="RAG application development",
            target_depth="project delivery",
            intent_type="course_generation",
            clarification_needed=False,
            confidence=Decimal("0.9900"),
            confirmed=True,
        )
        db.add(goal)
        db.commit()
        db.refresh(goal)
        created = generation_service.create_generation_task(
            db,
            user_id=user.id,
            learning_goal_id=goal.id,
            generation_options={
                "need_courseware": True,
                "need_practice_guide": True,
                "need_test_items": True,
                "need_learning_path": True,
                "need_review_report": True,
                "generation_mode": "full",
                "course_variant": "formal",
            },
        )
        return (
            int(created["task_id"]),
            int(user.id),
            (user_canary, goal_canary, password_canary),
        )


def _artifact_counts(db: Any, *, task_id: int, course_id: int | None) -> dict[str, int]:
    from sqlalchemy import func, select
    from app.models.course import (
        Course,
        CourseSlide,
        CourseTestItem,
        LearningPath,
        PracticeGuide,
        UserCourse,
    )
    from app.models.generation import AgentLog, ReviewReport

    counts = {key: 0 for key in ARTIFACT_COUNT_KEYS}
    counts["courses"] = int(
        db.scalar(
            select(func.count())
            .select_from(Course)
            .where(Course.generation_task_id == task_id)
        )
        or 0
    )
    counts["evidence_sidecars"] = int(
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
    if course_id is None:
        return counts
    model_map = {
        "course_slides": CourseSlide,
        "practice_guides": PracticeGuide,
        "test_items": CourseTestItem,
        "learning_paths": LearningPath,
        "review_reports": ReviewReport,
        "user_courses": UserCourse,
    }
    for key, model in model_map.items():
        counts[key] = int(
            db.scalar(
                select(func.count())
                .select_from(model)
                .where(model.course_id == course_id)
            )
            or 0
        )
    return counts


def _audit_database(
    *,
    task_id: int,
    user_id: int,
    session_id: str,
    candidate_commit: str,
    calls: Sequence[Mapping[str, Any]],
    reservation_state: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    from sqlalchemy import select
    from app.db.session import SessionLocal
    from app.models.course import Course
    from app.models.generation import AgentLog, GenerationTask
    from app.models.user import UserAccount
    from app.services.course_service import get_course_slides
    from app.services.courseware_evidence_adapter import (
        read_task_owned_evidence_sidecar,
    )
    from app.services.evidence_sidecar_service import validate_evidence_sidecar
    from app.services.generation_source_service import generation_source_for_task
    from app.services.personalized_rag_storage_service import (
        load_personalized_rag_package,
    )

    with SessionLocal() as db:
        task = db.get(GenerationTask, task_id)
        if task is None:
            raise FullLiveSafeError("full_live_task_missing")
        source = generation_source_for_task(db, task)
        course_id = int(task.result_course_id) if task.result_course_id else None
        counts = _artifact_counts(db, task_id=task_id, course_id=course_id)
        logs = db.scalars(
            select(AgentLog)
            .where(AgentLog.task_id == task_id)
            .order_by(AgentLog.id)
        ).all()
        stage_ledger: list[dict[str, Any]] = []
        for log in logs:
            output = log.output_data if isinstance(log.output_data, Mapping) else {}
            meta = output.get("_agent_meta") if isinstance(output, Mapping) else {}
            meta = meta if isinstance(meta, Mapping) else {}
            stage_item = {
                "agent_key": str(log.agent_key),
                "status": str(log.status),
                "source": str(meta.get("source") or ""),
                "attempt_count": int(meta.get("attempt_count") or 0),
                "retry_count": int(meta.get("retry_count") or 0),
                "repair_count": int(meta.get("repair_count") or 0),
                "fallback_used": bool(meta.get("fallback_used")),
                "output_complete": bool(meta.get("output_complete")),
                "error_code": (
                    str(log.error_message) if log.error_message else None
                ),
            }
            validation_observability = meta.get("validation_observability")
            if isinstance(validation_observability, Mapping):
                stage_item["validation_observability"] = dict(
                    validation_observability
                )
            stage_ledger.append(stage_item)

        sidecar_summary: dict[str, Any] = {"status": "not_reached"}
        courseware_summary: dict[str, Any] = {"status": "not_reached"}
        if course_id is not None:
            course = db.get(Course, course_id)
            if course is None:
                raise FullLiveSafeError("full_live_course_missing")
            package = load_personalized_rag_package(db, course=course)
            if package is None:
                raise FullLiveSafeError("full_live_phase4_package_missing")
            sidecar_read = read_task_owned_evidence_sidecar(
                db,
                course=course,
                phase4_package=package,
            )
            if sidecar_read.status == "available" and sidecar_read.sidecar is not None:
                sidecar = sidecar_read.sidecar
                validate_evidence_sidecar(sidecar)
                used = {ref.chunk_id for ref in sidecar.used_chunk_refs}
                consumed = {
                    chunk_id
                    for binding in sidecar.artifact_bindings
                    for chunk_id in binding.consumed_chunk_refs
                }
                retrieved = {
                    identity[len("chunk:") :].rsplit("@", 1)[0]
                    for identity in sidecar.retrieval_identity_set
                    if identity.startswith("chunk:") and "@" in identity
                }
                sidecar_summary = {
                    "status": "available",
                    "contract_version": sidecar.contract_version,
                    "artifact_binding_count": len(sidecar.artifact_bindings),
                    "receipt_count": len(sidecar.receipt_summaries),
                    "receipt_physical_dispatch_count": sum(
                        item.physical_dispatch_count
                        for item in sidecar.receipt_summaries
                    ),
                    "receipt_transport_retry_count": sum(
                        item.transport_retry_count
                        for item in sidecar.receipt_summaries
                    ),
                    "used_count": len(used),
                    "consumed_count": len(consumed),
                    "retrieved_count": len(retrieved),
                    "used_subset_consumed": used.issubset(consumed),
                    "consumed_subset_retrieved": consumed.issubset(retrieved),
                    "sidecar_sha256": sidecar.sidecar_sha256,
                }
            else:
                sidecar_summary = {"status": str(sidecar_read.status)}
            current_user = db.get(UserAccount, user_id)
            slides = get_course_slides(
                db,
                course_id=course_id,
                current_user=current_user,
            )
            deck = slides.get("courseware")
            overlay = slides.get("courseware_evidence")
            deck_slides = (
                deck.get("slides") if isinstance(deck, Mapping) else []
            )
            overlay_slides = (
                overlay.get("slides") if isinstance(overlay, Mapping) else []
            )
            citations = [
                citation
                for slide in overlay_slides or []
                if isinstance(slide, Mapping)
                for citation in slide.get("citations") or []
                if isinstance(citation, Mapping)
            ]
            courseware_summary = {
                "status": str(slides.get("courseware_status") or ""),
                "error": slides.get("courseware_error"),
                "contract_version": (
                    deck.get("contract_version")
                    if isinstance(deck, Mapping)
                    else None
                ),
                "slide_count": len(deck_slides or []),
                "deck_inline_citation_count": sum(
                    len(slide.get("citations") or [])
                    for slide in deck_slides or []
                    if isinstance(slide, Mapping)
                ),
                "overlay_status": (
                    overlay.get("status")
                    if isinstance(overlay, Mapping)
                    else None
                ),
                "overlay_citation_count": len(citations),
                "all_citations_canonical_verified": bool(citations)
                and all(
                    citation.get("verification_status") == "verified"
                    for citation in citations
                ),
            }

        return build_acceptance_summary(
            session_id=session_id,
            candidate_commit=candidate_commit,
            task={
                "id": task.id,
                "status": task.status,
                "current_stage": task.current_stage,
                "course_id": course_id,
            },
            source=source,
            stage_ledger=stage_ledger,
            calls=calls,
            artifact_counts=counts,
            sidecar=sidecar_summary,
            courseware=courseware_summary,
            reservation_state=reservation_state,
        )


def _required_path(value: str | None, *, code: str) -> Path:
    if not value:
        raise FullLiveSafeError(code)
    return Path(value)


def execute_live_acceptance(args: argparse.Namespace) -> dict[str, Any]:
    if getattr(args, "placeholder_test_mode", False):
        raise FullLiveSafeError("full_live_placeholder_execution_forbidden")
    if (
        getattr(args, "allow_live_provider", False) is not True
        or str(getattr(args, "authorization_scope", "") or "")
        != AUTHORIZED_SCOPE
    ):
        raise FullLiveSafeError("full_live_execute_authorization_missing")
    worktree = _required_path(args.worktree, code="full_live_worktree_required")
    database = _required_path(args.database, code="full_live_database_required")
    temporary_audit = _required_path(
        args.temporary_audit,
        code="full_live_temporary_audit_required",
    )
    provider_env = _required_path(
        args.provider_env,
        code="full_live_provider_env_required",
    )
    session_id = str(args.session_id or "")
    if session_id != EXPECTED_SESSION_ID:
        raise FullLiveSafeError("full_live_session_id_mismatch")
    resolved_worktree, resolved_database, resolved_audit = _validate_runtime_paths(
        worktree=worktree,
        database=database,
        temporary_audit=temporary_audit,
        session_id=session_id,
    )
    _validate_candidate(
        worktree=resolved_worktree,
        expected_head=str(args.expected_head or ""),
        expected_runner_sha256=str(args.expected_runner_sha256 or "").lower(),
    )
    try:
        resolved_provider_env = provider_env.resolve(strict=True)
        expected_provider_env = EXPECTED_PROVIDER_ENV.resolve(strict=True)
    except OSError as exc:
        raise FullLiveSafeError("full_live_provider_env_unavailable") from exc
    if resolved_provider_env != expected_provider_env:
        raise FullLiveSafeError("full_live_provider_env_mismatch")
    provider_values = planning_helpers.parse_provider_env(resolved_provider_env)
    planning_helpers.validate_provider_config(provider_values)
    backend = _prepare_backend_path(resolved_worktree)
    planning_helpers._database_is_migrated_and_empty(
        resolved_database,
        backend_dir=backend,
    )
    knowledge_base = backend / "app" / "data" / "knowledge_base"
    _configure_setup(database=resolved_database, knowledge_base=knowledge_base)

    import app.agents.mock_orchestrator as orchestrator
    import app.core.config as config_module
    import app.db.session as session_module

    _validate_generation_budget_constants()
    config_module.get_settings.cache_clear()
    setup = config_module.get_settings()
    if (
        setup.llm_provider != "none"
        or setup.llm_enabled
        or setup.enable_rag_demo_seed
        or setup.planning_diagnostic_observability_allowed
    ):
        raise FullLiveSafeError("full_live_zero_dispatch_setup_invalid")
    task_started_monotonic = perf_counter()
    task_id, user_id, privacy_canaries = _create_acceptance_task(
        session_id=session_id
    )
    planning_helpers.assert_setup_boundary(resolved_database, task_id=task_id)
    _configure_live(
        database=resolved_database,
        knowledge_base=knowledge_base,
        provider_values=provider_values,
    )
    config_module.get_settings.cache_clear()
    live = config_module.get_settings()
    if (
        live.llm_provider != EXPECTED_PROVIDER
        or live.llm_model != EXPECTED_MODEL
        or live.llm_base_url != EXPECTED_PROVIDER_BASE_URL
        or not live.llm_api_key
        or live.llm_max_attempts != 1
        or live.llm_task_max_provider_requests != MAX_PHYSICAL_DISPATCHES
        or live.llm_task_max_model_repairs != MAX_MODEL_REPAIRS
        or live.llm_structured_max_model_repairs
        != MAX_MODEL_REPAIRS_PER_INVOCATION
        or live.llm_structured_max_local_repairs
        != MAX_LOCAL_REPAIRS_PER_INVOCATION
        or live.llm_task_max_seconds != TASK_TIMEOUT_SECONDS
        or live.llm_timeout_seconds != TRANSPORT_TIMEOUT_SECONDS
        or live.enable_rag_demo_seed
        or live.planning_diagnostic_observability_allowed
    ):
        raise FullLiveSafeError("full_live_settings_invalid")
    calls: list[dict[str, Any]] = []
    observer = FullLiveTransportObserver(
        task_id=task_id,
        session_id=session_id,
        records=calls,
        response_audit_directory=resolved_audit,
        privacy_values=(
            *privacy_canaries,
            str(provider_values["OPENAI_COMPATIBLE_API_KEY"]),
        ),
        task_started_monotonic=task_started_monotonic,
    )
    try:
        with observer.install(), session_module.SessionLocal() as db:
            orchestrator.run_mock_generation_task(db, task_id=task_id)
    finally:
        _configure_setup(database=resolved_database, knowledge_base=knowledge_base)
        config_module.get_settings.cache_clear()
        session_module.engine.dispose()
    summary = _audit_database(
        task_id=task_id,
        user_id=user_id,
        session_id=session_id,
        candidate_commit=str(args.expected_head),
        calls=calls,
        reservation_state=observer.reservation_summary(),
    )
    summary = {
        **summary,
        "candidate": {
            "worktree": str(resolved_worktree),
            "head": str(args.expected_head),
            "branch": EXPECTED_BRANCH,
            "runner_sha256": sha256_file(Path(__file__).resolve(strict=True)),
            "planning_only_runner_sha256": sha256_file(
                Path(planning_helpers.__file__).resolve(strict=True)
            ),
        },
        "database": {
            "path": str(resolved_database),
            "snapshot_mode": "caller_retains_isolated_sqlite_runtime_database",
        },
    }
    privacy_values = (
        *privacy_canaries,
        str(provider_values["OPENAI_COMPATIBLE_API_KEY"]),
    )
    try:
        fixture = write_safe_fixture(
            audit_directory=resolved_audit,
            session_id=session_id,
            payload=summary,
            privacy_values=privacy_values,
        )
    except FullLiveSafeError as exc:
        raise FullLiveAuditPersistenceError(str(exc), summary) from exc
    return {
        **summary,
        "fixture": {
            "name": fixture.name,
            "size_bytes": fixture.stat().st_size,
            "sha256": sha256_file(fixture),
        },
    }


def verify_frozen_hashes(args: argparse.Namespace) -> dict[str, Any]:
    if _FROZEN_HASH_HELPER_BOOTSTRAP_ERROR is not None:
        raise FullLiveSafeError(_FROZEN_HASH_HELPER_BOOTSTRAP_ERROR)
    worktree = _required_path(args.worktree, code="full_live_worktree_required")
    try:
        resolved_worktree = worktree.resolve(strict=True)
    except OSError as exc:
        raise FullLiveSafeError("full_live_worktree_unavailable") from exc
    _validate_candidate(
        worktree=resolved_worktree,
        expected_head=str(args.expected_head or ""),
        expected_runner_sha256=str(args.expected_runner_sha256 or "").lower(),
    )
    try:
        expected_hash = frozen_hash_helpers.validate_expected_hash(
            str(args.expected_rag_package_adapter_sha256 or "")
        )
        actual_hash = frozen_hash_helpers.rag_package_adapter_frozen_hash(
            resolved_worktree
        )
    except frozen_hash_helpers.FrozenHashError as exc:
        raise FullLiveSafeError(str(exc)) from exc
    if actual_hash != expected_hash:
        raise FullLiveSafeError("full_live_rag_package_adapter_hash_mismatch")
    return {
        "result": "PASS",
        "status": "PRESTART_VALIDATED",
        "candidate": {
            "worktree": str(resolved_worktree),
            "head": str(args.expected_head),
            "branch": EXPECTED_BRANCH,
        },
        "frozen_hash": {
            "display_name": frozen_hash_helpers.RAG_PACKAGE_ADAPTER_DISPLAY_NAME,
            "repository_path": str(
                frozen_hash_helpers.RAG_PACKAGE_ADAPTER_REPOSITORY_PATH
            ).replace("\\", "/"),
            "symbol": frozen_hash_helpers.RAG_PACKAGE_ADAPTER_SYMBOL,
            "input_rule": frozen_hash_helpers.RAG_PACKAGE_ADAPTER_HASH_INPUT_RULE,
            "sha256": actual_hash,
        },
    }


def _failure_gate_state() -> dict[str, str]:
    return {
        "REAL_LLM": "NOT_VERIFIED",
        "overall_exit_gate": "FAIL",
        "phase7": "BLOCKED",
    }


def _safe_error_code(value: object, fallback: str = "full_live_runner_failed") -> str:
    text = str(value)
    return text if SAFE_CODE_RE.fullmatch(text) else fallback


def _safe_business_issues(summary: Mapping[str, Any]) -> list[str]:
    issues = summary.get("issues")
    if not isinstance(issues, Sequence) or isinstance(issues, str | bytes | bytearray):
        return []
    safe_issues: list[str] = []
    for issue in issues:
        text = str(issue)
        if SAFE_CODE_RE.fullmatch(text) and text not in safe_issues:
            safe_issues.append(text)
        if len(safe_issues) >= 32:
            break
    return safe_issues


def _safe_error_payload(error_code: object) -> dict[str, Any]:
    return {
        "report_version": "phase4-6.full-formal-live-safe-error.v2",
        "result": "FAIL",
        "status": "FAILED",
        "error_code": _safe_error_code(error_code),
        "gate_state": _failure_gate_state(),
    }


def _safe_audit_persistence_error_payload(
    exc: FullLiveAuditPersistenceError,
) -> dict[str, Any]:
    summary = exc.business_summary
    business_result = "PASS" if summary.get("result") == "PASS" else "FAIL"
    audit_error_code = _safe_error_code(exc)
    return {
        "report_version": "phase4-6.full-formal-live-safe-error.v3",
        "result": "FAIL",
        "status": "FAILED",
        "error_code": audit_error_code,
        "business_execution_result": business_result,
        "business_issues": _safe_business_issues(summary),
        "audit_persistence_result": "FAIL",
        "audit_error_code": audit_error_code,
        "runner_result": "FAIL",
        "gate_state": _failure_gate_state(),
    }


def run_with_safe_errors(callback: Callable[[], Mapping[str, Any]]) -> dict[str, Any]:
    try:
        return dict(callback())
    except FullLiveAuditPersistenceError as exc:
        return _safe_audit_persistence_error_payload(exc)
    except FullLiveSafeError as exc:
        return _safe_error_payload(exc)
    except Exception:
        return _safe_error_payload("full_live_runner_failed")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="One-task full/formal live Provider acceptance runner"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    execute = commands.add_parser("execute")
    execute.add_argument("--worktree")
    execute.add_argument("--expected-head")
    execute.add_argument("--expected-runner-sha256")
    execute.add_argument("--provider-env")
    execute.add_argument("--database")
    execute.add_argument("--temporary-audit")
    execute.add_argument("--session-id")
    execute.add_argument("--allow-live-provider", action="store_true")
    execute.add_argument("--authorization-scope", default="")
    execute.add_argument("--placeholder-test-mode", action="store_true")
    verify = commands.add_parser("verify-frozen-hashes")
    verify.add_argument("--worktree")
    verify.add_argument("--expected-head")
    verify.add_argument("--expected-runner-sha256")
    verify.add_argument("--expected-rag-package-adapter-sha256")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "verify-frozen-hashes":
        payload = run_with_safe_errors(lambda: verify_frozen_hashes(args))
    elif args.command != "execute":  # pragma: no cover - parser invariant
        raise FullLiveSafeError("full_live_command_invalid")
    elif _PLANNING_HELPER_BOOTSTRAP_ERROR is not None:
        payload = run_with_safe_errors(
            lambda: (_ for _ in ()).throw(
                FullLiveSafeError(_PLANNING_HELPER_BOOTSTRAP_ERROR)
            )
        )
    else:
        payload = run_with_safe_errors(lambda: execute_live_acceptance(args))
    print(canonical_json_bytes(payload).decode("utf-8"))
    if payload.get("result") == "PASS":
        return 0
    return 5 if payload.get("status") == "FAILED" else 3


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    raise SystemExit(main())
