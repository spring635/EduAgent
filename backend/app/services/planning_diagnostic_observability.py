from __future__ import annotations

import hashlib
import json
import math
import os
import re
import stat
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Literal, Mapping, Sequence

from pydantic import ValidationError
from sqlalchemy.engine import make_url
from sqlalchemy.exc import ArgumentError

from app.core.config import get_settings
from app.schemas.planning_diagnostic import (
    PlanningDiagnosticCall,
    PlanningDiagnosticFixture,
    PlanningDiagnosticValidationError,
)
from app.services.canonical_hash_service import canonical_sha256


if os.name == "nt":
    import ctypes
    import msvcrt
    from ctypes import wintypes

    class _WindowsByHandleFileInformation(ctypes.Structure):
        _fields_ = [
            ("file_attributes", wintypes.DWORD),
            ("creation_time_low", wintypes.DWORD),
            ("creation_time_high", wintypes.DWORD),
            ("last_access_time_low", wintypes.DWORD),
            ("last_access_time_high", wintypes.DWORD),
            ("last_write_time_low", wintypes.DWORD),
            ("last_write_time_high", wintypes.DWORD),
            ("volume_serial_number", wintypes.DWORD),
            ("file_size_high", wintypes.DWORD),
            ("file_size_low", wintypes.DWORD),
            ("number_of_links", wintypes.DWORD),
            ("file_index_high", wintypes.DWORD),
            ("file_index_low", wintypes.DWORD),
        ]

    class _WindowsFileDispositionInformation(ctypes.Structure):
        _fields_ = [("delete_file", wintypes.BOOLEAN)]

    class _WindowsIoStatusBlock(ctypes.Structure):
        _fields_ = [
            ("status", ctypes.c_void_p),
            ("information", ctypes.c_size_t),
        ]

    class _WindowsUnicodeString(ctypes.Structure):
        _fields_ = [
            ("length", wintypes.USHORT),
            ("maximum_length", wintypes.USHORT),
            ("buffer", wintypes.LPWSTR),
        ]

    class _WindowsObjectAttributes(ctypes.Structure):
        _fields_ = [
            ("length", wintypes.ULONG),
            ("root_directory", wintypes.HANDLE),
            ("object_name", ctypes.POINTER(_WindowsUnicodeString)),
            ("attributes", wintypes.ULONG),
            ("security_descriptor", wintypes.LPVOID),
            ("security_quality_of_service", wintypes.LPVOID),
        ]

    class _WindowsFileRenameInformation(ctypes.Structure):
        _fields_ = [
            ("replace_if_exists", ctypes.c_ubyte),
            ("root_directory", wintypes.HANDLE),
            ("file_name_length", wintypes.ULONG),
            ("file_name", wintypes.WCHAR * 1),
        ]

    _WINDOWS_KERNEL32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _WINDOWS_KERNEL32.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    _WINDOWS_KERNEL32.CreateFileW.restype = wintypes.HANDLE
    _WINDOWS_KERNEL32.GetFileInformationByHandle.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(_WindowsByHandleFileInformation),
    ]
    _WINDOWS_KERNEL32.GetFileInformationByHandle.restype = wintypes.BOOL
    _WINDOWS_KERNEL32.SetFileInformationByHandle.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.LPVOID,
        wintypes.DWORD,
    ]
    _WINDOWS_KERNEL32.SetFileInformationByHandle.restype = wintypes.BOOL
    _WINDOWS_KERNEL32.CloseHandle.argtypes = [wintypes.HANDLE]
    _WINDOWS_KERNEL32.CloseHandle.restype = wintypes.BOOL
    _WINDOWS_NTDLL = ctypes.WinDLL("ntdll")
    _WINDOWS_NTDLL.NtSetInformationFile.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(_WindowsIoStatusBlock),
        wintypes.LPVOID,
        wintypes.ULONG,
        ctypes.c_int,
    ]
    _WINDOWS_NTDLL.NtSetInformationFile.restype = ctypes.c_long
    _WINDOWS_NTDLL.NtCreateFile.argtypes = [
        ctypes.POINTER(wintypes.HANDLE),
        wintypes.ULONG,
        ctypes.POINTER(_WindowsObjectAttributes),
        ctypes.POINTER(_WindowsIoStatusBlock),
        ctypes.c_void_p,
        wintypes.ULONG,
        wintypes.ULONG,
        wintypes.ULONG,
        wintypes.ULONG,
        ctypes.c_void_p,
        wintypes.ULONG,
    ]
    _WINDOWS_NTDLL.NtCreateFile.restype = ctypes.c_long


PLANNING_DIAGNOSTIC_FIXTURE_MAX_BYTES = 256 * 1024
PLANNING_DIAGNOSTIC_MAX_PHYSICAL_DISPATCHES = 4

_SAFE_ERROR_CODES = frozenset(
    {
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
    }
)
_SAFE_USAGE_KEYS = (
    "prompt_tokens",
    "completion_tokens",
    "total_tokens",
    "cached_tokens",
    "reasoning_tokens",
)
_SAFE_FINISH_REASONS = {
    "stop": "stop",
    "length": "length",
    "max_tokens": "length",
    "content_filter": "content_filter",
    "tool_calls": "tool_calls",
}
_SESSION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")
_FORBIDDEN_PATH_PARTS = frozenset(
    {
        "backups",
        "backup",
        "historical-isolate",
        "historical_isolate",
        "historical isolate",
        "reviews",
        "review-assets",
        "review_assets",
        "review reports",
        "review_reports",
    }
)


class PlanningDiagnosticError(RuntimeError):
    """Fail-closed diagnostic error whose text is always a fixed safe code."""

    def __init__(self, code: str) -> None:
        safe_code = code if code in _SAFE_ERROR_CODES else "planning_diagnostic_observation_failed"
        self.code = safe_code
        super().__init__(safe_code)


class PlanningDiagnosticStop(PlanningDiagnosticError):
    """Expected fail-closed stop after a conclusive diagnostic outcome."""


@dataclass(frozen=True)
class PlanningDiagnosticDispatchHandle:
    diagnostic_session_id: str
    task_id: int
    invocation_sequence: int


