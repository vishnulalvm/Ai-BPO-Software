"""The agent hierarchy from a chat: the Opsdesk assistant arranges the agents a company has, and the team
designer proposes a new team with its leads. Both only propose; a person confirms, and only then is it so."""

from typing import Any

import pytest
from fastapi import FastAPI

from opsdesk_api.core.config import Settings
from opsdesk_api.core.db import Database
from opsdesk_api.modules.agents.enums import AgentLevel
from opsdesk_api.modules.hierarchy.chart import Spot, UnworkableChartError, arrange, in_words
from opsdesk_api.modules.identity.enums import Role

from .ai import Scripted, asks, says
from .conftest import Member, add_member
from .test_assistant import confirm
from .test_assistant import proposed as ask_assistant
from .test_chats import agents_by_name, answer_with, new_agent, results
from .test_teams import a_plan, design
from .test_teams import proposed as planned

pytestmark = pytest.mark.usefixtures("clean_database")

LEAD = {"name": "Accounts Lead", "department": "Finance", "job": "You lead the accounts work and check every report."}


def place(agent: str, reports_to: str = "", level: str | None = None) -> dict[str, Any]:
    return {"agent": agent, "reports_to": reports_to, "level": level}


UNDER_A_LEAD: dict[str, Any] = {
    "hierarchy": "on",
    "new_agents": [LEAD],
    "places": [place("Accounts Agent", "Accounts Lead"), place("Purchase Agent", "Accounts Lead")],
}
OFF: dict[str, Any] = {"hierarchy": "off", "new_agents": [], "places": []}


async def is_on(member: Member) -> bool:
    return bool((await member.get("/settings"))["hierarchy"])


# The chart


def test_a_move_sets_the_levels_it_needs() -> None:
    spots = [Spot("a", "A"), Spot("b", "B"), Spot("c", "C"), Spot("d", "D")]

    chart = arrange(spots, {"a": "b", "b": "c"})

    assert [(spot.key, spot.level.value, spot.boss) for spot in chart] == [
        ("a", "agent", "b"),
        ("b", "lead", "c"),
        ("c", "manager", None),
        ("d", "agent", None),
    ]
    assert in_words(chart) == "C (manager)\n    - B (lead)\n        - A\nWorks alone: D"
    # A level that was asked for is kept where it fits, and lowered where it does not.
    assert arrange(spots, {"a": "b"}, {"b": AgentLevel.MANAGER})[1].level is AgentLevel.MANAGER
    assert arrange(spots, {"a": "b", "b": "c"}, {"b": AgentLevel.MANAGER})[1].level is AgentLevel.LEAD


def test_a_chart_that_cannot_be_is_refused_in_a_sentence() -> None:
    spots = [Spot(key, key.upper()) for key in "abcd"]
    with pytest.raises(UnworkableChartError, match="would report to itself"):
        arrange(spots, {"a": "b", "b": "a"})
    with pytest.raises(UnworkableChartError, match="A reports to B reports to C reports to D: that is 4 levels"):
        arrange(spots, {"a": "b", "b": "c", "c": "d"})


# The assistant


async def test_the_assistant_proposes_a_chart_and_confirming_makes_it(
    demo: Member, app: FastAPI, settings: Settings
) -> None:
    chat, (change,), model = await ask_assistant(demo, app, settings, ("arrange_agents", UNDER_A_LEAD))

    assert "The agent hierarchy is switched off" in model.asked[0].system
    assert (change["kind"], change["title"]) == ("hierarchy.save", "Set up the agent hierarchy")
    lines = {line["label"]: line for line in change["lines"]}
    assert lines["New agent: Accounts Lead (Finance)"]["after"] == LEAD["job"]
    assert lines["Agent hierarchy"]["before"] == "Switched off"
    chart = lines["Who reports to whom"]["after"]
    assert chart.startswith("Accounts Lead (lead, new)\n    - Accounts Agent\n    - Purchase Agent\nWork alone: ")
    # Proposed is not done.
    assert "Accounts Lead" not in await agents_by_name(demo)
    assert not await is_on(demo)

    done = await confirm(demo, chat, change)

    assert done["status"] == "done"
    assert "Created Accounts Lead." in done["result"]
    assert done["targetKind"] == "hierarchy"
    assert await is_on(demo)
    agents = await agents_by_name(demo)
    lead = agents["Accounts Lead"]
    assert (lead["level"], lead["managerId"], lead["description"]) == ("lead", None, LEAD["job"])
    assert {agents[name]["managerId"] for name in ("Accounts Agent", "Purchase Agent")} == {lead["id"]}

    # A change to a chart that exists says what moves.
    move = {
        "hierarchy": "on",
        "new_agents": [],
        "places": [place("Purchase Agent"), place("Dispatch Agent", "Accounts Lead")],
    }
    _, (moved,), _ = await ask_assistant(demo, app, settings, ("arrange_agents", move))
    assert moved["title"] == "Change the agent hierarchy"
    assert {line["label"]: (line["before"], line["after"]) for line in moved["lines"][:-1]} == {
        "Purchase Agent reports to": ("Accounts Lead", "Nobody"),
        "Dispatch Agent reports to": ("Nobody", "Accounts Lead"),
    }

    # From now on the assistant is told the chart, and can switch it off.
    chat, (off,), model = await ask_assistant(demo, app, settings, ("arrange_agents", OFF))
    assert "Who reports to whom:\nAccounts Lead (lead)\n    - Accounts Agent" in model.asked[0].system
    await confirm(demo, chat, off)
    assert not await is_on(demo)
    assert (await agents_by_name(demo))["Accounts Agent"]["managerId"] == lead["id"]


