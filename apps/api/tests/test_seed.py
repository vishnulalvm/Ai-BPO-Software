import asyncio
from collections import Counter
from datetime import UTC, datetime, timedelta

import pytest
import sqlalchemy as sa
from cryptography.fernet import Fernet
from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.core.config import Settings
from opsdesk_api.core.db import Database
from opsdesk_api.models import (
    ActivityEvent,
    Agent,
    Approval,
    ApprovalRule,
    Company,
    CompanySettings,
    Integration,
    Membership,
    Task,
    TaskEvent,
    UsageRecord,
    User,
)
from opsdesk_api.modules.agents.repository import AgentRepository
from opsdesk_api.modules.approvals.enums import ApprovalStatus
from opsdesk_api.modules.identity.enums import Role
from opsdesk_api.modules.tasks.enums import TERMINAL_STATUSES, TaskStatus
from opsdesk_api.modules.tasks.repository import TaskRepository
from opsdesk_api.seed import (
    SeedError,
    SeedFile,
    SeedResult,
    grant_demo_access,
    load_seed_file,
    remove_demo_company,
    seed_demo_company,
)
from opsdesk_api.seed import __main__ as cli

NOW = datetime(2026, 12, 7, 9, 30, tzinfo=UTC)  # 3:00 PM in Pune


@pytest.fixture(scope="module")
def seed() -> SeedFile:
    return load_seed_file()


@pytest.fixture
async def seeded(session: AsyncSession, seed: SeedFile) -> SeedResult:
    result = await seed_demo_company(session, seed, now=NOW)
    assert result is not None
    return result


async def test_row_counts_match_the_frontend_seed(seeded: SeedResult, seed: SeedFile) -> None:
    assert seeded.counts == {
        "activity_events": len(seed.activity),
        "agent_tools": sum(len(agent.tools) for agent in seed.agents),
        "agents": len(seed.agents),
        "approval_rules": len(seed.settings.approval_rules),
        "approvals": len(seed.approvals),
        "companies": 1,
        "company_settings": 1,
        "departments": len(seed.company.departments),
        "integrations": len(seed.integrations),
        "memberships": 1,
        "task_events": sum(len(task.log) for task in seed.tasks),
        "task_steps": sum(len(task.steps) for task in seed.tasks),
        "tasks": len(seed.tasks),
        # A note for the workflow engine about every task that waits in the queue.
        "task_signals": sum(1 for task in seed.tasks if task.status is TaskStatus.QUEUED),
        # A row for every agent on each of the seven days of the month so far.
        "usage_records": len(seed.usage.by_agent) * 7,
        "users": 1,
    }
    # Guard against an empty or truncated file passing the comparison above.
    assert (seeded.counts["agents"], seeded.counts["tasks"], seeded.counts["approvals"]) == (7, 20, 6)


async def test_counts_reported_are_the_rows_in_the_database(session: AsyncSession, seeded: SeedResult) -> None:
    for table, expected in seeded.counts.items():
        if table == "users":
            continue  # not tenant-owned
        column = "id" if table == "companies" else "company_id"
        count = await session.scalar(
            sa.text(f"SELECT count(*) FROM {table} WHERE {column} = :id"),  # noqa: S608 (names from our models)
            {"id": seeded.company_id},
        )
        assert count == expected, table


async def test_every_pending_approval_points_at_a_task_waiting_for_approval(
    session: AsyncSession, seeded: SeedResult
) -> None:
    rows = await session.execute(
        sa.select(Approval.ref, Task.status)
        .join(Task, Task.id == Approval.task_id)
        .where(Approval.company_id == seeded.company_id, Approval.status == ApprovalStatus.PENDING)
    )
    pending = {row.ref: row.status for row in rows}
    assert len(pending) == 4
    assert set(pending.values()) == {TaskStatus.WAITING_APPROVAL}


async def test_every_task_waiting_for_approval_has_a_pending_approval(
    session: AsyncSession, seeded: SeedResult
) -> None:
    waiting = sa.select(Task.id).where(Task.company_id == seeded.company_id, Task.status == TaskStatus.WAITING_APPROVAL)
    pending = sa.select(Approval.task_id).where(Approval.status == ApprovalStatus.PENDING)
    orphans = await session.scalars(waiting.where(Task.id.not_in(pending)))
    assert orphans.all() == []


