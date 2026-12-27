"""A message step with the company's Gmail connected: the draft is saved in the mailbox, and it is sent only
after a person approved it, or by an agent that works on its own."""

from collections.abc import AsyncIterator
from typing import Any
from uuid import UUID

import httpx
import pytest
import sqlalchemy as sa
from fastapi import FastAPI

from opsdesk_api.core.config import Settings
from opsdesk_api.core.db import Database
from opsdesk_api.engine.executors import StepFailedError
from opsdesk_api.engine.plan import Node
from opsdesk_api.modules.tasks.models import MessageDraft, Task
from opsdesk_api.runtime.agent import OLD_DRAFT

from .ai import Mine, says
from .conftest import Member
from .connections import FakeGoogle, api_error, connect, connected, integration
from .engine import Engine, running_engine
from .test_ai_agent import Desk, desk  # noqa: F401 (the fixture)
from .test_engine_runs import approvals_of, log, new_task
from .test_workspace_writes import TRIGGER, graph, new_agent_body

pytestmark = pytest.mark.usefixtures("clean_database")

BOX = "accounts@northstar.example"
NOTE = "Tells the customer when the order ships."
BODY = "Dear Meera,\n\nYour order ORD-5521 leaves our warehouse tomorrow.\n\nRegards,\nNorthstar"
ALREADY = "This step already sent a message to meera@customer.example when the task was done before."
DRAFT = Node("m", "message", "Reply to the customer", {"channel": "Email", "send": "Save as draft"})
ASKED = Node("m", "message", "Reply to the customer", {"channel": "Email", "send": "Send after approval"})
AT_ONCE = Node("m", "message", "Reply to the customer", {"channel": "Email", "send": "Send right away"})


def letter(to: str | None = "Meera Nair <meera@customer.example>", subject: str | None = "Your order ORD-5521") -> Any:
    return says({"ready": True, "to": to, "subject": subject, "body": BODY, "note": NOTE})


@pytest.fixture
async def google(app: FastAPI, settings: Settings, demo: Member) -> FakeGoogle:
    google = connected(app, settings)
    await connect(demo, google)
    google.requests.clear()
    return google


async def drafts(db: Database) -> list[MessageDraft]:
    async with db.session() as session:
        return list((await session.scalars(sa.select(MessageDraft).order_by(MessageDraft.created_at))).all())


# Writing


async def test_a_message_is_saved_as_a_draft_in_the_mailbox(
    desk: Any,  # noqa: F811
    app: FastAPI,
    google: FakeGoogle,
    admin_db: Database,
) -> None:
    at: Desk = await desk(letter(), hands=app.state.hands)

    outcome = await at.write(DRAFT)

    assert outcome.detail == f"Draft saved in Gmail ({BOX}), to meera@customer.example. {NOTE}"
    assert (
        outcome.output == f"Draft email to Meera Nair <meera@customer.example>\nSubject: Your order ORD-5521\n\n{BODY}"
    )
    assert outcome.ask is None
    [(draft, thread)] = google.drafts.values()
    assert (draft["To"], draft["Subject"], draft.get_content(), thread) == (
        "meera@customer.example",
        "Your order ORD-5521",
        f"{BODY}\n",
        None,
    )
    [kept] = await drafts(admin_db)
    assert (kept.status.value, kept.external_id, kept.recipients, kept.channel) == (
        "saved",
        "draft1",
        ["meera@customer.example"],
        "email",
    )

    # The step runs again (its worker stopped before the answer was recorded): one message, written once.
    again = await at.write(DRAFT)
    assert again.detail == outcome.detail
    assert (len(at.model.asked), len(google.drafts), len(await drafts(admin_db))) == (1, 1, 1)
    assert again.output is None  # what the task shows is not written twice
    assert google.sent == []