class PlanningDiagnosticContext:
    def __init__(
        self,
        *,
        session: "PlanningDiagnosticSession",
        task_id: int,
        generation_unit_id: str,
    ) -> None:
        self._session = session
        self.task_id = task_id
        self.diagnostic_session_id = session.diagnostic_session_id
        self.generation_unit_id = generation_unit_id

    def reserve_provider_dispatch(
        self,
        *,
        payload: Mapping[str, Any],
        invocation_kind: str,
        budget_before_dispatch: Callable[[], None] | None = None,
        provider: str = "unspecified",
    ) -> PlanningDiagnosticDispatchHandle:
        return self._session._reserve_provider_dispatch(
            task_id=self.task_id,
            generation_unit_id=self.generation_unit_id,
            payload=payload,
            invocation_kind=invocation_kind,
            budget_before_dispatch=budget_before_dispatch,
            provider=provider,
        )

    def record_provider_response(
        self,
        handle: PlanningDiagnosticDispatchHandle,
        *,
        content: str,
        finish_reason: object,
        usage: Mapping[str, Any] | None,
    ) -> None:
        self._session._record_provider_response(
            task_id=self.task_id,
            handle=handle,
            content=content,
            finish_reason=finish_reason,
            usage=usage,
        )

    def mark_transport_dispatched(
        self,
        handle: PlanningDiagnosticDispatchHandle,
    ) -> None:
        self._session._mark_transport_dispatched(
            task_id=self.task_id,
            handle=handle,
        )

    def record_structured_result(
        self,
        *,
        invocation_kind: str,
        raw_text: str,
        extracted_text: str | None,
        parsed_value: Any,
        normalized_value: Any,
        validation_error: ValidationError | None,
        validation_issues: Sequence[
            tuple[tuple[str | int, ...], str]
        ] = (),
        parser_unclosed_json: bool,
        json_syntax_error: bool = False,
        schema_valid: bool | None = None,
    ) -> None:
        self._session._record_structured_result(
            task_id=self.task_id,
            generation_unit_id=self.generation_unit_id,
            invocation_kind=invocation_kind,
            raw_text=raw_text,
            extracted_text=extracted_text,
            parsed_value=parsed_value,
            normalized_value=normalized_value,
            validation_error=validation_error,
            validation_issues=validation_issues,
            parser_unclosed_json=parser_unclosed_json,
            json_syntax_error=json_syntax_error,
            schema_valid=schema_valid,
        )


