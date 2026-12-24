import asyncio
import os
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from pathlib import Path
from typing import Any, cast
from uuid import UUID

import jwt
import pytest
import sqlalchemy as sa
from alembic import command
from alembic.config import Config
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from pydantic import SecretStr
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool
from temporalio.client import Client

from opsdesk_api.core.auth import TokenVerifier
from opsdesk_api.core.config import Settings
from opsdesk_api.core.db import Database
from opsdesk_api.engine.dispatcher import Dispatcher
from opsdesk_api.engine.messages import TASK_QUEUE
from opsdesk_api.main import create_app
from opsdesk_api.models import Membership, User
from opsdesk_api.modules.files import service as files_service
from opsdesk_api.modules.files.preview import view
from opsdesk_api.modules.files.reader import Found, read
from opsdesk_api.modules.identity.enums import Role
from opsdesk_api.seed.loader import grant_demo_access, seed_demo_company

from .factories import make_user

API_ROOT = Path(__file__).resolve().parents[1]
DEFAULT_TEST_DATABASE_URL = "postgresql+asyncpg://localhost/opsdesk_test"
APP_ROLE = "opsdesk_app"
APP_ROLE_PASSWORD = "opsdesk_app"  # test databases only
ISSUER = "https://clerk.test"
ORIGIN = "http://localhost:5173"


def alembic_config(database_url: str) -> Config:
    config = Config(API_ROOT / "alembic.ini")
    config.attributes["database_url"] = database_url
    return config


@pytest.fixture(scope="session")
def database_url() -> str:
    """The owner connection: migrations, test setup and clean-up. Row-level security does not apply to it."""
    url = os.environ.get("OPSDESK_TEST_DATABASE_URL", DEFAULT_TEST_DATABASE_URL)
    name = make_url(url).database or ""
    # The migration tests drop every table. Never point them at a database that holds real data.
    if not name.endswith("_test"):
        pytest.exit(f"Refusing to run tests against database {name!r}: its name must end in '_test'.", returncode=2)
    return url


@pytest.fixture(scope="session")
def app_database_url(database_url: str) -> str:
    """The API's connection: the restricted role, so tests meet row-level security exactly as production does."""
    url = make_url(database_url).set(username=APP_ROLE, password=APP_ROLE_PASSWORD)
    return url.render_as_string(hide_password=False)


@pytest.fixture(scope="session")
def migrated(database_url: str) -> None:
    """Bring the test database to the latest migration, once per run, and let the restricted role log in."""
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

    async def enable_login() -> None:
        engine = create_async_engine(database_url, poolclass=NullPool)
        async with engine.begin() as connection:
            await connection.execute(sa.text(f"ALTER ROLE {APP_ROLE} LOGIN PASSWORD '{APP_ROLE_PASSWORD}'"))
        await engine.dispose()

    asyncio.run(enable_login())


# No account with any AI provider, whatever the machine's environment holds: no test may call one.
NO_KEYS: dict[str, Any] = {"anthropic_api_key": None, "openai_api_key": None, "gemini_api_key": None}


def with_keys(settings: Settings, **more: Any) -> Settings:
    """These settings on a server that has an account with every provider. The keys open nothing."""
    keys = {name: SecretStr(f"test-{name}") for name in NO_KEYS}
    return settings.model_copy(update=keys | more)


@pytest.fixture
def settings(database_url: str, app_database_url: str, tmp_path: Path) -> Settings:
    return Settings(
        env="test",
        files_dir=tmp_path / "files",
        log_json=True,
        database_url=app_database_url,
        database_admin_url=database_url,
        auth_issuer=ISSUER,
        # One model does everything, as the scripts of most tests are written. The tests of the smaller
        # model's share switch it on (``tests/test_economy.py``).
        ai_economy=False,
        _env_file=None,
        **NO_KEYS,
    )


