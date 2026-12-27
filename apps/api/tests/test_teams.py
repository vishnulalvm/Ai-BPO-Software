"""The team designer: a person describes the company in a chat, the designer proposes a team of agents, and
agents exist only after a person has read the proposal and approved it.

What is tested: who may write to the designer and what it is told, that proposing keeps words and creates
nothing, that a person changes and approves exactly the version they read, and that the agents made of a
plan are agents like any other, whose tasks run and pass from one to the next.
"""

from collections.abc import AsyncIterator
from typing import Any
from uuid import uuid4

import pytest
import sqlalchemy as sa
from fastapi import FastAPI

from opsdesk_api.core.config import Settings
from opsdesk_api.core.db import Database
from opsdesk_api.models import TeamPlan, UsageRecord
from opsdesk_api.modules.identity.enums import Role
from opsdesk_api.runtime.designer import DESIGNER

from .ai import Scripted, asks, says
from .conftest import Member, add_member
from .engine import Engine, running_engine
from .files import upload
from .test_chats import agents_by_name, answer_with, said
from .test_engine_runs import new_task, steps

pytestmark = pytest.mark.usefixtures("clean_database")


def proposed(name: str, **more: Any) -> dict[str, Any]:
    """An agent as the model proposes one."""
    return {
        "name": name,
        "department": "Finance",
        "job": f"You are the {name}. You check what you are given and say what you found.",
        "approval": "always",
        "connections": [],
        "steps": [{"title": "Check the request", "instruction": "Read it and note what it asks for."}],
        "passes_to": "",
        "level": "agent",
        "reports_to": "",
    } | more


TEAM: dict[str, Any] = {
    "summary": "Supplier invoices arrive by email, are checked against the order and paid after approval.",
    "assumptions": ["Payments above ₹50,000 are approved by an owner."],
    "questions": ["Which bank is used for payments?"],
    "agents": [
        proposed("Invoice Intake Agent", connections=["gmail", "figma"], passes_to="Payment Preparation Agent"),
        proposed(
            "Payment Preparation Agent",
            department="Treasury",
            approval="selected",
            connections=["tally", "sheets"],
            steps=[
                {"title": "Check the invoice", "instruction": "Compare it with the order."},
                {"title": "Prepare the payment", "instruction": ""},
            ],
        ),
    ],
    "flow": None,
}
FLOW: dict[str, Any] = {
    "name": "Supplier invoices",
    "purpose": "From an invoice to a payment.",
    "stages": [
        {
            "name": "Check the invoice",
            "agent": "Invoice Intake Agent",
            "leaves": "Supplier, number and amount.",
            "looks": "manager",
        },
        {
            "name": "Prepare the payment",
            "agent": "payment preparation agent",
            "leaves": "What is paid and when.",
            "looks": None,
        },
    ],
}


async def design(
    member: Member, app: FastAPI, text: str, *, chat: str | None = None, **more: Any
) -> tuple[str, list[dict[str, Any]]]:
    """Write to the team designer, wait for its answer and give the chat's id and all of its messages."""
    body = {"text": text, "designer": True, **more}
    sent = await member.post(f"/chats/{chat}/messages" if chat else "/chats", body, expect=201)
    return sent["chat"]["id"], await said(member, app, sent["chat"]["id"])


async def a_plan(member: Member, app: FastAPI, settings: Settings, team: dict[str, Any] = TEAM) -> dict[str, Any]:
    """A team the designer proposed, as a person opens it."""
    answer_with(app, settings, Scripted(asks(("propose_team", team)), says("Here is a team.")))
    _, messages = await design(member, app, "Propose a team for our payables.")
    plan: dict[str, Any] = await member.get(f"/team-plans/{messages[-1]['planId']}")
    return plan


async def plans(db: Database) -> list[TeamPlan]:
    async with db.session() as session:
        return list((await session.scalars(sa.select(TeamPlan).order_by(TeamPlan.created_at))).all())


@pytest.fixture
async def engine(app_db: Database, dsn: str) -> AsyncIterator[Engine]:
    async with running_engine(app_db, dsn) as engine:
        yield engine


