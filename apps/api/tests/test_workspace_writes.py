"""Saving chats, agents, the company profile, departments, settings and team changes, over HTTP."""

import asyncio
from datetime import UTC, datetime
from itertools import pairwise
from typing import Any
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa

from opsdesk_api.core.db import Database
from opsdesk_api.models import Agent
from opsdesk_api.modules.agents.graph import MAX_NODES, check_graph
from opsdesk_api.modules.agents.schemas import WorkflowGraph
from opsdesk_api.modules.agents.service import task_prefix_of
from opsdesk_api.modules.chats.service import listed, title_of
from opsdesk_api.modules.identity.enums import Role
from opsdesk_api.modules.system.models import OutboxEvent

from .conftest import Member, add_member

pytestmark = pytest.mark.usefixtures("clean_database")


async def agents_by_name(member: Member) -> dict[str, dict[str, Any]]:
    return {agent["name"]: agent for agent in await member.get("/agents")}


async def messages(member: Member) -> list[str]:
    return [event["message"] for event in (await member.get("/activity"))["items"]]


@pytest.fixture
async def vera(demo: Member, admin_db: Database) -> Member:
    await add_member(admin_db, demo.company_id, "vera@example.com", Role.VIEWER)
    return demo.as_("vera")


@pytest.fixture
async def vikram(demo: Member, admin_db: Database) -> Member:
    """An admin: edits agents and settings, but not billing."""
    await add_member(admin_db, demo.company_id, "vikram@example.com", Role.ADMIN)
    return demo.as_("vikram")


# Chats


async def test_a_message_becomes_a_task_for_each_agent_and_each_answers(demo: Member) -> None:
    agents = await agents_by_name(demo)
    accounts, purchase = agents["Accounts Agent"], agents["Purchase Agent"]
    body = {
        "text": "  Pay Sharma Traders for invoice 204\nThey called twice.  ",
        "agentIds": [accounts["id"], purchase["id"], accounts["id"]],
        "attachments": ["invoice-204.pdf"],
    }

    sent = await demo.post("/chats", body, expect=201)

    chat, (mine, first, second), tasks = sent["chat"], sent["messages"], sent["tasks"]
    assert chat["title"] == "Pay Sharma Traders for invoice 204"
    assert (mine["role"], mine["text"]) == ("user", "Pay Sharma Traders for invoice 204\nThey called twice.")
    assert mine["agentIds"] == [accounts["id"], purchase["id"]]  # named twice, asked once
    assert [task["agentId"] for task in tasks] == [accounts["id"], purchase["id"]]
    assert [task["ref"] for task in tasks] == ["ACC-7843", "PUR-1025"]
    for task, reply, agent in zip(tasks, (first, second), (accounts, purchase), strict=True):
        assert (task["title"], task["status"]) == ("Pay Sharma Traders for invoice 204", "queued")
        assert task["description"] == mine["text"]
        assert task["source"] == {"document": "invoice-204.pdf", "channel": "Chat"}
        assert (reply["role"], reply["agentId"], reply["taskId"]) == ("agent", agent["id"], task["id"])
        assert reply["text"] == "Got it. I've added this to my queue. I'll work from the attached file."
    assert mine["at"] < first["at"] < second["at"] == chat["updatedAt"]

    assert await demo.get("/chats") == [chat]
    assert (await demo.get(f"/chats/{chat['id']}"))["messages"] == sent["messages"]


async def test_a_relay_is_one_task_that_travels(demo: Member) -> None:
    agents = await agents_by_name(demo)
    chain = [agents[name]["id"] for name in ("Sales Operations Agent", "Inventory Agent", "Dispatch Agent")]

    sent = await demo.post("/chats", {"text": "Ship order 88", "agentIds": chain, "mode": "relay"}, expect=201)

    [task], (_, reply) = sent["tasks"], sent["messages"]
    assert (task["agentId"], task["route"]) == (chain[0], chain[1:])
    assert reply["text"] == "Got it. I'll do my part first, then hand it to Inventory Agent and then Dispatch Agent."
    assert (reply["agentId"], reply["taskId"]) == (chain[0], task["id"])


async def test_a_reply_says_when_the_agent_is_paused(demo: Member, admin_db: Database) -> None:
    accounts = (await agents_by_name(demo))["Accounts Agent"]
    async with admin_db.session() as session:
        await session.execute(sa.update(Agent).where(Agent.id == UUID(accounts["id"])).values(paused=True))

    sent = await demo.post(
        "/chats", {"agentIds": [accounts["id"]], "attachments": ["a.pdf", "b.pdf"], "mode": "relay"}, expect=201
    )

    assert sent["chat"]["title"] == "a.pdf"  # no words: the first file names the chat
    assert sent["messages"][1]["text"] == (
        "I'm paused right now, so I've queued this and will start when I'm resumed."
        " I'll work from the 2 attached files."
    )


