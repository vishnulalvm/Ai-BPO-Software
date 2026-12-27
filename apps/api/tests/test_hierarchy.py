"""The agent hierarchy: a person arranges who reports to whom, and an agent that leads others splits a task
into parts for them, waits for their reports and writes one result.

What is tested: what Opsdesk suggests, which charts are refused, that nothing is delegated while it is
switched off, the whole way of a task that is split (parts, reports, one send-back, the model each part
gets), and what happens to the parts when a person stops, retries or repeats the task above them.
"""

import re
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any
from uuid import uuid4

import pytest

from opsdesk_api.core.db import Database
from opsdesk_api.modules.agents.enums import AgentLevel, ModelProvider
from opsdesk_api.modules.hierarchy.suggest import Known, level_of, suggest
from opsdesk_api.modules.identity.enums import Role
from opsdesk_api.runtime.chat import ChatReply, ChatRequest, Hear, RefusedError
from opsdesk_api.runtime.registry import Registry, Tier

from .ai import asks, assistant, did
from .conftest import Member, add_member
from .engine import Engine, running_engine
from .test_chats import new_agent
from .test_engine_runs import approvals_of, new_task
from .test_engine_runs import new_agent as drawn_agent
from .test_workspace_writes import ACTION, TRIGGER, graph

pytestmark = pytest.mark.usefixtures("clean_database")

SMALLER = Registry().candidates(ModelProvider.CLAUDE, Tier.FAST)[0]
LARGER = Registry().candidates(ModelProvider.CLAUDE, Tier.STANDARD)[0]


# The suggestion


def test_a_name_says_the_level() -> None:
    assert level_of("Accounts Lead") is AgentLevel.LEAD
    assert level_of("Operations Manager Agent") is AgentLevel.MANAGER
    # "Lead" is also what a sales team calls a possible customer.
    assert level_of("Lead Generation Agent") is AgentLevel.AGENT
    assert level_of("Sales Leads Agent") is AgentLevel.AGENT


def test_a_chart_is_suggested_from_the_departments() -> None:
    accounts, sales, general = uuid4(), uuid4(), uuid4()
    bills, collections, orders, support, expenses = (uuid4() for _ in range(5))
    places = suggest(
        [
            Known(bills, "Vendor Bills Agent", accounts),
            Known(collections, "Collections Agent", accounts),
            Known(orders, "Order Desk Agent", sales),
            Known(support, "Sales Lead", sales),
            Known(expenses, "Expense Agent", general),
        ],
        [(accounts, "Accounts"), (sales, "Sales"), (general, "General")],
    )
    by_key = {place.key: place for place in places}
    new = {place.name: place for place in places if place.name}
    lead, top = new["Accounts Lead"], new["Operations Manager"]
    assert set(new) == {"Accounts Lead", "Operations Manager"}  # Sales has a lead already
    assert by_key[str(bills)].manager_key == by_key[str(collections)].manager_key == lead.key
    assert by_key[str(orders)].manager_key == str(support)
    # The leads and the agent that is alone in its department report to the manager.
    assert {lead.manager_key, by_key[str(support)].manager_key, by_key[str(expenses)].manager_key} == {top.key}
    assert (top.level, top.manager_key, top.department_id) == (AgentLevel.MANAGER, None, general)


def test_one_department_needs_no_manager_and_a_taken_name_is_not_used_twice() -> None:
    accounts = uuid4()
    names = ["Accounts Agent", "Payroll Agent"]
    places = suggest([Known(uuid4(), name, accounts) for name in names], [(accounts, "Accounts")])
    assert [place.name for place in places if place.name] == ["Accounts Lead"]
    assert suggest([], [(accounts, "Accounts")]) == []


# Saving


async def chart(
    member: Member,
    tree: dict[str, str | None],
    new: dict[str, str] | None = None,
    *,
    expect: int = 200,
    on: bool = True,
) -> Any:
    """Save a chart. ``tree``: each placed agent's name and whom it reports to; everyone else has no place.
    An agent that somebody reports to is a lead, and a manager when a lead does."""
    agents = {agent["name"]: agent for agent in await member.get("/agents")}
    bosses = {boss for boss in tree.values() if boss}
    managers = {tree[name] for name in bosses if tree.get(name)}

    def level(name: str) -> str:
        return "manager" if name in managers else "lead" if name in bosses else "agent"

    places = [
        {
            "key": agent["id"],
            "level": level(name),
            "managerKey": agents[boss]["id"] if (boss := tree.get(name)) else None,
            "version": agent["version"],
        }
        for name, agent in agents.items()
    ]
    return await member.post("/hierarchy", {"on": on, "places": places})


