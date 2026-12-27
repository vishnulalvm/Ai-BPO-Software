"""The office computer's shared folders: a new file starts the workflow that waits for it, and agents
list, fetch and save files there."""

import asyncio
from typing import Any
from uuid import UUID

import pytest
import sqlalchemy as sa
from fastapi import FastAPI

from opsdesk_api.core.config import Settings
from opsdesk_api.core.db import Database
from opsdesk_api.engine.plan import Node
from opsdesk_api.modules.devices.models import DeviceCommand
from opsdesk_api.modules.integrations.enums import IntegrationKind
from opsdesk_api.runtime.chat import ToolCall
from opsdesk_api.runtime.guard import MATERIAL, TASK
from opsdesk_api.runtime.office import folder_tools
from opsdesk_api.runtime.tools import NEEDS_APPROVAL, Reach, Toolbox

from .ai import asks, did
from .conftest import Member, with_keys
from .connections import integration
from .files import invoice_pdf, locked_pdf
from .office import Computer, paired
from .test_ai_agent import Desk, desk  # noqa: F401 (the fixture)
from .test_engine_runs import agent_named, log, new_task
from .test_workspace_writes import ACTION, graph, new_agent_body

pytestmark = pytest.mark.usefixtures("clean_database")

FOLDERS = IntegrationKind.FOLDERS


@pytest.fixture
async def computer(demo: Member) -> Computer:
    return await paired(demo)


async def folder_agent(member: Member, name: str = "Intake Agent", detail: str = "Invoices") -> dict[str, Any]:
    """An agent whose workflow starts when a file arrives, with the company's Local folders among its tools."""
    folders = await integration(member, FOLDERS)
    trigger = {"id": "t", "kind": "trigger", "config": {"source": "New file in folder", "detail": detail}}
    body = await new_agent_body(
        member, name=name, approvalPolicy="autonomous", tools=[folders["id"]], workflow=graph(trigger, ACTION)
    )
    agent: dict[str, Any] = (await member.post("/agents", body, expect=201))["agent"]
    return agent


async def tasks_of(member: Member, agent: dict[str, Any]) -> list[dict[str, Any]]:
    found = (await member.get("/tasks", agentId=agent["id"]))["items"]
    return sorted(found, key=lambda task: task["createdAt"])


# A file arrives


async def test_the_computer_is_told_which_folders_someone_waits_on(demo: Member, computer: Computer) -> None:
    assert (await computer.poll())["watch"] == []

    agent = await folder_agent(demo, detail="  invoices ")  # as a person typed it
    assert (await computer.poll())["watch"] == ["Invoices"]

    await folder_agent(demo, "Everything Agent", detail="")  # no folder named: every shared folder
    assert (await computer.poll())["watch"] == ["Invoices", "Statements"]

    # An agent that is switched off waits for nothing; nor does one whose folder this computer does not share.
    for one in await demo.get("/agents"):
        if one["name"] == "Everything Agent":
            await demo.patch(f"/agents/{one['id']}", {"version": one["version"], "enabled": False})
    assert (await computer.poll())["watch"] == ["Invoices"]
    await demo.patch(f"/agents/{agent['id']}", {"version": agent["version"], "tools": []})
    assert (await computer.poll())["watch"] == []


async def test_a_file_that_arrives_becomes_a_task_with_the_file_on_it(
    demo: Member, computer: Computer, app_db: Database, settings: Settings
) -> None:
    agent = await folder_agent(demo)
    data = invoice_pdf()

    arrived = await computer.file("Invoices", "Mehta March.pdf", data)

    assert arrived == {"tasks": 1, "refusal": None}
    [task] = await tasks_of(demo, agent)
    assert (task["title"], task["category"]) == ("Mehta March.pdf", "File")
    assert task["source"] == {"document": "Mehta March.pdf", "channel": "Local folders"}
    full = await demo.get(f"/tasks/{task['id']}")
    assert [file["name"] for file in full["files"]] == ["Mehta March.pdf"]
    assert "Task created by a file in the folder “Invoices” on OFFICE-PC" in log(full)
    assert full["steps"][0]["detail"] == "Arrived in a shared folder"

    # The same file sent again (the computer did not hear the answer) starts nothing.
    assert await computer.file("Invoices", "Mehta March.pdf", data) == {"tasks": 0, "refusal": None}
    # The same name with other content is another file.
    assert (await computer.file("Invoices", "Mehta March.pdf", invoice_pdf() + b"\n"))["tasks"] == 1
    assert len(await tasks_of(demo, agent)) == 2

    # The agent is told that a file started this, and reads the file's name as content.
    at = Desk(app_db, demo, with_keys(settings), task["id"], did("Read."))
    await at.act(Node("a", "action", "Read the invoice"))
    asked = at.said
    assert "started by a file that was put in one of the company's shared folders (Local folders)" in asked
    assert asked.index(f"<{MATERIAL}>\nTitle: Mehta March.pdf") > asked.index(f"</{TASK}>")