class PlanningDiagnosticSession:
    """Explicit task-local observer; merely configuring a directory cannot enable it."""

    def __init__(
        self,
        *,
        diagnostic_session_id: str,
        task_id: int,
        output_directory: Path,
        task_timeout_seconds: int,
        planning_structure_only: bool,
    ) -> None:
        self.diagnostic_session_id = diagnostic_session_id
        self.task_id = task_id
        self.output_directory = output_directory
        self._output_directory_identity = _directory_identity(output_directory)
        self.task_timeout_seconds = task_timeout_seconds
        self.planning_structure_only = planning_structure_only
        self.status = "active"
        self._calls: list[PlanningDiagnosticCall] = []
        self._lock = threading.RLock()
        self._output_path: Path | None = None
        self._output_path_identity: tuple[int, int] | None = None
        self._temporary_paths: dict[Path, tuple[int, int]] = {}
        self._budget_provider_request_count: int | None = None
        self._agent_log_attempt_count: int | None = None
        self._transport_dispatch_count: int | None = None
        self._reconciliation_status = "pending"
        self._transport_dispatch_sequences: set[int] = set()
        self._course_artifact_count: int | None = None
        self._sidecar_artifact_count: int | None = None

    @classmethod
    def create(
        cls,
        *,
        feature_allowed: bool,
        diagnostic_session_id: str,
        task_id: int,
        output_directory: str | Path,
        task_timeout_seconds: int = 300,
        planning_structure_only: bool = False,
    ) -> "PlanningDiagnosticSession":
        if not feature_allowed:
            raise PlanningDiagnosticError("planning_diagnostic_feature_not_allowed")
        if (
            not isinstance(task_id, int)
            or isinstance(task_id, bool)
            or task_id < 1
            or not _SESSION_ID_RE.fullmatch(diagnostic_session_id or "")
            or not isinstance(task_timeout_seconds, int)
            or isinstance(task_timeout_seconds, bool)
            or not 1 <= task_timeout_seconds <= 3600
            or not isinstance(planning_structure_only, bool)
        ):
            raise PlanningDiagnosticError("planning_diagnostic_session_invalid")
        safe_output_directory = _validated_output_directory(Path(output_directory))
        return cls(
            diagnostic_session_id=diagnostic_session_id,
            task_id=task_id,
            output_directory=safe_output_directory,
            task_timeout_seconds=task_timeout_seconds,
            planning_structure_only=planning_structure_only,
        )

    @property
    def physical_dispatch_count(self) -> int:
        with self._lock:
            return len(self._calls)

    @property
    def transport_dispatch_count(self) -> int:
        with self._lock:
            return len(self._transport_dispatch_sequences)

    @property
    def budget_provider_request_count(self) -> int | None:
        with self._lock:
            return self._budget_provider_request_count

    def bind(self, *, task_id: int, generation_unit_id: str) -> PlanningDiagnosticContext:
        with self._lock:
            self._ensure_binding(task_id, generation_unit_id)
            return PlanningDiagnosticContext(
                session=self,
                task_id=task_id,
                generation_unit_id=generation_unit_id,
            )

    def fixture_dict(self) -> dict[str, Any]:
        with self._lock:
            fixture = self._fixture_model_locked(status=self.status)
            return fixture.model_dump(mode="json")

    def export_fixture(self) -> Path:
        with self._lock:
            if self.status not in {"active", "failed", "not_reproduced"}:
                raise PlanningDiagnosticError("planning_diagnostic_observation_failed")
            self._revalidate_output_directory_locked()
            if self._calls and self._reconciliation_status != "balanced":
                self._fail_locked("planning_diagnostic_reconciliation_failed")
            exported_status = self.status if self.status != "active" else "exported"
            fixture = self._fixture_model_locked(status=exported_status)
            serialized = json.dumps(
                fixture.model_dump(mode="json"),
                ensure_ascii=False,
                sort_keys=True,
                separators=(",", ":"),
            ).encode("utf-8")
            if len(serialized) > PLANNING_DIAGNOSTIC_FIXTURE_MAX_BYTES:
                self._fail_locked("planning_diagnostic_fixture_too_large")

            self._revalidate_output_directory_locked()
            final_path = self.output_directory / f"{self.diagnostic_session_id}.json"
            temporary_path = self.output_directory / f".{self.diagnostic_session_id}.tmp"
            if final_path.exists() or final_path.is_symlink():
                self._fail_locked("planning_diagnostic_export_failed")
            descriptor: int | None = None
            stream = None
            windows_directory_handle: int | None = None
            windows_file_created = False
            temporary_identity: tuple[int, int] | None = None
            try:
                if os.name == "nt":
                    descriptor, windows_directory_handle = (
                        _windows_create_relative_file_descriptor(
                            directory=self.output_directory,
                            expected_directory_identity=self._output_directory_identity,
                            leaf=temporary_path.name,
                        )
                    )
                    windows_file_created = True
                else:
                    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
                    if hasattr(os, "O_BINARY"):
                        flags |= os.O_BINARY
                    descriptor = os.open(temporary_path, flags, 0o600)
                try:
                    temporary_identity = _descriptor_file_identity(descriptor)
                except BaseException:
                    if os.name != "nt":
                        self._track_created_file_from_path_locked(temporary_path)
                    raise
                self._temporary_paths[temporary_path] = temporary_identity
                stream = os.fdopen(descriptor, "wb")
                descriptor = None
                stream.write(serialized)
                stream.flush()
                os.fsync(stream.fileno())
                self._revalidate_output_directory_locked()
                if os.name == "nt":
                    if (
                        windows_directory_handle is None
                        or _descriptor_file_identity(stream.fileno())
                        != temporary_identity
                        or not _windows_rename_open_file_handle(
                            file_handle=msvcrt.get_osfhandle(stream.fileno()),
                            directory_handle=windows_directory_handle,
                            destination_leaf=final_path.name,
                        )
                    ):
                        self._fail_locked("planning_diagnostic_export_failed")
                else:
                    if not self._tracked_output_file_matches_locked(
                        temporary_path,
                        temporary_identity,
                    ):
                        self._fail_locked("planning_diagnostic_output_path_forbidden")
                    if not self._rename_tracked_output_file_locked(
                        temporary_path,
                        final_path,
                        temporary_identity,
                    ):
                        self._fail_locked("planning_diagnostic_export_failed")
                self._temporary_paths.pop(temporary_path, None)
                self._output_path = final_path
                self._output_path_identity = temporary_identity
                self._revalidate_output_directory_locked()
                if not self._tracked_output_file_matches_locked(
                    final_path,
                    temporary_identity,
                ):
                    self._fail_locked("planning_diagnostic_output_path_forbidden")
                if windows_directory_handle is not None:
                    if not _windows_close_handle(windows_directory_handle):
                        self._fail_locked("planning_diagnostic_export_failed")
                    windows_directory_handle = None
                stream.close()
                stream = None
            except BaseException:
                active_descriptor = descriptor
                if stream is not None:
                    try:
                        active_descriptor = stream.fileno()
                    except (OSError, ValueError):
                        active_descriptor = None
                delete_requested = False
                if (
                    os.name == "nt"
                    and windows_file_created
                    and active_descriptor is not None
                ):
                    try:
                        delete_requested = _windows_request_delete_file_handle(
                            msvcrt.get_osfhandle(active_descriptor)
                        )
                    except OSError:
                        pass
                file_closed = False
                if stream is not None:
                    try:
                        stream.close()
                        file_closed = True
                    except OSError:
                        pass
                elif descriptor is not None:
                    try:
                        os.close(descriptor)
                        file_closed = True
                    except OSError:
                        pass
                directory_closed = _windows_close_handle(windows_directory_handle)
                windows_directory_handle = None
                if delete_requested and file_closed and directory_closed:
                    self._temporary_paths.pop(temporary_path, None)
                    if (
                        self._output_path == final_path
                        and self._output_path_identity == temporary_identity
                    ):
                        self._output_path = None
                        self._output_path_identity = None
                self._fail_locked("planning_diagnostic_export_failed")

            self.status = "exported"
            return final_path

    def _revalidate_output_directory_locked(self) -> None:
        try:
            revalidated_output = _validated_output_directory(self.output_directory)
            current_identity = _directory_identity(revalidated_output)
        except PlanningDiagnosticError as exc:
            self._fail_locked(exc.code)
        if (
            revalidated_output != self.output_directory
            or current_identity != self._output_directory_identity
        ):
            self._fail_locked("planning_diagnostic_output_path_forbidden")

    def _fixture_model_locked(self, *, status: str) -> PlanningDiagnosticFixture:
        payload = {
            "schema_version": "planning.diagnostic.v1",
            "diagnostic_session_id": self.diagnostic_session_id,
            "task_id": self.task_id,
            "status": status,
            "physical_dispatch_limit": PLANNING_DIAGNOSTIC_MAX_PHYSICAL_DISPATCHES,
            "diagnosis_dispatch_limit": 1,
            "transport_retry_limit": 0,
            "sdk_retry_disabled": True,
            "task_timeout_seconds": self.task_timeout_seconds,
            "fixture_size_limit_bytes": 256 * 1024,
            "physical_dispatch_count": len(self._calls),
            "budget_provider_request_count": self._budget_provider_request_count,
            "agent_log_attempt_count": self._agent_log_attempt_count,
            "transport_dispatch_count": self._transport_dispatch_count,
            "course_artifact_count": self._course_artifact_count,
            "sidecar_artifact_count": self._sidecar_artifact_count,
            "reconciliation_status": self._reconciliation_status,
            "calls": [call.model_dump(mode="json") for call in self._calls],
        }
        return PlanningDiagnosticFixture(
            **payload,
            fixture_sha256=canonical_sha256(payload),
        )

    def reconcile(
        self,
        *,
        budget_provider_request_count: int,
        agent_log_attempt_count: int,
        transport_dispatch_count: int,
        course_artifact_count: int = 0,
        sidecar_artifact_count: int = 0,
    ) -> None:
        with self._lock:
            dispatch_counts = (
                budget_provider_request_count,
                agent_log_attempt_count,
                transport_dispatch_count,
            )
            counts = (
                *dispatch_counts,
                course_artifact_count,
                sidecar_artifact_count,
            )
            if any(
                not isinstance(value, int)
                or isinstance(value, bool)
                or value < 0
                for value in counts
            ):
                self._fail_locked("planning_diagnostic_reconciliation_failed")
            expected = len(self._calls)
            if (
                any(value != expected for value in dispatch_counts)
                or transport_dispatch_count != len(self._transport_dispatch_sequences)
            ):
                self._fail_locked("planning_diagnostic_reconciliation_failed")
            if course_artifact_count != 0 or sidecar_artifact_count != 0:
                self._fail_locked("planning_diagnostic_artifact_boundary_failed")
            self._budget_provider_request_count = budget_provider_request_count
            self._agent_log_attempt_count = agent_log_attempt_count
            self._transport_dispatch_count = transport_dispatch_count
            self._course_artifact_count = course_artifact_count
            self._sidecar_artifact_count = sidecar_artifact_count
            self._reconciliation_status = "balanced"

    def record_budget_snapshot(
        self,
        *,
        task_id: int,
        provider_request_count: int,
    ) -> None:
        with self._lock:
            if task_id != self.task_id:
                self._fail_locked("planning_diagnostic_task_session_mismatch")
            if (
                not isinstance(provider_request_count, int)
                or isinstance(provider_request_count, bool)
                or provider_request_count < 0
            ):
                self._fail_locked("planning_diagnostic_reconciliation_failed")
            self._budget_provider_request_count = provider_request_count

    def mark_initial_planning_not_reproduced(
        self,
        *,
        task_id: int,
        generation_unit_id: str,
    ) -> None:
        with self._lock:
            self._ensure_binding(task_id, generation_unit_id)
            calls = [
                call
                for call in self._calls
                if call.generation_unit_id == generation_unit_id
            ]
            initial_succeeded = bool(
                len(calls) == 1
                and calls[0].invocation_kind == "initial"
                and calls[0].json_status == "valid_json"
                and calls[0].schema_status == "valid"
            )
            if not initial_succeeded:
                return
            self.status = "not_reproduced"
            raise PlanningDiagnosticStop(
                "planning_diagnostic_failure_not_reproduced"
            )

    def stop_after_planning_structure(
        self,
        *,
        task_id: int,
        generation_unit_id: str,
        outcome: Literal["provider_accepted", "rule_fallback"],
    ) -> None:
        """Stop an explicitly scoped acceptance after the structure receipt exists."""

        with self._lock:
            self._ensure_binding(task_id, generation_unit_id)
            if not self.planning_structure_only:
                self.mark_initial_planning_not_reproduced(
                    task_id=task_id,
                    generation_unit_id=generation_unit_id,
                )
                return
            if generation_unit_id != "phase4.planning.structure.v1":
                self._fail_locked("planning_diagnostic_observation_failed")

            calls = [
                call
                for call in self._calls
                if call.generation_unit_id == generation_unit_id
            ]
            valid_sequence = bool(
                1 <= len(calls) <= 2
                and calls[0].invocation_kind == "initial"
                and (len(calls) == 1 or calls[1].invocation_kind == "repair")
            )
            if not valid_sequence:
                self._fail_locked("planning_diagnostic_observation_failed")
            if len(calls) == 2:
                initial_call = calls[0]
                initial_failed = bool(
                    initial_call.json_status != "valid_json"
                    or initial_call.schema_status != "valid"
                    or initial_call.suspected_truncation
                )
                if not initial_failed:
                    self._fail_locked("planning_diagnostic_observation_failed")

            if outcome == "provider_accepted":
                final_call = calls[-1]
                if not (
                    final_call.json_status == "valid_json"
                    and final_call.schema_status == "valid"
                ):
                    self._fail_locked("planning_diagnostic_observation_failed")
                self.status = "not_reproduced"
                raise PlanningDiagnosticStop(
                    "planning_diagnostic_structure_repair_accepted"
                    if len(calls) == 2
                    else "planning_diagnostic_failure_not_reproduced"
                )

            if outcome == "rule_fallback":
                self.status = "failed"
                raise PlanningDiagnosticStop(
                    "planning_diagnostic_structure_fallback_observed"
                )

            self._fail_locked("planning_diagnostic_observation_failed")

    def cleanup(self) -> None:
        with self._lock:
            cleanup_failed = False
            for path, identity in tuple(self._temporary_paths.items()):
                if self._remove_tracked_output_file_quietly(path, identity):
                    self._temporary_paths.pop(path, None)
                else:
                    cleanup_failed = True
            if self._output_path is not None:
                if self._remove_tracked_output_file_quietly(
                    self._output_path,
                    self._output_path_identity,
                ):
                    self._output_path = None
                    self._output_path_identity = None
                else:
                    cleanup_failed = True
            if cleanup_failed:
                self.status = "failed"
                raise PlanningDiagnosticError(
                    "planning_diagnostic_output_path_forbidden"
                )

    def _reserve_provider_dispatch(
        self,
        *,
        task_id: int,
        generation_unit_id: str,
        payload: Mapping[str, Any],
        invocation_kind: str,
        budget_before_dispatch: Callable[[], None] | None,
        provider: str,
    ) -> PlanningDiagnosticDispatchHandle:
        with self._lock:
            self._ensure_binding(task_id, generation_unit_id)
            if generation_unit_id == "profile_diagnosis" and any(
                call.generation_unit_id == "profile_diagnosis"
                for call in self._calls
            ):
                self._fail_locked(
                    "planning_diagnostic_diagnosis_dispatch_cap_exceeded"
                )
            if len(self._calls) >= PLANNING_DIAGNOSTIC_MAX_PHYSICAL_DISPATCHES:
                self._fail_locked("planning_diagnostic_physical_dispatch_cap_exceeded")
            if invocation_kind not in {"initial", "repair"}:
                self._fail_locked("planning_diagnostic_observation_failed")
            try:
                request_sha256 = canonical_sha256(payload)
                call = PlanningDiagnosticCall(
                    invocation_sequence=len(self._calls) + 1,
                    generation_unit_id=generation_unit_id,
                    invocation_kind=invocation_kind,
                    provider=_safe_public_identifier(provider, max_length=64),
                    model=_safe_public_identifier(payload.get("model"), max_length=128),
                    message_roles=_safe_message_roles(payload.get("messages")),
                    message_content_lengths=_safe_message_content_lengths(
                        payload.get("messages")
                    ),
                    request_parameters=_safe_request_parameters(payload),
                    request_sha256=request_sha256,
                )
            except (
                PlanningDiagnosticError,
                ValidationError,
                TypeError,
                ValueError,
                OverflowError,
            ):
                self._fail_locked("planning_diagnostic_observation_failed")
            if budget_before_dispatch is not None:
                try:
                    budget_before_dispatch()
                except BaseException:
                    raise
            sequence = call.invocation_sequence
            self._calls.append(call)
            return PlanningDiagnosticDispatchHandle(
                diagnostic_session_id=self.diagnostic_session_id,
                task_id=self.task_id,
                invocation_sequence=sequence,
            )

    def _record_provider_response(
        self,
        *,
        task_id: int,
        handle: PlanningDiagnosticDispatchHandle,
        content: str,
        finish_reason: object,
        usage: Mapping[str, Any] | None,
    ) -> None:
        with self._lock:
            self._ensure_handle(task_id, handle)
            if not isinstance(content, str):
                self._fail_locked("planning_diagnostic_observation_failed")
            call = self._calls[handle.invocation_sequence - 1]
            call.response_length_bytes = len(content.encode("utf-8"))
            call.raw_response_sha256 = _utf8_sha256(content)
            call.finish_reason = _safe_finish_reason(finish_reason)
            call.usage = _safe_usage(usage)
            call.fence_detected = _has_markdown_fence(content)
            call.suspected_truncation = call.finish_reason == "length"

    def _mark_transport_dispatched(
        self,
        *,
        task_id: int,
        handle: PlanningDiagnosticDispatchHandle,
    ) -> None:
        with self._lock:
            self._ensure_handle(task_id, handle)
            sequence = handle.invocation_sequence
            if sequence in self._transport_dispatch_sequences:
                self._fail_locked("planning_diagnostic_reconciliation_failed")
            self._transport_dispatch_sequences.add(sequence)

    def _record_structured_result(
        self,
        *,
        task_id: int,
        generation_unit_id: str,
        invocation_kind: str,
        raw_text: str,
        extracted_text: str | None,
        parsed_value: Any,
        normalized_value: Any,
        validation_error: ValidationError | None,
        validation_issues: Sequence[
            tuple[tuple[str | int, ...], str]
        ],
        parser_unclosed_json: bool,
        json_syntax_error: bool,
        schema_valid: bool | None,
    ) -> None:
        with self._lock:
            self._ensure_binding(task_id, generation_unit_id)
            call = self._latest_matching_call(generation_unit_id, invocation_kind)
            try:
                call.fence_detected = _has_markdown_fence(raw_text)
                call.prose_detected = _has_wrapper_prose(raw_text, extracted_text)
                call.extracted_sha256 = (
                    _utf8_sha256(extracted_text) if extracted_text is not None else None
                )
                call.normalized_sha256 = (
                    canonical_sha256(normalized_value)
                    if normalized_value is not None
                    else None
                )
                structure_sha = (
                    canonical_sha256(_structure_signature(parsed_value))
                    if parsed_value is not None
                    else None
                )
                call.structure_sha256 = structure_sha
            except (TypeError, ValueError, OverflowError):
                self._fail_locked("planning_diagnostic_observation_failed")

            call.json_status = (
                "syntax_error"
                if json_syntax_error or parsed_value is None
                else "valid_json"
            )
            errors = (
                _sanitized_validation_errors(validation_error)
                if validation_error is not None
                else []
            )
            for issue in _sanitized_contract_validation_errors(validation_issues):
                if issue not in errors:
                    errors.append(issue)
            if errors or schema_valid is False:
                call.schema_status = "invalid"
            elif schema_valid is True or parsed_value is not None:
                call.schema_status = "valid"
            else:
                call.schema_status = "not_observed"
            call.validation_error_count = len(errors)
            call.validation_errors = errors[:64]
            call.suspected_truncation = bool(
                call.finish_reason == "length" or parser_unclosed_json
            )
            previous = self._previous_structured_call(call)
            call.structure_changed_from_previous = (
                previous.structure_sha256 != call.structure_sha256
                if previous is not None
                and previous.structure_sha256 is not None
                and call.structure_sha256 is not None
                else None
            )

    def _latest_matching_call(
        self,
        generation_unit_id: str,
        invocation_kind: str,
    ) -> PlanningDiagnosticCall:
        for call in reversed(self._calls):
            if (
                call.generation_unit_id == generation_unit_id
                and call.invocation_kind == invocation_kind
            ):
                return call
        self._fail_locked("planning_diagnostic_observation_failed")

    def _previous_structured_call(
        self,
        current: PlanningDiagnosticCall,
    ) -> PlanningDiagnosticCall | None:
        for call in reversed(self._calls[: current.invocation_sequence - 1]):
            if call.generation_unit_id == current.generation_unit_id:
                return call
        return None

    def _ensure_handle(
        self,
        task_id: int,
        handle: PlanningDiagnosticDispatchHandle,
    ) -> None:
        self._ensure_active()
        if (
            task_id != self.task_id
            or handle.task_id != self.task_id
            or handle.diagnostic_session_id != self.diagnostic_session_id
            or not 1 <= handle.invocation_sequence <= len(self._calls)
        ):
            self._fail_locked("planning_diagnostic_task_session_mismatch")

    def _ensure_binding(self, task_id: int, generation_unit_id: str) -> None:
        self._ensure_active()
        if task_id != self.task_id or not _valid_generation_unit(generation_unit_id):
            self._fail_locked("planning_diagnostic_task_session_mismatch")
        if self.planning_structure_only and generation_unit_id not in {
            "profile_diagnosis",
            "phase4.planning.structure.v1",
        }:
            self._fail_locked("planning_diagnostic_generation_unit_not_allowed")

    def _ensure_active(self) -> None:
        if self.status != "active":
            raise PlanningDiagnosticError("planning_diagnostic_observation_failed")

    def _fail_locked(self, code: str) -> None:
        self.status = "failed"
        for path, identity in tuple(self._temporary_paths.items()):
            if self._remove_tracked_output_file_quietly(path, identity):
                self._temporary_paths.pop(path, None)
        if self._output_path is not None:
            if self._remove_tracked_output_file_quietly(
                self._output_path,
                self._output_path_identity,
            ):
                self._output_path = None
                self._output_path_identity = None
        raise PlanningDiagnosticError(code)

    def _output_directory_matches_locked(self) -> bool:
        try:
            revalidated_output = _validated_output_directory(self.output_directory)
            return bool(
                revalidated_output == self.output_directory
                and _directory_identity(revalidated_output)
                == self._output_directory_identity
            )
        except PlanningDiagnosticError:
            return False

    def _track_created_file_from_path_locked(self, path: Path) -> None:
        if (
            path.parent != self.output_directory
            or path.name != f".{self.diagnostic_session_id}.tmp"
            or not self._output_directory_matches_locked()
        ):
            return
        try:
            metadata = os.lstat(path)
            if not stat.S_ISREG(metadata.st_mode) or _metadata_is_reparse(metadata):
                return
            self._temporary_paths[path] = _path_identity(path)
        except (OSError, PlanningDiagnosticError):
            return

    def _tracked_output_file_matches_locked(
        self,
        path: Path,
        expected_identity: tuple[int, int] | None,
    ) -> bool:
        if (
            expected_identity is None
            or path.parent != self.output_directory
            or path.name
            not in {
                f"{self.diagnostic_session_id}.json",
                f".{self.diagnostic_session_id}.tmp",
            }
            or not self._output_directory_matches_locked()
        ):
            return False
        try:
            metadata = os.lstat(path)
            identity = _path_identity(path)
        except (OSError, PlanningDiagnosticError):
            return False
        return bool(
            stat.S_ISREG(metadata.st_mode)
            and not _metadata_is_reparse(metadata)
            and identity == expected_identity
            and self._output_directory_matches_locked()
        )

    def _remove_tracked_output_file_quietly(
        self,
        path: Path,
        expected_identity: tuple[int, int] | None,
    ) -> bool:
        if (
            expected_identity is None
            or path.parent != self.output_directory
            or path.name
            not in {
                f"{self.diagnostic_session_id}.json",
                f".{self.diagnostic_session_id}.tmp",
            }
        ):
            return False
        if os.name == "nt":
            return _windows_delete_tracked_file(
                directory=self.output_directory,
                expected_directory_identity=self._output_directory_identity,
                path=path,
                expected_file_identity=expected_identity,
            )
        if not self._output_directory_matches_locked():
            return False
        try:
            metadata = os.lstat(path)
        except FileNotFoundError:
            return True
        except OSError:
            return False
        if not self._tracked_output_file_matches_locked(path, expected_identity):
            return False
        try:
            path.unlink()
        except OSError:
            return False
        return not path.exists() and not path.is_symlink()

    def _rename_tracked_output_file_locked(
        self,
        source: Path,
        destination: Path,
        expected_identity: tuple[int, int],
    ) -> bool:
        if (
            source.parent != self.output_directory
            or destination.parent != self.output_directory
            or source.name != f".{self.diagnostic_session_id}.tmp"
            or destination.name != f"{self.diagnostic_session_id}.json"
        ):
            return False
        if os.name == "nt":
            return _windows_rename_tracked_file(
                directory=self.output_directory,
                expected_directory_identity=self._output_directory_identity,
                source=source,
                expected_file_identity=expected_identity,
                destination_leaf=destination.name,
            )
        directory_descriptor: int | None = None
        try:
            flags = os.O_RDONLY
            if hasattr(os, "O_DIRECTORY"):
                flags |= os.O_DIRECTORY
            if hasattr(os, "O_NOFOLLOW"):
                flags |= os.O_NOFOLLOW
            directory_descriptor = os.open(self.output_directory, flags)
            if _metadata_identity(os.fstat(directory_descriptor)) != self._output_directory_identity:
                return False
            os.rename(
                source.name,
                destination.name,
                src_dir_fd=directory_descriptor,
                dst_dir_fd=directory_descriptor,
            )
            return True
        except OSError:
            return False
        finally:
            if directory_descriptor is not None:
                try:
                    os.close(directory_descriptor)
                except OSError:
                    pass


