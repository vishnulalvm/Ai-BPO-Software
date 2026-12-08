"""Saving actions on tasks, approvals and repeating tasks, called over HTTP as signed-in members."""

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa

from opsdesk_api.core.db import Database, utcnow
from opsdesk_api.models import Agent, Company, Schedule, Task
from opsdesk_api.modules.agents.models import Workflow
from opsdesk_api.modules.identity.enums import Role
from opsdesk_api.modules.system.models import IdempotencyKey, OutboxEvent
from opsdesk_api.modules.tasks.enums import StepState, TaskStatus
from opsdesk_api.modules.tasks.models import TaskStep
from opsdesk_api.modules.tasks.service import workflow_note, workflow_route

from .conftest import Member, add_member
from .factories import make_agent, make_approval, make_task

pytestmark = pytest.mark.usefixtures("clean_database")


async def task_by_ref(member: Member, ref: str) -> dict[str, Any]:
    page = await member.get("/tasks", q=ref)
    task: dict[str, Any] = await member.get(f"/tasks/{page['items'][0]['id']}")
    return task


async def agent_named(member: Member, name: str) -> dict[str, Any]:
    return next(agent for agent in await member.get("/agents") if agent["name"] == name)


async def messages(member: Member) -> list[str]:
    return [event["message"] for event in (await member.get("/activity"))["items"]]


def states(task: dict[str, Any]) -> list[str]:
    return [step["state"] for step in task["steps"]]


def log(task: dict[str, Any]) -> list[str]:
    return [event["message"] for event in task["events"]]


@pytest.fixture
async def vera(demo: Member, admin_db: Database) -> Member:
    """A viewer in the demo company: may read everything and change nothing."""
    await add_member(admin_db, demo.company_id, "vera@example.com", Role.VIEWER)
    return demo.as_("vera")


# Creating


async def test_a_new_task_is_queued_with_the_next_reference(demo: Member) -> None:
    accounts = await agent_named(demo, "Accounts Agent")
    body = {"title": "  Reconcile the bank statement  ", "agentId": accounts["id"], "priority": "high"}

    task = await demo.post("/tasks", body, expect=201)

    assert task["ref"] == "ACC-7843"  # the demo data ends at ACC-7842
    assert task["title"] == "Reconcile the bank statement"
    assert (task["status"], task["priority"], task["progress"]) == ("queued", "high", 0)
    assert task["description"] == "Added from the workspace."
    assert task["source"] == {"document": "Typed request", "channel": "Workspace"}
    assert [step["label"] for step in task["steps"]] == ["Read the request", "Do the work", "Report the result"]
    assert states(task) == ["pending", "pending", "pending"]
    assert log(task) == ["Task created by Asha"]
    assert (await demo.post("/tasks", body, expect=201))["ref"] == "ACC-7844"

    assert await demo.get(f"/tasks/{task['id']}") == task
    assert "Task added: “Reconcile the bank statement”" in await messages(demo)


async def test_the_first_reference_for_a_prefix_is_1001(acme: Member, admin_db: Database) -> None:
    async with admin_db.session() as session:
        company = await session.get_one(Company, acme.company_id)
        agent = await make_agent(session, company, task_prefix="OPS")

    task = await acme.post("/tasks", {"title": "Count the stock", "agentId": str(agent.id)}, expect=201)

    assert task["ref"] == "OPS-1001"


async def test_tasks_created_at_the_same_moment_get_different_references(demo: Member) -> None:
    accounts = await agent_named(demo, "Accounts Agent")
    body = {"title": "Post the invoice", "agentId": accounts["id"]}

    tasks = await asyncio.gather(*(demo.post("/tasks", body, expect=201) for _ in range(6)))

    assert sorted(task["ref"] for task in tasks) == [f"ACC-{number}" for number in range(7843, 7849)]


async def test_a_task_keeps_the_names_of_its_files_and_its_chain(demo: Member) -> None:
    accounts, purchase, sales = [
        await agent_named(demo, name) for name in ("Accounts Agent", "Purchase Agent", "Sales Operations Agent")
    ]
    body = {
        "title": "Pay the vendor",
        "description": "Invoice attached.",
        "agentId": accounts["id"],
        # The first agent and a repeat are dropped from the chain.
        "route": [purchase["id"], accounts["id"], sales["id"], purchase["id"]],
        "documents": ["invoice-204.pdf", "po-88.pdf"],
    }

    task = await demo.post("/tasks", body, expect=201)

    assert task["route"] == [purchase["id"], sales["id"]]
    assert task["source"]["document"] == "invoice-204.pdf, po-88.pdf"
    assert task["description"] == "Invoice attached."


