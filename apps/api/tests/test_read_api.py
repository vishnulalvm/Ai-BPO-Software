"""The read endpoints the web app loads its screens from, called over HTTP as signed-in members."""

from datetime import UTC, datetime, time, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
import sqlalchemy as sa
from httpx import AsyncClient

from opsdesk_api.core.db import Database, utcnow
from opsdesk_api.core.pagination import InvalidCursorError, decode_cursor, encode_cursor
from opsdesk_api.models import Agent, Chat, ChatMessage, Company, Membership, Schedule, User
from opsdesk_api.modules.agents.enums import AgentStatus
from opsdesk_api.modules.agents.models import Workflow
from opsdesk_api.modules.agents.service import TaskCounts, agent_status, start_of_today
from opsdesk_api.modules.chats.enums import ChatRole
from opsdesk_api.modules.identity.enums import Role
from opsdesk_api.modules.tasks.enums import RepeatEvery, TaskStatus
from opsdesk_api.modules.usage.router import month_bounds
from opsdesk_api.seed.loader import grant_demo_access, seed_demo_company

from .conftest import TokenSigner
from .factories import make_agent, make_task, make_user

pytestmark = pytest.mark.usefixtures("clean_database")
V1 = "/api/v1"


class Reader:
    """Asha, signed in and reading one company."""

    def __init__(self, client: AsyncClient, signer: TokenSigner, company_id: UUID, who: str = "asha") -> None:
        self.client = client
        self.headers = signer.headers(f"user_{who}", company_id=company_id)
        self.company_id = company_id

    async def get(self, path: str, expect: int = 200, **params: Any) -> Any:
        response = await self.client.get(f"{V1}{path}", headers=self.headers, params=params)
        assert response.status_code == expect, response.text
        return response.json()

    async def all_pages(self, path: str, limit: int, **params: Any) -> list[list[dict[str, Any]]]:
        pages, cursor = [], None
        while True:
            page = await self.get(path, limit=limit, **params, **({"cursor": cursor} if cursor else {}))
            pages.append(page["items"])
            cursor = page["nextCursor"]
            if cursor is None:
                return pages


@pytest.fixture
async def demo(client: AsyncClient, signer: TokenSigner, admin_db: Database) -> Reader:
    """The demo company, with Asha as an owner."""
    async with admin_db.session() as session:
        result = await seed_demo_company(session)
        assert result is not None
        await grant_demo_access(session, "asha@example.com")
    return Reader(client, signer, result.company_id)


@pytest.fixture
async def acme(client: AsyncClient, signer: TokenSigner, migrated: None) -> Reader:
    """A company Asha has just created: no agents, no tasks."""
    response = await client.post(f"{V1}/companies", headers=signer.headers("user_asha"), json={"name": "Acme Traders"})
    assert response.status_code == 201, response.text
    return Reader(client, signer, UUID(response.json()["company"]["id"]))


async def add_member(db: Database, company_id: UUID, email: str, role: Role) -> User:
    async with db.session() as session:
        user = await make_user(session, email)
        session.add(Membership(user_id=user.id, company_id=company_id, role=role))
    return user


# Company and settings


async def test_company_comes_with_its_departments(demo: Reader) -> None:
    company = await demo.get("/company")

    assert company["name"] == "Northstar Distribution"
    assert company["timezone"] == "Asia/Kolkata"
    assert len(company["departments"]) == 7
    assert set(company["departments"][0]) == {"id", "name"}


async def test_settings_carry_labels_rules_and_limits(demo: Reader) -> None:
    settings = await demo.get("/settings")

    assert settings["statusLabels"]["waiting_approval"] == "Waiting for approval"
    assert set(settings["statusLabels"]) == {status.value for status in TaskStatus}
    assert settings["notifications"] == {
        "approvals": True,
        "failures": True,
        "dailyDigest": True,
        "integrationAlerts": False,
    }
    assert settings["enabledProviders"] == {"claude": True, "openai": True, "gemini": False}
    assert settings["monthlyActionLimit"] == 10000
    rules = {rule["key"]: rule for rule in settings["approvalRules"]}
    assert len(rules) == 4
    assert rules["amount"]["thresholdMinor"] == 1_00_00_000  # ₹1,00,000 in paise
    assert rules["hr"]["thresholdMinor"] is None


