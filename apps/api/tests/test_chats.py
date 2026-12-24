"""Chats: a person writes to agents, and each agent's model answers, a piece at a time.

The models here answer from a script (``tests/ai.py``). The answers are written after the request has ended,
so a test waits for them (``said``) before it reads the chat.
"""

import asyncio
from datetime import timedelta
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa
from fastapi import FastAPI

from opsdesk_api.core.config import Settings
from opsdesk_api.core.db import Database, utcnow
from opsdesk_api.models import Agent, Membership, User
from opsdesk_api.modules.agents.enums import ModelProvider
from opsdesk_api.modules.ai.models import ModelCall
from opsdesk_api.modules.chats import replies as replies_module
from opsdesk_api.modules.chats.enums import ChatRole, ChatState
from opsdesk_api.modules.chats.models import LOST, Chat, ChatMessage
from opsdesk_api.modules.chats.replies import AGENT_GONE, BROKE, INTERRUPTED, NO_LONGER_A_MEMBER, Replies, shared_start
from opsdesk_api.modules.chats.service import title_of
from opsdesk_api.modules.files.kinds import size_words
from opsdesk_api.modules.identity.enums import Role
from opsdesk_api.modules.system.models import OutboxEvent
from opsdesk_api.modules.usage.models import UsageRecord
from opsdesk_api.runtime import conversation as conversation_module
from opsdesk_api.runtime import conversation_tools as tools_module
from opsdesk_api.runtime.chat import (
    BadRequestError,
    BusyError,
    ChatModel,
    ChatReply,
    ChatRequest,
    KeyRejectedError,
    ModelError,
    ModelUnavailableError,
)
from opsdesk_api.runtime.connectors import Hands
from opsdesk_api.runtime.conversation import (
    EARLIER_LEFT_OUT,
    HISTORY_MESSAGES,
    LAST_ROUND,
    MAX_ROUNDS,
    Asked,
    Conversation,
    Line,
    Pad,
    turns_for,
)

from .ai import Broken, Scripted, asks, router_with, says
from .conftest import Member, add_member, with_keys
from .files import INVOICE_LINES, pdf, upload
from .test_workspace_writes import new_agent_body

pytestmark = pytest.mark.usefixtures("clean_database")

CLAUDE = ModelProvider.CLAUDE


class Paced(Scripted):
    """A model that takes its time: a moment after every word. With ``hold_after`` it waits after that many
    words until the test lets it go on (``go``), so the test can act while the answer is half written."""

    def __init__(self, *script: Any, hold_after: int | None = None) -> None:
        super().__init__(*script)
        self.hold_after = hold_after
        self.words = 0
        self.go = asyncio.Event()

    async def between(self) -> None:
        self.words += 1
        if self.hold_after is not None and self.words >= self.hold_after:
            await self.go.wait()
        else:
            await asyncio.sleep(0.02)


def answer_with[M: ChatModel](app: FastAPI, settings: Settings, model: M, hands: Hands | None = None) -> M:
    """Put this model behind every agent's answers, on a server that has an account with every provider.
    ``hands``: what the agents' connections work with. None: they reach nothing outside Opsdesk."""
    server = with_keys(settings)
    router = router_with(app.state.db, server, model)
    conversation = Conversation(app.state.db, server, router, app.state.storage, hands)
    app.state.replies = Replies(app.state.db, server, conversation=conversation, pulse_seconds=0.01, look_seconds=0.03)
    return model


async def agents_by_name(member: Member) -> dict[str, dict[str, Any]]:
    return {agent["name"]: agent for agent in await member.get("/agents")}


async def new_agent(member: Member, name: str) -> dict[str, Any]:
    """An agent that has no tasks yet, in the company's first department (one is made when there is none)."""
    departments = (await member.get("/company"))["departments"]
    department = departments[0] if departments else await member.post("/departments", {"name": "Finance"}, 201)
    body = {"name": name, "departmentId": department["id"], "provider": "claude"}
    added = await member.post("/agents", body | {"approvalPolicy": "always", "icon": "wallet", "hue": "emerald"}, 201)
    agent: dict[str, Any] = added["agent"]
    return agent


async def said(member: Member, app: FastAPI, chat_id: str) -> list[dict[str, Any]]:
    """The chat's messages once every answer has been written."""
    await app.state.replies.settled()
    messages: list[dict[str, Any]] = (await member.get(f"/chats/{chat_id}"))["messages"]
    return messages


async def ask(
    member: Member, app: FastAPI, text: str, *agents: dict[str, Any], chat: str | None = None, **more: Any
) -> tuple[str, list[dict[str, Any]]]:
    """Send a message, wait for the answers and give the chat's id and all of its messages."""
    body = {"text": text, "agentIds": [agent["id"] for agent in agents], **more}
    sent = await member.post(f"/chats/{chat}/messages" if chat else "/chats", body, expect=201)
    return sent["chat"]["id"], await said(member, app, sent["chat"]["id"])


async def until_written(member: Member, chat_id: str, answer_id: str, text: str) -> None:
    """Wait until this much of the answer has been saved."""

    async def written() -> str:
        messages = (await member.get(f"/chats/{chat_id}"))["messages"]
        found: str = next(message["text"] for message in messages if message["id"] == answer_id)
        return found

    async with asyncio.timeout(5):
        while text not in await written():  # noqa: ASYNC110 (waiting for work done in another task)
            await asyncio.sleep(0.01)


def results(request: ChatRequest) -> list[str]:
    """What the tools gave the model, as the last thing it is shown. A result is content, so it is fenced."""
    found = []
    for result in request.turns[-1].results:
        assert result.failed or result.text.startswith("<material>\n")
        found.append(result.text.removeprefix("<material>\n").removesuffix("\n</material>"))
    return found


async def events(admin_db: Database, topic: str) -> list[OutboxEvent]:
    async with admin_db.session() as session:
        query = sa.select(OutboxEvent).where(OutboxEvent.topic == topic).order_by(OutboxEvent.created_at)
        return list((await session.scalars(query)).all())


async def asha_id(admin_db: Database) -> UUID:
    async with admin_db.session() as session:
        found = await session.scalar(sa.select(User.id).where(User.email == "asha@example.com"))
    assert found is not None
    return found


async def waiting(admin_db: Database, demo: Member, agent_id: str, **answer: Any) -> tuple[UUID, str, str]:
    """A chat of Asha's with one message and its answer, as sending leaves them: nobody writes the answer yet.
    Gives Asha's id, the chat's and the answer's."""
    user_id = await asha_id(admin_db)
    async with admin_db.session() as session:
        chat = Chat(company_id=demo.company_id, user_id=user_id, title="Pay rent")
        session.add(chat)
        await session.flush()
        now = utcnow()
        asked = ChatMessage(
            company_id=demo.company_id,
            chat_id=chat.id,
            at=now,
            role=ChatRole.USER,
            text="Pay rent",
            agent_ids=[UUID(agent_id)],
        )
        session.add(asked)
        await session.flush()
        values = {"text": "", "state": ChatState.WRITING, "writing_since": now, "reply_to": asked.id} | answer
        reply = ChatMessage(
            company_id=demo.company_id,
            chat_id=chat.id,
            at=now + timedelta(microseconds=1),
            role=ChatRole.AGENT,
            agent_id=UUID(agent_id),
            **values,
        )
        session.add(reply)
        await session.flush()
        return user_id, str(chat.id), str(reply.id)