class TokenSigner:
    """Stands in for the identity provider: signs tokens with a key whose public half the app trusts."""

    key_id = "test-key"

    def __init__(self) -> None:
        self.private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        public_jwk = jwt.algorithms.RSAAlgorithm.to_jwk(self.private_key.public_key(), as_dict=True)
        self.jwks: dict[str, Any] = {"keys": [{**public_jwk, "kid": self.key_id, "use": "sig", "alg": "RS256"}]}
        self.fetches = 0

    async def fetch(self, url: str) -> dict[str, Any]:
        self.fetches += 1
        return self.jwks

    def token(self, subject: str = "user_asha", **claims: Any) -> str:
        """A valid session token. Pass a claim as None to leave it out."""
        now = int(time.time())
        payload: dict[str, Any] = {
            "sub": subject,
            "iss": ISSUER,
            "azp": ORIGIN,
            "iat": now,
            "nbf": now - 5,
            "exp": now + 60,
            "email": f"{subject.removeprefix('user_')}@example.com",
            "email_verified": True,
            "name": subject.removeprefix("user_").title(),
        } | claims
        headers = {"kid": payload.pop("kid", self.key_id)}
        payload = {name: value for name, value in payload.items() if value is not None}
        return jwt.encode(payload, self.private_key, algorithm="RS256", headers=headers)

    def headers(self, subject: str = "user_asha", company_id: object = None, **claims: Any) -> dict[str, str]:
        """Request headers for a signed-in user, optionally acting in a company."""
        headers = {"Authorization": f"Bearer {self.token(subject, **claims)}"}
        if company_id is not None:
            headers["X-Company-ID"] = str(company_id)
        return headers


