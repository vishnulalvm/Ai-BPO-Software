"""Tasks whose steps an AI model does, end to end: the engine, the agent runtime and a model that answers
from a script."""

import asyncio
from typing import Any
from uuid import UUID

import pytest
import sqlalchemy as sa

from opsdesk_api.core.db import Database
from opsdesk_api.engine import activities
from opsdesk_api.models import ModelCall, UsageRecord
from opsdesk_api.modules.agents.enums import ModelProvider
from opsdesk_api.runtime.chat import ChatReply, ChatRequest, Hear, KeyRejectedError

from .ai import Mine, assistant, did, says
from .conftest import Member
from .engine import running_engine
from .test_engine_runs import act, agent_named, approvals_of, at, careful_agent, log, new_agent, new_task, steps
from .test_workspace_writes import ACTION, TRIGGER, graph

pytestmark = pytest.mark.usefixtures("clean_database")

LEADS = "Score the new leads"
SCORED = did(
    "Scored 14 leads from the enquiry list.",
    result="14 leads scored. 3 are worth a call this week.",
    fields=[{"label": "Leads", "value": "14"}, {"label": "Worth a call", "value": "3"}],
    check={"ok": True, "text": "Every lead has a phone number."},
)
CHECKED = did("Read the scores once more: all 14 are there.")


def worker(request: ChatRequest) -> ChatReply:
    """Does the work, and then the step that follows it."""
    return CHECKED if "The step to do now: “Check the scores”" in request.turns[0].text else SCORED


async def scoring_agent(member: Member) -> dict[str, Any]:
    """An agent of two steps, on the provider that is on in the demo company."""
    drawn = graph(
        TRIGGER | {"id": "start"},
        ACTION | {"id": "work", "title": "Do the work", "config": {"instruction": "Score every lead."}},
        ACTION | {"id": "check", "title": "Check the scores"},
        {"id": "report", "kind": "notification", "title": "Report back"},
    )
    return await new_agent(member, "Scoring Agent", drawn)


async def test_an_agent_does_its_steps_and_the_task_shows_what_it_found(
    demo: Member, app_db: Database, admin_db: Database, dsn: str
) -> None:
    model = Mine(LEADS, worker)
    async with running_engine(app_db, dsn, model=model) as engine:
        scoring = await scoring_agent(demo)
        task_id = await new_task(demo, scoring, title=LEADS)
        done = await engine.until(demo, task_id, "completed")

    assert [(step["label"], step["state"], step["detail"]) for step in done["steps"]] == [
        ("Task received", "done", "Added by hand"),
        ("Do the work", "done", "Scored 14 leads from the enquiry list."),
        ("Check the scores", "done", "Read the scores once more: all 14 are there."),
        ("Report back", "done", "Told Asha in Opsdesk"),
    ]
    assert done["output"] == "14 leads scored. 3 are worth a call this week."
    assert [(row["label"], row["value"]) for row in done["fields"]] == [("Leads", "14"), ("Worth a call", "3")]
    assert done["validation"] == {"ok": True, "text": "Every lead has a phone number."}
    # The second step read what the first one found.
    work, check = model.asked
    assert "The step to do now: “Do the work”\nInstruction: " in work.turns[0].text
    assert "Step “Do the work”: Scored 14 leads from the enquiry list." in check.turns[0].text
    assert "Leads: 14" in check.turns[0].text
    assert "Result so far: 14 leads scored." in check.turns[0].text
    async with admin_db.session() as session:
        calls = (
            await session.scalars(sa.select(ModelCall).where(ModelCall.task_id == UUID(task_id)).order_by(ModelCall.at))
        ).all()
        used = (await session.scalars(sa.select(UsageRecord).where(UsageRecord.task_id == UUID(task_id)))).all()
    assert [(call.step, call.purpose, call.provider, str(call.agent_id)) for call in calls] == [
        ("work", "action", ModelProvider.CLAUDE, scoring["id"]),
        ("check", "action", ModelProvider.CLAUDE, scoring["id"]),
    ]
    assert sorted(record.step or "" for record in used) == ["Check the scores", "Do the work"]
    assert {record.actions for record in used} == {1}