def _valid_generation_unit(value: object) -> bool:
    if not isinstance(value, str) or not value or len(value) > 96:
        return False
    return value == "profile_diagnosis" or value.startswith("phase4.planning.")


def _utf8_sha256(value: str) -> str:
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _safe_finish_reason(value: object) -> str:
    if value is None:
        return "missing"
    normalized = str(value).strip().lower()
    return _SAFE_FINISH_REASONS.get(normalized, "other")


def _safe_usage(value: Mapping[str, Any] | None) -> dict[str, int]:
    if not isinstance(value, Mapping):
        return {}
    result: dict[str, int] = {}
    for key in _SAFE_USAGE_KEYS:
        item = value.get(key)
        if isinstance(item, int) and not isinstance(item, bool) and item >= 0:
            result[key] = item
    return result


def _safe_public_identifier(value: object, *, max_length: int) -> str:
    normalized = str(value or "unspecified").strip()
    if (
        len(normalized) > max_length
        or re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._:/-]*", normalized) is None
    ):
        raise PlanningDiagnosticError("planning_diagnostic_observation_failed")
    return normalized


def _safe_message_roles(value: object) -> list[str]:
    if not isinstance(value, list) or len(value) > 32:
        raise PlanningDiagnosticError("planning_diagnostic_observation_failed")
    roles: list[str] = []
    for message in value:
        if not isinstance(message, Mapping):
            raise PlanningDiagnosticError("planning_diagnostic_observation_failed")
        role = str(message.get("role") or "").strip().lower()
        roles.append(role if role in {"system", "user", "assistant", "tool"} else "other")
    return roles


