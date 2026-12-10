"""What agents use is counted once, shown against the company's plan, and stops them where the plan says."""

import asyncio
import csv
import io
from datetime import UTC, date, datetime, timedelta
from typing import Any
from uuid import UUID

import pytest
import sqlalchemy as sa
from fastapi import FastAPI

from opsdesk_api import plan as cli
from opsdesk_api.core.config import Settings
from opsdesk_api.core.db import Database, utcnow
from opsdesk_api.models import ActivityEvent, AuditEntry, ModelCall, UsageNotice, UsageRecord
from opsdesk_api.modules.agents.enums import ModelProvider
from opsdesk_api.modules.ai.access import Access, OverLimit
from opsdesk_api.modules.ai.enums import CallStatus, KeySource
from opsdesk_api.modules.companies.enums import AtLimit
from opsdesk_api.modules.usage.enums import UsageKind
from opsdesk_api.modules.usage.limits import Standing, notice, standing_of, stop_reason, tell
from opsdesk_api.plan import Change, set_plan, words
from opsdesk_api.runtime.chat import ChatReply, ChatRequest, Hear, ToolCall, Turn
from opsdesk_api.runtime.registry import MODELS, Price, Registry, Spent, Tier, price_of
from opsdesk_api.runtime.router import Trace
from opsdesk_api.runtime.tools import Args, Tool, Toolbox

from .ai import Mine, Scripted, did, router_with, says
from .conftest import Member, with_keys
from .engine import running_engine
from .test_chats import agents_by_name, answer_with, ask
from .test_engine_runs import act, agent_named, new_task, steps

pytestmark = pytest.mark.usefixtures("clean_database")

CLAUDE = Access(ModelProvider.CLAUDE, "sk-the-platform-key", KeySource.PLATFORM)
OWN = Access(ModelProvider.CLAUDE, "sk-the-company-key", KeySource.COMPANY)
ASK = ChatRequest(system="You are the Accounts Agent.", turns=(Turn("user", "Read the invoice."),))
DEMO = "northstar"
# What the demo company has used this month when it is loaded.
SEEDED = 7420


def trace(member: Member, key: str | None = None, **more: Any) -> Trace:
    return Trace(member.company_id, None, None, "work", "Do the work", "action", key=key, **more)


async def plan(db: Database, slug: str = DEMO, **change: Any) -> Standing:
    async with db.session() as session:
        standing = await set_plan(session, slug, Change(**change))
    assert standing is not None
    return standing


async def records(db: Database, member: Member, *kinds: UsageKind) -> list[UsageRecord]:
    """What the company's agents really used: the sample month it was loaded with left out."""
    wanted = kinds or (UsageKind.STEP, UsageKind.CHAT)
    async with db.session() as session:
        found = await session.scalars(
            sa.select(UsageRecord)
            .where(UsageRecord.company_id == member.company_id, UsageRecord.kind.in_(wanted))
            .order_by(UsageRecord.at, UsageRecord.id)
        )
        return list(found.all())


async def feed(db: Database, member: Member, topic: str) -> list[str]:
    async with db.session() as session:
        found = await session.scalars(
            sa.select(AuditEntry.summary)
            .where(AuditEntry.company_id == member.company_id, AuditEntry.action == topic)
            .order_by(AuditEntry.seq)
        )
        return list(found.all())


# What a model costs on a day


def test_a_price_holds_from_its_day_on(monkeypatch: pytest.MonkeyPatch) -> None:
    from opsdesk_api.runtime import registry

    now = registry.PRICES["claude-sonnet-5-5"]
    dearer = Price(now.input * 2, now.output * 2, now.cache_read * 2, now.cache_write * 2)
    later = {"claude-sonnet-5-5": [(date(2027, 4, 1), dearer), (date(2027, 9, 1), now)]}
    monkeypatch.setattr(registry, "LATER", later)

    assert price_of("claude-sonnet-5-5", date(2027, 3, 31)) == now
    assert price_of("claude-sonnet-5-5", date(2027, 4, 1)) == dearer
    assert price_of("claude-sonnet-5-5", date(2027, 9, 1)) == now
    assert price_of("a-model-nobody-priced", date(2027, 4, 1)) is None
    # A call is priced by the day it was made (UTC), not by the day it is counted.
    spent = Spent(1_000_000, 100_000)
    before = Registry().cost_micros("claude-sonnet-5-5", spent, datetime(2027, 3, 31, 23, 59, tzinfo=UTC))
    after = Registry().cost_micros("claude-sonnet-5-5", spent, datetime(2027, 4, 1, 0, 0, tzinfo=UTC))
    assert (before, after) == (3_000_000, 6_000_000)


