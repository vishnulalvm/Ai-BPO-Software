"""What a file holds, as data for a screen: a workbook's cells, a Word document's paragraphs, a text.

The browser draws it (``components/FileViewer.tsx``), so no program of the file's own kind runs there and
nothing in the file can. PDFs and images are not here: browsers show those from the file itself.

The file is opened in a process of its own, like every file (``reader``), each time somebody looks.
"""

import csv
import io
import json
import re
import sys
from collections.abc import Sequence
from dataclasses import asdict, dataclass, field
from datetime import date, datetime, time
from decimal import Decimal
from pathlib import Path
from typing import Any

from .kinds import format_of
from .reader import SHEETS_READ, CheckFailedError, apart, decoded, held_back, read_eml, unpacked

ROWS = 1000
COLUMNS = 50
CELL_CHARS = 1000
TEXT_CHARS = 200_000
BLOCKS = 3000
NUMBER = re.compile(r"^[-+(]?(?:₹|\$|€|£)?[-+]?\d[\d,]*(?:\.\d+)?\)?%?$")


@dataclass
class SheetView:
    name: str
    rows: list[list[str]] = field(default_factory=list)
    header: int = 0
    numeric: list[int] = field(default_factory=list)
    total: bool = False
    more: bool = False


@dataclass
class RunView:
    text: str
    bold: bool = False
    italic: bool = False


@dataclass
class BlockView:
    kind: str
    level: int = 0
    ordered: bool = False
    runs: list[RunView] = field(default_factory=list)
    rows: list[list[str]] = field(default_factory=list)


@dataclass
class View:
    kind: str
    sheets: list[SheetView] = field(default_factory=list)
    blocks: list[BlockView] = field(default_factory=list)
    text: str | None = None
    more: bool = False


# Cells


def grouped(value: Decimal, places: int, *, indian: bool) -> str:
    """A number with its thousands apart: 1,25,000.00 the Indian way, 125,000.00 otherwise."""
    if not indian:
        return f"{value:,.{places}f}"
    whole, _, rest = f"{abs(value):.{places}f}".partition(".")
    head, tail = whole[:-3], whole[-3:]
    while head:
        tail, head = f"{head[-2:]},{tail}", head[:-2]
    return f"{'-' if value < 0 else ''}{tail}{f'.{rest}' if rest else ''}"