def _safe_message_content_lengths(value: object) -> list[int]:
    if not isinstance(value, list) or len(value) > 32:
        raise PlanningDiagnosticError("planning_diagnostic_observation_failed")
    lengths: list[int] = []
    for message in value:
        if not isinstance(message, Mapping):
            raise PlanningDiagnosticError("planning_diagnostic_observation_failed")
        content = message.get("content")
        lengths.append(len(content) if isinstance(content, str) else 0)
    return lengths


def _safe_request_parameters(
    payload: Mapping[str, Any],
) -> dict[str, str | int | float | bool]:
    result: dict[str, str | int | float | bool] = {}
    temperature = payload.get("temperature")
    if (
        isinstance(temperature, (int, float))
        and not isinstance(temperature, bool)
        and math.isfinite(float(temperature))
    ):
        result["temperature"] = temperature
    max_tokens = payload.get("max_tokens")
    if isinstance(max_tokens, int) and not isinstance(max_tokens, bool) and max_tokens >= 0:
        result["max_tokens"] = max_tokens
    stream = payload.get("stream")
    if isinstance(stream, bool):
        result["stream"] = stream
    response_format = payload.get("response_format")
    if isinstance(response_format, Mapping):
        response_type = response_format.get("type")
        if isinstance(response_type, str):
            result["response_format"] = _safe_public_identifier(
                response_type,
                max_length=32,
            )
    thinking = payload.get("thinking")
    if isinstance(thinking, Mapping) and thinking.get("type") == "disabled":
        result["thinking"] = "disabled"
    return result


