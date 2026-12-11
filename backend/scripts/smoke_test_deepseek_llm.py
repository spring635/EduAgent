from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from time import perf_counter


BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import get_settings  # noqa: E402
from app.services.llm_service import chat, safe_json_loads  # noqa: E402


def _configure_deepseek_env() -> None:
    os.environ["LLM_PROVIDER"] = "openai_compatible"
    os.environ.setdefault("OPENAI_COMPATIBLE_BASE_URL", "https://api.deepseek.com")
    os.environ.setdefault("OPENAI_COMPATIBLE_MODEL", "deepseek-v4-flash")
    os.environ.setdefault("VOICE_PROVIDER", "mock")
    get_settings.cache_clear()


async def _run() -> int:
    _configure_deepseek_env()
    settings = get_settings()

    if not settings.openai_compatible_api_key:
        print("provider=openai_compatible")
        print(f"base_url={settings.openai_compatible_base_url}")
        print(f"model={settings.openai_compatible_model}")
        print("success=false")
        print("error=OPENAI_COMPATIBLE_API_KEY is not set")
        return 2

    messages = [
        {
            "role": "system",
            "content": (
                "You are a smoke test assistant. "
                "Return only a valid JSON object and no markdown."
            ),
        },
        {
            "role": "user",
            "content": 'Return exactly this JSON shape: {"ok": true, "topic": "deepseek-smoke"}.',
        },
    ]

    start = perf_counter()
    try:
        content = await chat(
            messages,
            temperature=0.0,
            max_tokens=128,
            response_format="json_object",
            raise_on_error=True,
        )
    except Exception as exc:
        elapsed_ms = int((perf_counter() - start) * 1000)
        print(f"provider={settings.llm_provider}")
        print(f"base_url={settings.openai_compatible_base_url}")
        print(f"model={settings.openai_compatible_model}")
        print("success=false")
        print(f"elapsed_ms={elapsed_ms}")
        print(f"error_type={exc.__class__.__name__}")
        fallback_reason = getattr(exc, "fallback_reason", None)
        if fallback_reason:
            print(f"fallback_reason={fallback_reason}")
        print(f"error={str(exc)[:200]}")
        return 1

    elapsed_ms = int((perf_counter() - start) * 1000)
    parsed = safe_json_loads(content)
    success = isinstance(parsed, dict) and parsed.get("ok") is True
    preview = (content or "").replace("\n", " ")[:200]

    print(f"provider={settings.llm_provider}")
    print(f"base_url={settings.openai_compatible_base_url}")
    print(f"model={settings.openai_compatible_model}")
    print(f"success={str(success).lower()}")
    print(f"elapsed_ms={elapsed_ms}")
    print(f"content_preview={preview}")
    return 0 if success else 1


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_run()))
