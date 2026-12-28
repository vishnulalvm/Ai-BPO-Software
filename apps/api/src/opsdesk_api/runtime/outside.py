"""What a task has put outside Opsdesk, and how doing the work again corrects it instead of adding to it.

Rows in a sheet, a voucher in the books, a file in a shared folder: each is one ``outside_writes`` row, a
``Put``, and has a name within its task: W1, W2 and so on. A step that is done again finds what is there:

- Exactly the same thing: it is there already, and nothing is done.
- Something else, while an earlier doing left things of its kind: the tool does nothing and lists them. The
  agent then says which one it corrects (``replaces``: "W1"), and that one is changed where it stands, or
  that this is a further one ("new"). A further one after a task was run again waits for a person, also for
  an agent that works on its own: a second voucher must be somebody's decision.

What Opsdesk corrects it first looks at. What a person changed since is theirs and is left alone.

A put is written down before it is made (``unsure``), so one whose answer never came is looked for before
anything is put there again. Nothing is ever taken back by itself: not when a task fails, and not when it
is cancelled. ``take_back`` does it, after a person's yes.

"Earlier" is meant within the *family* of the task: a lead that is asked again gives out new parts, and
those find what the parts before them left. The tools that use this: ``books``, ``office``, ``grids`` (rows,
for ``sheets`` and ``workbooks``). A call of an MCP server's tool (``servers``) is written down here too, but
what it did there is not known: nothing corrects it or takes it back.
"""

import hashlib
import json
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID

import sqlalchemy as sa
from pydantic import Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from opsdesk_api.core.db import utcnow
from opsdesk_api.core.ids import uuid7
from opsdesk_api.modules.approvals.enums import ActionKind
from opsdesk_api.modules.approvals.rules import Risk
from opsdesk_api.modules.files.models import Attachment, File
from opsdesk_api.modules.integrations.enums import WriteKind
from opsdesk_api.modules.integrations.models import OutsideWrite
from opsdesk_api.modules.tasks.enums import EventTone
from opsdesk_api.modules.tasks.models import Task, TaskEvent, pass_start
from opsdesk_api.modules.tasks.repository import files_built_on

from .guard import MATERIAL, fenced
from .tools import Args, Plan, Reach, Tool

FURTHER = "new"
# How deep a task is split into parts, with room to spare.
GENERATIONS = 4
LISTED = 20

REPLACES = (
    "What this corrects. Empty the first time. When this task put something like it there before, Opsdesk names it "
    "W1, W2 and so on: give that name to have it corrected where it stands, or the word new when this is a "
    "further one beside it."
)


def digest_of(*what: Any) -> str:
    return hashlib.sha256(json.dumps(what, ensure_ascii=False).encode()).hexdigest()


@dataclass(frozen=True)
class Put:
    """Something the task, or one of its family, put outside Opsdesk and that still stands."""

    id: UUID
    name: str
    kind: WriteKind | None
    node_id: str
    key: str
    # In words: "Purchase voucher 12 of 2026-12-01 for ₹1,050.00 in Tally (Northstar)".
    summary: str
    # What it holds and where to find it again, in the words of the tool that put it. Empty on what was put
    # there before Opsdesk kept this.
    place: Mapping[str, Any]
    # Whether an earlier doing of the work left it, so that this doing must say what becomes of it.
    earlier: bool
    # Whether that was before the task was last run again (and not only before a retry).
    past: bool

    @property
    def unsure(self) -> bool:
        """Whether the answer never came: it may be there or not."""
        return bool(self.place.get("unsure"))


type Place = Mapping[str, Any]


# Reading


