from functools import lru_cache

from pydantic import AnyHttpUrl, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_prefix="PRAXIS_",
        extra="ignore",
    )

    environment: str = "development"
    log_level: str = "INFO"
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    api_admission_limit: int = Field(default=0, ge=0, le=10_000)
    api_admission_queue_limit: int = Field(default=256, ge=0, le=100_000)
    api_admission_wait_seconds: float = Field(default=30, gt=0, le=300)
    database_url: str = "postgresql+asyncpg://praxis:praxis-dev-example-only@localhost:5432/praxis"
    redis_url: str = "redis://localhost:6379/0"
    admin_api_key: SecretStr | None = None
    auth_jwt_secret: SecretStr | None = None
    auth_jwt_issuer: str = "praxis"
    auth_jwt_audience: str = "praxis-api"
    auth_access_token_ttl_seconds: int = Field(default=900, ge=60, le=86_400)
    auth_user_session_ttl_seconds: int = Field(default=28_800, ge=300, le=604_800)
    auth_email_verification_required: bool = True
    password_reset_ttl_seconds: int = Field(default=1800, ge=300, le=86_400)
    web_base_url: str = "http://localhost:5173"
    smtp_host: str | None = None
    smtp_port: int = Field(default=587, ge=1, le=65_535)
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_from_email: str | None = None
    smtp_use_tls: bool = True
    payload_encryption_key_id: str = "local-v1"
    payload_encryption_keys: dict[str, SecretStr] = Field(default_factory=dict)
    audit_signing_private_key: SecretStr | None = None
    audit_signing_key_id: str = "local-audit-v1"
    audit_export_max_events: int = Field(default=10_000, ge=1, le=1_000_000)
    approval_ttl_seconds: int = Field(default=86_400, ge=60, le=604_800)
    workspace_calls_per_minute: int = Field(default=600, ge=1)
    principal_calls_per_minute: int = Field(default=60, ge=1)
    tool_calls_per_minute: int = Field(default=120, ge=1)
    trace_call_budget: int = Field(default=50, ge=1)
    max_trace_depth: int = Field(default=12, ge=1, le=100)
    max_repeated_signature: int = Field(default=2, ge=1, le=20)
    retry_max_attempts: int = Field(default=3, ge=1, le=5)
    retry_base_delay_ms: int = Field(default=100, ge=0, le=10_000)
    cors_origins: list[AnyHttpUrl] = Field(
        default_factory=lambda: [AnyHttpUrl("http://localhost:5173")]
    )
    worker_heartbeat_seconds: int = Field(default=30, ge=1)


@lru_cache
def get_settings() -> Settings:
    return Settings()