# Writing to the designer


async def test_what_the_designer_is_told(demo: Member, app: FastAPI, settings: Settings, admin_db: Database) -> None:
    model = answer_with(app, settings, Scripted(says("Which pieces of work come up every week?")))

    chat, (mine, answer) = await design(demo, app, "We are a wholesaler. Help me set up agents.")

    assert (mine["designer"], mine["agentIds"]) == (True, [])
    assert (answer["designer"], answer["agentId"], answer["planId"]) == (True, None, None)
    assert (answer["state"], answer["text"]) == ("done", "Which pieces of work come up every week?")
    request = model.asked[0]
    system = request.system
    assert system.startswith("You are the team designer in Opsdesk, the tool Northstar Distribution (Wholesale")
    assert "Asha (owner at the company) is writing to you" in system
    # Its tools: the files of the chat, and the proposal. It reaches nothing of the company's and creates nothing.
    assert [tool.name for tool in request.tools] == ["read_file", "propose_team"]
    assert "you create nothing: you propose" in system
    # What the company has, so that it proposes what fits: its departments, its agents, what agents can work in.
    assert "Departments: Finance, Sales, Procurement, Warehouse, People, Customer support, Logistics." in system
    assert "- Accounts Agent (Finance): " in system
    assert "- gmail: Gmail (not connected yet: an agent can use it once the company connects it)" in system
    assert "- tally: Tally" in system
    # A connection no agent can work in is not offered to it.
    for missing in ("Generic ERP", "- crm"):
        assert missing not in system
    assert request.turns[-1].text == "<task>\nWe are a wholesaler. Help me set up agents.\n</task>"
    assert request.answer is None

    # Its answer is one action of the company's usage, filed under no agent.
    async with admin_db.session() as session:
        used = (await session.scalars(sa.select(UsageRecord).where(UsageRecord.step == DESIGNER))).one()
    assert (used.agent_id, used.step, used.kind.value, used.actions) == (None, DESIGNER, "chat", 1)
    assert (await demo.get(f"/chats/{chat}"))["messages"][1]["designer"] is True


async def test_a_new_company_can_ask_for_its_first_team(acme: Member, app: FastAPI, settings: Settings) -> None:
    model = answer_with(app, settings, Scripted(says("Tell me what your company does.")))

    await design(acme, app, "I just started. What agents do I need?")

    system = model.asked[0].system
    assert "Departments: General.\nAgents: none yet." in system
    assert "You are the team designer in Opsdesk, the tool Acme Traders uses" in system


async def test_only_people_who_may_add_agents_write_to_the_designer(demo: Member, admin_db: Database) -> None:
    await add_member(admin_db, demo.company_id, "omar@example.com", Role.OPERATOR)
    await add_member(admin_db, demo.company_id, "nina@example.com", Role.ADMIN)
    accounts = (await agents_by_name(demo))["Accounts Agent"]

    refused = await demo.as_("omar").post("/chats", {"text": "Design a team.", "designer": True}, expect=403)

    assert refused["detail"] == "Only admins and owners can ask the team designer for a team."
    assert refused["permission"] == "agents.edit"
    await demo.as_("nina").post("/chats", {"text": "Design a team.", "designer": True}, expect=201)
    # It is written to on its own.
    await demo.post("/chats", {"text": "Hello", "designer": True, "agentIds": [accounts["id"]]}, expect=422)


async def test_the_designer_reads_a_procedure_that_is_attached(demo: Member, app: FastAPI, settings: Settings) -> None:
    sop = await upload(demo, "payables.txt", b"Invoices above 50,000 rupees are approved by the owner.")
    model = answer_with(
        app, settings, Scripted(asks(("read_file", {"name": "payables.txt", "part": 1})), says("Read."))
    )

    await design(demo, app, "This is how we pay suppliers.", files=[sop["id"]])

    first, second = model.asked
    assert "Note from Opsdesk: the message came with these files: “payables.txt”" in first.turns[-1].text
    assert "Invoices above 50,000 rupees are approved by the owner." in second.turns[-1].results[0].text