async def test_a_draft_for_a_name_waits_for_its_address(desk: Any, app: FastAPI, google: FakeGoogle) -> None:  # noqa: F811
    at: Desk = await desk(letter(to="Meera Nair", subject=None), hands=app.state.hands)

    saved = await at.write(DRAFT)
    asked = await (await desk(letter(to="Meera Nair"), hands=app.state.hands)).write(ASKED)

    assert saved.detail == f"Draft saved in Gmail ({BOX}). {NOTE}"
    draft, _ = google.drafts["draft1"]
    assert (draft["To"], draft["Subject"]) == (None, "Reply to the customer")  # named after its step
    # Nobody is asked to approve a message that cannot go anywhere.
    assert asked.ask is None
    assert asked.missing == (
        "The message was not sent: the message names no email address (it is for Meera Nair). Add the address to "
        f"the draft and send it from Gmail. Draft saved in Gmail ({BOX})."
    )


async def test_a_message_for_a_task_that_came_by_mail_is_a_reply(
    desk: Any,  # noqa: F811
    app: FastAPI,
    google: FakeGoogle,
    admin_db: Database,
) -> None:
    mail = google.mail("Where is my order?", "ORD-5521 has not arrived.", sender="Meera Nair <meera@customer.example>")
    at: Desk = await desk(letter(to=None, subject=None), hands=app.state.hands)
    async with admin_db.session() as session:
        source = {"document": "Where is my order?", "channel": "Gmail", "mail": {"id": mail.id}}
        await session.execute(sa.update(Task).where(Task.id == UUID(at.task_id)).values(source=source))

    outcome = await at.write(DRAFT)

    assert outcome.detail == f"Draft saved in Gmail ({BOX}), to meera@customer.example. {NOTE}"
    [(draft, thread)] = google.drafts.values()
    assert (draft["To"], draft["Subject"], draft["In-Reply-To"], thread) == (
        "meera@customer.example",
        "Re: Where is my order?",
        "<msg1@mail.example>",
        "thread1",
    )


async def test_a_draft_the_mailbox_does_not_take_stays_with_the_task(
    desk: Any,  # noqa: F811
    app: FastAPI,
    google: FakeGoogle,
    demo: Member,
) -> None:
    google.instead = [api_error(400, "Invalid To header", "INVALID_ARGUMENT")]
    refused = await (await desk(letter(), hands=app.state.hands)).write(DRAFT)
    google.instead = [httpx.ConnectError("no route")]
    silent = await (await desk(letter(), hands=app.state.hands)).write(ASKED)
    gmail = await integration(demo)
    await demo.post(f"/integrations/{gmail['id']}/disconnect")
    off = await (await desk(letter(), hands=app.state.hands)).write(ASKED)
    nobody = await (await desk(letter(), agent="Inventory Agent", hands=app.state.hands)).write(ASKED)
    alone = await (await desk(letter())).write(DRAFT)

    assert refused.detail == (
        f"Draft saved in the task's result, not in Gmail: Gmail refused the draft: Invalid To header {NOTE}"
    )
    # It was written, so a person can still approve it: it is saved in the mailbox when it is sent.
    assert silent.ask == "Send “Reply to the customer” to meera@customer.example"
    assert silent.detail == (
        "Draft saved in the task's result, not in Gmail: Gmail did not answer. It is sent when a person "
        f"approves. {NOTE}"
    )
    assert off.missing == (
        "The message was not sent: Gmail cannot be used: it is not connected. Draft saved in the task's result."
    )
    assert nobody.missing == (
        "The message was not sent: this agent has no mailbox. Give it Gmail in the agent builder, under “Tools it "
        "can use”. Draft saved in the task's result."
    )
    assert alone.detail == f"Draft saved in the task's result. {NOTE}"
    assert google.drafts == {}


# Sending


async def test_a_message_is_sent_only_after_a_person_said_yes(
    desk: Any,  # noqa: F811
    app: FastAPI,
    google: FakeGoogle,
    admin_db: Database,
) -> None:
    at: Desk = await desk(letter(), hands=app.state.hands)

    written = await at.write(ASKED)

    assert written.ask == "Send “Reply to the customer” to meera@customer.example"
    assert written.detail == (
        f"Draft saved in Gmail ({BOX}), to meera@customer.example. It is sent when a person approves. {NOTE}"
    )
    assert (len(google.drafts), google.sent) == (1, [])
    # Run again without a yes, it still sends nothing.
    assert (await at.write(ASKED)).ask == written.ask
    assert google.sent == []

    sent = await at.write(ASKED, approved=True)

    assert sent.detail == f"Sent to meera@customer.example from {BOX}. {NOTE}"
    assert sent.note == "Accounts Agent sent “Reply to the customer” to meera@customer.example"
    [message] = google.sent
    assert (message["To"], message.get_content()) == (
        "meera@customer.example",
        f"{BODY}\n",
    )  # the words that were approved
    assert len(at.model.asked) == 1
    [kept] = await drafts(admin_db)
    assert kept.status.value == "sent"
    assert kept.sent_at is not None
    # Once more: it is not sent twice.
    assert (await at.write(ASKED, approved=True)).detail == sent.detail
    assert len(google.sent) == 1


