"""Run the PostgreSQL artifact reaper as a single long-lived worker process."""

from __future__ import annotations

import argparse
import logging
import signal
import threading

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.services.artifact_reaper_service import ArtifactReaperError, run_artifact_reaper


logger = logging.getLogger(__name__)
_stop_event = threading.Event()


def _request_stop(_signum, _frame) -> None:  # type: ignore[no-untyped-def]
    _stop_event.set()


def main() -> int:
    parser = argparse.ArgumentParser(description="EduAGent artifact TTL reaper")
    parser.add_argument(
        "--once", action="store_true", help="Run one PostgreSQL-locked cleanup pass"
    )
    args = parser.parse_args()
    settings = get_settings()
    signal.signal(signal.SIGTERM, _request_stop)
    signal.signal(signal.SIGINT, _request_stop)

    while not _stop_event.is_set():
        try:
            summary = run_artifact_reaper(SessionLocal)
        except ArtifactReaperError as exc:
            logger.error("Artifact reaper invariant failed", extra={"error_type": type(exc).__name__})
            return 2
        except Exception as exc:  # noqa: BLE001 - worker keeps retrying safe failures
            logger.exception("Artifact reaper pass failed", extra={"error_type": type(exc).__name__})
            if args.once:
                return 1
        else:
            logger.info(
                "Artifact reaper pass completed",
                extra={
                    "scanned": summary.scanned,
                    "deleted": summary.deleted,
                    "deletion_failed": summary.deletion_failed,
                    "lock_acquired": summary.lock_acquired,
                },
            )
            if args.once:
                return 0
        _stop_event.wait(settings.artifact_reaper_interval_seconds)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