def test_every_later_price_is_of_a_model_that_has_one_now() -> None:
    from opsdesk_api.runtime import registry

    for model, changes in registry.LATER.items():
        assert model in registry.PRICES, model
        days = [day for day, _ in changes]
        assert days == sorted(set(days)), model


# Counting


async def test_a_step_the_engine_does_twice_is_one_action(
    demo: Member, app_db: Database, admin_db: Database, settings: Settings
) -> None:
    router = router_with(app_db, settings, Scripted(says("ok", spent=Spent(1000, 200))))
    first, again, other = trace(demo, "run-1:3"), trace(demo, "run-1:3"), trace(demo, "run-1:4")
    first.tools = {"gmail": 2}
    again.tools = {"gmail": 3, "sheets": 1}

    await router.complete(CLAUDE, Tier.STANDARD, ASK, first)
    await router.settle(first)  # the worker stopped before the engine heard that the step was done
    await router.complete(CLAUDE, Tier.STANDARD, ASK, again)
    await router.complete(CLAUDE, Tier.STANDARD, ASK, again)
    await router.settle(again)
    await router.complete(OWN, Tier.STANDARD, ASK, other)
    await router.settle(other)

    one, more, two = await records(admin_db, demo)
    assert (one.key, one.actions, one.calls, one.tokens_in, one.tokens_out) == ("run-1:3", 1, 1, 1000, 200)
    assert (one.kind, one.provider, one.key_source) == (UsageKind.STEP, ModelProvider.CLAUDE, KeySource.PLATFORM)
    assert (one.model, one.tool_calls) == (MODELS[ModelProvider.CLAUDE][Tier.STANDARD], {"gmail": 2})
    # The second try is no second action, but what it used was bought: tokens, cost and what it reached.
    assert (more.key, more.actions, more.calls, more.tokens_in, more.tokens_out) == (None, 0, 2, 2000, 400)
    assert (more.cost_minor, more.tool_calls) == (2 * one.cost_minor, {"gmail": 3, "sheets": 1})
    assert one.cost_minor == round(first.cost_micros * 90 / 10_000) > 0
    assert (two.key, two.actions, two.calls, two.key_source) == ("run-1:4", 1, 1, KeySource.COMPANY)


async def test_steps_without_a_name_are_each_counted(
    demo: Member, app_db: Database, admin_db: Database, settings: Settings
) -> None:
    router = router_with(app_db, settings, Scripted(says("ok")))
    for _ in range(2):
        asked = Trace(demo.company_id, None, None, None, "Chat answer", "chat")
        await router.complete(CLAUDE, Tier.STANDARD, ASK, asked)
        await router.settle(asked)

    assert [(row.kind, row.key, row.actions) for row in await records(admin_db, demo)] == [
        (UsageKind.CHAT, None, 1)
    ] * 2


class Nothing(Args):
    pass


def reads(name: str, connection: str | None) -> Tool:
    async def run(reach: Any, args: Any) -> str:
        return "3 rows"

    return Tool(name, "Reads something.", Nothing, run, connection=connection)


async def test_a_toolbox_counts_what_it_reached_through_each_connection() -> None:
    toolbox = Toolbox(
        [reads("read_rows", "sheets"), reads("find_mail", "gmail"), reads("find_tasks", None)],
        None,  # type: ignore[arg-type]
        may_change_things=False,
    )
    for place, name in enumerate(("read_rows", "find_mail", "read_rows", "find_tasks", "no_such_tool")):
        await toolbox.call(ToolCall(f"call-{place}", name, {}))

    assert toolbox.used == {"sheets": 2, "gmail": 1}


# Where a company stands


def standing(used: int, limit: int | None, at_limit: AtLimit = AtLimit.STOP) -> Standing:
    start = datetime(2026, 12, 1, tzinfo=UTC)
    return Standing("Starter", start, datetime(2027, 1, 1, tzinfo=UTC), used, limit, at_limit)


