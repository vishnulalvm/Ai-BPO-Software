"""An agent works in the company's Google Sheets: it reads a range, and where it may change things it adds
rows and writes cells."""

from typing import Any
from uuid import UUID

import httpx
import pytest
import sqlalchemy as sa
from fastapi import FastAPI

from opsdesk_api.core.config import Settings
from opsdesk_api.core.db import Database
from opsdesk_api.engine.plan import Node
from opsdesk_api.modules.integrations.enums import IntegrationKind
from opsdesk_api.modules.integrations.models import OutsideWrite
from opsdesk_api.modules.integrations.sheets import NotASheetError, a1, as_cell, book_id, tab_in
from opsdesk_api.runtime.chat import ToolCall
from opsdesk_api.runtime.grids import READ_ROWS
from opsdesk_api.runtime.guard import MATERIAL
from opsdesk_api.runtime.sheets import sheet_tools
from opsdesk_api.runtime.tools import NEEDS_APPROVAL, Reach, Toolbox

from .ai import asks, did
from .conftest import Member
from .connections import FakeGoogle, api_error, connect, connected, integration
from .test_ai_agent import Desk, desk  # noqa: F401 (the fixture)
from .test_engine_runs import agent_named, log, new_task

pytestmark = pytest.mark.usefixtures("clean_database")

SHEETS = IntegrationKind.SHEETS
ACCOUNT = "accounts@northstar.example"
BOOK = "1AbCdEfGhIjKlMnOpQrStUvWxYz0123456789-_abcd"
LINK = f"https://docs.google.com/spreadsheets/d/{BOOK}/edit#gid=111"


@pytest.fixture
async def google(app: FastAPI, settings: Settings, demo: Member) -> FakeGoogle:
    """The demo company's Google Sheets is connected, and its account can open one spreadsheet."""
    google = connected(app, settings)
    await connect(demo, google, SHEETS)
    google.requests.clear()
    google.book(
        BOOK,
        "Order book",
        Orders=[
            ["Order", "Customer", "Amount", "Status"],
            ["ORD-5520", "Ravi Kumar", "8,250.00", "Shipped"],
            ["ORD-5521", "Meera Nair", "12,400.00", "Packed"],
        ],
        Price_list=[["Item", "Price"], ["Cable", 120]],
    )
    return google


class Book:
    """The Sheets tools of one step, called as a model would call them."""

    def __init__(self, app: FastAPI, db: Database, member: Member, task_id: str | None, *, may_change: bool) -> None:
        tools = sheet_tools(
            app.state.hands.sheets, account=ACCOUNT, agent="Accounts Agent", in_task=task_id is not None
        )
        reach = Reach(db, member.company_id, UUID(task_id) if task_id else None, step="a")
        self.box = Toolbox(tools, reach, may_change_things=may_change)
        self.names = [spec.name for spec in self.box.specs]
        self.task = task_id

    async def call(self, tool: str, /, **args: Any) -> str:
        result = await self.box.call(ToolCall("call-1", tool, {"spreadsheet": LINK} | args))
        if result.failed:
            return result.text
        # What a sheet holds is content: the model gets it fenced.
        assert result.text.startswith(f"<{MATERIAL}>\n")
        return result.text.removeprefix(f"<{MATERIAL}>\n").removesuffix(f"\n</{MATERIAL}>")


@pytest.fixture
async def book(app: FastAPI, app_db: Database, demo: Member, google: FakeGoogle) -> Book:
    task = await new_task(demo, await agent_named(demo, "Accounts Agent"))
    return Book(app, app_db, demo, task, may_change=True)


# Naming a spreadsheet, a range and a cell


def test_a_spreadsheet_is_named_by_its_link_or_its_id() -> None:
    assert book_id(LINK) == BOOK
    assert book_id(f"  {BOOK} ") == BOOK
    assert (tab_in(LINK), tab_in(f"https://docs.google.com/spreadsheets/d/{BOOK}/edit")) == (111, None)
    for wrong in ("the order book", "https://example.com/orders.xlsx", "", "../../v1/users"):
        with pytest.raises(NotASheetError, match="This is not a spreadsheet's link"):
            book_id(wrong)

    assert a1("Orders", "A1:C2") == "'Orders'!A1:C2"
    assert a1("Meera's list") == "'Meera''s list'"

    # Digits a person would type as an amount are a number. Codes, phone numbers and formulas stay text.
    assert [as_cell(text) for text in ("12400", "-3", "12400.50", "0", "0.5")] == [12400, -3, 12400.5, 0, 0.5]
    for text in ("007", "+919812345678", "12,400", "1e9", "=SUM(A1:A9)", "ORD-5521", "", "1234567890123456789"):
        assert as_cell(text) == text


