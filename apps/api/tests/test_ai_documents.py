"""Agents hand over their work as files (``runtime/documents.py``).

What is tested: a file a step creates is on the task and can be opened, one written again replaces the
agent's own and never a person's, what cannot be written is said to the model, the same in a chat and by the
Opsdesk assistant, who may open it, and that a part's files come with its report.
"""

import asyncio
import dataclasses
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi import FastAPI

from opsdesk_api.core.config import Settings
from opsdesk_api.core.db import Database
from opsdesk_api.engine.executors import StepFailedError
from opsdesk_api.modules.files.models import File
from opsdesk_api.modules.files.storage import storage_from
from opsdesk_api.modules.identity.enums import Role
from opsdesk_api.runtime import documents
from opsdesk_api.runtime.connectors import Hands
from opsdesk_api.runtime.conversation import FILE_TOKENS, MAX_TOKENS
from opsdesk_api.runtime.economy import FIRST_READER

from .ai import Scripted, asks, did, says
from .conftest import Member, add_member, with_keys
from .engine import Engine, running_engine
from .files import pdf, upload
from .test_ai_agent import CHECK, REPLY, Desk
from .test_ai_files import told
from .test_assistant import assist
from .test_chats import NEW_TASK, agents_by_name, answer_with, ask, results, then_says
from .test_corrections import run_again
from .test_economy import hands_over, sparing, tools  # noqa: F401 (the fixture)
from .test_engine_runs import agent_named, new_task
from .test_hierarchy import TITLE, Office, split, three

pytestmark = pytest.mark.usefixtures("clean_database")

CREATES = {"create_document", "create_spreadsheet"}


def writes(name: str = "Quotation.pdf", text: str = "Pepper, 50 kg: ₹31,000", title: str = "Quotation") -> Any:
    return ("create_document", {"name": name, "title": title, "text": text})


def fills(name: str = "Bills.xlsx", *rows: list[str]) -> Any:
    columns = [
        {"title": "Vendor", "kind": "text", "total": False},
        {"title": "Amount", "kind": "rupees", "total": True},
    ]
    return ("create_spreadsheet", {"name": name, "sheets": [{"name": "Bills", "columns": columns, "rows": list(rows)}]})


@pytest.fixture
async def hands(app_db: Database, settings: Settings) -> AsyncIterator[Hands]:
    hands = Hands.of(app_db, settings, storage_from(settings))
    yield hands
    await hands.close()


async def desk_of(member: Member, db: Database, settings: Settings, hands: Hands, *script: Any) -> Desk:
    task = await new_task(member, await agent_named(member, "Accounts Agent"))
    return Desk(db, member, with_keys(settings), task, *script, hands=hands)


async def files_of(member: Member, task_id: str) -> list[dict[str, Any]]:
    files: list[dict[str, Any]] = (await member.get(f"/tasks/{task_id}"))["files"]
    return files


# On a task


async def test_a_step_creates_files_on_its_task(
    demo: Member, app_db: Database, settings: Settings, hands: Hands
) -> None:
    desk = await desk_of(
        demo, app_db, settings, hands,
        asks(writes(), fills("Bills.xlsx", ["Shree Balaji", "1,25,000"], ["C", "to come"])),
        did("Wrote the quotation."),
    )  # fmt: skip

    outcome = await desk.act()

    assert outcome.detail == "Wrote the quotation."
    made = await files_of(demo, desk.task_id)
    agent = await agent_named(demo, "Accounts Agent")
    assert {(f["name"], f["kind"], f["status"], f["made"], f["agentId"]) for f in made} == {
        ("Quotation.pdf", "pdf", "ready", True, agent["id"]),
        ("Bills.xlsx", "sheet", "ready", True, agent["id"]),
    }
    first, second = told(desk.asked)
    assert "Created “Quotation.pdf”" in first
    assert "with the task's files" in first
    # What was not an amount is said, so that the agent can put it right.
    assert "1 cell of the column “Amount” is not what the column holds" in second
    # Anyone who may see the task opens it like any other file.
    sheet = next(f for f in made if f["name"] == "Bills.xlsx")
    (shown,) = (await demo.get(f"/files/{sheet['id']}/preview"))["sheets"]
    assert shown["rows"][-1] == ["Total", "₹1,25,000.00"]
    log = [event["message"] for event in (await demo.get(f"/tasks/{desk.task_id}"))["events"]]
    assert "Accounts Agent created “Quotation.pdf”" in log


