"""An agent's action meets the company's approval rules: what is held, what the request says, what a yes
covers, who may say it, and what happens when nobody does."""

from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

import pytest
from fastapi import FastAPI

from opsdesk_api.core.db import Database
from opsdesk_api.engine.executors import Job
from opsdesk_api.engine.plan import Node
from opsdesk_api.modules.agents.repository import AgentRepository
from opsdesk_api.modules.approvals.enums import ActionKind
from opsdesk_api.modules.approvals.rules import Covered, Risk
from opsdesk_api.modules.identity.enums import Role
from opsdesk_api.modules.integrations.enums import IntegrationKind
from opsdesk_api.modules.tasks.repository import TaskRepository
from opsdesk_api.runtime.books import PostVoucher, book_tools, voucher_risk
from opsdesk_api.runtime.chat import ToolCall
from opsdesk_api.runtime.gate import Gate
from opsdesk_api.runtime.tools import Reach, Toolbox

from .ai import Mine, asks, did, says
from .conftest import Member, add_member
from .connections import integration
from .engine import Engine, running_engine
from .office import FakeTally
from .test_engine_runs import agent_named, approvals_of, current, log, new_task, steps
from .test_tally_tools import COMPANY, PURCHASE, tally  # noqa: F401 (the fixture)
from .test_workspace_writes import ACTION, TRIGGER, graph, new_agent_body

pytestmark = pytest.mark.usefixtures("clean_database")

TITLE = "Post the invoice from Mehta Traders"
ABOVE = "Rule “Entries and payments above an amount”: the amount, ₹1,50,000, is above ₹1,00,000."
FIRST = "Rule “First time with a vendor or customer”: Opsdesk has done nothing with “Mehta Traders” before."
WAITS = says({"done": False, "summary": "The voucher waits for approval.", "result": None, "fields": [], "check": None})


def purchase(amount: str, **more: Any) -> dict[str, Any]:
    lines = [
        {"ledger": "Mehta Traders", "debit": "", "credit": amount},
        {"ledger": "Purchase Account", "debit": amount, "credit": ""},
    ]
    return PURCHASE | {"lines": lines} | more


LARGE = purchase("150000.00")


async def books_agent(member: Member, policy: str = "selected", *nodes: dict[str, Any]) -> dict[str, Any]:
    """An agent that can post in Tally, with a workflow of one step unless others are given."""
    books = await integration(member, IntegrationKind.TALLY)
    drawn = graph(TRIGGER, *(nodes or (ACTION | {"title": "Post the invoice in Tally"},)))
    body = await new_agent_body(member, name="Books Agent", approvalPolicy=policy, workflow=drawn, tools=[books["id"]])
    agent: dict[str, Any] = (await member.post("/agents", body, expect=201))["agent"]
    return agent


async def rule(member: Member, key: str, **change: Any) -> None:
    settings = await member.get("/settings")
    found = next(one for one in settings["approvalRules"] if one["key"] == key)
    await member.patch("/settings", {"version": settings["version"], "approvalRules": [{"id": found["id"]} | change]})


async def decide(member: Member, request: dict[str, Any], decision: str = "approved", expect: int = 200) -> Any:
    return await member.post(f"/approvals/{request['id']}/decision", {"decision": decision}, expect=expect)


# What a voucher is, for the rules


def test_a_voucher_says_what_it_is() -> None:
    risk = voucher_risk(PostVoucher(**PURCHASE))
    assert risk == Risk(
        ActionKind.POSTING, "Post a Purchase voucher of ₹1,050 for Mehta Traders in Tally", 105000, ("Mehta Traders",)
    )
    paid = voucher_risk(PostVoucher(**purchase("2,50,000.50", type="Payment", party="")))
    assert (paid.kind, paid.amount_minor, paid.parties) == (ActionKind.PAYMENT, 25000050, ())
    assert paid.summary == "Post a Payment voucher of ₹2,50,000.50 in Tally"
    # Two sides that differ: the larger one counts. An amount that is not one counts as nothing.
    uneven = purchase("900.00")
    uneven["lines"][1]["debit"] = "nine hundred"
    assert voucher_risk(PostVoucher(**uneven)).amount_minor == 90000
    uneven["lines"][0]["credit"] = "-5"
    assert voucher_risk(PostVoucher(**uneven)).amount_minor is None


