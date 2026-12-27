"""People are told what needs them: who hears of what, how they choose it, what the bell holds, and the
emails that go out for it."""

import asyncio
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from typing import Any, cast
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa
from fastapi import FastAPI
from pydantic import SecretStr, ValidationError
from temporalio.client import Client

from opsdesk_api.core.config import Settings
from opsdesk_api.core.db import Database, utcnow
from opsdesk_api.engine.dispatcher import Dispatcher
from opsdesk_api.engine.executors import Job, StepFailedError
from opsdesk_api.engine.messages import TASK_QUEUE, Outcome
from opsdesk_api.models import (
    Approval,
    Integration,
    Membership,
    Notification,
    NotificationDelivery,
    NotificationDigest,
    OutboxEvent,
    Task,
    User,
)
from opsdesk_api.modules.approvals.enums import Approver
from opsdesk_api.modules.identity.enums import Role
from opsdesk_api.modules.identity.permissions import Permission
from opsdesk_api.modules.notifications.digest import Digests
from opsdesk_api.modules.notifications.enums import Channel, DeliveryKind, DeliveryStatus, Group, NotificationKind
from opsdesk_api.modules.notifications.letters import Day, Item, Listed, about, item_for, summary
from opsdesk_api.modules.notifications.mail import Email, MailError, SmtpMailer, compose, mailer_from
from opsdesk_api.modules.notifications.postman import LEFT, NO_MAIL_SERVER, READ_FIRST, RETRY_AFTER, TOO_OLD, Postman
from opsdesk_api.modules.notifications.routing import (
    TO_STARTER,
    Person,
    deciders,
    for_failure,
    managing,
    named,
    offered,
    wants,
)
from opsdesk_api.modules.notifications.service import DECIDED_FIRST, Note, Notifier
from opsdesk_api.modules.tasks.enums import EventTone, TaskStatus
from opsdesk_api.modules.usage.limits import tell

from .conftest import Member, add_member
from .engine import Engine, running_engine
from .mailbox import BUSY, NEVER, Sent, mail_server
from .test_engine_runs import act, agent_named, approvals_of, careful_agent, new_agent, new_task
from .test_engine_worker import Temporal, until
from .test_usage import plan
from .test_workspace_writes import ACTION, TRIGGER, graph

pytestmark = pytest.mark.usefixtures("clean_database")

WEB = "https://app.opsdesk.test"
COMPANY = UUID("018f0000-0000-7000-8000-00000000c0de")
TASK = UUID("018f0000-0000-7000-8000-00000000a001")


def person(name: str, role: Role, title: str = "") -> Person:
    return Person(uuid4(), role, name, f"{name.split()[0].lower()}@example.com", title)


OWNER = person("Meera Kulkarni", Role.OWNER, "Operations manager")
ADMIN = person("Nina Shah", Role.ADMIN)
MANAGER = person("Ravi Iyer", Role.MANAGER, "Accounts manager")
OPERATOR = person("Omar Khan", Role.OPERATOR)
VIEWER = person("Vera Das", Role.VIEWER)
EVERYONE = [OWNER, ADMIN, MANAGER, OPERATOR, VIEWER]


def names(people: list[Person]) -> list[str]:
    return [one.name.split()[0] for one in people]


# Who is told


def test_a_request_goes_to_everyone_who_may_decide_it() -> None:
    assert names(deciders(EVERYONE, Approver.MANAGER)) == ["Meera", "Nina", "Ravi"]
    assert names(deciders(EVERYONE, Approver.ADMIN)) == ["Meera", "Nina"]
    assert names(deciders(EVERYONE, Approver.OWNER)) == ["Meera"]
    # Someone who has answered is not asked again.
    assert names(deciders(EVERYONE, Approver.MANAGER, but=[ADMIN.user_id])) == ["Meera", "Ravi"]


def test_a_failure_goes_to_whoever_started_the_task_and_to_those_who_look_after_the_work() -> None:
    assert names(for_failure(EVERYONE, OPERATOR.user_id)) == ["Meera", "Nina", "Ravi", "Omar"]
    assert names(for_failure(EVERYONE, None)) == ["Meera", "Nina", "Ravi"]
    # A manager who started it is told once.
    assert names(for_failure(EVERYONE, MANAGER.user_id)) == ["Meera", "Nina", "Ravi"]


def test_trouble_goes_to_the_people_who_can_put_it_right() -> None:
    assert names(managing(EVERYONE, Permission.INTEGRATIONS_MANAGE)) == ["Meera", "Nina"]
    assert names(managing(EVERYONE, Permission.SETTINGS_EDIT)) == ["Meera", "Nina"]


def test_whom_a_notification_step_names() -> None:
    starter = OPERATOR.user_id
    assert names(named(TO_STARTER, EVERYONE, starter)) == ["Omar"]
    assert names(named("Managers, admins and owners", EVERYONE, starter)) == ["Meera", "Nina", "Ravi"]
    assert names(named("admins and owners", EVERYONE, starter)) == ["Meera", "Nina"]
    assert names(named("Owners", EVERYONE, starter)) == ["Meera"]
    assert len(named("Everyone in the company", EVERYONE, starter)) == 5
    # A workflow from before there were choices: a job title, a name or an address.
    assert names(named("Operations manager", EVERYONE, starter)) == ["Meera"]
    assert names(named("  ravi   iyer ", EVERYONE, starter)) == ["Ravi"]
    assert names(named("VERA@example.com", EVERYONE, starter)) == ["Vera"]
    # A name nobody has, or none: whoever started the task. Nobody did: nobody is told.
    assert names(named("Head of finance", EVERYONE, starter)) == ["Omar"]
    assert names(named("", EVERYONE, starter)) == ["Omar"]
    assert named(TO_STARTER, EVERYONE, None) == []


def test_a_person_gets_what_they_chose_and_otherwise_what_the_company_set() -> None:
    company = {"approvals": True, "failures": False, "daily_digest": False}
    # In Opsdesk everything is on until the person switches it off. The company's switches are about email.
    assert wants(Group.FAILURES, Channel.APP, {}, company) is True
    assert wants(Group.FAILURES, Channel.EMAIL, {}, company) is False
    assert wants(Group.APPROVALS, Channel.EMAIL, {}, company) is True
    # A switch the company never stored has its usual value.
    assert wants(Group.USAGE, Channel.EMAIL, {}, {}) is True
    assert wants(Group.DAILY_DIGEST, Channel.EMAIL, {}, {}) is False
    chosen = {(Group.FAILURES, Channel.EMAIL): True, (Group.APPROVALS, Channel.APP): False}
    assert wants(Group.FAILURES, Channel.EMAIL, chosen, company) is True
    assert wants(Group.APPROVALS, Channel.APP, chosen, company) is False
    assert wants(Group.APPROVALS, Channel.EMAIL, chosen, company) is True
    # The day's summary is an email and nothing else.
    assert wants(Group.DAILY_DIGEST, Channel.APP, {(Group.DAILY_DIGEST, Channel.APP): True}, company) is False