@pytest.mark.parametrize(
    ("used", "limit", "at_limit", "percent", "stopped"),
    [
        (0, 2000, AtLimit.STOP, 0, False),
        (1599, 2000, AtLimit.STOP, 79, False),
        (1600, 2000, AtLimit.STOP, 80, False),
        (1999, 2000, AtLimit.STOP, 99, False),
        (2000, 2000, AtLimit.STOP, 100, True),
        (2600, 2000, AtLimit.STOP, 130, True),
        (2600, 2000, AtLimit.CONTINUE, 130, False),
        (0, 0, AtLimit.STOP, 100, True),
        (9_000_000, None, AtLimit.STOP, None, False),
    ],
)
def test_a_company_is_stopped_only_at_its_limit_and_only_when_its_plan_says_so(
    used: int, limit: int | None, at_limit: AtLimit, percent: int | None, stopped: bool
) -> None:
    now = standing(used, limit, at_limit)
    assert (now.percent, now.stopped) == (percent, stopped)


def test_the_words_about_a_limit() -> None:
    full = standing(2000, 2000)
    assert stop_reason(full) == (
        "this month's 2,000 agent actions are used up. Agents work again from 1 January, or when Opsdesk "
        "raises the plan"
    )
    assert notice(standing(1640, 2000), 80) == "80% of this month's agent actions are used: 1,640 of 2,000"
    assert notice(full, 100) == (
        "This month's 2,000 agent actions are used up. Agents do no more work until 1 January, or until "
        "Opsdesk raises the plan"
    )
    assert notice(standing(2000, 2000, AtLimit.CONTINUE), 100) == (
        "This month's 2,000 agent actions are used up. Agents go on working, above what the plan includes"
    )
    assert words("Starter", 2000, AtLimit.STOP) == "Starter: 2,000 actions a month, agents stop at the limit"
    assert words("Growth", 20000, AtLimit.CONTINUE) == "Growth: 20,000 actions a month, agents go on above the limit"
    assert words("Pilot", None, AtLimit.STOP) == "Pilot: no limit on actions"


async def test_a_month_is_counted_where_the_company_is(demo: Member, admin_db: Database) -> None:
    async with admin_db.session() as session:
        # Half past midnight on 1 January in Pune is still December in UTC.
        early = datetime(2026, 12, 31, 19, 0, tzinfo=UTC)
        session.add(UsageRecord(company_id=demo.company_id, actions=5, cost_minor=0, at=early))
        await session.flush()
        january = await standing_of(session, demo.company_id, now=datetime(2027, 1, 10, tzinfo=UTC))
        assert january is not None
        assert (january.used, january.limit, january.plan, january.again) == (5, 10000, "Growth", "1 February")
        assert await standing_of(session, UUID(int=7)) is None


async def test_a_company_is_told_once_at_80_percent_and_once_at_the_limit(
    demo: Member, app_db: Database, admin_db: Database, settings: Settings
) -> None:
    await plan(admin_db, actions=10_000, at_limit=AtLimit.STOP)
    router = router_with(app_db, settings, Scripted(says("ok")))

    async def step() -> None:
        asked = trace(demo)
        await router.complete(CLAUDE, Tier.STANDARD, ASK, asked)
        await router.settle(asked)

    await step()
    assert await feed(admin_db, demo, "usage.noticed") == []  # 7,421 of 10,000

    await plan(admin_db, actions=9_000)  # 82%
    # Many steps end at the same moment: the company is told once.
    await asyncio.gather(*(step() for _ in range(4)))
    (told,) = await feed(admin_db, demo, "usage.noticed")
    assert told.startswith("80% of this month's agent actions are used: 7,42")
    assert told.endswith(" of 9,000")

    await plan(admin_db, actions=SEEDED + 6)
    await step()
    await step()
    both = await feed(admin_db, demo, "usage.noticed")
    assert len(both) == 2
    assert both[1] == (
        "This month's 7,426 agent actions are used up. Agents do no more work until "
        f"{(await plan(admin_db)).again}, or until Opsdesk raises the plan"
    )
    async with admin_db.session() as session:
        notices = (await session.scalars(sa.select(UsageNotice.percent).order_by(UsageNotice.percent))).all()
        shown = (
            await session.scalars(
                sa.select(ActivityEvent.message).where(ActivityEvent.message.like("%agent actions are used%"))
            )
        ).all()
    assert notices == [80, 100]
    # People see it in the activity feed, as a warning from Opsdesk.
    assert len(shown) == 2


