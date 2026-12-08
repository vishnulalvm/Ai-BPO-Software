"""Row-level security, tested as the API's restricted role against rows committed by the owner."""

from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

import pytest
import sqlalchemy as sa
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.core.db import Database, set_rls_context, utcnow
from opsdesk_api.models import Base, Company, Invitation, Membership, Task, TaskEvent
from opsdesk_api.modules.identity.enums import Role
from opsdesk_api.modules.tasks.repository import TaskRepository

from .factories import make_agent, make_company, make_task, make_user

pytestmark = pytest.mark.usefixtures("clean_database")

TENANT_TABLES = sorted(name for name, table in Base.metadata.tables.items() if "company_id" in table.columns)


@dataclass(frozen=True)
class Tenant:
    company_id: UUID
    user_id: UUID
    agent_id: UUID
    task_id: UUID


@dataclass(frozen=True)
class World:
    mine: Tenant
    theirs: Tenant


@pytest.fixture
async def world(admin_db: Database) -> World:
    """Two companies, each with an owner, an agent, a task with one log line, and an open invitation."""

    async def tenant(session: AsyncSession, slug: str) -> Tenant:
        company = await make_company(session, slug)
        user = await make_user(session, f"owner@{slug}.example")
        session.add(Membership(user_id=user.id, company_id=company.id, role=Role.OWNER))
        agent = await make_agent(session, company)
        task = await make_task(session, agent)
        await TaskRepository(session).add_event(task, "Task created")
        session.add(
            Invitation(
                company_id=company.id,
                email=f"guest@{slug}.example",
                role=Role.VIEWER,
                expires_at=utcnow() + timedelta(days=1),
            )
        )
        return Tenant(company_id=company.id, user_id=user.id, agent_id=agent.id, task_id=task.id)

    async with admin_db.session() as session:
        return World(mine=await tenant(session, "mine"), theirs=await tenant(session, "theirs"))


@pytest.fixture
async def app_db(migrated: None, app_database_url: str) -> AsyncIterator[Database]:
    db = Database(app_database_url, pool_size=1, max_overflow=0)  # one connection, reused: leaks would show
    yield db
    await db.dispose()


async def count(session: AsyncSession, table: str) -> int:
    return int(await session.scalar(sa.text(f"SELECT count(*) FROM {table}")) or 0)  # noqa: S608 (our table names)


async def execute_as(db: Database, statement: sa.Executable, **context: object) -> int:
    """Run one statement as the application with the given request context. Returns the affected row count."""
    async with db.session() as session:
        await set_rls_context(session, **context)  # type: ignore[arg-type]
        result = await session.execute(statement)
        return int(result.rowcount)  # type: ignore[attr-defined]


async def test_every_tenant_table_is_protected(admin_db: Database) -> None:
    """A new tenant table without a policy would be readable by every company. This fails until it has one."""
    async with admin_db.session() as session:
        secured = set(
            await session.scalars(
                sa.text("SELECT relname FROM pg_class WHERE relrowsecurity AND relnamespace = 'public'::regnamespace")
            )
        )
        with_policy = set(
            await session.scalars(sa.text("SELECT tablename FROM pg_policies WHERE policyname = 'tenant_isolation'"))
        )
    expected = {*TENANT_TABLES, "companies"}
    assert expected - secured == set()
    assert expected - with_policy == set()


async def test_the_application_role_cannot_bypass_row_level_security(app_db: Database) -> None:
    async with app_db.session() as session:
        row = (
            await session.execute(
                sa.text("SELECT rolsuper, rolbypassrls, rolcreaterole FROM pg_roles WHERE rolname = current_user")
            )
        ).one()
        owns_tables = await session.scalar(
            sa.text("SELECT count(*) FROM pg_tables WHERE schemaname = 'public' AND tableowner = current_user")
        )
    assert tuple(row) == (False, False, False)
    assert owns_tables == 0  # a table's owner is exempt from its policies


async def test_without_a_context_nothing_is_visible(app_db: Database, world: World) -> None:
    async with app_db.session() as session:
        for table in (*TENANT_TABLES, "companies"):
            assert await count(session, table) == 0, table


async def test_a_company_context_shows_only_that_company(app_db: Database, world: World) -> None:
    async with app_db.session() as session:
        await set_rls_context(session, user_id=world.mine.user_id, company_id=world.mine.company_id)
        # No WHERE clause anywhere: this is the query a developer forgot to filter.
        assert set(await session.scalars(sa.select(Task.id))) == {world.mine.task_id}
        assert set(await session.scalars(sa.select(Company.id))) == {world.mine.company_id}
        assert await count(session, "task_events") == 1
        assert await count(session, "agents") == 1
        assert await session.get(Task, world.theirs.task_id) is None


async def test_rows_cannot_be_written_into_another_company(app_db: Database, world: World) -> None:
    async def attempt(statement: sa.Executable) -> None:
        await execute_as(app_db, statement, user_id=world.mine.user_id, company_id=world.mine.company_id)

    insert = sa.insert(Task).values(
        company_id=world.theirs.company_id, agent_id=world.theirs.agent_id, ref="EVIL-1", title="Planted"
    )
    with pytest.raises(DBAPIError, match="row-level security"):
        await attempt(insert)

    move = sa.update(Task).where(Task.id == world.mine.task_id).values(company_id=world.theirs.company_id)
    with pytest.raises(DBAPIError, match="row-level security"):
        await attempt(move)

    join = sa.insert(Membership).values(user_id=world.mine.user_id, company_id=world.theirs.company_id, role="owner")
    with pytest.raises(DBAPIError, match="row-level security"):
        await attempt(join)


