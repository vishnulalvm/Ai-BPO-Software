"""A PDF from Markdown: A4, a title, headings, lists and tables, the company's name and page numbers below.

The letters are built in (Noto Sans, which has ₹). The font also holds letters of scripts that need
joining, such as Devanagari, and this writer would set them wrongly. So a script it cannot write is refused
by its name, not by whether the font has the letter.
"""

import io
import unicodedata
from functools import cache
from pathlib import Path
from typing import Any
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle
from reportlab.lib.units import mm
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen.canvas import Canvas
from reportlab.platypus import Flowable, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from . import UnwritableError
from .marks import Block, Run, numeric_columns, squared, under, words

FONTS = Path(__file__).parent / "fonts"
FONT = "OpsdeskSans"
INK = colors.HexColor("#17171c")
QUIET = colors.HexColor("#5f6068")
LINE = colors.HexColor("#d9dae0")
SHADE = colors.HexColor("#f3f4f7")
MARGIN = 20 * mm
PADDING = 6  # what the library leaves free inside the margins
WIDTH = A4[0] - 2 * MARGIN - 2 * PADDING

# Signs the font does not have, as words that say the same.
SIGNS = str.maketrans(
    {
        "→": "->",
        "←": "<-",
        "⇒": "=>",
        "≤": "<=",
        "≥": ">=",
        "≠": "!=",
        "≈": "~",
        "✓": "Yes",
        "✔": "Yes",
        "✗": "No",
        "✘": "No",
        "☐": "[ ]",
        "☑": "[x]",
        "☒": "[x]",
        "\u2212": "-",
        "\u00a0": " ",
        "\u202f": " ",
        "\u2011": "-",
    }
)
SCRIPTS = ("LATIN", "GREEK", "CYRILLIC")


@cache
def _letters() -> frozenset[int]:
    """Makes the font known to the library, once per process. The characters it has."""
    faces = {"": "Regular", "-Bold": "Bold", "-Italic": "Italic", "-BoldItalic": "BoldItalic"}
    for ending, file in faces.items():
        pdfmetrics.registerFont(TTFont(f"{FONT}{ending}", str(FONTS / f"NotoSans-{file}.ttf")))
    pdfmetrics.registerFontFamily(
        FONT, normal=FONT, bold=f"{FONT}-Bold", italic=f"{FONT}-Italic", boldItalic=f"{FONT}-BoldItalic"
    )
    face: Any = pdfmetrics.getFont(FONT).face
    return frozenset(face.charToGlyph)


def writable(text: str) -> str:
    """The text with what the font has. Raises ``UnwritableError`` for a script it cannot write."""
    letters, out = _letters(), []
    for char in unicodedata.normalize("NFC", text).translate(SIGNS):
        if char in "\n\t":
            out.append("\n" if char == "\n" else " ")
        elif unicodedata.category(char)[0] in "LM" and unicodedata.category(char) not in ("Lm", "Mn", "Lo"):
            name = unicodedata.name(char, "")
            if not name.startswith(SCRIPTS) or ord(char) not in letters:
                raise _refused(name)
            out.append(char)
        elif unicodedata.category(char) in ("Lo", "Mc", "Mn", "Lm"):
            name = unicodedata.name(char, "")
            if char in "ªº":
                out.append(char)
            elif name.startswith(("COMBINING", "MODIFIER", "VARIATION")):
                continue
            else:
                raise _refused(name)
        elif ord(char) in letters:
            out.append(char)
        # Anything else is decoration (an emoji, a box): the words stand without it.
    return "".join(out)


def _refused(name: str) -> UnwritableError:
    script = name.split(" ")[0].capitalize() if name else "these"
    return UnwritableError(
        f"A PDF can hold English and ₹, not {script} letters. Make it a Word document (.docx) instead, "
        "which holds every script."
    )


def _markup(runs: list[Run]) -> str:
    """Runs in the library's own small markup. Everything that came from outside is escaped: the markup can
    fetch pictures, and only ``b``, ``i`` and ``br`` are ever written here."""
    parts = []
    for run in runs:
        text = escape(writable(run.text)).replace("\n", "<br/>")
        if run.italic:
            text = f"<i>{text}</i>"
        parts.append(f"<b>{text}</b>" if run.bold else text)
    return "".join(parts)


def _style(size: float, *, bold: bool = False, **more: Any) -> ParagraphStyle:
    return ParagraphStyle(
        f"s{size}{bold}{sorted(more.items(), key=str)}",
        fontName=f"{FONT}-Bold" if bold else FONT,
        fontSize=size,
        leading=size * 1.45,
        textColor=more.pop("textColor", INK),
        splitLongWords=True,
        **more,
    )


