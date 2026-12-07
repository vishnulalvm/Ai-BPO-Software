from typing import Any

import pytest
from pydantic import ValidationError

from opsdesk_api.core.config import Settings
from opsdesk_api.main import create_app


def make(**env: Any) -> Settings:
    return Settings(_env_file=None, **env)


DEPLOYED_DB = "postgresql+asyncpg://opsdesk:secret@db.internal/opsdesk"


def test_reads_prefixed_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPSDESK_ENV", "staging")
    monkeypatch.setenv("OPSDESK_CORS_ORIGINS", '["https://app.example.com"]')
    monkeypatch.setenv("OPSDESK_DATABASE_URL", DEPLOYED_DB)
    settings = Settings(_env_file=None)
    assert settings.env == "staging"
    assert settings.cors_origins == ["https://app.example.com"]
    assert settings.database_url.get_secret_value() == DEPLOYED_DB


def test_json_logs_default_on_outside_local() -> None:
    assert make(env="local").json_logs is False
    assert make(env="production", database_url=DEPLOYED_DB).json_logs is True
    assert make(env="production", database_url=DEPLOYED_DB, log_json=False).json_logs is False


def test_rejects_wildcard_cors_in_production() -> None:
    with pytest.raises(ValidationError, match="wildcard"):
        make(env="production", database_url=DEPLOYED_DB, cors_origins=["*"])


def test_database_url_defaults_to_the_local_database() -> None:
    assert make(env="local").database_url.get_secret_value() == "postgresql+asyncpg://localhost/opsdesk"


@pytest.mark.parametrize("env", ["staging", "production"])
def test_database_url_is_required_when_deployed(env: str) -> None:
    with pytest.raises(ValidationError, match="OPSDESK_DATABASE_URL must be set"):
        make(env=env)


def test_database_url_must_use_the_async_driver() -> None:
    with pytest.raises(ValidationError, match=r"must start with postgresql\+asyncpg://"):
        make(database_url="postgresql://localhost/opsdesk")


def test_database_password_is_not_shown_when_settings_are_printed() -> None:
    assert "secret" not in repr(make(env="production", database_url=DEPLOYED_DB))


def test_rejects_unknown_environment() -> None:
    with pytest.raises(ValidationError):
        make(env="prod")


def test_docs_only_outside_deployed_environments() -> None:
    assert create_app(make(env="local")).docs_url == "/api/docs"
    deployed = create_app(make(env="production", database_url=DEPLOYED_DB))
    assert deployed.docs_url is None
    assert deployed.openapi_url == "/api/openapi.json"
