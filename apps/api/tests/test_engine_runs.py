"""Tasks run by the workflow engine, end to end: the API, the dispatcher, Temporal's test server, the
workflow and its activities, against the test database."""

import asyncio
from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

import pytest
import sqlalchemy as sa

from opsdesk_api.core.db import Database
from opsdesk_api.engine.executors import Job, StepFailedError
from opsdesk_api.engine.messages import At, Move, Outcome, Ref, workflow_id
from opsdesk_api.engine.workflow import STEP_ERROR
from opsdesk_api.models import Task, TaskSignal

from .conftest import Member
from .engine import Engine, forget_engine, running_engine, switch_on_every_provider
from .test_workspace_writes import ACTION, TRIGGER, graph, new_agent_body

pytestmark = pytest.mark.usefixtures("clean_database")

# What the model behind ``running_engine`` says of a step it did (``assistant`` in ``ai.py``).
DID = "Read the task and wrote the summary."


@pytest.fixture
async def engine(app_db: Database, dsn: str) -> AsyncIterator[Engine]:
    async with running_engine(app_db, dsn) as engine:
        yield engine


@pytest.fixture
async def slow(app_db: Database, dsn: str) -> AsyncIterator[Engine]:
    """An engine whose working steps take an hour each, so a test can catch a task in the middle of one."""
    async with running_engine(app_db, dsn, pace=3600) as engine:
        yield engine


async def agent_named(member: Member, name: str) -> dict[str, Any]:
    return next(agent for agent in await member.get("/agents") if agent["name"] == name)


def steps(task: dict[str, Any]) -> list[tuple[str, str]]:
    return [(step["label"], step["state"]) for step in task["steps"]]


async def test_a_task_of_an_agent_that_works_alone_runs_to_the_end(demo: Member, engine: Engine) -> None:
    sales = await agent_named(demo, "Sales Operations Agent")
    task = await demo.post("/tasks", {"title": "Score the new leads", "agentId": sales["id"]}, 201)
    assert task["status"] == "queued"
    assert steps(task) == [
        ("Task received", "pending"),
        ("Do the work", "pending"),
        ("Report back", "pending"),
    ]

    done = await engine.until(demo, task["id"], "completed")

    assert steps(done) == [
        ("Task received", "done"),
        ("Do the work", "done"),
        ("Report back", "done"),
    ]
    assert done["progress"] == 100
    assert done["steps"][0]["detail"] == "Added by hand"
    assert done["steps"][1]["detail"] == DID
    assert [event["message"] for event in done["events"]] == [
        "Task created by Asha",
        "Started by Sales Operations Agent",
        "Task completed",
    ]


async def new_agent(member: Member, name: str, workflow: dict[str, Any] | None, **values: Any) -> dict[str, Any]:
    body = await new_agent_body(member, name=name, approvalPolicy="autonomous", workflow=workflow, **values)
    agent: dict[str, Any] = (await member.post("/agents", body, expect=201))["agent"]
    return agent


async def new_task(member: Member, agent: dict[str, Any], title: str = "Post the invoice", **values: Any) -> str:
    task = await member.post("/tasks", {"title": title, "agentId": agent["id"]} | values, expect=201)
    return str(task["id"])


async def careful_agent(member: Member) -> dict[str, Any]:
    """An agent whose workflow checks a rule and asks a person before it saves."""
    drawn = graph(
        TRIGGER | {"id": "start"},
        ACTION | {"id": "work", "title": "Do the work"},
        {"id": "check", "kind": "condition", "title": "Matches an approval rule?", "branches": ["No", "Yes"]},
        {"id": "approval", "kind": "approval", "title": "Approval", "config": {"timeout": "Remind after 4 hours"}},
        ACTION | {"id": "save", "title": "Save the result"},
        {"id": "report", "kind": "notification", "title": "Report back"},
        edges=[
            ("start", "work"),
            ("work", "check"),
            ("check", "save", "b0"),
            ("check", "approval", "b1"),
            ("approval", "save"),
            ("save", "report"),
        ],
    )
    return await new_agent(member, "Careful Agent", drawn)


def log(task: dict[str, Any]) -> list[str]:
    return [event["message"] for event in task["events"]]


def current(task: dict[str, Any]) -> str | None:
    return next((step["label"] for step in task["steps"] if step["state"] == "current"), None)