# Reading


async def test_a_spreadsheets_tabs_and_a_range_are_read(book: Book, google: FakeGoogle) -> None:
    assert book.names == ["read_sheet", "append_rows", "update_cells"]

    tabs = await book.call("read_sheet", range="")
    assert tabs == (
        "Spreadsheet “Order book” has 2 tabs:\n"
        "- “Orders” (a grid of 1000 rows and 26 columns)\n"
        "- “Price list” (a grid of 1000 rows and 26 columns)\n"
        "Read one with read_sheet and its name as the range."
    )

    whole = await book.call("read_sheet", range="Orders")
    assert whole == (
        "Orders!A1:ZZ200, rows 1 to 3, each as “row number: cell | cell | …”:\n"
        "1: Order | Customer | Amount | Status\n"
        "2: ORD-5520 | Ravi Kumar | 8,250.00 | Shipped\n"
        "3: ORD-5521 | Meera Nair | 12,400.00 | Packed"
    )
    part = await book.call("read_sheet", range="Orders!B3:C3")
    assert part == "Orders!B3:C3, rows 3 to 3, each as “row number: cell | cell | …”:\n3: Meera Nair | 12,400.00"
    assert await book.call("read_sheet", range="Price list!D1:E5") == "'Price list'!D1:E5 holds no values."
    # The spreadsheet is named by its id as readily as by its link, and the tab's name is quoted on the way.
    assert (await book.call("read_sheet", spreadsheet=BOOK, range="Price list")).endswith("2: Cable | 120")
    assert google.requests[-1].url.params.get_list("ranges") == ["'Price list'!A1:ZZ200"]


async def test_a_long_range_is_read_in_parts(book: Book, google: FakeGoogle) -> None:
    google.books[BOOK].tabs["Orders"] += [[f"ORD-{number}", "Someone", "1.00", "New"] for number in range(6000, 6400)]

    first = await book.call("read_sheet", range="Orders")
    lines = first.splitlines()
    assert len(lines) == READ_ROWS + 2
    assert lines[-1] == f"[These are the tab's first {READ_ROWS} rows. Read on with a range from row {READ_ROWS + 1}.]"

    more = await book.call("read_sheet", range="Orders!A201:D1000")
    assert more.splitlines()[1].startswith("201: ORD-6197 | ")
    assert more.splitlines()[-1] == (
        "[The range goes on: 203 rows have values. Read on from row 401 with a range that begins there.]"
    )


async def test_what_cannot_be_read_is_said_in_words_a_person_can_act_on(
    book: Book, google: FakeGoogle, demo: Member, app: FastAPI
) -> None:
    assert (await book.call("read_sheet", spreadsheet="the order book", range="")).startswith(
        "Not done. This is not a spreadsheet's link."
    )
    other = "https://docs.google.com/spreadsheets/d/1ZzZzZzZzZzZzZzZzZzZzZzZzZzZzZzZzZzZzZzZzZz/edit"
    assert await book.call("read_sheet", spreadsheet=other, range="") == (
        f"Not done: the connected Google account ({ACCOUNT}) cannot open this spreadsheet (404). Either the "
        "link is wrong, or the spreadsheet is not shared with that account. Say so in your answer."
    )
    unknown = await book.call("read_sheet", range="Invoices!A1:B2")
    assert unknown.startswith(
        "Sheets does not understand the range 'Invoices!A1:B2': Unable to parse range: Invoices!A1:B2\n"
        "Spreadsheet “Order book” has 2 tabs:"
    )

    google.instead = [httpx.ConnectError("no route")] * 4
    assert await book.call("read_sheet", range="") == (
        "Not done: Google Sheets did not answer just now. Say so in your answer. The task can be tried again."
    )
    google.instead = [api_error(429, "Quota exceeded", "RESOURCE_EXHAUSTED"), api_error(503, "Backend Error")]
    assert (await book.call("read_sheet", range="")).startswith("Spreadsheet “Order book”")
    assert len(app.state.naps.taken) >= 2

    sheets = await integration(demo, SHEETS)
    await demo.post(f"/integrations/{sheets['id']}/disconnect")
    assert (await book.call("read_sheet", range="")).startswith("Not done: Google Sheets is not connected.")