async def test_with_no_chain_the_agents_workflow_says_who_comes_next(acme: Member, admin_db: Database) -> None:
    async with admin_db.session() as session:
        company = await session.get_one(Company, acme.company_id)
        first = await make_agent(session, company, "Accounts Agent")
        second = await make_agent(session, company, "Purchase Agent", task_prefix="PUR")
        off = await make_agent(session, company, "Dispatch Agent", task_prefix="DSP", enabled=False)
        graph = {
            "nodes": [
                {"id": "t", "kind": "trigger", "x": 0, "y": 0},
                {"id": "late", "kind": "handoff", "x": 900, "y": 0, "config": {"agent": str(off.id)}},
                {
                    "id": "next",
                    "kind": "handoff",
                    "x": 400,
                    "y": 0,
                    "config": {"agent": str(second.id), "note": " Pay "},
                },
            ],
            "edges": [],
        }
        session.add(Workflow(company_id=company.id, agent_id=first.id, version=1, graph=graph))

    task = await acme.post("/tasks", {"title": "Post the invoice", "agentId": str(first.id)}, expect=201)

    assert task["route"] == [str(second.id)]  # the agent that is switched off is left out


def test_a_workflow_route_reads_handoff_nodes_left_to_right() -> None:
    me, a, b, visited = uuid4(), uuid4(), uuid4(), uuid4()
    nodes = [
        {"id": "1", "kind": "handoff", "x": 300, "config": {"agent": str(b), "note": ""}},
        {"id": "2", "kind": "handoff", "x": 100, "config": {"agent": str(a), "note": " Check stock "}},
        {"id": "3", "kind": "handoff", "x": 200, "config": {"agent": str(me)}},  # itself
        {"id": "4", "kind": "handoff", "x": 250, "config": {"agent": "not an id"}},
        {"id": "5", "kind": "handoff", "x": 260, "config": {"agent": str(visited)}},
        {"id": "6", "kind": "handoff", "x": 270},  # nobody chosen yet
        {"id": "7", "kind": "action", "x": 0, "config": {"agent": str(uuid4())}},
        {"id": "8", "kind": "handoff", "x": 400, "config": {"agent": str(a)}},  # a second time
    ]
    graph = {"nodes": nodes}

    assert workflow_route(graph, me, {me, a, b, visited}, {visited}) == [a, b]
    assert workflow_route(graph, me, {a}, set()) == [a]  # only agents that are switched on
    assert workflow_route(None, me, {a}, set()) == []
    assert workflow_note(graph, a) == "Check stock"
    assert workflow_note(graph, b) is None
    assert workflow_note(None, a) is None


@pytest.mark.parametrize(
    ("change", "field"),
    [
        ({"title": "   "}, "title"),
        ({"title": "x" * 201}, "title"),
        ({"priority": "soon"}, "priority"),
        ({"agentId": "accounts"}, "agentId"),
        ({"colour": "red"}, "colour"),  # a field the API does not know
        ({"route": ["nobody"]}, "route"),
    ],
)
async def test_a_task_that_breaks_a_rule_is_not_created(demo: Member, change: dict[str, Any], field: str) -> None:
    accounts = await agent_named(demo, "Accounts Agent")

    problem = await demo.post("/tasks", {"title": "Pay rent", "agentId": accounts["id"]} | change, expect=422)

    assert problem["type"] == "/problems/validation-error"
    assert field in problem["errors"][0]["loc"]


async def test_a_task_needs_an_agent_that_exists_and_is_switched_on(demo: Member, admin_db: Database) -> None:
    accounts, purchase = await agent_named(demo, "Accounts Agent"), await agent_named(demo, "Purchase Agent")
    async with admin_db.session() as session:
        await session.execute(sa.update(Agent).where(Agent.id == UUID(purchase["id"])).values(enabled=False))

    unknown = await demo.post("/tasks", {"title": "Pay rent", "agentId": str(uuid4())}, expect=422)
    off = await demo.post("/tasks", {"title": "Pay rent", "agentId": purchase["id"]}, expect=422)
    chain = await demo.post(
        "/tasks", {"title": "Pay rent", "agentId": accounts["id"], "route": [purchase["id"]]}, expect=422
    )

    assert (unknown["type"], unknown["field"]) == ("/problems/invalid", "agentId")
    assert off["detail"] == "Purchase Agent is switched off. Switch it on, or pick another agent."
    assert chain["field"] == "route"


# Pause, resume, retry, cancel


async def test_pause_then_resume(demo: Member) -> None:
    task = await task_by_ref(demo, "ACC-7842")  # running

    paused = (await demo.post(f"/tasks/{task['id']}/actions", {"action": "pause"}))["task"]
    resumed = await demo.post(f"/tasks/{task['id']}/actions", {"action": "resume"})

    assert (paused["status"], paused["etaMinutes"]) == ("paused", None)
    assert log(paused)[-1] == "Paused by Asha"
    assert (resumed["task"]["status"], resumed["task"]["etaMinutes"]) == ("running", 8)
    assert resumed["approvals"] == []
    assert log(resumed["task"])[-2:] == ["Paused by Asha", "Resumed by Asha"]
    assert states(resumed["task"]) == states(task)
    assert resumed["task"]["updatedAt"] > task["updatedAt"]
    assert f"Paused by Asha: “{task['title']}”" in await messages(demo)