async def test_company_user_and_settings(session: AsyncSession, seeded: SeedResult) -> None:
    company = await session.get_one(Company, seeded.company_id)
    assert (company.slug, company.name) == ("northstar", "Northstar Distribution")
    assert (company.timezone, company.currency) == ("Asia/Kolkata", "INR")

    user = await session.scalar(sa.select(User).where(User.email == "meera@northstar.example"))
    assert user is not None
    membership = await session.get_one(Membership, (user.id, company.id))
    assert (membership.role, membership.title) == (Role.OWNER, "Operations manager")

    settings = await session.get_one(CompanySettings, company.id)
    assert settings.status_labels["waiting_approval"] == "Waiting for approval"
    assert settings.enabled_providers == {"claude": True, "openai": True, "gemini": False}
    assert settings.monthly_action_limit == 10_000

    rules = (await session.scalars(sa.select(ApprovalRule).order_by(ApprovalRule.sort_order))).all()
    assert [rule.key for rule in rules] == ["amount", "new-vendor", "external-email", "sheet"]
    assert rules[0].threshold_minor == 10_000_000  # ₹1,00,000 in paise
    assert rules[1].threshold_minor is None


async def test_agents_keep_board_order_tools_and_task_prefix(session: AsyncSession, seeded: SeedResult) -> None:
    agents = await AgentRepository(session).list(seeded.company_id)
    assert [(a.name, a.task_prefix) for a in agents] == [
        ("Accounts Agent", "ACC"),
        ("Sales Operations Agent", "SAL"),
        ("Purchase Agent", "PUR"),
        ("Inventory Agent", "INV"),
        ("HR & Attendance Agent", "HR"),
        ("Customer Support Agent", "SUP"),
        ("Dispatch Agent", "DSP"),
    ]
    assert [tool.name for tool in agents[0].tools] == ["Gmail", "Google Sheets", "Local folders", "Tally"]
    assert agents[0].last_activity_at == NOW - timedelta(minutes=2)


async def test_timestamps_are_relative_to_the_moment_of_seeding(session: AsyncSession, seeded: SeedResult) -> None:
    task = await TaskRepository(session).get_by_ref(seeded.company_id, "ACC-7842")
    assert task is not None
    assert task.created_at == NOW - timedelta(minutes=48)
    assert task.updated_at == NOW - timedelta(minutes=2)
    assert task.finished_at is None
    assert [step.position for step in task.steps] == list(range(6))
    assert task.steps[0].at == NOW - timedelta(minutes=46)
    assert task.steps[-1].at is None
    assert task.events[0].message == "Task created from the 9:30 AM mailbox sweep"
    assert task.events[-1].at == NOW - timedelta(minutes=2)

    newest_event = await session.scalar(sa.select(sa.func.max(TaskEvent.at)))
    newest_activity = await session.scalar(sa.select(sa.func.max(ActivityEvent.at)))
    assert newest_event is not None
    assert newest_activity is not None
    assert max(newest_event, newest_activity) < NOW  # nothing is dated in the future


async def test_finished_tasks_have_a_finish_time(session: AsyncSession, seeded: SeedResult) -> None:
    tasks = (await session.scalars(sa.select(Task).where(Task.company_id == seeded.company_id))).all()
    assert Counter(task.status for task in tasks) == {
        TaskStatus.QUEUED: 5,
        TaskStatus.COMPLETED: 6,
        TaskStatus.WAITING_APPROVAL: 4,
        TaskStatus.RUNNING: 3,
        TaskStatus.PAUSED: 1,
        TaskStatus.FAILED: 1,
    }
    for task in tasks:
        assert (task.finished_at == task.updated_at) if task.status in TERMINAL_STATUSES else task.finished_at is None


async def test_date_tokens_in_task_fields_become_dates_in_the_company_time_zone(
    session: AsyncSession, seeded: SeedResult
) -> None:
    task = await TaskRepository(session).get_by_ref(seeded.company_id, "ACC-7839")
    assert task is not None
    fields = {field["label"]: field["value"] for field in task.fields}
    assert fields["Invoice date"] == "5 Dec"  # two days before 7 December
    assert fields["Total"] == "₹1,84,500"
    assert task.source == {"document": "SBP-1184.pdf", "channel": "Gmail, accounts mailbox"}


async def test_money_is_stored_in_paise(session: AsyncSession, seeded: SeedResult) -> None:
    approvals = (await session.scalars(sa.select(Approval).where(Approval.company_id == seeded.company_id))).all()
    by_ref = {approval.ref: approval for approval in approvals}
    assert by_ref["APR-314"].amount_minor == 18_450_000  # ₹1,84,500
    assert by_ref["APR-312"].amount_minor is None

    user = await session.scalar(sa.select(User))
    assert user is not None
    assert by_ref["APR-306"].decided_by == user.id
    assert by_ref["APR-306"].decided_at == NOW - timedelta(minutes=233)
    assert by_ref["APR-311"].decided_by is None


