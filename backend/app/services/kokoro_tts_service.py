"""Stage 14B Kokoro-82M 本地 TTS 服务（subprocess 隔离）。

设计要点（docs/designs/stage14-14b-tts-asr-rfc.md §3.1）：
- Kokoro 运行于独立 Python 3.12 venv（backend/.tts_venv），通过 CLI subprocess 调用：
  与主运行时（Python 3.13 + numpy 约束冲突）隔离，故障不污染主进程；
- 文本不离开本机（本地推理，无外部 API）；
- 超时控制与明确失败（fallback 标识），不静默伪装成功；
- `SpeechPayload.text` 为唯一语音内容源（服务层只接受显式 text 输入）。
"""

from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
import urllib.error
import urllib.request
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlparse
from uuid import uuid4

from app.core.config import get_settings

KOKORO_MANIFEST_NAME = "eduagent-kokoro-manifest.json"
TTS_SIDECAR_PROTOCOL_VERSION = "eduagent.kokoro.sidecar.v1"
KOKORO_SNAPSHOT_REPOSITORY_ID = "hexgrad/Kokoro-82M"
KOKORO_SNAPSHOT_CONFIG_FILE = "config.json"
KOKORO_SNAPSHOT_MODEL_FILE = "kokoro-v1_0.pth"
_NETWORK_OVERRIDE_ENV_KEYS = {
    "http_proxy",
    "https_proxy",
    "all_proxy",
    "ftp_proxy",
    "no_proxy",
    "hf_endpoint",
    "hf_inference_endpoint",
}


class TtsUnavailableError(Exception):
    """TTS 引擎不可用/生成失败。"""


@dataclass(frozen=True)
class VerifiedKokoroSnapshot:
    """A startup-verified, direct-file-only Kokoro model snapshot.

    The sidecar keeps this object for its whole process lifetime. Requests use
    this object rather than re-reading settings or an HF cache, so a later
    environment change cannot replace the model that readiness checked.
    """

    root: Path
    manifest_path: Path
    manifest_sha256: str
    repository_id: str
    revision: str
    file_hashes: tuple[tuple[str, str], ...]

    def asset_path(self, relative_name: str) -> Path:
        """Return a currently intact, manifest-declared local asset only."""
        expected_hash = dict(self.file_hashes).get(relative_name)
        if expected_hash is None:
            raise TtsUnavailableError("kokoro snapshot requested an undeclared asset")
        candidate = _resolve_snapshot_asset(self.root, relative_name)
        if not candidate.is_file() or _sha256_file(candidate) != expected_hash:
            raise TtsUnavailableError("kokoro verified local model asset changed after startup")
        return candidate

    @property
    def config_path(self) -> Path:
        return self.asset_path(KOKORO_SNAPSHOT_CONFIG_FILE)

    @property
    def model_path(self) -> Path:
        return self.asset_path(KOKORO_SNAPSHOT_MODEL_FILE)

    def voice_path(self, voice: str) -> Path:
        normalized = str(voice).strip()
        if (
            not normalized
            or any(
                char not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-"
                for char in normalized
            )
        ):
            raise TtsUnavailableError("kokoro voice is not a declared local voice identifier")
        return self.asset_path(f"voices/{normalized}.pt")


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _resolve_snapshot_asset(model_root: Path, relative_name: str) -> Path:
    if not isinstance(relative_name, str) or not relative_name or "\\" in relative_name:
        raise TtsUnavailableError("kokoro local model manifest file entry is invalid")
    supplied = Path(relative_name)
    if supplied.is_absolute() or any(part in {"", ".", ".."} for part in supplied.parts):
        raise TtsUnavailableError("kokoro local model manifest escapes model root")
    candidate = (model_root / supplied).resolve()
    try:
        candidate.relative_to(model_root)
    except ValueError as exc:
        raise TtsUnavailableError("kokoro local model manifest escapes model root") from exc
    return candidate


