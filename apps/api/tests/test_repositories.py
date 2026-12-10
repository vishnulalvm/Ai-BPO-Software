from datetime import timedelta
from typing import Any

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import IntegrityError, InvalidRequestError
from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.core.db import utcnow
from opsdesk_api.models import (
    ActivityEvent,
    ApprovalRule,
    Chat,
    ChatMessage,
    CompanySettings,
    Department,
    Membership,
    Schedule,
    Task,
    TaskStep,
    UsageRecord,
)
from opsdesk_api.modules.activity.enums import ActivityType
from opsdesk_api.modules.activity.repository import ActivityRepository
from opsdesk_api.modules.agents.enums import ModelProvider
from opsdesk_api.modules.agents.repository import AgentRepository
from opsdesk_api.modules.approvals.enums import ApprovalStatus
from opsdesk_api.modules.approvals.repository import ApprovalRepository
from opsdesk_api.modules.chats.enums import ChatRole
from opsdesk_api.modules.chats.repository import ChatRepository
from opsdesk_api.modules.companies.enums import BillingMode
from opsdesk_api.modules.companies.repository import CompanyRepository
from opsdesk_api.modules.identity.enums import Role
from opsdesk_api.modules.identity.repository import UserRepository
from opsdesk_api.modules.integrations.enums import IntegrationKind
from opsdesk_api.modules.integrations.repository import IntegrationRepository
from opsdesk_api.modules.tasks.enums import EventTone, RepeatEvery, StepState, TaskStatus
from opsdesk_api.modules.tasks.repository import ScheduleRepository, TaskRepository
from opsdesk_api.modules.usage.repository import AgentUsage, UsageRepository

from .factories import make_agent, make_approval, make_company, make_integration, make_task, make_user

GRAPH = {"nodes": [{"id": "n1", "kind": "trigger"}], "edges": []}


async def test_company_lookup_departments_and_settings(session: AsyncSession) -> None:
    companies = CompanyRepository(session)
    company = await make_company(session, "acme")
    await companies.add(Department(company_id=company.id, name="Sales", sort_order=1))
    await companies.add(Department(company_id=company.id, name="Finance", sort_order=0))
    await companies.add(
        CompanySettings(company_id=company.id, default_provider=ModelProvider.CLAUDE, billing_mode=BillingMode.MANAGED)
    )

    assert await companies.get(company.id) is company
    assert await companies.get_by_slug("acme") is company
    assert await companies.get_by_slug("nobody") is None
    assert [d.name for d in await companies.list_departments(company.id)] == ["Finance", "Sales"]
    settings = await companies.get_settings(company.id)
    assert settings is not None
    assert settings.status_labels == {}


async def test_user_email_is_unique_without_regard_to_case(session: AsyncSession) -> None:
    users = UserRepository(session)
    user = await make_user(session, "asha@example.com")
    assert await users.get(user.id) is user
    assert await users.get_by_email("Asha@Example.com") is user

    with pytest.raises(IntegrityError, match="uq_users_email_lower"):
        await make_user(session, "ASHA@example.com")


async def test_memberships_link_a_user_to_companies(session: AsyncSession) -> None:
    users = UserRepository(session)
    user = await make_user(session)
    first, second = await make_company(session, "first"), await make_company(session, "second")
    await users.add(Membership(user_id=user.id, company_id=first.id, role=Role.OWNER, title="Founder"))
    await users.add(Membership(user_id=user.id, company_id=second.id, role=Role.VIEWER))

    assert {m.company_id for m in await users.list_memberships(user.id)} == {first.id, second.id}
    membership = await users.get_membership(user.id, first.id)
    assert membership is not None
    assert membership.role is Role.OWNER