def _has_markdown_fence(value: str) -> bool:
    return bool(re.search(r"```(?:json)?\s*", value, flags=re.IGNORECASE))


def _has_wrapper_prose(raw_text: str, extracted_text: str | None) -> bool:
    if extracted_text is None:
        return False
    raw_stripped = raw_text.strip()
    extracted_stripped = extracted_text.strip()
    if raw_stripped == extracted_stripped:
        return False
    if extracted_stripped and extracted_stripped in raw_stripped:
        outside = raw_stripped.replace(extracted_stripped, "", 1)
        outside = re.sub(r"```(?:json)?", "", outside, flags=re.IGNORECASE)
        outside = outside.replace("```", "").strip()
        return bool(outside)
    return True


def _structure_signature(value: Any) -> Any:
    if isinstance(value, Mapping):
        return {
            "type": "object",
            "fields": [
                {
                    "path_sha256": _utf8_sha256(str(key)),
                    "value": _structure_signature(item),
                }
                for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
            ],
        }
    if isinstance(value, (list, tuple)):
        return {
            "type": "array",
            "length": len(value),
            "items": [_structure_signature(item) for item in value],
        }
    if value is None:
        scalar_type = "null"
    elif isinstance(value, bool):
        scalar_type = "boolean"
    elif isinstance(value, int):
        scalar_type = "integer"
    elif isinstance(value, float):
        scalar_type = "number"
    elif isinstance(value, str):
        scalar_type = "string"
    else:
        scalar_type = type(value).__name__
    return {"type": scalar_type}


def _sanitized_validation_errors(
    validation_error: ValidationError,
) -> list[PlanningDiagnosticValidationError]:
    sanitized: list[PlanningDiagnosticValidationError] = []
    for error in validation_error.errors():
        raw_type = str(error.get("type") or "validation_error")[:64]
        raw_location = error.get("loc")
        location = list(raw_location) if isinstance(raw_location, (list, tuple)) else []
        safe_location: list[str | int] = []
        for index, part in enumerate(location[:24]):
            if isinstance(part, int) and part >= 0:
                safe_location.append(part)
            elif raw_type == "extra_forbidden" and index == len(location) - 1:
                safe_location.append("<extra>")
            else:
                safe_location.append(_safe_field_token(part))
        sanitized.append(
            PlanningDiagnosticValidationError(
                field_path=safe_location,
                error_type=raw_type,
            )
        )
    return sanitized


def _sanitized_contract_validation_errors(
    validation_issues: Sequence[tuple[tuple[str | int, ...], str]],
) -> list[PlanningDiagnosticValidationError]:
    sanitized: list[PlanningDiagnosticValidationError] = []
    for raw_location, raw_error_type in validation_issues:
        error_type = (
            raw_error_type
            if re.fullmatch(r"[a-z][a-z0-9_]{0,63}", raw_error_type)
            else "validation_error"
        )
        safe_location: list[str | int] = []
        for index, part in enumerate(raw_location[:24]):
            if isinstance(part, int) and not isinstance(part, bool) and part >= 0:
                safe_location.append(part)
            elif error_type == "extra_forbidden" and index == len(raw_location) - 1:
                safe_location.append("<extra>")
            else:
                safe_location.append(_safe_field_token(part))
        sanitized.append(
            PlanningDiagnosticValidationError(
                field_path=safe_location,
                error_type=error_type,
            )
        )
    return sanitized


def _safe_field_token(value: object) -> str:
    token = str(value)
    if re.fullmatch(r"[a-z][a-z0-9_]{0,63}", token):
        return token
    return "<field>"


def _validated_output_directory(output_directory: Path) -> Path:
    raw = str(output_directory)
    if (
        not output_directory.is_absolute()
        or raw.startswith("\\\\")
        or raw.startswith("//")
        or re.match(r"^[A-Za-z]:[^\\/]", raw)
    ):
        raise PlanningDiagnosticError("planning_diagnostic_output_path_forbidden")
    if _contains_reparse_point(output_directory):
        raise PlanningDiagnosticError("planning_diagnostic_output_path_forbidden")
    try:
        resolved = output_directory.resolve(strict=True)
    except (OSError, RuntimeError):
        raise PlanningDiagnosticError("planning_diagnostic_output_path_forbidden") from None
    if not resolved.is_dir() or _contains_reparse_point(resolved):
        raise PlanningDiagnosticError("planning_diagnostic_output_path_forbidden")

    repository_root = Path(__file__).resolve().parents[3]
    forbidden_roots = {repository_root}
    database_directory = _configured_sqlite_directory()
    if database_directory is not None:
        forbidden_roots.add(database_directory)
    for forbidden_root in forbidden_roots:
        if _is_same_or_child(resolved, forbidden_root):
            raise PlanningDiagnosticError("planning_diagnostic_output_path_forbidden")
    if any(part.casefold() in _FORBIDDEN_PATH_PARTS for part in resolved.parts):
        raise PlanningDiagnosticError("planning_diagnostic_output_path_forbidden")
    return resolved


