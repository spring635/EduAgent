import os
from functools import lru_cache
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

from pydantic import BaseModel, Field, field_validator, model_validator

DEFAULT_CORS_ORIGINS = [
    "http://localhost:3000",
    "http://127.0.0.1:3000",
    "http://localhost:5173",
    "http://127.0.0.1:5173",
]

# This value is deliberately rejected in production.  It remains long enough
# for HS256 so local/offline development does not normalize an undersized key.
DEFAULT_SECRET_KEY = "change-me-for-local-development-only"
DEFAULT_OLLAMA_BASE_URL = "http://localhost:11434"
DEFAULT_OLLAMA_MODEL = "deepseek-r1:8b-llama-distill-q4_K_M"
DEFAULT_OLLAMA_API_KEY = "ollama"

DISABLED_LLM_PROVIDERS = {"", "none"}
OPENAI_COMPATIBLE_PROVIDERS = {"openai-compatible", "openai_compatible"}
REAL_LLM_PROVIDERS = {"ollama", *OPENAI_COMPATIBLE_PROVIDERS}
SUPPORTED_LLM_PROVIDERS = {*DISABLED_LLM_PROVIDERS, *REAL_LLM_PROVIDERS}
SUPPORTED_VOICE_PROVIDERS = {"none", "mock", "local_tts"}
SUPPORTED_KNOWLEDGE_RETRIEVAL_MODES = {"keyword", "hybrid"}
SUPPORTED_EMBEDDING_PROVIDERS = {"none", "local_bge"}
SUPPORTED_EMBEDDING_DEVICES = {"cpu", "cuda"}
PROTECTED_APP_ENVS = {"production", "formal", "competition"}

# Values in this set may be supplied through Docker/Kubernetes-style
# ``<NAME>_FILE`` variables. The value is read once and never included in
# normal Settings ``repr`` output or configuration error details.
_FILE_BACKED_SECRET_KEYS = {
    "DATABASE_URL",
    "SECRET_KEY",
    "LLM_API_KEY",
    "OLLAMA_API_KEY",
    "OPENAI_COMPATIBLE_API_KEY",
    "AUDIT_API_KEY",
    "KOKORO_TTS_INTERNAL_TOKEN",
    "GENERATION_WORKER_HEALTH_TOKEN",
    "FORMAL_V2_RECEIPT_SIGNING_KEY",
    "FORMAL_V2_EXECUTION_TICKET_SECRET",
    "FORMAL_PROVIDER_SESSION_TICKET_SECRET",
}


def _load_env_file() -> None:
    env_path = Path(__file__).resolve().parents[2] / ".env"
    if not env_path.exists():
        return

    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue

        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip().strip("\"'")
        os.environ.setdefault(key, value)


def _read_secret_file(*, key: str, path_value: str) -> str:
    """Read a mounted secret without exposing its contents in failures."""

    try:
        value = Path(path_value).read_text(encoding="utf-8-sig").strip()
    except OSError as exc:
        raise ValueError(f"{key}_FILE cannot be read") from exc
    if not value:
        raise ValueError(f"{key}_FILE is empty")
    return value


def _env_value(key: str, default: str = "") -> str:
    """Resolve an approved ``KEY_FILE`` before its plaintext sibling."""

    if key not in _FILE_BACKED_SECRET_KEYS:
        return os.getenv(key, default)
    file_value = os.getenv(f"{key}_FILE", "").strip()
    if file_value:
        return _read_secret_file(key=key, path_value=file_value)
    return os.getenv(key, default)


def _configured_secret_file(key: str) -> bool:
    return bool(os.getenv(f"{key}_FILE", "").strip())