async def test_agents_come_in_board_order_with_their_tools(session: AsyncSession) -> None:
    agents = AgentRepository(session)
    company = await make_company(session)
    gmail = await make_integration(session, company, IntegrationKind.GMAIL, "Gmail")
    tally = await make_integration(session, company, IntegrationKind.TALLY, "Tally")
    second = await make_agent(session, company, "Second", sort_order=2)
    first = await make_agent(session, company, "First", sort_order=1)
    await agents.set_tools(first, [tally.id, gmail.id, gmail.id])

    listed = await agents.list(company.id)
    assert [a.name for a in listed] == ["First", "Second"]
    assert [tool.name for tool in listed[0].tools] == ["Gmail", "Tally"]
    assert listed[1].tools == []

    await agents.set_tools(first, [tally.id])
    assert [tool.name for tool in first.tools] == ["Tally"]
    assert (await agents.get(company.id, second.id)) is second


async def test_related_rows_must_be_loaded_explicitly(session: AsyncSession) -> None:
    """Async code cannot lazy-load. A forgotten selectinload fails at once instead of in production."""
    agent = await make_agent(session, await make_company(session))
    with pytest.raises(InvalidRequestError, match="lazy='raise'"):
        _ = agent.tools


async def test_saving_a_workflow_adds_a_version_and_keeps_the_old_ones(session: AsyncSession) -> None:
    agents = AgentRepository(session)
    company = await make_company(session)
    agent = await make_agent(session, company)
    assert await agents.get_active_workflow(company.id, agent.id) is None

    first = await agents.save_workflow(agent, GRAPH)
    second = await agents.save_workflow(agent, {**GRAPH, "edges": [{"id": "e1"}]})

    assert (first.version, second.version) == (1, 2)
    active = await agents.get_active_workflow(company.id, agent.id)
    assert active is not None
    assert active.id == second.id
    await session.refresh(first)
    assert first.is_active is False
    assert first.graph == GRAPH  # the old version is unchanged, for tasks that started with it
    assert await agents.get_workflow(company.id, first.id) is first


async def test_an_agent_cannot_have_two_active_workflows(session: AsyncSession) -> None:
    agents = AgentRepository(session)
    agent = await make_agent(session, await make_company(session))
    first = await agents.save_workflow(agent, GRAPH)
    await agents.save_workflow(agent, GRAPH)

    first.is_active = True
    with pytest.raises(IntegrityError, match="uq_workflows_agent_id_active"):
        await session.flush()


async def test_tasks_filter_by_status_and_agent(session: AsyncSession) -> None:
    tasks = TaskRepository(session)
    company = await make_company(session)
    accounts = await make_agent(session, company, "Accounts")
    sales = await make_agent(session, company, "Sales", task_prefix="SAL")
    now = utcnow()
    await make_task(session, accounts, "ACC-1", status=TaskStatus.RUNNING, updated_at=now - timedelta(minutes=5))
    await make_task(session, accounts, "ACC-2", status=TaskStatus.QUEUED, updated_at=now - timedelta(minutes=1))
    await make_task(session, sales, "SAL-1", status=TaskStatus.RUNNING, updated_at=now)

    async def refs(**filters: Any) -> list[str]:
        page, _ = await tasks.list(company.id, **filters)
        return [task.ref for task in page]

    assert await refs() == ["SAL-1", "ACC-2", "ACC-1"]
    assert await refs(statuses=[TaskStatus.RUNNING]) == ["SAL-1", "ACC-1"]
    assert await refs(agent_id=accounts.id) == ["ACC-2", "ACC-1"]
    assert await refs(search="acc-2") == ["ACC-2"]

    first, cursor = await tasks.list(company.id, limit=2)
    assert [task.ref for task in first] == ["SAL-1", "ACC-2"]
    assert cursor is not None
    second, end = await tasks.list(company.id, limit=2, cursor=cursor)
    assert ([task.ref for task in second], end) == (["ACC-1"], None)
    # A listed task has what a card shows. Reading its log would need a second query, which raises.
    assert first[0].steps == []
    with pytest.raises(InvalidRequestError):
        _ = first[0].events


