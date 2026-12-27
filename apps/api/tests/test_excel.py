"""A company connects its Microsoft 365 account, and an agent works in the Excel workbooks of its OneDrive."""

from typing import Any
from uuid import UUID

import httpx
import pytest
import sqlalchemy as sa
from fastapi import FastAPI

from opsdesk_api.core.config import Settings
from opsdesk_api.core.db import Database
from opsdesk_api.engine.plan import Node
from opsdesk_api.modules.integrations.a1 import Block, column_name, column_number
from opsdesk_api.modules.integrations.connectors import CONNECTORS, MicrosoftAddresses, provider_of
from opsdesk_api.modules.integrations.enums import IntegrationKind
from opsdesk_api.modules.integrations.excel import as_written
from opsdesk_api.modules.integrations.models import IntegrationCredential
from opsdesk_api.runtime.chat import ToolCall
from opsdesk_api.runtime.guard import MATERIAL
from opsdesk_api.runtime.tools import NEEDS_APPROVAL, Reach, Toolbox
from opsdesk_api.runtime.workbooks import workbook_tools

from .ai import asks, did
from .conftest import Member
from .connections import FakeMicrosoft, Sheet, connect, connected, graph_error, integration
from .test_ai_agent import Desk, desk  # noqa: F401 (the fixture)
from .test_engine_runs import agent_named, log, new_task

pytestmark = pytest.mark.usefixtures("clean_database")

EXCEL = IntegrationKind.EXCEL
ACCOUNT = "accounts@northstar.example"
ORDERS = "Reports/Orders.xlsx"


@pytest.fixture
async def microsoft(app: FastAPI, settings: Settings, demo: Member) -> FakeMicrosoft:
    """The demo company's Microsoft account is connected, with two workbooks in its OneDrive."""
    microsoft = FakeMicrosoft()
    connected(app, settings, microsoft=microsoft)
    await connect(demo, microsoft, EXCEL)
    microsoft.requests.clear()
    microsoft.file(
        ORDERS,
        Orders=[
            ["Order", "Customer", "Amount", "Status"],
            ["ORD-5520", "Ravi Kumar", "8,250.00", "Shipped"],
            ["ORD-5521", "Meera Nair", "12,400.00", "Packed"],
        ],
        Price_list=Sheet([["Item", "Price"], ["Cable", 120]], table="Prices"),
        Empty=[],
    )
    microsoft.file("Price list 2025.xlsx", Sheet1=[["Item"]])
    return microsoft


class Book:
    """The Excel tools of one step, called as a model would call them."""

    def __init__(self, app: FastAPI, db: Database, member: Member, task_id: str | None, *, may_change: bool) -> None:
        tools = workbook_tools(app.state.hands.excel, account=ACCOUNT, agent="Accounts Agent", in_task=bool(task_id))
        reach = Reach(db, member.company_id, UUID(task_id) if task_id else None, step="a")
        self.box = Toolbox(tools, reach, may_change_things=may_change)
        self.names = [spec.name for spec in self.box.specs]
        self.task = task_id

    async def call(self, tool: str, /, **args: Any) -> str:
        given = args if tool == "find_workbooks" else {"workbook": ORDERS} | args
        result = await self.box.call(ToolCall("call-1", tool, given))
        if result.failed:
            return result.text
        assert result.text.startswith(f"<{MATERIAL}>\n")  # what a workbook holds is content
        return result.text.removeprefix(f"<{MATERIAL}>\n").removesuffix(f"\n</{MATERIAL}>")


@pytest.fixture
async def book(app: FastAPI, app_db: Database, demo: Member, microsoft: FakeMicrosoft) -> Book:
    task = await new_task(demo, await agent_named(demo, "Accounts Agent"))
    return Book(app, app_db, demo, task, may_change=True)


def grid(microsoft: FakeMicrosoft, sheet: str) -> list[list[Any]]:
    return next(file for file in microsoft.files.values() if file.path == ORDERS).sheets[sheet].grid


# Connecting