class Settings(BaseModel):
    app_name: str = "zhixuegongfang"
    app_env: str = "development"
    api_v1_prefix: str = "/api/v1"
    cors_origins: list[str] = Field(default_factory=lambda: DEFAULT_CORS_ORIGINS.copy())
    database_url: str = Field(default="sqlite:///./zhixue.db", repr=False)
    secret_key: str = Field(default=DEFAULT_SECRET_KEY, repr=False)
    access_token_expire_minutes: int = 120
    llm_provider: str = "none"
    llm_base_url: str = ""
    llm_api_key: str = Field(default="", repr=False)
    llm_model: str = ""
    ollama_base_url: str = DEFAULT_OLLAMA_BASE_URL
    ollama_model: str = DEFAULT_OLLAMA_MODEL
    ollama_api_key: str = Field(default=DEFAULT_OLLAMA_API_KEY, repr=False)
    openai_compatible_base_url: str = ""
    openai_compatible_api_key: str = Field(default="", repr=False)
    openai_compatible_model: str = ""
    llm_timeout_seconds: int = Field(default=180, gt=0)
    llm_max_tokens: int = Field(default=4096, gt=0)
    llm_temperature: float = Field(default=0.1, ge=0)
    llm_num_ctx: int = Field(default=4096, gt=0)
    llm_stream: bool = False
    llm_max_attempts: int = Field(default=3, ge=1, le=10)
    llm_retry_base_seconds: float = Field(default=1.0, ge=0, le=60)
    llm_retry_max_seconds: float = Field(default=8.0, ge=0, le=120)
    llm_retry_after_max_seconds: float = Field(default=10.0, ge=0, le=120)
    llm_retry_jitter_seconds: float = Field(default=0.25, ge=0, le=10)
    llm_task_max_provider_requests: int = Field(default=48, ge=1, le=1000)
    llm_task_max_seconds: int = Field(default=1200, ge=1, le=86400)
    llm_task_max_model_repairs: int = Field(default=6, ge=0, le=100)
    # Competition-local is deliberately a non-formal, localhost-only
    # execution profile.  Its aggregate limits are fixed by the competition
    # runner and cannot silently expand through an environment default.
    competition_demo_budget_cny_micros: int = Field(default=30_000_000, ge=1)
    competition_demo_max_physical_dispatches: int = Field(default=72, ge=1, le=500)
    competition_demo_pricing_version: str = ""
    competition_demo_input_cny_micros_per_million_tokens: int | None = Field(
        default=None, ge=1
    )
    competition_demo_output_cny_micros_per_million_tokens: int | None = Field(
        default=None, ge=1
    )
    # Formal Provider receipts price only complete, provider-reported token
    # usage.  Rates are integer CNY micros per million tokens so formal budget
    # arithmetic never depends on floating point rounding.
    formal_generation_pricing_version: str = ""
    formal_generation_input_cny_micros_per_million_tokens: int | None = Field(
        default=None, ge=1
    )
    formal_generation_output_cny_micros_per_million_tokens: int | None = Field(
        default=None, ge=1
    )
    generation_worker_enabled: bool = True
    generation_worker_lease_seconds: int = Field(default=60, ge=5, le=3600)
    generation_worker_heartbeat_seconds: int = Field(default=15, ge=1, le=600)
    generation_worker_poll_seconds: float = Field(default=2.0, ge=0.1, le=60)
    generation_worker_max_recoveries: int = Field(default=3, ge=0, le=20)
    generation_worker_external: bool = False
    generation_worker_health_url: str = ""
    generation_worker_health_token: str = Field(default="", repr=False)
    formal_v2_receipt_signing_key: str = Field(default="", repr=False)
    formal_v2_receipt_public_key: str = ""
    # Independent HMAC secret for the one-time v2 private-holdout execution
    # capability. It is deliberately distinct from both the Ed25519 receipt
    # signing seed and the Provider acceptance-session ticket secret.
    formal_v2_execution_ticket_secret: str = Field(default="", repr=False)
    # Domain-separated HMAC secret for one-time Provider acceptance-session
    # tickets. It must never be reused as the v2 Ed25519 signing seed.
    formal_provider_session_ticket_secret: str = Field(default="", repr=False)
    generation_task_deadline_seconds: int = Field(default=1200, ge=1, le=86400)
    llm_structured_max_local_repairs: int = Field(default=1, ge=0, le=5)
    llm_structured_max_model_repairs: int = Field(default=1, ge=0, le=5)
    planning_diagnostic_observability_allowed: bool = False
    knowledge_retrieval_mode: str = "keyword"
    # Runtime knowledge authority defaults preserve the historical RAG demo.
    # A non-formal caller can select a distinct, scoped authority without
    # changing global constants or relying on a filesystem path as identity.
    knowledge_base_id: str = "eduagent-rag-demo"
    knowledge_data_scope: str = "formal"
    knowledge_index_key: str = "canonical-keyword"
    embedding_provider: str = "none"
    embedding_model_path: str = ""
    embedding_device: str = "cpu"
    retrieval_allow_keyword_fallback: bool = False
    enable_rag_demo_seed: bool = False
    rag_demo_seed_beginner_username: str = ""
    rag_demo_seed_backend_developer_username: str = ""
    rag_demo_seed_knowledge_operator_username: str = ""
    rag_demo_seed_password: str = ""
    tutor_provider: str = "none"
    tutor_model: str = ""
    tutor_tokenizer_id: str = ""
    tutor_pricing_version: str = ""
    tutor_input_cny_per_million_tokens: int | None = Field(default=None, ge=0)
    tutor_output_cny_per_million_tokens: int | None = Field(default=None, ge=0)
    tutor_question_max_chars: int = Field(default=2000, ge=1, le=10000)
    tutor_context_max_tokens: int = Field(default=3072, ge=1, le=32768)
    tutor_answer_max_tokens: int = Field(default=768, ge=1, le=4096)
    tutor_request_lease_seconds: int = Field(default=210, ge=1, le=3600)
    tutor_dispatch_lease_seconds: int = Field(default=75, ge=1, le=3600)
    tutor_timeout_seconds: int = Field(default=60, ge=1, le=600)
    tutor_user_concurrent_dispatches: int = Field(default=1, ge=1, le=1)
    tutor_user_requests_per_minute: int = Field(default=6, ge=1, le=100)
    tutor_user_requests_per_day: int = Field(default=60, ge=1, le=10000)
    tutor_session_max_dispatches: int = Field(default=20, ge=1, le=1000)
    tutor_session_max_effective_tokens: int = Field(default=80000, ge=1)
    tutor_session_max_cost_micros: int = Field(default=500000, ge=0)
    # Audit (review) provider group -- independent of generation LLM (D6).
    # Mirrors the tutor_* pattern; consumed via settings.model_copy + get_llm_client.
    audit_provider: str = "none"
    audit_model: str = ""
    audit_base_url: str = ""
    audit_api_key: str = Field(default="", repr=False)
    audit_max_tokens: int = Field(default=4096, ge=1, le=32768)
    audit_num_ctx: int = Field(default=65536, ge=1, le=200000)
    audit_temperature: float = Field(default=0.1, ge=0, le=2)
    audit_timeout_seconds: int = Field(default=180, ge=1, le=3600)
    voice_provider: str = "mock"

    # Stage 14A export pilot toggles (default OFF; never affect the main chain)
    export_pptx_enabled: bool = False
    export_offline_enabled: bool = False
    export_artifact_ttl_days: int = Field(default=30, ge=1, le=365)
    artifact_storage_root: str = ""
    artifact_reaper_interval_seconds: int = Field(default=86400, ge=60, le=604800)

    # Stage 14B TTS pilot toggles (Kokoro local backend; default OFF)
    tts_enabled: bool = False
    tts_provider: str = "none"  # none / mock / local_tts / siliconflow / mimo
    kokoro_python_path: str = ""  # .tts_venv python executable (Python 3.12)
    kokoro_model_dir: str = ""  # HF cache dir for pre-downloaded weights
    kokoro_model_revision: str = ""  # exact locally provisioned revision
    kokoro_model_manifest_sha256: str = ""  # hash of immutable local manifest
    kokoro_voice: str = "zf_xiaobei"
    kokoro_tts_url: str = "http://tts:8088"
    kokoro_tts_internal_token: str = Field(default="", repr=False)
    kokoro_tts_timeout_seconds: int = Field(default=180, ge=5, le=1200)
    # Decision G: SiliconFlow cloud TTS (MiMo-V2.5-TTS) for immersive pages.
    siliconflow_tts_api_key: str = Field(default="", repr=False)
    siliconflow_tts_base_url: str = "https://api.siliconflow.cn"
    siliconflow_tts_model: str = "MiMo-V2.5-TTS"
    siliconflow_tts_voice: str = ""
    siliconflow_tts_timeout_seconds: int = Field(default=120, ge=5, le=600)
    # MiMo 开放平台 TTS (MiMo-V2.5-TTS) — Chat Completions 格式 + base64 音频
    mimo_tts_api_key: str = Field(default="", repr=False)
    mimo_tts_base_url: str = "https://api.xiaomimimo.com"
    mimo_tts_model: str = "mimo-v2.5-tts"
    mimo_tts_voice: str = "mimo_default"
    mimo_tts_timeout_seconds: int = Field(default=120, ge=5, le=600)
    tts_artifact_ttl_days: int = Field(default=30, ge=1, le=365)
    tts_max_chars_per_call: int = Field(default=2000, ge=100, le=20000)
    # Stage 14B intentionally synthesizes exactly one bound Scene Action per
    # request.  This eliminates partial multi-file batches and keeps consent,
    # quota and deletion facts one-to-one with an artifact.
    tts_max_actions_per_request: int = Field(default=1, ge=1, le=1)
    tts_max_chars_per_request: int = Field(default=2000, ge=100, le=20000)
    tts_cli_timeout_seconds: int = Field(default=180, ge=10, le=1200)

    # Stage 14C PBL/STORM pilot toggles (default OFF)
    pbl_enabled: bool = False
    storm_enabled: bool = False
    storm_max_rounds: int = Field(default=3, ge=1, le=5)
    storm_viewpoints: int = Field(default=4, ge=2, le=6)
    pbl_max_submissions_per_session: int = Field(default=10, ge=1, le=50)

    @field_validator("api_v1_prefix")
    @classmethod
    def normalize_api_prefix(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized.startswith("/"):
            normalized = f"/{normalized}"
        return normalized.rstrip("/") or "/"

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: Any) -> list[str]:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value

    @field_validator("llm_provider")
    @classmethod
    def normalize_llm_provider(cls, value: str) -> str:
        return value.strip().lower() or "none"

    @field_validator("tutor_provider")
    @classmethod
    def normalize_tutor_provider(cls, value: str) -> str:
        return value.strip().lower() or "none"

    @field_validator("audit_provider")
    @classmethod
    def normalize_audit_provider(cls, value: str) -> str:
        return value.strip().lower() or "none"

    @field_validator("voice_provider")
    @classmethod
    def normalize_voice_provider(cls, value: str) -> str:
        return value.strip().lower() or "mock"

    @field_validator("knowledge_retrieval_mode")
    @classmethod
    def normalize_knowledge_retrieval_mode(cls, value: str) -> str:
        return value.strip().lower() or "keyword"

    @field_validator("knowledge_base_id", "knowledge_index_key")
    @classmethod
    def normalize_knowledge_runtime_identity(cls, value: str) -> str:
        normalized = value.strip()
        if not normalized:
            raise ValueError("knowledge runtime identity must not be empty")
        return normalized

    @field_validator("knowledge_data_scope")
    @classmethod
    def normalize_knowledge_data_scope(cls, value: str) -> str:
        normalized = value.strip().lower()
        if normalized not in {"formal", "demo", "test"}:
            raise ValueError("KNOWLEDGE_DATA_SCOPE must be one of: formal, demo, test")
        return normalized

    @field_validator("embedding_provider")
    @classmethod
    def normalize_embedding_provider(cls, value: str) -> str:
        return value.strip().lower() or "none"

    @field_validator("embedding_device")
    @classmethod
    def normalize_embedding_device(cls, value: str) -> str:
        return value.strip().lower() or "cpu"

    @field_validator(
        "llm_base_url",
        "ollama_base_url",
        "openai_compatible_base_url",
    )
    @classmethod
    def normalize_llm_base_url(cls, value: str) -> str:
        return value.strip().rstrip("/")

    @model_validator(mode="after")
    def validate_settings(self) -> "Settings":
        app_env = self.app_env.strip().lower()
        if self.app_env.strip().lower() in PROTECTED_APP_ENVS:
            if self.secret_key == DEFAULT_SECRET_KEY:
                raise ValueError("SECRET_KEY must be changed in production")
            if len(self.secret_key.encode("utf-8")) < 32:
                raise ValueError("SECRET_KEY must be at least 32 bytes in production")
        if self.llm_provider not in SUPPORTED_LLM_PROVIDERS:
            raise ValueError(
                "LLM_PROVIDER must be one of: none, ollama, "
                "openai_compatible, openai-compatible"
            )
        if (
            self.app_env.strip().lower() in PROTECTED_APP_ENVS
            and self.llm_provider in REAL_LLM_PROVIDERS
            and (
                not self.formal_generation_pricing_version.strip()
                or self.formal_generation_input_cny_micros_per_million_tokens
                is None
                or self.formal_generation_output_cny_micros_per_million_tokens
                is None
            )
        ):
            raise ValueError("formal Provider pricing configuration is required")
        if self.voice_provider not in SUPPORTED_VOICE_PROVIDERS:
            raise ValueError("VOICE_PROVIDER must be one of: none, mock, local_tts")
        if self.tutor_provider not in SUPPORTED_LLM_PROVIDERS:
            raise ValueError(
                "TUTOR_PROVIDER must be one of: none, ollama, "
                "openai_compatible, openai-compatible"
            )
        if self.audit_provider not in SUPPORTED_LLM_PROVIDERS:
            raise ValueError(
                "AUDIT_PROVIDER must be one of: none, ollama, "
                "openai_compatible, openai-compatible"
            )
        if self.knowledge_retrieval_mode not in SUPPORTED_KNOWLEDGE_RETRIEVAL_MODES:
            raise ValueError(
                "KNOWLEDGE_RETRIEVAL_MODE must be one of: keyword, hybrid"
            )
        if self.embedding_provider not in SUPPORTED_EMBEDDING_PROVIDERS:
            raise ValueError(
                "EMBEDDING_PROVIDER must be one of: none, local_bge"
            )
        if self.embedding_device not in SUPPORTED_EMBEDDING_DEVICES:
            raise ValueError("EMBEDDING_DEVICE must be one of: cpu, cuda")
        if (
            self.knowledge_retrieval_mode == "hybrid"
            and self.embedding_provider != "local_bge"
        ):
            raise ValueError(
                "EMBEDDING_PROVIDER must be local_bge when "
                "KNOWLEDGE_RETRIEVAL_MODE=hybrid"
            )
        if (
            self.knowledge_retrieval_mode == "hybrid"
            and not self.embedding_model_path.strip()
        ):
            raise ValueError(
                "EMBEDDING_MODEL_PATH is required when "
                "KNOWLEDGE_RETRIEVAL_MODE=hybrid"
            )
        if (
            self.generation_worker_heartbeat_seconds
            >= self.generation_worker_lease_seconds
        ):
            raise ValueError(
                "GENERATION_WORKER_HEARTBEAT_SECONDS must be less than "
                "GENERATION_WORKER_LEASE_SECONDS"
            )
        if self.tts_provider not in {"none", "mock", "local_tts", "siliconflow", "mimo"}:
            raise ValueError(
                "TTS_PROVIDER must be one of: none, mock, local_tts, siliconflow, mimo"
            )
        if self.tts_provider == "siliconflow" and not self.siliconflow_tts_api_key:
            raise ValueError(
                "SILICONFLOW_TTS_API_KEY is required when TTS_PROVIDER=siliconflow"
            )
        if self.tts_provider == "mimo" and not self.mimo_tts_api_key:
            raise ValueError(
                "MIMO_TTS_API_KEY is required when TTS_PROVIDER=mimo"
            )
        if self.generation_worker_external and not self.generation_worker_health_url.strip():
            raise ValueError(
                "GENERATION_WORKER_HEALTH_URL is required when "
                "GENERATION_WORKER_EXTERNAL=true"
            )
        if app_env == "competition_local":
            _validate_competition_local_settings(self)
        return self

    @property
    def llm_enabled(self) -> bool:
        return self.llm_provider in REAL_LLM_PROVIDERS