@pytest.mark.parametrize(
    ("args", "why"),
    [
        (OFF, "already switched off"),
        (UNDER_A_LEAD | {"new_agents": []}, "There is no agent called “Accounts Lead”"),
        (UNDER_A_LEAD | {"new_agents": [LEAD | {"name": "Accounts Agent"}]}, "Another agent is already called"),
        (UNDER_A_LEAD | {"places": []}, "Nobody would report to anybody"),
        (
            UNDER_A_LEAD | {"places": [place("Accounts Agent", "Purchase Agent")]},
            "Accounts Lead has no place in the chart",
        ),
        (
            {
                "hierarchy": "on",
                "new_agents": [],
                "places": [place("Accounts Agent", "Purchase Agent"), place("Purchase Agent", "Accounts Agent")],
            },
            "would report to itself",
        ),
    ],
)
async def test_what_cannot_be_arranged_is_not_proposed(
    demo: Member, app: FastAPI, settings: Settings, args: dict[str, Any], why: str
) -> None:
    _, changes, model = await ask_assistant(demo, app, settings, ("arrange_agents", args))

    assert changes == []
    assert why in results(model.asked[1])[0]


async def test_a_chart_is_refused_when_the_agents_changed_meanwhile(
    demo: Member, app: FastAPI, settings: Settings
) -> None:
    chat, (change,), _ = await ask_assistant(demo, app, settings, ("arrange_agents", UNDER_A_LEAD))
    await new_agent(demo, "Late Agent")

    refused = await confirm(demo, chat, change, expect=409)

    assert refused["type"].endswith("stale-change")
    assert "Accounts Lead" not in await agents_by_name(demo)


async def test_only_who_may_edit_agents_is_offered_it(
    demo: Member, app: FastAPI, settings: Settings, admin_db: Database
) -> None:
    await add_member(admin_db, demo.company_id, "omar@example.com", Role.OPERATOR)
    _, changes, model = await ask_assistant(demo.as_("omar"), app, settings, ("arrange_agents", UNDER_A_LEAD))

    assert changes == []
    assert "arrange_agents" not in [tool.name for tool in model.asked[0].tools]


# The team designer

TEAM: dict[str, Any] = {
    "summary": "Bills are booked and payments chased; the owner wants one report.",
    "assumptions": [],
    "questions": [],
    "flow": None,
    "agents": [
        planned("Accounts Lead", level="lead"),
        planned("Bills Agent", reports_to="Accounts Lead"),
        planned("Collections Agent", reports_to="Accounts Lead"),
    ],
}


async def test_a_team_is_created_with_its_hierarchy(demo: Member, app: FastAPI, settings: Settings) -> None:
    plan = await a_plan(demo, app, settings, TEAM)
    lead, bills, _ = plan["proposal"]["agents"]
    assert (lead["level"], bills["reportsTo"]) == ("lead", "Accounts Lead")
    assert not await is_on(demo)

    await demo.post(f"/team-plans/{plan['id']}/create", {"version": plan["version"]})

    assert await is_on(demo)
    agents = await agents_by_name(demo)
    top = agents["Accounts Lead"]
    assert (top["level"], agents["Bills Agent"]["managerId"], agents["Collections Agent"]["managerId"]) == (
        "lead",
        top["id"],
        top["id"],
    )


async def test_a_team_without_a_hierarchy_leaves_it_off(demo: Member, app: FastAPI, settings: Settings) -> None:
    plan = await a_plan(demo, app, settings, TEAM | {"agents": [planned("Bills Agent")]})
    await demo.post(f"/team-plans/{plan['id']}/create", {"version": plan["version"]})
    assert not await is_on(demo)


async def test_a_new_agent_can_report_to_one_the_company_has(demo: Member, app: FastAPI, settings: Settings) -> None:
    team = TEAM | {"agents": [planned("Bills Agent", reports_to="Accounts Agent")]}
    plan = await a_plan(demo, app, settings, team)
    await demo.post(f"/team-plans/{plan['id']}/create", {"version": plan["version"]})

    agents = await agents_by_name(demo)
    # Who gets a report becomes a lead.
    assert agents["Accounts Agent"]["level"] == "lead"
    assert agents["Bills Agent"]["managerId"] == agents["Accounts Agent"]["id"]


async def test_who_reports_to_a_lead_the_person_left_out_works_alone(
    demo: Member, app: FastAPI, settings: Settings
) -> None:
    plan = await a_plan(demo, app, settings, TEAM)
    proposal = plan["proposal"]
    proposal["agents"][0]["include"] = False
    changed = await demo.patch(f"/team-plans/{plan['id']}", {"version": plan["version"], "proposal": proposal})
    await demo.post(f"/team-plans/{plan['id']}/create", {"version": changed["version"]})

    assert (await agents_by_name(demo))["Bills Agent"]["managerId"] is None
    assert not await is_on(demo)


async def test_a_team_whose_chart_cannot_be_is_not_kept(demo: Member, app: FastAPI, settings: Settings) -> None:
    unknown = TEAM | {"agents": [planned("Bills Agent", reports_to="Finance Director")]}
    circle = TEAM | {
        "agents": [planned("One Agent", reports_to="Two Agent"), planned("Two Agent", reports_to="One Agent")]
    }
    script = Scripted(asks(("propose_team", unknown)), asks(("propose_team", circle)), says("I could not."))
    model = answer_with(app, settings, script)

    _, messages = await design(demo, app, "Propose a team with a lead.")

    assert messages[-1]["planId"] is None
    assert "neither in this team nor an agent of the company" in results(model.asked[1])[0]
    assert "would report to itself" in results(model.asked[2])[-1]
