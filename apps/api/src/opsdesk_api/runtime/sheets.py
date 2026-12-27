"""An agent's tools for the company's Google Sheets.

Three tools: read a range, add rows at the end of a tab, write values into cells. The two that write
change something outside Opsdesk (``changes_things``): the toolbox runs them only for an agent that works
on its own, or at a step a person has approved. They are offered in tasks only, where that approval and
the task's log exist.

A spreadsheet is named by its link or id: the connection opens the ones its account can open and lists
none. What a sheet holds is content, like a file.
"""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from typing import Any
from uuid import UUID

from pydantic import Field

from opsdesk_api.modules.approvals.enums import ActionKind
from opsdesk_api.modules.approvals.rules import Risk
from opsdesk_api.modules.integrations.a1 import Block
from opsdesk_api.modules.integrations.calls import ApiError
from opsdesk_api.modules.integrations.sheets import Book, Cell, NotASheetError, Sheets, Tab, a1, book_id

from .grids import (
    READ_ROWS,
    ROWS,
    SEARCH_ROWS,
    SpotOf,
    cells,
    count,
    did_it,
    keep_cells,
    numbered,
    plan_rows,
    problem_with,
    undo_rows,
)
from .mail import careful
from .outside import REPLACES, Place, Undo, digest_of
from .tools import Args, Plan, Reach, Tool, planned

APP = "Google Sheets"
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
        description=f"The rows to add, each a list of cells in the order of the tab's columns. {ROWS} When this "
        "corrects rows, give all of them as they should be."
    )
    replaces: str = Field("", description=REPLACES)


class UpdateCells(Args):
    spreadsheet: str = Field(description=SPREADSHEET)
    range: str = Field(description="The cells to write, with the tab's name: Orders!E14, or Orders!B7:D7.")
    rows: list[list[str]] = Field(description=f"The values, row by row, from the range's first cell on. {ROWS}")


def tabs_of(book: Book) -> str:
    lines = [f"Spreadsheet “{book.title}” has {len(book.tabs)} tab{'' if len(book.tabs) == 1 else 's'}:"]
    lines += [f"- “{tab.title}” (a grid of {tab.rows} rows and {tab.columns} columns)" for tab in book.tabs]
    lines.append("Read one with read_sheet and its name as the range.")
    return "\n".join(lines)


@dataclass(frozen=True)
class TabSpot:
    """A tab of a spreadsheet, as a place for rows (``grids.Spot``)."""

    sheets: Sheets
    company_id: UUID
    book: Book
    tab: Tab
    app: str = APP

    @property
    def place(self) -> Place:
        return {"app": APP, "book": self.book.id, "tab": self.tab.id}

    @property
    def named(self) -> str:
        return f"the tab “{self.tab.title}”"

    @property
    def words(self) -> str:
        return f"“{self.tab.title}” of “{self.book.title}”"

    async def add(self, rows: Sequence[Sequence[Cell]]) -> tuple[Block | None, str]:
        written = await self.sheets.append(self.company_id, self.book.id, self.tab.title, rows)
        block = Block.parse(written.range.rpartition("!")[2])
        return (block if block and block.rows == len(rows) else None), written.range

    async def shown(self, block: Block) -> list[list[str]]:
        found = await self.sheets.read(self.company_id, self.book.id, a1(self.tab.title, block.address))
        return found.rows

    async def write(self, block: Block, rows: Sequence[Sequence[Cell]]) -> None:
        await self.sheets.update(self.company_id, self.book.id, a1(self.tab.title, block.address), rows)

    async def take(self, block: Block) -> int:
        """The rows go as a whole where nothing else stands in them. Else only these cells are emptied."""
        last = block.row + block.rows - 1
        rows = await self.sheets.read(
            self.company_id, self.book.id, a1(self.tab.title, f"A{block.row}:{LAST_COLUMN}{last}")
        )
        first, after = block.column - 1, block.column - 1 + block.columns
        if any(cell.strip() for row in rows.rows for cell in [*row[:first], *row[after:]]):
            await self.write(block, [[""] * block.columns] * block.rows)
            return 0
        await self.sheets.delete_rows(self.company_id, self.book.id, self.tab, block.row, block.rows)
        return block.rows

    async def whole(self) -> tuple[int, int, list[list[str]]]:
        area = a1(self.tab.title, f"A1:{LAST_COLUMN}{SEARCH_ROWS}")
        return 1, 1, (await self.sheets.read(self.company_id, self.book.id, area)).rows


def spot_of(sheets: Sheets, company_id: UUID) -> SpotOf:
    async def find(place: Place) -> TabSpot | None:
        if place.get("app") != APP:
            return None
        try:
            book = await sheets.book(company_id, str(place.get("book")))
        except ApiError as error:
            if error.status in (403, 404):
                return None
            raise
        tab = next((tab for tab in book.tabs if tab.id == place.get("tab")), None)
        return TabSpot(sheets, company_id, book, tab) if tab else None

    return find


