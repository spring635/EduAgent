"""Safe, append-only persistence helpers for administrator audit records."""

from __future__ import annotations

import hashlib
import ipaddress
import re
from collections.abc import Mapping
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any

from sqlalchemy.orm import Session

from app.models.admin_audit import AdminAuditLog
from app.services.canonical_hash_service import canonical_sha256


class AdminAuditSafePayloadError(ValueError):
    """Raised when a caller tries to persist data outside the safe audit DTO."""


_SAFE_METADATA_STRING_FIELDS = frozenset(
    {
        "previous_role",
        "next_role",
        "previous_status",
        "next_status",
        "reason_code",
    }
)
_SAFE_METADATA_BOOLEAN_FIELDS = frozenset(
    {
        "changed",
        # Server-derived release-audit fact. It records only whether the
        # formal receipt was verified, never the receipt, its hashes, or its
        # underlying knowledge content.
        "formal_receipt_verified",
    }
)
_SAFE_METADATA_FIELDS = _SAFE_METADATA_STRING_FIELDS | _SAFE_METADATA_BOOLEAN_FIELDS
_SAFE_TOKEN_RE = re.compile(r"^[A-Za-z0-9_.:/-]{1,128}$")
_SAFE_UA_FAMILIES = (
    ("Edg/", "Edge"),
    ("Chrome/", "Chrome"),
    ("Firefox/", "Firefox"),
    ("Safari/", "Safari"),
    ("curl/", "curl"),
)


def mask_ip_address(value: str | None) -> str | None:
    """Return the required network-level IP mask without retaining a host IP."""

    if not value:
        return None
    try:
        address = ipaddress.ip_address(value.strip())
    except ValueError:
        return None

    prefix = 24 if address.version == 4 else 64
    network = ipaddress.ip_network(f"{address}/{prefix}", strict=False)
    return str(network)


def summarize_user_agent(value: str | None) -> str | None:
    """Return a short browser family label; never persist the raw user agent."""

    if not value:
        return None
    for marker, family in _SAFE_UA_FAMILIES:
        if marker in value:
            return family
    return "other"


def hash_user_agent(value: str | None) -> str | None:
    if not value:
        return None
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def normalize_safe_metadata(value: Mapping[str, Any] | None) -> dict[str, str | bool]:
    """Validate the small, fixed metadata vocabulary available to audit writes."""

    if value is None:
        return {}
    unknown = set(value) - _SAFE_METADATA_FIELDS
    if unknown:
        raise AdminAuditSafePayloadError("unsupported_safe_metadata")

    normalized: dict[str, str | bool] = {}
    for key, item in value.items():
        if key in _SAFE_METADATA_BOOLEAN_FIELDS:
            if not isinstance(item, bool):
                raise AdminAuditSafePayloadError("invalid_safe_metadata")
            normalized[key] = item
            continue
        if not isinstance(item, str) or not _SAFE_TOKEN_RE.fullmatch(item):
            raise AdminAuditSafePayloadError("invalid_safe_metadata")
        normalized[key] = item
    return normalized


def _safe_token(name: str, value: str | None, *, required: bool = True) -> str | None:
    if value is None:
        if required:
            raise AdminAuditSafePayloadError(f"missing_{name}")
        return None
    if not _SAFE_TOKEN_RE.fullmatch(value):
        raise AdminAuditSafePayloadError(f"invalid_{name}")
    return value


def _safe_count(name: str, value: int) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise AdminAuditSafePayloadError(f"invalid_{name}")
    return value


def _safe_cost(value: Decimal | int | str) -> Decimal:
    try:
        cost = Decimal(str(value))
    except Exception as exc:  # Decimal can raise multiple implementation errors.
        raise AdminAuditSafePayloadError("invalid_cost_cny") from exc
    if not cost.is_finite() or cost < 0:
        raise AdminAuditSafePayloadError("invalid_cost_cny")
    return cost.quantize(Decimal("0.000001"))