async def test_task_detail_has_steps_and_log_in_order(session: AsyncSession) -> None:
    tasks = TaskRepository(session)
    company = await make_company(session)
    task = await make_task(session, await make_agent(session, company))
    await tasks.add(TaskStep(company_id=company.id, task_id=task.id, position=1, label="Second"))
    await tasks.add(TaskStep(company_id=company.id, task_id=task.id, position=0, label="First", state=StepState.DONE))
    await tasks.add_event(task, "Task created")
    await tasks.add_event(task, "Extraction failed", EventTone.FAILURE)
    session.expunge_all()

    detail = await tasks.get(company.id, task.id)
    assert detail is not None
    assert [s.label for s in detail.steps] == ["First", "Second"]
    assert [(e.message, e.tone) for e in detail.events] == [
        ("Task created", EventTone.INFO),
        ("Extraction failed", EventTone.FAILURE),
    ]
    assert detail.handoffs == []
    assert detail.fields == []
    assert detail.route == []
    by_ref = await tasks.get_by_ref(company.id, "ACC-1")
    assert by_ref is detail


async def test_task_refs_are_unique_in_a_company_but_not_across_companies(session: AsyncSession) -> None:
    first = await make_agent(session, await make_company(session, "first"))
    second = await make_agent(session, await make_company(session, "second"))
    await make_task(session, first, "ACC-1")
    await make_task(session, second, "ACC-1")

    async with session.begin_nested():
        with pytest.raises(IntegrityError, match="uq_tasks_company_id_ref"):
            await make_task(session, first, "ACC-1")


@pytest.mark.parametrize(
    ("values", "constraint"),
    [
        ({"progress": 101}, "ck_tasks_progress_range"),
        ({"status": TaskStatus.COMPLETED}, "ck_tasks_finished_at_matches_status"),
        ({"status": TaskStatus.RUNNING, "finished_at": utcnow()}, "ck_tasks_finished_at_matches_status"),
        ({"eta_minutes": -1}, "ck_tasks_eta_not_negative"),
    ],
)
async def test_task_constraints(session: AsyncSession, values: dict[str, Any], constraint: str) -> None:
    agent = await make_agent(session, await make_company(session))
    with pytest.raises(IntegrityError, match=constraint):
        await make_task(session, agent, **values)


async def test_unknown_enum_values_are_rejected_by_the_database(session: AsyncSession) -> None:
    agent = await make_agent(session, await make_company(session))
    task = await make_task(session, agent)
    with pytest.raises(IntegrityError, match="ck_tasks_status"):
        await session.execute(sa.update(Task).where(Task.id == task.id).values(status=sa.literal("exploded")))


async def test_task_steps_can_be_reordered_in_one_transaction(session: AsyncSession) -> None:
    company = await make_company(session)
    task = await make_task(session, await make_agent(session, company))
    first = TaskStep(company_id=company.id, task_id=task.id, position=0, label="A")
    second = TaskStep(company_id=company.id, task_id=task.id, position=1, label="B")
    session.add_all([first, second])
    await session.flush()

    first.position, second.position = 1, 0  # each UPDATE alone would collide; the constraint waits for commit
    await session.flush()

    second.position = 1
    await session.flush()
    with pytest.raises(IntegrityError, match="uq_task_steps_task_id_position"):
        await session.execute(sa.text("SET CONSTRAINTS ALL IMMEDIATE"))


async def test_an_agent_with_tasks_cannot_be_deleted(session: AsyncSession) -> None:
    agents = AgentRepository(session)
    agent = await make_agent(session, await make_company(session))
    await make_task(session, agent)
    with pytest.raises(IntegrityError, match="fk_tasks_agent_id_agents"):
        await agents.delete(agent)


async def test_approvals_list_newest_first_and_filter_by_status(session: AsyncSession) -> None:
    approvals = ApprovalRepository(session)
    company = await make_company(session)
    task = await make_task(session, await make_agent(session, company), status=TaskStatus.WAITING_APPROVAL)
    now = utcnow()
    old = await make_approval(
        session,
        task,
        "APR-1",
        requested_at=now - timedelta(hours=2),
        status=ApprovalStatus.APPROVED,
        decided_at=now - timedelta(hours=1),
    )
    new = await make_approval(session, task, "APR-2", requested_at=now, amount_minor=18_450_000)

    assert [a.ref for a in await approvals.list(company.id)] == ["APR-2", "APR-1"]
    assert [a.ref for a in await approvals.list(company.id, status=ApprovalStatus.PENDING)] == ["APR-2"]
    assert await approvals.get(company.id, old.id) is old
    assert new.amount_minor == 18_450_000