async def test_only_an_agent_that_works_on_its_own_sends_right_away(
    desk: Any,  # noqa: F811
    app: FastAPI,
    google: FakeGoogle,
) -> None:
    supervised: Desk = await desk(letter(), hands=app.state.hands)  # the Accounts Agent asks for selected actions
    alone: Desk = await desk(letter(), agent="Sales Operations Agent", hands=app.state.hands)

    held = await supervised.write(AT_ONCE)
    assert held.ask == "Send “Reply to the customer” to meera@customer.example"
    assert google.sent == []

    gone = await alone.write(AT_ONCE)
    assert gone.detail == f"Sent to meera@customer.example from {BOX}. {NOTE}"
    assert gone.output is not None
    assert gone.output.startswith("Draft email to Meera Nair")
    assert len(google.sent) == 1


async def test_a_message_that_cannot_be_sent_fails_the_step_and_keeps_its_words(
    desk: Any,  # noqa: F811
    app: FastAPI,
    google: FakeGoogle,
    admin_db: Database,
    demo: Member,
) -> None:
    at: Desk = await desk(letter(), hands=app.state.hands)
    await at.write(ASKED)

    google.instead = [httpx.Response(200, json={"id": "draft1"}), httpx.ReadTimeout("slow")]
    with pytest.raises(StepFailedError, match="Gmail did not answer, so the message may not have been sent"):
        await at.write(ASKED, approved=True)
    google.instead = [
        httpx.Response(200, json={"id": "draft1"}),
        api_error(400, "Recipient address rejected", "INVALID_ARGUMENT"),
    ]
    with pytest.raises(StepFailedError, match="Gmail refused to send the message: Recipient address rejected"):
        await at.write(ASKED, approved=True)

    # A draft that was saved with the task only is put in the mailbox when it is sent.
    google.instead = [httpx.ConnectError("no route")]
    late: Desk = await desk(letter(), hands=app.state.hands)
    await late.write(ASKED)
    assert (await late.write(ASKED, approved=True)).detail.startswith("Sent to meera@customer.example")  # type: ignore[union-attr]
    assert len(google.sent) == 1

    # Someone sent or deleted the draft in Gmail meanwhile: Opsdesk says so and sends nothing.
    google.drafts.clear()
    gone = await at.write(ASKED, approved=True)
    assert gone.detail == (
        "Not sent by Opsdesk: the draft is no longer in Gmail's Drafts. It was sent or deleted there. Look in "
        "Gmail's Sent folder."
    )
    assert (await at.write(ASKED, approved=True)).detail == gone.detail
    assert [kept.status.value for kept in await drafts(admin_db)] == ["gone", "sent"]

    # The mailbox is disconnected between the yes and the sending.
    third: Desk = await desk(letter(), hands=app.state.hands)
    await third.write(ASKED)
    gmail = await integration(demo)
    await demo.post(f"/integrations/{gmail['id']}/disconnect")
    last = await third.write(ASKED, approved=True)
    assert last.missing is not None
    assert last.missing.startswith("The message was not sent: Gmail cannot be used: it is not connected.")
    assert len(google.sent) == 1


# Through the engine


@pytest.fixture
async def engine(app: FastAPI, app_db: Database, dsn: str, google: FakeGoogle) -> AsyncIterator[Engine]:
    model = Mine("Answer Meera", letter())
    async with running_engine(app_db, dsn, model=model, hands=app.state.hands) as engine:
        yield engine