# The gate, tool by tool


class Counter:
    """The Tally tools of one step of one agent, behind the step's gate."""

    def __init__(self, app: FastAPI, db: Database, job: Job) -> None:
        tools = book_tools(
            app.state.hands.office, account=f"{COMPANY} on OFFICE-PC", agent=job.agent.name, in_task=True
        )
        self.gate = Gate(db, job)
        self.box = Toolbox(
            tools, Reach(db, job.task.company_id, job.task.id, step="a"), may_change_things=False, gate=self.gate
        )

    async def post(self, voucher: dict[str, Any]) -> str:
        return (await self.box.call(ToolCall("call-1", "post_voucher", voucher))).text


async def counter(app: FastAPI, db: Database, member: Member, agent: str, *covered: Covered) -> Counter:
    task_id = await new_task(member, await agent_named(member, agent))
    async with db.acting_for(member.company_id) as session:
        task = await TaskRepository(session).get(member.company_id, UUID(task_id))
        assert task is not None
        found = await AgentRepository(session).get(member.company_id, task.agent_id)
        assert found is not None
    return Counter(app, db, Job(db, task, found, Node("a", "action", "Post"), approved=bool(covered), covered=covered))


async def test_an_action_is_held_with_its_reasons(
    app: FastAPI,
    app_db: Database,
    demo: Member,
    tally: FakeTally,  # noqa: F811
) -> None:
    accounts = await counter(app, app_db, demo, "Accounts Agent")  # asks when a rule matches

    told = await accounts.post(LARGE)

    assert told == (
        f"Not done yet. A person must approve this first: {ABOVE} {FIRST} Opsdesk asks a manager, an admin or the "
        "owner now. Do nothing more in this step: end it with done set to false, and say in the summary what waits "
        "for approval. When it is approved this step runs again, and you do it then."
    )
    assert tally.imports() == []
    [held] = accounts.gate.held
    assert held.as_dict() == {
        "kind": "posting",
        "amount_minor": 15000000,
        "counterparty": "Mehta Traders",
        "reasons": [ABOVE, FIRST],
        "approver": "manager",
        "needed": 1,
    }


async def test_what_no_rule_matches_is_done_and_the_party_is_known_afterwards(
    app: FastAPI,
    app_db: Database,
    demo: Member,
    tally: FakeTally,  # noqa: F811
) -> None:
    await rule(demo, "new-vendor", enabled=False)
    accounts = await counter(app, app_db, demo, "Accounts Agent")

    assert "Posted: Purchase voucher 1" in await accounts.post(PURCHASE)
    assert accounts.gate.held == []

    # The rule about first times is on again: Mehta Traders is not new any more, somebody else is.
    await rule(demo, "new-vendor", enabled=True)
    again = await counter(app, app_db, demo, "Accounts Agent")
    assert "Posted: Purchase voucher 2" in await again.post(PURCHASE | {"reference": "INV-2042"})
    other = PURCHASE | {"party": "Mehta & Sons Packaging", "reference": "INV-77"}
    assert "Opsdesk has done nothing with “Mehta & Sons Packaging” before" in await again.post(other)
    assert len(tally.vouchers) == 2


async def test_a_voucher_tally_refused_does_not_make_the_party_known(
    app: FastAPI,
    app_db: Database,
    demo: Member,
    tally: FakeTally,  # noqa: F811
) -> None:
    await rule(demo, "new-vendor", enabled=False)
    accounts = await counter(app, app_db, demo, "Accounts Agent")
    uneven = PURCHASE | {"lines": PURCHASE["lines"][:2]}
    assert (await accounts.post(uneven)).count("does not balance") == 1

    await rule(demo, "new-vendor", enabled=True)
    assert "Opsdesk has done nothing with “Mehta Traders” before" in await accounts.post(PURCHASE)


