"""The model router: which model is asked, what happens when a provider does not answer, and what is
written down about every call."""

import asyncio
from collections.abc import Sequence
from uuid import uuid4

import pytest
import sqlalchemy as sa

from opsdesk_api.core.config import Settings
from opsdesk_api.core.db import Database
from opsdesk_api.models import ModelCall, UsageRecord
from opsdesk_api.modules.agents.enums import ModelProvider
from opsdesk_api.modules.ai.access import Access
from opsdesk_api.modules.ai.enums import CallStatus, KeySource
from opsdesk_api.runtime import router as routing
from opsdesk_api.runtime.chat import (
    BadRequestError,
    BusyError,
    ChatModel,
    ChatReply,
    ChatRequest,
    Hear,
    KeyRejectedError,
    ModelError,
    ModelUnavailableError,
    RefusedError,
    ToolCall,
    ToolResult,
    ToolSpec,
    Turn,
)
from opsdesk_api.runtime.registry import Registry, Spent, Tier
from opsdesk_api.runtime.router import ModelRouter, Trace

from .ai import Broken, Naps, Scripted, asks, router_with, says
from .conftest import Member, with_keys

pytestmark = pytest.mark.usefixtures("clean_database")

CLAUDE = Access(ModelProvider.CLAUDE, "sk-the-platform-key", KeySource.PLATFORM)
BUSY = BusyError(ModelProvider.CLAUDE, "529 overloaded")
ASK = ChatRequest(system="You are the Accounts Agent.", turns=(Turn("user", "Read the invoice."),))


def trace(member: Member) -> Trace:
    return Trace(member.company_id, None, None, "work", "Do the work", "action")


async def calls(db: Database) -> Sequence[ModelCall]:
    async with db.session() as session:
        return (await session.scalars(sa.select(ModelCall).order_by(ModelCall.at, ModelCall.id))).all()


# Which model, and what it costs


def test_each_kind_of_work_has_a_model_and_a_second_choice() -> None:
    registry = Registry()

    assert registry.candidates(ModelProvider.CLAUDE, Tier.STANDARD) == ["claude-sonnet-5-5", "claude-sonnet-5"]
    assert registry.candidates(ModelProvider.CLAUDE, Tier.FAST) == ["claude-haiku-5-5", "claude-sonnet-5-5"]
    assert registry.candidates(ModelProvider.OPENAI, Tier.STANDARD) == ["gpt-6.2-sol", "gpt-6.1-terra"]
    assert registry.candidates(ModelProvider.GEMINI, Tier.FAST) == ["gemini-3.5-flash-lite", "gemini-3.8-flash"]


def test_a_deployment_can_name_its_own_models() -> None:
    registry = Registry({"claude.standard": "claude-opus-5-5", "openai.fast": "gpt-6.1-terra"})

    assert registry.candidates(ModelProvider.CLAUDE, Tier.STANDARD) == ["claude-opus-5-5"]  # no second choice known
    assert registry.candidates(ModelProvider.OPENAI, Tier.FAST) == ["gpt-6.1-terra"]
    assert registry.candidates(ModelProvider.CLAUDE, Tier.FAST) == ["claude-haiku-5-5", "claude-sonnet-5-5"]
    for wrong in ("claude", "claude.deep", "mistral.fast"):
        with pytest.raises(ValueError, match=f'OPSDESK_AI_MODELS: "{wrong}" is not a provider and a kind of work'):
            Registry({wrong: "a-model"})


def test_what_a_call_costs() -> None:
    cost = Registry.cost_micros

    # Millionths of a dollar: $2 for a million tokens in, $10 for a million out.
    assert cost("claude-sonnet-5-5", Spent(tokens_in=1000, tokens_out=200)) == 4000
    # Reading the cache costs a twentieth here; writing it, a quarter more than plain input.
    assert cost("claude-sonnet-5-5", Spent(cache_read=10_000, cache_write=1000)) == 1000 + 2500
    assert cost("claude-haiku-5-5", Spent(tokens_in=1_000_000, cache_read=1_000_000)) == 100_000 + 10_000
    assert cost("gpt-6.2-sol", Spent(tokens_in=200, tokens_out=90, cache_read=800)) == 400 + 900 + 80
    assert cost("a-model-nobody-priced", Spent(tokens_in=1000)) is None
    assert Spent(1, 2, 3, 4) + Spent(10, 20, 30, 40) == Spent(11, 22, 33, 44)
    assert Spent(tokens_in=1, cache_read=3, cache_write=4).all_in == 8