async def by_name(member: Member) -> dict[str, dict[str, Any]]:
    return {agent["name"]: agent for agent in await member.get("/agents")}


async def test_saving_a_chart_creates_its_new_agents_and_switches_it_on(demo: Member) -> None:
    assert (await demo.get("/settings"))["hierarchy"] is False
    suggested = (await demo.get("/hierarchy/suggestion"))["places"]
    versions = {agent["id"]: agent["version"] for agent in await demo.get("/agents")}
    body = [place | {"version": versions.get(place["key"])} for place in suggested]
    # Looking at a suggestion stores nothing.
    assert len(await demo.get("/agents")) == len(versions)

    saved = await demo.post("/hierarchy", {"on": True, "places": body})

    agents = {agent["id"]: agent for agent in await demo.get("/agents")}
    wanted = [place for place in suggested if place["newAgent"]]
    assert len(saved["created"]) == len(wanted) > 0
    for place, created in zip(wanted, saved["created"], strict=True):
        assert (agents[created]["name"], agents[created]["level"]) == (place["newAgent"]["name"], place["level"])
        # It asks before it changes anything outside, whatever its level.
        assert agents[created]["approvalPolicy"] == "always"
    assert (await demo.get("/settings"))["hierarchy"] is True

    # Switched off, the places are kept.
    await demo.post("/hierarchy", {"on": False})
    assert (await demo.get("/settings"))["hierarchy"] is False
    assert {a["id"]: a["managerId"] for a in await demo.get("/agents")} == {
        k: a["managerId"] for k, a in agents.items()
    }


async def test_a_chart_that_cannot_work_is_refused(demo: Member) -> None:
    agents = await demo.get("/agents")
    first, second, *rest = agents

    def place(agent: dict[str, Any], level: str = "agent", boss: str | None = None) -> dict[str, Any]:
        return {"key": agent["id"], "level": level, "managerKey": boss, "version": agent["version"]}

    others = [place(agent) for agent in rest]

    async def refused(*places: dict[str, Any], status: int = 422) -> str:
        answer = await demo.post("/hierarchy", {"on": True, "places": [*places, *others]}, expect=status)
        return str(answer["detail"])

    # Two agents of one level cannot report to each other, so nobody is ever above themselves.
    said = await refused(place(first, "lead", second["id"]), place(second, "lead", first["id"]))
    assert first["name"] in said
    assert "a lead" in said
    assert "not in the chart" in await refused(place(first, "agent", "new-9"), place(second))
    assert "Nobody reports" in await refused(place(first), place(second))
    assert "twice" in await refused(place(first), place(second), place(second))
    # Someone added an agent meanwhile, or changed the one that moves.
    assert "changed" in await refused(place(first), status=409)
    moved = place(first, "agent", second["id"]) | {"version": first["version"] + 5}
    await refused(moved, place(second, "lead"), status=409)
    assert (await demo.get("/settings"))["hierarchy"] is False
    assert all(agent["level"] == "agent" for agent in await demo.get("/agents"))


async def test_only_people_who_may_edit_agents_arrange_them(demo: Member, admin_db: Database) -> None:
    await add_member(admin_db, demo.company_id, "ravi@example.com", Role.MANAGER)
    manager = demo.as_("ravi")
    await manager.get("/hierarchy/suggestion", expect=403)
    await manager.post("/hierarchy", {"on": False}, expect=403)


# Working


class Office:
    """A model that plays every agent. The lead's lines come from ``lead``, by turns; each part is answered by
    ``part``; everything else is done plainly."""

    def __init__(self, title: str, *lead: ChatReply, part: Callable[[ChatRequest], ChatReply] | None = None) -> None:
        self.title, self.lines = title, list(lead)
        self.part = part or (lambda _: did(result="Two invoices are open."))
        self.led: list[ChatRequest] = []
        self.parts: list[ChatRequest] = []

    async def complete(self, request: ChatRequest, hear: Hear | None = None) -> ChatReply:
        opening = request.turns[0].text
        if request.answer_name == "ActionAnswer" and "This is a part of a larger task" in opening:
            self.parts.append(request)
            return self.part(request)
        if f"Title: {self.title}\n" in opening and request.answer_name == "ActionAnswer":
            self.led.append(request)
            line = self.lines.pop(0)
            # The refs of the parts are known only once they exist.
            refs = re.findall(r"([A-Z]+-\d+) \(finished", opening)
            if line.calls and refs:
                line = asks(*((call.name, {**call.args, "reference": refs[0]}) for call in line.calls))
            return line
        return assistant(request)

    async def close(self) -> None: ...