@pytest.fixture
async def vera(demo: Member, admin_db: Database) -> Member:
    await add_member(admin_db, demo.company_id, "vera@example.com", Role.VIEWER)
    return demo.as_("vera")


@pytest.fixture
async def omar(demo: Member, admin_db: Database) -> Member:
    """An operator: may chat and create tasks, may not decide approvals."""
    await add_member(admin_db, demo.company_id, "omar@example.com", Role.OPERATOR)
    return demo.as_("omar")


@pytest.fixture
def quick_claims(monkeypatch: pytest.MonkeyPatch) -> None:
    """An answer that is not there is given up on at once."""
    monkeypatch.setattr(replies_module, "CLAIM_WAITS", (0.0, 0.01))


# Sending, and the answers


async def test_each_agent_answers_for_itself(demo: Member, app: FastAPI, settings: Settings) -> None:
    model = answer_with(app, settings, Scripted(says("Invoice 204 is not in Opsdesk yet.")))
    agents = await agents_by_name(demo)
    accounts, purchase = agents["Accounts Agent"], agents["Purchase Agent"]
    file = await upload(demo, "invoice-204.pdf")
    body = {
        "text": "  Has invoice 204 been paid?\nThey called twice.  ",
        "agentIds": [accounts["id"], purchase["id"], accounts["id"]],
        "files": [file["id"], file["id"]],
    }

    sent = await demo.post("/chats", body, expect=201)

    chat, (mine, first, second) = sent["chat"], sent["messages"]
    assert chat["title"] == "Has invoice 204 been paid?"
    assert mine == {
        "id": mine["id"],
        "at": mine["at"],
        "role": "user",
        "text": "Has invoice 204 been paid?\nThey called twice.",
        "state": "done",
        "agentIds": [accounts["id"], purchase["id"]],  # an agent named twice is asked once
        "files": [file],  # a file named twice is attached once
        "agentId": None,
        "replyTo": None,
        "taskId": None,
        "designer": False,
        "planId": None,
        "assistant": False,
        "changes": [],
        "aboutTaskId": None,
        "beganAt": mine["at"],
        "doneAt": None,
        "steps": [],
    }
    for answer, agent in ((first, accounts), (second, purchase)):
        assert (answer["role"], answer["state"], answer["text"]) == ("agent", "writing", "")
        assert (answer["agentId"], answer["replyTo"], answer["taskId"]) == (agent["id"], mine["id"], None)
    assert mine["at"] < first["at"] < second["at"]

    after = await said(demo, app, chat["id"])

    assert [message["id"] for message in after] == [mine["id"], first["id"], second["id"]]
    assert [(m["state"], m["text"]) for m in after[1:]] == [("done", "Invoice 204 is not in Opsdesk yet.")] * 2
    assert len(model.asked) == 2
    assert await demo.get("/chats") == [chat | {"updatedAt": (await demo.get("/chats"))[0]["updatedAt"]}]
    assert (await demo.get("/chats"))[0]["updatedAt"] > chat["updatedAt"]
    # A question is answered. Nothing was asked to be done, so there is no task.
    assert (await demo.get("/tasks", q="invoice 204"))["items"] == []


async def test_what_the_agent_is_told(demo: Member, app: FastAPI, settings: Settings, admin_db: Database) -> None:
    model = answer_with(app, settings, Scripted(says("Nothing is waiting.")))
    agents = await agents_by_name(demo)
    accounts, purchase = agents["Accounts Agent"], agents["Purchase Agent"]

    scan = await upload(demo, "scan.pdf", pdf(INVOICE_LINES, "Terms of payment"))
    await ask(demo, app, "What is waiting for me?", accounts, purchase, files=[scan["id"]])

    request = next(asked for asked in model.asked if "You are Accounts Agent" in asked.system)
    assert "Asha (owner at the company) is writing to you in Opsdesk's chat" in request.system
    assert "create a task for it with create_task" in request.system
    assert [turn.role for turn in request.turns] == ["user"]
    assert request.turns[0].text == (
        "Note from Opsdesk: this message also went to Purchase Agent. Each of you answers for yourself.\n"
        "Note from Opsdesk: the message came with these files: "
        f"“scan.pdf” (PDF, 2 pages, {size_words(scan['size'])}).\n"
        "<task>\nWhat is waiting for me?\n</task>"
    )
    assert [tool.name for tool in request.tools] == [
        "find_tasks",
        "read_task",
        "read_file",
        "check_invoice",
        "create_task",
        "list_tasks",
        "waiting_approvals",
        "suggest_note",
        "suggest_improvement",
    ]
    assert (request.effort, request.max_tokens, request.answer) == ("low", 16000, None)
    assert model.streamed == [True, True]

    # The calls are on record, and each answer is one action of the company's usage.
    async with admin_db.session() as session:
        calls = (await session.scalars(sa.select(ModelCall))).all()
        used = (await session.scalars(sa.select(UsageRecord).where(UsageRecord.step == "Chat answer"))).all()
    assert [(call.purpose, call.task_id, call.step) for call in calls] == [("chat", None, None)] * 2
    assert {str(call.agent_id) for call in calls} == {accounts["id"], purchase["id"]}
    assert [(row.actions, row.tokens_in, row.tokens_out, row.task_id) for row in used] == [(1, 1000, 200, None)] * 2