async def test_a_new_company_reads_as_empty_not_as_an_error(acme: Reader) -> None:
    settings = await acme.get("/settings")
    assert settings["statusLabels"]["queued"] == "Queued"
    assert settings["enabledProviders"] == {"claude": True, "openai": False, "gemini": False}
    assert settings["approvalRules"] == []
    assert settings["monthlyActionLimit"] is None

    assert (await acme.get("/company"))["departments"] == []
    for path in ("/agents", "/workflows", "/integrations", "/schedules", "/chats"):
        assert await acme.get(path) == [], path
    for path in ("/tasks", "/approvals", "/activity"):
        assert await acme.get(path) == {"items": [], "nextCursor": None}, path
    usage = await acme.get("/usage")
    assert (usage["actionsUsed"], usage["costMinor"], usage["byAgent"]) == (0, 0, [])


# Agents


def test_agent_status_follows_the_board_rules() -> None:
    agent = Agent(enabled=True, paused=False)

    assert agent_status(agent, TaskCounts()) is AgentStatus.IDLE
    assert agent_status(agent, TaskCounts(open=2)) is AgentStatus.READY
    assert agent_status(agent, TaskCounts(open=2, running=1)) is AgentStatus.WORKING
    # A failed task outranks running ones: someone has to look.
    assert agent_status(agent, TaskCounts(open=3, running=1, failed=1)) is AgentStatus.ATTENTION
    # The switches outrank the tasks, and "off" outranks "paused".
    assert agent_status(Agent(enabled=True, paused=True), TaskCounts(failed=1, open=1)) is AgentStatus.PAUSED
    assert agent_status(Agent(enabled=False, paused=True), TaskCounts(running=1, open=1)) is AgentStatus.DISABLED


async def test_agents_come_in_board_order_with_status_tools_and_statistics(demo: Reader) -> None:
    agents = await demo.get("/agents")
    integrations = {integration["id"] for integration in await demo.get("/integrations")}

    assert len(agents) == 7
    assert agents[0]["name"] == "Accounts Agent"
    assert {agent["status"] for agent in agents} <= {status.value for status in AgentStatus}
    for agent in agents:
        assert set(agent["tools"]) <= integrations
        assert set(agent["stats"]) == {"completedToday", "succeeded7d", "failed7d", "openTasks"}
    assert sum(len(agent["tools"]) for agent in agents) == 19
    # Every open task belongs to exactly one agent.
    open_statuses = ["queued", "running", "waiting_approval", "paused", "failed"]
    open_tasks = await demo.get("/tasks", status=open_statuses, limit=200)
    assert sum(agent["stats"]["openTasks"] for agent in agents) == len(open_tasks["items"])

    one = await demo.get(f"/agents/{agents[0]['id']}")
    assert one == agents[0]


async def test_agent_statistics_count_the_company_day_and_the_last_week(acme: Reader, admin_db: Database) -> None:
    now = utcnow()
    async with admin_db.session() as session:
        company = await session.get_one(Company, acme.company_id)
        agent = await make_agent(session, company)
        idle = await make_agent(session, company, name="Sales Agent", task_prefix="SAL")
        done = TaskStatus.COMPLETED
        await make_task(session, agent, "ACC-1", status=done, finished_at=now)
        await make_task(session, agent, "ACC-2", status=done, finished_at=now - timedelta(days=3))
        await make_task(session, agent, "ACC-3", status=done, finished_at=now - timedelta(days=8))
        await make_task(session, agent, "ACC-4", status=TaskStatus.FAILED, finished_at=now - timedelta(days=1))
        await make_task(session, agent, "ACC-5", status=TaskStatus.FAILED, finished_at=now - timedelta(days=9))
        await make_task(session, agent, "ACC-6", status=TaskStatus.RUNNING)
        await make_task(session, agent, "ACC-7", status=TaskStatus.CANCELLED, finished_at=now)

    agents = {agent["name"]: agent for agent in await acme.get("/agents")}

    assert agents["Accounts Agent"]["stats"] == {"completedToday": 1, "succeeded7d": 2, "failed7d": 1, "openTasks": 3}
    assert agents["Accounts Agent"]["status"] == "attention"
    assert agents["Sales Agent"]["stats"] == {"completedToday": 0, "succeeded7d": 0, "failed7d": 0, "openTasks": 0}
    assert agents["Sales Agent"]["status"] == "idle"
    assert (await acme.get(f"/agents/{idle.id}"))["status"] == "idle"


