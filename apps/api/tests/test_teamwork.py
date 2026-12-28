"""A team that works in order: parts that build on each other, a lead that sees what came of them and decides
what follows, and work that is corrected and then checked again.

What is tested: a part waits on the board for what it builds on and is given its report and files, parts that
wait for nothing work at the same time, a lead gives out more after it read the reports, what builds on a part
that goes back is done again by itself, and nothing is given out twice.
"""

import re
from collections.abc import Callable
from typing import Any
from uuid import UUID

import pytest
import sqlalchemy as sa
from fastapi import FastAPI

from opsdesk_api.core.config import Settings
from opsdesk_api.core.db import Database
from opsdesk_api.engine.messages import At, Outcome, Ref
from opsdesk_api.engine.runs import RunService
from opsdesk_api.runtime.chat import ChatReply, ChatRequest, Hear
from opsdesk_api.runtime.connectors import Hands
from opsdesk_api.runtime.leading import MOST_PARTS

from .ai import Scripted, asks, assistant, did, says
from .conftest import Member
from .engine import running_engine
from .test_ai_documents import hands  # noqa: F401 (the fixture)
from .test_chats import answer_with, ask, new_agent, results
from .test_engine_runs import new_agent as drawn_agent
from .test_engine_runs import new_task
from .test_hierarchy import by_name, chart, refuses
from .test_workspace_writes import ACTION, TRIGGER, graph

pytestmark = pytest.mark.usefixtures("clean_database")

APP = "Build the ordering app"
LEAD, DESIGNER, FRONT, BACK, TESTER = "Team Lead", "Designer", "Front End", "Back End", "Tester"
DESIGN, SCREENS, SERVER, TEST = "Design the screens", "Build the screens", "Build the server", "Test the app"

type Line = Callable[[dict[str, str]], ChatReply]
type Worker = Callable[[ChatRequest, int], ChatReply]


class Crew:
    """A model that plays a lead and its agents. ``lead``: what the lead does each time its step begins, told
    the references of the parts there are, by title. ``work``: what an agent does with a part of this title, told
    which time it is."""

    def __init__(self, *lead: Line, title: str = APP, work: dict[str, Worker] | None = None) -> None:
        self.title, self.lines = title, list(lead)
        self.work = work or {}
        self.led: list[ChatRequest] = []
        self.done: list[tuple[str, str]] = []  # each part that was begun, with what its agent was told

    async def complete(self, request: ChatRequest, hear: Hear | None = None) -> ChatReply:
        opening = request.turns[0].text
        if request.answer_name != "ActionAnswer":
            return assistant(request)
        if f"Title: {self.title}\n" in opening:
            if len(request.turns) > 1:
                return did("Noted.")
            self.led.append(request)
            reports = re.findall(r"([A-Z]+-\d+) \(.*\n<.*\nAgent: .*\nPart: (.*)", opening)
            return self.lines.pop(0)({title: ref for ref, title in reports})
        if "This is a part of a larger task" not in opening:
            return assistant(request)
        title = re.search(r"Title: (.*)", opening)[1]  # type: ignore[index]
        if len(request.turns) == 1:
            self.done.append((title, opening))
        do = self.work.get(title)
        times = sum(name == title for name, _ in self.done)
        return do(request, times) if do else did(result=f"{title}: done, time {times}.")

    async def close(self) -> None: ...

    @property
    def order(self) -> list[str]:
        return [title for title, _ in self.done]

    def told(self, title: str) -> list[str]:
        return [opening for name, opening in self.done if name == title]


def piece(agent: str, title: str, *after: str) -> dict[str, Any]:
    return {"agent": agent, "title": title, "instructions": f"Do it: {title}", "difficulty": "simple", "after": after}


def gives(*pieces: dict[str, Any]) -> Line:
    return lambda _: asks(("delegate", {"parts": [one | {"after": list(one["after"])} for one in pieces]}))


def sends_back(title: str, note: str) -> Line:
    return lambda refs: asks(("send_back", {"reference": refs[title], "note": note}))


def writes(result: str) -> Line:
    return lambda _: did("Put it together.", result=result)


async def team(member: Member) -> dict[str, dict[str, Any]]:
    for name in (LEAD, DESIGNER, FRONT, BACK, TESTER):
        await new_agent(member, name)
    await chart(member, dict.fromkeys((DESIGNER, FRONT, BACK, TESTER), LEAD))
    return await by_name(member)


def stand(task: dict[str, Any]) -> dict[str, str]:
    return {part["title"]: part["status"] for part in task["parts"]}


WHOLE = gives(
    piece(DESIGNER, DESIGN),
    piece(FRONT, SCREENS, DESIGN),
    piece(BACK, SERVER, DESIGN),
    piece(TESTER, TEST, SCREENS, SERVER),
)