def _validate_sha256(value: object, *, message: str) -> str:
    normalized = str(value).strip().lower() if isinstance(value, str) else ""
    if len(normalized) != 64 or any(char not in "0123456789abcdef" for char in normalized):
        raise TtsUnavailableError(message)
    return normalized


def verify_kokoro_snapshot(
    *,
    model_dir: str,
    model_revision: str,
    manifest_sha256: str,
) -> VerifiedKokoroSnapshot:
    """Validate the exact direct-file snapshot that the sidecar may load.

    The return value is deliberately passed through to the CLI loader; it
    cannot fall back to an HF cache or an implicit repository default.
    """
    if not model_dir.strip():
        raise TtsUnavailableError("KOKORO_MODEL_DIR is required for offline local_tts")
    if not model_revision.strip():
        raise TtsUnavailableError("KOKORO_MODEL_REVISION is required for offline local_tts")
    expected_manifest_hash = _validate_sha256(
        manifest_sha256,
        message="KOKORO_MODEL_MANIFEST_SHA256 is required for offline local_tts",
    )
    model_root = Path(model_dir).resolve()
    manifest_path = model_root / KOKORO_MANIFEST_NAME
    if not model_root.is_dir() or not manifest_path.is_file():
        raise TtsUnavailableError("kokoro local model manifest is missing")
    try:
        manifest_path.resolve().relative_to(model_root)
    except ValueError as exc:
        raise TtsUnavailableError("kokoro local model manifest escapes model root") from exc
    actual_manifest_hash = _sha256_file(manifest_path)
    if actual_manifest_hash != expected_manifest_hash:
        raise TtsUnavailableError("kokoro local model manifest hash mismatch")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise TtsUnavailableError("kokoro local model manifest is invalid") from exc
    if not isinstance(manifest, dict):
        raise TtsUnavailableError("kokoro local model manifest is invalid")
    if manifest.get("repository") != KOKORO_SNAPSHOT_REPOSITORY_ID:
        raise TtsUnavailableError("kokoro local model repository is not an approved snapshot")
    if manifest.get("revision") != model_revision:
        raise TtsUnavailableError("kokoro local model revision does not match manifest")
    files = manifest.get("files")
    if not isinstance(files, dict) or not files:
        raise TtsUnavailableError("kokoro local model manifest has no files")
    required_files = {KOKORO_SNAPSHOT_CONFIG_FILE, KOKORO_SNAPSHOT_MODEL_FILE}
    if not required_files.issubset(files):
        raise TtsUnavailableError("kokoro local model manifest misses required loader assets")
    validated_files: list[tuple[str, str]] = []
    for relative_name, expected_hash in files.items():
        if not isinstance(relative_name, str):
            raise TtsUnavailableError("kokoro local model manifest file entry is invalid")
        normalized_hash = _validate_sha256(
            expected_hash,
            message="kokoro local model manifest file hash is invalid",
        )
        candidate = _resolve_snapshot_asset(model_root, relative_name)
        if not candidate.is_file() or _sha256_file(candidate) != normalized_hash:
            raise TtsUnavailableError("kokoro local model asset hash mismatch")
        validated_files.append((relative_name, normalized_hash))

    return VerifiedKokoroSnapshot(
        root=model_root,
        manifest_path=manifest_path,
        manifest_sha256=actual_manifest_hash,
        repository_id=KOKORO_SNAPSHOT_REPOSITORY_ID,
        revision=model_revision,
        file_hashes=tuple(sorted(validated_files)),
    )


def _verified_kokoro_snapshot() -> VerifiedKokoroSnapshot:
    settings = get_settings()
    return verify_kokoro_snapshot(
        model_dir=settings.kokoro_model_dir,
        model_revision=settings.kokoro_model_revision,
        manifest_sha256=settings.kokoro_model_manifest_sha256,
    )


