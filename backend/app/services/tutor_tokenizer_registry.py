"""本地 Tutor tokenizer 供给：为显式配置的 Provider/Model 注册可执行计数器。

Task7 在拿到"经批准的 model-exact tokenizer"之前对所有 Provider HTTP 调用
fail-closed（见 tutor_tokenizer.py）。本模块就是那次部署变更的落点：为本地
SiliconFlow/DeepSeek 运行时注册 tiktoken o200k_base 子词计数器。

边界说明：
- 计费真值永远来自 Provider 返回的 usage（prompt/completion tokens），
  注册计数器只在 dispatch 前用于 grounding 上下文预算（tutor_context_max_tokens）。
- 仅当 TUTOR_PROVIDER/TUTOR_MODEL/TUTOR_TOKENIZER_ID 三者显式配置且
  tokenizer_id 与本模块登记值一致时才物化；否则返回空注册表，维持 fail-closed。
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache

from app.core.config import Settings
from app.services.tutor_tokenizer import TutorTokenizer

TUTOR_TOKENIZER_ID = "o200k_base"


@lru_cache(maxsize=1)
def _load_encoding() -> object | None:
    try:
        import tiktoken

        return tiktoken.get_encoding(TUTOR_TOKENIZER_ID)
    except Exception:
        # 没有可执行计数器 -> 保持 Task7 的 fail-closed 准入闸门。
        return None


def default_tutor_tokenizer_registry(
    settings: Settings,
) -> Mapping[tuple[str, str], TutorTokenizer]:
    if settings.tutor_provider == "none" or not settings.tutor_model:
        return {}
    if settings.tutor_tokenizer_id != TUTOR_TOKENIZER_ID:
        return {}
    encoding = _load_encoding()
    if encoding is None:
        return {}
    return {
        (settings.tutor_provider, settings.tutor_model): TutorTokenizer(
            provider=settings.tutor_provider,
            model=settings.tutor_model,
            tokenizer_id=TUTOR_TOKENIZER_ID,
            count_text=lambda text: len(encoding.encode(text)),
        )
    }