# Proposing


async def test_the_designer_proposes_a_team_and_nothing_is_created(
    demo: Member, app: FastAPI, settings: Settings, admin_db: Database
) -> None:
    model = answer_with(app, settings, Scripted(asks(("propose_team", TEAM)), says("I propose two agents.")))
    before = await demo.get("/agents")

    chat, (_, answer) = await design(demo, app, "Invoices come by email. Propose a team.")

    told = model.asked[1].turns[-1].results[0].text
    assert "Kept as a proposal: Invoice Intake Agent, Payment Preparation Agent." in told
    assert "Nothing is created until they do." in told
    # A connection agents cannot work in is left out, and the model is told to say so.
    assert "These connections were left out, because agents cannot work in them: figma." in told
    assert (answer["text"], answer["state"]) == ("I propose two agents.", "done")

    plan = await demo.get(f"/team-plans/{answer['planId']}")
    assert (plan["status"], plan["version"], plan["chatId"], plan["created"]) == ("draft", 1, chat, [])
    assert plan["proposal"] == {
        "summary": TEAM["summary"],
        "assumptions": TEAM["assumptions"],
        "questions": TEAM["questions"],
        "agents": [
            {
                "name": "Invoice Intake Agent",
                "department": "Finance",
                "job": TEAM["agents"][0]["job"],
                "approval": "always",
                "connections": ["gmail"],
                "steps": [{"title": "Check the request", "instruction": "Read it and note what it asks for."}],
                "passesTo": "Payment Preparation Agent",
                "level": "agent",
                "reportsTo": None,
                "include": True,
            },
            {
                "name": "Payment Preparation Agent",
                "department": "Treasury",
                "job": TEAM["agents"][1]["job"],
                "approval": "selected",
                "connections": ["tally", "sheets"],
                "steps": [
                    {"title": "Check the invoice", "instruction": "Compare it with the order."},
                    {"title": "Prepare the payment", "instruction": ""},
                ],
                "passesTo": None,
                "level": "agent",
                "reportsTo": None,
                "include": True,
            },
        ],
        "flow": None,
    }
    # Words only: the company has the agents and departments it had.
    assert await demo.get("/agents") == before
    assert "Treasury" not in [d["name"] for d in (await demo.get("/company"))["departments"]]


async def test_proposing_again_replaces_the_chats_draft(
    demo: Member, app: FastAPI, settings: Settings, admin_db: Database
) -> None:
    one = TEAM | {"agents": [proposed("Invoice Intake Agent")]}
    model = answer_with(
        app,
        settings,
        Scripted(asks(("propose_team", one)), says("One agent."), asks(("propose_team", TEAM)), says("Two agents.")),
    )
    chat, (_, first) = await design(demo, app, "Propose a team.")

    _, messages = await design(demo, app, "Add an agent that prepares the payments.", chat=chat)

    # The designer saw its proposal as it stood, and that it had made one.
    again = model.asked[2]
    assert (
        "Your proposal in this chat as it stands now. The person may have changed it since you made it:" in again.system
    )
    assert "- Invoice Intake Agent (Finance): You are the Invoice Intake Agent." in again.system
    assert any("with your answer above you proposed a team" in turn.text for turn in again.turns if turn.role == "user")
    # One draft for the chat: the same plan, changed.
    assert messages[-1]["planId"] == first["planId"]
    plan = await demo.get(f"/team-plans/{first['planId']}")
    assert (plan["version"], [agent["name"] for agent in plan["proposal"]["agents"]]) == (
        2,
        ["Invoice Intake Agent", "Payment Preparation Agent"],
    )
    assert len(await plans(admin_db)) == 1