async def test_a_company_that_jumps_past_both_marks_is_told_the_later_one(demo: Member, admin_db: Database) -> None:
    await plan(admin_db, actions=100, at_limit=AtLimit.CONTINUE)
    async with admin_db.session() as session:
        await tell(session, demo.company_id)
        await tell(session, demo.company_id)

    assert await feed(admin_db, demo, "usage.noticed") == [
        "This month's 100 agent actions are used up. Agents go on working, above what the plan includes"
    ]


async def test_a_company_without_a_limit_is_told_nothing(acme: Member, app_db: Database, admin_db: Database) -> None:
    async with admin_db.session() as session:
        session.add(UsageRecord(company_id=acme.company_id, actions=50_000, cost_minor=0, at=utcnow()))
        await session.flush()
        now = await tell(session, acme.company_id)

    assert now is not None
    assert (now.plan, now.limit, now.percent, now.stopped) == ("Pilot", None, None, False)
    assert await feed(admin_db, acme, "usage.noticed") == []


# At the limit


async def test_a_plan_that_stops_gives_no_key_at_the_limit(
    demo: Member, app_db: Database, admin_db: Database, settings: Settings
) -> None:
    router = router_with(app_db, with_keys(settings), Scripted(says("ok")))
    assert isinstance(await router.access(demo.company_id, ModelProvider.CLAUDE), Access)

    await plan(admin_db, actions=SEEDED, at_limit=AtLimit.STOP)
    refused = await router.access(demo.company_id, ModelProvider.CLAUDE)
    assert isinstance(refused, OverLimit)
    assert refused.reason.startswith("this month's 7,420 agent actions are used up. Agents work again from 1 ")

    await plan(admin_db, at_limit=AtLimit.CONTINUE)
    assert isinstance(await router.access(demo.company_id, ModelProvider.CLAUDE), Access)
    await plan(admin_db, actions=SEEDED + 1, at_limit=AtLimit.STOP)
    assert isinstance(await router.access(demo.company_id, ModelProvider.CLAUDE), Access)


LEADS = "Score the new leads"


async def test_a_task_fails_with_the_reason_and_runs_when_the_plan_is_raised(
    demo: Member, app_db: Database, admin_db: Database, dsn: str
) -> None:
    await plan(admin_db, actions=100, at_limit=AtLimit.STOP)
    model = Mine(LEADS, did("Scored 14 leads."))
    async with running_engine(app_db, dsn, model=model) as engine:
        sales = await agent_named(demo, "Sales Operations Agent")
        task_id = await new_task(demo, sales, title=LEADS)
        failed = await engine.until(demo, task_id, "failed")

        assert failed["failure"].startswith("This month's 100 agent actions are used up. Agents work again from 1 ")
        assert failed["failure"].endswith(", or when Opsdesk raises the plan. Then retry the task.")
        assert steps(failed)[1] == ("Do the work", "failed")
        # No model was asked and nothing was counted.
        assert model.asked == []
        assert await records(admin_db, demo) == []

        await plan(admin_db, actions=None)
        await act(demo, task_id, "retry")
        done = await engine.until(demo, task_id, "completed")

    assert done["failure"] is None
    used = [row for row in await records(admin_db, demo) if row.task_id == UUID(task_id)]
    assert {row.actions for row in used} == {1}
    # Each doing of a step has a name of its own, so the engine can do one again without counting it twice.
    assert len({row.key for row in used}) == len(used) > 0
    assert all(row.key and ":" in row.key for row in used)


async def test_a_plan_that_goes_on_lets_agents_work_above_the_limit(
    demo: Member, app_db: Database, admin_db: Database, dsn: str
) -> None:
    await plan(admin_db, actions=100, at_limit=AtLimit.CONTINUE)
    async with running_engine(app_db, dsn, model=Mine(LEADS, did("Scored 14 leads."))) as engine:
        sales = await agent_named(demo, "Sales Operations Agent")
        task_id = await new_task(demo, sales, title=LEADS)
        done = await engine.until(demo, task_id, "completed")

    assert done["failure"] is None
    assert len(await feed(admin_db, demo, "usage.noticed")) == 1