async def test_retry_starts_the_failed_step_again(demo: Member) -> None:
    task = await task_by_ref(demo, "SUP-2207")  # failed
    assert task["failure"] is not None
    assert task["finishedAt"] is not None

    retried = (await demo.post(f"/tasks/{task['id']}/actions", {"action": "retry"}))["task"]

    assert (retried["status"], retried["failure"], retried["finishedAt"]) == ("running", None, None)
    assert states(retried) == ["done", "current", "pending", "pending"]
    assert retried["steps"][1]["detail"] == "Retrying"
    assert log(retried)[-1] == "Retry started by Asha"


async def test_cancel_finishes_the_task(demo: Member) -> None:
    task = await task_by_ref(demo, "ACC-7831")  # queued

    change = await demo.post(f"/tasks/{task['id']}/actions", {"action": "cancel"})

    assert change["task"]["status"] == "cancelled"
    assert change["task"]["finishedAt"] is not None
    assert change["approvals"] == []


async def test_cancelling_a_task_that_waits_for_approval_closes_the_request(demo: Member) -> None:
    task = await task_by_ref(demo, "ACC-7836")

    change = await demo.post(f"/tasks/{task['id']}/actions", {"action": "cancel"})

    [approval] = change["approvals"]
    assert (approval["ref"], approval["status"]) == ("APR-311", "rejected")
    assert approval["comment"] == "The task was cancelled by Asha."
    assert approval["decidedAt"] is not None
    pending = await demo.get("/approvals", status="pending")
    assert "APR-311" not in [item["ref"] for item in pending["items"]]
    # Nothing is left to decide.
    problem = await demo.post(f"/approvals/{approval['id']}/decision", {"decision": "approved"}, expect=409)
    assert problem["type"] == "/problems/already-decided"


@pytest.mark.parametrize(
    ("ref", "action", "detail"),
    [
        ("ACC-7831", "pause", "This task is queued, so it cannot be paused."),
        ("ACC-7842", "resume", "This task is running, so it cannot be resumed."),
        ("ACC-7842", "retry", "This task is running, so it cannot be retried."),
        ("SAL-3302", "cancel", "This task is completed, so it cannot be cancelled."),
        ("ACC-7836", "pause", "This task is waiting for approval, so it cannot be paused."),
    ],
)
async def test_an_action_the_status_does_not_allow_is_refused(demo: Member, ref: str, action: str, detail: str) -> None:
    task = await task_by_ref(demo, ref)

    problem = await demo.post(f"/tasks/{task['id']}/actions", {"action": action}, expect=409)

    assert (problem["type"], problem["detail"]) == ("/problems/illegal-transition", detail)
    assert (problem["taskStatus"], problem["command"], problem["status"]) == (task["status"], action, 409)
    assert await demo.get(f"/tasks/{task['id']}") == task  # nothing was written


async def test_only_the_four_actions_for_people_are_accepted(demo: Member) -> None:
    task = await task_by_ref(demo, "ACC-7842")

    for action in ("complete", "approve", "start", "delete"):
        await demo.post(f"/tasks/{task['id']}/actions", {"action": action}, expect=422)


# Priority and handoff


async def test_changing_the_priority_is_logged_once(demo: Member) -> None:
    task = await task_by_ref(demo, "ACC-7842")
    assert task["priority"] != "urgent"

    changed = await demo.patch(f"/tasks/{task['id']}", {"priority": "urgent"})
    again = await demo.patch(f"/tasks/{task['id']}", {"priority": "urgent"})

    assert changed["priority"] == "urgent"
    assert log(changed)[-1] == "Priority set to Urgent by Asha"
    assert log(again) == log(changed)  # the same priority is not a change
    await demo.patch(f"/tasks/{task['id']}", {"status": "completed"}, expect=422)


async def test_handing_off_starts_the_task_again_with_the_new_agent(demo: Member) -> None:
    task = await task_by_ref(demo, "SUP-2207")  # failed, with the support agent
    purchase = await agent_named(demo, "Purchase Agent")

    moved = await demo.post(
        f"/tasks/{task['id']}/handoff", {"toAgentId": purchase["id"], "note": "  Vendor must reship.  "}
    )

    assert (moved["agentId"], moved["status"], moved["progress"]) == (purchase["id"], "queued", 0)
    assert (moved["failure"], moved["finishedAt"], moved["etaMinutes"]) == (None, None, None)
    assert [step["label"] for step in moved["steps"]] == [
        "Read the handover from Customer Support Agent",
        "Do the work",
        "Report the result",
    ]
    assert states(moved) == ["pending", "pending", "pending"]
    [handoff] = moved["handoffs"]
    assert (handoff["fromAgentId"], handoff["toAgentId"]) == (task["agentId"], purchase["id"])
    assert (handoff["by"], handoff["note"]) == ("person", "Vendor must reship.")
    assert log(moved)[-1] == ("Handed off from Customer Support Agent to Purchase Agent by Asha: “Vendor must reship.”")
    assert moved["ref"] == "SUP-2207"  # the reference stays, whoever works on it