async def test_each_setting_of_an_agent(app: FastAPI, app_db: Database, demo: Member, tally: FakeTally) -> None:  # noqa: F811
    # Works on its own: the rules do not stop it.
    alone = await counter(app, app_db, demo, "Sales Operations Agent")
    assert "Posted: Purchase voucher 1" in await alone.post(LARGE)

    # Always asks: also for what no rule is about.
    always = await counter(app, app_db, demo, "Purchase Agent")
    told = await always.post(PURCHASE | {"reference": "INV-9"})
    assert "Purchase Agent asks a person before every change outside Opsdesk (its approval setting)." in told
    assert len(tally.vouchers) == 1

    # A yes covers that voucher or a smaller one for the same party, and nothing else.
    yes = Covered(ActionKind.POSTING, 105000, "Mehta Traders")
    approved = await counter(app, app_db, demo, "Purchase Agent", yes)
    assert "Not done yet" in await approved.post(LARGE | {"reference": "INV-10"})
    assert "Posted: Purchase voucher 2" in await approved.post(PURCHASE | {"reference": "INV-9"})


# Through the engine


@pytest.fixture
async def engine(app: FastAPI, app_db: Database, dsn: str, tally: FakeTally) -> AsyncIterator[Engine]:  # noqa: F811
    async with running_engine(app_db, dsn, hands=app.state.hands) as engine:
        yield engine


async def test_a_large_voucher_waits_for_a_person_and_is_posted_once(
    app: FastAPI,
    app_db: Database,
    dsn: str,
    demo: Member,
    tally: FakeTally,  # noqa: F811
) -> None:
    model = Mine(
        TITLE,
        asks(("post_voucher", LARGE)),
        WAITS,
        asks(("post_voucher", LARGE)),
        did("Posted purchase voucher 1 for Mehta Traders, ₹1,50,000."),
        # The second task: a small invoice from the same vendor.
        asks(("post_voucher", PURCHASE | {"reference": "INV-2042"})),
        did("Posted purchase voucher 2 for Mehta Traders, ₹1,050."),
    )
    agent = await books_agent(demo)
    async with running_engine(app_db, dsn, model=model, hands=app.state.hands) as engine:
        task_id = await new_task(demo, agent, TITLE)
        waiting = await engine.until(demo, task_id, "waiting_approval")

        assert tally.imports() == []
        assert steps(waiting) == [("Task received", "done"), ("Post the invoice in Tally", "current")]
        action = "Post a Purchase voucher of ₹1,50,000 for Mehta Traders in Tally"
        assert waiting["steps"][1]["detail"] == f"Waiting for approval: {action}"
        [request] = await approvals_of(demo, task_id)
        assert request["action"] == action
        assert (request["reason"], request["reasons"]) == (ABOVE, [ABOVE, FIRST])
        assert (request["kind"], request["amountMinor"], request["counterparty"]) == (
            "posting",
            15000000,
            "Mehta Traders",
        )
        assert (request["approver"], request["needed"], request["decisions"]) == ("manager", 1, [])

        await decide(demo, request)
        done = await engine.until(demo, task_id, "completed")

        assert [(one["party"], one["number"]) for one in tally.vouchers] == [("Mehta Traders", "1")]
        assert done["steps"][1]["detail"] == "Posted purchase voucher 1 for Mehta Traders, ₹1,50,000."
        [request] = await approvals_of(demo, task_id)
        assert [(one["name"], one["approved"]) for one in request["decisions"]] == [("Asha", True)]

        # The vendor is known now and the amount is small: nobody is asked.
        second = await new_task(demo, agent, TITLE)
        await engine.until(demo, second, "completed")
        assert await approvals_of(demo, second) == []
        assert len(tally.vouchers) == 2


async def test_a_yes_does_not_cover_a_larger_voucher(
    app: FastAPI,
    app_db: Database,
    dsn: str,
    demo: Member,
    tally: FakeTally,  # noqa: F811
) -> None:
    larger = purchase("500000.00")
    model = Mine(TITLE, asks(("post_voucher", LARGE)), WAITS, asks(("post_voucher", larger)), WAITS)
    async with running_engine(app_db, dsn, model=model, hands=app.state.hands) as engine:
        task_id = await new_task(demo, await books_agent(demo), TITLE)
        await engine.until(demo, task_id, "waiting_approval")
        [first] = await approvals_of(demo, task_id)
        await decide(demo, first)

        await engine.task(demo, task_id, lambda task: "₹5,00,000" in (current_detail(task) or ""))

        requests = await approvals_of(demo, task_id)
        assert sorted((one["status"], one["amountMinor"]) for one in requests) == [
            ("approved", 15000000),
            ("pending", 50000000),
        ]
        assert tally.imports() == []


def current_detail(task: dict[str, Any]) -> str | None:
    return next((step["detail"] for step in task["steps"] if step["state"] == "current"), None)


