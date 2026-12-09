"""The office computer: pairing it with a code, hearing how it is, asking it to do things."""

import asyncio
from datetime import timedelta
from typing import Any
from uuid import UUID

import pytest
import sqlalchemy as sa
from fastapi import FastAPI

from opsdesk_api.core.db import Database, utcnow
from opsdesk_api.modules.devices.enums import CommandStatus
from opsdesk_api.modules.devices.models import Device, DeviceCommand, PairingCode
from opsdesk_api.modules.devices.service import (
    Office,
    RefusedError,
    UnansweredError,
    UnreachableError,
    clean_code,
    digest,
)
from opsdesk_api.modules.identity.enums import Role
from opsdesk_api.modules.integrations.enums import IntegrationKind

from .conftest import V1, Member, add_member
from .office import Computer, paired

pytestmark = pytest.mark.usefixtures("clean_database")

TALLY, FOLDERS = IntegrationKind.TALLY, IntegrationKind.FOLDERS


def office_of(app: FastAPI) -> Office:
    found: Office = app.state.office
    return found


async def standing(member: Member) -> dict[str, tuple[str, str | None, str | None]]:
    return {
        one["kind"]: (one["status"], one["account"], one["note"])
        for one in await member.get("/integrations")
        if one["kind"] in ("tally", "folders")
    }


# Pairing


async def test_a_new_company_can_connect_tally_and_folders_through_a_computer(acme: Member) -> None:
    listed = {one["kind"]: one for one in await acme.get("/integrations")}

    assert {kind: (one["status"], one["way"], one["connectable"]) for kind, one in listed.items()} == {
        "gmail": ("not_connected", "account", False),  # this server is not registered with Google
        "sheets": ("not_connected", "account", False),
        "excel": ("not_connected", "account", False),
        "tally": ("not_connected", "computer", True),
        "folders": ("not_connected", "computer", True),
    }
    assert (
        listed["tally"]["permissions"][0]
        == "Read ledgers, vouchers and stock items of the company that is open in Tally"
    )
    assert await acme.get("/devices") == []
    # They are not connected by signing in anywhere.
    refused = await acme.post(f"/integrations/{listed['tally']['id']}/connect", expect=409)
    assert refused["detail"].startswith("Tally is connected through the office computer")


async def test_a_computer_is_paired_with_a_code_and_says_how_it_is(
    demo: Member, client: Any, admin_db: Database
) -> None:
    made = await demo.post("/devices/pairing-code")
    assert (len(made["code"]), made["code"][4]) == (9, "-")
    computer = Computer(client)

    # Typed in lower case and without the dash, it is the same code.
    told = await computer.pair(demo, code=made["code"].replace("-", "").lower())

    assert (told["name"], told["company"]) == ("OFFICE-PC", "Northstar Distribution")
    assert told["token"].startswith("opd_")
    async with admin_db.session() as session:
        [kept] = (await session.scalars(sa.select(Device))).all()
        codes = (await session.scalars(sa.select(PairingCode))).all()
    # Neither the token nor the code can be read back from the database, and the code is used up.
    assert (kept.token_hash, codes) == (digest(told["token"]), [])
    assert told["token"] not in str(vars(kept))
    await computer.pair(demo, code=made["code"], expect=404)

    # Before it has said anything, nothing is connected yet.
    assert await standing(demo) == {"tally": ("not_connected", None, None), "folders": ("not_connected", None, None)}

    work = await computer.poll()

    assert work == {"commands": [], "watch": []}
    assert await standing(demo) == {
        "tally": ("connected", "Northstar Distribution on OFFICE-PC", None),
        "folders": ("connected", "Invoices, Statements on OFFICE-PC", None),
    }
    [seen] = await demo.get("/devices")
    assert (seen["name"], seen["online"], seen["version"], seen["platform"]) == (
        "OFFICE-PC",
        True,
        "0.1.0",
        "Windows-11",
    )
    assert seen["tally"] == {
        "reachable": True,
        "company": "Northstar Distribution",
        "companies": ["Northstar Distribution"],
        "problem": None,
    }
    assert seen["folders"] == [{"name": "Invoices", "problem": None}, {"name": "Statements", "problem": None}]
    assert "token" not in str(seen)
    feed = [line["message"] for line in (await demo.get("/activity"))["items"]]
    assert "Asha connected the office computer “OFFICE-PC”" in feed