async def test_a_chat_answer_says_that_the_month_is_used_up(
    demo: Member, app: FastAPI, settings: Settings, admin_db: Database
) -> None:
    model = answer_with(app, settings, Scripted(says("It is paid.")))
    await plan(admin_db, actions=100, at_limit=AtLimit.STOP)
    accounts = (await agents_by_name(demo))["Accounts Agent"]

    _, (_, answer) = await ask(demo, app, "Is the rent paid?", accounts)

    assert answer["state"] == "failed"
    assert answer["text"].startswith("This month's 100 agent actions are used up. Agents work again from 1 ")
    assert answer["text"].endswith(", or when Opsdesk raises the plan.")
    assert model.asked == []


# Too much at once


class Slow:
    """A model that takes a moment, and remembers how many calls were open together."""

    def __init__(self) -> None:
        self.open = 0
        self.most = 0

    async def complete(self, request: ChatRequest, hear: Hear | None = None) -> ChatReply:
        self.open += 1
        self.most = max(self.most, self.open)
        await asyncio.sleep(0.02)
        self.open -= 1
        return says("ok")

    async def close(self) -> None: ...


async def test_one_company_gets_only_its_share_of_the_calls(
    demo: Member, acme: Member, app_db: Database, settings: Settings
) -> None:
    model = Slow()
    router = router_with(
        app_db, settings.model_copy(update={"ai_max_concurrent": 4, "ai_company_concurrent": 2}), model
    )

    await asyncio.gather(*(router.complete(CLAUDE, Tier.STANDARD, ASK, trace(demo)) for _ in range(6)))
    assert model.most == 2

    model.most = 0
    both = [router.complete(CLAUDE, Tier.STANDARD, ASK, trace(member)) for member in (demo, acme) for _ in range(4)]
    await asyncio.gather(*both)
    assert model.most == 4


async def test_no_more_answers_are_asked_for_than_the_company_may_have_at_once(
    demo: Member, app: FastAPI, settings: Settings, admin_db: Database
) -> None:
    app.state.settings = settings.model_copy(update={"chat_answers_at_once": 2})
    agents = await agents_by_name(demo)
    accounts, purchase, sales = agents["Accounts Agent"], agents["Purchase Agent"], agents["Sales Operations Agent"]
    body = {"text": "Is the rent paid?"}

    # Nobody writes the answers in this test: they stay "being written".
    class Idle:
        def start(self, *_: Any) -> None: ...

        async def settled(self) -> None: ...

        async def close(self) -> None: ...

    app.state.replies = Idle()
    await demo.post("/chats", body | {"agentIds": [accounts["id"], purchase["id"]]}, expect=201)
    refused = await demo.post("/chats", body | {"agentIds": [sales["id"]]}, expect=429)
    assert refused["type"] == "/problems/too-many"
    assert refused["detail"] == (
        "Your agents are writing 2 answers right now. Wait until one is finished, then send again."
    )

    # An answer that was lost with its process is not in the way.
    async with admin_db.session() as session:
        from opsdesk_api.models import ChatMessage

        await session.execute(sa.update(ChatMessage).values(writing_since=utcnow() - timedelta(minutes=6)))
    await demo.post("/chats", body | {"agentIds": [sales["id"]]}, expect=201)


# What the company sees


async def model_call(
    db: Database,
    member: Member,
    *,
    at: datetime,
    model: str = "claude-sonnet-5-5",
    source: KeySource = KeySource.PLATFORM,
    **more: Any,
) -> None:
    values: dict[str, Any] = {
        "company_id": member.company_id,
        "provider": ModelProvider.CLAUDE,
        "model": model,
        "key_source": source,
        "purpose": "action",
        "status": CallStatus.OK,
        "tokens_in": 1000,
        "tokens_out": 200,
        "cache_read": 0,
        "cache_write": 0,
        "cost_micros": 6000,
        "latency_ms": 900,
        "request": {},
        "at": at,
    }
    async with db.session() as session:
        session.add(ModelCall(**values | more))