def at(label: str) -> Any:
    return lambda task: current(task) == label


async def approvals_of(member: Member, task_id: str) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = (await member.get("/approvals", taskId=task_id))["items"]
    return items


async def act(member: Member, task_id: str, action: str) -> dict[str, Any]:
    task: dict[str, Any] = (await member.post(f"/tasks/{task_id}/actions", {"action": action}))["task"]
    return task


# Approvals


async def test_a_task_waits_for_a_person_where_its_workflow_says_so(demo: Member, engine: Engine) -> None:
    task_id = await new_task(demo, await careful_agent(demo))

    waiting = await engine.until(demo, task_id, "waiting_approval")

    assert steps(waiting) == [
        ("Task received", "done"),
        ("Do the work", "done"),
        ("Matches an approval rule?", "done"),
        ("Approval", "current"),
        ("Save the result", "pending"),
        ("Report back", "pending"),
    ]
    assert waiting["steps"][2]["detail"] == "Took “Yes”: The task says so."
    assert waiting["steps"][3]["detail"] == "Waiting for a decision"
    assert waiting["progress"] == 50
    [request] = await approvals_of(demo, task_id)
    assert (request["status"], request["action"]) == ("pending", "Save the result")
    assert int(request["ref"].removeprefix("APR-")) > 311  # the demo data ends at APR-311
    assert request["reason"] == "Careful Agent's workflow asks for a person here."
    assert (request["reasons"], request["kind"], request["approver"]) == ([request["reason"]], None, "manager")
    assert "Careful Agent asks for approval: “Post the invoice”" in await messages(demo)

    await demo.post(f"/approvals/{request['id']}/decision", {"decision": "approved", "comment": "Go ahead"})
    done = await engine.until(demo, task_id, "completed")

    assert [state for _, state in steps(done)] == ["done"] * 6
    assert done["steps"][3]["detail"] == "Approved by Asha"
    assert log(done)[-3:] == ["Waiting for approval: Save the result", "Approved by Asha: “Go ahead”", "Task completed"]
    assert "Careful Agent completed “Post the invoice”" in await messages(demo)
    assert not await engine.running(task_id)


async def test_a_rejected_task_is_over(demo: Member, engine: Engine) -> None:
    task_id = await new_task(demo, await careful_agent(demo))
    await engine.until(demo, task_id, "waiting_approval")
    [request] = await approvals_of(demo, task_id)

    await demo.post(f"/approvals/{request['id']}/decision", {"decision": "rejected"})
    rejected = await engine.until(demo, task_id, "rejected")

    assert steps(rejected)[3:] == [("Approval", "failed"), ("Save the result", "pending"), ("Report back", "pending")]
    await until(lambda: engine.running(task_id), False)


async def test_a_request_nobody_answers_is_brought_up_again(demo: Member, engine: Engine) -> None:
    task_id = await new_task(demo, await careful_agent(demo))  # "Remind after 4 hours"
    await engine.until(demo, task_id, "waiting_approval")

    await engine.skip(hours=3)
    assert "Still waiting for approval: Save the result" not in log(await demo.get(f"/tasks/{task_id}"))
    reminded = await engine.task(demo, task_id, lambda task: "Still waiting" in log(task)[-1], minutes=61)
    again = await engine.task(demo, task_id, lambda task: log(task)[-2:] == [log(reminded)[-1]] * 2, hours=4)

    assert again["status"] == "waiting_approval"
    assert (await messages(demo)).count("“Post the invoice” still waits for approval") == 2


async def test_a_request_can_run_out_of_time(demo: Member, engine: Engine) -> None:
    approval = {
        "id": "ok",
        "kind": "approval",
        "title": "Manager signs off",
        "config": {"timeout": "Reject after 1 day"},
    }
    agent = await new_agent(demo, "Payments Agent", graph(TRIGGER, approval, ACTION | {"title": "Pay the vendor"}))
    task_id = await new_task(demo, agent)
    await engine.until(demo, task_id, "waiting_approval")

    await engine.skip(hours=23)
    assert (await demo.get(f"/tasks/{task_id}"))["status"] == "waiting_approval"
    rejected = await engine.until(demo, task_id, "rejected", minutes=61)

    [request] = await approvals_of(demo, task_id)
    assert (request["status"], request["decidedBy"], request["comment"]) == (
        "rejected",
        None,
        "Nobody answered in 1 day.",
    )
    assert request["action"] == "Pay the vendor"
    assert steps(rejected)[1] == ("Manager signs off", "failed")
    assert rejected["steps"][1]["detail"] == "Rejected: nobody answered in 1 day."
    assert log(rejected)[-1] == "Rejected: nobody answered in 1 day."