def test_today_starts_at_midnight_where_the_company_is() -> None:
    late_evening_utc = datetime(2026, 12, 8, 20, 0, tzinfo=UTC)  # already 9 December in India

    assert start_of_today("Asia/Kolkata", late_evening_utc).isoformat() == "2026-12-09T00:00:00+05:30"
    assert start_of_today("UTC", late_evening_utc).isoformat() == "2026-12-08T00:00:00+00:00"
    assert start_of_today("Not/AZone", late_evening_utc).isoformat() == "2026-12-08T00:00:00+00:00"


async def test_workflows_are_read_per_agent_and_all_at_once(acme: Reader, admin_db: Database) -> None:
    condition_node = {
        "id": "n2",
        "kind": "condition",
        "x": 240,
        "y": 0,
        "title": "Over the limit?",
        "description": "",
        "config": {"field": "amount"},
        "branches": ["Yes", "No"],
        "showOnNode": True,
        "futureField": "ignored",
    }
    graph = {
        "nodes": [
            {"id": "n1", "kind": "trigger", "x": 0, "y": 0, "title": "New email", "description": "", "config": {}},
            condition_node,
        ],
        "edges": [{"id": "e1", "source": "n1", "target": "n2", "sourceHandle": None}],
    }
    async with admin_db.session() as session:
        company = await session.get_one(Company, acme.company_id)
        agent = await make_agent(session, company)
        other = await make_agent(session, company, name="Sales Agent", task_prefix="SAL")
        session.add(Workflow(company_id=company.id, agent_id=agent.id, version=1, graph={}, is_active=False))
        session.add(Workflow(company_id=company.id, agent_id=agent.id, version=2, graph=graph, is_active=True))

    workflow = await acme.get(f"/agents/{agent.id}/workflow")

    assert workflow["version"] == 2
    assert workflow["agentId"] == str(agent.id)
    condition = workflow["graph"]["nodes"][1]
    assert (condition["branches"], condition["showOnNode"]) == (["Yes", "No"], True)
    assert condition["config"] == {"field": "amount"}
    assert "futureField" not in condition
    assert workflow["graph"]["edges"] == [{"id": "e1", "source": "n1", "target": "n2", "sourceHandle": None}]
    assert await acme.get("/workflows") == [workflow]
    problem = await acme.get(f"/agents/{other.id}/workflow", expect=404)
    assert problem["detail"] == "This agent has no saved workflow."


# Tasks


async def test_tasks_page_through_everything_once_most_recently_changed_first(demo: Reader) -> None:
    pages = await demo.all_pages("/tasks", limit=7)

    assert [len(page) for page in pages] == [7, 7, 6]
    tasks = [task for page in pages for task in page]
    assert len({task["id"] for task in tasks}) == 20
    assert [task["updatedAt"] for task in tasks] == sorted((task["updatedAt"] for task in tasks), reverse=True)


async def test_a_listed_task_has_its_steps_but_not_its_log(demo: Reader) -> None:
    page = await demo.get("/tasks", q="ACC-7842")

    (task,) = page["items"]
    assert task["ref"] == "ACC-7842"
    assert task["steps"]
    assert set(task["steps"][0]) == {"label", "state", "at", "detail", "id"}
    assert "events" not in task

    detail = await demo.get(f"/tasks/{task['id']}")
    assert {key: detail[key] for key in task} == task
    assert detail["events"]
    assert [event["at"] for event in detail["events"]] == sorted(event["at"] for event in detail["events"])