async def test_a_code_that_is_wrong_old_or_replaced_pairs_nothing(
    demo: Member, client: Any, admin_db: Database, app: FastAPI
) -> None:
    office_of(app)._pause = 0
    computer = Computer(client)
    first = (await demo.post("/devices/pairing-code"))["code"]
    second = (await demo.post("/devices/pairing-code"))["code"]

    wrong = await computer.pair(demo, code="AAAA-AAAA", expect=404)
    assert wrong["detail"] == (
        "This code is not valid, or it has run out. Get a new one in Opsdesk: Settings, Integrations."
    )
    await computer.pair(demo, code=first, expect=404)  # a new code ends the one before

    async with admin_db.session() as session:
        await session.execute(sa.update(PairingCode).values(expires_at=utcnow() - timedelta(seconds=1)))
    await computer.pair(demo, code=second, expect=404)  # ten minutes are over
    assert await demo.get("/devices") == []
    assert clean_code(" k7qm-2xfd ") == "K7QM2XFD"


async def test_who_may_pair_and_remove_a_computer(demo: Member, admin_db: Database) -> None:
    await add_member(admin_db, demo.company_id, "omar@example.com", Role.OPERATOR)
    omar = demo.as_("omar")
    computer = await paired(demo)

    await omar.post("/devices/pairing-code", expect=403)
    await omar.delete(f"/devices/{computer.id}", expect=403)
    assert [one["name"] for one in await omar.get("/devices")] == ["OFFICE-PC"]  # everybody may see it


async def test_a_second_computer_takes_the_place_of_the_first(demo: Member, client: Any) -> None:
    old = await paired(demo, "OLD-PC")
    new = await paired(demo, "NEW-PC")

    assert [one["name"] for one in await demo.get("/devices")] == ["NEW-PC"]
    refused = await old.poll(expect=401)
    assert refused["detail"].startswith("This computer is not connected to Opsdesk any more.")
    assert (await new.poll())["commands"] == []
    feed = [line["message"] for line in (await demo.get("/activity"))["items"]]
    assert "Asha connected the office computer “NEW-PC”, in place of “OLD-PC”" in feed


async def test_a_removed_computer_is_shut_out(demo: Member) -> None:
    computer = await paired(demo)

    await demo.delete(f"/devices/{computer.id}")

    await computer.poll(expect=401)
    assert await demo.get("/devices") == []
    assert await standing(demo) == {"tally": ("not_connected", None, None), "folders": ("not_connected", None, None)}
    await demo.delete(f"/devices/{computer.id}", expect=404)
    feed = [line["message"] for line in (await demo.get("/activity"))["items"]]
    assert "Asha removed the office computer “OFFICE-PC”" in feed


async def test_a_request_without_a_good_token_gets_nothing(demo: Member, client: Any) -> None:
    await paired(demo)
    stranger = Computer(client)

    for token in ("", "opd_not-a-token", "Bearer"):
        stranger.token = token
        await stranger.poll(expect=401)
    response = await client.post(f"{V1}/connector/poll", json={})
    assert response.status_code == 401


# How it is


async def test_what_the_computer_says_becomes_the_integrations_state(demo: Member) -> None:
    computer = await paired(demo)

    computer.health["tally"] = {
        "reachable": False,
        "company": "Northstar Distribution",
        "problem": "Tally does not answer on this computer. Open Tally and switch on its server.",
    }
    computer.health["folders"] = [{"name": "Invoices", "problem": "The folder D:\\Scans is not there any more."}]
    await computer.poll()
    assert await standing(demo) == {
        "tally": (
            "attention",
            "Northstar Distribution on OFFICE-PC",
            "Tally does not answer on this computer. Open Tally and switch on its server.",
        ),
        "folders": ("attention", "Invoices on OFFICE-PC", "The folder D:\\Scans is not there any more."),
    }

    # Tally was never set up there, and no folder is shared.
    computer.health["tally"], computer.health["folders"] = None, []
    await computer.poll()
    assert await standing(demo) == {"tally": ("not_connected", None, None), "folders": ("not_connected", None, None)}

    computer.health["folders"] = [{"name": name} for name in ("A", "B", "C", "D", "E")]
    await computer.poll()
    assert (await standing(demo))["folders"] == ("connected", "A, B, C and 2 more on OFFICE-PC", None)

    # What a computer sends is read with limits.
    computer.health["folders"] = [{"name": "x" * 500}]
    await computer.poll(expect=422)


