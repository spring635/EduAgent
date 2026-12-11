"""Run the lease/fencing generation runtime in its own pre-production process."""

from __future__ import annotations

import argparse
import asyncio
import hmac
import json
import signal
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from app.core.config import get_settings
from app.db.session import SessionLocal
from app.services.generation_runtime import (
    GenerationWorker,
    start_generation_worker,
    stop_generation_worker,
)


def worker_health_payload(worker: Any) -> dict[str, str]:
    return (
        {"status": "ready", "reason": "generation_worker_running"}
        if bool(getattr(worker, "running", False))
        else {"status": "not_ready", "reason": "generation_worker_not_running"}
    )


def _health_server(*, host: str, port: int, worker: GenerationWorker) -> ThreadingHTTPServer:
    expected_token = get_settings().generation_worker_health_token.strip()
    if not expected_token:
        raise RuntimeError("GENERATION_WORKER_HEALTH_TOKEN is required")

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802 - stdlib handler contract
            if self.path != "/internal/v1/health":
                self.send_error(404)
                return
            supplied = self.headers.get("X-EduAGent-Worker-Token", "")
            if not hmac.compare_digest(supplied, expected_token):
                self.send_error(401)
                return
            payload = worker_health_payload(worker)
            encoded = json.dumps(payload, separators=(",", ":")).encode("utf-8")
            self.send_response(200 if payload["status"] == "ready" else 503)
            self.send_header("Content-Type", "application/json")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def log_message(self, _format: str, *_args: object) -> None:
            # Request headers may contain the internal token. Never write them.
            return

    return ThreadingHTTPServer((host, port), Handler)


async def _run(*, health_host: str, health_port: int) -> int:
    settings = get_settings()
    if not settings.generation_worker_enabled:
        raise RuntimeError("GENERATION_WORKER_ENABLED must be true in the worker process")
    worker = await start_generation_worker(
        session_factory=SessionLocal,
        enabled=True,
        lease_seconds=settings.generation_worker_lease_seconds,
        heartbeat_seconds=settings.generation_worker_heartbeat_seconds,
        poll_seconds=settings.generation_worker_poll_seconds,
        max_recoveries=settings.generation_worker_max_recoveries,
    )
    server = _health_server(host=health_host, port=health_port, worker=worker)
    server_thread = threading.Thread(target=server.serve_forever, daemon=True)
    server_thread.start()
    stopped = asyncio.Event()

    def stop() -> None:
        stopped.set()

    loop = asyncio.get_running_loop()
    for signal_name in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(signal_name, stop)
        except NotImplementedError:
            signal.signal(signal_name, lambda *_args: loop.call_soon_threadsafe(stop))
    try:
        await stopped.wait()
    finally:
        server.shutdown()
        server.server_close()
        server_thread.join(timeout=5)
        await stop_generation_worker()
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="EduAGent external generation worker")
    parser.add_argument("--health-host", default="127.0.0.1")
    parser.add_argument("--health-port", type=int, default=8091)
    return parser


def main() -> int:
    args = build_parser().parse_args()
    return asyncio.run(_run(health_host=args.health_host, health_port=args.health_port))


if __name__ == "__main__":
    raise SystemExit(main())
