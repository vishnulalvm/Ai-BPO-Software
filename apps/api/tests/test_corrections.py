"""Work that is done again corrects what it put outside Opsdesk, and adds nothing to it: rows in a sheet, a
voucher in Tally, a file in a shared folder. Every test here looks at what is there afterwards."""

from collections.abc import AsyncIterator, Callable, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest
import sqlalchemy as sa
from fastapi import FastAPI

from opsdesk_api.core.config import Settings
from opsdesk_api.core.db import Database
from opsdesk_api.modules.approvals.rules import Risk
from opsdesk_api.modules.integrations.enums import IntegrationKind
from opsdesk_api.modules.integrations.models import OutsideWrite
from opsdesk_api.runtime.books import book_tools, undo_voucher
from opsdesk_api.runtime.chat import ToolCall
from opsdesk_api.runtime.guard import MATERIAL
from opsdesk_api.runtime.office import folder_tools, undo_file
from opsdesk_api.runtime.outside import outside_block, take_back_tool
from opsdesk_api.runtime.sheets import sheet_tools, undo_sheet
from opsdesk_api.runtime.tools import NEEDS_APPROVAL, Reach, Tool, Toolbox
from opsdesk_api.runtime.workbooks import undo_workbook, workbook_tools

from .conftest import Member
from .connections import FakeGoogle, FakeMicrosoft, Sheet, connect, connected
from .office import Computer, FakeTally, folder_on_the_computer, paired
from .test_engine_runs import agent_named, log, new_task
from .test_tally_tools import PURCHASE, tally  # noqa: F401 (the fixture)

pytestmark = pytest.mark.usefixtures("clean_database")

AGENT = "Accounts Agent"
BOOK = "1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789-_abcd"
ANOTHER = "The agent says this is a further one beside it."


@dataclass
class Asked:
    """Waits for a person: what the model is told in place of the tool's result."""

    told: str = "Not done yet. A person must approve this first."


@dataclass
class Person:
    """Stands at the gate of an agent that works on its own: only what must have a person's yes comes here."""

    yes: bool = False
    asked: list[tuple[Risk, tuple[str, ...], tuple[str, ...]]] = field(default_factory=list)

    async def hold(self, risk: Risk, because: Sequence[str] = (), also: Sequence[str] = ()) -> Asked | None:
        if not because:
            return None
        self.asked.append((risk, tuple(because), tuple(also)))
        return None if self.yes else Asked()

    async def done(self, risk: Risk) -> None: ...


class Work:
    """The tools of one step of a task, doing after doing."""

    def __init__(self, tools: Sequence[Tool], reach: Reach, person: Person | None = None) -> None:
        self.person = person or Person()
        self.reach = reach
        self.box = Toolbox(tools, reach, may_change_things=False, gate=self.person)
        self.bare = Toolbox(tools, reach, may_change_things=True)

    async def call(self, tool: str, /, **args: Any) -> str:
        return self._read(await self.box.call(ToolCall("call-1", tool, args)))

    @staticmethod
    def _read(result: Any) -> str:
        return str(result.text).removeprefix(f"<{MATERIAL}>\n").removesuffix(f"\n</{MATERIAL}>")


@pytest.fixture
async def task_id(demo: Member) -> str:
    return await new_task(demo, await agent_named(demo, AGENT))


def reach_of(db: Database, member: Member, task_id: str, doing: str, step: str = "a") -> Reach:
    return Reach(db, member.company_id, UUID(task_id), step=step, doing=doing)


async def run_again(member: Member, admin_db: Database, task_id: str, note: str = "The amount was wrong.") -> None:
    """The task was completed, and a person who read it asks for it again."""
    async with admin_db.session() as session:
        await session.execute(
            sa.text("UPDATE tasks SET status = 'completed', finished_at = now() WHERE id = :id"), {"id": task_id}
        )
    await member.post(f"/tasks/{task_id}/again", {"note": note})


async def standing(admin_db: Database, task_id: str) -> list[OutsideWrite]:
    query = sa.select(OutsideWrite).where(OutsideWrite.task_id == UUID(task_id), OutsideWrite.gone_at.is_(None))
    async with admin_db.session() as session:
        return list((await session.scalars(query.order_by(OutsideWrite.created_at))).all())


# Rows: in Google Sheets, on a sheet of an Excel workbook, and in a table of one


HEAD: list[Any] = ["Vendor", "Bill"]
OLD: list[Any] = ["Asha Traders", "AT-1"]