def _offline_environment_for_snapshot(snapshot: VerifiedKokoroSnapshot) -> dict[str, str]:
    """Build a proxy-free offline environment for this exact verified snapshot."""
    env = dict(os.environ)
    for key in tuple(env):
        if key.lower() in _NETWORK_OVERRIDE_ENV_KEYS:
            env.pop(key, None)
    env.update(
        {
            # The direct model/config/voice paths are authoritative. An empty
            # cache location prevents an accidental cache fallback if an
            # upstream dependency changes behavior.
            "HF_HOME": str(snapshot.root / ".eduagent-hf-disabled"),
            "HF_HUB_CACHE": str(snapshot.root / ".eduagent-hf-disabled" / "hub"),
            "HF_HUB_OFFLINE": "1",
            "TRANSFORMERS_OFFLINE": "1",
            "HF_DATASETS_OFFLINE": "1",
            "NO_PROXY": "*",
        }
    )
    return env


def _configure_verified_offline_runtime(
    snapshot: VerifiedKokoroSnapshot | None = None,
) -> VerifiedKokoroSnapshot:
    """Install local-only process settings and return the validated snapshot."""
    verified = snapshot or _verified_kokoro_snapshot()
    environment = _offline_environment_for_snapshot(verified)
    for key in tuple(os.environ):
        if key.lower() in _NETWORK_OVERRIDE_ENV_KEYS:
            os.environ.pop(key, None)
    os.environ.update(environment)
    return verified


def _verified_offline_environment() -> dict[str, str]:
    """Compatibility helper used by readiness tests before sidecar startup."""
    return _offline_environment_for_snapshot(_verified_kokoro_snapshot())


def synthesize_local_tts(
    text: str,
    out_path: Path,
    *,
    speed: float = 1.0,
    voice: str | None = None,
    request_id: str | None = None,
) -> dict:
    """调用 Kokoro CLI 合成中文语音到 out_path；返回 {status, duration_seconds, file_path}。"""
    settings = get_settings()
    normalized_text = text.strip()
    if not normalized_text:
        raise TtsUnavailableError("tts sidecar text is empty")
    if len(normalized_text) > settings.tts_max_chars_per_call:
        raise TtsUnavailableError("tts sidecar text exceeds configured budget")
    normalized_request_id = _normalize_request_id(request_id or uuid4().hex)
    token = settings.kokoro_tts_internal_token.strip()
    if not token:
        raise TtsUnavailableError("KOKORO_TTS_INTERNAL_TOKEN is required for local_tts")
    try:
        speed_value = float(speed)
    except (TypeError, ValueError) as exc:
        raise TtsUnavailableError("tts sidecar request is invalid") from exc
    payload = {
        "text": normalized_text,
        "voice": (voice or settings.kokoro_voice).strip(),
        "speed": speed_value,
        "request_id": normalized_request_id,
    }
    if not payload["voice"] or not math.isfinite(speed_value) or speed_value <= 0:
        raise TtsUnavailableError("tts sidecar request is invalid")

    try:
        audio, headers = _post_sidecar_synthesis(
            url=_validated_sidecar_url(settings.kokoro_tts_url),
            token=token,
            payload=payload,
            timeout_seconds=settings.kokoro_tts_timeout_seconds,
        )
    except (OSError, ValueError, urllib.error.URLError) as exc:
        raise TtsUnavailableError("tts sidecar request failed") from exc

    if not audio.startswith(b"RIFF") or len(audio) < 12:
        raise TtsUnavailableError("tts sidecar returned invalid wav")
    try:
        duration = float(headers["x-eduagent-tts-duration-seconds"])
    except (KeyError, TypeError, ValueError) as exc:
        raise TtsUnavailableError("tts sidecar omitted duration") from exc
    if not math.isfinite(duration) or duration <= 0:
        raise TtsUnavailableError("tts sidecar returned invalid duration")
    if headers.get("x-eduagent-tts-request-id") != normalized_request_id:
        raise TtsUnavailableError("tts sidecar request identity mismatch")

    _write_sidecar_wav_atomically(out_path, audio)
    return {
        "status": "generated",
        "duration_seconds": duration,
        "file_path": str(out_path),
        "protocol_version": TTS_SIDECAR_PROTOCOL_VERSION,
    }


