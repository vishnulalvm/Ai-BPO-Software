"""Saving agents, the company profile, departments, settings and team changes, over HTTP."""

import asyncio
from datetime import UTC, datetime
from itertools import pairwise
from typing import Any
from uuid import UUID, uuid4

import pytest

from opsdesk_api.core.db import Database
from opsdesk_api.modules.agents.graph import MAX_NODES, check_graph
from opsdesk_api.modules.agents.schemas import WorkflowGraph
from opsdesk_api.modules.agents.service import task_prefix_of
from opsdesk_api.modules.identity.enums import Role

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
        {"nodeId": "lost", "message": "No line leads to this step. Join it to the step before it, or remove it."},
        {"nodeId": "c", "message": "Draw a line from the answer “No” to the step that comes next."},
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
    # A trigger alone would end every task at once with nothing done.
    alone = "This workflow only starts: the agent would do nothing. Add a step after the start, such as Work."
    assert problems(graph(TRIGGER)) == [("t", alone)]
    assert problems(graph(TRIGGER, ACTION, edges=[("t", "a")])) == []

    assert problems({"nodes": [], "edges": []}) == [(None, "Add a Start step, so the agent knows when to begin.")]
    assert problems(graph(TRIGGER, {"id": "t2", "kind": "trigger"}, edges=[])) == [
        ("t2", "A workflow starts from one place. Remove this Start step.")
    ]
    assert problems(graph(TRIGGER, ACTION, edges=[("a", "a")])) == [
        (
            "a",
            "No line leads to this step. Join it to the step before it, or remove it.",
        )  # a step joined only to itself
    ]
    assert problems(graph(TRIGGER, ACTION, edges=[("t", "a"), ("a", "gone")])) == [
        (None, "A line leads to a step that is not there. Reload the builder and try again.")
    ]
    assert problems(graph(TRIGGER, ACTION, ACTION)) == [
        (None, "Two steps share the same id. Reload the builder and try again.")
    ]
    one_branch = graph(
        TRIGGER, {"id": "c", "kind": "condition", "branches": ["Yes"]}, ACTION, edges=[("t", "c"), ("c", "a", "b0")]
    )
    assert problems(one_branch) == [("c", "A decision needs at least two answers.")]
    unconnected = graph(
        TRIGGER, {"id": "c", "kind": "condition", "branches": ["Yes", "No"]}, ACTION, edges=[("t", "c"), ("c", "a")]
    )
    assert problems(unconnected) == [
        ("c", "Draw a line from the answer “Yes” to the step that comes next."),
        ("c", "Draw a line from the answer “No” to the step that comes next."),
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
    once = "This step leads back to an earlier one. A workflow runs each step once: remove that line."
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
        "notifications": {"dailyDigest": False},  # on in the demo company
        "approvalRules": [{"id": amount["id"], "thresholdMinor": 2_500_000}, {"id": email["id"], "enabled": True}],
    }

    changed = await demo.patch("/settings", patch)

    assert changed["statusLabels"] == settings["statusLabels"] | {"waiting_approval": "Needs sign-off"}
    assert changed["notifications"] == settings["notifications"] | {"dailyDigest": False}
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
        {"approvalRules": [{"id": "{amount}", "label": "A"}]},
        {"approvalRules": [{"id": "{amount}", "actions": ["wire"]}]},
        {"approvalRules": [{"id": "{amount}", "approver": "operator"}]},
        {"approvalRules": [{"id": "{amount}", "approvalsNeeded": 3}]},
        {"approvalRules": [{"id": "{amount}", "key": "other"}]},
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

    no_names = await demo.patch(
        "/settings", version | {"approvalRules": [{"id": vendor["id"], "parties": "listed"}]}, expect=422
    )
    unknown = await demo.patch(
        "/settings", version | {"approvalRules": [{"id": str(uuid4()), "enabled": False}]}, expect=422
    )

    assert no_names["detail"] == f"“{vendor['label']}” needs at least one name on its list."
    assert unknown["detail"] == "One of the approval rules no longer exists. Reload and try again."
    assert await demo.get("/settings") == settings