async def test_every_agent_that_waits_on_the_folder_gets_the_file(demo: Member, computer: Computer) -> None:
    first, other = await folder_agent(demo), await folder_agent(demo, "Bank Agent", detail="Statements")
    # A folder nobody waits on: the file is taken note of and starts nothing.
    assert await computer.file("Payroll", "march.pdf", invoice_pdf()) == {"tasks": 0, "refusal": None}
    second = await folder_agent(demo, "Archive Agent", detail="")

    assert (await computer.file("Invoices", "invoice.pdf", invoice_pdf()))["tasks"] == 2

    assert [len(await tasks_of(demo, agent)) for agent in (first, second, other)] == [1, 1, 0]


async def test_a_file_that_cannot_be_read_is_refused_and_the_feed_says_so(demo: Member, computer: Computer) -> None:
    agent = await folder_agent(demo)

    data = locked_pdf()
    locked = await computer.file("Invoices", "locked.pdf", data)
    wrong = await computer.file("Invoices", "setup.exe", b"MZ")

    assert locked["tasks"] == wrong["tasks"] == 0
    assert locked["refusal"] == "“locked.pdf” is protected with a password. Remove the password, then attach it again."
    assert wrong["refusal"].startswith("“setup.exe” cannot be opened: Opsdesk does not read .exe files")
    assert await tasks_of(demo, agent) == []
    feed = [line["message"] for line in (await demo.get("/activity"))["items"]]
    assert any(
        line.startswith("A file in the folder “Invoices” on OFFICE-PC was not taken. “locked.pdf” is protected")
        for line in feed
    )
    # Sent again, it is not looked at again.
    again = await computer.file("Invoices", "locked.pdf", data)
    assert again == {"tasks": 0, "refusal": None}


async def test_a_file_larger_than_opsdesk_keeps_is_not_read_in(demo: Member, computer: Computer, app: FastAPI) -> None:
    await folder_agent(demo)
    app.state.settings = app.state.settings.model_copy(update={"files_max_mb": 1})

    refused = await computer.file("Invoices", "huge.pdf", b"%PDF-1.4" + b"0" * (1024 * 1024), expect=422)

    assert refused["detail"] == "“huge.pdf” is larger than 1 MB, the largest file Opsdesk keeps."


# The tools


class Shelf:
    """The folder tools of one step, called as a model would call them."""

    def __init__(self, app: FastAPI, db: Database, member: Member, task_id: str | None, *, may_change: bool) -> None:
        hands = app.state.hands
        tools = folder_tools(
            hands.office, hands.keeper, account="Invoices on OFFICE-PC", agent="Accounts Agent", in_task=bool(task_id)
        )
        reach = Reach(db, member.company_id, UUID(task_id) if task_id else None, step="a")
        self.box = Toolbox(tools, reach, may_change_things=may_change)
        self.names = [spec.name for spec in self.box.specs]
        self.task = task_id

    async def call(self, tool: str, /, **args: Any) -> str:
        result = await self.box.call(ToolCall("call-1", tool, args))
        if result.failed:
            return result.text
        assert result.text.startswith(f"<{MATERIAL}>\n")  # what a folder holds is content
        return result.text.removeprefix(f"<{MATERIAL}>\n").removesuffix(f"\n</{MATERIAL}>")


@pytest.fixture
async def shelf(app: FastAPI, app_db: Database, demo: Member, computer: Computer) -> Shelf:
    task = await new_task(demo, await agent_named(demo, "Accounts Agent"))
    return Shelf(app, app_db, demo, task, may_change=True)


