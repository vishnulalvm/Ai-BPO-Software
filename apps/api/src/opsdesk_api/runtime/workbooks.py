"""An agent's tools for Excel workbooks in the company's Microsoft 365 account.

Four tools: find a workbook in OneDrive, read cells, add rows and write cells. The two that write change
something outside Opsdesk (``changes_things``): the toolbox runs them only for an agent that works on its
own, or at a step a person has approved, and they are offered in tasks only.

What a workbook holds is content, like a file.
"""

from collections.abc import Awaitable, Callable, Sequence
from typing import Any

from pydantic import Field

from opsdesk_api.modules.approvals.enums import ActionKind
from opsdesk_api.modules.approvals.rules import Risk
from opsdesk_api.modules.integrations.a1 import Block, column_name
from opsdesk_api.modules.integrations.calls import ApiError
from opsdesk_api.modules.integrations.excel import Excel, NotAWorkbookError, Workbook
from opsdesk_api.modules.integrations.sheets import Values

from .grids import READ_ROWS, ROWS, added_before, cells, count, did_it, digest_of, note, numbered, problem_with
from .mail import careful
from .tools import Args, Reach, Tool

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
        description=f"The rows to add, each a list of cells in the order of the sheet's columns. {ROWS}"
    )


class UpdateWorkbookCells(Args):
    workbook: str = Field(description=WORKBOOK)
    sheet: str = Field(description=SHEET)
    cell: str = Field(description="The first cell to write, such as E14. The values go right and down from it.")
    rows: list[list[str]] = Field(description=f"The values, row by row, from that cell on. {ROWS}")


def workbook_tools(excel: Excel, *, account: str | None, agent: str, in_task: bool) -> Sequence[Tool]:
    """The Excel tools of one agent. ``in_task``: writing is offered in tasks only."""
    whose = f"the connected Microsoft account ({account})" if account else "the connected Microsoft account"

    def guarded[A](run: Callable[[Reach, A, Workbook], Awaitable[str]]) -> Callable[[Reach, A], Awaitable[str]]:
        """Finds the workbook the arguments name, and says in plain words when there is none."""

        async def wrapped(reach: Reach, args: A) -> str:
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

    async def append_workbook_rows(reach: Reach, args: AppendWorkbookRows, workbook: Workbook) -> str:
        assert reach.task_id is not None  # offered in tasks only
        problem = problem_with(args.rows)
        if problem:
            return f"Not done. {problem}"
        values = cells(args.rows)
        digest = digest_of(workbook.id, args.sheet.casefold(), values)
        before = await added_before(reach, digest)
        if before is not None:
            return (
                f"These rows are already in “{args.sheet}” ({before}): this step added them when it ran before. "
                "Nothing was added again."
            )
        where = f"“{args.sheet}” of “{workbook.name}”"
        tables = await excel.tables(reach.company_id, workbook.id, args.sheet)
        if len(tables) > 1:
            names = ", ".join(f"“{table.name}”" for table in tables)
            return (
                f"Not done. Sheet {where} holds several tables ({names}), and Opsdesk cannot tell which one the "
                "rows belong to. Say so in your answer."
            )
        if tables:
            [table] = tables
            width = await excel.table_width(reach.company_id, workbook.id, table)
            if any(len(row) > width for row in values):
                return f"Not done. The table “{table.name}” in {where} has {width} columns, and a row has more."
            await excel.add_rows(reach.company_id, workbook.id, table, width, values)
            put = f"the table “{table.name}”"
        else:
            used = await excel.used(reach.company_id, workbook.id, args.sheet)
            first = Block(used.column, used.row + used.rows, 1, 1) if used else Block(1, 1, 1, 1)
            put = (await excel.write(reach.company_id, workbook.id, args.sheet, first, values)).address
        await note(reach, f"{agent} added {count(len(values))} to {where} in Excel ({put})", added=(digest, put))
        return f"Added {count(len(values))} to {where}: {put}."

    async def update_workbook_cells(reach: Reach, args: UpdateWorkbookCells, workbook: Workbook) -> str:
        assert reach.task_id is not None  # offered in tasks only
        problem = problem_with(args.rows)
        if problem:
            return f"Not done. {problem}"
        first = Block.parse(args.cell.rpartition("!")[2])
        if first is None or (first.rows, first.columns) != (1, 1):
            return f"Not done. {args.cell!r} is not a cell. Name the first cell to write, such as E14."
        written = await excel.write(reach.company_id, workbook.id, args.sheet, first, cells(args.rows))
        await note(reach, f"{agent} changed {written.address} in “{args.sheet}” of “{workbook.name}” in Excel")
        return f"Wrote {count(len(args.rows))} into {written.address} of “{args.sheet}”."

    def tool(
        name: str,
        description: str,
        args: type[Args],
        run: Callable[[Reach, Any, Workbook], Awaitable[str]],
        *,
        risk: Callable[[Any], Risk] | None = None,
    ) -> Tool:
        return Tool(
            name,
            description,
            args,
            careful("Excel", guarded(run)),
            changes_things=risk is not None,
            risk=risk,
            did=did_it,
        )

    tools = [
        Tool(
            "find_workbooks",
            f"Find Excel workbooks in the OneDrive of {whose} by words of their name. Returns up to 25, one per "
            "line: id and path.",
            FindWorkbooks,
            careful("Excel", find_workbooks),
        ),
        tool(
            "read_workbook",
            f"Read an Excel workbook in the OneDrive of {whose}: its sheets, or the cells of a sheet as a "
            f"person sees them, up to {READ_ROWS} rows a call, each line with its row number. Read before you "
            "state what a workbook holds.",
            ReadWorkbook,
            read_workbook,
        ),
    ]
    if in_task:
        tools += [
            tool(
                "append_workbook_rows",
                "Add rows to a sheet of an Excel workbook: at the end of its table, or below the last row that "
                "holds values. Read the sheet's first row first, so every cell goes under the right heading. "
                "This changes the company's workbook.",
                AppendWorkbookRows,
                append_workbook_rows,
                risk=lambda args: Risk(
                    ActionKind.SHEET, f"Add {count(len(args.rows))} to the sheet “{args.sheet}” in Excel"
                ),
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
            ),
        ]
    return tools
