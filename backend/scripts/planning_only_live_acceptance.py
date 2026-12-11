from __future__ import annotations

import argparse
from decimal import Decimal, InvalidOperation
import hashlib
import json
import os
from pathlib import Path
import re
import sqlite3
import stat
import subprocess
import sys
from typing import Any, Mapping, Sequence
from urllib.parse import urlparse


if os.name == "nt":
    import ctypes
    import msvcrt
    from ctypes import wintypes

    class _WinByHandleFileInformation(ctypes.Structure):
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

    class _WinIoStatusBlock(ctypes.Structure):
        _fields_ = [("status", ctypes.c_void_p), ("information", ctypes.c_size_t)]

    class _WinUnicodeString(ctypes.Structure):
        _fields_ = [
            ("length", wintypes.USHORT),
            ("maximum_length", wintypes.USHORT),
            ("buffer", wintypes.LPWSTR),
        ]

    class _WinObjectAttributes(ctypes.Structure):
        _fields_ = [
            ("length", wintypes.ULONG),
            ("root_directory", wintypes.HANDLE),
            ("object_name", ctypes.POINTER(_WinUnicodeString)),
            ("attributes", wintypes.ULONG),
            ("security_descriptor", wintypes.LPVOID),
            ("security_quality_of_service", wintypes.LPVOID),
        ]

    class _WinFileDispositionInformation(ctypes.Structure):
        _fields_ = [("delete_file", wintypes.BOOLEAN)]

    class _WinFileRenameInformation(ctypes.Structure):
        _fields_ = [
            ("replace_if_exists", ctypes.c_ubyte),
            ("root_directory", wintypes.HANDLE),
            ("file_name_length", wintypes.ULONG),
            ("file_name", wintypes.WCHAR * 1),
        ]

    _WIN_KERNEL32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _WIN_KERNEL32.CreateFileW.argtypes = [
        wintypes.LPCWSTR,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.LPVOID,
        wintypes.DWORD,
        wintypes.DWORD,
        wintypes.HANDLE,
    ]
    _WIN_KERNEL32.CreateFileW.restype = wintypes.HANDLE
    _WIN_KERNEL32.GetFileInformationByHandle.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(_WinByHandleFileInformation),
    ]
    _WIN_KERNEL32.GetFileInformationByHandle.restype = wintypes.BOOL
    _WIN_KERNEL32.SetFileInformationByHandle.argtypes = [
        wintypes.HANDLE,
        ctypes.c_int,
        wintypes.LPVOID,
        wintypes.DWORD,
    ]
    _WIN_KERNEL32.SetFileInformationByHandle.restype = wintypes.BOOL
    _WIN_KERNEL32.CloseHandle.argtypes = [wintypes.HANDLE]
    _WIN_KERNEL32.CloseHandle.restype = wintypes.BOOL
    _WIN_NTDLL = ctypes.WinDLL("ntdll")
    _WIN_NTDLL.NtCreateFile.argtypes = [
        ctypes.POINTER(wintypes.HANDLE),
        wintypes.ULONG,
        ctypes.POINTER(_WinObjectAttributes),
        ctypes.POINTER(_WinIoStatusBlock),
        ctypes.c_void_p,
        wintypes.ULONG,
        wintypes.ULONG,
        wintypes.ULONG,
        wintypes.ULONG,
        ctypes.c_void_p,
        wintypes.ULONG,
    ]
    _WIN_NTDLL.NtCreateFile.restype = ctypes.c_long
    _WIN_NTDLL.NtSetInformationFile.argtypes = [
        wintypes.HANDLE,
        ctypes.POINTER(_WinIoStatusBlock),
        wintypes.LPVOID,
        wintypes.ULONG,
        ctypes.c_int,
    ]
    _WIN_NTDLL.NtSetInformationFile.restype = ctypes.c_long


EXPECTED_PROVIDER = "openai_compatible"
EXPECTED_MODEL = "mimo-v2.5-pro"
EXPECTED_PROVIDER_HOST = "api.xiaomimimo.com"
EXPECTED_PROVIDER_BASE_URL = "https://api.xiaomimimo.com/v1"
# Provider .env location: overridable via EDUAGENT_PROVIDER_ENV_FILE so the
# acceptance run is not bound to one operator's local absolute path.
_PROVIDER_ENV_OVERRIDE = os.environ.get("EDUAGENT_PROVIDER_ENV_FILE", "").strip()
EXPECTED_PROVIDER_ENV = (
    Path(_PROVIDER_ENV_OVERRIDE).expanduser()
    if _PROVIDER_ENV_OVERRIDE
    else Path(__file__).resolve().parents[1] / ".env"
)
SUPERVISOR_FILE_NAME = "Invoke-PlanningOnlyLiveAcceptance.ps1"
EXPECTED_BRANCH = "codex/handoff-preparation"
ENGINEERING_BASELINE = "e305ba3b9b7e4b38fee5ff80edbd58cfb2fe3217"
OUTER_PHYSICAL_DISPATCH_LIMIT = 4
SCOPE_MAX_PHYSICAL_DISPATCHES = 3
TASK_TIMEOUT_SECONDS = 300
TRANSPORT_TIMEOUT_SECONDS = 180
FIXTURE_SIZE_LIMIT_BYTES = 256 * 1024
DIAGNOSIS_MAX_TOKENS = 1200
PLANNING_MAX_TOKENS = 2200
MAX_SCOPE_COMPLETION_TOKENS = (
    DIAGNOSIS_MAX_TOKENS + 2 * PLANNING_MAX_TOKENS
)
FROZEN_INPUT_PRICE_CNY_PER_MILLION = "1"
FROZEN_OUTPUT_PRICE_CNY_PER_MILLION = "2"
FROZEN_CONTEXT_TOKEN_LIMIT = 1_048_576
FROZEN_APPROVED_COST_LIMIT_CNY = "4.10"
USER_PRIVACY_CANARY = "USER_PRIVATE_CANARY_PLANNING_ACCEPT_6514985_01"
GOAL_PRIVACY_CANARY = "GOAL_PRIVATE_CANARY_PLANNING_ACCEPT_6514985_01"
PROVIDER_ENV_KEYS = frozenset(
    {
        "LLM_PROVIDER",
        "OPENAI_COMPATIBLE_BASE_URL",
        "OPENAI_COMPATIBLE_MODEL",
        "OPENAI_COMPATIBLE_API_KEY",
    }
)
CONFLICTING_ENV_KEYS = frozenset(
    {
        "LLM_BASE_URL",
        "LLM_API_KEY",
        "LLM_MODEL",
        "OLLAMA_BASE_URL",
        "OLLAMA_MODEL",
        "OLLAMA_API_KEY",
        "LLM_TIMEOUT_SECONDS",
        "HTTP_PROXY",
        "HTTPS_PROXY",
        "ALL_PROXY",
        "http_proxy",
        "https_proxy",
        "all_proxy",
        "KNOWLEDGE_BASE_PATH",
    }
)
ARTIFACT_TABLES = (
    "course",
    "course_slide",
    "practice_guide",
    "course_test_item",
    "learning_path",
    "review_report",
    "user_course",
)
EVIDENCE_POINTER_KEYS = frozenset(
    {"_evidence_meta", "_evidence_sidecar_policy", "_evidence_sidecar_meta"}
)
SESSION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,95}$")
GIT_SHA_RE = re.compile(r"^[0-9a-fA-F]{40}$")
SHA256_RE = re.compile(r"^[0-9a-fA-F]{64}$")
FORBIDDEN_AUDIT_PATH_PARTS = frozenset(
    {
        "backup",
        "backups",
        "historical-isolate",
        "historical_isolate",
        "historical isolate",
        "reviews",
        "review-assets",
        "review_assets",
    }
)
SAFE_EXIT_CODES = {
    "ok": 0,
    "preflight_failed": 2,
    "provider_contract_failed": 3,
    "diagnostic_audit_failed": 4,
    "artifact_boundary_failed": 5,
}


class SafeRunnerError(RuntimeError):
    def __init__(self, code: str, *, exit_class: str = "preflight_failed") -> None:
        self.code = code if re.fullmatch(r"[a-z][a-z0-9_]{0,95}", code) else "runner_failed"
        self.exit_class = exit_class if exit_class in SAFE_EXIT_CODES else "preflight_failed"
        super().__init__(self.code)


def _win_close_handle(handle: int | None) -> bool:
    if os.name == "nt" and handle not in {None, ctypes.c_void_p(-1).value}:
        return bool(_WIN_KERNEL32.CloseHandle(handle))
    return True


def _win_information_identity(information: "_WinByHandleFileInformation") -> tuple[int, int]:
    file_index = (int(information.file_index_high) << 32) | int(
        information.file_index_low
    )
    return int(information.volume_serial_number), file_index


def _win_handle_information(handle: int) -> "_WinByHandleFileInformation":
    information = _WinByHandleFileInformation()
    if not _WIN_KERNEL32.GetFileInformationByHandle(
        handle,
        ctypes.byref(information),
    ):
        raise OSError("planning_live_handle_identity_failed")
    return information


def _win_information_matches_type(
    information: "_WinByHandleFileInformation",
    *,
    directory: bool,
) -> bool:
    attributes = int(information.file_attributes)
    return bool(attributes & 0x10) is directory and not bool(attributes & 0x400)


def _win_valid_leaf(value: str) -> bool:
    return bool(
        value
        and value not in {".", ".."}
        and Path(value).name == value
        and all(marker not in value for marker in ("/", "\\", ":", "\x00"))
        and len(value.encode("utf-16-le")) <= 0xFFFC
    )


def _win_open_path_handle(
    path: Path,
    *,
    directory: bool,
    delete_access: bool = False,
) -> tuple[int, tuple[int, int]]:
    desired_access = 0x80 | (0x1 if directory else 0)
    if delete_access:
        desired_access |= 0x10000
    handle = _WIN_KERNEL32.CreateFileW(
        str(path),
        desired_access,
        0x1 | 0x2,
        None,
        3,
        0x00200000 | (0x02000000 if directory else 0),
        None,
    )
    if handle in {None, ctypes.c_void_p(-1).value}:
        raise OSError("planning_live_handle_open_failed")
    try:
        information = _win_handle_information(handle)
        if not _win_information_matches_type(information, directory=directory):
            raise OSError("planning_live_handle_type_failed")
        return int(handle), _win_information_identity(information)
    except BaseException:
        _win_close_handle(handle)
        raise


def _win_open_verified_directory_handle(
    path: Path,
    *,
    expected_identity: tuple[int, int],
    delete_access: bool = False,
) -> int:
    handle: int | None = None
    try:
        handle, identity = _win_open_path_handle(
            path,
            directory=True,
            delete_access=delete_access,
        )
        if identity != expected_identity:
            raise OSError("planning_live_directory_identity_changed")
        return handle
    except BaseException:
        _win_close_handle(handle)
        raise


def _win_open_relative_handle(
    directory_handle: int,
    leaf: str,
    *,
    directory: bool,
    create: bool,
    read_access: bool = False,
    write_access: bool = False,
    delete_access: bool = False,
    prevent_write: bool = False,
    share_delete: bool = False,
    allow_missing: bool = False,
) -> tuple[int, tuple[int, int]] | None:
    if not _win_valid_leaf(leaf):
        raise OSError("planning_live_relative_leaf_invalid")
    encoded_leaf = leaf.encode("utf-16-le")
    name_buffer = ctypes.create_unicode_buffer(leaf)
    unicode_name = _WinUnicodeString(
        length=len(encoded_leaf),
        maximum_length=len(encoded_leaf) + 2,
        buffer=ctypes.cast(name_buffer, wintypes.LPWSTR),
    )
    object_attributes = _WinObjectAttributes(
        length=ctypes.sizeof(_WinObjectAttributes),
        root_directory=directory_handle,
        object_name=ctypes.pointer(unicode_name),
        attributes=0x40 | 0x1000,
        security_descriptor=None,
        security_quality_of_service=None,
    )
    desired_access = 0x80 | 0x00100000
    if directory:
        desired_access |= 0x1
    if read_access:
        desired_access |= 0x1
    if write_access:
        desired_access |= 0x2 | 0x100
    if delete_access:
        desired_access |= 0x10000
    io_status = _WinIoStatusBlock()
    opened = wintypes.HANDLE()
    share_access = 0x1 if prevent_write or (create and not directory) else 0x1 | 0x2
    if share_delete:
        share_access |= 0x4
    status = _WIN_NTDLL.NtCreateFile(
        ctypes.byref(opened),
        desired_access,
        ctypes.byref(object_attributes),
        ctypes.byref(io_status),
        None,
        0x10 if directory else 0x80,
        share_access,
        2 if create else 1,
        0x20 | 0x00200000 | (0x1 if directory else 0x40),
        None,
        0,
    )
    status_code = int(status) & 0xFFFFFFFF
    if status_code != 0:
        _win_close_handle(opened.value)
        if allow_missing and not create and status_code in {
            0xC000000F,
            0xC0000034,
            0xC000003A,
        }:
            return None
        raise OSError("planning_live_relative_open_failed")
    if opened.value in {None, ctypes.c_void_p(-1).value}:
        raise OSError("planning_live_relative_open_failed")
    handle = int(opened.value)
    try:
        if int(io_status.information) != (2 if create else 1):
            raise OSError("planning_live_relative_disposition_failed")
        information = _win_handle_information(handle)
        if not _win_information_matches_type(information, directory=directory):
            raise OSError("planning_live_relative_type_failed")
        return handle, _win_information_identity(information)
    except BaseException:
        if create:
            try:
                _win_request_delete_handle(handle)
            except (OSError, ValueError):
                pass
        _win_close_handle(handle)
        raise


def _win_open_relative_read_stream(
    directory_handle: int,
    leaf: str,
    *,
    share_delete: bool = False,
    delete_access: bool = False,
) -> tuple[Any, tuple[int, int]]:
    native_handle: int | None = None
    descriptor: int | None = None
    try:
        opened = _win_open_relative_handle(
            directory_handle,
            leaf,
            directory=False,
            create=False,
            read_access=True,
            delete_access=delete_access,
            prevent_write=True,
            share_delete=share_delete,
        )
        if opened is None:
            raise OSError("planning_live_relative_read_open_failed")
        native_handle, identity = opened
        descriptor = msvcrt.open_osfhandle(
            native_handle,
            os.O_RDONLY | getattr(os, "O_BINARY", 0),
        )
        native_handle = None
        stream = os.fdopen(descriptor, "rb")
        descriptor = None
        return stream, identity
    except BaseException:
        if descriptor is not None:
            try:
                os.close(descriptor)
            except OSError:
                pass
        else:
            _win_close_handle(native_handle)
        raise


def _win_file_information_fingerprint(
    information: "_WinByHandleFileInformation",
) -> tuple[tuple[int, int], int, int, int]:
    size = (int(information.file_size_high) << 32) | int(
        information.file_size_low
    )
    last_write_time = (int(information.last_write_time_high) << 32) | int(
        information.last_write_time_low
    )
    return (
        _win_information_identity(information),
        size,
        last_write_time,
        int(information.file_attributes),
    )


def _win_request_delete_handle(handle: int) -> bool:
    disposition = _WinFileDispositionInformation(delete_file=1)
    return bool(
        _WIN_KERNEL32.SetFileInformationByHandle(
            handle,
            4,
            ctypes.byref(disposition),
            ctypes.sizeof(disposition),
        )
    )


def _win_rename_handle(
    *,
    handle: int,
    directory_handle: int,
    destination_leaf: str,
) -> bool:
    if not _win_valid_leaf(destination_leaf):
        return False
    encoded_leaf = destination_leaf.encode("utf-16-le")
    size = _WinFileRenameInformation.file_name.offset + len(encoded_leaf)
    buffer = ctypes.create_string_buffer(size)
    information = _WinFileRenameInformation.from_buffer(buffer)
    information.replace_if_exists = 0
    information.root_directory = directory_handle
    information.file_name_length = len(encoded_leaf)
    ctypes.memmove(
        ctypes.addressof(buffer) + _WinFileRenameInformation.file_name.offset,
        encoded_leaf,
        len(encoded_leaf),
    )
    io_status = _WinIoStatusBlock()
    status = _WIN_NTDLL.NtSetInformationFile(
        handle,
        ctypes.byref(io_status),
        buffer,
        size,
        10,
    )
    return (int(status) & 0xFFFFFFFF) == 0


def _win_atomic_write_relative(
    directory_handle: int,
    *,
    destination_leaf: str,
    data: bytes,
    retain_handle: bool = False,
) -> tuple[int, int] | tuple[Any, tuple[int, int]]:
    temporary_leaf = f".{destination_leaf}.tmp"
    native_handle: int | None = None
    descriptor: int | None = None
    stream = None
    created = False
    created_identity: tuple[int, int] | None = None
    try:
        opened = _win_open_relative_handle(
            directory_handle,
            temporary_leaf,
            directory=False,
            create=True,
            write_access=True,
            delete_access=True,
        )
        if opened is None:
            raise OSError("planning_live_relative_create_failed")
        native_handle, created_identity = opened
        created = True
        descriptor = msvcrt.open_osfhandle(
            native_handle,
            os.O_WRONLY | getattr(os, "O_BINARY", 0),
        )
        native_handle = None
        stream = os.fdopen(descriptor, "wb")
        descriptor = None
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
        if not _win_rename_handle(
            handle=msvcrt.get_osfhandle(stream.fileno()),
            directory_handle=directory_handle,
            destination_leaf=destination_leaf,
        ):
            raise OSError("planning_live_relative_rename_failed")
        if created_identity is None:
            raise OSError("planning_live_relative_identity_missing")
        if retain_handle:
            retained_stream = stream
            stream = None
            return retained_stream, created_identity
        stream.close()
        stream = None
        return created_identity
    except BaseException:
        borrowed_handle: int | None = native_handle
        if stream is not None:
            try:
                borrowed_handle = msvcrt.get_osfhandle(stream.fileno())
            except (OSError, ValueError):
                borrowed_handle = None
        elif descriptor is not None:
            try:
                borrowed_handle = msvcrt.get_osfhandle(descriptor)
            except OSError:
                borrowed_handle = None
        if created and borrowed_handle is not None:
            try:
                _win_request_delete_handle(borrowed_handle)
            except (OSError, ValueError):
                pass
        if stream is not None:
            try:
                stream.close()
            except OSError:
                pass
        elif descriptor is not None:
            try:
                os.close(descriptor)
            except OSError:
                pass
        else:
            _win_close_handle(native_handle)
        raise


def canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def parse_provider_env(path: Path) -> dict[str, str]:
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError as exc:
        raise SafeRunnerError("provider_env_unavailable") from exc
    selected: dict[str, str] = {}
    for raw_line in lines:
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        if key not in PROVIDER_ENV_KEYS:
            continue
        if key in selected:
            raise SafeRunnerError("provider_env_duplicate_key")
        selected[key] = value.strip().strip("\"'")
    if set(selected) != PROVIDER_ENV_KEYS or any(not value for value in selected.values()):
        raise SafeRunnerError("provider_env_incomplete")
    return selected


def validate_provider_config(values: Mapping[str, str]) -> None:
    if values.get("LLM_PROVIDER") != EXPECTED_PROVIDER:
        raise SafeRunnerError("provider_mismatch")
    if values.get("OPENAI_COMPATIBLE_MODEL") != EXPECTED_MODEL:
        raise SafeRunnerError("model_mismatch")
    raw_base_url = values.get("OPENAI_COMPATIBLE_BASE_URL", "")
    parsed = urlparse(raw_base_url)
    try:
        port = parsed.port
    except ValueError as exc:
        raise SafeRunnerError("provider_endpoint_mismatch") from exc
    if (
        parsed.scheme != "https"
        or parsed.hostname != EXPECTED_PROVIDER_HOST
        or port not in {None, 443}
        or parsed.username is not None
        or parsed.password is not None
        or parsed.query
        or parsed.fragment
        or parsed.path not in {"", "/"}
        or raw_base_url.rstrip("/") != EXPECTED_PROVIDER_BASE_URL
    ):
        raise SafeRunnerError("provider_endpoint_mismatch")


def _configure_common_environment(
    *,
    database_path: Path,
    knowledge_base_path: Path,
) -> None:
    for key in CONFLICTING_ENV_KEYS:
        os.environ.pop(key, None)
    os.environ.update(
        {
            "DATABASE_URL": f"sqlite:///{database_path.as_posix()}",
            "KNOWLEDGE_BASE_PATH": str(knowledge_base_path),
            "ENABLE_RAG_DEMO_SEED": "false",
            "LLM_MAX_ATTEMPTS": "1",
            "LLM_RETRY_BASE_SECONDS": "0",
            "LLM_RETRY_MAX_SECONDS": "0",
            "LLM_RETRY_AFTER_MAX_SECONDS": "0",
            "LLM_RETRY_JITTER_SECONDS": "0",
            "LLM_TASK_MAX_PROVIDER_REQUESTS": str(SCOPE_MAX_PHYSICAL_DISPATCHES),
            "LLM_TASK_MAX_SECONDS": str(TASK_TIMEOUT_SECONDS),
            "LLM_TASK_MAX_MODEL_REPAIRS": "1",
            "LLM_STRUCTURED_MAX_MODEL_REPAIRS": "1",
            "LLM_STRUCTURED_MAX_LOCAL_REPAIRS": "1",
            "LLM_TIMEOUT": str(TRANSPORT_TIMEOUT_SECONDS),
            "LLM_MAX_TOKENS": "4096",
            "LLM_TEMPERATURE": "0.1",
            "LLM_STREAM": "false",
        }
    )


def configure_setup_environment(
    *,
    database_path: Path,
    knowledge_base_path: Path,
) -> None:
    """Create acceptance inputs while every real Provider route is disabled."""

    _configure_common_environment(
        database_path=database_path,
        knowledge_base_path=knowledge_base_path,
    )
    os.environ.update(
        {
            "LLM_PROVIDER": "none",
            "OPENAI_COMPATIBLE_BASE_URL": "",
            "OPENAI_COMPATIBLE_MODEL": "",
            "OPENAI_COMPATIBLE_API_KEY": "",
            "PLANNING_DIAGNOSTIC_OBSERVABILITY_ALLOWED": "false",
        }
    )