async def test_a_handoff_takes_the_agent_out_of_the_planned_chain(demo: Member) -> None:
    accounts, purchase, sales = [
        await agent_named(demo, name) for name in ("Accounts Agent", "Purchase Agent", "Sales Operations Agent")
    ]
    task = await demo.post(
        "/tasks", {"title": "Pay", "agentId": accounts["id"], "route": [purchase["id"], sales["id"]]}, expect=201
    )

    moved = await demo.post(f"/tasks/{task['id']}/handoff", {"toAgentId": purchase["id"]})

    assert moved["route"] == [sales["id"]]
    assert log(moved)[-1] == "Handed off from Accounts Agent to Purchase Agent by Asha"


async def test_handoffs_that_make_no_sense_are_refused(demo: Member, admin_db: Database) -> None:
    waiting, running, done = [await task_by_ref(demo, ref) for ref in ("ACC-7836", "ACC-7842", "SAL-3302")]
    purchase = await agent_named(demo, "Purchase Agent")
    to_purchase = {"toAgentId": purchase["id"]}

    blocked = await demo.post(f"/tasks/{waiting['id']}/handoff", to_purchase, expect=409)
    same = await demo.post(f"/tasks/{running['id']}/handoff", {"toAgentId": running["agentId"]}, expect=422)
    nobody = await demo.post(f"/tasks/{running['id']}/handoff", {"toAgentId": str(uuid4())}, expect=422)
    await demo.post(f"/tasks/{done['id']}/handoff", to_purchase)  # a finished task can be passed on
    await demo.post(f"/tasks/{running['id']}/actions", {"action": "cancel"})
    cancelled = await demo.post(f"/tasks/{running['id']}/handoff", to_purchase, expect=409)

    assert blocked["detail"] == "Approve or reject the pending request before handing this task off."
    assert same["detail"] == "This task is already with that agent. Pick another one."
    assert nobody["field"] == "agentId"
    assert cancelled["detail"] == "This task is cancelled, so it cannot be handed off."


# Who may


WRITES: list[tuple[str, str, dict[str, Any]]] = [
    ("POST", "/tasks", {"title": "Pay rent", "agentId": "{agent}"}),
    ("POST", "/tasks/{task}/actions", {"action": "pause"}),
    ("PATCH", "/tasks/{task}", {"priority": "low"}),
    ("POST", "/tasks/{task}/handoff", {"toAgentId": "{agent}"}),
    ("POST", "/approvals/{approval}/decision", {"decision": "approved"}),
    ("POST", "/schedules", {"title": "Daily", "agentId": "{agent}", "repeat": {"every": "day", "time": "09:00"}}),
]


def fill(value: Any, ids: dict[str, str]) -> Any:
    if isinstance(value, dict):
        return {key: fill(item, ids) for key, item in value.items()}
    return value.format(**ids) if isinstance(value, str) else value


async def demo_ids(member: Member) -> dict[str, str]:
    approvals = await member.get("/approvals", status="pending")
    approval = next(item for item in approvals["items"] if item["ref"] == "APR-312")
    return {
        "agent": (await agent_named(member, "Purchase Agent"))["id"],
        "task": (await task_by_ref(member, "ACC-7842"))["id"],
        "approval": approval["id"],
    }


@pytest.mark.parametrize(("method", "path", "body"), WRITES, ids=[f"{m} {p}" for m, p, _ in WRITES])
async def test_a_viewer_changes_nothing(
    demo: Member, vera: Member, method: str, path: str, body: dict[str, Any]
) -> None:
    ids = await demo_ids(demo)

    problem = await vera.send(method, fill(path, ids), 403, json=fill(body, ids))

    assert problem["type"] == "/problems/forbidden"
    assert problem["permission"].split(".")[0] in ("tasks", "approvals", "schedules")


@pytest.mark.parametrize(("method", "path", "body"), WRITES[1:5], ids=[f"{m} {p}" for m, p, _ in WRITES[1:5]])
async def test_another_companys_rows_do_not_exist(
    demo: Member, acme: Member, method: str, path: str, body: dict[str, Any]
) -> None:
    ids = await demo_ids(demo)

    # Asha owns both companies. Acting in Acme, the demo company's task and approval are not there.
    problem = await acme.send(method, fill(path, ids), 404, json=fill(body, ids))

    assert problem["type"] == "/problems/not-found"


