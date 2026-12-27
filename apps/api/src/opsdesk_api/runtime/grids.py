"""What the tools for Google Sheets and for Excel share: how much one call reads and writes, how rows are
shown to the model, and rows that are added once and corrected where they stand (``plan_rows``).

Rows a task added are found again by where they were put and by a digest of each row as it was shown then.
When they are not there any more as they were, the tab is searched for them (somebody put rows in above);
when they are nowhere, somebody changed them, and they are left alone.
"""

import hashlib
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import replace
from decimal import Decimal, InvalidOperation
from typing import Any, Protocol

from opsdesk_api.modules.approvals.enums import ActionKind
from opsdesk_api.modules.approvals.rules import Risk
from opsdesk_api.modules.integrations.a1 import Block
from opsdesk_api.modules.integrations.calls import ApiError
from opsdesk_api.modules.integrations.enums import WriteKind
from opsdesk_api.modules.integrations.service import ConnectionBusyError, NotConnectedError
from opsdesk_api.modules.integrations.sheets import Cell, as_cell

from .mail import careful, short
from .outside import Place, Put, Undo, begin, change_place, digest_of, gone, placing, puts, settle, undone
from .tools import Plan, Reach

# Rows of one read given to the model. A longer range is cut, and says how to read on.
READ_ROWS = 200
READ_CHARS = 20_000
CELL_CHARS = 500
# What one call may write.
WRITE_ROWS = 100
WRITE_COLUMNS = 50
WRITE_CELL_CHARS = 5000
# How far down a tab is searched for rows that are not where they were put.
SEARCH_ROWS = 5000

ROWS = (
    "Plain digits are written as a number (12400.50), everything else as text. Leave a cell empty with an empty text."
)


def problem_with(rows: Sequence[Sequence[str]]) -> str | None:
    if not rows or not any(any(cell for cell in row) for row in rows):
        return "Give at least one row with a value in it."
    if len(rows) > WRITE_ROWS:
        return f"One call writes at most {WRITE_ROWS} rows. Write the rest with another call."
    if any(len(row) > WRITE_COLUMNS for row in rows):
        return f"A row has at most {WRITE_COLUMNS} cells here."
    if any(len(cell) > WRITE_CELL_CHARS for row in rows for cell in row):
        return f"A cell holds at most {WRITE_CELL_CHARS} characters here."
    return None


def cells(rows: Sequence[Sequence[str]]) -> list[list[Cell]]:
    return [[as_cell(cell) for cell in row] for row in rows]


def numbered(rows: Sequence[Sequence[str]], first: int) -> list[str]:
    """Rows as lines for the model, "row number: cell | cell", as many as one answer holds."""
    lines: list[str] = []
    size = 0
    for number, row in enumerate(rows[:READ_ROWS], start=first):
        line = f"{number}: " + " | ".join(short(cell, CELL_CHARS) for cell in row)
        size += len(line) + 1
        if size > READ_CHARS:
            break
        lines.append(line)
    return lines


def did_it(said: str) -> bool:
    """Whether a tool that changes something says that it did. Its refusals begin with "Not done"."""
    return not said.lstrip().startswith(("Not done", "Not known"))


def count(rows: int) -> str:
    return f"{rows} row{'' if rows == 1 else 's'}"


# Rows that stay correctable


class Spot(Protocol):
    """Where rows go: a tab in Google Sheets, or a sheet in Excel, on its table or without one."""

    @property
    def app(self) -> str:
        """ "Google Sheets", "Excel"."""
        ...

    @property
    def named(self) -> str:
        """ "the tab “Bills”", for a person who is asked."""
        ...

    @property
    def words(self) -> str:
        """ "“Bills” of “Orders 2026”", for the log and for the agent."""
        ...

    @property
    def place(self) -> Place:
        """What finds this spot again. It has ``app`` in it."""
        ...

    async def add(self, rows: Sequence[Sequence[Cell]]) -> tuple[Block | None, str]:
        """Add rows at the end. Where they are now, and the same in words. None: it cannot be said."""
        ...

    async def shown(self, block: Block) -> list[list[str]]:
        """What a person sees in these cells, without what is empty at the end."""
        ...

    async def write(self, block: Block, rows: Sequence[Sequence[Cell]]) -> None:
        """Write over these cells. Every row is as wide as the block; an empty text empties a cell."""
        ...

    async def take(self, block: Block) -> int:
        """Take these rows out, or empty them where something else stands beside them. How many rows are
        fewer above what came after them."""
        ...

    async def whole(self) -> tuple[int, int, list[list[str]]]:
        """The first row and column that hold something, and the rows from there on, up to ``SEARCH_ROWS``."""
        ...