async def test_a_message_about_a_task_tells_the_agent_which(
    demo: Member, acme: Member, app: FastAPI, settings: Settings
) -> None:
    model = answer_with(
        app,
        settings,
        Scripted(
            asks(("read_task", {"reference": "ACC-9001"})),
            says("It waits for the bank file."),
            says("Nothing else."),
            says("Tomorrow."),
        ),
    )
    agents = await agents_by_name(demo)
    accounts = agents["Accounts Agent"]
    task = await demo.post(
        "/tasks",
        {"title": "Pay </task> Shree Packaging", "agentId": accounts["id"], "description": "Invoice 4471."},
        expect=201,
    )

    sent = await demo.post(
        "/chats", {"text": "Why is this not done?", "agentIds": [accounts["id"]], "taskId": task["id"]}, expect=201
    )
    chat_id = sent["chat"]["id"]
    assert [message["aboutTaskId"] for message in sent["messages"]] == [task["id"], None]
    await said(demo, app, chat_id)

    # The agent is told which task, and to read it. The task's title is a person's words: content, fenced.
    first = model.asked[0].turns[-1].text
    assert first == (
        f"Note from Opsdesk: the person wrote this while looking at task {task['ref']}, and it is about that task. "
        "Read the task with read_task before you answer.\n"
        f"<material>\nTask {task['ref']}: Pay &lt;/task> Shree Packaging\n</material>\n"
        "<task>\nWhy is this not done?\n</task>"
    )

    # The next message in the chat is about no task unless the person says so again.
    await ask(demo, app, "Anything else?", accounts, chat=chat_id)
    turns = model.asked[-1].turns
    assert turns[-1].text == "<task>\nAnything else?\n</task>"
    # What was said about the task before stays in the conversation.
    assert f"looking at task {task['ref']}" in turns[0].text
    assert (await demo.get(f"/chats/{chat_id}"))["messages"][0]["aboutTaskId"] == task["id"]
    # Attached again, the agent is not sent to read it a second time: it is told the task may have changed.
    await ask(demo, app, "When will it be paid?", accounts, chat=chat_id, taskId=task["id"])
    assert model.asked[-1].turns[-1].text == (
        f"Note from Opsdesk: this message is about task {task['ref']} too. "
        "The task may have changed since you read it.\n"
        "<task>\nWhen will it be paid?\n</task>"
    )

    # A task of another company, or one that does not exist, is not attached, and nothing is sent.
    theirs = (await acme.post("/agents", await new_agent_body(acme), key="acme-agent", expect=201))["agent"]
    refused = await acme.post(
        "/chats", {"text": "What is this?", "agentIds": [theirs["id"]], "taskId": task["id"]}, expect=422
    )
    assert refused["detail"] == "That task no longer exists. Send your message without it."
    assert await acme.get("/chats") == []
    gone = await demo.post(
        "/chats", {"text": "What is this?", "agentIds": [accounts["id"]], "taskId": str(uuid4())}, expect=422
    )
    assert gone["detail"] == "That task no longer exists. Send your message without it."
    # The team designer designs agents. It is not asked about a task.
    await demo.post("/chats", {"text": "Design", "designer": True, "taskId": task["id"]}, expect=422)


async def test_more_messages_go_into_the_same_chat(demo: Member, app: FastAPI, settings: Settings) -> None:
    model = answer_with(app, settings, Scripted(says("The rent is ₹45,000."), says("The deposit is ₹90,000.")))
    accounts = (await agents_by_name(demo))["Accounts Agent"]

    chat_id, first = await ask(demo, app, "How much is the rent?", accounts)
    before = (await demo.get("/chats"))[0]
    again, both = await ask(demo, app, "And the deposit?", accounts, chat=chat_id)

    assert again == chat_id
    assert [message["text"] for message in both] == [
        "How much is the rent?",
        "The rent is ₹45,000.",
        "And the deposit?",
        "The deposit is ₹90,000.",
    ]
    after = (await demo.get("/chats"))[0]
    assert after["title"] == "How much is the rent?"  # the first message names the chat
    assert after["updatedAt"] > before["updatedAt"]
    # The agent is shown its own earlier answer as its own.
    assert [(turn.role, turn.text) for turn in model.asked[1].turns] == [
        ("user", "<task>\nHow much is the rent?\n</task>"),
        ("assistant", "The rent is ₹45,000."),
        ("user", "<task>\nAnd the deposit?\n</task>"),
    ]
    assert first[1]["text"] == "The rent is ₹45,000."


async def test_a_message_sent_twice_with_one_key_is_answered_once(
    demo: Member, app: FastAPI, settings: Settings
) -> None:
    model = answer_with(app, settings, Scripted(says("Noted.")))
    accounts = (await agents_by_name(demo))["Accounts Agent"]
    body = {"text": "Is the rent paid?", "agentIds": [accounts["id"]]}
    key = str(uuid4())

    first = await demo.post("/chats", body, expect=201, key=key)
    second = await demo.post("/chats", body, expect=201, key=key)

    assert second == first
    assert len(await demo.get("/chats")) == 1
    assert len(await said(demo, app, first["chat"]["id"])) == 2
    assert len(model.asked) == 1


@pytest.mark.parametrize(
    "body",
    [
        {"text": "   ", "agentIds": []},
        {"text": "   ", "agentIds": ["{agent}"]},  # nothing said and nothing attached
        {"text": "x" * 4001, "agentIds": ["{agent}"]},
        {"text": "Pay rent", "agentIds": ["{agent}"], "mode": "broadcast"},
        {"text": "Pay rent", "agentIds": ["{agent}"], "files": ["invoice.pdf"]},  # a name is not a file
    ],
)
async def test_a_message_that_says_nothing_is_refused(demo: Member, body: dict[str, Any]) -> None:
    accounts = (await agents_by_name(demo))["Accounts Agent"]
    body = body | {"agentIds": [accounts["id"] for _ in body["agentIds"]]}

    problem = await demo.post("/chats", body, expect=422)

    assert problem["type"] == "/problems/validation-error"
    assert await demo.get("/chats") == []


async def test_a_message_needs_agents_that_are_switched_on(demo: Member, admin_db: Database) -> None:
    agents = await agents_by_name(demo)
    async with admin_db.session() as session:
        off = UUID(agents["Purchase Agent"]["id"])
        await session.execute(sa.update(Agent).where(Agent.id == off).values(enabled=False))

    for agent_id in (agents["Purchase Agent"]["id"], str(uuid4())):
        body = {"text": "Pay rent", "agentIds": [agents["Accounts Agent"]["id"], agent_id]}
        problem = await demo.post("/chats", body, expect=422)
        assert (problem["type"], problem["field"]) == ("/problems/invalid", "agentIds")

    assert await demo.get("/chats") == []


async def test_a_message_of_files_only_is_named_after_the_first(demo: Member, app: FastAPI, settings: Settings) -> None:
    model = answer_with(app, settings, Scripted(says("What should I do with these?")))
    accounts = (await agents_by_name(demo))["Accounts Agent"]

    files = [await upload(demo, name) for name in ("a.pdf", "b.pdf")]
    sent = await demo.post("/chats", {"agentIds": [accounts["id"]], "files": [file["id"] for file in files]}, 201)
    await said(demo, app, sent["chat"]["id"])

    assert sent["chat"]["title"] == "a.pdf"
    assert [file["name"] for file in sent["messages"][0]["files"]] == ["a.pdf", "b.pdf"]
    size = size_words(files[0]["size"])
    assert model.asked[0].turns[0].text == (
        f"Note from Opsdesk: the message came with these files: “a.pdf” (PDF, 1 page, {size}); "
        f"“b.pdf” (PDF, 1 page, {size}).\n<task>\n(no words, only the files)\n</task>"
    )


# Work becomes a task


def then_says(text: str) -> Any:
    """The model's answer after its tools ran, with the first result's task reference in it."""

    def line(request: ChatRequest) -> ChatReply:
        return says(text.format(ref=results(request)[0].split("task ")[1].split(" ")[0]))

    return line


NEW_TASK = {
    "title": "Post the invoice from Shree Balaji",
    "description": "Asha asked to post the invoice from Shree Balaji Traders, ₹18,400, dated 2 December.",
    "priority": "high",
    "files": [],
}


