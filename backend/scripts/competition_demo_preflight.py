"""Zero-dispatch preflight for the Windows competition-local launch path."""

from __future__ import annotations

import argparse
import json
import socket
from collections.abc import Callable, Mapping
from pathlib import Path
import sys
from typing import Any


# ``python scripts/competition_demo_preflight.py`` is the documented Windows
# launcher form.  Python otherwise puts only ``backend/scripts`` on sys.path,
# so make the sibling ``app`` package importable without requiring a caller to
# mutate PYTHONPATH.
BACKEND_ROOT = Path(__file__).resolve().parents[1]
if str(BACKEND_ROOT) not in sys.path:
    sys.path.insert(0, str(BACKEND_ROOT))

from app.core.config import get_settings
from scripts.competition_demo_runner import (
    CompetitionDemoBlocked,
    validate_competition_demo_settings,
)


def run_competition_demo_preflight(
    settings: Any,
    *,
    verify_resources: Callable[[], Mapping[str, object]],
    verify_port: Callable[[], None],
) -> dict[str, object]:
    """Return a non-secret readiness result without constructing an LLM client."""

    result = dict(validate_competition_demo_settings(settings))
    resource_result = dict(verify_resources())
    manifest_hash = str(resource_result.get("resource_manifest_sha256") or "")
    document_count = resource_result.get("document_count")
    if len(manifest_hash) != 64 or any(char not in "0123456789abcdef" for char in manifest_hash.lower()):
        raise CompetitionDemoBlocked("competition_resource_manifest_invalid")
    if isinstance(document_count, bool) or not isinstance(document_count, int) or document_count != 4:
        raise CompetitionDemoBlocked("competition_runtime_document_count_invalid")
    verify_port()
    result.update(resource_result)
    result["status"] = "ready"
    result["provider_dispatches"] = 0
    return result


def _verify_default_resources() -> Mapping[str, object]:
    # Delayed import keeps test/preflight configuration entirely independent of
    # database provisioning and prevents import-time mutation.
    from scripts.provision_competition_rag_demo import verify_competition_runtime_bundle

    return verify_competition_runtime_bundle()


def _verify_loopback_port(port: int) -> Callable[[], None]:
    def verify() -> None:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
                probe.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                probe.bind(("127.0.0.1", port))
        except OSError as exc:
            raise CompetitionDemoBlocked("competition_local_port_unavailable") from exc

    return verify


def main() -> int:
    parser = argparse.ArgumentParser(description="EduAGent competition-local zero-dispatch preflight")
    parser.add_argument("--api-port", type=int, default=8000)
    args = parser.parse_args()
    try:
        result = run_competition_demo_preflight(
            get_settings(),
            verify_resources=_verify_default_resources,
            verify_port=_verify_loopback_port(args.api_port),
        )
    except CompetitionDemoBlocked as exc:
        print(json.dumps({"status": "blocked", "reason": str(exc), "provider_dispatches": 0}, ensure_ascii=False))
        return 2
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
