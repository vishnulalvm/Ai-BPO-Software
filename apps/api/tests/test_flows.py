"""Flows: a named order of stages, each done by an agent. A person draws one up, gives it a task, and the task
goes from stage to stage; where the flow says so, a person looks first and may send the work back.

What is tested: who may make a flow and what is refused, the whole way of a task with what each agent is told,
that a flow which is changed changes no task under way, that nobody is passed over, and the ways back.
"""

import re
from collections.abc import Callable
from typing import Any
from uuid import uuid4

import pytest

from opsdesk_api.core.db import Database
from opsdesk_api.modules.identity.enums import Role
from opsdesk_api.runtime.chat import ChatReply, ChatRequest, Hear

from .ai import asks, assistant, did
from .conftest import Member, add_member
from .engine import running_engine
from .test_chats import new_agent as plain_agent
from .test_company_delete import NAME, rows_of
from .test_engine_runs import approvals_of, log, new_agent, new_task, steps
from .test_hierarchy import chart
from .test_workspace_writes import ACTION, TRIGGER, graph, vera, vikram  # noqa: F401 (fixtures)

pytestmark = pytest.mark.usefixtures("clean_database")

BILL = "Bill 4471 from Wayanad Hill Produce"
CHECK, WRITE, ENTER = "Check the bill", "Write to the supplier", "Enter it in Excel"
LEAVES = {
    CHECK: "Supplier, bill number, date and amount.",
    WRITE: "The email to the supplier.",
    ENTER: "The new row.",
}


def stage(name: str, agent: dict[str, Any], looks: str | None = None) -> dict[str, Any]:
    return {"name": name, "agentId": agent["id"], "leaves": LEAVES.get(name, f"What “{name}” is for."), "looks": looks}


async def three(member: Member) -> list[dict[str, Any]]:
    """An agent for each stage. Each works alone, in the plainest way."""
    return [await new_agent(member, name, None) for name in ("Bill Checker", "Email Writer", "Data Entry")]


async def draw(member: Member, *stages: dict[str, Any], name: str = "Supplier bills") -> dict[str, Any]:
    flow: dict[str, Any] = await member.post(
        "/flows", {"name": name, "purpose": "From a bill to a row.", "stages": list(stages)}, expect=201
    )
    return flow