async def test_a_team_works_in_the_order_its_lead_plans(demo: Member, app_db: Database, dsn: str) -> None:
    agents = await team(demo)
    model = Crew(WHOLE, writes("The app is ready."))
    async with running_engine(app_db, dsn, model=model) as engine:
        task_id = await new_task(demo, agents[LEAD], APP)
        done = await engine.until(demo, task_id, "completed")

    assert model.order[0] == DESIGN
    assert set(model.order[1:3]) == {SCREENS, SERVER}
    assert model.order[3:] == [TEST]
    assert done["output"] == "The app is ready."
    # Each is told what the parts before it left, and only those it builds on.
    [screens], [test] = model.told(SCREENS), model.told(TEST)
    assert "What this part builds on." in screens
    assert f"{DESIGN}: done, time 1." in screens
    assert f"{SCREENS}: done, time 1." in test
    assert f"{SERVER}: done, time 1." in test
    assert f"{DESIGN}: done, time 1." not in test
    assert "What this part builds on." not in model.told(DESIGN)[0]
    # The lead is asked twice: to plan, and when everything is in.
    assert len(model.led) == 2
    parts = {part["title"]: part for part in done["parts"]}
    assert parts[TEST]["after"] == sorted([parts[SCREENS]["id"], parts[SERVER]["id"]])
    detail = await demo.get(f"/tasks/{parts[SCREENS]['id']}")
    assert [(on["title"], on["status"]) for on in detail["buildsOn"]] == [(DESIGN, "completed")]


async def test_a_part_waits_on_the_board_until_what_it_builds_on_is_done(
    demo: Member, app_db: Database, dsn: str
) -> None:
    agents = await team(demo)
    model = Crew(WHOLE, writes("Without a design."), work={DESIGN: lambda request, _: refuses(request)})
    async with running_engine(app_db, dsn, model=model) as engine:
        task_id = await new_task(demo, agents[LEAD], APP)
        # A part that failed has not reported: a person retries it or gives it up, and the others wait.
        task = await engine.task(demo, task_id, lambda t: stand(t).get(DESIGN) == "failed")
        await engine.dispatcher.deliver()
        assert stand(task) == {DESIGN: "failed", SCREENS: "queued", SERVER: "queued", TEST: "queued"}
        parts = {part["title"]: part["id"] for part in task["parts"]}
        waiting = await demo.get(f"/tasks/{parts[SCREENS]}")
        assert waiting["buildsOn"][0]["status"] == "failed"
        assert any(event["message"].startswith("It builds on ") for event in waiting["events"])
        assert model.order == [DESIGN]

        await demo.post(f"/tasks/{parts[DESIGN]}/actions", {"action": "cancel"})
        done = await engine.until(demo, task_id, "completed")
    # Nobody waits for ever for what a person gave up: the others go on, and know that it is not there.
    assert "a person cancelled it" in model.told(SCREENS)[0]
    assert stand(done) == {DESIGN: "cancelled", SCREENS: "completed", SERVER: "completed", TEST: "completed"}


async def test_what_builds_on_a_corrected_part_is_done_again(demo: Member, app_db: Database, dsn: str) -> None:
    """The tester finds a fault. The lead sends the screens back, and the test is made again by itself."""
    agents = await team(demo)

    def tests(_: ChatRequest, time: int) -> ChatReply:
        return did(result="The order button does nothing." if time == 1 else "Everything works.")

    model = Crew(
        WHOLE,
        sends_back(SCREENS, "The order button does nothing."),
        writes("The app is ready and tested."),
        work={TEST: tests},
    )
    async with running_engine(app_db, dsn, model=model) as engine:
        done = await engine.until(demo, await new_task(demo, agents[LEAD], APP), "completed")

    assert model.order[4:] == [SCREENS, TEST]  # neither the design nor the server
    assert "What it said: “The order button does nothing.”" in model.told(SCREENS)[1]
    again = model.told(TEST)[1]
    assert "What this part builds on was corrected after you had done it." in again
    assert f"{SCREENS}: done, time 2." in again
    assert f"{SCREENS}: done, time 1." not in again
    assert "Everything works." in model.led[2].turns[0].text
    # Only the part that was wrong counts as sent back.
    parts = {part["title"]: part for part in done["parts"]}
    assert (parts[SCREENS]["sentBack"], parts[TEST]["sentBack"]) == (1, 0)
    test = await demo.get(f"/tasks/{parts[TEST]['id']}")
    assert "Done again, because what it builds on is corrected" in [event["message"] for event in test["events"]]