# The spot a place names, as it is now. None: it is not there any more.
SpotOf = Callable[[Place], Awaitable[Spot | None]]
CHANGED = (
    "is not there as this task left it: somebody changed, moved or deleted it since. Nothing was changed. Say in "
    "your answer what it should be, and that a person has to correct it."
)


def _sha(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def _trim(row: Sequence[object]) -> list[str]:
    out = [str(cell).strip() for cell in row]
    while out and not out[-1]:
        out.pop()
    return out


def seen(row: Sequence[object]) -> str:
    """A digest of a row as it is shown."""
    return _sha("\x1f".join(_trim(row)))


def loose(row: Sequence[object]) -> str:
    """A digest of a row whatever number format its cells have: 12400.5 and "12,400.50" are the same."""

    def plain(cell: str) -> str:
        try:
            number = Decimal(cell.replace(",", "").replace("₹", "").strip())
        except InvalidOperation:
            return cell.casefold()
        return f"{number.normalize():f}" if number.is_finite() else cell.casefold()

    return _sha("\x1f".join(plain(cell) for cell in _trim(row)))


def _padded(rows: Sequence[Sequence[str]], count: int) -> list[list[str]]:
    return [*(list(row) for row in rows[:count]), *([] for _ in range(count - len(rows)))]


def _lines(rows: Sequence[Sequence[object]]) -> list[str]:
    """A few of the rows, for a person and for the agent to know them by."""
    said = [short(" | ".join(str(cell) for cell in row), 160) for row in rows[:3]]
    return [*said, f"and {len(rows) - 3} more"] if len(rows) > 3 else said


def _blocks(place: Place) -> list[Block]:
    return [Block(*(int(number) for number in raw)) for raw in place.get("blocks") or []]


def _raw(block: Block) -> list[int]:
    return [block.column, block.row, block.columns, block.rows]


def _match(rows: list[list[str]], first_column: int, block: Block, marks: Sequence[str]) -> list[int]:
    """Where, counted from 0, the rows with these marks stand together in the block's columns."""
    left = block.column - first_column
    if left < 0 or not marks:
        return []
    found = [seen(row[left : left + block.columns]) for row in rows]
    return [at for at in range(len(found) - len(marks) + 1) if found[at : at + len(marks)] == list(marks)]


async def whereabouts(spot: Spot, place: Place) -> list[Block] | None:
    """Where the task's rows are now, while they still are what it left there. None: they are not."""
    shown, becoming = list(place.get("shown") or []), place.get("becoming")
    whole: tuple[int, int, list[list[str]]] | None = None
    found: list[Block] = []
    at = 0
    for block in _blocks(place):
        marks = shown[at : at + block.rows]
        # A correction that was cut off: some rows already hold what they were to become.
        next_ = list(becoming or [])[at : at + block.rows]
        rows = _padded(await spot.shown(block), block.rows)
        ours = [seen(row) == marks[i] or (i < len(next_) and loose(row) == next_[i]) for i, row in enumerate(rows)]
        if becoming is not None and not all(ours) and len(next_) < block.rows and all(ours[: len(next_)]):
            block = replace(block, rows=len(next_))  # its last rows were taken out before it was cut off
        elif not all(ours):
            whole = whole or await spot.whole()
            first_row, first_column, held = whole
            matches = _match(held, first_column, block, marks)
            if len(matches) != 1:
                return None
            block = replace(block, row=first_row + matches[0])
        at += len(marks)
        if block.rows:
            found.append(block)
    return found


async def _looked_for(spot: Spot, given: Sequence[str], width: int) -> Block | None:
    """Rows whose adding was never answered: the last place in the tab where they stand together."""
    first_row, first_column, rows = await spot.whole()
    widest = max((len(row) for row in rows), default=0)
    for left in range(max(widest - width, 0) + 1):
        found = [loose(row[left : left + width]) for row in rows]
        for at in range(len(found) - len(given), -1, -1):
            if found[at : at + len(given)] == list(given):
                return Block(first_column + left, first_row + at, width, len(given))
    return None


async def _marks(spot: Spot, blocks: Sequence[Block]) -> list[str]:
    return [seen(row) for block in blocks for row in _padded(await spot.shown(block), block.rows)]


def _width(rows: Sequence[Sequence[object]]) -> int:
    return max(len(row) for row in rows)


async def plan_rows(
    reach: Reach,
    spot: Spot,
    spot_of: SpotOf,
    rows: Sequence[Sequence[str]],
    replaces: str,
    *,
    key: str,
    agent: str,
) -> Plan | str:
    """What adding these rows comes down to: added, corrected where they stand, or there already."""
    values = cells(rows)
    given = [loose(row) for row in values]

    async def look(put: Put) -> Place | None:
        there = await spot_of(put.place)
        wanted = list(put.place.get("given") or [])
        block = await _looked_for(there, wanted, int(put.place.get("width") or 1)) if there and wanted else None
        if there is None or block is None:
            return None
        return {**put.place, "blocks": [_raw(block)], "shown": await _marks(there, [block])}

    def alike(put: Put) -> bool:
        return bool(set(given) & set(put.place.get("given") or []))

    found = await placing(reach, WriteKind.ROWS, key, replaces, look=look, alike=alike)
    if isinstance(found, str):
        return found
    put = found.put
    if found.how == "there" and put is not None:
        said = f"These rows are already in {spot.words} ({put.summary}): this task added them before. "
        return Plan(_say(f"{said}Nothing was added again.{found.still}"), None)
    many = count(len(values))
    if found.how == "correct" and put is not None:
        if put.place.get("app") != spot.app:
            return (
                f"Not done. {put.name} is in {put.place.get('app')}, not in {spot.app}. Take it back with take_back "
                "if it should not be there, and add these rows after that."
            )
        if not put.place.get("blocks"):
            return (
                f"Not done. Opsdesk cannot tell which rows {put.name} ({put.summary}) are now. A person corrects them."
            )
        old = list(put.place.get("given") or [])
        was, becomes = " / ".join(put.place.get("lines") or []), " / ".join(_lines(values))
        there = await spot_of(put.place)
        moves = there is None or not _same_spot(there.place, spot.place)
        risk = Risk(
            ActionKind.SHEET,
            f"Put {many} in {spot.named} in {spot.app}, in place of {count(len(old))} at {put.summary}"
            if moves
            else f"Correct {count(len(old))} in {spot.named} in {spot.app}: {put.summary}",
        )
        also = (f"There now: {was}", f"It becomes: {becomes}")
        if moves:
            return Plan(lambda: _move(reach, spot, there, put, values, key=key, agent=agent), risk, also=also)
        return Plan(lambda: _correct(reach, spot, put, values, key=key, agent=agent), risk, also=also)
    further = found.how == "further"
    risk = Risk(
        ActionKind.SHEET,
        f"Add {'another ' if further else ''}{many} to {spot.named} in {spot.app}",
        exact=further,
    )
    rows_told = (f"The rows: {' / '.join(_lines(values))}",) if further else ()
    return Plan(lambda: _add(reach, spot, values, key=key, agent=agent), risk, because=found.because, also=rows_told)


def _same_spot(one: Place, other: Place) -> bool:
    def named(place: Place) -> dict[str, str]:
        return {name: str(value).casefold() for name, value in place.items()}

    return named(one) == named(other)


def _say(text: str) -> Callable[[], Awaitable[str]]:
    async def say() -> str:
        return text

    return say


def _holding(spot: Spot, values: Sequence[Sequence[Cell]]) -> dict[str, Any]:
    """What is kept about rows, besides where they are."""
    return {
        **spot.place,
        "action": ActionKind.SHEET.value,
        "given": [loose(row) for row in values],
        "width": _width(values),
        "lines": _lines(values),
    }


async def _add(reach: Reach, spot: Spot, values: Sequence[Sequence[Cell]], *, key: str, agent: str) -> str:
    place = _holding(spot, values)
    put = await begin(reach, WriteKind.ROWS, key, spot.words, place)
    many = count(len(values))
    try:
        block, where = await spot.add(values)
    except (ApiError, NotConnectedError):
        await undone(reach, put)
        raise
    except ConnectionBusyError:
        return _not_known(spot)
    if block is not None:
        place |= {"blocks": [_raw(block)]}
    await settle(
        reach, put, summary=where, place=place, line=f"{agent} added {many} to {spot.words} in {spot.app} ({where})"
    )
    if block is not None:
        try:
            place |= {"shown": await _marks(spot, [block])}
        except (ApiError, ConnectionBusyError, NotConnectedError):
            place.pop("blocks")  # the rows are there; how they look is not known, so nothing corrects them blindly
        await change_place(reach, put, place)
    return f"Added {many} to {spot.words}: {where}. Its name is {put.name}."


def _not_known(spot: Spot) -> str:
    return (
        f"Not known: {spot.app} did not answer, so it is not known whether this was done. If you call the tool "
        "again, Opsdesk looks for it first and does nothing twice. If it goes on like this, end the step and say so."
    )


async def _correct(
    reach: Reach, spot: Spot, put: Put, values: Sequence[Sequence[Cell]], *, key: str, agent: str
) -> str:
    """Write the rows over those of ``put``: more rows go to the end, and rows too many are taken out."""
    held = await whereabouts(spot, put.place)
    if held is None:
        return f"Not done. {put.name} ({put.summary}) {CHANGED}"
    if adding := list(put.place.get("adding") or []):
        # A correction that was cut off while it put rows at the end: they are there, or not.
        late = await _looked_for(spot, adding, int(put.place.get("width") or 1))
        held += [late] if late is not None and late not in held else []
    room, width = sum(block.rows for block in held), _width(values)
    for block in held:
        if width > block.columns:
            beside = Block(block.column + block.columns, block.row, width - block.columns, block.rows)
            if any(_trim(row) for row in await spot.shown(beside)):
                return (
                    f"Not done. The new rows are wider than {put.name}, and the cells beside it hold something else. "
                    "Say in your answer that a person has to correct it."
                )
    place = {
        **put.place,
        "blocks": [_raw(block) for block in held],
        "shown": await _marks(spot, held),
        "becoming": [loose(row) for row in values],
    }
    try:
        if len(values) > room:
            rest = values[room:]
            await change_place(reach, put, {**put.place, "adding": [loose(row) for row in rest], "width": _width(rest)})
            more, _ = await spot.add(rest)
            if more is None:
                return f"Not known: Opsdesk cannot tell where the new rows went in {spot.words}. A person has to look."
            held.append(more)
            place |= {"blocks": [_raw(block) for block in held], "shown": await _marks(spot, held)}
        await change_place(reach, put, place)
        kept: list[Block] = []
        surplus: list[Block] = []
        left = [[*row, *([""] * (width - len(row)))] for row in values]
        for block in held:
            mine, left = left[: block.rows], left[block.rows :]
            wide = max(width, block.columns)
            if mine:
                now = Block(block.column, block.row, wide, len(mine))
                await spot.write(now, [[*row, *([""] * (wide - len(row)))] for row in mine])
                kept.append(now)
            if len(mine) < block.rows:
                surplus.append(Block(block.column, block.row + len(mine), block.columns, block.rows - len(mine)))
        for block in sorted(surplus, key=lambda block: -block.row):
            fewer = await spot.take(block)
            kept = [replace(one, row=one.row - fewer) if one.row > block.row else one for one in kept]
    except ConnectionBusyError:
        return _not_known(spot)
    where = " and ".join(block.address for block in kept)
    many = count(len(values))
    await settle(
        reach,
        put,
        key=key,
        summary=where,
        place={
            **_holding(spot, values),
            "blocks": [_raw(block) for block in kept],
            "shown": await _marks(spot, kept),
        },
        line=f"{agent} corrected {put.summary} in {spot.words} in {spot.app}: it holds {many} now ({where})",
    )
    return f"Corrected {put.name}: {spot.words} holds {many} there now ({where})."


async def _move(
    reach: Reach,
    spot: Spot,
    there: Spot | None,
    put: Put,
    values: Sequence[Sequence[Cell]],
    *,
    key: str,
    agent: str,
) -> str:
    """The rows belong elsewhere: they are added there, and then the old ones are taken out."""
    if there is not None and await whereabouts(there, put.place) is None:
        return f"Not done. {put.name} ({put.summary}) {CHANGED}"
    said = await _add(reach, spot, values, key=key, agent=agent)
    if there is None or not did_it(said):
        return said
    try:
        taken = await take_rows(reach, there, put, agent)
    except (ApiError, ConnectionBusyError, NotConnectedError):
        taken = f"{put.name} ({put.summary}) could not be taken out of {there.words}: take it back with take_back."
    return f"{said} {taken}"


async def take_rows(reach: Reach, spot: Spot, put: Put, agent: str) -> str:
    """Take a task's rows out of their tab again."""
    held = await whereabouts(spot, put.place)
    if held is None:
        return f"Not done. {put.name} ({put.summary}) {CHANGED}"
    for block in sorted(held, key=lambda block: -block.row):
        await spot.take(block)
    many = count(sum(block.rows for block in held))
    await gone(reach, put, f"{agent} took {many} out of {spot.words} in {spot.app} again ({put.summary})")
    return f"Taken back: {many} out of {spot.words} ({put.name})."


def undo_rows(app: str, spots: Callable[[Reach], SpotOf], agent: str) -> Undo:
    """How a task's rows are taken back in this app. ``spots``: what finds a spot again for a company."""

    async def take_back(reach: Reach, put: Put) -> str:
        spot = await spots(reach)(put.place)
        if spot is None or not put.place.get("blocks"):
            return f"Not done. {put.name} ({put.summary}) {CHANGED}"
        return await take_rows(reach, spot, put, agent)

    async def undo(reach: Reach, put: Put, _reason: str) -> str:
        return await careful(app, take_back)(reach, put)

    return undo


# Cells that were changed


async def keep_cells(
    reach: Reach,
    place: Place,
    where: str,
    before: Sequence[Sequence[str]],
    rows: Sequence[Sequence[str]],
    *,
    agent: str,
) -> None:
    """Remember what cells held before the task changed them, for whoever has to put it back. Written again,
    they keep what they held before the first time. ``place``: the app, and the sheet or workbook."""
    held = " / ".join(_lines(before)) if any(_trim(row) for row in before) else "nothing"
    line = f"{agent} changed {where} in {place['app']}"
    standing = [put for put in await puts(reach) if put.kind is WriteKind.CELLS and put.place.get("range") == where]
    same = next((put for put in standing if place.items() <= put.place.items()), None)
    if same is not None:
        now = {**same.place, "lines": [f"now {' / '.join(_lines(rows))}", *list(same.place.get("lines") or [])[1:]]}
        await settle(reach, same, place=now, line=line)
        return
    kept = {**place, "range": where, "lines": [f"now {' / '.join(_lines(rows))}", f"before this task: {held}"]}
    put = await begin(reach, WriteKind.CELLS, digest_of("cells", dict(place), where), where, kept)
    await settle(reach, put, place=kept, line=line)