def _table(block: Block) -> Table:
    rows = squared(block.rows)
    across = len(rows[0])
    size = 9.0 if across <= 6 else 7.5 if across <= 9 else 6.5
    left, head = _style(size), _style(size, bold=True)
    right = _style(size, alignment=TA_RIGHT)
    right_head = _style(size, bold=True, alignment=TA_RIGHT)
    numeric = numeric_columns(rows)

    # Each column gets room by what is in it: its longest word at least, more the more it holds.
    def wide(text: str) -> float:
        return float(pdfmetrics.stringWidth(text, f"{FONT}-Bold", size))

    pad = 10.0
    least, full = [], []
    for column in range(across):
        texts = [writable(words(row[column])) for row in rows]
        least.append(pad + max((wide(word) for text in texts for word in text.split()), default=0))
        full.append(pad + max((wide(line) for text in texts for line in text.split("\n")), default=0))
    if sum(full) <= WIDTH:
        spare = (WIDTH - sum(full)) / across
        widths = [one + spare for one in full]
    else:
        floor = [min(one, WIDTH / across) for one in least]
        wanted = [max(one - low, 0) for one, low in zip(full, floor, strict=True)]
        spare = WIDTH - sum(floor)
        widths = [low + spare * want / (sum(wanted) or 1) for low, want in zip(floor, wanted, strict=True)]

    data = [
        [
            Paragraph(
                _markup(cell),
                (right_head if numeric[column] else head) if index == 0 else (right if numeric[column] else left),
            )
            for column, cell in enumerate(row)
        ]
        for index, row in enumerate(rows)
    ]
    return Table(
        data,
        colWidths=widths,
        repeatRows=1,
        splitInRow=1,  # a cell longer than a page goes on over the next one
        style=TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), SHADE),
                ("LINEBELOW", (0, 0), (-1, -1), 0.5, LINE),
                ("LINEABOVE", (0, 0), (-1, 0), 0.5, LINE),
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), pad / 2),
                ("RIGHTPADDING", (0, 0), (-1, -1), pad / 2),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
            ]
        ),
    )


HEADINGS = {1: 15.0, 2: 13.0, 3: 11.5}


def _flow(title: str, text: str) -> list[Flowable]:
    flow: list[Flowable] = []
    if title.strip():
        flow.append(Paragraph(_markup([Run(title.strip())]), _style(20, bold=True, spaceAfter=10)))
    for block in under(title, text):
        if block.kind == "heading":
            size = HEADINGS.get(block.level, 10.5)
            flow.append(
                Paragraph(_markup(block.runs), _style(size, bold=True, spaceBefore=10, spaceAfter=4, keepWithNext=1))
            )
        elif block.kind == "item":
            indent = 14 * (min(block.level, 5) + 1)
            mark = f"{block.number}." if block.ordered else "•"
            style = _style(10, leftIndent=indent + 6, bulletIndent=indent - 8, bulletFontName=FONT, spaceAfter=3)
            flow.append(Paragraph(_markup(block.runs), style, bulletText=mark))
        elif block.kind == "table":
            flow += [Spacer(1, 4), _table(block), Spacer(1, 10)]
        else:
            flow.append(Paragraph(_markup(block.runs), _style(10, spaceAfter=7)))
    return flow


def write_pdf(title: str, text: str, *, company: str) -> bytes:
    """Raises ``UnwritableError`` when the text has a script a PDF cannot hold."""
    _letters()
    flow = _flow(title, text)
    try:
        below = writable(company)
    except UnwritableError:
        below = ""  # the company's own name in another script is no reason to refuse the document

    class Numbered(Canvas):  # type: ignore[misc]  # the library has no types
        """Writes the foot of every page at the end, when it is known how many there are."""

        def __init__(self, *args: Any, **more: Any) -> None:
            super().__init__(*args, **more)
            self._pages: list[dict[str, Any]] = []

        def showPage(self) -> None:  # noqa: N802 (the library's name)
            self._pages.append(dict(self.__dict__))
            self._startPage()

        def save(self) -> None:
            for number, page in enumerate(self._pages, start=1):
                self.__dict__.update(page)
                self.setFont(FONT, 8)
                self.setFillColor(QUIET)
                self.drawString(MARGIN + PADDING, 11 * mm, below[:90])
                self.drawRightString(A4[0] - MARGIN - PADDING, 11 * mm, f"Page {number} of {len(self._pages)}")
                super().showPage()
            super().save()

    out = io.BytesIO()
    document = SimpleDocTemplate(
        out,
        pagesize=A4,
        leftMargin=MARGIN,
        rightMargin=MARGIN,
        topMargin=MARGIN,
        bottomMargin=MARGIN,
        title=title.strip(),
        author=company,
        creator="Opsdesk",
    )
    document.build(flow or [Spacer(1, 1)], canvasmaker=Numbered)
    return out.getvalue()