async def test_a_computer_that_goes_quiet_needs_attention_until_it_is_back(
    demo: Member, app: FastAPI, admin_db: Database
) -> None:
    computer = await paired(demo)
    office = office_of(app)
    assert await office.sweep() == 0

    async with admin_db.session() as session:
        await session.execute(sa.update(Device).values(last_seen_at=utcnow() - timedelta(minutes=5)))

    assert await office.sweep() == 1
    assert await office.sweep() == 0  # said once
    note = (
        "The office computer “OFFICE-PC” is not reachable. Check that it is switched on and online, and that "
        "Opsdesk Connector is running on it."
    )
    assert await standing(demo) == {
        "tally": ("attention", "Northstar Distribution on OFFICE-PC", note),
        "folders": ("attention", "Invoices, Statements on OFFICE-PC", note),
    }
    assert (await demo.get("/devices"))[0]["online"] is False

    await computer.poll()

    assert (await standing(demo))["tally"] == ("connected", "Northstar Distribution on OFFICE-PC", None)
    assert (await demo.get("/devices"))[0]["online"] is True


# Asking it to do things


async def test_a_command_is_collected_done_and_answered(demo: Member, app: FastAPI) -> None:
    computer = await paired(demo)
    office = office_of(app)

    async with computer.at_work(lambda command: {"heard": command["payload"]["words"]}):
        answer = await office.ask(demo.company_id, "tally", "find_ledgers", {"words": "mehta"})

    assert answer == {"heard": "mehta"}
    [command] = computer.taken
    assert (command["adapter"], command["command"], command["payload"]) == ("tally", "find_ledgers", {"words": "mehta"})
    assert command["key"].startswith("once-")


async def test_what_the_computer_refuses_is_passed_on_in_its_words(demo: Member, app: FastAPI) -> None:
    computer = await paired(demo)

    async with computer.at_work(lambda command: "Ledger “Mehta Traders” does not exist in Tally."):
        with pytest.raises(RefusedError) as refused:
            await office_of(app).ask(demo.company_id, "tally", "post_voucher", {})

    assert refused.value.reason == "Ledger “Mehta Traders” does not exist in Tally."


async def test_nothing_is_asked_of_a_computer_that_is_not_there(
    demo: Member, acme: Member, app: FastAPI, admin_db: Database
) -> None:
    office = office_of(app)
    with pytest.raises(UnreachableError) as none:
        await office.ask(acme.company_id, "tally", "find_ledgers", {})
    assert none.value.reason.startswith("No office computer is connected.")

    await paired(demo)
    async with admin_db.session() as session:
        await session.execute(sa.update(Device).values(last_seen_at=utcnow() - timedelta(minutes=5)))
    with pytest.raises(UnreachableError) as offline:
        await office.ask(demo.company_id, "tally", "find_ledgers", {})
    assert offline.value.reason == (
        "The office computer “OFFICE-PC” is not reachable right now. It must be switched on and online, with "
        "Opsdesk Connector running."
    )
    async with admin_db.session() as session:
        assert (await session.scalars(sa.select(DeviceCommand))).all() == []


async def test_a_command_nobody_collects_is_cancelled_and_never_done_later(
    demo: Member, app: FastAPI, admin_db: Database
) -> None:
    computer = await paired(demo)

    with pytest.raises(UnreachableError) as late:
        await office_of(app).ask(demo.company_id, "tally", "post_voucher", {}, key="voucher-1", seconds=0.1)

    assert late.value.reason == "The office computer “OFFICE-PC” did not take this up in 0 seconds. Nothing was done."
    assert (await computer.poll())["commands"] == []
    async with admin_db.session() as session:
        [command] = (await session.scalars(sa.select(DeviceCommand))).all()
    assert command.status is CommandStatus.CANCELLED