async def test_a_lead_decides_what_follows_when_it_has_seen_a_result(demo: Member, app_db: Database, dsn: str) -> None:
    agents = await team(demo)
    model = Crew(
        gives(piece(DESIGNER, DESIGN)),
        lambda refs: gives(piece(FRONT, SCREENS, refs[DESIGN]), piece(TESTER, TEST, SCREENS))(refs),
        # Both at once: a correction, and something new that builds on it.
        lambda refs: asks(
            ("send_back", {"reference": refs[SCREENS], "note": "Too slow."}),
            ("delegate", {"parts": [piece(BACK, SERVER) | {"after": [SCREENS.upper()]}]}),
        ),
        writes("Ready."),
    )
    async with running_engine(app_db, dsn, model=model) as engine:
        done = await engine.until(demo, await new_task(demo, agents[LEAD], APP), "completed")

    assert model.order[:4] == [DESIGN, SCREENS, TEST, SCREENS]
    assert sorted(model.order[4:]) == [SERVER, TEST]
    assert f"{DESIGN}: done, time 1." in model.told(SCREENS)[0]
    assert f"{SCREENS}: done, time 2." in model.told(SERVER)[0]
    assert len(done["parts"]) == 4
    assert "(11 more at most)" in model.led[1].turns[0].text
    log = [event["message"] for event in done["events"]]
    assert sum(" a part: " in line for line in log) == 4


async def test_a_later_step_of_the_lead_can_still_send_work_back(demo: Member, app_db: Database, dsn: str) -> None:
    """The team designer may give a lead a step to split the work and another one to check it."""
    await new_agent(demo, FRONT)
    steps = graph(
        TRIGGER | {"id": "start"},
        ACTION | {"id": "split", "title": "Split the task"},
        ACTION | {"id": "check", "title": "Check the reports"},
        edges=[("start", "split"), ("split", "check")],
    )
    await drawn_agent(demo, LEAD, steps)
    await chart(demo, {FRONT: LEAD})
    model = Crew(
        gives(piece(FRONT, SCREENS)),
        lambda _: did("Split it."),
        sends_back(SCREENS, "The basket is missing."),
        writes("Checked."),
    )
    async with running_engine(app_db, dsn, model=model) as engine:
        task_id = await new_task(demo, (await by_name(demo))[LEAD], APP)
        done = await engine.until(demo, task_id, "completed")
    assert (done["output"], done["parts"][0]["sentBack"]) == ("Checked.", 1)
    assert "The step to do now: “Check the reports”" in model.led[2].turns[0].text
    assert f"{SCREENS}: done, time 1." in model.led[2].turns[0].text
    assert f"{SCREENS}: done, time 2." in model.led[3].turns[0].text


def makes(name: str, text: str) -> ChatReply:
    return asks(("create_document", {"name": name, "title": name, "text": text}))


async def test_files_go_from_one_part_to_the_next_as_they_are_now(
    demo: Member,
    app_db: Database,
    dsn: str,
    hands: Hands,  # noqa: F811 (the fixture)
) -> None:
    agents = await team(demo)

    def designs(request: ChatRequest, time: int) -> ChatReply:
        return makes("Screens.txt", f"Version {time}") if len(request.turns) == 1 else did(result=f"Drawn, {time}.")

    def builds(request: ChatRequest, time: int) -> ChatReply:
        if len(request.turns) == 1:
            return asks(("read_file", {"name": "Screens.txt", "part": 1}))
        return did(result=f"Built from: {results(request)[0]}")

    model = Crew(
        gives(piece(DESIGNER, DESIGN), piece(FRONT, SCREENS, DESIGN)),
        sends_back(DESIGN, "Bigger buttons."),
        writes("Ready."),
        work={DESIGN: designs, SCREENS: builds},
    )
    async with running_engine(app_db, dsn, model=model, hands=hands) as engine:
        done = await engine.until(demo, await new_task(demo, agents[LEAD], APP), "completed")
        screens = await demo.get(f"/tasks/{done['parts'][1]['id']}")
    assert "Version 2" in screens["output"]
    # One file each, the new one, and it was not taken for something the second agent made.
    assert [file["name"] for file in screens["files"]] == ["Screens.txt"]
    assert [file["id"] for file in done["files"]] == [file["id"] for file in screens["files"]]
    assert "This work was done before, and these files are from then" not in str(model.told(SCREENS))


