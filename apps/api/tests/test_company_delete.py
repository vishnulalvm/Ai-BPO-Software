"""Deleting a company: an owner names it, and it goes with everything it owns.

What is tested: who may, that a wrong name deletes nothing, that no row and no file of the company is left
while other companies and the people stay, that the providers are told to forget the company's connections,
that nothing is deleted when the files cannot be, and that a workflow which only waits is ended.
"""

import asyncio
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi import FastAPI

from opsdesk_api.core.config import Settings
from opsdesk_api.core.db import Database
from opsdesk_api.models import File, GoneTask, User
from opsdesk_api.modules.companies.closing import same_name
from opsdesk_api.modules.identity.enums import Role

from .conftest import V1, Member, add_member
from .connections import connect, connected
from .engine import Engine
from .files import upload
from .test_engine_runs import careful_agent, engine, new_task  # noqa: F401 (engine is a fixture)

pytestmark = pytest.mark.usefixtures("clean_database")

NAME = "Northstar Distribution"
# Every table that holds a company's rows.
OWNED = sa.text(
    "SELECT table_name FROM information_schema.columns WHERE table_schema = 'public' AND column_name = 'company_id'"
)


async def rows_of(db: Database, company_id: Any) -> dict[str, int]:
    """How many rows each table still holds for the company. Only tables that hold any."""
    left: dict[str, int] = {}
    async with db.session() as session:
        for table in (await session.scalars(OWNED)).all():
            count = await session.scalar(
                sa.text(f'SELECT count(*) FROM "{table}" WHERE company_id = :company'),  # noqa: S608 (a table's name)
                {"company": company_id},
            )
            if count:
                left[table] = count
        if await session.scalar(sa.text("SELECT count(*) FROM companies WHERE id = :company"), {"company": company_id}):
            left["companies"] = 1
    return left


async def companies_of(member: Member) -> list[str]:
    me = (await member.client.get(f"{V1}/me", headers=member.signer.headers("user_asha"))).json()
    return [membership["company"]["name"] for membership in me["memberships"]]


def test_the_name_is_the_one_typed_give_or_take_capitals_and_spaces() -> None:
    assert same_name("  northstar   distribution ", NAME)
    assert not same_name("Northstar", NAME)
    assert not same_name("", NAME)


async def test_only_an_owner_deletes_the_company_and_only_by_its_name(demo: Member, admin_db: Database) -> None:
    for name, role in (("nina", Role.ADMIN), ("vera", Role.VIEWER)):
        await add_member(admin_db, demo.company_id, f"{name}@example.com", role)
    before = await rows_of(admin_db, demo.company_id)

    for member in (demo.as_("nina"), demo.as_("vera")):
        refused = await member.post("/company/delete", {"name": NAME}, expect=403)
        assert refused["permission"] == "company.delete"
    wrong = await demo.post("/company/delete", {"name": "Acme Traders"}, expect=422)

    assert wrong["detail"] == "Type the company's name as it is written: Northstar Distribution"
    assert await rows_of(admin_db, demo.company_id) == before


async def test_a_deleted_company_leaves_nothing_but_its_people(
    demo: Member, acme: Member, app: FastAPI, settings: Settings, admin_db: Database
) -> None:
    google = connected(app, settings)
    await connect(demo, google)
    file = await upload(demo)
    theirs = await upload(acme)
    async with admin_db.session() as session:
        keys = {str(row.id): row.storage_key for row in await session.scalars(sa.select(File))}
    storage = app.state.storage
    assert await storage.size(keys[file["id"]]) is not None
    held = await rows_of(admin_db, demo.company_id)
    assert {"tasks", "agents", "audit_log", "files", "integration_credentials", "memberships"} <= set(held)
    others = await rows_of(admin_db, acme.company_id)

    await demo.post("/company/delete", {"name": " northstar distribution"}, expect=204)

    assert await rows_of(admin_db, demo.company_id) == {}
    assert await storage.size(keys[file["id"]]) is None
    assert google.revoked == ["refresh-1"]  # Google is told to forget what it gave
    # The other company is as it was, with its file, and the person is still a person there.
    assert await rows_of(admin_db, acme.company_id) == others
    assert await storage.size(keys[theirs["id"]]) is not None
    assert await companies_of(demo) == ["Acme Traders"]
    async with admin_db.session() as session:
        assert (
            await session.scalar(sa.select(sa.func.count()).select_from(User).where(User.email == "asha@example.com"))
            == 1
        )
    # Nothing answers for the company any more.
    await demo.get("/tasks", expect=403)
    await demo.post("/company/delete", {"name": NAME}, expect=403)


async def test_nothing_is_deleted_when_the_files_cannot_be(
    demo: Member, app: FastAPI, admin_db: Database, monkeypatch: pytest.MonkeyPatch
) -> None:
    await upload(demo)
    before = await rows_of(admin_db, demo.company_id)

    async def down(*keys: str) -> None:
        raise OSError("the bucket does not answer")

    monkeypatch.setattr(app.state.storage, "delete", down)

    refused = await demo.post("/company/delete", {"name": NAME}, expect=503)

    assert refused["detail"] == (
        "The company's files could not be deleted just now, so the company was not deleted. Try again in a minute."
    )
    assert await rows_of(admin_db, demo.company_id) == before
    monkeypatch.undo()
    await demo.post("/company/delete", {"name": NAME}, expect=204)
    assert await rows_of(admin_db, demo.company_id) == {}


async def test_a_workflow_that_waits_for_a_person_ends_with_its_company(
    demo: Member,
    engine: Engine,  # noqa: F811 (the fixture)
    admin_db: Database,
) -> None:
    task_id = await new_task(demo, await careful_agent(demo))
    await engine.until(demo, task_id, "waiting_approval")
    assert await engine.running(task_id)

    await demo.post("/company/delete", {"name": NAME}, expect=204)

    async with admin_db.session() as session:
        waiting = set(await session.scalars(sa.select(GoneTask.task_id)))
    assert task_id in {str(found) for found in waiting}
    while await engine.dispatcher.release():
        pass
    async with asyncio.timeout(10):
        while await engine.running(task_id):  # noqa: ASYNC110 (Temporal says so when it is asked)
            await asyncio.sleep(0.02)
    async with admin_db.session() as session:
        assert list(await session.scalars(sa.select(GoneTask.task_id))) == []
    # Asked again, with nothing left to end: nothing happens.
    assert await engine.dispatcher.release() == 0
