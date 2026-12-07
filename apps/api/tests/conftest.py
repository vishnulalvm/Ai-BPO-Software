import os
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from alembic import command
from alembic.config import Config
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from opsdesk_api.core.config import Settings
from opsdesk_api.main import create_app

API_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TEST_DATABASE_URL = "postgresql+asyncpg://localhost/opsdesk_test"


def alembic_config(database_url: str) -> Config:
    config = Config(API_ROOT / "alembic.ini")
    config.attributes["database_url"] = database_url
    return config


@pytest.fixture(scope="session")
def database_url() -> str:
    url = os.environ.get("OPSDESK_TEST_DATABASE_URL", DEFAULT_TEST_DATABASE_URL)
    name = make_url(url).database or ""
    # The migration tests drop every table. Never point them at a database that holds real data.
    if not name.endswith("_test"):
        pytest.exit(f"Refusing to run tests against database {name!r}: its name must end in '_test'.", returncode=2)
    return url


@pytest.fixture(scope="session")
def migrated(database_url: str) -> None:
    """Bring the test database to the latest migration, once per run."""
    try:
        command.upgrade(alembic_config(database_url), "head")
    except OSError:  # connection refused
        pytest.exit("Cannot reach the test database. Start PostgreSQL (brew services start postgresql@15).", 2)
    except Exception as error:
        if "does not exist" in str(error):
            pytest.exit(
                f"The test database {make_url(database_url).database!r} does not exist. Run `just db-create`.", 2
            )
        raise


@pytest.fixture
def settings(database_url: str) -> Settings:
    return Settings(env="test", log_json=True, database_url=database_url, _env_file=None)


@pytest.fixture
async def app(settings: Settings) -> AsyncIterator[FastAPI]:
    app = create_app(settings)
    yield app
    await app.state.db.dispose()


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    # raise_app_exceptions=False: let the middleware turn unhandled errors into a 500 response, as in production.
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest.fixture
async def session(migrated: None, database_url: str) -> AsyncIterator[AsyncSession]:
    """A session inside a transaction that is rolled back after the test, so tests never see each other's rows.

    Code under test may call ``commit()``: it only releases a savepoint.
    """
    engine = create_async_engine(database_url, poolclass=NullPool)
    async with engine.connect() as connection:
        transaction = await connection.begin()
        async with AsyncSession(
            bind=connection, expire_on_commit=False, join_transaction_mode="create_savepoint"
        ) as session:
            yield session
        await transaction.rollback()
    await engine.dispose()