async def test_two_people_must_approve_and_one_no_is_enough(
    app: FastAPI,
    app_db: Database,
    admin_db: Database,
    dsn: str,
    demo: Member,
    tally: FakeTally,  # noqa: F811
) -> None:
    await rule(demo, "amount", approver="admin", approvalsNeeded=2)
    await add_member(admin_db, demo.company_id, "omar@example.com", Role.MANAGER)
    await add_member(admin_db, demo.company_id, "ravi@example.com", Role.ADMIN)
    await add_member(admin_db, demo.company_id, "vera@example.com", Role.ADMIN)
    omar, ravi, vera = demo.as_("omar"), demo.as_("ravi"), demo.as_("vera")
    model = Mine(
        TITLE,
        asks(("post_voucher", LARGE)),
        WAITS,
        asks(("post_voucher", LARGE)),
        did("Posted."),
        asks(("post_voucher", LARGE | {"reference": "INV-3000", "party": "Mehta & Sons Packaging"})),
        WAITS,
    )
    agent = await books_agent(demo)
    async with running_engine(app_db, dsn, model=model, hands=app.state.hands) as engine:
        task_id = await new_task(demo, agent, TITLE)
        await engine.until(demo, task_id, "waiting_approval")
        [request] = await approvals_of(demo, task_id)
        assert (request["approver"], request["needed"]) == ("admin", 2)

        # A manager may approve other requests, not this one.
        refused = await decide(omar, request, expect=403)
        assert refused["type"] == "/problems/approver-required"
        assert refused["detail"] == "This request needs an admin or the owner to decide. Your role is manager."

        first = await decide(ravi, request)
        assert first["task"]["status"] == "waiting_approval"
        assert first["approvals"][0]["status"] == "pending"
        assert [one["name"] for one in first["approvals"][0]["decisions"]] == ["Ravi"]
        assert log(first["task"])[-1] == "Approved by Ravi. 1 more approval needed"
        assert tally.imports() == []
        # The same person is not the second one.
        twice = await decide(ravi, request, expect=409)
        assert twice["detail"] == "You have approved this request already. It needs a second person."

        second = await decide(vera, request)
        assert second["approvals"][0]["status"] == "approved"
        done = await engine.until(demo, task_id, "completed")
        assert done["steps"][1]["detail"] == "Posted."
        assert len(tally.vouchers) == 1

        # Another task: one approves, the other rejects, and nothing is posted.
        other = await new_task(demo, agent, TITLE)
        await engine.until(demo, other, "waiting_approval")
        [request] = await approvals_of(demo, other)
        await decide(demo, request)
        rejected = await decide(vera, request, "rejected")
        assert rejected["task"]["status"] == "rejected"
        assert [(one["name"], one["approved"]) for one in rejected["approvals"][0]["decisions"]] == [
            ("Asha", True),
            ("Vera", False),
        ]
        await engine.until(demo, other, "rejected")
        assert len(tally.vouchers) == 1


async def test_someone_who_approved_can_still_reject(demo: Member, engine: Engine) -> None:
    await rule(demo, "amount", approvalsNeeded=2)
    approval = {"id": "ok", "kind": "approval", "title": "Sign off"}
    task_id = await new_task(demo, await books_agent(demo, "autonomous", approval, ACTION))
    await engine.until(demo, task_id, "waiting_approval")
    [request] = await approvals_of(demo, task_id)
    # A request an approval step makes needs one person: the rules are about actions.
    assert (request["needed"], request["kind"], request["reasons"]) == (
        1,
        None,
        ["Books Agent's workflow asks for a person here."],
    )

    rejected = await decide(demo, request, "rejected")
    assert rejected["task"]["status"] == "rejected"
    assert (await decide(demo, request, expect=409))["type"] == "/problems/already-decided"


