from __future__ import annotations

"""One-shot Phase 3 formal Provider acceptance coordinator.

The coordinator deliberately keeps the live runner frozen and isolated:

* ``preflight`` performs no HTTP dispatch and never creates the fixed Session.
* ``execute`` publishes the fixed Session atomically, invokes the live runner
  in exactly one bounded child process, and seals safe evidence on every exit.
* ``verify-archive`` is read-only and validates both evidence copies, the
  retained SQLite database, and every declared hash.

Only safe identities, shapes, statuses, counts, hashes, usage and artifact
indexes are written to the evidence contracts. Provider credentials, prompts,
messages, generated answers and Provider bodies are never copied into them.
"""

import argparse
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import subprocess
import sys
import tempfile
from time import perf_counter
from typing import Any

BACKEND_DIR = Path(__file__).resolve(strict=True).parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from scripts import full_formal_reacceptance as full_runner


WORKTREE_ROOT = BACKEND_DIR.parent
RUNNER_PATH = BACKEND_DIR / "scripts" / "full_formal_reacceptance.py"
WRAPPER_PATH = Path(__file__).resolve(strict=True)

EXPECTED_BASELINE = "e305ba3b9b7e4b38fee5ff80edbd58cfb2fe3217"
EXPECTED_BRANCH = "codex/handoff-preparation"
EXPECTED_PROVIDER = "openai_compatible"
EXPECTED_PROVIDER_BASE_URL = "https://api.xiaomimimo.com/v1"
EXPECTED_MODEL = "mimo-v2.5-pro"
# Provider .env location: overridable via EDUAGENT_PROVIDER_ENV_FILE so the
# acceptance run is not bound to one operator's local absolute path.
_PROVIDER_ENV_OVERRIDE = os.environ.get("EDUAGENT_PROVIDER_ENV_FILE", "").strip()
EXPECTED_PROVIDER_ENV = (
    Path(_PROVIDER_ENV_OVERRIDE).expanduser()
    if _PROVIDER_ENV_OVERRIDE
    else Path(__file__).resolve().parents[1] / ".env"
)
DEFAULT_SESSION_ID = "phase3-reaccept-20260806-01"
AUTHORIZED_SCOPE = DEFAULT_SESSION_ID
DEFAULT_TMP_ROOT = Path.home() / ".codex" / "tmp"
DEFAULT_AUDIT_ROOT = Path.home() / ".codex" / "audits"
TASK7_COMPLETION_REVIEW_RELATIVE = Path(
    "docs/superpowers/specs/2026-07-26-task7-user-side-completion-review.md"
)
TASK7_COMPLETION_REVIEW_SHA256 = (
    "e4ee1a20d71ea3d6209ae7cbda978a76b6b464cf216427d9955329a4425a8de4"
)

STAGE2_SESSION_ID = "phase2-provider-field-diagnostic-20260729-01"
STAGE2_CONTRACT_VERSION = "phase2.provider-contract-diagnostic.v1"
STAGE2_EXPECTED_FILE_SHA256 = {
    "diagnostic.json": (
        "ff763eee86888865b621349956a033acc4ade0df2a4dda7fc68b6ecbb227ed04"
    ),
    "process.json": (
        "ab2c14a1338cb45e4c385c0a4f52a15c2432207c6d9018595c64e2e55a38098c"
    ),
    "manifest.json": (
        "feb0daf53765a362a6403c0ea19d2a13755013435a4e0b88e2aa413baf9768e8"
    ),
}

MANIFEST_CONTRACT_VERSION = "phase3.formal-acceptance.manifest.v1"
DECISION_CONTRACT_VERSION = "phase3.formal-gate-decision.v1"
EXECUTION_CONTRACT_VERSION = "phase3.formal-acceptance.execution.v1"
ASSESSMENT_CONTRACT_VERSION = "phase4.rag.assessment.validation.v2"
DECISION_VALIDATION_CONTRACT_VERSION = "decision.validation.v1"
QUALITY_GATE_VERSION = "phase4.rag.quality.v1"

PRIMARY_CALL_CAP = 31
MODEL_REPAIR_CAP = 6
PHYSICAL_DISPATCH_CAP = 37
TRANSPORT_RETRY_CAP = 0
REQUEST_TIMEOUT_SECONDS = 180
TASK_TIMEOUT_SECONDS = 1200
RUNNER_PROCESS_GRACE_SECONDS = 60
APPROVED_COST_LIMIT_CNY = Decimal("1.00")

EXPECTED_ARTIFACT_COUNTS = {
    "courses": 1,
    "course_slides": 8,
    "practice_guides": 1,
    "test_items": 4,
    "learning_paths": 1,
    "review_reports": 1,
    "user_courses": 1,
    "evidence_sidecars": 1,
}
REQUIRED_STAGE_KEYS = (
    "target_recognition",
    "diagnosis",
    "retrieval",
    "planning",
    "course_generation",
    "practice_test",
    "review",
    "decision",
)

HEAD_RE = re.compile(r"^[0-9a-f]{40}$")
SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
SAFE_CODE_RE = re.compile(r"^[a-z0-9_]{1,96}$")
SAFE_RELATIVE_PATH_RE = re.compile(
    r"^(?:audit|evidence)/[A-Za-z0-9][A-Za-z0-9._-]{0,159}\.json$"
)
MAX_SAFE_JSON_BYTES = 512 * 1024
MANIFEST_FILE = "manifest.json"
EXECUTION_FILE = "phase3-execution.json"
DECISION_FILE = "phase3-gate-decision.json"
PRIVACY_MODE = (
    "safe_metadata_only_no_secret_prompt_message_answer_or_provider_body"
)
DATABASE_RETENTION_MODE = (
    "isolated_runtime_database_not_copied_to_safe_archive"
)
DATABASE_RELATIVE_PATH = "database/runtime.sqlite3"
DATABASE_SIDECAR_RELATIVE_PATHS = frozenset(
    {
        f"{DATABASE_RELATIVE_PATH}-journal",
        f"{DATABASE_RELATIVE_PATH}-wal",
        f"{DATABASE_RELATIVE_PATH}-shm",
    }
)
RESERVATION_POLICY = "canonical_json_request_bytes_as_input_tokens_v1"
USAGE_OBSERVATION_CONTRACT = "provider_usage_required_per_dispatch_v1"
ARCHIVE_VALIDITY_RULE = "GO is effective only after verify-archive returns PASS"
GENERIC_API_KEY_RE = re.compile(
    r"(?i)(?:sk|dk)-[A-Za-z0-9_-]{16,}"
)


class Phase3FormalAcceptanceError(RuntimeError):
    """Stable, non-sensitive error code safe for evidence and stdout."""


def canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def canonical_sha256(value: Any) -> str:
    return hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    try:
        with path.open("rb") as stream:
            for block in iter(lambda: stream.read(1024 * 1024), b""):
                digest.update(block)
    except OSError as exc:
        raise Phase3FormalAcceptanceError("phase3_file_hash_failed") from exc
    return digest.hexdigest()


def _utc_now() -> str:
    return datetime.now(UTC).isoformat().replace("+00:00", "Z")


def _safe_code(value: object, fallback: str = "reacceptance_failed") -> str:
    candidate = str(value or "").strip()
    return candidate if SAFE_CODE_RE.fullmatch(candidate) else fallback


def _is_reparse_point(path: Path) -> bool:
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        return False
    except OSError as exc:
        raise Phase3FormalAcceptanceError("phase3_path_validation_failed") from exc
    return path.is_symlink() or bool(
        getattr(metadata, "st_file_attributes", 0)
        & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0)
    )


def _assert_no_reparse_ancestors(path: Path) -> None:
    current = Path(os.path.abspath(str(path)))
    while True:
        if _is_reparse_point(current):
            raise Phase3FormalAcceptanceError("phase3_reparse_forbidden")
        if current.parent == current:
            return
        current = current.parent


def _resolve_directory(path: Path, *, code: str) -> Path:
    _assert_no_reparse_ancestors(path)
    try:
        resolved = path.resolve(strict=True)
    except OSError as exc:
        raise Phase3FormalAcceptanceError(code) from exc
    if not resolved.is_dir() or _is_reparse_point(resolved):
        raise Phase3FormalAcceptanceError(code)
    return resolved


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
        raise Phase3FormalAcceptanceError("phase3_git_preflight_failed") from exc


def _git_is_ancestor(worktree: Path, ancestor: str, descendant: str) -> bool:
    try:
        completed = subprocess.run(
            [
                "git",
                "-C",
                str(worktree),
                "merge-base",
                "--is-ancestor",
                ancestor,
                descendant,
            ],
            check=False,
            capture_output=True,
        )
    except OSError as exc:
        raise Phase3FormalAcceptanceError("phase3_git_preflight_failed") from exc
    if completed.returncode not in {0, 1}:
        raise Phase3FormalAcceptanceError("phase3_git_preflight_failed")
    return completed.returncode == 0


def _validate_hash(value: str, *, code: str) -> str:
    normalized = str(value or "").strip().lower()
    if SHA256_RE.fullmatch(normalized) is None:
        raise Phase3FormalAcceptanceError(code)
    return normalized


def _validate_candidate(
    *,
    worktree: Path,
    expected_head: str,
    expected_runner_sha256: str,
    expected_wrapper_sha256: str,
    expected_rag_package_adapter_sha256: str,
) -> dict[str, str]:
    if HEAD_RE.fullmatch(expected_head or "") is None:
        raise Phase3FormalAcceptanceError("phase3_expected_head_invalid")
    runner_hash = _validate_hash(
        expected_runner_sha256,
        code="phase3_expected_runner_sha_invalid",
    )
    wrapper_hash = _validate_hash(
        expected_wrapper_sha256,
        code="phase3_expected_wrapper_sha_invalid",
    )
    rag_hash = _validate_hash(
        expected_rag_package_adapter_sha256,
        code="phase3_expected_rag_hash_invalid",
    )
    resolved = _resolve_directory(worktree, code="phase3_worktree_invalid")
    if resolved != WORKTREE_ROOT.resolve(strict=True):
        raise Phase3FormalAcceptanceError("phase3_worktree_mismatch")
    if _git_output(resolved, "rev-parse", "HEAD") != expected_head:
        raise Phase3FormalAcceptanceError("phase3_head_mismatch")
    if _git_output(resolved, "branch", "--show-current") != EXPECTED_BRANCH:
        raise Phase3FormalAcceptanceError("phase3_branch_mismatch")
    if _git_output(resolved, "status", "--porcelain"):
        raise Phase3FormalAcceptanceError("phase3_worktree_dirty")
    if not _git_is_ancestor(resolved, EXPECTED_BASELINE, expected_head):
        raise Phase3FormalAcceptanceError("phase3_baseline_ancestor_missing")
    if sha256_file(RUNNER_PATH) != runner_hash:
        raise Phase3FormalAcceptanceError("phase3_runner_hash_mismatch")
    if sha256_file(WRAPPER_PATH) != wrapper_hash:
        raise Phase3FormalAcceptanceError("phase3_wrapper_hash_mismatch")
    try:
        actual_rag_hash = (
            full_runner.frozen_hash_helpers.rag_package_adapter_frozen_hash(
                resolved
            )
        )
    except Exception as exc:
        raise Phase3FormalAcceptanceError("phase3_rag_hash_failed") from exc
    if actual_rag_hash != rag_hash:
        raise Phase3FormalAcceptanceError("phase3_rag_hash_mismatch")
    return {
        "worktree": str(resolved),
        "branch": EXPECTED_BRANCH,
        "head": expected_head,
        "baseline_ancestor": EXPECTED_BASELINE,
        "runner_sha256": runner_hash,
        "wrapper_sha256": wrapper_hash,
        "rag_package_adapter_sha256": rag_hash,
    }


def _validate_provider_shape(provider_env: Path) -> dict[str, Any]:
    _assert_no_reparse_ancestors(provider_env)
    try:
        resolved = provider_env.resolve(strict=True)
        expected = EXPECTED_PROVIDER_ENV.resolve(strict=True)
    except OSError as exc:
        raise Phase3FormalAcceptanceError("phase3_provider_env_unavailable") from exc
    if (
        resolved != expected
        or not resolved.is_file()
        or _is_reparse_point(resolved)
    ):
        raise Phase3FormalAcceptanceError("phase3_provider_env_mismatch")
    try:
        values = full_runner.planning_helpers.parse_provider_env(resolved)
        full_runner.planning_helpers.validate_provider_config(values)
    except Exception as exc:
        raise Phase3FormalAcceptanceError(
            "phase3_provider_config_invalid"
        ) from exc
    return {
        "provider": EXPECTED_PROVIDER,
        "base_url": EXPECTED_PROVIDER_BASE_URL,
        "model": EXPECTED_MODEL,
        "credential": "present_not_printed",
    }