def shown(value: Any, number_format: str) -> str:
    """The cell as the workbook shows it, for the formats that matter in an office: amounts, percentages,
    grouped numbers and dates. Any other number is given as it is."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "TRUE" if value else "FALSE"
    if isinstance(value, datetime):
        day = f"{value:%d %b %Y}"
        return day if value.time() == time(0) else f"{day} {value:%H:%M}"
    if isinstance(value, date):
        return f"{value:%d %b %Y}"
    if isinstance(value, time):
        return f"{value:%H:%M}"
    if isinstance(value, int | float | Decimal):
        number, plain = Decimal(str(value)), number_format.replace("\\", "")
        if not number.is_finite():
            return str(value)
        decimals = re.search(r"0\.(0+)", plain)
        places = len(decimals.group(1)) if decimals else 0
        if "%" in plain:
            return f"{(number * 100).normalize():f}%" if not decimals else f"{number * 100:.{places}f}%"
        sign = next((sign for sign in "₹$€£" if sign in plain), "")
        if "#,##" in plain or "##,##" in plain or sign:
            text = grouped(number, places, indian="##,##,##" in plain or sign == "₹")
            return f"-{sign}{text[1:]}" if text.startswith("-") else f"{sign}{text}"
        if decimals:
            return f"{number:.{places}f}"
        if number_format in ("0", "#"):
            return f"{number:.0f}"
        return f"{number:f}" if number == number.to_integral_value() else f"{float(number):.10g}"
    text = str(value)
    return text if len(text) <= CELL_CHARS else f"{text[: CELL_CHARS - 1]}…"


def _described(sheet: SheetView, numbers: Sequence[Sequence[bool]]) -> SheetView:
    """Which row is the heading, which columns hold numbers, whether the last row is a total."""
    while sheet.rows and not any(sheet.rows[-1]):
        sheet.rows.pop()
    rows = sheet.rows
    if not rows:
        return sheet
    first = rows[0]
    named = [text for text in first if text]
    if len(rows) > 1 and len(named) > 1 and not any(numbers[0]) and len(named) >= max(map(len, rows)) / 2:
        sheet.header = 1
    for column in range(max(map(len, rows))):
        body = [
            numbers[down][column]
            for down in range(sheet.header, len(rows))
            if len(rows[down]) > column and rows[down][column]
        ]
        if body and sum(body) * 2 > len(body):
            sheet.numeric.append(column)
    sheet.total = (
        not sheet.more
        and len(rows) > sheet.header + 1
        and any(text.strip().casefold() in ("total", "grand total", "totals") for text in rows[-1])
    )
    return sheet


def view_xlsx(path: Path, name: str) -> View:
    format_ = format_of(name)
    assert format_ is not None
    unpacked(path, "xl/workbook.xml", format_)
    from openpyxl import load_workbook

    view = View("sheet")
    with path.open("rb") as file:
        book = load_workbook(file, read_only=True, data_only=True)
        try:
            pages = [page for page in book.worksheets if page.sheet_state == "visible"]
            view.more = len(pages) > SHEETS_READ
            for page in pages[:SHEETS_READ]:
                sheet, numbers = SheetView(page.title), []
                for down, cells in enumerate(page.iter_rows()):
                    if down == ROWS:
                        sheet.more = True
                        break
                    row = [
                        (shown(cell.value, getattr(cell, "number_format", None) or "General"), cell.value)
                        for cell in cells
                    ]
                    while row and not row[-1][0]:
                        row.pop()
                    sheet.more = sheet.more or len(row) > COLUMNS
                    sheet.rows.append([text for text, _ in row[:COLUMNS]])
                    numbers.append(
                        [isinstance(value, int | float) and not isinstance(value, bool) for _, value in row[:COLUMNS]]
                    )
                view.sheets.append(_described(sheet, numbers))
        finally:
            book.close()
    return view


def view_csv(path: Path, name: str) -> View:
    text = decoded(path.read_bytes())
    try:
        dialect: Any = csv.Sniffer().sniff(text[:8000], delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    sheet, numbers = SheetView(name.rsplit(".", 1)[0]), []
    csv.field_size_limit(sys.maxsize)
    for down, row in enumerate(csv.reader(io.StringIO(text), dialect)):
        if down == ROWS:
            sheet.more = True
            break
        sheet.more = sheet.more or len(row) > COLUMNS
        cells = [shown(cell, "General") for cell in row[:COLUMNS]]
        sheet.rows.append(cells)
        numbers.append([bool(NUMBER.match(cell.strip())) for cell in cells])
    return View("sheet", sheets=[_described(sheet, numbers)])


# Documents


def _runs(paragraph: Any) -> list[RunView]:
    runs: list[RunView] = []
    for part in paragraph.iter_inner_content():
        for run in getattr(part, "runs", [part]):  # a link holds runs of its own
            if not run.text:
                continue
            one = RunView(run.text, bool(run.bold), bool(run.italic))
            if runs and (runs[-1].bold, runs[-1].italic) == (one.bold, one.italic):
                runs[-1].text += one.text
            else:
                runs.append(one)
    return runs


def _paragraph(paragraph: Any) -> BlockView | None:
    runs = _runs(paragraph)
    if not "".join(run.text for run in runs).strip():
        return None
    style = str(getattr(paragraph.style, "name", "") or "")
    if style == "Title":
        return BlockView("heading", level=1, runs=runs)
    if heading := re.fullmatch(r"Heading (\d)", style):
        return BlockView("heading", level=min(int(heading.group(1)) + 1, 6), runs=runs)
    marks = paragraph._p.pPr.numPr if paragraph._p.pPr is not None else None
    listed = re.fullmatch(r"List (Bullet|Number)(?: (\d))?", style)
    if listed or marks is not None:
        deep = int(listed.group(2) or 1) - 1 if listed else 0
        if marks is not None and marks.ilvl is not None:
            deep = max(deep, int(marks.ilvl.val))
        return BlockView("item", level=deep, ordered=bool(listed and listed.group(1) == "Number"), runs=runs)
    return BlockView("paragraph", runs=runs)


def view_docx(path: Path, name: str) -> View:
    format_ = format_of(name)
    assert format_ is not None
    unpacked(path, "word/document.xml", format_)
    import docx
    from docx.table import Table

    view = View("document")
    for block in docx.Document(str(path)).iter_inner_content():
        if len(view.blocks) == BLOCKS:
            view.more = True
            break
        if isinstance(block, Table):
            rows = []
            for row in block.rows[:ROWS]:
                cells: list[str] = []
                seen: Any = None
                for cell in row.cells[:COLUMNS]:
                    cells.append("" if cell._tc is seen else cell.text)  # a merged cell comes once per column
                    seen = cell._tc
                rows.append(cells)
            view.more = view.more or len(block.rows) > ROWS
            view.blocks.append(BlockView("table", rows=rows))
        elif made := _paragraph(block):
            view.blocks.append(made)
    return view


def view_text(text: str) -> View:
    return View("text", text=text[:TEXT_CHARS], more=len(text) > TEXT_CHARS)


def view(path: Path, name: str) -> dict[str, Any] | None:
    """The file at ``path`` as data to show. None: this kind has none."""
    format_ = format_of(name)
    key = format_.key if format_ else ""
    if key == "xlsx":
        found = view_xlsx(path, name)
    elif key == "csv":
        found = view_csv(path, name)
    elif key == "docx":
        found = view_docx(path, name)
    elif key == "eml":
        found = view_text(read_eml(path)[0])
    elif key == "txt":
        found = view_text(decoded(path.read_bytes()))
    else:
        return None
    return asdict(found)


async def view_apart(path: Path, name: str, *, seconds: float) -> dict[str, Any] | None:
    """``view`` in a process of its own. Raises ``CheckFailedError`` when it did not get to an end."""
    out = await apart(__name__, str(path), name, seconds=seconds)
    if out is None:
        raise CheckFailedError("it took too long")
    found: dict[str, Any] | None = json.loads(out)
    return found


def main(argv: list[str]) -> int:  # pragma: no cover (runs in a process of its own; ``view`` is tested)
    held_back()
    json.dump(view(Path(argv[1]), argv[2]), sys.stdout)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main(sys.argv))
