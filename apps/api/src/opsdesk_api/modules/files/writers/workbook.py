"""An Excel workbook from rows of texts.

The model says what each column holds, and the texts become numbers, amounts and dates here. Everything is
a value: a text that begins with "=" stays that text, and a total is worked out here and written as a
number. So the file shows the same figures in Excel, on a phone and in Opsdesk, and nothing in it runs.
"""

import io
import re
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal, InvalidOperation
from typing import Any, Literal

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter

Kind = Literal["text", "number", "rupees", "percent", "date"]

# Amounts the way India writes them: ₹1,25,000.00. A number format has room for two conditions, so an amount
# below zero is grouped the plain way.
RUPEES = '[>=10000000]"₹"##\\,##\\,##\\,##0.00;[>=100000]"₹"##\\,##\\,##0.00;"₹"##,##0.00'
FORMATS: dict[Kind, str] = {"rupees": RUPEES, "percent": "0.##%", "date": "dd mmm yyyy"}
CELL_MAX = 32_000  # Excel keeps 32,767 characters in a cell
EXACT_DIGITS = 15  # beyond this Excel rounds: an account number stays a text


@dataclass(frozen=True)
class Column:
    title: str
    kind: Kind = "text"
    total: bool = False


@dataclass(frozen=True)
class Sheet:
    name: str
    columns: Sequence[Column]
    rows: Sequence[Sequence[str]]


@dataclass
class Written:
    data: bytes
    # Columns with texts that are not what the column says it holds: ("Bills", "Amount", 2).
    odd: list[tuple[str, str, int]] = field(default_factory=list)


def number_of(text: str) -> Decimal | None:
    """“₹1,25,000.50”, “(1,200)” and “12%” as numbers. None: it is not one."""
    plain = re.sub(r"(?i)^\s*(rs\.?|inr)|[₹,%\s]", "", text.replace("\u2212", "-"))
    if plain.startswith("(") and plain.endswith(")"):
        plain = f"-{plain[1:-1]}"
    if not re.fullmatch(r"[-+]?(\d+\.?\d*|\.\d+)", plain) or len(re.sub(r"\D", "", plain).lstrip("0")) > EXACT_DIGITS:
        return None
    try:
        return Decimal(plain)
    except InvalidOperation:  # pragma: no cover (the pattern above leaves nothing it refuses)
        return None


def value_of(text: str, kind: Kind) -> Any:
    """The text as what its column holds. None when it is not that."""
    if kind == "date":
        try:
            return date.fromisoformat(text.strip())
        except ValueError:
            return None
    number = number_of(text)
    return number / 100 if number is not None and kind == "percent" else number


def sheet_name(name: str, taken: set[str]) -> str:
    """A name Excel takes: 31 characters, without the signs it uses itself, and not twice."""
    plain = (
        " ".join(re.sub(r"[\[\]:*?/\\]", " ", ILLEGAL_CHARACTERS_RE.sub("", name)).split()).strip("'")[:31] or "Sheet"
    )
    made, again = plain, 2
    while made.casefold() in taken:
        made = f"{plain[: 31 - len(str(again)) - 3]} ({again})"
        again += 1
    taken.add(made.casefold())
    return made


def write_xlsx(sheets: Sequence[Sheet], *, title: str = "", company: str = "") -> Written:
    book = Workbook()
    for empty in list(book.worksheets):
        book.remove(empty)
    book.properties.title, book.properties.creator = title[:250] or None, company[:250] or "Opsdesk"
    written = Written(b"")
    taken: set[str] = set()
    bold, shade = Font(bold=True), PatternFill("solid", fgColor="F3F4F7")
    for sheet in sheets:
        name = sheet_name(sheet.name, taken)
        page = book.create_sheet(name)

        def put(row: int, column: int, value: Any, page: Any = page) -> Any:
            cell = page.cell(row=row, column=column)
            if isinstance(value, str):
                value = ILLEGAL_CHARACTERS_RE.sub("", value)[:CELL_MAX]
                cell.value = value
                if value:
                    cell.data_type = "s"  # whatever it begins with: never a formula
            else:
                cell.value = value
            return cell

        for at, column in enumerate(sheet.columns, start=1):
            cell = put(1, at, column.title)
            cell.font, cell.fill = bold, shade
            cell.alignment = Alignment(
                horizontal="left" if column.kind in ("text", "date") else "right", wrap_text=True
            )
        widths = [len(column.title) for column in sheet.columns]
        sums = [Decimal(0)] * len(sheet.columns)
        odd = [0] * len(sheet.columns)
        held: list[list[Any]] = [[] for _ in sheet.columns]
        for down, row in enumerate(sheet.rows, start=2):
            for at, (column, text) in enumerate(zip(sheet.columns, row, strict=False)):
                value = None if column.kind == "text" else value_of(text, column.kind)
                if value is None:
                    put(down, at + 1, text)
                    odd[at] += bool(text.strip()) and column.kind != "text"
                    longest = max((len(line) for line in text.split("\n")), default=0)
                    if longest > 60 or "\n" in text:
                        page.cell(row=down, column=at + 1).alignment = Alignment(wrap_text=True, vertical="top")
                else:
                    cell = put(down, at + 1, value)
                    held[at].append(cell)
                    if column.kind in ("number", "rupees"):
                        sums[at] += value
                    longest = 14 if column.kind in ("rupees", "date") else len(text)
                widths[at] = max(widths[at], longest)
        if any(column.total for column in sheet.columns) and sheet.rows:
            down = len(sheet.rows) + 2
            line = Border(top=Side(style="thin"))
            label = next((at for at, column in enumerate(sheet.columns) if not column.total), None)
            for at, column in enumerate(sheet.columns):
                counted = column.total and column.kind in ("number", "rupees")
                cell = put(down, at + 1, sums[at] if counted else "Total" if at == label else "")
                cell.font, cell.border = bold, line
                if counted:
                    held[at].append(cell)
                    widths[at] = max(widths[at], len(f"{sums[at]:,.2f}") + 3)
        # One column, one format: numbers under each other show the same decimals.
        for column, cells in zip(sheet.columns, held, strict=True):
            shown = FORMATS.get(column.kind) or _plain([cell.value for cell in cells])
            for cell in cells:
                cell.number_format = shown
        for at, wide in enumerate(widths, start=1):
            page.column_dimensions[get_column_letter(at)].width = min(max(wide + 2, 8), 60)
        page.freeze_panes = "A2"
        written.odd += [(name, column.title, count) for column, count in zip(sheet.columns, odd, strict=True) if count]
    out = io.BytesIO()
    book.save(out)
    written.data = out.getvalue()
    return written


def _plain(values: Sequence[Decimal]) -> str:
    """The format of a column of numbers: as many decimals as the longest of them has, 6 at most."""
    exponents = [value.as_tuple().exponent for value in values]
    places = min(max((-one for one in exponents if isinstance(one, int)), default=0), 6)
    grouped = "#,##0" if any(abs(value) >= 10000 for value in values) else "0"
    return f"{grouped}.{'0' * places}" if places > 0 else grouped