async def test_tasks_filter_by_status_agent_priority_and_text(demo: Reader) -> None:
    everything = (await demo.get("/tasks", limit=200))["items"]
    agent_id = everything[0]["agentId"]

    waiting = (await demo.get("/tasks", status="waiting_approval", limit=200))["items"]
    assert waiting
    assert {task["status"] for task in waiting} == {"waiting_approval"}

    two = (await demo.get("/tasks", status=["queued", "running"], limit=200))["items"]
    assert {task["status"] for task in two} == {"queued", "running"}

    mine = (await demo.get("/tasks", agentId=agent_id, limit=200))["items"]
    assert len(mine) == sum(task["agentId"] == agent_id for task in everything)

    urgent = (await demo.get("/tasks", priority="urgent", limit=200))["items"]
    assert len(urgent) == sum(task["priority"] == "urgent" for task in everything)

    by_title = (await demo.get("/tasks", q="INVOICE", limit=200))["items"]
    assert by_title
    assert all("invoice" in task["title"].lower() for task in by_title)
    # A wildcard typed by a person is ordinary text.
    assert (await demo.get("/tasks", q="%"))["items"] == []


async def test_tasks_can_be_sorted_by_creation(demo: Reader) -> None:
    pages = await demo.all_pages("/tasks", limit=9, sort="created")

    created = [task["createdAt"] for page in pages for task in page]
    assert len(created) == 20
    assert created == sorted(created, reverse=True)


async def test_rows_with_the_same_timestamp_are_neither_skipped_nor_repeated(acme: Reader, admin_db: Database) -> None:
    same_moment = utcnow()
    async with admin_db.session() as session:
        company = await session.get_one(Company, acme.company_id)
        agent = await make_agent(session, company)
        for number in range(5):
            await make_task(session, agent, f"ACC-{number}", created_at=same_moment, updated_at=same_moment)

    pages = await acme.all_pages("/tasks", limit=2)

    assert [len(page) for page in pages] == [2, 2, 1]
    assert len({task["ref"] for page in pages for task in page}) == 5


async def test_bad_paging_input_is_refused_clearly(demo: Reader) -> None:
    problem = await demo.get("/tasks", expect=400, cursor="not-a-cursor")
    assert problem["type"] == "/problems/invalid-cursor"
    assert problem["detail"] == "This cursor is not valid. Start again from the first page."

    await demo.get("/tasks", expect=422, limit=0)
    await demo.get("/tasks", expect=422, limit=201)
    await demo.get("/tasks", expect=422, status="done")
    await demo.get("/tasks", expect=422, sort="priority")


def test_cursors_round_trip_and_reject_garbage() -> None:
    at, row_id = datetime(2026, 12, 8, 9, 30, 15, 123456, tzinfo=UTC), uuid4()

    assert decode_cursor(encode_cursor(at, row_id)) == (at, row_id)
    for garbage in ("", "abc", encode_cursor(at, row_id)[:-6]):
        with pytest.raises(InvalidCursorError):
            decode_cursor(garbage)


async def test_an_unknown_task_is_not_found(demo: Reader) -> None:
    problem = await demo.get(f"/tasks/{uuid4()}", expect=404)

    assert problem["detail"] == "This task does not exist."
    await demo.get("/tasks/ACC-7842", expect=422)


# Approvals, activity, integrations, usage


async def test_approvals_list_newest_first_and_filter_by_status(demo: Reader) -> None:
    pages = await demo.all_pages("/approvals", limit=4)
    approvals = [approval for page in pages for approval in page]

    assert [len(page) for page in pages] == [4, 2]
    assert [a["requestedAt"] for a in approvals] == sorted((a["requestedAt"] for a in approvals), reverse=True)
    pending = (await demo.get("/approvals", status="pending"))["items"]
    assert pending
    assert all(a["status"] == "pending" and a["decidedAt"] is None for a in pending)
    with_amount = next(a for a in approvals if a["amountMinor"] is not None)
    assert isinstance(with_amount["amountMinor"], int)
    assert with_amount["ref"].startswith("APR-")
    # Each pending approval points at a task that is waiting for it.
    waiting = {task["id"] for task in (await demo.get("/tasks", status="waiting_approval", limit=200))["items"]}
    assert {a["taskId"] for a in pending} <= waiting