async def test_a_rule_says_what_it_is_about_and_who_decides(demo: Member) -> None:
    settings = await demo.get("/settings")
    vendor = next(rule for rule in settings["approvalRules"] if rule["key"] == "new-vendor")
    amount = next(rule for rule in settings["approvalRules"] if rule["key"] == "amount")
    change = {
        "id": vendor["id"],
        "label": "  Vendors we watch ",
        "detail": "Entries for these vendors.",
        "actions": ["payment", "posting", "payment"],
        "thresholdMinor": 500_000,
        "parties": "listed",
        "partyNames": ["  Sharma   Traders ", "sharma traders", "Gupta Steel", "@customer.example"],
        "approver": "admin",
        "approvalsNeeded": 2,
    }

    changed = await demo.patch("/settings", {"version": settings["version"], "approvalRules": [change]})

    rules = {rule["key"]: rule for rule in changed["approvalRules"]}
    assert rules["new-vendor"] == vendor | {
        "label": "Vendors we watch",
        "detail": "Entries for these vendors.",
        "actions": ["payment", "posting"],
        "thresholdMinor": 500_000,
        "parties": "listed",
        "partyNames": ["Sharma Traders", "Gupta Steel", "@customer.example"],
        "approver": "admin",
        "approvalsNeeded": 2,
    }
    assert rules["amount"] == amount

    # An amount is taken out of a rule by sending null. What is not sent stays.
    cleared = await demo.patch(
        "/settings", {"version": changed["version"], "approvalRules": [{"id": vendor["id"], "thresholdMinor": None}]}
    )
    again = {rule["key"]: rule for rule in cleared["approvalRules"]}["new-vendor"]
    assert again == rules["new-vendor"] | {"thresholdMinor": None}


async def test_a_company_adds_and_removes_rules_of_its_own(demo: Member, admin_db: Database) -> None:
    settings = await demo.get("/settings")
    body = {
        "version": settings["version"],
        "label": "Large payments",
        "actions": ["payment"],
        "thresholdMinor": 50_000_000,
        "approver": "owner",
        "approvalsNeeded": 2,
    }

    KEY = str(uuid4())  # noqa: N806
    added = await demo.post("/settings/approval-rules", body, expect=201, key=KEY)

    assert added["version"] == settings["version"] + 1
    rule = added["approvalRules"][-1]
    assert rule["key"].startswith("custom-")
    assert rule | {"id": "", "key": ""} == {
        "id": "",
        "key": "",
        "label": "Large payments",
        "detail": "",
        "enabled": True,
        "actions": ["payment"],
        "thresholdMinor": 50_000_000,
        "parties": "any",
        "partyNames": [],
        "approver": "owner",
        "approvalsNeeded": 2,
    }
    # The same request again (the answer was lost) adds nothing.
    assert await demo.post("/settings/approval-rules", body, expect=201, key=KEY) == added
    assert len((await demo.get("/settings"))["approvalRules"]) == 5
    # From an old copy of the settings, or with a list and no names: not saved.
    assert (await demo.post("/settings/approval-rules", body, expect=409))["type"] == "/problems/stale-version"
    listed = body | {"version": added["version"], "parties": "unlisted"}
    problem = await demo.post("/settings/approval-rules", listed, expect=422)
    assert problem["detail"] == "“Large payments” needs at least one name on its list."

    await demo.send("DELETE", f"/settings/approval-rules/{rule['id']}", 409, version=settings["version"])
    await demo.send("DELETE", f"/settings/approval-rules/{uuid4()}", 404, version=added["version"])
    removed = await demo.send("DELETE", f"/settings/approval-rules/{rule['id']}", 200, version=added["version"])
    assert [one["key"] for one in removed["approvalRules"]] == ["amount", "new-vendor", "external-email", "sheet"]
    assert removed["version"] == added["version"] + 1

    said = [line["message"] for line in (await demo.get("/activity"))["items"][:2]]
    assert said == ["Asha removed the approval rule “Large payments”", "Asha added the approval rule “Large payments”"]


async def test_only_who_may_edit_settings_changes_rules(demo: Member, admin_db: Database) -> None:
    await add_member(admin_db, demo.company_id, "omar@example.com", Role.MANAGER)
    settings = await demo.get("/settings")
    omar = demo.as_("omar")
    body = {"version": settings["version"], "label": "Anything"}

    await omar.post("/settings/approval-rules", body, expect=403)
    rule = settings["approvalRules"][0]
    await omar.send("DELETE", f"/settings/approval-rules/{rule['id']}", 403, version=settings["version"])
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
