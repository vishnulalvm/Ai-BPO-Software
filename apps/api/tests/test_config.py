from typing import Any

import pytest
from pydantic import ValidationError

from opsdesk_api.core.config import Settings
from opsdesk_api.main import create_app


def make(**env: Any) -> Settings:
    return Settings(_env_file=None, **env)


def test_reads_prefixed_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPSDESK_ENV", "staging")
    monkeypatch.setenv("OPSDESK_CORS_ORIGINS", '["https://app.example.com"]')
    settings = Settings(_env_file=None)
    assert settings.env == "staging"
    assert settings.cors_origins == ["https://app.example.com"]


def test_json_logs_default_on_outside_local() -> None:
    assert make(env="local").json_logs is False
    assert make(env="production").json_logs is True
    assert make(env="production", log_json=False).json_logs is False


def test_rejects_wildcard_cors_in_production() -> None:
    with pytest.raises(ValidationError, match="wildcard"):
        make(env="production", cors_origins=["*"])


def test_rejects_unknown_environment() -> None:
    with pytest.raises(ValidationError):
        make(env="prod")


def test_docs_only_outside_deployed_environments() -> None:
    assert create_app(make(env="local")).docs_url == "/api/docs"
    assert create_app(make(env="production")).docs_url is None
    assert create_app(make(env="production")).openapi_url == "/api/openapi.json"
