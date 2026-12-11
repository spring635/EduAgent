import pytest

from app.agents.voice_output_agent import VoiceOutputAgent
from app.agents.voice_output_agent import generate_voice_output_mock
from app.agents.voice_output_agent import generate_voice_output_none
from app.agents.voice_output_agent import voice_output_failed_fallback
from app.core.config import get_settings


def _payload() -> dict[str, object]:
    return {
        "text": "本章我们将学习 Python 数据分析的基础概念。",
        "voice_style": "standard",
        "speed": 1.0,
        "chapter_id": "chapter-python-001",
        "course_id": "course-python-001",
    }


def test_voice_output_default_provider_is_mock(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.delenv("VOICE_PROVIDER", raising=False)
    get_settings.cache_clear()

    result = VoiceOutputAgent().generate(_payload())

    assert result == {
        "status": "mocked",
        "audio_url": "",
        "audio_file_path": "",
        "duration_seconds": 0,
        "message": "当前使用 mock 语音输出，未生成真实音频。",
        "source": "mock",
    }


def test_voice_output_none_provider_skips_generation(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("VOICE_PROVIDER", "none")
    get_settings.cache_clear()

    result = VoiceOutputAgent().generate(_payload())

    assert result["status"] == "skipped"
    assert result["audio_url"] == ""
    assert result["audio_file_path"] == ""
    assert result["duration_seconds"] == 0
    assert result["source"] == "none"


def test_voice_output_mock_result_does_not_generate_real_audio():
    result = generate_voice_output_mock(_payload())

    assert result["status"] == "mocked"
    assert result["audio_url"] == ""
    assert result["audio_file_path"] == ""
    assert result["duration_seconds"] == 0
    assert result["source"] == "mock"


def test_voice_output_none_result_does_not_generate_real_audio():
    result = generate_voice_output_none(_payload())

    assert result["status"] == "skipped"
    assert result["audio_url"] == ""
    assert result["audio_file_path"] == ""
    assert result["duration_seconds"] == 0
    assert result["source"] == "none"


def test_voice_output_local_tts_provider_falls_back(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("VOICE_PROVIDER", "local_tts")
    get_settings.cache_clear()

    result = VoiceOutputAgent().generate(_payload())

    assert result == voice_output_failed_fallback()


def test_voice_output_invalid_provider_falls_back(monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setenv("VOICE_PROVIDER", "unsupported")
    get_settings.cache_clear()

    result = VoiceOutputAgent().generate(_payload())

    assert result["status"] == "failed_fallback"
    assert result["message"] == "语音输出暂不可用，已跳过。"
    assert result["source"] == "fallback"


def test_voice_output_invalid_payload_falls_back():
    result = VoiceOutputAgent().generate({"text": "", "speed": 1.0})

    assert result == voice_output_failed_fallback()