def split(*parts: tuple[str, str, str]) -> ChatReply:
    return asks(
        (
            "delegate",
            {
                "parts": [
                    {"agent": agent, "title": title, "instructions": f"Do this: {title}", "difficulty": difficulty}
                    for agent, title, difficulty in parts
                ]
            },
        )
    )


TITLE = "Prepare the month-end"


@asynccontextmanager
async def office(app_db: Database, dsn: str, model: Any, *, sparing: bool = False) -> AsyncIterator[Engine]:
    async with running_engine(app_db, dsn, model=model) as engine:
        if sparing:
            doer = engine.activities.executors["action"].__self__  # type: ignore[attr-defined]
            doer.settings = doer.settings.model_copy(update={"ai_economy": True})
        yield engine


async def three(member: Member, *, on: bool = True) -> dict[str, dict[str, Any]]:
    """A lead with two agents."""
    for name in ("Month-end Lead", "Receivables Agent", "Payables Agent"):
        await new_agent(member, name)
    await chart(member, {"Receivables Agent": "Month-end Lead", "Payables Agent": "Month-end Lead"}, on=on)
    return await by_name(member)


async def test_a_lead_splits_a_task_and_writes_one_result(demo: Member, app_db: Database, dsn: str) -> None:
    agents = await three(demo)
    model = Office(
        TITLE,
        split(
            ("Receivables Agent", "List open sales invoices", "simple"), ("payables agent", "Check bills", "difficult")
        ),
        did("Gave out two parts."),
        did("Put the reports together.", result="Two sales invoices and two bills are open."),
        did("Saved."),
    )
    async with office(app_db, dsn, model, sparing=True) as engine:
        task_id = await new_task(demo, agents["Month-end Lead"], TITLE, priority="high")
        done = await engine.until(demo, task_id, "completed")

    assert done["output"] == "Two sales invoices and two bills are open."
    assert [(p["title"], p["status"], p["difficulty"]) for p in done["parts"]] == [
        ("List open sales invoices", "completed", "simple"),
        ("Check bills", "completed", "difficult"),
    ]
    part = await demo.get(f"/tasks/{done['parts'][0]['id']}")
    assert part["parent"]["ref"] == done["ref"]
    assert (part["priority"], part["agentId"]) == ("high", agents["Receivables Agent"]["id"])
    # The report goes to the lead, not to the person: they hear from the lead.
    assert part["steps"][-1]["detail"] == "Reported to Month-end Lead"

    first, _, again, later = model.led
    assert "delegate" in {tool.name for tool in first.tools}
    assert "- Receivables Agent:" in first.turns[0].text
    assert "These agents report to you: " in first.system
    # The second time it reads the reports, and cannot split again; nor can a later step.
    assert "Two invoices are open." in again.turns[0].text
    assert {"delegate", "send_back"} & {tool.name for tool in again.tools} == {"send_back"}
    assert not {"delegate", "send_back"} & {tool.name for tool in later.tools}
    # The lead plans and checks with the larger model, and says which one each part gets.
    assert {first.model, again.model} == {LARGER}
    by_title = {re.search(r"Title: (.*)", asked.turns[0].text)[1]: asked for asked in model.parts}  # type: ignore[index]
    assert by_title["List open sales invoices"].model == SMALLER
    assert by_title["Check bills"].model == LARGER
    # A part knows what was written for it, and nothing else of the task.
    assert TITLE not in by_title["Check bills"].turns[0].text
    assert "You report to Month-end Lead." in by_title["Check bills"].system


async def test_a_report_is_sent_back_once_and_done_by_the_larger_model(
    demo: Member, app_db: Database, dsn: str
) -> None:
    agents = await three(demo)
    model = Office(
        TITLE,
        split(("Receivables Agent", "List open sales invoices", "simple")),
        did("Gave out one part."),
        asks(("send_back", {"note": "The amounts are missing."})),
        did("Sent it back."),
        did("Used the new report.", result="All done."),
        did("Saved."),
    )
    async with office(app_db, dsn, model, sparing=True) as engine:
        task_id = await new_task(demo, agents["Month-end Lead"], TITLE)
        done = await engine.until(demo, task_id, "completed")

    [part] = done["parts"]
    assert (part["sentBack"], part["difficulty"], part["status"]) == (True, "difficult", "completed")
    redone = next(asked for asked in model.parts if "The amounts are missing." in asked.turns[0].text)
    assert "read your report and sent it back" in redone.turns[0].text
    assert redone.model == LARGER
    # Once: the third time there is no way to send it back again.
    assert "after you sent it back" in model.led[4].turns[0].text
    assert "send_back" not in {tool.name for tool in model.led[4].tools}


