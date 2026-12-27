"""Which model gets which work (``runtime/economy.py``): a provider's smaller model for simple work, its
larger one for the rest.

What is tested: a question in a chat is answered by the smaller model, which has only the tools that look
things up; what it hands over is answered by the larger model from the start, with every tool, and counts as
one action; a message with a file goes to the larger model at once; and of a task's steps the smaller model
does only those of an agent with no apps on a task with no files.
"""

import dataclasses
from collections.abc import Sequence
from types import SimpleNamespace
from typing import Any

import pytest
import sqlalchemy as sa
from fastapi import FastAPI

from opsdesk_api.core.config import Settings
from opsdesk_api.core.db import Database
from opsdesk_api.models import UsageRecord
from opsdesk_api.modules.agents.enums import ModelProvider
from opsdesk_api.runtime.chat import ChatRequest
from opsdesk_api.runtime.connectors import Hands
from opsdesk_api.runtime.economy import FIRST_READER, HAND_OVER, WORK, step_tier
from opsdesk_api.runtime.registry import Registry, Tier

from .ai import Scripted, asks, did, says
from .conftest import Member, with_keys
from .files import upload
from .test_ai_agent import Desk
from .test_assistant import KEEP, assist
from .test_chats import agents_by_name, answer_with, ask, new_agent
from .test_engine_runs import new_task

pytestmark = pytest.mark.usefixtures("clean_database")

SMALLER = Registry().candidates(ModelProvider.CLAUDE, Tier.FAST)[0]
LARGER = Registry().candidates(ModelProvider.CLAUDE, Tier.STANDARD)[0]
PROPOSING = {"add_agent", "change_agent", "change_agent_steps", "change_company", "give_task", "change_task"}


@pytest.fixture
def sparing(settings: Settings) -> Settings:
    """A server on which simple work goes to the smaller model, as a server does unless it is told not to."""
    assert Settings.model_fields["ai_economy"].default is True
    return settings.model_copy(update={"ai_economy": True})


def tools(request: ChatRequest) -> set[str]:
    return {tool.name for tool in request.tools}


def hands_over(words: str = "") -> Any:
    return dataclasses.replace(asks((HAND_OVER, {})), text=words)


async def usage(db: Database) -> list[UsageRecord]:
    async with db.session() as session:
        return list((await session.scalars(sa.select(UsageRecord))).all())


# In a chat with an agent


async def test_a_question_is_answered_by_the_smaller_model(demo: Member, app: FastAPI, sparing: Settings) -> None:
    model = answer_with(app, sparing, Scripted(says("The rent is paid.")))
    accounts = (await agents_by_name(demo))["Accounts Agent"]

    _, messages = await ask(demo, app, "Is the rent paid?", accounts)

    assert messages[-1]["text"] == "The rent is paid."
    [asked] = model.asked
    assert asked.model == SMALLER
    # It can look things up and hand over, and nothing else: no task, no file, no note, no report.
    assert tools(asked) >= {"find_tasks", "read_task", "list_tasks", "waiting_approvals", HAND_OVER}
    assert not tools(asked) & WORK
    assert asked.system.endswith(FIRST_READER)


async def test_work_is_handed_to_the_larger_model_which_answers_from_the_start(
    demo: Member, app: FastAPI, sparing: Settings, admin_db: Database
) -> None:
    script = Scripted(hands_over("I will post it."), says("Which invoice do you mean?"))
    # With what the connections work with: files are created through it, and are the larger model's too.
    hands = Hands.of(app.state.db, sparing, app.state.storage)
    model = answer_with(app, sparing, script, hands)
    accounts = (await agents_by_name(demo))["Accounts Agent"]
    before = {record.id for record in await usage(admin_db)}

    _, messages = await ask(demo, app, "Please post the invoice.", accounts)

    answer = messages[-1]
    # What the smaller model wrote before it handed over is not part of the answer.
    assert (answer["state"], answer["text"]) == ("done", "Which invoice do you mean?")
    first, second = model.asked
    assert (first.model, second.model) == (SMALLER, LARGER)
    # The larger model is asked what the person asked, as if nobody had read it before: with every tool of
    # the chat, and without the tool and the words that are the first reader's.
    assert tools(second) >= WORK - {"open_skill"}  # this agent has none
    assert HAND_OVER not in tools(second)
    assert second.turns == first.turns
    assert FIRST_READER not in second.system
    assert first.system == f"{second.system}\n\n{FIRST_READER}"
    # The person sees who did what, and the tokens of both.
    assert [(step["kind"], step["name"]) for step in answer["steps"]] == [
        ("preparing", ""),
        ("writing", ""),  # the smaller model, which said something here before it handed over
        ("tool", HAND_OVER),
        ("writing", ""),
    ]
    assert sum(step["tokensIn"] + step["tokensOut"] for step in answer["steps"]) == 1000 + 50 + 1000 + 200
    # It is one answer: one action, with the calls of both models.
    [record] = [record for record in await usage(admin_db) if record.id not in before]
    assert (record.actions, record.calls, record.model) == (1, 2, LARGER)
    assert (record.tokens_in, record.tokens_out) == (2000, 250)
    await hands.close()


