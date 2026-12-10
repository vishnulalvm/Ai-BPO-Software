"""An agent's tools for the company's Google Sheets.

Three tools: read a range, add rows at the end of a tab, write values into cells. The two that write
change something outside Opsdesk (``changes_things``): the toolbox runs them only for an agent that works
on its own, or at a step a person has approved. They are offered in tasks only, where that approval and
the task's log exist.

A spreadsheet is named by its link or id: the connection opens the ones its account can open and lists
none. What a sheet holds is content, like a file.
"""

from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from pydantic import Field

from opsdesk_api.modules.approvals.enums import ActionKind
from opsdesk_api.modules.approvals.rules import Risk
from opsdesk_api.modules.integrations.calls import ApiError
from opsdesk_api.modules.integrations.sheets import Book, NotASheetError, Sheets, a1, book_id

from .grids import READ_ROWS, ROWS, added_before, cells, count, did_it, digest_of, note, numbered, problem_with
from .mail import careful
from .tools import Args, Reach, Tool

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
        description=f"The rows to add, each a list of cells in the order of the tab's columns. {ROWS}"
    )


class UpdateCells(Args):
    spreadsheet: str = Field(description=SPREADSHEET)
    range: str = Field(description="The cells to write, with the tab's name: Orders!E14, or Orders!B7:D7.")
    rows: list[list[str]] = Field(description=f"The values, row by row, from the range's first cell on. {ROWS}")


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
        digest = digest_of(spreadsheet, tab.id, values)
        before = await added_before(reach, digest)
        if before is not None:
            return (
                f"These rows are already in “{tab.title}” ({before}): this step added them when it ran before. "
                "Nothing was added again."
            )
        written = await sheets.append(reach.company_id, spreadsheet, tab.title, values)
        where = f"“{tab.title}” of “{book.title}”"
        await note(
            reach,
            f"{agent} added {count(written.rows)} to {where} in Google Sheets ({written.range})",
            added=(digest, written.range),
        )
        return f"Added {count(written.rows)} to {where}: {written.range}."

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
        return f"Wrote {count(written.rows)} into {written.range}."

    def tool(
        name: str,
        description: str,
        args: type[Args],
        run: Callable[[Reach, Any, str], Awaitable[str]],
        *,
        risk: Callable[[Any], Risk] | None = None,
    ) -> Tool:
        return Tool(
            name,
            description,
            args,
            careful("Google Sheets", guarded(run)),
            changes_things=risk is not None,
            risk=risk,
            did=did_it,
        )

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
                risk=lambda args: Risk(
                    ActionKind.SHEET, f"Add {count(len(args.rows))} to the tab “{args.tab}” in Google Sheets"
                ),
            ),
            tool(
                "update_cells",
                "Write values into cells of a Google Sheets spreadsheet, replacing what they hold. Read the "
                "cells first and change only what the step asks for. This changes the company's sheet.",
                UpdateCells,
                update_cells,
                risk=lambda args: Risk(ActionKind.SHEET, f"Change the cells {args.range} in Google Sheets"),
            ),
        ]
    return tools
