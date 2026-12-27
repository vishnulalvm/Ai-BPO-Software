"""An agent's tools for Excel workbooks in the company's Microsoft 365 account.

Four tools: find a workbook in OneDrive, read cells, add rows and write cells. The two that write change
something outside Opsdesk (``changes_things``): the toolbox runs them only for an agent that works on its
own, or at a step a person has approved, and they are offered in tasks only.

What a workbook holds is content, like a file.
"""

from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, replace
from typing import Any
from uuid import UUID

from pydantic import Field

from opsdesk_api.modules.approvals.enums import ActionKind
from opsdesk_api.modules.approvals.rules import Risk
from opsdesk_api.modules.integrations.a1 import Block, column_name
from opsdesk_api.modules.integrations.calls import ApiError
from opsdesk_api.modules.integrations.excel import Excel, NotAWorkbookError, Table, Workbook
from opsdesk_api.modules.integrations.sheets import Cell, Values

from .grids import (
    READ_ROWS,
    ROWS,
    SEARCH_ROWS,
    SpotOf,
    cells,
    count,
    did_it,
    keep_cells,
    loose,
    numbered,
    plan_rows,
    problem_with,
    undo_rows,
)
from .mail import careful
from .outside import REPLACES, Place, Undo, digest_of
from .tools import Args, Plan, Reach, Tool, planned

APP = "Excel"
# The widest read. A range a person names may be wider than what a sheet holds; this is not.
READ_COLUMNS = 100

WORKBOOK = "The workbook: its path in OneDrive, such as Reports/Orders.xlsx, or its id as find_workbooks lists it."
SHEET = "The name of the sheet, as read_workbook lists it."


class FindWorkbooks(Args):
    words: str = Field(description="Words of the workbook's name, such as orders or price list.")


class ReadWorkbook(Args):
    workbook: str = Field(description=WORKBOOK)
    sheet: str = Field(description="The name of the sheet to read. Empty: only the names of the workbook's sheets.")
    range: str = Field(
        description=f"Which cells, such as A1:F50. Empty: the sheet from its top, up to {READ_ROWS} rows."
    )


class AppendWorkbookRows(Args):
    workbook: str = Field(description=WORKBOOK)
    sheet: str = Field(description=SHEET)
    rows: list[list[str]] = Field(
        description=f"The rows to add, each a list of cells in the order of the sheet's columns. {ROWS} When this "
        "corrects rows, give all of them as they should be."
    )
    replaces: str = Field("", description=REPLACES)


class UpdateWorkbookCells(Args):
    workbook: str = Field(description=WORKBOOK)
    sheet: str = Field(description=SHEET)
    cell: str = Field(description="The first cell to write, such as E14. The values go right and down from it.")
    rows: list[list[str]] = Field(description=f"The values, row by row, from that cell on. {ROWS}")