@pytest.mark.parametrize("answer", ["No", "Yes"])
async def test_the_agent_decides_whether_a_person_is_asked(
    demo: Member, app_db: Database, dsn: str, answer: str
) -> None:
    def careful(request: ChatRequest) -> ChatReply:
        if request.answer_name == "Decision":
            return says({"settled": True, "answer": answer, "reason": "The amount is ₹18,400 and the vendor is known."})
        return assistant(request)

    async with running_engine(app_db, dsn, model=Mine("Post the invoice", careful)) as engine:
        task_id = await new_task(demo, await careful_agent(demo))
        if answer == "No":
            task = await engine.until(demo, task_id, "completed")
        else:
            task = await engine.until(demo, task_id, "waiting_approval")
        asked = await approvals_of(demo, task_id)

    check = next(step for step in task["steps"] if step["label"] == "Matches an approval rule?")
    assert check["detail"] == f"Took “{answer}”: The amount is ₹18,400 and the vendor is known."
    if answer == "No":
        # The approval step was passed by: it is not among the task's steps.
        assert [label for label, _ in steps(task)] == [
            "Task received",
            "Do the work",
            "Matches an approval rule?",
            "Save the result",
            "Report back",
        ]
        assert asked == []
    else:
        assert [(request["status"], request["action"]) for request in asked] == [("pending", "Save the result")]


async def test_a_provider_that_refuses_the_key_stops_the_task_until_it_is_mended(
    demo: Member, app_db: Database, dsn: str
) -> None:
    refused = KeyRejectedError(ModelProvider.CLAUDE, "401 invalid x-api-key")
    model = Mine(LEADS, refused, worker)
    async with running_engine(app_db, dsn, model=model) as engine:
        task_id = await new_task(demo, await agent_named(demo, "Sales Operations Agent"), title=LEADS)
        failed = await engine.until(demo, task_id, "failed")
        await act(demo, task_id, "retry")
        done = await engine.until(demo, task_id, "completed")

    sentence = "Claude did not accept Opsdesk's account. Tell Opsdesk support, then retry the task."
    assert failed["failure"] == sentence
    assert steps(failed)[1] == ("Do the work", "failed")
    assert f"Failed at “Do the work”: {sentence}" in log(failed)
    assert len(model.asked) == 2  # asked once, not three times: the same key would be refused again
    assert (done["failure"], done["steps"][1]["detail"]) == (None, "Scored 14 leads from the enquiry list.")


class Thinking:
    """A model that does not answer for the test's own task until the call is given up."""

    def __init__(self, title: str) -> None:
        self.title = title
        self.started, self.stopped = asyncio.Event(), asyncio.Event()

    async def complete(self, request: ChatRequest, hear: Hear | None = None) -> ChatReply:
        if f"Title: {self.title}\n" not in request.turns[0].text:
            return assistant(request)
        self.started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            self.stopped.set()
            raise
        raise AssertionError

    async def close(self) -> None: ...


async def test_cancelling_a_task_stops_the_model_call_it_waits_for(
    demo: Member, app_db: Database, admin_db: Database, dsn: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(activities, "HEARTBEAT_SECONDS", 0.05)
    model = Thinking(LEADS)
    async with running_engine(app_db, dsn, model=model) as engine:
        task_id = await new_task(demo, await agent_named(demo, "Sales Operations Agent"), title=LEADS)
        await engine.task(demo, task_id, at("Do the work"))
        await asyncio.wait_for(model.started.wait(), 5)

        await act(demo, task_id, "cancel")
        cancelled = await engine.until(demo, task_id, "cancelled")
        await asyncio.wait_for(model.stopped.wait(), 5)  # nobody waits for the answer: it is not paid for

    details: list[Any] = [step["detail"] for step in cancelled["steps"]]
    assert details[1] is None
