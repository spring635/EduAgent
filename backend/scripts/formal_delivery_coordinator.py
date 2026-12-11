"""Zero-dispatch coordinator for the Stage 9-14 formal delivery candidate.

It is deliberately separate from historical formal runners.  ``preflight``
only validates a frozen candidate and never constructs a Provider client,
reads a holdout, or writes formal evidence.
"""

from __future__ import annotations

import argparse
from collections.abc import Callable
import hashlib
import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Mapping, Sequence
from uuid import uuid4


FORMAL_DELIVERY_CONTRACT_VERSION = "eduagent.formal-delivery.v3"
EXPECTED_BRANCH = "codex/formal-delivery-preprod"
REQUIRED_GATE_KINDS = (
    "knowledge_release",
    "provider_acceptance",
    "v2_holdout",
    "tts_acceptance",
    "deployment_acceptance",
)
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_GIT_SHA_RE = re.compile(r"^[0-9a-f]{40}$")
_SESSION_RE = re.compile(r"^formal-(?:diag|accept)-[0-9a-f]{8}-[0-9]{3}$")
_SAFE_IDENTIFIER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,127}$")
_REQUIRED_BUDGETS = {
    "diagnostic_budget_cny_micros": 20_000_000,
    "diagnostic_max_physical_dispatches": 20,
    "acceptance_budget_cny_micros": 80_000_000,
    "acceptance_max_physical_dispatches": 160,
    "v2_budget_cny_micros": 100_000_000,
    "v2_max_physical_dispatches": 200,
}


class FormalDeliveryPreflightError(ValueError):
    """The current candidate is not safe to enter a formal session."""


def _formal_provider_runner() -> Any:
    """Late-load the pure runner config contract without constructing a client."""

    try:
        from scripts import formal_provider_acceptance_runner
    except Exception as exc:  # pragma: no cover - deployment import boundary
        raise FormalDeliveryPreflightError("formal_provider_runner_unavailable") from exc
    return formal_provider_acceptance_runner


def _formal_execution_config_sha256(value: Mapping[str, Any]) -> str:
    """Validate and hash only the secret-free execution-config contract."""

    runner = _formal_provider_runner()
    try:
        result = runner.formal_execution_config_sha256(value)
    except Exception as exc:
        raise FormalDeliveryPreflightError("formal_execution_config_invalid") from exc
    return _require_sha(result, field="formal_execution_config_sha256", length=64)


def _assert_formal_live_execution_config(value: Mapping[str, Any]) -> str:
    """Require the narrow, real-Provider configuration that formal accepts.

    The input never contains a raw endpoint or a credential; the shared runner
    contract admits only a SHA-256 of the endpoint.  This check deliberately
    does not construct any Provider transport.
    """

    config_hash = _formal_execution_config_sha256(value)
    runner = _formal_provider_runner()
    raw = dict(value)
    try:
        from app.core.config import REAL_LLM_PROVIDERS
    except Exception as exc:  # pragma: no cover - constants import boundary
        raise FormalDeliveryPreflightError("formal_execution_config_invalid") from exc

    app_env = str(raw.get("app_env") or "").strip().lower()
    provider = str(raw.get("llm_provider") or "").strip().lower()
    embedding_provider = str(raw.get("embedding_provider") or "").strip().lower()
    retrieval_mode = str(raw.get("knowledge_retrieval_mode") or "").strip().lower()
    model = str(raw.get("llm_model") or "").strip()
    empty_endpoint_hash = hashlib.sha256(b"").hexdigest()
    if app_env != "formal":
        raise FormalDeliveryPreflightError("formal_execution_config_app_env_invalid")
    if raw.get("llm_enabled") is not True or provider not in REAL_LLM_PROVIDERS:
        raise FormalDeliveryPreflightError("formal_execution_config_real_provider_required")
    if not model or str(raw.get("llm_base_url_sha256") or "").lower() == empty_endpoint_hash:
        raise FormalDeliveryPreflightError("formal_execution_config_provider_endpoint_required")
    if raw.get("llm_max_attempts") != 1:
        raise FormalDeliveryPreflightError("formal_execution_config_retry_forbidden")
    if raw.get("llm_task_max_provider_requests") != runner.MAX_TASK_PHYSICAL_DISPATCHES:
        raise FormalDeliveryPreflightError("formal_execution_config_task_dispatch_limit_invalid")
    if raw.get("llm_task_max_model_repairs") != 0:
        raise FormalDeliveryPreflightError("formal_execution_config_repair_forbidden")
    if embedding_provider != "none" or retrieval_mode != "keyword":
        raise FormalDeliveryPreflightError("formal_execution_config_retrieval_invalid")
    return config_hash


def load_formal_execution_config(path: Path) -> dict[str, Any]:
    """Load a private-but-secret-free formal execution-config manifest.

    The file is intentionally separate from the zero-dispatch environment: it
    pins the eventual real execution shape without exposing its endpoint,
    Provider key, or any other credential in the preflight summary.
    """

    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise FormalDeliveryPreflightError("formal_execution_config_unavailable") from exc
    if not isinstance(raw, Mapping):
        raise FormalDeliveryPreflightError("formal_execution_config_invalid")
    _assert_formal_live_execution_config(raw)
    return dict(raw)


