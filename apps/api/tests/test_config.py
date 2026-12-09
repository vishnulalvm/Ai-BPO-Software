from typing import Any

import pytest
from cryptography.fernet import Fernet
from pydantic import ValidationError

from opsdesk_api.core.config import Settings
from opsdesk_api.main import create_app


def make(**env: Any) -> Settings:
    return Settings(_env_file=None, **env)


DEPLOYED_DB = "postgresql+asyncpg://opsdesk:secret@db.internal/opsdesk"
ISSUER = "https://clerk.example.com"
SECRETS_KEY = Fernet.generate_key().decode()


def deployed(env: str = "production", **values: Any) -> Settings:
    """Settings as a deployed environment needs them: the database, the token issuer and the key that
    encrypts saved secrets are given."""
    given = {
        "env": env,
        "database_url": DEPLOYED_DB,
        "auth_issuer": ISSUER,
        "secrets_key": SECRETS_KEY,
        "files_bucket": "opsdesk-files",
    }
    return make(**(given | values))


def test_reads_prefixed_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("OPSDESK_ENV", "staging")
    monkeypatch.setenv("OPSDESK_CORS_ORIGINS", '["https://app.example.com"]')
    monkeypatch.setenv("OPSDESK_DATABASE_URL", DEPLOYED_DB)
    monkeypatch.setenv("OPSDESK_AUTH_ISSUER", ISSUER)
    monkeypatch.setenv("OPSDESK_SECRETS_KEY", SECRETS_KEY)
    monkeypatch.setenv("OPSDESK_FILES_BUCKET", "opsdesk-files")
    settings = Settings(_env_file=None)
    assert settings.env == "staging"
    assert settings.cors_origins == ["https://app.example.com"]
    assert settings.database_url.get_secret_value() == DEPLOYED_DB


def test_secrets_need_their_own_key_when_deployed() -> None:
    with pytest.raises(ValidationError, match="OPSDESK_SECRETS_KEY must be set"):
        deployed(secrets_key=None)
    assert make(env="local").secrets_key is None  # a developer's machine uses a fixed one


def test_a_gateway_is_named_for_a_provider_that_exists() -> None:
    assert make(ai_base_urls={"claude": "https://gateway.internal"}).ai_base_urls == {
        "claude": "https://gateway.internal"
    }
    with pytest.raises(ValidationError, match='OPSDESK_AI_BASE_URLS: "mistral" is not a provider'):
        make(ai_base_urls={"mistral": "https://gateway.internal"})


def test_json_logs_default_on_outside_local() -> None:
    assert make(env="local").json_logs is False
    assert deployed().json_logs is True
    assert deployed(log_json=False).json_logs is False


def test_rejects_wildcard_cors_in_production() -> None:
    with pytest.raises(ValidationError, match="wildcard"):
        deployed(cors_origins=["*"])


def test_database_url_defaults_to_the_local_database() -> None:
    local = make(env="local")
    assert local.database_url.get_secret_value() == "postgresql+asyncpg://opsdesk_app@localhost/opsdesk"
    assert local.admin_database_url == "postgresql+asyncpg://localhost/opsdesk"


def test_admin_database_url_falls_back_to_the_database_url() -> None:
    assert deployed().admin_database_url == DEPLOYED_DB
    assert make(env="local", database_url=DEPLOYED_DB).admin_database_url == DEPLOYED_DB
    owner = "postgresql+asyncpg://owner:secret@db.internal/opsdesk"
    assert deployed(database_admin_url=owner).admin_database_url == owner


def test_admin_database_url_must_use_the_async_driver() -> None:
    with pytest.raises(ValidationError, match="OPSDESK_DATABASE_ADMIN_URL must start with"):
        make(database_admin_url="postgresql://localhost/opsdesk")


@pytest.mark.parametrize("env", ["staging", "production"])
def test_database_url_is_required_when_deployed(env: str) -> None:
    with pytest.raises(ValidationError, match="OPSDESK_DATABASE_URL must be set"):
        make(env=env, auth_issuer=ISSUER)


@pytest.mark.parametrize("env", ["staging", "production"])
def test_auth_issuer_is_required_when_deployed(env: str) -> None:
    with pytest.raises(ValidationError, match="OPSDESK_AUTH_ISSUER must be set"):
        make(env=env, database_url=DEPLOYED_DB)


def test_jwks_url_and_authorized_parties_have_defaults() -> None:
    assert make().jwks_url is None
    settings = make(auth_issuer="https://x.clerk.accounts.dev/", cors_origins=["https://app.example.com"])
    assert settings.jwks_url == "https://x.clerk.accounts.dev/.well-known/jwks.json"
    assert settings.authorized_parties == ["https://app.example.com"]
    custom = make(
        auth_issuer=ISSUER, auth_jwks_url="https://keys.example.com/jwks", auth_authorized_parties=["https://a"]
    )
    assert custom.jwks_url == "https://keys.example.com/jwks"
    assert custom.authorized_parties == ["https://a"]


def test_database_url_must_use_the_async_driver() -> None:
    with pytest.raises(ValidationError, match=r"must start with postgresql\+asyncpg://"):
        make(database_url="postgresql://localhost/opsdesk")


def test_database_password_is_not_shown_when_settings_are_printed() -> None:
    shown = repr(deployed(database_admin_url=DEPLOYED_DB, clerk_secret_key="sk_live_abc123"))
    assert ":secret@" not in shown
    assert "sk_live_abc123" not in shown


def test_rejects_unknown_environment() -> None:
    with pytest.raises(ValidationError):
        make(env="prod")


def test_docs_only_outside_deployed_environments() -> None:
    assert create_app(make(env="local")).docs_url == "/api/docs"
    app = create_app(deployed())
    assert app.docs_url is None
    assert app.openapi_url == "/api/openapi.json"