# Calls


async def test_a_call_is_answered_and_written_down(
    demo: Member, app_db: Database, admin_db: Database, settings: Settings
) -> None:
    lookup = ToolSpec("find_tasks", "Search.", {"type": "object"})
    call = ToolCall("call-1", "find_tasks", {"words": "INV-2041"})
    turns = (
        Turn("user", "Read the invoice."),
        asks(("find_tasks", {"words": "INV-2041"})).turn(),
        Turn("tools", results=[ToolResult(call, "No other task mentions it.")]),
    )
    asked = ChatRequest(
        "You are the Accounts Agent.", turns, (lookup,), {"type": "object"}, "ActionAnswer", effort="low"
    )
    model = Scripted(says({"done": True}, spent=Spent(tokens_in=1000, tokens_out=200, cache_read=10_000)))
    router = router_with(app_db, settings, model)
    filed = trace(demo)

    reply = await router.complete(CLAUDE, Tier.STANDARD, asked, filed)

    assert (reply.text, reply.model) == ('{"done": true}', "claude-sonnet-5-5")
    assert model.models == ["claude-sonnet-5-5"]
    [row] = await calls(admin_db)
    assert (row.company_id, row.task_id, row.agent_id, row.step, row.purpose) == (
        demo.company_id,
        None,
        None,
        "work",
        "action",
    )
    assert (row.provider, row.model, row.key_source, row.status, row.error) == (
        ModelProvider.CLAUDE,
        "claude-sonnet-5-5",
        KeySource.PLATFORM,
        CallStatus.OK,
        None,
    )
    assert (row.tokens_in, row.tokens_out, row.cache_read, row.cache_write) == (1000, 200, 10_000, 0)
    assert row.cost_micros == 2000 + 2000 + 1000
    assert row.request_id == "req_test"
    assert row.latency_ms >= 0
    assert row.request == {
        "system": "You are the Accounts Agent.",
        "turns": [
            {"role": "user", "text": "Read the invoice."},
            {"role": "assistant", "calls": [{"id": "call-1", "name": "find_tasks", "args": {"words": "INV-2041"}}]},
            {"role": "tools", "results": [{"id": "call-1", "text": "No other task mentions it.", "failed": False}]},
        ],
        "tools": ["find_tasks"],
        "answer": "ActionAnswer",
        "effort": "low",
    }
    assert row.response == {"role": "assistant", "text": '{"done": true}', "stop": "end"}
    assert "sk-the-platform-key" not in f"{row.request}{row.response}"
    assert (filed.calls, filed.spent.all_in, filed.cost_micros) == (1, 11_000, 5000)


async def test_a_long_text_is_cut_in_the_record_only(
    demo: Member, app_db: Database, admin_db: Database, settings: Settings
) -> None:
    long = "x" * 25_000
    model = Scripted(says("ok"))

    await router_with(app_db, settings, model).complete(
        CLAUDE, Tier.STANDARD, ChatRequest(long, (Turn("user", long),)), trace(demo)
    )

    [row] = await calls(admin_db)
    assert model.asked[0].system == long  # the model got all of it
    assert row.request["system"] == "x" * 20_000 + "… [5000 more characters]"
    assert row.request["answer"] is None


async def test_a_busy_provider_is_tried_again(
    demo: Member, app_db: Database, admin_db: Database, settings: Settings
) -> None:
    model = Scripted(BUSY, BusyError(ModelProvider.CLAUDE, "429", retry_after=7), says("ok"))
    naps = Naps()

    reply = await router_with(app_db, settings, model, naps).complete(CLAUDE, Tier.STANDARD, ASK, trace(demo))

    assert reply.text == "ok"
    assert model.models == ["claude-sonnet-5-5"] * 3
    # Two seconds, or as long as the provider says, and up to a second more so that workers do not return together.
    assert 2 <= naps.taken[0] < 3
    assert 7 <= naps.taken[1] < 8
    rows = await calls(admin_db)
    assert [(row.status, row.error, row.cost_micros) for row in rows[:2]] == [
        (CallStatus.ERROR, "BusyError: 529 overloaded", None),
        (CallStatus.ERROR, "BusyError: 429", None),
    ]
    assert rows[2].status is CallStatus.OK


