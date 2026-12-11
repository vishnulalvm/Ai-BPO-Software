"""Calls a model for a step: finds the key, tries again when the provider is busy, falls back to a second
model, and writes every call down.

The provider SDKs' own retries are off. One policy here covers all three providers, and each try is a row
in ``model_calls``, so what a step cost can be added up from that table alone.
"""

import asyncio
import dataclasses
import random
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any, Protocol
from uuid import UUID

import structlog
from sqlalchemy.dialects.postgresql import insert

from opsdesk_api.core.config import Settings
from opsdesk_api.core.db import Database, utcnow
from opsdesk_api.core.secrets import Vault
from opsdesk_api.modules.agents.enums import ModelProvider
from opsdesk_api.modules.ai.access import Access, NoAccess, OverLimit, access_to
from opsdesk_api.modules.ai.enums import CallStatus, KeySource
from opsdesk_api.modules.ai.models import ModelCall
from opsdesk_api.modules.usage.enums import UsageKind
from opsdesk_api.modules.usage.limits import standing_of, stop_reason, tell
from opsdesk_api.modules.usage.models import UsageRecord

from .chat import (
    BusyError,
    ChatModel,
    ChatReply,
    ChatRequest,
    Listener,
    ModelError,
    ModelUnavailableError,
    RefusedError,
    Turn,
)
from .providers import make_model
from .registry import Registry, Spent, Tier

log = structlog.get_logger("opsdesk.ai")

MAX_WAIT = 30.0  # seconds between two tries, at most
MAX_CLIENTS = 32
STATUS = {"refused": CallStatus.REFUSED, "length": CallStatus.CUT}
# A single text in a call record is cut here. The model was sent all of it.
CLIP = 20_000


class MakeModel(Protocol):
    def __call__(
        self, provider: ModelProvider, key: str, *, timeout: float, base_url: str | None = None
    ) -> ChatModel: ...


@dataclass
class Trace:
    """What a step's model calls are filed under, and what they have used so far."""

    company_id: UUID
    task_id: UUID | None
    agent_id: UUID | None
    # The workflow step, and what it is called in the task's list of steps.
    step: str | None
    label: str
    purpose: str
    # What names this doing of the step, when the engine may do it again after a crash: the second try
    # then adds to the same usage record instead of counting a second action.
    key: str | None = None
    calls: int = 0
    spent: Spent = field(default_factory=Spent)
    cost_micros: int = 0
    # Whose account the calls were made on, and the model that answered last.
    provider: ModelProvider | None = None
    source: KeySource | None = None
    model: str | None = None
    # How often the step used each connection: {"gmail": 3}.
    tools: dict[str, int] = field(default_factory=dict)
    # The notes of the company's knowledge that were in the prompt (their ids).
    notes: list[str] = field(default_factory=list)


def _clip(text: str) -> str:
    return text if len(text) <= CLIP else f"{text[:CLIP]}… [{len(text) - CLIP} more characters]"


def _turn(turn: Turn) -> dict[str, Any]:
    out: dict[str, Any] = {"role": turn.role}
    if turn.text:
        out["text"] = _clip(turn.text)
    if turn.files:
        # What was shown, not the bytes themselves.
        out["files"] = [{"name": file.name, "type": file.media_type, "bytes": len(file.data)} for file in turn.files]
    if turn.calls:
        out["calls"] = [{"id": call.id, "name": call.name, "args": call.args} for call in turn.calls]
    if turn.results:
        out["results"] = [
            {"id": result.call.id, "text": _clip(result.text), "failed": result.failed} for result in turn.results
        ]
    return out