@dataclass
class Bills:
    """A list of bills with one that was there before, in whichever app it is kept."""

    db: Database
    member: Member
    task: str
    tools: Sequence[Tool]
    fake: FakeGoogle | FakeMicrosoft
    # What the list and its second tab hold, as the app keeps them.
    tabs: Callable[[str], list[list[Any]]]
    adding: str
    names: dict[str, str]
    words: str

    def doing(self, doing: str, *, yes: bool = False, step: str = "a") -> Work:
        return Work(self.tools, reach_of(self.db, self.member, self.task, doing, step), Person(yes))

    async def add(self, work: Work, rows: list[list[str]], replaces: str = "", tab: str = "Bills") -> str:
        where = {name: value if value != "Bills" else tab for name, value in self.names.items()}
        return await work.call(self.adding, **where, rows=rows, replaces=replaces)

    @property
    def rows(self) -> list[list[Any]]:
        """What is below the headings, without what is empty at the end of a row."""
        return [_trim(row) for row in self.tabs("Bills")[1:]]


def _trim(row: Sequence[Any]) -> list[Any]:
    out = list(row)
    while out and out[-1] in ("", None):
        out.pop()
    return out


@pytest.fixture(params=["sheets", "excel", "table"])
async def bills(
    request: pytest.FixtureRequest, app: FastAPI, app_db: Database, settings: Settings, demo: Member, task_id: str
) -> Bills:
    if request.param == "sheets":
        google = connected(app, settings)
        await connect(demo, google, IntegrationKind.SHEETS)
        book = google.book(BOOK, "Bills 2026", Bills=[HEAD[:], OLD[:]], Paid=[HEAD[:]])
        sheets = app.state.hands.sheets
        tools = [
            *sheet_tools(sheets, account=None, agent=AGENT, in_task=True),
            take_back_tool({"Google Sheets": undo_sheet(sheets, AGENT)}),
        ]
        names = {"spreadsheet": BOOK, "tab": "Bills"}
        return Bills(
            app_db, demo, task_id, tools, google, lambda tab: book.tabs[tab], "append_rows", names, "“Bills 2026”"
        )
    microsoft = FakeMicrosoft()
    connected(app, settings, microsoft=microsoft)
    await connect(demo, microsoft, IntegrationKind.EXCEL)
    table = request.param == "table"
    file = microsoft.file(
        "Bills 2026.xlsx",
        Bills=Sheet([HEAD[:], OLD[:]], table="Bills" if table else None),
        Paid=Sheet([HEAD[:]]),
    )
    excel = app.state.hands.excel
    tools = [
        *workbook_tools(excel, account=None, agent=AGENT, in_task=True),
        take_back_tool({"Excel": undo_workbook(excel, AGENT)}),
    ]
    names = {"workbook": "Bills 2026.xlsx", "sheet": "Bills"}
    return Bills(
        app_db,
        demo,
        task_id,
        tools,
        microsoft,
        lambda tab: file.sheets[tab].grid,
        "append_workbook_rows",
        names,
        "“Bills 2026.xlsx”",
    )


async def test_wrong_rows_are_corrected_where_they_stand(bills: Bills, demo: Member, admin_db: Database) -> None:
    first = await bills.add(bills.doing("run-1:1"), [["Mehta Traders", "INV-2041"], ["Rao & Co", "77"]])
    assert first.startswith(f"Added 2 rows to “Bills” of {bills.words}: ")
    assert first.endswith("Its name is W1.")
    assert bills.rows == [OLD, ["Mehta Traders", "INV-2041"], ["Rao & Co", 77]]

    await run_again(demo, admin_db, bills.task)
    again = bills.doing("run-2:1")
    # The agent is told what is there already, so that it knows before it does anything.
    told = await outside_block(again.reach)
    assert "- W1: " in told
    assert "It holds: Mehta Traders | INV-2041 / Rao & Co | 77" in told

    # The same rows: they are there, and nobody has to say anything about them.
    same = await bills.add(again, [["Mehta Traders", "INV-2041"], ["Rao & Co", "77"]])
    assert "this task added them before. Nothing was added again." in same
    assert len(bills.rows) == 3

    # The bill's number was wrong. Added plainly it would be there twice: nothing is done, and W1 is named.
    third = bills.doing("run-3:1")
    await run_again(demo, admin_db, bills.task)
    right = [["Mehta Traders", "INV-2014"], ["Rao & Co", "77"]]
    refused = await bills.add(third, right)
    assert refused.startswith("Not done: this work was done before, and what it put outside Opsdesk is still there:\n")
    assert "- W1: " in refused
    assert "call the tool again with replaces set to its name" in refused
    assert bills.rows == [OLD, ["Mehta Traders", "INV-2041"], ["Rao & Co", 77]]

    corrected = await bills.add(third, right, replaces="W1")
    assert corrected.startswith(f"Corrected W1: “Bills” of {bills.words} holds 2 rows there now")
    assert bills.rows == [OLD, ["Mehta Traders", "INV-2014"], ["Rao & Co", 77]]
    assert third.person.asked == []  # what the agent may put there, it may put right
    [kept] = await standing(admin_db, bills.task)
    assert (kept.round, kept.doing) == (3, "run-3:1")
    assert "Accounts Agent corrected " in log(await demo.get(f"/tasks/{bills.task}"))[-1]