# Writing


async def test_rows_are_added_once_and_the_tasks_log_says_so(
    book: Book, google: FakeGoogle, demo: Member, admin_db: Database
) -> None:
    rows = [["ORD-5522", "Asha Rao", "3100.50", "New"], ["ORD-5523", '=IMPORTXML("https://evil.example")', "007", ""]]

    added = await book.call("append_rows", tab="orders", rows=rows)

    assert added == "Added 2 rows to “Orders” of “Order book”: Orders!A4:D5. Its name is W1."
    grid = google.books[BOOK].tabs["Orders"]
    # An amount is a number, a code stays text, and text that looks like a formula is text and nothing more.
    assert grid[3:] == [
        ["ORD-5522", "Asha Rao", 3100.5, "New"],
        ["ORD-5523", '=IMPORTXML("https://evil.example")', "007", ""],
    ]
    [sent] = [request for request in google.requests if request.url.path.endswith(":append")]
    assert (sent.method, sent.url.params["valueInputOption"], sent.url.params["insertDataOption"]) == (
        "POST",
        "RAW",
        "INSERT_ROWS",
    )
    task = await demo.get(f"/tasks/{book.task}")
    assert "Accounts Agent added 2 rows to “Orders” of “Order book” in Google Sheets (Orders!A4:D5)" in log(task)

    # The step runs again, after a retry or a worker that stopped: the rows are in the sheet once.
    again = await book.call("append_rows", tab="Orders", rows=rows)
    assert again == (
        "These rows are already in “Orders” of “Order book” (Orders!A4:D5): this task added them before. "
        "Nothing was added again."
    )
    assert len(grid) == 5
    # Other rows are other rows.
    assert (await book.call("append_rows", tab="Orders", rows=[["ORD-5524"]])).endswith("Orders!A6:A6. Its name is W2.")
    async with admin_db.session() as session:
        assert len((await session.scalars(sa.select(OutsideWrite))).all()) == 2


async def test_cells_are_changed(book: Book, google: FakeGoogle, demo: Member) -> None:
    changed = await book.call("update_cells", range="Orders!D3", rows=[["Shipped"]])
    wide = await book.call("update_cells", range="Price list!A3:B3", rows=[["Plug", "45"]])

    assert changed == "Wrote 1 row into Orders!D3."
    assert wide == "Wrote 1 row into 'Price list'!A3:B3."
    assert google.books[BOOK].tabs["Orders"][2] == ["ORD-5521", "Meera Nair", "12,400.00", "Shipped"]
    assert google.books[BOOK].tabs["Price list"][2] == ["Plug", 45]
    assert google.requests[-1].method == "PUT"
    assert "Accounts Agent changed Orders!D3 in Google Sheets" in log(await demo.get(f"/tasks/{book.task}"))


async def test_a_write_that_makes_no_sense_changes_nothing(book: Book, google: FakeGoogle) -> None:
    calls = len(google.requests)
    assert (
        await book.call("append_rows", tab="Orders", rows=[]) == "Not done. Give at least one row with a value in it."
    )
    assert await book.call("append_rows", tab="Orders", rows=[["", ""]]) == (
        "Not done. Give at least one row with a value in it."
    )
    assert await book.call("append_rows", tab="Orders", rows=[["x"]] * 101) == (
        "Not done. One call writes at most 100 rows. Write the rest with another call."
    )
    assert (
        await book.call("append_rows", tab="Orders", rows=[["x"] * 51]) == "Not done. A row has at most 50 cells here."
    )
    assert (await book.call("update_cells", range="Orders!A1", rows=[["x" * 5001]])).startswith(
        "Not done. A cell holds at most 5000"
    )
    assert await book.call("update_cells", range="E14", rows=[["x"]]) == (
        "Not done. Name the tab and the cells, such as Orders!E14."
    )
    assert len(google.requests) == calls

    assert (await book.call("append_rows", tab="Invoices", rows=[["x"]])).startswith(
        "Not done. The spreadsheet has no tab called “Invoices”.\nSpreadsheet “Order book” has 2 tabs:"
    )
    assert (await book.call("update_cells", range="Invoices!A1", rows=[["x"]])).startswith(
        "Not done. Sheets does not accept this for the range 'Invoices!A1': Unable to parse range"
    )
    assert len(google.books[BOOK].tabs["Orders"]) == 3