def _validate_task7_prerequisite(worktree: Path) -> dict[str, Any]:
    review = worktree / TASK7_COMPLETION_REVIEW_RELATIVE
    _assert_no_reparse_ancestors(review)
    try:
        resolved = review.resolve(strict=True)
    except OSError as exc:
        raise Phase3FormalAcceptanceError(
            "phase3_task7_prerequisite_missing"
        ) from exc
    if (
        not resolved.is_file()
        or _is_reparse_point(resolved)
        or sha256_file(resolved) != TASK7_COMPLETION_REVIEW_SHA256
    ):
        raise Phase3FormalAcceptanceError(
            "phase3_task7_prerequisite_invalid"
        )
    return {
        "status": "PASS",
        "review_relative_path": TASK7_COMPLETION_REVIEW_RELATIVE.as_posix(),
        "review_sha256": TASK7_COMPLETION_REVIEW_SHA256,
        "route_acceptance_count": 23,
        "browser_persistence_acceptance": "PASS",
        "provider_scope": "not_used_in_task7_prerequisite",
    }


def _session_paths(
    *,
    session_id: str,
    tmp_root: Path,
    audit_root: Path,
) -> tuple[Path, Path, Path, Path]:
    if session_id != DEFAULT_SESSION_ID:
        raise Phase3FormalAcceptanceError("phase3_session_id_mismatch")
    resolved_tmp = _resolve_directory(tmp_root, code="phase3_tmp_root_invalid")
    resolved_audit = _resolve_directory(
        audit_root,
        code="phase3_audit_root_invalid",
    )
    temporary = resolved_tmp / session_id
    archive = resolved_audit / session_id
    _assert_no_reparse_ancestors(temporary)
    _assert_no_reparse_ancestors(archive)
    return resolved_tmp, resolved_audit, temporary, archive


def _json_file(path: Path, *, code: str) -> dict[str, Any]:
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise Phase3FormalAcceptanceError(code) from exc
    if not raw or len(raw) > MAX_SAFE_JSON_BYTES:
        raise Phase3FormalAcceptanceError(code)
    try:
        value = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise Phase3FormalAcceptanceError(code) from exc
    if not isinstance(value, Mapping):
        raise Phase3FormalAcceptanceError(code)
    return dict(value)


def _validate_stage2_bundle(
    *,
    tmp_root: Path,
    audit_root: Path,
    session_id: str = STAGE2_SESSION_ID,
) -> dict[str, Any]:
    expected_names = set(STAGE2_EXPECTED_FILE_SHA256)
    roots = (
        _resolve_directory(
            tmp_root / session_id,
            code="phase3_stage2_temporary_missing",
        ),
        _resolve_directory(
            audit_root / session_id,
            code="phase3_stage2_archive_missing",
        ),
    )
    file_facts: dict[str, Any] = {}
    for root in roots:
        names = {
            item.name
            for item in root.iterdir()
            if item.is_file() and not _is_reparse_point(item)
        }
        if names != expected_names or any(
            item.is_dir() or _is_reparse_point(item) for item in root.iterdir()
        ):
            raise Phase3FormalAcceptanceError("phase3_stage2_bundle_shape_invalid")
        for name, expected_hash in STAGE2_EXPECTED_FILE_SHA256.items():
            path = root / name
            actual_hash = sha256_file(path)
            if actual_hash != expected_hash:
                raise Phase3FormalAcceptanceError("phase3_stage2_hash_mismatch")
            previous = file_facts.get(name)
            current = {
                "bytes": path.stat().st_size,
                "sha256": actual_hash,
            }
            if previous is not None and previous != current:
                raise Phase3FormalAcceptanceError("phase3_stage2_mirror_mismatch")
            file_facts[name] = current
    manifest = _json_file(roots[1] / "manifest.json", code="phase3_stage2_manifest_invalid")
    diagnostic = _json_file(
        roots[1] / "diagnostic.json",
        code="phase3_stage2_diagnostic_invalid",
    )
    process = _json_file(
        roots[1] / "process.json",
        code="phase3_stage2_process_invalid",
    )
    schema = diagnostic.get("schema_validation")
    budget = diagnostic.get("budget")
    if (
        manifest.get("contract_version") != STAGE2_CONTRACT_VERSION
        or diagnostic.get("contract_version") != STAGE2_CONTRACT_VERSION
        or process.get("contract_version") != STAGE2_CONTRACT_VERSION
        or diagnostic.get("diagnostic_execution") != "PASS"
        or diagnostic.get("provider_contract") != "PASS"
        or process.get("process_result") != "PASS"
        or process.get("privacy_scan") != "PASS"
        or not isinstance(schema, Mapping)
        or schema.get("contract_version") != ASSESSMENT_CONTRACT_VERSION
        or schema.get("validation_status") != "passed"
        or not isinstance(budget, Mapping)
        or int(budget.get("physical_dispatch_count") or 0) != 1
        or int(budget.get("observed_transport_retry_count") or 0) != 0
        or int(budget.get("model_repair_dispatch_count") or 0) != 0
        or Decimal(str(budget.get("actual_cost_cny") or "999"))
        > APPROVED_COST_LIMIT_CNY
    ):
        raise Phase3FormalAcceptanceError("phase3_stage2_gate_invalid")
    return {
        "session_id": session_id,
        "contract_version": STAGE2_CONTRACT_VERSION,
        "diagnostic_execution": "PASS",
        "provider_contract": "PASS",
        "assessment_contract": ASSESSMENT_CONTRACT_VERSION,
        "files": file_facts,
    }


def _disabled_provider_environment(database: Path) -> dict[str, str]:
    environment = os.environ.copy()
    environment.update(
        {
            "DATABASE_URL": f"sqlite:///{database.as_posix()}",
            "LLM_PROVIDER": "none",
            "OPENAI_COMPATIBLE_BASE_URL": "",
            "OPENAI_COMPATIBLE_MODEL": "",
            "OPENAI_COMPATIBLE_API_KEY": "",
            "TUTOR_PROVIDER": "none",
            "VOICE_PROVIDER": "none",
            "ENABLE_RAG_DEMO_SEED": "false",
            "PLANNING_DIAGNOSTIC_OBSERVABILITY_ALLOWED": "false",
        }
    )
    return environment