def canonical_json_bytes(value: Mapping[str, Any]) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def canonical_sha256(value: Mapping[str, Any]) -> str:
    return hashlib.sha256(canonical_json_bytes(value)).hexdigest()


def _require_sha(value: object, *, field: str, length: int) -> str:
    normalized = str(value or "").lower()
    pattern = _GIT_SHA_RE if length == 40 else _SHA256_RE
    if not pattern.fullmatch(normalized):
        raise FormalDeliveryPreflightError(f"{field} is invalid")
    return normalized


def load_manifest(path: Path) -> dict[str, Any]:
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise FormalDeliveryPreflightError("manifest_unavailable") from exc
    if not isinstance(raw, dict):
        raise FormalDeliveryPreflightError("manifest_invalid")
    expected_fields = {
        "contract_version",
        "candidate_sha",
        "candidate_branch",
        "formal_base_release_hash",
        "formal_base_authority_hash",
        "formal_authority",
        "budgets",
        "required_gate_kinds",
    }
    if set(raw) != expected_fields or raw.get("contract_version") != FORMAL_DELIVERY_CONTRACT_VERSION:
        raise FormalDeliveryPreflightError("manifest_contract_invalid")
    raw["candidate_sha"] = _require_sha(raw.get("candidate_sha"), field="candidate_sha", length=40)
    candidate_branch = str(raw.get("candidate_branch") or "").strip()
    if candidate_branch != EXPECTED_BRANCH:
        raise FormalDeliveryPreflightError("candidate_branch_invalid")
    raw["candidate_branch"] = candidate_branch
    raw["formal_base_release_hash"] = _require_sha(
        raw.get("formal_base_release_hash"),
        field="formal_base_release_hash",
        length=64,
    )
    raw["formal_base_authority_hash"] = _require_sha(
        raw.get("formal_base_authority_hash"),
        field="formal_base_authority_hash",
        length=64,
    )
    raw["formal_authority"] = _validate_formal_authority(raw.get("formal_authority"))
    raw["budgets"] = _validate_budgets(raw.get("budgets"))
    if tuple(raw.get("required_gate_kinds") or ()) != REQUIRED_GATE_KINDS:
        raise FormalDeliveryPreflightError("required_gate_kinds_invalid")
    return raw


def _validate_formal_authority(value: object) -> dict[str, object]:
    if not isinstance(value, Mapping):
        raise FormalDeliveryPreflightError("formal_authority_invalid")
    expected_fields = {
        "knowledge_base_id",
        "knowledge_base_version",
        "index_version_id",
    }
    if set(value) != expected_fields:
        raise FormalDeliveryPreflightError("formal_authority_contract_invalid")
    knowledge_base_id = str(value.get("knowledge_base_id") or "").strip()
    knowledge_base_version = str(value.get("knowledge_base_version") or "").strip()
    index_version_id = value.get("index_version_id")
    if (
        not knowledge_base_id
        or not knowledge_base_version
        or isinstance(index_version_id, bool)
        or not isinstance(index_version_id, int)
        or index_version_id < 1
    ):
        raise FormalDeliveryPreflightError("formal_authority_invalid")
    return {
        "knowledge_base_id": knowledge_base_id,
        "knowledge_base_version": knowledge_base_version,
        "index_version_id": index_version_id,
    }


def _validate_budgets(value: object) -> dict[str, int]:
    if not isinstance(value, Mapping) or set(value) != set(_REQUIRED_BUDGETS):
        raise FormalDeliveryPreflightError("formal_budget_contract_invalid")
    normalized: dict[str, int] = {}
    for field, expected in _REQUIRED_BUDGETS.items():
        item = value.get(field)
        if isinstance(item, bool) or not isinstance(item, int) or item != expected:
            raise FormalDeliveryPreflightError("formal_budget_contract_invalid")
        normalized[field] = item
    return normalized


def assert_session_unused(session_id: str, *, consumed_sessions: set[str]) -> None:
    if not _SESSION_RE.fullmatch(session_id):
        raise FormalDeliveryPreflightError("session_id_invalid")
    if session_id in consumed_sessions:
        raise FormalDeliveryPreflightError("session_consumed")