def test_a_role_is_offered_only_what_it_can_get() -> None:
    assert offered(Role.VIEWER) == [Group.DAILY_DIGEST]
    assert offered(Role.OPERATOR) == [Group.FAILURES, Group.DAILY_DIGEST]
    assert offered(Role.MANAGER) == [Group.APPROVALS, Group.FAILURES, Group.DAILY_DIGEST]
    assert offered(Role.ADMIN) == offered(Role.OWNER) == list(Group)


# What an email says

PREFERENCES = f"{WEB}/#/settings?company={COMPANY}&section=notifications"


def test_an_email_about_one_thing_says_it_and_has_one_button() -> None:
    item = item_for(
        NotificationKind.APPROVAL_REQUESTED,
        "Accounts Agent asks for approval: “Post the invoice”",
        "Post a Purchase voucher of ₹1,50,000 for Mehta Traders in Tally. The amount is above ₹1,00,000.",
        web=WEB,
        company_id=COMPANY,
        task_id=TASK,
    )
    letter = about([item], to="Meera Kulkarni", company="Northstar Distribution", preferences_url=PREFERENCES)

    assert letter.subject == "Accounts Agent asks for approval: “Post the invoice”"
    assert letter.text == (
        "Hello Meera,\n\n"
        "Accounts Agent asks for approval: “Post the invoice”\n\n"
        "Post a Purchase voucher of ₹1,50,000 for Mehta Traders in Tally. The amount is above ₹1,00,000.\n\n"
        f"Open the request: {WEB}/#/board?company={COMPANY}&task={TASK}\n\n"
        "You get this email because you are a member of Northstar Distribution in Opsdesk.\n"
        f"Choose what Opsdesk emails you: {PREFERENCES}"
    )
    # Nothing is decided from the email: its one button opens the request in Opsdesk.
    assert letter.html.count("<a ") == 2
    assert f'href="{WEB}/#/board?company={COMPANY}&amp;task={TASK}"' in letter.html
    assert ">Open the request</a>" in letter.html
    assert f'href="{PREFERENCES.replace("&", "&amp;")}"' in letter.html
    assert "approve" not in letter.html.lower().replace("asks for approval", "")


def test_where_an_email_leads() -> None:
    def leads(kind: NotificationKind, task_id: UUID | None = None) -> tuple[str, str]:
        item = item_for(kind, "A title", None, web=WEB, company_id=COMPANY, task_id=task_id)
        return item.action, item.url.removeprefix(f"{WEB}/#/")

    assert leads(NotificationKind.TASK_FAILED, TASK) == ("Open the task", f"board?company={COMPANY}&task={TASK}")
    assert leads(NotificationKind.STEP, TASK)[0] == "Open the task"
    assert leads(NotificationKind.APPROVAL_SECOND, TASK)[0] == "Open the request"
    assert leads(NotificationKind.INTEGRATION_ATTENTION) == (
        "Open Integrations",
        f"settings?company={COMPANY}&section=integrations",
    )
    assert leads(NotificationKind.USAGE) == ("Open Usage and billing", f"settings?company={COMPANY}&section=billing")
    assert leads(NotificationKind.STEP) == ("Open Opsdesk", f"board?company={COMPANY}")


def test_what_came_from_outside_is_shown_as_text() -> None:
    title = 'Agent could not finish “<img src=x onerror=alert(1)> & "quotes"”'
    item = Item(title, "<script>alert(2)</script>", f"{WEB}/#/board", "Open the task")
    letter = about([item], to="omar@example.com", company="A <b>bold</b> company", preferences_url=PREFERENCES)

    assert "<img" not in letter.html
    assert "<script" not in letter.html
    assert "<b>" not in letter.html
    assert "&lt;img src=x onerror=alert(1)&gt; &amp; &quot;quotes&quot;" in letter.html
    # Someone without a name is not called by their address.
    assert letter.text.startswith("Hello,\n")


def test_things_that_came_close_together_are_one_email() -> None:
    items = [
        Item(f"Agent could not finish “Task {n}”", "It failed.", f"{WEB}/t/{n}", "Open the task") for n in range(12)
    ]
    letter = about(items, to="Ravi", company="Northstar Distribution", preferences_url=PREFERENCES)

    assert letter.subject == "12 things in Opsdesk need a look at Northstar Distribution"
    assert "- Agent could not finish “Task 0”\nIt failed.\n  Open the task: https://app.opsdesk.test/t/0" in letter.text
    assert "“Task 9”" in letter.text
    assert "“Task 10”" not in letter.text
    assert "And 2 more. Opsdesk has them all under the bell." in letter.text
    assert letter.html.count(">Open the task</a>") == 10


def test_the_days_summary() -> None:
    day = Day(
        date(2026, 12, 11),
        finished=14,
        failed=1,
        waiting=2,
        failed_tasks=[Listed("ACC-7", "Reconcile the bank", f"{WEB}/t/7")],
        waiting_tasks=[Listed("ACC-8", "Pay <Mehta>", f"{WEB}/t/8"), Listed("PUR-2", "Order cartons", f"{WEB}/t/2")],
        connections=["Gmail"],
    )
    letter = summary(
        day, to="Meera K", company="Northstar Distribution", board=f"{WEB}/#/board", preferences_url=PREFERENCES
    )

    assert letter.subject == "Northstar Distribution in Opsdesk, 11 December"
    assert letter.text == (
        "Hello Meera,\n\n"
        "Today at Northstar Distribution:\n\n"
        "- 14 tasks were finished\n"
        "- 1 task stopped and waits for a person\n"
        "- 2 requests wait for a decision\n\n"
        "Waiting for a decision:\n"
        f"- ACC-8 Pay <Mehta>: {WEB}/t/8\n"
        f"- PUR-2 Order cartons: {WEB}/t/2\n\n"
        "Stopped:\n"
        f"- ACC-7 Reconcile the bank: {WEB}/t/7\n\n"
        "1 connection needs attention: Gmail.\n\n"
        f"Open the board: {WEB}/#/board\n\n"
        "You get this email because you are a member of Northstar Distribution in Opsdesk.\n"
        f"Choose what Opsdesk emails you: {PREFERENCES}"
    )
    assert "Pay &lt;Mehta&gt;" in letter.html
    assert Day(date(2026, 12, 11)).empty
    assert not day.empty


# Sending

LETTER = Email(
    "Meera Kulkarni",
    "meera@northstar.example",
    "Accounts Agent asks for approval: “Post the invoice”",
    "Hello Meera,\n\nA voucher of ₹1,50,000 waits.",
    "<p>A voucher of ₹1,50,000 waits.</p>",
    PREFERENCES,
)
SENDER = "Opsdesk <notifications@opsdesk.test>"