async def test_the_wait_between_tries_grows_and_has_a_ceiling() -> None:
    def wait(attempt: int, retry_after: float | None = None) -> float:
        return ModelRouter._wait(attempt, BusyError(ModelProvider.CLAUDE, "busy", retry_after))

    assert [int(wait(attempt)) for attempt in (1, 2, 3, 4)] == [2, 4, 8, 16]
    assert 30 <= wait(9) < 31
    assert 30 <= wait(1, retry_after=600) < 31  # a provider that asks for ten minutes is not waited for


async def test_a_provider_that_stays_busy_gives_way_to_the_second_model(
    demo: Member, app_db: Database, admin_db: Database, settings: Settings
) -> None:
    model = Scripted(BUSY, BUSY, BUSY, says("ok"))
    naps = Naps()

    reply = await router_with(app_db, settings, model, naps).complete(CLAUDE, Tier.STANDARD, ASK, trace(demo))

    assert (reply.text, reply.model) == ("ok", "claude-sonnet-5")
    assert model.models == ["claude-sonnet-5-5"] * 3 + ["claude-sonnet-5"]
    assert len(naps.taken) == 2  # between the tries, not after the last one
    assert [row.model for row in await calls(admin_db)] == model.models


async def test_when_no_model_answers_the_call_fails(
    demo: Member, app_db: Database, admin_db: Database, settings: Settings
) -> None:
    model = Scripted(BUSY)
    two_tries = settings.model_copy(update={"ai_attempts": 2})

    with pytest.raises(BusyError):
        await router_with(app_db, two_tries, model).complete(CLAUDE, Tier.FAST, ASK, trace(demo))

    assert model.models == ["claude-haiku-5-5"] * 2 + ["claude-sonnet-5-5"] * 2
    assert len(await calls(admin_db)) == 4


async def test_a_model_the_account_cannot_use_gives_way_at_once(
    demo: Member, app_db: Database, settings: Settings
) -> None:
    gone = ModelUnavailableError(ModelProvider.CLAUDE, "404 model not found")
    model = Scripted(gone, says("ok"))
    naps = Naps()

    reply = await router_with(app_db, settings, model, naps).complete(CLAUDE, Tier.STANDARD, ASK, trace(demo))

    assert (reply.model, model.models, naps.taken) == ("claude-sonnet-5", ["claude-sonnet-5-5", "claude-sonnet-5"], [])

    with pytest.raises(ModelUnavailableError):
        await router_with(app_db, settings, Scripted(gone)).complete(CLAUDE, Tier.STANDARD, ASK, trace(demo))


async def test_a_model_that_declines_gives_way_to_the_second(
    demo: Member, app_db: Database, admin_db: Database, settings: Settings
) -> None:
    declined = says("I can't help with that.", stop="refused")
    model = Scripted(declined, says("ok"))

    reply = await router_with(app_db, settings, model).complete(CLAUDE, Tier.STANDARD, ASK, trace(demo))

    assert (reply.text, model.models) == ("ok", ["claude-sonnet-5-5", "claude-sonnet-5"])
    assert [row.status for row in await calls(admin_db)] == [CallStatus.REFUSED, CallStatus.OK]

    with pytest.raises(RefusedError, match="I can't help with that"):
        await router_with(app_db, settings, Scripted(declined)).complete(CLAUDE, Tier.STANDARD, ASK, trace(demo))
    silent = Scripted(says("", stop="refused"))
    with pytest.raises(RefusedError, match="the model declined to answer"):
        await router_with(app_db, settings, silent).complete(CLAUDE, Tier.STANDARD, ASK, trace(demo))


class Listening:
    """Follows an answer the way a chat does: keeps what was said, and forgets a try that came to nothing."""

    def __init__(self) -> None:
        self.text = ""
        self.restarts = 0

    def piece(self, text: str) -> None:
        self.text += text

    def restart(self) -> None:
        self.text = ""
        self.restarts += 1