async def test_a_proposal_that_does_not_fit_together_is_not_kept(
    demo: Member, app: FastAPI, settings: Settings, admin_db: Database
) -> None:
    twice = TEAM | {"agents": [proposed("Intake Agent"), proposed("intake agent")]}
    nobody = TEAM | {"agents": [proposed("Intake Agent", passes_to="Review Agent")]}
    empty = TEAM | {"agents": [proposed("Intake Agent", steps=[])]}
    model = answer_with(
        app,
        settings,
        Scripted(
            asks(("propose_team", twice)), asks(("propose_team", nobody)), asks(("propose_team", empty)), says("Sorry.")
        ),
    )

    _, (_, answer) = await design(demo, app, "Propose a team.")

    results = [request.turns[-1].results[0].text for request in model.asked[1:]]
    assert "The proposal was not kept. Two agents are called Intake Agent. Give each agent its own name." in results[0]
    assert "Intake Agent passes its work to Review Agent, which is not in this team." in results[1]
    assert "The proposal was not kept. 0 steps: List should have at least 1 item" in results[2]
    assert all("Correct it and call propose_team again." in result for result in results)
    assert (answer["planId"], await plans(admin_db)) == (None, [])


async def test_a_designer_that_proposes_and_says_nothing_still_answers(
    demo: Member, app: FastAPI, settings: Settings
) -> None:
    answer_with(app, settings, Scripted(asks(("propose_team", TEAM)), says("")))

    _, (_, answer) = await design(demo, app, "Propose a team.")

    assert answer["text"] == "I have proposed a team. Open it below to read it, change it and create the agents."
    assert answer["planId"] is not None


async def test_an_agent_in_the_same_chat_sees_what_the_designer_said(
    demo: Member, app: FastAPI, settings: Settings
) -> None:
    model = answer_with(app, settings, Scripted(says("Start with payables."), says("Nothing waits.")))
    accounts = (await agents_by_name(demo))["Accounts Agent"]
    chat, _ = await design(demo, app, "Where should we start?")

    sent = await demo.post(
        f"/chats/{chat}/messages", {"text": "What waits for me?", "agentIds": [accounts["id"]]}, expect=201
    )
    await said(demo, app, sent["chat"]["id"])

    told = "\n".join(turn.text for turn in model.asked[1].turns if turn.role == "user")
    assert "The person wrote this to the team designer, not to you:\nWhere should we start?" in told
    assert "the team designer answered:\nStart with payables." in told


# Changing a plan


async def test_a_person_changes_the_plan_they_read(demo: Member, app: FastAPI, settings: Settings) -> None:
    plan = await a_plan(demo, app, settings)
    proposal = plan["proposal"]
    proposal["agents"][0] |= {"name": "Intake Agent", "include": False, "passesTo": None}
    proposal["agents"][1]["steps"].append({"title": "File the papers", "instruction": ""})

    changed = await demo.patch(f"/team-plans/{plan['id']}", {"version": 1, "proposal": proposal})

    assert (changed["version"], changed["status"]) == (2, "draft")
    assert changed["proposal"] == proposal
    # From an old copy nothing is changed: someone, or the designer, changed the plan meanwhile.
    stale = await demo.patch(f"/team-plans/{plan['id']}", {"version": 1, "proposal": proposal}, expect=409)
    assert stale["type"].endswith("stale-version")


async def test_what_a_plan_may_not_say(demo: Member, app: FastAPI, settings: Settings) -> None:
    plan = await a_plan(demo, app, settings)

    def with_agents(*agents: dict[str, Any]) -> dict[str, Any]:
        return {"version": 1, "proposal": plan["proposal"] | {"agents": list(agents)}}

    first, second = plan["proposal"]["agents"]
    await demo.patch(f"/team-plans/{plan['id']}", with_agents(), expect=422)
    await demo.patch(f"/team-plans/{plan['id']}", with_agents(first | {"name": "A"}, second), expect=422)
    await demo.patch(f"/team-plans/{plan['id']}", with_agents(first, second | {"name": first["name"]}), expect=422)
    await demo.patch(f"/team-plans/{plan['id']}", with_agents(first | {"passesTo": "Nobody"}, second), expect=422)
    await demo.patch(f"/team-plans/{plan['id']}", with_agents(first | {"passesTo": first["name"]}, second), expect=422)
    await demo.patch(f"/team-plans/{plan['id']}", with_agents(first | {"steps": []}, second), expect=422)
    await demo.patch(
        f"/team-plans/{plan['id']}",
        with_agents(*[first | {"name": f"Agent {n}", "passesTo": None} for n in range(9)]),
        expect=422,
    )
    assert (await demo.get(f"/team-plans/{plan['id']}"))["version"] == 1


