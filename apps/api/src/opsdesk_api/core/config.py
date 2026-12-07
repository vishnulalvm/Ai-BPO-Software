"""Typed settings read from environment variables (prefix ``OPSDESK_``) and an optional ``.env`` file."""

from functools import lru_cache
from typing import Literal, Self

from pydantic import Field, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Environment = Literal["local", "test", "staging", "production"]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="OPSDESK_", env_file=".env", extra="ignore", frozen=True)

    env: Environment = "local"
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_json: bool | None = Field(default=None, description="JSON logs. Defaults to on outside local development.")
    # JSON list in the environment, e.g. OPSDESK_CORS_ORIGINS='["https://app.example.com"]'
    cors_origins: list[str] = ["http://localhost:5173"]
    database_url: str | None = Field(default=None, description="Used from Phase 03.")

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
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