def build_preflight_summary(
    *,
    manifest_path: Path,
    candidate_sha: str,
    session_id: str,
    environment: Mapping[str, str],
    git_facts: Mapping[str, Any],
    migration_heads: Sequence[str],
    consumed_sessions: set[str] | None = None,
    authority_facts: Mapping[str, object] | None = None,
    receipt_signing_key_ready: bool | None = None,
    v2_execution_ticket_secret_ready: bool | None = None,
    provider_session_ticket_secret_ready: bool | None = None,
    formal_execution_config: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    manifest = load_manifest(manifest_path)
    checked_candidate = _require_sha(candidate_sha, field="candidate_sha", length=40)
    if manifest["candidate_sha"] != checked_candidate:
        raise FormalDeliveryPreflightError("candidate_sha_mismatch")
    if str(environment.get("EDUAGENT_BUILD_SHA") or "").lower() != checked_candidate:
        raise FormalDeliveryPreflightError("build_sha_mismatch")
    assert_session_unused(session_id, consumed_sessions=consumed_sessions or set())
    if git_facts.get("branch") != manifest["candidate_branch"]:
        raise FormalDeliveryPreflightError("branch_mismatch")
    if str(git_facts.get("head_sha") or "").lower() != checked_candidate:
        raise FormalDeliveryPreflightError("worktree_head_mismatch")
    if git_facts.get("clean") is not True:
        raise FormalDeliveryPreflightError("worktree_not_clean")
    normalized_heads = [str(head).strip() for head in migration_heads if str(head).strip()]
    if len(normalized_heads) != 1:
        raise FormalDeliveryPreflightError("migration_head_not_single")
    if str(environment.get("LLM_PROVIDER") or "").lower() != "none":
        raise FormalDeliveryPreflightError("provider_disabled_required")
    if str(environment.get("EMBEDDING_PROVIDER") or "none").lower() != "none":
        raise FormalDeliveryPreflightError("embedding_disabled_required")
    # Reranking is currently intentionally deferred, but reject an attempted
    # future opt-in here as well so a zero-call formal preflight cannot become
    # a stealth model invocation when that provider is later implemented.
    if str(environment.get("RERANKER_PROVIDER") or "none").lower() != "none":
        raise FormalDeliveryPreflightError("reranker_disabled_required")
    if str(environment.get("KNOWLEDGE_RETRIEVAL_MODE") or "keyword").lower() != "keyword":
        raise FormalDeliveryPreflightError("formal_retrieval_must_be_keyword")
    if str(environment.get("TTS_ENABLED") or "false").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }:
        raise FormalDeliveryPreflightError("tts_disabled_required")
    provider_secret_keys = (
        "LLM_API_KEY",
        "OPENAI_COMPATIBLE_API_KEY",
        "OLLAMA_API_KEY",
    )
    if any(str(environment.get(key) or "").strip() for key in provider_secret_keys):
        raise FormalDeliveryPreflightError("provider_secret_present_during_preflight")
    if receipt_signing_key_ready is not True:
        raise FormalDeliveryPreflightError("formal_v2_receipt_signing_key_unavailable")
    if v2_execution_ticket_secret_ready is not True:
        raise FormalDeliveryPreflightError(
            "formal_v2_execution_ticket_secret_unavailable"
        )
    if provider_session_ticket_secret_ready is not True:
        raise FormalDeliveryPreflightError(
            "formal_provider_session_ticket_secret_unavailable"
        )
    _assert_formal_authority_facts(
        manifest=manifest,
        authority_facts=authority_facts,
    )
    summary: dict[str, Any] = {
        "contract_version": FORMAL_DELIVERY_CONTRACT_VERSION,
        "status": "ready",
        "candidate_sha": checked_candidate,
        "session_id": session_id,
        "manifest_sha256": canonical_sha256(manifest),
        # These are *base* release/index observations.  They are deliberately
        # not the target-specific authority hashes sealed after the runner has
        # created its three server-owned course shells.
        "formal_base_release_hash": manifest["formal_base_release_hash"],
        "formal_base_authority_hash": manifest["formal_base_authority_hash"],
        "formal_authority": manifest["formal_authority"],
        "budgets": manifest["budgets"],
        "migration_head": normalized_heads[0],
        "provider_enabled": False,
        "http_dispatches": 0,
    }
    if formal_execution_config is not None:
        summary["formal_execution_config_sha256"] = _assert_formal_live_execution_config(
            formal_execution_config
        )
    return summary


def _git(worktree: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", "-C", str(worktree), *args],
        check=True,
        capture_output=True,
        text=True,
    )
    return completed.stdout.strip()


def _git_facts(worktree: Path) -> dict[str, Any]:
    return {
        "branch": _git(worktree, "branch", "--show-current"),
        "head_sha": _git(worktree, "rev-parse", "HEAD"),
        "clean": not bool(_git(worktree, "status", "--porcelain")),
    }


def _assert_formal_authority_facts(
    *,
    manifest: Mapping[str, Any],
    authority_facts: Mapping[str, object] | None,
) -> None:
    """Bind a preflight to live, server-derived release/binding authority.

    ``authority_facts`` is only produced by :func:`load_database_authority_facts`
    in the CLI path (or a test fixture).  It must never be copied from an
    admin/client request: both canonical hashes are recomputed from currently
    active formal rows just before this check.
    """

    if not isinstance(authority_facts, Mapping) or authority_facts.get("authority_valid") is not True:
        raise FormalDeliveryPreflightError("formal_authority_invalid")
    # The CLI derives this from both the immutable reservation table and the
    # sealed-run ledger.  A manifest must not be enough to claim that a
    # session is unused: otherwise two launchers could pass preflight then
    # race toward the first Provider request.
    session_unused = authority_facts.get("session_unused")
    if not isinstance(session_unused, bool):
        raise FormalDeliveryPreflightError("session_authority_invalid")
    if session_unused is not True:
        raise FormalDeliveryPreflightError("session_consumed")
    if authority_facts.get("formal_base_release_hash") != manifest["formal_base_release_hash"]:
        raise FormalDeliveryPreflightError("formal_base_release_hash_mismatch")
    if authority_facts.get("formal_base_authority_hash") != manifest["formal_base_authority_hash"]:
        raise FormalDeliveryPreflightError("formal_base_authority_hash_mismatch")