def test_a_message_is_text_and_html_from_opsdesk() -> None:
    message = compose(LETTER, SENDER)

    assert message["From"] == SENDER
    assert message["To"] == "Meera Kulkarni <meera@northstar.example>"
    assert message["Subject"] == LETTER.subject
    assert message["Message-ID"].endswith("@opsdesk.test>")
    assert message["Auto-Submitted"] == "auto-generated"
    assert message["List-Unsubscribe"] == f"<{PREFERENCES}>"
    plain, html = message.iter_parts()
    assert (plain.get_content_type(), html.get_content_type()) == ("text/plain", "text/html")
    assert plain.get_content().strip() == LETTER.text
    assert "₹1,50,000" in html.get_content()


def test_a_title_cannot_start_a_header_of_its_own() -> None:
    sly = Email(
        "Meera\r\nBcc: thief@example.com", "meera@northstar.example", "Hello\r\nBcc: thief@example.com", "t", "<p>t</p>"
    )
    message = compose(sly, SENDER)

    assert message["Bcc"] is None
    assert message["Subject"] == "Hello Bcc: thief@example.com"
    with pytest.raises(MailError) as refused:
        compose(Email("Meera", "not an address", "Hello", "t", "<p>t</p>"), SENDER)
    assert refused.value.final


async def test_smtp_hands_the_message_to_the_mail_server() -> None:
    async with mail_server() as box:
        mailer = SmtpMailer("127.0.0.1", box.port, sender=SENDER, security="none")
        await mailer.send(LETTER)

    [message] = box.messages
    assert message["To"] == "Meera Kulkarni <meera@northstar.example>"
    assert message["Subject"] == LETTER.subject
    body = message.get_body(("plain",))
    assert body is not None
    assert "₹1,50,000" in body.get_content()


async def test_a_mail_server_that_says_no_is_told_apart_from_one_that_is_busy() -> None:
    async with mail_server() as box:
        mailer = SmtpMailer("127.0.0.1", box.port, sender=SENDER, security="none", timeout=5)
        box.answers = {"RCPT": "550 no such person"}
        with pytest.raises(MailError) as gone:
            await mailer.send(LETTER)
        box.answers = {"RCPT": "451 try again later"}
        with pytest.raises(MailError) as later:
            await mailer.send(LETTER)
        box.answers = {"MAIL": "552 too much mail"}
        with pytest.raises(MailError) as full:
            await mailer.send(LETTER)
        port = box.port
    with pytest.raises(MailError) as away:
        await SmtpMailer("127.0.0.1", port, sender=SENDER, security="none", timeout=2).send(LETTER)

    assert (str(gone.value), gone.value.final) == ("The mail server refused the person's address.", True)
    assert later.value.final is False
    assert (str(full.value), full.value.final) == ("The mail server answered 552.", True)
    assert (str(away.value), away.value.final) == (
        "The mail server could not be reached (ConnectionRefusedError).",
        False,
    )
    # No address and no password is in what the row will keep.
    assert all("meera" not in str(problem.value) for problem in (gone, later, full, away))
    assert box.messages == []


def test_a_server_sends_email_only_when_it_is_told_where(settings: Settings) -> None:
    assert mailer_from(settings) is None
    assert not settings.mail_ready
    ready = settings.model_copy(
        update={"smtp_host": "smtp.example.com", "mail_from": SENDER, "smtp_password": SecretStr("s3cret")}
    )
    mailer = mailer_from(ready)
    assert isinstance(mailer, SmtpMailer)
    assert ready.mail_ready
    assert (mailer.host, mailer.port, mailer.sender, mailer.security) == ("smtp.example.com", 587, SENDER, "starttls")
    assert mailer.password == "s3cret"


def test_mail_settings_that_cannot_work_are_refused() -> None:
    def server(**values: Any) -> Settings:
        return Settings(_env_file=None, env="test", **values)

    with pytest.raises(ValidationError, match="go together"):
        server(smtp_host="smtp.example.com")
    with pytest.raises(ValidationError, match="go together"):
        server(mail_from=SENDER)
    with pytest.raises(ValidationError, match="must hold an address"):
        server(smtp_host="smtp.example.com", mail_from="Opsdesk")
    with pytest.raises(ValidationError, match="unencrypted"):
        Settings(
            _env_file=None,
            env="production",
            database_url="postgresql+asyncpg://db/opsdesk",
            auth_issuer="https://clerk.example.com",
            secrets_key="k",
            files_bucket="files",
            smtp_host="smtp.example.com",
            mail_from=SENDER,
            smtp_security="none",
        )
    assert server(smtp_host="localhost", mail_from=SENDER, smtp_security="none").mail_ready


# The people of the demo company


class Team:
    """Asha and Meera own the demo company. These four join it, one of each other role."""

    def __init__(self, demo: Member) -> None:
        self.asha = demo
        self.nina, self.ravi, self.omar, self.vera = (demo.as_(name) for name in ("nina", "ravi", "omar", "vera"))


@pytest.fixture
async def team(demo: Member, admin_db: Database) -> Team:
    for name, role in (("nina", Role.ADMIN), ("ravi", Role.MANAGER), ("omar", Role.OPERATOR), ("vera", Role.VIEWER)):
        await add_member(admin_db, demo.company_id, f"{name}@example.com", role)
    team = Team(demo)
    for member in (team.nina, team.ravi, team.omar, team.vera):
        await member.get("/me")  # signing in gives each their own name
    return team


@pytest.fixture
async def engine(app_db: Database, dsn: str) -> AsyncIterator[Engine]:
    async with running_engine(app_db, dsn) as engine:
        yield engine


async def inbox(member: Member) -> list[dict[str, Any]]:
    items: list[dict[str, Any]] = (await member.get("/notifications"))["items"]
    return items


async def unread(member: Member) -> int:
    return int((await member.get("/notifications"))["unread"])


async def owed(db: Database, member: Member, *statuses: DeliveryStatus) -> dict[str, list[NotificationDelivery]]:
    """The emails that are owed in the company, by the address of the person they are for."""
    wanted = statuses or (DeliveryStatus.WAITING,)
    async with db.session() as session:
        rows = await session.execute(
            sa.select(NotificationDelivery, User.email)
            .join(User, User.id == NotificationDelivery.user_id)
            .where(NotificationDelivery.company_id == member.company_id, NotificationDelivery.status.in_(wanted))
            .order_by(NotificationDelivery.created_at, NotificationDelivery.id)
        )
        found: dict[str, list[NotificationDelivery]] = {}
        for delivery, email in rows:
            found.setdefault(email.split("@")[0], []).append(delivery)
        return found


async def choose(member: Member, group: str, channel: str, on: bool) -> dict[str, Any]:
    chosen: dict[str, Any] = await member.put(
        "/notifications/preferences", {"group": group, "channel": channel, "on": on}
    )
    return chosen