async def test_usage_shows_the_plan_the_days_and_where_the_actions_went(demo: Member, admin_db: Database) -> None:
    now = utcnow()
    accounts = await agent_named(demo, "Accounts Agent")
    async with admin_db.session() as session:
        session.add(
            UsageRecord(
                company_id=demo.company_id,
                kind=UsageKind.STEP,
                agent_id=UUID(accounts["id"]),
                actions=1,
                calls=2,
                tokens_in=3000,
                tokens_out=500,
                cost_minor=120,
                key_source=KeySource.COMPANY,
                tool_calls={"gmail": 2, "tally": 1},
                at=now,
            )
        )
        session.add(
            UsageRecord(
                company_id=demo.company_id,
                kind=UsageKind.CHAT,
                actions=1,
                cost_minor=0,
                tool_calls={"gmail": 1},
                at=now,
            )
        )
    await model_call(admin_db, demo, at=now)
    await model_call(admin_db, demo, at=now, cache_read=4000)
    await model_call(admin_db, demo, at=now, status=CallStatus.ERROR, tokens_in=0, tokens_out=0, cost_micros=0)
    await model_call(admin_db, demo, at=now, model="claude-haiku-5-5", source=KeySource.COMPANY, cost_micros=900)

    usage = await demo.get("/usage")

    assert usage["plan"] == {"name": "Growth", "actionsIncluded": 10000, "atLimit": "continue"}
    assert (usage["current"], usage["stopped"], usage["actionsLimit"]) == (True, False, 10000)
    assert usage["actionsUsed"] == SEEDED + 2 == sum(day["actions"] for day in usage["byDay"])
    assert usage["costMinor"] == sum(day["costMinor"] for day in usage["byDay"])
    assert (usage["tokensIn"], usage["tokensOut"], usage["ownKeyCostMinor"]) == (3000, 500, 120)
    days = [day["day"] for day in usage["byDay"]]
    assert days == sorted(set(days))
    assert usage["months"][0] == usage["periodStart"][:7]
    assert {"agentId": None, "actions": 1, "tokensIn": 0, "tokensOut": 0, "costMinor": 0} in usage["byAgent"]
    assert usage["byConnection"] == [{"kind": "gmail", "calls": 3}, {"kind": "tally", "calls": 1}]
    assert usage["byModel"] == [
        {
            "provider": "claude",
            "model": "claude-sonnet-5-5",
            "keySource": "platform",
            "calls": 2,
            "failed": 1,
            "tokensIn": 6000,
            "tokensOut": 400,
            "costMinor": 108,  # $0.012 at 90 rupees
        },
        {
            "provider": "claude",
            "model": "claude-haiku-5-5",
            "keySource": "company",
            "calls": 1,
            "failed": 0,
            "tokensIn": 1000,
            "tokensOut": 200,
            "costMinor": 8,
        },
    ]


async def test_another_month_is_read_by_its_name(demo: Member, admin_db: Database) -> None:
    async with admin_db.session() as session:
        march = datetime(2026, 3, 9, 6, 0, tzinfo=UTC)
        session.add(UsageRecord(company_id=demo.company_id, actions=40, cost_minor=900, at=march))
    await plan(admin_db, actions=30, at_limit=AtLimit.STOP)

    usage = await demo.get("/usage", month="2026-03")

    assert usage["periodStart"] == "2026-03-01T00:00:00+05:30"
    assert usage["periodEnd"] == "2026-04-01T00:00:00+05:30"
    assert (usage["actionsUsed"], usage["costMinor"]) == (40, 900)
    assert usage["byDay"] == [{"day": "2026-03-09", "actions": 40, "costMinor": 900}]
    # Whether agents are stopped is about now, not about a month that is over.
    assert (usage["current"], usage["stopped"]) == (False, False)
    assert usage["months"] == [f"{utcnow():%Y-%m}", "2026-03"]
    assert (await demo.get("/usage"))["stopped"] is True

    empty = await demo.get("/usage", month="2025-01")
    assert (empty["actionsUsed"], empty["byDay"], empty["byAgent"]) == (0, [], [])
    for bad in ("2026-13", "2026-3", "March", "1999-01"):
        await demo.get("/usage", expect=422, month=bad)


