"""A Word document from Markdown, with Word's own styles, so that it reads and can be changed like one a
person wrote."""

import io
from typing import Any

import docx
from docx.document import Document
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_BREAK
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Mm, Pt
from docx.text.paragraph import Paragraph

from .marks import Block, Run, numeric_columns, squared, under, words

MARGIN = 22  # millimetres
ROOM = 210 - 2 * MARGIN


def _clean(text: str) -> str:
    """XML takes no control characters."""
    return "".join(char for char in text if char in "\n\t" or char.isprintable() or not char.isascii())


def _write(paragraph: Paragraph, runs: list[Run], *, bold: bool = False) -> None:
    for run in runs:
        for index, line in enumerate(_clean(run.text).split("\n")):
            if index:
                paragraph.add_run().add_break(WD_BREAK.LINE)
            if line:
                part = paragraph.add_run(line)
                part.bold = run.bold or bold or None
                part.italic = run.italic or None


def _numbering(document: Document, start: int) -> int:
    """A numbered list of its own. Word goes on counting through all paragraphs of a style otherwise."""
    numbering = document.part.numbering_part.element
    style: Any = document.styles["List Number"].element
    used = style.pPr.numPr.numId.val
    abstract = next(num for num in numbering.num_lst if num.numId == used).abstractNumId.val
    num = numbering.add_num(abstract)
    num.add_lvlOverride(ilvl=0).add_startOverride(start)
    return int(num.numId)


def _item(document: Document, block: Block, number: int | None) -> None:
    deep = min(block.level, 2)
    style = ("List Number" if block.ordered else "List Bullet") + (f" {deep + 1}" if deep else "")
    paragraph = document.add_paragraph(style=style)
    if number is not None and not deep:
        marks: Any = paragraph._p.get_or_add_pPr().get_or_add_numPr()
        marks.get_or_add_numId().val = number
        marks.get_or_add_ilvl().val = 0
    _write(paragraph, block.runs)


def _table(document: Document, block: Block) -> None:
    rows = squared(block.rows)
    numeric = numeric_columns(rows)
    # Room by what a column holds: its longest word at least, and no column takes it all.
    shares = []
    for at in range(len(rows[0])):
        texts = [words(row[at]) for row in rows]
        longest = max((len(word) for text in texts for word in text.split()), default=1)
        shares.append(max(longest, min(max(map(len, texts)), 45), 4) + 2)
    table = document.add_table(rows=0, cols=len(rows[0]), style="Table Grid")
    table.autofit = False
    widths = [Mm(ROOM * share / sum(shares)) for share in shares]
    for column, width in zip(table.columns, widths, strict=True):
        column.width = width
    for index, row in enumerate(rows):
        cells = table.add_row().cells
        for at, runs in enumerate(row):
            cells[at].width = widths[at]
            paragraph = cells[at].paragraphs[0]
            paragraph.paragraph_format.space_after = Pt(2)
            if numeric[at]:
                paragraph.alignment = WD_ALIGN_PARAGRAPH.RIGHT
            _write(paragraph, runs, bold=index == 0)
    # The heading comes again on every page the table goes on over.
    mark = OxmlElement("w:tblHeader")
    mark.set(qn("w:val"), "true")
    table.rows[0]._tr.get_or_add_trPr().append(mark)
    document.add_paragraph().paragraph_format.space_after = Pt(4)


def write_docx(title: str, text: str, *, company: str) -> bytes:
    document = docx.Document()
    section = document.sections[0]
    section.page_width, section.page_height = Mm(210), Mm(297)
    section.left_margin = section.right_margin = section.top_margin = section.bottom_margin = Mm(MARGIN)
    document.core_properties.title = _clean(title.strip())[:250]
    document.core_properties.author = _clean(company)[:250]
    document.core_properties.comments = ""
    if title.strip():
        document.add_heading(_clean(title.strip()), level=0)
    number: int | None = None
    before: Block | None = None
    for block in under(title, text):
        if block.kind == "item":
            if block.ordered and not block.level:
                goes_on = before is not None and before.kind == "item" and block.number > 1
                if number is None or not goes_on:
                    number = _numbering(document, block.number)
            _item(document, block, number if block.ordered else None)
        elif block.kind == "heading":
            document.add_heading(level=min(block.level, 4))
            _write(document.paragraphs[-1], block.runs)
        elif block.kind == "table":
            _table(document, block)
        else:
            _write(document.add_paragraph(), block.runs)
        before = block
    out = io.BytesIO()
    document.save(out)
    return out.getvalue()
