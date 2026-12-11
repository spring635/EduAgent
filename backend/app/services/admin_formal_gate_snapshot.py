"""Compatibility-facing formal-gate snapshot entrypoint for admin readers.

The API consumes a JSON-serializable dictionary.  Validation and the bundled
JSON-only loader live in ``admin_formal_gate_snapshot_service`` so callers
cannot accidentally parse the historical Markdown report at runtime.
"""

from __future__ import annotations

from typing import Any

from app.services.admin_formal_gate_snapshot_service import (
    AdminFormalGateSnapshotError,
    admin_formal_gate_snapshot_payload,
)


def load_admin_formal_gate_snapshot() -> dict[str, Any]:
    """Return the validated, historical Run53 snapshot as JSON-safe data."""

    return admin_formal_gate_snapshot_payload()