async def company_default(member: Member, **switches: bool) -> None:
    settings = await member.get("/settings")
    await member.patch("/settings", {"version": settings["version"], "notifications": switches})


async def user_id(db: Database, name: str) -> UUID:
    async with db.session() as session:
        found = await session.scalar(sa.select(User.id).where(User.email == f"{name}@example.com"))
    assert found is not None
    return UUID(str(found))


# A request that waits


async def test_a_request_tells_everyone_who_may_decide_it_and_nobody_else(
    team: Team, engine: Engine, admin_db: Database
) -> None:
    task_id = await new_task(team.asha, await careful_agent(team.asha))
    await engine.until(team.asha, task_id, "waiting_approval")
    [request] = await approvals_of(team.asha, task_id)

    [mine] = await inbox(team.asha)
    assert mine | {"id": "", "createdAt": ""} == {
        "id": "",
        "kind": "approval_requested",
        "tone": "warning",
        "title": "Careful Agent asks for approval: “Post the invoice”",
        "body": "Save the result. Careful Agent's workflow asks for a person here.",
        "taskId": task_id,
        "approvalId": request["id"],
        "integrationId": None,
        "createdAt": "",
        "readAt": None,
    }
    assert [one["title"] for one in await inbox(team.ravi)] == [mine["title"]]
    assert [one["title"] for one in await inbox(team.nina)] == [mine["title"]]
    # An operator and a viewer cannot decide it: they are not told.
    assert await inbox(team.omar) == []
    assert await inbox(team.vera) == []
    # The company's default sends approval requests by email too. Meera owns the company and never signed in.
    assert sorted(await owed(admin_db, team.asha)) == ["asha", "meera", "nina", "ravi"]

    # Ravi decides. Nobody else needs to look at it now, and no email about it goes out any more.
    await team.ravi.post(f"/approvals/{request['id']}/decision", {"decision": "approved"})
    assert await unread(team.asha) == 0
    assert await unread(team.nina) == 0
    assert [one["readAt"] is not None for one in await inbox(team.asha)] == [True]
    assert await owed(admin_db, team.asha) == {}
    dropped = await owed(admin_db, team.asha, DeliveryStatus.DROPPED)
    assert {delivery.problem for deliveries in dropped.values() for delivery in deliveries} == {DECIDED_FIRST}


async def test_a_request_that_waits_on_reminds_and_one_passed_up_tells_the_next_level(
    team: Team, engine: Engine, admin_db: Database
) -> None:
    task_id = await new_task(team.asha, await careful_agent(team.asha))  # "Remind after 4 hours"
    await engine.until(team.asha, task_id, "waiting_approval")
    # The engine's clock is moved by hand. The request's own time is the database's: move it too.
    async with admin_db.session() as session:
        await session.execute(sa.update(Approval).values(requested_at=utcnow() - timedelta(hours=4)))
    await engine.task(team.asha, task_id, lambda task: "Still waiting" in task["events"][-1]["message"], hours=4)

    newest = (await inbox(team.ravi))[0]
    assert (newest["kind"], newest["title"]) == ("approval_reminder", "Still waiting for approval: “Post the invoice”")
    assert newest["body"] == "Save the result. Nobody has decided for 4 hours."
    assert await unread(team.ravi) == 2
    assert await inbox(team.omar) == []

    # Another workflow passes its request up after a day: it then needs an admin, and the admins hear so.
    sign_off = {"id": "ok", "kind": "approval", "title": "Sign off", "config": {"timeout": "Pass it up after 1 day"}}
    patient = await new_agent(team.asha, "Patient Agent", graph(TRIGGER, sign_off, ACTION))
    other = await new_task(team.asha, patient, "Pay the supplier")
    await engine.until(team.asha, other, "waiting_approval")
    await engine.task(team.asha, other, lambda task: "now needs" in task["events"][-1]["message"], hours=24)

    passed_up = "“Pay the supplier” waited 1 day for approval and now needs an admin or the owner"
    assert (await inbox(team.nina))[0]["title"] == passed_up
    assert (await inbox(team.asha))[0]["kind"] == "approval_escalated"
    # The manager was asked at first and may no longer decide it.
    assert passed_up not in [one["title"] for one in await inbox(team.ravi)]


async def test_a_request_that_needs_two_tells_the_others_after_the_first_yes(
    team: Team, engine: Engine, admin_db: Database
) -> None:
    task_id = await new_task(team.asha, await careful_agent(team.asha))
    await engine.until(team.asha, task_id, "waiting_approval")
    [request] = await approvals_of(team.asha, task_id)
    async with admin_db.session() as session:
        await session.execute(sa.update(Approval).where(Approval.id == UUID(request["id"])).values(needed=2))

    await team.ravi.post(f"/approvals/{request['id']}/decision", {"decision": "approved"})

    newest = (await inbox(team.asha))[0]
    assert (newest["kind"], newest["title"]) == (
        "approval_second",
        "Ravi approved “Post the invoice”. It needs a second person",
    )
    # Ravi has answered: he is not asked for the second yes.
    assert [one["kind"] for one in await inbox(team.ravi)] == ["approval_requested"]
    # The request still waits, so what was said about it stays unread.
    assert await unread(team.asha) == 2
    await team.nina.post(f"/approvals/{request['id']}/decision", {"decision": "approved"})
    assert await unread(team.asha) == 0
    assert await unread(team.ravi) == 0


# A task that fails


async def failing(job: Job) -> Outcome:
    # The demo company's own queued tasks run too. Only the test's task fails.
    if job.task.title != "Score the new leads":
        return Outcome(detail="Done")
    raise StepFailedError("Tally did not answer. Check that it is open on the office computer, then retry the task.")


async def test_a_failed_task_tells_its_starter_and_the_managers_until_someone_takes_care_of_it(
    team: Team, app_db: Database, dsn: str, admin_db: Database
) -> None:
    sales = await agent_named(team.asha, "Sales Operations Agent")
    async with running_engine(app_db, dsn, replace={"action": failing}) as engine:
        task_id = await new_task(team.omar, sales, "Score the new leads")
        await engine.until(team.omar, task_id, "failed")

        [mine] = await inbox(team.omar)
        assert (mine["kind"], mine["tone"], mine["taskId"]) == ("task_failed", "failure", task_id)
        assert mine["title"] == "Sales Operations Agent could not finish “Score the new leads”"
        assert (
            mine["body"] == "Tally did not answer. Check that it is open on the office computer, then retry the task."
        )
        assert [one["title"] for one in await inbox(team.ravi)] == [mine["title"]]
        assert await inbox(team.vera) == []
        async with admin_db.session() as session:
            starter = await session.scalar(sa.select(Task.created_by_id).where(Task.id == UUID(task_id)))
        assert starter == await user_id(admin_db, "omar")

        # Ravi starts it again: the others need not read about the failure any more.
        await act(team.ravi, task_id, "retry")
        assert await unread(team.omar) == 0
        assert await unread(team.asha) == 0
        # It fails again, and that is news again.
        await engine.until(team.omar, task_id, "failed")
        assert await unread(team.omar) == 1
        assert len(await inbox(team.omar)) == 2