async def test_a_message_that_could_not_be_written_asks_nobody(demo: Member, engine: Engine) -> None:
    message = {
        "id": "m",
        "kind": "message",
        "title": "Reply to the customer",
        "config": {"send": "Send after approval"},
    }
    agent = await new_agent(demo, "Replies Agent", graph(TRIGGER, message))
    task_id = await new_task(demo, agent)

    stopped = await engine.until(demo, task_id, "failed")

    # The message is written before anybody is asked. This agent has no mailbox to send it from, so there is
    # nothing to approve: the task stops and says what is missing, with the text to use by hand.
    assert await approvals_of(demo, task_id) == []
    assert stopped["stopped"] == "missing"
    assert stopped["failure"].startswith("The message was not sent: this agent has no mailbox.")
    assert "Your order leaves our warehouse tomorrow." in stopped["output"]


# Pause, cancel, retry


async def test_a_paused_task_stops_and_goes_on_after_resume(demo: Member, slow: Engine) -> None:
    task_id = await new_task(demo, await agent_named(demo, "Sales Operations Agent"))
    await slow.task(demo, task_id, at("Do the work"))

    await act(demo, task_id, "pause")
    # The step that was at work is finished, and what it did is kept.
    stopped = await slow.task(demo, task_id, at("Report back"), minutes=61)
    await slow.skip(hours=5)
    later = await demo.get(f"/tasks/{task_id}")
    await act(demo, task_id, "resume")
    done = await slow.until(demo, task_id, "completed", hours=1)

    assert (stopped["status"], stopped["progress"], stopped["steps"][1]["detail"]) == ("paused", 67, DID)
    assert later == stopped  # five hours on, the next step has not started
    assert (done["progress"], log(done).count("Task completed")) == (100, 1)


async def test_a_task_paused_at_its_last_step_is_finished_when_it_is_resumed(demo: Member, slow: Engine) -> None:
    agent = await new_agent(demo, "Filing Agent", graph(TRIGGER, ACTION | {"title": "File it"}))
    task_id = await new_task(demo, agent)
    await slow.task(demo, task_id, at("File it"))

    await act(demo, task_id, "pause")
    stopped = await slow.task(demo, task_id, lambda task: current(task) is None, minutes=61)
    await act(demo, task_id, "resume")
    done = await slow.until(demo, task_id, "completed")

    assert (stopped["status"], stopped["progress"]) == ("paused", 100)
    assert steps(stopped) == [("Task received", "done"), ("File it", "done")]
    assert log(done)[-2:] == ["Resumed by Asha", "Task completed"]


async def test_a_cancelled_task_stops_at_once(demo: Member, slow: Engine) -> None:
    task_id = await new_task(demo, await agent_named(demo, "Sales Operations Agent"))
    await slow.task(demo, task_id, at("Do the work"))
    assert await slow.running(task_id)

    await act(demo, task_id, "cancel")
    await slow.until(demo, task_id, "cancelled")
    await until(lambda: slow.running(task_id), False)
    await slow.skip(hours=5)

    cancelled = await demo.get(f"/tasks/{task_id}")
    assert (cancelled["status"], current(cancelled)) == ("cancelled", "Do the work")


async def test_a_task_cancelled_before_it_started_never_runs(demo: Member, engine: Engine) -> None:
    task_id = await new_task(demo, await agent_named(demo, "Sales Operations Agent"))
    await act(demo, task_id, "cancel")

    cancelled = await engine.until(demo, task_id, "cancelled")

    assert log(cancelled) == ["Task created by Asha", "Cancelled by Asha"]
    assert not await engine.running(task_id)