async def family_of(session: AsyncSession, company_id: UUID, task_id: UUID) -> list[Task]:
    """The task, those it is a part of, and all their parts, with their handoffs. Nearly always one task."""
    top = task_id
    for _ in range(GENERATIONS):
        above = await session.scalar(sa.select(Task.parent_id).where(Task.company_id == company_id, Task.id == top))
        if above is None:
            break
        top = above
    found: dict[UUID, Task] = {}
    ids = [top]
    for depth in range(GENERATIONS):
        of = Task.id.in_(ids) if depth == 0 else Task.parent_id.in_(ids)
        query = sa.select(Task).where(Task.company_id == company_id, of).options(selectinload(Task.handoffs))
        rows = [task for task in (await session.scalars(query)).all() if task.id not in found]
        if not rows:
            break
        found |= {task.id: task for task in rows}
        ids = [task.id for task in rows]
    return list(found.values())


def left_behind(family: Sequence[Task], me: UUID) -> set[UUID]:
    """The tasks of the family whose work was asked for anew: parts given out before a task above them began
    its present pass. The new parts do that work now."""
    known = {task.id: task for task in family}
    old: set[UUID] = set()
    for task in family:
        part = task
        while part.parent_id in known:
            above = known[part.parent_id]
            _, began = pass_start(above.handoffs)
            if began is not None and part.created_at < began:
                old.add(task.id)
                break
            part = above
    # A part that is itself of the past and is run again by a person goes on with its own work only.
    return set() if me in old else old


async def puts(reach: Reach) -> list[Put]:
    """What stands outside from this task and its family, oldest first."""
    assert reach.task_id is not None
    async with reach.db.acting_for(reach.company_id) as session:
        family = await family_of(session, reach.company_id, reach.task_id)
        rows = (
            await session.scalars(
                sa.select(OutsideWrite)
                .where(
                    OutsideWrite.company_id == reach.company_id,
                    OutsideWrite.task_id.in_([task.id for task in family]),
                )
                .order_by(OutsideWrite.created_at, OutsideWrite.id)
            )
        ).all()
    tasks = {task.id: task for task in family}
    old = left_behind(family, reach.task_id)
    found = []
    for number, row in enumerate(rows, start=1):
        if row.gone_at is not None:
            continue
        task = tasks[row.task_id]
        past = row.task_id in old or row.round < pass_start(task.handoffs)[0]
        retried = (
            row.task_id == reach.task_id
            and row.round == task.round
            and row.node_id == (reach.step or "")
            and row.doing != reach.doing
        )
        found.append(
            Put(
                id=row.id,
                name=f"W{number}",
                kind=row.kind,
                node_id=row.node_id if row.task_id == reach.task_id else "",
                key=row.key,
                summary=row.summary,
                place=row.place or {},
                earlier=past or retried,
                past=past,
            )
        )
    return found


async def times_used(reach: Reach, key: str) -> int:
    """How often something was put outside under this key for the office computer, whatever became of it. The
    computer does the work of one key once, so what is done anew needs another."""
    async with reach.db.acting_for(reach.company_id) as session:
        used = await session.scalar(
            sa.select(sa.func.count())
            .select_from(OutsideWrite)
            .where(
                OutsideWrite.company_id == reach.company_id,
                OutsideWrite.task_id == reach.task_id,
                OutsideWrite.place["first"].astext.startswith(key, autoescape=True),
            )
        )
        return used or 0


# Writing down


async def begin(reach: Reach, kind: WriteKind, key: str, summary: str, place: Place) -> Put:
    """Write down what is about to be put outside. ``settle`` says that it is there, ``undone`` that it is not."""
    assert reach.task_id is not None
    async with reach.db.acting_for(reach.company_id) as session:
        row = OutsideWrite(
            id=uuid7(),
            company_id=reach.company_id,
            task_id=reach.task_id,
            node_id=reach.step or "",
            round=await _round(session, reach),
            doing=reach.doing,
            key=key,
            summary=summary,
            kind=kind,
            place={**place, "unsure": True},
        )
        session.add(row)
        await session.flush()
        put_id = row.id
    return next(put for put in await puts(reach) if put.id == put_id)