async def test_a_plan_is_for_people_who_may_add_agents_and_for_its_company(
    demo: Member, acme: Member, app: FastAPI, settings: Settings, admin_db: Database
) -> None:
    plan = await a_plan(demo, app, settings)
    await add_member(admin_db, demo.company_id, "ravi@example.com", Role.MANAGER)
    ravi, body = demo.as_("ravi"), {"version": 1, "proposal": plan["proposal"]}

    for refused in (
        await ravi.get(f"/team-plans/{plan['id']}", expect=403),
        await ravi.patch(f"/team-plans/{plan['id']}", body, expect=403),
        await ravi.post(f"/team-plans/{plan['id']}/create", {"version": 1}, expect=403),
    ):
        assert refused["permission"] == "agents.edit"
    await acme.get(f"/team-plans/{plan['id']}", expect=404)
    await acme.patch(f"/team-plans/{plan['id']}", body, expect=404)
    await acme.post(f"/team-plans/{plan['id']}/create", {"version": 1}, expect=404)
    await demo.get(f"/team-plans/{uuid4()}", expect=404)


# Approving a plan


async def test_approving_a_plan_creates_its_agents(demo: Member, app: FastAPI, settings: Settings) -> None:
    plan = await a_plan(demo, app, settings)
    kinds = {integration["kind"]: integration["id"] for integration in await demo.get("/integrations")}

    created = await demo.post(f"/team-plans/{plan['id']}/create", {"version": 1}, key="create-1")

    assert (created["status"], created["version"]) == ("created", 2)
    agents = await agents_by_name(demo)
    intake, payments = agents["Invoice Intake Agent"], agents["Payment Preparation Agent"]
    assert created["created"] == [
        {"name": "Invoice Intake Agent", "agentId": intake["id"]},
        {"name": "Payment Preparation Agent", "agentId": payments["id"]},
    ]
    departments = {d["id"]: d["name"] for d in (await demo.get("/company"))["departments"]}
    # Agents like any other: switched on, with the company's default provider, in their departments.
    assert (intake["enabled"], intake["paused"], intake["provider"], intake["approvalPolicy"]) == (
        True,
        False,
        "claude",
        "always",
    )
    assert (departments[intake["departmentId"]], departments[payments["departmentId"]]) == ("Finance", "Treasury")
    assert intake["description"] == TEAM["agents"][0]["job"]
    assert (intake["tools"], payments["approvalPolicy"]) == ([kinds["gmail"]], "selected")
    assert sorted(payments["tools"]) == sorted([kinds["tally"], kinds["sheets"]])
    assert (intake["icon"], payments["icon"], intake["hue"] != payments["hue"]) == ("calculator", "calculator", True)

    # Their workflows: started by hand, the proposed steps, then on to the next agent or a report.
    first = (await demo.get(f"/agents/{intake['id']}/workflow"))["graph"]
    assert [(node["kind"], node["title"]) for node in first["nodes"]] == [
        ("trigger", "Started by hand"),
        ("action", "Check the request"),
        ("handoff", "Hand off"),
        ("notification", "Report back"),
    ]
    assert first["nodes"][1]["config"]["instruction"] == "Read it and note what it asks for."
    assert first["nodes"][2]["config"]["agent"] == payments["id"]
    assert [(edge["source"], edge["target"]) for edge in first["edges"]] == [
        ("start", "step-1"),
        ("step-1", "pass"),
        ("pass", "report"),
    ]
    second = (await demo.get(f"/agents/{payments['id']}/workflow"))["graph"]
    assert [node["title"] for node in second["nodes"]] == [
        "Started by hand",
        "Check the invoice",
        "Prepare the payment",
        "Report back",
    ]

    # It is in the audit log who approved which version, and what came of it.
    entry = (await demo.get("/audit", limit=1, action="team.created"))["items"][0]
    assert entry["summary"] == (
        "Asha approved a proposed team and created 2 agents: Invoice Intake Agent, Payment Preparation Agent"
    )
    # Approved once: the same request again gets the same answer, another one is refused, and it no longer changes.
    assert await demo.post(f"/team-plans/{plan['id']}/create", {"version": 1}, key="create-1") == created
    done = await demo.post(f"/team-plans/{plan['id']}/create", {"version": 2}, expect=409)
    assert done["detail"] == "The agents of this team were already created. It can no longer be changed."
    await demo.patch(f"/team-plans/{plan['id']}", {"version": 2, "proposal": plan["proposal"]}, expect=409)
    assert len(await demo.get("/agents")) == 9


