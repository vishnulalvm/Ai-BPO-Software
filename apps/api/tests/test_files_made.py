"""The files agents create: what is written into them, and what a screen is given to show of any file."""

import csv
import io
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import docx
import pypdf
import pytest
from fastapi import FastAPI
from openpyxl import load_workbook

from opsdesk_api.core.db import Database
from opsdesk_api.modules.files.preview import grouped, shown, view
from opsdesk_api.modules.files.writers import UnwritableError
from opsdesk_api.modules.files.writers.marks import blocks_of, numeric_columns, plain_text, squared
from opsdesk_api.modules.files.writers.pdf import write_pdf
from opsdesk_api.modules.files.writers.word import write_docx
from opsdesk_api.modules.files.writers.workbook import Column, Sheet, number_of, write_xlsx
from opsdesk_api.modules.identity.enums import Role

from .conftest import Member, add_member
from .files import document, email, image, invoice_pdf, upload, workbook

QUOTATION = """# Quotation QT-114

**To:** Shree Balaji Traders
12, MG Road, Pune

| Item | HSN | Amount |
|---|---|---:|
| Black pepper | 0904 | ₹31,000.00 |
| **Total** | | ₹31,000.00 |

## Terms

1. Payment within *15 days*
   - by bank transfer
2. Delivery in 4 days

Then:

1. First again

See [our site](https://example.com) <b>as it is</b> ![logo](http://169.254.169.254/logo.png)
"""


def seen(tmp_path: Path, name: str, data: bytes) -> dict[str, Any]:
    path = tmp_path / "file"
    path.write_bytes(data)
    found = view(path, name)
    assert found is not None
    return found


# Writing


def test_markdown_becomes_blocks() -> None:
    blocks = blocks_of(QUOTATION)

    assert [(block.kind, block.level, block.ordered, block.number) for block in blocks] == [
        ("heading", 1, False, 0),
        ("paragraph", 0, False, 0),
        ("table", 0, False, 0),
        ("heading", 2, False, 0),
        ("item", 0, True, 1),
        ("item", 1, False, 0),
        ("item", 0, True, 2),
        ("paragraph", 0, False, 0),
        ("item", 0, True, 1),
        ("paragraph", 0, False, 0),
    ]
    assert blocks[1].text == "To: Shree Balaji Traders\n12, MG Road, Pune"
    assert [run.bold for run in blocks[1].runs] == [True, False]
    # HTML stays the characters it was written with, a link shows its address, a picture is its description.
    assert blocks[-1].text == "See our site (https://example.com) <b>as it is</b> logo"
    # Amounts stand to the right. Codes do not, though they are digits.
    assert numeric_columns(squared(blocks[2].rows)) == [False, False, True]


def test_a_pdf_holds_the_words_the_company_and_the_page_numbers() -> None:
    long = QUOTATION + "\n\n" + "\n\n".join(f"Paragraph {number}. " + "word " * 60 for number in range(40))
    pages = pypdf.PdfReader(io.BytesIO(write_pdf("Quotation QT-114", long, company="Northstar & Sons"))).pages

    first = pages[0].extract_text()
    assert first.count("Quotation QT-114") == 1  # the title is not said twice
    assert "₹31,000.00" in first
    assert "<b>as it is</b>" in first
    assert f"Page 1 of {len(pages)}" in first
    assert "Northstar & Sons" in first
    assert len(pages) > 2
    assert "Paragraph 39" in pages[-1].extract_text()


def test_a_pdf_takes_a_table_longer_than_a_page_and_a_cell_longer_than_a_page() -> None:
    rows = "".join(f"| {number} | Party {number} | ₹{number * 1000:,} |\n" for number in range(1, 90))
    text = f"| No | Party | Amount |\n|---|---|---|\n{rows}| 90 | {'long ' * 3000}| 1 |\n"

    pages = pypdf.PdfReader(io.BytesIO(write_pdf("Register", text, company="N"))).pages

    # The heading comes again on every page.
    assert all("Party Amount" in " ".join(page.extract_text().split()) for page in pages[:3])


@pytest.mark.parametrize(
    ("text", "script"), [("नमस्ते", "Devanagari"), ("മലയാളം", "Malayalam"), ("中文", "Cjk"), ("مرحبا", "Arabic")]
)
def test_a_pdf_refuses_a_script_it_cannot_write(text: str, script: str) -> None:
    with pytest.raises(UnwritableError, match=rf"not {script} letters. Make it a Word document"):
        write_pdf("Letter", f"Dear all, {text}", company="Northstar")


def test_a_pdf_writes_signs_it_does_not_have_as_words_and_drops_decoration() -> None:
    data = write_pdf("Café Größe", "a → b ≤ c ✓ 😀 done €5 ½", company="कंपनी")
    text = pypdf.PdfReader(io.BytesIO(data)).pages[0].extract_text()
    assert "Café Größe" in text
    assert "a -> b <= c Yes" in text
    assert "done €5 ½" in text