async def replies_agent(member: Member, send: str, policy: str = "selected") -> dict[str, Any]:
    gmail = await integration(member)
    message = {
        "id": "m",
        "kind": "message",
        "title": "Reply to the customer",
        "config": {"channel": "Email", "send": send},
    }
    body = await new_agent_body(
        member, name="Replies Agent", approvalPolicy=policy, workflow=graph(TRIGGER, message), tools=[gmail["id"]]
    )
    agent: dict[str, Any] = (await member.post("/agents", body, expect=201))["agent"]
    return agent


async def test_a_person_reads_the_draft_and_approves_and_it_is_sent(
    demo: Member, engine: Engine, google: FakeGoogle
) -> None:
    task_id = await new_task(demo, await replies_agent(demo, "Send after approval"), title="Answer Meera")

    waiting = await engine.until(demo, task_id, "waiting_approval")

    [request] = await approvals_of(demo, task_id)
    assert request["action"] == "Send “Reply to the customer” to meera@customer.example"
    # What is asked about can be read on the task while it waits.
    assert waiting["output"].endswith(BODY)
    assert waiting["steps"][1]["detail"] == (
        f"Draft saved in Gmail ({BOX}), to meera@customer.example. It is sent when a person approves. {NOTE}"
    )
    assert (len(google.drafts), google.sent) == (1, [])

    await demo.post(f"/approvals/{request['id']}/decision", {"decision": "approved"})
    done = await engine.until(demo, task_id, "completed")

    assert done["steps"][1]["detail"] == f"Sent to meera@customer.example from {BOX}. {NOTE}"
    assert "Replies Agent sent “Reply to the customer” to meera@customer.example" in log(done)
    assert [message["Subject"] for message in google.sent] == ["Your order ORD-5521"]
    assert done["output"].count("Draft email to") == 1


async def test_a_message_with_no_address_waits_for_one_and_is_then_written_anew(
    demo: Member, app: FastAPI, app_db: Database, dsn: str, google: FakeGoogle
) -> None:
    model = Mine("Answer Meera", letter(to="Meera Nair"), letter())
    async with running_engine(app_db, dsn, model=model, hands=app.state.hands) as engine:
        task_id = await new_task(demo, await replies_agent(demo, "Send after approval"), title="Answer Meera")
        stopped = await engine.until(demo, task_id, "failed")
        assert stopped["stopped"] == "missing"
        assert "names no email address (it is for Meera Nair)" in stopped["failure"]
        assert stopped["output"].endswith(BODY)  # what was written can be read while the task waits

        body = {"action": "retry", "note": "It is meera@customer.example."}
        await demo.post(f"/tasks/{task_id}/actions", body)
        waiting = await engine.until(demo, task_id, "waiting_approval")
        # The agent wrote it with what the person said, and the words of the first are not kept beside it.
        assert "It is meera@customer.example." in model.asked[1].turns[0].text
        assert waiting["output"].count("Draft email") == 1
        [request] = await approvals_of(demo, task_id)
        assert request["action"] == "Send “Reply to the customer” to meera@customer.example"
        await demo.post(f"/approvals/{request['id']}/decision", {"decision": "approved"})
        await engine.until(demo, task_id, "completed")
    assert [message["To"] for message in google.sent] == ["meera@customer.example"]


async def test_a_rejected_message_is_not_sent(demo: Member, engine: Engine, google: FakeGoogle) -> None:
    # Drawn to be sent right away, by an agent that does not work on its own: a person is asked all the same.
    task_id = await new_task(demo, await replies_agent(demo, "Send right away", "always"), title="Answer Meera")
    await engine.until(demo, task_id, "waiting_approval")
    [request] = await approvals_of(demo, task_id)

    await demo.post(f"/approvals/{request['id']}/decision", {"decision": "rejected", "comment": "Too early."})
    await engine.until(demo, task_id, "rejected")

    assert google.sent == []
    assert len(google.drafts) == 1  # it stays in Drafts, for a person to change or delete


async def test_an_agent_that_works_on_its_own_sends_without_asking(
    demo: Member, engine: Engine, google: FakeGoogle
) -> None:
    task_id = await new_task(demo, await replies_agent(demo, "Send right away", "autonomous"), title="Answer Meera")

    done = await engine.until(demo, task_id, "completed")

    assert await approvals_of(demo, task_id) == []
    assert done["steps"][1]["detail"] == f"Sent to meera@customer.example from {BOX}. {NOTE}"
    assert len(google.sent) == 1


