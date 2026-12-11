"""Verify .env loads and MiMo API responds."""
from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path
from time import perf_counter

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import get_settings
from app.services.llm_service import chat, safe_json_loads


async def main() -> int:
    settings = get_settings()
    print(f"LLM_PROVIDER = {settings.llm_provider}")
    print(f"BASE_URL    = {settings.openai_compatible_base_url}")
    print(f"MODEL       = {settings.openai_compatible_model}")
    key = settings.openai_compatible_api_key
    print(f"API_KEY     = {key[:8]}...{key[-6:]}" if key and len(key) > 14 else "API_KEY     = N/A")
    print()

    if not key:
        print("ERROR: No API key configured")
        return 1

    # Test 1: Simple chat completion
    messages = [
        {"role": "system", "content": "你是一个测试助手。请始终返回有效的JSON对象。"},
        {"role": "user", "content": '返回一个JSON对象：{"status": "ok", "provider": "mimo"}'},
    ]
    print("--- Test 1: Basic chat with json_object ---")
    start = perf_counter()
    try:
        content = await chat(
            messages,
            temperature=0.0,
            max_tokens=128,
            response_format="json_object",
            raise_on_error=True,
        )
        elapsed = perf_counter() - start
        parsed = safe_json_loads(content)
        is_valid = isinstance(parsed, dict)
        print(f"  Result: {'✅ PASS' if is_valid else '❌ FAIL'}")
        print(f"  Time:  {elapsed:.1f}s")
        print(f"  JSON:  {is_valid}")
        if content:
            preview = content.replace("\n", " ")[:120]
            print(f"  Body:  {preview}")
    except Exception as exc:
        elapsed = perf_counter() - start
        print(f"  Result: ❌ ERROR ({exc.__class__.__name__})")
        print(f"  Time:  {elapsed:.1f}s")
        print(f"  Error: {str(exc)[:200]}")

    print()
    print("--- Environment Check Complete ---")
    print(f"PYTHONPATH = {sys.path[0]}")
    print(f"CWD       = {Path.cwd()}")
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))