def _validate_competition_local_settings(settings: Settings) -> None:
    """Lock the local competition profile away from formal/runtime defaults.

    This is intentionally separate from the protected formal-environment
    validation: it permits an offline `LLM_PROVIDER=none` preflight, but any
    later live runner must still validate its OpenAI-compatible key file and
    pricing before it dispatches.
    """

    required = (
        (
            settings.knowledge_retrieval_mode == "keyword",
            "competition_local_keyword_required",
        ),
        (
            settings.knowledge_base_id == "eduagent-competition-rag-demo",
            "competition_local_knowledge_base_required",
        ),
        (
            settings.knowledge_data_scope == "demo",
            "competition_local_knowledge_scope_required",
        ),
        (
            settings.knowledge_index_key == "competition-keyword-v1",
            "competition_local_knowledge_index_required",
        ),
        (
            settings.embedding_provider == "none",
            "competition_local_embedding_disabled",
        ),
        (
            settings.tts_enabled is False and settings.tts_provider == "none",
            "competition_local_tts_disabled",
        ),
        (
            settings.voice_provider == "none",
            "competition_local_voice_disabled",
        ),
        (
            settings.tutor_provider == "none",
            "competition_local_tutor_disabled",
        ),
        (
            settings.llm_max_attempts == 1,
            "competition_local_retries_forbidden",
        ),
        (
            settings.llm_task_max_model_repairs == 6,
            "competition_local_task_model_repair_limit_invalid",
        ),
        (
            settings.llm_structured_max_model_repairs == 0,
            "competition_local_model_repairs_forbidden",
        ),
        (
            settings.llm_structured_max_local_repairs == 1,
            "competition_local_local_repair_limit_invalid",
        ),
        (
            settings.llm_task_max_provider_requests == 24,
            "competition_local_task_dispatch_limit_invalid",
        ),
        (
            settings.competition_demo_budget_cny_micros == 30_000_000,
            "competition_local_budget_limit_invalid",
        ),
        (
            settings.competition_demo_max_physical_dispatches == 72,
            "competition_local_dispatch_limit_invalid",
        ),
    )
    for condition, reason in required:
        if not condition:
            raise ValueError(reason)