async def test_a_step_that_fails_stops_the_task_until_someone_retries(demo: Member, app_db: Database, dsn: str) -> None:
    tries = 0

    async def flaky(job: Job) -> Outcome:
        nonlocal tries
        if job.task.title != "Post the invoice":  # the demo company's own queued tasks run too
            return Outcome()
        tries += 1
        if tries == 1:
            raise StepFailedError("Tally did not answer. Check that it is open, then retry.")
        return Outcome(detail="Posted")

    async with running_engine(app_db, dsn, replace={"action": flaky}) as engine:
        task_id = await new_task(demo, await agent_named(demo, "Sales Operations Agent"))
        failed = await engine.until(demo, task_id, "failed")

        assert failed["failure"] == "Tally did not answer. Check that it is open, then retry."
        assert steps(failed)[1] == ("Do the work", "failed")
        assert log(failed)[-1] == "Failed at “Do the work”: Tally did not answer. Check that it is open, then retry."
        assert "Sales Operations Agent could not finish “Post the invoice”" in await messages(demo)
        assert (await agent_named(demo, "Sales Operations Agent"))["status"] == "attention"
        await until(lambda: engine.running(task_id), False)  # a person decides what happens next

        await act(demo, task_id, "retry")
        done = await engine.until(demo, task_id, "completed")

        assert (done["failure"], done["steps"][1]["detail"], tries) == (None, "Posted", 2)


async def test_an_unexpected_error_is_tried_again_before_the_task_fails(
    demo: Member, app_db: Database, dsn: str
) -> None:
    tries = 0

    async def broken(job: Job) -> Outcome:
        nonlocal tries
        if job.task.title != "Post the invoice":
            return Outcome()
        tries += 1
        raise RuntimeError("connection reset by peer")

    async with running_engine(app_db, dsn, replace={"action": broken}) as engine:
        task_id = await new_task(demo, await agent_named(demo, "Sales Operations Agent"))
        failed = await engine.until(demo, task_id, "failed", minutes=2)  # the waits between the tries

    assert tries == 3
    assert failed["failure"] == STEP_ERROR  # what went wrong inside is for the log, not for the screen


class LongStep:
    """The work of "Do the work" in a test's own task: it starts, and ends when the test lets it."""

    def __init__(self) -> None:
        self.started, self.release = asyncio.Event(), asyncio.Event()
        self.calls = 0

    async def __call__(self, job: Job) -> Outcome:
        if job.task.title != "Post the invoice" or job.node.id != "work":
            return Outcome()
        self.calls += 1
        self.started.set()
        await self.release.wait()
        return Outcome(detail=f"Try {self.calls}")


async def test_a_task_paused_while_a_step_is_at_work_keeps_what_the_step_did(
    demo: Member, app_db: Database, dsn: str
) -> None:
    step = LongStep()
    async with running_engine(app_db, dsn, replace={"action": step}) as engine:
        task_id = await new_task(demo, await agent_named(demo, "Sales Operations Agent"))
        await engine.task(demo, task_id, at("Do the work"))
        await asyncio.wait_for(step.started.wait(), 5)

        paused = await act(demo, task_id, "pause")  # answered at once: a step at work does not hold the task
        await engine.dispatcher.deliver()
        await until(lambda: engine.state(task_id), "paused")  # the run knows, and lets the step finish
        step.release.set()
        stopped = await engine.task(demo, task_id, at("Report back"))
        await act(demo, task_id, "resume")
        done = await engine.until(demo, task_id, "completed")

    assert (paused["status"], current(paused)) == ("paused", "Do the work")
    assert (stopped["status"], stopped["steps"][1]["detail"]) == ("paused", "Try 1")
    # Not done a second time: its work may have changed something outside.
    assert (done["steps"][1]["detail"], step.calls) == ("Try 1", 1)


async def test_a_task_cancelled_while_a_step_is_at_work_does_not_wait_for_it(
    demo: Member, app_db: Database, dsn: str
) -> None:
    step = LongStep()
    async with running_engine(app_db, dsn, replace={"action": step}) as engine:
        task_id = await new_task(demo, await agent_named(demo, "Sales Operations Agent"))
        await engine.task(demo, task_id, at("Do the work"))
        await asyncio.wait_for(step.started.wait(), 5)

        await act(demo, task_id, "cancel")
        await engine.until(demo, task_id, "cancelled")
        await until(lambda: engine.running(task_id), False)  # the run is over while the step still works
        step.release.set()
        await asyncio.sleep(0.2)
        cancelled = await demo.get(f"/tasks/{task_id}")

    assert (cancelled["status"], current(cancelled), cancelled["steps"][1]["detail"]) == (
        "cancelled",
        "Do the work",
        None,
    )