# What each person chose


async def test_a_person_chooses_what_they_are_told_and_how(team: Team, engine: Engine, admin_db: Database) -> None:
    before = await team.ravi.get("/notifications/preferences")
    assert before == {
        "choices": [
            {"group": "approvals", "app": True, "email": True},
            {"group": "failures", "app": True, "email": True},
            {"group": "daily_digest", "app": None, "email": True},
        ],
        "emailReady": False,
        "address": "ravi@example.com",
        "digestHour": 18,
    }
    # Ravi wants requests by email only, Nina in Opsdesk only, and Asha not at all.
    after = await choose(team.ravi, "approvals", "app", False)
    assert after["choices"][0] == {"group": "approvals", "app": False, "email": True}
    await choose(team.nina, "approvals", "email", False)
    await choose(team.asha, "approvals", "app", False)
    await choose(team.asha, "approvals", "email", False)
    await choose(team.asha, "approvals", "email", False)  # chosen again: the same choice

    task_id = await new_task(team.asha, await careful_agent(team.asha))
    await engine.until(team.asha, task_id, "waiting_approval")

    assert await inbox(team.ravi) == []
    assert await unread(team.ravi) == 0
    assert len(await inbox(team.nina)) == 1
    assert await inbox(team.asha) == []
    assert sorted(await owed(admin_db, team.asha)) == ["meera", "ravi"]
    async with admin_db.session() as session:
        rows = (
            await session.scalars(sa.select(Notification).where(Notification.company_id == team.asha.company_id))
        ).all()
    # Asha has no row at all; Ravi's exists for his email and is not shown under the bell.
    ravi = await user_id(admin_db, "ravi")
    assert sorted((row.in_app, row.user_id == ravi) for row in rows) == [
        (False, True),
        (True, False),
        (True, False),
    ]


async def test_the_companys_switches_hold_for_people_who_have_not_chosen(
    team: Team, engine: Engine, admin_db: Database
) -> None:
    await company_default(team.asha, approvals=False, usage=False)
    await choose(team.nina, "approvals", "email", True)
    settings = await team.asha.get("/settings")
    assert settings["notifications"] == {
        "approvals": False,
        "failures": True,
        "dailyDigest": True,
        "integrationAlerts": False,
        "usage": False,
    }
    assert (await team.ravi.get("/notifications/preferences"))["choices"][0] == {
        "group": "approvals",
        "app": True,
        "email": False,
    }

    task_id = await new_task(team.asha, await careful_agent(team.asha))
    await engine.until(team.asha, task_id, "waiting_approval")

    # Everyone who may decide still sees it in Opsdesk. Only Nina, who chose so herself, gets an email.
    assert len(await inbox(team.ravi)) == 1
    assert len(await inbox(team.asha)) == 1
    assert sorted(await owed(admin_db, team.asha)) == ["nina"]


async def test_nobody_chooses_what_their_role_never_gets(team: Team) -> None:
    assert [one["group"] for one in (await team.vera.get("/notifications/preferences"))["choices"]] == ["daily_digest"]
    assert [one["group"] for one in (await team.nina.get("/notifications/preferences"))["choices"]] == [
        "approvals",
        "failures",
        "integration_alerts",
        "usage",
        "daily_digest",
    ]
    refused = await team.vera.put(
        "/notifications/preferences", {"group": "approvals", "channel": "email", "on": True}, 422
    )
    assert refused["detail"] == "Your role does not get this kind of notification."
    summary_in_app = {"group": "daily_digest", "channel": "app", "on": True}
    refused = await team.vera.put("/notifications/preferences", summary_in_app, 422)
    assert refused["detail"] == "The day's summary is an email. It cannot be switched on in Opsdesk."
    await team.vera.put("/notifications/preferences", {"group": "weather", "channel": "email", "on": True}, 422)


# The bell


async def note(db: Database, member: Member, to: list[str], title: str = "A task failed", **more: Any) -> None:
    """Tell these members something, the way the engine would."""
    async with db.acting_for(member.company_id) as session:
        notifier = Notifier(session, member.company_id)
        people = [one for one in await notifier.people() if one.email.split("@")[0] in to]
        assert len(people) == len(to)
        values = {"kind": NotificationKind.TASK_FAILED, "tone": EventTone.FAILURE} | more
        await notifier.tell(Note(title=title, **values), people)


async def test_the_bell_is_a_persons_own_and_pages_newest_first(team: Team, app_db: Database) -> None:
    for number in range(5):
        await note(app_db, team.asha, ["ravi"], f"Failure {number}")
    await note(app_db, team.asha, ["omar"], "Only for Omar")

    first = await team.ravi.get("/notifications", limit=2)
    assert ([one["title"] for one in first["items"]], first["unread"]) == (["Failure 4", "Failure 3"], 5)
    pages = await team.ravi.all_pages("/notifications", limit=2)
    assert [[one["title"] for one in page] for page in pages] == [
        ["Failure 4", "Failure 3"],
        ["Failure 2", "Failure 1"],
        ["Failure 0"],
    ]
    assert [one["title"] for one in await inbox(team.omar)] == ["Only for Omar"]
    assert await inbox(team.asha) == []

    # Reading is a person's own too: Omar cannot mark Ravi's as read, not even by naming them.
    ravis = [one["id"] for one in await inbox(team.ravi)]
    assert await team.omar.post("/notifications/read", {"ids": ravis}) == {"unread": 1}
    assert await unread(team.ravi) == 5
    assert await team.ravi.post("/notifications/read", {"ids": ravis[:2]}) == {"unread": 3}
    assert await team.ravi.post("/notifications/read", {"ids": ravis[:2]}) == {"unread": 3}
    assert [one["readAt"] is None for one in await inbox(team.ravi)] == [False, False, True, True, True]
    assert await team.ravi.post("/notifications/read", {}) == {"unread": 0}
    assert await unread(team.omar) == 1


async def test_a_happening_is_told_once_however_often_the_engine_says_it(team: Team, app_db: Database) -> None:
    for _ in range(2):
        await note(app_db, team.asha, ["ravi", "nina"], key="task:1:failed")
    await note(app_db, team.asha, ["ravi"], key="task:2:failed")

    assert len(await inbox(team.ravi)) == 2
    assert len(await inbox(team.nina)) == 1