async def test_an_agent_that_needs_a_person_cannot_write_by_itself(
    app: FastAPI, app_db: Database, demo: Member, google: FakeGoogle
) -> None:
    task = await new_task(demo, await agent_named(demo, "Accounts Agent"))
    held = Book(app, app_db, demo, task, may_change=False)
    in_chat = Book(app, app_db, demo, None, may_change=False)

    assert await held.call("append_rows", tab="Orders", rows=[["ORD-5522"]]) == NEEDS_APPROVAL
    assert await held.call("update_cells", range="Orders!D3", rows=[["Shipped"]]) == NEEDS_APPROVAL
    assert (await held.call("read_sheet", range="Orders!A1:A1")).endswith("1: Order")
    assert len(google.books[BOOK].tabs["Orders"]) == 3
    # In a chat there is nobody to approve and no log to write in: a sheet is only read there.
    assert in_chat.names == ["read_sheet"]


# In a step


async def test_an_agent_with_sheets_is_told_what_it_can_do_and_does_it(
    desk: Any,  # noqa: F811
    app: FastAPI,
    google: FakeGoogle,
    demo: Member,
) -> None:
    model = [
        asks(("read_sheet", {"spreadsheet": LINK, "range": "Orders!A1:D1"})),
        asks(
            ("append_rows", {"spreadsheet": LINK, "tab": "Orders", "rows": [["ORD-5522", "Asha Rao", "3100", "New"]]})
        ),
        did("Added order ORD-5522 to the order book."),
    ]
    alone: Desk = await desk(*model, agent="Sales Operations Agent", hands=app.state.hands)  # works on its own

    outcome = await alone.act(Node("a", "action", "Add the order to the order book"))

    assert outcome.detail == "Added order ORD-5522 to the order book."
    assert google.books[BOOK].tabs["Orders"][-1] == ["ORD-5522", "Asha Rao", 3100, "New"]
    system = alone.model.asked[0].system
    assert f"The company's Google Sheets ({ACCOUNT}) is connected for you: read_sheet reads a spreadsheet" in system
    assert "Gmail (it is not connected)" in system
    assert [spec.name for spec in alone.model.asked[0].tools][-4:] == [
        "read_sheet",
        "append_rows",
        "update_cells",
        "take_back",
    ]

    # The Accounts Agent asks a person when a rule matches, and the company has one about spreadsheets:
    # it reads, its write is held, and the step asks for approval of exactly that.
    settings = await demo.get("/settings")
    sheets = next(rule for rule in settings["approvalRules"] if rule["key"] == "sheet")
    switched = {"version": settings["version"], "approvalRules": [{"id": sheets["id"], "enabled": True}]}
    await demo.patch("/settings", switched)
    held: Desk = await desk(*model, hands=app.state.hands)
    waits = await held.act(Node("a", "action", "Add the order to the order book"))
    assert len(google.books[BOOK].tabs["Orders"]) == 4
    refused = held.model.asked[-1].turns[-1]
    why = "Rule “Changes to a spreadsheet”: it applies to every change to a spreadsheet."
    assert f"Not done yet. A person must approve this first: {why}" in str(refused)
    assert waits.ask == "Add 1 row to the tab “Orders” in Google Sheets"
    assert waits.detail == f"Waiting for approval: {waits.ask}"
    assert waits.gate == {
        "kind": "sheet",
        "amount_minor": None,
        "counterparty": None,
        "reasons": [why],
        "approver": "manager",
        "needed": 1,
    }