def load_database_authority_facts(
    manifest: Mapping[str, Any], *, session_id: str
) -> dict[str, object]:
    """Read and hash the current formal release/binding chain without writes.

    The function imports database objects lazily so unit tests of the pure
    contract never initialize the application engine.  It performs only
    local database reads and explicit fail-closed authority verification.
    """

    try:
        from sqlalchemy import select
        from app.db.session import SessionLocal
        from app.models.content_release import ContentRelease, ContentReleasePointer
        from app.models.formal_evidence import (
            FormalAcceptanceRun,
            FormalSessionReservation,
        )
        from app.services.course_knowledge_binding_service import (
            assert_course_knowledge_authority,
        )
    except Exception as exc:  # pragma: no cover - deployment import boundary
        raise FormalDeliveryPreflightError("formal_authority_unavailable") from exc

    requested = manifest["formal_authority"]
    # Validate the opaque session syntax before opening the database.  The
    # actual unused check below includes a committed pre-dispatch reservation,
    # not merely a terminal acceptance row.
    assert_session_unused(session_id, consumed_sessions=set())
    kb = str(requested["knowledge_base_id"])
    version = str(requested["knowledge_base_version"])
    index_version_id = int(requested["index_version_id"])
    try:
        with SessionLocal() as db:
            authority = assert_course_knowledge_authority(
                db,
                knowledge_base_id=kb,
                knowledge_base_version=version,
                index_version_id=index_version_id,
                data_scope="formal",
            )
            pointer = db.query(ContentReleasePointer).filter_by(
                knowledge_base_id=kb,
                data_scope="formal",
            ).one_or_none()
            if pointer is None or pointer.active_release_id is None:
                raise FormalDeliveryPreflightError("formal_authority_invalid")
            release = db.get(ContentRelease, pointer.active_release_id)
            if release is None:
                raise FormalDeliveryPreflightError("formal_authority_invalid")
            release_identity = {
                "knowledge_base_id": release.knowledge_base_id,
                "knowledge_base_version": release.knowledge_base_version,
                "index_version_id": release.index_version_id,
                "release_id": release.id,
                "release_revision": release.release_revision,
                "pointer_revision": pointer.revision,
                "receipt_sha256": canonical_sha256(dict(release.formal_gate_refs or {})),
            }
            # Touch the result so a future refactor cannot remove the live
            # lifecycle validation above as an apparently-unused value.
            if authority.release.id != release.id or authority.index.id != index_version_id:
                raise FormalDeliveryPreflightError("formal_authority_invalid")
            session_in_use = (
                db.scalar(
                    select(FormalSessionReservation.id).where(
                        FormalSessionReservation.session_id == session_id
                    )
                )
                is not None
                or db.scalar(
                    select(FormalAcceptanceRun.id).where(
                        FormalAcceptanceRun.session_id == session_id
                    )
                )
                is not None
            )
    except FormalDeliveryPreflightError:
        raise
    except Exception as exc:
        raise FormalDeliveryPreflightError("formal_authority_invalid") from exc
    return {
        "authority_valid": True,
        "formal_base_release_hash": canonical_sha256(release_identity),
        "formal_base_authority_hash": canonical_sha256(
            {
                "contract_version": "eduagent.formal-base-authority.v1",
                "formal_base_release_hash": canonical_sha256(release_identity),
                "formal_authority": requested,
                "active_index": {
                    "id": authority.index.id,
                    "contract_version": authority.index.contract_version,
                    "index_key": authority.index.index_key,
                    "version_key": authority.index.version_key,
                    "knowledge_base_id": authority.index.knowledge_base_id,
                    "data_scope": authority.index.data_scope,
                    "status": authority.index.status,
                    "signature_complete": authority.index.signature_complete,
                    "signature_sha256": authority.index.signature_sha256,
                    "source_set_sha256": authority.index.source_set_sha256,
                    "formal_gate_refs_sha256": canonical_sha256(
                        dict(authority.index.formal_gate_refs or {})
                    ),
                },
            }
        ),
        "session_unused": not session_in_use,
    }


def _frozen_mapping(value: Mapping[str, Any], *, error: str) -> dict[str, Any]:
    """Clone JSON-safe evidence before retaining it in a server-only closure."""

    if not isinstance(value, Mapping):
        raise FormalDeliveryPreflightError(error)
    try:
        frozen = json.loads(canonical_json_bytes(dict(value)).decode("utf-8"))
    except (TypeError, ValueError) as exc:
        raise FormalDeliveryPreflightError(error) from exc
    if not isinstance(frozen, dict):  # defensive: canonical JSON above is an object
        raise FormalDeliveryPreflightError(error)
    return frozen


