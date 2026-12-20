from functools import lru_cache
from typing import Literal

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Only for local development. Production must set AUTH_SECRET.
DEVELOPMENT_AUTH_SECRET = "local-development-only-secret-do-not-deploy"
PLACEHOLDER_SECRETS = {
    "",
    "replace-with-a-long-random-secret",
    "local-demo-secret-change-me",
    DEVELOPMENT_AUTH_SECRET,
}


class Settings(BaseSettings):
    app_name: str = "Secure Enterprise BI Copilot"
    # "development" allows the built-in auth secret and demo accounts;
    # "production" requires a real AUTH_SECRET and refuses demo accounts.
    app_env: Literal["development", "production"] = "development"
    # Comma-separated list of browser origins allowed by CORS.
    frontend_origin: str = "http://localhost:3000,http://127.0.0.1:3000"

    openai_api_key: str | None = None
    openai_model: str = "gpt-5-mini"
    # Keep SDK retries bounded so a single DAG node cannot create an
    # unbounded number of provider calls after it has passed the Redis gate.
    openai_max_retries: int = 1

    max_query_rows: int = 500
    # Upper bound on the JSON size of one query result. Larger results are
    # rejected (and sent back to the model to aggregate) instead of filling memory.
    max_result_bytes: int = 2_000_000
    query_timeout_seconds: int = 20

    # Owner connection: authentication, audit and the start-up migration.
    database_url: str = "postgresql+psycopg://secure_bi:secure_bi@postgres:5432/secure_bi_demo"
    # Least-privilege connection for model-generated SQL (role secure_bi_reader
    # with row-level security). Falls back to DATABASE_URL when unset; the SQL
    # guard still scopes every table to the caller's tenant in that case.
    analytics_database_url: str | None = None
    redis_url: str | None = "redis://redis:6379/0"

    auth_secret: str | None = None
    token_ttl_seconds: int = 60 * 60 * 8
    # Seeded @example.test users get the shared demo password on start-up.
    demo_accounts_enabled: bool = False
    # "Register company" creates a tenant without email verification, so it is
    # off unless explicitly enabled (local demos, closed pilots).
    self_registration_enabled: bool = False

    # HTTP protection and LLM spend protection are intentionally independent.
    api_rate_limit_per_minute: int = 60
    auth_rate_limit_per_minute: int = 10
    llm_rate_limit_per_minute: int = 10
    # This is a per-worker traffic shaper. Redis remains the authoritative
    # cross-worker quota, scoped by tenant, user, and model.
    llm_worker_requests_per_second: float = 3.0
    llm_worker_max_burst: int = 3

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    @model_validator(mode="after")
    def validate_deployment(self) -> "Settings":
        if self.app_env == "production":
            secret = self.auth_secret or ""
            if secret in PLACEHOLDER_SECRETS or len(secret) < 32:
                raise ValueError("AUTH_SECRET must be a random value of at least 32 characters in production")
            if self.demo_accounts_enabled:
                raise ValueError("DEMO_ACCOUNTS_ENABLED must be false in production")
            # Model SQL must run as the least-privilege reader with row-level
            # security, never as the owner, so the SQL guard is not the only layer.
            if not self.analytics_database_url or self.analytics_database_url == self.database_url:
                raise ValueError("ANALYTICS_DATABASE_URL must point at the read-only reader role in production")
        if self.max_query_rows < 1 or self.query_timeout_seconds < 1 or self.max_result_bytes < 1:
            raise ValueError("MAX_QUERY_ROWS, MAX_RESULT_BYTES and QUERY_TIMEOUT_SECONDS must be positive")
        return self

    @property
    def cors_origins(self) -> list[str]:
        return [origin.strip() for origin in self.frontend_origin.split(",") if origin.strip()]

    @property
    def signing_secret(self) -> bytes:
        return (self.auth_secret or DEVELOPMENT_AUTH_SECRET).encode()


@lru_cache
def get_settings() -> Settings:
    return Settings()