async def test_a_part_that_was_sent_back_asks_for_its_approval_again(demo: Member, app_db: Database, dsn: str) -> None:
    """The person said yes to the first report's work, not to what the agent does differently now."""
    await new_agent(demo, "Month-end Lead")
    drawn = graph(
        TRIGGER | {"id": "start"},
        {"id": "ask", "kind": "approval", "title": "Approval"},
        ACTION | {"id": "work"},
        edges=[("start", "ask"), ("ask", "work")],
    )
    await drawn_agent(demo, "Receivables Agent", drawn)
    await chart(demo, {"Receivables Agent": "Month-end Lead"})
    model = Office(
        TITLE,
        split(("Receivables Agent", "List open sales invoices", "simple")),
        did("Gave out one part."),
        asks(("send_back", {"note": "The amounts are missing."})),
        did("Sent it back."),
        did("Used the new report.", result="All done."),
        did("Saved."),
    )
    async with office(app_db, dsn, model) as engine:
        task_id = await new_task(demo, (await by_name(demo))["Month-end Lead"], TITLE)
        split_up = await engine.task(
            demo, task_id, lambda t: [part["status"] for part in t["parts"]] == ["waiting_approval"]
        )
        part_id = split_up["parts"][0]["id"]
        [first] = await approvals_of(demo, part_id)
        await demo.post(f"/approvals/{first['id']}/decision", {"decision": "approved"})

        await engine.task(
            demo, task_id, lambda t: [(p["sentBack"], p["status"]) for p in t["parts"]] == [(True, "waiting_approval")]
        )
        second, _ = await approvals_of(demo, part_id)
        assert second["status"] == "pending"
        await demo.post(f"/approvals/{second['id']}/decision", {"decision": "approved"})
        done = await engine.until(demo, task_id, "completed")
    assert done["output"] == "All done."


async def test_an_unusable_report_ends_with_a_person(demo: Member, app_db: Database, dsn: str) -> None:
    agents = await three(demo)
    model = Office(
        TITLE,
        split(("Payables Agent", "Check bills", "difficult")),
        did("Gave out one part."),
        did("The bills could not be read.", done=False),
    )
    async with office(app_db, dsn, model) as engine:
        task_id = await new_task(demo, agents["Month-end Lead"], TITLE)
        failed = await engine.until(demo, task_id, "failed")
    assert failed["failure"].startswith("The bills could not be read. Look at the parts")


async def test_switched_off_nothing_is_delegated(demo: Member, app_db: Database, dsn: str) -> None:
    agents = await three(demo, on=False)
    model = Office(TITLE, did(result="Did it alone."), did())
    async with office(app_db, dsn, model) as engine:
        done = await engine.until(demo, await new_task(demo, agents["Month-end Lead"], TITLE), "completed")
    assert done["parts"] == []
    assert "delegate" not in {tool.name for tool in model.led[0].tools}
    assert "report to you" not in model.led[0].system + model.led[0].turns[0].text


async def test_a_name_that_is_nobodys_gives_nothing_out(demo: Member, app_db: Database, dsn: str) -> None:
    agents = await three(demo)
    model = Office(TITLE, split(("Accounts Agent", "Pay it", "simple")), did(result="Did it alone."), did())
    async with office(app_db, dsn, model) as engine:
        done = await engine.until(demo, await new_task(demo, agents["Month-end Lead"], TITLE), "completed")
    assert (done["parts"], done["output"]) == ([], "Did it alone.")
    assert "does not report to you" in str(model.led[1].turns[-1])