async def settle(
    reach: Reach,
    put: Put,
    *,
    key: str | None = None,
    summary: str | None = None,
    place: Place | None = None,
    line: str | None = None,
    tone: EventTone = EventTone.INFO,
) -> None:
    """What is outside now, written down as this doing of this step's own. ``line``: what the task's log says."""
    assert reach.task_id is not None
    values: dict[str, Any] = {"task_id": reach.task_id, "node_id": reach.step or "", "doing": reach.doing}
    async with reach.db.acting_for(reach.company_id) as session:
        values["round"] = await _round(session, reach)
        if key is not None:
            values["key"] = key
        if summary is not None:
            values["summary"] = summary
        if place is not None:
            values["place"] = {name: value for name, value in place.items() if name != "unsure"}
        await session.execute(sa.update(OutsideWrite).where(_row(reach, put)).values(**values))
        _log(session, reach, line, tone)


async def change_place(reach: Reach, put: Put, place: Place) -> None:
    """Keep something about a put while it is being corrected, so that a doing that is cut off is understood."""
    async with reach.db.acting_for(reach.company_id) as session:
        await session.execute(sa.update(OutsideWrite).where(_row(reach, put)).values(place=dict(place)))


async def undone(reach: Reach, put: Put) -> None:
    """It was never put there: the other side said no."""
    async with reach.db.acting_for(reach.company_id) as session:
        await session.execute(sa.delete(OutsideWrite).where(_row(reach, put)))


async def gone(reach: Reach, put: Put, line: str | None = None) -> None:
    """It is not there any more. Its name is not given again."""
    async with reach.db.acting_for(reach.company_id) as session:
        await session.execute(sa.update(OutsideWrite).where(_row(reach, put)).values(gone_at=utcnow()))
        _log(session, reach, line, EventTone.INFO)


async def log_line(reach: Reach, line: str) -> None:
    async with reach.db.acting_for(reach.company_id) as session:
        _log(session, reach, line, EventTone.INFO)


def _row(reach: Reach, put: Put) -> sa.ColumnElement[bool]:
    return sa.and_(OutsideWrite.company_id == reach.company_id, OutsideWrite.id == put.id)


async def _round(session: AsyncSession, reach: Reach) -> int:
    query = sa.select(Task).where(Task.company_id == reach.company_id, Task.id == reach.task_id)
    task = await session.scalar(query.options(selectinload(Task.handoffs)))
    return task.round if task else 1


def _log(session: AsyncSession, reach: Reach, line: str | None, tone: EventTone) -> None:
    if line is not None:
        assert reach.task_id is not None
        session.add(TaskEvent(company_id=reach.company_id, task_id=reach.task_id, at=utcnow(), message=line, tone=tone))


# Deciding


@dataclass(frozen=True)
class Placing:
    """What a call comes down to, given what is there already.

    ``add``: nothing like it is there. ``again``: it was tried, and its answer never came. ``there``: it is
    there as it should be. ``correct``: ``put`` becomes this. ``further``: one more beside what is there.
    """

    how: Literal["add", "again", "there", "correct", "further"]
    put: Put | None = None
    # Why a person must say yes to this one, whatever the agent's setting and the company's rules say.
    because: tuple[str, ...] = ()
    # With ``there``: the one the call wanted to correct, when that is another one that still stands.
    beside: Put | None = None

    @property
    def still(self) -> str:
        """What the agent is told about that other one."""
        if self.beside is None:
            return ""
        return (
            f" {self.beside.name} ({self.beside.summary}) still stands beside it. If it should not be there, take it "
            "back with take_back."
        )


# Looks for a put whose answer never came: what is known of it now, or None when it is not there.
Look = Callable[[Put], Awaitable[Place | None]]


