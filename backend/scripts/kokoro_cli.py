"""Kokoro-82M 本地 TTS CLI（运行于 Python 3.12 venv：backend/.tts_venv）。

用法：
    python kokoro_cli.py --text "你好" --out out.wav [--voice zf_xiaobei] [--speed 1.0]

输出 JSON 到 stdout：{"status":"generated","duration_seconds":1.23,"file_path":"out.wav"}
失败时 status="failed" + error 信息（exit code 非 0）。

设计依据：docs/designs/stage14-14b-tts-asr-rfc.md §3.1；
Kokoro（Apache-2.0）本地推理，文本不离开本机；模型权重由 HF 预缓存。
"""

from __future__ import annotations

import argparse
import json
import sys
import wave

from app.services.kokoro_tts_service import (
    VerifiedKokoroSnapshot,
    _configure_verified_offline_runtime,
    verify_kokoro_snapshot,
)


def _build_verified_pipeline(
    *,
    snapshot: VerifiedKokoroSnapshot,
    voice: str,
):
    """Build Kokoro from direct manifest-verified paths only.

    `KModel` receives both config and weights as local paths, while the voice
    is passed to `KPipeline` as a local `.pt` path.  These inputs bypass every
    `hf_hub_download` branch in Kokoro 0.9.4; `repo_id` is explicit solely for
    Kokoro's language behavior, never as a cache/network fallback.
    """
    from kokoro import KModel, KPipeline

    model = KModel(
        repo_id=snapshot.repository_id,
        config=str(snapshot.config_path),
        model=str(snapshot.model_path),
    )
    pipeline = KPipeline(
        lang_code="z",
        repo_id=snapshot.repository_id,
        model=model,
    )
    return pipeline, str(snapshot.voice_path(voice))


def _synthesize(
    text: str,
    out_path: str,
    voice: str,
    speed: float,
    *,
    snapshot: VerifiedKokoroSnapshot,
) -> dict:
    # Enforce this again at the direct CLI boundary.  The sidecar invokes it
    # after startup validation, but standalone CLI use must not reopen a
    # cache/network path either.
    _configure_verified_offline_runtime(snapshot)
    import numpy as np
    import torch

    pipeline, local_voice = _build_verified_pipeline(snapshot=snapshot, voice=voice)
    chunks: list[torch.Tensor] = []
    for _gs, _ps, audio in pipeline(text, voice=local_voice, speed=speed):
        chunks.append(audio)
    if not chunks:
        return {"status": "failed", "error": "no audio chunks generated"}
    audio = torch.cat(chunks).detach().cpu().numpy().astype(np.float32)
    data = (audio * 32767.0).clip(-32768, 32767).astype(np.int16)
    with wave.open(out_path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(data.tobytes())
    duration = len(data) / 24000.0
    return {
        "status": "generated",
        "duration_seconds": round(duration, 3),
        "file_path": out_path,
    }


def main() -> int:
    parser = argparse.ArgumentParser(description="Kokoro local TTS")
    parser.add_argument("--text", required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--voice", default="zf_xiaobei")
    parser.add_argument("--speed", type=float, default=1.0)
    parser.add_argument("--model-dir", required=True)
    parser.add_argument("--model-revision", required=True)
    parser.add_argument("--model-manifest-sha256", required=True)
    args = parser.parse_args()

    try:
        snapshot = verify_kokoro_snapshot(
            model_dir=args.model_dir,
            model_revision=args.model_revision,
            manifest_sha256=args.model_manifest_sha256,
        )
        result = _synthesize(
            args.text,
            args.out,
            args.voice,
            args.speed,
            snapshot=snapshot,
        )
    except Exception as exc:  # noqa: BLE001 - CLI 边界捕获并上报
        result = {"status": "failed", "error": f"{type(exc).__name__}: {exc}"}

    print(json.dumps(result, ensure_ascii=False))
    return 0 if result.get("status") == "generated" else 2


if __name__ == "__main__":
    sys.exit(main())
