"""The audit log: every saved action is in it with who, when, from where and what they saw; nobody can
change it through the application; and a change made behind its back is found."""

import asyncio
import csv
import io
import json
from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import DBAPIError

from opsdesk_api.core.db import Database
from opsdesk_api.modules.audit.service import safe_cell
from opsdesk_api.modules.identity.enums import Role

from .conftest import V1, Member, add_member
from .engine import Engine, running_engine
from .test_approval_gate import books_agent
from .test_engine_runs import approvals_of, careful_agent, new_task
from .test_live import waiting_approval
from .test_workspace_writes import ACTION

pytestmark = pytest.mark.usefixtures("clean_database")


async def entries(member: Member, **only: Any) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = (await member.get("/audit", limit=100, **only))["items"]
    return found


async def switch_digest(member: Member, on: bool) -> None:
    settings = await member.get("/settings")
    await member.patch("/settings", {"version": settings["version"], "notifications": {"dailyDigest": on}})


async def test_a_saved_action_is_written_down_with_who_did_it_and_what_changed(demo: Member) -> None:
    await switch_digest(demo, False)
    await switch_digest(demo, True)

    second, first = await entries(demo)

    assert (first["seq"], second["seq"]) == (1, 2)
    assert first | {"id": "", "at": "", "actorId": "", "entityId": "", "hash": ""} == {
        "id": "",
        "seq": 1,
        "at": "",
        "actorKind": "user",
        "actorId": "",
        "actorName": "Asha",
        "actorEmail": "asha@example.com",
        "action": "settings.updated",
        "summary": "Asha changed the workspace settings",
        "outcome": "info",
        "entityId": "",
        "taskId": None,
        "agentId": None,
        "data": {"notifications.dailyDigest": {"before": True, "after": False}},
        "ip": "127.0.0.1",
        "userAgent": first["userAgent"],
        "hash": "",
    }
    assert first["userAgent"].startswith("python-httpx/")
    assert second["data"] == {"notifications.dailyDigest": {"before": False, "after": True}}
    assert len(first["hash"]) == 64
    assert first["hash"] != second["hash"]
    assert await demo.get("/audit/check") == {"entries": 2, "brokenAt": None}


async def test_a_decision_is_kept_with_what_the_person_was_shown(demo: Member) -> None:
    approval = await waiting_approval(demo)
    body = {"decision": "rejected", "comment": "  The vendor is wrong.  "}

    await demo.post(f"/approvals/{approval['id']}/decision", body)

    [entry] = await entries(demo, action="approval")
    assert (entry["action"], entry["outcome"], entry["taskId"]) == ("approval.decided", "failure", approval["taskId"])
    assert entry["entityId"] == approval["id"]
    task = await demo.get(f"/tasks/{approval['taskId']}")
    assert entry["summary"] == f"Asha rejected “{task['title']}”"
    assert entry["data"]["decision"] == "rejected"
    assert entry["data"]["comment"] == "The vendor is wrong."
    assert entry["data"]["request"] == {
        "ref": approval["ref"],
        "action": approval["action"],
        "reasons": approval["reasons"],
        "amountMinor": approval["amountMinor"],
        "kind": approval["kind"],
        "counterparty": approval["counterparty"],
        "approver": approval["approver"],
        "needed": approval["needed"],
    }
    assert entry["data"]["task"]["ref"] == task["ref"]
    assert entry["data"]["task"]["title"] == task["title"]


async def test_what_an_agent_does_is_written_down_under_its_name(demo: Member, app_db: Database, dsn: str) -> None:
    async with running_engine(app_db, dsn) as engine:
        agent = await careful_agent(demo)
        task_id = await new_task(demo, agent)
        await engine.until(demo, task_id, "waiting_approval")
    [request] = await approvals_of(demo, task_id)

    [asked] = await entries(demo, action="approval.requested", taskId=task_id)

    assert (asked["actorKind"], asked["actorName"], asked["actorId"], asked["actorEmail"]) == (
        "agent",
        "Careful Agent",
        None,
        None,
    )
    assert (asked["ip"], asked["userAgent"], asked["agentId"]) == (None, None, agent["id"])
    assert asked["data"]["request"]["ref"] == request["ref"]
    assert asked["data"]["request"]["reasons"] == ["Careful Agent's workflow asks for a person here."]
    # Everything about the task, by whoever did it.
    about = await entries(demo, taskId=task_id)
    assert {entry["actorKind"] for entry in about} == {"user", "agent"}
    assert about[-1]["action"] == "task.created"
    assert (await demo.get("/audit/check"))["brokenAt"] is None