async def test_more_messages_go_into_the_same_chat(demo: Member) -> None:
    accounts = (await agents_by_name(demo))["Accounts Agent"]
    body = {"text": "Pay rent", "agentIds": [accounts["id"]]}
    first = await demo.post("/chats", body, expect=201)

    more = await demo.post(f"/chats/{first['chat']['id']}/messages", body | {"text": "And the deposit"}, expect=201)

    assert more["chat"]["id"] == first["chat"]["id"]
    assert more["chat"]["title"] == "Pay rent"  # the first message names the chat
    assert more["chat"]["updatedAt"] > first["chat"]["updatedAt"]
    assert [message["text"] for message in more["messages"]] == [
        "And the deposit",
        "Got it. I've added this to my queue.",
    ]
    stored = await demo.get(f"/chats/{first['chat']['id']}")
    assert stored["messages"] == first["messages"] + more["messages"]


async def test_a_message_sent_twice_with_one_key_is_one_message(demo: Member) -> None:
    accounts = (await agents_by_name(demo))["Accounts Agent"]
    body, key = {"text": "Pay rent", "agentIds": [accounts["id"]]}, str(uuid4())

    first = await demo.post("/chats", body, expect=201, key=key)
    second = await demo.post("/chats", body, expect=201, key=key)

    assert first == second
    assert len(await demo.get("/chats")) == 1
    assert len((await demo.get("/tasks", q="Pay rent"))["items"]) == 1


@pytest.mark.parametrize(
    "body",
    [
        {"text": "Pay rent", "agentIds": []},
        {"text": "   ", "agentIds": ["{agent}"]},  # nothing said and nothing attached
        {"text": "x" * 4001, "agentIds": ["{agent}"]},
        {"text": "Pay rent", "agentIds": ["{agent}"], "mode": "broadcast"},
        {"text": "Pay rent", "agentIds": ["{agent}"], "attachments": [""]},
    ],
)
async def test_a_message_that_says_nothing_is_refused(demo: Member, body: dict[str, Any]) -> None:
    accounts = (await agents_by_name(demo))["Accounts Agent"]
    body = body | {"agentIds": [accounts["id"] for _ in body["agentIds"]]}

    problem = await demo.post("/chats", body, expect=422)

    assert problem["type"] == "/problems/validation-error"
    assert await demo.get("/chats") == []


async def test_a_message_needs_agents_that_are_switched_on(demo: Member, admin_db: Database) -> None:
    agents = await agents_by_name(demo)
    async with admin_db.session() as session:
        off = UUID(agents["Purchase Agent"]["id"])
        await session.execute(sa.update(Agent).where(Agent.id == off).values(enabled=False))

    for agent_id in (agents["Purchase Agent"]["id"], str(uuid4())):
        body = {"text": "Pay rent", "agentIds": [agents["Accounts Agent"]["id"], agent_id]}
        problem = await demo.post("/chats", body, expect=422)
        assert (problem["type"], problem["field"]) == ("/problems/invalid", "agentIds")

    assert await demo.get("/chats") == []
    assert (await demo.get("/tasks", q="Pay rent"))["items"] == []  # the first agent's task was not kept either


async def test_a_chat_belongs_to_one_person(demo: Member, vikram: Member, vera: Member) -> None:
    accounts = (await agents_by_name(demo))["Accounts Agent"]
    body = {"text": "Pay rent", "agentIds": [accounts["id"]]}
    chat = (await demo.post("/chats", body, expect=201))["chat"]

    await vikram.post(f"/chats/{chat['id']}/messages", body, expect=404)
    await vikram.delete(f"/chats/{chat['id']}", expect=404)
    await vera.post("/chats", body, expect=403)
    await vera.delete(f"/chats/{chat['id']}", expect=403)

    assert len((await demo.get(f"/chats/{chat['id']}"))["messages"]) == 2


async def test_deleting_a_chat_keeps_its_tasks(demo: Member, admin_db: Database) -> None:
    accounts = (await agents_by_name(demo))["Accounts Agent"]
    sent = await demo.post("/chats", {"text": "Pay rent", "agentIds": [accounts["id"]]}, expect=201)
    before = await messages(demo)

    await demo.delete(f"/chats/{sent['chat']['id']}")

    assert await demo.get("/chats") == []
    await demo.get(f"/chats/{sent['chat']['id']}", expect=404)
    await demo.delete(f"/chats/{sent['chat']['id']}", expect=404)
    assert (await demo.get(f"/tasks/{sent['tasks'][0]['id']}"))["title"] == "Pay rent"
    assert await messages(demo) == before  # a private chat leaves no line in the company's feed
    async with admin_db.session() as session:
        topics = (await session.scalars(sa.select(OutboxEvent.topic).order_by(OutboxEvent.created_at))).all()
    assert topics[-1] == "chat.deleted"


def test_titles_and_lists() -> None:
    assert title_of("  Pay rent \n and more", []) == "Pay rent"
    assert title_of("x" * 81, []) == "x" * 77 + "…"
    assert title_of("x" * 80, []) == "x" * 80
    assert title_of("", ["scan.pdf"]) == "scan.pdf"
    assert title_of("\n", []) == "New task"
    assert listed(["A"]) == "A"
    assert listed(["A", "B", "C"]) == "A, B and then C"