async def test_an_operator_works_on_tasks_but_does_not_decide(demo: Member, admin_db: Database) -> None:
    await add_member(admin_db, demo.company_id, "omar@example.com", Role.OPERATOR)
    omar, ids = demo.as_("omar"), await demo_ids(demo)

    await omar.post(f"/tasks/{ids['task']}/actions", {"action": "pause"})
    problem = await omar.post(f"/approvals/{ids['approval']}/decision", {"decision": "approved"}, expect=403)

    assert problem["permission"] == "approvals.decide"


# Approvals


async def approval_by_ref(member: Member, ref: str) -> dict[str, Any]:
    return next(item for item in (await member.get("/approvals"))["items"] if item["ref"] == ref)


async def test_approving_moves_the_task_to_its_next_step(demo: Member) -> None:
    approval = await approval_by_ref(demo, "APR-311")
    before = await demo.get(f"/tasks/{approval['taskId']}")
    assert states(before) == ["done", "done", "done", "current", "pending"]

    change = await demo.post(
        f"/approvals/{approval['id']}/decision", {"decision": "approved", "comment": " Vendor verified. "}
    )

    task, [decided] = change["task"], change["approvals"]
    assert (decided["status"], decided["comment"]) == ("approved", "Vendor verified.")
    assert decided["decidedAt"] is not None
    assert decided["decidedBy"] is not None
    assert (task["status"], task["progress"], task["etaMinutes"]) == ("running", 80, 3)
    assert states(task) == ["done", "done", "done", "done", "current"]
    assert task["steps"][3]["at"] is not None
    assert log(task)[-1] == "Approved by Asha: “Vendor verified.”"
    assert await approval_by_ref(demo, "APR-311") == decided
    assert f"Asha approved “{task['title']}”" in await messages(demo)


async def test_approving_the_last_step_completes_the_task(acme: Member, admin_db: Database) -> None:
    async with admin_db.session() as session:
        company = await session.get_one(Company, acme.company_id)
        agent = await make_agent(session, company)
        task = await make_task(session, agent, status=TaskStatus.WAITING_APPROVAL, progress=50)
        session.add_all(
            TaskStep(company_id=company.id, task_id=task.id, position=position, label=label, state=state)
            for position, (label, state) in enumerate([("Read", StepState.DONE), ("Post", StepState.CURRENT)])
        )
        approval = await make_approval(session, task)

    change = await acme.post(f"/approvals/{approval.id}/decision", {"decision": "approved"})

    done = change["task"]
    assert (done["status"], done["progress"], done["etaMinutes"]) == ("completed", 100, None)
    assert done["output"] == "Completed after approval."
    assert done["finishedAt"] is not None
    assert states(done) == ["done", "done"]
    assert log(done) == ["Approved by Asha", "Task completed"]
    [agent_now] = await acme.get("/agents")
    assert agent_now["stats"]["completedToday"] == 1


async def test_rejecting_stops_the_task(demo: Member) -> None:
    approval = await approval_by_ref(demo, "APR-313")

    change = await demo.post(f"/approvals/{approval['id']}/decision", {"decision": "rejected"})

    task, [decided] = change["task"], change["approvals"]
    assert (decided["status"], decided["comment"]) == ("rejected", None)
    assert (task["status"], task["etaMinutes"]) == ("rejected", None)
    assert task["finishedAt"] is not None
    assert states(task) == ["done", "done", "done", "failed", "pending"]
    assert task["steps"][3]["detail"] == "Rejected by Asha"
    assert log(task)[-1] == "Rejected by Asha"


async def test_a_request_is_decided_once(demo: Member) -> None:
    approval = await approval_by_ref(demo, "APR-311")
    await demo.post(f"/approvals/{approval['id']}/decision", {"decision": "approved"})

    problem = await demo.post(f"/approvals/{approval['id']}/decision", {"decision": "rejected"}, expect=409)

    assert problem["type"] == "/problems/already-decided"
    assert problem["detail"] == "This request was already approved. Nothing was changed."
    assert problem["approvalStatus"] == "approved"
    assert (await approval_by_ref(demo, "APR-311"))["status"] == "approved"


async def test_two_people_deciding_at_once_make_one_decision(demo: Member, admin_db: Database) -> None:
    await add_member(admin_db, demo.company_id, "mira@example.com", Role.MANAGER)
    approval = await approval_by_ref(demo, "APR-314")
    path = f"/approvals/{approval['id']}/decision"

    replies = await asyncio.gather(
        demo.client.post(f"/api/v1{path}", headers=demo.headers, json={"decision": "approved"}),
        demo.client.post(f"/api/v1{path}", headers=demo.as_("mira").headers, json={"decision": "rejected"}),
    )

    assert sorted(reply.status_code for reply in replies) == [200, 409]
    task = await demo.get(f"/tasks/{approval['taskId']}")
    assert len([line for line in log(task) if line.startswith(("Approved by", "Rejected by"))]) == 1