async def test_only_the_person_hears_of_their_notification(team: Team, app_db: Database, admin_db: Database) -> None:
    await note(app_db, team.asha, ["ravi", "omar"])
    [mine] = await inbox(team.ravi)
    await team.ravi.post("/notifications/read", {"ids": [mine["id"]]})

    async with admin_db.session() as session:
        events = (
            await session.execute(
                sa.select(OutboxEvent.topic, OutboxEvent.user_id, OutboxEvent.payload)
                .where(OutboxEvent.company_id == team.asha.company_id, OutboxEvent.topic.like("notification.%"))
                .order_by(OutboxEvent.created_at, OutboxEvent.id)
            )
        ).all()
    ravi, omar = await user_id(admin_db, "ravi"), await user_id(admin_db, "omar")
    assert sorted((topic, user) for topic, user, _ in events) == sorted(
        [("notification.created", ravi), ("notification.created", omar), ("notification.read", ravi)]
    )
    assert {"id": mine["id"]} in [payload for _, _, payload in events]


async def test_a_long_text_is_cut_and_the_rest_is_on_the_task(team: Team, app_db: Database) -> None:
    await note(app_db, team.asha, ["ravi"], "T" * 400, body="word " * 400)

    [mine] = await inbox(team.ravi)
    assert len(mine["title"]) == 300
    assert mine["title"].endswith("…")
    assert len(mine["body"]) <= 1000
    assert mine["body"].endswith("word…")


# The postman

GAP = 300.0


async def test_what_is_owed_goes_out_as_one_email_per_person(team: Team, app_db: Database, admin_db: Database) -> None:
    await note(
        app_db, team.asha, ["ravi", "nina"], "Agent could not finish “Post the invoice”", body="Tally did not answer."
    )
    await note(app_db, team.asha, ["ravi"], "Agent could not finish “Pay the supplier”")
    sent = Sent()
    postman = Postman(app_db, sent, web_url=WEB, gap_seconds=GAP)

    assert await postman.send_due() == 2

    to_nina, to_ravi = sorted(sent.emails, key=lambda email: email.to_address)
    assert (to_nina.to_name, to_nina.to_address) == ("Nina", "nina@example.com")
    assert to_nina.subject == "Agent could not finish “Post the invoice”"
    assert "Tally did not answer." in to_nina.text
    assert "Open Opsdesk" in to_nina.text
    assert to_nina.preferences_url == f"{WEB}/#/settings?company={team.asha.company_id}&section=notifications"
    assert to_ravi.subject == "2 things in Opsdesk need a look at Northstar Distribution"
    assert "“Post the invoice”" in to_ravi.text
    assert "“Pay the supplier”" in to_ravi.text
    done = await owed(admin_db, team.asha, DeliveryStatus.SENT)
    assert {name: len(rows) for name, rows in done.items()} == {"nina": 1, "ravi": 2}
    assert {row.address for row in done["ravi"]} == {"ravi@example.com"}
    assert all(row.sent_at is not None and row.attempts == 1 and row.problem is None for row in done["ravi"])
    # Nothing is owed any more.
    assert await postman.send_due() == 0
    assert len(sent.emails) == 2


async def test_the_next_email_to_a_person_waits_and_takes_along_what_happened(team: Team, app_db: Database) -> None:
    sent = Sent()
    postman = Postman(app_db, sent, web_url=WEB, gap_seconds=GAP)
    await note(app_db, team.asha, ["ravi"], "The first failure")
    assert await postman.send_due() == 1
    for number in range(30):
        await note(app_db, team.asha, ["ravi"], f"Failure {number}")
    await note(app_db, team.asha, ["nina"], "Nina's first")

    # Ravi had an email a moment ago. Nina did not.
    assert await postman.send_due() == 1
    assert sent.subjects == ["The first failure", "Nina's first"]
    assert await postman.send_due(utcnow() + timedelta(seconds=GAP - 5)) == 0
    assert await postman.send_due(utcnow() + timedelta(seconds=GAP + 5)) == 1
    assert sent.subjects[-1] == "30 things in Opsdesk need a look at Northstar Distribution"
    assert "And 20 more." in sent.emails[-1].text


async def test_what_was_read_in_opsdesk_first_is_not_sent(team: Team, app_db: Database, admin_db: Database) -> None:
    await note(app_db, team.asha, ["ravi"], "Read at once")
    await note(app_db, team.asha, ["ravi"], "Not read")
    newest, oldest = await inbox(team.ravi)
    await team.ravi.post("/notifications/read", {"ids": [oldest["id"]]})
    sent = Sent()

    assert await Postman(app_db, sent, web_url=WEB).send_due() == 1

    assert sent.subjects == [newest["title"]] == ["Not read"]
    [dropped] = (await owed(admin_db, team.asha, DeliveryStatus.DROPPED))["ravi"]
    assert (dropped.problem, dropped.attempts) == (READ_FIRST, 0)


async def test_a_server_without_mail_closes_what_waits_and_says_why(
    team: Team, app_db: Database, admin_db: Database
) -> None:
    await note(app_db, team.asha, ["ravi"])

    assert await Postman(app_db, None, web_url=WEB).send_due() == 0

    [closed] = (await owed(admin_db, team.asha, DeliveryStatus.DROPPED))["ravi"]
    assert closed.problem == NO_MAIL_SERVER == "Email is not set up on this server."
    # It is still under the bell.
    assert await unread(team.ravi) == 1


async def test_an_email_that_fails_is_tried_again_later_and_given_up_in_the_end(
    team: Team, app_db: Database, admin_db: Database
) -> None:
    await note(app_db, team.asha, ["ravi"], "A failure")
    sent = Sent()
    postman = Postman(app_db, sent, web_url=WEB, gap_seconds=GAP)
    now = utcnow()

    sent.refuse(BUSY)
    assert await postman.send_due(now) == 0
    [waiting] = (await owed(admin_db, team.asha))["ravi"]
    assert (waiting.attempts, waiting.problem) == (1, "The mail server answered 451.")
    assert waiting.due_at == now + timedelta(seconds=RETRY_AFTER[0])
    # Not before its time.
    assert await postman.send_due(now + timedelta(seconds=30)) == 0
    assert sent.problems == []
    # The second try works: the reason is gone from the row.
    assert await postman.send_due(now + timedelta(seconds=61)) == 1
    [done] = (await owed(admin_db, team.asha, DeliveryStatus.SENT))["ravi"]
    assert (done.attempts, done.problem, sent.subjects) == (2, None, ["A failure"])

    # Another one never gets through: six tries over some hours, then it is given up.
    await note(app_db, team.asha, ["nina"], "Never arrives")
    sent.refuse(*[BUSY] * 6)
    moment, tries = utcnow(), 0
    while sent.problems:
        assert await postman.send_due(moment) == 0
        tries += 1
        moment += timedelta(hours=4)
    assert tries == len(RETRY_AFTER) + 1 == 6
    [lost] = (await owed(admin_db, team.asha, DeliveryStatus.FAILED))["nina"]
    assert (lost.attempts, lost.problem, lost.sent_at) == (6, "The mail server answered 451.", None)
    assert await postman.send_due(moment) == 0