async def test_the_log_is_filtered_and_read_in_pages(demo: Member, admin_db: Database) -> None:
    await add_member(admin_db, demo.company_id, "ravi@example.com", Role.ADMIN)
    ravi = demo.as_("ravi")
    await switch_digest(demo, False)
    approval = await waiting_approval(demo)
    await ravi.post(f"/approvals/{approval['id']}/decision", {"decision": "approved"})
    await switch_digest(ravi, True)

    everything = await entries(demo)
    assert [entry["seq"] for entry in everything] == [3, 2, 1]
    assert [entry["actorName"] for entry in everything] == ["Ravi", "Ravi", "Asha"]
    people = await demo.get("/audit/actors")
    assert [person["name"] for person in people] == ["Asha", "Ravi"]
    ravi_id = next(person["id"] for person in people if person["name"] == "Ravi")

    assert [entry["seq"] for entry in await entries(demo, actor=ravi_id)] == [3, 2]
    assert [entry["seq"] for entry in await entries(demo, action="settings")] == [3, 1]
    assert [entry["seq"] for entry in await entries(demo, action="settings.updated", actor=ravi_id)] == [3]
    assert [entry["seq"] for entry in await entries(demo, action="approval.decided")] == [2]
    assert await entries(demo, action="approval.deci") == []  # a family or an action, not a part of a word
    assert [entry["seq"] for entry in await entries(demo, taskId=approval["taskId"])] == [2]
    assert [entry["seq"] for entry in await entries(demo, q="ravi approved")] == [2]
    assert [entry["seq"] for entry in await entries(demo, q="100%")] == []
    middle = everything[1]["at"]
    assert [entry["seq"] for entry in await entries(demo, **{"from": middle})] == [3, 2]
    assert [entry["seq"] for entry in await entries(demo, to=middle)] == [1]

    pages = await demo.all_pages("/audit", 2)
    assert [[entry["seq"] for entry in page] for page in pages] == [[3, 2], [1]]
    refused = await demo.get("/audit", cursor="older", expect=400)
    assert refused["type"] == "/problems/invalid-cursor"
    # An admin reads the log too.
    assert len(await entries(ravi)) == 3


async def test_only_admins_and_owners_read_the_log_and_only_their_own_company(
    demo: Member, acme: Member, admin_db: Database
) -> None:
    await add_member(admin_db, demo.company_id, "omar@example.com", Role.MANAGER)
    await switch_digest(demo, False)
    omar = demo.as_("omar")

    for path in ("/audit", "/audit/actors", "/audit/check", "/audit/export"):
        refused = await omar.get(path, expect=403)
        assert refused["permission"] == "audit.read", path
    assert "audit.read" not in (await omar.get("/me"))["memberships"][0]["permissions"]
    assert "audit.read" in (await demo.get("/me"))["memberships"][0]["permissions"]

    assert await entries(acme) == []
    assert await acme.get("/audit/check") == {"entries": 0, "brokenAt": None}
    assert await entries(acme, actor=(await demo.get("/audit/actors"))[0]["id"]) == []


async def test_the_application_can_add_to_the_log_and_nothing_else(demo: Member, app_db: Database) -> None:
    await switch_digest(demo, False)

    for change in (
        "UPDATE audit_log SET summary = 'Nothing happened'",
        "DELETE FROM audit_log",
        "TRUNCATE audit_log",
    ):
        with pytest.raises(DBAPIError, match="permission denied"):
            async with app_db.acting_for(demo.company_id) as session:
                await session.execute(sa.text(change))

    [entry] = await entries(demo)
    assert entry["summary"] == "Asha changed the workspace settings"