async def test_a_request_whose_task_moved_on_cannot_be_decided(acme: Member, admin_db: Database) -> None:
    async with admin_db.session() as session:
        company = await session.get_one(Company, acme.company_id)
        task = await make_task(session, await make_agent(session, company), status=TaskStatus.PAUSED)
        approval = await make_approval(session, task)

    problem = await acme.post(f"/approvals/{approval.id}/decision", {"decision": "approved"}, expect=409)

    assert problem["detail"] == "This task is paused, so it cannot be approved."
    [still] = (await acme.get("/approvals"))["items"]
    assert still["status"] == "pending"
    await acme.post(f"/approvals/{uuid4()}/decision", {"decision": "approved"}, expect=404)
    await acme.post(f"/approvals/{approval.id}/decision", {"decision": "maybe"}, expect=422)


# Sending twice


async def test_a_repeated_request_with_the_same_key_does_the_work_once(demo: Member, admin_db: Database) -> None:
    accounts = await agent_named(demo, "Accounts Agent")
    body, key = {"title": "Pay rent", "agentId": accounts["id"]}, str(uuid4())

    first = await demo.client.post("/api/v1/tasks", headers=demo.headers | {"Idempotency-Key": key}, json=body)
    second = await demo.client.post("/api/v1/tasks", headers=demo.headers | {"Idempotency-Key": key}, json=body)

    assert (first.status_code, second.status_code) == (201, 201)
    assert first.json() == second.json()
    assert "Idempotent-Replayed" not in first.headers
    assert second.headers["Idempotent-Replayed"] == "true"
    assert (await messages(demo)).count("Task added: “Pay rent”") == 1
    # Without a key, or with a new one, it is a new task.
    assert (await demo.post("/tasks", body, expect=201, key=str(uuid4())))["ref"] != first.json()["ref"]
    assert (await demo.post("/tasks", body, expect=201))["ref"] != first.json()["ref"]


async def test_a_key_cannot_be_reused_for_a_different_request(demo: Member) -> None:
    accounts = await agent_named(demo, "Accounts Agent")
    key = str(uuid4())
    await demo.post("/tasks", {"title": "Pay rent", "agentId": accounts["id"]}, expect=201, key=key)

    problem = await demo.post("/tasks", {"title": "Pay salaries", "agentId": accounts["id"]}, expect=422, key=key)

    assert problem["type"] == "/problems/invalid"
    assert problem["detail"] == "This Idempotency-Key was already used for a different request. Use a new key."
    await demo.post("/tasks", {"title": "Pay rent", "agentId": accounts["id"]}, expect=422, key="short")


async def test_a_key_belongs_to_the_person_who_sent_it(demo: Member, admin_db: Database) -> None:
    await add_member(admin_db, demo.company_id, "omar@example.com", Role.OPERATOR)
    accounts = await agent_named(demo, "Accounts Agent")
    body, key = {"title": "Pay rent", "agentId": accounts["id"]}, str(uuid4())

    mine = await demo.post("/tasks", body, expect=201, key=key)
    theirs = await demo.as_("omar").post("/tasks", body, expect=201, key=key)

    assert mine["ref"] != theirs["ref"]


async def test_a_failed_request_leaves_no_key_behind(demo: Member, admin_db: Database) -> None:
    key = str(uuid4())
    body = {"title": "Pay rent", "agentId": str(uuid4())}

    await demo.post("/tasks", body, expect=422, key=key)
    await demo.post("/tasks", body, expect=422, key=key)  # judged again, not replayed

    async with admin_db.session() as session:
        assert await session.scalar(sa.select(sa.func.count()).select_from(IdempotencyKey)) == 0


async def test_keys_older_than_a_day_are_forgotten(demo: Member, admin_db: Database) -> None:
    accounts = await agent_named(demo, "Accounts Agent")
    body, key = {"title": "Pay rent", "agentId": accounts["id"]}, str(uuid4())
    first = await demo.post("/tasks", body, expect=201, key=key)
    async with admin_db.session() as session:
        await session.execute(sa.update(IdempotencyKey).values(created_at=utcnow() - timedelta(hours=25)))

    again = await demo.post("/tasks", body, expect=201, key=key)

    assert again["ref"] != first["ref"]


async def test_a_decision_sent_twice_is_answered_twice_and_made_once(demo: Member) -> None:
    approval = await approval_by_ref(demo, "APR-311")
    path, key = f"/approvals/{approval['id']}/decision", str(uuid4())

    first = await demo.post(path, {"decision": "approved"}, key=key)
    second = await demo.post(path, {"decision": "approved"}, key=key)

    assert first == second  # not a 409: the second request is the first one, sent again