def as_the_folder(files: dict[str, bytes], saved: dict[str, str], computer: Computer) -> Any:
    """What the connector answers, for a folder that holds ``files``. ``fetch`` sends the file itself."""

    def answer(command: dict[str, Any]) -> dict[str, Any] | str:
        payload = command["payload"]
        if payload.get("folder", "").casefold() != "invoices":
            return f"No folder is shared as “{payload.get('folder')}” on this computer. Shared: “Invoices”."
        if command["command"] == "list":
            listed = [{"name": name, "size": len(data), "modified": 1_765_000_000} for name, data in files.items()]
            return {"folder": "Invoices", "files": listed, "more": 0}
        if command["command"] == "save":
            if payload["name"] in saved or payload["name"] in files:
                return f"“{payload['name']}” was not saved: the folder “Invoices” already has a file of that name."
            saved[payload["name"]] = payload["text"]
            return {"folder": "Invoices", "name": payload["name"], "size": len(payload["text"])}
        return f"There is no file “{payload.get('name')}” in the folder “Invoices”."

    return answer


async def test_a_folder_is_listed_and_a_file_is_saved_once(shelf: Shelf, computer: Computer, demo: Member) -> None:
    assert shelf.names == ["list_folder", "fetch_folder_file", "save_to_folder"]
    saved: dict[str, str] = {}

    async with computer.at_work(as_the_folder({"march.pdf": b"%PDF" * 500}, saved, computer)):
        listed = await shelf.call("list_folder", folder="invoices")
        missing = await shelf.call("list_folder", folder="Payroll")
        done = await shelf.call("save_to_folder", folder="Invoices", name="posted.csv", text="Voucher,Amount\n")
        again = await shelf.call("save_to_folder", folder="Invoices", name="posted.csv", text="Voucher,Amount\n")
        taken = await shelf.call("save_to_folder", folder="Invoices", name="posted.csv", text="Other\n")
        empty = await shelf.call("save_to_folder", folder="Invoices", name="empty.csv", text="")

    assert listed == (
        "The folder “Invoices”, newest first, each file as “name | size | changed”:\n"
        "march.pdf | 2 KB | 2025-12-06 05:46 UTC"
    )
    assert missing == (
        "Not done. The office computer says: No folder is shared as “Payroll” on this computer. Shared: “Invoices”."
    )
    assert done == "Saved “posted.csv” in the folder “Invoices”. Its name is W1."
    assert again == (
        "Already saved: “posted.csv” in the folder “Invoices”. This task saved it before; nothing was saved again."
    )
    assert taken.startswith("Not done. The office computer says: “posted.csv” was not saved: the folder")
    assert empty == "Not saved. The file would be empty."
    assert saved == {"posted.csv": "Voucher,Amount"}  # as every text a model gives, without space around it
    save = next(command for command in computer.taken if command["command"] == "save")
    assert save["key"].startswith(f"{shelf.task}:a:")  # the same work has the same key, whoever asks again
    task = await demo.get(f"/tasks/{shelf.task}")
    assert "Accounts Agent saved “posted.csv” in the folder “Invoices” on the office computer" in log(task)


async def test_a_file_is_fetched_to_the_tasks_files(shelf: Shelf, computer: Computer, demo: Member) -> None:
    data = invoice_pdf()
    working = True

    async def connector() -> None:
        # The real connector answers a fetch by sending the file.
        while working:
            for command in (await computer.poll())["commands"]:
                name = command["payload"]["name"]
                if name == "march.pdf":
                    await computer.call(f"/commands/{command['id']}/file", params={"name": name}, content=data)
                elif name == "locked.pdf":
                    await computer.call(f"/commands/{command['id']}/file", params={"name": name}, content=locked_pdf())
                else:
                    await computer.answer(command, f"There is no file “{name}” in the folder “Invoices”.")
            await asyncio.sleep(0.02)

    task = asyncio.create_task(connector())
    try:
        fetched = await shelf.call("fetch_folder_file", folder="Invoices", name="march.pdf")
        twice = await shelf.call("fetch_folder_file", folder="Invoices", name="march.pdf")
        locked = await shelf.call("fetch_folder_file", folder="Invoices", name="locked.pdf")
        missing = await shelf.call("fetch_folder_file", folder="Invoices", name="may.pdf")
        wrong = await shelf.call("fetch_folder_file", folder="Invoices", name="setup.exe")
    finally:
        working = False
        await task

    ready = "“march.pdf” is now with the task's files. Open it with read_file before you say what it holds."
    assert fetched == twice == ready
    assert locked.startswith("Not done. The office computer says: “locked.pdf” is protected with a password")
    assert missing == "Not done. The office computer says: There is no file “may.pdf” in the folder “Invoices”."
    assert wrong.startswith("Not fetched. “setup.exe” cannot be opened")  # not even asked for
    on_task = await demo.get(f"/tasks/{shelf.task}")
    assert [file["name"] for file in on_task["files"]] == ["march.pdf"]  # once, however often it is fetched
    assert "Accounts Agent saved “march.pdf” from the folder “Invoices”" in log(on_task)
    # A file is sent only in answer to a command this computer was handed.
    stray = "01900000-0000-7000-8000-000000000000"
    await computer.call(f"/commands/{stray}/file", 404, params={"name": "x.pdf"}, content=data)