@pytest.mark.parametrize(
    "values",
    [{"status": ApprovalStatus.APPROVED}, {"status": ApprovalStatus.PENDING, "decided_at": utcnow()}],
)
async def test_an_approval_is_decided_exactly_when_it_has_a_decision_time(
    session: AsyncSession, values: dict[str, Any]
) -> None:
    task = await make_task(session, await make_agent(session, await make_company(session)))
    with pytest.raises(IntegrityError, match="ck_approvals_decided_at_matches_status"):
        await make_approval(session, task, **values)


async def test_approval_rules_come_in_order(session: AsyncSession) -> None:
    approvals = ApprovalRepository(session)
    company = await make_company(session)
    await approvals.add(ApprovalRule(company_id=company.id, key="new-vendor", label="New vendor", sort_order=1))
    await approvals.add(
        ApprovalRule(company_id=company.id, key="amount", label="Amount", threshold_minor=10_000_000, sort_order=0)
    )
    assert [rule.key for rule in await approvals.list_rules(company.id)] == ["amount", "new-vendor"]


async def test_activity_feed_is_newest_first_and_limited(session: AsyncSession) -> None:
    activity = ActivityRepository(session)
    company = await make_company(session)
    now = utcnow()
    for minutes in (30, 10, 20):
        await activity.add(
            ActivityEvent(
                company_id=company.id,
                at=now - timedelta(minutes=minutes),
                type=ActivityType.SYSTEM,
                message=f"{minutes} minutes ago",
            )
        )
    recent = await activity.list_recent(company.id, limit=2)
    assert [e.message for e in recent] == ["10 minutes ago", "20 minutes ago"]


async def test_integrations_list_by_name(session: AsyncSession) -> None:
    integrations = IntegrationRepository(session)
    company = await make_company(session)
    tally = await make_integration(session, company, IntegrationKind.TALLY, "Tally")
    await make_integration(session, company, IntegrationKind.GMAIL, "Gmail")
    assert [i.name for i in await integrations.list(company.id)] == ["Gmail", "Tally"]
    assert await integrations.get(company.id, tally.id) is tally
    assert tally.permissions == []


async def test_a_chat_is_private_to_its_user(session: AsyncSession) -> None:
    chats = ChatRepository(session)
    company = await make_company(session)
    owner, other = await make_user(session, "owner@example.com"), await make_user(session, "other@example.com")
    agent = await make_agent(session, company)
    chat = await chats.add(Chat(company_id=company.id, user_id=owner.id, title="Invoices"))
    now = utcnow()
    await chats.add(
        ChatMessage(company_id=company.id, chat_id=chat.id, at=now, role=ChatRole.AGENT, text="Done", agent_id=agent.id)
    )
    await chats.add(
        ChatMessage(
            company_id=company.id,
            chat_id=chat.id,
            at=now - timedelta(minutes=1),
            role=ChatRole.USER,
            text="Process the invoices",
            agent_ids=[agent.id],
        )
    )
    session.expunge_all()

    assert [c.title for c in await chats.list_for_user(company.id, owner.id)] == ["Invoices"]
    assert await chats.list_for_user(company.id, other.id) == []
    assert await chats.get(company.id, other.id, chat.id) is None
    loaded = await chats.get(company.id, owner.id, chat.id)
    assert loaded is not None
    assert [(m.role, m.text) for m in loaded.messages] == [
        (ChatRole.USER, "Process the invoices"),
        (ChatRole.AGENT, "Done"),
    ]
    assert loaded.messages[0].agent_ids == [agent.id]


