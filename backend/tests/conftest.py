"""全局测试环境钉子。

backend/.env 会被 get_settings() 读取（os.environ.setdefault）。若不在此钉住
TUTOR_* 环境变量，.env 一旦配置真实 Tutor Provider，走 get_settings() 的测试
（如 API 级 tutor 测试）会触发 ConfiguredTutorProvider 的真实 LLM HTTP 调用。
需要覆盖的用例请显式构造 Settings(...) 并注入测试替身 provider/registry。

get_settings() 是 lru_cache 缓存的：pytest 收集阶段 import test_tutor_api
（→ app.main）时就会以真实环境填一次缓存，此后 env 钉子不生效。因此每个
测试前必须 cache_clear，让 pin 后的 env 真正落到当次 get_settings()。
"""

import pytest

from app.core.config import get_settings


@pytest.fixture(autouse=True)
def _pin_tutor_provider_off(monkeypatch):
    get_settings.cache_clear()
    monkeypatch.setenv("TUTOR_PROVIDER", "none")
    monkeypatch.delenv("TUTOR_MODEL", raising=False)
    monkeypatch.delenv("TUTOR_TOKENIZER_ID", raising=False)
    monkeypatch.delenv("TUTOR_PRICING_VERSION", raising=False)
    monkeypatch.delenv("TUTOR_INPUT_CNY_PER_MILLION_TOKENS", raising=False)
    monkeypatch.delenv("TUTOR_OUTPUT_CNY_PER_MILLION_TOKENS", raising=False)
    # 测试结束后缓存里可能残留 pin 环境下构建的实例；下一个测试的 fixture
    # 会再次 cache_clear，无需在此恢复。
