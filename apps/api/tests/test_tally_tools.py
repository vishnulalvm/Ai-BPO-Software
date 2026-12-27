"""An agent's Tally tools, all the way: the tool, the command for the office computer, the connector's
own Tally part, and a pretend Tally that answers in Tally's XML."""

from collections.abc import AsyncIterator
from decimal import Decimal
from typing import Any
from uuid import UUID

import pytest
import sqlalchemy as sa
from fastapi import FastAPI

from opsdesk_api.core.db import Database
from opsdesk_api.engine.plan import Node
from opsdesk_api.modules.integrations.enums import IntegrationKind
from opsdesk_api.modules.integrations.models import OutsideWrite
from opsdesk_api.runtime.books import book_tools
from opsdesk_api.runtime.chat import ToolCall
from opsdesk_api.runtime.guard import MATERIAL
from opsdesk_api.runtime.tools import NEEDS_APPROVAL, Reach, Toolbox

from .ai import asks, did
from .conftest import Member
from .connections import integration
from .office import FakeTally, paired, tally_on_the_computer
from .test_ai_agent import Desk, desk  # noqa: F401 (the fixture)
from .test_engine_runs import agent_named, log, new_task

pytestmark = pytest.mark.usefixtures("clean_database")

COMPANY = "Northstar Distribution"
PURCHASE: dict[str, Any] = {
    "type": "Purchase",
    "date": "2026-12-01",
    "party": "Mehta Traders",
    "reference": "INV-2041",
    "reference_date": "2026-11-28",
    "bill": "",
    "number": "",
    "narration": "Invoice INV-2041 from Mehta Traders",
    "lines": [
        {"ledger": "Mehta Traders", "debit": "", "credit": "1050.00"},
        {"ledger": "Purchase Account", "debit": "1000.00", "credit": ""},
        {"ledger": "Input CGST", "debit": "25.00", "credit": ""},
        {"ledger": "Input SGST", "debit": "25.00", "credit": ""},
    ],
}


@pytest.fixture
async def tally(demo: Member) -> AsyncIterator[FakeTally]:
    """Tally on the company's office computer, which is at work for as long as the test runs."""
    computer = await paired(demo)
    with tally_on_the_computer() as (fake, answer):
        async with computer.at_work(answer):
            yield fake


class Ledgers:
    """The Tally tools of one step, called as a model would call them."""

    def __init__(self, app: FastAPI, db: Database, member: Member, task_id: str | None, *, may_change: bool) -> None:
        tools = book_tools(
            app.state.hands.office, account=f"{COMPANY} on OFFICE-PC", agent="Accounts Agent", in_task=bool(task_id)
        )
        reach = Reach(db, member.company_id, UUID(task_id) if task_id else None, step="a")
        self.box = Toolbox(tools, reach, may_change_things=may_change)
        self.names = [spec.name for spec in self.box.specs]
        self.task = task_id

    async def call(self, tool: str, /, **args: Any) -> str:
        result = await self.box.call(ToolCall("call-1", tool, args))
        if result.failed:
            return result.text
        assert result.text.startswith(f"<{MATERIAL}>\n")  # what the books hold is content
        return result.text.removeprefix(f"<{MATERIAL}>\n").removesuffix(f"\n</{MATERIAL}>")


@pytest.fixture
async def ledgers(app: FastAPI, app_db: Database, demo: Member, tally: FakeTally) -> Ledgers:
    task = await new_task(demo, await agent_named(demo, "Accounts Agent"))
    return Ledgers(app, app_db, demo, task, may_change=True)