async def test_another_companys_rows_cannot_be_changed_or_deleted(
    app_db: Database, admin_db: Database, world: World
) -> None:
    async with app_db.session() as session:
        await set_rls_context(session, user_id=world.mine.user_id, company_id=world.mine.company_id)
        updated = await session.execute(sa.update(Task).where(Task.id == world.theirs.task_id).values(title="Hacked"))
        deleted = await session.execute(sa.delete(Task).where(Task.id == world.theirs.task_id))
        assert (updated.rowcount, deleted.rowcount) == (0, 0)  # type: ignore[attr-defined]

    async with admin_db.session() as session:
        task = await session.get_one(Task, world.theirs.task_id)
        assert task.title == "Process invoices"


async def test_logs_can_be_added_but_not_rewritten(app_db: Database, world: World) -> None:
    async with app_db.session() as session:
        await set_rls_context(session, user_id=world.mine.user_id, company_id=world.mine.company_id)
        session.add(
            TaskEvent(company_id=world.mine.company_id, task_id=world.mine.task_id, at=utcnow(), message="Step done")
        )
        await session.flush()
        assert await count(session, "task_events") == 2

    for statement in ("UPDATE task_events SET message = 'rewritten'", "DELETE FROM task_events"):
        with pytest.raises(DBAPIError, match="permission denied"):
            await execute_as(app_db, sa.text(statement), user_id=world.mine.user_id, company_id=world.mine.company_id)


async def test_the_migration_history_is_out_of_reach(app_db: Database) -> None:
    with pytest.raises(DBAPIError, match="permission denied"):
        async with app_db.session() as session:
            await session.execute(sa.text("SELECT * FROM alembic_version"))


async def test_a_signed_in_user_without_a_company_sees_only_what_is_theirs(app_db: Database, world: World) -> None:
    async with app_db.session() as session:
        await set_rls_context(session, user_id=world.mine.user_id, user_email="guest@theirs.example")
        assert set(await session.scalars(sa.select(Membership.company_id))) == {world.mine.company_id}
        assert set(await session.scalars(sa.select(Company.slug))) == {"mine"}
        # The verified email shows invitations addressed to it, in any company.
        assert set(await session.scalars(sa.select(Invitation.email))) == {"guest@theirs.example"}
        assert await count(session, "tasks") == 0
        assert await count(session, "agents") == 0

    # Seeing an invitation or a membership is not a right to change it or to add one.
    me = {"user_id": world.mine.user_id, "user_email": "guest@theirs.example"}
    promote = sa.update(Invitation).values(role="owner").where(Invitation.email == "guest@theirs.example")
    assert await execute_as(app_db, promote, **me) == 0
    leave = sa.delete(Membership).where(Membership.user_id == world.mine.user_id)
    assert await execute_as(app_db, leave, **me) == 0
    join = sa.insert(Membership).values(user_id=world.mine.user_id, company_id=world.theirs.company_id, role="owner")
    with pytest.raises(DBAPIError, match="row-level security"):
        await execute_as(app_db, join, **me)


async def test_the_context_ends_with_the_transaction(app_db: Database, world: World) -> None:
    """The pool hands the same connection to the next request. It must arrive with no company set."""
    async with app_db.session() as session:
        await set_rls_context(session, user_id=world.mine.user_id, company_id=world.mine.company_id)
        assert await count(session, "tasks") == 1
        first_connection = await session.scalar(sa.text("SELECT pg_backend_pid()"))

    async with app_db.session() as session:
        assert await session.scalar(sa.text("SELECT pg_backend_pid()")) == first_connection
        assert await count(session, "tasks") == 0
        assert await session.scalar(sa.text("SELECT app_company_id()")) is None


async def test_the_context_survives_a_commit_inside_one_session(app_db: Database, world: World) -> None:
    async with app_db.session() as session:
        await set_rls_context(session, user_id=world.mine.user_id, company_id=world.mine.company_id)
        await session.commit()
        assert await count(session, "tasks") == 1  # set again when the next transaction began

        await set_rls_context(session, company_id=world.theirs.company_id)
        await session.rollback()
        assert set(await session.scalars(sa.select(Task.id))) == {world.theirs.task_id}

        await set_rls_context(session, company_id=None)
        assert await count(session, "tasks") == 0
        assert await session.scalar(sa.text("SELECT app_user_id()")) == world.mine.user_id  # kept


async def test_deleting_the_own_company_removes_everything_including_logs(
    app_db: Database, admin_db: Database, world: World
) -> None:
    """The application cannot delete log rows itself, but the cascade from its company still clears them."""
    async with app_db.session() as session:
        await set_rls_context(session, user_id=world.mine.user_id, company_id=world.mine.company_id)
        deleted = await session.execute(sa.delete(Company))  # no WHERE: only the own company is in reach
        assert deleted.rowcount == 1  # type: ignore[attr-defined]

    async with admin_db.session() as session:
        assert set(await session.scalars(sa.select(Company.slug))) == {"theirs"}
        assert await count(session, "task_events") == 1
        assert await count(session, "tasks") == 1