# Waiting


async def test_a_delay_waits_as_long_as_it_says(demo: Member, engine: Engine) -> None:
    delay = {"id": "d", "kind": "delay", "title": "Give the vendor time", "config": {"amount": "2", "unit": "Hours"}}
    agent = await new_agent(demo, "Follow-up Agent", graph(TRIGGER, delay, ACTION | {"title": "Send a reminder"}))
    task_id = await new_task(demo, agent)

    waiting = await engine.task(demo, task_id, lambda task: task["etaMinutes"] is not None)
    await engine.skip(hours=1)
    still = await demo.get(f"/tasks/{task_id}")
    # A pause does not stop the clock: the delay is over two hours after it began.
    await act(demo, task_id, "pause")
    await engine.until(demo, task_id, "paused")
    await engine.skip(hours=2)
    await act(demo, task_id, "resume")
    done = await engine.until(demo, task_id, "completed")

    assert (waiting["etaMinutes"], current(waiting), current(still)) == (120, *["Give the vendor time"] * 2)
    assert done["etaMinutes"] is None


# From one agent to the next


async def test_a_handoff_step_gives_the_task_to_the_next_agent(demo: Member, engine: Engine) -> None:
    sales = await agent_named(demo, "Sales Operations Agent")
    handoff = {
        "id": "h",
        "kind": "handoff",
        "title": "To sales",
        "config": {"agent": sales["id"], "note": "Call them."},
    }
    first = await new_agent(demo, "Intake Agent", graph(TRIGGER, ACTION | {"title": "Sort the request"}, handoff))
    task_id = await new_task(demo, first)

    done = await engine.until(demo, task_id, "completed")

    assert done["agentId"] == sales["id"]
    [passed] = done["handoffs"]
    assert (passed["fromAgentId"], passed["toAgentId"], passed["by"], passed["note"]) == (
        first["id"],
        sales["id"],
        "agent",
        "Call them.",
    )
    # The second agent's own workflow, from the top.
    assert steps(done)[0] == ("Task received", "done")
    assert done["steps"][0]["detail"] == "Handed over by Intake Agent"
    assert [label for label, _ in steps(done)] == ["Task received", "Do the work", "Report back"]
    assert "Handed off from Intake Agent to Sales Operations Agent: “Call them.”" in log(done)
    assert log(done).count("Started by Intake Agent") == log(done).count("Started by Sales Operations Agent") == 1


async def test_a_handoff_to_an_agent_that_is_switched_off_waits_for_a_person(demo: Member, engine: Engine) -> None:
    dispatch = await agent_named(demo, "Dispatch Agent")
    handoff = {"id": "h", "kind": "handoff", "title": "To dispatch", "config": {"agent": dispatch["id"]}}
    first = await new_agent(demo, "Intake Agent", graph(TRIGGER, handoff, ACTION | {"title": "File it"}))
    await demo.patch(f"/agents/{dispatch['id']}", {"version": dispatch["version"], "enabled": False})

    task_id = await new_task(demo, first)
    stopped = await engine.until(demo, task_id, "failed")

    assert (stopped["agentId"], stopped["stopped"], stopped["handoffs"]) == (first["id"], "missing", [])
    assert stopped["failure"] == (
        "Dispatch Agent is switched off, so the task cannot go there. Switch it on, then retry."
    )
    assert steps(stopped) == [("Task received", "done"), ("To dispatch", "failed")]

    # A person who does not need the other agent goes on without it: this agent does the rest.
    await act(demo, task_id, "skip")
    done = await engine.until(demo, task_id, "completed")
    assert (done["agentId"], done["handoffs"]) == (first["id"], [])
    assert steps(done) == [("Task received", "done"), ("To dispatch", "skipped"), ("File it", "done")]


