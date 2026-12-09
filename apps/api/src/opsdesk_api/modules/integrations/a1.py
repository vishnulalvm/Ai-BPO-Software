"""Cells by name, the way Sheets and Excel both write them: A1, B7:D9."""

import re
from dataclasses import dataclass

CELLS = re.compile(r"\$?([A-Za-z]{1,3})\$?([1-9][0-9]{0,6})(?::\$?([A-Za-z]{1,3})\$?([1-9][0-9]{0,6}))?")


def column_name(number: int) -> str:
    """What a column is called, counted from 1: A, B, …, Z, AA."""
    name = ""
    while number > 0:
        number, rest = divmod(number - 1, 26)
        name = chr(65 + rest) + name
    return name


def column_number(name: str) -> int:
    number = 0
    for letter in name.upper():
        number = number * 26 + ord(letter) - 64
    return number


@dataclass(frozen=True)
class Block:
    """A rectangle of cells. Rows and columns are counted from 1."""

    column: int
    row: int
    columns: int
    rows: int

    @classmethod
    def parse(cls, cells: str) -> "Block | None":
        """ "B7:D9" or "E14". None: not cells."""
        found = CELLS.fullmatch(cells.strip())
        if not found:
            return None
        column, row = column_number(found.group(1)), int(found.group(2))
        last_column = column_number(found.group(3)) if found.group(3) else column
        last_row = int(found.group(4)) if found.group(4) else row
        if last_column < column or last_row < row:
            return None
        return cls(column, row, last_column - column + 1, last_row - row + 1)

    @property
    def address(self) -> str:
        first = f"{column_name(self.column)}{self.row}"
        last = f"{column_name(self.column + self.columns - 1)}{self.row + self.rows - 1}"
        return first if first == last else f"{first}:{last}"