async def test_an_answer_of_no_words_is_the_larger_models_too(demo: Member, app: FastAPI, sparing: Settings) -> None:
    model = answer_with(app, sparing, Scripted(says(""), says("The rent is paid.")))
    accounts = (await agents_by_name(demo))["Accounts Agent"]

    _, messages = await ask(demo, app, "Is the rent paid?", accounts)

    assert messages[-1]["text"] == "The rent is paid."
    assert [asked.model for asked in model.asked] == [SMALLER, LARGER]


async def test_a_message_with_a_file_goes_to_the_larger_model_at_once(
    demo: Member, app: FastAPI, sparing: Settings
) -> None:
    model = answer_with(app, sparing, Scripted(says("It is an invoice from Shree Balaji.")))
    accounts = (await agents_by_name(demo))["Accounts Agent"]
    file = await upload(demo, "invoice-204.pdf")

    await ask(demo, app, "What is this?", accounts, files=[file["id"]])

    [asked] = model.asked
    assert asked.model == LARGER
    assert "read_file" in tools(asked)
    assert HAND_OVER not in tools(asked)


async def test_a_server_can_leave_everything_to_the_larger_model(
    demo: Member, app: FastAPI, settings: Settings
) -> None:
    model = answer_with(app, settings, Scripted(says("The rent is paid.")))  # OPSDESK_AI_ECONOMY=false
    accounts = (await agents_by_name(demo))["Accounts Agent"]

    await ask(demo, app, "Is the rent paid?", accounts)

    [asked] = model.asked
    assert asked.model == LARGER
    assert HAND_OVER not in tools(asked)


# In a chat with the Opsdesk assistant


async def test_the_assistant_answers_a_question_with_the_smaller_model(
    demo: Member, app: FastAPI, sparing: Settings
) -> None:
    model = answer_with(app, sparing, Scripted(asks(("read_company", {})), says("Four requests wait for you.")))

    _, messages = await assist(demo, app, "What is waiting for me?")

    assert messages[-1]["text"] == "Four requests wait for you."
    assert [asked.model for asked in model.asked] == [SMALLER, SMALLER]
    offered = tools(model.asked[0])
    assert offered >= {"read_company", "read_usage", "recent_activity", "list_notes", "read_agent", HAND_OVER}
    # It proposes nothing and opens no file: it does not have the tools.
    assert not offered & (PROPOSING | WORK)


async def test_a_change_is_proposed_by_the_larger_model(demo: Member, app: FastAPI, sparing: Settings) -> None:
    script = Scripted(
        hands_over(), asks(("change_company", KEEP | {"location": "Kochi, Kerala"})), says("It waits for you.")
    )
    model = answer_with(app, sparing, script)

    _, messages = await assist(demo, app, "Move the company to Kochi.")

    answer = messages[-1]
    assert answer["text"] == "It waits for you."
    assert [change["kind"] for change in answer["changes"]] == ["company.update"]
    assert [asked.model for asked in model.asked] == [SMALLER, LARGER, LARGER]
    assert tools(model.asked[1]) >= PROPOSING | {"read_file"}


# In a task


def test_which_action_steps_are_simple() -> None:
    def tier(
        apps: list[str],
        files: list[str],
        skills: Sequence[str] = (),
        servers: Sequence[str] = (),
        own: Sequence[str] = (),
    ) -> Tier:
        agent = SimpleNamespace(tools=apps, skills=skills, servers=servers, files=own)
        return step_tier(agent, SimpleNamespace(files=files, difficulty=None))  # type: ignore[arg-type]

    assert tier([], []) is Tier.FAST  # it reads Opsdesk's own tasks and writes words
    assert tier(["Gmail"], []) is Tier.STANDARD  # it can reach something outside
    assert tier([], ["invoice.pdf"]) is Tier.STANDARD  # it has a document to read
    assert tier(["Tally"], ["invoice.pdf"]) is Tier.STANDARD
    assert tier([], [], skills=["Payment reminders"]) is Tier.STANDARD  # it has a guide to follow
    assert tier([], [], servers=["Linear"]) is Tier.STANDARD
    assert tier([], [], own=["prices.xlsx"]) is Tier.STANDARD


async def test_a_step_of_an_agent_with_no_apps_and_no_files_is_the_smaller_models(
    demo: Member, app_db: Database, sparing: Settings
) -> None:
    plain = await new_agent(demo, "Briefing Agent")
    assert plain["tools"] == []
    task = await new_task(demo, plain, "Write this week's summary")
    desk = Desk(app_db, demo, with_keys(sparing), task, did("Wrote the summary."))

    await desk.act()

    assert desk.asked.model == SMALLER


async def test_a_step_of_an_agent_with_apps_is_the_larger_models(
    demo: Member, app_db: Database, sparing: Settings
) -> None:
    accounts = (await agents_by_name(demo))["Accounts Agent"]
    assert accounts["tools"]
    task = await new_task(demo, accounts, "Post the invoice from Shree Packaging")
    desk = Desk(app_db, demo, with_keys(sparing), task, did("Posted."))

    await desk.act()

    assert desk.asked.model == LARGER