def build_admin_audit_payload(
    *,
    actor_user_id: int,
    actor_role: str,
    permission: str,
    action: str,
    resource_type: str,
    resource_id: str,
    result: str,
    safe_error_code: str | None = None,
    trace_id: str | None = None,
    masked_ip: str | None = None,
    user_agent_summary: str | None = None,
    user_agent_sha256: str | None = None,
    provider_called: bool = False,
    logical_request_count: int = 0,
    physical_request_count: int = 0,
    cost_cny: Decimal | int | str = Decimal("0"),
    rolled_back: bool = False,
    session_id: str | None = None,
    commit_sha: str | None = None,
    safe_metadata: Mapping[str, Any] | None = None,
    created_at: datetime | None = None,
) -> dict[str, Any]:
    """Build the canonical, safe payload whose digest is stored with an event."""

    if isinstance(actor_user_id, bool) or not isinstance(actor_user_id, int) or actor_user_id < 1:
        raise AdminAuditSafePayloadError("invalid_actor_user_id")
    if not isinstance(provider_called, bool) or not isinstance(rolled_back, bool):
        raise AdminAuditSafePayloadError("invalid_audit_boolean")

    timestamp = created_at or datetime.now(timezone.utc)
    if timestamp.tzinfo is None:
        timestamp = timestamp.replace(tzinfo=timezone.utc)
    timestamp = timestamp.astimezone(timezone.utc)
    metadata = normalize_safe_metadata(safe_metadata)
    cost = _safe_cost(cost_cny)

    return {
        "actor_user_id": actor_user_id,
        "actor_role": _safe_token("actor_role", actor_role),
        "permission": _safe_token("permission", permission),
        "action": _safe_token("action", action),
        "resource_type": _safe_token("resource_type", resource_type),
        "resource_id": _safe_token("resource_id", resource_id),
        "result": _safe_token("result", result),
        "safe_error_code": _safe_token(
            "safe_error_code", safe_error_code, required=False
        ),
        "trace_id": _safe_token("trace_id", trace_id, required=False),
        "masked_ip": _safe_token("masked_ip", masked_ip, required=False),
        "user_agent_summary": _safe_token(
            "user_agent_summary", user_agent_summary, required=False
        ),
        "user_agent_sha256": _safe_token(
            "user_agent_sha256", user_agent_sha256, required=False
        ),
        "provider_called": provider_called,
        "logical_request_count": _safe_count(
            "logical_request_count", logical_request_count
        ),
        "physical_request_count": _safe_count(
            "physical_request_count", physical_request_count
        ),
        "cost_cny": format(cost, "f"),
        "rolled_back": rolled_back,
        "session_id": _safe_token("session_id", session_id, required=False),
        "commit_sha": _safe_token("commit_sha", commit_sha, required=False),
        "safe_metadata_json": metadata,
        "created_at": timestamp.isoformat(),
    }


def append_admin_audit_log(
    db: Session,
    **kwargs: Any,
) -> AdminAuditLog:
    """Add an audit row to the caller's transaction without committing it.

    The caller owns commit or rollback so later admin write services can make a
    successful domain mutation and its audit row atomic.
    """

    payload = build_admin_audit_payload(**kwargs)
    entry = AdminAuditLog(
        actor_user_id=payload["actor_user_id"],
        actor_role=payload["actor_role"],
        permission=payload["permission"],
        action=payload["action"],
        resource_type=payload["resource_type"],
        resource_id=payload["resource_id"],
        result=payload["result"],
        safe_error_code=payload["safe_error_code"],
        trace_id=payload["trace_id"],
        masked_ip=payload["masked_ip"],
        user_agent_summary=payload["user_agent_summary"],
        user_agent_sha256=payload["user_agent_sha256"],
        provider_called=payload["provider_called"],
        logical_request_count=payload["logical_request_count"],
        physical_request_count=payload["physical_request_count"],
        cost_cny=Decimal(payload["cost_cny"]),
        rolled_back=payload["rolled_back"],
        session_id=payload["session_id"],
        commit_sha=payload["commit_sha"],
        safe_metadata_json=payload["safe_metadata_json"],
        event_payload_sha256=canonical_sha256(payload),
        created_at=datetime.fromisoformat(payload["created_at"]),
    )
    db.add(entry)
    return entry