@pytest.mark.parametrize(
    ("tamper", "entries_that_hold", "broken_at"),
    [
        ("UPDATE audit_log SET summary = 'Asha did nothing' WHERE seq = 2", 1, 2),
        ("UPDATE audit_log SET data = '{}' WHERE seq = 1", 0, 1),
        ("UPDATE audit_log SET actor_name = 'Somebody' WHERE seq = 3", 2, 3),
        ("UPDATE audit_log SET at = at - interval '1 day' WHERE seq = 2", 1, 2),
        ("UPDATE audit_log SET ip = '10.0.0.9' WHERE seq = 3", 2, 3),
        # An entry taken out: the next one no longer follows.
        ("DELETE FROM audit_log WHERE seq = 2", 1, 2),
        ("DELETE FROM audit_log WHERE seq = 1", 0, 1),
        # One taken out and the rest renumbered: the hashes do not fit. One at a time, because the database
        # checks that numbers are unique row by row, in whatever order it finds the rows.
        (
            "DELETE FROM audit_log WHERE seq = 1; UPDATE audit_log SET seq = 1 WHERE seq = 2; "
            "UPDATE audit_log SET seq = 2 WHERE seq = 3",
            0,
            1,
        ),
        # A changed entry with a hash made up for it: the next entry was sealed over the old one.
        ("UPDATE audit_log SET summary = 'x', hash = repeat('a', 64) WHERE seq = 2", 1, 2),
    ],
)
async def test_a_change_behind_the_logs_back_is_found(
    demo: Member, admin_db: Database, tamper: str, entries_that_hold: int, broken_at: int
) -> None:
    for on in (False, True, False):
        await switch_digest(demo, on)
    assert await demo.get("/audit/check") == {"entries": 3, "brokenAt": None}

    # The database's owner can do what the application cannot.
    async with admin_db.session() as session:
        for statement in tamper.split("; "):
            await session.execute(sa.text(statement))

    assert await demo.get("/audit/check") == {"entries": entries_that_hold, "brokenAt": broken_at}


async def test_entries_written_at_the_same_moment_are_numbered_one_after_the_other(demo: Member) -> None:
    settings = await demo.get("/settings")
    rule = {"version": settings["version"], "label": "A rule"}
    # Only one of these is saved (the others come from an old copy), and each task is its own entry.
    agents = await demo.get("/agents")
    made = await asyncio.gather(
        *(
            demo.post("/tasks", {"title": f"Task {number}", "agentId": agents[0]["id"]}, expect=201)
            for number in range(8)
        ),
        demo.post("/settings/approval-rules", rule, expect=201),
    )

    assert len(made) == 9
    numbers = sorted(entry["seq"] for entry in await entries(demo))
    assert numbers == list(range(1, 10))
    assert await demo.get("/audit/check") == {"entries": 9, "brokenAt": None}


async def export(member: Member, **params: Any) -> tuple[str, str, str]:
    response = await member.client.get(f"{V1}/audit/export", headers=member.headers, params=params)
    assert response.status_code == 200, response.text
    return response.text, response.headers["content-type"], response.headers["content-disposition"]