def _assert_prior_zero_dispatch_summary(
    summary: Mapping[str, Any],
    *,
    manifest: Mapping[str, Any],
    execution_config_sha256: str,
) -> dict[str, Any]:
    """Validate the immutable zero-call observation consumed by the authorizer.

    The summary deliberately attests only base release/index authority.  The
    post-preparation target authority has different hash semantics and is
    derived later from server-created task/course rows.
    """

    frozen = _frozen_mapping(summary, error="formal_preflight_summary_invalid")
    expected_fields = {
        "contract_version",
        "status",
        "candidate_sha",
        "session_id",
        "manifest_sha256",
        "formal_base_release_hash",
        "formal_base_authority_hash",
        "formal_authority",
        "budgets",
        "migration_head",
        "provider_enabled",
        "http_dispatches",
        "formal_execution_config_sha256",
    }
    if set(frozen) != expected_fields:
        raise FormalDeliveryPreflightError("formal_preflight_summary_contract_invalid")
    if (
        frozen.get("contract_version") != FORMAL_DELIVERY_CONTRACT_VERSION
        or frozen.get("status") != "ready"
        or frozen.get("provider_enabled") is not False
        or frozen.get("http_dispatches") != 0
    ):
        raise FormalDeliveryPreflightError("formal_preflight_summary_not_zero_dispatch")
    if _require_sha(frozen.get("candidate_sha"), field="candidate_sha", length=40) != manifest[
        "candidate_sha"
    ]:
        raise FormalDeliveryPreflightError("candidate_sha_mismatch")
    session_id = frozen.get("session_id")
    if not isinstance(session_id, str):
        raise FormalDeliveryPreflightError("session_id_invalid")
    assert_session_unused(session_id, consumed_sessions=set())
    if not session_id.startswith("formal-accept-"):
        raise FormalDeliveryPreflightError("formal_accept_session_required")
    if frozen.get("manifest_sha256") != canonical_sha256(manifest):
        raise FormalDeliveryPreflightError("manifest_sha256_mismatch")
    if frozen.get("formal_base_release_hash") != manifest["formal_base_release_hash"]:
        raise FormalDeliveryPreflightError("formal_base_release_hash_mismatch")
    if frozen.get("formal_base_authority_hash") != manifest["formal_base_authority_hash"]:
        raise FormalDeliveryPreflightError("formal_base_authority_hash_mismatch")
    if frozen.get("formal_authority") != manifest["formal_authority"]:
        raise FormalDeliveryPreflightError("formal_authority_invalid")
    if frozen.get("budgets") != manifest["budgets"]:
        raise FormalDeliveryPreflightError("formal_budget_contract_invalid")
    migration_head = frozen.get("migration_head")
    if not isinstance(migration_head, str) or not migration_head.strip():
        raise FormalDeliveryPreflightError("migration_head_not_single")
    if frozen.get("formal_execution_config_sha256") != execution_config_sha256:
        raise FormalDeliveryPreflightError("formal_execution_config_mismatch")
    return frozen


