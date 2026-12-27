"""Skills: guides a company writes for a kind of work, and how an agent opens one."""

from typing import Any

import pytest
from fastapi import FastAPI

from opsdesk_api.core.config import Settings
from opsdesk_api.core.db import Database
from opsdesk_api.modules.identity.enums import Role
from opsdesk_api.modules.skills.schemas import SkillCreate
from opsdesk_api.modules.skills.service import MAX_SKILLS

from .ai import Scripted, asks, did, says
from .conftest import Member, add_member
from .test_agent_settings import change, made
from .test_ai_agent import desk  # noqa: F401 (the fixture)
from .test_chats import answer_with, ask

pytestmark = pytest.mark.usefixtures("clean_database")

GUIDE = "1. Look up the vendor.\n2. Compare the GSTIN with the last invoice."
CHECKING = {"name": "Checking an invoice", "description": "When an invoice has to be checked.", "body": GUIDE}


async def skill(member: Member, **values: Any) -> dict[str, Any]:
    found: dict[str, Any] = await member.post("/skills", CHECKING | values, expect=201)
    return found


# Writing them


async def test_a_skill_is_written_changed_and_removed(demo: Member) -> None:
    created = await skill(demo)
    assert (created["name"], created["body"], created["agentIds"]) == ("Checking an invoice", GUIDE, [])

    # The list says how long each guide is, and only one skill's own page carries it.
    [listed] = (await demo.get("/skills"))["items"]
    assert (listed["name"], listed["length"], "body" in listed) == ("Checking an invoice", len(GUIDE), False)
    assert (await demo.get(f"/skills/{created['id']}"))["body"] == GUIDE

    path = f"/skills/{created['id']}"
    changed = await demo.patch(path, {"version": created["version"], "body": "1. Ask Meera."})
    assert (changed["name"], changed["body"]) == ("Checking an invoice", "1. Ask Meera.")
    stale = await demo.patch(path, {"version": created["version"], "name": "Checks"}, expect=409)
    assert stale["type"] == "/problems/stale-version"

    await demo.delete(path)
    assert (await demo.get("/skills"))["items"] == []
    await demo.get(path, expect=404)


async def test_a_name_belongs_to_one_skill(demo: Member, acme: Member) -> None:
    first = await skill(demo)
    refused = await demo.post("/skills", CHECKING | {"name": "checking  an INVOICE"}, expect=422)
    assert "already called" in str(refused)
    # Its own name in other letters is no other skill's.
    await demo.patch(f"/skills/{first['id']}", {"version": first["version"], "name": "Checking an Invoice"})
    # Another company's skills are its own: neither seen nor in the way.
    assert (await acme.get("/skills"))["items"] == []
    await skill(acme)
    await acme.get(f"/skills/{first['id']}", expect=404)


async def test_who_may_write_a_skill(demo: Member, admin_db: Database) -> None:
    created = await skill(demo)
    await add_member(admin_db, demo.company_id, "vera@example.com", Role.VIEWER)
    vera = demo.as_("vera")

    assert len((await vera.get("/skills"))["items"]) == 1
    await vera.post("/skills", CHECKING | {"name": "Mine"}, expect=403)
    await vera.patch(f"/skills/{created['id']}", {"version": created["version"], "name": "Mine"}, expect=403)
    await vera.delete(f"/skills/{created['id']}", expect=403)


def test_what_a_skill_must_say() -> None:
    fields = SkillCreate.model_json_schema()["properties"]
    assert {name for name, field in fields.items() if field.get("minLength")} == {"name", "description", "body"}
    assert MAX_SKILLS == 100


# Giving them to agents


async def test_an_agent_is_given_skills_of_its_company(demo: Member, acme: Member) -> None:
    ours, theirs = await skill(demo), await skill(acme)
    agent = await made(demo, skills=[ours["id"]])
    assert agent["skills"] == [ours["id"]]
    assert (await demo.get("/skills"))["items"][0]["agentIds"] == [agent["id"]]

    refused = await change(demo, agent, expect=422, skills=[theirs["id"]])
    assert "not here any more" in str(refused)
    assert (await change(demo, agent, name="Checker"))["skills"] == [ours["id"]]  # not sent: not changed

    # A skill that is removed is gone from its agents.
    await demo.delete(f"/skills/{ours['id']}")
    assert (await demo.get(f"/agents/{agent['id']}"))["skills"] == []


async def test_an_agent_opens_a_skill_in_a_task(desk: Any, demo: Member) -> None:  # noqa: F811
    created = await skill(demo)
    agent = await made(demo, name="Checker", skills=[created["id"]])
    at = await desk(
        asks(("open_skill", {"name": "checking an invoice"}), ("open_skill", {"name": "Paying"})),
        did("Checked."),
        agent=agent["name"],
    )

    await at.act()

    # The prompt says what the skill is for. The guide itself comes when the agent opens it, and as the company's
    # own instruction, unlike what other tools bring.
    first = at.model.asked[0]
    assert "- Checking an invoice: When an invoice has to be checked." in first.system
    assert "Compare the GSTIN" not in first.system
    opened, missing = at.asked.turns[-1].results
    assert opened.text == f"<company_skill>\nThe skill “Checking an invoice”:\n{GUIDE}\n</company_skill>"
    assert "You have no skill called “Paying”. Yours are: “Checking an invoice”." in missing.text
    # People see on the task which guide it went by.
    task = await demo.get(f"/tasks/{at.task_id}")
    assert "Checker opened the skill “Checking an invoice”" in [event["message"] for event in task["events"]]


async def test_an_agent_without_skills_has_no_tool_for_them(desk: Any, demo: Member) -> None:  # noqa: F811
    await skill(demo)
    at = await desk(did())

    await at.act()

    assert "open_skill" not in {tool.name for tool in at.asked.tools}
    assert "Your skills" not in at.asked.system


async def test_an_agent_opens_a_skill_in_a_chat(demo: Member, app: FastAPI, settings: Settings) -> None:
    created = await skill(demo)
    agent = await made(demo, name="Checker", skills=[created["id"]])
    script = Scripted(asks(("open_skill", {"name": "Checking an invoice"})), says("I compare the GSTIN."))
    model = answer_with(app, settings, script)

    _, (_, answer) = await ask(demo, app, "How do you check an invoice?", agent)

    assert answer["text"] == "I compare the GSTIN."
    assert "Compare the GSTIN" in model.asked[1].turns[-1].results[0].text
