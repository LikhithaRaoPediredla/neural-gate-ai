"""Application settings, loaded from environment variables."""

from functools import lru_cache
from pathlib import Path

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL


class Settings(BaseSettings):
    """Settings shared by every service. Each service reads only what it needs."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Application
    environment: str = "DEV"
    service_name: str = "neural-gate"
    config_dir: Path = Path("config")

    # Database
    db_server: str = "localhost"
    db_port: int = 5432
    db_user: str = "neural_gate"
    db_password: str = ""
    db_name: str = "neural_gate"
    db_pool_size: int = 10
    db_max_overflow: int = 10
    db_pool_timeout: float = 5.0
    db_pool_recycle: int = 1800

    # Redis
    redis_url: str = "redis://localhost:6379/0"
    redis_max_connections: int = 200
    redis_timeout_seconds: float = 1.0

    # Provider credentials: an empty key disables that provider
    anthropic_api_key: str = ""
    gemini_api_key: str = ""
    groq_api_key: str = ""
    enable_mock_providers: bool = False
    mock_first_token_ms: int = 20
    mock_token_interval_ms: int = 5

    # Outbound HTTP pool, one per gateway process
    http_max_connections: int = 200
    http_max_keepalive_connections: int = 100
    http_keepalive_expiry_seconds: float = 60.0
    http_connect_timeout_seconds: float = 3.0

    # Resilience
    provider_first_token_timeout_seconds: float = 15.0
    provider_idle_timeout_seconds: float = 20.0
    provider_total_timeout_seconds: float = 60.0
    retry_max_retries: int = 1
    retry_base_delay_seconds: float = 0.2
    retry_max_delay_seconds: float = 1.0
    breaker_failure_threshold: int = 5
    breaker_recovery_seconds: float = 15.0

    # Gateway
    default_max_tokens: int = 4096
    auth_cache_ttl_seconds: float = 10.0
    judge_timeout_seconds: float = 2.0

    # Semantic cache
    cache_enabled: bool = True
    cache_ttl_seconds: int = 3600
    cache_min_similarity: float = 0.85
    cache_lookup_timeout_seconds: float = 0.15

    # Services that call the platform over HTTP
    gateway_url: str = "http://localhost:8080"
    control_plane_url: str = "http://localhost:8080"

    # Control plane
    admin_api_token: str = ""
    eval_hooks_enabled: bool = False

    # Logging
    log_level: str = "INFO"
    log_json: bool = True

    @model_validator(mode="after")
    def _refuse_mocks_in_production(self) -> "Settings":
        if self.is_production and self.enable_mock_providers:
            raise ValueError("ENABLE_MOCK_PROVIDERS must be false when ENVIRONMENT=PROD")
        return self

    @property
    def is_production(self) -> bool:
        return self.environment.upper() == "PROD"

    @property
    def database_url(self) -> URL:
        return URL.create(
            "postgresql+asyncpg",
            username=self.db_user,
            password=self.db_password,
            host=self.db_server,
            port=self.db_port,
            database=self.db_name,
        )


@lru_cache
def get_settings() -> Settings:
    """Return the process-wide settings."""
    return Settings()