async def test_a_task_does_not_go_round_in_circles(demo: Member, engine: Engine) -> None:
    first = await new_agent(demo, "Intake Agent", None)
    back = {"id": "h", "kind": "handoff", "title": "Back to intake", "config": {"agent": first["id"]}}
    second = await new_agent(demo, "Review Agent", graph(TRIGGER, back, ACTION | {"title": "File it"}))
    there = {"id": "h", "kind": "handoff", "title": "To review", "config": {"agent": second["id"]}}
    await demo.patch(f"/agents/{first['id']}", {"version": first["version"], "workflow": graph(TRIGGER, there)})

    done = await engine.until(demo, await new_task(demo, first), "completed")

    assert done["agentId"] == second["id"]
    assert steps(done) == [("Task received", "done"), ("Back to intake", "done"), ("File it", "done")]
    assert done["steps"][1]["detail"] == "Not handed on: Intake Agent already worked on this task"


async def test_the_chain_a_person_chose_is_followed_to_its_end(demo: Member, engine: Engine) -> None:
    sales = await agent_named(demo, "Sales Operations Agent")
    dispatch = await agent_named(demo, "Dispatch Agent")
    inventory = await agent_named(demo, "Inventory Agent")
    await switch_on_every_provider(demo)
    task_id = await new_task(demo, sales, route=[inventory["id"], dispatch["id"]])

    done = await engine.until(demo, task_id, "completed")

    assert done["agentId"] == dispatch["id"]
    assert [(handoff["fromAgentId"], handoff["toAgentId"]) for handoff in done["handoffs"]] == [
        (sales["id"], inventory["id"]),
        (inventory["id"], dispatch["id"]),
    ]
    assert done["route"] == []


async def test_a_person_can_take_a_running_task_to_another_agent(demo: Member, slow: Engine) -> None:
    dispatch = await agent_named(demo, "Dispatch Agent")
    await switch_on_every_provider(demo)
    task_id = await new_task(demo, await agent_named(demo, "Sales Operations Agent"))
    await slow.task(demo, task_id, at("Do the work"))

    await demo.post(f"/tasks/{task_id}/handoff", {"toAgentId": dispatch["id"]})
    started = "Started by Dispatch Agent"
    restarted = await slow.task(demo, task_id, lambda task: started in log(task) and current(task) == "Do the work")

    assert (restarted["status"], restarted["agentId"]) == ("running", dispatch["id"])
    assert steps(restarted)[0] == ("Task received", "done")  # the new agent's workflow, from the top
    assert (await slow.until(demo, task_id, "completed", hours=1))["agentId"] == dispatch["id"]


async def test_a_paused_agent_takes_no_new_work(demo: Member, engine: Engine) -> None:
    sales = await agent_named(demo, "Sales Operations Agent")
    paused = (await demo.patch(f"/agents/{sales['id']}", {"version": sales["version"], "paused": True}))["agent"]
    task_id = await new_task(demo, sales)

    await engine.dispatcher.deliver()
    await until(lambda: engine.running(task_id), True)
    await asyncio.sleep(0.2)
    waiting = await demo.get(f"/tasks/{task_id}")
    await demo.patch(f"/agents/{sales['id']}", {"version": paused["version"], "paused": False})
    done = await engine.until(demo, task_id, "completed")

    assert (waiting["status"], log(waiting)) == ("queued", ["Task created by Asha"])
    assert log(done)[1] == "Started by Sales Operations Agent"


# Tasks from before the engine, and executions that were lost


async def test_a_task_listed_before_the_engine_goes_on_from_its_own_steps(demo: Member, engine: Engine) -> None:
    request = next(item for item in (await demo.get("/approvals"))["items"] if item["ref"] == "APR-311")
    before = await demo.get(f"/tasks/{request['taskId']}")
    agent_before = next(agent for agent in await demo.get("/agents") if agent["id"] == before["agentId"])

    await demo.post(f"/approvals/{request['id']}/decision", {"decision": "approved"})
    done = await engine.until(demo, before["id"], "completed")

    assert [label for label, _ in steps(done)] == [label for label, _ in steps(before)]
    assert [state for _, state in steps(done)] == ["done"] * len(before["steps"])
    assert done["steps"][3]["detail"] == "Approved by Asha"
    assert done["steps"][4]["detail"] == DID
    agent_now = next(agent for agent in await demo.get("/agents") if agent["id"] == before["agentId"])
    assert agent_now["stats"]["completedToday"] == agent_before["stats"]["completedToday"] + 1