# Agents


async def new_agent_body(member: Member, **values: Any) -> dict[str, Any]:
    [department, *_] = (await member.get("/company"))["departments"]
    return {
        "name": "Vendor Payments Agent",
        "description": "Pays approved vendor invoices.",
        "departmentId": department["id"],
        "provider": "claude",
        "approvalPolicy": "always",
        "icon": "wallet",
        "hue": "emerald",
    } | values


def graph(*nodes: dict[str, Any], edges: list[tuple[str, ...]] | None = None) -> dict[str, Any]:
    """A workflow from short node descriptions. Nodes are joined in a line unless edges are given."""
    made = [{"x": 100 * i, "y": 0, "title": "", "description": "", "config": {}} | node for i, node in enumerate(nodes)]
    if edges is None:
        edges = [(str(a["id"]), str(b["id"])) for a, b in pairwise(made)]
    joined = [
        {"id": f"e{i}", "source": edge[0], "target": edge[1], "sourceHandle": edge[2] if len(edge) > 2 else None}
        for i, edge in enumerate(edges)
    ]
    return {"nodes": made, "edges": joined}


TRIGGER = {"id": "t", "kind": "trigger", "config": {"source": "New email arrives"}}
ACTION = {"id": "a", "kind": "action"}


async def test_adding_an_agent_with_its_workflow(demo: Member) -> None:
    integrations = await demo.get("/integrations")
    tools = [integrations[0]["id"], integrations[1]["id"]]
    body = await new_agent_body(demo, tools=tools, workflow=graph(TRIGGER, ACTION))

    change = await demo.post("/agents", body, expect=201)

    agent, workflow = change["agent"], change["workflow"]
    assert (agent["name"], agent["taskPrefix"], agent["version"]) == ("Vendor Payments Agent", "VEN", 1)
    assert (agent["purpose"], agent["enabled"], agent["paused"]) == ("Pays approved vendor invoices.", True, False)
    assert sorted(agent["tools"]) == sorted(tools)
    assert (agent["status"], agent["stats"]["openTasks"]) == ("idle", 0)
    assert agent["lastActivityAt"] is not None
    assert (workflow["agentId"], workflow["version"]) == (agent["id"], 1)
    assert [node["kind"] for node in workflow["graph"]["nodes"]] == ["trigger", "action"]
    assert workflow["graph"]["nodes"][0]["config"] == {"source": "New email arrives"}

    listed_agents = await demo.get("/agents")
    assert listed_agents[-1] == agent  # new agents go to the end of the board
    assert await demo.get(f"/agents/{agent['id']}/workflow") == workflow
    assert "Vendor Payments Agent added to the workspace" in await messages(demo)
    # It can take work straight away, with its own references.
    task = await demo.post("/tasks", {"title": "Pay Sharma Traders", "agentId": agent["id"]}, expect=201)
    assert task["ref"] == "VEN-1001"


async def test_an_agent_without_a_workflow_has_none(demo: Member) -> None:
    change = await demo.post("/agents", await new_agent_body(demo, enabled=False), expect=201)

    assert change["workflow"] is None
    assert change["agent"]["status"] == "disabled"
    await demo.get(f"/agents/{change['agent']['id']}/workflow", expect=404)


@pytest.mark.parametrize(
    ("change", "kind", "field"),
    [
        ({"name": "A"}, "validation-error", "name"),
        ({"name": "accounts agent"}, "invalid", "name"),  # taken, whatever the capitals
        ({"icon": "Wallet!"}, "validation-error", "icon"),
        ({"provider": "llama"}, "validation-error", "provider"),
        ({"provider": "gemini"}, "invalid", "provider"),  # switched off for this company
        ({"departmentId": str(uuid4())}, "invalid", "departmentId"),
        ({"tools": [str(uuid4())]}, "invalid", "tools"),
        ({"taskPrefix": "PAY"}, "validation-error", "taskPrefix"),  # not for the client to choose
    ],
)
async def test_an_agent_that_breaks_a_rule_is_not_added(
    demo: Member, change: dict[str, Any], kind: str, field: str
) -> None:
    before = await demo.get("/agents")

    problem = await demo.post("/agents", await new_agent_body(demo) | change, expect=422)

    assert problem["type"] == f"/problems/{kind}"
    assert field in (problem["errors"][0]["loc"] if kind == "validation-error" else [problem["field"]])
    assert await demo.get("/agents") == before


def test_a_task_prefix_comes_from_the_name() -> None:
    assert task_prefix_of("Vendor Payments Agent") == "VEN"
    assert task_prefix_of("HR & Attendance") == "HRA"
    assert task_prefix_of("7 Eleven") == "ELE"
    assert task_prefix_of("x") == "TSK"
    assert task_prefix_of("人事") == "TSK"