def configure_live_diagnostic_environment(
    *,
    provider_values: Mapping[str, str],
    database_path: Path,
    knowledge_base_path: Path,
) -> None:
    """Enable the frozen Provider only for the explicitly scoped diagnostic call."""

    _configure_common_environment(
        database_path=database_path,
        knowledge_base_path=knowledge_base_path,
    )
    for key in PROVIDER_ENV_KEYS:
        os.environ[key] = provider_values[key]
    os.environ["PLANNING_DIAGNOSTIC_OBSERVABILITY_ALLOWED"] = "true"


def _decimal(value: str, *, code: str) -> Decimal:
    try:
        result = Decimal(value)
    except InvalidOperation as exc:
        raise SafeRunnerError(code) from exc
    if not result.is_finite() or result < 0:
        raise SafeRunnerError(code)
    return result


def approved_cost_bound(
    *,
    input_price_cny_per_million: str,
    output_price_cny_per_million: str,
    context_token_limit: int,
    approved_cost_limit_cny: str,
) -> dict[str, str | int]:
    input_price = _decimal(input_price_cny_per_million, code="input_price_invalid")
    output_price = _decimal(output_price_cny_per_million, code="output_price_invalid")
    approved_limit = _decimal(approved_cost_limit_cny, code="cost_limit_invalid")
    if (
        input_price != Decimal(FROZEN_INPUT_PRICE_CNY_PER_MILLION)
        or output_price != Decimal(FROZEN_OUTPUT_PRICE_CNY_PER_MILLION)
        or context_token_limit != FROZEN_CONTEXT_TOKEN_LIMIT
        or approved_limit != Decimal(FROZEN_APPROVED_COST_LIMIT_CNY)
    ):
        raise SafeRunnerError("cost_contract_mismatch")
    million = Decimal(1_000_000)
    worst_case = (
        Decimal(SCOPE_MAX_PHYSICAL_DISPATCHES * context_token_limit)
        * input_price
        / million
        + Decimal(MAX_SCOPE_COMPLETION_TOKENS) * output_price / million
    )
    if worst_case > approved_limit:
        raise SafeRunnerError("approved_cost_bound_exceeded")
    return {
        "input_price_cny_per_million": format(input_price, "f"),
        "output_price_cny_per_million": format(output_price, "f"),
        "context_token_limit": context_token_limit,
        "approved_cost_limit_cny": format(approved_limit, "f"),
        "worst_case_cost_cny": format(worst_case.quantize(Decimal("0.000001")), "f"),
    }


def _is_reparse_point(path: Path) -> bool:
    try:
        value = path.lstat()
    except OSError as exc:
        raise SafeRunnerError("path_validation_failed") from exc
    attributes = getattr(value, "st_file_attributes", 0)
    return path.is_symlink() or bool(
        attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    )


def _assert_no_reparse_in_existing_tree(
    root: Path,
    *,
    include_descendants: bool = False,
) -> None:
    current = root
    for candidate in (current, *current.parents):
        if candidate.exists() and _is_reparse_point(candidate):
            raise SafeRunnerError("path_reparse_point_forbidden")
    if include_descendants:
        try:
            descendants = root.rglob("*") if root.is_dir() else ()
            for descendant in descendants:
                if _is_reparse_point(descendant):
                    raise SafeRunnerError("path_reparse_point_forbidden")
        except OSError as exc:
            raise SafeRunnerError("path_validation_failed") from exc


def validate_existing_path(path: Path, *, expect_directory: bool) -> Path:
    if not path.is_absolute() or str(path).startswith("\\\\"):
        raise SafeRunnerError("path_not_absolute_local")
    try:
        resolved = path.resolve(strict=True)
    except OSError as exc:
        raise SafeRunnerError("path_unavailable") from exc
    if resolved != path.absolute():
        raise SafeRunnerError("path_resolution_mismatch")
    if _is_reparse_point(resolved):
        raise SafeRunnerError("path_reparse_point_forbidden")
    _assert_no_reparse_in_existing_tree(resolved)
    if expect_directory != resolved.is_dir():
        raise SafeRunnerError("path_type_mismatch")
    return resolved


def _directory_identity(path: Path) -> tuple[int, int]:
    if os.name == "nt":
        handle: int | None = None
        try:
            handle, identity = _win_open_path_handle(path, directory=True)
            return identity
        except OSError as exc:
            raise SafeRunnerError("audit_directory_identity_unavailable") from exc
        finally:
            _win_close_handle(handle)
    try:
        value = path.stat()
    except OSError as exc:
        raise SafeRunnerError("audit_directory_identity_unavailable") from exc
    return value.st_dev, value.st_ino


def _revalidate_approved_audit_parent(
    audit_parent: Path,
    expected_identity: tuple[int, int],
) -> Path:
    resolved = validate_existing_path(audit_parent, expect_directory=True)
    _assert_no_reparse_in_existing_tree(resolved)
    if _directory_identity(resolved) != expected_identity:
        raise SafeRunnerError("approved_audit_parent_identity_changed")
    return resolved


def _revalidate_guarded_audit_directory(
    path: Path,
    *,
    audit_parent: Path,
    audit_parent_identity: tuple[int, int],
    directory_identity: tuple[int, int],
) -> Path:
    resolved_parent = _revalidate_approved_audit_parent(
        audit_parent,
        audit_parent_identity,
    )
    resolved = validate_existing_path(path, expect_directory=True)
    if resolved.parent != resolved_parent or _directory_identity(resolved) != directory_identity:
        raise SafeRunnerError("audit_directory_identity_changed")
    return resolved