@pytest.fixture(autouse=True)
def reader_in_this_process(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> None:
    """An uploaded file is read in a process of its own, which takes a moment to start. Tests read it in
    a thread instead, with the same code. Mark a test ``real_reader`` to have the process."""
    if request.node.get_closest_marker("real_reader"):
        return

    async def read_here(path: Path, name: str, view: Path, *, seconds: float) -> Found:
        return await asyncio.to_thread(read, path, name, view)

    async def view_here(path: Path, name: str, *, seconds: float) -> dict[str, Any] | None:
        return await asyncio.to_thread(view, path, name)

    monkeypatch.setattr(files_service, "read_apart", read_here)
    monkeypatch.setattr(files_service, "view_apart", view_here)


@pytest.fixture(scope="session")
def signer() -> TokenSigner:
    return TokenSigner()


@pytest.fixture
async def app(settings: Settings, signer: TokenSigner) -> AsyncIterator[FastAPI]:
    app = create_app(settings)
    app.state.token_verifier = TokenVerifier.from_settings(settings, fetch=signer.fetch)
    yield app
    await app.state.replies.close()
    await app.state.db.dispose()


@pytest.fixture
async def client(app: FastAPI) -> AsyncIterator[AsyncClient]:
    # raise_app_exceptions=False: let the middleware turn unhandled errors into a 500 response, as in production.
    transport = ASGITransport(app=app, raise_app_exceptions=False)
    async with AsyncClient(transport=transport, base_url="http://test") as c:
        yield c


@pytest.fixture
async def session(migrated: None, database_url: str) -> AsyncIterator[AsyncSession]:
    """An owner session inside a transaction that is rolled back after the test.

    For tests of queries and constraints. Code under test may call ``commit()``: it only releases a savepoint.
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


@pytest.fixture
async def admin_db(migrated: None, database_url: str) -> AsyncIterator[Database]:
    """The owner connection, committing for real. Rows it writes are visible to the app under test."""
    db = Database(database_url, pooled=False)
    yield db
    await db.dispose()


@pytest.fixture
async def app_db(migrated: None, app_database_url: str) -> AsyncIterator[Database]:
    """The connection the API and the workflow engine use: the restricted role, under row-level security."""
    db = Database(app_database_url)
    yield db
    await db.dispose()


@pytest.fixture
def dsn(app_database_url: str) -> str:
    """The same connection as asyncpg itself takes it, for ``LISTEN``."""
    return make_url(app_database_url).set(drivername="postgresql").render_as_string(hide_password=False)


@pytest.fixture
def run_due(app_db: Database, dsn: str) -> Callable[[], Awaitable[int]]:
    """The engine's clock, moved by hand: hands out the repeating tasks that are due and says how many."""
    return Dispatcher(app_db, dsn, cast(Client, None), task_queue=TASK_QUEUE).run_due


@pytest.fixture
async def clean_database(admin_db: Database) -> AsyncIterator[None]:
    """For tests that commit (anything through the HTTP client): empty every table afterwards."""
    yield
    async with admin_db.session() as session:
        await session.execute(sa.text("DELETE FROM companies"))  # cascades to everything a company owns
        await session.execute(sa.text("DELETE FROM users"))


V1 = "/api/v1"


class Member:
    """A signed-in person acting in one company, over HTTP. Asha unless another name is given."""

    def __init__(self, client: AsyncClient, signer: TokenSigner, company_id: UUID, who: str = "asha") -> None:
        self.client = client
        self.signer = signer
        self.headers = signer.headers(f"user_{who}", company_id=company_id)
        self.company_id = company_id

    def as_(self, who: str) -> "Member":
        """The same company through another member's eyes."""
        return Member(self.client, self.signer, self.company_id, who)

    async def send(
        self, method: str, path: str, expect: int, *, json: Any = None, key: str | None = None, **params: Any
    ) -> Any:
        headers = self.headers | ({"Idempotency-Key": key} if key else {})
        response = await self.client.request(method, f"{V1}{path}", headers=headers, params=params, json=json)
        assert response.status_code == expect, response.text
        return response.json() if response.content else None

    async def get(self, path: str, expect: int = 200, **params: Any) -> Any:
        return await self.send("GET", path, expect, **params)

    async def post(self, path: str, json: Any = None, expect: int = 200, key: str | None = None) -> Any:
        return await self.send("POST", path, expect, json=json, key=key)

    async def patch(self, path: str, json: Any, expect: int = 200) -> Any:
        return await self.send("PATCH", path, expect, json=json)

    async def put(self, path: str, json: Any, expect: int = 200) -> Any:
        return await self.send("PUT", path, expect, json=json)

    async def delete(self, path: str, expect: int = 204) -> Any:
        return await self.send("DELETE", path, expect)

    async def all_pages(self, path: str, limit: int, **params: Any) -> list[list[dict[str, Any]]]:
        pages, cursor = [], None
        while True:
            page = await self.get(path, limit=limit, **params, **({"cursor": cursor} if cursor else {}))
            pages.append(page["items"])
            cursor = page["nextCursor"]
            if cursor is None:
                return pages


@pytest.fixture
async def demo(client: AsyncClient, signer: TokenSigner, admin_db: Database) -> Member:
    """The demo company, with Asha as an owner."""
    async with admin_db.session() as session:
        result = await seed_demo_company(session)
        assert result is not None
        await grant_demo_access(session, "asha@example.com")
    return Member(client, signer, result.company_id)


@pytest.fixture
async def acme(client: AsyncClient, signer: TokenSigner, migrated: None) -> Member:
    """A company Asha has just created: no agents, no tasks."""
    response = await client.post(f"{V1}/companies", headers=signer.headers("user_asha"), json={"name": "Acme Traders"})
    assert response.status_code == 201, response.text
    return Member(client, signer, UUID(response.json()["company"]["id"]))


async def add_member(db: Database, company_id: UUID, email: str, role: Role) -> User:
    """A member whose token ``signer.headers("user_<name>")`` matches by email (<name>@example.com)."""
    async with db.session() as session:
        user = await make_user(session, email)
        session.add(Membership(user_id=user.id, company_id=company_id, role=role))
    return user