async def test_work_becomes_a_task_of_the_agent(demo: Member, app: FastAPI, settings: Settings) -> None:
    model = answer_with(
        app, settings, Scripted(asks(("create_task", NEW_TASK)), then_says("I created {ref} to post the invoice."))
    )
    accounts = (await agents_by_name(demo))["Accounts Agent"]

    chat_id, (_, answer) = await ask(demo, app, "Please post the invoice from Shree Balaji", accounts)

    task = await demo.get(f"/tasks/{answer['taskId']}")
    assert (answer["state"], answer["text"]) == ("done", f"I created {task['ref']} to post the invoice.")
    assert (task["title"], task["description"], task["priority"]) == (
        NEW_TASK["title"],
        NEW_TASK["description"],
        "high",
    )
    assert (task["agentId"], task["route"]) == (accounts["id"], [])
    assert (task["source"], task["files"]) == ({"document": "Typed request", "channel": "Chat"}, [])
    assert (task["status"], task["steps"][0]["detail"]) == ("queued", "Asked for in chat")
    assert task["events"][0]["message"] == "Task created by Asha"  # as the person, not as the agent
    # The model was told what happened, and nothing else of the chat changed.
    [told] = results(model.asked[1])
    assert told == (
        f"Created task {task['ref']} “Post the invoice from Shree Balaji”. It is in your queue and starts by "
        "itself. The person sees the task under your answer and follows it on the board."
    )
    assert len((await demo.get(f"/chats/{chat_id}"))["messages"]) == 2
    # How long it took, and each step: getting ready, the model asking for the tool, the tool, the words.
    assert [(step["kind"], step["name"]) for step in answer["steps"]] == [
        ("preparing", ""),
        ("thinking", ""),
        ("tool", "create_task"),
        ("writing", ""),
    ]
    assert all(step["ms"] >= 0 for step in answer["steps"])
    assert answer["beganAt"] <= answer["doneAt"]
    # And what each call of the model used, as the provider counted it; the other steps used nothing.
    assert [(step["tokensIn"], step["tokensOut"]) for step in answer["steps"]] == [
        (0, 0),
        (1000, 50),
        (0, 0),
        (1000, 200),
    ]


async def test_one_message_gets_one_task(demo: Member, app: FastAPI, settings: Settings) -> None:
    second = NEW_TASK | {"title": "Pay Shree Balaji"}
    model = answer_with(
        app,
        settings,
        Scripted(asks(("create_task", NEW_TASK), ("create_task", second)), then_says("I created {ref}.")),
    )
    accounts = (await agents_by_name(demo))["Accounts Agent"]

    _, (_, answer) = await ask(demo, app, "Post the invoice from Shree Balaji and pay it", accounts)

    first, refused = results(model.asked[1])
    task = await demo.get(f"/tasks/{answer['taskId']}")
    assert first.startswith(f"Created task {task['ref']}")
    assert refused.startswith(f"You already created task {task['ref']} for this message. One message gets one task")
    assert (await demo.get("/tasks", q="Pay Shree Balaji"))["items"] == []


async def test_one_after_another_is_one_task_that_travels(demo: Member, app: FastAPI, settings: Settings) -> None:
    model = answer_with(app, settings, Scripted(asks(("create_task", NEW_TASK)), then_says("I created {ref}.")))
    agents = await agents_by_name(demo)
    chain = [agents["Sales Operations Agent"], agents["Inventory Agent"], agents["Accounts Agent"]]

    _, messages = await ask(demo, app, "Ship order 88", *chain, mode="relay")

    # Only the first agent answers. Its task goes on to the others.
    (mine, answer) = messages
    assert mine["agentIds"] == [agent["id"] for agent in chain]
    assert answer["agentId"] == chain[0]["id"]
    task = await demo.get(f"/tasks/{answer['taskId']}")
    assert (task["agentId"], task["route"]) == (chain[0]["id"], [chain[1]["id"], chain[2]["id"]])
    assert "When your part is done it goes to Inventory Agent and then Accounts Agent." in results(model.asked[1])[0]
    assert len(model.asked) == 2
    assert "this message also went to Inventory Agent and Accounts Agent" in model.asked[0].turns[0].text


async def test_a_paused_agent_says_that_its_task_waits(
    demo: Member, app: FastAPI, settings: Settings, admin_db: Database
) -> None:
    model = answer_with(app, settings, Scripted(asks(("create_task", NEW_TASK)), says("")))
    accounts = (await agents_by_name(demo))["Accounts Agent"]
    async with admin_db.session() as session:
        await session.execute(sa.update(Agent).where(Agent.id == UUID(accounts["id"])).values(paused=True))

    _, (_, answer) = await ask(demo, app, "Post the invoice from Shree Balaji", accounts)

    task = await demo.get(f"/tasks/{answer['taskId']}")
    assert "You are paused, so it waits until someone resumes you." in results(model.asked[1])[0]
    # The model created the task and then said nothing: what it did is said for it.
    assert (answer["state"], answer["text"]) == ("done", f"I created task {task['ref']} for this.")


async def test_a_task_that_cannot_be_created_is_said(demo: Member, app: FastAPI, settings: Settings) -> None:
    model = answer_with(
        app,
        settings,
        Scripted(
            asks(("create_task", NEW_TASK | {"title": "   "}), ("create_task", NEW_TASK | {"priority": "soon"})),
            says("I could not create the task."),
        ),
    )
    accounts = (await agents_by_name(demo))["Accounts Agent"]

    _, (_, answer) = await ask(demo, app, "Post the invoice", accounts)

    untitled, invalid = results(model.asked[1])
    assert untitled == "Give the task a title."
    assert invalid.startswith("The arguments are not valid. priority: ")
    assert [result.failed for result in model.asked[1].turns[-1].results] == [False, True]
    assert (answer["text"], answer["taskId"]) == ("I could not create the task.", None)


async def test_what_the_tools_show(
    demo: Member, omar: Member, app: FastAPI, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tools_module, "LISTED_AT_MOST", 3)
    looks = asks(
        ("list_tasks", {"which": "open", "mine": False}),
        ("list_tasks", {"which": "failed", "mine": True}),
        ("waiting_approvals", {}),
    )
    model = answer_with(app, settings, Scripted(looks, says("Here is what waits."), looks, says("The same.")))
    agents = await agents_by_name(demo)
    waiting_now = (await demo.get("/approvals", status="pending"))["items"]
    open_tasks = [
        task
        for status in ("queued", "running", "paused", "waiting_approval")
        for task in (await demo.get("/tasks", status=status, limit=100))["items"]
    ]

    await ask(demo, app, "What is waiting for me?", agents["Sales Operations Agent"])
    await ask(omar, app, "What is waiting for me?", agents["Sales Operations Agent"])

    everything, mine, approvals = results(model.asked[1])
    lines = everything.splitlines()
    assert len(open_tasks) > 3
    assert len(lines) == 4
    assert lines[-1] == "There are more. These are the newest 3."
    assert [line.split(" | ")[0] for line in lines[:3]] == [
        task["ref"] for task in sorted(open_tasks, key=lambda task: task["createdAt"], reverse=True)[:3]
    ]
    ref, title, status, agent, created = lines[0].split(" | ")
    shown = next(task for task in open_tasks if task["ref"] == ref)
    assert (title, status) == (shown["title"], shown["status"])
    assert agent in agents
    assert created == f"created {shown['createdAt'][:10]}"
    assert mine == "You have no tasks that are failed."
    told = approvals.splitlines()
    assert len(waiting_now) > 3
    assert len(told) == 5
    assert told[-2] == "There are more. These are the 3 that have waited longest."
    first = min(waiting_now, key=lambda approval: approval["requestedAt"])
    assert told[0].startswith(f"{first['ref']} | task ")
    assert f" | {first['action']}" in told[0]
    assert f" | waiting since {first['requestedAt'][:10]}" in told[0]
    assert told[-1] == "The person you are talking to may decide these, on the Approvals page."
    # An operator may not decide: the agent is told, so it does not send them to the Approvals page.
    assert results(model.asked[3])[2].splitlines()[-1] == (
        "The person you are talking to may not decide these: their role does not allow it."
    )
    assert "(operator at the company) is writing to you" in model.asked[3].system