async def test_an_answer_is_passed_on_while_it_is_written(demo: Member, app_db: Database, settings: Settings) -> None:
    model = Scripted(says("The invoice is paid."))
    router = router_with(app_db, settings, model)
    heard = Listening()

    reply = await router.complete(CLAUDE, Tier.STANDARD, ASK, trace(demo), heard)
    await router.complete(CLAUDE, Tier.STANDARD, ASK, trace(demo))

    assert (reply.text, heard.text, heard.restarts) == ("The invoice is paid.", "The invoice is paid.", 0)
    assert model.streamed == [True, False]  # nobody listening: the provider is asked for the whole answer


async def test_what_was_heard_from_a_try_that_failed_does_not_count(
    demo: Member, app_db: Database, admin_db: Database, settings: Settings
) -> None:
    refusal = says("I cannot help with", stop="refused")
    model = Scripted(Broken("The invoice", BUSY), refusal, says("The invoice is paid."))
    heard = Listening()

    reply = await router_with(app_db, settings, model).complete(CLAUDE, Tier.STANDARD, ASK, trace(demo), heard)

    assert (reply.text, heard.text) == ("The invoice is paid.", "The invoice is paid.")
    assert heard.restarts == 2  # after the try that broke off, and after the model that declined
    assert [row.status for row in await calls(admin_db)] == [CallStatus.ERROR, CallStatus.REFUSED, CallStatus.OK]


@pytest.mark.parametrize("error", [KeyRejectedError, BadRequestError])
async def test_what_trying_again_cannot_mend_ends_the_call(
    demo: Member, app_db: Database, admin_db: Database, settings: Settings, error: type[ModelError]
) -> None:
    model = Scripted(error(ModelProvider.CLAUDE, "No."), says("ok"))
    naps = Naps()

    with pytest.raises(error):
        await router_with(app_db, settings, model, naps).complete(CLAUDE, Tier.STANDARD, ASK, trace(demo))

    assert (len(model.asked), naps.taken) == (1, [])
    assert [row.error for row in await calls(admin_db)] == [f"{error.__name__}: No."]


async def test_an_answer_cut_short_is_given_back_and_marked(
    demo: Member, app_db: Database, admin_db: Database, settings: Settings
) -> None:
    reply = await router_with(app_db, settings, Scripted(says('{"done": tr', stop="length"))).complete(
        CLAUDE, Tier.STANDARD, ASK, trace(demo)
    )

    assert reply.stop == "length"  # what to make of it is the step's decision
    assert [row.status for row in await calls(admin_db)] == [CallStatus.CUT]


async def test_a_model_without_a_price_is_used_and_recorded_without_a_cost(
    demo: Member, app_db: Database, admin_db: Database, settings: Settings
) -> None:
    own = settings.model_copy(update={"ai_models": {"claude.standard": "claude-next"}})
    filed = trace(demo)

    await router_with(app_db, own, Scripted(says("ok"))).complete(CLAUDE, Tier.STANDARD, ASK, filed)

    [row] = await calls(admin_db)
    assert (row.model, row.cost_micros, row.tokens_in, filed.cost_micros) == ("claude-next", None, 1000, 0)


async def test_a_dated_model_name_is_priced_as_the_model_that_was_asked(
    demo: Member, app_db: Database, admin_db: Database, settings: Settings
) -> None:
    dated = says("ok", model="claude-sonnet-5-5-20261103")  # providers answer with the exact version

    await router_with(app_db, settings, Scripted(dated)).complete(CLAUDE, Tier.STANDARD, ASK, trace(demo))

    [row] = await calls(admin_db)
    assert (row.model, row.cost_micros) == ("claude-sonnet-5-5-20261103", 4000)


async def test_an_answer_is_not_lost_when_it_cannot_be_written_down(
    app_db: Database, admin_db: Database, settings: Settings
) -> None:
    nowhere = Trace(uuid4(), None, None, "work", "Do the work", "action")  # no such company: the row is refused
    router = router_with(app_db, settings, Scripted(says("ok")))

    reply = await router.complete(CLAUDE, Tier.STANDARD, ASK, nowhere)
    await router.settle(nowhere)

    assert reply.text == "ok"
    assert await calls(admin_db) == []