def _normalize_request_id(value: str) -> str:
    normalized = str(value).strip()
    if (
        not normalized
        or len(normalized) > 128
        or any(not (char.isalnum() or char in {"-", "_"}) for char in normalized)
    ):
        raise TtsUnavailableError("tts sidecar request id is invalid")
    return normalized


def _validated_sidecar_url(value: str) -> str:
    normalized = value.strip().rstrip("/")
    parsed = urlparse(normalized)
    if parsed.scheme != "http" or not parsed.hostname or parsed.query or parsed.fragment:
        raise TtsUnavailableError("KOKORO_TTS_URL must be an internal HTTP endpoint")
    if parsed.hostname not in {"tts", "localhost", "127.0.0.1", "::1"}:
        raise TtsUnavailableError("KOKORO_TTS_URL must resolve to an internal sidecar host")
    settings = get_settings()
    if settings.app_env.strip().lower() in {"formal", "production", "competition"}:
        if parsed.hostname != "tts" or parsed.path not in {"", "/"}:
            raise TtsUnavailableError("formal local_tts requires the internal tts sidecar")
    return normalized


def _post_sidecar_synthesis(
    *,
    url: str,
    token: str,
    payload: dict[str, object],
    timeout_seconds: int,
) -> tuple[bytes, dict[str, str]]:
    """Make the single proxy-free internal request used by the API process."""

    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    request = urllib.request.Request(
        f"{url}/internal/v1/synthesize",
        data=body,
        method="POST",
        headers={
            "Content-Type": "application/json",
            "Accept": "audio/wav",
            "X-EduAGent-TTS-Token": token,
            "X-EduAGent-TTS-Protocol": TTS_SIDECAR_PROTOCOL_VERSION,
        },
    )
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    try:
        with closing(opener.open(request, timeout=timeout_seconds)) as response:
            status = int(getattr(response, "status", response.getcode()))
            if status != 200:
                raise TtsUnavailableError("tts sidecar rejected synthesis")
            headers = {
                str(key).lower(): str(value) for key, value in response.headers.items()
            }
            return response.read(), headers
    except urllib.error.HTTPError as exc:
        raise TtsUnavailableError("tts sidecar rejected synthesis") from exc


def _write_sidecar_wav_atomically(out_path: Path, content: bytes) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary_name = tempfile.mkstemp(
        prefix=f".{out_path.name}.", suffix=".tmp", dir=out_path.parent
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary_path, out_path)
    except OSError:
        try:
            temporary_path.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def tts_sidecar_health() -> dict[str, str]:
    """Check the authenticated local sidecar without performing synthesis."""

    settings = get_settings()
    if not settings.tts_enabled or settings.tts_provider != "local_tts":
        return {"status": "disabled", "reason": "tts_disabled"}
    token = settings.kokoro_tts_internal_token.strip()
    if not token:
        return {"status": "not_ready", "reason": "tts_internal_token_missing"}
    try:
        url = _validated_sidecar_url(settings.kokoro_tts_url)
        request = urllib.request.Request(
            f"{url}/internal/v1/health",
            method="GET",
            headers={
                "X-EduAGent-TTS-Token": token,
                "X-EduAGent-TTS-Protocol": TTS_SIDECAR_PROTOCOL_VERSION,
            },
        )
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with closing(
            opener.open(request, timeout=min(settings.kokoro_tts_timeout_seconds, 10))
        ) as response:
            payload = json.loads(response.read().decode("utf-8"))
        if payload.get("status") != "ready":
            return {"status": "not_ready", "reason": "tts_sidecar_not_ready"}
    except (OSError, ValueError, urllib.error.URLError, TtsUnavailableError):
        return {"status": "not_ready", "reason": "tts_sidecar_unavailable"}
    return {"status": "ready", "reason": "authenticated_local_sidecar"}
