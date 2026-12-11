"""The development sign-in: the API acts as one configured person, with no identity provider."""

from collections.abc import AsyncIterator

import pytest
from httpx import ASGITransport, AsyncClient
from pydantic import ValidationError

from opsdesk_api.core.config import Settings
from opsdesk_api.core.db import Database
from opsdesk_api.main import create_app
from opsdesk_api.openapi import openapi_document
from opsdesk_api.seed.loader import grant_demo_access, seed_demo_company

from .conftest import TokenSigner

pytestmark = pytest.mark.usefixtures("clean_database")
V1 = "/api/v1"
EMAIL = "meera@northstar.example"


@pytest.fixture
async def local_client(settings: Settings, migrated: None) -> AsyncIterator[AsyncClient]:
    """The app as a developer runs it without Clerk: no issuer, a development sign-in instead."""
    app = create_app(settings.model_copy(update={"auth_issuer": None, "dev_login_email": f" {EMAIL.title()} "}))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
        yield client
    await app.state.db.dispose()


async def test_requests_need_no_token_and_act_as_the_configured_person(
    local_client: AsyncClient, admin_db: Database
) -> None:
    async with admin_db.session() as session:
        await seed_demo_company(session)

    me = (await local_client.get(f"{V1}/me")).json()

    # The demo company's owner row was waiting; the development sign-in found it by email.
    assert me["user"] == {"id": me["user"]["id"], "email": EMAIL, "name": "Meera Kulkarni"}
    (membership,) = me["memberships"]
    assert (membership["company"]["name"], membership["role"]) == ("Northstar Distribution", "owner")
    headers = {"X-Company-ID": membership["company"]["id"]}
    tasks = await local_client.get(f"{V1}/tasks", headers=headers, params={"limit": 200})
    assert len(tasks.json()["items"]) == 20


async def test_a_person_nobody_knows_is_created_and_starts_with_no_company(local_client: AsyncClient) -> None:
    first = (await local_client.get(f"{V1}/me")).json()
    again = (await local_client.get(f"{V1}/me")).json()

    assert first["user"]["name"] == "meera"
    assert first["memberships"] == []
    assert again["user"]["id"] == first["user"]["id"]
    created = await local_client.post(f"{V1}/companies", json={"name": "Acme Traders"})
    assert created.status_code == 201


async def test_the_person_is_called_by_the_name_that_was_set(settings: Settings, migrated: None) -> None:
    async def name_with(name: str | None) -> str:
        local = settings.model_copy(update={"auth_issuer": None, "dev_login_email": EMAIL, "dev_login_name": name})
        app = create_app(local)
        try:
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as client:
                return str((await client.get(f"{V1}/me")).json()["user"]["name"])
        finally:
            await app.state.db.dispose()

    assert await name_with("  Meera Kulkarni ") == "Meera Kulkarni"
    # The name is a setting, so changing it there changes it here. Taking the setting away changes nothing.
    assert await name_with("Meera K. Kulkarni") == "Meera K. Kulkarni"
    assert await name_with(None) == "Meera K. Kulkarni"
    assert await name_with("   ") == "Meera K. Kulkarni"


async def test_the_row_stays_free_for_a_real_sign_in_later(
    local_client: AsyncClient, admin_db: Database, client: AsyncClient, signer: TokenSigner
) -> None:
    async with admin_db.session() as session:
        await seed_demo_company(session)
        await grant_demo_access(session, EMAIL)
    local_id = (await local_client.get(f"{V1}/me")).json()["user"]["id"]

    # `client` is the same database behind a real token check. The provider vouches for the same address.
    real = await client.get(f"{V1}/me", headers=signer.headers("user_meera", email=EMAIL))

    assert real.status_code == 200, real.text
    assert real.json()["user"]["id"] == local_id


async def test_a_token_is_still_checked_when_one_is_sent(local_client: AsyncClient) -> None:
    response = await local_client.get(f"{V1}/me", headers={"Authorization": "Bearer something"})

    assert response.status_code == 401


@pytest.mark.parametrize("env", ["staging", "production"])
def test_the_development_sign_in_cannot_be_deployed(env: str) -> None:
    with pytest.raises(ValidationError, match="local development only"):
        Settings(
            _env_file=None,
            env=env,
            database_url="postgresql+asyncpg://app@db/opsdesk",
            dev_login_email=EMAIL,
        )


def test_the_development_sign_in_and_a_real_issuer_exclude_each_other() -> None:
    with pytest.raises(ValidationError, match="not both"):
        Settings(_env_file=None, auth_issuer="https://clerk.test", dev_login_email=EMAIL)


def test_the_openapi_document_is_stable_and_lists_the_read_endpoints() -> None:
    document = openapi_document()

    assert document == openapi_document()
    for path in ("/api/v1/tasks", "/api/v1/tasks/{task_id}", "/api/v1/agents", "/api/v1/usage", "/api/v1/me"):
        assert f'"{path}"' in document