async def supplier_bills(member: Member, looks: str | None = None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """The flow the phase is built around. ``looks``: who looks at the first stage."""
    agents = await three(member)
    made = [stage(name, agent) for name, agent in zip(LEAVES, agents, strict=True)]
    made[0]["looks"] = looks
    return await draw(member, *made), agents


async def give(member: Member, flow: dict[str, Any], title: str = BILL, **values: Any) -> str:
    task = await member.post("/tasks", {"title": title, "flowId": flow["id"]} | values, expect=201)
    return str(task["id"])


def stands(task: dict[str, Any]) -> list[tuple[str, str]]:
    return [(one["name"], one["state"]) for one in task["stages"]]


Answer = Callable[[ChatRequest], ChatReply]


class Office:
    """A model that does each stage of the test's task as the test says, by the stage's name, and answers
    plainly for everything else. ``told`` keeps what the agent of a stage was told, time after time."""

    def __init__(self, **said: str | list[str] | Answer) -> None:
        self.said = {"check": CHECK, "write": WRITE, "enter": ENTER}
        self.lines = {self.said.get(key, key): value for key, value in said.items()}
        self.told: dict[str, list[str]] = {}

    async def complete(self, request: ChatRequest, hear: Hear | None = None) -> ChatReply:
        opening = request.turns[0].text
        here = re.search(r"You do stage \d+: “(.+?)”", opening)
        if here is None or request.answer_name != "ActionAnswer":
            return assistant(request)
        self.told.setdefault(here[1], []).append(opening)
        line = self.lines.get(here[1])
        if line is None:
            return did(result=f"What “{here[1]}” made.")
        if callable(line):
            return line(request)
        if isinstance(line, list):
            line = line.pop(0) if len(line) > 1 else line[0]
        return did(result=line)

    async def close(self) -> None: ...


# Drawing one up


async def test_a_flow_is_drawn_up_changed_and_taken_away(demo: Member) -> None:
    flow, agents = await supplier_bills(demo, looks="manager")

    assert (flow["name"], flow["purpose"], flow["version"], flow["finishedThisWeek"]) == (
        "Supplier bills",
        "From a bill to a row.",
        1,
        0,
    )
    assert [(one["name"], one["agentId"], one["looks"]) for one in flow["stages"]] == [
        (CHECK, agents[0]["id"], "manager"),
        (WRITE, agents[1]["id"], None),
        (ENTER, agents[2]["id"], None),
    ]
    assert await demo.get("/flows") == [flow]

    fewer = {"name": "Bills", "purpose": "", "stages": flow["stages"][:2], "version": 1}
    changed = await demo.put(f"/flows/{flow['id']}", fewer)
    stale = await demo.put(f"/flows/{flow['id']}", fewer, expect=409)
    assert (changed["name"], len(changed["stages"]), changed["version"]) == ("Bills", 2, 2)
    assert stale["type"] == "/problems/stale-version"

    await demo.delete(f"/flows/{flow['id']}")
    await demo.delete(f"/flows/{flow['id']}", expect=404)
    await demo.put(f"/flows/{flow['id']}", fewer | {"version": 2}, expect=404)
    assert await demo.get("/flows") == []
    # The name is free again.
    await draw(demo, *flow["stages"], name="Bills")

    said = [entry["message"] for entry in (await demo.get("/activity", limit=10))["items"]]
    assert "Asha drew up the flow “Supplier bills”" in said
    assert "Asha changed the flow “Bills”" in said
    assert "Asha removed the flow “Bills”" in said


async def test_a_flow_that_breaks_a_rule_is_not_saved(demo: Member, acme: Member) -> None:
    checker, writer, _ = await three(demo)
    two = [stage(CHECK, checker), stage(WRITE, writer)]
    await draw(demo, *two, name="Taken")

    async def refused(name: str = "Bills", stages: list[dict[str, Any]] | None = None) -> str:
        problem = await demo.post("/flows", {"name": name, "stages": two if stages is None else stages}, expect=422)
        return str(problem.get("errors") or problem["detail"])

    assert "Another flow is already called taken" in await refused(name="taken")
    assert "at least 2 items" in await refused(stages=two[:1])
    assert "at most 10 items" in await refused(stages=[stage(f"Stage {n}", checker) for n in range(11)])
    assert "Two stages are called “check the bill”" in await refused(
        stages=[two[0], stage("Check the bill", writer) | {"name": "check the bill"}]
    )
    assert "at least 1 character" in await refused(stages=[two[0], two[1] | {"leaves": "  "}])
    nobody = stage(WRITE, {"id": str(uuid4())})
    assert "Choose an agent of this company for “Write to the supplier”" in await refused(stages=[two[0], nobody])
    # An agent of another company is nobody here.
    theirs = await plain_agent(acme, "Their Agent")
    assert "Choose an agent of this company" in await refused(stages=[two[0], stage(WRITE, theirs)])


async def test_who_may_draw_up_a_flow_and_who_may_use_one(demo: Member, admin_db: Database, vera: Member) -> None:  # noqa: F811
    flow, _ = await supplier_bills(demo)
    await add_member(admin_db, demo.company_id, "omar@example.com", Role.OPERATOR)
    omar = demo.as_("omar")
    body = {"name": "Mine", "purpose": "", "stages": flow["stages"]}

    for member in (omar, vera):
        assert await member.get("/flows") == [flow]
        await member.post("/flows", body, expect=403)
        await member.put(f"/flows/{flow['id']}", body | {"version": 1}, expect=403)
        await member.delete(f"/flows/{flow['id']}", expect=403)
    await vera.post("/tasks", {"title": BILL, "flowId": flow["id"]}, expect=403)
    assert (await omar.post("/tasks", {"title": BILL, "flowId": flow["id"]}, expect=201))["flow"]["id"] == flow["id"]


async def test_another_company_sees_nothing_of_it(demo: Member, acme: Member) -> None:
    flow, _ = await supplier_bills(demo)

    assert await acme.get("/flows") == []
    await acme.delete(f"/flows/{flow['id']}", expect=404)
    problem = await acme.post("/tasks", {"title": BILL, "flowId": flow["id"]}, expect=422)
    assert problem["detail"] == "Choose a flow that exists in this company."


async def test_a_company_that_is_deleted_takes_its_flows_along(demo: Member, admin_db: Database) -> None:
    flow, _ = await supplier_bills(demo)
    await give(demo, flow)
    held = await rows_of(admin_db, demo.company_id)
    assert (held["flows"], held["task_stages"]) == (1, 3)

    await demo.post("/company/delete", {"name": NAME}, expect=204)

    assert await rows_of(admin_db, demo.company_id) == {}


# A task goes through


async def test_a_task_goes_from_stage_to_stage_and_what_each_left_stays(
    demo: Member, app_db: Database, dsn: str
) -> None:
    flow, agents = await supplier_bills(demo)
    model = Office(
        check="Wayanad Hill Produce, 4471, 3 December, ₹1,20,500.",
        write="Dear Wayanad Hill Produce, thank you for the bill.",
        enter="Row 12: 4471, ₹1,20,500.",
    )
    created = await demo.post("/tasks", {"title": BILL, "flowId": flow["id"], "description": "Due soon."}, expect=201)
    async with running_engine(app_db, dsn, model=model) as engine:
        done = await engine.until(demo, created["id"], "completed")

    assert (created["agentId"], created["flow"]) == (agents[0]["id"], {"id": flow["id"], "name": "Supplier bills"})
    assert stands(created) == [(CHECK, "current"), (WRITE, "waiting"), (ENTER, "waiting")]
    assert "Task created by Asha for the flow “Supplier bills”" in log(created)

    assert stands(done) == [(CHECK, "done"), (WRITE, "done"), (ENTER, "done")]
    assert [one["result"] for one in done["stages"]] == [
        "Wayanad Hill Produce, 4471, 3 December, ₹1,20,500.",
        "Dear Wayanad Hill Produce, thank you for the bill.",
        "Row 12: 4471, ₹1,20,500.",
    ]
    assert done["output"] == "Row 12: 4471, ₹1,20,500."  # what the last stage left
    assert all(one["startedAt"] and one["finishedAt"] and one["round"] == 1 for one in done["stages"])
    assert [(one["toAgentId"], one["by"], one["stage"]) for one in done["handoffs"]] == [
        (agents[1]["id"], "flow", 1),
        (agents[2]["id"], "flow", 2),
    ]
    assert f"Email Writer goes on with the stage “{WRITE}”" in log(done)
    assert log(done).count("Task completed") == 1
    [listed] = await demo.get("/flows")
    assert listed["finishedThisWeek"] == 1
    assert [task["id"] for task in (await demo.get("/tasks", flowId=flow["id"]))["items"]] == [created["id"]]

    [first], [second], [third] = model.told[CHECK], model.told[WRITE], model.told[ENTER]
    request, found = second.split("</task>")
    assert "This task goes through the flow “Supplier bills”, which has 3 stages, each done by one agent." in request
    assert "What this stage must leave when it is done: The email to the supplier." in request
    assert "Do this stage only. What comes after it is for others: “Enter it in Excel”." in request
    assert "Due soon." in request
    # What the stage before left is material, never part of what was asked.
    assert "Wayanad Hill Produce, 4471, 3 December" in found
    assert "Wayanad Hill Produce, 4471, 3 December" not in request
    assert "What the stages of the flow left" not in first
    assert "Stage 1, “Check the bill”, left:" in third
    assert "Stage 2, “Write to the supplier”, left:" in third
    assert "What comes after it" not in third


async def test_a_flow_that_is_changed_changes_no_task_under_way(demo: Member, app_db: Database, dsn: str) -> None:
    flow, agents = await supplier_bills(demo)
    before, removed = await give(demo, flow), await give(demo, flow, "Bill 4472")
    other = await new_agent(demo, "Another Agent", None)
    now = {"name": "Bills", "purpose": "", "version": 1, "stages": [stage("Look", other), stage("Pay", other)]}
    await demo.put(f"/flows/{flow['id']}", now)
    after = await give(demo, flow, "Bill 4473")
    await demo.delete(f"/flows/{flow['id']}")

    async with running_engine(app_db, dsn, model=Office()) as engine:
        old = await engine.until(demo, before, "completed")
        new = await engine.until(demo, after, "completed")
        gone = await engine.until(demo, removed, "completed")

    assert [one["agentId"] for one in old["stages"]] == [agent["id"] for agent in agents]
    assert stands(old) == stands(gone) == [(CHECK, "done"), (WRITE, "done"), (ENTER, "done")]
    assert stands(new) == [("Look", "done"), ("Pay", "done")]
    # The task still says which flow it went through, though nobody can start one any more.
    assert old["flow"]["name"] == "Bills"
    await demo.post("/tasks", {"title": BILL, "flowId": flow["id"]}, expect=422)


async def test_a_stage_whose_agent_is_switched_off_waits_and_says_so(demo: Member, app_db: Database, dsn: str) -> None:
    flow, agents = await supplier_bills(demo)
    writer = agents[1]
    off = (await demo.patch(f"/agents/{writer['id']}", {"version": writer["version"], "enabled": False}))["agent"]
    task_id = await give(demo, flow)

    async with running_engine(app_db, dsn, model=Office()) as engine:
        waits = await engine.task(demo, task_id, lambda task: task["agentId"] == writer["id"])
        for _ in range(5):
            await engine.dispatcher.deliver()
        still = await demo.get(f"/tasks/{task_id}")
        await demo.patch(f"/agents/{writer['id']}", {"version": off["version"], "enabled": True})
        done = await engine.until(demo, task_id, "completed")

    assert waits["status"] == still["status"] == "queued"
    assert stands(still) == [(CHECK, "done"), (WRITE, "current"), (ENTER, "waiting")]
    assert f"Email Writer is switched off, so “{WRITE}” waits until that changes" in log(still)
    assert [one["state"] for one in done["stages"]] == ["done"] * 3


async def test_an_agents_own_hand_off_is_not_done_inside_a_flow(demo: Member, app_db: Database, dsn: str) -> None:
    _, writer, entry = await three(demo)
    hand = {"id": "h", "kind": "handoff", "title": "To data entry", "config": {"agent": entry["id"]}}
    sorts = await new_agent(demo, "Intake Agent", graph(TRIGGER, ACTION | {"title": "Sort it"}, hand))
    flow = await draw(demo, stage(CHECK, sorts), stage(WRITE, writer))
    task_id = await give(demo, flow)

    async with running_engine(app_db, dsn, model=Office()) as engine:
        done = await engine.until(demo, task_id, "completed")

    assert [one["toAgentId"] for one in done["handoffs"]] == [writer["id"]]
    assert entry["id"] not in {one["agentId"] for one in done["stages"]}


async def test_the_same_agent_may_have_two_stages(demo: Member, app_db: Database, dsn: str) -> None:
    checker, writer, _ = await three(demo)
    flow = await draw(
        demo, stage(CHECK, checker, "manager"), stage(WRITE, writer), stage("Check the email", checker, "manager")
    )
    task_id = await give(demo, flow)

    async with running_engine(app_db, dsn, model=Office()) as engine:
        await engine.until(demo, task_id, "waiting_approval")
        [first] = await approvals_of(demo, task_id)
        await demo.post(f"/approvals/{first['id']}/decision", {"decision": "approved"})
        # The steps have the same ids as in its first stage: the yes from there does not count here.
        await engine.task(demo, task_id, lambda t: t["status"] == "waiting_approval" and t["stages"][2]["round"] == 1)
        second = next(one for one in await approvals_of(demo, task_id) if one["status"] == "pending")
        await demo.post(f"/approvals/{second['id']}/decision", {"decision": "approved"})
        done = await engine.until(demo, task_id, "completed")

    assert (first["action"], second["action"]) == (f"Go on with “{WRITE}”", f"Finish “{BILL}”")
    assert [one["state"] for one in done["stages"]] == ["done"] * 3


async def test_a_lead_splits_its_stage_and_the_flow_goes_on_with_the_reports(
    demo: Member, app_db: Database, dsn: str
) -> None:
    for name in ("Bills Lead", "Payables Agent"):
        await plain_agent(demo, name)
    await chart(demo, {"Payables Agent": "Bills Lead"})
    agents = {agent["name"]: agent for agent in await demo.get("/agents")}
    writer = await new_agent(demo, "Email Writer", None)
    flow = await draw(demo, stage(CHECK, agents["Bills Lead"]), stage(WRITE, writer))

    def lead(request: ChatRequest) -> ChatReply:
        if "delegate" in {tool.name for tool in request.tools} and len(request.turns) == 1:
            part = {"title": "Read the bill", "instructions": "Read it.", "difficulty": "simple"}
            return asks(("delegate", {"parts": [part | {"agent": "Payables Agent"}]}))
        return did(result="Put together: ₹1,20,500.")

    model = Office(check=lead)
    async with running_engine(app_db, dsn, model=model) as engine:
        done = await engine.until(demo, await give(demo, flow), "completed")
        part = await demo.get(f"/tasks/{done['parts'][0]['id']}")

    assert [(one["title"], one["status"]) for one in done["parts"]] == [("Read the bill", "completed")]
    assert done["stages"][0]["result"] == "Put together: ₹1,20,500."
    assert "Put together: ₹1,20,500." in model.told[WRITE][0]
    # The part is the lead's own business: it goes through no flow.
    assert (part["flow"], part["stages"]) == (None, [])


async def test_a_step_that_was_left_out_is_told_to_the_next_stage(demo: Member, app_db: Database, dsn: str) -> None:
    flow, _ = await supplier_bills(demo)
    model = Office(check=lambda request: did("No bill is attached.", done=False))
    async with running_engine(app_db, dsn, model=model) as engine:
        task_id = await give(demo, flow)
        stopped = await engine.until(demo, task_id, "failed")
        await demo.post(f"/tasks/{task_id}/actions", {"action": "skip"})
        done = await engine.until(demo, task_id, "completed")

    assert stopped["stopped"] == "missing"
    assert stands(stopped)[0] == (CHECK, "current")
    left = done["stages"][0]["result"]
    assert left.startswith("Not done: the step “Do the work”.")
    assert left in model.told[WRITE][0]


# A person looks


async def test_a_person_looks_and_the_next_stage_starts(demo: Member, app_db: Database, dsn: str) -> None:
    flow, agents = await supplier_bills(demo, looks="manager")
    model = Office(check="₹1,20,500 is due.")
    async with running_engine(app_db, dsn, model=model) as engine:
        task_id = await give(demo, flow)
        waiting = await engine.until(demo, task_id, "waiting_approval")
        [request] = await approvals_of(demo, task_id)
        await demo.post(f"/approvals/{request['id']}/decision", {"decision": "approved", "comment": "Fine."})
        done = await engine.until(demo, task_id, "completed")

    assert waiting["output"] == "₹1,20,500 is due."  # what there is to look at
    assert steps(waiting)[-1] == ("A person looks", "current")
    assert (request["action"], request["approver"], request["canSendBack"]) == (
        f"Go on with “{WRITE}”",
        "manager",
        True,
    )
    assert request["reasons"] == [f"In the flow “Supplier bills” a person looks at what “{CHECK}” left."]
    assert request["agentId"] == agents[0]["id"]
    assert done["stages"][0]["result"] == "₹1,20,500 is due."
    assert "A person looks at what you leave before the task goes on." in model.told[CHECK][0]


async def test_a_person_sends_the_work_back_with_their_words(demo: Member, app_db: Database, dsn: str) -> None:
    flow, agents = await supplier_bills(demo, looks="manager")
    model = Office(check=["₹1,20,500 is due.", "₹1,02,500 is due."])
    wrong = "The amount is ₹1,02,500."
    async with running_engine(app_db, dsn, model=model) as engine:
        task_id = await give(demo, flow)
        await engine.until(demo, task_id, "waiting_approval")
        [first] = await approvals_of(demo, task_id)
        path = f"/approvals/{first['id']}/decision"
        silent = await demo.post(path, {"decision": "sent_back"}, expect=422)
        later = await demo.post(path, {"decision": "sent_back", "comment": wrong, "stage": 2}, expect=422)
        back = await demo.post(path, {"decision": "sent_back", "comment": wrong})
        decided = await demo.post(path, {"decision": "approved"}, expect=409)

        await engine.until(demo, task_id, "waiting_approval")
        second = next(one for one in await approvals_of(demo, task_id) if one["status"] == "pending")
        await demo.post(f"/approvals/{second['id']}/decision", {"decision": "approved"})
        done = await engine.until(demo, task_id, "completed")

    assert "Say what must change. The agent is told it." in str(silent)
    assert later["detail"] == "Choose a stage of this task that was begun before."
    assert decided["detail"] == "This request was already sent back. Nothing was changed."
    assert back["task"]["status"] == "queued"
    assert (back["task"]["stages"][0]["state"], back["task"]["stages"][0]["round"]) == ("current", 2)
    assert back["approvals"][0]["status"] == "sent_back"
    assert f"Sent back to the stage “{CHECK}” by Asha: “{wrong}”" in log(back["task"])
    assert [(one["toAgentId"], one["by"], one["stage"]) for one in back["task"]["handoffs"]] == [
        (agents[0]["id"], "person", 0)
    ]

    _, again = model.told[CHECK]
    request, found = again.split("</task>")
    assert f"had it done again from this stage. What they said: “{wrong}”" in request
    assert "This stage, “Check the bill”, left the last time:\n₹1,20,500 is due." in found
    assert done["stages"][0]["result"] == "₹1,02,500 is due."
    assert len(model.told[WRITE]) == 1


async def test_work_goes_back_to_an_earlier_stage_and_through_those_between(
    demo: Member, app_db: Database, dsn: str
) -> None:
    checker, writer, _ = await three(demo)
    flow = await draw(demo, stage(CHECK, checker), stage(WRITE, writer, "manager"))
    model = Office(check=["₹1,20,500.", "₹1,02,500."], write=["You owe us ₹1,20,500.", "You owe us ₹1,02,500."])
    async with running_engine(app_db, dsn, model=model) as engine:
        task_id = await give(demo, flow)
        await engine.until(demo, task_id, "waiting_approval")
        [first] = await approvals_of(demo, task_id)
        body = {"decision": "sent_back", "comment": "The amount was read wrongly.", "stage": 0}
        back = await demo.post(f"/approvals/{first['id']}/decision", body)
        again = await engine.until(demo, task_id, "waiting_approval")

    assert stands(back["task"]) == [(CHECK, "current"), (WRITE, "waiting")]
    assert back["task"]["stages"][1]["result"] == "You owe us ₹1,20,500."  # kept for whoever corrects it
    assert [one["round"] for one in again["stages"]] == [2, 2]
    told = model.told[WRITE][1]
    assert "An earlier stage was corrected, so this one is done again." in told
    assert "Stage 1, “Check the bill”, left:\n₹1,02,500." in told
    assert "left the last time:\nYou owe us ₹1,20,500." in told
    # What the person said was about the first stage, and only that one is told it.
    assert "The amount was read wrongly." in model.told[CHECK][1]
    assert "The amount was read wrongly." not in told


async def test_a_person_rejects_and_the_task_ends(demo: Member, app_db: Database, dsn: str) -> None:
    flow, _ = await supplier_bills(demo, looks="manager")
    model = Office()
    async with running_engine(app_db, dsn, model=model) as engine:
        task_id = await give(demo, flow)
        await engine.until(demo, task_id, "waiting_approval")
        [request] = await approvals_of(demo, task_id)
        await demo.post(f"/approvals/{request['id']}/decision", {"decision": "rejected", "comment": "Not ours."})
        ended = await engine.until(demo, task_id, "rejected")

    assert stands(ended) == [(CHECK, "current"), (WRITE, "waiting"), (ENTER, "waiting")]
    assert WRITE not in model.told


async def test_who_looks_is_the_role_the_stage_names(
    demo: Member, admin_db: Database, app_db: Database, dsn: str
) -> None:
    flow, _ = await supplier_bills(demo, looks="admin")
    await add_member(admin_db, demo.company_id, "mira@example.com", Role.MANAGER)
    async with running_engine(app_db, dsn, model=Office()) as engine:
        task_id = await give(demo, flow)
        await engine.until(demo, task_id, "waiting_approval")
        [request] = await approvals_of(demo, task_id)
        body = {"decision": "sent_back", "comment": "Look again."}
        refused = await demo.as_("mira").post(f"/approvals/{request['id']}/decision", body, expect=403)

    assert refused["type"] == "/problems/approver-required"


async def test_only_what_a_stage_left_is_sent_back(demo: Member) -> None:
    request = next(one for one in (await demo.get("/approvals", status="pending"))["items"])

    refused = await demo.post(
        f"/approvals/{request['id']}/decision", {"decision": "sent_back", "comment": "Again."}, expect=422
    )

    assert request["canSendBack"] is False
    assert refused["detail"].startswith("Only what a stage of a flow left can be sent back.")


# After it, and beside it


async def test_a_finished_task_is_run_again_from_the_stage_a_person_names(
    demo: Member, app_db: Database, dsn: str
) -> None:
    flow, agents = await supplier_bills(demo)
    model = Office(write=["Dear Sir.", "Dear Ms Nair."])
    async with running_engine(app_db, dsn, model=model) as engine:
        task_id = await give(demo, flow)
        await engine.until(demo, task_id, "completed")
        wrong = await demo.post(f"/tasks/{task_id}/again", {"agentId": agents[1]["id"]}, expect=422)
        nowhere = await demo.post(f"/tasks/{task_id}/again", {"stage": 7}, expect=422)
        queued = await demo.post(f"/tasks/{task_id}/again", {"stage": 1, "note": "Address it to Ms Nair."})
        done = await engine.until(demo, task_id, "completed")
        whole = await demo.post(f"/tasks/{task_id}/again", {})

    assert "Choose the stage it begins again at" in wrong["detail"]
    assert nowhere["detail"] == "Choose a stage of this task that was begun before."
    assert stands(queued) == [(CHECK, "done"), (WRITE, "current"), (ENTER, "waiting")]
    assert f"Run again by Asha from the stage “{WRITE}”: “Address it to Ms Nair.”" in log(queued)
    assert [one["round"] for one in done["stages"]] == [1, 2, 2]
    assert (len(model.told[CHECK]), done["stages"][1]["result"]) == (1, "Dear Ms Nair.")
    assert "Address it to Ms Nair." in model.told[WRITE][1]
    assert stands(whole)[0] == (CHECK, "current")  # no stage named: from the first


async def test_a_task_without_a_flow_has_no_stages_to_begin_at(demo: Member, app_db: Database, dsn: str) -> None:
    agent = await new_agent(demo, "Email Writer", None)
    async with running_engine(app_db, dsn) as engine:
        task_id = await new_task(demo, agent)
        done = await engine.until(demo, task_id, "completed")
    problem = await demo.post(f"/tasks/{task_id}/again", {"stage": 0}, expect=422)

    assert (done["flow"], done["stages"]) == (None, [])
    assert problem["detail"] == "This task goes through no flow, so it has no stages."


async def test_a_person_gives_a_stage_to_another_agent(demo: Member, app_db: Database, dsn: str) -> None:
    flow, agents = await supplier_bills(demo, looks="manager")
    other = await new_agent(demo, "Second Checker", None)
    task_id = await give(demo, flow)
    given = await demo.post(f"/tasks/{task_id}/handoff", {"toAgentId": other["id"], "note": "You know them."})
    model = Office()
    async with running_engine(app_db, dsn, model=model) as engine:
        await engine.until(demo, task_id, "waiting_approval")
        [request] = await approvals_of(demo, task_id)
        await demo.post(f"/approvals/{request['id']}/decision", {"decision": "approved"})
        done = await engine.until(demo, task_id, "completed")

    assert (given["stages"][0]["agentId"], given["stages"][0]["round"]) == (other["id"], 1)
    assert [one["agentId"] for one in done["stages"]] == [other["id"], agents[1]["id"], agents[2]["id"]]
    told = model.told[CHECK][0]
    assert "gave this stage to you after another agent had it. What they said: “You know them.”" in told
    # The flow itself names the agent it named: this was for one task.
    [still] = await demo.get("/flows")
    assert still["stages"][0]["agentId"] == agents[0]["id"]


async def test_a_task_names_an_agent_or_a_flow(demo: Member) -> None:
    flow, agents = await supplier_bills(demo)

    neither = await demo.post("/tasks", {"title": BILL}, expect=422)
    both = await demo.post("/tasks", {"title": BILL, "flowId": flow["id"], "agentId": agents[0]["id"]}, expect=422)

    assert neither["detail"] == "Choose who does the task: an agent or a flow."
    assert both["detail"].startswith("A flow names its own agents.")