async def test_an_address_the_mail_server_will_never_take_is_not_tried_again(
    team: Team, app_db: Database, admin_db: Database
) -> None:
    await note(app_db, team.asha, ["ravi", "nina"])
    sent = Sent()
    sent.refuse(NEVER, RuntimeError("a fault of our own"))

    assert await Postman(app_db, sent, web_url=WEB).send_due() == 0

    states = {
        name: (rows[0].status, rows[0].problem)
        for name, rows in (await owed(admin_db, team.asha, *DeliveryStatus)).items()
    }
    assert sorted(states.values()) == [
        (DeliveryStatus.FAILED, "The mail server refused the person's address."),
        # A fault in Opsdesk itself is tried again: the next version may have put it right.
        (DeliveryStatus.WAITING, "Opsdesk could not write the email (RuntimeError)."),
    ]


async def test_someone_who_left_and_news_that_grew_old_get_no_email(
    team: Team, app_db: Database, admin_db: Database
) -> None:
    await note(app_db, team.asha, ["ravi", "nina"])
    async with admin_db.session() as session:
        ravi = await user_id(admin_db, "ravi")
        await session.execute(
            sa.delete(Membership).where(Membership.user_id == ravi, Membership.company_id == team.asha.company_id)
        )
        await session.execute(
            sa.update(NotificationDelivery)
            .where(NotificationDelivery.user_id != ravi)
            .values(created_at=utcnow() - timedelta(hours=25))
        )
    sent = Sent()

    assert await Postman(app_db, sent, web_url=WEB).send_due() == 0

    closed = await owed(admin_db, team.asha, DeliveryStatus.DROPPED)
    assert {name: rows[0].problem for name, rows in closed.items()} == {"ravi": LEFT, "nina": TOO_OLD}
    assert sent.emails == []


class Stuck:
    """A summary that cannot be made: a fault of Opsdesk's own."""

    async def run(self) -> int:
        raise RuntimeError("a fault of our own")


async def test_the_worker_sends_what_is_owed_by_itself_and_one_job_that_fails_does_not_stop_the_other(
    team: Team, app_db: Database, dsn: str
) -> None:
    await note(app_db, team.asha, ["ravi"], "A failure")
    sent = Sent()

    def dispatcher(digests: Any) -> Dispatcher:
        return Dispatcher(
            app_db,
            dsn,
            cast(Client, Temporal()),
            task_queue=TASK_QUEUE,
            sweep_seconds=0.05,
            postman=Postman(app_db, sent, web_url=WEB, gap_seconds=0),
            post_seconds=0.05,
            digests=digests,
            digest_seconds=0.05,
        )

    async def subjects() -> bool:
        return "A failure" in sent.subjects

    working = asyncio.create_task(dispatcher(Stuck()).run())
    try:
        await until(subjects, True)
    finally:
        working.cancel()

    # With an hour that has come, the day's summary is made and sent in the same rounds.
    async def summaries() -> bool:
        return any(subject.startswith("Northstar Distribution in Opsdesk, ") for subject in sent.subjects)

    working = asyncio.create_task(dispatcher(Digests(app_db, hour=0)).run())
    try:
        await until(summaries, True)
    finally:
        working.cancel()


# The day's summary

IST = timedelta(hours=5, minutes=30)


def at(hour: int, minute: int = 0, day: int = 11) -> datetime:
    """A moment in December 2026 by the clock of the demo company, which is in India."""
    return datetime(2026, 12, day, hour, minute, tzinfo=UTC) - IST


async def test_the_days_summary_goes_once_to_the_people_who_asked_for_it(
    team: Team, app_db: Database, admin_db: Database, engine: Engine
) -> None:
    # The demo company sends the summary to people who have not chosen. Ravi does not want it.
    await choose(team.ravi, "daily_digest", "email", False)
    task_id = await new_task(team.asha, await careful_agent(team.asha), "Pay the supplier")
    await engine.until(team.asha, task_id, "waiting_approval")
    async with admin_db.session() as session:
        failed = (await session.scalars(sa.select(Task).where(Task.status == TaskStatus.FAILED))).all()
        finished = (await session.scalars(sa.select(Task).where(Task.status == TaskStatus.COMPLETED))).all()
        waiting = await session.scalar(
            sa.select(sa.func.count()).select_from(Task).where(Task.status == TaskStatus.WAITING_APPROVAL)
        )
        assert failed
        assert len(finished) >= 2
        # One task failed and two were finished today, by the company's clock. The others earlier.
        await session.execute(sa.update(Task).where(Task.finished_at.is_not(None)).values(finished_at=at(9, day=10)))
        for task in (failed[0], *finished[:2]):
            await session.execute(sa.update(Task).where(Task.id == task.id).values(finished_at=at(11)))
        await session.execute(sa.delete(NotificationDelivery))
    digests = Digests(app_db, hour=18)

    assert await digests.run(at(17, 59)) == 0
    assert await digests.run(at(18, 5)) == 5
    # Later the same day, and from a second worker: nothing more.
    assert await digests.run(at(18, 10)) == 0
    assert await digests.run(at(23, 50)) == 0

    owing = await owed(admin_db, team.asha)
    assert sorted(owing) == ["asha", "meera", "nina", "omar", "vera"]
    [mine] = owing["asha"]
    assert mine.kind is DeliveryKind.DIGEST
    assert mine.notification_id is None
    assert mine.payload is not None
    assert {key: mine.payload[key] for key in ("day", "finished", "failed", "waiting")} == {
        "day": "2026-12-11",
        "finished": 2,
        "failed": 1,
        "waiting": waiting,
    }
    assert [task["title"] for task in mine.payload["failedTasks"]] == [failed[0].title]
    assert "Pay the supplier" in [task["title"] for task in mine.payload["waitingTasks"]]

    sent = Sent()
    assert await Postman(app_db, sent, web_url=WEB, gap_seconds=GAP).send_due(at(18, 6)) == 5
    letter = next(email for email in sent.emails if email.to_address == "asha@example.com")
    assert letter.subject == "Northstar Distribution in Opsdesk, 11 December"
    assert "- 2 tasks were finished\n- 1 task stopped and waits for a person" in letter.text
    assert f"{WEB}/#/board?company={team.asha.company_id}&task={failed[0].id}" in letter.text
    assert f"Open the board: {WEB}/#/board?company={team.asha.company_id}\n" in letter.text
    async with admin_db.session() as session:
        made = (await session.scalars(sa.select(NotificationDigest))).all()
    assert [(row.day, row.people) for row in made] == [(date(2026, 12, 11), 5)]

    # The next day has its own.
    assert await digests.run(at(18, 0, day=12)) == 5