async def placing(
    reach: Reach,
    kind: WriteKind,
    key: str,
    replaces: str,
    *,
    look: Look,
    alike: Callable[[Put], bool] = lambda _: False,
    # Whether the same call can be made again safely when its answer never came (it carries a key).
    repeats: bool = False,
) -> Placing | str:
    """What a call that puts something outside comes down to. Text: it is not done, and what the agent reads."""
    named = replaces.strip("“”\"'., ").casefold()
    standing = [put for put in await puts(reach) if put.kind in (kind, None)]
    same = [put for put in standing if put.key == key and (put.earlier or put.node_id == (reach.step or ""))]
    if repeats and (tried := next((put for put in same if put.unsure), None)):
        return Placing("again", tried)
    doubted = {put.id for put in standing if put.unsure}
    for put in [put for put in standing if put.unsure]:
        found = await look(put)
        if found is None:
            await gone(reach, put)
        else:
            await change_place(reach, put, {name: value for name, value in found.items() if name != "unsure"})
    if doubted:
        standing = [put for put in await puts(reach) if put.kind in (kind, None)]
        same = [put for put in standing if put.key == key and (put.earlier or put.node_id == (reach.step or ""))]
    if same:
        # This step's own first: a row that becomes this step's must not meet one that is.
        put = min(same, key=lambda put: put.node_id != (reach.step or ""))
        if put.earlier:
            await settle(reach, put)
        other = next((one for one in standing if one.name.casefold() == named and one.id != put.id), None)
        return Placing("there", put, beside=other)
    before = [put for put in standing if put.earlier or put.id in doubted]
    if not named:
        return Placing("add") if not before else refused(before)
    if named == FURTHER:
        reasons = []
        if past := [put for put in before if put.past]:
            reasons.append(f"This task did this before, and it is still there: {listed_short(past)}. {ONE_MORE}")
        elif like := [put for put in before if alike(put)]:
            reasons.append(f"It looks like what this step did before: {listed_short(like)}. {ONE_MORE}")
        return Placing("further", because=tuple(reasons)) if reasons else Placing("add")
    chosen = next((put for put in standing if put.name.casefold() == named), None)
    if chosen is None:
        there = f"What it did put there:\n{listed(standing)}" if standing else "Leave replaces empty."
        return f"Not done. This task has put nothing of this kind outside that is called {replaces!r}. {there}"
    if chosen.kind is None or not chosen.place:
        return (
            f"Not done. {chosen.name} ({chosen.summary}) was put there before Opsdesk kept where things are, so it "
            "cannot correct it. Say in your answer what is wrong with it and what it should be: a person corrects it."
        )
    return Placing("correct", chosen)


ONE_MORE = "The agent says this is a further one beside it."


def refused(before: Sequence[Put]) -> str:
    return (
        "Not done: this work was done before, and what it put outside Opsdesk is still there:\n"
        f"{listed(before)}\n"
        "Nothing is put there twice. If this corrects one of them, call the tool again with replaces set to its "
        "name, and it is changed where it stands. If what is there is right, leave it and say so in your answer. "
        "Only if this is a further one beside it, call the tool again with replaces set to new."
    )


def listed(found: Sequence[Put]) -> str:
    lines = [f"- {put.name}: {put.summary}{_holds(put)}" for put in found[:LISTED]]
    if len(found) > LISTED:
        lines.append(f"- and {len(found) - LISTED} more")
    return "\n".join(lines)


def listed_short(found: Sequence[Put]) -> str:
    return "; ".join(put.summary for put in found[:3]) + (f" and {len(found) - 3} more" if len(found) > 3 else "")


def _holds(put: Put) -> str:
    if put.kind is WriteKind.CALL:
        if put.unsure:
            return " (no answer came, so it may have been done: Opsdesk does not make this call again by itself)"
        return f". It answered: {put.place.get('answer')}"
    if put.unsure:
        return " (not known whether it arrived: Opsdesk looks before it puts anything there again)"
    lines = [str(line) for line in put.place.get("lines") or []]
    return f". It holds: {' / '.join(lines)}" if lines else ""


CALLS = (
    " What says it was done with a tool “on” a system is different: Opsdesk cannot correct it, and those tools have no "
    "replaces. Look there how it is now, and where it must be otherwise use that system's own tool to change it."
)