async def test_editing_an_agent_changes_only_what_is_sent(demo: Member) -> None:
    accounts = (await agents_by_name(demo))["Accounts Agent"]
    [_, sales, *_] = (await demo.get("/company"))["departments"]
    patch = {"version": accounts["version"], "description": "Posts and pays.", "departmentId": sales["id"], "tools": []}

    change = await demo.patch(f"/agents/{accounts['id']}", patch)

    agent = change["agent"]
    assert (agent["description"], agent["departmentId"], agent["tools"]) == ("Posts and pays.", sales["id"], [])
    assert agent["version"] == accounts["version"] + 1
    unchanged = ("name", "purpose", "icon", "hue", "enabled", "paused", "provider", "approvalPolicy", "taskPrefix")
    assert {key: agent[key] for key in unchanged} == {key: accounts[key] for key in unchanged}
    assert change["workflow"] is None
    assert "Asha changed Accounts Agent's settings" in await messages(demo)
    assert await demo.get(f"/agents/{accounts['id']}") == agent


async def test_switches_are_logged_in_words(demo: Member) -> None:
    accounts = (await agents_by_name(demo))["Accounts Agent"]
    path, version = f"/agents/{accounts['id']}", accounts["version"]

    paused = (await demo.patch(path, {"version": version, "paused": True}))["agent"]
    off = (await demo.patch(path, {"version": version + 1, "enabled": False, "paused": False}))["agent"]
    same = (await demo.patch(path, {"version": version + 2, "enabled": False}))["agent"]

    assert (paused["status"], off["status"], same["version"]) == ("paused", "disabled", version + 3)
    feed = await messages(demo)
    for line in (
        "Accounts Agent paused by Asha",
        "Accounts Agent resumed by Asha",
        "Accounts Agent switched off by Asha",
    ):
        assert feed.count(line) == 1


async def test_an_edit_from_an_old_copy_is_refused(demo: Member, vikram: Member) -> None:
    accounts = (await agents_by_name(demo))["Accounts Agent"]
    path = f"/agents/{accounts['id']}"
    await vikram.patch(path, {"version": accounts["version"], "description": "Vikram's wording."})

    problem = await demo.patch(path, {"version": accounts["version"], "description": "Asha's wording."}, expect=409)

    assert problem["type"] == "/problems/stale-version"
    assert problem["detail"] == (
        "This agent changed after you opened it. Reload to see the changes, then make yours again."
    )
    assert (await demo.get(path))["description"] == "Vikram's wording."
    await demo.patch(path, {"description": "No version."}, expect=422)
    await demo.patch(f"/agents/{uuid4()}", {"version": 1, "paused": True}, expect=404)


async def test_two_edits_at_once_do_not_both_win(demo: Member) -> None:
    accounts = (await agents_by_name(demo))["Accounts Agent"]
    path = f"/api/v1/agents/{accounts['id']}"

    replies = await asyncio.gather(
        *(
            demo.client.patch(path, headers=demo.headers, json={"version": accounts["version"], "description": text})
            for text in ("One.", "Two.", "Three.")
        )
    )

    assert sorted(reply.status_code for reply in replies) == [200, 409, 409]


async def test_an_agent_keeps_a_provider_that_was_switched_off_later(demo: Member) -> None:
    dispatch = (await agents_by_name(demo))["Dispatch Agent"]  # on Gemini, which the company has switched off
    path = f"/agents/{dispatch['id']}"

    kept = await demo.patch(path, {"version": dispatch["version"], "provider": "gemini", "description": "Ships."})
    moved = await demo.patch(path, {"version": dispatch["version"] + 1, "provider": "openai"})
    back = await demo.patch(path, {"version": dispatch["version"] + 2, "provider": "gemini"}, expect=422)

    assert kept["agent"]["provider"] == "gemini"
    assert moved["agent"]["provider"] == "openai"
    assert back["detail"] == (
        "Gemini is switched off for this company. Switch it on in Settings, or pick another provider."
    )


async def test_saving_a_workflow_adds_a_version(demo: Member) -> None:
    agents = await agents_by_name(demo)
    accounts, purchase = agents["Accounts Agent"], agents["Purchase Agent"]
    path = f"/agents/{accounts['id']}"
    handoff = {"id": "h", "kind": "handoff", "config": {"agent": purchase["id"], "note": "Raise the payment."}}

    first = await demo.patch(path, {"version": accounts["version"], "workflow": graph(TRIGGER, ACTION)})
    second = await demo.patch(
        path, {"version": first["agent"]["version"], "name": "Books Agent", "workflow": graph(TRIGGER, ACTION, handoff)}
    )

    assert (first["workflow"]["version"], second["workflow"]["version"]) == (1, 2)
    assert second["agent"]["name"] == "Books Agent"
    assert await demo.get(f"{path}/workflow") == second["workflow"]
    assert [workflow["id"] for workflow in await demo.get("/workflows")] == [second["workflow"]["id"]]
    feed = await messages(demo)
    assert "Asha saved version 2 of Books Agent's workflow" in feed
    # A later edit of another field leaves the workflow alone and still returns it.
    third = await demo.patch(path, {"version": second["agent"]["version"], "paused": True})
    assert third["workflow"] == second["workflow"]
    # New tasks follow the saved workflow.
    task = await demo.post("/tasks", {"title": "Post invoice", "agentId": accounts["id"]}, expect=201)
    assert task["route"] == [purchase["id"]]