async def test_activity_pages_newest_first(demo: Reader) -> None:
    pages = await demo.all_pages("/activity", limit=8)
    events = [event for page in pages for event in page]

    assert [len(page) for page in pages] == [8, 8, 4]
    assert [event["at"] for event in events] == sorted((event["at"] for event in events), reverse=True)
    assert set(events[0]) == {"id", "at", "type", "agentId", "taskId", "message", "outcome"}


async def test_integrations_never_include_a_credential(demo: Reader) -> None:
    integrations = await demo.get("/integrations")

    assert len(integrations) == 7
    expected = {"id", "kind", "name", "description", "status", "account", "lastSyncAt", "note", "permissions"}
    assert set(integrations[0]) == expected


async def test_usage_covers_this_month_against_the_limit(demo: Reader) -> None:
    usage = await demo.get("/usage")

    actions = [row["actions"] for row in usage["byAgent"]]
    assert usage["actionsLimit"] == 10000
    assert usage["actionsUsed"] == sum(actions) > 0
    assert usage["costMinor"] == sum(row["costMinor"] for row in usage["byAgent"])
    assert len(actions) == 7
    assert actions == sorted(actions, reverse=True)
    start, end = datetime.fromisoformat(usage["periodStart"]), datetime.fromisoformat(usage["periodEnd"])
    assert start <= utcnow() < end
    assert (start.day, start.hour, start.utcoffset()) == (1, 0, timedelta(hours=5, minutes=30))


def test_a_month_runs_from_its_first_midnight_to_the_next() -> None:
    start, end = month_bounds("Asia/Kolkata", datetime(2026, 12, 31, 20, 0, tzinfo=UTC))  # 1 January in India

    assert (start.isoformat(), end.isoformat()) == ("2027-01-01T00:00:00+05:30", "2027-02-01T00:00:00+05:30")
    start, end = month_bounds("UTC", datetime(2026, 12, 8, tzinfo=UTC))
    assert (start.isoformat(), end.isoformat()) == ("2026-12-01T00:00:00+00:00", "2027-01-01T00:00:00+00:00")


# Schedules and chats


async def test_schedules_list_the_next_to_run_first(acme: Reader, admin_db: Database) -> None:
    now = utcnow()
    async with admin_db.session() as session:
        company = await session.get_one(Company, acme.company_id)
        agent = await make_agent(session, company)
        common: dict[str, Any] = {"company_id": company.id, "agent_id": agent.id, "time_of_day": time(9, 5)}
        weekly = {"title": "Weekly report", "repeat_every": RepeatEvery.WEEK, "weekday": 1}
        session.add(Schedule(**common, **weekly, next_run_at=now + timedelta(days=3)))
        daily = {"title": "Mailbox sweep", "repeat_every": RepeatEvery.DAY}
        session.add(Schedule(**common, **daily, next_run_at=now + timedelta(hours=1)))

    schedules = await acme.get("/schedules")

    assert [schedule["title"] for schedule in schedules] == ["Mailbox sweep", "Weekly report"]
    assert schedules[1]["repeat"] == {"every": "week", "time": "09:05", "weekday": 1, "monthDay": None}
    assert (schedules[0]["runCount"], schedules[0]["lastRunAt"], schedules[0]["paused"]) == (0, None, False)