async def test_fewer_rows_and_more_rows_leave_what_others_added(bills: Bills, demo: Member, admin_db: Database) -> None:
    await bills.add(bills.doing("run-1:1"), [["A", "1a"], ["B", "2b"], ["C", "3c"]])
    bills.tabs("Bills").append(["Somebody else", "S-1"])  # a person added a row below them

    await run_again(demo, admin_db, bills.task)
    fewer = await bills.add(bills.doing("run-2:1"), [["A", "1a"], ["B", "2-bis"]], replaces="W1")
    assert fewer.startswith("Corrected W1: ")
    assert bills.rows == [OLD, ["A", "1a"], ["B", "2-bis"], ["Somebody else", "S-1"]]

    await run_again(demo, admin_db, bills.task)
    more = [["A", "1a"], ["B", "2b"], ["C", "3c"], ["D", "4d"]]
    assert (await bills.add(bills.doing("run-3:1"), more, replaces="w1")).startswith("Corrected W1: ")
    # Two in their old places, and the two there was no room for at the end.
    assert bills.rows == [OLD, ["A", "1a"], ["B", "2b"], ["Somebody else", "S-1"], ["C", "3c"], ["D", "4d"]]

    # They are one thing still, in two places: one row takes the place of all four.
    await run_again(demo, admin_db, bills.task)
    assert (await bills.add(bills.doing("run-4:1"), [["A", "1a"]], replaces="W1")).startswith("Corrected W1: ")
    assert bills.rows == [OLD, ["A", "1a"], ["Somebody else", "S-1"]]
    assert len(await standing(admin_db, bills.task)) == 1


async def test_rows_that_moved_are_found_and_rows_a_person_changed_are_left(
    bills: Bills, demo: Member, admin_db: Database
) -> None:
    await bills.add(bills.doing("run-1:1"), [["Mehta Traders", "INV-2041"]])
    bills.tabs("Bills").insert(1, ["Put in above", "P-1"])

    await run_again(demo, admin_db, bills.task)
    moved = await bills.add(bills.doing("run-2:1"), [["Mehta Traders", "INV-2014"]], replaces="W1")
    assert moved.startswith("Corrected W1: ")
    assert bills.rows == [["Put in above", "P-1"], OLD, ["Mehta Traders", "INV-2014"]]

    # A person corrected the row by hand: it is theirs now.
    bills.tabs("Bills")[3][1] = "INV-2014/A"
    await run_again(demo, admin_db, bills.task)
    left = await bills.add(bills.doing("run-3:1"), [["Mehta Traders", "INV-9"]], replaces="W1")
    assert left.startswith("Not done. W1 (")
    assert "somebody changed, moved or deleted it since. Nothing was changed." in left
    assert bills.rows[-1] == ["Mehta Traders", "INV-2014/A"]