async def test_a_request_nobody_answers_goes_one_level_up(demo: Member, engine: Engine, admin_db: Database) -> None:
    await add_member(admin_db, demo.company_id, "omar@example.com", Role.MANAGER)
    await add_member(admin_db, demo.company_id, "ravi@example.com", Role.ADMIN)
    approval = {"id": "ok", "kind": "approval", "title": "Sign off", "config": {"timeout": "Pass it up after 1 day"}}
    task_id = await new_task(demo, await books_agent(demo, "autonomous", approval, ACTION))
    await engine.until(demo, task_id, "waiting_approval")

    await engine.skip(hours=23)
    [request] = await approvals_of(demo, task_id)
    assert (request["approver"], request["escalatedAt"]) == ("manager", None)
    said = "Nobody answered in 1 day: the request now needs an admin or the owner"
    passed = await engine.task(demo, task_id, lambda task: log(task)[-1] == said, minutes=61)

    assert passed["status"] == "waiting_approval"
    [request] = await approvals_of(demo, task_id)
    assert request["approver"] == "admin"
    assert request["escalatedAt"] is not None
    # Once only: more days change nothing.
    await engine.skip(days=3)
    [later] = await approvals_of(demo, task_id)
    assert (later["approver"], later["escalatedAt"]) == ("admin", request["escalatedAt"])
    assert log(await demo.get(f"/tasks/{task_id}")).count(said) == 1

    await decide(demo.as_("omar"), request, expect=403)
    await decide(demo.as_("ravi"), request)
    await engine.until(demo, task_id, "completed")


async def test_an_approval_step_names_who_decides(demo: Member, engine: Engine, admin_db: Database) -> None:
    await add_member(admin_db, demo.company_id, "ravi@example.com", Role.ADMIN)
    approval = {"id": "ok", "kind": "approval", "title": "Owner signs", "config": {"approver": "The owner"}}
    task_id = await new_task(demo, await books_agent(demo, "autonomous", approval, ACTION))
    await engine.until(demo, task_id, "waiting_approval")
    [request] = await approvals_of(demo, task_id)

    assert request["approver"] == "owner"
    refused = await decide(demo.as_("ravi"), request, expect=403)
    assert refused["detail"] == "This request needs the owner to decide. Your role is admin."
    await decide(demo, request)
    done = await engine.until(demo, task_id, "completed")
    assert current(done) is None


async def test_a_task_that_is_run_again_corrects_its_voucher_after_a_new_yes(
    app: FastAPI,
    app_db: Database,
    dsn: str,
    demo: Member,
    tally: FakeTally,  # noqa: F811
) -> None:
    corrected = LARGE | {"reference": "INV-2041-A"}
    model = Mine(
        TITLE,
        asks(("post_voucher", LARGE)),
        WAITS,
        asks(("post_voucher", LARGE)),
        did("Posted voucher 1."),
        # Again: the same vendor and the same amount, which the first yes would have covered. A plain call posts
        # nothing beside the first voucher: it names it.
        asks(("post_voucher", corrected)),
        asks(("post_voucher", corrected | {"replaces": "W1"})),
        WAITS,
        asks(("post_voucher", corrected | {"replaces": "W1"})),
        did("Corrected voucher 1."),
    )
    agent = await books_agent(demo)
    async with running_engine(app_db, dsn, model=model, hands=app.state.hands) as engine:
        task_id = await new_task(demo, agent, TITLE)
        await engine.until(demo, task_id, "waiting_approval")
        [first] = await approvals_of(demo, task_id)
        await decide(demo, first)
        await engine.until(demo, task_id, "completed")
        assert len(tally.vouchers) == 1

        await demo.post(f"/tasks/{task_id}/again", {"note": "The reference was wrong."})
        await engine.until(demo, task_id, "waiting_approval")
        assert len(tally.vouchers) == 1

        second, _ = await approvals_of(demo, task_id)
        assert second["status"] == "pending"
        assert second["action"].startswith("Correct in Tally: Purchase voucher 1 of 2026-12-01 for ₹150000.00")
        # The person who decides reads what is there, and what it becomes.
        assert [reason[:12] for reason in second["reasons"][-2:]] == ["In Tally now", "It becomes: "]
        assert "ref. INV-2041 /" in second["reasons"][-2]
        assert "ref. INV-2041-A /" in second["reasons"][-1]
        await decide(demo, second)
        done = await engine.until(demo, task_id, "completed")
    [voucher] = tally.vouchers
    assert (voucher["number"], voucher["reference"]) == ("1", "INV-2041-A")
    assert "Books Agent corrected Purchase voucher 1" in " ".join(log(done))
    # What the task put there before was told to the agent from the start.
    asked = model.asked[4]
    assert "What this task already put outside Opsdesk" in asked.turns[0].text
    assert "- W1: Purchase voucher 1" in asked.turns[0].text