async def test_chats_are_private_to_the_person_who_started_them(
    acme: Reader, admin_db: Database, client: AsyncClient, signer: TokenSigner
) -> None:
    await add_member(admin_db, acme.company_id, "vikram@example.com", Role.ADMIN)
    now = utcnow()
    async with admin_db.session() as session:
        asha = await session.scalar(sa.select(User).where(User.email == "asha@example.com"))
        assert asha is not None
        company = await session.get_one(Company, acme.company_id)
        agent = await make_agent(session, company)
        chat = Chat(company_id=company.id, user_id=asha.id, title="Pending invoices")
        session.add(chat)
        await session.flush()
        message: dict[str, Any] = {"company_id": company.id, "chat_id": chat.id}
        session.add(ChatMessage(**message, at=now, role=ChatRole.USER, text="What is pending?", agent_ids=[agent.id]))
        later = now + timedelta(seconds=5)
        session.add(ChatMessage(**message, at=later, role=ChatRole.AGENT, text="Three invoices.", agent_id=agent.id))

    chats = await acme.get("/chats")
    assert [c["title"] for c in chats] == ["Pending invoices"]
    assert "messages" not in chats[0]
    detail = await acme.get(f"/chats/{chat.id}")
    assert [(m["role"], m["text"]) for m in detail["messages"]] == [
        ("user", "What is pending?"),
        ("agent", "Three invoices."),
    ]
    assert detail["messages"][0]["agentIds"] == [str(agent.id)]
    assert detail["messages"][1]["agentId"] == str(agent.id)

    vikram = Reader(client, signer, acme.company_id, who="vikram")
    assert await vikram.get("/chats") == []
    await vikram.get(f"/chats/{chat.id}", expect=404)


# Who may read

READS = (
    "/company",
    "/settings",
    "/agents",
    "/workflows",
    "/tasks",
    "/approvals",
    "/activity",
    "/integrations",
    "/usage",
    "/schedules",
    "/chats",
)


async def test_a_viewer_can_read_every_screen(
    demo: Reader, admin_db: Database, client: AsyncClient, signer: TokenSigner
) -> None:
    await add_member(admin_db, demo.company_id, "vera@example.com", Role.VIEWER)
    viewer = Reader(client, signer, demo.company_id, who="vera")

    for path in READS:
        await viewer.get(path)


async def test_reads_need_a_sign_in_and_a_company(client: AsyncClient, signer: TokenSigner, demo: Reader) -> None:
    for path in READS:
        assert (await client.get(f"{V1}{path}")).status_code == 401, path
        no_company = await client.get(f"{V1}{path}", headers=signer.headers("user_asha"))
        assert no_company.status_code == 400, path


async def test_rows_of_one_company_never_reach_another(
    demo: Reader, admin_db: Database, client: AsyncClient, signer: TokenSigner
) -> None:
    # Bina owns a second company with one agent and one task.
    response = await client.post(f"{V1}/companies", headers=signer.headers("user_bina"), json={"name": "Bina Foods"})
    bina = Reader(client, signer, UUID(response.json()["company"]["id"]), who="bina")
    async with admin_db.session() as session:
        company = await session.get_one(Company, bina.company_id)
        agent = await make_agent(session, company, name="Bina's agent")
        task = await make_task(session, agent, "ACC-1")
        task_id, agent_id = task.id, agent.id
    northstar_task = (await demo.get("/tasks", limit=1))["items"][0]["id"]

    # Each sees only their own rows.
    assert [a["name"] for a in await bina.get("/agents")] == ["Bina's agent"]
    assert [t["id"] for t in (await bina.get("/tasks"))["items"]] == [str(task_id)]
    assert str(task_id) not in {t["id"] for t in (await demo.get("/tasks", limit=200))["items"]}
    assert (await bina.get("/approvals"))["items"] == []
    assert (await bina.get("/activity"))["items"] == []

    # Asking for the other company's ids finds nothing.
    await demo.get(f"/tasks/{task_id}", expect=404)
    await demo.get(f"/agents/{agent_id}", expect=404)
    await demo.get(f"/agents/{agent_id}/workflow", expect=404)
    await bina.get(f"/tasks/{northstar_task}", expect=404)

    # Naming the other company in the header is refused outright.
    outsider = Reader(client, signer, demo.company_id, who="bina")
    problem = await outsider.get("/tasks", expect=403)
    assert problem["detail"] == "You are not a member of this company."