async def test_only_the_version_that_was_read_is_approved(demo: Member, app: FastAPI, settings: Settings) -> None:
    plan = await a_plan(demo, app, settings)
    await demo.patch(f"/team-plans/{plan['id']}", {"version": 1, "proposal": plan["proposal"]})

    stale = await demo.post(f"/team-plans/{plan['id']}/create", {"version": 1}, expect=409)

    assert stale["type"].endswith("stale-version")
    assert len(await demo.get("/agents")) == 7


async def test_agents_a_person_left_out_are_not_created(demo: Member, app: FastAPI, settings: Settings) -> None:
    plan = await a_plan(demo, app, settings)
    proposal = plan["proposal"]
    proposal["agents"][1]["include"] = False
    await demo.patch(f"/team-plans/{plan['id']}", {"version": 1, "proposal": proposal})

    created = await demo.post(f"/team-plans/{plan['id']}/create", {"version": 2})

    assert [agent["name"] for agent in created["created"]] == ["Invoice Intake Agent"]
    agents = await agents_by_name(demo)
    assert "Payment Preparation Agent" not in agents
    assert "Treasury" not in [d["name"] for d in (await demo.get("/company"))["departments"]]
    # The agent it would have passed its work to is not there: its own work ends with the report.
    graph = (await demo.get(f"/agents/{agents['Invoice Intake Agent']['id']}/workflow"))["graph"]
    assert [node["kind"] for node in graph["nodes"]] == ["trigger", "action", "notification"]

    nothing = await a_plan(demo, app, settings, TEAM | {"agents": [proposed("Records Agent")]})
    proposal = nothing["proposal"]
    proposal["agents"][0]["include"] = False
    await demo.patch(f"/team-plans/{nothing['id']}", {"version": 1, "proposal": proposal})
    refused = await demo.post(f"/team-plans/{nothing['id']}/create", {"version": 2}, expect=422)
    assert refused["detail"] == "Choose at least one agent to create."


async def test_a_team_is_created_whole_or_not_at_all(demo: Member, app: FastAPI, settings: Settings) -> None:
    team = TEAM | {"agents": [proposed("Records Agent", department="Archive"), proposed("Accounts Agent")]}
    plan = await a_plan(demo, app, settings, team)

    refused = await demo.post(f"/team-plans/{plan['id']}/create", {"version": 1}, expect=422)

    assert refused["detail"] == "Another agent is already called Accounts Agent. Choose a different name."
    assert "Records Agent" not in await agents_by_name(demo)
    assert "Archive" not in [d["name"] for d in (await demo.get("/company"))["departments"]]
    assert (await demo.get(f"/team-plans/{plan['id']}"))["status"] == "draft"