async def test_a_plan_that_cannot_work_gives_nothing_out(demo: Member, app_db: Database, dsn: str) -> None:
    agents = await team(demo)
    heard: list[str] = []
    wrong = [
        ([piece(FRONT, SCREENS, TEST), piece(TESTER, TEST, SCREENS)], "These parts wait for each other"),
        ([piece(FRONT, SCREENS, "The plan")], "“The plan” is no other part of this call"),
        ([piece(FRONT, SCREENS, SCREENS)], f"“{SCREENS}” is no other part of this call"),
        ([piece(FRONT, SCREENS), piece(BACK, SCREENS)], "Two parts have the same title."),
    ]

    class Clumsy(Crew):
        async def complete(self, request: ChatRequest, hear: Hear | None = None) -> ChatReply:
            if f"Title: {APP}\n" in request.turns[0].text and request.answer_name == "ActionAnswer" and wrong:
                if len(request.turns) > 1:
                    heard.extend(results(request))
                if len(heard) < len(wrong):
                    return gives(*wrong[len(heard)][0])({})
                wrong.clear()
                return did("Did it alone.", result="Alone.")
            return await super().complete(request, hear)

    said = [why for _, why in wrong]
    async with running_engine(app_db, dsn, model=Clumsy()) as engine:
        done = await engine.until(demo, await new_task(demo, agents[LEAD], APP), "completed")
    assert [text.startswith(why) for text, why in zip(heard, said, strict=True)] == [True] * 4, heard
    assert (done["parts"], done["output"]) == ([], "Alone.")


async def test_a_task_gets_so_many_parts_and_no_more(demo: Member, app_db: Database, dsn: str) -> None:
    agents = await team(demo)

    def six(start: int) -> Line:
        return gives(*(piece(FRONT, f"Screen {number}") for number in range(start, start + 6)))

    model = Crew(six(1), six(7), writes("All screens."))
    async with running_engine(app_db, dsn, model=model) as engine:
        done = await engine.until(demo, await new_task(demo, agents[LEAD], APP), "completed")
    assert len(done["parts"]) == MOST_PARTS
    assert "delegate" not in {tool.name for tool in model.led[2].tools}
    assert "Agents who report to you" not in model.led[2].turns[0].text


async def test_what_was_given_out_already_is_not_given_out_again(
    demo: Member, app_db: Database, admin_db: Database, dsn: str
) -> None:
    """The answer of an activity can be lost after its work was saved, and it is then done again."""
    agents = await team(demo)
    model = Crew(gives(piece(DESIGNER, DESIGN)), lambda _: refuses(model.led[-1]), writes("Ready."))

    async with running_engine(app_db, dsn, model=model) as engine:
        task_id = await new_task(demo, agents[LEAD], APP)
        failed = await engine.until(demo, task_id, "failed")
        # Put the task back where the step is at work, with one part that has reported.
        async with admin_db.session() as session:
            where = {"id": UUID(task_id)}
            row = (
                await session.execute(sa.text("SELECT company_id, temporal_run_id FROM tasks WHERE id = :id"), where)
            ).one()
            await session.execute(
                sa.text("UPDATE tasks SET status = 'running', finished_at = NULL, failure = NULL WHERE id = :id"), where
            )
            node = await session.scalar(
                sa.text(
                    "UPDATE task_steps SET state = 'current' WHERE task_id = :id AND state = 'failed' RETURNING node_id"
                ),
                where,
            )
        ref = Ref(str(row.company_id), task_id, row.temporal_run_id)
        more: list[dict[str, Any]] = [
            piece(name, title) | {"agent": agents[name]["id"], "name": name, "with": []}
            for name, title in ((FRONT, SCREENS), (TESTER, TEST))
        ]
        more[0] |= {"with": [], "after": [failed["parts"][0]["id"]]}
        more[1] |= {"with": [0], "after": []}
        at = At(ref, node or "", outcome=Outcome(pieces=more, given=1))
        for _ in range(2):
            async with app_db.acting_for(row.company_id) as session:
                view = await RunService(session, ref).delegate(at)
            assert view is not None
            assert view.reports == "waiting"
        done = await engine.task(demo, task_id, lambda t: list(stand(t).values()) == ["completed"] * 3)
        # And also when those parts have reported by the time it is tried again.
        async with app_db.acting_for(row.company_id) as session:
            await RunService(session, ref).delegate(at)
        assert len((await demo.get(f"/tasks/{task_id}"))["parts"]) == 3
    assert model.order == [DESIGN, SCREENS, TEST]
    assert done["parts"][2]["after"] == [done["parts"][1]["id"]]


async def test_a_lead_is_told_in_a_chat_that_its_team_works_in_tasks(
    demo: Member, app: FastAPI, settings: Settings
) -> None:
    agents = await team(demo)
    model = answer_with(app, settings, Scripted(says("Hello."), says("Hello.")))
    await ask(demo, app, "Hello", agents[LEAD])
    await ask(demo, app, "Hello", agents[FRONT])
    lead, worker = (request.system for request in model.asked)
    assert "work in tasks only, never in this chat" in lead
    assert "and so is one your team is to work for" in lead
    assert "never in this chat" not in worker
    assert "your team" not in worker