class ModelRouter:
    def __init__(
        self,
        db: Database,
        settings: Settings,
        *,
        make: MakeModel = make_model,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self.db = db
        self.settings = settings
        self.registry = Registry(settings.ai_models)
        self.vault = Vault.from_settings(settings)
        self._make = make
        self._sleep = sleep
        self._models: dict[tuple[ModelProvider, str], ChatModel] = {}
        self._slots = asyncio.Semaphore(settings.ai_max_concurrent)
        # One company's share of those calls, so a company with a hundred tasks does not hold up the rest.
        self._shares: dict[UUID, asyncio.Semaphore] = {}

    def _share(self, company_id: UUID) -> asyncio.Semaphore:
        share = self._shares.get(company_id)
        if share is None:
            share = self._shares[company_id] = asyncio.Semaphore(
                min(self.settings.ai_company_concurrent, self.settings.ai_max_concurrent)
            )
        return share

    async def access(self, company_id: UUID, provider: ModelProvider) -> Access | NoAccess:
        """The key to call the provider with, or why the company's agents cannot call it now."""
        async with self.db.acting_for(company_id) as session:
            standing = await standing_of(session, company_id)
            if standing is not None and standing.stopped:
                return OverLimit(stop_reason(standing))
            return await access_to(session, company_id, provider, settings=self.settings, vault=self.vault)

    async def _model(self, access: Access) -> ChatModel:
        """The client for this key. Kept between calls: making one opens connections."""
        name = (access.provider, access.key)
        model = self._models.pop(name, None)
        if model is None:
            model = self._make(
                access.provider,
                access.key,
                timeout=self.settings.ai_timeout_seconds,
                base_url=self.settings.ai_base_urls.get(access.provider.value),
            )
            while len(self._models) >= MAX_CLIENTS:
                await self._models.pop(next(iter(self._models))).close()  # the one unused for longest
        self._models[name] = model
        return model

    async def close(self) -> None:
        for model in self._models.values():
            await model.close()
        self._models.clear()

    async def complete(
        self, access: Access, tier: Tier, request: ChatRequest, trace: Trace, hear: Listener | None = None
    ) -> ChatReply:
        """The model's reply. Raises ``ModelError`` when no model gave one.

        A busy provider is tried again, then the tier's second model. A model the account cannot use, or one
        that declines, goes straight to the second model. A rejected key or request ends it at once: the
        same call would get the same answer.

        ``hear`` follows the answer while it is written. A try that fails after it began to answer is
        followed by ``hear.restart()``: what was heard from it does not count.
        """
        chat = await self._model(access)
        last: ModelError = ModelUnavailableError(access.provider, "no model is set for this kind of work")
        for model in self.registry.candidates(access.provider, tier):
            asked = dataclasses.replace(request, model=model)
            for attempt in range(1, self.settings.ai_attempts + 1):
                started = time.monotonic()
                try:
                    async with self._share(trace.company_id), self._slots:
                        reply = await (chat.complete(asked, hear.piece) if hear else chat.complete(asked))
                except ModelError as error:
                    if hear:
                        hear.restart()
                    await self._record(trace, access, asked, started, error=error)
                    last = error
                    if isinstance(error, BusyError) and attempt < self.settings.ai_attempts:
                        await self._sleep(self._wait(attempt, error))
                        continue
                    if isinstance(error, BusyError | ModelUnavailableError):
                        break
                    raise
                await self._record(trace, access, asked, started, reply=reply)
                if reply.stop != "refused":
                    return reply
                if hear:
                    hear.restart()
                last = RefusedError(access.provider, reply.text or "the model declined to answer")
                break
        raise last

    @staticmethod
    def _wait(attempt: int, error: BusyError) -> float:
        wait = error.retry_after if error.retry_after is not None else 2.0**attempt
        # Workers that were refused together should not come back together.
        return min(wait, MAX_WAIT) + random.uniform(0, 1)  # noqa: S311 (spreads retries; not a secret)

    async def _record(
        self,
        trace: Trace,
        access: Access,
        asked: ChatRequest,
        started: float,
        *,
        reply: ChatReply | None = None,
        error: ModelError | None = None,
    ) -> None:
        spent = reply.spent if reply else Spent()
        model = (reply.model if reply else "") or asked.model
        now = utcnow()
        cost = self.registry.cost_micros(model, spent, now)
        if cost is None:
            cost = self.registry.cost_micros(asked.model, spent, now)
        if reply is not None and cost is None:
            log.warning("model_has_no_price", model=model)
        trace.calls += 1
        trace.spent += spent
        trace.cost_micros += cost or 0
        trace.provider, trace.source = access.provider, access.source
        if reply is not None or trace.model is None:
            trace.model = model
        row = ModelCall(
            company_id=trace.company_id,
            agent_id=trace.agent_id,
            task_id=trace.task_id,
            step=trace.step,
            purpose=trace.purpose,
            provider=access.provider,
            model=model,
            key_source=access.source,
            status=STATUS.get(reply.stop, CallStatus.OK) if reply else CallStatus.ERROR,
            error=f"{type(error).__name__}: {error}"[:2000] if error else None,
            tokens_in=spent.tokens_in,
            cache_read=spent.cache_read,
            cache_write=spent.cache_write,
            tokens_out=spent.tokens_out,
            cost_micros=cost if reply else None,
            latency_ms=round((time.monotonic() - started) * 1000),
            request={
                "system": _clip(asked.system),
                "turns": [_turn(turn) for turn in asked.turns],
                "tools": [tool.name for tool in asked.tools],
                "answer": asked.answer_name if asked.answer else None,
                "effort": asked.effort,
            },
            response=_turn(reply.turn()) | {"stop": reply.stop} if reply else None,
            request_id=reply.request_id if reply else None,
            at=now,
        )
        try:
            async with self.db.acting_for(trace.company_id) as session:
                session.add(row)
        except Exception:
            # The model's answer is worth more than its record: the step goes on.
            log.exception("model_call_not_recorded", task_id=str(trace.task_id), model=model)

    async def settle(self, trace: Trace) -> None:
        """The step is over: add what it used to the company's usage. One action, however many calls it
        took and however often the engine had to begin it again. Never raises: the step's answer is worth
        more than its record, and the calls themselves are in ``model_calls``."""
        if trace.calls == 0:
            return
        values = {
            "company_id": trace.company_id,
            "kind": UsageKind.CHAT if trace.purpose == "chat" else UsageKind.STEP,
            "agent_id": trace.agent_id,
            "task_id": trace.task_id,
            "step": trace.label,
            "key": trace.key,
            "actions": 1,
            "provider": trace.provider,
            "model": trace.model,
            "key_source": trace.source,
            "calls": trace.calls,
            "tokens_in": trace.spent.all_in,
            "tokens_out": trace.spent.tokens_out,
            # Millionths of a dollar to paise: divide by a million, times the rate, times a hundred.
            "cost_minor": round(trace.cost_micros * self.settings.ai_usd_inr / 10_000),
            "tool_calls": dict(trace.tools),
            "note_ids": list(trace.notes),
            "at": utcnow(),
        }
        try:
            async with self.db.acting_for(trace.company_id) as session:
                # The records are only ever added to. A doing that is already counted (the engine began the
                # step again) gets a second row for what the new try used, which counts no action.
                counted = insert(UsageRecord).values(values).on_conflict_do_nothing().returning(UsageRecord.id)
                if await session.scalar(counted) is None:
                    await session.execute(insert(UsageRecord).values(values | {"key": None, "actions": 0}))
                # In the same transaction as the record that passed the mark.
                await tell(session, trace.company_id)
        except Exception:
            log.exception("usage_not_recorded", task_id=str(trace.task_id), step=trace.label)
