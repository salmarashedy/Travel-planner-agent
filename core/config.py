from functools import lru_cache

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    app_name: str = Field(default="Travel Agent", validation_alias="APP_NAME")
    app_version: str = Field(default="0.1.0", validation_alias="APP_VERSION")
    ollama_base_url: str = Field(
        default="http://localhost:11434", validation_alias="OLLAMA_BASE_URL"
    )
    ollama_model: str = Field(default="qwen3:4b-thinking-2507-q4_K_M", validation_alias="OLLAMA_MODEL")
    ollama_timeout: float = Field(default=60.0, gt=0, validation_alias="OLLAMA_TIMEOUT")
    ollama_temperature: float = Field(
        default=0.0, ge=0, validation_alias="OLLAMA_TEMPERATURE"
    )
    ollama_seed: int = Field(default=42, validation_alias="OLLAMA_SEED")
    ollama_num_ctx: int = Field(default=8192, gt=0, validation_alias="OLLAMA_NUM_CTX")
    database_url: str | None = Field(default=None, validation_alias="DATABASE_URL")
    # chats unused for this long are deleted
    chat_ttl_days: int = Field(default=30, gt=0, validation_alias="CHAT_TTL_DAYS")
    liteapi_key: str | None = Field(default=None, validation_alias="LITEAPI_KEY")
    geoapify_api_key: str | None = Field(default=None, validation_alias="GEOAPIFY_API_KEY")
    geoapify_timeout: float = Field(default=20.0, gt=0, validation_alias="GEOAPIFY_TIMEOUT")
    # Wikimedia asks for a name and a way to contact whoever runs the app
    wikidata_user_agent: str = Field(
        default="travel-planner-backend/0.1", validation_alias="WIKIDATA_USER_AGENT"
    )
    mlflow_tracking_uri: str = Field(
        # MLflow 3 refuses a plain ./mlruns folder
        default="sqlite:///mlflow.db", validation_alias="MLFLOW_TRACKING_URI"
    )
    # when set, every endpoint except /health needs it in the X-API-Key header
    api_access_key: str | None = Field(default=None, validation_alias="API_ACCESS_KEY")
    chat_limit_per_minute: int = Field(default=20, gt=0, validation_alias="CHAT_LIMIT_PER_MINUTE")
    plan_limit_per_minute: int = Field(default=5, gt=0, validation_alias="PLAN_LIMIT_PER_MINUTE")
    plan_limit_per_day: int = Field(default=10, gt=0, validation_alias="PLAN_LIMIT_PER_DAY")
    cookie_secure: bool = Field(default=False, validation_alias="COOKIE_SECURE")
    enable_test_endpoints: bool = Field(default=False, validation_alias="ENABLE_TEST_ENDPOINTS")
    log_level: str = Field(default="INFO", validation_alias="LOG_LEVEL")


@lru_cache
def get_settings() -> Settings:
    return Settings()
