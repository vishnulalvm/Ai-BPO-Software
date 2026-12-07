"""Typed settings read from environment variables (prefix ``OPSDESK_``) and an optional ``.env`` file."""

from functools import lru_cache
from typing import Literal, Self

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Environment = Literal["local", "test", "staging", "production"]
DATABASE_DRIVER = "postgresql+asyncpg://"
LOCAL_DATABASE_URL = f"{DATABASE_DRIVER}localhost/opsdesk"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="OPSDESK_", env_file=".env", extra="ignore", frozen=True)

    env: Environment = "local"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_json: bool | None = Field(default=None, description="JSON logs. Defaults to on outside local development.")
    # JSON list in the environment, e.g. OPSDESK_CORS_ORIGINS='["https://app.example.com"]'
    cors_origins: list[str] = ["http://localhost:5173"]
    # A secret (it can carry a password): never logged, read with .get_secret_value().
    database_url: SecretStr = Field(
        default=SecretStr(LOCAL_DATABASE_URL), description="Must be set explicitly in staging and production."
    )
    database_pool_size: int = Field(default=5, ge=1)
    database_max_overflow: int = Field(default=5, ge=0)

    @property
    def docs_enabled(self) -> bool:
        return self.env in ("local", "test")

    @property
    def json_logs(self) -> bool:
        return self.log_json if self.log_json is not None else self.env != "local"

    @model_validator(mode="after")
    def _check_production(self) -> Self:
        if self.env in ("staging", "production") and "*" in self.cors_origins:
            raise ValueError("A wildcard CORS origin is not allowed in staging or production")
        if self.env in ("staging", "production") and "database_url" not in self.model_fields_set:
            raise ValueError("OPSDESK_DATABASE_URL must be set in staging and production")
        if not self.database_url.get_secret_value().startswith(DATABASE_DRIVER):
            raise ValueError(f"OPSDESK_DATABASE_URL must start with {DATABASE_DRIVER}")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