@lru_cache
def get_settings() -> Settings:
    _load_env_file()
    llm_provider = os.getenv("LLM_PROVIDER", "none").strip().lower() or "none"
    voice_provider = os.getenv("VOICE_PROVIDER", "mock").strip().lower() or "mock"
    llm_base_url, llm_api_key, llm_model = _resolve_llm_provider_config(llm_provider)
    ollama_base_url = _env_first(
        "OLLAMA_BASE_URL",
        default=DEFAULT_OLLAMA_BASE_URL,
    )
    ollama_model = _env_first(
        "OLLAMA_MODEL",
        "LLM_MODEL",
        default=DEFAULT_OLLAMA_MODEL,
    )
    ollama_api_key = _env_first(
        "OLLAMA_API_KEY",
        "LLM_API_KEY",
        default=DEFAULT_OLLAMA_API_KEY,
    )
    openai_compatible_base_url = _env_first(
        "OPENAI_COMPATIBLE_BASE_URL",
        "LLM_BASE_URL",
    )
    openai_compatible_api_key = _env_first(
        "OPENAI_COMPATIBLE_API_KEY",
        "LLM_API_KEY",
    )
    openai_compatible_model = _env_first(
        "OPENAI_COMPATIBLE_MODEL",
        "LLM_MODEL",
    )

    settings = Settings(
        app_name=os.getenv("APP_NAME", "zhixuegongfang"),
        app_env=os.getenv("APP_ENV", "development"),
        api_v1_prefix=os.getenv("API_V1_PREFIX", "/api/v1"),
        cors_origins=os.getenv("CORS_ORIGINS", ",".join(DEFAULT_CORS_ORIGINS)),
        database_url=_env_value("DATABASE_URL", "sqlite:///./zhixue.db"),
        secret_key=_env_value("SECRET_KEY", DEFAULT_SECRET_KEY),
        access_token_expire_minutes=os.getenv("ACCESS_TOKEN_EXPIRE_MINUTES", "120"),
        llm_provider=llm_provider,
        llm_base_url=llm_base_url,
        llm_api_key=llm_api_key,
        llm_model=llm_model,
        ollama_base_url=ollama_base_url,
        ollama_model=ollama_model,
        ollama_api_key=ollama_api_key,
        openai_compatible_base_url=openai_compatible_base_url,
        openai_compatible_api_key=openai_compatible_api_key,
        openai_compatible_model=openai_compatible_model,
        llm_timeout_seconds=_env_first("LLM_TIMEOUT", "LLM_TIMEOUT_SECONDS", default="180"),
        llm_max_tokens=os.getenv("LLM_MAX_TOKENS", "4096"),
        llm_temperature=os.getenv("LLM_TEMPERATURE", "0.1"),
        llm_num_ctx=os.getenv("LLM_NUM_CTX", "4096"),
        llm_stream=os.getenv("LLM_STREAM", "false"),
        llm_max_attempts=os.getenv("LLM_MAX_ATTEMPTS", "3"),
        llm_retry_base_seconds=os.getenv("LLM_RETRY_BASE_SECONDS", "1"),
        llm_retry_max_seconds=os.getenv("LLM_RETRY_MAX_SECONDS", "8"),
        llm_retry_after_max_seconds=os.getenv(
            "LLM_RETRY_AFTER_MAX_SECONDS", "10"
        ),
        llm_retry_jitter_seconds=os.getenv("LLM_RETRY_JITTER_SECONDS", "0.25"),
        llm_task_max_provider_requests=os.getenv(
            "LLM_TASK_MAX_PROVIDER_REQUESTS", "48"
        ),
        llm_task_max_seconds=os.getenv("LLM_TASK_MAX_SECONDS", "1200"),
        llm_task_max_model_repairs=os.getenv("LLM_TASK_MAX_MODEL_REPAIRS", "6"),
        competition_demo_budget_cny_micros=os.getenv(
            "COMPETITION_DEMO_BUDGET_CNY_MICROS", "30000000"
        ),
        competition_demo_max_physical_dispatches=os.getenv(
            "COMPETITION_DEMO_MAX_PHYSICAL_DISPATCHES", "72"
        ),
        competition_demo_pricing_version=os.getenv(
            "COMPETITION_DEMO_PRICING_VERSION", ""
        ),
        competition_demo_input_cny_micros_per_million_tokens=os.getenv(
            "COMPETITION_DEMO_INPUT_CNY_MICROS_PER_MILLION_TOKENS"
        )
        or None,
        competition_demo_output_cny_micros_per_million_tokens=os.getenv(
            "COMPETITION_DEMO_OUTPUT_CNY_MICROS_PER_MILLION_TOKENS"
        )
        or None,
        formal_generation_pricing_version=os.getenv(
            "FORMAL_GENERATION_PRICING_VERSION", ""
        ),
        formal_generation_input_cny_micros_per_million_tokens=os.getenv(
            "FORMAL_GENERATION_INPUT_CNY_MICROS_PER_MILLION_TOKENS"
        )
        or None,
        formal_generation_output_cny_micros_per_million_tokens=os.getenv(
            "FORMAL_GENERATION_OUTPUT_CNY_MICROS_PER_MILLION_TOKENS"
        )
        or None,
        generation_worker_enabled=os.getenv(
            "GENERATION_WORKER_ENABLED",
            "true",
        ),
        generation_worker_lease_seconds=os.getenv(
            "GENERATION_WORKER_LEASE_SECONDS",
            "60",
        ),
        generation_worker_heartbeat_seconds=os.getenv(
            "GENERATION_WORKER_HEARTBEAT_SECONDS",
            "15",
        ),
        generation_worker_poll_seconds=os.getenv(
            "GENERATION_WORKER_POLL_SECONDS",
            "2",
        ),
        generation_worker_max_recoveries=os.getenv(
            "GENERATION_WORKER_MAX_RECOVERIES",
            "3",
        ),
        generation_worker_external=os.getenv("GENERATION_WORKER_EXTERNAL", "false"),
        generation_worker_health_url=os.getenv("GENERATION_WORKER_HEALTH_URL", ""),
        generation_worker_health_token=_env_value(
            "GENERATION_WORKER_HEALTH_TOKEN"
        ),
        formal_v2_receipt_signing_key=_env_value("FORMAL_V2_RECEIPT_SIGNING_KEY"),
        formal_v2_receipt_public_key=os.getenv("FORMAL_V2_RECEIPT_PUBLIC_KEY", ""),
        formal_v2_execution_ticket_secret=_env_value(
            "FORMAL_V2_EXECUTION_TICKET_SECRET"
        ),
        formal_provider_session_ticket_secret=_env_value(
            "FORMAL_PROVIDER_SESSION_TICKET_SECRET"
        ),
        generation_task_deadline_seconds=os.getenv(
            "GENERATION_TASK_DEADLINE_SECONDS",
            os.getenv("LLM_TASK_MAX_SECONDS", "1200"),
        ),
        llm_structured_max_local_repairs=os.getenv(
            "LLM_STRUCTURED_MAX_LOCAL_REPAIRS", "1"
        ),
        llm_structured_max_model_repairs=os.getenv(
            "LLM_STRUCTURED_MAX_MODEL_REPAIRS", "1"
        ),
        planning_diagnostic_observability_allowed=os.getenv(
            "PLANNING_DIAGNOSTIC_OBSERVABILITY_ALLOWED",
            "false",
        ),
        knowledge_retrieval_mode=os.getenv(
            "KNOWLEDGE_RETRIEVAL_MODE", "keyword"
        ),
        knowledge_base_id=os.getenv("KNOWLEDGE_BASE_ID", "eduagent-rag-demo"),
        knowledge_data_scope=os.getenv("KNOWLEDGE_DATA_SCOPE", "formal"),
        knowledge_index_key=os.getenv("KNOWLEDGE_INDEX_KEY", "canonical-keyword"),
        embedding_provider=os.getenv("EMBEDDING_PROVIDER", "none"),
        embedding_model_path=os.getenv("EMBEDDING_MODEL_PATH", ""),
        embedding_device=os.getenv("EMBEDDING_DEVICE", "cpu"),
        retrieval_allow_keyword_fallback=os.getenv(
            "RETRIEVAL_ALLOW_KEYWORD_FALLBACK", "false"
        ),
        enable_rag_demo_seed=os.getenv("ENABLE_RAG_DEMO_SEED", "false"),
        rag_demo_seed_beginner_username=os.getenv(
            "RAG_DEMO_SEED_BEGINNER_USERNAME", ""
        ),
        rag_demo_seed_backend_developer_username=os.getenv(
            "RAG_DEMO_SEED_BACKEND_DEVELOPER_USERNAME", ""
        ),
        rag_demo_seed_knowledge_operator_username=os.getenv(
            "RAG_DEMO_SEED_KNOWLEDGE_OPERATOR_USERNAME", ""
        ),
        rag_demo_seed_password=os.getenv("RAG_DEMO_SEED_PASSWORD", ""),
        tutor_provider=os.getenv("TUTOR_PROVIDER", "none"),
        tutor_model=os.getenv("TUTOR_MODEL", ""),
        tutor_tokenizer_id=os.getenv("TUTOR_TOKENIZER_ID", ""),
        tutor_pricing_version=os.getenv("TUTOR_PRICING_VERSION", ""),
        tutor_input_cny_per_million_tokens=os.getenv(
            "TUTOR_INPUT_CNY_PER_MILLION_TOKENS"
        ) or None,
        tutor_output_cny_per_million_tokens=os.getenv(
            "TUTOR_OUTPUT_CNY_PER_MILLION_TOKENS"
        ) or None,
        tutor_question_max_chars=os.getenv("TUTOR_QUESTION_MAX_CHARS", "2000"),
        tutor_context_max_tokens=os.getenv("TUTOR_CONTEXT_MAX_TOKENS", "3072"),
        tutor_answer_max_tokens=os.getenv("TUTOR_ANSWER_MAX_TOKENS", "768"),
        tutor_request_lease_seconds=os.getenv("TUTOR_REQUEST_LEASE_SECONDS", "210"),
        tutor_dispatch_lease_seconds=os.getenv("TUTOR_DISPATCH_LEASE_SECONDS", "75"),
        tutor_timeout_seconds=os.getenv("TUTOR_TIMEOUT_SECONDS", "60"),
        tutor_user_concurrent_dispatches=os.getenv(
            "TUTOR_USER_CONCURRENT_DISPATCHES", "1"
        ),
        tutor_user_requests_per_minute=os.getenv(
            "TUTOR_USER_REQUESTS_PER_MINUTE", "6"
        ),
        tutor_user_requests_per_day=os.getenv("TUTOR_USER_REQUESTS_PER_DAY", "60"),
        tutor_session_max_dispatches=os.getenv("TUTOR_SESSION_MAX_DISPATCHES", "20"),
        tutor_session_max_effective_tokens=os.getenv(
            "TUTOR_SESSION_MAX_EFFECTIVE_TOKENS", "80000"
        ),
        tutor_session_max_cost_micros=os.getenv(
            "TUTOR_SESSION_MAX_COST_MICROS", "500000"
        ),
        audit_provider=os.getenv("AUDIT_PROVIDER", "none"),
        audit_model=os.getenv("AUDIT_MODEL", ""),
        audit_base_url=os.getenv("AUDIT_BASE_URL", ""),
        audit_api_key=_env_value("AUDIT_API_KEY"),
        audit_max_tokens=os.getenv("AUDIT_MAX_TOKENS", "4096"),
        audit_num_ctx=os.getenv("AUDIT_NUM_CTX", "65536"),
        audit_temperature=os.getenv("AUDIT_TEMPERATURE", "0.1"),
        audit_timeout_seconds=os.getenv("AUDIT_TIMEOUT_SECONDS", "180"),
        voice_provider=voice_provider,
        export_pptx_enabled=os.getenv("EXPORT_PPTX_ENABLED", "false"),
        export_offline_enabled=os.getenv("EXPORT_OFFLINE_ENABLED", "false"),
        export_artifact_ttl_days=os.getenv("EXPORT_ARTIFACT_TTL_DAYS", "30"),
        artifact_storage_root=os.getenv("ARTIFACT_STORAGE_ROOT", ""),
        artifact_reaper_interval_seconds=os.getenv(
            "ARTIFACT_REAPER_INTERVAL_SECONDS", "86400"
        ),
        tts_enabled=os.getenv("TTS_ENABLED", "false"),
        tts_provider=os.getenv("TTS_PROVIDER", "none"),
        kokoro_python_path=os.getenv("KOKORO_PYTHON_PATH", ""),
        kokoro_model_dir=os.getenv("KOKORO_MODEL_DIR", ""),
        kokoro_model_revision=os.getenv("KOKORO_MODEL_REVISION", ""),
        kokoro_model_manifest_sha256=os.getenv("KOKORO_MODEL_MANIFEST_SHA256", ""),
        kokoro_voice=os.getenv("KOKORO_VOICE", "zf_xiaobei"),
        kokoro_tts_url=os.getenv("KOKORO_TTS_URL", "http://tts:8088"),
        kokoro_tts_internal_token=_env_value("KOKORO_TTS_INTERNAL_TOKEN"),
        kokoro_tts_timeout_seconds=os.getenv("KOKORO_TTS_TIMEOUT_SECONDS", "180"),
        siliconflow_tts_api_key=_env_value("SILICONFLOW_TTS_API_KEY"),
        siliconflow_tts_base_url=(
            os.getenv("SILICONFLOW_TTS_BASE_URL", "https://api.siliconflow.cn").strip()
            or "https://api.siliconflow.cn"
        ),
        siliconflow_tts_model=os.getenv("SILICONFLOW_TTS_MODEL", "MiMo-V2.5-TTS"),
        siliconflow_tts_voice=os.getenv("SILICONFLOW_TTS_VOICE", ""),
        siliconflow_tts_timeout_seconds=os.getenv(
            "SILICONFLOW_TTS_TIMEOUT_SECONDS", "120"
        ),
        mimo_tts_api_key=_env_value("MIMO_TTS_API_KEY"),
        mimo_tts_base_url=(
            os.getenv("MIMO_TTS_BASE_URL", "https://api.xiaomimimo.com").strip()
            or "https://api.xiaomimimo.com"
        ),
        mimo_tts_model=os.getenv("MIMO_TTS_MODEL", "mimo-v2.5-tts"),
        mimo_tts_voice=os.getenv("MIMO_TTS_VOICE", "mimo_default"),
        mimo_tts_timeout_seconds=os.getenv(
            "MIMO_TTS_TIMEOUT_SECONDS", "120"
        ),
        tts_artifact_ttl_days=os.getenv("TTS_ARTIFACT_TTL_DAYS", "30"),
        tts_max_chars_per_call=os.getenv("TTS_MAX_CHARS_PER_CALL", "2000"),
        tts_max_actions_per_request=os.getenv("TTS_MAX_ACTIONS_PER_REQUEST", "1"),
        tts_max_chars_per_request=os.getenv("TTS_MAX_CHARS_PER_REQUEST", "2000"),
        tts_cli_timeout_seconds=os.getenv("TTS_CLI_TIMEOUT_SECONDS", "180"),
        pbl_enabled=os.getenv("PBL_ENABLED", "false"),
        storm_enabled=os.getenv("STORM_ENABLED", "false"),
        storm_max_rounds=os.getenv("STORM_MAX_ROUNDS", "3"),
        storm_viewpoints=os.getenv("STORM_VIEWPOINTS", "4"),
        pbl_max_submissions_per_session=os.getenv(
            "PBL_MAX_SUBMISSIONS_PER_SESSION", "10"
        ),
    )
    _validate_protected_secret_file_configuration(settings)
    return settings