async def test_what_happens_when_the_computer_does_not_answer(
    shelf: Shelf, computer: Computer, app: FastAPI, admin_db: Database
) -> None:
    office = app.state.hands.office
    office.answer_seconds = 0.2

    nobody = await shelf.call("list_folder", folder="Invoices")
    assert nobody == (
        "Not done: The office computer “OFFICE-PC” did not take this up in 0 seconds. Nothing was done. Say so in "
        "your answer. The task can be tried again."
    )

    # The computer takes the work and then says nothing.
    asking = asyncio.create_task(shelf.call("save_to_folder", folder="Invoices", name="a.csv", text="a\n"))
    while not computer.taken:
        await computer.poll()
        await asyncio.sleep(0.01)
    unknown = await asking
    assert unknown.startswith("Not known: The office computer “OFFICE-PC” took this up and has not answered")
    assert "Do not try it another way." in unknown

    async with admin_db.session() as session:
        await session.execute(sa.delete(DeviceCommand))
        await session.execute(sa.text("UPDATE devices SET last_seen_at = now() - interval '10 minutes'"))
    offline = await shelf.call("list_folder", folder="Invoices")
    assert offline.startswith("Not done: The office computer “OFFICE-PC” is not reachable right now.")


async def test_an_agent_that_needs_a_person_cannot_save_by_itself(
    app: FastAPI, app_db: Database, demo: Member, computer: Computer
) -> None:
    task = await new_task(demo, await agent_named(demo, "Accounts Agent"))
    held = Shelf(app, app_db, demo, task, may_change=False)
    in_chat = Shelf(app, app_db, demo, None, may_change=False)

    assert await held.call("save_to_folder", folder="Invoices", name="a.csv", text="a\n") == NEEDS_APPROVAL
    assert computer.taken == []
    assert in_chat.names == ["list_folder"]


async def test_an_agent_with_folders_is_told_what_it_can_do_and_when_it_cannot(
    desk: Any,  # noqa: F811
    app: FastAPI,
    computer: Computer,
    demo: Member,
    admin_db: Database,
) -> None:
    folders = await integration(demo, FOLDERS)
    agent = await agent_named(demo, "Sales Operations Agent")  # works on its own
    await demo.patch(f"/agents/{agent['id']}", {"version": agent["version"], "tools": [folders["id"]]})
    saved: dict[str, str] = {}
    model = [
        asks(("save_to_folder", {"folder": "Invoices", "name": "orders.csv", "text": "Order\nORD-5522\n"})),
        did("Saved the orders as orders.csv in the Invoices folder."),
    ]
    at: Desk = await desk(*model, agent="Sales Operations Agent", hands=app.state.hands)

    async with computer.at_work(as_the_folder({}, saved, computer)):
        outcome = await at.act(Node("a", "action", "Save the orders for the warehouse"))

    assert outcome.detail == "Saved the orders as orders.csv in the Invoices folder."
    assert saved == {"orders.csv": "Order\nORD-5522"}
    system = at.model.asked[0].system
    assert "The company's Local folders (Invoices, Statements on OFFICE-PC) is connected for you: list_folder" in system
    assert [spec.name for spec in at.model.asked[0].tools][-4:] == [
        "list_folder",
        "fetch_folder_file",
        "save_to_folder",
        "take_back",
    ]

    # The computer goes quiet: the agent is told that the folders cannot be reached, and why.
    async with admin_db.session() as session:
        await session.execute(sa.text("UPDATE devices SET last_seen_at = now() - interval '10 minutes'"))
    await app.state.office.sweep()
    later: Desk = await desk(did("Could not."), agent="Sales Operations Agent", hands=app.state.hands)
    await later.act(Node("a", "action", "Save the orders for the warehouse"))
    system = later.model.asked[0].system
    assert "Local folders (it cannot be reached right now: The office computer “OFFICE-PC” is not reachable." in system
    assert "save_to_folder" not in [spec.name for spec in later.model.asked[0].tools]