async def test_a_message_that_was_approved_once_is_asked_about_again_when_the_task_is_run_again(
    demo: Member, engine: Engine, google: FakeGoogle, admin_db: Database
) -> None:
    task_id = await new_task(demo, await replies_agent(demo, "Send after approval"), title="Answer Meera")
    await engine.until(demo, task_id, "waiting_approval")
    [first] = await approvals_of(demo, task_id)
    await demo.post(f"/approvals/{first['id']}/decision", {"decision": "approved"})
    await engine.until(demo, task_id, "completed")
    assert len(google.sent) == 1

    await demo.post(f"/tasks/{task_id}/again", {"note": "The date is wrong."})
    await engine.until(demo, task_id, "waiting_approval")

    second, _ = await approvals_of(demo, task_id)
    assert second["status"] == "pending"
    assert second["reasons"][0] == ALREADY
    assert (len(google.sent), len(google.drafts)) == (1, 1)  # written anew, and not sent
    assert [kept.status.value for kept in await drafts(admin_db)] == ["sent", "saved"]

    await demo.post(f"/approvals/{second['id']}/decision", {"decision": "approved"})
    done = await engine.until(demo, task_id, "completed")
    assert len(google.sent) == 2
    assert done["output"].count("Draft email to") == 1


async def test_an_agent_that_works_on_its_own_does_not_send_a_second_message_unasked(
    demo: Member, app: FastAPI, app_db: Database, dsn: str, google: FakeGoogle
) -> None:
    """Run again must not mean that the customer gets another email without anyone knowing."""
    model = Mine("Answer Meera", letter())
    async with running_engine(app_db, dsn, model=model, hands=app.state.hands) as engine:
        task_id = await new_task(demo, await replies_agent(demo, "Send right away", "autonomous"), title="Answer Meera")
        await engine.until(demo, task_id, "completed")
        assert len(google.sent) == 1

        await demo.post(f"/tasks/{task_id}/again", {})
        await engine.until(demo, task_id, "waiting_approval")
        assert len(google.sent) == 1
        [request] = await approvals_of(demo, task_id)
        assert request["reasons"][0] == ALREADY

        # The agent is told that the customer has the first one.
        assert "The receiver has it." in model.asked[-1].turns[0].text
        await demo.post(f"/approvals/{request['id']}/decision", {"decision": "approved"})
        await engine.until(demo, task_id, "completed")
    assert len(google.sent) == 2


async def test_a_draft_of_the_round_before_is_named_when_it_is_still_in_the_mailbox(
    demo: Member, engine: Engine, google: FakeGoogle
) -> None:
    task_id = await new_task(demo, await replies_agent(demo, "Save as draft"), title="Answer Meera")
    await engine.until(demo, task_id, "completed")
    await demo.post(f"/tasks/{task_id}/again", {})
    done = await engine.until(demo, task_id, "completed")

    assert len(google.drafts) == 2
    assert OLD_DRAFT in done["steps"][1]["detail"]


async def test_a_message_that_may_have_been_sent_by_hand_is_not_followed_by_another_unasked(
    demo: Member, app: FastAPI, app_db: Database, dsn: str, google: FakeGoogle
) -> None:
    model = Mine("Answer Meera", letter())
    async with running_engine(app_db, dsn, model=model, hands=app.state.hands) as engine:
        task_id = await new_task(demo, await replies_agent(demo, "Send right away", "always"), title="Answer Meera")
        await engine.until(demo, task_id, "waiting_approval")
        [first] = await approvals_of(demo, task_id)
        google.drafts.clear()  # a person sent it from Gmail, and then approved it here
        await demo.post(f"/approvals/{first['id']}/decision", {"decision": "approved"})
        await engine.until(demo, task_id, "completed")

        await demo.post(f"/tasks/{task_id}/again", {})
        await engine.until(demo, task_id, "waiting_approval")
        second, _ = await approvals_of(demo, task_id)
    assert second["reasons"][0] == (
        "A message this step wrote before is no longer in Gmail's Drafts, so it may have been sent."
    )
    assert "so the receiver may have it" in model.asked[-1].turns[0].text
    assert google.sent == []