def _resolve_llm_provider_config(provider: str) -> tuple[str, str, str]:
    if provider == "ollama":
        return (
            _openai_compatible_base_url(
                _env_first(
                    "OLLAMA_BASE_URL",
                    "LLM_BASE_URL",
                    default=DEFAULT_OLLAMA_BASE_URL,
                )
            ),
            _env_first("OLLAMA_API_KEY", "LLM_API_KEY", default=DEFAULT_OLLAMA_API_KEY),
            _env_first("OLLAMA_MODEL", "LLM_MODEL", default=DEFAULT_OLLAMA_MODEL),
        )

    if provider in OPENAI_COMPATIBLE_PROVIDERS:
        return (
            _openai_compatible_base_url(
                _env_first("OPENAI_COMPATIBLE_BASE_URL", "LLM_BASE_URL")
            ),
            _env_first("OPENAI_COMPATIBLE_API_KEY", "LLM_API_KEY"),
            _env_first("OPENAI_COMPATIBLE_MODEL", "LLM_MODEL"),
        )

    return (
        _env_value("LLM_BASE_URL", ""),
        _env_value("LLM_API_KEY", ""),
        _env_value("LLM_MODEL", ""),
    )


def _env_first(*keys: str, default: str = "") -> str:
    for key in keys:
        value = _env_value(key)
        if value is not None and value.strip():
            return value.strip()
    return default