async def test_a_further_row_after_a_run_again_waits_for_a_person(
    bills: Bills, demo: Member, admin_db: Database
) -> None:
    await bills.add(bills.doing("run-1:1"), [["Mehta Traders", "INV-2041"]])
    await run_again(demo, admin_db, bills.task)

    # Also for an agent that works on its own: a second one must be somebody's decision.
    work = bills.doing("run-2:1")
    assert await bills.add(work, [["Mehta Traders", "INV-2099"]], replaces="new") == Asked().told
    [(risk, because, also)] = work.person.asked
    assert risk.summary.startswith("Add another 1 row to the ")
    assert risk.exact  # a yes to this is no yes to any other
    assert because[0].startswith("This task did this before, and it is still there: ")
    assert because[0].endswith(ANOTHER)
    assert also == ("The rows: Mehta Traders | INV-2099",)
    assert len(bills.rows) == 2
    where = dict(bills.names)
    bare = await work.bare.call(
        ToolCall("c", bills.adding, {**where, "rows": [["Mehta Traders", "INV-2099"]], "replaces": "new"})
    )
    assert bare.text == NEEDS_APPROVAL

    agreed = bills.doing("run-2:2", yes=True)
    said = await bills.add(agreed, [["Mehta Traders", "INV-2099"]], replaces="new")
    assert said.endswith("Its name is W2.")
    assert bills.rows == [OLD, ["Mehta Traders", "INV-2041"], ["Mehta Traders", "INV-2099"]]


async def test_a_step_that_is_retried_does_not_add_its_rows_in_other_words(bills: Bills, admin_db: Database) -> None:
    """A retry is the same round. A model seldom writes the same row twice in the very same words."""
    await bills.add(bills.doing("run-1:1"), [["Mehta Traders", "INV-2041"]])

    retry = bills.doing("run-1:2")
    refused = await bills.add(retry, [["Mehta Traders Pvt Ltd", "INV-2041"]])
    assert refused.startswith("Not done: this work was done before")
    assert (await bills.add(retry, [["Mehta Traders Pvt Ltd", "INV-2041"]], replaces="“W1”")).startswith("Corrected W1")
    assert bills.rows == [OLD, ["Mehta Traders Pvt Ltd", "INV-2041"]]

    # Another bill of the same step is no correction: the agent says so and nobody is asked for it.
    other = await bills.add(retry, [["Rao & Co", "77"]], replaces="new")
    assert other.endswith("Its name is W2.")
    # Another step of the task never had anything to do with these.
    assert (await bills.add(bills.doing("run-1:3", step="b"), [["Iyer", "8x"]])).endswith("Its name is W3.")
    assert len(await standing(admin_db, bills.task)) == 3


async def test_rows_whose_answer_was_lost_are_looked_for_before_they_are_added(
    bills: Bills, admin_db: Database
) -> None:
    bills.fake.lost = 1
    lost = await bills.add(bills.doing("run-1:1"), [["Mehta Traders", "INV-2041"]])
    assert lost.startswith("Not known: ")
    assert "Opsdesk looks for it first and does nothing twice" in lost
    [unsure] = await standing(admin_db, bills.task)
    assert (unsure.place or {})["unsure"] is True

    # They had arrived.
    again = await bills.add(bills.doing("run-1:1"), [["Mehta Traders", "INV-2041"]])
    assert "Nothing was added again." in again
    assert bills.rows == [OLD, ["Mehta Traders", "INV-2041"]]

    # Here they had not: somebody took the row out before Opsdesk looked, which comes to the same.
    bills.fake.lost = 1
    await bills.add(bills.doing("run-1:1"), [["Rao & Co", "77"]])
    bills.tabs("Bills").pop()
    assert (await bills.add(bills.doing("run-1:2"), [["Rao & Co", "77"]], replaces="new")).startswith("Added 1 row")
    assert bills.rows == [OLD, ["Mehta Traders", "INV-2041"], ["Rao & Co", 77]]


async def test_rows_put_in_the_wrong_tab_are_moved(bills: Bills, demo: Member, admin_db: Database) -> None:
    await bills.add(bills.doing("run-1:1"), [["Mehta Traders", "INV-2041"]])
    await run_again(demo, admin_db, bills.task, "It is paid: it belongs in the other list.")

    moved = await bills.add(bills.doing("run-2:1"), [["Mehta Traders", "INV-2041"]], replaces="W1", tab="Paid")

    assert moved.startswith("Added 1 row to “Paid”")
    assert moved.endswith("(W1).")
    assert "Taken back: 1 row out of “Bills”" in moved
    assert bills.rows == [OLD]
    assert [_trim(row) for row in bills.tabs("Paid")] == [HEAD, ["Mehta Traders", "INV-2041"]]
    assert len(await standing(admin_db, bills.task)) == 1


