import logging
from typing import Any

from pydantic import ValidationError

from app.core.config import get_settings
from app.schemas.voice_output import VoiceOutputRequest, VoiceOutputResult


logger = logging.getLogger(__name__)

VOICE_FALLBACK_RESULT = {
    "status": "failed_fallback",
    "audio_url": "",
    "audio_file_path": "",
    "duration_seconds": 0,
    "message": "语音输出暂不可用，已跳过。",
    "source": "fallback",
}


class VoiceOutputError(Exception):
    """Raised when voice output cannot be generated."""


class VoiceOutputAgent:
    def generate(
        self,
        payload: VoiceOutputRequest | dict[str, Any],
    ) -> dict[str, Any]:
        try:
            request = VoiceOutputRequest.model_validate(payload)
            provider = get_settings().voice_provider
            if provider == "none":
                result = generate_voice_output_none(request)
            elif provider == "mock":
                result = generate_voice_output_mock(request)
            elif provider == "local_tts":
                result = generate_voice_output_local_tts(request)
            else:
                raise VoiceOutputError(f"unsupported voice provider: {provider}")

            logger.info(
                "Voice output agent completed",
                extra={
                    "agent_name": "voice_output_agent",
                    "provider": provider,
                    "input": request.model_dump(),
                    "source": result.get("source"),
                    "output": result,
                    "error_message": "",
                },
            )
            return result
        except (VoiceOutputError, ValidationError) as exc:
            logger.warning(
                "Voice output agent failed; using fallback",
                extra={
                    "agent_name": "voice_output_agent",
                    "error_type": exc.__class__.__name__,
                    "error_message": str(exc),
                },
            )
        except Exception as exc:
            logger.exception(
                "Unexpected voice output agent failure; using fallback",
                extra={
                    "agent_name": "voice_output_agent",
                    "error_type": exc.__class__.__name__,
                    "error_message": str(exc),
                },
            )
        return voice_output_failed_fallback()


def generate_voice_output_none(
    payload: VoiceOutputRequest | dict[str, Any],
) -> dict[str, Any]:
    VoiceOutputRequest.model_validate(payload)
    result = {
        "status": "skipped",
        "audio_url": "",
        "audio_file_path": "",
        "duration_seconds": 0,
        "message": "VOICE_PROVIDER=none，已跳过语音输出。",
        "source": "none",
    }
    return VoiceOutputResult.model_validate(result).model_dump()


def generate_voice_output_mock(
    payload: VoiceOutputRequest | dict[str, Any],
) -> dict[str, Any]:
    VoiceOutputRequest.model_validate(payload)
    result = {
        "status": "mocked",
        "audio_url": "",
        "audio_file_path": "",
        "duration_seconds": 0,
        "message": "当前使用 mock 语音输出，未生成真实音频。",
        "source": "mock",
    }
    return VoiceOutputResult.model_validate(result).model_dump()


def generate_voice_output_local_tts(
    payload: VoiceOutputRequest | dict[str, Any],
) -> dict[str, Any]:
    request = VoiceOutputRequest.model_validate(payload)
    return _call_local_tts(request)


def voice_output_failed_fallback() -> dict[str, Any]:
    return VoiceOutputResult.model_validate(VOICE_FALLBACK_RESULT).model_dump()


def _call_local_tts(request: VoiceOutputRequest) -> dict[str, Any]:
    raise VoiceOutputError(
        "local_tts provider is reserved but no local TTS backend is configured"
    )
