"""An agent's tools for the company's Google Sheets.

Three tools: read a range, add rows at the end of a tab, write values into cells. The two that write
change something outside Opsdesk (``changes_things``): the toolbox runs them only for an agent that works
on its own, or at a step a person has approved. They are offered in tasks only, where that approval and
the task's log exist.

A spreadsheet is named by its link or id: the connection opens the ones its account can open and lists
none. What a sheet holds is content, like a file.
"""

import hashlib
import json
from collections.abc import Awaitable, Callable, Sequence
from typing import Any

import sqlalchemy as sa
from pydantic import Field
from sqlalchemy.dialects.postgresql import insert

from opsdesk_api.core.db import utcnow
from opsdesk_api.core.ids import uuid7
from opsdesk_api.modules.integrations.calls import ApiError
from opsdesk_api.modules.integrations.models import OutsideWrite
from opsdesk_api.modules.integrations.sheets import Book, Cell, NotASheetError, Sheets, a1, as_cell, book_id
from opsdesk_api.modules.tasks.enums import EventTone
from opsdesk_api.modules.tasks.models import TaskEvent

from .mail import careful, short
from .tools import Args, Reach, Tool

# Rows of one read given to the model. A longer range is cut, and says how to read on.
READ_ROWS = 200
READ_CHARS = 20_000
CELL_CHARS = 500
# What one call may write.
WRITE_ROWS = 100
WRITE_COLUMNS = 50
WRITE_CELL_CHARS = 5000
LAST_COLUMN = "ZZ"

SPREADSHEET = "The spreadsheet's link (https://docs.google.com/spreadsheets/d/…) or its id."


class ReadSheet(Args):
    spreadsheet: str = Field(description=SPREADSHEET)
    range: str = Field(
        description="Which cells, in A1 notation with the tab's name, such as Orders!A1:F50. A tab's name "
        f"alone reads its first {READ_ROWS} rows. Empty: only the names and sizes of the spreadsheet's tabs."
    )


class AppendRows(Args):
    spreadsheet: str = Field(description=SPREADSHEET)
    tab: str = Field(description="The name of the tab to add to, as read_sheet lists it.")
    rows: list[list[str]] = Field(
        description="The rows to add, each a list of cells in the order of the tab's columns. Plain digits "
        "are written as a number (12400.50), everything else as text. Leave a cell empty with an empty text."
    )