def _validate_protected_secret_file_configuration(settings: Settings) -> None:
    """Reject plaintext sensitive configuration in formal process startup.

    Direct ``Settings(...)`` construction remains available for isolated unit
    tests. The process-level factory, used by API/worker/container startup,
    is deliberately stricter and only accepts mounted secret files.
    """

    if settings.app_env.strip().lower() not in PROTECTED_APP_ENVS:
        return

    required = {
        "DATABASE_URL",
        "SECRET_KEY",
        "FORMAL_V2_RECEIPT_SIGNING_KEY",
        "FORMAL_V2_EXECUTION_TICKET_SECRET",
        "FORMAL_PROVIDER_SESSION_TICKET_SECRET",
    }
    if settings.llm_provider == "ollama":
        required.add("OLLAMA_API_KEY")
    elif settings.llm_provider in OPENAI_COMPATIBLE_PROVIDERS:
        required.add("OPENAI_COMPATIBLE_API_KEY")
    if settings.tts_enabled and settings.tts_provider == "local_tts":
        required.add("KOKORO_TTS_INTERNAL_TOKEN")
    if settings.tts_enabled and settings.tts_provider == "siliconflow":
        required.add("SILICONFLOW_TTS_API_KEY")
    if settings.tts_enabled and settings.tts_provider == "mimo":
        required.add("MIMO_TTS_API_KEY")
    if settings.generation_worker_external:
        required.add("GENERATION_WORKER_HEALTH_TOKEN")

    missing = sorted(key for key in required if not _configured_secret_file(key))
    if missing:
        raise ValueError("Docker secret file required for: " + ", ".join(missing))
    if not settings.database_url.startswith("postgresql+"):
        raise ValueError("formal deployment requires a PostgreSQL DATABASE_URL_FILE")
    if settings.artifact_storage_root and not Path(settings.artifact_storage_root).is_absolute():
        raise ValueError("ARTIFACT_STORAGE_ROOT must be absolute in protected environments")


def _openai_compatible_base_url(base_url: str) -> str:
    normalized = base_url.strip().rstrip("/")
    if not normalized:
        return ""
    parsed = urlparse(normalized)
    if parsed.netloc == "api.deepseek.com" and parsed.path in {"", "/"}:
        return normalized
    if normalized.endswith("/v1"):
        return normalized
    return f"{normalized}/v1"