def validate_git_baseline(
    worktree: Path,
    expected_head: str,
    expected_runner_sha256: str,
) -> None:
    if GIT_SHA_RE.fullmatch(expected_head) is None:
        raise SafeRunnerError("expected_head_invalid")
    try:
        actual_head = subprocess.run(
            ["git", "-C", str(worktree), "rev-parse", "HEAD"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "-C", str(worktree), "status", "--porcelain"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        branch = subprocess.run(
            ["git", "-C", str(worktree), "branch", "--show-current"],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        baseline_check = subprocess.run(
            [
                "git",
                "-C",
                str(worktree),
                "merge-base",
                "--is-ancestor",
                ENGINEERING_BASELINE,
                expected_head,
            ],
            check=False,
            capture_output=True,
            text=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise SafeRunnerError("git_preflight_failed") from exc
    if actual_head != expected_head:
        raise SafeRunnerError("head_mismatch")
    if dirty:
        raise SafeRunnerError("worktree_dirty")
    if branch != EXPECTED_BRANCH:
        raise SafeRunnerError("branch_mismatch")
    if baseline_check.returncode != 0:
        raise SafeRunnerError("engineering_baseline_mismatch")
    if SHA256_RE.fullmatch(expected_runner_sha256 or "") is None:
        raise SafeRunnerError("expected_runner_sha_invalid")
    actual_runner_sha = sha256_bytes(Path(__file__).resolve().read_bytes())
    if actual_runner_sha.lower() != expected_runner_sha256.lower():
        raise SafeRunnerError("runner_hash_mismatch")


def validate_runtime_identity(
    *,
    worktree: Path,
    expected_supervisor_sha256: str,
    expected_python_sha256: str,
) -> dict[str, str]:
    if (
        SHA256_RE.fullmatch(expected_supervisor_sha256 or "") is None
        or SHA256_RE.fullmatch(expected_python_sha256 or "") is None
    ):
        raise SafeRunnerError("runtime_hash_invalid")
    supervisor_path = (
        worktree / "backend" / "scripts" / SUPERVISOR_FILE_NAME
    ).resolve(strict=True)
    supervisor_sha = sha256_bytes(supervisor_path.read_bytes())
    python_sha = sha256_bytes(Path(sys.executable).resolve(strict=True).read_bytes())
    if supervisor_sha.lower() != expected_supervisor_sha256.lower():
        raise SafeRunnerError("supervisor_hash_mismatch")
    if python_sha.lower() != expected_python_sha256.lower():
        raise SafeRunnerError("python_hash_mismatch")
    return {
        "supervisor_sha256": supervisor_sha,
        "python_executable_sha256": python_sha,
        "python_version": sys.version.split()[0],
    }


def prepare_approved_python_path(worktree: Path) -> Path:
    expected_runner = (
        worktree / "backend" / "scripts" / "planning_only_live_acceptance.py"
    ).resolve(strict=True)
    if Path(__file__).resolve(strict=True) != expected_runner:
        raise SafeRunnerError("runner_source_mismatch")
    if any(name == "app" or name.startswith("app.") for name in sys.modules):
        raise SafeRunnerError("application_module_preloaded")
    backend_dir = (worktree / "backend").resolve(strict=True)
    retained: list[str] = []
    for entry in sys.path:
        try:
            if Path(entry or os.curdir).resolve(strict=False) == backend_dir:
                continue
        except OSError:
            pass
        retained.append(entry)
    sys.path[:] = [str(backend_dir), *retained]
    return backend_dir


def validate_runtime_paths(
    *,
    worktree: Path,
    database_path: Path,
    temporary_audit: Path,
    final_audit: Path,
    session_id: str,
) -> None:
    resolved_worktree = validate_existing_path(worktree, expect_directory=True)
    resolved_database = validate_existing_path(database_path, expect_directory=False)
    resolved_temporary_audit = validate_existing_path(
        temporary_audit,
        expect_directory=True,
    )
    if final_audit.exists() or final_audit.is_symlink():
        raise SafeRunnerError("final_audit_already_exists")
    if not final_audit.is_absolute() or str(final_audit).startswith("\\\\"):
        raise SafeRunnerError("final_audit_path_invalid")
    validate_existing_path(final_audit.parent, expect_directory=True)
    session_root = resolved_temporary_audit.parent
    if (
        session_root.name != session_id
        or final_audit.name != session_id
        or resolved_temporary_audit != session_root / "audit"
        or resolved_database != session_root / "database" / "runtime.sqlite3"
    ):
        raise SafeRunnerError("session_path_identity_mismatch")
    if resolved_database.parent != session_root / "database":
        raise SafeRunnerError("database_session_scope_mismatch")
    if resolved_worktree == session_root or resolved_worktree in session_root.parents:
        raise SafeRunnerError("session_root_inside_repository")
    if session_root == resolved_worktree or session_root in resolved_worktree.parents:
        raise SafeRunnerError("repository_inside_session_root")
    validate_existing_path(session_root, expect_directory=True)
    _assert_no_reparse_in_existing_tree(session_root, include_descendants=True)
    expected_temporary_parent = (Path.home() / ".codex" / "tmp").resolve(strict=True)
    expected_audit_parent = (Path.home() / ".codex" / "audits").resolve(strict=True)
    if session_root.parent != expected_temporary_parent:
        raise SafeRunnerError("session_root_parent_forbidden")
    if final_audit.parent.resolve(strict=True) != expected_audit_parent:
        raise SafeRunnerError("final_audit_parent_forbidden")
    if any(
        part.casefold() in FORBIDDEN_AUDIT_PATH_PARTS
        for part in (*session_root.parts, *final_audit.parts)
    ):
        raise SafeRunnerError("audit_path_forbidden")


def knowledge_base_identity(root: Path) -> dict[str, Any]:
    resolved_root = validate_existing_path(root, expect_directory=True)
    _assert_no_reparse_in_existing_tree(resolved_root, include_descendants=True)
    entries: list[dict[str, str]] = []
    markdown_hashes: list[dict[str, str]] = []
    for path in sorted(resolved_root.rglob("*"), key=lambda item: item.as_posix()):
        if not path.is_file() or path.is_symlink():
            continue
        relative = path.relative_to(resolved_root).as_posix()
        digest = sha256_bytes(path.read_bytes())
        entry = {"path": relative, "sha256": digest}
        entries.append(entry)
        if path.suffix.casefold() in {".md", ".markdown"}:
            markdown_hashes.append(entry)
    if not entries or not markdown_hashes:
        raise SafeRunnerError("knowledge_base_identity_unavailable")
    return {
        "file_count": len(entries),
        "markdown_file_count": len(markdown_hashes),
        "manifest_sha256": sha256_bytes(canonical_json_bytes(entries)),
        "markdown_manifest_sha256": sha256_bytes(
            canonical_json_bytes(markdown_hashes)
        ),
    }


def grounding_privacy_canary(root: Path) -> str:
    for path in sorted(root.rglob("*.md"), key=lambda item: item.as_posix()):
        try:
            text_value = path.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            continue
        for line in text_value.splitlines():
            candidate = line.strip()
            if len(candidate) >= 48:
                return candidate[:96]
    raise SafeRunnerError("grounding_privacy_canary_unavailable")


def _expected_database_head(*, backend_dir: Path) -> tuple[str, ...]:
    try:
        from alembic.config import Config
        from alembic.script import ScriptDirectory

        alembic_config = Config(str(backend_dir / "alembic.ini"))
        alembic_config.set_main_option("script_location", str(backend_dir / "alembic"))
        expected_heads = tuple(ScriptDirectory.from_config(alembic_config).get_heads())
    except BaseException as exc:
        raise SafeRunnerError("alembic_head_unavailable") from exc
    if len(expected_heads) != 1:
        raise SafeRunnerError("alembic_head_ambiguous")
    return expected_heads


def _database_is_at_approved_head(
    database_path: Path,
    *,
    backend_dir: Path,
) -> None:
    expected_heads = _expected_database_head(backend_dir=backend_dir)
    connection = sqlite3.connect(f"file:{database_path.as_posix()}?mode=ro", uri=True)
    try:
        connection.execute("PRAGMA query_only = ON")
        versions = tuple(
            str(row[0])
            for row in connection.execute("SELECT version_num FROM alembic_version").fetchall()
        )
        if versions != expected_heads:
            raise SafeRunnerError("database_not_migrated")
    except sqlite3.Error as exc:
        raise SafeRunnerError("database_schema_invalid") from exc
    finally:
        connection.close()


def _database_is_migrated_and_empty(
    database_path: Path,
    *,
    backend_dir: Path,
) -> None:
    _database_is_at_approved_head(database_path, backend_dir=backend_dir)
    connection = sqlite3.connect(f"file:{database_path.as_posix()}?mode=ro", uri=True)
    try:
        connection.execute("PRAGMA query_only = ON")
        tables = tuple(
            str(row[0])
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table' "
                "AND name NOT LIKE 'sqlite_%' AND name <> 'alembic_version'"
            ).fetchall()
        )
        if not tables:
            raise SafeRunnerError("database_schema_invalid")
        for table in tables:
            quoted_table = table.replace('"', '""')
            count = connection.execute(
                f'SELECT COUNT(*) FROM "{quoted_table}"'
            ).fetchone()[0]
            if count != 0:
                raise SafeRunnerError("database_not_empty")
    except sqlite3.Error as exc:
        raise SafeRunnerError("database_schema_invalid") from exc
    finally:
        connection.close()


def _create_acceptance_task() -> tuple[int, tuple[str, ...]]:
    from app.db.session import SessionLocal
    from app.models.generation import LearningGoal
    from app.models.profile import LearnerProfile, QuestionnaireAnswer
    from app.models.user import UserAccount
    from app.services import generation_service

    user_canary = USER_PRIVACY_CANARY
    goal_canary = GOAL_PRIVACY_CANARY
    with SessionLocal() as db:
        user = UserAccount(
            username="planning-accept-6514985-01",
            password_hash="disabled-acceptance-login",
            nickname="planning acceptance",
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
            raw_input=f"Build a deployable RAG service with Python and FastAPI. {goal_canary}",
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
        return int(created["task_id"]), (user_canary, goal_canary)


def assert_setup_boundary(database_path: Path, *, task_id: int) -> None:
    """Prove that task creation itself performed no generation or Provider work."""

    connection = sqlite3.connect(f"file:{database_path.as_posix()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA query_only = ON")
        task = connection.execute(
            "SELECT status,result_course_id,generation_options "
            "FROM generation_task WHERE id=?",
            (task_id,),
        ).fetchone()
        if task is None or task["status"] != "created" or task["result_course_id"] is not None:
            raise SafeRunnerError("setup_task_state_invalid")
        try:
            options = json.loads(task["generation_options"] or "{}")
        except json.JSONDecodeError as exc:
            raise SafeRunnerError("setup_task_options_invalid") from exc
        if not isinstance(options, dict) or EVIDENCE_POINTER_KEYS.intersection(options):
            raise SafeRunnerError("setup_task_options_invalid")
        agent_log_count = int(
            connection.execute(
                "SELECT COUNT(*) FROM agent_log WHERE task_id=?",
                (task_id,),
            ).fetchone()[0]
        )
        artifact_count = sum(
            int(connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
            for table in ARTIFACT_TABLES
        )
        if agent_log_count != 0 or artifact_count != 0:
            raise SafeRunnerError("setup_boundary_not_empty")
    except sqlite3.Error as exc:
        raise SafeRunnerError("setup_boundary_audit_failed") from exc
    finally:
        connection.close()


def validate_application_origins(worktree: Path, modules: Sequence[Any]) -> None:
    backend_dir = (worktree / "backend").resolve(strict=True)
    for module in modules:
        raw_path = getattr(module, "__file__", None)
        if not raw_path:
            raise SafeRunnerError("application_module_origin_missing")
        try:
            module_path = Path(raw_path).resolve(strict=True)
        except OSError as exc:
            raise SafeRunnerError("application_module_origin_invalid") from exc
        if module_path != backend_dir and backend_dir not in module_path.parents:
            raise SafeRunnerError("application_module_origin_mismatch")
    for name, module in tuple(sys.modules.items()):
        if name != "app" and not name.startswith("app."):
            continue
        raw_path = getattr(module, "__file__", None)
        if raw_path is None:
            continue
        try:
            module_path = Path(raw_path).resolve(strict=True)
        except OSError as exc:
            raise SafeRunnerError("application_module_origin_invalid") from exc
        if module_path != backend_dir and backend_dir not in module_path.parents:
            raise SafeRunnerError("application_module_origin_mismatch")


def _execute_diagnostic(
    *,
    task_id: int,
    session_id: str,
    temporary_audit: Path,
) -> tuple[dict[str, Any], Path]:
    from app.agents import mock_orchestrator
    from app.core.config import get_settings
    from app.db.session import SessionLocal
    from app.services.planning_diagnostic_observability import PlanningDiagnosticSession

    settings = get_settings()
    if (
        settings.llm_provider != EXPECTED_PROVIDER
        or settings.llm_model != EXPECTED_MODEL
        or settings.llm_base_url != EXPECTED_PROVIDER_BASE_URL
        or settings.openai_compatible_base_url != EXPECTED_PROVIDER_BASE_URL
        or settings.openai_compatible_model != EXPECTED_MODEL
        or not settings.llm_api_key
        or settings.llm_api_key != settings.openai_compatible_api_key
        or settings.enable_rag_demo_seed
        or not settings.planning_diagnostic_observability_allowed
        or settings.llm_max_attempts != 1
        or settings.llm_retry_base_seconds != 0
        or settings.llm_retry_max_seconds != 0
        or settings.llm_retry_after_max_seconds != 0
        or settings.llm_retry_jitter_seconds != 0
        or settings.llm_task_max_provider_requests != SCOPE_MAX_PHYSICAL_DISPATCHES
        or settings.llm_task_max_seconds != TASK_TIMEOUT_SECONDS
        or settings.llm_task_max_model_repairs != 1
        or settings.llm_structured_max_model_repairs != 1
        or settings.llm_structured_max_local_repairs != 1
        or settings.llm_timeout_seconds != TRANSPORT_TIMEOUT_SECONDS
        or settings.llm_max_tokens != 4096
        or settings.llm_temperature != 0.1
        or settings.llm_stream is not False
    ):
        raise SafeRunnerError("effective_settings_mismatch")
    session = PlanningDiagnosticSession.create(
        feature_allowed=settings.planning_diagnostic_observability_allowed,
        diagnostic_session_id=session_id,
        task_id=task_id,
        output_directory=temporary_audit,
        task_timeout_seconds=TASK_TIMEOUT_SECONDS,
        planning_structure_only=True,
    )
    with SessionLocal() as db:
        task, fixture_path = mock_orchestrator.run_planning_diagnostic_task(
            db,
            task_id=task_id,
            diagnostic_session=session,
        )
        task_result = {
            "task_id": task.id,
            "status": task.status,
            "error_code": task.error_message or "",
            "result_course_id": task.result_course_id,
        }
    return task_result, fixture_path


def _validate_fixture_bytes(data: bytes) -> tuple[dict[str, Any], str, int]:
    from app.schemas.planning_diagnostic import PlanningDiagnosticFixture
    from app.services.canonical_hash_service import canonical_sha256

    if len(data) > FIXTURE_SIZE_LIMIT_BYTES:
        raise SafeRunnerError("fixture_too_large", exit_class="diagnostic_audit_failed")
    try:
        payload = json.loads(data.decode("utf-8"))
        fixture = PlanningDiagnosticFixture.model_validate(payload)
    except (UnicodeError, ValueError) as exc:
        raise SafeRunnerError("fixture_schema_invalid", exit_class="diagnostic_audit_failed") from exc
    validated_payload = fixture.model_dump(mode="json")
    if data != canonical_json_bytes(validated_payload):
        raise SafeRunnerError(
            "fixture_not_canonical",
            exit_class="diagnostic_audit_failed",
        )
    canonical_payload = dict(validated_payload)
    embedded_hash = canonical_payload.pop("fixture_sha256")
    if embedded_hash != canonical_sha256(canonical_payload):
        raise SafeRunnerError("fixture_embedded_hash_mismatch", exit_class="diagnostic_audit_failed")
    return validated_payload, sha256_bytes(data), len(data)


def validate_fixture(path: Path) -> tuple[dict[str, Any], bytes, str, int]:
    try:
        data = path.read_bytes()
    except OSError as exc:
        raise SafeRunnerError("fixture_unavailable", exit_class="diagnostic_audit_failed") from exc
    fixture, file_sha, size = _validate_fixture_bytes(data)
    return fixture, data, file_sha, size


def audit_database(database_path: Path, *, task_id: int) -> dict[str, Any]:
    connection = sqlite3.connect(f"file:{database_path.as_posix()}?mode=ro", uri=True)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA query_only = ON")
        counts = {
            table: int(connection.execute(f'SELECT COUNT(*) FROM "{table}"').fetchone()[0])
            for table in ARTIFACT_TABLES
        }
        counts["evidence_sidecar"] = int(
            connection.execute(
                "SELECT COUNT(*) FROM agent_log WHERE task_id=? AND agent_key='evidence_sidecar'",
                (task_id,),
            ).fetchone()[0]
        )
        task = connection.execute(
            "SELECT status,error_message,result_course_id,generation_options "
            "FROM generation_task WHERE id=?",
            (task_id,),
        ).fetchone()
        if task is None:
            raise SafeRunnerError("task_missing", exit_class="artifact_boundary_failed")
        options = json.loads(task["generation_options"] or "{}")
        if not isinstance(options, dict):
            raise SafeRunnerError(
                "task_options_invalid",
                exit_class="artifact_boundary_failed",
            )
        task_meta = options.get("_task_meta")
        if task_meta is not None and not isinstance(task_meta, dict):
            raise SafeRunnerError(
                "task_options_invalid",
                exit_class="artifact_boundary_failed",
            )
        forbidden_task_meta = {
            "resource_contract_version",
            "quality_gate_version",
            *EVIDENCE_POINTER_KEYS,
        }
        if (
            any(counts.values())
            or task["result_course_id"] is not None
            or EVIDENCE_POINTER_KEYS.intersection(options)
            or (
                isinstance(task_meta, dict)
                and forbidden_task_meta.intersection(task_meta)
            )
        ):
            raise SafeRunnerError("artifact_boundary_failed", exit_class="artifact_boundary_failed")
        logs = connection.execute(
            "SELECT agent_key,status,input_data,output_data,summary,error_message "
            "FROM agent_log WHERE task_id=? ORDER BY id",
            (task_id,),
        ).fetchall()
        planning_meta: dict[str, Any] = {}
        agent_totals = {"attempt_count": 0, "retry_count": 0, "repair_count": 0}
        stage_totals: dict[str, dict[str, int]] = {}
        stage_records: dict[str, dict[str, Any]] = {}
        local_stage_records: dict[str, dict[str, Any]] = {}
        expected_log_order = (
            "target_recognition",
            "diagnosis",
            "retrieval",
            "planning",
        )
        actual_log_order = tuple(str(row["agent_key"] or "") for row in logs)
        if (
            len(actual_log_order) < 2
            or len(actual_log_order) > len(expected_log_order)
            or actual_log_order != expected_log_order[: len(actual_log_order)]
        ):
            raise SafeRunnerError(
                "agent_log_contract_invalid",
                exit_class="diagnostic_audit_failed",
            )
        if len(actual_log_order) < len(expected_log_order) and (
            str(task["status"] or "") not in {"failed", "cancelled"}
            or str(logs[-1]["status"] or "") not in {"failed", "cancelled"}
        ):
            raise SafeRunnerError(
                "agent_log_contract_invalid",
                exit_class="diagnostic_audit_failed",
            )
        for index, row in enumerate(logs):
            stage_key = str(row["agent_key"] or "")
            if stage_key != expected_log_order[index] or not row["output_data"]:
                raise SafeRunnerError(
                    "agent_log_contract_invalid",
                    exit_class="diagnostic_audit_failed",
                )
            try:
                value = json.loads(row["output_data"])
            except json.JSONDecodeError as exc:
                raise SafeRunnerError(
                    "agent_log_contract_invalid",
                    exit_class="diagnostic_audit_failed",
                ) from exc
            meta = value.get("_agent_meta") if isinstance(value, dict) else None
            if not isinstance(meta, dict):
                raise SafeRunnerError(
                    "agent_log_contract_invalid",
                    exit_class="diagnostic_audit_failed",
                )
            stage_count = {
                key: (
                    meta.get(key)
                    if isinstance(meta.get(key), int)
                    and not isinstance(meta.get(key), bool)
                    and meta.get(key) >= 0
                    else -1
                )
                for key in agent_totals
            }
            if any(value < 0 for value in stage_count.values()):
                raise SafeRunnerError(
                    "agent_log_counts_invalid",
                    exit_class="diagnostic_audit_failed",
                )
            record = {
                "status": row["status"],
                "error_code": row["error_message"] or "",
                **{
                    key: meta.get(key)
                    for key in (
                        "source",
                        "fallback_used",
                        "fallback_reason",
                        "model_provider",
                        "model_name",
                        "attempt_count",
                        "retry_count",
                        "repair_count",
                        "output_complete",
                        "contributes_to_result",
                        "synthetic_trace",
                        "execution_mode",
                    )
                },
            }
            if stage_key in {"target_recognition", "retrieval"}:
                expected_local_record = {
                    "status": "success",
                    "error_code": "",
                    "source": "deterministic",
                    "fallback_used": False,
                    "fallback_reason": "",
                    "model_provider": "",
                    "model_name": "",
                    "attempt_count": 0,
                    "retry_count": 0,
                    "repair_count": 0,
                    "output_complete": True,
                    "contributes_to_result": False,
                    "synthetic_trace": False,
                    "execution_mode": "live",
                }
                if record != expected_local_record:
                    raise SafeRunnerError(
                        "agent_log_contract_invalid",
                        exit_class="diagnostic_audit_failed",
                    )
                local_stage_records[stage_key] = record
                continue
            stage_totals[stage_key] = stage_count
            for key, count in stage_count.items():
                agent_totals[key] += count
            if stage_key in stage_records:
                raise SafeRunnerError(
                    "agent_log_stage_duplicate",
                    exit_class="diagnostic_audit_failed",
                )
            stage_records[stage_key] = record
            if stage_key == "planning":
                planning_meta = {
                    key: meta.get(key)
                    for key in (
                        "source",
                        "fallback_used",
                        "fallback_reason",
                        "attempt_count",
                        "retry_count",
                        "repair_count",
                        "output_complete",
                        "contributes_to_result",
                    )
                }
        expected_provider_stages = {
            stage_key
            for stage_key in actual_log_order
            if stage_key in {"diagnosis", "planning"}
        }
        if (
            set(stage_records) != expected_provider_stages
            or "diagnosis" not in stage_records
        ):
            raise SafeRunnerError(
                "agent_log_contract_invalid",
                exit_class="diagnostic_audit_failed",
            )
        persisted_log_text = "".join(
            str(row[key] or "")
            for row in logs
            for key in ("input_data", "output_data", "summary", "error_message")
        )
        return {
            "artifact_counts": counts,
            "planning_meta": planning_meta,
            "agent_totals": agent_totals,
            "stage_totals": stage_totals,
            "stage_records": stage_records,
            "local_stage_records": local_stage_records,
            "task_persistence": {
                "status": task["status"],
                "error_code": task["error_message"] or "",
                "result_course_id": task["result_course_id"],
                "evidence_pointer_present": False,
            },
            "persisted_log_text": persisted_log_text,
        }
    except (sqlite3.Error, json.JSONDecodeError) as exc:
        raise SafeRunnerError("database_audit_failed", exit_class="artifact_boundary_failed") from exc
    finally:
        connection.close()


def _is_empty_transport_truncation(call: Mapping[str, Any]) -> bool:
    return bool(
        call.get("response_length_bytes") == 0
        and call.get("raw_response_sha256") == hashlib.sha256(b"").hexdigest()
        and call.get("finish_reason") in {"length", "max_tokens"}
        and call.get("suspected_truncation") is True
        and call.get("json_status") == "not_observed"
        and call.get("schema_status") == "not_observed"
        and call.get("validation_error_count") == 0
        and call.get("validation_errors") == []
        and call.get("extracted_sha256") is None
        and call.get("normalized_sha256") is None
        and call.get("structure_sha256") is None
        and call.get("fence_detected") is False
        and call.get("prose_detected") is False
    )


def acceptance_result(
    *,
    task: Mapping[str, Any],
    fixture: Mapping[str, Any],
    database_audit: Mapping[str, Any],
    expected_task_id: int,
    expected_session_id: str,
) -> tuple[str, list[str]]:
    issues: list[str] = []
    calls = fixture.get("calls") if isinstance(fixture.get("calls"), list) else []
    expected_prefix = [
        ("profile_diagnosis", "initial"),
        ("phase4.planning.structure.v1", "initial"),
    ]
    actual = [
        (str(call.get("generation_unit_id")), str(call.get("invocation_kind")))
        for call in calls
        if isinstance(call, Mapping)
    ]
    error_code = str(task.get("error_code") or "")
    result = "FAIL"
    structure_fallback_observed = (
        error_code == "planning_diagnostic_structure_fallback_observed"
    )
    repaired_sequence = [
        *expected_prefix,
        ("phase4.planning.structure.v1", "repair"),
    ]
    fallback_repair_observed = (
        structure_fallback_observed and actual == repaired_sequence
    )
    if error_code == "planning_diagnostic_failure_not_reproduced":
        result = "PASS_CLEAN"
        expected = expected_prefix
    elif error_code == "planning_diagnostic_structure_repair_accepted":
        result = "PASS_REPAIRED"
        expected = repaired_sequence
    elif structure_fallback_observed:
        expected = (
            actual
            if actual == expected_prefix or actual == repaired_sequence
            else expected_prefix
        )
        issues.append("planning_structure_not_accepted")
    else:
        expected = actual
        issues.append("planning_structure_not_accepted")
    if actual != expected:
        issues.append("generation_unit_sequence_mismatch")
    count = len(calls)
    fixture_contract = {
        "schema_version": "planning.diagnostic.v1",
        "diagnostic_session_id": expected_session_id,
        "task_id": expected_task_id,
        "status": "not_reproduced" if result.startswith("PASS") else "failed",
        "physical_dispatch_limit": OUTER_PHYSICAL_DISPATCH_LIMIT,
        "diagnosis_dispatch_limit": 1,
        "transport_retry_limit": 0,
        "sdk_retry_disabled": True,
        "task_timeout_seconds": TASK_TIMEOUT_SECONDS,
        "fixture_size_limit_bytes": FIXTURE_SIZE_LIMIT_BYTES,
        "course_artifact_count": 0,
        "sidecar_artifact_count": 0,
        "reconciliation_status": "balanced",
    }
    if any(fixture.get(key) != value for key, value in fixture_contract.items()):
        issues.append("fixture_contract_mismatch")
    for key in (
        "physical_dispatch_count",
        "budget_provider_request_count",
        "agent_log_attempt_count",
        "transport_dispatch_count",
    ):
        if fixture.get(key) != count:
            issues.append("dispatch_reconciliation_mismatch")
            break
    if count > SCOPE_MAX_PHYSICAL_DISPATCHES:
        issues.append("scope_dispatch_limit_exceeded")
    if fixture.get("reconciliation_status") != "balanced":
        issues.append("fixture_not_balanced")
    if (
        task.get("task_id") != expected_task_id
        or task.get("status") != "failed"
        or task.get("result_course_id") is not None
    ):
        issues.append("task_terminal_state_invalid")

    expected_parameters = {
        ("profile_diagnosis", "initial"): {
            "temperature": 0.1,
            "max_tokens": DIAGNOSIS_MAX_TOKENS,
            "stream": False,
            "response_format": "json_object",
        },
        ("phase4.planning.structure.v1", "initial"): {
            "temperature": 0.1,
            "max_tokens": PLANNING_MAX_TOKENS,
            "stream": False,
            "response_format": "json_object",
            "thinking": "disabled",
        },
        ("phase4.planning.structure.v1", "repair"): {
            "temperature": 0,
            "max_tokens": PLANNING_MAX_TOKENS,
            "stream": False,
            "response_format": "json_object",
            "thinking": "disabled",
        },
    }
    request_hashes: list[str] = []
    for index, call in enumerate(calls, start=1):
        if not isinstance(call, Mapping):
            issues.append("call_contract_mismatch")
            continue
        identity = (
            str(call.get("generation_unit_id")),
            str(call.get("invocation_kind")),
        )
        request_sha = str(call.get("request_sha256") or "")
        raw_sha = str(call.get("raw_response_sha256") or "")
        content_lengths = call.get("message_content_lengths")
        empty_transport_truncation = _is_empty_transport_truncation(call)
        if (
            call.get("invocation_sequence") != index
            or call.get("provider") != EXPECTED_PROVIDER
            or call.get("model") != EXPECTED_MODEL
            or call.get("message_roles") != ["system", "user"]
            or not isinstance(content_lengths, list)
            or len(content_lengths) != 2
            or any(
                not isinstance(value, int)
                or isinstance(value, bool)
                or value <= 0
                for value in content_lengths
            )
            or call.get("request_parameters") != expected_parameters.get(identity)
            or SHA256_RE.fullmatch(request_sha) is None
            or SHA256_RE.fullmatch(raw_sha) is None
            or not isinstance(call.get("response_length_bytes"), int)
            or isinstance(call.get("response_length_bytes"), bool)
            or (
                call.get("response_length_bytes") <= 0
                and not empty_transport_truncation
            )
            or call.get("finish_reason") is None
        ):
            issues.append("call_contract_mismatch")
        request_hashes.append(request_sha)
        if call.get("invocation_kind") == "initial" and call.get(
            "structure_changed_from_previous"
        ) is not None:
            issues.append("structure_change_contract_mismatch")
    if len(set(request_hashes)) != len(request_hashes):
        issues.append("request_hash_not_unique")

    diagnosis_call = calls[0] if calls and isinstance(calls[0], Mapping) else {}
    if diagnosis_call.get("finish_reason") != "stop":
        issues.append("diagnosis_contract_invalid")

    if result.startswith("PASS"):
        final_call = calls[-1] if calls else {}
        if not isinstance(final_call, Mapping) or (
            final_call.get("finish_reason") != "stop"
            or final_call.get("json_status") != "valid_json"
            or final_call.get("schema_status") != "valid"
            or final_call.get("fence_detected") is not False
            or final_call.get("prose_detected") is not False
            or final_call.get("suspected_truncation") is not False
            or final_call.get("validation_error_count") != 0
            or final_call.get("validation_errors") != []
            or any(
                SHA256_RE.fullmatch(str(final_call.get(key) or "")) is None
                for key in (
                    "extracted_sha256",
                    "normalized_sha256",
                    "structure_sha256",
                )
            )
        ):
            issues.append("final_planning_contract_invalid")
    if result == "PASS_REPAIRED" and len(calls) == 3:
        initial_call = calls[1] if isinstance(calls[1], Mapping) else {}
        repair_call = calls[2] if isinstance(calls[2], Mapping) else {}
        syntax_failure = bool(
            initial_call.get("json_status") == "syntax_error"
            and initial_call.get("schema_status") != "valid"
        )
        validation_errors = initial_call.get("validation_errors")
        validation_count = initial_call.get("validation_error_count")
        schema_failure = bool(
            initial_call.get("json_status") == "valid_json"
            and initial_call.get("schema_status") == "invalid"
            and isinstance(validation_count, int)
            and not isinstance(validation_count, bool)
            and validation_count > 0
            and isinstance(validation_errors, list)
            and len(validation_errors) > 0
            and (validation_count > 64 or len(validation_errors) == validation_count)
        )
        transport_truncation = _is_empty_transport_truncation(initial_call)
        if not (syntax_failure or schema_failure or transport_truncation):
            issues.append("repair_initial_failure_unproven")
        initial_structure = initial_call.get("structure_sha256")
        repair_structure = repair_call.get("structure_sha256")
        expected_changed = (
            initial_structure != repair_structure
            if SHA256_RE.fullmatch(str(initial_structure or "")) is not None
            and SHA256_RE.fullmatch(str(repair_structure or "")) is not None
            else None
        )
        if repair_call.get("structure_changed_from_previous") is not expected_changed:
            issues.append("structure_change_contract_mismatch")
        if (
            initial_call.get("request_sha256") == repair_call.get("request_sha256")
            or initial_call.get("raw_response_sha256")
            == repair_call.get("raw_response_sha256")
        ):
            issues.append("repair_did_not_change_request_or_response")

    stage_records = database_audit.get("stage_records")
    agent_totals = database_audit.get("agent_totals")
    planning_meta = database_audit.get("planning_meta")
    task_persistence = database_audit.get("task_persistence")
    expected_planning_attempts = (
        2 if result == "PASS_REPAIRED" or fallback_repair_observed else 1
    )
    expected_repairs = (
        1 if result == "PASS_REPAIRED" or fallback_repair_observed else 0
    )
    diagnosis_expected = {
        "status": "success",
        "error_code": "",
        "source": "llm",
        "fallback_used": False,
        "fallback_reason": "",
        "model_provider": EXPECTED_PROVIDER,
        "model_name": EXPECTED_MODEL,
        "attempt_count": 1,
        "retry_count": 0,
        "repair_count": 0,
        "output_complete": True,
        "contributes_to_result": True,
        "synthetic_trace": False,
        "execution_mode": "live",
    }
    planning_expected = {
        "status": "failed",
        "error_code": error_code,
        "source": "rule_fallback" if structure_fallback_observed else "",
        "fallback_used": structure_fallback_observed,
        "fallback_reason": (
            "formal_rag_stage_fallback" if structure_fallback_observed else ""
        ),
        "model_provider": EXPECTED_PROVIDER,
        "model_name": EXPECTED_MODEL,
        "attempt_count": expected_planning_attempts,
        "retry_count": 0,
        "repair_count": expected_repairs,
        "output_complete": False,
        "contributes_to_result": False,
        "synthetic_trace": False,
        "execution_mode": "live",
    }
    if not isinstance(stage_records, Mapping) or (
        stage_records.get("diagnosis") != diagnosis_expected
        or stage_records.get("planning") != planning_expected
        or set(stage_records) != {"diagnosis", "planning"}
    ):
        issues.append("agent_log_contract_mismatch")
    expected_planning_meta = {
        key: planning_expected[key]
        for key in (
            "source",
            "fallback_used",
            "fallback_reason",
            "attempt_count",
            "retry_count",
            "repair_count",
            "output_complete",
            "contributes_to_result",
        )
    }
    if planning_meta != expected_planning_meta:
        issues.append("agent_log_contract_mismatch")
    expected_agent_totals = {
        "attempt_count": count,
        "retry_count": 0,
        "repair_count": expected_repairs,
    }
    if agent_totals != expected_agent_totals:
        issues.append("agent_log_reconciliation_mismatch")
    if not isinstance(task_persistence, Mapping) or task_persistence != {
        "status": task.get("status"),
        "error_code": error_code,
        "result_course_id": None,
        "evidence_pointer_present": False,
    }:
        issues.append("task_persistence_mismatch")
    if issues:
        result = "FAIL"
    return result, sorted(set(issues))


def _expected_pass_summary_evidence(
    fixture: Mapping[str, Any],
    result: str,
) -> dict[str, Any]:
    if result == "PASS_CLEAN":
        error_code = "planning_diagnostic_failure_not_reproduced"
        expected_sequence = [
            ("profile_diagnosis", "initial"),
            ("phase4.planning.structure.v1", "initial"),
        ]
        planning_attempts = 1
        repairs = 0
    elif result == "PASS_REPAIRED":
        error_code = "planning_diagnostic_structure_repair_accepted"
        expected_sequence = [
            ("profile_diagnosis", "initial"),
            ("phase4.planning.structure.v1", "initial"),
            ("phase4.planning.structure.v1", "repair"),
        ]
        planning_attempts = 2
        repairs = 1
    else:
        raise SafeRunnerError("audit_pass_result_invalid")
    calls = fixture.get("calls")
    actual_sequence = (
        [
            (call.get("generation_unit_id"), call.get("invocation_kind"))
            for call in calls
            if isinstance(call, Mapping)
        ]
        if isinstance(calls, list)
        else []
    )
    task_id = fixture.get("task_id")
    if (
        actual_sequence != expected_sequence
        or not isinstance(task_id, int)
        or isinstance(task_id, bool)
        or task_id < 1
    ):
        raise SafeRunnerError("audit_pass_fixture_sequence_invalid")
    diagnosis = {
        "status": "success",
        "error_code": "",
        "source": "llm",
        "fallback_used": False,
        "fallback_reason": "",
        "model_provider": EXPECTED_PROVIDER,
        "model_name": EXPECTED_MODEL,
        "attempt_count": 1,
        "retry_count": 0,
        "repair_count": 0,
        "output_complete": True,
        "contributes_to_result": True,
        "synthetic_trace": False,
        "execution_mode": "live",
    }
    planning = {
        "status": "failed",
        "error_code": error_code,
        "source": "",
        "fallback_used": False,
        "fallback_reason": "",
        "model_provider": EXPECTED_PROVIDER,
        "model_name": EXPECTED_MODEL,
        "attempt_count": planning_attempts,
        "retry_count": 0,
        "repair_count": repairs,
        "output_complete": False,
        "contributes_to_result": False,
        "synthetic_trace": False,
        "execution_mode": "live",
    }
    task = {
        "task_id": task_id,
        "status": "failed",
        "error_code": error_code,
        "result_course_id": None,
    }
    task_persistence = {
        "status": "failed",
        "error_code": error_code,
        "result_course_id": None,
        "evidence_pointer_present": False,
    }
    return {
        "task": task,
        "task_persistence": task_persistence,
        "agent_stages": {"diagnosis": diagnosis, "planning": planning},
        "agent_totals": {
            "attempt_count": len(expected_sequence),
            "retry_count": 0,
            "repair_count": repairs,
        },
        "planning_meta": {
            key: planning[key]
            for key in (
                "source",
                "fallback_used",
                "fallback_reason",
                "attempt_count",
                "retry_count",
                "repair_count",
                "output_complete",
                "contributes_to_result",
            )
        },
        "artifacts": {
            **{table: 0 for table in ARTIFACT_TABLES},
            "evidence_sidecar": 0,
        },
        "artifact_boundary": {"status": "ZERO_ARTIFACTS_VERIFIED"},
        "privacy_scan": {
            "status": "passed",
            "fixture": "passed",
            "agent_log": "passed",
            "temporary_database_secret_scan": "passed",
            "persisted_summary": "passed",
            "runtime_output_policy": "discarded_by_supervisor",
        },
    }


def _planning_contract_identity() -> dict[str, Any]:
    from app.agents.course_planning_agent import (
        PHASE4_RAG_PLANNING_INITIAL_SYSTEM_MAX_UTF8_BYTES,
        PHASE4_RAG_PLANNING_REPAIR_SYSTEM_MAX_UTF8_BYTES,
    )
    from app.agents.course_planning_contract import (
        RAG_PLANNING_CONTRACT_VERSION,
        RAG_PLANNING_STRUCTURE_CONTRACT_BLOCK_MAX_UTF8_BYTES,
        RAG_PLANNING_STRUCTURE_MAX_CANONICAL_UTF8_BYTES,
        rag_structure_contract_bundle,
        render_planning_contract_block,
    )

    bundle = rag_structure_contract_bundle("backend_developer")
    contract_block = render_planning_contract_block(bundle)
    contract_block_bytes = contract_block.encode("utf-8")
    minimal_example_bytes = bundle.minimal_example.encode("utf-8")
    complete_json_candidates: list[tuple[str, Any]] = []
    decoder = json.JSONDecoder()
    for line in contract_block.splitlines():
        label, separator, raw_value = line.partition("=")
        if not separator or not raw_value:
            continue
        candidate = raw_value.lstrip()
        try:
            decoded, end_index = decoder.raw_decode(candidate)
        except json.JSONDecodeError:
            continue
        if not candidate[end_index:].strip():
            complete_json_candidates.append((label, decoded))
    try:
        single_complete_json_candidate = bool(
            complete_json_candidates
            == [("MINIMAL_VALID_EXAMPLE", json.loads(bundle.minimal_example))]
            and "```" not in contract_block
        )
    except json.JSONDecodeError:
        single_complete_json_candidate = False
    if (
        bundle.version != RAG_PLANNING_CONTRACT_VERSION
        or bundle.response_kind != "structure"
        or len(contract_block_bytes)
        > RAG_PLANNING_STRUCTURE_CONTRACT_BLOCK_MAX_UTF8_BYTES
        or len(minimal_example_bytes)
        > RAG_PLANNING_STRUCTURE_MAX_CANONICAL_UTF8_BYTES
        or not single_complete_json_candidate
    ):
        raise SafeRunnerError("planning_contract_identity_invalid")
    return {
        "version": bundle.version,
        "response_kind": bundle.response_kind,
        "contract_sha256": bundle.contract_sha256,
        "contract_block_sha256": sha256_bytes(contract_block_bytes),
        "contract_block_utf8_bytes": len(contract_block_bytes),
        "contract_block_max_utf8_bytes": (
            RAG_PLANNING_STRUCTURE_CONTRACT_BLOCK_MAX_UTF8_BYTES
        ),
        "initial_system_max_utf8_bytes": (
            PHASE4_RAG_PLANNING_INITIAL_SYSTEM_MAX_UTF8_BYTES
        ),
        "repair_system_max_utf8_bytes": (
            PHASE4_RAG_PLANNING_REPAIR_SYSTEM_MAX_UTF8_BYTES
        ),
        "single_complete_json_candidate": single_complete_json_candidate,
        "minimal_example_sha256": sha256_bytes(minimal_example_bytes),
        "minimal_example_utf8_bytes": len(minimal_example_bytes),
        "maximum_canonical_utf8_bytes": (
            RAG_PLANNING_STRUCTURE_MAX_CANONICAL_UTF8_BYTES
        ),
        "maximum_completion_tokens": PLANNING_MAX_TOKENS,
        "planning_thinking_mode": "disabled",
    }


def actual_usage_and_cost(
    fixture: Mapping[str, Any],
    *,
    input_price_cny_per_million: str,
    output_price_cny_per_million: str,
    approved_cost_limit_cny: str,
) -> dict[str, Any]:
    if (
        _decimal(input_price_cny_per_million, code="input_price_invalid")
        != Decimal(FROZEN_INPUT_PRICE_CNY_PER_MILLION)
        or _decimal(output_price_cny_per_million, code="output_price_invalid")
        != Decimal(FROZEN_OUTPUT_PRICE_CNY_PER_MILLION)
        or _decimal(approved_cost_limit_cny, code="cost_limit_invalid")
        != Decimal(FROZEN_APPROVED_COST_LIMIT_CNY)
    ):
        raise SafeRunnerError("cost_contract_mismatch")
    prompt_tokens = 0
    completion_tokens = 0
    for call in fixture.get("calls", []):
        usage = call.get("usage") if isinstance(call, Mapping) else None
        if not isinstance(usage, Mapping):
            raise SafeRunnerError("usage_missing", exit_class="provider_contract_failed")
        prompt = usage.get("prompt_tokens")
        completion = usage.get("completion_tokens")
        total = usage.get("total_tokens")
        if (
            not isinstance(prompt, int)
            or isinstance(prompt, bool)
            or not isinstance(completion, int)
            or isinstance(completion, bool)
            or not isinstance(total, int)
            or isinstance(total, bool)
            or prompt < 0
            or completion < 0
            or total != prompt + completion
        ):
            raise SafeRunnerError("usage_invalid", exit_class="provider_contract_failed")
        request_parameters = call.get("request_parameters")
        request_max_tokens = (
            request_parameters.get("max_tokens")
            if isinstance(request_parameters, Mapping)
            else None
        )
        cached_tokens = usage.get("cached_tokens")
        reasoning_tokens = usage.get("reasoning_tokens")
        if (
            not isinstance(request_max_tokens, int)
            or isinstance(request_max_tokens, bool)
            or completion > request_max_tokens
            or total > FROZEN_CONTEXT_TOKEN_LIMIT
            or (
                cached_tokens is not None
                and (
                    not isinstance(cached_tokens, int)
                    or isinstance(cached_tokens, bool)
                    or cached_tokens < 0
                    or cached_tokens > prompt
                )
            )
            or (
                reasoning_tokens is not None
                and (
                    not isinstance(reasoning_tokens, int)
                    or isinstance(reasoning_tokens, bool)
                    or reasoning_tokens < 0
                    or reasoning_tokens > completion
                )
            )
        ):
            raise SafeRunnerError("usage_invalid", exit_class="provider_contract_failed")
        prompt_tokens += prompt
        completion_tokens += completion
    if completion_tokens > MAX_SCOPE_COMPLETION_TOKENS:
        raise SafeRunnerError("usage_invalid", exit_class="provider_contract_failed")
    input_price = Decimal(FROZEN_INPUT_PRICE_CNY_PER_MILLION)
    output_price = Decimal(FROZEN_OUTPUT_PRICE_CNY_PER_MILLION)
    limit = Decimal(FROZEN_APPROVED_COST_LIMIT_CNY)
    cost = (
        Decimal(prompt_tokens) * input_price
        + Decimal(completion_tokens) * output_price
    ) / Decimal(1_000_000)
    if cost > limit:
        raise SafeRunnerError("actual_cost_limit_exceeded", exit_class="provider_contract_failed")
    return {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": prompt_tokens + completion_tokens,
        "conservative_cost_cny": format(cost.quantize(Decimal("0.000001")), "f"),
    }


_SUMMARY_CALL_FIELDS = (
    "invocation_sequence",
    "generation_unit_id",
    "invocation_kind",
    "provider",
    "model",
    "request_sha256",
    "raw_response_sha256",
    "response_length_bytes",
    "finish_reason",
    "usage",
    "extracted_sha256",
    "normalized_sha256",
    "structure_sha256",
    "fence_detected",
    "prose_detected",
    "suspected_truncation",
    "json_status",
    "schema_status",
    "validation_error_count",
    "validation_errors",
    "structure_changed_from_previous",
)


def _summary_calls_from_fixture(fixture: Mapping[str, Any]) -> list[dict[str, Any]]:
    calls = fixture.get("calls")
    if not isinstance(calls, list):
        raise SafeRunnerError(
            "fixture_calls_invalid",
            exit_class="diagnostic_audit_failed",
        )
    return [
        {key: call.get(key) for key in _SUMMARY_CALL_FIELDS}
        for call in calls
        if isinstance(call, Mapping)
    ]


def _summary_dispatch_from_fixture(fixture: Mapping[str, Any]) -> dict[str, Any]:
    calls = fixture.get("calls")
    if not isinstance(calls, list) or any(
        not isinstance(call, Mapping) for call in calls
    ):
        raise SafeRunnerError(
            "fixture_calls_invalid",
            exit_class="diagnostic_audit_failed",
        )
    return {
        "outer_physical_dispatch_limit": OUTER_PHYSICAL_DISPATCH_LIMIT,
        "scope_max_physical_dispatches": SCOPE_MAX_PHYSICAL_DISPATCHES,
        "physical_dispatches": fixture.get("physical_dispatch_count"),
        "budget_provider_requests": fixture.get("budget_provider_request_count"),
        "agent_log_attempts": fixture.get("agent_log_attempt_count"),
        "transport_dispatches": fixture.get("transport_dispatch_count"),
        "logical_requests": len(calls),
        "diagnosis_requests": sum(
            1 for call in calls if call.get("generation_unit_id") == "profile_diagnosis"
        ),
        "planning_requests": sum(
            1
            for call in calls
            if call.get("generation_unit_id") == "phase4.planning.structure.v1"
        ),
        "transport_retries": 0,
        "model_repairs": sum(
            1 for call in calls if call.get("invocation_kind") == "repair"
        ),
    }


def _summary_usage_from_fixture(
    fixture: Mapping[str, Any],
) -> tuple[dict[str, Any], str | None]:
    try:
        usage = actual_usage_and_cost(
            fixture,
            input_price_cny_per_million=FROZEN_INPUT_PRICE_CNY_PER_MILLION,
            output_price_cny_per_million=FROZEN_OUTPUT_PRICE_CNY_PER_MILLION,
            approved_cost_limit_cny=FROZEN_APPROVED_COST_LIMIT_CNY,
        )
    except SafeRunnerError as exc:
        return {"status": "unavailable", "error_code": exc.code}, exc.code
    return usage, None


def _secret_text_variants(secret_values: Sequence[str]) -> tuple[str, ...]:
    variants: set[str] = set()
    for value in secret_values:
        if not value:
            continue
        variants.add(value)
        for ensure_ascii in (False, True):
            encoded = json.dumps(value, ensure_ascii=ensure_ascii)
            variants.add(encoded)
            variants.add(encoded[1:-1])
    return tuple(sorted(variants))


def privacy_scan(
    *,
    fixture_bytes: bytes,
    persisted_log_text: str,
    secret_values: Sequence[str],
    additional_bytes: Sequence[bytes] = (),
) -> None:
    try:
        combined = (
            fixture_bytes.decode("utf-8")
            + persisted_log_text
            + "".join(value.decode("utf-8") for value in additional_bytes)
        )
    except UnicodeError as exc:
        raise SafeRunnerError(
            "privacy_scan_failed",
            exit_class="diagnostic_audit_failed",
        ) from exc
    forbidden_literals = (
        "authorization",
        "bearer ",
        "openai_compatible_api_key",
        '"api_key"',
        '"messages"',
        '"content"',
        '"evidence_generation"',
        '"grounding_context"',
        '"raw_response"',
        "system_fingerprint",
    )
    folded = combined.casefold()
    if any(value in folded for value in forbidden_literals) or any(
        value in combined for value in _secret_text_variants(secret_values)
    ):
        raise SafeRunnerError("privacy_scan_failed", exit_class="diagnostic_audit_failed")


def binary_secret_scan(*, blobs: Sequence[bytes], secret_values: Sequence[str]) -> None:
    encoded_secrets = tuple(
        value.encode("utf-8") for value in _secret_text_variants(secret_values)
    )
    if any(secret in blob for blob in blobs for secret in encoded_secrets):
        raise SafeRunnerError("privacy_scan_failed", exit_class="diagnostic_audit_failed")


def _atomic_write_new(
    path: Path,
    data: bytes,
    *,
    audit_parent: Path | None = None,
    audit_parent_identity: tuple[int, int] | None = None,
    directory_identity: tuple[int, int] | None = None,
) -> None:
    guarded = audit_parent is not None
    if guarded and (audit_parent_identity is None or directory_identity is None):
        raise SafeRunnerError("audit_mutation_guard_invalid")

    def revalidate() -> None:
        if guarded:
            _revalidate_guarded_audit_directory(
                path.parent,
                audit_parent=audit_parent,
                audit_parent_identity=audit_parent_identity,
                directory_identity=directory_identity,
            )

    if os.name == "nt":
        directory_handle: int | None = None
        try:
            revalidate()
            expected_identity = (
                directory_identity
                if directory_identity is not None
                else _directory_identity(path.parent)
            )
            directory_handle = _win_open_verified_directory_handle(
                path.parent,
                expected_identity=expected_identity,
            )
            _win_atomic_write_relative(
                directory_handle,
                destination_leaf=path.name,
                data=data,
            )
            revalidate()
            return
        except SafeRunnerError:
            raise
        except BaseException as exc:
            raise SafeRunnerError("audit_atomic_write_failed") from exc
        finally:
            _win_close_handle(directory_handle)

    temporary = path.with_name(f".{path.name}.tmp")
    descriptor: int | None = None
    try:
        revalidate()
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        if hasattr(os, "O_BINARY"):
            flags |= os.O_BINARY
        descriptor = os.open(temporary, flags, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            descriptor = None
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        revalidate()
        os.rename(temporary, path)
        revalidate()
    except BaseException as original_error:
        if descriptor is not None:
            try:
                os.close(descriptor)
            except OSError:
                pass
        try:
            revalidate()
            temporary.unlink(missing_ok=True)
        except SafeRunnerError as guard_error:
            raise guard_error from original_error
        except OSError:
            pass
        raise


def _audit_file_payloads(
    *,
    summary: Mapping[str, Any],
    fixture_name: str | None,
    fixture_bytes: bytes | None,
) -> dict[str, bytes]:
    if (fixture_name is None) != (fixture_bytes is None):
        raise SafeRunnerError("audit_fixture_contract_invalid")
    if fixture_bytes is not None and len(fixture_bytes) > FIXTURE_SIZE_LIMIT_BYTES:
        raise SafeRunnerError("fixture_too_large", exit_class="diagnostic_audit_failed")
    summary_bytes = canonical_json_bytes(summary)
    payloads: dict[str, bytes] = {"safe-summary.json": summary_bytes}
    if fixture_name is not None and fixture_bytes is not None:
        if Path(fixture_name).name != fixture_name or fixture_name in {
            "safe-summary.json",
            "SHA256SUMS.txt",
        }:
            raise SafeRunnerError("audit_fixture_name_invalid")
        payloads[fixture_name] = fixture_bytes
    manifest = "".join(
        f"{sha256_bytes(data)}  {name}\n"
        for name, data in sorted(payloads.items())
    ).encode("ascii")
    payloads["SHA256SUMS.txt"] = manifest
    return payloads


def _win_write_audit_directory_atomic(
    *,
    target: Path,
    payloads: Mapping[str, bytes],
    audit_parent: Path | None,
    audit_parent_identity: tuple[int, int] | None,
) -> None:
    parent = target.parent
    staging = target.with_name(f".{target.name}.tmp")
    parent_identity = (
        audit_parent_identity
        if audit_parent is not None
        else _directory_identity(parent)
    )
    if parent_identity is None or (audit_parent is not None and parent != audit_parent):
        raise SafeRunnerError("audit_mutation_scope_invalid")
    parent_handle: int | None = None
    staging_handle: int | None = None
    created_staging = False
    pinned_streams: dict[str, Any] = {}
    pinned_identities: dict[str, tuple[int, int]] = {}
    published_streams: dict[str, Any] = {}
    try:
        parent_handle = _win_open_verified_directory_handle(
            parent,
            expected_identity=parent_identity,
        )
        existing_target = _win_open_relative_handle(
            parent_handle,
            target.name,
            directory=True,
            create=False,
            allow_missing=True,
        )
        if existing_target is not None:
            _win_close_handle(existing_target[0])
            raise SafeRunnerError("audit_target_already_exists")
        existing_staging = _win_open_relative_handle(
            parent_handle,
            staging.name,
            directory=True,
            create=False,
            allow_missing=True,
        )
        if existing_staging is not None:
            _win_close_handle(existing_staging[0])
            raise SafeRunnerError(
                "retained_audit_staging_exists",
                exit_class="diagnostic_audit_failed",
            )
        created = _win_open_relative_handle(
            parent_handle,
            staging.name,
            directory=True,
            create=True,
            delete_access=True,
        )
        if created is None:
            raise OSError("planning_live_audit_staging_create_failed")
        staging_handle, staging_identity = created
        created_staging = True
        if (
            not payloads
            or "SHA256SUMS.txt" not in payloads
            or len(payloads) > 16
            or any(not _win_valid_leaf(name) for name in payloads)
        ):
            raise SafeRunnerError("retained_audit_file_set_mismatch")
        ordered_names = sorted(name for name in payloads if name != "SHA256SUMS.txt")
        ordered_names.append("SHA256SUMS.txt")
        for name in ordered_names:
            data = payloads[name]
            retained = _win_atomic_write_relative(
                staging_handle,
                destination_leaf=name,
                data=data,
                retain_handle=True,
            )
            if not isinstance(retained, tuple) or len(retained) != 2:
                raise OSError("planning_live_retained_file_handle_missing")
            stream, file_identity = retained
            if stream is None or not hasattr(stream, "fileno"):
                raise OSError("planning_live_retained_file_handle_missing")
            pinned_streams[name] = stream
            pinned_identities[name] = file_identity
            information = _win_handle_information(msvcrt.get_osfhandle(stream.fileno()))
            if (
                not _win_information_matches_type(information, directory=False)
                or _win_information_identity(information) != file_identity
                or _win_file_information_fingerprint(information)[1] != len(data)
            ):
                raise SafeRunnerError("retained_audit_hash_mismatch")
        if (
            _win_information_identity(_win_handle_information(staging_handle))
            != staging_identity
            or set(path.name for path in staging.iterdir()) != set(payloads)
        ):
            raise SafeRunnerError("retained_audit_file_set_mismatch")
        # Windows does not permit renaming a directory while descendant file
        # handles are open, even when those handles share delete access.  Keep
        # every child exclusive through the complete write/manifest check,
        # then close them immediately before the atomic directory rename.  The
        # published namespace is re-opened and byte/identity checked below;
        # any intervening replacement is rejected and removed fail-closed.
        for name in ordered_names:
            stream = pinned_streams.pop(name)
            stream.close()
        if audit_parent is not None:
            _revalidate_approved_audit_parent(audit_parent, parent_identity)
        existing_target = _win_open_relative_handle(
            parent_handle,
            target.name,
            directory=True,
            create=False,
            allow_missing=True,
        )
        if existing_target is not None:
            _win_close_handle(existing_target[0])
            raise SafeRunnerError("audit_target_already_exists")
        if not _win_rename_handle(
            handle=staging_handle,
            directory_handle=parent_handle,
            destination_leaf=target.name,
        ):
            raise OSError("planning_live_audit_publish_failed")
        published_directory = _win_open_relative_handle(
            parent_handle,
            target.name,
            directory=True,
            create=False,
            share_delete=True,
            allow_missing=False,
        )
        if published_directory is None:
            raise SafeRunnerError("retained_audit_publication_mismatch")
        published_directory_handle, published_directory_identity = published_directory
        _win_close_handle(published_directory_handle)
        if (
            _win_information_identity(_win_handle_information(staging_handle))
            != staging_identity
            or published_directory_identity != staging_identity
            or set(path.name for path in target.iterdir()) != set(payloads)
        ):
            raise SafeRunnerError("retained_audit_publication_mismatch")
        for name in ordered_names:
            stream, current_identity = _win_open_relative_read_stream(
                staging_handle,
                name,
                delete_access=True,
            )
            published_streams[name] = stream
            before = _win_handle_information(msvcrt.get_osfhandle(stream.fileno()))
            data = stream.read(len(payloads[name]) + 1)
            after = _win_handle_information(msvcrt.get_osfhandle(stream.fileno()))
            if (
                current_identity != pinned_identities[name]
                or not _win_information_matches_type(before, directory=False)
                or _win_file_information_fingerprint(before)
                != _win_file_information_fingerprint(after)
                or data != payloads[name]
                or len(data) != _win_file_information_fingerprint(after)[1]
            ):
                raise SafeRunnerError("retained_audit_publication_mismatch")
        if audit_parent is not None:
            _revalidate_approved_audit_parent(audit_parent, parent_identity)
        for name in ordered_names:
            stream = published_streams.pop(name)
            stream.close()
        if not _win_close_handle(staging_handle):
            raise SafeRunnerError("audit_directory_handle_close_failed")
        staging_handle = None
        if not _win_close_handle(parent_handle):
            raise SafeRunnerError("audit_parent_handle_close_failed")
        parent_handle = None
    except BaseException as original_error:
        cleanup_ok = True
        handled_names: set[str] = set()
        if created_staging and staging_handle is not None:
            for name, stream in tuple(published_streams.items()):
                try:
                    cleanup_ok = _win_request_delete_handle(
                        msvcrt.get_osfhandle(stream.fileno())
                    ) and cleanup_ok
                except (OSError, ValueError):
                    cleanup_ok = False
                try:
                    stream.close()
                except OSError:
                    cleanup_ok = False
                published_streams.pop(name, None)
                handled_names.add(name)
            for name, stream in tuple(pinned_streams.items()):
                try:
                    cleanup_ok = _win_request_delete_handle(
                        msvcrt.get_osfhandle(stream.fileno())
                    ) and cleanup_ok
                except (OSError, ValueError):
                    cleanup_ok = False
                try:
                    stream.close()
                except OSError:
                    cleanup_ok = False
                pinned_streams.pop(name, None)
                handled_names.add(name)
            for name in set(pinned_identities) - handled_names:
                child_handle: int | None = None
                try:
                    child = _win_open_relative_handle(
                        staging_handle,
                        name,
                        directory=False,
                        create=False,
                        delete_access=True,
                        allow_missing=True,
                    )
                    if child is not None:
                        child_handle = child[0]
                        cleanup_ok = _win_request_delete_handle(child_handle) and cleanup_ok
                except (OSError, ValueError):
                    cleanup_ok = False
                finally:
                    cleanup_ok = _win_close_handle(child_handle) and cleanup_ok
            try:
                cleanup_ok = _win_request_delete_handle(staging_handle) and cleanup_ok
            except (OSError, ValueError):
                cleanup_ok = False
        cleanup_ok = _win_close_handle(staging_handle) and cleanup_ok
        staging_handle = None
        cleanup_ok = _win_close_handle(parent_handle) and cleanup_ok
        parent_handle = None
        if not cleanup_ok:
            raise SafeRunnerError("audit_staging_cleanup_failed") from original_error
        raise
    finally:
        for stream in pinned_streams.values():
            try:
                stream.close()
            except OSError:
                pass
        for stream in published_streams.values():
            try:
                stream.close()
            except OSError:
                pass
        _win_close_handle(staging_handle)
        _win_close_handle(parent_handle)


def _write_audit_directory_atomic(
    *,
    target: Path,
    payloads: Mapping[str, bytes],
    audit_parent: Path | None = None,
    audit_parent_identity: tuple[int, int] | None = None,
) -> None:
    guarded = audit_parent is not None
    if guarded and audit_parent_identity is None:
        raise SafeRunnerError("audit_mutation_guard_invalid")
    if guarded:
        resolved_parent = _revalidate_approved_audit_parent(
            audit_parent,
            audit_parent_identity,
        )
        if target.parent != resolved_parent:
            raise SafeRunnerError("audit_mutation_scope_invalid")
    else:
        validate_existing_path(target.parent, expect_directory=True)
        _assert_no_reparse_in_existing_tree(target.parent)
    if os.name == "nt":
        _win_write_audit_directory_atomic(
            target=target,
            payloads=payloads,
            audit_parent=audit_parent,
            audit_parent_identity=audit_parent_identity,
        )
        return
    if target.exists() or target.is_symlink():
        raise SafeRunnerError("audit_target_already_exists")
    staging = target.with_name(f".{target.name}.tmp")
    created_staging = False
    staging_identity: tuple[int, int] | None = None
    if staging.exists() or staging.is_symlink():
        raise SafeRunnerError(
            "retained_audit_staging_exists",
            exit_class="diagnostic_audit_failed",
        )
    try:
        if guarded:
            _revalidate_approved_audit_parent(
                audit_parent,
                audit_parent_identity,
            )
        staging.mkdir(mode=0o700, parents=False, exist_ok=False)
        created_staging = True
        staging_identity = _directory_identity(staging)
        for name, data in payloads.items():
            if guarded:
                _atomic_write_new(
                    staging / name,
                    data,
                    audit_parent=audit_parent,
                    audit_parent_identity=audit_parent_identity,
                    directory_identity=staging_identity,
                )
            else:
                _atomic_write_new(staging / name, data)
        if set(path.name for path in staging.iterdir()) != set(payloads):
            raise SafeRunnerError("retained_audit_file_set_mismatch")
        for name, expected in payloads.items():
            if (staging / name).read_bytes() != expected:
                raise SafeRunnerError("retained_audit_hash_mismatch")
        if guarded:
            _revalidate_guarded_audit_directory(
                staging,
                audit_parent=audit_parent,
                audit_parent_identity=audit_parent_identity,
                directory_identity=staging_identity,
            )
        else:
            validate_existing_path(target.parent, expect_directory=True)
            _assert_no_reparse_in_existing_tree(target.parent)
        os.rename(staging, target)
        if guarded:
            _revalidate_guarded_audit_directory(
                target,
                audit_parent=audit_parent,
                audit_parent_identity=audit_parent_identity,
                directory_identity=staging_identity,
            )
        created_staging = False
    except BaseException as original_error:
        if (
            created_staging
            and staging.exists()
            and staging.is_dir()
            and not staging.is_symlink()
        ):
            try:
                if guarded and staging_identity is not None:
                    _revalidate_guarded_audit_directory(
                        staging,
                        audit_parent=audit_parent,
                        audit_parent_identity=audit_parent_identity,
                        directory_identity=staging_identity,
                    )
                for child in staging.iterdir():
                    if child.is_file() and not child.is_symlink():
                        if guarded and staging_identity is not None:
                            _revalidate_guarded_audit_directory(
                                staging,
                                audit_parent=audit_parent,
                                audit_parent_identity=audit_parent_identity,
                                directory_identity=staging_identity,
                            )
                        child.unlink(missing_ok=True)
                if guarded and staging_identity is not None:
                    _revalidate_guarded_audit_directory(
                        staging,
                        audit_parent=audit_parent,
                        audit_parent_identity=audit_parent_identity,
                        directory_identity=staging_identity,
                    )
                staging.rmdir()
            except SafeRunnerError as guard_error:
                raise guard_error from original_error
            except OSError:
                pass
        raise


def retain_safe_audit(
    *,
    fixture_path: Path,
    final_audit: Path,
    summary: Mapping[str, Any],
) -> tuple[Path, str]:
    """Compatibility helper used by offline tests; live flow publishes after cleanup."""

    fixture_bytes = fixture_path.read_bytes()
    payloads = _audit_file_payloads(
        summary=summary,
        fixture_name=fixture_path.name,
        fixture_bytes=fixture_bytes,
    )
    _write_audit_directory_atomic(target=final_audit, payloads=payloads)
    return final_audit / fixture_path.name, sha256_bytes(fixture_bytes)


def _bootstrap(args: argparse.Namespace) -> dict[str, Any]:
    worktree = Path(args.worktree)
    final_audit = Path(args.final_audit)
    provider_env = Path(args.provider_env)
    if SESSION_ID_RE.fullmatch(args.session_id or "") is None:
        raise SafeRunnerError("session_id_invalid")
    if os.environ.get("PYTHONPATH") or os.environ.get("PYTHONHOME"):
        raise SafeRunnerError("python_environment_not_isolated")
    validate_git_baseline(
        worktree,
        args.expected_head,
        args.expected_runner_sha256,
    )
    runtime_identity = validate_runtime_identity(
        worktree=worktree.resolve(strict=True),
        expected_supervisor_sha256=args.expected_supervisor_sha256,
        expected_python_sha256=args.expected_python_sha256,
    )
    resolved_provider_env = validate_existing_path(provider_env, expect_directory=False)
    try:
        expected_provider_env = EXPECTED_PROVIDER_ENV.resolve(strict=True)
    except OSError as exc:
        raise SafeRunnerError("approved_provider_env_unavailable") from exc
    if resolved_provider_env != expected_provider_env:
        raise SafeRunnerError("provider_env_path_mismatch")
    provider_values = parse_provider_env(provider_env)
    validate_provider_config(provider_values)

    resolved_worktree = validate_existing_path(worktree, expect_directory=True)
    backend_dir = resolved_worktree / "backend"
    for source_root in (
        backend_dir / "alembic",
        backend_dir / "app",
        backend_dir / "scripts",
    ):
        validate_existing_path(source_root, expect_directory=True)
        _assert_no_reparse_in_existing_tree(source_root, include_descendants=True)
    validate_existing_path(backend_dir / "alembic.ini", expect_directory=False)
    if any(name == "app" or name.startswith("app.") for name in sys.modules):
        raise SafeRunnerError("application_module_preloaded")

    expected_tmp_parent = validate_existing_path(
        Path.home() / ".codex" / "tmp",
        expect_directory=True,
    )
    expected_audit_parent = validate_existing_path(
        Path.home() / ".codex" / "audits",
        expect_directory=True,
    )
    if (
        not final_audit.is_absolute()
        or str(final_audit).startswith("\\\\")
        or final_audit.parent.resolve(strict=True) != expected_audit_parent
        or final_audit.name != args.session_id
    ):
        raise SafeRunnerError("final_audit_path_invalid")
    session_root = expected_tmp_parent / args.session_id
    protected_paths = (
        session_root,
        expected_tmp_parent / f".{args.session_id}.creating",
        final_audit,
        _pending_audit_path(final_audit),
        final_audit.with_name(f"..{args.session_id}.pending.tmp"),
        final_audit.with_name(f".{args.session_id}.finalizing"),
        final_audit.with_name(f"..{args.session_id}.finalizing.tmp"),
        final_audit.with_name(f".{args.session_id}.tmp"),
        final_audit.with_name(f".{args.session_id}.attempted"),
    )
    if any(path.exists() or path.is_symlink() for path in protected_paths):
        raise SafeRunnerError("one_shot_identity_already_exists")
    cost = approved_cost_bound(
        input_price_cny_per_million=args.input_price_cny_per_million,
        output_price_cny_per_million=args.output_price_cny_per_million,
        context_token_limit=args.context_token_limit,
        approved_cost_limit_cny=args.approved_cost_limit_cny,
    )
    return {
        "report_version": "planning.only.live.bootstrap.v1",
        "status": "READY_FOR_ISOLATED_MIGRATION",
        "baseline_commit": args.expected_head,
        "runner_sha256": args.expected_runner_sha256.lower(),
        **runtime_identity,
        "provider": EXPECTED_PROVIDER,
        "model": EXPECTED_MODEL,
        "knowledge_base": knowledge_base_identity(
            backend_dir / "app" / "data" / "knowledge_base"
        ),
        "cost": cost,
    }


def _preflight(args: argparse.Namespace) -> dict[str, Any]:
    worktree = Path(args.worktree)
    provider_env = Path(args.provider_env)
    database_path = Path(args.database)
    temporary_audit = Path(args.temporary_audit)
    final_audit = Path(args.final_audit)
    validate_git_baseline(
        worktree,
        args.expected_head,
        args.expected_runner_sha256,
    )
    runtime_identity = validate_runtime_identity(
        worktree=worktree.resolve(strict=True),
        expected_supervisor_sha256=args.expected_supervisor_sha256,
        expected_python_sha256=args.expected_python_sha256,
    )
    resolved_provider_env = validate_existing_path(
        provider_env,
        expect_directory=False,
    )
    try:
        expected_provider_env = EXPECTED_PROVIDER_ENV.resolve(strict=True)
    except OSError as exc:
        raise SafeRunnerError("approved_provider_env_unavailable") from exc
    if resolved_provider_env != expected_provider_env:
        raise SafeRunnerError("provider_env_path_mismatch")
    validate_runtime_paths(
        worktree=worktree,
        database_path=database_path,
        temporary_audit=temporary_audit,
        final_audit=final_audit,
        session_id=args.session_id,
    )
    if SESSION_ID_RE.fullmatch(args.session_id or "") is None:
        raise SafeRunnerError("session_id_invalid")
    _database_is_migrated_and_empty(
        database_path.resolve(strict=True),
        backend_dir=worktree.resolve(strict=True) / "backend",
    )
    provider_values = parse_provider_env(provider_env)
    validate_provider_config(provider_values)
    knowledge_identity = knowledge_base_identity(
        worktree.resolve(strict=True) / "backend" / "app" / "data" / "knowledge_base"
    )
    cost = approved_cost_bound(
        input_price_cny_per_million=args.input_price_cny_per_million,
        output_price_cny_per_million=args.output_price_cny_per_million,
        context_token_limit=args.context_token_limit,
        approved_cost_limit_cny=args.approved_cost_limit_cny,
    )
    return {
        "report_version": "planning.only.live.preflight.v1",
        "status": "READY",
        "baseline_commit": args.expected_head,
        "engineering_baseline": ENGINEERING_BASELINE,
        "branch": EXPECTED_BRANCH,
        "runner_sha256": args.expected_runner_sha256.lower(),
        "supervisor_sha256": args.expected_supervisor_sha256.lower(),
        "python_executable_sha256": args.expected_python_sha256.lower(),
        **runtime_identity,
        "provider_identity_sha256": sha256_bytes(
            canonical_json_bytes(
                {
                    "provider": EXPECTED_PROVIDER,
                    "model": EXPECTED_MODEL,
                    "base_url": EXPECTED_PROVIDER_BASE_URL,
                }
            )
        ),
        "provider": EXPECTED_PROVIDER,
        "model": EXPECTED_MODEL,
        "credential_present": True,
        "outer_physical_dispatch_limit": OUTER_PHYSICAL_DISPATCH_LIMIT,
        "scope_max_physical_dispatches": SCOPE_MAX_PHYSICAL_DISPATCHES,
        "transport_retry_limit": 0,
        "task_timeout_seconds": TASK_TIMEOUT_SECONDS,
        "transport_timeout_seconds": TRANSPORT_TIMEOUT_SECONDS,
        "fixture_size_limit_bytes": FIXTURE_SIZE_LIMIT_BYTES,
        "knowledge_base": knowledge_identity,
        "cost": cost,
    }


def _preflight_postrun(args: argparse.Namespace) -> dict[str, Any]:
    worktree = Path(args.worktree)
    provider_env = Path(args.provider_env)
    database_path = Path(args.database)
    temporary_audit = Path(args.temporary_audit)
    final_audit = Path(args.final_audit)
    if SESSION_ID_RE.fullmatch(args.session_id or "") is None:
        raise SafeRunnerError("session_id_invalid")
    validate_git_baseline(
        worktree,
        args.expected_head,
        args.expected_runner_sha256,
    )
    runtime_identity = validate_runtime_identity(
        worktree=worktree.resolve(strict=True),
        expected_supervisor_sha256=args.expected_supervisor_sha256,
        expected_python_sha256=args.expected_python_sha256,
    )
    resolved_provider_env = validate_existing_path(
        provider_env,
        expect_directory=False,
    )
    try:
        expected_provider_env = EXPECTED_PROVIDER_ENV.resolve(strict=True)
    except OSError as exc:
        raise SafeRunnerError("approved_provider_env_unavailable") from exc
    if resolved_provider_env != expected_provider_env:
        raise SafeRunnerError("provider_env_path_mismatch")
    validate_runtime_paths(
        worktree=worktree,
        database_path=database_path,
        temporary_audit=temporary_audit,
        final_audit=final_audit,
        session_id=args.session_id,
    )
    _database_is_at_approved_head(
        database_path.resolve(strict=True),
        backend_dir=worktree.resolve(strict=True) / "backend",
    )
    provider_values = parse_provider_env(provider_env)
    validate_provider_config(provider_values)
    cost = approved_cost_bound(
        input_price_cny_per_million=args.input_price_cny_per_million,
        output_price_cny_per_million=args.output_price_cny_per_million,
        context_token_limit=args.context_token_limit,
        approved_cost_limit_cny=args.approved_cost_limit_cny,
    )
    knowledge_identity = knowledge_base_identity(
        worktree.resolve(strict=True) / "backend" / "app" / "data" / "knowledge_base"
    )
    return {
        "provider_identity_sha256": sha256_bytes(
            canonical_json_bytes(
                {
                    "provider": EXPECTED_PROVIDER,
                    "model": EXPECTED_MODEL,
                    "base_url": EXPECTED_PROVIDER_BASE_URL,
                }
            )
        ),
        "cost": cost,
        "knowledge_base": knowledge_identity,
        "runtime_identity": runtime_identity,
    }


def _execute(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    preflight = _preflight(args)
    worktree = Path(args.worktree).resolve(strict=True)
    database_path = Path(args.database).resolve(strict=True)
    temporary_audit = Path(args.temporary_audit).resolve(strict=True)
    final_audit = Path(args.final_audit)
    provider_values = parse_provider_env(Path(args.provider_env))
    knowledge_base_path = (worktree / "backend" / "app" / "data" / "knowledge_base")
    knowledge_base_identity(knowledge_base_path)
    configure_setup_environment(
        database_path=database_path,
        knowledge_base_path=knowledge_base_path,
    )
    prepare_approved_python_path(worktree)

    import app.agents.mock_orchestrator as orchestrator_module
    import app.core.config as config_module
    import app.db.session as session_module
    import app.services.planning_diagnostic_observability as observer_module
    from app.core.config import get_settings
    from app.db.session import engine

    validate_application_origins(
        worktree,
        (
            orchestrator_module,
            config_module,
            session_module,
            observer_module,
        ),
    )
    get_settings.cache_clear()
    setup_settings = get_settings()
    expected_database_url = f"sqlite:///{database_path.as_posix()}"
    if (
        setup_settings.llm_provider != "none"
        or setup_settings.llm_enabled
        or setup_settings.llm_base_url
        or setup_settings.llm_api_key
        or setup_settings.llm_model
        or setup_settings.planning_diagnostic_observability_allowed
        or setup_settings.enable_rag_demo_seed
        or setup_settings.database_url != expected_database_url
        or os.environ.get("KNOWLEDGE_BASE_PATH") != str(knowledge_base_path)
    ):
        raise SafeRunnerError("setup_settings_not_disabled")
    task_id = 0
    fixture_path: Path | None = None
    try:
        task_id, _ = _create_acceptance_task()
        assert_setup_boundary(database_path, task_id=task_id)
        validate_git_baseline(
            worktree,
            args.expected_head,
            args.expected_runner_sha256,
        )
        validate_runtime_paths(
            worktree=worktree,
            database_path=database_path,
            temporary_audit=temporary_audit,
            final_audit=final_audit,
            session_id=args.session_id,
        )
        current_provider_values = parse_provider_env(Path(args.provider_env))
        validate_provider_config(current_provider_values)
        if current_provider_values != provider_values:
            raise SafeRunnerError("provider_config_changed_before_dispatch")
        configure_live_diagnostic_environment(
            provider_values=provider_values,
            database_path=database_path,
            knowledge_base_path=knowledge_base_path,
        )
        get_settings.cache_clear()
        task_result, fixture_path = _execute_diagnostic(
            task_id=task_id,
            session_id=args.session_id,
            temporary_audit=temporary_audit,
        )
    finally:
        configure_setup_environment(
            database_path=database_path,
            knowledge_base_path=knowledge_base_path,
        )
        get_settings.cache_clear()
        engine.dispose()
    if fixture_path is None:
        raise SafeRunnerError("fixture_missing", exit_class="diagnostic_audit_failed")
    return {
        "report_version": "planning.only.live.execute-receipt.v1",
        "status": "EXECUTE_COMPLETED",
        "baseline_commit": args.expected_head,
        "runner_sha256": args.expected_runner_sha256.lower(),
        "diagnostic_session_id": args.session_id,
        "task_id": task_id,
        "task_status": task_result["status"],
        "fixture_exported": fixture_path == temporary_audit / f"{args.session_id}.json",
        "provider_identity_sha256": preflight["provider_identity_sha256"],
        "gate_state": {
            "REAL_LLM": "NOT_VERIFIED",
            "overall_exit_gate": "FAIL",
            "phase7": "BLOCKED",
        },
    }, 0


def _pending_audit_path(final_audit: Path) -> Path:
    return final_audit.with_name(f".{final_audit.name}.pending")


def _unique_task_id(database_path: Path) -> int:
    connection = sqlite3.connect(f"file:{database_path.as_posix()}?mode=ro", uri=True)
    try:
        connection.execute("PRAGMA query_only = ON")
        rows = connection.execute("SELECT id FROM generation_task ORDER BY id").fetchall()
    except sqlite3.Error as exc:
        raise SafeRunnerError("task_identity_unavailable") from exc
    finally:
        connection.close()
    if len(rows) != 1 or not isinstance(rows[0][0], int) or rows[0][0] < 1:
        raise SafeRunnerError("task_identity_not_unique")
    return int(rows[0][0])


def _safe_failure_summary(
    *,
    args: argparse.Namespace,
    error_code: str,
    execution_state: str,
    execute_exit_code: int,
    cleanup_status: str = "pending_external_supervisor",
) -> dict[str, Any]:
    return {
        "report_version": "planning.only.live.acceptance.v1",
        "baseline_commit": args.expected_head,
        "engineering_baseline": ENGINEERING_BASELINE,
        "branch": EXPECTED_BRANCH,
        "runner_sha256": args.expected_runner_sha256.lower(),
        "supervisor_sha256": args.expected_supervisor_sha256.lower(),
        "python_executable_sha256": args.expected_python_sha256.lower(),
        "diagnostic_session_id": args.session_id,
        "profile": "questionnaire-authored Python/backend",
        "request_type": "full/formal planning-structure-only",
        "provider": EXPECTED_PROVIDER,
        "model": EXPECTED_MODEL,
        "result": "FAIL",
        "issues": [error_code],
        "execution": {
            "state": execution_state,
            "exit_code": execute_exit_code,
            "automatic_retry": False,
        },
        "fixture": {
            "status": "unavailable",
            "maximum_size_bytes": FIXTURE_SIZE_LIMIT_BYTES,
        },
        "artifact_boundary": {"status": "NOT_VERIFIED"},
        "privacy_scan": {"status": "passed_for_persisted_safe_summary_only"},
        "scope": {
            "planning_json_contract_only": True,
            "full_course_acceptance": False,
            "grounding_receipt_live_acceptance": False,
        },
        "cleanup": {
            "status": cleanup_status,
            "session_root_deleted": False,
            "database_deleted": False,
            "temporary_audit_deleted": False,
        },
        "gate_state": {
            "REAL_LLM": "NOT_VERIFIED",
            "overall_exit_gate": "FAIL",
            "phase7": "BLOCKED",
        },
    }


def _acceptance_summary(
    *,
    args: argparse.Namespace,
    preflight: Mapping[str, Any],
    task_id: int,
    fixture_path: Path,
    fixture: Mapping[str, Any],
    fixture_file_sha: str,
    fixture_size: int,
    database_audit: Mapping[str, Any],
    result: str,
    issues: Sequence[str],
    usage: Mapping[str, Any],
    execution_state: str,
    execute_exit_code: int,
) -> dict[str, Any]:
    task_persistence = database_audit["task_persistence"]
    return {
        "report_version": "planning.only.live.acceptance.v1",
        "baseline_commit": args.expected_head,
        "engineering_baseline": ENGINEERING_BASELINE,
        "branch": EXPECTED_BRANCH,
        "runner_sha256": args.expected_runner_sha256.lower(),
        **preflight["runtime_identity"],
        "provider_identity_sha256": preflight["provider_identity_sha256"],
        "diagnostic_session_id": args.session_id,
        "task_id": task_id,
        "profile": "questionnaire-authored Python/backend",
        "request_type": "full/formal planning-structure-only",
        "provider": EXPECTED_PROVIDER,
        "model": EXPECTED_MODEL,
        "result": result,
        "issues": list(issues),
        "planning_contract": _planning_contract_identity(),
        "execution": {
            "state": execution_state,
            "exit_code": execute_exit_code,
            "automatic_retry": False,
        },
        "task": {
            "task_id": task_id,
            "status": task_persistence["status"],
            "error_code": task_persistence["error_code"],
            "result_course_id": task_persistence["result_course_id"],
        },
        "dispatch": _summary_dispatch_from_fixture(fixture),
        "usage": dict(usage),
        "cost_approval": preflight["cost"],
        "knowledge_base": preflight["knowledge_base"],
        "fixture": {
            "status": "validated",
            "file_name": fixture_path.name,
            "file_sha256": fixture_file_sha,
            "internal_fixture_sha256": fixture["fixture_sha256"],
            "size_bytes": fixture_size,
            "maximum_size_bytes": FIXTURE_SIZE_LIMIT_BYTES,
            "schema_valid": True,
            "retained_file": str(Path(args.final_audit) / fixture_path.name),
            "retained_sha256": fixture_file_sha,
        },
        "artifacts": database_audit["artifact_counts"],
        "artifact_boundary": {"status": "ZERO_ARTIFACTS_VERIFIED"},
        "planning_meta": database_audit["planning_meta"],
        "agent_stages": database_audit["stage_records"],
        "task_persistence": task_persistence,
        "calls": _summary_calls_from_fixture(fixture),
        "privacy_scan": {
            "status": "passed",
            "fixture": "passed",
            "agent_log": "passed",
            "temporary_database_secret_scan": "passed",
            "persisted_summary": "passed",
            "runtime_output_policy": "discarded_by_supervisor",
        },
        "scope": {
            "planning_json_contract_only": True,
            "full_course_acceptance": False,
            "grounding_receipt_live_acceptance": False,
        },
        "cleanup": {
            "status": "pending_external_supervisor",
            "session_root_deleted": False,
            "database_deleted": False,
            "temporary_audit_deleted": False,
        },
        "gate_state": {
            "REAL_LLM": "NOT_VERIFIED",
            "overall_exit_gate": "FAIL",
            "phase7": "BLOCKED",
        },
    }


def _seal(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    final_audit = Path(args.final_audit)
    pending_audit = _pending_audit_path(final_audit)
    if SESSION_ID_RE.fullmatch(args.session_id or "") is None:
        raise SafeRunnerError("session_id_invalid")
    expected_audit_parent = validate_existing_path(
        Path.home() / ".codex" / "audits",
        expect_directory=True,
    )
    approved_audit_parent = validate_existing_path(
        final_audit.parent,
        expect_directory=True,
    )
    if (
        approved_audit_parent != expected_audit_parent
        or not final_audit.is_absolute()
        or str(final_audit).startswith("\\\\")
        or final_audit.name != args.session_id
    ):
        raise SafeRunnerError("final_audit_path_invalid")
    _assert_no_reparse_in_existing_tree(approved_audit_parent)
    approved_audit_parent_identity = _directory_identity(approved_audit_parent)
    if final_audit.exists() or final_audit.is_symlink():
        raise SafeRunnerError("final_audit_already_exists")
    if pending_audit.exists() or pending_audit.is_symlink():
        raise SafeRunnerError("pending_audit_already_exists")

    provider_values: dict[str, str] = {}
    secret_values: tuple[str, ...] = ()
    trusted_fixture_path: Path | None = None
    trusted_fixture_bytes: bytes | None = None
    execution_state = args.execution_state
    execute_exit_code = args.execute_exit_code
    try:
        preflight = _preflight_postrun(args)
        worktree = Path(args.worktree).resolve(strict=True)
        database_path = Path(args.database).resolve(strict=True)
        temporary_audit = Path(args.temporary_audit).resolve(strict=True)
        knowledge_base_path = worktree / "backend" / "app" / "data" / "knowledge_base"
        provider_values = parse_provider_env(Path(args.provider_env))
        configure_setup_environment(
            database_path=database_path,
            knowledge_base_path=knowledge_base_path,
        )
        prepare_approved_python_path(worktree)
        import app.agents.course_planning_agent as planning_module
        import app.agents.profile_diagnosis_agent as diagnosis_module
        import app.schemas.planning_diagnostic as fixture_schema_module
        import app.services.canonical_hash_service as canonical_hash_module

        validate_application_origins(
            worktree,
            (
                planning_module,
                diagnosis_module,
                fixture_schema_module,
                canonical_hash_module,
            ),
        )
        secret_values = (
            provider_values["OPENAI_COMPATIBLE_API_KEY"],
            planning_module.PHASE4_RAG_PLANNING_PROMPT,
            diagnosis_module.PROFILE_DIAGNOSIS_SYSTEM_PROMPT,
            USER_PRIVACY_CANARY,
            GOAL_PRIVACY_CANARY,
            grounding_privacy_canary(knowledge_base_path),
        )
        task_id = _unique_task_id(database_path)
        fixture_path = temporary_audit / f"{args.session_id}.json"
        fixture, fixture_bytes, fixture_file_sha, fixture_size = validate_fixture(
            fixture_path
        )
        database_audit = audit_database(database_path, task_id=task_id)
        persisted_log_text = database_audit.pop("persisted_log_text")
        binary_secret_scan(
            blobs=(database_path.read_bytes(),),
            secret_values=(
                secret_values[0],
                secret_values[1],
                secret_values[2],
                secret_values[5],
            ),
        )
        privacy_scan(
            fixture_bytes=fixture_bytes,
            persisted_log_text=persisted_log_text,
            secret_values=secret_values,
        )
        trusted_fixture_path = fixture_path
        trusted_fixture_bytes = fixture_bytes
        task_persistence = database_audit["task_persistence"]
        task_result = {
            "task_id": task_id,
            "status": task_persistence["status"],
            "error_code": task_persistence["error_code"],
            "result_course_id": task_persistence["result_course_id"],
        }
        result, issues = acceptance_result(
            task=task_result,
            fixture=fixture,
            database_audit=database_audit,
            expected_task_id=task_id,
            expected_session_id=args.session_id,
        )
        if execution_state != "completed" or execute_exit_code != 0:
            issues = sorted({*issues, "execute_process_failed"})
            result = "FAIL"
        try:
            usage = actual_usage_and_cost(
                fixture,
                input_price_cny_per_million=args.input_price_cny_per_million,
                output_price_cny_per_million=args.output_price_cny_per_million,
                approved_cost_limit_cny=args.approved_cost_limit_cny,
            )
        except SafeRunnerError as usage_error:
            usage = {
                "status": "unavailable",
                "error_code": usage_error.code,
            }
            issues = sorted({*issues, usage_error.code})
            result = "FAIL"
        summary = _acceptance_summary(
            args=args,
            preflight=preflight,
            task_id=task_id,
            fixture_path=fixture_path,
            fixture=fixture,
            fixture_file_sha=fixture_file_sha,
            fixture_size=fixture_size,
            database_audit=database_audit,
            result=result,
            issues=issues,
            usage=usage,
            execution_state=execution_state,
            execute_exit_code=execute_exit_code,
        )
        exit_code = 0 if result.startswith("PASS") else SAFE_EXIT_CODES["provider_contract_failed"]
    except SafeRunnerError as exc:
        summary = _safe_failure_summary(
            args=args,
            error_code=exc.code,
            execution_state=execution_state,
            execute_exit_code=execute_exit_code,
        )
        trusted_fixture_path = None
        trusted_fixture_bytes = None
        exit_code = SAFE_EXIT_CODES[exc.exit_class]
    except BaseException:
        summary = _safe_failure_summary(
            args=args,
            error_code="planning_live_seal_failed",
            execution_state=execution_state,
            execute_exit_code=execute_exit_code,
        )
        trusted_fixture_path = None
        trusted_fixture_bytes = None
        exit_code = SAFE_EXIT_CODES["diagnostic_audit_failed"]
    finally:
        for key in PROVIDER_ENV_KEYS:
            os.environ[key] = "" if key != "LLM_PROVIDER" else "none"
        os.environ["PLANNING_DIAGNOSTIC_OBSERVABILITY_ALLOWED"] = "false"

    fixture_name = trusted_fixture_path.name if trusted_fixture_path is not None else None
    payloads = _audit_file_payloads(
        summary=summary,
        fixture_name=fixture_name,
        fixture_bytes=trusted_fixture_bytes,
    )
    privacy_scan(
        fixture_bytes=trusted_fixture_bytes or b"{}",
        persisted_log_text="",
        secret_values=secret_values,
        additional_bytes=tuple(payloads.values()),
    )
    _write_audit_directory_atomic(
        target=pending_audit,
        payloads=payloads,
        audit_parent=approved_audit_parent,
        audit_parent_identity=approved_audit_parent_identity,
    )
    return summary, exit_code


def _read_verified_audit_directory(
    path: Path,
    *,
    expected_directory_identity: tuple[int, int] | None = None,
    verified_child_identities_out: dict[str, tuple[int, int]] | None = None,
) -> tuple[dict[str, Any], str | None, bytes | None]:
    if verified_child_identities_out is not None:
        verified_child_identities_out.clear()
    resolved = validate_existing_path(path, expect_directory=True)
    _assert_no_reparse_in_existing_tree(resolved, include_descendants=True)
    directory_handle: int | None = None
    child_streams: dict[str, tuple[Any, tuple[int, int]]] = {}
    try:
        if os.name == "nt":
            identity_to_pin = (
                expected_directory_identity
                if expected_directory_identity is not None
                else _directory_identity(resolved)
            )
            try:
                directory_handle = _win_open_verified_directory_handle(
                    resolved,
                    expected_identity=identity_to_pin,
                )
                initial_directory_identity = _win_information_identity(
                    _win_handle_information(directory_handle)
                )
            except OSError as exc:
                code = (
                    "pending_audit_directory_changed"
                    if expected_directory_identity is not None
                    else "pending_audit_identity_unavailable"
                )
                raise SafeRunnerError(code) from exc
            if (
                expected_directory_identity is not None
                and initial_directory_identity != expected_directory_identity
            ):
                raise SafeRunnerError("pending_audit_directory_changed")
            try:
                child_names = tuple(item.name for item in resolved.iterdir())
            except OSError as exc:
                raise SafeRunnerError("pending_audit_read_failed") from exc
            if (
                len(child_names) > 16
                or len(child_names) != len(set(child_names))
                or any(not _win_valid_leaf(name) for name in child_names)
            ):
                raise SafeRunnerError("pending_audit_file_set_invalid")
            names = set(child_names)
        else:
            try:
                initial_directory_stat = resolved.stat()
                initial_directory_identity = (
                    initial_directory_stat.st_dev,
                    initial_directory_stat.st_ino,
                )
            except OSError as exc:
                raise SafeRunnerError("pending_audit_identity_unavailable") from exc
            if (
                expected_directory_identity is not None
                and initial_directory_identity != expected_directory_identity
            ):
                raise SafeRunnerError("pending_audit_directory_changed")
            children = tuple(resolved.iterdir())
            if any(
                not item.is_file() or item.is_symlink() or _is_reparse_point(item)
                for item in children
            ):
                raise SafeRunnerError("pending_audit_file_set_invalid")
            child_names = tuple(item.name for item in children)
            names = set(child_names)

        payloads: dict[str, bytes] = {}
        verified_child_identities: dict[str, tuple[int, int]] = {}
        try:
            if os.name == "nt":
                if directory_handle is None:
                    raise OSError("planning_live_directory_handle_missing")
                for name in child_names:
                    child_streams[name] = _win_open_relative_read_stream(
                        directory_handle,
                        name,
                    )
                for name, (stream, expected_identity) in child_streams.items():
                    borrowed_handle = msvcrt.get_osfhandle(stream.fileno())
                    before = _win_handle_information(borrowed_handle)
                    if (
                        not _win_information_matches_type(before, directory=False)
                        or _win_information_identity(before) != expected_identity
                    ):
                        raise SafeRunnerError("pending_audit_file_changed")
                    data = stream.read()
                    after = _win_handle_information(borrowed_handle)
                    if (
                        _win_file_information_fingerprint(before)
                        != _win_file_information_fingerprint(after)
                        or len(data)
                        != _win_file_information_fingerprint(after)[1]
                    ):
                        raise SafeRunnerError("pending_audit_file_changed")
                    payloads[name] = data
                    verified_child_identities[name] = expected_identity
                final_directory_identity = _win_information_identity(
                    _win_handle_information(directory_handle)
                )
                final_names = {item.name for item in resolved.iterdir()}
            else:
                for child in children:
                    before = child.stat()
                    data = child.read_bytes()
                    after = child.stat()
                    before_identity = (
                        before.st_dev,
                        before.st_ino,
                        before.st_size,
                        before.st_mtime_ns,
                    )
                    after_identity = (
                        after.st_dev,
                        after.st_ino,
                        after.st_size,
                        after.st_mtime_ns,
                    )
                    if before_identity != after_identity or len(data) != after.st_size:
                        raise SafeRunnerError("pending_audit_file_changed")
                    payloads[child.name] = data
                    verified_child_identities[child.name] = (
                        int(after.st_dev),
                        int(after.st_ino),
                    )
                final_directory_stat = resolved.stat()
                final_directory_identity = (
                    final_directory_stat.st_dev,
                    final_directory_stat.st_ino,
                )
                final_names = {item.name for item in resolved.iterdir()}
        except SafeRunnerError:
            raise
        except OSError as exc:
            raise SafeRunnerError("pending_audit_read_failed") from exc
        if initial_directory_identity != final_directory_identity or final_names != names:
            raise SafeRunnerError("pending_audit_directory_changed")
        if verified_child_identities_out is not None:
            verified_child_identities_out.update(verified_child_identities)
        if len(child_names) not in {2, 3}:
            raise SafeRunnerError("pending_audit_file_set_invalid")
        if not {"safe-summary.json", "SHA256SUMS.txt"}.issubset(names):
            raise SafeRunnerError("pending_audit_file_set_invalid")
        fixture_names = names - {"safe-summary.json", "SHA256SUMS.txt"}
        if len(fixture_names) > 1:
            raise SafeRunnerError("pending_audit_file_set_invalid")

        try:
            manifest_lines = payloads["SHA256SUMS.txt"].decode("ascii").splitlines()
        except (KeyError, UnicodeError) as exc:
            raise SafeRunnerError("pending_audit_manifest_invalid") from exc
        manifest: dict[str, str] = {}
        for line in manifest_lines:
            match = re.fullmatch(
                r"([0-9a-f]{64})  ([A-Za-z0-9][A-Za-z0-9._-]{0,127})",
                line,
            )
            if match is None or match.group(2) in manifest:
                raise SafeRunnerError("pending_audit_manifest_invalid")
            manifest[match.group(2)] = match.group(1)
        expected_manifest_names = names - {"SHA256SUMS.txt"}
        if set(manifest) != expected_manifest_names:
            raise SafeRunnerError("pending_audit_manifest_invalid")
        for name, digest in manifest.items():
            if sha256_bytes(payloads[name]) != digest:
                raise SafeRunnerError("pending_audit_hash_mismatch")
        try:
            summary = json.loads(payloads["safe-summary.json"].decode("utf-8"))
        except (KeyError, UnicodeError, json.JSONDecodeError) as exc:
            raise SafeRunnerError("pending_audit_summary_invalid") from exc
        if not isinstance(summary, dict):
            raise SafeRunnerError("pending_audit_summary_invalid")
        if payloads["safe-summary.json"] != canonical_json_bytes(summary):
            raise SafeRunnerError("pending_audit_summary_not_canonical")
        fixture_name = next(iter(fixture_names), None)
        fixture_bytes = payloads[fixture_name] if fixture_name else None
        if fixture_bytes is not None and len(fixture_bytes) > FIXTURE_SIZE_LIMIT_BYTES:
            raise SafeRunnerError("fixture_too_large")
        return summary, fixture_name, fixture_bytes
    finally:
        close_ok = True
        for stream, _ in child_streams.values():
            try:
                stream.close()
            except OSError:
                close_ok = False
        close_ok = _win_close_handle(directory_handle) and close_ok
        if not close_ok:
            raise SafeRunnerError("pending_audit_read_failed")


def _read_verified_live_audit_directory(
    path: Path,
    *,
    expected_directory_identity: tuple[int, int] | None = None,
    verified_child_identities_out: dict[str, tuple[int, int]] | None = None,
) -> tuple[dict[str, Any], str | None, bytes | None]:
    if verified_child_identities_out is not None:
        verified_child_identities_out.clear()
    verified_child_identities: dict[str, tuple[int, int]] = {}
    try:
        summary, fixture_name, fixture_bytes = _read_verified_audit_directory(
            path,
            expected_directory_identity=expected_directory_identity,
            verified_child_identities_out=verified_child_identities,
        )
    except SafeRunnerError:
        if verified_child_identities_out is not None:
            verified_child_identities_out.update(verified_child_identities)
        raise
    if verified_child_identities_out is not None:
        verified_child_identities_out.update(verified_child_identities)
    if (
        summary.get("report_version") != "planning.only.live.acceptance.v1"
        or summary.get("result") not in {"PASS_CLEAN", "PASS_REPAIRED", "FAIL"}
        or summary.get("gate_state")
        != {
            "REAL_LLM": "NOT_VERIFIED",
            "overall_exit_gate": "FAIL",
            "phase7": "BLOCKED",
        }
        or summary.get("scope")
        != {
            "planning_json_contract_only": True,
            "full_course_acceptance": False,
            "grounding_receipt_live_acceptance": False,
        }
    ):
        raise SafeRunnerError("audit_summary_contract_invalid")
    fixture_meta = summary.get("fixture")
    if not isinstance(fixture_meta, Mapping):
        raise SafeRunnerError("audit_fixture_summary_invalid")
    if fixture_name is None or fixture_bytes is None:
        if "planning_contract" in summary:
            raise SafeRunnerError("audit_planning_contract_invalid")
        forbidden_fixture_claims = {
            "file_name",
            "file_sha256",
            "retained_file",
            "retained_sha256",
            "internal_fixture_sha256",
            "size_bytes",
        }
        forbidden_evidence_claims = {
            "task_id",
            "task",
            "task_persistence",
            "dispatch",
            "calls",
            "usage",
            "artifacts",
            "planning_meta",
            "agent_stages",
        }
        issues = summary.get("issues")
        if fixture_meta.get("status") != "unavailable" or any(
            key in fixture_meta for key in forbidden_fixture_claims
        ) or any(
            key in summary for key in forbidden_evidence_claims
        ) or summary.get("result") != "FAIL" or not isinstance(issues, list) or not issues or any(
            not isinstance(issue, str)
            or re.fullmatch(r"[a-z][a-z0-9_]{0,95}", issue) is None
            for issue in issues
        ):
            raise SafeRunnerError("audit_fixture_summary_invalid")
        return summary, None, None
    fixture, file_sha, size = _validate_fixture_bytes(fixture_bytes)
    if (
        fixture_meta.get("status") != "validated"
        or fixture_meta.get("schema_valid") is not True
        or fixture_meta.get("file_name") != fixture_name
        or fixture_meta.get("file_sha256") != file_sha
        or fixture_meta.get("retained_sha256") != file_sha
        or fixture_meta.get("size_bytes") != size
        or fixture_meta.get("maximum_size_bytes") != FIXTURE_SIZE_LIMIT_BYTES
        or fixture_meta.get("internal_fixture_sha256")
        != fixture.get("fixture_sha256")
    ):
        raise SafeRunnerError("audit_fixture_summary_mismatch")
    retained_file = fixture_meta.get("retained_file")
    summary_session_id = summary.get("diagnostic_session_id")
    if (
        not isinstance(retained_file, str)
        or not isinstance(summary_session_id, str)
        or SESSION_ID_RE.fullmatch(summary_session_id) is None
        or Path(retained_file)
        != path.parent / summary_session_id / fixture_name
    ):
        raise SafeRunnerError("audit_fixture_summary_mismatch")
    if summary.get("planning_contract") != _planning_contract_identity():
        raise SafeRunnerError("audit_planning_contract_invalid")
    expected_usage, usage_error_code = _summary_usage_from_fixture(fixture)
    issues = summary.get("issues")
    if (
        summary_session_id != fixture.get("diagnostic_session_id")
        or summary.get("task_id") != fixture.get("task_id")
        or summary.get("provider") != EXPECTED_PROVIDER
        or summary.get("model") != EXPECTED_MODEL
        or summary.get("dispatch") != _summary_dispatch_from_fixture(fixture)
        or summary.get("calls") != _summary_calls_from_fixture(fixture)
        or summary.get("usage") != expected_usage
        or not isinstance(issues, list)
        or any(not isinstance(issue, str) for issue in issues)
        or (
            usage_error_code is not None
            and (
                summary.get("result") != "FAIL"
                or usage_error_code not in issues
            )
        )
    ):
        raise SafeRunnerError("audit_summary_fixture_reconciliation_failed")
    result = str(summary.get("result") or "")
    if result in {"PASS_CLEAN", "PASS_REPAIRED"}:
        expected_evidence = _expected_pass_summary_evidence(fixture, result)
        validated_result, validated_issues = acceptance_result(
            task=expected_evidence["task"],
            fixture=fixture,
                database_audit={
                    "stage_records": expected_evidence["agent_stages"],
                    "agent_totals": expected_evidence["agent_totals"],
                    "planning_meta": expected_evidence["planning_meta"],
                    "task_persistence": expected_evidence["task_persistence"],
                },
            expected_task_id=int(fixture["task_id"]),
            expected_session_id=str(fixture["diagnostic_session_id"]),
        )
        expected_cost_approval = approved_cost_bound(
            input_price_cny_per_million=FROZEN_INPUT_PRICE_CNY_PER_MILLION,
            output_price_cny_per_million=FROZEN_OUTPUT_PRICE_CNY_PER_MILLION,
            context_token_limit=FROZEN_CONTEXT_TOKEN_LIMIT,
            approved_cost_limit_cny=FROZEN_APPROVED_COST_LIMIT_CNY,
        )
        if (
            validated_result != result
            or validated_issues
            or issues != []
            or summary.get("execution")
            != {
                "state": "completed",
                "exit_code": 0,
                "automatic_retry": False,
            }
            or summary.get("task") != expected_evidence["task"]
            or summary.get("task_persistence")
            != expected_evidence["task_persistence"]
            or summary.get("agent_stages") != expected_evidence["agent_stages"]
            or summary.get("planning_meta") != expected_evidence["planning_meta"]
            or summary.get("artifacts") != expected_evidence["artifacts"]
            or summary.get("artifact_boundary")
            != expected_evidence["artifact_boundary"]
            or summary.get("privacy_scan") != expected_evidence["privacy_scan"]
            or summary.get("cost_approval") != expected_cost_approval
            or SHA256_RE.fullmatch(
                str(summary.get("provider_identity_sha256") or "")
            )
            is None
        ):
            raise SafeRunnerError("audit_pass_evidence_invalid")
    elif not issues:
        raise SafeRunnerError("audit_fail_evidence_invalid")
    return summary, fixture_name, fixture_bytes


def _win_remove_audit_directory_nonrecursive(
    path: Path,
    *,
    audit_parent: Path,
    audit_parent_identity: tuple[int, int],
    expected_directory_identity: tuple[int, int] | None,
    expected_child_identities: Mapping[str, tuple[int, int]] | None,
) -> bool:
    parent_handle: int | None = None
    directory_handle: int | None = None
    child_handles: dict[str, int] = {}
    operation_ok = True
    try:
        parent_handle = _win_open_verified_directory_handle(
            audit_parent,
            expected_identity=audit_parent_identity,
        )
        opened = _win_open_relative_handle(
            parent_handle,
            path.name,
            directory=True,
            create=False,
            delete_access=True,
            allow_missing=True,
        )
        if opened is None:
            parent_closed = _win_close_handle(parent_handle)
            parent_handle = None
            return bool(expected_directory_identity is None and parent_closed)
        directory_handle, directory_identity = opened
        if (
            expected_directory_identity is None
            or directory_identity != expected_directory_identity
        ):
            return False
        try:
            child_names = tuple(child.name for child in path.iterdir())
        except OSError:
            return False
        if (
            len(child_names) > 16
            or len(child_names) != len(set(child_names))
            or any(not _win_valid_leaf(name) for name in child_names)
            or (
                expected_child_identities is not None
                and set(child_names) != set(expected_child_identities)
            )
        ):
            return False
        child_identities = (
            dict(expected_child_identities)
            if expected_child_identities is not None
            else {}
        )
        if expected_child_identities is None:
            for name in child_names:
                identity_handle: int | None = None
                try:
                    identity_handle, child_identity = _win_open_path_handle(
                        path / name,
                        directory=False,
                    )
                    child_identities[name] = child_identity
                finally:
                    _win_close_handle(identity_handle)
        for name in child_names:
            child = _win_open_relative_handle(
                directory_handle,
                name,
                directory=False,
                create=False,
                delete_access=True,
                allow_missing=False,
            )
            if child is None:
                return False
            child_handle, child_identity = child
            if child_identity != child_identities.get(name):
                _win_close_handle(child_handle)
                return False
            child_handles[name] = child_handle
        try:
            final_names = {child.name for child in path.iterdir()}
        except OSError:
            return False
        if final_names != set(child_names):
            return False
        for name in child_names:
            child_handle = child_handles[name]
            if not _win_request_delete_handle(child_handle):
                return False
            if not _win_close_handle(child_handle):
                return False
            del child_handles[name]
        operation_ok = _win_request_delete_handle(directory_handle) and operation_ok
        operation_ok = _win_close_handle(directory_handle) and operation_ok
        directory_handle = None
        operation_ok = _win_close_handle(parent_handle) and operation_ok
        parent_handle = None
        return operation_ok
    except (OSError, SafeRunnerError, ValueError):
        return False
    finally:
        for child_handle in child_handles.values():
            operation_ok = _win_close_handle(child_handle) and operation_ok
        operation_ok = _win_close_handle(directory_handle) and operation_ok
        operation_ok = _win_close_handle(parent_handle) and operation_ok


def _win_rename_guarded_directory(
    source: Path,
    target: Path,
    *,
    audit_parent: Path,
    audit_parent_identity: tuple[int, int],
    expected_directory_identity: tuple[int, int],
    expected_child_identities: Mapping[str, tuple[int, int]],
    expected_payloads: Mapping[str, bytes],
) -> bool:
    parent_handle: int | None = None
    source_handle: int | None = None
    pre_rename_streams: dict[str, Any] = {}
    published_streams: dict[str, Any] = {}
    renamed = False
    verified = False
    operation_ok = True
    try:
        if (
            source.parent != audit_parent
            or target.parent != audit_parent
            or not expected_child_identities
            or set(expected_payloads) != set(expected_child_identities)
            or len(expected_child_identities) > 16
            or any(not _win_valid_leaf(name) for name in expected_child_identities)
        ):
            return False
        parent_handle = _win_open_verified_directory_handle(
            audit_parent,
            expected_identity=audit_parent_identity,
        )
        existing_target = _win_open_relative_handle(
            parent_handle,
            target.name,
            directory=True,
            create=False,
            allow_missing=True,
        )
        if existing_target is not None:
            _win_close_handle(existing_target[0])
            return False
        opened = _win_open_relative_handle(
            parent_handle,
            source.name,
            directory=True,
            create=False,
            delete_access=True,
            allow_missing=False,
        )
        if opened is None:
            return False
        source_handle, source_identity = opened
        if source_identity != expected_directory_identity:
            return False
        for name, expected_identity in expected_child_identities.items():
            stream, child_identity = _win_open_relative_read_stream(
                source_handle,
                name,
            )
            pre_rename_streams[name] = stream
            borrowed_handle = msvcrt.get_osfhandle(stream.fileno())
            before = _win_handle_information(borrowed_handle)
            data = stream.read(len(expected_payloads[name]) + 1)
            after = _win_handle_information(borrowed_handle)
            if (
                child_identity != expected_identity
                or _win_file_information_fingerprint(before)
                != _win_file_information_fingerprint(after)
                or data != expected_payloads[name]
                or len(data) != _win_file_information_fingerprint(after)[1]
            ):
                return False
        if {entry.name for entry in source.iterdir()} != set(expected_child_identities):
            return False
        existing_target = _win_open_relative_handle(
            parent_handle,
            target.name,
            directory=True,
            create=False,
            allow_missing=True,
        )
        if existing_target is not None:
            _win_close_handle(existing_target[0])
            return False
        for name in tuple(pre_rename_streams):
            stream = pre_rename_streams.pop(name)
            stream.close()
        renamed = _win_rename_handle(
            handle=source_handle,
            directory_handle=parent_handle,
            destination_leaf=target.name,
        )
        if not renamed:
            return False
        published_directory = _win_open_relative_handle(
            parent_handle,
            target.name,
            directory=True,
            create=False,
            share_delete=True,
            allow_missing=False,
        )
        if published_directory is None:
            return False
        published_directory_handle, published_directory_identity = published_directory
        _win_close_handle(published_directory_handle)
        if (
            _win_information_identity(_win_handle_information(source_handle))
            != expected_directory_identity
            or published_directory_identity != expected_directory_identity
            or {entry.name for entry in target.iterdir()}
            != set(expected_child_identities)
        ):
            return False
        for name, expected_identity in expected_child_identities.items():
            stream, current_identity = _win_open_relative_read_stream(
                source_handle,
                name,
                delete_access=True,
            )
            published_streams[name] = stream
            borrowed_handle = msvcrt.get_osfhandle(stream.fileno())
            before = _win_handle_information(borrowed_handle)
            data = stream.read(len(expected_payloads[name]) + 1)
            after = _win_handle_information(borrowed_handle)
            if (
                current_identity != expected_identity
                or _win_file_information_fingerprint(before)
                != _win_file_information_fingerprint(after)
                or data != expected_payloads[name]
                or len(data) != _win_file_information_fingerprint(after)[1]
            ):
                return False
        _revalidate_approved_audit_parent(audit_parent, audit_parent_identity)
        verified = True
    except (OSError, SafeRunnerError, ValueError):
        return False
    finally:
        if renamed and not verified and source_handle is not None:
            handled_names: set[str] = set()
            for name, stream in tuple(published_streams.items()):
                try:
                    operation_ok = _win_request_delete_handle(
                        msvcrt.get_osfhandle(stream.fileno())
                    ) and operation_ok
                except (OSError, ValueError):
                    operation_ok = False
                try:
                    stream.close()
                except OSError:
                    operation_ok = False
                published_streams.pop(name, None)
                handled_names.add(name)
            for name in set(expected_payloads) - handled_names:
                child_handle: int | None = None
                try:
                    child = _win_open_relative_handle(
                        source_handle,
                        name,
                        directory=False,
                        create=False,
                        delete_access=True,
                        allow_missing=True,
                    )
                    if child is not None:
                        child_handle = child[0]
                        operation_ok = _win_request_delete_handle(child_handle) and operation_ok
                except (OSError, ValueError):
                    operation_ok = False
                finally:
                    operation_ok = _win_close_handle(child_handle) and operation_ok
            operation_ok = _win_request_delete_handle(source_handle) and operation_ok
        for stream in pre_rename_streams.values():
            try:
                stream.close()
            except OSError:
                operation_ok = False
        for stream in published_streams.values():
            try:
                stream.close()
            except OSError:
                operation_ok = False
        source_closed = _win_close_handle(source_handle)
        parent_closed = _win_close_handle(parent_handle)
    return bool(renamed and verified and operation_ok and source_closed and parent_closed)


def _remove_audit_directory_nonrecursive(
    path: Path,
    *,
    audit_parent: Path,
    audit_parent_identity: tuple[int, int],
    expected_directory_identity: tuple[int, int] | None = None,
    expected_child_identities: Mapping[str, tuple[int, int]] | None = None,
) -> bool:
    resolved_parent = _revalidate_approved_audit_parent(
        audit_parent,
        audit_parent_identity,
    )
    if path.parent != resolved_parent:
        raise SafeRunnerError("audit_mutation_scope_invalid")
    if os.name == "nt":
        return _win_remove_audit_directory_nonrecursive(
            path,
            audit_parent=audit_parent,
            audit_parent_identity=audit_parent_identity,
            expected_directory_identity=expected_directory_identity,
            expected_child_identities=expected_child_identities,
        )
    if not path.exists() and not path.is_symlink():
        return expected_directory_identity is None
    try:
        if _is_reparse_point(path) or not path.is_dir():
            return False
    except SafeRunnerError:
        return False
    if path.is_symlink():
        return not path.exists() and not path.is_symlink()
    directory_identity = _directory_identity(path)
    if (
        expected_directory_identity is not None
        and directory_identity != expected_directory_identity
    ):
        return False
    try:
        children = tuple(path.iterdir())
        if any(
            not child.is_file()
            or child.is_symlink()
            or _is_reparse_point(child)
            for child in children
        ):
            return False
        child_identities = {
            child.name: (int(child.stat().st_dev), int(child.stat().st_ino))
            for child in children
        }
        if (
            expected_child_identities is not None
            and child_identities != dict(expected_child_identities)
        ):
            return False
        for child in children:
            _revalidate_guarded_audit_directory(
                path,
                audit_parent=audit_parent,
                audit_parent_identity=audit_parent_identity,
                directory_identity=directory_identity,
            )
            if (
                not child.is_file()
                or child.is_symlink()
                or _is_reparse_point(child)
                or (int(child.stat().st_dev), int(child.stat().st_ino))
                != child_identities[child.name]
            ):
                return False
            child.unlink(missing_ok=True)
        _revalidate_guarded_audit_directory(
            path,
            audit_parent=audit_parent,
            audit_parent_identity=audit_parent_identity,
            directory_identity=directory_identity,
        )
        if next(path.iterdir(), None) is not None:
            return False
        path.rmdir()
        return not path.exists() and not path.is_symlink()
    except OSError:
        return False


def _audit_identity_matches(summary: Mapping[str, Any], args: argparse.Namespace) -> bool:
    return bool(
        summary.get("diagnostic_session_id") == args.session_id
        and summary.get("baseline_commit") == args.expected_head
        and summary.get("runner_sha256") == args.expected_runner_sha256.lower()
        and summary.get("supervisor_sha256")
        == args.expected_supervisor_sha256.lower()
        and summary.get("python_executable_sha256")
        == args.expected_python_sha256.lower()
    )


def _audit_payload_fingerprint(
    summary: Mapping[str, Any],
    fixture_name: str | None,
    fixture_bytes: bytes | None,
) -> str:
    return sha256_bytes(
        canonical_json_bytes(
            {
                "summary": summary,
                "fixture_name": fixture_name,
                "fixture_sha256": (
                    sha256_bytes(fixture_bytes) if fixture_bytes is not None else None
                ),
            }
        )
    )


def _assert_final_publication_summary(summary: Mapping[str, Any]) -> None:
    cleanup = summary.get("cleanup")
    finalization = summary.get("finalization")
    if (
        not isinstance(cleanup, Mapping)
        or cleanup.get("status") != "completed"
        or cleanup.get("attempt_code") != "completed"
        or cleanup.get("session_root_deleted") is not True
        or cleanup.get("database_deleted") is not True
        or cleanup.get("temporary_audit_deleted") is not True
        or not isinstance(finalization, Mapping)
        or finalization.get("status") != "published"
        or finalization.get("automatic_provider_rerun") is not False
        or finalization.get("planning_result_before_cleanup")
        != summary.get("result")
        or "cleanup_not_verified" in set(summary.get("issues") or [])
    ):
        raise SafeRunnerError("final_publication_summary_invalid")


def _reconcile_writer_staging(
    *,
    staging: Path,
    target: Path,
    args: argparse.Namespace,
    privacy_values: Sequence[str],
    audit_parent: Path,
    audit_parent_identity: tuple[int, int],
    require_final_publication: bool = False,
) -> None:
    resolved_parent = _revalidate_approved_audit_parent(
        audit_parent,
        audit_parent_identity,
    )
    if staging.parent != resolved_parent or target.parent != resolved_parent:
        raise SafeRunnerError("audit_mutation_scope_invalid")
    if not staging.exists() and not staging.is_symlink():
        return
    stage_directory_identity = _directory_identity(staging)
    stage_child_identities: dict[str, tuple[int, int]] = {}
    try:
        stage_summary, stage_fixture_name, stage_fixture = (
            _read_verified_live_audit_directory(
                staging,
                expected_directory_identity=stage_directory_identity,
                verified_child_identities_out=stage_child_identities,
            )
        )
    except SafeRunnerError as exc:
        if exc.code == "pending_audit_directory_changed":
            raise SafeRunnerError("finalization_staging_identity_mismatch") from exc
        if not stage_child_identities:
            raise SafeRunnerError("finalization_staging_cleanup_failed") from exc
        if not _remove_audit_directory_nonrecursive(
            staging,
            audit_parent=audit_parent,
            audit_parent_identity=audit_parent_identity,
            expected_directory_identity=stage_directory_identity,
            expected_child_identities=stage_child_identities,
        ):
            raise SafeRunnerError("finalization_staging_cleanup_failed")
        return
    if not _audit_identity_matches(stage_summary, args):
        raise SafeRunnerError("finalization_staging_identity_mismatch")
    if require_final_publication:
        _assert_final_publication_summary(stage_summary)
    privacy_scan(
        fixture_bytes=stage_fixture or b"{}",
        persisted_log_text="",
        secret_values=privacy_values,
        additional_bytes=(canonical_json_bytes(stage_summary),),
    )
    stage_payloads = _audit_file_payloads(
        summary=stage_summary,
        fixture_name=stage_fixture_name,
        fixture_bytes=stage_fixture,
    )
    if target.exists() or target.is_symlink():
        target_identity = _directory_identity(target)
        target_summary, target_fixture_name, target_fixture = (
            _read_verified_live_audit_directory(
                target,
                expected_directory_identity=target_identity,
            )
        )
        _revalidate_guarded_audit_directory(
            target,
            audit_parent=audit_parent,
            audit_parent_identity=audit_parent_identity,
            directory_identity=target_identity,
        )
        if not _audit_identity_matches(target_summary, args):
            raise SafeRunnerError("finalization_staging_target_identity_mismatch")
        if require_final_publication:
            _assert_final_publication_summary(target_summary)
        privacy_scan(
            fixture_bytes=target_fixture or b"{}",
            persisted_log_text="",
            secret_values=privacy_values,
            additional_bytes=(canonical_json_bytes(target_summary),),
        )
        if _audit_payload_fingerprint(
            stage_summary,
            stage_fixture_name,
            stage_fixture,
        ) != _audit_payload_fingerprint(
            target_summary,
            target_fixture_name,
            target_fixture,
        ):
            raise SafeRunnerError("finalization_staging_conflict")
        if not _remove_audit_directory_nonrecursive(
            staging,
            audit_parent=audit_parent,
            audit_parent_identity=audit_parent_identity,
            expected_directory_identity=stage_directory_identity,
            expected_child_identities=stage_child_identities,
        ):
            raise SafeRunnerError("finalization_staging_cleanup_failed")
        return
    _revalidate_guarded_audit_directory(
        staging,
        audit_parent=audit_parent,
        audit_parent_identity=audit_parent_identity,
        directory_identity=stage_directory_identity,
    )
    if target.exists() or target.is_symlink():
        raise SafeRunnerError("finalization_staging_target_changed")
    if os.name == "nt":
        promoted = _win_rename_guarded_directory(
            staging,
            target,
            audit_parent=audit_parent,
            audit_parent_identity=audit_parent_identity,
            expected_directory_identity=stage_directory_identity,
            expected_child_identities=stage_child_identities,
            expected_payloads=stage_payloads,
        )
        if not promoted:
            raise SafeRunnerError("finalization_staging_promotion_failed")
    else:
        _revalidate_approved_audit_parent(audit_parent, audit_parent_identity)
        os.rename(staging, target)
    target_identity = _directory_identity(target)
    target_child_identities: dict[str, tuple[int, int]] = {}
    promoted_summary, promoted_fixture_name, promoted_fixture = (
        _read_verified_live_audit_directory(
            target,
            expected_directory_identity=target_identity,
            verified_child_identities_out=target_child_identities,
        )
    )
    if _audit_payload_fingerprint(
        stage_summary,
        stage_fixture_name,
        stage_fixture,
    ) != _audit_payload_fingerprint(
        promoted_summary,
        promoted_fixture_name,
        promoted_fixture,
    ):
        raise SafeRunnerError("finalization_staging_promotion_failed")
    _revalidate_guarded_audit_directory(
        target,
        audit_parent=audit_parent,
        audit_parent_identity=audit_parent_identity,
        directory_identity=target_identity,
    )
    if not _audit_identity_matches(promoted_summary, args):
        raise SafeRunnerError("finalization_staging_promotion_failed")
    if require_final_publication:
        _assert_final_publication_summary(promoted_summary)


def _remove_reconciled_residual(
    *,
    residual: Path,
    args: argparse.Namespace,
    privacy_values: Sequence[str],
    final_fixture_name: str | None,
    final_fixture_bytes: bytes | None,
    audit_parent: Path,
    audit_parent_identity: tuple[int, int],
) -> None:
    resolved_parent = _revalidate_approved_audit_parent(
        audit_parent,
        audit_parent_identity,
    )
    if residual.parent != resolved_parent:
        raise SafeRunnerError("audit_mutation_scope_invalid")
    if not residual.exists() and not residual.is_symlink():
        return
    residual_identity = _directory_identity(residual)
    residual_child_identities: dict[str, tuple[int, int]] = {}
    try:
        summary, fixture_name, fixture_bytes = _read_verified_live_audit_directory(
            residual,
            expected_directory_identity=residual_identity,
            verified_child_identities_out=residual_child_identities,
        )
    except SafeRunnerError as exc:
        if exc.code == "pending_audit_directory_changed":
            raise SafeRunnerError("finalization_residual_identity_mismatch") from exc
        if not residual_child_identities:
            raise SafeRunnerError("finalization_residual_cleanup_failed") from exc
        if not _remove_audit_directory_nonrecursive(
            residual,
            audit_parent=audit_parent,
            audit_parent_identity=audit_parent_identity,
            expected_directory_identity=residual_identity,
            expected_child_identities=residual_child_identities,
        ):
            raise SafeRunnerError("finalization_residual_cleanup_failed")
        return
    if not _audit_identity_matches(summary, args):
        raise SafeRunnerError("finalization_residual_identity_mismatch")
    _revalidate_guarded_audit_directory(
        residual,
        audit_parent=audit_parent,
        audit_parent_identity=audit_parent_identity,
        directory_identity=residual_identity,
    )
    privacy_scan(
        fixture_bytes=fixture_bytes or b"{}",
        persisted_log_text="",
        secret_values=privacy_values,
        additional_bytes=(canonical_json_bytes(summary),),
    )
    if fixture_name != final_fixture_name or fixture_bytes != final_fixture_bytes:
        raise SafeRunnerError("finalization_residual_fixture_mismatch")
    if not _remove_audit_directory_nonrecursive(
        residual,
        audit_parent=audit_parent,
        audit_parent_identity=audit_parent_identity,
        expected_directory_identity=residual_identity,
        expected_child_identities=residual_child_identities,
    ):
        raise SafeRunnerError("finalization_residual_cleanup_failed")


def _finalize_privacy_values(worktree: Path) -> tuple[str, ...]:
    for key in PROVIDER_ENV_KEYS:
        os.environ[key] = "" if key != "LLM_PROVIDER" else "none"
    os.environ["PLANNING_DIAGNOSTIC_OBSERVABILITY_ALLOWED"] = "false"
    prepare_approved_python_path(worktree)
    import app.agents.course_planning_agent as planning_module
    import app.agents.profile_diagnosis_agent as diagnosis_module

    validate_application_origins(worktree, (planning_module, diagnosis_module))
    return (
        planning_module.PHASE4_RAG_PLANNING_PROMPT,
        diagnosis_module.PROFILE_DIAGNOSIS_SYSTEM_PROMPT,
        USER_PRIVACY_CANARY,
        GOAL_PRIVACY_CANARY,
        grounding_privacy_canary(
            worktree / "backend" / "app" / "data" / "knowledge_base"
        ),
    )


def _validated_finalize_scope(
    args: argparse.Namespace,
) -> tuple[Path, Path, tuple[str, ...], tuple[int, int]]:
    worktree = Path(args.worktree)
    final_audit = Path(args.final_audit)
    if SESSION_ID_RE.fullmatch(args.session_id or "") is None:
        raise SafeRunnerError("session_id_invalid")
    validate_git_baseline(
        worktree,
        args.expected_head,
        args.expected_runner_sha256,
    )
    validate_runtime_identity(
        worktree=worktree.resolve(strict=True),
        expected_supervisor_sha256=args.expected_supervisor_sha256,
        expected_python_sha256=args.expected_python_sha256,
    )
    expected_audit_parent = (Path.home() / ".codex" / "audits").resolve(strict=True)
    resolved_final_parent = validate_existing_path(
        final_audit.parent,
        expect_directory=True,
    )
    if (
        resolved_final_parent != expected_audit_parent
        or final_audit.name != args.session_id
        or not final_audit.is_absolute()
        or str(final_audit).startswith("\\\\")
    ):
        raise SafeRunnerError("final_audit_path_invalid")
    _assert_no_reparse_in_existing_tree(resolved_final_parent)
    final_parent_identity = _directory_identity(resolved_final_parent)
    privacy_values = _finalize_privacy_values(worktree.resolve(strict=True))
    return (
        worktree.resolve(strict=True),
        final_audit,
        privacy_values,
        final_parent_identity,
    )


def _recover_audit(args: argparse.Namespace) -> dict[str, Any]:
    _, final_audit, privacy_values, audit_parent_identity = (
        _validated_finalize_scope(args)
    )
    audit_parent = final_audit.parent
    pending_audit = _pending_audit_path(final_audit)
    pending_write_staging = pending_audit.with_name(f".{pending_audit.name}.tmp")
    finalizing_audit = final_audit.with_name(f".{args.session_id}.finalizing")
    finalizing_write_staging = finalizing_audit.with_name(
        f".{finalizing_audit.name}.tmp"
    )
    final_publication_staging = final_audit.with_name(f".{final_audit.name}.tmp")
    _reconcile_writer_staging(
        staging=final_publication_staging,
        target=final_audit,
        args=args,
        privacy_values=privacy_values,
        audit_parent=audit_parent,
        audit_parent_identity=audit_parent_identity,
        require_final_publication=True,
    )
    _revalidate_approved_audit_parent(audit_parent, audit_parent_identity)
    if final_audit.exists() or final_audit.is_symlink():
        final_identity = _directory_identity(final_audit)
        summary, _, fixture_bytes = _read_verified_live_audit_directory(
            final_audit,
            expected_directory_identity=final_identity,
        )
        _revalidate_guarded_audit_directory(
            final_audit,
            audit_parent=audit_parent,
            audit_parent_identity=audit_parent_identity,
            directory_identity=final_identity,
        )
        _assert_final_publication_summary(summary)
        if not _audit_identity_matches(summary, args):
            raise SafeRunnerError("final_audit_identity_mismatch")
        privacy_scan(
            fixture_bytes=fixture_bytes or b"{}",
            persisted_log_text="",
            secret_values=privacy_values,
            additional_bytes=(canonical_json_bytes(summary),),
        )
        _revalidate_guarded_audit_directory(
            final_audit,
            audit_parent=audit_parent,
            audit_parent_identity=audit_parent_identity,
            directory_identity=final_identity,
        )
        return {
            "report_version": "planning.only.live.audit-recovery.v1",
            "status": "FINAL_ALREADY_VERIFIED",
            "diagnostic_session_id": args.session_id,
        }
    _reconcile_writer_staging(
        staging=pending_write_staging,
        target=pending_audit,
        args=args,
        privacy_values=privacy_values,
        audit_parent=audit_parent,
        audit_parent_identity=audit_parent_identity,
    )
    _reconcile_writer_staging(
        staging=finalizing_write_staging,
        target=finalizing_audit,
        args=args,
        privacy_values=privacy_values,
        audit_parent=audit_parent,
        audit_parent_identity=audit_parent_identity,
    )
    recovered: list[str] = []
    for label, candidate in (
        ("pending", pending_audit),
        ("finalizing", finalizing_audit),
    ):
        _revalidate_approved_audit_parent(audit_parent, audit_parent_identity)
        if not candidate.exists() and not candidate.is_symlink():
            continue
        _revalidate_approved_audit_parent(audit_parent, audit_parent_identity)
        candidate_identity = _directory_identity(candidate)
        summary, _, fixture_bytes = _read_verified_live_audit_directory(
            candidate,
            expected_directory_identity=candidate_identity,
        )
        _revalidate_guarded_audit_directory(
            candidate,
            audit_parent=audit_parent,
            audit_parent_identity=audit_parent_identity,
            directory_identity=candidate_identity,
        )
        if not _audit_identity_matches(summary, args):
            raise SafeRunnerError(f"{label}_audit_identity_mismatch")
        privacy_scan(
            fixture_bytes=fixture_bytes or b"{}",
            persisted_log_text="",
            secret_values=privacy_values,
            additional_bytes=(canonical_json_bytes(summary),),
        )
        _revalidate_approved_audit_parent(audit_parent, audit_parent_identity)
        recovered.append(label)
    if not recovered:
        raise SafeRunnerError("recoverable_audit_missing")
    _revalidate_approved_audit_parent(audit_parent, audit_parent_identity)
    return {
        "report_version": "planning.only.live.audit-recovery.v1",
        "status": "AUDIT_READY_FOR_CLEANUP",
        "diagnostic_session_id": args.session_id,
        "verified_audit_states": recovered,
    }


def _summary_with_cleanup_state(
    summary: Mapping[str, Any],
    *,
    cleanup_complete: bool,
    cleanup_attempt_code: str,
    session_root_deleted: bool,
    database_deleted: bool,
    temporary_audit_deleted: bool,
) -> dict[str, Any]:
    updated = dict(summary)
    prior_finalization = updated.get("finalization")
    prior_result = (
        prior_finalization.get("planning_result_before_cleanup")
        if isinstance(prior_finalization, Mapping)
        else None
    )
    if not isinstance(prior_result, str) or not prior_result:
        prior_result = str(updated.get("result", "FAIL"))
    issues = set(updated.get("issues") or [])
    updated["cleanup"] = {
        "status": "completed" if cleanup_complete else "failed",
        "attempt_code": cleanup_attempt_code,
        "session_root_deleted": session_root_deleted,
        "database_deleted": database_deleted,
        "temporary_audit_deleted": temporary_audit_deleted,
    }
    if cleanup_complete:
        issues.discard("cleanup_not_verified")
        updated["result"] = prior_result
    else:
        issues.add("cleanup_not_verified")
        updated["result"] = "FAIL"
    updated["issues"] = sorted(issues)
    updated["finalization"] = {
        "status": "published" if cleanup_complete else "awaiting_verified_cleanup",
        "automatic_provider_rerun": False,
        "planning_result_before_cleanup": prior_result,
    }
    return updated


def _finalize(args: argparse.Namespace) -> tuple[dict[str, Any], int]:
    worktree, final_audit, privacy_values, audit_parent_identity = (
        _validated_finalize_scope(args)
    )
    audit_parent = final_audit.parent

    session_root = Path.home() / ".codex" / "tmp" / args.session_id
    database_path = session_root / "database" / "runtime.sqlite3"
    temporary_audit = session_root / "audit"
    session_root_deleted = not session_root.exists() and not session_root.is_symlink()
    database_deleted = not database_path.exists() and not database_path.is_symlink()
    temporary_audit_deleted = (
        not temporary_audit.exists() and not temporary_audit.is_symlink()
    )
    cleanup_complete = bool(
        args.cleanup_attempt_code == "completed"
        and session_root_deleted
        and database_deleted
        and temporary_audit_deleted
    )
    pending_audit = _pending_audit_path(final_audit)
    pending_write_staging = pending_audit.with_name(f".{pending_audit.name}.tmp")
    finalizing_audit = final_audit.with_name(f".{args.session_id}.finalizing")
    finalizing_write_staging = finalizing_audit.with_name(
        f".{finalizing_audit.name}.tmp"
    )
    final_publication_staging = final_audit.with_name(f".{final_audit.name}.tmp")

    _reconcile_writer_staging(
        staging=final_publication_staging,
        target=final_audit,
        args=args,
        privacy_values=privacy_values,
        audit_parent=audit_parent,
        audit_parent_identity=audit_parent_identity,
        require_final_publication=True,
    )

    _revalidate_approved_audit_parent(audit_parent, audit_parent_identity)
    if final_audit.exists() or final_audit.is_symlink():
        final_identity = _directory_identity(final_audit)
        summary, fixture_name, fixture_bytes = _read_verified_live_audit_directory(
            final_audit,
            expected_directory_identity=final_identity,
        )
        _revalidate_guarded_audit_directory(
            final_audit,
            audit_parent=audit_parent,
            audit_parent_identity=audit_parent_identity,
            directory_identity=final_identity,
        )
        _assert_final_publication_summary(summary)
        if not _audit_identity_matches(summary, args):
            raise SafeRunnerError("final_audit_identity_mismatch")
        privacy_scan(
            fixture_bytes=fixture_bytes or b"{}",
            persisted_log_text="",
            secret_values=privacy_values,
            additional_bytes=(canonical_json_bytes(summary),),
        )
        _revalidate_approved_audit_parent(audit_parent, audit_parent_identity)
        residuals = (
            pending_audit,
            pending_write_staging,
            finalizing_audit,
            finalizing_write_staging,
        )
        for residual in residuals:
            _remove_reconciled_residual(
                residual=residual,
                args=args,
                privacy_values=privacy_values,
                final_fixture_name=fixture_name,
                final_fixture_bytes=fixture_bytes,
                audit_parent=audit_parent,
                audit_parent_identity=audit_parent_identity,
            )
        summary_cleanup = summary.get("cleanup")
        result_is_pass = str(summary.get("result", "")).startswith("PASS")
        cleanup_is_pass = bool(
            isinstance(summary_cleanup, Mapping)
            and summary_cleanup.get("status") == "completed"
            and cleanup_complete
            and session_root_deleted
            and database_deleted
            and temporary_audit_deleted
        )
        if not cleanup_is_pass and isinstance(summary_cleanup, Mapping) and (
            summary_cleanup.get("status") != "completed"
        ):
            raise SafeRunnerError("final_cleanup_state_invalid")
        _revalidate_approved_audit_parent(audit_parent, audit_parent_identity)
        return summary, (
            0
            if result_is_pass and cleanup_is_pass
            else SAFE_EXIT_CODES["provider_contract_failed"]
        )

    _reconcile_writer_staging(
        staging=pending_write_staging,
        target=pending_audit,
        args=args,
        privacy_values=privacy_values,
        audit_parent=audit_parent,
        audit_parent_identity=audit_parent_identity,
    )
    _reconcile_writer_staging(
        staging=finalizing_write_staging,
        target=finalizing_audit,
        args=args,
        privacy_values=privacy_values,
        audit_parent=audit_parent,
        audit_parent_identity=audit_parent_identity,
    )

    if finalizing_audit.exists() or finalizing_audit.is_symlink():
        finalizing_identity = _directory_identity(finalizing_audit)
        finalizing_child_identities: dict[str, tuple[int, int]] = {}
        summary, fixture_name, fixture_bytes = _read_verified_live_audit_directory(
            finalizing_audit,
            expected_directory_identity=finalizing_identity,
            verified_child_identities_out=finalizing_child_identities,
        )
        _revalidate_guarded_audit_directory(
            finalizing_audit,
            audit_parent=audit_parent,
            audit_parent_identity=audit_parent_identity,
            directory_identity=finalizing_identity,
        )
        if not _audit_identity_matches(summary, args):
            raise SafeRunnerError("finalizing_audit_identity_mismatch")
        privacy_scan(
            fixture_bytes=fixture_bytes or b"{}",
            persisted_log_text="",
            secret_values=privacy_values,
            additional_bytes=(canonical_json_bytes(summary),),
        )
        updated_summary = _summary_with_cleanup_state(
            summary,
            cleanup_complete=cleanup_complete,
            cleanup_attempt_code=args.cleanup_attempt_code,
            session_root_deleted=session_root_deleted,
            database_deleted=database_deleted,
            temporary_audit_deleted=temporary_audit_deleted,
        )
        if not cleanup_complete:
            return updated_summary, SAFE_EXIT_CODES["provider_contract_failed"]
        updated_payloads = _audit_file_payloads(
            summary=updated_summary,
            fixture_name=fixture_name,
            fixture_bytes=fixture_bytes,
        )
        privacy_scan(
            fixture_bytes=fixture_bytes or b"{}",
            persisted_log_text="",
            secret_values=privacy_values,
            additional_bytes=tuple(updated_payloads.values()),
        )
        pending_identity: tuple[int, int] | None = None
        pending_child_identities: dict[str, tuple[int, int]] = {}
        if pending_audit.exists() or pending_audit.is_symlink():
            pending_identity = _directory_identity(pending_audit)
            pending_summary, _, _ = _read_verified_live_audit_directory(
                pending_audit,
                expected_directory_identity=pending_identity,
                verified_child_identities_out=pending_child_identities,
            )
            _revalidate_guarded_audit_directory(
                pending_audit,
                audit_parent=audit_parent,
                audit_parent_identity=audit_parent_identity,
                directory_identity=pending_identity,
            )
            if not _audit_identity_matches(pending_summary, args):
                raise SafeRunnerError("pending_audit_identity_mismatch")
        _write_audit_directory_atomic(
            target=final_audit,
            payloads=updated_payloads,
            audit_parent=audit_parent,
            audit_parent_identity=audit_parent_identity,
        )
        if pending_audit.exists() or pending_audit.is_symlink():
            if not _remove_audit_directory_nonrecursive(
                pending_audit,
                audit_parent=audit_parent,
                audit_parent_identity=audit_parent_identity,
                expected_directory_identity=pending_identity,
                expected_child_identities=pending_child_identities,
            ):
                raise SafeRunnerError("pending_audit_cleanup_failed")
        if not _remove_audit_directory_nonrecursive(
            finalizing_audit,
            audit_parent=audit_parent,
            audit_parent_identity=audit_parent_identity,
            expected_directory_identity=finalizing_identity,
            expected_child_identities=finalizing_child_identities,
        ):
            raise SafeRunnerError("finalizing_audit_cleanup_failed")
        final_identity = _directory_identity(final_audit)
        verified_summary, _, _ = _read_verified_live_audit_directory(
            final_audit,
            expected_directory_identity=final_identity,
        )
        return verified_summary, (
            0
            if str(verified_summary.get("result", "")).startswith("PASS")
            else SAFE_EXIT_CODES["provider_contract_failed"]
        )

    fixture_name: str | None = None
    fixture_bytes: bytes | None = None
    pending_identity: tuple[int, int] | None = None
    pending_child_identities: dict[str, tuple[int, int]] = {}
    try:
        pending_identity = _directory_identity(pending_audit)
        summary, fixture_name, fixture_bytes = _read_verified_live_audit_directory(
            pending_audit,
            expected_directory_identity=pending_identity,
            verified_child_identities_out=pending_child_identities,
        )
        _revalidate_guarded_audit_directory(
            pending_audit,
            audit_parent=audit_parent,
            audit_parent_identity=audit_parent_identity,
            directory_identity=pending_identity,
        )
        if not _audit_identity_matches(summary, args):
            raise SafeRunnerError("pending_audit_identity_mismatch")
    except SafeRunnerError as exc:
        summary = _safe_failure_summary(
            args=args,
            error_code=exc.code,
            execution_state="unknown_after_interruption",
            execute_exit_code=-1,
        )
        fixture_name = None
        fixture_bytes = None

    summary = _summary_with_cleanup_state(
        summary,
        cleanup_complete=cleanup_complete,
        cleanup_attempt_code=args.cleanup_attempt_code,
        session_root_deleted=session_root_deleted,
        database_deleted=database_deleted,
        temporary_audit_deleted=temporary_audit_deleted,
    )
    payloads = _audit_file_payloads(
        summary=summary,
        fixture_name=fixture_name,
        fixture_bytes=fixture_bytes,
    )
    privacy_scan(
        fixture_bytes=fixture_bytes or b"{}",
        persisted_log_text="",
        secret_values=privacy_values,
        additional_bytes=tuple(payloads.values()),
    )
    _write_audit_directory_atomic(
        target=finalizing_audit,
        payloads=payloads,
        audit_parent=audit_parent,
        audit_parent_identity=audit_parent_identity,
    )
    if pending_audit.exists() or pending_audit.is_symlink():
        if not pending_child_identities:
            raise SafeRunnerError("pending_audit_cleanup_failed")
        if not _remove_audit_directory_nonrecursive(
            pending_audit,
            audit_parent=audit_parent,
            audit_parent_identity=audit_parent_identity,
            expected_directory_identity=pending_identity,
            expected_child_identities=pending_child_identities,
        ):
            raise SafeRunnerError("pending_audit_cleanup_failed")
    if not cleanup_complete:
        return summary, SAFE_EXIT_CODES["provider_contract_failed"]
    _reconcile_writer_staging(
        staging=finalizing_audit,
        target=final_audit,
        args=args,
        privacy_values=privacy_values,
        audit_parent=audit_parent,
        audit_parent_identity=audit_parent_identity,
        require_final_publication=True,
    )
    final_identity = _directory_identity(final_audit)
    verified_summary, _, _ = _read_verified_live_audit_directory(
        final_audit,
        expected_directory_identity=final_identity,
    )
    if verified_summary != summary:
        raise SafeRunnerError("final_audit_reconciliation_failed")
    return summary, (
        0
        if cleanup_complete and str(summary.get("result", "")).startswith("PASS")
        else SAFE_EXIT_CODES["provider_contract_failed"]
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Planning-only live acceptance runner")
    commands = parser.add_subparsers(dest="command", required=True)

    def add_common(command: argparse.ArgumentParser) -> None:
        command.add_argument("--worktree", required=True)
        command.add_argument("--expected-head", required=True)
        command.add_argument("--expected-runner-sha256", required=True)
        command.add_argument("--expected-supervisor-sha256", required=True)
        command.add_argument("--expected-python-sha256", required=True)
        command.add_argument("--final-audit", required=True)
        command.add_argument("--session-id", required=True)

    def add_live_inputs(command: argparse.ArgumentParser) -> None:
        add_common(command)
        command.add_argument("--provider-env", required=True)
        command.add_argument("--database", required=True)
        command.add_argument("--temporary-audit", required=True)
        command.add_argument("--input-price-cny-per-million", required=True)
        command.add_argument("--output-price-cny-per-million", required=True)
        command.add_argument("--context-token-limit", required=True, type=int)
        command.add_argument("--approved-cost-limit-cny", required=True)

    bootstrap = commands.add_parser("bootstrap")
    add_common(bootstrap)
    bootstrap.add_argument("--provider-env", required=True)
    bootstrap.add_argument("--input-price-cny-per-million", required=True)
    bootstrap.add_argument("--output-price-cny-per-million", required=True)
    bootstrap.add_argument("--context-token-limit", required=True, type=int)
    bootstrap.add_argument("--approved-cost-limit-cny", required=True)
    add_live_inputs(commands.add_parser("preflight"))
    add_live_inputs(commands.add_parser("execute"))
    seal = commands.add_parser("seal")
    add_live_inputs(seal)
    seal.add_argument(
        "--execution-state",
        required=True,
        choices=(
            "completed",
            "timeout_killed",
            "output_contract_failed",
            "launch_failed",
            "interrupted",
        ),
    )
    seal.add_argument("--execute-exit-code", required=True, type=int)
    recover = commands.add_parser("recover-audit")
    add_common(recover)
    finalize = commands.add_parser("finalize")
    add_common(finalize)
    finalize.add_argument(
        "--cleanup-attempt-code",
        required=True,
        choices=("completed", "failed", "not_created"),
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    try:
        args = build_parser().parse_args(argv)
        if args.command == "bootstrap":
            payload = _bootstrap(args)
            exit_code = 0
        elif args.command == "preflight":
            payload = _preflight(args)
            exit_code = 0
        elif args.command == "execute":
            payload, exit_code = _execute(args)
        elif args.command == "seal":
            payload, exit_code = _seal(args)
        elif args.command == "recover-audit":
            payload = _recover_audit(args)
            exit_code = 0
        else:
            payload, exit_code = _finalize(args)
    except SafeRunnerError as exc:
        payload = {
            "report_version": "planning.only.live.safe-error.v1",
            "status": "FAILED",
            "error_code": exc.code,
            "gate_state": {
                "REAL_LLM": "NOT_VERIFIED",
                "overall_exit_gate": "FAIL",
                "phase7": "BLOCKED",
            },
        }
        exit_code = SAFE_EXIT_CODES[exc.exit_class]
    except BaseException:
        payload = {
            "report_version": "planning.only.live.safe-error.v1",
            "status": "FAILED",
            "error_code": "planning_live_runner_failed",
            "gate_state": {
                "REAL_LLM": "NOT_VERIFIED",
                "overall_exit_gate": "FAIL",
                "phase7": "BLOCKED",
            },
        }
        exit_code = SAFE_EXIT_CODES["preflight_failed"]
    print(canonical_json_bytes(payload).decode("utf-8"))
    return exit_code


if __name__ == "__main__":
    raise SystemExit(main())