async def test_usage_rows_add_up_to_the_seed_totals(session: AsyncSession, seeded: SeedResult, seed: SeedFile) -> None:
    records = (await session.scalars(sa.select(UsageRecord).where(UsageRecord.company_id == seeded.company_id))).all()
    assert sum(record.actions for record in records) == seed.usage.actions_used == 7420
    assert sum(record.cost_minor for record in records) == seed.usage.cost * 100
    # Spread over the days of the month so far, the newest a moment ago; none of it counts as a real step.
    latest = NOW - timedelta(minutes=1)
    assert {record.at for record in records} == {latest - timedelta(days=back) for back in range(7)}
    assert {record.kind.value for record in records} == {"summary"}
    by_day: dict[datetime, int] = {}
    for record in records:
        by_day[record.at] = by_day.get(record.at, 0) + record.actions
    assert all(actions > 0 for actions in by_day.values())


async def test_usage_is_never_dated_in_the_previous_month(session: AsyncSession, seed: SeedFile) -> None:
    month_start = datetime(2026, 11, 30, 18, 30, tzinfo=UTC)  # midnight on 1 December in Pune
    await seed_demo_company(session, seed, now=month_start + timedelta(seconds=20))
    assert set(await session.scalars(sa.select(UsageRecord.at))) == {month_start}


async def test_integrations_keep_status_and_sync_time(session: AsyncSession, seeded: SeedResult) -> None:
    integrations = (await session.scalars(sa.select(Integration))).all()
    by_kind = {integration.kind.value: integration for integration in integrations}
    assert by_kind["crm"].status.value == "attention"
    assert by_kind["crm"].last_sync_at == NOW - timedelta(minutes=200)
    assert by_kind["excel"].last_sync_at is None
    # What Opsdesk can really connect starts out not connected: nobody has signed in at the provider.
    assert (by_kind["gmail"].status.value, by_kind["gmail"].account) == ("not_connected", None)
    assert by_kind["gmail"].permissions[-1] == "Send a message only after a person approved it"


async def test_seeding_twice_changes_nothing(session: AsyncSession, seeded: SeedResult, seed: SeedFile) -> None:
    assert await seed_demo_company(session, seed, now=NOW) is None
    assert await session.scalar(sa.select(sa.func.count()).select_from(Company)) == 1
    assert await session.scalar(sa.select(sa.func.count()).select_from(Task)) == len(seed.tasks)


async def test_reset_replaces_the_company_and_keeps_the_user(
    session: AsyncSession, seeded: SeedResult, seed: SeedFile
) -> None:
    owner = await session.scalar(sa.select(User).where(User.email == seed.company.user.email))
    assert owner is not None
    owner.name = "Somebody Else"  # as a development sign-in with a name of its own leaves it
    await session.flush()

    again = await seed_demo_company(session, seed, now=NOW, reset=True)
    assert again is not None
    assert again.company_id != seeded.company_id
    assert "users" not in again.counts  # the existing user was reused
    assert owner.name == seed.company.user.name
    assert await session.scalar(sa.select(sa.func.count()).select_from(User)) == 1
    assert await session.scalar(sa.select(sa.func.count()).select_from(Agent)) == len(seed.agents)
    assert await session.scalar(sa.select(sa.func.count()).select_from(Task)) == len(seed.tasks)


async def test_removing_takes_the_company_and_its_owner_away(
    session: AsyncSession, seeded: SeedResult, seed: SeedFile
) -> None:
    assert await remove_demo_company(session, seed) is True

    for model in (Company, User, Agent, Task):
        assert await session.scalar(sa.select(sa.func.count()).select_from(model)) == 0, model.__name__
    # Nothing is left to remove, and that is not a mistake.
    assert await remove_demo_company(session, seed) is False


async def test_removing_keeps_an_owner_whom_a_person_signed_in_as(
    session: AsyncSession, seeded: SeedResult, seed: SeedFile
) -> None:
    owner = await session.scalar(sa.select(User).where(User.email == seed.company.user.email))
    assert owner is not None
    owner.external_auth_id = "user_meera"
    await session.flush()

    assert await remove_demo_company(session, seed) is True

    assert await session.scalar(sa.select(sa.func.count()).select_from(Company)) == 0
    assert await session.scalar(sa.select(sa.func.count()).select_from(User)) == 1


async def test_a_developer_can_be_made_owner_of_the_demo_company(
    session: AsyncSession, seeded: SeedResult, seed: SeedFile
) -> None:
    assert await grant_demo_access(session, " Dev@Example.com ", seed) is True
    user = await session.scalar(sa.select(User).where(User.email == "dev@example.com"))
    assert user is not None
    assert user.external_auth_id is None  # linked when they first sign in
    membership = await session.get_one(Membership, (user.id, seeded.company_id))
    assert membership.role is Role.OWNER

    # Again, for someone who is already a member with a lower role: promoted, not duplicated.
    membership.role = Role.VIEWER
    await session.flush()
    assert await grant_demo_access(session, "dev@example.com", seed) is True
    assert membership.role is Role.OWNER
    assert await session.scalar(sa.select(sa.func.count()).select_from(User)) == 2