async def outside_block(reach: Reach) -> str:
    """What the agent is told at the start of a step about what the task put outside before. Empty: nothing."""
    found = await puts(reach)
    if not found:
        return ""
    return (
        "What this task already put outside Opsdesk, each with its name. It is there now. Where it is right, "
        "leave it. Where this step makes it otherwise, correct it: call the same tool with replaces set to its "
        "name. Never put the same thing there a second time."
        + (CALLS if any(put.kind is WriteKind.CALL for put in found) else "")
        + "\n"
        + fenced(MATERIAL, listed(found))
    )


# Taking back

# Takes one put away. Text: what the agent reads, "Not done" first when it was not.
Undo = Callable[[Reach, Put, str], Awaitable[str]]
NEEDS_A_YES = "Taking back what is outside Opsdesk always waits for a person."


class TakeBack(Args):
    name: str = Field(description="What to take back, by its name: W1.")
    reason: str = Field(description="Why, in one short sentence a person reads.")


def take_back_tool(undo: Mapping[str, Undo]) -> Tool:
    """``undo``: by the ``app`` of a put's place, how it is taken back there."""

    async def plan(reach: Reach, args: TakeBack) -> Plan | str:
        standing = await puts(reach)
        put = next((put for put in standing if put.name.casefold() == args.name.strip("“”\"'., ").casefold()), None)
        if put is None:
            there = f"What it did put there:\n{listed(standing)}" if standing else "It has put nothing there."
            return f"Not done. This task has put nothing outside that is called {args.name!r}. {there}"
        if put.kind is WriteKind.CELLS:
            return (
                f"Not done. {put.name} changed cells that held something before. Write what they should hold with "
                f"the tool that changes cells: {put.summary}{_holds(put)}"
            )
        how = undo.get(str(put.place.get("app")))
        if how is None or put.unsure:
            return f"Not done. Opsdesk cannot take back {put.name} ({put.summary}). Say so: a person has to do it."
        amount = put.place.get("amount_minor")
        parties = put.place.get("parties") or ()
        risk = Risk(
            ActionKind(put.place.get("action") or ActionKind.OTHER),
            f"Take back: {put.summary}",
            int(amount) if amount else None,
            tuple(str(party) for party in parties),
            exact=True,
        )
        return Plan(
            lambda: how(reach, put, args.reason),
            risk,
            because=(NEEDS_A_YES,),
            also=(f"Why: {args.reason}",) if args.reason else (),
        )

    return Tool(
        "take_back",
        "Take away something this task put outside Opsdesk that should not be there at all: rows it added, a file "
        "it saved, or a voucher it posted (a voucher is cancelled in Tally). Name it W1, W2 as it is listed. To "
        "put something right, do not take it back: correct it with the tool that put it there. A person is always "
        "asked first.",
        TakeBack,
        plan=plan,
        changes_things=True,
        did=lambda said: said.startswith("Taken back"),
        doing=lambda args: f"Taking back {args.name}",
    )


# Files that agents created in Opsdesk


async def files_from_before(session: AsyncSession, company_id: UUID, task_id: UUID) -> list[File]:
    """The files agents created for this work in an earlier pass, oldest first: on the task, or on the parts
    that did it then."""
    family = await family_of(session, company_id, task_id)
    old = left_behind(family, task_id)
    given = {file.id for file in await files_built_on(session, task_id)}  # others' work, not to be replaced
    mine = next((task for task in family if task.id == task_id), None)
    began: datetime | None = pass_start(mine.handoffs)[1] if mine else None
    query = (
        sa.select(File, Attachment.task_id)
        .join(Attachment, Attachment.file_id == File.id)
        .where(File.company_id == company_id, File.made, Attachment.task_id.in_([*old, task_id]))
        .order_by(File.created_at)
    )
    found: dict[UUID, File] = {}
    for file, on in (await session.execute(query)).tuples():
        if on in old or (began is not None and file.created_at < began and file.id not in given):
            found.setdefault(file.id, file)
    return list(found.values())