@dataclass(frozen=True)
class SheetSpot:
    """A sheet of a workbook, as a place for rows (``grids.Spot``): the end of its table, or without one the
    rows below what it holds."""

    excel: Excel
    company_id: UUID
    workbook: Workbook
    sheet: str
    table: Table | None = None
    # How many columns the table has.
    width: int = 0
    app: str = APP

    @property
    def place(self) -> Place:
        table = {"table": self.table.id} if self.table else {}
        return {"app": APP, "book": self.workbook.id, "sheet": self.sheet, **table}

    @property
    def named(self) -> str:
        return f"the sheet “{self.sheet}”"

    @property
    def words(self) -> str:
        return f"“{self.sheet}” of “{self.workbook.name}”"

    async def add(self, rows: Sequence[Sequence[Cell]]) -> tuple[Block | None, str]:
        book = self.workbook.id
        if self.table is None:
            used = await self.excel.used(self.company_id, book, self.sheet)
            first = Block(used.column, used.row + used.rows, 1, 1) if used else Block(1, 1, 1, 1)
            block = await self.excel.write(self.company_id, book, self.sheet, first, rows)
            return block, block.address
        await self.excel.add_rows(self.company_id, book, self.table, self.width, rows)
        where = f"the table “{self.table.name}”"
        body = await self.excel.table_body(self.company_id, book, self.table)
        block = Block(body.column, body.row + body.rows - len(rows), max(len(row) for row in rows), len(rows))
        # Someone may have added a row at the same moment: these are the task's rows only if they look so.
        shown = await self.shown(block)
        ours = len(shown) == len(rows) and all(loose(a) == loose(b) for a, b in zip(shown, rows, strict=True))
        return (block if ours else None), f"{where}, {block.address}" if ours else where

    async def shown(self, block: Block) -> list[list[str]]:
        return (await self.excel.read(self.company_id, self.workbook.id, self.sheet, block)).rows

    async def write(self, block: Block, rows: Sequence[Sequence[Cell]]) -> None:
        first = replace(block, columns=1, rows=1)
        await self.excel.write(self.company_id, self.workbook.id, self.sheet, first, rows)

    async def take(self, block: Block) -> int:
        """The rows go where nothing else stands beside them. Else only these cells are emptied."""
        book = self.workbook.id
        if self.table is not None:
            around = await self.excel.table_body(self.company_id, book, self.table)
        else:
            used = await self.excel.used(self.company_id, book, self.sheet)
            around = Block(used.column, used.row, used.columns, used.rows) if used else block
        line = Block(around.column, block.row, around.columns, block.rows)
        first = block.column - around.column
        after = first + block.columns
        rows = await self.shown(line)
        if any(cell.strip() for row in rows for cell in [*row[:first], *row[after:]]):
            await self.write(block, [[""] * block.columns] * block.rows)
            return 0
        if self.table is None:
            await self.excel.delete_cells(self.company_id, book, self.sheet, line)
        else:
            for row in range(block.row + block.rows - 1, block.row - 1, -1):
                await self.excel.delete_table_row(self.company_id, book, self.table, row - around.row)
        return block.rows

    async def whole(self) -> tuple[int, int, list[list[str]]]:
        used = await self.excel.used(self.company_id, self.workbook.id, self.sheet)
        if used is None:
            return 1, 1, []
        area = Block(used.column, used.row, min(used.columns, READ_COLUMNS), min(used.rows, SEARCH_ROWS))
        return used.row, used.column, await self.shown(area)


def spot_of(excel: Excel, company_id: UUID) -> SpotOf:
    async def find(place: Place) -> SheetSpot | None:
        if place.get("app") != APP:
            return None
        sheet = str(place.get("sheet"))
        try:
            workbook = await excel.open(company_id, str(place.get("book")))
            tables = await excel.tables(company_id, workbook.id, sheet)
        except NotAWorkbookError:
            return None
        except ApiError as error:
            if error.status in (400, 403, 404):
                return None
            raise
        if not place.get("table"):
            return SheetSpot(excel, company_id, workbook, sheet)
        table = next((table for table in tables if table.id == place.get("table")), None)
        if table is None:
            return None
        width = await excel.table_width(company_id, workbook.id, table)
        return SheetSpot(excel, company_id, workbook, sheet, table, width)

    return find


def undo_workbook(excel: Excel, agent: str) -> Undo:
    return undo_rows(APP, lambda reach: spot_of(excel, reach.company_id), agent)