async def test_every_saved_action_leaves_an_event_for_other_systems(demo: Member, admin_db: Database) -> None:
    task = await task_by_ref(demo, "ACC-7842")

    await demo.post(f"/tasks/{task['id']}/actions", {"action": "pause"})
    await demo.post(f"/tasks/{task['id']}/actions", {"action": "pause"}, expect=409)

    async with admin_db.session() as session:
        events = (await session.scalars(sa.select(OutboxEvent).order_by(OutboxEvent.created_at))).all()
    event, line = events  # one change and its line in the feed; the refused action wrote nothing
    # Not numbered yet: the relay does that once the change is committed (see test_live.py).
    assert (event.topic, event.company_id, event.seq, event.user_id) == ("task.updated", demo.company_id, None, None)
    assert (event.payload["id"], event.payload["taskId"]) == (task["id"], task["id"])
    assert line.topic == "activity.created"
    assert line.payload["activity"]["message"] == f"Paused by Asha: “{task['title']}”"


# Repeating tasks


DAILY = {"every": "day", "time": "09:00"}


async def test_a_new_schedule_runs_next_at_its_time_where_the_company_is(demo: Member) -> None:
    accounts = await agent_named(demo, "Accounts Agent")
    body = {"title": "Send the daily cash report", "agentId": accounts["id"], "priority": "high", "repeat": DAILY}

    run = await demo.post("/schedules", body, expect=201)

    [schedule], next_run = run["schedules"], datetime.fromisoformat(run["schedules"][0]["nextRunAt"])
    assert run["tasks"] == []
    assert schedule["repeat"] == {"every": "day", "time": "09:00", "weekday": None, "monthDay": None}
    assert (schedule["paused"], schedule["runCount"], schedule["lastRunAt"]) == (False, 0, None)
    assert next_run.astimezone(UTC).strftime("%H:%M") == "03:30"  # 09:00 in Asia/Kolkata
    assert timedelta(0) < next_run - utcnow() <= timedelta(days=1)
    assert await demo.get("/schedules") == [schedule]


async def test_a_schedule_can_create_its_first_task_right_away(demo: Member) -> None:
    accounts = await agent_named(demo, "Accounts Agent")
    body = {"title": "Chase overdue invoices", "description": "Over 30 days.", "agentId": accounts["id"]}
    weekly = {"every": "week", "time": "18:30", "weekday": 1, "monthDay": 12}

    run = await demo.post("/schedules", body | {"repeat": weekly, "runNow": True}, expect=201)

    [schedule], [task] = run["schedules"], run["tasks"]
    assert schedule["repeat"] == {"every": "week", "time": "18:30", "weekday": 1, "monthDay": None}
    assert (schedule["runCount"], schedule["lastRunAt"] is not None) == (1, True)
    assert (task["scheduleId"], task["title"], task["description"]) == (schedule["id"], body["title"], "Over 30 days.")
    assert (task["category"], task["source"]["channel"], task["status"]) == ("Repeating task", "Schedule", "queued")
    assert datetime.fromisoformat(schedule["nextRunAt"]).astimezone(UTC).weekday() == 0  # Monday, 13:00 UTC


@pytest.mark.parametrize(
    ("repeat", "field"),
    [
        ({"every": "week", "time": "09:00"}, "repeat.weekday"),
        ({"every": "month", "time": "09:00"}, "repeat.monthDay"),
    ],
)
async def test_a_rule_needs_its_day(demo: Member, repeat: dict[str, Any], field: str) -> None:
    accounts = await agent_named(demo, "Accounts Agent")

    problem = await demo.post(
        "/schedules", {"title": "Report", "agentId": accounts["id"], "repeat": repeat}, expect=422
    )

    assert (problem["type"], problem["field"]) == ("/problems/invalid", field)


@pytest.mark.parametrize(
    "repeat",
    [
        {"every": "day", "time": "9:00"},
        {"every": "day", "time": "24:00"},
        {"every": "hour", "time": "09:00"},
        {"every": "week", "time": "09:00", "weekday": 7},
        {"every": "month", "time": "09:00", "monthDay": 29},
    ],
)
async def test_a_rule_that_is_not_a_rule_is_refused(demo: Member, repeat: dict[str, Any]) -> None:
    accounts = await agent_named(demo, "Accounts Agent")

    problem = await demo.post(
        "/schedules", {"title": "Report", "agentId": accounts["id"], "repeat": repeat}, expect=422
    )

    assert problem["type"] == "/problems/validation-error"


async def new_schedule(member: Member, **values: Any) -> dict[str, Any]:
    accounts = await agent_named(member, "Accounts Agent")
    body = {"title": "Send the daily cash report", "agentId": accounts["id"], "repeat": DAILY} | values
    schedule: dict[str, Any] = (await member.post("/schedules", body, expect=201))["schedules"][0]
    return schedule