def _migrate_and_verify_empty_database(database: Path) -> None:
    if database.exists() or database.is_symlink():
        raise Phase3FormalAcceptanceError("phase3_database_already_exists")
    try:
        completed = subprocess.run(
            [
                sys.executable,
                "-m",
                "alembic",
                "-c",
                str(BACKEND_DIR / "alembic.ini"),
                "upgrade",
                "head",
            ],
            cwd=BACKEND_DIR,
            env=_disabled_provider_environment(database),
            check=False,
            capture_output=True,
            timeout=180,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise Phase3FormalAcceptanceError("phase3_database_migration_failed") from exc
    if completed.returncode != 0 or not database.is_file():
        raise Phase3FormalAcceptanceError("phase3_database_migration_failed")
    try:
        full_runner.planning_helpers._database_is_migrated_and_empty(
            database,
            backend_dir=BACKEND_DIR,
        )
    except Exception as exc:
        raise Phase3FormalAcceptanceError("phase3_database_not_migrated_empty") from exc


def _verify_scratch_database(tmp_root: Path) -> dict[str, Any]:
    try:
        with tempfile.TemporaryDirectory(
            prefix=".phase3-preflight-",
            dir=tmp_root,
        ) as directory:
            scratch = Path(directory)
            database = scratch / "runtime.sqlite3"
            _migrate_and_verify_empty_database(database)
            database_hash = sha256_file(database)
    except (OSError, Phase3FormalAcceptanceError):
        raise
    return {
        "alembic_single_head": True,
        "upgrade_head": "PASS",
        "business_tables_empty": True,
        "scratch_database_sha256": database_hash,
        "scratch_removed": True,
        "provider_dispatches": 0,
    }


def build_preflight_summary(
    *,
    worktree: Path = WORKTREE_ROOT,
    expected_head: str,
    expected_runner_sha256: str,
    expected_wrapper_sha256: str,
    expected_rag_package_adapter_sha256: str,
    provider_env: Path = EXPECTED_PROVIDER_ENV,
    session_id: str = DEFAULT_SESSION_ID,
    tmp_root: Path = DEFAULT_TMP_ROOT,
    audit_root: Path = DEFAULT_AUDIT_ROOT,
) -> dict[str, Any]:
    """Run all offline prerequisites without dispatching or using the Session."""

    candidate = _validate_candidate(
        worktree=worktree,
        expected_head=expected_head,
        expected_runner_sha256=expected_runner_sha256,
        expected_wrapper_sha256=expected_wrapper_sha256,
        expected_rag_package_adapter_sha256=(
            expected_rag_package_adapter_sha256
        ),
    )
    task7_prerequisite = _validate_task7_prerequisite(
        Path(candidate["worktree"])
    )
    provider = _validate_provider_shape(provider_env)
    resolved_tmp, resolved_audit, temporary, archive = _session_paths(
        session_id=session_id,
        tmp_root=tmp_root,
        audit_root=audit_root,
    )
    if temporary.exists() or archive.exists():
        raise Phase3FormalAcceptanceError("phase3_session_already_used")
    stage2 = _validate_stage2_bundle(
        tmp_root=resolved_tmp,
        audit_root=resolved_audit,
    )
    database = _verify_scratch_database(resolved_tmp)
    return {
        "contract_version": MANIFEST_CONTRACT_VERSION,
        "result": "PASS",
        "status": "PRESTART_VALIDATED",
        "mode": "preflight",
        "provider_runner_started": False,
        "provider_called": False,
        "http_dispatches": 0,
        "session_created": False,
        "candidate": candidate,
        "provider": provider,
        "sample": {
            "learner_segment": "backend_developer",
            "domain": "RAG",
            "request_type": "full/formal",
            "data_scope": "test",
        },
        "stage2": stage2,
        "task7_prerequisite": task7_prerequisite,
        "database": database,
        "budget": {
            "primary_logical_call_cap": PRIMARY_CALL_CAP,
            "model_repair_cap": MODEL_REPAIR_CAP,
            "model_repairs_per_invocation_cap": 1,
            "physical_dispatch_cap": PHYSICAL_DISPATCH_CAP,
            "transport_retry_cap": TRANSPORT_RETRY_CAP,
            "request_timeout_seconds": REQUEST_TIMEOUT_SECONDS,
            "task_timeout_seconds": TASK_TIMEOUT_SECONDS,
            "last_dispatch_start_deadline_seconds": (
                TASK_TIMEOUT_SECONDS - REQUEST_TIMEOUT_SECONDS
            ),
            "runner_process_grace_seconds": RUNNER_PROCESS_GRACE_SECONDS,
            "approved_cost_limit_cny": format(
                APPROVED_COST_LIMIT_CNY,
                ".2f",
            ),
            "reservation_policy": RESERVATION_POLICY,
        },
        "session": {
            "id": session_id,
            "temporary_path": str(temporary),
            "archive_path": str(archive),
            "unused": True,
        },
        "formal_gate_state": _blocked_gate_state(),
        "generated_at_utc": _utc_now(),
    }


def _publish_session(
    *,
    temporary: Path,
    tmp_root: Path,
) -> tuple[Path, Path, Path]:
    """Prepare a migrated empty Session and atomically mark it consumed."""

    if temporary.exists():
        raise Phase3FormalAcceptanceError("phase3_session_already_used")
    staging_text: str | None = None
    try:
        staging_text = tempfile.mkdtemp(
            prefix=".phase3-session-stage-",
            dir=tmp_root,
        )
        staging = Path(staging_text)
        database_directory = staging / "database"
        audit_directory = staging / "audit"
        evidence_directory = staging / "evidence"
        database_directory.mkdir()
        audit_directory.mkdir()
        evidence_directory.mkdir()
        database = database_directory / "runtime.sqlite3"
        _migrate_and_verify_empty_database(database)
        os.rename(staging, temporary)
        staging_text = None
    except (OSError, Phase3FormalAcceptanceError) as exc:
        if staging_text is not None:
            staging = Path(staging_text)
            try:
                if staging.parent.resolve(strict=True) == tmp_root:
                    shutil.rmtree(staging)
            except OSError:
                pass
        if isinstance(exc, Phase3FormalAcceptanceError):
            raise
        raise Phase3FormalAcceptanceError(
            "phase3_session_reservation_failed"
        ) from exc
    return (
        temporary / "database" / "runtime.sqlite3",
        temporary / "audit",
        temporary / "evidence",
    )


def _run_live_runner_once(
    *,
    worktree: Path,
    expected_head: str,
    expected_runner_sha256: str,
    provider_env: Path,
    database: Path,
    audit_directory: Path,
    session_id: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    command = [
        sys.executable,
        str(RUNNER_PATH),
        "execute",
        "--worktree",
        str(worktree),
        "--expected-head",
        expected_head,
        "--expected-runner-sha256",
        expected_runner_sha256,
        "--provider-env",
        str(provider_env),
        "--database",
        str(database),
        "--temporary-audit",
        str(audit_directory),
        "--session-id",
        session_id,
        "--allow-live-provider",
        "--authorization-scope",
        AUTHORIZED_SCOPE,
    ]
    child_environment = os.environ.copy()
    child_environment["PYTHONIOENCODING"] = "utf-8"
    child_environment["PYTHONUTF8"] = "1"
    started = perf_counter()
    try:
        completed = subprocess.run(
            command,
            cwd=BACKEND_DIR,
            check=False,
            capture_output=True,
            timeout=TASK_TIMEOUT_SECONDS + RUNNER_PROCESS_GRACE_SECONDS,
            env=child_environment,
        )
    except subprocess.TimeoutExpired as exc:
        stdout = bytes(exc.stdout or b"")
        stderr = bytes(exc.stderr or b"")
        process = {
            "exit_code": None,
            "timed_out": True,
            "stdout_bytes": len(stdout),
            "stdout_sha256": sha256_bytes(stdout),
            "stderr_bytes": len(stderr),
            "stderr_sha256": sha256_bytes(stderr),
            "elapsed_ms": round((perf_counter() - started) * 1000, 3),
            "invocation_count": 1,
        }
        return (
            {
                "report_version": (
                    "phase4-6.full-formal-live-safe-error.v3"
                ),
                "result": "FAIL",
                "status": "FAILED",
                "error_code": "full_live_task_timeout",
            },
            process,
        )
    stdout = bytes(completed.stdout or b"")
    stderr = bytes(completed.stderr or b"")
    process = {
        "exit_code": int(completed.returncode),
        "timed_out": False,
        "stdout_bytes": len(stdout),
        "stdout_sha256": sha256_bytes(stdout),
        "stderr_bytes": len(stderr),
        "stderr_sha256": sha256_bytes(stderr),
        "elapsed_ms": round((perf_counter() - started) * 1000, 3),
        "invocation_count": 1,
    }
    if not stdout or len(stdout) > MAX_SAFE_JSON_BYTES:
        return (
            {
                "report_version": "phase4-6.full-formal-live-safe-error.v3",
                "result": "FAIL",
                "status": "FAILED",
                "error_code": "full_live_stdout_invalid",
            },
            process,
        )
    try:
        parsed = json.loads(stdout)
    except (TypeError, ValueError):
        parsed = None
    if not isinstance(parsed, Mapping):
        return (
            {
                "report_version": "phase4-6.full-formal-live-safe-error.v3",
                "result": "FAIL",
                "status": "FAILED",
                "error_code": "full_live_stdout_invalid",
            },
            process,
        )
    return dict(parsed), process


def _mapping(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, Mapping) else {}


def _sequence(value: object) -> Sequence[Any]:
    if isinstance(value, Sequence) and not isinstance(
        value,
        (str, bytes, bytearray),
    ):
        return value
    return ()


def _observed_http_dispatches(
    runner_summary: Mapping[str, Any],
) -> int | None:
    raw = _mapping(runner_summary.get("dispatch")).get(
        "actual_physical_dispatches"
    )
    if (
        not isinstance(raw, int)
        or isinstance(raw, bool)
        or raw < 0
    ):
        return None
    return raw


def _stage_contract_audit(output: Mapping[str, Any], *, stage: str) -> dict[str, Any]:
    meta = _mapping(output.get("_agent_meta"))
    schema = _mapping(output.get("schema_validation"))
    events = {
        str(item)
        for item in _sequence(output.get("audit_events"))
        if isinstance(item, str)
    }
    validation = _mapping(meta.get("validation_observability"))
    common_pass = (
        schema.get("status") == "passed"
        and list(_sequence(schema.get("errors"))) == []
        and output.get("resource_source") == "real_llm"
        and {"validated", "quality_checked", "persisted"}.issubset(events)
        and meta.get("source") == "llm"
        and meta.get("execution_mode") == "live"
        and meta.get("fallback_used") is False
        and meta.get("output_complete") is True
    )
    expected_contract = (
        ASSESSMENT_CONTRACT_VERSION
        if stage == "practice_test"
        else DECISION_VALIDATION_CONTRACT_VERSION
    )
    validation_pass = bool(validation) and (
        validation.get("contract_version") == expected_contract
        and (
            validation.get("validation_status") == "passed"
            or (
                validation.get("repair_applied") is True
                and validation.get("repair_response_valid") is True
                and validation.get("repair_dispatch_observed") is True
            )
        )
    )
    basis = (
        "validation_observability"
        if validation
        else "validation_observability_missing"
    )
    return {
        "expected_contract_version": expected_contract,
        "receipt_present": bool(validation),
        "effective_pass": bool(common_pass and validation_pass),
        "basis": basis,
        "resource_source": str(output.get("resource_source") or ""),
        "schema_status": str(schema.get("status") or ""),
    }


def _decision_shape_audit(output: Mapping[str, Any]) -> dict[str, Any]:
    meta = _mapping(output.get("_agent_meta"))
    validation = _mapping(meta.get("validation_observability"))
    shape = _mapping(validation.get("decision_shape"))
    disputes_count = int(shape.get("disputes_count") or 0)
    dispute_records = [
        item
        for item in _sequence(shape.get("disputes"))
        if isinstance(item, Mapping)
    ]
    dispute_materials_complete = (
        len(dispute_records) == disputes_count
        and all(
            item.get("object_present") is True
            and item.get("topic_present") is True
            and item.get("topic_type") == "string"
            and int(item.get("topic_trimmed_length") or 0) > 0
            and item.get("severity_present") is True
            and item.get("severity_type") == "string"
            and item.get("decision_after_type") == "string"
            and int(item.get("decision_after_length") or 0) > 0
            and item.get("evidence_present") is True
            and item.get("evidence_type") == "list"
            and int(item.get("evidence_count") or 0) > 0
            and item.get("participants_present") is True
            and item.get("participants_type") == "list"
            and int(item.get("participants_count") or 0) > 0
            and item.get("opinions_present") is True
            and item.get("opinions_type") == "object"
            and int(item.get("opinions_count") or 0) > 0
            for item in dispute_records
        )
    )
    primary_shape_complete = (
        validation.get("validation_status") == "passed"
        and shape.get("disputes_present") is True
        and shape.get("disputes_type") == "list"
        and shape.get("disputes_truncated") is False
        and dispute_materials_complete
    )
    repaired_contract_complete = (
        validation.get("repair_applied") is True
        and validation.get("repair_response_valid") is True
        and validation.get("repair_dispatch_observed") is True
    )
    return {
        "disputes_count": disputes_count,
        "shape_receipt_present": bool(shape),
        "disputes_present": shape.get("disputes_present") is True,
        "disputes_type": str(shape.get("disputes_type") or ""),
        "disputes_truncated": shape.get("disputes_truncated") is True,
        "evidence_complete": (
            validation.get("contract_version")
            == DECISION_VALIDATION_CONTRACT_VERSION
            and (primary_shape_complete or repaired_contract_complete)
        ),
    }


def _database_audit(database: Path) -> dict[str, Any]:
    """Read and validate formal artifacts without retaining their content."""

    previous = {
        key: os.environ.get(key)
        for key in (
            "DATABASE_URL",
            "LLM_PROVIDER",
            "OPENAI_COMPATIBLE_BASE_URL",
            "OPENAI_COMPATIBLE_MODEL",
            "OPENAI_COMPATIBLE_API_KEY",
            "TUTOR_PROVIDER",
            "VOICE_PROVIDER",
            "ENABLE_RAG_DEMO_SEED",
        )
    }
    os.environ.update(_disabled_provider_environment(database))
    backend_text = str(BACKEND_DIR)
    if backend_text not in sys.path:
        sys.path.insert(0, backend_text)
    try:
        from sqlalchemy import func, select

        from app.core import config as config_module
        from app.db import session as session_module
        from app.models.course import (
            Course,
            CourseSlide,
            CourseTestItem,
            LearningPath,
            PracticeGuide,
            UserCourse,
        )
        from app.models.generation import AgentLog, GenerationTask, ReviewReport
        from app.schemas.courseware import CoursewareDeck
        from app.schemas.courseware_evidence import CoursewareEvidenceOverlay
        from app.services.course_service import get_course_slides
        from app.services.courseware_evidence_adapter import (
            read_task_owned_evidence_sidecar,
        )
        from app.services.evidence_sidecar_service import (
            audit_persisted_sidecar_authority,
            validate_evidence_sidecar,
        )
        from app.services.personalized_rag_quality_service import (
            quality_gate_for_course,
        )
        from app.services.personalized_rag_storage_service import (
            load_personalized_rag_package,
        )

        config_module.get_settings.cache_clear()
        session_module.engine.dispose()
        with session_module.SessionLocal() as db:
            tasks = db.scalars(
                select(GenerationTask).order_by(GenerationTask.id)
            ).all()
            if len(tasks) != 1:
                return {
                    "status": "INVALID",
                    "issues": ["generation_task_count_invalid"],
                    "task_count": len(tasks),
                    "artifact_counts": {
                        key: 0 for key in EXPECTED_ARTIFACT_COUNTS
                    },
                }
            task = tasks[0]
            course_id = (
                int(task.result_course_id) if task.result_course_id else None
            )
            counts = {
                "courses": int(
                    db.scalar(
                        select(func.count())
                        .select_from(Course)
                        .where(Course.generation_task_id == task.id)
                    )
                    or 0
                ),
                "course_slides": int(
                    db.scalar(
                        select(func.count())
                        .select_from(CourseSlide)
                        .join(Course, CourseSlide.course_id == Course.id)
                        .where(Course.generation_task_id == task.id)
                    )
                    or 0
                ),
                "practice_guides": int(
                    db.scalar(
                        select(func.count())
                        .select_from(PracticeGuide)
                        .join(Course, PracticeGuide.course_id == Course.id)
                        .where(Course.generation_task_id == task.id)
                    )
                    or 0
                ),
                "test_items": int(
                    db.scalar(
                        select(func.count())
                        .select_from(CourseTestItem)
                        .join(Course, CourseTestItem.course_id == Course.id)
                        .where(Course.generation_task_id == task.id)
                    )
                    or 0
                ),
                "learning_paths": int(
                    db.scalar(
                        select(func.count())
                        .select_from(LearningPath)
                        .join(Course, LearningPath.course_id == Course.id)
                        .where(Course.generation_task_id == task.id)
                    )
                    or 0
                ),
                "review_reports": int(
                    db.scalar(
                        select(func.count())
                        .select_from(ReviewReport)
                        .where(ReviewReport.task_id == task.id)
                    )
                    or 0
                ),
                "user_courses": int(
                    db.scalar(
                        select(func.count())
                        .select_from(UserCourse)
                        .join(Course, UserCourse.course_id == Course.id)
                        .where(Course.generation_task_id == task.id)
                    )
                    or 0
                ),
                "evidence_sidecars": int(
                    db.scalar(
                        select(func.count())
                        .select_from(AgentLog)
                        .where(
                            AgentLog.task_id == task.id,
                            AgentLog.agent_key == "evidence_sidecar",
                        )
                    )
                    or 0
                ),
            }
            course = db.get(Course, course_id) if course_id else None
            logs = db.scalars(
                select(AgentLog)
                .where(
                    AgentLog.task_id == task.id,
                    AgentLog.agent_key.in_(("practice_test", "decision")),
                )
                .order_by(AgentLog.id)
            ).all()
            by_key: dict[str, list[Any]] = {
                "practice_test": [],
                "decision": [],
            }
            for log in logs:
                by_key.setdefault(str(log.agent_key), []).append(log)
            contract_audit: dict[str, Any] = {}
            for key in ("practice_test", "decision"):
                rows = by_key.get(key, [])
                output = (
                    rows[0].output_data
                    if len(rows) == 1
                    and rows[0].status == "success"
                    and isinstance(rows[0].output_data, Mapping)
                    else {}
                )
                contract_audit[key] = {
                    "log_count": len(rows),
                    "log_status": (
                        str(rows[0].status) if len(rows) == 1 else ""
                    ),
                    **_stage_contract_audit(output, stage=key),
                }
            decision_output = (
                by_key["decision"][0].output_data
                if len(by_key["decision"]) == 1
                and isinstance(by_key["decision"][0].output_data, Mapping)
                else {}
            )
            decision_shape = _decision_shape_audit(decision_output)
            ownership = {
                "course_matches_task": bool(
                    course is not None
                    and course.id == course_id
                    and course.generation_task_id == task.id
                    and course.user_id == task.user_id
                ),
                "course_slide_numbers_exact": False,
                "review_report_matches_task": False,
                "learning_path_matches_user": False,
                "user_course_matches_user": False,
            }
            quality: dict[str, Any] = {"status": "not_reached"}
            sidecar: dict[str, Any] = {"status": "not_reached"}
            courseware: dict[str, Any] = {"status": "not_reached"}
            if course is not None:
                slide_numbers = db.scalars(
                    select(CourseSlide.slide_no)
                    .where(CourseSlide.course_id == course.id)
                    .order_by(CourseSlide.slide_no)
                ).all()
                ownership["course_slide_numbers_exact"] = (
                    list(slide_numbers) == list(range(1, 9))
                )
                reports = db.scalars(
                    select(ReviewReport).where(
                        ReviewReport.task_id == task.id
                    )
                ).all()
                ownership["review_report_matches_task"] = (
                    len(reports) == 1
                    and reports[0].course_id == course.id
                )
                paths = db.scalars(
                    select(LearningPath).where(
                        LearningPath.course_id == course.id
                    )
                ).all()
                ownership["learning_path_matches_user"] = (
                    len(paths) == 1 and paths[0].user_id == task.user_id
                )
                relations = db.scalars(
                    select(UserCourse).where(
                        UserCourse.course_id == course.id
                    )
                ).all()
                ownership["user_course_matches_user"] = (
                    len(relations) == 1
                    and relations[0].user_id == task.user_id
                )
                gate = quality_gate_for_course(db, course=course)
                quality = {
                    "contract_version": gate.quality_gate_version,
                    "status": gate.status,
                    "can_start": gate.can_start,
                    "error_codes": list(gate.error_codes),
                    "warning_codes": list(gate.warning_codes),
                    "missing_tag_count": len(gate.missing_tags),
                    "missing_dimension_count": len(gate.missing_dimensions),
                    "course_status": str(course.status),
                    "course_review_status": str(
                        course.review_status or ""
                    ),
                    "review_report_status": (
                        str(reports[0].review_status)
                        if len(reports) == 1
                        else ""
                    ),
                    "review_report_risk_level": (
                        str(reports[0].risk_level)
                        if len(reports) == 1
                        else ""
                    ),
                }
                package = load_personalized_rag_package(db, course=course)
                if package is not None:
                    sidecar_read = read_task_owned_evidence_sidecar(
                        db,
                        course=course,
                        phase4_package=package,
                    )
                    if (
                        sidecar_read.status == "available"
                        and sidecar_read.sidecar is not None
                    ):
                        persisted = sidecar_read.sidecar
                        validate_evidence_sidecar(persisted)
                        audit_persisted_sidecar_authority(persisted)
                        canonical_refs = [
                            ref
                            for binding in persisted.artifact_bindings
                            for ref in (
                                binding.grounding_request_projection
                                .canonical_chunk_refs
                            )
                        ]
                        sidecar = {
                            "status": "available",
                            "contract_version": persisted.contract_version,
                            "artifact_binding_count": len(
                                persisted.artifact_bindings
                            ),
                            "receipt_count": len(
                                persisted.receipt_summaries
                            ),
                            "canonical_ref_count": len(canonical_refs),
                            "authority_replay_pass": True,
                            "sidecar_sha256": persisted.sidecar_sha256,
                        }
                slides_payload = get_course_slides(
                    db,
                    course_id=course.id,
                    current_user=None,
                )
                deck = CoursewareDeck.model_validate(
                    slides_payload.get("courseware")
                )
                overlay = CoursewareEvidenceOverlay.model_validate(
                    slides_payload.get("courseware_evidence")
                )
                citations = [
                    citation
                    for slide in overlay.slides
                    for citation in slide.citations
                ]
                courseware = {
                    "status": "ready",
                    "contract_version": deck.contract_version,
                    "evidence_contract_version": overlay.contract_version,
                    "slide_count": len(deck.slides),
                    "slide_numbers_exact": [
                        slide.slide_no for slide in deck.slides
                    ]
                    == list(range(1, 15)),
                    "generation_source": deck.generation_source,
                    "upstream_resource_source": (
                        deck.upstream_resource_source
                    ),
                    "fallback_used": deck.fallback_used,
                    "citation_count": len(citations),
                    "all_citations_verified": all(
                        citation.verification_status == "verified"
                        for citation in citations
                    ),
                }
            return {
                "status": "PASS",
                "task_id": int(task.id),
                "task_status": str(task.status),
                "task_current_stage": str(task.current_stage or ""),
                "course_id": course_id,
                "artifact_counts": counts,
                "ownership": ownership,
                "contracts": contract_audit,
                "decision": decision_shape,
                "quality": quality,
                "sidecar": sidecar,
                "courseware": courseware,
            }
    except Exception as exc:
        return {
            "status": "INVALID",
            "issues": [_safe_code(exc, "phase3_database_audit_failed")],
        }
    finally:
        try:
            if "session_module" in locals():
                session_module.engine.dispose()
            if "config_module" in locals():
                config_module.get_settings.cache_clear()
        except Exception:
            pass
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value


def _decimal(value: object, *, default: str = "999") -> Decimal:
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError):
        return Decimal(default)


def _cost_pair_within_limit(
    *,
    actual: object,
    reserved: object,
) -> bool:
    actual_cost = _decimal(actual)
    reserved_cost = _decimal(reserved)
    return (
        actual_cost.is_finite()
        and reserved_cost.is_finite()
        and Decimal("0")
        <= actual_cost
        <= reserved_cost
        <= APPROVED_COST_LIMIT_CNY
    )


def _runner_stdout_matches_summary(
    *,
    runner_summary: Mapping[str, Any],
    process: Mapping[str, Any],
) -> bool:
    stdout_bytes = _exact_int(process.get("stdout_bytes"))
    stdout_sha256 = process.get("stdout_sha256")
    if (
        stdout_bytes is None
        or stdout_bytes < 1
        or not isinstance(stdout_sha256, str)
        or SHA256_RE.fullmatch(stdout_sha256) is None
    ):
        return False
    payload = canonical_json_bytes(runner_summary)
    candidates = (payload + b"\n", payload + b"\r\n")
    return any(
        stdout_bytes == len(candidate)
        and stdout_sha256 == sha256_bytes(candidate)
        for candidate in candidates
    )


def _runner_elapsed_ms_valid(value: object) -> bool:
    if (
        not isinstance(value, (int, float))
        or isinstance(value, bool)
    ):
        return False
    elapsed_ms = Decimal(str(value))
    return (
        elapsed_ms.is_finite()
        and Decimal("0")
        <= elapsed_ms
        <= Decimal(TASK_TIMEOUT_SECONDS * 1000)
    )


def _runner_fixture_matches_summary(
    *,
    runner_summary: Mapping[str, Any],
    audit_directory: Path,
) -> bool:
    fixture = _mapping(runner_summary.get("fixture"))
    name = fixture.get("name")
    if (
        not isinstance(name, str)
        or name != f"{runner_summary.get('session_id')}.json"
        or "/" in name
        or "\\" in name
    ):
        return False
    try:
        resolved_audit = audit_directory.resolve(strict=True)
        path = (resolved_audit / name).resolve(strict=True)
        raw = path.read_bytes()
    except OSError:
        return False
    expected_summary = dict(runner_summary)
    expected_summary.pop("fixture", None)
    expected = canonical_json_bytes(expected_summary)
    return (
        path.parent == resolved_audit
        and path.is_file()
        and not _is_reparse_point(path)
        and raw == expected
        and fixture.get("size_bytes") == len(raw)
        and fixture.get("sha256") == sha256_bytes(raw)
    )


def build_gate_decision(
    *,
    session_id: str,
    expected_head: str,
    expected_runner_sha256: str,
    expected_worktree: Path,
    expected_audit_directory: Path,
    runner_summary: Mapping[str, Any],
    process: Mapping[str, Any],
    database_audit: Mapping[str, Any],
    task7_prerequisite: Mapping[str, Any],
) -> dict[str, Any]:
    issues: list[str] = []

    def require(condition: bool, code: str) -> None:
        if not condition and code not in issues:
            issues.append(code)

    source = _mapping(runner_summary.get("source_summary"))
    dispatch = _mapping(runner_summary.get("dispatch"))
    reservation = _mapping(runner_summary.get("budget_reservation"))
    usage_observability = _mapping(
        runner_summary.get("usage_observability")
    )
    runner_candidate = _mapping(runner_summary.get("candidate"))
    runner_fixture = _mapping(runner_summary.get("fixture"))
    resolved_expected_worktree = str(expected_worktree.resolve(strict=True))
    stages = {
        str(item.get("agent_key") or ""): item
        for item in _sequence(runner_summary.get("stage_ledger"))
        if isinstance(item, Mapping)
    }
    require(
        process.get("invocation_count") == 1
        and process.get("exit_code") == 0
        and process.get("timed_out") is False
        and _runner_elapsed_ms_valid(process.get("elapsed_ms")),
        "runner_process_invalid",
    )
    require(
        task7_prerequisite.get("status") == "PASS"
        and task7_prerequisite.get("review_sha256")
        == TASK7_COMPLETION_REVIEW_SHA256
        and task7_prerequisite.get("route_acceptance_count") == 23
        and task7_prerequisite.get("browser_persistence_acceptance")
        == "PASS"
        and task7_prerequisite.get("provider_scope")
        == "not_used_in_task7_prerequisite",
        "task7_prerequisite_invalid",
    )
    require(
        runner_summary.get("report_version")
        == "phase4-6.full-formal-live-acceptance.v2"
        and runner_summary.get("session_id") == session_id
        and runner_summary.get("candidate_commit") == expected_head
        and runner_summary.get("provider") == EXPECTED_PROVIDER
        and runner_summary.get("model") == EXPECTED_MODEL
        and runner_summary.get("request_type") == "full/formal"
        and runner_summary.get("browser_acceptance") == "PENDING"
        and runner_candidate.get("head") == expected_head
        and runner_candidate.get("branch") == EXPECTED_BRANCH
        and runner_candidate.get("worktree") == resolved_expected_worktree
        and runner_candidate.get("runner_sha256")
        == expected_runner_sha256
        and runner_fixture.get("name") == f"{session_id}.json"
        and isinstance(runner_fixture.get("size_bytes"), int)
        and not isinstance(runner_fixture.get("size_bytes"), bool)
        and 1
        <= int(runner_fixture.get("size_bytes"))
        <= full_runner.FIXTURE_SIZE_LIMIT_BYTES
        and isinstance(runner_fixture.get("sha256"), str)
        and SHA256_RE.fullmatch(str(runner_fixture.get("sha256")))
        is not None
        and _runner_stdout_matches_summary(
            runner_summary=runner_summary,
            process=process,
        )
        and _runner_fixture_matches_summary(
            runner_summary=runner_summary,
            audit_directory=expected_audit_directory,
        ),
        "runner_identity_invalid",
    )
    require(runner_summary.get("result") == "PASS", "runner_result_failed")
    require(not _sequence(runner_summary.get("issues")), "runner_issues_present")
    require(
        runner_summary.get("task_status") == "completed"
        and runner_summary.get("task_current_stage") == "completed"
        and isinstance(runner_summary.get("course_id"), int),
        "task_completion_invalid",
    )
    require(
        source.get("content_source") == "real_llm"
        and source.get("execution_mode") == "live"
        and source.get("output_complete") is True
        and source.get("fallback_used") is False
        and source.get("seed_involved") is False
        and source.get("synthetic_trace") is False
        and source.get("provider") == EXPECTED_PROVIDER
        and source.get("model") == EXPECTED_MODEL,
        "real_llm_source_invalid",
    )
    require(
        source.get("quality_gate_version") == QUALITY_GATE_VERSION,
        "quality_gate_source_invalid",
    )
    require(
        all(
            key in stages
            and stages[key].get("status") == "success"
            and stages[key].get("fallback_used") is False
            and stages[key].get("output_complete") is True
            for key in REQUIRED_STAGE_KEYS
        ),
        "required_stage_invalid",
    )
    actual_physical = int(
        dispatch.get("actual_physical_dispatches") or 0
    )
    require(
        1 <= actual_physical <= PHYSICAL_DISPATCH_CAP
        and int(dispatch.get("actual_logical_requests") or 0)
        == actual_physical
        and int(dispatch.get("transport_retries") or 0) == 0
        and 0 <= int(dispatch.get("model_repairs") or 0)
        <= MODEL_REPAIR_CAP
        and int(dispatch.get("primary_logical_requests") or 0)
        <= PRIMARY_CALL_CAP
        and int(dispatch.get("model_repair_requests") or 0)
        <= MODEL_REPAIR_CAP
        and int(dispatch.get("primary_logical_requests") or 0)
        + int(dispatch.get("model_repair_requests") or 0)
        == actual_physical
        and int(dispatch.get("model_repairs") or 0)
        == int(dispatch.get("model_repair_requests") or 0)
        and dispatch.get("complete") is True
        and not _sequence(
            dispatch.get("unknown_logical_call_kind_sequences")
        )
        and not _sequence(
            dispatch.get("invalid_logical_call_identity_sequences")
        )
        and not _sequence(dispatch.get("duplicate_logical_call_ids"))
        and not _sequence(
            dispatch.get("repair_invocation_roots_over_limit")
        )
        and not _sequence(
            dispatch.get("orphan_repair_logical_call_ids")
        ),
        "dispatch_budget_invalid",
    )
    require(
        reservation.get("policy") == RESERVATION_POLICY
        and reservation.get("approved_cost_limit_cny") == "1.00"
        and reservation.get("metadata_valid") is True
        and reservation.get("budget_exhausted") is False
        and reservation.get("request_deadline_exhausted") is False
        and reservation.get("denied_reservation") is None
        and int(reservation.get("accepted_request_count") or 0)
        == actual_physical
        and int(reservation.get("request_size_bytes") or 0) > 0
        and int(reservation.get("reserved_input_tokens") or 0)
        == int(reservation.get("request_size_bytes") or 0)
        and int(reservation.get("reserved_output_tokens") or 0) > 0
        and _cost_pair_within_limit(
            actual=runner_summary.get("actual_cost_cny"),
            reserved=reservation.get("cumulative_reserved_cost_cny"),
        ),
        "cost_budget_invalid",
    )
    require(
        usage_observability.get("contract")
        == USAGE_OBSERVATION_CONTRACT
        and usage_observability.get("complete") is True
        and int(
            usage_observability.get("expected_dispatch_count") or 0
        )
        == actual_physical
        and int(
            usage_observability.get("observed_valid_usage_count") or 0
        )
        == actual_physical
        and not _sequence(usage_observability.get("invalid_sequences"))
        and int(
            usage_observability.get("reservation_covered_usage_count")
            or 0
        )
        == actual_physical
        and usage_observability.get("reservation_coverage_complete")
        is True
        and not _sequence(
            usage_observability.get(
                "reservation_uncovered_sequences"
            )
        ),
        "usage_observability_invalid",
    )
    require(
        dict(_mapping(runner_summary.get("artifact_counts")))
        == EXPECTED_ARTIFACT_COUNTS,
        "runner_artifact_counts_invalid",
    )
    runner_sidecar = _mapping(runner_summary.get("sidecar"))
    require(
        runner_sidecar.get("status") == "available"
        and int(runner_sidecar.get("artifact_binding_count") or 0) == 22
        and int(runner_sidecar.get("receipt_count") or 0) >= 22
        and int(
            runner_sidecar.get("receipt_transport_retry_count") or 0
        )
        == 0
        and runner_sidecar.get("used_subset_consumed") is True
        and runner_sidecar.get("consumed_subset_retrieved") is True,
        "runner_sidecar_invalid",
    )
    runner_courseware = _mapping(runner_summary.get("courseware"))
    require(
        runner_courseware.get("status") == "ready"
        and int(runner_courseware.get("slide_count") or 0) == 14
        and int(
            runner_courseware.get("overlay_citation_count") or 0
        )
        >= 1
        and runner_courseware.get("all_citations_canonical_verified")
        is True,
        "runner_courseware_invalid",
    )

    require(
        database_audit.get("status") == "PASS",
        "database_audit_invalid",
    )
    require(
        database_audit.get("task_status") == "completed"
        and database_audit.get("task_current_stage") == "completed"
        and database_audit.get("course_id")
        == runner_summary.get("course_id"),
        "database_task_invalid",
    )
    require(
        dict(_mapping(database_audit.get("artifact_counts")))
        == EXPECTED_ARTIFACT_COUNTS,
        "database_artifact_counts_invalid",
    )
    database_counts = dict(
        _mapping(database_audit.get("artifact_counts"))
    )
    rollback_clean = (
        all(int(value or 0) == 0 for value in database_counts.values())
        and database_audit.get("course_id") is None
    )
    if runner_summary.get("result") != "PASS":
        require(rollback_clean, "failed_run_left_formal_artifacts")
    ownership = _mapping(database_audit.get("ownership"))
    require(
        bool(ownership)
        and all(value is True for value in ownership.values()),
        "artifact_ownership_invalid",
    )
    contracts = _mapping(database_audit.get("contracts"))
    require(
        all(
            _mapping(contracts.get(key)).get("log_count") == 1
            and _mapping(contracts.get(key)).get("log_status") == "success"
            and _mapping(contracts.get(key)).get("effective_pass") is True
            for key in ("practice_test", "decision")
        ),
        "agent_contract_invalid",
    )
    decision = _mapping(database_audit.get("decision"))
    require(
        decision.get("evidence_complete") is True,
        "decision_evidence_incomplete",
    )
    quality = _mapping(database_audit.get("quality"))
    require(
        quality.get("contract_version") == QUALITY_GATE_VERSION
        and quality.get("status") == "approved"
        and quality.get("can_start") is True
        and not _sequence(quality.get("error_codes"))
        and not _sequence(quality.get("warning_codes"))
        and quality.get("course_status") == "published",
        "quality_gate_invalid",
    )
    persisted_sidecar = _mapping(database_audit.get("sidecar"))
    require(
        persisted_sidecar.get("status") == "available"
        and persisted_sidecar.get("artifact_binding_count") == 22
        and int(persisted_sidecar.get("receipt_count") or 0) >= 22
        and persisted_sidecar.get("authority_replay_pass") is True,
        "persisted_sidecar_invalid",
    )
    persisted_courseware = _mapping(database_audit.get("courseware"))
    require(
        persisted_courseware.get("status") == "ready"
        and persisted_courseware.get("contract_version")
        == "phase5.courseware.v1"
        and persisted_courseware.get("slide_count") == 14
        and persisted_courseware.get("slide_numbers_exact") is True
        and persisted_courseware.get("generation_source")
        == "derived_from_course"
        and persisted_courseware.get("upstream_resource_source")
        == "real_llm"
        and persisted_courseware.get("fallback_used") is False
        and int(persisted_courseware.get("citation_count") or 0) >= 1
        and persisted_courseware.get("all_citations_verified") is True,
        "persisted_courseware_invalid",
    )

    decision_value = "GO" if not issues else "FAIL"
    return {
        "contract_version": DECISION_CONTRACT_VERSION,
        "session_id": session_id,
        "decision": decision_value,
        "issues": issues,
        "formal_gate_state": (
            _go_gate_state()
            if decision_value == "GO"
            else _blocked_gate_state()
        ),
        "checks": {
            "runner_result": str(runner_summary.get("result") or ""),
            "runner_process": {
                "exit_code": process.get("exit_code"),
                "timed_out": process.get("timed_out"),
                "invocation_count": process.get("invocation_count"),
                "elapsed_ms": process.get("elapsed_ms"),
            },
            "runner_identity": {
                "report_version": str(
                    runner_summary.get("report_version") or ""
                ),
                "candidate_commit": str(
                    runner_summary.get("candidate_commit") or ""
                ),
                "worktree": str(runner_candidate.get("worktree") or ""),
                "runner_sha256": str(
                    runner_candidate.get("runner_sha256") or ""
                ),
                "summary_sha256": canonical_sha256(runner_summary),
                "summary_bytes": len(canonical_json_bytes(runner_summary)),
                "stdout_sha256": str(process.get("stdout_sha256") or ""),
                "stdout_bytes": process.get("stdout_bytes"),
                "stdout_bound": _runner_stdout_matches_summary(
                    runner_summary=runner_summary,
                    process=process,
                ),
                "fixture": {
                    "name": runner_fixture.get("name"),
                    "size_bytes": runner_fixture.get("size_bytes"),
                    "sha256": runner_fixture.get("sha256"),
                },
                "session_id_matches": (
                    runner_summary.get("session_id") == session_id
                ),
                "candidate_commit_matches": (
                    runner_summary.get("candidate_commit") == expected_head
                ),
            },
            "task7_prerequisite": dict(task7_prerequisite),
            "source": {
                key: source.get(key)
                for key in (
                    "content_source",
                    "execution_mode",
                    "output_complete",
                    "fallback_used",
                    "seed_involved",
                    "synthetic_trace",
                    "provider",
                    "model",
                    "quality_gate_version",
                )
            },
            "required_stages": {
                key: {
                    "status": stages[key].get("status"),
                    "fallback_used": stages[key].get("fallback_used"),
                    "output_complete": stages[key].get("output_complete"),
                }
                for key in REQUIRED_STAGE_KEYS
                if key in stages
            },
            "usage_observability": dict(usage_observability),
            "budget_reservation": {
                key: reservation.get(key)
                for key in (
                    "policy",
                    "approved_cost_limit_cny",
                    "metadata_valid",
                    "budget_exhausted",
                    "request_deadline_exhausted",
                    "denied_reservation",
                    "accepted_request_count",
                    "request_size_bytes",
                    "reserved_input_tokens",
                    "reserved_output_tokens",
                    "cumulative_reserved_cost_cny",
                )
            },
            "task_id": database_audit.get("task_id"),
            "course_id": database_audit.get("course_id"),
            "artifact_counts": dict(
                _mapping(database_audit.get("artifact_counts"))
            ),
            "failed_run_rollback_clean": rollback_clean,
            "assessment_contract": dict(
                _mapping(contracts.get("practice_test"))
            ),
            "decision_contract": dict(
                _mapping(contracts.get("decision"))
            ),
            "decision_evidence": dict(decision),
            "quality_gate": dict(quality),
            "evidence_sidecar": dict(persisted_sidecar),
            "courseware": dict(persisted_courseware),
            "dispatch": {
                "physical": actual_physical,
                "primary": int(
                    dispatch.get("primary_logical_requests") or 0
                ),
                "transport_retries": int(
                    dispatch.get("transport_retries") or 0
                ),
                "model_repairs": int(
                    dispatch.get("model_repairs") or 0
                ),
                "repair_requests": int(
                    dispatch.get("model_repair_requests") or 0
                ),
                "contract_complete": (
                    dispatch.get("complete") is True
                ),
                "unknown_kind_sequences": list(
                    _sequence(
                        dispatch.get(
                            "unknown_logical_call_kind_sequences"
                        )
                    )
                ),
                "invalid_identity_sequences": list(
                    _sequence(
                        dispatch.get(
                            "invalid_logical_call_identity_sequences"
                        )
                    )
                ),
                "duplicate_logical_call_ids": list(
                    _sequence(
                        dispatch.get("duplicate_logical_call_ids")
                    )
                ),
                "repair_units_over_limit": list(
                    _sequence(
                        dispatch.get(
                            "repair_invocation_roots_over_limit"
                        )
                    )
                ),
                "orphan_repair_logical_call_ids": list(
                    _sequence(
                        dispatch.get(
                            "orphan_repair_logical_call_ids"
                        )
                    )
                ),
            },
            "cost": {
                "reserved_cny": str(
                    reservation.get("cumulative_reserved_cost_cny") or ""
                ),
                "actual_cny": str(
                    runner_summary.get("actual_cost_cny") or ""
                ),
                "limit_cny": format(APPROVED_COST_LIMIT_CNY, ".2f"),
            },
        },
        "archive_validity_rule": ARCHIVE_VALIDITY_RULE,
        "generated_at_utc": _utc_now(),
    }


def _blocked_gate_state() -> dict[str, str]:
    return {
        "REAL_LLM": "NOT_VERIFIED",
        "PHASE4_6_EXIT_GATE": "FAIL",
        "TASK7_FORMAL_GATE": "BLOCKED",
    }


def _go_gate_state() -> dict[str, str]:
    return {
        "REAL_LLM": "VERIFIED",
        "PHASE4_6_EXIT_GATE": "PASS",
        "TASK7_FORMAL_GATE": "PASS",
    }


def _safe_failure_decision(*, session_id: str, code: object) -> dict[str, Any]:
    return {
        "contract_version": DECISION_CONTRACT_VERSION,
        "session_id": session_id,
        "decision": "FAIL",
        "issues": [_safe_code(code)],
        "formal_gate_state": _blocked_gate_state(),
        "checks": {},
        "archive_validity_rule": ARCHIVE_VALIDITY_RULE,
        "generated_at_utc": _utc_now(),
    }


def _atomic_write_new(path: Path, value: Mapping[str, Any]) -> None:
    payload = canonical_json_bytes(value)
    if len(payload) > MAX_SAFE_JSON_BYTES:
        raise Phase3FormalAcceptanceError("phase3_evidence_too_large")
    temporary = path.with_name(f".{path.name}.tmp")
    if path.exists() or path.is_symlink() or temporary.exists():
        raise Phase3FormalAcceptanceError("phase3_evidence_already_exists")
    try:
        with temporary.open("xb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    except OSError as exc:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        raise Phase3FormalAcceptanceError("phase3_evidence_write_failed") from exc


def _privacy_scan_json_files(
    paths: Sequence[Path],
    *,
    secret_values: Sequence[str],
) -> None:
    forbidden_keys = frozenset(
        {
            "messages",
            "prompt",
            "raw_prompt",
            "raw_response",
            "response_body",
            "provider_body",
            "content_md",
            "content_html",
        }
    )
    answer_keys = frozenset({"answer", "reference_answer"})
    secrets = tuple(value for value in secret_values if value)

    def inspect(value: Any, *, parent_key: str | None = None) -> None:
        if isinstance(value, Mapping):
            for raw_key, child in value.items():
                if not isinstance(raw_key, str):
                    raise Phase3FormalAcceptanceError(
                        "phase3_privacy_scan_failed"
                    )
                key = raw_key.casefold()
                if key in forbidden_keys:
                    raise Phase3FormalAcceptanceError(
                        "phase3_privacy_scan_failed"
                    )
                if key in answer_keys and not (
                    parent_key == "candidate_source_fields_present"
                    and isinstance(child, bool)
                ):
                    raise Phase3FormalAcceptanceError(
                        "phase3_privacy_scan_failed"
                    )
                inspect(child, parent_key=key)
        elif isinstance(value, list):
            for child in value:
                inspect(child, parent_key=parent_key)

    for path in paths:
        try:
            raw = path.read_bytes()
            text = raw.decode("utf-8")
            payload = json.loads(text)
        except (OSError, UnicodeError, TypeError, ValueError) as exc:
            raise Phase3FormalAcceptanceError(
                "phase3_privacy_scan_failed"
            ) from exc
        if not isinstance(payload, Mapping):
            raise Phase3FormalAcceptanceError(
                "phase3_privacy_scan_failed"
            )
        if (
            any(secret in text for secret in secrets)
            or GENERIC_API_KEY_RE.search(text) is not None
        ):
            raise Phase3FormalAcceptanceError("phase3_privacy_scan_failed")
        inspect(payload)


def _relative_file_facts(
    session_root: Path,
) -> tuple[dict[str, Any], dict[str, Any]]:
    temporary_files: dict[str, Any] = {}
    archive_files: dict[str, Any] = {}
    for path in sorted(session_root.rglob("*")):
        if _is_reparse_point(path):
            raise Phase3FormalAcceptanceError("phase3_reparse_forbidden")
        if path.is_dir():
            continue
        relative = path.relative_to(session_root).as_posix()
        if relative == MANIFEST_FILE:
            continue
        if "/." in relative:
            raise Phase3FormalAcceptanceError(
                "phase3_temporary_file_shape_invalid"
            )
        fact = {"bytes": path.stat().st_size, "sha256": sha256_file(path)}
        temporary_files[relative] = fact
        if SAFE_RELATIVE_PATH_RE.fullmatch(relative):
            archive_files[relative] = fact
        elif (
            relative != DATABASE_RELATIVE_PATH
            and relative not in DATABASE_SIDECAR_RELATIVE_PATHS
        ):
            raise Phase3FormalAcceptanceError(
                "phase3_temporary_file_shape_invalid"
            )
    if DATABASE_RELATIVE_PATH not in temporary_files:
        raise Phase3FormalAcceptanceError("phase3_database_missing")
    if (
        f"evidence/{EXECUTION_FILE}" not in archive_files
        or f"evidence/{DECISION_FILE}" not in archive_files
    ):
        raise Phase3FormalAcceptanceError("phase3_evidence_incomplete")
    return temporary_files, archive_files


def _manifest_payload(
    *,
    session_id: str,
    temporary_files: Mapping[str, Any],
    archive_files: Mapping[str, Any],
) -> dict[str, Any]:
    index = {
        "temporary_files": dict(temporary_files),
        "archive_files": dict(archive_files),
    }
    database = _mapping(temporary_files.get(DATABASE_RELATIVE_PATH))
    database_sidecars = {
        relative: temporary_files[relative]
        for relative in sorted(DATABASE_SIDECAR_RELATIVE_PATHS)
        if relative in temporary_files
    }
    return {
        "contract_version": MANIFEST_CONTRACT_VERSION,
        "session_id": session_id,
        "evidence_contracts": [
            EXECUTION_CONTRACT_VERSION,
            DECISION_CONTRACT_VERSION,
        ],
        "temporary_files": dict(temporary_files),
        "archive_files": dict(archive_files),
        "database": {
            "relative_path": DATABASE_RELATIVE_PATH,
            "bytes": database.get("bytes"),
            "sha256": database.get("sha256"),
            "retention_mode": DATABASE_RETENTION_MODE,
            "sidecars": database_sidecars,
            "snapshot_state": (
                "incomplete_sidecars_retained"
                if database_sidecars
                else "complete"
            ),
        },
        "bundle_sha256": canonical_sha256(index),
        "privacy_mode": PRIVACY_MODE,
        "generated_at_utc": _utc_now(),
    }


def _verify_declared_files(
    *,
    root: Path,
    declared: Mapping[str, Any],
    extra_allowed: frozenset[str],
) -> None:
    for path in root.rglob("*"):
        if _is_reparse_point(path):
            raise Phase3FormalAcceptanceError("phase3_reparse_forbidden")
    actual = {
        path.relative_to(root).as_posix()
        for path in root.rglob("*")
        if path.is_file()
    }
    if actual != set(declared) | set(extra_allowed):
        raise Phase3FormalAcceptanceError("phase3_file_set_mismatch")
    for relative, fact in declared.items():
        if not isinstance(relative, str) or not isinstance(fact, Mapping):
            raise Phase3FormalAcceptanceError("phase3_manifest_shape_invalid")
        path = root / Path(relative)
        if (
            not path.is_file()
            or _is_reparse_point(path)
            or path.stat().st_size != int(fact.get("bytes") or -1)
            or sha256_file(path) != fact.get("sha256")
        ):
            raise Phase3FormalAcceptanceError("phase3_file_hash_mismatch")


def _validate_manifest_contract(
    manifest: Mapping[str, Any],
    *,
    session_id: str,
) -> tuple[dict[str, Any], dict[str, Any]]:
    required_keys = {
        "contract_version",
        "session_id",
        "evidence_contracts",
        "temporary_files",
        "archive_files",
        "database",
        "bundle_sha256",
        "privacy_mode",
        "generated_at_utc",
    }
    if (
        set(manifest) != required_keys
        or manifest.get("contract_version") != MANIFEST_CONTRACT_VERSION
        or manifest.get("session_id") != session_id
        or manifest.get("evidence_contracts")
        != [EXECUTION_CONTRACT_VERSION, DECISION_CONTRACT_VERSION]
        or manifest.get("privacy_mode") != PRIVACY_MODE
        or not isinstance(manifest.get("generated_at_utc"), str)
        or not manifest.get("generated_at_utc")
    ):
        raise Phase3FormalAcceptanceError("phase3_manifest_shape_invalid")

    temporary_files = dict(_mapping(manifest.get("temporary_files")))
    archive_files = dict(_mapping(manifest.get("archive_files")))
    database_path = DATABASE_RELATIVE_PATH
    database_sidecar_paths = set(temporary_files) & set(
        DATABASE_SIDECAR_RELATIVE_PATHS
    )
    required_evidence = {
        f"evidence/{EXECUTION_FILE}",
        f"evidence/{DECISION_FILE}",
    }
    if (
        not archive_files
        or not required_evidence.issubset(archive_files)
        or database_path in archive_files
        or set(archive_files) & set(DATABASE_SIDECAR_RELATIVE_PATHS)
        or set(temporary_files)
        != set(archive_files) | {database_path} | database_sidecar_paths
    ):
        raise Phase3FormalAcceptanceError("phase3_manifest_shape_invalid")

    for relative, fact in temporary_files.items():
        is_database_file = (
            relative == database_path
            or relative in DATABASE_SIDECAR_RELATIVE_PATHS
        )
        if (
            not isinstance(relative, str)
            or (
                not is_database_file
                and SAFE_RELATIVE_PATH_RE.fullmatch(relative) is None
            )
            or not isinstance(fact, Mapping)
            or set(fact) != {"bytes", "sha256"}
            or not isinstance(fact.get("bytes"), int)
            or isinstance(fact.get("bytes"), bool)
            or int(fact.get("bytes") or 0) < 1
            or not isinstance(fact.get("sha256"), str)
            or SHA256_RE.fullmatch(str(fact.get("sha256"))) is None
        ):
            raise Phase3FormalAcceptanceError("phase3_manifest_shape_invalid")
    for relative, fact in archive_files.items():
        if temporary_files.get(relative) != fact:
            raise Phase3FormalAcceptanceError("phase3_manifest_shape_invalid")

    database = _mapping(manifest.get("database"))
    database_fact = _mapping(temporary_files.get(database_path))
    declared_sidecars = _mapping(database.get("sidecars"))
    expected_sidecars = {
        relative: temporary_files[relative]
        for relative in sorted(database_sidecar_paths)
    }
    if (
        set(database) != {
            "relative_path",
            "bytes",
            "sha256",
            "retention_mode",
            "sidecars",
            "snapshot_state",
        }
        or database.get("relative_path") != database_path
        or database.get("bytes") != database_fact.get("bytes")
        or database.get("sha256") != database_fact.get("sha256")
        or database.get("retention_mode") != DATABASE_RETENTION_MODE
        or dict(declared_sidecars) != expected_sidecars
        or database.get("snapshot_state")
        != (
            "incomplete_sidecars_retained"
            if expected_sidecars
            else "complete"
        )
    ):
        raise Phase3FormalAcceptanceError("phase3_manifest_shape_invalid")

    expected_bundle = canonical_sha256(
        {
            "temporary_files": temporary_files,
            "archive_files": archive_files,
        }
    )
    if (
        not isinstance(manifest.get("bundle_sha256"), str)
        or manifest.get("bundle_sha256") != expected_bundle
    ):
        raise Phase3FormalAcceptanceError("phase3_bundle_hash_mismatch")
    return temporary_files, archive_files


def _exact_int(value: object) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    return None


def _validate_go_decision_checks(
    *,
    checks: Mapping[str, Any],
    execution: Mapping[str, Any],
    session_id: str,
) -> None:
    source = _mapping(checks.get("source"))
    stages = _mapping(checks.get("required_stages"))
    process_check = _mapping(checks.get("runner_process"))
    identity = _mapping(checks.get("runner_identity"))
    task7 = _mapping(checks.get("task7_prerequisite"))
    usage = _mapping(checks.get("usage_observability"))
    reservation = _mapping(checks.get("budget_reservation"))
    assessment = _mapping(checks.get("assessment_contract"))
    decision_contract = _mapping(checks.get("decision_contract"))
    decision_evidence = _mapping(checks.get("decision_evidence"))
    quality = _mapping(checks.get("quality_gate"))
    sidecar = _mapping(checks.get("evidence_sidecar"))
    courseware = _mapping(checks.get("courseware"))
    dispatch = _mapping(checks.get("dispatch"))
    cost = _mapping(checks.get("cost"))
    archived_process = _mapping(execution.get("process"))
    archived_runner = _mapping(execution.get("runner"))
    database_audit = _mapping(execution.get("database_audit"))
    preflight = _mapping(execution.get("preflight"))
    preflight_candidate = _mapping(preflight.get("candidate"))
    preflight_task7 = _mapping(preflight.get("task7_prerequisite"))
    actual_physical = _exact_int(dispatch.get("physical"))
    accepted_requests = _exact_int(
        reservation.get("accepted_request_count")
    )
    request_size = _exact_int(reservation.get("request_size_bytes"))
    reserved_input = _exact_int(reservation.get("reserved_input_tokens"))
    reserved_output = _exact_int(reservation.get("reserved_output_tokens"))
    expected_usage = _exact_int(usage.get("expected_dispatch_count"))
    observed_usage = _exact_int(
        usage.get("observed_valid_usage_count")
    )
    covered_usage = _exact_int(
        usage.get("reservation_covered_usage_count")
    )
    identity_summary_bytes = _exact_int(identity.get("summary_bytes"))
    identity_stdout_bytes = _exact_int(identity.get("stdout_bytes"))
    fixture = _mapping(identity.get("fixture"))
    if not (
        checks.get("runner_result") == "PASS"
        and set(process_check)
        == {
            "exit_code",
            "timed_out",
            "invocation_count",
            "elapsed_ms",
        }
        and process_check.get("exit_code") == 0
        and process_check.get("timed_out") is False
        and process_check.get("invocation_count") == 1
        and _runner_elapsed_ms_valid(process_check.get("elapsed_ms"))
        and all(
            process_check.get(key) == archived_process.get(key)
            for key in (
                "exit_code",
                "timed_out",
                "invocation_count",
                "elapsed_ms",
            )
        )
        and identity.get("report_version")
        == "phase4-6.full-formal-live-acceptance.v2"
        and identity.get("session_id_matches") is True
        and identity.get("candidate_commit_matches") is True
        and isinstance(identity.get("candidate_commit"), str)
        and HEAD_RE.fullmatch(str(identity.get("candidate_commit"))) is not None
        and isinstance(identity.get("worktree"), str)
        and bool(identity.get("worktree"))
        and isinstance(identity.get("runner_sha256"), str)
        and SHA256_RE.fullmatch(str(identity.get("runner_sha256")))
        is not None
        and isinstance(identity.get("summary_sha256"), str)
        and SHA256_RE.fullmatch(str(identity.get("summary_sha256")))
        is not None
        and identity_summary_bytes is not None
        and identity_summary_bytes > 0
        and identity.get("stdout_bound") is True
        and isinstance(identity.get("stdout_sha256"), str)
        and SHA256_RE.fullmatch(str(identity.get("stdout_sha256")))
        is not None
        and identity_stdout_bytes is not None
        and identity_stdout_bytes > 0
        and fixture.get("name") == f"{session_id}.json"
        and _exact_int(fixture.get("size_bytes")) is not None
        and 1
        <= int(fixture.get("size_bytes"))
        <= full_runner.FIXTURE_SIZE_LIMIT_BYTES
        and isinstance(fixture.get("sha256"), str)
        and SHA256_RE.fullmatch(str(fixture.get("sha256"))) is not None
        and preflight_candidate.get("head")
        == identity.get("candidate_commit")
        and preflight_candidate.get("branch") == EXPECTED_BRANCH
        and preflight_candidate.get("worktree") == identity.get("worktree")
        and preflight_candidate.get("runner_sha256")
        == identity.get("runner_sha256")
        and archived_runner.get("result") == "PASS"
        and archived_runner.get("report_version")
        == identity.get("report_version")
        and archived_runner.get("summary_sha256")
        == identity.get("summary_sha256")
        and archived_runner.get("summary_bytes")
        == identity_summary_bytes
        and archived_process.get("stdout_sha256")
        == identity.get("stdout_sha256")
        and archived_process.get("stdout_bytes")
        == identity_stdout_bytes
        and task7.get("status") == "PASS"
        and task7.get("review_sha256")
        == TASK7_COMPLETION_REVIEW_SHA256
        and task7.get("route_acceptance_count") == 23
        and task7.get("browser_persistence_acceptance") == "PASS"
        and task7.get("provider_scope")
        == "not_used_in_task7_prerequisite"
        and dict(preflight_task7) == dict(task7)
        and source.get("content_source") == "real_llm"
        and source.get("execution_mode") == "live"
        and source.get("output_complete") is True
        and source.get("fallback_used") is False
        and source.get("seed_involved") is False
        and source.get("synthetic_trace") is False
        and source.get("provider") == EXPECTED_PROVIDER
        and source.get("model") == EXPECTED_MODEL
        and source.get("quality_gate_version") == QUALITY_GATE_VERSION
        and set(stages) == set(REQUIRED_STAGE_KEYS)
        and all(
            _mapping(stages.get(key)).get("status") == "success"
            and _mapping(stages.get(key)).get("fallback_used") is False
            and _mapping(stages.get(key)).get("output_complete") is True
            for key in REQUIRED_STAGE_KEYS
        )
        and actual_physical is not None
        and 1 <= actual_physical <= PHYSICAL_DISPATCH_CAP
        and _exact_int(dispatch.get("primary")) is not None
        and 0 <= int(dispatch.get("primary")) <= PRIMARY_CALL_CAP
        and _exact_int(dispatch.get("transport_retries")) == 0
        and _exact_int(dispatch.get("model_repairs")) is not None
        and 0
        <= int(dispatch.get("model_repairs"))
        <= MODEL_REPAIR_CAP
        and _exact_int(dispatch.get("repair_requests")) is not None
        and int(dispatch.get("repair_requests"))
        == int(dispatch.get("model_repairs"))
        and int(dispatch.get("primary"))
        + int(dispatch.get("repair_requests"))
        == actual_physical
        and dispatch.get("contract_complete") is True
        and not _sequence(dispatch.get("unknown_kind_sequences"))
        and not _sequence(dispatch.get("invalid_identity_sequences"))
        and not _sequence(dispatch.get("duplicate_logical_call_ids"))
        and not _sequence(dispatch.get("repair_units_over_limit"))
        and not _sequence(
            dispatch.get("orphan_repair_logical_call_ids")
        )
        and reservation.get("policy") == RESERVATION_POLICY
        and reservation.get("approved_cost_limit_cny") == "1.00"
        and reservation.get("metadata_valid") is True
        and reservation.get("budget_exhausted") is False
        and reservation.get("request_deadline_exhausted") is False
        and reservation.get("denied_reservation") is None
        and accepted_requests == actual_physical
        and request_size is not None
        and request_size > 0
        and reserved_input == request_size
        and reserved_output is not None
        and reserved_output > 0
        and _decimal(reservation.get("cumulative_reserved_cost_cny"))
        <= APPROVED_COST_LIMIT_CNY
        and usage.get("contract") == USAGE_OBSERVATION_CONTRACT
        and usage.get("complete") is True
        and expected_usage == actual_physical
        and observed_usage == actual_physical
        and not _sequence(usage.get("invalid_sequences"))
        and covered_usage == actual_physical
        and usage.get("reservation_coverage_complete") is True
        and not _sequence(
            usage.get("reservation_uncovered_sequences")
        )
        and dict(_mapping(checks.get("artifact_counts")))
        == EXPECTED_ARTIFACT_COUNTS
        and checks.get("task_id") == database_audit.get("task_id")
        and checks.get("course_id") == database_audit.get("course_id")
        and dict(_mapping(database_audit.get("artifact_counts")))
        == EXPECTED_ARTIFACT_COUNTS
        and assessment.get("log_count") == 1
        and assessment.get("log_status") == "success"
        and assessment.get("receipt_present") is True
        and assessment.get("expected_contract_version")
        == ASSESSMENT_CONTRACT_VERSION
        and assessment.get("effective_pass") is True
        and decision_contract.get("log_count") == 1
        and decision_contract.get("log_status") == "success"
        and decision_contract.get("receipt_present") is True
        and decision_contract.get("expected_contract_version")
        == DECISION_VALIDATION_CONTRACT_VERSION
        and decision_contract.get("effective_pass") is True
        and decision_evidence.get("evidence_complete") is True
        and quality.get("contract_version") == QUALITY_GATE_VERSION
        and quality.get("status") == "approved"
        and quality.get("can_start") is True
        and not _sequence(quality.get("error_codes"))
        and not _sequence(quality.get("warning_codes"))
        and quality.get("course_status") == "published"
        and sidecar.get("status") == "available"
        and sidecar.get("artifact_binding_count") == 22
        and _exact_int(sidecar.get("receipt_count")) is not None
        and int(sidecar.get("receipt_count")) >= 22
        and sidecar.get("authority_replay_pass") is True
        and courseware.get("status") == "ready"
        and courseware.get("contract_version") == "phase5.courseware.v1"
        and courseware.get("slide_count") == 14
        and courseware.get("slide_numbers_exact") is True
        and courseware.get("generation_source") == "derived_from_course"
        and courseware.get("upstream_resource_source") == "real_llm"
        and courseware.get("fallback_used") is False
        and _exact_int(courseware.get("citation_count")) is not None
        and int(courseware.get("citation_count")) >= 1
        and courseware.get("all_citations_verified") is True
        and _cost_pair_within_limit(
            actual=cost.get("actual_cny"),
            reserved=cost.get("reserved_cny"),
        )
        and cost.get("limit_cny") == "1.00"
        and database_audit.get("status") == "PASS"
        and execution.get("error_code") is None
        and execution.get("session_id") == session_id
    ):
        raise Phase3FormalAcceptanceError("phase3_go_checks_invalid")


def _validate_archived_gate_contract(
    *,
    decision: Mapping[str, Any],
    execution: Mapping[str, Any],
    session_id: str,
) -> dict[str, str]:
    decision_value = decision.get("decision")
    execution_result = execution.get("result")
    issues = _sequence(decision.get("issues"))
    expected_gate = (
        _go_gate_state() if decision_value == "GO" else _blocked_gate_state()
    )
    if (
        decision.get("contract_version") != DECISION_CONTRACT_VERSION
        or decision.get("session_id") != session_id
        or decision_value not in {"GO", "FAIL"}
        or not isinstance(decision.get("issues"), Sequence)
        or isinstance(decision.get("issues"), (str, bytes, bytearray))
        or any(
            not isinstance(issue, str)
            or SAFE_CODE_RE.fullmatch(issue) is None
            for issue in issues
        )
        or (decision_value == "GO" and bool(issues))
        or (decision_value == "FAIL" and not issues)
        or dict(_mapping(decision.get("formal_gate_state")))
        != expected_gate
        or not isinstance(decision.get("checks"), Mapping)
        or decision.get("archive_validity_rule") != ARCHIVE_VALIDITY_RULE
    ):
        raise Phase3FormalAcceptanceError("phase3_decision_invalid")
    if (
        execution.get("contract_version") != EXECUTION_CONTRACT_VERSION
        or execution.get("session_id") != session_id
        or execution_result not in {"PASS", "FAIL"}
        or execution_result
        != ("PASS" if decision_value == "GO" else "FAIL")
        or not isinstance(execution.get("runner"), Mapping)
        or not isinstance(execution.get("process"), Mapping)
        or not isinstance(execution.get("database_audit"), Mapping)
        or not isinstance(execution.get("preflight"), Mapping)
    ):
        raise Phase3FormalAcceptanceError(
            "phase3_execution_decision_mismatch"
        )
    if decision_value == "GO":
        process = _mapping(execution.get("process"))
        archived_runner = _mapping(execution.get("runner"))
        if (
            process.get("invocation_count") != 1
            or process.get("exit_code") != 0
            or process.get("timed_out") is not False
            or archived_runner.get("result") != "PASS"
            or archived_runner.get("report_version")
            != "phase4-6.full-formal-live-acceptance.v2"
            or execution.get("error_code") is not None
        ):
            raise Phase3FormalAcceptanceError(
                "phase3_execution_decision_mismatch"
            )
        _validate_go_decision_checks(
            checks=_mapping(decision.get("checks")),
            execution=execution,
            session_id=session_id,
        )
    return expected_gate


def _seal_evidence(
    *,
    session_id: str,
    temporary: Path,
    archive: Path,
    audit_root: Path,
    execution: Mapping[str, Any],
    decision: Mapping[str, Any],
    secret_values: Sequence[str],
) -> dict[str, Any]:
    _validate_archived_gate_contract(
        decision=decision,
        execution=execution,
        session_id=session_id,
    )
    evidence = temporary / "evidence"
    _atomic_write_new(evidence / EXECUTION_FILE, execution)
    _atomic_write_new(evidence / DECISION_FILE, decision)
    temporary_files, archive_files = _relative_file_facts(temporary)
    database_sidecars = (
        set(temporary_files) & set(DATABASE_SIDECAR_RELATIVE_PATHS)
    )
    if decision.get("decision") == "GO" and database_sidecars:
        raise Phase3FormalAcceptanceError(
            "phase3_go_database_snapshot_incomplete"
        )
    safe_paths = [temporary / relative for relative in archive_files]
    _privacy_scan_json_files(safe_paths, secret_values=secret_values)
    manifest = _manifest_payload(
        session_id=session_id,
        temporary_files=temporary_files,
        archive_files=archive_files,
    )
    _validate_manifest_contract(manifest, session_id=session_id)
    _atomic_write_new(temporary / MANIFEST_FILE, manifest)
    _privacy_scan_json_files(
        [*safe_paths, temporary / MANIFEST_FILE],
        secret_values=secret_values,
    )
    staging = audit_root / f".{session_id}.stage"
    if archive.exists() or staging.exists():
        raise Phase3FormalAcceptanceError("phase3_archive_already_exists")
    try:
        staging.mkdir()
        for relative in archive_files:
            source = temporary / relative
            target = staging / relative
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(source, target)
        shutil.copyfile(temporary / MANIFEST_FILE, staging / MANIFEST_FILE)
        _verify_declared_files(
            root=staging,
            declared=archive_files,
            extra_allowed=frozenset({MANIFEST_FILE}),
        )
        if (staging / MANIFEST_FILE).read_bytes() != (
            temporary / MANIFEST_FILE
        ).read_bytes():
            raise Phase3FormalAcceptanceError("phase3_manifest_mirror_mismatch")
        os.rename(staging, archive)
    except Phase3FormalAcceptanceError:
        raise
    except OSError as exc:
        raise Phase3FormalAcceptanceError("phase3_archive_publish_failed") from exc
    return {
        "temporary_path": str(temporary),
        "archive_path": str(archive),
        "manifest_sha256": sha256_file(archive / MANIFEST_FILE),
        "bundle_sha256": manifest["bundle_sha256"],
        "archive_file_count": len(archive_files) + 1,
        "temporary_file_count": len(temporary_files) + 1,
    }


def _database_quick_check(database: Path) -> None:
    try:
        connection = sqlite3.connect(
            f"file:{database.as_posix()}?mode=ro",
            uri=True,
        )
        connection.execute("PRAGMA query_only = ON")
        result = connection.execute("PRAGMA quick_check").fetchone()
    except sqlite3.Error as exc:
        raise Phase3FormalAcceptanceError(
            "phase3_database_integrity_failed"
        ) from exc
    finally:
        if "connection" in locals():
            connection.close()
    if not result or result[0] != "ok":
        raise Phase3FormalAcceptanceError("phase3_database_integrity_failed")


def verify_archive(
    *,
    expected_manifest_sha256: str,
    session_id: str = DEFAULT_SESSION_ID,
    tmp_root: Path = DEFAULT_TMP_ROOT,
    audit_root: Path = DEFAULT_AUDIT_ROOT,
    provider_env: Path = EXPECTED_PROVIDER_ENV,
) -> dict[str, Any]:
    """Read-only verification of the sealed Session and safe mirror."""

    _resolved_tmp, _resolved_audit, temporary, archive = _session_paths(
        session_id=session_id,
        tmp_root=tmp_root,
        audit_root=audit_root,
    )
    temporary = _resolve_directory(
        temporary,
        code="phase3_temporary_session_missing",
    )
    archive = _resolve_directory(
        archive,
        code="phase3_archive_missing",
    )
    expected_manifest_hash = _validate_hash(
        expected_manifest_sha256,
        code="phase3_expected_manifest_sha_invalid",
    )
    if (
        sha256_file(temporary / MANIFEST_FILE)
        != expected_manifest_hash
        or sha256_file(archive / MANIFEST_FILE)
        != expected_manifest_hash
    ):
        raise Phase3FormalAcceptanceError(
            "phase3_expected_manifest_sha_mismatch"
        )
    temporary_manifest = _json_file(
        temporary / MANIFEST_FILE,
        code="phase3_manifest_invalid",
    )
    archive_manifest = _json_file(
        archive / MANIFEST_FILE,
        code="phase3_manifest_invalid",
    )
    if (
        temporary_manifest != archive_manifest
    ):
        raise Phase3FormalAcceptanceError("phase3_manifest_mirror_mismatch")
    temporary_files, archive_files = _validate_manifest_contract(
        temporary_manifest,
        session_id=session_id,
    )
    _verify_declared_files(
        root=temporary,
        declared=temporary_files,
        extra_allowed=frozenset({MANIFEST_FILE}),
    )
    _verify_declared_files(
        root=archive,
        declared=archive_files,
        extra_allowed=frozenset({MANIFEST_FILE}),
    )
    for relative in archive_files:
        if (temporary / relative).read_bytes() != (
            archive / relative
        ).read_bytes():
            raise Phase3FormalAcceptanceError("phase3_archive_mirror_mismatch")
    decision = _json_file(
        archive / "evidence" / DECISION_FILE,
        code="phase3_decision_invalid",
    )
    execution = _json_file(
        archive / "evidence" / EXECUTION_FILE,
        code="phase3_execution_invalid",
    )
    formal_gate_state = _validate_archived_gate_contract(
        decision=decision,
        execution=execution,
        session_id=session_id,
    )
    if decision.get("decision") == "GO":
        identity = _mapping(
            _mapping(decision.get("checks")).get("runner_identity")
        )
        fixture = _mapping(identity.get("fixture"))
        fixture_relative = f"audit/{fixture.get('name')}"
        fixture_fact = _mapping(archive_files.get(fixture_relative))
        if (
            fixture_fact.get("bytes") != fixture.get("size_bytes")
            or fixture_fact.get("sha256") != fixture.get("sha256")
        ):
            raise Phase3FormalAcceptanceError(
                "phase3_runner_fixture_archive_mismatch"
            )
    database = temporary / DATABASE_RELATIVE_PATH
    database_manifest = _mapping(temporary_manifest.get("database"))
    database_snapshot_state = str(
        database_manifest.get("snapshot_state") or ""
    )
    if database_snapshot_state == "complete":
        _database_quick_check(database)
        database_quick_check = "PASS"
    elif (
        database_snapshot_state == "incomplete_sidecars_retained"
        and decision.get("decision") == "FAIL"
    ):
        database_quick_check = "NOT_VERIFIED_INCOMPLETE_SNAPSHOT"
    else:
        raise Phase3FormalAcceptanceError(
            "phase3_database_snapshot_state_invalid"
        )
    _validate_provider_shape(provider_env)
    provider_values = full_runner.planning_helpers.parse_provider_env(
        provider_env.resolve(strict=True)
    )
    _privacy_scan_json_files(
        [archive / relative for relative in archive_files]
        + [archive / MANIFEST_FILE],
        secret_values=(
            str(provider_values.get("OPENAI_COMPATIBLE_API_KEY") or ""),
        ),
    )
    return {
        "contract_version": MANIFEST_CONTRACT_VERSION,
        "result": "PASS",
        "status": "VERIFIED",
        "mode": "verify-archive",
        "session": {
            "id": session_id,
            "temporary_path": str(temporary),
            "archive_path": str(archive),
        },
        "decision": decision.get("decision"),
        "formal_gate_state": formal_gate_state,
        "manifest_sha256": sha256_file(archive / MANIFEST_FILE),
        "bundle_sha256": temporary_manifest.get("bundle_sha256"),
        "temporary_file_count": len(temporary_files) + 1,
        "archive_file_count": len(archive_files) + 1,
        "database_quick_check": database_quick_check,
        "database_snapshot_state": database_snapshot_state,
        "privacy_scan": "PASS",
        "provider_runner_started": False,
        "provider_called": False,
        "http_dispatches": 0,
    }


def execute_acceptance(
    *,
    worktree: Path = WORKTREE_ROOT,
    expected_head: str,
    expected_runner_sha256: str,
    expected_wrapper_sha256: str,
    expected_rag_package_adapter_sha256: str,
    provider_env: Path = EXPECTED_PROVIDER_ENV,
    session_id: str = DEFAULT_SESSION_ID,
    tmp_root: Path = DEFAULT_TMP_ROOT,
    audit_root: Path = DEFAULT_AUDIT_ROOT,
    authorization_scope: str = "",
    allow_live_provider: bool = False,
) -> dict[str, Any]:
    preflight = build_preflight_summary(
        worktree=worktree,
        expected_head=expected_head,
        expected_runner_sha256=expected_runner_sha256,
        expected_wrapper_sha256=expected_wrapper_sha256,
        expected_rag_package_adapter_sha256=(
            expected_rag_package_adapter_sha256
        ),
        provider_env=provider_env,
        session_id=session_id,
        tmp_root=tmp_root,
        audit_root=audit_root,
    )
    if (
        not allow_live_provider
        or authorization_scope != AUTHORIZED_SCOPE
    ):
        raise Phase3FormalAcceptanceError(
            "phase3_execute_authorization_missing"
        )
    provider_values = full_runner.planning_helpers.parse_provider_env(
        provider_env.resolve(strict=True)
    )
    resolved_tmp, resolved_audit, temporary, archive = _session_paths(
        session_id=session_id,
        tmp_root=tmp_root,
        audit_root=audit_root,
    )
    database, audit_directory, _evidence = _publish_session(
        temporary=temporary,
        tmp_root=resolved_tmp,
    )
    runner_summary: dict[str, Any] = {
        "result": "FAIL",
        "status": "FAILED",
        "error_code": "full_live_not_started",
    }
    process: dict[str, Any] = {
        "invocation_count": 0,
        "timed_out": False,
    }
    database_audit: dict[str, Any] = {
        "status": "INVALID",
        "issues": ["phase3_database_audit_not_reached"],
    }
    decision: dict[str, Any]
    execution_error: object | None = None
    try:
        runner_summary, process = _run_live_runner_once(
            worktree=worktree.resolve(strict=True),
            expected_head=expected_head,
            expected_runner_sha256=expected_runner_sha256,
            provider_env=provider_env.resolve(strict=True),
            database=database,
            audit_directory=audit_directory,
            session_id=session_id,
        )
        database_audit = _database_audit(database)
        decision = build_gate_decision(
            session_id=session_id,
            expected_head=expected_head,
            expected_runner_sha256=expected_runner_sha256,
            expected_worktree=worktree,
            expected_audit_directory=audit_directory,
            runner_summary=runner_summary,
            process=process,
            database_audit=database_audit,
            task7_prerequisite=_mapping(
                preflight.get("task7_prerequisite")
            ),
        )
    except BaseException as exc:
        execution_error = exc
        try:
            database_audit = _database_audit(database)
        except BaseException:
            pass
        decision = _safe_failure_decision(
            session_id=session_id,
            code=exc,
        )
    execution = {
        "contract_version": EXECUTION_CONTRACT_VERSION,
        "session_id": session_id,
        "result": (
            "PASS" if decision.get("decision") == "GO" else "FAIL"
        ),
        "runner": {
            "report_version": str(
                runner_summary.get("report_version") or ""
            ),
            "result": str(runner_summary.get("result") or ""),
            "status": str(runner_summary.get("status") or ""),
            "error_code": (
                _safe_code(runner_summary.get("error_code"))
                if runner_summary.get("error_code")
                else None
            ),
            "issues": [
                _safe_code(item)
                for item in _sequence(runner_summary.get("issues"))
                if SAFE_CODE_RE.fullmatch(str(item))
            ][:32],
            "summary_sha256": canonical_sha256(runner_summary),
            "summary_bytes": len(canonical_json_bytes(runner_summary)),
        },
        "process": process,
        "database_audit": database_audit,
        "preflight": {
            "candidate": preflight["candidate"],
            "stage2": preflight["stage2"],
            "task7_prerequisite": preflight["task7_prerequisite"],
            "budget": preflight["budget"],
        },
        "error_code": (
            _safe_code(execution_error)
            if execution_error is not None
            else None
        ),
        "generated_at_utc": _utc_now(),
    }
    observed_dispatches = _observed_http_dispatches(runner_summary)
    provider_runner_started = int(process.get("invocation_count") or 0) == 1
    provider_called = (
        None if observed_dispatches is None else observed_dispatches > 0
    )
    try:
        evidence = _seal_evidence(
            session_id=session_id,
            temporary=temporary,
            archive=archive,
            audit_root=resolved_audit,
            execution=execution,
            decision=decision,
            secret_values=(
                str(provider_values.get("OPENAI_COMPATIBLE_API_KEY") or ""),
            ),
        )
    except BaseException as exc:
        return {
            "contract_version": MANIFEST_CONTRACT_VERSION,
            "result": "FAIL",
            "status": "FAILED",
            "mode": "execute",
            "error_code": _safe_code(
                exc,
                "phase3_audit_sealing_failed",
            ),
            "provider_runner_started": provider_runner_started,
            "provider_called": provider_called,
            "http_dispatches": observed_dispatches,
            "archive_verification": "NOT_REACHED",
            "session": {
                "id": session_id,
                "consumed": True,
                "temporary_path": str(temporary),
                "database_retained": database.is_file(),
            },
            "formal_gate_state": _blocked_gate_state(),
        }
    try:
        verification = verify_archive(
            expected_manifest_sha256=evidence["manifest_sha256"],
            session_id=session_id,
            tmp_root=resolved_tmp,
            audit_root=resolved_audit,
            provider_env=provider_env,
        )
    except BaseException as exc:
        return {
            "contract_version": MANIFEST_CONTRACT_VERSION,
            "result": "FAIL",
            "status": "FAILED",
            "mode": "execute",
            "error_code": _safe_code(
                exc,
                "phase3_archive_verification_failed",
            ),
            "provider_runner_started": provider_runner_started,
            "provider_called": provider_called,
            "http_dispatches": observed_dispatches,
            "runner_result": str(runner_summary.get("result") or ""),
            "decision": str(decision.get("decision") or "FAIL"),
            "decision_issues": list(_sequence(decision.get("issues"))),
            "archive_verification": "FAIL",
            "session": {
                "id": session_id,
                "consumed": True,
                **evidence,
            },
            "formal_gate_state": _blocked_gate_state(),
        }
    effective_go = (
        decision.get("decision") == "GO"
        and verification.get("result") == "PASS"
    )
    return {
        "contract_version": MANIFEST_CONTRACT_VERSION,
        "result": "PASS" if effective_go else "FAIL",
        "status": "COMPLETED" if effective_go else "FAILED",
        "mode": "execute",
        "provider_runner_started": provider_runner_started,
        "provider_called": provider_called,
        "http_dispatches": observed_dispatches,
        "archive_verification": "PASS",
        "runner_result": str(runner_summary.get("result") or ""),
        "decision": str(decision.get("decision") or "FAIL"),
        "decision_issues": list(_sequence(decision.get("issues"))),
        "session": {
            "id": session_id,
            "consumed": True,
            **evidence,
        },
        "formal_gate_state": (
            dict(_mapping(decision.get("formal_gate_state")))
            if effective_go
            else _blocked_gate_state()
        ),
    }


def _safe_failure(*, mode: str, code: object) -> dict[str, Any]:
    return {
        "contract_version": MANIFEST_CONTRACT_VERSION,
        "result": "FAIL",
        "status": "BLOCKED" if mode == "preflight" else "FAILED",
        "mode": mode,
        "error_code": _safe_code(code),
        "provider_runner_started": False,
        "provider_called": False,
        "http_dispatches": 0,
        "formal_gate_state": _blocked_gate_state(),
    }


def _add_common_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--worktree", type=Path, default=WORKTREE_ROOT)
    parser.add_argument(
        "--provider-env",
        type=Path,
        default=EXPECTED_PROVIDER_ENV,
    )
    parser.add_argument("--session-id", default=DEFAULT_SESSION_ID)
    parser.add_argument("--expected-head", required=True)
    parser.add_argument("--expected-runner-sha256", required=True)
    parser.add_argument("--expected-wrapper-sha256", required=True)
    parser.add_argument(
        "--expected-rag-package-adapter-sha256",
        required=True,
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Phase 3 one-shot formal Provider acceptance"
    )
    commands = parser.add_subparsers(dest="command", required=True)
    for name in ("preflight", "execute"):
        _add_common_arguments(commands.add_parser(name))
    execute = commands.choices["execute"]
    execute.add_argument("--allow-live-provider", action="store_true")
    execute.add_argument("--authorization-scope", default="")
    verify = commands.add_parser("verify-archive")
    verify.add_argument("--expected-manifest-sha256", required=True)
    verify.add_argument(
        "--provider-env",
        type=Path,
        default=EXPECTED_PROVIDER_ENV,
    )
    verify.add_argument("--session-id", default=DEFAULT_SESSION_ID)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "verify-archive":
            result = verify_archive(
                expected_manifest_sha256=str(
                    args.expected_manifest_sha256
                ).lower(),
                session_id=str(args.session_id),
                provider_env=args.provider_env,
            )
        elif args.command == "preflight":
            result = build_preflight_summary(
                worktree=args.worktree,
                expected_head=str(args.expected_head),
                expected_runner_sha256=str(
                    args.expected_runner_sha256
                ).lower(),
                expected_wrapper_sha256=str(
                    args.expected_wrapper_sha256
                ).lower(),
                expected_rag_package_adapter_sha256=str(
                    args.expected_rag_package_adapter_sha256
                ).lower(),
                provider_env=args.provider_env,
                session_id=str(args.session_id),
            )
        else:
            result = execute_acceptance(
                worktree=args.worktree,
                expected_head=str(args.expected_head),
                expected_runner_sha256=str(
                    args.expected_runner_sha256
                ).lower(),
                expected_wrapper_sha256=str(
                    args.expected_wrapper_sha256
                ).lower(),
                expected_rag_package_adapter_sha256=str(
                    args.expected_rag_package_adapter_sha256
                ).lower(),
                provider_env=args.provider_env,
                session_id=str(args.session_id),
                allow_live_provider=bool(args.allow_live_provider),
                authorization_scope=str(args.authorization_scope),
            )
    except BaseException as exc:
        result = _safe_failure(mode=str(args.command), code=exc)
    print(canonical_json_bytes(result).decode("utf-8"))
    if result.get("result") == "PASS":
        return 0
    return 2 if args.command == "preflight" else 5


if __name__ == "__main__":
    raise SystemExit(main())