async def test_a_day_on_which_nothing_happened_sends_nothing(
    acme: Member, app_db: Database, admin_db: Database
) -> None:
    await choose(acme, "daily_digest", "email", True)

    # A new company is where its owner said it is, or in UTC: 18:00 there.
    assert await Digests(app_db, hour=18).run(datetime(2026, 12, 11, 18, 30, tzinfo=UTC) - IST) == 0

    assert await owed(admin_db, acme) == {}


# A notification step of a workflow


async def test_the_standard_workflow_reports_back_to_whoever_started_the_task(
    team: Team, engine: Engine, admin_db: Database, run_due: Any
) -> None:
    sales = await agent_named(team.asha, "Sales Operations Agent")
    task_id = await new_task(team.omar, sales, "Score the new leads")

    done = await engine.until(team.omar, task_id, "completed")

    assert (done["steps"][-1]["label"], done["steps"][-1]["detail"]) == ("Report back", "Told Omar in Opsdesk")
    [mine] = await inbox(team.omar)
    assert (mine["kind"], mine["tone"], mine["taskId"]) == ("step", "info", task_id)
    assert mine["title"] == "Report back: “Score the new leads”"
    assert mine["body"].startswith(f"Sales Operations Agent, {done['ref']}. ")
    # In Opsdesk only: the step does not say "by email".
    assert await inbox(team.asha) == []
    assert await owed(admin_db, team.asha) == {}


async def notifying_agent(member: Member, name: str, **config: str) -> dict[str, Any]:
    tell = {
        "id": "tell",
        "kind": "notification",
        "title": "Tell the team",
        "description": "The books are closed.",
        "config": config,
    }
    return await new_agent(member, name, graph(TRIGGER, tell))


async def test_a_step_tells_the_people_it_names_the_way_it_says(
    team: Team, app_db: Database, dsn: str, admin_db: Database
) -> None:
    by_email = await notifying_agent(team.asha, "Mail Agent", to="Admins and owners", via="Email")
    by_title = await notifying_agent(team.asha, "Title Agent", to="Operations manager", via="In-app")
    by_phone = await notifying_agent(team.asha, "Phone Agent", to="Owners", via="WhatsApp")

    async def last_step(engine: Engine, agent: dict[str, Any], status: str = "completed") -> str:
        done = await engine.until(team.omar, await new_task(team.omar, agent, "Close the books"), status)
        return str(done["steps"][-1]["detail"])

    async with running_engine(app_db, dsn, mail_ready=True) as engine:
        assert await last_step(engine, by_email) == "Told Asha, Meera Kulkarni and Nina in Opsdesk and by email"
        assert await last_step(engine, by_title) == "Told Meera Kulkarni in Opsdesk"
    [mine] = await inbox(team.nina)
    assert mine["title"] == "Tell the team: “Close the books”"
    assert mine["body"].partition(". ")[2] == "The books are closed."
    # The step says "Email": that is the workflow's choice, whatever each person chose for other news.
    assert sorted(await owed(admin_db, team.asha)) == ["asha", "meera", "nina"]
    assert await inbox(team.omar) == []

    # On a server that cannot send email the step says so.
    async with running_engine(app_db, dsn) as engine:
        assert await last_step(engine, by_email) == (
            "Told Asha, Meera Kulkarni and Nina in Opsdesk. No email was sent: email is not set up on this server"
        )
    assert {name: len(rows) for name, rows in (await owed(admin_db, team.asha)).items()} == {
        "asha": 1,
        "meera": 1,
        "nina": 1,
    }

    # A step that can tell nobody stops its task: it does not go on as if they knew.
    async with running_engine(app_db, dsn) as engine:
        assert await last_step(engine, by_phone, "failed") == (
            "Opsdesk cannot send WhatsApp messages yet. Choose Opsdesk or email in the agent's workflow."
        )
    assert [one["kind"] for one in await inbox(team.omar)] == ["task_failed"]


async def test_a_task_no_person_started_reports_back_to_nobody(
    team: Team, engine: Engine, admin_db: Database, run_due: Any
) -> None:
    sales = await agent_named(team.asha, "Sales Operations Agent")
    body = {"title": "Morning lead check", "agentId": sales["id"], "repeat": {"every": "day", "time": "09:00"}}
    await team.asha.post("/schedules", body, 201)
    async with admin_db.session() as session:
        await session.execute(sa.text("UPDATE schedules SET next_run_at = now() - interval '1 minute'"))
    assert await run_due() >= 1
    tasks = [task for task in (await team.asha.get("/tasks"))["items"] if task["title"] == "Morning lead check"]

    done = await engine.until(team.asha, tasks[0]["id"], "completed")

    assert done["steps"][-1]["detail"] == "Nobody was told: no person started this task"
    assert await inbox(team.asha) == []


# Trouble with the month and with connections


async def test_the_people_who_look_after_the_company_hear_that_the_month_is_nearly_used(
    team: Team, app_db: Database, admin_db: Database
) -> None:
    await plan(admin_db, actions=9000)  # the demo company has used 7,420: 82%
    async with app_db.acting_for(team.asha.company_id) as session:
        await tell(session, team.asha.company_id)
    async with app_db.acting_for(team.asha.company_id) as session:
        await tell(session, team.asha.company_id)  # told once

    [mine] = await inbox(team.nina)
    assert (mine["kind"], mine["tone"], mine["taskId"]) == ("usage", "warning", None)
    assert mine["title"] == "80% of this month's agent actions are used: 7,420 of 9,000."
    assert len(await inbox(team.asha)) == 1
    assert await inbox(team.ravi) == []
    assert sorted(await owed(admin_db, team.asha)) == ["asha", "meera", "nina"]


async def test_a_connection_that_stops_tells_the_people_who_can_connect_it_again_once_a_day(
    team: Team, app: FastAPI, admin_db: Database
) -> None:
    async with admin_db.session() as session:
        gmail = await session.scalar(
            sa.select(Integration).where(Integration.company_id == team.asha.company_id, Integration.kind == "gmail")
        )
    assert gmail is not None
    connections = app.state.connections
    await connections.needs_attention(
        team.asha.company_id, gmail.id, "Gmail needs to be connected again: Google ended its sign-in."
    )
    await connections.needs_attention(
        team.asha.company_id, gmail.id, "Gmail needs to be connected again: its sign-in has run out."
    )

    [mine] = await inbox(team.nina)
    assert (mine["kind"], mine["title"], mine["integrationId"]) == (
        "integration_attention",
        "Gmail needs attention",
        str(gmail.id),
    )
    assert mine["body"] == "Gmail needs to be connected again: Google ended its sign-in."
    assert len(await inbox(team.asha)) == 1
    assert await inbox(team.ravi) == []
    # The demo company does not send integration alerts by email unless a person asks for them.
    assert await owed(admin_db, team.asha) == {}