# What a step used


async def test_a_step_is_one_action_however_many_calls_it_took(
    demo: Member, app_db: Database, admin_db: Database, settings: Settings
) -> None:
    router = router_with(app_db, settings, Scripted(says("ok", spent=Spent(1000, 200, cache_write=4000))))
    filed, idle = trace(demo), trace(demo)
    async with admin_db.session() as session:
        before = int(await session.scalar(sa.select(sa.func.count()).select_from(UsageRecord)) or 0)

    await router.complete(CLAUDE, Tier.STANDARD, ASK, filed)
    await router.complete(CLAUDE, Tier.STANDARD, ASK, filed)
    await router.settle(filed)
    await router.settle(idle)  # a step that called no model used nothing

    async with admin_db.session() as session:
        rows = (await session.scalars(sa.select(UsageRecord).order_by(UsageRecord.at.desc()))).all()
    assert len(rows) == before + 1
    used = rows[0]
    assert (used.step, used.actions, used.tokens_in, used.tokens_out) == ("Do the work", 1, 10_000, 400)
    # Each call: $0.002 in, $0.002 out, $0.01 to write the cache. Twice, at 90 rupees a dollar, in paise.
    assert filed.cost_micros == 28_000
    assert used.cost_minor == 252


# Clients


async def test_a_client_is_made_once_for_a_key_and_closed_at_the_end(
    demo: Member, app_db: Database, settings: Settings, monkeypatch: pytest.MonkeyPatch
) -> None:
    made: list[tuple[ModelProvider, str, float, Scripted]] = []
    where: list[str | None] = []

    def make(provider: ModelProvider, key: str, *, timeout: float, base_url: str | None = None) -> ChatModel:
        model = Scripted(says("ok"))
        made.append((provider, key, timeout, model))
        where.append(base_url)
        return model

    monkeypatch.setattr(routing, "MAX_CLIENTS", 2)
    gateway = settings.model_copy(update={"ai_base_urls": {"openai": "https://gateway.internal/openai"}})
    router = ModelRouter(app_db, gateway, make=make, sleep=Naps())
    other = Access(ModelProvider.CLAUDE, "sk-a-company-key", KeySource.COMPANY)
    openai = Access(ModelProvider.OPENAI, "sk-openai", KeySource.PLATFORM)

    for access in (CLAUDE, CLAUDE, other, CLAUDE, openai):
        await router.complete(access, Tier.FAST, ASK, trace(demo))

    assert [(provider, key, timeout) for provider, key, timeout, _ in made] == [
        (ModelProvider.CLAUDE, "sk-the-platform-key", 120),
        (ModelProvider.CLAUDE, "sk-a-company-key", 120),
        (ModelProvider.OPENAI, "sk-openai", 120),
    ]
    assert where == [None, None, "https://gateway.internal/openai"]  # a deployment's gateway, where it names one
    assert [model.closed for *_, model in made] == [False, True, False]  # room was made: the one unused for longest
    await router.close()
    assert [model.closed for *_, model in made] == [True, True, True]


async def test_a_worker_makes_only_so_many_calls_at_once(demo: Member, app_db: Database, settings: Settings) -> None:
    class Slow:
        now = most = 0

        async def complete(self, request: ChatRequest, hear: Hear | None = None) -> ChatReply:
            self.now += 1
            self.most = max(self.most, self.now)
            await asyncio.sleep(0.02)
            self.now -= 1
            return says("ok", model=request.model)

        async def close(self) -> None: ...

    model = Slow()
    router = router_with(app_db, settings.model_copy(update={"ai_max_concurrent": 2}), model)

    await asyncio.gather(*(router.complete(CLAUDE, Tier.FAST, ASK, trace(demo)) for _ in range(6)))

    assert model.most == 2


async def test_the_router_finds_the_key_itself(demo: Member, app_db: Database, settings: Settings) -> None:
    keyed = router_with(app_db, with_keys(settings), Scripted(says("ok")))

    assert await keyed.access(demo.company_id, ModelProvider.CLAUDE) == Access(
        ModelProvider.CLAUDE, "test-anthropic_api_key", KeySource.PLATFORM
    )