async def test_a_running_task_from_before_the_engine_starts_moving_when_someone_acts_on_it(
    demo: Member, engine: Engine
) -> None:
    [task] = (await demo.get("/tasks", q="ACC-7842"))["items"]  # running: two steps done, four to go

    await engine.dispatcher.deliver()
    await asyncio.sleep(0.2)
    untouched = await demo.get(f"/tasks/{task['id']}")
    await act(demo, task["id"], "pause")
    await act(demo, task["id"], "resume")
    done = await engine.until(demo, task["id"], "completed")

    assert steps(untouched) == steps(task)  # drawn as under way, and left alone until someone acts
    assert [state for _, state in steps(done)] == ["done"] * 6


async def test_a_failed_task_from_before_the_engine_can_be_retried(demo: Member, engine: Engine) -> None:
    [task] = (await demo.get("/tasks", q="SUP-2207"))["items"]

    await act(demo, task["id"], "retry")
    done = await engine.until(demo, task["id"], "completed")

    assert done["failure"] is None


async def test_a_task_whose_execution_is_lost_goes_on_when_it_is_woken(demo: Member, slow: Engine) -> None:
    task_id = await new_task(demo, await careful_agent(demo))
    await slow.until(demo, task_id, "waiting_approval", hours=1)
    lost = slow.env.client.get_workflow_handle(workflow_id(task_id))
    await lost.terminate()  # as if Temporal had forgotten the run
    [request] = await approvals_of(demo, task_id)

    await demo.post(f"/approvals/{request['id']}/decision", {"decision": "approved"})
    done = await slow.until(demo, task_id, "completed", hours=1)

    assert [state for _, state in steps(done)] == ["done"] * 6
    assert log(done).count("Started by Careful Agent") == 1  # it went on, it did not start over
    assert len(await approvals_of(demo, task_id)) == 1


# The rules between the engine and people


async def test_an_execution_that_lost_the_task_writes_nothing(demo: Member, slow: Engine) -> None:
    task_id = await new_task(demo, await agent_named(demo, "Sales Operations Agent"))
    # The step is current from the start on; the start itself is written a moment later, with the progress.
    before = await slow.task(demo, task_id, lambda task: current(task) == "Do the work" and task["progress"] > 0)
    stale = Ref(str(demo.company_id), task_id, "an-earlier-run")
    activities = slow.activities

    assert await activities.look(stale) is None
    assert await activities.move(stale, Move("work", Outcome(), None, [], 100)) is None
    assert await activities.perform(_work(stale)) == Outcome()
    for write in (activities.ask, activities.remind, activities.expire, activities.fail):
        assert await write(At(stale, "work", "No")) is None
    gone = Ref(str(demo.company_id), "00000000-0000-7000-8000-000000000000", "any")
    assert await activities.begin(gone) is None

    assert await demo.get(f"/tasks/{task_id}") == before


async def test_a_write_that_comes_too_late_is_not_made(demo: Member, slow: Engine, admin_db: Database) -> None:
    task_id = await new_task(demo, await agent_named(demo, "Sales Operations Agent"))
    await slow.task(demo, task_id, at("Do the work"))
    async with admin_db.session() as session:
        run_id = await session.scalar(sa.select(Task.temporal_run_id).where(Task.id == UUID(task_id)))
    mine = Ref(str(demo.company_id), task_id, run_id or "")
    activities = slow.activities
    await act(demo, task_id, "pause")
    before = await demo.get(f"/tasks/{task_id}")

    # A paused task asks nobody, fails at nothing and goes to no other agent: all of that waits for the resume.
    for write in (activities.ask, activities.fail, activities.expire, activities.remind):
        assert (await write(At(mine, "work", "No"))).status == "paused"  # type: ignore[union-attr]
    handed = await activities.move(mine, Move("work", Outcome(hand_to=str(demo.company_id)), None, [], 100))
    assert handed is not None
    assert (handed.status, handed.cursor) == ("paused", "work")
    assert await demo.get(f"/tasks/{task_id}") == before

    # The step's work came back after a person cancelled the task: it is not written down.
    await act(demo, task_id, "resume")
    await act(demo, task_id, "cancel")
    before = await demo.get(f"/tasks/{task_id}")
    late = await activities.move(mine, Move("work", Outcome(detail="Done"), "report", [], 67))

    assert late is not None
    assert (late.status, late.cursor) == ("cancelled", "work")
    assert await demo.get(f"/tasks/{task_id}") == before