class UpdateCells(Args):
    spreadsheet: str = Field(description=SPREADSHEET)
    range: str = Field(description="The cells to write, with the tab's name: Orders!E14, or Orders!B7:D7.")
    rows: list[list[str]] = Field(
        description="The values, row by row, from the range's first cell on. Plain digits are written as a "
        "number, everything else as text."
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


def tabs_of(book: Book) -> str:
    lines = [f"Spreadsheet “{book.title}” has {len(book.tabs)} tab{'' if len(book.tabs) == 1 else 's'}:"]
    lines += [f"- “{tab.title}” (a grid of {tab.rows} rows and {tab.columns} columns)" for tab in book.tabs]
    lines.append("Read one with read_sheet and its name as the range.")
    return "\n".join(lines)


def sheet_tools(sheets: Sheets, *, account: str | None, agent: str, in_task: bool) -> Sequence[Tool]:
    """The Google Sheets tools of one agent. ``in_task``: writing is offered in tasks only."""
    whose = f"the connected Google account ({account})" if account else "the connected Google account"

    def guarded[A](run: Callable[[Reach, A, str], Awaitable[str]]) -> Callable[[Reach, A], Awaitable[str]]:
        """Finds the spreadsheet the arguments name, and says in plain words when the account cannot open it."""

        async def wrapped(reach: Reach, args: A) -> str:
            try:
                spreadsheet = book_id(getattr(args, "spreadsheet", ""))
            except NotASheetError as error:
                return f"Not done. {error}"
            try:
                return await run(reach, args, spreadsheet)
            except ApiError as error:
                if error.status in (403, 404):
                    return (
                        f"Not done: {whose} cannot open this spreadsheet ({error.status}). Either the link is "
                        "wrong, or the spreadsheet is not shared with that account. Say so in your answer."
                    )
                raise

        wrapped.__name__ = run.__name__
        return wrapped

    async def read_sheet(reach: Reach, args: ReadSheet, spreadsheet: str) -> str:
        if not args.range:
            return tabs_of(await sheets.book(reach.company_id, spreadsheet))
        asked = args.range if "!" in args.range else a1(args.range.strip("'"), f"A1:{LAST_COLUMN}{READ_ROWS}")
        try:
            found = await sheets.read(reach.company_id, spreadsheet, asked)
        except ApiError as error:
            if error.status != 400:
                raise
            book = await sheets.book(reach.company_id, spreadsheet)
            return f"Sheets does not understand the range {args.range!r}: {error.reason}\n{tabs_of(book)}"
        if not found.rows:
            return f"{found.range or asked} holds no values."
        first = found.first_row
        lines: list[str] = []
        size = 0
        for number, row in enumerate(found.rows[:READ_ROWS], start=first):
            line = f"{number}: " + " | ".join(short(cell, CELL_CHARS) for cell in row)
            size += len(line) + 1
            if size > READ_CHARS:
                break
            lines.append(line)
        last = first + len(lines) - 1
        head = f"{found.range}, rows {first} to {last}, each as “row number: cell | cell | …”:"
        if len(lines) < len(found.rows):
            lines.append(
                f"[The range goes on: {len(found.rows)} rows have values. Read on from row {last + 1} with a "
                "range that begins there.]"
            )
        elif "!" not in args.range and len(found.rows) == READ_ROWS:
            lines.append(f"[These are the tab's first {READ_ROWS} rows. Read on with a range from row {last + 1}.]")
        return "\n".join([head, *lines])

    async def note(reach: Reach, message: str, write: OutsideWrite | None = None) -> None:
        """The task's log says what was changed outside, and by whom."""
        assert reach.task_id is not None
        async with reach.db.acting_for(reach.company_id) as session:
            if write is not None:
                await session.execute(
                    insert(OutsideWrite)
                    .values(
                        id=write.id,
                        company_id=reach.company_id,
                        task_id=write.task_id,
                        node_id=write.node_id,
                        key=write.key,
                        summary=write.summary,
                    )
                    .on_conflict_do_nothing(index_elements=["task_id", "node_id", "key"])
                )
            session.add(
                TaskEvent(
                    company_id=reach.company_id,
                    task_id=reach.task_id,
                    at=utcnow(),
                    message=message,
                    tone=EventTone.INFO,
                )
            )

    async def append_rows(reach: Reach, args: AppendRows, spreadsheet: str) -> str:
        assert reach.task_id is not None  # offered in tasks only
        problem = problem_with(args.rows)
        if problem:
            return f"Not done. {problem}"
        book = await sheets.book(reach.company_id, spreadsheet)
        tab = book.tab(args.tab)
        if tab is None:
            return f"Not done. The spreadsheet has no tab called “{args.tab}”.\n{tabs_of(book)}"
        values = cells(args.rows)
        # The same rows for the same tab at the same step of the same task are added once, however often
        # the step runs.
        digest = hashlib.sha256(json.dumps([spreadsheet, tab.id, values], ensure_ascii=False).encode()).hexdigest()
        step = reach.step or ""
        async with reach.db.acting_for(reach.company_id) as session:
            before = await session.scalar(
                sa.select(OutsideWrite.summary).where(
                    OutsideWrite.company_id == reach.company_id,
                    OutsideWrite.task_id == reach.task_id,
                    OutsideWrite.node_id == step,
                    OutsideWrite.key == digest,
                )
            )
        if before is not None:
            return (
                f"These rows are already in “{tab.title}” ({before}): this step added them when it ran before. "
                "Nothing was added again."
            )
        written = await sheets.append(reach.company_id, spreadsheet, tab.title, values)
        count = f"{written.rows} row{'' if written.rows == 1 else 's'}"
        where = f"“{tab.title}” of “{book.title}”"
        await note(
            reach,
            f"{agent} added {count} to {where} in Google Sheets ({written.range})",
            OutsideWrite(id=uuid7(), task_id=reach.task_id, node_id=step, key=digest, summary=written.range),
        )
        return f"Added {count} to {where}: {written.range}."

    async def update_cells(reach: Reach, args: UpdateCells, spreadsheet: str) -> str:
        assert reach.task_id is not None  # offered in tasks only
        problem = problem_with(args.rows)
        if problem:
            return f"Not done. {problem}"
        if "!" not in args.range:
            return "Not done. Name the tab and the cells, such as Orders!E14."
        try:
            written = await sheets.update(reach.company_id, spreadsheet, args.range, cells(args.rows))
        except ApiError as error:
            if error.status != 400:
                raise
            return f"Not done. Sheets does not accept this for the range {args.range!r}: {error.reason}"
        await note(reach, f"{agent} changed {written.range} in Google Sheets")
        return f"Wrote {written.rows} row{'' if written.rows == 1 else 's'} into {written.range}."

    def tool(
        name: str,
        description: str,
        args: type[Args],
        run: Callable[[Reach, Any, str], Awaitable[str]],
        *,
        changes_things: bool = False,
    ) -> Tool:
        return Tool(name, description, args, careful("Google Sheets", guarded(run)), changes_things=changes_things)

    tools = [
        tool(
            "read_sheet",
            f"Read a Google Sheets spreadsheet that {whose} can open: its tabs, or the values of a range as a "
            f"person sees them, up to {READ_ROWS} rows a call, each line with its row number. Read before you "
            "state what a sheet holds.",
            ReadSheet,
            read_sheet,
        )
    ]
    if in_task:
        tools += [
            tool(
                "append_rows",
                "Add rows after the last row of a tab of a Google Sheets spreadsheet. Read the tab's first row "
                "first, so every cell goes under the right heading. This changes the company's sheet.",
                AppendRows,
                append_rows,
                changes_things=True,
            ),
            tool(
                "update_cells",
                "Write values into cells of a Google Sheets spreadsheet, replacing what they hold. Read the "
                "cells first and change only what the step asks for. This changes the company's sheet.",
                UpdateCells,
                update_cells,
                changes_things=True,
            ),
        ]
    return tools