async def test_the_books_are_read(ledgers: Ledgers, tally: FakeTally) -> None:
    assert ledgers.names == ["find_ledgers", "find_stock_items", "find_vouchers", "post_voucher"]

    found = await ledgers.call("find_ledgers", words="mehta", group="")
    assert found == (
        "Ledgers in Tally (Northstar Distribution), each as “name | group | GSTIN | balance”:\n"
        "Mehta Traders | Sundry Creditors | 27AAACM1234A1Z5 | 48200.00 Cr\n"
        "Mehta & Sons Packaging | Sundry Creditors | 24AAACM9999A1Z2 | -"
    )
    assert await ledgers.call("find_ledgers", words="nobody", group="") == (
        "No ledger in Tally (Northstar Distribution) matches. Try fewer words."
    )
    assert await ledgers.call("find_stock_items", words="box") == (
        "Stock items in Tally (Northstar Distribution), each as “name | group | in stock | rate | value”:\n"
        "Corrugated Box 12x10 | Packaging | 1200 nos | 15.00/nos | ₹18000.00"
    )
    assert await ledgers.call("find_stock_items", words="tape") == (
        "No stock item in Tally (Northstar Distribution) matches. Try fewer words."
    )

    period = {"from_date": "2026-12-01", "to_date": "2026-12-31", "type": "", "party": "", "words": ""}
    assert await ledgers.call("find_vouchers", **period) == (
        "No voucher in Tally (Northstar Distribution) from 2026-12-01 to 2026-12-31 matches."
    )
    await ledgers.call("post_voucher", **PURCHASE)
    listed = await ledgers.call("find_vouchers", **period | {"party": "mehta"})
    head, voucher, lines = listed.split("\n")
    assert head.startswith("Vouchers in Tally (Northstar Distribution) from 2026-12-01 to 2026-12-31, newest first")
    assert voucher.startswith(
        "2026-12-01 | Purchase 1 | Mehta Traders | ₹1050.00 | INV-2041 | Invoice INV-2041 from Mehta Traders [Opsdesk "
    )
    assert lines == (
        "    Mehta Traders 1050.00 Cr; Purchase Account 1000.00 Dr; Input CGST 25.00 Dr; Input SGST 25.00 Dr"
    )
    assert await ledgers.call("find_vouchers", **period | {"from_date": "2024-01-01"}) == (
        "Not done. The office computer says: Ask for at most a year of vouchers at a time."
    )


async def test_a_voucher_is_posted_once(ledgers: Ledgers, tally: FakeTally, demo: Member, admin_db: Database) -> None:
    posted = await ledgers.call("post_voucher", **PURCHASE)

    assert posted == (
        "Posted: Purchase voucher 1 of 2026-12-01 for ₹1050.00 in Tally (Northstar Distribution). Its name is W1."
    )
    [kept] = tally.vouchers
    assert kept["lines"] == [
        ("Mehta Traders", Decimal("1050.00")),
        ("Purchase Account", Decimal("-1000.00")),
        ("Input CGST", Decimal("-25.00")),
        ("Input SGST", Decimal("-25.00")),
    ]
    assert kept["bills"] == [("Mehta Traders", "INV-2041", "New Ref", "1050.00")]
    task = await demo.get(f"/tasks/{ledgers.task}")
    said = "Accounts Agent posted Purchase voucher 1 of 2026-12-01 for ₹1050.00 in Tally (Northstar Distribution)"
    assert said in log(task)

    # The step runs again (the worker was restarted): the voucher is known here, and Tally is not asked.
    asked = len(tally.requests)
    again = await ledgers.call("post_voucher", **PURCHASE)
    assert again == (
        "Already posted: Purchase voucher 1 of 2026-12-01 for ₹1050.00 in Tally (Northstar Distribution). This task "
        "posted it before; nothing was posted again."
    )
    assert len(tally.requests) == asked

    # The answer was lost before it was written down here: asked again, the office computer's answer of the
    # first time comes back, and Tally still holds one voucher.
    async with admin_db.session() as session:
        await session.execute(sa.delete(OutsideWrite))
    assert await ledgers.call("post_voucher", **PURCHASE) == posted
    assert (len(tally.vouchers), len(tally.imports())) == (1, 1)

    # Another invoice is another voucher.
    other = await ledgers.call("post_voucher", **PURCHASE | {"reference": "INV-2042"})
    assert other == (
        "Posted: Purchase voucher 2 of 2026-12-01 for ₹1050.00 in Tally (Northstar Distribution). Its name is W2."
    )