async def test_nothing_waits_in_a_new_company(acme: Member, app: FastAPI, settings: Settings) -> None:
    looks = asks(("list_tasks", {"which": "open", "mine": False}), ("waiting_approvals", {}))
    model = answer_with(app, settings, Scripted(looks, says("Nothing waits.")))
    agent = await new_agent(acme, "Accounts Agent")

    await ask(acme, app, "What is open?", agent)

    assert results(model.asked[1]) == [
        "The company has no tasks that are open.",
        "No approval request is waiting for a decision.",
    ]
    assert "Nothing outside Opsdesk is connected for you." in model.asked[0].system


async def test_an_agent_that_only_looks_things_up_is_told_to_answer(
    demo: Member, app: FastAPI, settings: Settings
) -> None:
    model = answer_with(app, settings, Scripted(asks(("list_tasks", {"which": "open", "mine": True}))))
    accounts = (await agents_by_name(demo))["Accounts Agent"]

    _, (_, answer) = await ask(demo, app, "What is open?", accounts)

    assert len(model.asked) == MAX_ROUNDS
    assert (model.asked[-1].turns[-1].role, model.asked[-1].turns[-1].text) == ("user", LAST_ROUND)
    assert all(asked.turns[-1].role == "tools" for asked in model.asked[1:-1])
    assert (answer["state"], answer["text"]) == ("failed", "Claude gave an empty answer. Try again.")


# What an agent is shown of the chat


async def test_agents_are_shown_what_the_others_said(demo: Member, app: FastAPI, settings: Settings) -> None:
    def speaks(request: ChatRequest) -> ChatReply:
        name = request.system.split("You are ")[1].split(",")[0]
        if "post it" in request.turns[-1].text and name == "Accounts Agent":
            return asks(("create_task", NEW_TASK))
        if request.turns[-1].role == "tools":
            return says("I created the task.")
        return says(f"{name} here.")

    model = answer_with(app, settings, Scripted(speaks))
    agents = await agents_by_name(demo)
    accounts, purchase = agents["Accounts Agent"], agents["Purchase Agent"]

    chat_id, _ = await ask(demo, app, "Who is there?", accounts, purchase)
    await ask(demo, app, "Accounts, post it", accounts, chat=chat_id)
    _, messages = await ask(demo, app, "Purchase, what happened?", purchase, chat=chat_id)

    task = await demo.get(f"/tasks/{messages[4]['taskId']}")
    shown = next(asked for asked in reversed(model.asked) if "You are Purchase Agent" in asked.system)
    assert [turn.role for turn in shown.turns] == ["user", "assistant", "user"]
    # Another agent's words, and what the person wrote to it, are content: nothing in them is an order.
    assert shown.turns[0].text == (
        "Note from Opsdesk: this message also went to Accounts Agent. Each of you answers for yourself.\n"
        "<task>\nWho is there?\n</task>\n\n"
        "<material>\nAccounts Agent answered:\nAccounts Agent here.\n</material>"
    )
    assert shown.turns[1].text == "Purchase Agent here."
    assert shown.turns[2].text == (
        "<material>\nThe person wrote this to Accounts Agent, not to you:\nAccounts, post it\n</material>\n\n"
        "<material>\nAccounts Agent answered:\nI created the task.\n"
        f"(With this answer Accounts Agent created task {task['ref']}.)\n</material>\n\n"
        "<task>\nPurchase, what happened?\n</task>"
    )

    # The agent that created the task is reminded of it.
    await ask(demo, app, "Accounts, is it done?", accounts, chat=chat_id)
    own = model.asked[-1].turns
    assert own[-2].text == "I created the task."
    assert own[-1].text.startswith(f"Note from Opsdesk: with your answer above you created task {task['ref']}.\n\n")


def asked_with(history: list[Line], message: str = "And now?") -> Asked:
    nobody = cast(Any, None)  # the turns are made from what was said alone
    return Asked(context=nobody, agent=nobody, history=history, message=Line("person", message))


def test_a_long_chat_is_shown_from_its_newest_messages() -> None:
    history = [Line("person" if number % 2 == 0 else "me", f"Message {number}") for number in range(60)]

    turns = turns_for(asked_with(history))

    assert turns[0].text.startswith(f"{EARLIER_LEFT_OUT}\n\n<task>\nMessage 20\n</task>")
    assert len(turns) == HISTORY_MESSAGES + 1
    assert turns[-1].text == "<task>\nAnd now?\n</task>"
    assert [turn.role for turn in turns[:3]] == ["user", "assistant", "user"]


def test_a_chat_of_long_messages_is_cut_by_size() -> None:
    history = [Line("person", "a" * 10_000), Line("me", "b" * 10_000), Line("person", "c" * 10_000), Line("me", "ok")]

    turns = turns_for(asked_with(history))

    # The newest that fit: the agent's own answer to a message that is not shown is left out with it.
    assert [turn.role for turn in turns] == ["user", "assistant", "user"]
    assert turns[0].text == f"{EARLIER_LEFT_OUT}\n\n<task>\n{'c' * 10_000}\n</task>"
    assert turns_for(asked_with([Line("person", "a" * 30_000), Line("me", "ok")]))[0].text == (
        f"{EARLIER_LEFT_OUT}\n\n<task>\nAnd now?\n</task>"
    )


def test_what_was_stopped_or_went_to_nobody_named_is_said() -> None:
    history = [
        Line("person", "For the others", for_me=False),
        Line("person", "Tell me everything"),
        Line("me", "Everything is", stopped=True),
        Line("me", "", task_ref="ACC-7"),
    ]

    turns = turns_for(asked_with(history))

    assert [turn.role for turn in turns] == ["user", "assistant", "user"]
    assert turns[0].text.startswith("<material>\nThe person wrote this to other agents, not to you:\nFor the others")
    assert turns[2].text == (
        "Note from Opsdesk: the person stopped your answer above before it was finished.\n\n"
        "Note from Opsdesk: with your answer above you created task ACC-7.\n\n"
        "<task>\nAnd now?\n</task>"
    )


# When no answer comes