async def test_work_with_a_key_is_one_command_however_often_it_is_asked(
    demo: Member, app: FastAPI, admin_db: Database
) -> None:
    computer = await paired(demo)
    office = office_of(app)
    asking = asyncio.create_task(office.ask(demo.company_id, "tally", "post_voucher", {"n": 1}, key="v-1", seconds=0.3))
    while not computer.taken:
        await computer.poll()
        await asyncio.sleep(0.01)

    # The computer took it and says nothing: whether the voucher is posted is not known.
    with pytest.raises(UnansweredError) as unknown:
        await asking
    assert unknown.value.reason == (
        "The office computer “OFFICE-PC” took this up and has not answered in 0 seconds. Whether it was done "
        "is not known yet."
    )

    # It went down with the work in its hands. When it asks again it is handed the same command.
    [again] = (await computer.poll())["commands"]
    assert again["id"] == computer.taken[0]["id"]
    await computer.answer(again, {"voucher": "42"})
    await computer.answer(again, {"voucher": "43"})  # a repeated answer changes nothing

    # The step runs again with the same key: the answer is there, and the computer is not asked.
    assert await office.ask(demo.company_id, "tally", "post_voucher", {"n": 1}, key="v-1") == {"voucher": "42"}
    assert (await computer.poll())["commands"] == []
    async with admin_db.session() as session:
        assert len((await session.scalars(sa.select(DeviceCommand))).all()) == 1


async def test_work_that_was_refused_or_given_up_is_asked_anew(demo: Member, app: FastAPI) -> None:
    computer = await paired(demo)
    office = office_of(app)

    async with computer.at_work(lambda command: "Ledger “Mehta Traders” does not exist in Tally."):
        with pytest.raises(RefusedError):
            await office.ask(demo.company_id, "tally", "post_voucher", {"try": 1}, key="v-2")
    # Someone creates the ledger, and the task is tried again.
    async with computer.at_work(lambda command: {"voucher": "7", "try": command["payload"]["try"]}):
        assert await office.ask(demo.company_id, "tally", "post_voucher", {"try": 2}, key="v-2") == {
            "voucher": "7",
            "try": 2,
        }

    with pytest.raises(UnreachableError):
        await office.ask(demo.company_id, "tally", "post_voucher", {}, key="v-3", seconds=0.05)
    async with computer.at_work(lambda command: {"voucher": "8"}):
        assert await office.ask(demo.company_id, "tally", "post_voucher", {}, key="v-3") == {"voucher": "8"}


async def test_a_waiting_computer_is_woken_when_there_is_work(demo: Member, app: FastAPI) -> None:
    computer = await paired(demo)
    office = office_of(app)
    waiting = asyncio.create_task(computer.poll(wait=20))
    await asyncio.sleep(0.1)
    assert not waiting.done()

    asking = asyncio.create_task(office.ask(demo.company_id, "folders", "list", {"folder": "Invoices"}))
    await asyncio.sleep(0.1)
    office.hub.wake(UUID(computer.id))  # what the relay does when PostgreSQL says so

    [command] = (await asyncio.wait_for(waiting, 2))["commands"]
    await computer.answer(command, {"files": []})
    assert await asking == {"files": []}


async def test_one_companys_computer_sees_nothing_of_another(demo: Member, acme: Member, app: FastAPI) -> None:
    ours, theirs = await paired(demo), await paired(acme, "ACME-PC")
    office = office_of(app)
    asking = asyncio.create_task(office.ask(demo.company_id, "tally", "find_ledgers", {}, seconds=2))
    await asyncio.sleep(0.05)

    assert (await theirs.poll())["commands"] == []
    [command] = (await ours.poll())["commands"]
    await theirs.call(f"/commands/{command['id']}/result", 404, json={"ok": True, "result": {"stolen": True}})
    await ours.answer(command, {"ledgers": []})

    assert await asking == {"ledgers": []}
    assert [one["name"] for one in await acme.get("/devices")] == ["ACME-PC"]


async def test_old_commands_are_cleared_out(demo: Member, app: FastAPI, admin_db: Database) -> None:
    computer = await paired(demo)
    async with computer.at_work(lambda command: {}):
        await office_of(app).ask(demo.company_id, "tally", "find_ledgers", {})
        await office_of(app).ask(demo.company_id, "tally", "find_ledgers", {})
    async with admin_db.session() as session:
        first = (await session.scalars(sa.select(DeviceCommand).order_by(DeviceCommand.created_at))).first()
        assert first is not None
        first.created_at = utcnow() - timedelta(days=3)

    await office_of(app).sweep()

    async with admin_db.session() as session:
        assert len((await session.scalars(sa.select(DeviceCommand))).all()) == 1
