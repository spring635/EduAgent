"""Decision G: SiliconFlow cloud TTS (MiMo-V2.5-TTS) synthesis client.

POST {base_url}/v1/audio/speech with a JSON body and an API key returns the
synthesized audio as raw bytes (mp3).  This service is intentionally thin:
consent, artifact persistence, and revocation live in the TTS API layer so
cloud audio enjoys exactly the same safety scaffolding as Stage 14B local
audio.
"""

from __future__ import annotations

import logging
from typing import Any

import httpx

logger = logging.getLogger(__name__)

DEFAULT_SAMPLE_RATE = 32000


class SiliconFlowTtsError(RuntimeError):
    """Raised on any non-success provider interaction (never masks failures)."""


def synthesize_speech(
    text: str,
    *,
    settings: Any = None,
    transport: httpx.BaseTransport | None = None,
) -> bytes:
    """Synthesize ``text`` to mp3 bytes; raises :class:`SiliconFlowTtsError`."""

    from app.core.config import get_settings

    resolved = settings or get_settings()
    if not text.strip():
        raise SiliconFlowTtsError("tts input text is empty")
    if not resolved.siliconflow_tts_api_key:
        raise SiliconFlowTtsError("siliconflow tts api key missing")
    payload: dict[str, Any] = {
        "model": resolved.siliconflow_tts_model,
        "input": text,
        "response_format": "mp3",
        "sample_rate": DEFAULT_SAMPLE_RATE,
    }
    voice = (resolved.siliconflow_tts_voice or "").strip()
    if voice:
        payload["voice"] = voice
    url = resolved.siliconflow_tts_base_url.rstrip("/") + "/v1/audio/speech"
    headers = {
        "Authorization": f"Bearer {resolved.siliconflow_tts_api_key}",
        "Content-Type": "application/json",
        "Accept": "audio/mpeg",
    }
    try:
        with httpx.Client(
            timeout=float(resolved.siliconflow_tts_timeout_seconds),
            transport=transport,
        ) as client:
            response = client.post(url, json=payload, headers=headers)
    except httpx.HTTPError as exc:
        raise SiliconFlowTtsError(f"siliconflow tts transport failed: {type(exc).__name__}") from exc
    if response.status_code != 200:
        logger.warning(
            "siliconflow tts non-200: status=%s body=%s",
            response.status_code,
            response.text[:200],
        )
        raise SiliconFlowTtsError(f"siliconflow tts http {response.status_code}")
    content = response.content or b""
    if not content:
        raise SiliconFlowTtsError("siliconflow tts returned empty audio")
    return content
