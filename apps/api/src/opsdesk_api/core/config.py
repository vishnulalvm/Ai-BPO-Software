"""Typed settings read from environment variables (prefix ``OPSDESK_``) and an optional ``.env`` file."""

from functools import lru_cache
from pathlib import Path
from typing import Literal, Self

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

Environment = Literal["local", "test", "staging", "production"]
AI_PROVIDERS = ("claude", "openai", "gemini")  # as in modules.agents.enums.ModelProvider
DATABASE_DRIVER = "postgresql+asyncpg://"
# The API connects as the restricted role: row-level security applies to it.
LOCAL_DATABASE_URL = f"{DATABASE_DRIVER}opsdesk_app@localhost/opsdesk"
# Migrations and the seed connect as the owner of the tables (locally: your own Postgres user).
LOCAL_DATABASE_ADMIN_URL = f"{DATABASE_DRIVER}localhost/opsdesk"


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
    database_admin_url: SecretStr | None = Field(
        default=None,
        description="Owner connection for migrations and the seed. The API itself never uses it. "
        "Defaults to the local database in local development, otherwise to database_url.",
    )
    database_pool_size: int = Field(default=5, ge=1)
    database_max_overflow: int = Field(default=5, ge=0)

    # Live updates (GET /api/v1/stream).
    stream_max_seconds: float = Field(
        default=600, gt=0, description="A stream ends after this long. The client opens it again with a fresh token."
    )
    stream_ping_seconds: float = Field(
        default=15, gt=0, description="A quiet stream sends a comment line this often, so proxies keep it open."
    )
    live_sweep_seconds: float = Field(
        default=5, gt=0, description="How often the relay looks for events whose notification did not arrive."
    )
    live_keep_hours: int = Field(
        default=24, ge=1, description="How long sent events are kept for reconnecting clients."
    )

    # The workflow engine (`python -m opsdesk_api.engine`). The API itself never talks to Temporal.
    temporal_address: str = Field(default="localhost:7233", description="host:port of the Temporal server.")
    temporal_namespace: str = "default"
    temporal_task_queue: str = "opsdesk"
    temporal_api_key: SecretStr | None = Field(default=None, description="For Temporal Cloud. Turns TLS on.")
    engine_sweep_seconds: float = Field(
        default=5, gt=0, description="How often the dispatcher looks for notes whose notification did not arrive."
    )
    engine_clock_seconds: float = Field(
        default=20, gt=0, description="How often the engine hands out repeating tasks that are due."
    )
    engine_watch_seconds: float = Field(
        default=60, gt=0, description="How often the engine looks into connected accounts for new mail and rows."
    )
    # The office computer (Opsdesk Connector, Phase 13).
    device_online_seconds: float = Field(
        default=90, gt=0, description="A computer that has not asked for work for this long is offline."
    )
    device_poll_seconds: float = Field(
        default=25, ge=0, description="The longest one request of a computer waits for work."
    )
    device_answer_seconds: float = Field(
        default=40, gt=0, description="How long a step waits for the office computer's answer."
    )
    engine_step_seconds: float | None = Field(
        default=None,
        ge=0,
        description="Seconds to wait before a step that does not do real work yet, so a run can be followed "
        "on screen. Defaults to 2 in local development and to 0 elsewhere.",
    )
    engine_alive_seconds: float = Field(
        default=30, gt=0, description="A worker that has not been heard from for this long counts as not running."
    )

    # AI models. Only the worker calls them. Each key is the platform's own account with that provider, used
    # for companies whose AI usage is "platform-managed". All are secrets.
    anthropic_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    gemini_api_key: SecretStr | None = None
    secrets_key: SecretStr | None = Field(
        default=None,
        description="Encrypts the API keys companies save (Fernet). Several keys separated by commas: the first "
        "encrypts, all decrypt, which is how a key is replaced. Required in staging and production.",
    )
    # JSON object in the environment, e.g. OPSDESK_AI_MODELS='{"claude.standard": "claude-sonnet-5-5"}'
    ai_models: dict[str, str] = Field(
        default_factory=dict,
        description="Model ids that replace the built-in ones, by provider and kind of work (fast, standard).",
    )
    # JSON object in the environment, e.g. OPSDESK_AI_BASE_URLS='{"claude": "https://gateway.internal/anthropic"}'
    ai_base_urls: dict[str, str] = Field(
        default_factory=dict,
        description="Where to reach a provider (claude, openai, gemini) in place of its own address: a gateway "
        "in front of it. Every call to that provider goes there, with the key.",
    )
    ai_timeout_seconds: float = Field(
        default=240, gt=0, description="How long one model call may take. Writing a long file takes minutes."
    )
    ai_attempts: int = Field(default=3, ge=1, description="Tries per model when the provider is busy or down.")
    ai_max_concurrent: int = Field(default=4, ge=1, description="Model calls one worker makes at the same time.")
    ai_company_concurrent: int = Field(
        default=2, ge=1, description="Of those, the model calls made for one company at the same time."
    )
    chat_answers_at_once: int = Field(
        default=8, ge=1, description="Chat answers that may be written for one company at the same time."
    )
    ai_economy: bool = Field(
        default=True,
        description="Whether simple work goes to a provider's smaller model: questions in a chat, and steps "
        "of an agent that has no apps on a task with no files (runtime/economy.py). False: only a "
        "workflow's decisions do.",
    )
    ai_usd_inr: float = Field(
        default=90,
        gt=0,
        description="Rupees per US dollar, to show what model usage cost. Providers price in dollars.",
    )

    # Files people attach. They are kept in a bucket of an S3-compatible store, or, when none is named, in
    # a folder on this machine (development and tests only).
    files_dir: Path = Field(default=Path(".files"), description="The folder, when no bucket is named.")
    files_bucket: str | None = Field(default=None, description="Required in staging and production.")
    files_region: str | None = Field(default=None, description="For example ap-south-1.")
    files_endpoint_url: str | None = Field(
        default=None, description="For a store that is not AWS S3, such as Cloudflare R2 or MinIO."
    )
    # Both secrets. Leave them out where the machine has a role that may use the bucket.
    files_access_key: SecretStr | None = None
    files_secret_key: SecretStr | None = None
    files_max_mb: int = Field(default=25, ge=1, le=100, description="The largest file a person may attach.")
    files_check_seconds: float = Field(
        default=60, gt=0, description="How long reading one uploaded file may take before it is refused."
    )
    files_tidy_seconds: float = Field(
        default=900, gt=0, description="How often the worker removes files that are no longer kept."
    )
    clamav_address: str | None = Field(
        default=None,
        description="host:port of a ClamAV daemon (clamd). Every uploaded file is scanned there before it "
        "is used. Without it files are not scanned.",
    )

    # Connections to outside systems (Gmail, Google Sheets, ...). A person connects their company's account
    # by signing in at the provider, which sends them back to ``<app_url>/api/v1/oauth/callback``: register
    # that address with the provider.
    # Opsdesk's own registration with Google (an OAuth client of type "Web application"). The secret is a secret.
    google_client_id: str | None = None
    google_client_secret: SecretStr | None = None
    # Opsdesk's registration with Microsoft (an app registration with a "Web" redirect address), for Excel.
    microsoft_client_id: str | None = None
    microsoft_client_secret: SecretStr | None = None
    microsoft_tenant: str = Field(
        default="organizations",
        description="Who may sign in at Microsoft: organizations (work or school accounts, which the Excel "
        "calls need), or one tenant's id.",
    )
    # JSON object in the environment, e.g. OPSDESK_INTEGRATION_BASE_URLS='{"google": "http://localhost:8014"}'
    integration_base_urls: dict[str, str] = Field(
        default_factory=dict,
        description="Where to reach a provider (google, microsoft) in place of its own addresses: a stand-in, "
        "for tests.",
    )
    integration_timeout_seconds: float = Field(
        default=30, gt=0, description="How long one call to a connected system may take."
    )

    # Email that Opsdesk sends itself: notifications and the day's summary. Plain SMTP, so any provider
    # works (Amazon SES, Resend, a local test inbox). Without a host nothing is sent and people are told in
    # Opsdesk only. Only the worker sends.
    smtp_host: str | None = None
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_security: Literal["starttls", "tls", "none"] = Field(
        default="starttls",
        description="starttls (port 587), tls (port 465), or none for a test inbox on this machine. "
        "none is refused in staging and production.",
    )
    smtp_timeout_seconds: float = Field(default=20, gt=0, description="How long sending one email may take.")
    mail_from: str | None = Field(
        default=None,
        description='Who Opsdesk\'s email is from, for example "Opsdesk <notifications@example.com>". The '
        "address must be on a domain the mail provider has verified. Required with OPSDESK_SMTP_HOST.",
    )
    notify_send_seconds: float = Field(
        default=10, gt=0, description="How often the worker sends the emails that are due."
    )
    notify_email_gap_seconds: float = Field(
        default=300,
        ge=0,
        description="The least time between two emails to one person. What happens meanwhile goes into the "
        "next one together, so a burst of failed tasks is one email and not fifty.",
    )
    digest_hour: int = Field(
        default=18, ge=0, le=23, description="The hour, where the company is, from which its day's summary is sent."
    )
    digest_check_seconds: float = Field(
        default=300, gt=0, description="How often the worker looks whether a company's summary is due."
    )

    # Sign-in (Clerk, or any OIDC provider that signs RS256 tokens and publishes a JWKS).
    auth_issuer: str | None = Field(
        default=None, description="The token issuer. For Clerk: the Frontend API URL, e.g. https://x.clerk.accounts.dev"
    )
    auth_jwks_url: str | None = Field(default=None, description="Defaults to <auth_issuer>/.well-known/jwks.json")
    # Origins allowed in the token's azp claim. Defaults to cors_origins.
    auth_authorized_parties: list[str] | None = None
    auth_audience: str | None = Field(default=None, description="Checked only when set. Clerk tokens have none.")
    clerk_secret_key: SecretStr | None = Field(
        default=None, description="Optional. When set, Clerk emails people who are invited to a company."
    )
    app_url: str = Field(
        default="http://localhost:5173",
        description="Where people open Opsdesk. Invitations link there, and a provider sends people back there "
        "after they connected an account.",
    )
    mcp_timeout_seconds: float = Field(
        default=60.0,
        gt=0,
        le=240,
        description="How long one call to an MCP server that a company added may take.",
    )
    mcp_local: bool | None = Field(
        default=None,
        description="Whether an MCP server may be on this computer or the local network, and without https. "
        "Without it: in the local and test environments only. Refused in staging and production.",
    )
    dev_login_email: str | None = Field(
        default=None,
        description="Local development without an identity provider: every request with no token acts as the "
        "person with this email. Refused outside the local and test environments.",
    )
    dev_login_name: str | None = Field(
        default=None,
        description="What that person is called in Opsdesk. Without it: the part of the address before the @.",
    )

    @property
    def files_max_bytes(self) -> int:
        return self.files_max_mb * 1024 * 1024

    @property
    def web_url(self) -> str:
        """Where people open Opsdesk, without a slash at the end."""
        return self.app_url.rstrip("/")

    @property
    def mail_ready(self) -> bool:
        """Whether this server can send email at all."""
        return bool(self.smtp_host and self.mail_from)

    @property
    def docs_enabled(self) -> bool:
        return self.env in ("local", "test")

    @property
    def step_seconds(self) -> float:
        if self.engine_step_seconds is not None:
            return self.engine_step_seconds
        return 2.0 if self.env == "local" else 0.0

    @property
    def json_logs(self) -> bool:
        return self.log_json if self.log_json is not None else self.env != "local"

    @property
    def admin_database_url(self) -> str:
        """The owner connection string for migrations and the seed."""
        if self.database_admin_url is not None:
            return self.database_admin_url.get_secret_value()
        if self.env == "local" and "database_url" not in self.model_fields_set:
            return LOCAL_DATABASE_ADMIN_URL
        return self.database_url.get_secret_value()

    @property
    def listen_database_url(self) -> str:
        """The API's connection string as asyncpg itself takes it, for the relay's LISTEN connection."""
        return self.database_url.get_secret_value().replace(DATABASE_DRIVER, "postgresql://", 1)

    @property
    def jwks_url(self) -> str | None:
        if self.auth_jwks_url:
            return self.auth_jwks_url
        return f"{self.auth_issuer.rstrip('/')}/.well-known/jwks.json" if self.auth_issuer else None

    @property
    def authorized_parties(self) -> list[str]:
        return self.cors_origins if self.auth_authorized_parties is None else self.auth_authorized_parties

    @property
    def mcp_anywhere(self) -> bool:
        """Whether an MCP server may be at any address: this computer, the local network, without https.
        Outside development a company could reach the server's own network that way."""
        return self.env in ("local", "test") if self.mcp_local is None else self.mcp_local

    @model_validator(mode="after")
    def _check_production(self) -> Self:
        # First, so that nothing else in a deployed configuration can hide it.
        if self.dev_login_email and self.env not in ("local", "test"):
            raise ValueError("OPSDESK_DEV_LOGIN_EMAIL is for local development only. Remove it.")
        if self.dev_login_email and self.auth_issuer:
            raise ValueError("Set OPSDESK_DEV_LOGIN_EMAIL or OPSDESK_AUTH_ISSUER, not both")
        if self.env in ("staging", "production") and "*" in self.cors_origins:
            raise ValueError("A wildcard CORS origin is not allowed in staging or production")
        if self.env in ("staging", "production") and "database_url" not in self.model_fields_set:
            raise ValueError("OPSDESK_DATABASE_URL must be set in staging and production")
        if self.env in ("staging", "production") and not self.auth_issuer:
            raise ValueError("OPSDESK_AUTH_ISSUER must be set in staging and production")
        if self.env in ("staging", "production") and self.secrets_key is None:
            raise ValueError("OPSDESK_SECRETS_KEY must be set in staging and production")
        if self.env in ("staging", "production") and not self.files_bucket:
            raise ValueError("OPSDESK_FILES_BUCKET must be set in staging and production")
        if self.clamav_address and not self.clamav_address.rpartition(":")[2].isdigit():
            raise ValueError("OPSDESK_CLAMAV_ADDRESS must be host:port, for example localhost:3310")
        if self.integration_base_urls and self.env in ("staging", "production"):
            raise ValueError("OPSDESK_INTEGRATION_BASE_URLS is for tests: it must be empty in staging and production")
        if self.mcp_local and self.env in ("staging", "production"):
            raise ValueError("OPSDESK_MCP_LOCAL is for development: it must not be on in staging or production")
        if bool(self.smtp_host) != bool(self.mail_from):
            raise ValueError("OPSDESK_SMTP_HOST and OPSDESK_MAIL_FROM go together: set both or neither")
        if self.mail_from and "@" not in self.mail_from:
            raise ValueError(
                'OPSDESK_MAIL_FROM must hold an address, for example "Opsdesk <notifications@example.com>"'
            )
        if self.smtp_host and self.smtp_security == "none" and self.env in ("staging", "production"):
            raise ValueError("OPSDESK_SMTP_SECURITY=none sends email unencrypted: use starttls or tls")
        if bool(self.google_client_id) != bool(self.google_client_secret):
            raise ValueError(
                "OPSDESK_GOOGLE_CLIENT_ID and OPSDESK_GOOGLE_CLIENT_SECRET go together: set both or neither"
            )
        for name in self.ai_base_urls:
            if name not in AI_PROVIDERS:
                raise ValueError(f'OPSDESK_AI_BASE_URLS: "{name}" is not a provider. Use claude, openai or gemini.')
        if self.database_admin_url and not self.database_admin_url.get_secret_value().startswith(DATABASE_DRIVER):
            raise ValueError(f"OPSDESK_DATABASE_ADMIN_URL must start with {DATABASE_DRIVER}")
        if not self.database_url.get_secret_value().startswith(DATABASE_DRIVER):
            raise ValueError(f"OPSDESK_DATABASE_URL must start with {DATABASE_DRIVER}")
        return self


@lru_cache
def get_settings() -> Settings:
    return Settings()