async def test_a_workflow_with_mistakes_is_not_saved_and_says_where(demo: Member) -> None:
    accounts = (await agents_by_name(demo))["Accounts Agent"]
    path = f"/agents/{accounts['id']}"
    broken = graph(
        TRIGGER,
        {"id": "lost", "kind": "action"},
        {"id": "c", "kind": "condition", "branches": ["Yes", "No"]},
        {"id": "h", "kind": "handoff", "config": {"agent": accounts["id"]}},
        edges=[("t", "c"), ("c", "h", "b0")],
    )

    problem = await demo.patch(
        path, {"version": accounts["version"], "name": "Books Agent", "workflow": broken}, expect=422
    )

    assert problem["type"] == "/problems/invalid-workflow"
    assert problem["detail"] == "This workflow cannot be saved yet: 3 things need fixing."
    assert problem["errors"] == [
        {"nodeId": "lost", "message": "Connect this step to the one before it, or remove it."},
        {"nodeId": "c", "message": "Connect the “No” branch to a step."},
        {"nodeId": "h", "message": "An agent cannot hand off to itself. Choose another agent."},
    ]
    # Nothing was saved: not the name, not the version.
    assert await demo.get(path) == accounts
    await demo.get(f"{path}/workflow", expect=404)
    await demo.post("/agents", await new_agent_body(demo, workflow=graph(ACTION)), expect=422)
    assert "Vendor Payments Agent" not in await agents_by_name(demo)


def problems(
    workflow: dict[str, Any], agents: set[UUID] | None = None, own: UUID | None = None
) -> list[tuple[str | None, str]]:
    found = check_graph(WorkflowGraph.model_validate(workflow), agent_ids=agents or set(), own_id=own)
    return [(problem.node_id, problem.message) for problem in found]


def test_workflow_rules() -> None:
    other = uuid4()
    condition = {"id": "c", "kind": "condition", "branches": ["Yes", "No", "Maybe"]}
    good = graph(
        TRIGGER,
        condition,
        ACTION,
        {"id": "h", "kind": "handoff", "config": {"agent": str(other)}},
        {"id": "n", "kind": "notification"},
        edges=[("t", "c"), ("c", "a", "b0"), ("c", "h", "b1"), ("c", "n", "b2"), ("a", "n")],
    )
    assert problems(good, {other}) == []
    assert problems(graph(TRIGGER)) == []

    assert problems({"nodes": [], "edges": []}) == [(None, "Add a trigger, so the workflow knows when to start.")]
    assert problems(graph(TRIGGER, {"id": "t2", "kind": "trigger"}, edges=[])) == [
        ("t2", "A workflow starts from one trigger. Remove this one.")
    ]
    assert problems(graph(TRIGGER, ACTION, edges=[("a", "a")])) == [
        ("a", "Connect this step to the one before it, or remove it.")  # a step joined only to itself
    ]
    assert problems(graph(TRIGGER, ACTION, edges=[("t", "a"), ("a", "gone")])) == [
        (None, "A connection leads to a step that is not there. Reload the builder and try again.")
    ]
    assert problems(graph(TRIGGER, ACTION, ACTION)) == [
        (None, "Two steps share the same id. Reload the builder and try again.")
    ]
    one_branch = graph(
        TRIGGER, {"id": "c", "kind": "condition", "branches": ["Yes"]}, ACTION, edges=[("t", "c"), ("c", "a", "b0")]
    )
    assert problems(one_branch) == [("c", "A condition needs at least two branches.")]
    unconnected = graph(
        TRIGGER, {"id": "c", "kind": "condition", "branches": ["Yes", "No"]}, ACTION, edges=[("t", "c"), ("c", "a")]
    )
    assert problems(unconnected) == [
        ("c", "Connect the “Yes” branch to a step."),
        ("c", "Connect the “No” branch to a step."),
    ]

    def handoff_to(agent: str) -> dict[str, Any]:
        return graph(TRIGGER, {"id": "h", "kind": "handoff", "config": {"agent": agent}})

    assert problems(handoff_to(""), {other}) == [("h", "Choose the agent to hand off to.")]
    assert problems(handoff_to("accounts"), {other}) == [("h", "Choose an agent that exists in this company.")]
    assert problems(handoff_to(str(uuid4())), {other}) == [("h", "Choose an agent that exists in this company.")]
    assert problems(handoff_to(str(other)), {other}, own=other) == [
        ("h", "An agent cannot hand off to itself. Choose another agent.")
    ]

    def waiting(amount: str, unit: str = "Hours") -> dict[str, Any]:
        return graph(TRIGGER, {"id": "d", "kind": "delay", "config": {"amount": amount, "unit": unit}})

    how_long = ("d", "Enter how long to wait as a number, like 2. The longest wait is 365 days.")
    assert problems(waiting("2")) == problems(waiting("1,5", "Days")) == []
    assert problems(waiting("")) == problems(waiting("soon")) == problems(waiting("366", "Days")) == [how_long]

    # The engine runs each step once, so a connection back to an earlier step would never be followed.
    once = "This step leads back to an earlier one. A workflow runs each step once: remove that connection."
    second = {"id": "b", "kind": "action"}
    third = {"id": "c", "kind": "action"}
    circle = graph(TRIGGER, ACTION, second, third, edges=[("t", "a"), ("a", "b"), ("b", "c"), ("c", "a"), ("a", "c")])
    assert problems(circle) == [("c", once)]
    assert problems(graph(TRIGGER, ACTION, second, third, edges=[("t", "a"), ("a", "b"), ("a", "c"), ("b", "c")])) == []

    many = [{"id": f"n{i}", "kind": "action"} for i in range(MAX_NODES)]
    assert problems(graph(TRIGGER, *many)) == [
        (None, f"A workflow can have up to {MAX_NODES} steps. Remove some and save again.")
    ]