async def test_a_managers_part_is_split_by_a_lead_and_no_further(demo: Member, app_db: Database, dsn: str) -> None:
    for name in ("Head Office", "Month-end Lead", "Payables Agent"):
        await new_agent(demo, name)
    await chart(demo, {"Payables Agent": "Month-end Lead", "Month-end Lead": "Head Office"})
    agents = await by_name(demo)

    def lead(request: ChatRequest) -> ChatReply:
        opening = request.turns[0].text
        if "delegate" in {tool.name for tool in request.tools} and len(request.turns) == 1:
            return split(("Payables Agent", "Read the bills", "simple"))
        return did(result="The bills are read." if "Title: Read the bills" in opening else "The lead's report.")

    model = Office(
        TITLE,
        split(("Month-end Lead", "Close the payables", "difficult")),
        did("Gave out one part."),
        did(result="Closed."),
        did(),
        part=lead,
    )
    async with office(app_db, dsn, model) as engine:
        done = await engine.until(demo, await new_task(demo, agents["Head Office"], TITLE), "completed")
        middle = await demo.get(f"/tasks/{done['parts'][0]['id']}")
    assert [part["title"] for part in middle["parts"]] == ["Read the bills"]
    assert (await demo.get(f"/tasks/{middle['parts'][0]['id']}"))["parts"] == []
    assert "The lead's report." in model.led[2].turns[0].text


def refuses(request: ChatRequest) -> ChatReply:
    raise RefusedError(ModelProvider.CLAUDE, "It declined.")


async def test_a_failed_part_waits_for_a_person_and_a_cancelled_one_is_reported(
    demo: Member, app_db: Database, dsn: str
) -> None:
    agents = await three(demo)
    model = Office(
        TITLE,
        split(("Payables Agent", "Check bills", "difficult")),
        did("Gave out one part."),
        did(result="Without the bills."),
        did(),
        part=refuses,
    )
    async with office(app_db, dsn, model) as engine:
        task_id = await new_task(demo, agents["Month-end Lead"], TITLE)
        task = await engine.task(demo, task_id, lambda t: [p["status"] for p in t["parts"]] == ["failed"])
        # The task above waits: a person retries the part or gives it up.
        assert task["status"] == "running"
        await demo.post(f"/tasks/{task['parts'][0]['id']}/actions", {"action": "cancel"})
        done = await engine.until(demo, task_id, "completed")
    assert done["output"] == "Without the bills."
    assert "a person cancelled it" in model.led[2].turns[0].text


async def test_cancelling_a_task_cancels_its_parts(demo: Member, app_db: Database, dsn: str) -> None:
    agents = await three(demo)
    model = Office(TITLE, split(("Payables Agent", "Check bills", "simple")), did("Gave out one part."), part=refuses)
    async with office(app_db, dsn, model) as engine:
        task_id = await new_task(demo, agents["Month-end Lead"], TITLE)
        await engine.task(demo, task_id, lambda t: [p["status"] for p in t["parts"]] == ["failed"])
        await demo.post(f"/tasks/{task_id}/actions", {"action": "cancel"})
        task = await demo.get(f"/tasks/{task_id}")
    assert (task["status"], task["parts"][0]["status"]) == ("cancelled", "cancelled")


async def test_giving_a_split_task_to_another_agent_stops_its_parts(demo: Member, app_db: Database, dsn: str) -> None:
    agents = await three(demo)
    model = Office(
        TITLE,
        split(("Payables Agent", "Check bills", "simple")),
        did("Gave out one part."),
        did(result="Done by another."),
        did(),
        part=refuses,
    )
    async with office(app_db, dsn, model) as engine:
        task_id = await new_task(demo, agents["Month-end Lead"], TITLE)
        await engine.task(demo, task_id, lambda t: [p["status"] for p in t["parts"]] == ["failed"])
        await demo.post(f"/tasks/{task_id}/handoff", {"toAgentId": agents["Receivables Agent"]["id"]})
        done = await engine.until(demo, task_id, "completed")
    assert (done["output"], done["parts"][0]["status"]) == ("Done by another.", "cancelled")


async def test_run_again_splits_the_task_anew(demo: Member, app_db: Database, dsn: str) -> None:
    agents = await three(demo)
    once = (
        split(("Payables Agent", "Check bills", "simple")),
        did("Gave out one part."),
        did(result="Checked."),
        did(),
    )
    model = Office(TITLE, *once, *once)
    async with office(app_db, dsn, model) as engine:
        task_id = await new_task(demo, agents["Month-end Lead"], TITLE)
        await engine.until(demo, task_id, "completed")
        await demo.post(f"/tasks/{task_id}/again", {"note": "Include December."})
        done = await engine.task(demo, task_id, lambda t: t["status"] == "completed" and len(t["parts"]) == 2)
    assert [part["status"] for part in done["parts"]] == ["completed", "completed"]
    assert "delegate" in {tool.name for tool in model.led[4].tools}