async def test_taking_rows_back_always_waits_for_a_person(bills: Bills, demo: Member, admin_db: Database) -> None:
    await bills.add(bills.doing("run-1:1"), [["Mehta Traders", "INV-2041"]])
    bills.tabs("Bills").append(["Somebody else", "S-1"])

    work = bills.doing("run-1:1")
    assert await work.call("take_back", name="W1", reason="The bill is a duplicate") == Asked().told
    [(risk, because, also)] = work.person.asked
    assert risk.summary.startswith("Take back: ")
    assert because == ("Taking back what is outside Opsdesk always waits for a person.",)
    assert also == ("Why: The bill is a duplicate",)
    assert len(bills.rows) == 3

    agreed = bills.doing("run-1:2", yes=True)
    assert (await agreed.call("take_back", name="W1", reason="A duplicate")).startswith("Taken back: 1 row out of ")
    assert bills.rows == [OLD, ["Somebody else", "S-1"]]
    assert await standing(admin_db, bills.task) == []
    # What is gone cannot be taken back again, and its name is not given to anything else.
    assert "It has put nothing there." in await agreed.call("take_back", name="W1", reason="")
    assert (await bills.add(agreed, [["Rao & Co", "77"]])).endswith("Its name is W2.")
    assert "took 1 row out of “Bills”" in " ".join(log(await demo.get(f"/tasks/{bills.task}")))


async def test_a_note_somebody_wrote_beside_a_row_stays(
    app: FastAPI, app_db: Database, settings: Settings, demo: Member, admin_db: Database, task_id: str
) -> None:
    google = connected(app, settings)
    await connect(demo, google, IntegrationKind.SHEETS)
    book = google.book(BOOK, "Bills 2026", Bills=[["Vendor", "Bill", "", "Notes"], ["Asha Traders", "AT-1"]])
    tools = sheet_tools(app.state.hands.sheets, account=None, agent=AGENT, in_task=True)

    async def add(doing: str, rows: list[list[str]], replaces: str = "") -> str:
        work = Work(tools, reach_of(app_db, demo, task_id, doing))
        return await work.call("append_rows", spreadsheet=BOOK, tab="Bills", rows=rows, replaces=replaces)

    await add("run-1:1", [["A", "1a"], ["B", "2b"]])
    book.tabs["Bills"][3] += ["", "Ask Meera"]
    await run_again(demo, admin_db, task_id)

    assert (await add("run-2:1", [["A", "1a"]], "W1")).startswith("Corrected W1")
    # The row goes only as far as it was the task's: the note keeps its place.
    assert book.tabs["Bills"][3] == ["", "", "", "Ask Meera"]
    # And rows that would run over the note are not written.
    book.tabs["Bills"][2] += ["", "Paid by cheque"]
    await run_again(demo, admin_db, task_id)
    wide = await add("run-3:1", [["A", "1a", "x", "over the note"]], "W1")
    assert wide.startswith("Not done. The new rows are wider than W1")
    assert book.tabs["Bills"][2][3] == "Paid by cheque"


async def test_cells_that_were_changed_say_what_they_held(
    app: FastAPI, app_db: Database, settings: Settings, demo: Member, admin_db: Database, task_id: str
) -> None:
    google = connected(app, settings)
    await connect(demo, google, IntegrationKind.SHEETS)
    book = google.book(BOOK, "Bills 2026", Bills=[["Vendor", "Status"], ["Asha Traders", "Open"]])
    sheets = app.state.hands.sheets
    tools = [
        *sheet_tools(sheets, account=None, agent=AGENT, in_task=True),
        take_back_tool({"Google Sheets": undo_sheet(sheets, AGENT)}),
    ]

    async def write(doing: str, value: str) -> str:
        work = Work(tools, reach_of(app_db, demo, task_id, doing))
        return await work.call("update_cells", spreadsheet=BOOK, range="Bills!B2", rows=[[value]])

    await write("run-1:1", "Paid")
    await run_again(demo, admin_db, task_id)
    told = await outside_block(reach_of(app_db, demo, task_id, "run-2:1"))
    assert "- W1: Bills!B2. It holds: now Paid / before this task: Open" in told

    # Written again, they still say what they held before the task first touched them.
    await write("run-2:1", "Part paid")
    told = await outside_block(reach_of(app_db, demo, task_id, "run-2:1"))
    assert "- W1: Bills!B2. It holds: now Part paid / before this task: Open" in told
    assert len(await standing(admin_db, task_id)) == 1
    # Cells are put back by writing them, which the agent is told.
    work = Work(tools, reach_of(app_db, demo, task_id, "run-2:1"))
    said = await work.call("take_back", name="W1", reason="")
    assert said.startswith("Not done. W1 changed cells that held something before. Write what they should hold")
    assert book.tabs["Bills"][1][1] == "Part paid"