def test_a_word_document_uses_words_own_styles() -> None:
    data = write_docx("Quotation QT-114", QUOTATION + "\n\nनमस्ते", company="Northstar")
    made = docx.Document(io.BytesIO(data))

    styles = [(p.style.name, p.text) for p in made.paragraphs if p.text]  # type: ignore[union-attr]
    assert styles[0] == ("Title", "Quotation QT-114")
    assert ("Heading 2", "Terms") in styles
    assert ("List Bullet 2", "by bank transfer") in styles
    assert styles[-1] == ("Normal", "नमस्ते")
    assert [cell.text for cell in made.tables[0].rows[1].cells] == ["Black pepper", "0904", "₹31,000.00"]
    # The second numbered list begins at 1 again: it is a list of its own.
    lists = [p._p.pPr.numPr.numId.val for p in made.paragraphs if p.style.name == "List Number"]  # type: ignore[union-attr]
    assert lists[0] == lists[1] != lists[2]


def test_a_text_file_has_no_marks() -> None:
    text = plain_text("Terms", "# Terms\n\nPay **soon**.\n\n1. One\n2. Two\n\n| A | B |\n|---|---|\n| 1 | 2 |")
    assert text == "Terms\n=====\n\nPay soon.\n\n1. One\n2. Two\n\nA | B\n1 | 2\n"


BILLS = Sheet(
    "Bills: Dec/26",
    [
        Column("Vendor"),
        Column("Date", "date"),
        Column("Account"),
        Column("Qty", "number", True),
        Column("GST", "percent"),
        Column("Amount", "rupees", True),
    ],
    [
        ["Shree Balaji", "2026-12-02", "001234567890123456", "12", "18%", "₹1,25,000.50"],
        ['=HYPERLINK("http://x")', "soon", "0099", "2.5", "5", "(500)"],
        ["C", "", "", "", "", "n/a"],
    ],
)


def test_a_workbook_holds_values_and_never_a_formula() -> None:
    written = write_xlsx([BILLS, Sheet("bills Dec 26", [Column("A")], [])], title="Bills", company="Northstar")
    book = load_workbook(io.BytesIO(written.data))
    page = book["Bills Dec 26"]

    assert book.sheetnames == ["Bills Dec 26", "bills Dec 26 (2)"]
    assert page["A3"].value == '=HYPERLINK("http://x")'
    assert page["A3"].data_type == "s"
    assert page["B2"].value.date() == date(2026, 12, 2)
    # A long number is a text, or Excel would round it.
    assert page["C2"].value == "001234567890123456"
    assert (page["E2"].value, page["F2"].value) == (0.18, 125000.5)
    # The total is worked out here. What is not an amount stays as it was written, and is said.
    assert (page["A5"].value, page["D5"].value, page["F5"].value) == ("Total", 14.5, 124500.5)
    assert page["F4"].value == "n/a"
    assert written.odd == [("Bills Dec 26", "Date", 1), ("Bills Dec 26", "Amount", 1)]
    assert page.freeze_panes == "A2"


@pytest.mark.parametrize(
    ("text", "number"),
    [
        ("₹1,25,000.50", "125000.50"),
        ("Rs. 500", "500"),
        ("(1,200)", "-1200"),
        ("-3", "-3"),
        ("12%", "12"),
        ("1234567890123456", None),
        ("12 bags", None),
        ("", None),
        ("1.2.3", None),
    ],
)
def test_what_counts_as_a_number(text: str, number: str | None) -> None:
    assert number_of(text) == (Decimal(number) if number else None)


# Showing


def test_a_workbook_is_shown_as_excel_shows_it(tmp_path: Path) -> None:
    found = seen(tmp_path, "bills.xlsx", write_xlsx([BILLS]).data)

    assert found["kind"] == "sheet"
    (sheet,) = found["sheets"]
    assert sheet["rows"] == [
        ["Vendor", "Date", "Account", "Qty", "GST", "Amount"],
        ["Shree Balaji", "02 Dec 2026", "001234567890123456", "12.0", "18%", "₹1,25,000.50"],
        ['=HYPERLINK("http://x")', "soon", "0099", "2.5", "5%", "-₹500.00"],
        ["C", "", "", "", "", "n/a"],
        ["Total", "", "", "14.5", "", "₹1,24,500.50"],
    ]
    assert (sheet["header"], sheet["numeric"], sheet["total"], sheet["more"]) == (1, [3, 4, 5], True, False)


def test_a_long_workbook_is_cut_and_says_so(tmp_path: Path) -> None:
    rows: list[list[Any]] = [["No", "Name"], *([number, "x"] for number in range(1200))]
    found = seen(tmp_path, "long.xlsx", workbook({"All": rows, "Hidden": [["secret"]]}, hidden=["Hidden"]))
    (sheet,) = found["sheets"]
    assert (len(sheet["rows"]), sheet["more"], sheet["total"]) == (1000, True, False)