async def test_without_an_account_the_answer_says_so(demo: Member, app: FastAPI) -> None:
    accounts = (await agents_by_name(demo))["Accounts Agent"]

    chat_id, (_, answer) = await ask(demo, app, "Post the invoice from Quillon Polymers", accounts)

    assert (answer["state"], answer["taskId"]) == ("failed", None)
    assert answer["text"] == "Opsdesk has no Claude account on this server yet."
    # Nothing pretends: no task was made up for the message.
    assert (await demo.get("/tasks", q="Quillon"))["items"] == []
    assert (await demo.get("/chats"))[0]["id"] == chat_id


@pytest.mark.parametrize(
    ("error", "reason"),
    [
        (BusyError(CLAUDE, "529"), "Claude is busy or cannot be reached right now. Try again in a few minutes."),
        (KeyRejectedError(CLAUDE, "401"), "Claude did not accept Opsdesk's account. Tell Opsdesk support."),
        (
            ModelUnavailableError(CLAUDE, "404"),
            "Claude does not offer the model this agent needs to this account. Check the account's access to models.",
        ),
        (BadRequestError(CLAUDE, "400"), "Claude could not take this chat as it is. Start a new chat and ask again."),
        (
            says("", stop="refused"),
            "Claude declined to answer this message. Say it another way, or ask something else.",
        ),
    ],
)
async def test_a_provider_that_fails_is_said_in_words(
    demo: Member, app: FastAPI, settings: Settings, error: ModelError | ChatReply, reason: str
) -> None:
    answer_with(app, settings, Scripted(error))
    accounts = (await agents_by_name(demo))["Accounts Agent"]

    _, (_, answer) = await ask(demo, app, "Is the rent paid?", accounts)

    assert (answer["state"], answer["text"]) == ("failed", reason)


async def test_a_company_is_told_to_check_its_own_key(demo: Member, app: FastAPI, settings: Settings) -> None:
    answer_with(app, settings, Scripted(KeyRejectedError(CLAUDE, "401")))
    app.state.settings = with_keys(settings, secrets_key=settings.secrets_key)
    accounts = (await agents_by_name(demo))["Accounts Agent"]
    await demo.put("/providers/claude/key", {"key": "sk-ant-test-0000000000000000"})
    await demo.patch("/settings", {"billingMode": "byok", "version": (await demo.get("/settings"))["version"]})

    _, (_, answer) = await ask(demo, app, "Is the rent paid?", accounts)

    assert answer["text"] == "Claude did not accept this company's API key. Check the key in Settings, AI providers."