async def test_demo_access_needs_the_demo_company(session: AsyncSession, seed: SeedFile) -> None:
    assert await grant_demo_access(session, "dev@example.com", seed) is False
    assert await session.scalar(sa.select(sa.func.count()).select_from(User)) == 0


def changed(seed: SeedFile, **parts: object) -> SeedFile:
    return seed.model_copy(update=parts)


async def test_rejects_a_pending_approval_on_a_task_that_is_not_waiting(session: AsyncSession, seed: SeedFile) -> None:
    tasks = [task.model_copy(update={"status": TaskStatus.RUNNING}) for task in seed.tasks]
    with pytest.raises(SeedError, match="is pending, but task"):
        await seed_demo_company(session, changed(seed, tasks=tasks), now=NOW)
    assert await session.scalar(sa.select(sa.func.count()).select_from(Company)) == 0  # nothing was written


async def test_rejects_a_reference_to_something_that_is_not_in_the_seed(session: AsyncSession, seed: SeedFile) -> None:
    approvals = [seed.approvals[0].model_copy(update={"task_id": "ACC-0000"})]
    with pytest.raises(SeedError, match="Approval APR-311 refers to task 'ACC-0000'"):
        await seed_demo_company(session, changed(seed, approvals=approvals), now=NOW)

    agents = [seed.agents[0].model_copy(update={"tools": ["fax"]}), *seed.agents[1:]]
    with pytest.raises(SeedError, match="Agent accounts refers to integration 'fax'"):
        await seed_demo_company(session, changed(seed, agents=agents), now=NOW)


async def test_rejects_usage_that_does_not_add_up(session: AsyncSession, seed: SeedFile) -> None:
    usage = seed.usage.model_copy(update={"actions_used": 1})
    with pytest.raises(SeedError, match="adds up to 7420"):
        await seed_demo_company(session, changed(seed, usage=usage), now=NOW)


async def test_rejects_one_agent_with_two_task_prefixes(session: AsyncSession, seed: SeedFile) -> None:
    tasks = [seed.tasks[0].model_copy(update={"id": "XYZ-1"}), *seed.tasks[1:]]
    approvals = [approval for approval in seed.approvals if approval.task_id != seed.tasks[0].id]
    activity = [event for event in seed.activity if event.task_id != seed.tasks[0].id]
    with pytest.raises(SeedError, match="more than one prefix"):
        await seed_demo_company(session, changed(seed, tasks=tasks, approvals=approvals, activity=activity), now=NOW)


def test_seed_file_rejects_fields_the_loader_does_not_know(seed: SeedFile) -> None:
    data = seed.model_dump(mode="json", by_alias=True)
    data["tasks"][0]["attachments"] = [{"id": "a1", "name": "invoice.pdf"}]
    with pytest.raises(ValueError, match="attachments"):
        SeedFile.model_validate(data)


# The command line commits, so these tests clean up after themselves. They are synchronous: the command
# starts its own event loop.


def remove_demo_data(settings: Settings) -> None:
    async def remove() -> None:
        db = Database(settings.admin_database_url, pooled=False)
        async with db.session() as session:
            await session.execute(sa.delete(Company))
            await session.execute(sa.delete(User))
        await db.dispose()

    asyncio.run(remove())


def test_command_loads_then_reports_already_loaded_then_resets(
    migrated: None, settings: Settings, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    try:
        assert cli.main([]) == 0
        assert "Loaded the demo company" in capsys.readouterr().out
        assert cli.main([]) == 0
        assert "already loaded" in capsys.readouterr().out
        assert cli.main(["--reset", "--owner", "dev@example.com"]) == 0
        output = capsys.readouterr().out
        assert "Loaded the demo company" in output
        assert "tasks" in output
        assert "dev@example.com is an owner of the demo company" in output
        assert cli.main(["--remove"]) == 0
        assert "Removed the demo company" in capsys.readouterr().out
        assert cli.main(["--remove"]) == 0
        assert "Nothing was removed" in capsys.readouterr().out
        with pytest.raises(SystemExit):
            cli.main(["--remove", "--reset"])
        assert "cannot be combined" in capsys.readouterr().err
    finally:
        remove_demo_data(settings)


@pytest.mark.parametrize("env", ["staging", "production"])
def test_command_refuses_to_run_when_deployed(
    env: str, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    deployed = Settings(
        env=env,
        database_url="postgresql+asyncpg://db.internal/opsdesk",
        auth_issuer="https://clerk.example.com",
        secrets_key=Fernet.generate_key().decode(),
        files_bucket="opsdesk-files",
        _env_file=None,
    )
    monkeypatch.setattr(cli, "get_settings", lambda: deployed)
    assert cli.main(["--reset"]) == 1
    assert f"Refusing to load demo data in the {env} environment" in capsys.readouterr().err