async def make_due(db: Database, schedule_id: str, **values: Any) -> datetime:
    """Move the schedule's next run into the past, as if its time had come while nobody was looking."""
    due = utcnow() - timedelta(days=3)
    async with db.session() as session:
        await session.execute(
            sa.update(Schedule).where(Schedule.id == UUID(schedule_id)).values(next_run_at=due, **values)
        )
    return due


async def test_pausing_and_resuming_a_schedule(demo: Member, admin_db: Database) -> None:
    schedule = await new_schedule(demo)

    paused = await demo.patch(f"/schedules/{schedule['id']}", {"paused": True})
    await make_due(admin_db, schedule["id"])
    resumed = await demo.patch(f"/schedules/{schedule['id']}", {"paused": False})

    assert paused["paused"] is True
    assert paused["nextRunAt"] == schedule["nextRunAt"]
    assert resumed["paused"] is False
    assert resumed["nextRunAt"] == schedule["nextRunAt"]  # counted from now, not from the missed time
    assert (await demo.post("/schedules/run-due"))["tasks"] == []


async def test_changing_the_rule_and_the_priority(demo: Member) -> None:
    schedule = await new_schedule(demo)

    monthly = {"every": "month", "time": "07:15", "monthDay": 5}
    changed = await demo.patch(f"/schedules/{schedule['id']}", {"repeat": monthly, "priority": "urgent"})

    assert changed["repeat"] == {"every": "month", "time": "07:15", "weekday": None, "monthDay": 5}
    assert changed["priority"] == "urgent"
    next_run = datetime.fromisoformat(changed["nextRunAt"]).astimezone(UTC)
    assert (next_run.day, next_run.strftime("%H:%M")) == (5, "01:45")
    await demo.patch(f"/schedules/{schedule['id']}", {"repeat": {"every": "week", "time": "07:15"}}, expect=422)
    await demo.patch(f"/schedules/{uuid4()}", {"paused": True}, expect=404)


async def test_running_a_schedule_now_leaves_its_next_run_alone(demo: Member) -> None:
    schedule = await new_schedule(demo)

    run = await demo.post(f"/schedules/{schedule['id']}/run")

    [after], [task] = run["schedules"], run["tasks"]
    assert (after["runCount"], after["nextRunAt"]) == (1, schedule["nextRunAt"])
    assert task["scheduleId"] == schedule["id"]
    assert log(task) == ["Task created by Asha"]


async def test_deleting_a_schedule_keeps_its_tasks(demo: Member) -> None:
    schedule = await new_schedule(demo, runNow=True)
    [task] = (await demo.get("/tasks", q=schedule["title"]))["items"]

    await demo.delete(f"/schedules/{schedule['id']}")

    assert await demo.get("/schedules") == []
    assert (await demo.get(f"/tasks/{task['id']}"))["scheduleId"] is None
    await demo.delete(f"/schedules/{schedule['id']}", expect=404)
    await demo.post(f"/schedules/{schedule['id']}/run", expect=404)


async def test_due_schedules_create_one_task_each_however_late(demo: Member, vera: Member, admin_db: Database) -> None:
    due, later, paused = [await new_schedule(demo, title=title) for title in ("Due", "Later", "Paused")]
    await make_due(admin_db, due["id"])
    await make_due(admin_db, paused["id"], paused=True)

    run = await vera.post("/schedules/run-due")  # any member's open browser may ask
    again = await vera.post("/schedules/run-due")

    [task], [schedule] = run["tasks"], run["schedules"]
    assert (task["title"], task["scheduleId"]) == ("Due", due["id"])
    assert log(task) == ["Task created by its schedule"]
    assert (schedule["id"], schedule["runCount"]) == (due["id"], 1)
    assert schedule["nextRunAt"] == later["nextRunAt"]  # three days late, yet one task and the next run ahead
    assert again == {"schedules": [], "tasks": []}


async def test_two_browsers_asking_at_once_create_one_task(demo: Member, admin_db: Database) -> None:
    schedule = await new_schedule(demo)
    await make_due(admin_db, schedule["id"])

    runs = await asyncio.gather(*(demo.post("/schedules/run-due") for _ in range(4)))

    assert sum(len(run["tasks"]) for run in runs) == 1
    async with admin_db.session() as session:
        count = sa.select(sa.func.count()).select_from(Task).where(Task.schedule_id == UUID(schedule["id"]))
        assert await session.scalar(count) == 1


async def test_a_schedule_for_an_agent_that_is_switched_off_waits(demo: Member, admin_db: Database) -> None:
    schedule = await new_schedule(demo)
    await make_due(admin_db, schedule["id"])
    async with admin_db.session() as session:
        await session.execute(sa.update(Agent).where(Agent.id == UUID(schedule["agentId"])).values(enabled=False))

    run = await demo.post("/schedules/run-due")

    assert run["tasks"] == []
    assert run["schedules"][0]["runCount"] == 0
    assert datetime.fromisoformat(run["schedules"][0]["nextRunAt"]) > utcnow()