async def test_a_move_made_twice_is_made_once(demo: Member, slow: Engine, admin_db: Database) -> None:
    task_id = await new_task(demo, await agent_named(demo, "Sales Operations Agent"))
    await slow.task(demo, task_id, at("Do the work"))
    async with admin_db.session() as session:
        run_id = await session.scalar(sa.select(Task.temporal_run_id).where(Task.id == UUID(task_id)))
    mine = Ref(str(demo.company_id), task_id, run_id or "")
    move = Move("work", Outcome(detail="Done", note="Work done"), "report", [], 67)

    first = await slow.activities.move(mine, move)
    again = await slow.activities.move(mine, move)  # Temporal tries an activity again when its answer was lost

    assert first is not None
    assert again is not None
    assert (first.cursor, first.done) == (again.cursor, again.done) == ("report", ["start", "work"])
    assert log(await demo.get(f"/tasks/{task_id}")).count("Work done") == 1


async def test_a_task_whose_workflow_is_gone_goes_down_its_own_list_of_steps(
    demo: Member, slow: Engine, admin_db: Database
) -> None:
    agent = await new_agent(demo, "Filing Agent", graph(TRIGGER, ACTION | {"title": "File it"}))
    task_id = await new_task(demo, agent)
    await slow.task(demo, task_id, at("File it"))
    async with admin_db.session() as session:  # the saved workflow is changed behind the task's back
        await session.execute(
            sa.text('UPDATE workflows SET graph = \'{"nodes": [], "edges": []}\' WHERE agent_id = :id'),
            {"id": agent["id"]},
        )
        await session.execute(sa.text("UPDATE task_steps SET node_id = 'gone' WHERE label = 'File it'"))
    await slow.env.client.get_workflow_handle(workflow_id(task_id)).terminate()

    await act(demo, task_id, "pause")
    await act(demo, task_id, "resume")
    done = await slow.until(demo, task_id, "completed", hours=1)

    # The list of steps is what people see: the engine goes down it as it stands.
    assert steps(done) == [("Task received", "done"), ("File it", "done")]


# The dispatcher


async def test_notes_are_cleared_once_they_are_delivered(demo: Member, engine: Engine, admin_db: Database) -> None:
    async def notes() -> int:
        async with admin_db.session() as session:
            return int(await session.scalar(sa.select(sa.func.count()).select_from(TaskSignal)) or 0)

    seeded = await notes()  # one for every queued task of the demo company
    await new_task(demo, await agent_named(demo, "Sales Operations Agent"))

    assert await notes() == seeded + 1
    assert await engine.dispatcher.deliver() == seeded + 1
    assert await notes() == 0
    assert await engine.dispatcher.deliver() == 0


async def test_the_engine_hears_of_a_change_by_itself_and_reports_in(
    demo: Member, engine: Engine, admin_db: Database
) -> None:
    await forget_engine(admin_db)
    assert await demo.get("/engine") == {"running": False}
    listening = asyncio.create_task(engine.dispatcher.run())
    try:
        await asyncio.sleep(0.3)  # connected and listening
        task_id = await new_task(demo, await agent_named(demo, "Sales Operations Agent"))

        async def read() -> dict[str, Any]:
            task: dict[str, Any] = await demo.get(f"/tasks/{task_id}")
            return task

        async with asyncio.timeout(10):
            while (await read())["status"] != "completed":  # noqa: ASYNC110 (waiting for the engine's work)
                await asyncio.sleep(0.02)
        assert await demo.get("/engine") == {"running": True}
    finally:
        listening.cancel()
        await asyncio.gather(listening, return_exceptions=True)


def _work(ref: Ref) -> Any:
    from opsdesk_api.engine.messages import Work
    from opsdesk_api.engine.plan import Node

    return Work(ref, Node("work", "action", "Do the work"))


async def until(read: Any, want: Any, seconds: float = 5.0) -> None:
    async with asyncio.timeout(seconds):
        while await read() != want:  # noqa: ASYNC110 (waiting for the workflow, in another task)
            await asyncio.sleep(0.02)


async def messages(member: Member) -> list[str]:
    return [event["message"] for event in (await member.get("/activity", limit=100))["items"]]