async def test_only_a_step_that_does_work_creates_files(
    demo: Member, app_db: Database, settings: Settings, hands: Hands
) -> None:
    letter: dict[str, Any] = {
        "ready": True,
        "to": None,
        "subject": "Hello",
        "body": "Hello.",
        "attach": [],
        "note": "Says hello.",
    }
    script = (did(), says(letter), says({"answer": "Yes", "reason": "It matches."}))
    desk = await desk_of(demo, app_db, settings, hands, *script)
    await desk.act()
    assert tools(desk.asked) >= CREATES
    await desk.write(REPLY)
    assert not tools(desk.asked) & CREATES
    await desk.judge(CHECK)
    assert not tools(desk.asked) & CREATES


async def test_a_file_written_again_replaces_the_agents_own_and_never_a_persons(
    demo: Member, app_db: Database, settings: Settings, hands: Hands
) -> None:
    theirs = await upload(demo, "Quotation.pdf", pdf("From the customer"))
    task = await new_task(demo, await agent_named(demo, "Accounts Agent"), files=[theirs["id"]])
    script = (asks(writes(text="First")), did(), asks(writes(text="Second")), did())
    desk = Desk(app_db, demo, with_keys(settings), task, *script, hands=hands)

    await desk.act()
    first = {f["name"]: f["id"] for f in await files_of(demo, task)}
    await desk.act()  # the step runs again
    second = {f["name"]: f["id"] for f in await files_of(demo, task)}

    assert set(first) == set(second) == {"Quotation.pdf", "Quotation (2).pdf"}
    assert first["Quotation.pdf"] == second["Quotation.pdf"] == theirs["id"]
    assert first["Quotation (2).pdf"] != second["Quotation (2).pdf"]


async def test_a_file_of_another_name_takes_the_place_of_the_one_from_before(
    demo: Member, app_db: Database, admin_db: Database, settings: Settings, hands: Hands
) -> None:
    """Run again, an agent may call its file something else. There are not two then, unless there should be."""

    def named(name: str, replaces: str) -> Any:
        tool, args = writes(name, "₹33,000")
        return tool, args | {"replaces": replaces}

    desk = await desk_of(
        demo, app_db, settings, hands,
        asks(writes(), writes("Terms.pdf", "Pay in 30 days.")), did(),
        asks(writes("Quote, corrected.pdf", "₹33,000")),
        asks(named("Quote, corrected.pdf", "Quotation.pdf"), named("Delivery.pdf", "new"), writes("Terms.pdf")), did(),
    )  # fmt: skip
    await desk.act()
    await run_again(demo, admin_db, desk.task_id)

    await desk.act()

    # It is asked which one it means before anything is created, and is told what there is.
    [asked] = desk.model.asked[3].turns[2].results
    assert "Not created. This work was done before, and these files are from then: “Quotation.pdf”, “Terms.pdf”." in (
        asked.text
    )
    assert "“Quotation.pdf”" in desk.model.asked[2].turns[0].text
    instead, further, same = told(desk.asked)
    assert "It took the place of “Quotation.pdf” from before." in instead
    assert "Created “Delivery.pdf”" in further
    assert "It took the place of “Terms.pdf” from before." in same
    assert sorted(f["name"] for f in await files_of(demo, desk.task_id)) == [
        "Delivery.pdf",
        "Quote, corrected.pdf",
        "Terms.pdf",
    ]


@pytest.mark.parametrize(
    ("call", "reason"),
    [
        (writes("Quotation.xlsx"), "use create_spreadsheet"),
        (writes("Quotation"), "End the name in .pdf, .docx or .txt"),
        (writes(text=" "), "would be empty"),
        (writes(text="नमस्ते"), "Make it a Word document"),
        (writes(text="x" * 100_001), "at most 100,000 characters"),
        (fills("Bills.csv"), "End the name in .xlsx"),
        (fills("Bills.xlsx", ["a", "1", "2"]), "Row 1 of the sheet “Bills” has 3 cells for 2 columns"),
        (fills("Bills.xlsx", *(["a", "1"] for _ in range(2001))), "at most 2000 rows"),
        (("create_spreadsheet", {"name": "a.xlsx", "sheets": []}), "at least one sheet"),
    ],
)
async def test_what_cannot_be_written_is_said(
    demo: Member, app_db: Database, settings: Settings, hands: Hands, call: Any, reason: str
) -> None:
    desk = await desk_of(demo, app_db, settings, hands, asks(call), did())
    await desk.act()
    (answer,) = told(desk.asked)
    assert answer.startswith("Not created. ")
    assert reason in answer
    assert await files_of(demo, desk.task_id) == []