async def test_a_company_connects_its_microsoft_account(
    app: FastAPI, settings: Settings, demo: Member, admin_db: Database
) -> None:
    microsoft = FakeMicrosoft()
    connected(app, settings, microsoft=microsoft)
    before = await integration(demo, EXCEL)
    assert (before["status"], before["connectable"], before["setup"]) == ("not_connected", True, None)

    after = await connect(demo, microsoft, EXCEL)

    # What is asked for: a refresh token, who the account is, and its own files. Nothing of its mail.
    assert microsoft.asked.split() == ["offline_access", "User.Read", "Files.ReadWrite"]
    assert (after["status"], after["account"]) == ("connected", ACCOUNT)
    assert after["permissions"][-1] == "No access to mail, or to files other people shared with this account"
    async with admin_db.session() as session:
        [kept] = (await session.scalars(sa.select(IntegrationCredential))).all()
    # Microsoft names what it gave in full. It is the same permission.
    assert (kept.provider, "https://graph.microsoft.com/Files.ReadWrite" in kept.scopes) == ("microsoft", True)
    assert "ms-refresh-1" not in (kept.refresh or "")  # sealed

    # Disconnecting forgets the tokens here. Microsoft has no address to tell.
    asked = len(microsoft.requests)
    gone = await demo.post(f"/integrations/{after['id']}/disconnect")
    assert (gone["status"], gone["account"], len(microsoft.requests)) == ("not_connected", None, asked)


async def test_a_connection_that_was_given_too_little_is_not_kept(
    app: FastAPI, settings: Settings, demo: Member
) -> None:
    from urllib.parse import parse_qs, urlsplit

    from .connections import come_back

    microsoft = FakeMicrosoft()
    microsoft.grants = "https://graph.microsoft.com/User.Read"
    connected(app, settings, microsoft=microsoft)
    one = await integration(demo, EXCEL)
    url = (await demo.post(f"/integrations/{one['id']}/connect"))["url"]

    back = await come_back(demo, state=parse_qs(urlsplit(url).query)["state"][0], code=microsoft.sign_in(url))

    assert back["connect"] == "partial"
    assert (await integration(demo, EXCEL))["status"] == "not_connected"


def test_where_microsoft_is_reached_and_who_may_sign_in(settings: Settings) -> None:
    real = MicrosoftAddresses.of(settings)
    assert real.authorize == "https://login.microsoftonline.com/organizations/oauth2/v2.0/authorize"
    assert real.token == "https://login.microsoftonline.com/organizations/oauth2/v2.0/token"
    assert real.graph == "https://graph.microsoft.com/v1.0"
    one_tenant = MicrosoftAddresses.of(settings.model_copy(update={"microsoft_tenant": "contoso.example"}))
    assert one_tenant.authorize == "https://login.microsoftonline.com/contoso.example/oauth2/v2.0/authorize"
    assert provider_of(settings, "microsoft") is None  # not registered on this server
    assert CONNECTORS[EXCEL].given(["files.readwrite", "User.Read"])
    assert not CONNECTORS[EXCEL].given(["https://graph.microsoft.com/Files.Read"])


def test_cells_by_name_and_values_that_stay_values() -> None:
    assert [column_name(number) for number in (1, 26, 27, 702, 703)] == ["A", "Z", "AA", "ZZ", "AAA"]
    assert [column_number(name) for name in ("A", "z", "AA", "ZZ")] == [1, 26, 27, 702]
    assert Block.parse("b7:D9") == Block(2, 7, 3, 3)
    assert Block.parse("$E$14") == Block(5, 14, 1, 1)
    assert (Block(2, 7, 3, 3).address, Block(5, 14, 1, 1).address) == ("B7:D9", "E14")
    for wrong in ("", "A", "7", "A0", "D9:B7", "Orders!A1", "A1:B2:C3", "A1'); DROP"):
        assert Block.parse(wrong) is None

    # Text that Excel would work out as a formula is written as text.
    assert [as_written(cell) for cell in ("=SUM(A1:A9)", "+91 98123", "-see note", "@home")] == [
        "'=SUM(A1:A9)",
        "'+91 98123",
        "'-see note",
        "'@home",
    ]
    assert [as_written(cell) for cell in ("ORD-5521", -3, 12.5, True, "")] == ["ORD-5521", -3, 12.5, True, ""]