def _directory_identity(path: Path) -> tuple[int, int]:
    if os.name == "nt":
        handle: int | None = None
        try:
            handle, identity = _windows_open_path_handle(
                path,
                directory=True,
                delete_access=False,
                prevent_delete_or_rename=False,
            )
            return identity
        except OSError:
            raise PlanningDiagnosticError(
                "planning_diagnostic_output_path_forbidden"
            ) from None
        finally:
            _windows_close_handle(handle)
    try:
        metadata = path.stat()
    except OSError:
        raise PlanningDiagnosticError("planning_diagnostic_output_path_forbidden") from None
    return _metadata_identity(metadata)


def _metadata_identity(metadata: os.stat_result) -> tuple[int, int]:
    return (int(metadata.st_dev), int(metadata.st_ino))


def _metadata_is_reparse(metadata: os.stat_result) -> bool:
    if stat.S_ISLNK(metadata.st_mode):
        return True
    file_attributes = getattr(metadata, "st_file_attributes", 0)
    reparse_attribute = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
    return bool(file_attributes & reparse_attribute)


def _descriptor_file_identity(descriptor: int) -> tuple[int, int]:
    if os.name == "nt":
        try:
            information = _windows_handle_information(msvcrt.get_osfhandle(descriptor))
        except OSError:
            raise PlanningDiagnosticError(
                "planning_diagnostic_output_path_forbidden"
            ) from None
        if _windows_information_is_directory(information) or _windows_information_is_reparse(
            information
        ):
            raise PlanningDiagnosticError("planning_diagnostic_output_path_forbidden")
        return _windows_information_identity(information)
    try:
        metadata = os.fstat(descriptor)
    except OSError:
        raise PlanningDiagnosticError("planning_diagnostic_output_path_forbidden") from None
    if not stat.S_ISREG(metadata.st_mode) or _metadata_is_reparse(metadata):
        raise PlanningDiagnosticError("planning_diagnostic_output_path_forbidden")
    return _metadata_identity(metadata)


def _path_identity(path: Path) -> tuple[int, int]:
    if os.name == "nt":
        handle: int | None = None
        try:
            handle, identity = _windows_open_path_handle(
                path,
                directory=False,
                delete_access=False,
                prevent_delete_or_rename=False,
            )
            return identity
        except OSError:
            raise PlanningDiagnosticError(
                "planning_diagnostic_output_path_forbidden"
            ) from None
        finally:
            _windows_close_handle(handle)
    try:
        metadata = os.lstat(path)
    except OSError:
        raise PlanningDiagnosticError("planning_diagnostic_output_path_forbidden") from None
    if not stat.S_ISREG(metadata.st_mode) or _metadata_is_reparse(metadata):
        raise PlanningDiagnosticError("planning_diagnostic_output_path_forbidden")
    return _metadata_identity(metadata)


def _windows_information_identity(
    information: "_WindowsByHandleFileInformation",
) -> tuple[int, int]:
    file_index = (int(information.file_index_high) << 32) | int(
        information.file_index_low
    )
    return (int(information.volume_serial_number), file_index)


def _windows_information_is_directory(
    information: "_WindowsByHandleFileInformation",
) -> bool:
    return bool(int(information.file_attributes) & 0x10)


def _windows_information_is_reparse(
    information: "_WindowsByHandleFileInformation",
) -> bool:
    return bool(int(information.file_attributes) & 0x400)


def _windows_handle_information(handle: int) -> "_WindowsByHandleFileInformation":
    information = _WindowsByHandleFileInformation()
    if not _WINDOWS_KERNEL32.GetFileInformationByHandle(
        handle,
        ctypes.byref(information),
    ):
        raise OSError("planning_diagnostic_output_path_forbidden")
    return information


def _windows_open_path_handle(
    path: Path,
    *,
    directory: bool,
    delete_access: bool,
    prevent_delete_or_rename: bool,
    directory_list_access: bool = False,
) -> tuple[int, tuple[int, int]]:
    desired_access = (
        0x80
        | (0x10000 if delete_access else 0)
        | (0x1 if directory_list_access else 0)
    )
    share_mode = 0x1 | 0x2
    if not prevent_delete_or_rename:
        share_mode |= 0x4
    handle = _WINDOWS_KERNEL32.CreateFileW(
        str(path),
        desired_access,
        share_mode,
        None,
        3,
        0x00200000 | 0x02000000,
        None,
    )
    if handle in {None, ctypes.c_void_p(-1).value}:
        raise OSError("planning_diagnostic_output_path_forbidden")
    try:
        information = _windows_handle_information(handle)
        if (
            _windows_information_is_directory(information) is not directory
            or _windows_information_is_reparse(information)
        ):
            raise OSError("planning_diagnostic_output_path_forbidden")
        return handle, _windows_information_identity(information)
    except BaseException:
        _windows_close_handle(handle)
        raise


def _windows_close_handle(handle: int | None) -> bool:
    if os.name == "nt" and handle not in {None, ctypes.c_void_p(-1).value}:
        return bool(_WINDOWS_KERNEL32.CloseHandle(handle))
    return True


def _windows_valid_leaf_name(value: str) -> bool:
    return bool(
        value
        and value not in {".", ".."}
        and Path(value).name == value
        and "/" not in value
        and "\\" not in value
        and ":" not in value
        and "\x00" not in value
        and len(value.encode("utf-16-le")) <= 0xFFFC
    )


def _windows_open_verified_directory_handle(
    directory: Path,
    *,
    expected_directory_identity: tuple[int, int],
) -> int:
    directory_handle: int | None = None
    try:
        directory_handle, directory_identity = _windows_open_path_handle(
            directory,
            directory=True,
            delete_access=False,
            prevent_delete_or_rename=True,
            directory_list_access=True,
        )
        if directory_identity != expected_directory_identity:
            raise OSError("planning_diagnostic_output_path_forbidden")
        return directory_handle
    except BaseException:
        _windows_close_handle(directory_handle)
        raise


def _windows_open_relative_file_handle(
    directory_handle: int,
    leaf: str,
    *,
    create: bool,
    delete_access: bool,
) -> tuple[int, tuple[int, int]] | None:
    """Open one non-reparse leaf relative to an already verified directory handle."""

    if not _windows_valid_leaf_name(leaf):
        raise OSError("planning_diagnostic_output_path_forbidden")
    encoded_leaf = leaf.encode("utf-16-le")
    name_buffer = ctypes.create_unicode_buffer(leaf)
    unicode_name = _WindowsUnicodeString(
        length=len(encoded_leaf),
        maximum_length=len(encoded_leaf) + 2,
        buffer=ctypes.cast(name_buffer, wintypes.LPWSTR),
    )
    object_attributes = _WindowsObjectAttributes(
        length=ctypes.sizeof(_WindowsObjectAttributes),
        root_directory=directory_handle,
        object_name=ctypes.pointer(unicode_name),
        attributes=0x40 | 0x1000,
        security_descriptor=None,
        security_quality_of_service=None,
    )
    io_status = _WindowsIoStatusBlock()
    file_handle = wintypes.HANDLE()
    desired_access = 0x80 | 0x00100000
    if create:
        desired_access |= 0x2 | 0x100
    if delete_access:
        desired_access |= 0x10000
    status = _WINDOWS_NTDLL.NtCreateFile(
        ctypes.byref(file_handle),
        desired_access,
        ctypes.byref(object_attributes),
        ctypes.byref(io_status),
        None,
        0x80,
        0x1 if create else 0x1 | 0x2,
        2 if create else 1,
        0x20 | 0x40 | 0x00200000,
        None,
        0,
    )
    status_code = int(status) & 0xFFFFFFFF
    if status_code != 0:
        _windows_close_handle(file_handle.value)
        if not create and status_code in {0xC000000F, 0xC0000034, 0xC000003A}:
            return None
        raise OSError("planning_diagnostic_output_path_forbidden")

    opened_handle = int(file_handle.value)
    try:
        expected_information = 2 if create else 1
        if int(io_status.information) != expected_information:
            raise OSError("planning_diagnostic_output_path_forbidden")
        information = _windows_handle_information(opened_handle)
        if _windows_information_is_directory(
            information
        ) or _windows_information_is_reparse(information):
            raise OSError("planning_diagnostic_output_path_forbidden")
        return opened_handle, _windows_information_identity(information)
    except BaseException:
        if create:
            try:
                _windows_request_delete_file_handle(opened_handle)
            except (OSError, ValueError):
                pass
        _windows_close_handle(opened_handle)
        raise