async def test_a_step_creates_a_few_files_and_may_correct_them(
    demo: Member, app_db: Database, settings: Settings, hands: Hands
) -> None:
    many = asks(*(writes(f"Letter {number}.txt") for number in range(documents.FILES_AT_MOST + 1)))
    desk = await desk_of(demo, app_db, settings, hands, many, asks(writes("letter 0.txt", "Corrected")), did())
    await desk.act()

    assert "You already created 5 files" in results(desk.model.asked[1])[-1]
    assert told(desk.asked)[0].startswith("Wrote again “letter 0.txt”")
    assert len(await files_of(demo, desk.task_id)) == documents.FILES_AT_MOST


async def test_a_task_that_is_over_takes_no_file_and_keeps_none(
    demo: Member, app_db: Database, settings: Settings, hands: Hands, admin_db: Database
) -> None:
    desk = await desk_of(demo, app_db, settings, hands, asks(writes()), did())
    await demo.post(f"/tasks/{desk.task_id}/actions", {"action": "cancel"})
    await desk.act()

    assert "takes no more files" in told(desk.asked)[0]
    async with admin_db.session() as session:
        assert (await session.scalars(sa.select(File.status).where(File.made))).all() == ["removed"]


async def test_a_file_that_was_cut_off_is_not_saved(
    demo: Member, app: FastAPI, app_db: Database, settings: Settings, hands: Hands
) -> None:
    """Half a list of rows can look like a whole one: it must not be saved as if it were."""
    half = dataclasses.replace(asks(fills("Bills.xlsx", ["A", "1"])), stop="length")
    desk = await desk_of(demo, app_db, settings, hands, half, did("Left it out."))
    await desk.act()
    assert "was cut off, so nothing was saved" in told(desk.asked)[0]
    assert await files_of(demo, desk.task_id) == []

    again = await desk_of(demo, app_db, settings, hands, half)  # it does not learn
    with pytest.raises(StepFailedError, match="cut off"):
        await again.act()
    assert len(again.model.asked) == 2

    model = answer_with(app, settings, Scripted(half, says("It is too long for one file.")), hands)
    _, messages = await ask(demo, app, "All bills in Excel", (await agents_by_name(demo))["Accounts Agent"])
    assert "nothing was saved" in results(model.asked[1])[0]
    assert messages[-1]["files"] == []


# In a chat


async def test_an_answer_creates_a_file_that_only_its_person_opens(
    demo: Member, app: FastAPI, settings: Settings, hands: Hands, admin_db: Database
) -> None:
    accounts = (await agents_by_name(demo))["Accounts Agent"]
    script = Scripted(asks(writes("Note.docx")), says("Here is the note."), says("It is short."))
    model = answer_with(app, settings, script, hands)

    chat, messages = await ask(demo, app, "Write me a note", accounts)

    (file,) = messages[-1]["files"]
    assert (file["name"], file["kind"], file["made"], file["agentId"]) == (
        "Note.docx",
        "document",
        True,
        accounts["id"],
    )
    found = await demo.get(f"/files/{file['id']}/preview")
    assert found["blocks"][0]["runs"][0]["text"] == "Quotation"
    await add_member(admin_db, demo.company_id, "omar@example.com", Role.OPERATOR)
    await demo.as_("omar").get(f"/files/{file['id']}/preview", expect=404)

    # The agent knows later that it created it.
    await ask(demo, app, "Is it long?", accounts, chat=chat)
    said = "\n".join(turn.text for turn in model.asked[-1].turns)
    assert "with your answer above you created these files: “Note.docx”" in said


async def test_a_created_file_can_go_with_the_task_of_the_same_answer(
    demo: Member, app: FastAPI, settings: Settings, hands: Hands
) -> None:
    accounts = (await agents_by_name(demo))["Accounts Agent"]
    work = ("create_task", NEW_TASK | {"files": ["Quotation.pdf"]})
    answer_with(app, settings, Scripted(asks(writes()), asks(work), then_says("I created {ref}.")), hands)

    _, messages = await ask(demo, app, "Quote for it and send it", accounts)

    assert [f["name"] for f in await files_of(demo, messages[-1]["taskId"])] == ["Quotation.pdf"]