# Finding and reading


async def test_workbooks_are_found_and_read(book: Book, microsoft: FakeMicrosoft) -> None:
    assert book.names == ["find_workbooks", "read_workbook", "append_workbook_rows", "update_workbook_cells"]

    found = await book.call("find_workbooks", words="price")
    assert found == "id 01NORTHSTAR0002 | Price list 2025.xlsx"  # the search's other kinds of file are left out
    assert await book.call("find_workbooks", words="payroll") == (
        f"No Excel workbook in the OneDrive of the connected Microsoft account ({ACCOUNT}) matches 'payroll'."
    )
    assert (await book.call("find_workbooks", words="orders")) == f"id 01NORTHSTAR0001 | {ORDERS}"

    assert await book.call("read_workbook", sheet="", range="") == (
        f"Workbook “{ORDERS}” has 3 sheets: “Orders”, “Price list”, “Empty”. Read one with read_workbook and its name."
    )
    whole = await book.call("read_workbook", sheet="Orders", range="")
    assert whole == (
        "Sheet “Orders” of “Orders.xlsx”, A1:D3, each row as “row number: cell | cell | …”:\n"
        "1: Order | Customer | Amount | Status\n"
        "2: ORD-5520 | Ravi Kumar | 8,250.00 | Shipped\n"
        "3: ORD-5521 | Meera Nair | 12,400.00 | Packed"
    )
    # By its id as readily as by its path, and a sheet's name with a space in it.
    part = await book.call("read_workbook", workbook="01NORTHSTAR0001", sheet="Price list", range="A2:B2")
    assert part.endswith("A2:B2, each row as “row number: cell | cell | …”:\n2: Cable | 120")
    assert "/workbook/worksheets/Price%20list/range(address='A2:B2')" in str(microsoft.requests[-1].url)
    assert (
        await book.call("read_workbook", sheet="Empty", range="") == "Sheet “Empty” of “Orders.xlsx” holds no values."
    )
    assert await book.call("read_workbook", sheet="Orders", range="F1:G9") == "F1:G9 of sheet “Orders” holds no values."


async def test_a_long_sheet_is_read_in_parts(book: Book, microsoft: FakeMicrosoft) -> None:
    grid(microsoft, "Orders").extend([f"ORD-{number}", "Someone"] for number in range(6000, 6300))

    first = await book.call("read_workbook", sheet="Orders", range="")
    assert (
        first.splitlines()[0] == "Sheet “Orders” of “Orders.xlsx”, A1:D200, each row as “row number: cell | cell | …”:"
    )
    assert first.splitlines()[-1] == "[Only rows up to 200 were read. Read on with a range that begins at row 201.]"

    more = await book.call("read_workbook", sheet="Orders", range="A201:B1000")
    assert more.splitlines()[1] == "201: ORD-6197 | Someone"
    assert more.splitlines()[-1] == "[Only rows up to 400 were read. Read on with a range that begins at row 401.]"