# A lead's parts


async def test_the_parts_of_a_lead_that_is_asked_again_find_what_the_old_parts_left(
    bills: Bills, demo: Member, admin_db: Database
) -> None:
    lead = await new_task(demo, await agent_named(demo, AGENT), "The month's bills")

    async def under(part: str) -> None:
        async with admin_db.session() as session:
            await session.execute(
                sa.text(
                    "UPDATE tasks SET parent_id = :lead, parent_step = "
                    "(SELECT id FROM task_steps WHERE task_id = :lead LIMIT 1) WHERE id = :id"
                ),
                {"lead": lead, "id": part},
            )

    await under(bills.task)
    await bills.add(bills.doing("run-1:1"), [["Mehta Traders", "INV-2041"]])
    # A part beside it, in the same pass, is told of it and is not asked to correct it.
    beside = await new_task(demo, await agent_named(demo, AGENT), "The other half")
    await under(beside)
    old, bills.task = bills.task, beside
    assert (await bills.add(bills.doing("run-b:1"), [["Rao & Co", "77"]])).endswith("Its name is W2.")

    await run_again(demo, admin_db, lead)
    anew = await new_task(demo, await agent_named(demo, AGENT), "The month's bills, corrected")
    await under(anew)
    bills.task = anew
    refused = await bills.add(bills.doing("run-c:1"), [["Mehta Traders", "INV-2014"]])
    assert refused.startswith("Not done: this work was done before")
    assert "- W1: " in refused
    assert "- W2: " in refused
    assert (await bills.add(bills.doing("run-c:1"), [["Mehta Traders", "INV-2014"]], "W1")).startswith("Corrected W1")
    assert bills.rows == [OLD, ["Mehta Traders", "INV-2014"], ["Rao & Co", 77]]
    # It is the new part's now.
    assert (len(await standing(admin_db, old)), len(await standing(admin_db, anew))) == (0, 1)


# Vouchers in Tally


@dataclass
class Books:
    db: Database
    member: Member
    task: str
    tools: Sequence[Tool]
    tally: FakeTally

    def doing(self, doing: str, *, yes: bool = False) -> Work:
        return Work(self.tools, reach_of(self.db, self.member, self.task, doing), Person(yes))


@pytest.fixture
async def books(app: FastAPI, app_db: Database, demo: Member, task_id: str, tally: FakeTally) -> Books:  # noqa: F811
    office = app.state.hands.office
    tools = [
        *book_tools(office, account=None, agent=AGENT, in_task=True),
        take_back_tool({"Tally": undo_voucher(office, AGENT)}),
    ]
    return Books(app_db, demo, task_id, tools, tally)


def purchase(amount: str, **more: Any) -> dict[str, Any]:
    lines = [
        {"ledger": "Mehta Traders", "debit": "", "credit": amount},
        {"ledger": "Purchase Account", "debit": amount, "credit": ""},
    ]
    return PURCHASE | {"lines": lines} | more


async def test_a_wrong_voucher_is_corrected_and_keeps_its_number(
    books: Books, demo: Member, admin_db: Database
) -> None:
    await books.doing("run-1:1").call("post_voucher", **PURCHASE)
    await run_again(demo, admin_db, books.task)

    again = books.doing("run-2:1")
    right = purchase("1500.00", reference="INV-2041-A")
    refused = await again.call("post_voucher", **right)
    assert refused.startswith("Not done: this work was done before")
    assert (
        "- W1: Purchase voucher 1 of 2026-12-01 for ₹1050.00 in Tally (Northstar Distribution). It holds: 2026-12-01, "
        "for Mehta Traders, ref. INV-2041 / Mehta Traders 1050.00 Cr; Purchase Account 1000.00 Dr" in refused
    )
    assert len(books.tally.imports()) == 1

    corrected = await again.call("post_voucher", **right, replaces="W1")
    assert corrected == (
        "Corrected: W1 is Purchase voucher 1 of 2026-12-01 for ₹1500.00 in Tally (Northstar Distribution) now."
    )
    [voucher] = books.tally.vouchers
    assert (voucher["number"], voucher["reference"], str(voucher["lines"][0][1])) == ("1", "INV-2041-A", "1500.00")
    assert "corrected Purchase voucher 1 of 2026-12-01 for ₹1050.00" in log(await demo.get(f"/tasks/{books.task}"))[-1]

    # Said twice, done once. And corrected back again, it is the voucher it was.
    assert (await again.call("post_voucher", **right, replaces="W1")).startswith("Already posted: Purchase voucher 1")
    await run_again(demo, admin_db, books.task)
    back = await books.doing("run-3:1").call("post_voucher", **PURCHASE, replaces="W1")
    assert back.startswith("Corrected: W1 is Purchase voucher 1 of 2026-12-01 for ₹1050.00")
    assert [str(one["lines"][0][1]) for one in books.tally.vouchers] == ["1050.00"]


