"""Application factory. Run with: ``uvicorn --factory opsdesk_api.main:create_app``."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import timedelta
from importlib.metadata import version

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from .api.v1.health import ReadinessCheck
from .api.v1.router import router as v1_router
from .core.auth import TokenVerifier
from .core.config import Settings, get_settings
from .core.db import Database
from .core.errors import register_exception_handlers
from .core.logging import configure_logging
from .core.middleware import REQUEST_ID_HEADER, RequestContextMiddleware
from .core.secrets import Vault
from .modules.chats.replies import Replies
from .modules.devices.arrivals import Arrivals
from .modules.devices.service import DEVICES_CHANNEL, Office
from .modules.files.scanner import scanner_from
from .modules.files.service import Intake
from .modules.files.storage import storage_from
from .modules.identity.invitation_email import invitation_mailer
from .modules.integrations.service import Connections
from .modules.mcp.service import Servers
from .modules.system.live import Hub, Relay, closing_on_exit_signals
from .runtime.connectors import Hands

API_PREFIX = "/api"


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    relay: Relay = app.state.relay
    relay.start()
    with closing_on_exit_signals(app.state.hub, app.state.office.hub):
        yield
    # Before the database goes: answers that are being written end as failed and say so.
    await app.state.replies.close()
    await app.state.connections.close()
    await relay.stop()
    await app.state.db.dispose()


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings)

    app = FastAPI(
        title="Opsdesk API",
        version=version("opsdesk-api"),
        openapi_url=f"{API_PREFIX}/openapi.json",
        docs_url=f"{API_PREFIX}/docs" if settings.docs_enabled else None,
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.readiness_checks = {}  # dict[str, ReadinessCheck]
    # Creating the engine opens no connection; the pool connects on first use.
    app.state.db = Database(
        settings.database_url.get_secret_value(),
        pool_size=settings.database_pool_size,
        max_overflow=settings.database_max_overflow,
    )
    add_readiness_check(app, "database", app.state.db.ping)
    # Live updates: the hub holds this process's open streams, the relay feeds it from PostgreSQL.
    app.state.hub = Hub()
    # The office computer (Opsdesk Connector): it asks for work and waits here until there is some. The
    # same relay wakes its waiting request when a command was written for it.
    app.state.office = Office(app.state.db, settings)
    app.state.relay = Relay(
        settings.listen_database_url,
        app.state.hub,
        sweep_seconds=settings.live_sweep_seconds,
        keep=timedelta(hours=settings.live_keep_hours),
        also={DEVICES_CHANNEL: app.state.office.hub},
    )
    app.state.token_verifier = TokenVerifier.from_settings(settings)
    app.state.invitation_mailer = invitation_mailer(settings)
    # Encrypts the API keys companies save for AI providers.
    app.state.vault = Vault.from_settings(settings)
    # Where attached files are kept, and what checks each one when it has arrived.
    app.state.storage = storage_from(settings)
    app.state.intake = Intake(
        app.state.db, app.state.storage, scanner_from(settings), check_seconds=settings.files_check_seconds
    )
    # Connects companies' accounts at outside providers (Gmail, Google Sheets) and keeps the connections alive.
    app.state.connections = Connections(app.state.db, settings, app.state.vault)
    # The MCP servers companies added: their addresses and keys, and calls to them.
    app.state.servers = Servers(app.state.db, settings, app.state.vault)
    # Writes the agents' answers in chats. The API calls the model itself here: an answer must begin within
    # a second or two, and what takes long becomes a task for the worker.
    # What agents reach outside Opsdesk when they answer in a chat: the same connections, the same file check.
    app.state.hands = Hands.of(
        app.state.db,
        settings,
        app.state.storage,
        connections=app.state.connections,
        intake=app.state.intake,
        office=app.state.office,
        servers=app.state.servers,
    )
    # A file the office computer finds in a watched folder becomes a task.
    app.state.arrivals = Arrivals(app.state.db, app.state.hands.keeper)
    app.state.replies = Replies(app.state.db, settings, storage=app.state.storage, hands=app.state.hands)

    # Starlette runs the last-added middleware first: request context wraps CORS and everything else.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=settings.cors_origins,
        allow_credentials=True,
        allow_methods=["*"],
        allow_headers=["*"],
        expose_headers=[REQUEST_ID_HEADER],
    )
    app.add_middleware(RequestContextMiddleware)

    register_exception_handlers(app)
    app.include_router(v1_router, prefix=f"{API_PREFIX}/v1")
    return app


def add_readiness_check(app: FastAPI, name: str, check: ReadinessCheck) -> None:
    app.state.readiness_checks[name] = check