async def test_a_new_plan_begins_after_a_team_was_created(
    demo: Member, app: FastAPI, settings: Settings, admin_db: Database
) -> None:
    one = TEAM | {"agents": [proposed("Records Agent")]}
    other = TEAM | {"agents": [proposed("Filing Agent")]}
    model = answer_with(
        app,
        settings,
        Scripted(asks(("propose_team", one)), says("One."), asks(("propose_team", other)), says("Another.")),
    )
    chat, (_, first) = await design(demo, app, "Propose a team.")
    await demo.post(f"/team-plans/{first['planId']}/create", {"version": 1})

    _, messages = await design(demo, app, "Now one for filing.", chat=chat)

    assert "these agents were created from it: Records Agent." in model.asked[2].system
    assert "- Records Agent (Finance): " in model.asked[2].system  # the company has it now
    assert messages[-1]["planId"] != first["planId"]
    assert [plan.status.value for plan in await plans(admin_db)] == ["created", "draft"]


async def test_a_flow_is_made_with_the_agents_it_goes_through(
    demo: Member, app: FastAPI, settings: Settings, engine: Engine
) -> None:
    model = answer_with(
        app, settings, Scripted(asks(("propose_team", TEAM | {"flow": FLOW})), says("Two agents and a flow."))
    )
    chat, (_, answer) = await design(demo, app, "Propose a team for our invoices.")
    told = model.asked[1].turns[-1].results[0].text
    assert "Payment Preparation Agent, and the flow “Supplier invoices” through them." in told
    plan = await demo.get(f"/team-plans/{answer['planId']}")
    assert (plan["proposal"]["flow"], plan["flowId"]) == (FLOW | {"include": True}, None)
    assert await demo.get("/flows") == []  # only words, like the agents

    created = await demo.post(f"/team-plans/{plan['id']}/create", {"version": 1})

    [flow] = await demo.get("/flows")
    agents = await agents_by_name(demo)
    intake, payments = agents["Invoice Intake Agent"], agents["Payment Preparation Agent"]
    assert (created["flowId"], flow["name"], flow["purpose"]) == (flow["id"], FLOW["name"], FLOW["purpose"])
    assert [(one["name"], one["agentId"], one["looks"]) for one in flow["stages"]] == [
        ("Check the invoice", intake["id"], "manager"),
        ("Prepare the payment", payments["id"], None),
    ]
    # Nobody has tried these agents: the flow waits for its first task, like they do.
    assert flow["takesArrivals"] is False
    # The flow says who is next, so the agent passes nothing on by itself.
    graph = (await demo.get(f"/agents/{intake['id']}/workflow"))["graph"]
    assert [node["kind"] for node in graph["nodes"]] == ["trigger", "action", "notification"]

    # A task goes through it.
    task = await demo.post("/tasks", {"title": "Invoice 4471", "flowId": flow["id"]}, expect=201)
    waiting = await engine.until(demo, task["id"], "waiting_approval")
    assert (waiting["agentId"], waiting["stages"][0]["state"]) == (intake["id"], "current")

    # Asked again in this chat, the designer knows what came of its proposal and which flow there is.
    model = answer_with(app, settings, Scripted(says("Good.")))
    await design(demo, app, "Thank you.", chat=chat)
    system = model.asked[0].system
    assert "Payment Preparation Agent. The flow “Supplier invoices” was made with them." in system
    assert (
        "Flows:\n- Supplier invoices: Check the invoice (Invoice Intake Agent), "
        "then Prepare the payment (Payment Preparation Agent)" in system
    )


async def test_a_person_makes_the_agents_without_the_flow(demo: Member, app: FastAPI, settings: Settings) -> None:
    plan = await a_plan(demo, app, settings, TEAM | {"flow": FLOW})
    proposal = plan["proposal"]
    proposal["flow"]["include"] = False
    await demo.patch(f"/team-plans/{plan['id']}", {"version": 1, "proposal": proposal})

    created = await demo.post(f"/team-plans/{plan['id']}/create", {"version": 2})

    assert (created["flowId"], await demo.get("/flows")) == (None, [])
    # Then the first agent passes its work on, as the designer also said.
    agents = await agents_by_name(demo)
    graph = (await demo.get(f"/agents/{agents['Invoice Intake Agent']['id']}/workflow"))["graph"]
    assert "handoff" in [node["kind"] for node in graph["nodes"]]