async def test_what_cannot_be_read_is_said_in_words_a_person_can_act_on(
    book: Book, microsoft: FakeMicrosoft, demo: Member
) -> None:
    assert await book.call("read_workbook", workbook="Reports/Orders.pdf", sheet="", range="") == (
        "Not done. “Reports/Orders.pdf” is not an Excel workbook: its name must end in .xlsx."
    )
    assert await book.call("read_workbook", workbook="", sheet="", range="") == (
        "Not done. Name the workbook: its path in OneDrive, such as Reports/Orders.xlsx."
    )
    assert await book.call("read_workbook", workbook="Reports/Payroll.xlsx", sheet="", range="") == (
        f"Not done: there is no workbook “Reports/Payroll.xlsx” in the OneDrive of the connected Microsoft account "
        f"({ACCOUNT}) (404). Find it with find_workbooks, or say in your answer that it could not be found."
    )
    assert (await book.call("read_workbook", sheet="Invoices", range="A1:B2")).startswith(
        "Not done: “Orders.xlsx” has nothing of that name"
    )
    assert await book.call("read_workbook", sheet="Orders", range="everything") == (
        "Not done. 'everything' is not a range of cells. Write one like A1:F50."
    )

    microsoft.instead = [httpx.ConnectError("no route")] * 4
    assert await book.call("find_workbooks", words="orders") == (
        "Not done: Excel did not answer just now. Say so in your answer. The task can be tried again."
    )
    # Microsoft says "slow down": it is asked again, and the tool answers.
    microsoft.instead = [graph_error(429, "TooManyRequests", "Too many requests")]
    assert (await book.call("find_workbooks", words="orders")).startswith("id 01NORTHSTAR0001")

    # The sign-in is lost for good: the integration says so, and so does the tool.
    microsoft.access_tokens.clear()
    microsoft.refresh_tokens.clear()
    assert (await book.call("find_workbooks", words="orders")).startswith(
        "Not done: Microsoft Excel needs to be connected again"
    )
    assert (await integration(demo, EXCEL))["status"] == "attention"


async def test_the_access_token_is_renewed_and_the_new_refresh_token_is_kept(
    book: Book, microsoft: FakeMicrosoft, admin_db: Database, app: FastAPI
) -> None:
    async with admin_db.session() as session:
        before = (await session.scalars(sa.select(IntegrationCredential))).one().refresh
    microsoft.access_tokens.clear()  # Microsoft no longer takes the access token

    assert (await book.call("find_workbooks", words="orders")).startswith("id 01NORTHSTAR0001")

    async with admin_db.session() as session:
        after = (await session.scalars(sa.select(IntegrationCredential))).one().refresh
    assert after != before
    assert app.state.vault.open(after or "") == "ms-refresh-2"


# Writing


async def test_rows_are_added_below_what_a_sheet_holds_and_only_once(
    book: Book, microsoft: FakeMicrosoft, demo: Member
) -> None:
    rows = [["ORD-5522", "Asha Rao", "3100.50", "New"], ["ORD-5523", '=HYPERLINK("https://evil.example")']]

    added = await book.call("append_workbook_rows", sheet="Orders", rows=rows)

    assert added == "Added 2 rows to “Orders” of “Orders.xlsx”: A4:D5. Its name is W1."
    assert grid(microsoft, "Orders")[3:] == [
        ["ORD-5522", "Asha Rao", 3100.5, "New"],
        # What looks like a formula is text. The cells the shorter row does not name are left as they are.
        ["ORD-5523", '\'=HYPERLINK("https://evil.example")', "", ""],
    ]
    task = await demo.get(f"/tasks/{book.task}")
    assert "Accounts Agent added 2 rows to “Orders” of “Orders.xlsx” in Excel (A4:D5)" in log(task)

    again = await book.call("append_workbook_rows", sheet="Orders", rows=rows)
    assert again == (
        "These rows are already in “Orders” of “Orders.xlsx” (A4:D5): this task added them before. "
        "Nothing was added again."
    )
    assert len(grid(microsoft, "Orders")) == 5

    # A sheet with nothing in it is filled from its first cell.
    assert await book.call("append_workbook_rows", sheet="Empty", rows=[["Order", "Customer"]]) == (
        "Added 1 row to “Empty” of “Orders.xlsx”: A1:B1. Its name is W2."
    )
    assert grid(microsoft, "Empty") == [["Order", "Customer"]]


async def test_rows_are_added_to_a_sheets_table(book: Book, microsoft: FakeMicrosoft) -> None:
    added = await book.call("append_workbook_rows", sheet="Price list", rows=[["Plug", "45"], ["Tape"]])

    assert added == "Added 2 rows to “Price list” of “Orders.xlsx”: the table “Prices”, A3:B4. Its name is W1."
    assert grid(microsoft, "Price list")[2:] == [["Plug", 45], ["Tape", ""]]  # every row as wide as the table
    assert microsoft.calls("POST") == ["POST /v1.0/me/drive/items/01NORTHSTAR0001/workbook/tables/Prices/rows"]

    assert await book.call("append_workbook_rows", sheet="Price list", rows=[["Wire", "30", "per metre"]]) == (
        "Not done. The table “Prices” in “Price list” of “Orders.xlsx” has 2 columns, and a row has more."
    )
    assert len(grid(microsoft, "Price list")) == 4