def _normalized_current_git_facts(value: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(value, Mapping):
        raise FormalDeliveryPreflightError("worktree_facts_invalid")
    branch = value.get("branch")
    if not isinstance(branch, str) or branch != EXPECTED_BRANCH:
        raise FormalDeliveryPreflightError("branch_mismatch")
    head_sha = _require_sha(value.get("head_sha"), field="worktree_head", length=40)
    if value.get("clean") is not True:
        raise FormalDeliveryPreflightError("worktree_not_clean")
    return {"branch": branch, "head_sha": head_sha, "clean": True}


def _normalize_prepared_targets(value: object, *, runner: Any) -> list[dict[str, object]]:
    if isinstance(value, (str, bytes)) or not isinstance(value, Sequence):
        raise FormalDeliveryPreflightError("formal_preflight_targets_invalid")
    expected_personas = tuple(runner.REQUIRED_PERSONAS)
    if len(value) != len(expected_personas):
        raise FormalDeliveryPreflightError("formal_preflight_targets_invalid")
    normalized: list[dict[str, object]] = []
    task_ids: set[int] = set()
    for expected_persona, raw in zip(expected_personas, value, strict=True):
        if not isinstance(raw, Mapping) or set(raw) != {"persona", "generation_task_id"}:
            raise FormalDeliveryPreflightError("formal_preflight_targets_invalid")
        persona = raw.get("persona")
        task_id = raw.get("generation_task_id")
        if (
            not isinstance(persona, str)
            or persona != expected_persona
            or isinstance(task_id, bool)
            or not isinstance(task_id, int)
            or task_id < 1
            or task_id in task_ids
        ):
            raise FormalDeliveryPreflightError("formal_preflight_targets_invalid")
        task_ids.add(task_id)
        normalized.append({"persona": persona, "generation_task_id": task_id})
    return normalized


def _safe_identifier(value: object, *, field: str) -> str:
    if not isinstance(value, str):
        raise FormalDeliveryPreflightError(f"{field}_invalid")
    normalized = value.strip()
    if not _SAFE_IDENTIFIER_RE.fullmatch(normalized):
        raise FormalDeliveryPreflightError(f"{field}_invalid")
    return normalized


def _default_runtime_execution_config() -> Mapping[str, Any]:
    try:
        from app.core.config import get_settings

        return _formal_provider_runner().formal_execution_config_payload_from_settings(
            get_settings()
        )
    except FormalDeliveryPreflightError:
        raise
    except Exception as exc:  # pragma: no cover - live settings boundary
        raise FormalDeliveryPreflightError("formal_execution_config_unavailable") from exc


def _default_authority_hash_deriver(
    db: object, *, targets: Sequence[Mapping[str, object]]
) -> Mapping[str, object]:
    try:
        from app.services.formal_evidence_service import (
            derive_formal_preflight_authority_hashes,
        )

        return derive_formal_preflight_authority_hashes(db, targets=targets)
    except Exception as exc:  # pragma: no cover - application service boundary
        raise FormalDeliveryPreflightError("formal_preflight_target_authority_unavailable") from exc


def _default_authorization_recorder(db: object, **kwargs: object) -> Mapping[str, object]:
    try:
        from app.services.formal_evidence_service import record_formal_preflight_authorization

        return record_formal_preflight_authorization(db, **kwargs)
    except Exception as exc:  # pragma: no cover - application service boundary
        raise FormalDeliveryPreflightError("formal_preflight_authorization_failed") from exc


def _validated_target_authority_hashes(value: object) -> dict[str, str]:
    if not isinstance(value, Mapping) or set(value) != {
        "prepared_targets_sha256",
        "formal_release_sha256",
        "formal_binding_sha256",
    }:
        raise FormalDeliveryPreflightError("formal_preflight_target_authority_invalid")
    return {
        field: _require_sha(value.get(field), field=field, length=64)
        for field in (
            "prepared_targets_sha256",
            "formal_release_sha256",
            "formal_binding_sha256",
        )
    }


def _validate_authorization_result(
    value: object,
    *,
    authorization_id: str,
    candidate_sha: str,
    candidate_branch: str,
    session_id: str,
    run_id: str,
    runner_sha256: str,
    config_sha256: str,
    prepared_targets_sha256: str,
) -> None:
    expected_fields = {
        "authorization_id",
        "status",
        "candidate_sha",
        "candidate_branch",
        "session_id",
        "run_id",
        "runner_sha256",
        "config_sha256",
        "prepared_targets_sha256",
        "expires_at_epoch",
    }
    if not isinstance(value, Mapping) or set(value) != expected_fields:
        raise FormalDeliveryPreflightError("formal_preflight_authorization_invalid")
    if (
        value.get("authorization_id") != authorization_id
        or value.get("status") != "AUTHORIZED"
        or value.get("candidate_sha") != candidate_sha
        or value.get("candidate_branch") != candidate_branch
        or value.get("session_id") != session_id
        or value.get("run_id") != run_id
        or value.get("runner_sha256") != runner_sha256
        or value.get("config_sha256") != config_sha256
        or value.get("prepared_targets_sha256") != prepared_targets_sha256
        or isinstance(value.get("expires_at_epoch"), bool)
        or not isinstance(value.get("expires_at_epoch"), int)
        or int(value["expires_at_epoch"]) < 1
    ):
        raise FormalDeliveryPreflightError("formal_preflight_authorization_invalid")


def make_formal_provider_preflight_authorizer(
    *,
    zero_dispatch_summary: Mapping[str, Any],
    formal_execution_config: Mapping[str, Any],
    manifest_path: Path,
    worktree: Path,
    git_facts_loader: Callable[[Path], Mapping[str, Any]] | None = None,
    migration_heads_loader: Callable[[Path], Sequence[str]] | None = None,
    authority_facts_loader: Callable[..., Mapping[str, object]] | None = None,
    runtime_execution_config_loader: Callable[[], Mapping[str, Any]] | None = None,
    authority_hash_deriver: Callable[..., Mapping[str, object]] | None = None,
    authorization_recorder: Callable[..., Mapping[str, object]] | None = None,
    authorization_id_factory: Callable[[], str] | None = None,
) -> Callable[..., dict[str, str]]:
    """Build the only server-side bridge from zero-call to formal Provider work.

    This factory is intentionally not an API route.  The live runner calls the
    returned closure only after it has prepared and committed exactly three
    server-owned targets.  The closure rechecks the frozen implementation,
    base formal release/index, live secret-free execution configuration and
    target-specific authority before recording the short-lived 1620 receipt.
    It returns only the opaque receipt identifier accepted by the reservation
    service; no plan-selected authority or Provider data crosses this boundary.
    """

    manifest_location = Path(manifest_path).resolve()
    worktree_location = Path(worktree).resolve()
    frozen_manifest = load_manifest(manifest_location)
    expected_execution_config_sha = _assert_formal_live_execution_config(
        _frozen_mapping(formal_execution_config, error="formal_execution_config_invalid")
    )
    frozen_summary = _assert_prior_zero_dispatch_summary(
        zero_dispatch_summary,
        manifest=frozen_manifest,
        execution_config_sha256=expected_execution_config_sha,
    )
    git_loader = git_facts_loader or _git_facts
    heads_loader = migration_heads_loader or _migration_heads
    facts_loader = authority_facts_loader or load_database_authority_facts
    config_loader = runtime_execution_config_loader or _default_runtime_execution_config
    target_authority_deriver = authority_hash_deriver or _default_authority_hash_deriver
    recorder = authorization_recorder or _default_authorization_recorder
    id_factory = authorization_id_factory or (lambda: "formal-preflight-" + uuid4().hex)

    def authorize(
        db: object,
        *,
        candidate_sha: str,
        candidate_branch: str,
        session_id: str,
        run_id: str,
        runner_sha256: str,
        contract_sha256: str,
        config_sha256: str,
        budget_limit_cny_micros: int,
        logical_dispatch_limit: int,
        physical_dispatch_limit: int,
        targets: Sequence[Mapping[str, object]],
    ) -> dict[str, str]:
        # Re-read the manifest so a file replacement after preflight cannot
        # silently reuse an old summary/receipt.
        current_manifest = load_manifest(manifest_location)
        if canonical_sha256(current_manifest) != canonical_sha256(frozen_manifest):
            raise FormalDeliveryPreflightError("manifest_changed_since_preflight")
        _assert_prior_zero_dispatch_summary(
            frozen_summary,
            manifest=current_manifest,
            execution_config_sha256=expected_execution_config_sha,
        )

        runner = _formal_provider_runner()
        checked_candidate = _require_sha(candidate_sha, field="candidate_sha", length=40)
        if checked_candidate != current_manifest["candidate_sha"]:
            raise FormalDeliveryPreflightError("candidate_sha_mismatch")
        if not isinstance(candidate_branch, str) or candidate_branch != EXPECTED_BRANCH:
            raise FormalDeliveryPreflightError("branch_mismatch")
        if not isinstance(session_id, str):
            raise FormalDeliveryPreflightError("session_id_invalid")
        assert_session_unused(session_id, consumed_sessions=set())
        if session_id != frozen_summary["session_id"] or not session_id.startswith("formal-accept-"):
            raise FormalDeliveryPreflightError("formal_accept_session_mismatch")
        checked_run_id = _safe_identifier(run_id, field="run_id")
        checked_runner_sha = _require_sha(runner_sha256, field="runner_sha256", length=64)
        try:
            current_runner_sha = runner._self_sha256()
        except Exception as exc:  # pragma: no cover - filesystem boundary
            raise FormalDeliveryPreflightError("formal_runner_hash_unavailable") from exc
        if checked_runner_sha != current_runner_sha:
            raise FormalDeliveryPreflightError("formal_runner_sha_mismatch")
        checked_contract_sha = _require_sha(
            contract_sha256, field="contract_sha256", length=64
        )
        if checked_contract_sha != runner.FORMAL_PROVIDER_ACCEPTANCE_CONTRACT_SHA256:
            raise FormalDeliveryPreflightError("formal_contract_sha_mismatch")
        checked_config_sha = _require_sha(config_sha256, field="config_sha256", length=64)
        if checked_config_sha != expected_execution_config_sha:
            raise FormalDeliveryPreflightError("formal_execution_config_mismatch")
        if (
            isinstance(budget_limit_cny_micros, bool)
            or not isinstance(budget_limit_cny_micros, int)
            or budget_limit_cny_micros
            != current_manifest["budgets"]["acceptance_budget_cny_micros"]
            or isinstance(logical_dispatch_limit, bool)
            or not isinstance(logical_dispatch_limit, int)
            or logical_dispatch_limit
            != current_manifest["budgets"]["acceptance_max_physical_dispatches"]
            or isinstance(physical_dispatch_limit, bool)
            or not isinstance(physical_dispatch_limit, int)
            or physical_dispatch_limit
            != current_manifest["budgets"]["acceptance_max_physical_dispatches"]
        ):
            raise FormalDeliveryPreflightError("formal_acceptance_budget_contract_invalid")
        normalized_targets = _normalize_prepared_targets(targets, runner=runner)

        # Live settings are projected through the shared pure helper.  Its
        # digest must equal the secret-free manifest frozen during zero-call
        # preflight; `LLM_PROVIDER=none` is never accepted as this hash.
        try:
            live_execution_config = config_loader()
            live_execution_config_sha = _assert_formal_live_execution_config(
                _frozen_mapping(
                    live_execution_config, error="formal_execution_config_invalid"
                )
            )
        except FormalDeliveryPreflightError:
            raise
        except Exception as exc:
            raise FormalDeliveryPreflightError("formal_execution_config_unavailable") from exc
        if live_execution_config_sha != expected_execution_config_sha:
            raise FormalDeliveryPreflightError("formal_execution_config_drift")

        current_git = _normalized_current_git_facts(git_loader(worktree_location))
        if current_git["head_sha"] != checked_candidate:
            raise FormalDeliveryPreflightError("worktree_head_mismatch")
        heads = [str(item).strip() for item in heads_loader(worktree_location / "backend") if str(item).strip()]
        if len(heads) != 1:
            raise FormalDeliveryPreflightError("migration_head_not_single")
        if heads[0] != frozen_summary["migration_head"]:
            raise FormalDeliveryPreflightError("migration_head_drift")

        # The manifest/snapshot guard observes only release/index base
        # authority.  It is deliberately run both before and after target
        # derivation because target hashes have a different, shell-specific
        # contract and must never be compared to these base hashes directly.
        base_facts = facts_loader(current_manifest, session_id=session_id)
        _assert_formal_authority_facts(manifest=current_manifest, authority_facts=base_facts)
        derived_target_facts = _validated_target_authority_hashes(
            target_authority_deriver(db, targets=normalized_targets)
        )
        post_derivation_base_facts = facts_loader(current_manifest, session_id=session_id)
        _assert_formal_authority_facts(
            manifest=current_manifest,
            authority_facts=post_derivation_base_facts,
        )

        authorization_id = _safe_identifier(id_factory(), field="authorization_id")
        result = recorder(
            db,
            authorization_id=authorization_id,
            candidate_sha=checked_candidate,
            candidate_branch=candidate_branch,
            session_id=session_id,
            run_id=checked_run_id,
            runner_sha256=checked_runner_sha,
            contract_sha256=checked_contract_sha,
            config_sha256=checked_config_sha,
            budget_limit_cny_micros=budget_limit_cny_micros,
            logical_dispatch_limit=logical_dispatch_limit,
            physical_dispatch_limit=physical_dispatch_limit,
            manifest_sha256=frozen_summary["manifest_sha256"],
            preflight_sha256=canonical_sha256(frozen_summary),
            # These are target-specific facts from the server-side derivation,
            # not the broad base hashes stored in the static manifest.
            formal_release_sha256=derived_target_facts["formal_release_sha256"],
            formal_binding_sha256=derived_target_facts["formal_binding_sha256"],
            clean_worktree_sha256=canonical_sha256(current_git),
            targets=normalized_targets,
        )
        _validate_authorization_result(
            result,
            authorization_id=authorization_id,
            candidate_sha=checked_candidate,
            candidate_branch=candidate_branch,
            session_id=session_id,
            run_id=checked_run_id,
            runner_sha256=checked_runner_sha,
            config_sha256=checked_config_sha,
            prepared_targets_sha256=derived_target_facts["prepared_targets_sha256"],
        )
        return {"preflight_authorization_id": authorization_id}

    return authorize


def _migration_heads(backend_root: Path) -> list[str]:
    completed = subprocess.run(
        [os.fspath(Path(os.sys.executable)), "-m", "alembic", "heads"],
        cwd=backend_root,
        check=True,
        capture_output=True,
        text=True,
    )
    return [line.split(" ", 1)[0] for line in completed.stdout.splitlines() if line.strip()]


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Stage 9-14 zero-dispatch formal preflight")
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument(
        "--formal-execution-config",
        type=Path,
        required=True,
        help="secret-free formal execution config with only a base-URL SHA-256",
    )
    parser.add_argument("--candidate-sha", required=True)
    parser.add_argument("--session-id", required=True)
    parser.add_argument("--worktree", type=Path, default=Path.cwd().parent)
    args = parser.parse_args(argv)
    worktree = args.worktree.resolve()
    try:
        manifest = load_manifest(args.manifest)
        formal_execution_config = load_formal_execution_config(args.formal_execution_config)
        # This loader validates both the Docker-secret private seed path and
        # its non-secret configured public-key pin.  It does not issue a
        # ticket, open a holdout, or dispatch any Provider request.
        from app.core.config import get_settings
        from app.services.formal_evidence_service import (
            load_formal_v2_execution_ticket_secret,
            load_formal_v2_receipt_signing_key,
        )

        load_formal_v2_receipt_signing_key()
        v2_execution_ticket_secret = load_formal_v2_execution_ticket_secret()
        # The session HMAC secret is deliberately distinct from the Ed25519
        # v2 receipt signing seed.  This preflight only confirms a mounted,
        # sufficiently strong secret; it never issues a ticket or dispatches.
        provider_ticket_secret = get_settings().formal_provider_session_ticket_secret
        provider_session_ticket_secret_ready = (
            len(provider_ticket_secret.encode("utf-8")) >= 32
        )
        v2_execution_ticket_secret_ready = (
            len(v2_execution_ticket_secret.encode("utf-8")) >= 32
        )
        summary = build_preflight_summary(
            manifest_path=args.manifest,
            candidate_sha=args.candidate_sha,
            session_id=args.session_id,
            environment=dict(os.environ),
            git_facts=_git_facts(worktree),
            migration_heads=_migration_heads(worktree / "backend"),
            authority_facts=load_database_authority_facts(
                manifest,
                session_id=args.session_id,
            ),
            receipt_signing_key_ready=True,
            v2_execution_ticket_secret_ready=v2_execution_ticket_secret_ready,
            provider_session_ticket_secret_ready=provider_session_ticket_secret_ready,
            formal_execution_config=formal_execution_config,
        )
    except (FormalDeliveryPreflightError, subprocess.SubprocessError, ValueError) as exc:
        print(json.dumps({"status": "blocked", "error": str(exc)}, ensure_ascii=False))
        return 2
    print(json.dumps(summary, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":  # pragma: no cover - CLI boundary
    raise SystemExit(main())