def undo_sheet(sheets: Sheets, agent: str) -> Undo:
    return undo_rows(APP, lambda reach: spot_of(sheets, reach.company_id), agent)


def sheet_tools(sheets: Sheets, *, account: str | None, agent: str, in_task: bool) -> Sequence[Tool]:
    """The Google Sheets tools of one agent. ``in_task``: writing is offered in tasks only."""
    whose = f"the connected Google account ({account})" if account else "the connected Google account"

    def guarded[A, R](
        run: Callable[[Reach, A, str], Awaitable[R]],
    ) -> Callable[[Reach, A], Awaitable[R | str]]:
        """Finds the spreadsheet the arguments name, and says in plain words when the account cannot open it."""

        async def wrapped(reach: Reach, args: A) -> R | str:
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
        lines = numbered(found.rows, first)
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

    async def append_rows(reach: Reach, args: AppendRows, spreadsheet: str) -> Plan | str:
        assert reach.task_id is not None  # offered in tasks only
        problem = problem_with(args.rows)
        if problem:
            return f"Not done. {problem}"
        book = await sheets.book(reach.company_id, spreadsheet)
        tab = book.tab(args.tab)
        if tab is None:
            return f"Not done. The spreadsheet has no tab called “{args.tab}”.\n{tabs_of(book)}"
        # The same rows for the same tab at the same step of the same task are added once, however often
        # the step runs.
        return await plan_rows(
            reach,
            TabSpot(sheets, reach.company_id, book, tab),
            spot_of(sheets, reach.company_id),
            args.rows,
            args.replaces,
            key=digest_of(spreadsheet, tab.id, cells(args.rows)),
            agent=agent,
        )

    async def update_cells(reach: Reach, args: UpdateCells, spreadsheet: str) -> str:
        assert reach.task_id is not None  # offered in tasks only
        problem = problem_with(args.rows)
        if problem:
            return f"Not done. {problem}"
        if "!" not in args.range:
            return "Not done. Name the tab and the cells, such as Orders!E14."
        title, _, named = args.range.rpartition("!")
        first = Block.parse(named)
        try:
            before: list[list[str]] = []
            if first is not None:
                area = replace(first, columns=max(len(row) for row in args.rows), rows=len(args.rows))
                asked = f"{title}!{area.address}"
                before = (await sheets.read(reach.company_id, spreadsheet, asked)).rows
            written = await sheets.update(reach.company_id, spreadsheet, args.range, cells(args.rows))
        except ApiError as error:
            if error.status != 400:
                raise
            return f"Not done. Sheets does not accept this for the range {args.range!r}: {error.reason}"
        place = {"app": APP, "book": spreadsheet}
        await keep_cells(reach, place, written.range, before, args.rows, agent=agent)
        return f"Wrote {count(written.rows)} into {written.range}."

    def tool(
        name: str,
        description: str,
        args: type[Args],
        run: Callable[[Reach, Any, str], Awaitable[str]],
        *,
        risk: Callable[[Any], Risk] | None = None,
        doing: Callable[[Any], str] | None = None,
    ) -> Tool:
        return Tool(
            name,
            description,
            args,
            careful(APP, guarded(run)),
            changes_things=risk is not None,
            risk=risk,
            did=did_it,
            doing=doing,
        )

    tools = [
        tool(
            "read_sheet",
            f"Read a Google Sheets spreadsheet that {whose} can open: its tabs, or the values of a range as a "
            f"person sees them, up to {READ_ROWS} rows a call, each line with its row number. Read before you "
            "state what a sheet holds.",
            ReadSheet,
            read_sheet,
            doing=lambda args: f"Reading the sheet {args.range}".strip(),
        )
    ]
    if in_task:
        tools += [
            Tool(
                "append_rows",
                "Add rows after the last row of a tab of a Google Sheets spreadsheet, or correct rows this task "
                "added before (replaces). Read the tab's first row first, so every cell goes under the right "
                "heading. This changes the company's sheet.",
                AppendRows,
                plan=planned(lambda run: careful(APP, run), guarded(append_rows)),
                changes_things=True,
                did=did_it,
                doing=lambda args: f"Writing in the sheet “{args.tab}”",
            ),
            tool(
                "update_cells",
                "Write values into cells of a Google Sheets spreadsheet, replacing what they hold. Read the "
                "cells first and change only what the step asks for. This changes the company's sheet.",
                UpdateCells,
                update_cells,
                risk=lambda args: Risk(ActionKind.SHEET, f"Change the cells {args.range} in Google Sheets"),
                doing=lambda args: f"Writing {args.range} in the sheet",
            ),
        ]
    return tools
