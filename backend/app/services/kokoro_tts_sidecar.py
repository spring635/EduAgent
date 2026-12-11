"""Authenticated, Docker-internal Kokoro TTS sidecar.

This process is deliberately separate from the API container.  It is the only
component allowed to import Kokoro/Torch, and starts only after validating the
locally provisioned model manifest.  It exposes no public host port; Compose
places it on the internal application network only.
"""

from __future__ import annotations

import hmac
import math
import os
import tempfile
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Header, HTTPException, Response
from pydantic import BaseModel, Field

from app.core.config import get_settings
from app.services.kokoro_tts_service import (
    TTS_SIDECAR_PROTOCOL_VERSION,
    TtsUnavailableError,
    VerifiedKokoroSnapshot,
    _configure_verified_offline_runtime as _configure_verified_snapshot_runtime,
    _normalize_request_id,
)


class SidecarSynthesisRequest(BaseModel):
    model_config = {"extra": "forbid"}

    text: str = Field(min_length=1, max_length=20000)
    voice: str = Field(min_length=1, max_length=128)
    speed: float = Field(default=1.0, gt=0, le=4)
    request_id: str = Field(min_length=1, max_length=128)


def _tts_runtime_enabled() -> bool:
    settings = get_settings()
    return bool(settings.tts_enabled and settings.tts_provider == "local_tts")


def _expected_token() -> str:
    token = get_settings().kokoro_tts_internal_token.strip()
    if not token:
        raise RuntimeError("KOKORO_TTS_INTERNAL_TOKEN is required by the TTS sidecar")
    return token


def _verify_token(value: str | None) -> None:
    expected = _expected_token()
    if value is None or not hmac.compare_digest(value, expected):
        raise HTTPException(status_code=401, detail="internal tts authentication failed")


def _configure_verified_offline_runtime() -> VerifiedKokoroSnapshot:
    """Validate and retain the exact offline snapshot before importing Kokoro."""

    return _configure_verified_snapshot_runtime()


@asynccontextmanager
async def _lifespan(app: FastAPI):
    app.state.runtime_status = "disabled"
    app.state.kokoro_snapshot = None
    if _tts_runtime_enabled():
        try:
            _expected_token()
            app.state.kokoro_snapshot = _configure_verified_offline_runtime()
        except (RuntimeError, TtsUnavailableError) as exc:
            app.state.runtime_status = "not_ready"
            app.state.runtime_reason = type(exc).__name__
        else:
            app.state.runtime_status = "ready"
            app.state.runtime_reason = "verified_offline_model"
    yield


app = FastAPI(title="EduAGent Kokoro sidecar", lifespan=_lifespan)


@app.get("/internal/v1/health")
def health(
    x_eduagent_tts_token: str | None = Header(
        default=None, alias="X-EduAGent-TTS-Token"
    ),
    x_eduagent_tts_protocol: str | None = Header(
        default=None, alias="X-EduAGent-TTS-Protocol"
    ),
) -> dict[str, str]:
    _verify_token(x_eduagent_tts_token)
    if x_eduagent_tts_protocol != TTS_SIDECAR_PROTOCOL_VERSION:
        raise HTTPException(status_code=400, detail="unsupported internal tts protocol")
    status = str(getattr(app.state, "runtime_status", "not_ready"))
    if status == "disabled":
        return {"status": status, "reason": str(getattr(app.state, "runtime_reason", "unavailable"))}
    if status != "ready":
        raise HTTPException(status_code=503, detail="local tts runtime unavailable")
    return {"status": "ready", "reason": "verified_offline_model"}


@app.post("/internal/v1/synthesize")
def synthesize(
    payload: SidecarSynthesisRequest,
    x_eduagent_tts_token: str | None = Header(
        default=None, alias="X-EduAGent-TTS-Token"
    ),
    x_eduagent_tts_protocol: str | None = Header(
        default=None, alias="X-EduAGent-TTS-Protocol"
    ),
) -> Response:
    _verify_token(x_eduagent_tts_token)
    if x_eduagent_tts_protocol != TTS_SIDECAR_PROTOCOL_VERSION:
        raise HTTPException(status_code=400, detail="unsupported internal tts protocol")
    if str(getattr(app.state, "runtime_status", "not_ready")) != "ready":
        raise HTTPException(status_code=503, detail="local tts runtime unavailable")
    snapshot = getattr(app.state, "kokoro_snapshot", None)
    if not isinstance(snapshot, VerifiedKokoroSnapshot):
        raise HTTPException(status_code=503, detail="local tts runtime unavailable")
    request_id = _normalize_request_id(payload.request_id)
    if not math.isfinite(payload.speed):
        raise HTTPException(status_code=400, detail="invalid speech speed")
    if len(payload.text.strip()) > get_settings().tts_max_chars_per_call:
        raise HTTPException(status_code=400, detail="tts character budget exceeded")

    # Keep the temporary path private to this isolated container. The API sees
    # only WAV bytes plus duration and can atomically publish its own artifact.
    fd, temporary_name = tempfile.mkstemp(suffix=".wav")
    os.close(fd)
    temporary_path = Path(temporary_name)
    try:
        try:
            from scripts.kokoro_cli import _synthesize

            result = _synthesize(
                payload.text,
                str(temporary_path),
                payload.voice,
                payload.speed,
                snapshot=snapshot,
            )
        except Exception as exc:  # noqa: BLE001 - provider boundary is fail closed
            raise HTTPException(status_code=503, detail="local tts synthesis failed") from exc
        if result.get("status") != "generated" or not temporary_path.is_file():
            raise HTTPException(status_code=503, detail="local tts synthesis failed")
        audio = temporary_path.read_bytes()
        duration = float(result.get("duration_seconds", 0))
        if not audio.startswith(b"RIFF") or len(audio) < 12 or not math.isfinite(duration) or duration <= 0:
            raise HTTPException(status_code=503, detail="local tts synthesis failed")
        return Response(
            content=audio,
            media_type="audio/wav",
            headers={
                "X-EduAGent-TTS-Duration-Seconds": str(duration),
                "X-EduAGent-TTS-Request-ID": request_id,
                "X-EduAGent-TTS-Protocol": TTS_SIDECAR_PROTOCOL_VERSION,
                "Cache-Control": "no-store",
            },
        )
    finally:
        try:
            temporary_path.unlink(missing_ok=True)
        except OSError:
            pass