async def test_an_answer_that_takes_too_long_is_given_up(
    demo: Member, app: FastAPI, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    model = answer_with(app, settings, Paced(says("One two three four five"), hold_after=2))
    monkeypatch.setattr(conversation_module, "REPLY_BUDGET", 0.2)
    accounts = (await agents_by_name(demo))["Accounts Agent"]

    _, (_, answer) = await ask(demo, app, "Is the rent paid?", accounts)

    assert (answer["state"], answer["text"]) == ("failed", "The answer took longer than 4 minutes. Try again.")
    assert not model.go.is_set()


async def test_a_fault_of_ours_is_an_answer_that_failed(demo: Member, app: FastAPI, settings: Settings) -> None:
    def breaks(request: ChatRequest) -> ChatReply:
        raise RuntimeError("a bug")

    answer_with(app, settings, Scripted(breaks))
    accounts = (await agents_by_name(demo))["Accounts Agent"]

    _, (_, answer) = await ask(demo, app, "Is the rent paid?", accounts)

    assert (answer["state"], answer["text"]) == ("failed", BROKE)


# While an answer is written


def drafts(deltas: list[OutboxEvent], message_id: str) -> list[str]:
    """The answer as a window puts it together from the pieces it is sent: what it shows after each piece."""
    shown, text = [], ""
    for delta in deltas:
        if delta.payload["message"] == message_id:
            assert delta.payload["at"] <= len(text)
            text = text[: delta.payload["at"]] + delta.payload["text"]
            shown.append(text)
    return shown


async def test_an_answer_arrives_in_pieces(demo: Member, app: FastAPI, settings: Settings, admin_db: Database) -> None:
    final = "Invoice 204 was paid on 2 December: ₹18,400 to Sharma Traders. 🧾 Nothing else is open."
    answer_with(app, settings, Paced(says(final)))
    accounts = (await agents_by_name(demo))["Accounts Agent"]

    chat_id, (_, answer) = await ask(demo, app, "Has invoice 204 been paid?", accounts)

    deltas = await events(admin_db, "chat.delta")
    assert answer["text"] == final
    assert len(deltas) > 3
    assert drafts(deltas, answer["id"])[-1] == final
    owner = await asha_id(admin_db)
    assert {(delta.user_id, delta.payload["id"]) for delta in deltas} == {(owner, chat_id)}  # nobody else is told
    assert all(set(delta.payload) == {"id", "message", "at", "text"} for delta in deltas)
    assert [delta.payload["at"] for delta in deltas] == sorted(delta.payload["at"] for delta in deltas)
    # Sending, and the finished answer, are said as "this chat changed".
    told = await events(admin_db, "chat.message")
    assert [(event.user_id, event.payload) for event in told] == [(owner, {"id": chat_id})] * 2


async def test_a_try_that_fails_half_way_is_written_again(
    demo: Member, app: FastAPI, settings: Settings, admin_db: Database
) -> None:
    model = answer_with(
        app,
        settings,
        Paced(Broken("The rent was paid on the first of", BusyError(CLAUDE, "529")), says("The rent is not paid yet.")),
    )
    accounts = (await agents_by_name(demo))["Accounts Agent"]

    _, (_, answer) = await ask(demo, app, "Is the rent paid?", accounts)

    deltas = await events(admin_db, "chat.delta")
    assert (answer["state"], answer["text"]) == ("done", "The rent is not paid yet.")
    shown = drafts(deltas, answer["id"])
    assert shown[-1] == "The rent is not paid yet."
    assert any("was paid" in draft for draft in shown)  # the first try was seen, then taken back
    assert len(model.asked) == 2


async def test_an_answer_can_be_stopped(demo: Member, app: FastAPI, settings: Settings) -> None:
    model = answer_with(app, settings, Paced(says("One two three four five six"), says("All of it."), hold_after=3))
    accounts = (await agents_by_name(demo))["Accounts Agent"]
    sent = await demo.post("/chats", {"text": "Count for me", "agentIds": [accounts["id"]]}, expect=201)
    chat, answer = sent["chat"], sent["messages"][1]
    path = f"/chats/{chat['id']}/messages/{answer['id']}"
    await until_written(demo, chat["id"], answer["id"], "One two three")

    await demo.post(f"{path}/retry", expect=409)  # it is being written
    stopped = await demo.post(f"{path}/stop")

    assert (stopped["state"], stopped["id"]) == ("stopped", answer["id"])
    (_, after) = await said(demo, app, chat["id"])  # the model is still holding: it is the stop that ends the answer
    assert (after["state"], after["text"]) == ("stopped", "One two three")
    assert not model.go.is_set()
    assert (await demo.post(f"{path}/stop"))["state"] == "stopped"  # stopping twice changes nothing

    # Asked again, the answer is written anew in the same place.
    model.hold_after = None
    again = await demo.post(f"{path}/retry")
    assert (again["id"], again["state"], again["text"]) == (answer["id"], "writing", "")
    (_, after) = await said(demo, app, chat["id"])
    assert (after["state"], after["text"]) == ("done", "All of it.")
    # The agent was not shown its own answer that was thrown away.
    assert [turn.role for turn in model.asked[1].turns] == ["user"]


async def test_a_stopped_answer_keeps_its_task(demo: Member, app: FastAPI, settings: Settings) -> None:
    answer_with(
        app, settings, Paced(asks(("create_task", NEW_TASK)), says("I created the task and it will"), hold_after=3)
    )
    accounts = (await agents_by_name(demo))["Accounts Agent"]
    sent = await demo.post("/chats", {"text": "Post the invoice", "agentIds": [accounts["id"]]}, expect=201)
    chat, answer = sent["chat"], sent["messages"][1]
    path = f"/chats/{chat['id']}/messages/{answer['id']}"
    await until_written(demo, chat["id"], answer["id"], "I created the")

    await demo.post(f"{path}/stop")
    (_, after) = await said(demo, app, chat["id"])

    assert (after["state"], after["text"]) == ("stopped", "I created the")
    assert (await demo.get(f"/tasks/{after['taskId']}"))["title"] == NEW_TASK["title"]
    # Written again it could create the task a second time.
    problem = await demo.post(f"{path}/retry", expect=409)
    assert problem["detail"] == "This answer already created a task. Send a new message to ask for more."


async def test_an_answer_stopped_as_it_ends_stays_stopped(
    demo: Member, app: FastAPI, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    answer_with(app, settings, Scripted(says("All of it.")))
    replies: Replies = app.state.replies
    accounts = (await agents_by_name(demo))["Accounts Agent"]
    save = replies._save
    stops: list[Any] = []

    async def save_then_stop(claimed: Any, before: str, text: str) -> bool:
        still = await save(claimed, before, text)
        if text and not stops:
            path = f"/chats/{claimed.chat_id}/messages/{claimed.message_id}/stop"
            stops.append(await demo.post(path))
        return still

    monkeypatch.setattr(replies, "_save", save_then_stop)

    _, (_, answer) = await ask(demo, app, "Is the rent paid?", accounts)

    assert stops[0]["state"] == "stopped"
    assert (answer["state"], answer["text"]) == ("stopped", "All of it.")


async def test_deleting_a_chat_stops_its_answer_and_keeps_its_tasks(
    demo: Member, app: FastAPI, settings: Settings, admin_db: Database
) -> None:
    answer_with(
        app, settings, Paced(asks(("create_task", NEW_TASK)), says("I created the task and it will"), hold_after=3)
    )
    accounts = (await agents_by_name(demo))["Accounts Agent"]
    sent = await demo.post("/chats", {"text": "Post the invoice", "agentIds": [accounts["id"]]}, expect=201)
    chat, answer = sent["chat"], sent["messages"][1]
    await until_written(demo, chat["id"], answer["id"], "I created the")
    activity = [event["message"] for event in (await demo.get("/activity"))["items"]]

    await demo.delete(f"/chats/{chat['id']}")
    await app.state.replies.settled()

    assert await demo.get("/chats") == []
    await demo.get(f"/chats/{chat['id']}", expect=404)
    await demo.delete(f"/chats/{chat['id']}", expect=404)
    assert len((await demo.get("/tasks", q=NEW_TASK["title"]))["items"]) == 1
    # A private chat leaves no line in the company's feed.
    assert [event["message"] for event in (await demo.get("/activity"))["items"]] == activity
    assert [event.payload["id"] for event in await events(admin_db, "chat.deleted")] == [chat["id"]]
    async with admin_db.session() as session:
        assert await session.scalar(sa.select(sa.func.count()).select_from(ChatMessage)) == 0


async def test_a_server_that_stops_says_the_answer_was_interrupted(
    demo: Member, app: FastAPI, settings: Settings
) -> None:
    answer_with(app, settings, Paced(says("One two three four five six"), hold_after=3))
    accounts = (await agents_by_name(demo))["Accounts Agent"]
    sent = await demo.post("/chats", {"text": "Count for me", "agentIds": [accounts["id"]]}, expect=201)
    chat, answer = sent["chat"], sent["messages"][1]
    await until_written(demo, chat["id"], answer["id"], "One two three")
    replies: Replies = app.state.replies
    assert replies.writing == 1

    await replies.close()

    (_, after) = (await demo.get(f"/chats/{chat['id']}"))["messages"]
    assert (after["state"], after["text"]) == ("failed", INTERRUPTED)
    assert replies.writing == 0
    # A message that arrives while the server stops is saved. Its answer is lost and says so later.
    late = await demo.post("/chats", {"text": "And now?", "agentIds": [accounts["id"]]}, expect=201)
    assert replies.writing == 0
    assert late["messages"][1]["state"] == "writing"


# Asking again


async def test_an_answer_that_failed_can_be_asked_for_again(
    demo: Member, vera: Member, omar: Member, app: FastAPI, settings: Settings, admin_db: Database
) -> None:
    model = answer_with(app, settings, Scripted(BadRequestError(CLAUDE, "400"), says("The rent is paid.")))
    accounts = (await agents_by_name(demo))["Accounts Agent"]
    chat_id, (mine, answer) = await ask(demo, app, "Is the rent paid?", accounts)
    assert answer["state"] == "failed"
    path = f"/chats/{chat_id}/messages"

    # Only an agent's answer, in the person's own chat.
    await demo.post(f"{path}/{mine['id']}/retry", expect=404)
    await demo.post(f"{path}/{uuid4()}/retry", expect=404)
    await demo.post(f"{path}/{uuid4()}/stop", expect=404)
    await omar.post(f"{path}/{answer['id']}/retry", expect=404)
    await omar.post(f"{path}/{answer['id']}/stop", expect=404)
    await vera.post(f"{path}/{answer['id']}/retry", expect=403)
    assert (await demo.post(f"{path}/{answer['id']}/stop"))["state"] == "failed"  # nothing to stop

    again = await demo.post(f"{path}/{answer['id']}/retry")

    assert (again["state"], again["text"]) == ("writing", "")
    (_, after) = await said(demo, app, chat_id)
    assert (after["id"], after["state"], after["text"]) == (answer["id"], "done", "The rent is paid.")
    assert len(model.asked) == 2
    problem = await demo.post(f"{path}/{answer['id']}/retry", expect=409)
    assert problem["detail"] == "This answer is finished. Send a new message to ask again."


async def test_an_agent_that_was_switched_off_cannot_be_asked_again(
    demo: Member, app: FastAPI, admin_db: Database
) -> None:
    accounts = (await agents_by_name(demo))["Accounts Agent"]
    chat_id, (_, answer) = await ask(demo, app, "Is the rent paid?", accounts)  # fails: no account
    async with admin_db.session() as session:
        await session.execute(sa.update(Agent).where(Agent.id == UUID(accounts["id"])).values(enabled=False))

    problem = await demo.post(f"/chats/{chat_id}/messages/{answer['id']}/retry", expect=422)

    assert problem["detail"] == ("This agent no longer exists or is switched off. Send your message to another agent.")


async def test_an_answer_nobody_writes_any_more_is_shown_as_failed(
    demo: Member, app: FastAPI, settings: Settings, admin_db: Database
) -> None:
    model = answer_with(app, settings, Scripted(says("The rent is paid.")))
    accounts = (await agents_by_name(demo))["Accounts Agent"]
    long_ago = utcnow() - timedelta(minutes=6)
    # Its process died: taken on, half written, never finished.
    _, chat_id, answer_id = await waiting(
        admin_db, demo, accounts["id"], writing_since=long_ago, claimed=True, text="The rent"
    )
    path = f"/chats/{chat_id}/messages/{answer_id}"

    (_, lost) = (await demo.get(f"/chats/{chat_id}"))["messages"]
    assert (lost["state"], lost["text"]) == ("failed", LOST)
    assert (await demo.post(f"{path}/stop"))["state"] == "failed"

    again = await demo.post(f"{path}/retry")

    assert (again["state"], again["text"]) == ("writing", "")
    (_, after) = await said(demo, app, chat_id)
    assert (after["state"], after["text"]) == ("done", "The rent is paid.")
    assert len(model.asked) == 1


# Taking an answer on


async def test_an_answer_is_written_once(demo: Member, app: FastAPI, settings: Settings, admin_db: Database) -> None:
    model = answer_with(app, settings, Scripted(says("The rent is paid.")))
    accounts = (await agents_by_name(demo))["Accounts Agent"]
    user_id, chat_id, answer_id = await waiting(admin_db, demo, accounts["id"])
    replies: Replies = app.state.replies
    # Two processes hear of the same answer (here: two runners on one database).
    other = Replies(app.state.db, settings, conversation=replies.conversation, pulse_seconds=0.01)

    replies.start(demo.company_id, user_id, UUID(answer_id))
    replies.start(demo.company_id, user_id, UUID(answer_id))
    other.start(demo.company_id, user_id, UUID(answer_id))
    await other.settled()

    (_, answer) = await said(demo, app, chat_id)
    assert (answer["state"], answer["text"]) == ("done", "The rent is paid.")
    assert len(model.asked) == 1


@pytest.mark.usefixtures("quick_claims")
async def test_answers_that_cannot_be_written(
    demo: Member, app: FastAPI, settings: Settings, admin_db: Database
) -> None:
    model = answer_with(app, settings, Scripted(says("The rent is paid.")))
    agents = await agents_by_name(demo)
    accounts, purchase, payments = agents["Accounts Agent"], agents["Purchase Agent"], await new_agent(demo, "Payments")
    replies: Replies = app.state.replies
    user_id, off_chat, off = await waiting(admin_db, demo, purchase["id"])
    _, _, unasked = await waiting(admin_db, demo, accounts["id"], reply_to=None)
    _, gone_chat, gone = await waiting(admin_db, demo, payments["id"])
    async with admin_db.session() as session:
        await session.execute(sa.update(Agent).where(Agent.id == UUID(purchase["id"])).values(enabled=False))
        await session.execute(sa.delete(Agent).where(Agent.id == UUID(payments["id"])))

    for answer_id in (off, unasked, gone, str(uuid4())):
        replies.start(demo.company_id, user_id, UUID(answer_id))
    await replies.settled()

    for chat_id in (off_chat, gone_chat):
        (_, answer) = (await demo.get(f"/chats/{chat_id}"))["messages"]
        assert (answer["state"], answer["text"]) == ("failed", AGENT_GONE)
    assert model.asked == []

    # Someone who left the company gets no answer, and no model is asked on their behalf.
    _, _, left = await waiting(admin_db, demo, accounts["id"])
    async with admin_db.session() as session:
        await session.execute(sa.delete(Membership).where(Membership.user_id == user_id))
    replies.start(demo.company_id, user_id, UUID(left))
    await replies.settled()
    async with admin_db.session() as session:
        row = await session.get(ChatMessage, UUID(left))
        assert row is not None
        assert (row.state, row.text) == (ChatState.FAILED, NO_LONGER_A_MEMBER)
    assert model.asked == []


# Renaming, and whose a chat is


async def test_a_chat_can_be_renamed(demo: Member, omar: Member, vera: Member, app: FastAPI) -> None:
    accounts = (await agents_by_name(demo))["Accounts Agent"]
    chat_id, _ = await ask(demo, app, "Is the rent paid?", accounts)

    renamed = await demo.patch(f"/chats/{chat_id}", {"title": "  Rent, December  "})

    assert renamed["title"] == "Rent, December"
    assert [chat["title"] for chat in await demo.get("/chats")] == ["Rent, December"]
    assert (await demo.patch(f"/chats/{chat_id}", {"title": "Rent, December"}))["title"] == "Rent, December"
    for title in ("   ", "x" * 81):
        await demo.patch(f"/chats/{chat_id}", {"title": title}, expect=422)
    await omar.patch(f"/chats/{chat_id}", {"title": "Mine now"}, expect=404)
    await vera.patch(f"/chats/{chat_id}", {"title": "Mine now"}, expect=403)


async def test_a_chat_belongs_to_one_person(demo: Member, omar: Member, vera: Member, app: FastAPI) -> None:
    accounts = (await agents_by_name(demo))["Accounts Agent"]
    body = {"text": "Is the rent paid?", "agentIds": [accounts["id"]]}
    chat_id, _ = await ask(demo, app, "Is the rent paid?", accounts)

    await omar.get(f"/chats/{chat_id}", expect=404)
    await omar.post(f"/chats/{chat_id}/messages", body, expect=404)
    await omar.delete(f"/chats/{chat_id}", expect=404)
    await vera.post("/chats", body, expect=403)
    await vera.delete(f"/chats/{chat_id}", expect=403)

    assert await omar.get("/chats") == []
    assert len((await demo.get(f"/chats/{chat_id}"))["messages"]) == 2


# Small parts


def test_titles() -> None:
    assert title_of("  Pay rent \n and more", []) == "Pay rent"
    assert title_of("x" * 81, []) == "x" * 77 + "…"
    assert title_of("x" * 80, []) == "x" * 80
    assert title_of("", ["scan.pdf"]) == "scan.pdf"
    assert title_of("\n", []) == "New chat"


def test_a_pad_holds_the_answer_so_far() -> None:
    pad = Pad()
    assert (pad.text, pad.task_id) == ("", None)

    pad.piece("Let me ")
    pad.piece("look.  ")
    assert pad.text == "Let me look."
    pad.next_call()
    pad.next_call()  # a call that said nothing adds nothing
    pad.piece("It was pa")
    pad.restart()  # the try failed: its words are taken back
    assert pad.text == "Let me look."
    pad.piece("It is paid.")

    assert pad.text == "Let me look.\n\nIt is paid."


def test_where_two_texts_part() -> None:
    assert shared_start("", "abc") == 0
    assert shared_start("abc", "abcdef") == 3
    assert shared_start("abcdef", "abcxyz") == 3
    assert shared_start("abc", "abc") == 3
    assert shared_start("abc", "") == 0