async def test_a_voucher_somebody_changed_in_tally_is_left_alone(
    books: Books, demo: Member, admin_db: Database
) -> None:
    await books.doing("run-1:1").call("post_voucher", **PURCHASE)
    books.tally.vouchers[0]["reference"] = "INV-2041 (checked)"
    await run_again(demo, admin_db, books.task)

    said = await books.doing("run-2:1").call("post_voucher", **purchase("1500.00"), replaces="W1")

    assert said.startswith("Not done. The office computer says: ")
    assert books.tally.vouchers[0]["reference"] == "INV-2041 (checked)"
    assert len(books.tally.vouchers) == 1


async def test_a_second_voucher_is_a_persons_decision(books: Books, demo: Member, admin_db: Database) -> None:
    await books.doing("run-1:1").call("post_voucher", **PURCHASE)

    # In the same round a step may post several, but two that look alike are one too many until a person says so.
    twin = books.doing("run-1:2")
    assert await twin.call("post_voucher", **PURCHASE | {"narration": "Again"}, replaces="new") == Asked().told
    [(risk, because, _)] = twin.person.asked
    assert risk.summary == "Post another Purchase voucher of ₹1,050 for Mehta Traders in Tally"
    assert because[0].startswith("It looks like what this step did before: Purchase voucher 1")
    other = await twin.call("post_voucher", **purchase("77.00", reference="INV-8"), replaces="new")
    assert other.startswith("Posted: Purchase voucher 2")

    await run_again(demo, admin_db, books.task)
    third = books.doing("run-2:1")
    assert await third.call("post_voucher", **purchase("99.00", reference="INV-9"), replaces="new") == Asked().told
    assert third.person.asked[0][1][0].startswith("This task did this before, and it is still there: ")
    assert len(books.tally.vouchers) == 2


async def test_a_voucher_is_taken_back_by_cancelling_it(books: Books, demo: Member, admin_db: Database) -> None:
    await books.doing("run-1:1").call("post_voucher", **PURCHASE)
    await run_again(demo, admin_db, books.task)

    # A voucher of another type cannot take its place in Tally.
    kind = await books.doing("run-2:1").call("post_voucher", **PURCHASE | {"type": "Journal"}, replaces="W1")
    assert kind.startswith("Not done. W1 is a Purchase voucher, and Tally does not make it a Journal voucher.")
    held = books.doing("run-2:1")
    assert await held.call("take_back", name="W1", reason="Entered twice") == Asked().told
    [(risk, _, _)] = held.person.asked
    assert (risk.amount_minor, risk.parties) == (105000, ("Mehta Traders",))

    agreed = books.doing("run-2:2", yes=True)
    said = await agreed.call("take_back", name="W1", reason="Entered twice")
    assert said == (
        "Taken back: Purchase voucher 1 of 2026-12-01 for ₹1050.00 in Tally (Northstar Distribution) is cancelled "
        "(W1). Its number stays in Tally."
    )
    assert [bool(one.get("cancelled")) for one in books.tally.vouchers] == [True]
    # Posted anew it is a new voucher: the cancelled one is not brought back to life.
    assert (await agreed.call("post_voucher", **PURCHASE)).startswith("Posted: Purchase voucher 2")
    assert [bool(one.get("cancelled")) for one in books.tally.vouchers] == [True, False]


