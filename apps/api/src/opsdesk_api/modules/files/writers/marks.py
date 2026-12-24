"""Markdown as blocks: what a PDF and a Word document are written from.

Models write Markdown well, and it cannot say anything dangerous here: HTML stays the characters it is
written with, a picture becomes its description and a link its words with the address behind them.
"""

import re
from dataclasses import dataclass, field, replace
from typing import Literal

from markdown_it import MarkdownIt
from markdown_it.token import Token


@dataclass(frozen=True)
class Run:
    text: str
    bold: bool = False
    italic: bool = False


@dataclass
class Block:
    kind: Literal["heading", "paragraph", "item", "table"]
    runs: list[Run] = field(default_factory=list)
    # A heading's level, 1 to 6. How deep a list item stands, from 0.
    level: int = 0
    ordered: bool = False
    # The number of an item in a numbered list.
    number: int = 0
    # A table's rows, each a list of cells. The first is its heading.
    rows: list[list[list[Run]]] = field(default_factory=list)

    @property
    def text(self) -> str:
        return words(self.runs)


def words(runs: list[Run]) -> str:
    return "".join(run.text for run in runs)


MARKDOWN = MarkdownIt("commonmark", {"html": False}).enable("table")


def _runs(token: Token) -> list[Run]:
    runs: list[Run] = []
    bold = italic = 0
    links: list[tuple[str, int]] = []

    def add(text: str) -> None:
        run = Run(text, bold > 0, italic > 0)
        if runs and replace(runs[-1], text="") == replace(run, text=""):
            runs[-1] = replace(run, text=runs[-1].text + text)
        elif text:
            runs.append(run)

    for child in token.children or []:
        if child.type == "strong_open":
            bold += 1
        elif child.type == "strong_close":
            bold -= 1
        elif child.type == "em_open":
            italic += 1
        elif child.type == "em_close":
            italic -= 1
        elif child.type in ("softbreak", "hardbreak"):
            add("\n")  # an address or a signature is written line by line, and stays so
        elif child.type == "link_open":
            links.append((str(child.attrGet("href") or ""), len(words(runs))))
        elif child.type == "link_close":
            address, began = links.pop()
            shown = words(runs)[began:]
            if address and address.removeprefix("mailto:") != shown:
                add(f" ({address.removeprefix('mailto:')})")
        else:  # text, code, and a picture's description
            add(child.content)
    return runs


def blocks_of(text: str) -> list[Block]:
    blocks: list[Block] = []
    # The lists that are open, outermost first: whether each is numbered, and its next number.
    lists: list[tuple[bool, int]] = []
    fresh = False  # the next paragraph begins a list item
    heading = 0
    table: list[list[list[Run]]] | None = None
    for token in MARKDOWN.parse(text.replace("\r\n", "\n")):
        kind = token.type
        if kind in ("bullet_list_open", "ordered_list_open"):
            lists.append((kind == "ordered_list_open", int(token.attrGet("start") or 1)))
        elif kind in ("bullet_list_close", "ordered_list_close"):
            lists.pop()
        elif kind == "list_item_open":
            fresh = True
        elif kind == "heading_open":
            heading = int(token.tag[1:])
        elif kind == "heading_close":
            heading = 0
        elif kind == "table_open":
            table = []
        elif kind == "table_close":
            if table:
                blocks.append(Block("table", rows=table))
            table = None
        elif kind == "tr_open" and table is not None:
            table.append([])
        elif kind == "inline":
            runs = _runs(token)
            if table is not None:
                table[-1].append(runs)
            elif heading:
                blocks.append(Block("heading", runs, level=heading))
            elif lists and fresh:
                ordered, number = lists[-1]
                lists[-1] = (ordered, number + 1)
                blocks.append(
                    Block("item", runs, level=len(lists) - 1, ordered=ordered, number=number if ordered else 0)
                )
                fresh = False
            elif words(runs).strip():
                blocks.append(Block("paragraph", runs))
        elif kind in ("fence", "code_block") and token.content.strip():
            blocks.append(Block("paragraph", [Run(token.content.rstrip())]))
    return blocks


def under(title: str, text: str) -> list[Block]:
    """The blocks of a document called ``title``: without a first heading that only says the title again."""
    blocks = blocks_of(text)
    if blocks and blocks[0].kind == "heading" and blocks[0].text.strip().casefold() == title.strip().casefold():
        return blocks[1:]
    return blocks


NUMBER = re.compile(
    r"^[-+(]?\s*(?:₹|Rs\.?|INR|\$|€|£)?\s*[-+]?[\d,]*\.?\d+\s*\)?\s*%?(?:\s*(?:Cr|Dr))?$", re.IGNORECASE
)
NOTHING = ("", "-", "\u2013", "\u2014")


def squared(rows: list[list[list[Run]]]) -> list[list[list[Run]]]:
    """A table's rows, all as long as the longest."""
    across = max(len(row) for row in rows)
    return [[*row, *([[]] * (across - len(row)))] for row in rows]


def numeric_columns(rows: list[list[list[Run]]]) -> list[bool]:
    """Which columns of a squared table hold numbers, and so stand to the right. A column of codes ("0904")
    does not: a number does not begin with a zero."""
    columns = []
    for at in range(len(rows[0])):
        held = [text for row in rows[1:] if (text := words(row[at]).strip()) not in NOTHING]
        columns.append(bool(held) and all(NUMBER.match(text) and not re.match(r"0\d", text) for text in held))
    return columns


def plain_text(title: str, text: str) -> str:
    """The same content as a text file: no marks, and tables with a line per row."""
    lines = [title.strip(), "=" * min(len(title.strip()), 60), ""] if title.strip() else []
    before = ""
    for block in under(title, text):
        if lines and lines[-1] and not (block.kind == "item" and before == "item"):
            lines.append("")
        if block.kind == "table":
            lines += [" | ".join(" ".join(words(cell).split()) for cell in row) for row in block.rows]
        elif block.kind == "item":
            mark = f"{block.number}." if block.ordered else "-"
            lines.append(f"{'  ' * block.level}{mark} {block.text}")
        else:
            lines.append(block.text)
        before = block.kind
    return "\n".join(lines).strip() + "\n"