async def test_the_board_order_is_saved(demo: Member) -> None:
    ids = [agent["id"] for agent in await demo.get("/agents")]
    moved = [ids[-1], *ids[:-1]]

    await demo.put("/agents/order", {"agentIds": moved}, expect=204)
    await demo.put("/agents/order", {"agentIds": moved}, expect=204)  # the same order again changes nothing

    assert [agent["id"] for agent in await demo.get("/agents")] == moved
    assert (await messages(demo)).count("Asha changed the order of the agents") == 1


async def test_an_order_that_is_not_every_agent_once_is_refused(demo: Member) -> None:
    ids = [agent["id"] for agent in await demo.get("/agents")]

    for wrong in (ids[1:], [*ids, str(uuid4())], [ids[0], *ids[:-1]], []):
        problem = await demo.put("/agents/order", {"agentIds": wrong}, expect=409)
        assert problem["type"] == "/problems/agents-changed"

    assert [agent["id"] for agent in await demo.get("/agents")] == ids


# Company profile and departments


async def test_changing_the_company_profile(demo: Member) -> None:
    company = await demo.get("/company")
    patch = {"version": company["version"], "name": "  Northstar Traders  ", "location": "Pune"}

    changed = await demo.patch("/company", patch)

    assert (changed["name"], changed["location"], changed["industry"]) == (
        "Northstar Traders",
        "Pune",
        company["industry"],
    )
    assert (changed["slug"], changed["version"]) == (company["slug"], company["version"] + 1)
    assert changed["departments"] == company["departments"]
    assert await demo.get("/company") == changed
    assert (await demo.get("/me"))["memberships"][0]["company"]["name"] == "Northstar Traders"
    assert "Asha changed the company profile" in await messages(demo)

    stale = await demo.patch("/company", patch, expect=409)
    assert stale["detail"] == (
        "The company profile changed after you opened it. Reload to see the changes, then make yours again."
    )


@pytest.mark.parametrize(
    ("change", "kind"),
    [
        ({"name": "N"}, "validation-error"),
        ({"name": "x" * 121}, "validation-error"),
        ({"timezone": "India"}, "invalid"),
        ({"currency": "USD"}, "validation-error"),  # money already stored cannot change currency
        ({"slug": "other"}, "validation-error"),
    ],
)
async def test_a_profile_that_breaks_a_rule_is_not_saved(demo: Member, change: dict[str, Any], kind: str) -> None:
    company = await demo.get("/company")

    problem = await demo.patch("/company", {"version": company["version"]} | change, expect=422)

    assert problem["type"] == f"/problems/{kind}"
    assert await demo.get("/company") == company


async def test_a_new_time_zone_keeps_schedules_at_their_clock_time(demo: Member) -> None:
    accounts = (await agents_by_name(demo))["Accounts Agent"]
    body = {"title": "Daily report", "agentId": accounts["id"], "repeat": {"every": "day", "time": "09:00"}}
    [before] = (await demo.post("/schedules", body, expect=201))["schedules"]
    company = await demo.get("/company")

    await demo.patch("/company", {"version": company["version"], "timezone": "Asia/Dubai"})

    [after] = await demo.get("/schedules")
    assert datetime.fromisoformat(before["nextRunAt"]).astimezone(UTC).strftime("%H:%M") == "03:30"
    assert datetime.fromisoformat(after["nextRunAt"]).astimezone(UTC).strftime("%H:%M") == "05:00"  # 09:00 in Dubai


async def test_departments_are_added_renamed_and_removed(demo: Member) -> None:
    before = (await demo.get("/company"))["departments"]

    added = await demo.post("/departments", {"name": "  Quality  "}, expect=201)
    renamed = await demo.patch(f"/departments/{added['id']}", {"name": "Quality control"})
    same = await demo.patch(f"/departments/{added['id']}", {"name": "Quality control"})

    assert added["name"] == "Quality"
    assert renamed == same == {"id": added["id"], "name": "Quality control"}
    assert (await demo.get("/company"))["departments"] == [*before, renamed]  # new departments go last

    await demo.delete(f"/departments/{added['id']}")

    assert (await demo.get("/company"))["departments"] == before
    feed = await messages(demo)
    for line in (
        "Asha added the Quality department",
        "Asha renamed the Quality department to Quality control",
        "Asha removed the Quality control department",
    ):
        assert feed.count(line) == 1
    await demo.delete(f"/departments/{added['id']}", expect=404)
    await demo.patch(f"/departments/{added['id']}", {"name": "Gone"}, expect=404)