async def test_an_answer_written_again_leaves_no_file_of_the_first(
    demo: Member, app: FastAPI, settings: Settings, hands: Hands, admin_db: Database
) -> None:
    accounts = (await agents_by_name(demo))["Accounts Agent"]
    script = Scripted(asks(writes(), writes("Extra.txt")), asks(writes()), says("Done."), says("No file this time."))
    model = answer_with(app, settings, script, hands)
    chat, messages = await ask(demo, app, "Quote for it", accounts)
    assert {f["name"] for f in messages[-1]["files"]} == {"Quotation.pdf", "Extra.txt"}
    async with admin_db.session() as session, session.begin():
        await session.execute(
            sa.text("UPDATE chat_messages SET state = 'failed' WHERE id = :id"), {"id": messages[-1]["id"]}
        )

    await demo.post(f"/chats/{chat}/messages/{messages[-1]['id']}/retry")
    await app.state.replies.settled()

    assert model.script  # it had more to say
    assert (await demo.get(f"/chats/{chat}"))["messages"][-1]["files"] == []


async def test_the_smaller_model_hands_a_file_over(
    demo: Member,
    app: FastAPI,
    sparing: Settings,  # noqa: F811
    hands: Hands,
) -> None:
    accounts = (await agents_by_name(demo))["Accounts Agent"]
    model = answer_with(app, sparing, Scripted(hands_over(), asks(writes()), says("Here it is.")), hands)

    _, messages = await ask(demo, app, "Make a quotation", accounts)

    first, second = model.asked[0], model.asked[1]
    assert first.system.endswith(FIRST_READER)
    assert not tools(first) & CREATES
    assert tools(second) >= CREATES
    # A file is longer than an answer.
    assert (first.max_tokens, second.max_tokens) == (MAX_TOKENS, FILE_TOKENS)
    assert [f["name"] for f in messages[-1]["files"]] == ["Quotation.pdf"]


async def test_the_assistant_creates_a_file_too(demo: Member, app: FastAPI, settings: Settings, hands: Hands) -> None:
    answer_with(app, settings, Scripted(asks(fills("Open.xlsx", ["A", "5"])), says("Here it is.")), hands)
    _, messages = await assist(demo, app, "List what is open in Excel")
    (file,) = messages[-1]["files"]
    assert (file["name"], file["made"], file["agentId"]) == ("Open.xlsx", True, None)


# With the hierarchy


@asynccontextmanager
async def office(app_db: Database, dsn: str, settings: Settings, model: Any) -> AsyncIterator[Engine]:
    storage = storage_from(settings)
    hands = Hands.of(app_db, settings, storage)
    async with running_engine(app_db, dsn, model=model, storage=storage, hands=hands) as engine:
        yield engine
    await hands.close()


async def test_the_files_of_the_parts_come_with_their_reports(
    demo: Member, app_db: Database, dsn: str, settings: Settings
) -> None:
    agents = await three(demo)

    def part(request: Any) -> Any:
        if any(turn.role == "tools" for turn in request.turns):
            return did(result="The list is in the file.")
        # Both name their file the same.
        return asks(writes("List.txt", "Two are open"))

    model = Office(
        TITLE,
        split(("Receivables Agent", "List sales", "simple"), ("Payables Agent", "List bills", "simple")),
        did("Gave out two parts."),
        did("Put them together.", result="Both lists are attached."),
        part=part,
    )
    async with office(app_db, dsn, settings, model) as engine:
        task_id = await new_task(demo, agents["Month-end Lead"], TITLE)
        done = await engine.until(demo, task_id, "completed")

    assert sorted((f["name"], f["agentId"]) for f in done["files"]) == sorted(
        ("List.txt", agents[name]["id"]) for name in ("Receivables Agent", "Payables Agent")
    )
    # The lead can read them when it puts the reports together.
    assert "List.txt" in model.led[2].turns[0].text
    assert len([event for event in done["events"] if "came with the report of" in event["message"]]) == 2


async def test_files_created_at_the_same_moment_are_all_kept(
    demo: Member, app_db: Database, settings: Settings, hands: Hands
) -> None:
    desk = await desk_of(demo, app_db, settings, hands, did())
    job = await desk.job(CHECK)
    task = job.task
    await asyncio.gather(
        *(hands.keeper.make_for_task(task.company_id, task.id, f"{n}.txt", b"Hello", job.agent) for n in range(4))
    )
    assert len(await files_of(demo, desk.task_id)) == 4