async def test_schedules_list_by_next_run_and_check_their_repeat_rule(session: AsyncSession) -> None:
    schedules = ScheduleRepository(session)
    company = await make_company(session)
    agent = await make_agent(session, company)
    now = utcnow()

    def schedule(title: str, hours: int, **values: object) -> Schedule:
        return Schedule(
            company_id=company.id,
            agent_id=agent.id,
            title=title,
            time_of_day=now.time().replace(tzinfo=None),
            next_run_at=now + timedelta(hours=hours),
            **values,
        )

    later = await schedules.add(schedule("Weekly report", 48, repeat_every=RepeatEvery.WEEK, weekday=1))
    await schedules.add(schedule("Mailbox sweep", 1, repeat_every=RepeatEvery.DAY))

    assert [s.title for s in await schedules.list(company.id)] == ["Mailbox sweep", "Weekly report"]
    assert await schedules.get(company.id, later.id) is later
    with pytest.raises(IntegrityError, match="ck_schedules_week_needs_weekday"):
        await schedules.add(schedule("Broken", 2, repeat_every=RepeatEvery.WEEK))


async def test_usage_adds_up_per_agent_inside_the_period(session: AsyncSession) -> None:
    usage = UsageRepository(session)
    company = await make_company(session)
    busy = await make_agent(session, company, "Busy")
    quiet = await make_agent(session, company, "Quiet")
    now = utcnow()

    def record(agent_id: object, actions: int, cost: int, days_ago: int = 0) -> UsageRecord:
        return UsageRecord(
            company_id=company.id,
            agent_id=agent_id,
            actions=actions,
            tokens_in=actions * 100,
            tokens_out=actions * 10,
            cost_minor=cost,
            at=now - timedelta(days=days_ago),
        )

    session.add_all(
        [record(busy.id, 10, 500), record(busy.id, 5, 250), record(quiet.id, 2, 100), record(busy.id, 99, 9900, 40)]
    )
    await session.flush()

    rows = await usage.by_agent(company.id, start=now - timedelta(days=30), end=now + timedelta(seconds=1))
    assert rows == [
        AgentUsage(agent_id=busy.id, actions=15, tokens_in=1500, tokens_out=150, cost_minor=750),
        AgentUsage(agent_id=quiet.id, actions=2, tokens_in=200, tokens_out=20, cost_minor=100),
    ]


async def test_one_company_never_sees_another_companys_rows(session: AsyncSession) -> None:
    mine, theirs = await make_company(session, "mine"), await make_company(session, "theirs")
    their_agent = await make_agent(session, theirs)
    their_task = await make_task(session, their_agent, status=TaskStatus.WAITING_APPROVAL)
    their_approval = await make_approval(session, their_task)
    their_integration = await make_integration(session, theirs)
    their_workflow = await AgentRepository(session).save_workflow(their_agent, GRAPH)

    assert await AgentRepository(session).list(mine.id) == []
    assert await AgentRepository(session).get(mine.id, their_agent.id) is None
    assert await AgentRepository(session).get_active_workflow(mine.id, their_agent.id) is None
    assert await AgentRepository(session).get_workflow(mine.id, their_workflow.id) is None
    assert await TaskRepository(session).list(mine.id) == ([], None)
    assert await TaskRepository(session).get(mine.id, their_task.id) is None
    assert await TaskRepository(session).get_by_ref(mine.id, their_task.ref) is None
    assert await ApprovalRepository(session).list(mine.id) == []
    assert await ApprovalRepository(session).get(mine.id, their_approval.id) is None
    assert await IntegrationRepository(session).get(mine.id, their_integration.id) is None


async def test_deleting_a_company_removes_everything_it_owns(session: AsyncSession) -> None:
    company = await make_company(session)
    agent = await make_agent(session, company)
    task = await make_task(session, agent, status=TaskStatus.WAITING_APPROVAL)
    await make_approval(session, task)
    await TaskRepository(session).add_event(task, "Task created")
    await AgentRepository(session).save_workflow(agent, GRAPH)
    await AgentRepository(session).set_tools(agent, [(await make_integration(session, company)).id])
    keep = await make_company(session, "keep")
    await make_agent(session, keep)

    await CompanyRepository(session).delete(company)

    for table in ("agents", "tasks", "approvals", "task_events", "workflows", "agent_tools", "departments"):
        remaining = await session.scalar(
            sa.text(f"SELECT count(*) FROM {table} WHERE company_id = :id"),  # noqa: S608 (fixed table names)
            {"id": company.id},
        )
        assert remaining == 0, table
    assert len(await AgentRepository(session).list(keep.id)) == 1