async def test_department_names_are_unique_and_not_empty(demo: Member) -> None:
    [finance, sales, *_] = (await demo.get("/company"))["departments"]

    taken = await demo.post("/departments", {"name": "finance"}, expect=422)
    clash = await demo.patch(f"/departments/{sales['id']}", {"name": "FINANCE"}, expect=422)
    empty = await demo.post("/departments", {"name": "   "}, expect=422)

    assert (taken["type"], taken["field"]) == ("/problems/invalid", "name")
    assert taken["detail"] == "There is already a department called finance."
    assert clash["type"] == "/problems/invalid"
    assert empty["type"] == "/problems/validation-error"
    await demo.patch(f"/departments/{finance['id']}", {"name": "finance"})  # its own name in other capitals is fine


async def test_a_department_with_agents_stays(demo: Member) -> None:
    accounts = (await agents_by_name(demo))["Accounts Agent"]

    problem = await demo.delete(f"/departments/{accounts['departmentId']}", expect=409)

    assert problem["type"] == "/problems/department-in-use"
    assert problem["detail"] == "1 agent is in Finance. Move them to another department first."
    assert problem["agents"] == 1


# Settings


async def test_changing_settings_touches_only_what_is_sent(demo: Member) -> None:
    settings = await demo.get("/settings")
    amount = next(rule for rule in settings["approvalRules"] if rule["key"] == "amount")
    email = next(rule for rule in settings["approvalRules"] if rule["key"] == "external-email")
    patch = {
        "version": settings["version"],
        "statusLabels": {"waiting_approval": "  Needs sign-off  "},
        "notifications": {"dailyDigest": True},
        "approvalRules": [{"id": amount["id"], "thresholdMinor": 2_500_000}, {"id": email["id"], "enabled": True}],
    }

    changed = await demo.patch("/settings", patch)

    assert changed["statusLabels"] == settings["statusLabels"] | {"waiting_approval": "Needs sign-off"}
    assert changed["notifications"] == settings["notifications"] | {"dailyDigest": True}
    rules = {rule["key"]: rule for rule in changed["approvalRules"]}
    assert (rules["amount"]["thresholdMinor"], rules["amount"]["enabled"]) == (2_500_000, True)
    assert rules["external-email"]["enabled"] is True
    assert [rule["key"] for rule in changed["approvalRules"]] == [rule["key"] for rule in settings["approvalRules"]]
    same = ("defaultProvider", "enabledProviders", "billingMode", "monthlyActionLimit")
    assert {key: changed[key] for key in same} == {key: settings[key] for key in same}
    assert changed["version"] == settings["version"] + 1
    assert await demo.get("/settings") == changed
    assert "Asha changed the workspace settings" in await messages(demo)

    stale = await demo.patch("/settings", patch, expect=409)
    assert stale["type"] == "/problems/stale-version"


async def test_the_default_provider_is_always_switched_on(demo: Member) -> None:
    settings = await demo.get("/settings")  # Claude is the default; OpenAI is on; Gemini is off
    version = {"version": settings["version"]}

    off = await demo.patch("/settings", version | {"enabledProviders": {"claude": False}}, expect=422)
    not_on = await demo.patch("/settings", version | {"defaultProvider": "gemini"}, expect=422)
    both = await demo.patch(
        "/settings", version | {"defaultProvider": "gemini", "enabledProviders": {"gemini": True, "claude": False}}
    )

    assert (off["field"], off["detail"]) == (
        "enabledProviders",
        "Claude is the default provider. Choose another default before switching it off.",
    )
    assert (not_on["field"], not_on["detail"]) == ("defaultProvider", "Switch Gemini on before making it the default.")
    assert both["defaultProvider"] == "gemini"
    assert both["enabledProviders"] == {"claude": False, "openai": True, "gemini": True}


@pytest.mark.parametrize(
    "change",
    [
        {"statusLabels": {"waiting_approval": ""}},
        {"statusLabels": {"waiting_approval": "x" * 41}},
        {"statusLabels": {"archived": "Archived"}},
        {"notifications": {"sms": True}},
        {"monthlyActionLimit": 1_000_000},  # the plan's limit is not the company's to set
        {"approvalRules": [{"id": "amount", "enabled": True}]},
        {"approvalRules": [{"id": "{amount}", "thresholdMinor": -1}]},
        {"approvalRules": [{"id": "{amount}", "label": "Anything"}]},
    ],
)
async def test_settings_that_break_a_rule_are_not_saved(demo: Member, change: dict[str, Any]) -> None:
    settings = await demo.get("/settings")
    amount = next(rule for rule in settings["approvalRules"] if rule["key"] == "amount")
    if "approvalRules" in change:
        change = {
            "approvalRules": [rule | {"id": rule["id"].format(amount=amount["id"])} for rule in change["approvalRules"]]
        }

    problem = await demo.patch("/settings", {"version": settings["version"]} | change, expect=422)

    assert problem["type"] == "/problems/validation-error"
    assert await demo.get("/settings") == settings


