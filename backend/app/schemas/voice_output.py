from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator


class VoiceOutputRequest(BaseModel):
    model_config = ConfigDict(extra="allow")

    text: str = Field(..., min_length=1, max_length=20000)
    voice_style: str = Field(default="standard", max_length=64)
    speed: float = Field(default=1.0, ge=0.5, le=2.0)
    chapter_id: str | None = Field(default=None, max_length=128)
    course_id: str | None = Field(default=None, max_length=128)

    @field_validator("text", "voice_style", "chapter_id", "course_id", mode="before")
    @classmethod
    def normalize_text(cls, value: Any) -> str | None:
        if value is None:
            return None
        normalized = " ".join(str(value).strip().split())
        return normalized or None


class VoiceOutputResult(BaseModel):
    model_config = ConfigDict(extra="ignore")

    status: Literal["skipped", "mocked", "generated", "failed_fallback"]
    audio_url: str = Field(default="", max_length=1000)
    audio_file_path: str = Field(default="", max_length=1000)
    duration_seconds: float = Field(default=0, ge=0)
    message: str = Field(..., min_length=1, max_length=240)
    source: Literal["none", "mock", "local_tts", "fallback"]