def test_a_csv_is_a_sheet(tmp_path: Path) -> None:
    out = io.StringIO()
    csv.writer(out, delimiter=";").writerows([["Party", "Due"], ["A; B", "1,200.00"], ["C", "300"]])
    (sheet,) = seen(tmp_path, "due.csv", out.getvalue().encode())["sheets"]
    assert (sheet["name"], sheet["rows"][1], sheet["numeric"]) == ("due", ["A; B", "1,200.00"], [1])


def test_a_word_document_is_shown_as_blocks(tmp_path: Path) -> None:
    found = seen(tmp_path, "q.docx", write_docx("Quotation QT-114", QUOTATION, company="Northstar"))
    blocks = found["blocks"]

    assert found["kind"] == "document"
    assert [(b["kind"], b["level"], b["ordered"]) for b in blocks[:7]] == [
        ("heading", 1, False),
        ("paragraph", 0, False),
        ("table", 0, False),
        ("heading", 3, False),
        ("item", 0, True),
        ("item", 1, False),
        ("item", 0, True),
    ]
    assert blocks[1]["runs"][0] == {"text": "To:", "bold": True, "italic": False}
    assert blocks[2]["rows"][1] == ["Black pepper", "0904", "₹31,000.00"]
    # One a person wrote, too.
    theirs = seen(tmp_path, "note.docx", document(["Hello"], table=[["A", "B"]]))
    assert [b["kind"] for b in theirs["blocks"]] == ["paragraph", "table"]


def test_texts_and_emails_are_shown_as_text(tmp_path: Path) -> None:
    assert seen(tmp_path, "a.txt", b"one\n\n\n  two")["text"] == "one\n\n\n  two"
    long = seen(tmp_path, "b.txt", b"x" * 300_000)
    assert (len(long["text"]), long["more"]) == (200_000, True)
    path = tmp_path / "pdf"
    path.write_bytes(invoice_pdf())
    assert view(path, "invoice.pdf") is None


@pytest.mark.parametrize(
    ("value", "number_format", "text"),
    [
        (12500000, '[>=10000000]"₹"##\\,##\\,##\\,##0.00', "₹1,25,00,000.00"),
        (1234.5, "#,##0.00", "1,234.50"),
        (0.125, "0.0%", "12.5%"),
        (0.5, "0%", "50%"),
        (7, "General", "7"),
        (2.50, "General", "2.5"),
        (True, "General", "TRUE"),
        (float("inf"), "0.00", "inf"),
        (None, "General", ""),
    ],
)
def test_a_cell_is_shown_by_its_format(value: Any, number_format: str, text: str) -> None:
    assert shown(value, number_format) == text


def test_thousands_the_indian_way() -> None:
    assert [grouped(Decimal(n), 0, indian=True) for n in (999, 1000, 100000, -1234567)] == [
        "999",
        "1,000",
        "1,00,000",
        "-12,34,567",
    ]


# Over HTTP


@pytest.mark.usefixtures("clean_database")
async def test_a_file_can_be_previewed_by_whoever_may_open_it(demo: Member, acme: Member, admin_db: Database) -> None:
    sheet = await upload(demo, "bills.xlsx", workbook({"Bills": [["Vendor", "Amount"], ["A", 1200]]}))
    letter = await upload(demo, "mail.eml", email())

    found = await demo.get(f"/files/{sheet['id']}/preview")
    assert found["sheets"][0]["rows"] == [["Vendor", "Amount"], ["A", "1200"]]
    assert (found["kind"], found["text"], found["blocks"]) == ("sheet", None, [])
    assert "Subject" in (await demo.get(f"/files/{letter['id']}/preview"))["text"]
    assert (sheet["made"], sheet["agentId"]) == (False, None)

    # Not a member of another company, and not a colleague: it is on no task yet.
    await acme.get(f"/files/{sheet['id']}/preview", expect=404)
    await add_member(admin_db, demo.company_id, "omar@example.com", Role.OPERATOR)
    await demo.as_("omar").get(f"/files/{sheet['id']}/preview", expect=404)


@pytest.mark.usefixtures("clean_database")
async def test_what_a_browser_shows_itself_has_no_preview(demo: Member) -> None:
    for name, data in (("invoice.pdf", invoice_pdf()), ("photo.png", image())):
        file = await upload(demo, name, data)
        refused = await demo.get(f"/files/{file['id']}/preview", expect=422)
        assert refused["type"].endswith("no-preview")


@pytest.mark.real_reader
@pytest.mark.usefixtures("clean_database")
async def test_a_preview_is_read_in_a_process_of_its_own(demo: Member, app: FastAPI) -> None:
    file = await upload(demo, "note.docx", document(["Hello there"]))
    found = await demo.get(f"/files/{file['id']}/preview")
    assert found["blocks"][0]["runs"][0]["text"] == "Hello there"
    app.state.intake.check_seconds = 0.001
    late = await demo.get(f"/files/{file['id']}/preview", expect=503)
    assert "download it" in late["detail"]