async def test_the_log_is_exported_as_a_spreadsheet_or_for_a_program(demo: Member) -> None:
    await switch_digest(demo, False)
    await switch_digest(demo, True)

    text, kind, name = await export(demo)

    assert kind == "text/csv; charset=utf-8"
    assert name.endswith('.csv"')
    head, *rows = list(csv.reader(io.StringIO(text)))
    assert head[:7] == ["seq", "at", "actor", "actorEmail", "actorKind", "action", "summary"]
    # Exporting is itself in the log, first of all, so the file holds that line too.
    assert [(row[0], row[2], row[5]) for row in rows] == [
        ("3", "Asha", "audit.exported"),
        ("2", "Asha", "settings.updated"),
        ("1", "Asha", "settings.updated"),
    ]
    assert json.loads(rows[2][head.index("data")]) == {"notifications.dailyDigest": {"after": False, "before": True}}

    lines, kind, name = await export(demo, format="json", action="audit.exported")
    assert kind.startswith("application/x-ndjson")
    assert name.endswith('.jsonl"')
    this, only = [json.loads(line) for line in lines.splitlines()]
    assert (this["seq"], this["data"]) == (4, {"format": "json"})
    assert (only["seq"], only["action"], only["summary"], only["data"]) == (
        3,
        "audit.exported",
        "Asha exported the audit log",
        {"format": "csv"},
    )
    assert only["hash"] == (await entries(demo, action="audit.exported"))[-1]["hash"]
    assert name.startswith('attachment; filename="opsdesk-audit-')
    # Nothing chosen: the headings alone.
    nothing, _, _ = await export(demo, q="no such words")
    assert nothing.strip().split(",")[0] == "seq"
    assert len(nothing.strip().splitlines()) == 1
    assert (await demo.get("/audit/check"))["brokenAt"] is None


def test_a_cell_of_the_export_is_never_a_formula() -> None:
    assert safe_cell('=HYPERLINK("http://evil.example")') == '\'=HYPERLINK("http://evil.example")'
    assert safe_cell("+91 98765") == "'+91 98765"
    assert safe_cell("-5") == "'-5"
    assert safe_cell("@name") == "'@name"
    assert safe_cell("Asha approved “=1+1”") == "Asha approved “=1+1”"
    assert safe_cell(None) == ""
    assert safe_cell(7) == "7"
    assert safe_cell({"b": 1, "a": "é"}) == '{"a": "é", "b": 1}'


async def test_a_request_passed_up_is_in_the_log(demo: Member, app_db: Database, dsn: str) -> None:
    approval = {"id": "ok", "kind": "approval", "title": "Sign off", "config": {"timeout": "Pass it up after 1 day"}}
    engine: Engine
    async with running_engine(app_db, dsn) as engine:
        task_id = await new_task(demo, await books_agent(demo, "autonomous", approval, ACTION))
        await engine.until(demo, task_id, "waiting_approval")
        await engine.task(demo, task_id, lambda task: "Nobody answered" in task["events"][-1]["message"], hours=25)

    [passed] = await entries(demo, action="approval.escalated")
    assert passed["summary"].endswith("waited 1 day for approval: the request now needs an admin or the owner")
    assert (passed["data"]["before"], passed["data"]["after"]) == ("manager", "admin")
    assert passed["actorKind"] == "agent"


async def test_changes_to_the_team_and_to_an_agent_keep_what_was_before(demo: Member, admin_db: Database) -> None:
    ravi = await add_member(admin_db, demo.company_id, "ravi@example.com", Role.MANAGER)
    accounts = next(agent for agent in await demo.get("/agents") if agent["name"] == "Accounts Agent")

    await demo.patch(f"/members/{ravi.id}", {"role": "admin"})
    await demo.post("/invitations", {"email": "meera@example.com", "role": "viewer"}, expect=201)
    await demo.delete(f"/members/{ravi.id}")
    await demo.patch(f"/agents/{accounts['id']}", {"version": accounts["version"], "approvalPolicy": "autonomous"})

    policy, removed, invited, role = await entries(demo)
    assert role["action"] == "member.updated"
    assert role["summary"].startswith("Asha made ")
    assert role["summary"].endswith(" an admin")
    assert role["data"] == {"member": "ravi@example.com", "before": "manager", "after": "admin"}
    # The feed every member reads does not name the address. The log, which admins read, does.
    assert (invited["action"], invited["summary"]) == ("invitation.created", "Asha invited someone as a viewer")
    assert invited["data"] == {"email": "meera@example.com", "role": "viewer"}
    assert (removed["action"], removed["data"]) == ("member.removed", {"member": "ravi@example.com", "role": "admin"})
    assert (policy["action"], policy["summary"]) == ("agent.updated", "Asha changed Accounts Agent's settings")
    assert policy["data"] == {"approvalPolicy": {"before": "selected", "after": "autonomous"}}
    assert policy["agentId"] == accounts["id"]