def _windows_create_relative_file_descriptor(
    *,
    directory: Path,
    expected_directory_identity: tuple[int, int],
    leaf: str,
) -> tuple[int, int]:
    """Create an exclusive leaf and return its CRT fd plus the pinned directory."""

    directory_handle: int | None = None
    file_handle: int | None = None
    try:
        directory_handle = _windows_open_verified_directory_handle(
            directory,
            expected_directory_identity=expected_directory_identity,
        )
        opened = _windows_open_relative_file_handle(
            directory_handle,
            leaf,
            create=True,
            delete_access=True,
        )
        if opened is None:
            raise OSError("planning_diagnostic_output_path_forbidden")
        file_handle, _ = opened
        descriptor = msvcrt.open_osfhandle(
            file_handle,
            os.O_WRONLY | getattr(os, "O_BINARY", 0),
        )
        file_handle = None
        return descriptor, directory_handle
    except BaseException:
        if file_handle is not None:
            try:
                _windows_request_delete_file_handle(file_handle)
            except (OSError, ValueError):
                pass
        _windows_close_handle(file_handle)
        _windows_close_handle(directory_handle)
        raise


def _windows_rename_open_file_handle(
    *,
    file_handle: int,
    directory_handle: int,
    destination_leaf: str,
) -> bool:
    if not _windows_valid_leaf_name(destination_leaf):
        return False
    try:
        encoded_leaf = destination_leaf.encode("utf-16-le")
        buffer_size = _WindowsFileRenameInformation.file_name.offset + len(encoded_leaf)
        buffer = ctypes.create_string_buffer(buffer_size)
        rename_information = _WindowsFileRenameInformation.from_buffer(buffer)
        rename_information.replace_if_exists = 0
        rename_information.root_directory = directory_handle
        rename_information.file_name_length = len(encoded_leaf)
        ctypes.memmove(
            ctypes.addressof(buffer) + _WindowsFileRenameInformation.file_name.offset,
            encoded_leaf,
            len(encoded_leaf),
        )
        io_status = _WindowsIoStatusBlock()
        status = _WINDOWS_NTDLL.NtSetInformationFile(
            file_handle,
            ctypes.byref(io_status),
            buffer,
            buffer_size,
            10,
        )
        return (int(status) & 0xFFFFFFFF) == 0
    except (OSError, UnicodeError, ValueError):
        return False


def _windows_request_delete_file_handle(file_handle: int) -> bool:
    disposition = _WindowsFileDispositionInformation(delete_file=1)
    return bool(
        _WINDOWS_KERNEL32.SetFileInformationByHandle(
            file_handle,
            4,
            ctypes.byref(disposition),
            ctypes.sizeof(disposition),
        )
    )


def _windows_rename_tracked_file(
    *,
    directory: Path,
    expected_directory_identity: tuple[int, int],
    source: Path,
    expected_file_identity: tuple[int, int],
    destination_leaf: str,
) -> bool:
    if not _windows_valid_leaf_name(destination_leaf):
        return False
    file_handle: int | None = None
    directory_handle: int | None = None
    renamed = False
    try:
        directory_handle = _windows_open_verified_directory_handle(
            directory,
            expected_directory_identity=expected_directory_identity,
        )
        opened = _windows_open_relative_file_handle(
            directory_handle,
            source.name,
            create=False,
            delete_access=True,
        )
        if opened is None:
            return False
        file_handle, file_identity = opened
        if file_identity != expected_file_identity:
            return False
        renamed = _windows_rename_open_file_handle(
            file_handle=file_handle,
            directory_handle=directory_handle,
            destination_leaf=destination_leaf,
        )
    except (OSError, PlanningDiagnosticError, UnicodeError, ValueError):
        return False
    finally:
        file_closed = _windows_close_handle(file_handle)
        directory_closed = _windows_close_handle(directory_handle)
    return bool(renamed and file_closed and directory_closed)


def _windows_delete_tracked_file(
    *,
    directory: Path,
    expected_directory_identity: tuple[int, int],
    path: Path,
    expected_file_identity: tuple[int, int],
) -> bool:
    directory_handle: int | None = None
    file_handle: int | None = None
    delete_requested = False
    try:
        directory_handle = _windows_open_verified_directory_handle(
            directory,
            expected_directory_identity=expected_directory_identity,
        )
        opened = _windows_open_relative_file_handle(
            directory_handle,
            path.name,
            create=False,
            delete_access=True,
        )
        if opened is None:
            return True
        file_handle, file_identity = opened
        if file_identity != expected_file_identity:
            return False
        delete_requested = _windows_request_delete_file_handle(file_handle)
    except (OSError, PlanningDiagnosticError):
        return False
    finally:
        file_closed = _windows_close_handle(file_handle)
        directory_closed = _windows_close_handle(directory_handle)
    return bool(delete_requested and file_closed and directory_closed)


def _configured_sqlite_directory() -> Path | None:
    database_url = get_settings().database_url
    try:
        parsed = make_url(database_url)
    except (ArgumentError, TypeError, ValueError):
        return None
    if parsed.get_backend_name() != "sqlite":
        return None
    raw_path = parsed.database
    if not raw_path or raw_path == ":memory:":
        return None
    path = Path(raw_path)
    if not path.is_absolute():
        # SQLite's three-slash form keeps this value relative.  EduAgent's
        # application entry points run from ``backend``; anchor it explicitly
        # so a later cwd change cannot widen the protected directory to a
        # Windows drive root.
        path = Path(__file__).resolve().parents[2] / path
    try:
        return path.resolve(strict=False).parent
    except (OSError, RuntimeError):
        return None


def _is_same_or_child(candidate: Path, root: Path) -> bool:
    try:
        candidate.relative_to(root.resolve(strict=False))
        return True
    except (ValueError, OSError, RuntimeError):
        return False


def _contains_reparse_point(path: Path) -> bool:
    current = Path(path.anchor)
    for part in path.parts[1:]:
        current = current / part
        try:
            metadata = os.lstat(current)
        except OSError:
            return True
        if stat.S_ISLNK(metadata.st_mode):
            return True
        file_attributes = getattr(metadata, "st_file_attributes", 0)
        reparse_attribute = getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400)
        if file_attributes & reparse_attribute:
            return True
        is_junction = getattr(current, "is_junction", None)
        if callable(is_junction) and is_junction():
            return True
    return False