async def test_a_flow_goes_through_the_agents_that_are_created(demo: Member, app: FastAPI, settings: Settings) -> None:
    three = TEAM | {
        "agents": [*TEAM["agents"], proposed("Archive Agent")],
        "flow": FLOW | {"stages": [*FLOW["stages"], FLOW["stages"][1] | {"name": "File it", "agent": "Archive Agent"}]},
    }
    plan = await a_plan(demo, app, settings, three)
    proposal = plan["proposal"]
    proposal["agents"][1]["include"] = False
    await demo.patch(f"/team-plans/{plan['id']}", {"version": 1, "proposal": proposal})
    await demo.post(f"/team-plans/{plan['id']}/create", {"version": 2})

    [flow] = await demo.get("/flows")
    assert [one["name"] for one in flow["stages"]] == ["Check the invoice", "File it"]

    # With one stage left there is nothing to go through, and the agent is made alone.
    alone = TEAM | {
        "agents": [proposed("Lone Agent"), proposed("Other Agent")],
        "flow": FLOW
        | {
            "name": "Short",
            "stages": [
                FLOW["stages"][0] | {"agent": "Lone Agent"},
                FLOW["stages"][1] | {"agent": "Other Agent"},
            ],
        },
    }
    plan = await a_plan(demo, app, settings, alone)
    proposal = plan["proposal"]
    proposal["agents"][1]["include"] = False
    await demo.patch(f"/team-plans/{plan['id']}", {"version": 1, "proposal": proposal})
    created = await demo.post(f"/team-plans/{plan['id']}/create", {"version": 2})
    assert (len(created["created"]), created["flowId"], len(await demo.get("/flows"))) == (1, None, 1)


async def test_a_flow_that_cannot_be_is_not_proposed(demo: Member, app: FastAPI, settings: Settings) -> None:
    await a_plan(demo, app, settings, TEAM | {"flow": FLOW})
    [first, second] = FLOW["stages"]
    nobody = FLOW | {"stages": [first, second | {"agent": "Bank Agent"}]}
    twice = FLOW | {"stages": [first, second | {"name": "check the invoice"}]}
    short = FLOW | {"stages": [first]}
    checker = (await demo.get("/agents"))[0]
    drawn = [{"name": name, "agentId": checker["id"], "leaves": "Something."} for name in ("One", "Two")]
    await demo.post("/flows", {"name": "supplier invoices", "stages": drawn}, expect=201)
    model = answer_with(
        app,
        settings,
        Scripted(*(asks(("propose_team", TEAM | {"flow": one})) for one in (nobody, twice, short, FLOW)), says("No.")),
    )

    _, (_, answer) = await design(demo, app, "Propose a team.")

    results = [request.turns[-1].results[0].text for request in model.asked[1:]]
    assert "“Prepare the payment” is done by Bank Agent, which is not in this team." in results[0]
    assert "Two stages are called “check the invoice”. Give each one a name of its own." in results[1]
    assert "flow stages: List should have at least 2 items" in results[2]
    assert "Another flow is already called Supplier invoices. Give this one a different name." in results[3]
    assert answer["planId"] is None


async def test_a_task_runs_through_a_created_team(
    demo: Member, app: FastAPI, settings: Settings, engine: Engine
) -> None:
    plan = await a_plan(demo, app, settings)
    await demo.post(f"/team-plans/{plan['id']}/create", {"version": 1})
    agents = await agents_by_name(demo)
    intake, payments = agents["Invoice Intake Agent"], agents["Payment Preparation Agent"]

    done = await engine.until(demo, await new_task(demo, intake), "completed")

    # The first agent did its step and passed the task on; the second did its own and reported.
    assert done["agentId"] == payments["id"]
    assert [(handoff["fromAgentId"], handoff["toAgentId"]) for handoff in done["handoffs"]] == [
        (intake["id"], payments["id"])
    ]
    assert [label for label, _ in steps(done)] == [
        "Task received",
        "Check the invoice",
        "Prepare the payment",
        "Report back",
    ]
