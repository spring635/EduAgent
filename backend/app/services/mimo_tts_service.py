"""MiMo 开放平台 TTS (MiMo-V2.5-TTS) 合成客户端。

POST {base_url}/v1/chat/completions with Chat Completions 格式，
文本放在 assistant 消息的 content 中，audio 对象指定 format 和 voice，
响应 JSON 中 choices[0].message.audio.data 为 base64 编码的 mp3 音频。
"""

from __future__ import annotations

import base64
import logging
from typing import Any

import httpx

logger = logging.getLogger(__name__)


class MimoTtsError(RuntimeError):
    """Raised on any non-success provider interaction (never masks failures)."""


def synthesize_speech(
    text: str,
    *,
    settings: Any = None,
    transport: httpx.BaseTransport | None = None,
) -> bytes:
    """Synthesize ``text`` to mp3 bytes; raises :class:`MimoTtsError`."""

    from app.core.config import get_settings

    resolved = settings or get_settings()
    if not text.strip():
        raise MimoTtsError("tts input text is empty")
    if not resolved.mimo_tts_api_key:
        raise MimoTtsError("mimo tts api key missing")

    payload: dict[str, Any] = {
        "model": resolved.mimo_tts_model,
        "messages": [
            {
                "role": "assistant",
                "content": text,
            }
        ],
        "audio": {
            "format": "mp3",
            "voice": resolved.mimo_tts_voice or "mimo_default",
        },
    }
    url = resolved.mimo_tts_base_url.rstrip("/") + "/v1/chat/completions"
    headers = {
        "api-key": resolved.mimo_tts_api_key,
        "Content-Type": "application/json",
    }
    try:
        with httpx.Client(
            timeout=float(resolved.mimo_tts_timeout_seconds),
            transport=transport,
        ) as client:
            response = client.post(url, json=payload, headers=headers)
    except httpx.HTTPError as exc:
        raise MimoTtsError(f"mimo tts transport failed: {type(exc).__name__}") from exc
    if response.status_code != 200:
        logger.warning(
            "mimo tts non-200: status=%s body=%s",
            response.status_code,
            response.text[:200],
        )
        raise MimoTtsError(f"mimo tts http {response.status_code}")
    try:
        data = response.json()
        audio_b64 = data["choices"][0]["message"]["audio"]["data"]
        audio_bytes = base64.b64decode(audio_b64)
    except (ValueError, KeyError, IndexError, TypeError) as exc:
        raise MimoTtsError(f"mimo tts invalid response format: {exc}") from exc
    if not audio_bytes:
        raise MimoTtsError("mimo tts returned empty audio")
    return audio_bytes