def workbook_tools(excel: Excel, *, account: str | None, agent: str, in_task: bool) -> Sequence[Tool]:
    """The Excel tools of one agent. ``in_task``: writing is offered in tasks only."""
    whose = f"the connected Microsoft account ({account})" if account else "the connected Microsoft account"

    def guarded[A, R](
        run: Callable[[Reach, A, Workbook], Awaitable[R]],
    ) -> Callable[[Reach, A], Awaitable[R | str]]:
        """Finds the workbook the arguments name, and says in plain words when there is none."""

        async def wrapped(reach: Reach, args: A) -> R | str:
            named = getattr(args, "workbook", "")
            try:
                workbook = await excel.open(reach.company_id, named)
            except NotAWorkbookError as error:
                return f"Not done. {error}"
            except ApiError as error:
                if error.status in (400, 403, 404):
                    return (
                        f"Not done: there is no workbook “{named}” in the OneDrive of {whose} ({error.status}). "
                        "Find it with find_workbooks, or say in your answer that it could not be found."
                    )
                raise
            try:
                return await run(reach, args, workbook)
            except ApiError as error:
                if error.status == 404:
                    return (
                        f"Not done: “{workbook.name}” has nothing of that name ({error.reason}). Read its sheets first."
                    )
                raise

        wrapped.__name__ = run.__name__
        return wrapped

    async def sheets_of(reach: Reach, workbook: Workbook) -> str:
        names = await excel.sheets(reach.company_id, workbook.id)
        listed = ", ".join(f"“{name}”" for name in names) or "none"
        many = "1 sheet" if len(names) == 1 else f"{len(names)} sheets"
        return f"Workbook “{workbook.path}” has {many}: {listed}. Read one with read_workbook and its name."

    async def find_workbooks(reach: Reach, args: FindWorkbooks) -> str:
        if not args.words:
            return "Give words to look for."
        found = await excel.find(reach.company_id, args.words)
        if not found:
            return f"No Excel workbook in the OneDrive of {whose} matches {args.words!r}."
        return "\n".join(f"id {workbook.id} | {workbook.path}" for workbook in found)

    async def read_workbook(reach: Reach, args: ReadWorkbook, workbook: Workbook) -> str:
        if not args.sheet:
            return await sheets_of(reach, workbook)
        if args.range:
            asked = Block.parse(args.range.rpartition("!")[2])
            if asked is None:
                return f"Not done. {args.range!r} is not a range of cells. Write one like A1:F50."
        else:
            used = await excel.used(reach.company_id, workbook.id, args.sheet)
            if used is None:
                return f"Sheet “{args.sheet}” of “{workbook.name}” holds no values."
            asked = Block(1, 1, used.column + used.columns - 1, used.row + used.rows - 1)
        cut = Block(asked.column, asked.row, min(asked.columns, READ_COLUMNS), min(asked.rows, READ_ROWS))
        found: Values = await excel.read(reach.company_id, workbook.id, args.sheet, cut)
        if not found.rows:
            return f"{cut.address} of sheet “{args.sheet}” holds no values."
        lines = numbered(found.rows, cut.row)
        head = f"Sheet “{args.sheet}” of “{workbook.name}”, {cut.address}, each row as “row number: cell | cell | …”:"
        if len(lines) < len(found.rows) or asked.rows > cut.rows:
            # Cut by the size of one answer, or by the rows of one call. Rows that hold nothing are not shown,
            # so the place to read on is counted from what was asked, not from the lines.
            last = cut.row + (len(lines) if len(lines) < len(found.rows) else cut.rows) - 1
            lines.append(f"[Only rows up to {last} were read. Read on with a range that begins at row {last + 1}.]")
        if asked.columns > cut.columns:
            more = column_name(cut.column + cut.columns)
            lines.append(f"[There are more columns. Read on with a range that begins at column {more}.]")
        return "\n".join([head, *lines])

    async def append_workbook_rows(reach: Reach, args: AppendWorkbookRows, workbook: Workbook) -> Plan | str:
        assert reach.task_id is not None  # offered in tasks only
        problem = problem_with(args.rows)
        if problem:
            return f"Not done. {problem}"
        values = cells(args.rows)
        where = f"“{args.sheet}” of “{workbook.name}”"
        tables = await excel.tables(reach.company_id, workbook.id, args.sheet)
        if len(tables) > 1:
            names = ", ".join(f"“{table.name}”" for table in tables)
            return (
                f"Not done. Sheet {where} holds several tables ({names}), and Opsdesk cannot tell which one the "
                "rows belong to. Say so in your answer."
            )
        spot = SheetSpot(excel, reach.company_id, workbook, args.sheet)
        if tables:
            [table] = tables
            width = await excel.table_width(reach.company_id, workbook.id, table)
            if any(len(row) > width for row in values):
                return f"Not done. The table “{table.name}” in {where} has {width} columns, and a row has more."
            spot = replace(spot, table=table, width=width)
        # The same rows for the same sheet at the same step of the same task are added once, however often
        # the step runs.
        return await plan_rows(
            reach,
            spot,
            spot_of(excel, reach.company_id),
            args.rows,
            args.replaces,
            key=digest_of(workbook.id, args.sheet.casefold(), values),
            agent=agent,
        )

    async def update_workbook_cells(reach: Reach, args: UpdateWorkbookCells, workbook: Workbook) -> str:
        assert reach.task_id is not None  # offered in tasks only
        problem = problem_with(args.rows)
        if problem:
            return f"Not done. {problem}"
        first = Block.parse(args.cell.rpartition("!")[2])
        if first is None or (first.rows, first.columns) != (1, 1):
            return f"Not done. {args.cell!r} is not a cell. Name the first cell to write, such as E14."
        area = replace(first, columns=max(len(row) for row in args.rows), rows=len(args.rows))
        before = (await excel.read(reach.company_id, workbook.id, args.sheet, area)).rows
        written = await excel.write(reach.company_id, workbook.id, args.sheet, first, cells(args.rows))
        where = f"{written.address} in “{args.sheet}” of “{workbook.name}”"
        await keep_cells(reach, {"app": APP, "book": workbook.id}, where, before, args.rows, agent=agent)
        return f"Wrote {count(len(args.rows))} into {written.address} of “{args.sheet}”."

    def tool(
        name: str,
        description: str,
        args: type[Args],
        run: Callable[[Reach, Any, Workbook], Awaitable[str]],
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
        Tool(
            "find_workbooks",
            f"Find Excel workbooks in the OneDrive of {whose} by words of their name. Returns up to 25, one per "
            "line: id and path.",
            FindWorkbooks,
            careful(APP, find_workbooks),
            doing=lambda args: f"Looking for the workbook “{args.words}”",
        ),
        tool(
            "read_workbook",
            f"Read an Excel workbook in the OneDrive of {whose}: its sheets, or the cells of a sheet as a "
            f"person sees them, up to {READ_ROWS} rows a call, each line with its row number. Read before you "
            "state what a workbook holds.",
            ReadWorkbook,
            read_workbook,
            doing=lambda args: f"Reading the workbook {args.workbook}",
        ),
    ]
    if in_task:
        tools += [
            Tool(
                "append_workbook_rows",
                "Add rows to a sheet of an Excel workbook, at the end of its table or below the last row that "
                "holds values, or correct rows this task added before (replaces). Read the sheet's first row "
                "first, so every cell goes under the right heading. This changes the company's workbook.",
                AppendWorkbookRows,
                plan=planned(lambda run: careful(APP, run), guarded(append_workbook_rows)),
                changes_things=True,
                did=did_it,
                doing=lambda args: f"Writing in the sheet “{args.sheet}”",
            ),
            tool(
                "update_workbook_cells",
                "Write values into cells of an Excel workbook, replacing what they hold. Read the cells first "
                "and change only what the step asks for. This changes the company's workbook.",
                UpdateWorkbookCells,
                update_workbook_cells,
                risk=lambda args: Risk(
                    ActionKind.SHEET, f"Change cells from {args.cell} on in the sheet “{args.sheet}” in Excel"
                ),
                doing=lambda args: f"Writing in the sheet “{args.sheet}”",
            ),
        ]
    return tools