async def test_the_export_has_a_line_per_day_model_and_account(demo: Member, admin_db: Database) -> None:
    day = datetime(2026, 3, 9, 6, 0, tzinfo=UTC)
    await model_call(admin_db, demo, at=day, cache_write=500)
    await model_call(admin_db, demo, at=day)
    await model_call(admin_db, demo, at=day, status=CallStatus.ERROR, tokens_in=0, tokens_out=0, cost_micros=0)
    await model_call(admin_db, demo, at=day + timedelta(days=1), source=KeySource.COMPANY)
    # Late on the 31st in UTC is April in Pune.
    await model_call(admin_db, demo, at=datetime(2026, 3, 31, 20, 0, tzinfo=UTC))

    response = await demo.client.get("/api/v1/usage/export", headers=demo.headers, params={"month": "2026-03"})

    assert response.status_code == 200
    assert response.headers["content-type"] == "text/csv; charset=utf-8"
    assert response.headers["content-disposition"] == 'attachment; filename="opsdesk-model-usage-2026-03.csv"'
    assert list(csv.reader(io.StringIO(response.text))) == [
        [
            "day",
            "provider",
            "model",
            "account",
            "calls",
            "failed_tries",
            "input_tokens",
            "cache_read_tokens",
            "cache_write_tokens",
            "output_tokens",
            "cost_usd",
        ],
        ["2026-03-09", "claude", "claude-sonnet-5-5", "Opsdesk", "2", "1", "2000", "0", "500", "400", "0.012000"],
        ["2026-03-10", "claude", "claude-sonnet-5-5", "own key", "1", "0", "1000", "0", "0", "200", "0.006000"],
    ]


async def test_only_who_manages_billing_exports(demo: Member, admin_db: Database) -> None:
    from opsdesk_api.modules.identity.enums import Role

    from .conftest import add_member

    await add_member(admin_db, demo.company_id, "ravi@example.com", Role.ADMIN)
    refused = await demo.as_("ravi").get("/usage/export", expect=403)
    assert refused["permission"] == "billing.manage"
    # Everyone in the company sees the usage itself.
    assert (await demo.as_("ravi").get("/usage"))["actionsUsed"] == SEEDED


# The command


async def test_the_plan_command_sets_and_lists(
    demo: Member,
    admin_db: Database,
    settings: Settings,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
) -> None:
    monkeypatch.setattr(cli, "get_settings", lambda: settings)
    run = asyncio.to_thread

    assert await run(cli.main, [DEMO, "--name", "Starter", "--actions", "2000", "--at-limit", "stop"]) == 0
    assert capsys.readouterr().out == (
        "northstar is on Starter: 2,000 actions a month, agents stop at the limit.\n"
        "It has used 7,420 actions this month.\n"
    )
    assert (await demo.get("/usage"))["plan"] == {"name": "Starter", "actionsIncluded": 2000, "atLimit": "stop"}
    # The company reads the change in its feed and its audit log.
    assert await feed(admin_db, demo, "usage.plan") == [
        "Opsdesk changed the company's plan to Starter: 2,000 actions a month, agents stop at the limit"
    ]

    assert await run(cli.main, [DEMO, "--at-limit", "stop"]) == 0  # nothing changes, nothing is said
    assert len(await feed(admin_db, demo, "usage.plan")) == 1
    capsys.readouterr()

    assert await run(cli.main, [DEMO, "--no-limit"]) == 0
    assert capsys.readouterr().out.startswith("northstar is on Starter: no limit on actions.\n")
    assert (await demo.get("/settings"))["monthlyActionLimit"] is None

    assert await run(cli.main, []) == 0
    assert "northstar" in capsys.readouterr().out
    assert await run(cli.main, ["nobody"]) == 1
    assert capsys.readouterr().out.startswith('There is no company with the short name "nobody".')


@pytest.mark.parametrize(
    "args",
    [
        ["--actions", "5"],
        [DEMO, "--actions", "-1"],
        [DEMO, "--actions", "5", "--no-limit"],
        [DEMO, "--name", " "],
        [DEMO, "--at-limit", "pause"],
    ],
)
def test_the_plan_command_refuses_what_makes_no_sense(args: list[str]) -> None:
    with pytest.raises(SystemExit):
        cli.main(args)