async def test_approval_rules_that_cannot_change_that_way(demo: Member) -> None:
    settings = await demo.get("/settings")
    vendor = next(rule for rule in settings["approvalRules"] if rule["key"] == "new-vendor")
    version = {"version": settings["version"]}

    no_amount = await demo.patch(
        "/settings", version | {"approvalRules": [{"id": vendor["id"], "thresholdMinor": 500}]}, expect=422
    )
    unknown = await demo.patch(
        "/settings", version | {"approvalRules": [{"id": str(uuid4()), "enabled": False}]}, expect=422
    )

    assert no_amount["detail"] == f"“{vendor['label']}” has no amount to set."
    assert unknown["detail"] == "One of the approval rules no longer exists. Reload and try again."
    assert await demo.get("/settings") == settings


async def test_only_an_owner_changes_how_usage_is_billed(demo: Member, vikram: Member) -> None:
    settings = await demo.get("/settings")
    version = {"version": settings["version"]}
    assert settings["billingMode"] == "managed"

    refused = await vikram.patch("/settings", version | {"billingMode": "byok"}, expect=403)
    same = await vikram.patch("/settings", version | {"billingMode": "managed", "notifications": {"failures": False}})
    owner = await demo.patch("/settings", {"version": same["version"], "billingMode": "byok"})

    assert (refused["permission"], refused["detail"]) == (
        "billing.manage",
        "Only an owner can change how AI usage is billed.",
    )
    assert same["notifications"]["failures"] is False  # sending the mode it already has is not a change
    assert owner["billingMode"] == "byok"


# Who may


EDITS: list[tuple[str, str, dict[str, Any]]] = [
    ("POST", "/agents", {"name": "New Agent"}),
    ("PATCH", "/agents/{agent}", {"version": 1, "paused": True}),
    ("PUT", "/agents/order", {"agentIds": []}),
    ("PATCH", "/company", {"version": 1, "name": "Other"}),
    ("POST", "/departments", {"name": "Quality"}),
    ("PATCH", "/departments/{department}", {"name": "Quality"}),
    ("DELETE", "/departments/{department}", {}),
    ("PATCH", "/settings", {"version": 1, "notifications": {"failures": False}}),
]


@pytest.mark.parametrize(("method", "path", "body"), EDITS, ids=[f"{m} {p}" for m, p, _ in EDITS])
async def test_setting_up_the_workspace_is_for_admins(
    demo: Member, admin_db: Database, method: str, path: str, body: dict[str, Any]
) -> None:
    await add_member(admin_db, demo.company_id, "mira@example.com", Role.MANAGER)
    accounts = (await agents_by_name(demo))["Accounts Agent"]
    path = path.format(agent=accounts["id"], department=accounts["departmentId"])

    problem = await demo.as_("mira").send(method, path, 403, json=body or None)

    assert problem["permission"] in ("agents.edit", "settings.edit")


async def test_another_companys_agents_and_departments_do_not_exist(demo: Member, acme: Member) -> None:
    accounts = (await agents_by_name(demo))["Accounts Agent"]

    await acme.patch(f"/agents/{accounts['id']}", {"version": accounts["version"], "paused": True}, expect=404)
    await acme.patch(f"/departments/{accounts['departmentId']}", {"name": "Mine"}, expect=404)
    await acme.delete(f"/departments/{accounts['departmentId']}", expect=404)
    await acme.put("/agents/order", {"agentIds": [accounts["id"]]}, expect=409)
    body = await new_agent_body(demo)  # a department of the demo company
    problem = await acme.post("/agents", body, expect=422)

    assert problem["field"] == "departmentId"
    assert (await demo.get(f"/agents/{accounts['id']}"))["paused"] is False


# Team changes leave a line


async def test_team_changes_are_in_the_activity_feed(demo: Member, admin_db: Database) -> None:
    omar = await add_member(admin_db, demo.company_id, "omar@example.com", Role.OPERATOR)
    await add_member(admin_db, demo.company_id, "vera@example.com", Role.VIEWER)

    await demo.patch(f"/members/{omar.id}", {"role": "admin"})
    await demo.patch(f"/members/{omar.id}", {"role": "admin"})  # no change, no line
    await demo.post("/invitations", {"email": "new@example.com", "role": "operator"}, expect=201)
    await demo.post("/invitations", {"email": "new@example.com", "role": "viewer"}, expect=201)  # a renewal
    await demo.delete(f"/members/{omar.id}")
    vera = demo.as_("vera")
    me = (await vera.get("/me"))["user"]
    await vera.delete(f"/members/{me['id']}")

    feed = await messages(demo)
    assert feed[:4] == [
        "Vera left the company",
        "Asha removed Asha Rao from the company",  # the factory names every test user Asha Rao
        "Asha invited someone as an operator",
        "Asha made Asha Rao an admin",
    ]
    assert not any("new@example.com" in line for line in feed)