async def test_what_tally_will_not_take_comes_back_in_words(ledgers: Ledgers, tally: FakeTally, demo: Member) -> None:
    lines = [
        {"ledger": "Mehta Trader", "debit": "", "credit": "1050.00"},
        {"ledger": "Purchase Account", "debit": "1050.00", "credit": ""},
    ]
    assert await ledgers.call("post_voucher", **PURCHASE | {"party": "", "lines": lines}) == (
        "Not done. The office computer says: There is no ledger “Mehta Trader” in Tally (Northstar Distribution). "
        "Close to it: “Mehta Traders”. A ledger is created in Tally, not from Opsdesk."
    )
    uneven = [dict(PURCHASE["lines"][0]), {"ledger": "Purchase Account", "debit": "1000.00", "credit": ""}]
    assert await ledgers.call("post_voucher", **PURCHASE | {"lines": uneven}) == (
        "Not done. The office computer says: The voucher does not balance: debits are 1000.00 and credits are 1050.00."
    )
    wrong = await ledgers.call("post_voucher", **PURCHASE | {"type": "Stock Journal"})
    assert wrong.startswith("The arguments are not valid. type: Input should be 'Purchase', 'Sales', 'Payment'")
    tally.companies = []
    assert await ledgers.call("post_voucher", **PURCHASE) == (
        "Not done. The office computer says: Tally is running, but no company is open in it. Open the company's "
        "books in Tally."
    )
    assert tally.vouchers == []
    assert "posted" not in " ".join(log(await demo.get(f"/tasks/{ledgers.task}")))


async def test_an_agent_that_needs_a_person_cannot_post_by_itself(
    app: FastAPI, app_db: Database, demo: Member, tally: FakeTally
) -> None:
    task = await new_task(demo, await agent_named(demo, "Accounts Agent"))
    held = Ledgers(app, app_db, demo, task, may_change=False)
    in_chat = Ledgers(app, app_db, demo, None, may_change=False)

    assert await held.call("post_voucher", **PURCHASE) == NEEDS_APPROVAL
    assert tally.imports() == []
    assert (await held.call("find_ledgers", words="hdfc", group="")).endswith(
        "HDFC Bank | Bank Accounts | - | 161340.50 Dr"
    )
    assert in_chat.names == ["find_ledgers", "find_stock_items", "find_vouchers"]


async def test_an_agent_with_tally_posts_the_invoice_it_was_given(
    desk: Any,  # noqa: F811
    app: FastAPI,
    tally: FakeTally,
    demo: Member,
) -> None:
    books = await integration(demo, IntegrationKind.TALLY)
    assert (books["status"], books["account"]) == ("connected", "Northstar Distribution on OFFICE-PC")
    agent = await agent_named(demo, "Sales Operations Agent")  # works on its own
    await demo.patch(f"/agents/{agent['id']}", {"version": agent["version"], "tools": [books["id"]]})
    model = [
        asks(("find_ledgers", {"words": "mehta traders", "group": ""})),
        asks(("post_voucher", PURCHASE)),
        did("Posted purchase voucher 1 for INV-2041 from Mehta Traders, ₹1,050.00."),
    ]
    at: Desk = await desk(*model, agent="Sales Operations Agent", hands=app.state.hands)

    outcome = await at.act(Node("a", "action", "Post the invoice in Tally"))

    assert outcome.detail == "Posted purchase voucher 1 for INV-2041 from Mehta Traders, ₹1,050.00."
    assert [(one["type"], one["number"], one["party"]) for one in tally.vouchers] == [
        ("Purchase", "1", "Mehta Traders")
    ]
    system = at.model.asked[0].system
    assert "The company's Tally (Northstar Distribution on OFFICE-PC) is connected for you: find_ledgers" in system
    offered = [spec.name for spec in at.model.asked[0].tools]
    assert offered[-5:] == ["find_ledgers", "find_stock_items", "find_vouchers", "post_voucher", "take_back"]
    # The voucher is in the task's log, for the people who read it later.
    assert "Sales Operations Agent posted Purchase voucher 1" in " ".join(log(await demo.get(f"/tasks/{at.task_id}")))