async def test_a_connector_that_is_too_old_says_so(
    app: FastAPI, app_db: Database, demo: Member, admin_db: Database, task_id: str
) -> None:
    computer = await paired(demo)

    def old(command: dict[str, Any]) -> dict[str, Any] | str:
        if command["command"] == "post_voucher":
            return {
                "company": "Northstar",
                "type": "Purchase",
                "number": "1",
                "date": "2026-12-01",
                "amount": "1050.00",
            }
        return "This version of Opsdesk Connector (0.1.0) does not know how to do “tally correct_voucher”."

    tools = book_tools(app.state.hands.office, account=None, agent=AGENT, in_task=True)
    async with computer.at_work(old):
        await Work(tools, reach_of(app_db, demo, task_id, "run-1:1")).call("post_voucher", **PURCHASE)
        await run_again(demo, admin_db, task_id)
        again = Work(tools, reach_of(app_db, demo, task_id, "run-2:1"))
        said = await again.call("post_voucher", **purchase("1500.00"), replaces="W1")

    assert said.startswith(
        "Not done. The office computer says: This version of Opsdesk Connector (0.1.0) does not know"
    )
    [kept] = await standing(admin_db, task_id)
    assert (kept.place or {})["was"]["reference"] == "INV-2041"  # it is still what was posted


# Files in a shared folder


@pytest.fixture
async def computer(demo: Member, tmp_path: Path) -> AsyncIterator[Computer]:
    """The company's office computer at work, with a real folder of it shared."""
    computer = await paired(demo)
    async with computer.at_work(folder_on_the_computer(tmp_path)):
        yield computer


async def test_a_saved_file_is_replaced_and_never_doubled(
    app: FastAPI,
    app_db: Database,
    demo: Member,
    admin_db: Database,
    task_id: str,
    computer: Computer,
    tmp_path: Path,
) -> None:
    hands = app.state.hands
    tools = [
        *folder_tools(hands.office, hands.keeper, account=None, agent=AGENT, in_task=True),
        take_back_tool({"Local folders": undo_file(hands.office, AGENT)}),
    ]

    async def save(work: Work, name: str, text: str, replaces: str = "") -> str:
        return await work.call("save_to_folder", folder="Invoices", name=name, text=text, replaces=replaces)

    def there() -> dict[str, str]:
        return {file.name: file.read_text("utf-8-sig") for file in sorted(tmp_path.iterdir())}

    def doing(doing: str, *, yes: bool = False) -> Work:
        return Work(tools, reach_of(app_db, demo, task_id, doing), Person(yes))

    await save(doing("run-1:1"), "bills.csv", "Vendor,Bill\nMehta,1")
    await run_again(demo, admin_db, task_id)
    again = doing("run-2:1")
    assert (await save(again, "bills.csv", "Vendor,Bill\nMehta,2")).startswith("Not done: this work was done before")
    assert (await save(again, "bills-corrected.csv", "Vendor,Bill\nMehta,2")).startswith("Not done: this work")
    assert await save(again, "bills.csv", "Vendor,Bill\nMehta,2", "W1") == (
        "Corrected: W1, “bills.csv” in the folder “Invoices”, holds the new text now."
    )
    assert there() == {"bills.csv": "Vendor,Bill\nMehta,2"}
    # Back to what it was: a correction like any other, and not an old answer from the record.
    await run_again(demo, admin_db, task_id)
    await save(doing("run-3:1"), "bills.csv", "Vendor,Bill\nMehta,1", "W1")
    assert there() == {"bills.csv": "Vendor,Bill\nMehta,1"}

    # The name was wrong: the file is there under the right one, and not under the old one any more.
    await run_again(demo, admin_db, task_id)
    renamed = await save(doing("run-4:1"), "bills december.csv", "Vendor,Bill\nMehta,1", "W1")
    assert renamed.endswith("Its name is W2. It takes the place of W1, which is not there any more.")
    assert list(there()) == ["bills december.csv"]

    # A person worked in the file: it is theirs, and nothing is written over it.
    (tmp_path / "bills december.csv").write_text("Vendor,Bill\nMehta,1\nRao,5")
    await run_again(demo, admin_db, task_id)
    last = doing("run-5:1", yes=True)
    left = await save(last, "bills december.csv", "Vendor,Bill\nMehta,3", "W2")
    assert "someone changed it since. It was left alone." in left
    kept = await save(last, "bills final.csv", "Vendor,Bill\nMehta,3", "W2")
    assert "But W2 (“bills december.csv” in the folder “Invoices”) was not taken away." in kept
    assert there()["bills december.csv"].endswith("Rao,5")

    # The one that is as it was saved can be taken back.
    assert (await last.call("take_back", name="W3", reason="Not needed")).startswith("Taken back: “bills final.csv”")
    assert list(there()) == ["bills december.csv"]