async def test_cells_are_changed(book: Book, microsoft: FakeMicrosoft, demo: Member) -> None:
    changed = await book.call("update_workbook_cells", sheet="Orders", cell="D3", rows=[["Shipped"]])
    wide = await book.call("update_workbook_cells", sheet="Orders", cell="B2", rows=[["Ravi K", "8300"], ["Meera N"]])

    assert changed == "Wrote 1 row into D3 of “Orders”."
    assert wide == "Wrote 2 rows into B2:C3 of “Orders”."
    assert grid(microsoft, "Orders")[1:] == [
        ["ORD-5520", "Ravi K", 8300, "Shipped"],
        ["ORD-5521", "Meera N", "12,400.00", "Shipped"],  # the cell the second row does not name keeps its value
    ]
    assert "Accounts Agent changed D3 in “Orders” of “Orders.xlsx” in Excel" in log(
        await demo.get(f"/tasks/{book.task}")
    )

    calls = len(microsoft.calls("PATCH"))
    assert await book.call("update_workbook_cells", sheet="Orders", cell="D3:E4", rows=[["x"]]) == (
        "Not done. 'D3:E4' is not a cell. Name the first cell to write, such as E14."
    )
    assert await book.call("update_workbook_cells", sheet="Orders", cell="D3", rows=[]) == (
        "Not done. Give at least one row with a value in it."
    )
    assert len(microsoft.calls("PATCH")) == calls


async def test_an_agent_that_needs_a_person_cannot_write_by_itself(
    app: FastAPI, app_db: Database, demo: Member, microsoft: FakeMicrosoft
) -> None:
    task = await new_task(demo, await agent_named(demo, "Accounts Agent"))
    held = Book(app, app_db, demo, task, may_change=False)
    in_chat = Book(app, app_db, demo, None, may_change=False)

    assert await held.call("append_workbook_rows", sheet="Orders", rows=[["ORD-5522"]]) == NEEDS_APPROVAL
    assert await held.call("update_workbook_cells", sheet="Orders", cell="D3", rows=[["Shipped"]]) == NEEDS_APPROVAL
    assert len(grid(microsoft, "Orders")) == 3
    assert in_chat.names == ["find_workbooks", "read_workbook"]


async def test_an_agent_with_excel_is_told_what_it_can_do_and_does_it(
    desk: Any,  # noqa: F811
    app: FastAPI,
    microsoft: FakeMicrosoft,
    demo: Member,
) -> None:
    excel = await integration(demo, EXCEL)
    agent = await agent_named(demo, "Sales Operations Agent")  # works on its own
    tools = [*agent["tools"], excel["id"]]
    await demo.patch(f"/agents/{agent['id']}", {"version": agent["version"], "tools": tools})
    model = [
        asks(("read_workbook", {"workbook": ORDERS, "sheet": "Orders", "range": "A1:D1"})),
        asks(("append_workbook_rows", {"workbook": ORDERS, "sheet": "Orders", "rows": [["ORD-5522", "Asha Rao"]]})),
        did("Added order ORD-5522 to Orders.xlsx."),
    ]
    at: Desk = await desk(*model, agent="Sales Operations Agent", hands=app.state.hands)

    outcome = await at.act(Node("a", "action", "Add the order to the workbook"))

    assert outcome.detail == "Added order ORD-5522 to Orders.xlsx."
    assert grid(microsoft, "Orders")[-1] == ["ORD-5522", "Asha Rao"]
    system = at.model.asked[0].system
    assert f"The company's Microsoft Excel ({ACCOUNT}) is connected for you: find_workbooks finds a workbook" in system
    assert [spec.name for spec in at.model.asked[0].tools][-3:] == [
        "append_workbook_rows",
        "update_workbook_cells",
        "take_back",
    ]
