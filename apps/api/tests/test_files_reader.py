"""What a file is and what it says: the kinds Opsdesk takes, and the reader of each."""

import io
import zipfile
from pathlib import Path

import pytest
from PIL import Image

from opsdesk_api.modules.files import reader
from opsdesk_api.modules.files.enums import FileKind
from opsdesk_api.modules.files.kinds import clean_name, extension_of, format_of, safe_name, size_words
from opsdesk_api.modules.files.reader import (
    DAMAGED,
    LEFT_OUT,
    TOO_LONG,
    CheckFailedError,
    Found,
    read,
    read_apart,
    tidy,
)

from .files import INVOICE_LINES, document, email, image, invoice_pdf, locked_pdf, pdf, workbook


def found(tmp_path: Path, name: str, data: bytes, *, view: bool = False) -> Found:
    path = tmp_path / "upload"
    path.write_bytes(data)
    return read(path, name, tmp_path / "view.jpg" if view else None)


# Names


def test_the_end_of_a_name_says_what_a_file_claims_to_be() -> None:
    assert [format_of(name).kind for name in ("a.PDF", "b.jpeg", "c.xlsx", "d.txt", "e.eml")] == [  # type: ignore[union-attr]
        FileKind.PDF,
        FileKind.IMAGE,
        FileKind.SHEET,
        FileKind.DOCUMENT,
        FileKind.EMAIL,
    ]
    assert format_of("run.exe") is None
    assert format_of("invoice") is None
    assert format_of(".pdf") is None  # a name that is only an ending
    assert extension_of("statement.March.CSV") == ".csv"


def test_a_name_is_kept_without_its_folders_and_control_characters() -> None:
    assert clean_name("C:\\Users\\asha\\Invoices\\INV 204.pdf") == "INV 204.pdf"
    assert clean_name("../../etc/passwd.txt") == "passwd.txt"
    assert clean_name("in\x00voice\n.pdf") == "invoice.pdf"
    assert clean_name("  बिल 204.pdf ") == "बिल 204.pdf"
    assert clean_name(" . ") == ""
    long = clean_name("x" * 400 + ".pdf")
    assert (len(long), long[-4:]) == (255, ".pdf")


def test_a_storage_key_holds_plain_characters_only() -> None:
    assert safe_name("INV 204 (final).pdf") == "INV-204--final.pdf"
    assert safe_name("बिल.pdf") == "file.pdf"
    assert safe_name("notes.exe") == "notes"  # an ending Opsdesk does not take is not kept
    assert len(safe_name("x" * 300 + ".xlsx")) == 85


def test_sizes_are_said_in_words() -> None:
    assert [size_words(size) for size in (871, 184_320, 3_400_000)] == ["871 bytes", "184 KB", "3.4 MB"]


# PDFs


def test_a_pdf_gives_its_text_page_by_page(tmp_path: Path) -> None:
    got = found(tmp_path, "invoice.pdf", pdf(INVOICE_LINES, "Terms: 30 days"))

    assert (got.problem, got.pages, got.view) == (None, 2, False)
    assert got.text.startswith("[Page 1]\nTAX INVOICE\nShree Balaji Traders, Pune\nGSTIN: 27AAPFU0939F1ZV")
    assert got.text.endswith("[Page 2]\nTerms: 30 days")
    assert len(got.sha256) == 64


def test_a_scan_has_pages_and_no_text(tmp_path: Path) -> None:
    got = found(tmp_path, "scan.pdf", pdf("", "", ""))

    assert (got.problem, got.pages, got.text) == (None, 3, "")


def test_a_pdf_with_a_password_is_refused(tmp_path: Path) -> None:
    got = found(tmp_path, "statement.pdf", locked_pdf())

    assert got.problem == "is protected with a password. Remove the password, then attach it again."
    assert got.sha256  # what was refused is still on record


def test_a_damaged_pdf_is_refused(tmp_path: Path) -> None:
    assert found(tmp_path, "invoice.pdf", b"%PDF-1.7\n" + b"\x00garbage" * 50).problem == DAMAGED
    assert found(tmp_path, "invoice.pdf", invoice_pdf()[:300]).problem == DAMAGED


# What a file says it is, and what it is


@pytest.mark.parametrize(
    ("name", "data", "problem"),
    [
        ("invoice.pdf", b"MZ\x90\x00" + b"\x00" * 64, "is not a PDF, although its name says so."),
        ("photo.png", b"\xff\xd8\xff\xe0" + b"\x00" * 64, "is not a PNG image, although its name says so."),
        ("photo.jpg", b"GIF89a" + b"\x00" * 64, "is not a JPEG image, although its name says so."),
        ("photo.heic", b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 64, "is not a HEIC image, although its name says so."),
        ("sales.xlsx", b"col1,col2\n1,2\n", "is not an Excel workbook, although its name says so."),
        ("notes.txt", b"\x7fELF\x02\x01\x01\x00" + b"\x00" * 64, "is not a text file, although its name says so."),
        ("sales.csv", b"PK\x03\x04\x00\x00\x00\x00", "is not a CSV file, although its name says so."),
        ("mail.eml", b"just some words\nand more of them\n", "is not an email, although its name says so."),
        ("empty.pdf", b"", "is empty."),
        ("blank.txt", b"  \n\n ", "is empty."),
        ("run.exe", b"MZ", "is of a kind Opsdesk does not read."),
    ],
)
def test_a_file_that_is_not_what_its_name_says_is_refused(tmp_path: Path, name: str, data: bytes, problem: str) -> None:
    assert found(tmp_path, name, data).problem == problem


def test_an_office_file_with_a_password_is_refused(tmp_path: Path) -> None:
    ole = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1" + b"\x00" * 512

    assert found(tmp_path, "salaries.xlsx", ole).problem == (
        "is protected with a password, or is in an old Office format. "
        "Save it as .xlsx without a password, then attach it again."
    )
    assert ".docx without a password" in (found(tmp_path, "offer.docx", ole).problem or "")


# Images


@pytest.mark.parametrize(
    ("name", "kind"), [("a.png", "PNG"), ("a.jpg", "JPEG"), ("a.webp", "WEBP"), ("a.heic", "HEIF"), ("a.HEIF", "HEIF")]
)
def test_an_image_gets_a_jpeg_to_look_at(tmp_path: Path, name: str, kind: str) -> None:
    got = found(tmp_path, name, image(kind, size=(3000, 1500)), view=True)

    assert (got.problem, got.text, got.pages, got.view) == (None, "", 1, True)
    with Image.open(tmp_path / "view.jpg") as view:
        assert (view.format, view.size, view.mode) == ("JPEG", (2000, 1000), "RGB")


def test_a_see_through_image_is_seen_on_white(tmp_path: Path) -> None:
    clear = Image.new("RGBA", (40, 40), (0, 0, 0, 0))
    out = io.BytesIO()
    clear.save(out, "PNG")

    found(tmp_path, "stamp.png", out.getvalue(), view=True)

    with Image.open(tmp_path / "view.jpg") as view:
        assert view.getpixel((20, 20)) == (255, 255, 255)


def test_an_image_under_another_images_name_is_refused(tmp_path: Path) -> None:
    got = found(tmp_path, "photo.webp", b"RIFF\x00\x00\x00\x00WEBP" + b"\x00" * 64, view=True)
    assert got.problem == DAMAGED

    # The first bytes say JPEG, and so does the name: only opening it shows that it is cut off.
    assert found(tmp_path, "photo.jpg", image("JPEG")[:200], view=True).problem == DAMAGED


def test_an_image_too_large_to_open_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(reader, "PIXELS_MAX", 1000)

    got = found(tmp_path, "poster.png", image("PNG", size=(200, 200)), view=True)

    assert got.problem == "is too large as a picture. Make it smaller, then attach it again."


# Workbooks, documents, emails, text


def test_a_workbook_gives_its_visible_sheets_as_rows(tmp_path: Path) -> None:
    data = workbook(
        {
            "Sales": [["Date", "Party", "Amount"], ["2026-12-01", "Shree Balaji", 18400.5], [None, None, None]],
            "Working": [["do not read"]],
            "Blank": [],
        },
        hidden=["Working"],
    )

    got = found(tmp_path, "sales.xlsx", data)

    assert (got.problem, got.pages) == (None, 2)
    assert got.text == (
        "[Sheet “Sales”]\nDate | Party | Amount\n2026-12-01 | Shree Balaji | 18400.5\n\n[Sheet “Blank”]\n(empty)"
    )


def test_a_long_sheet_is_read_as_far_as_opsdesk_reads(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(reader, "ROWS_READ", 3)
    monkeypatch.setattr(reader, "SHEETS_READ", 1)

    got = found(tmp_path, "ledger.xlsx", workbook({"A": [[n] for n in range(10)], "B": [["x"]], "C": [["y"]]}))

    assert got.text == "[Sheet “A”]\n0\n1\n2\n[More rows follow that were not read.]\n\n[2 more sheets were not read.]"
    assert got.pages == 3


def test_a_workbook_with_nothing_in_it_is_refused(tmp_path: Path) -> None:
    assert found(tmp_path, "empty.xlsx", workbook({"Sheet1": []})).problem == "is empty."


def test_a_zip_that_is_no_workbook_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("readme.txt", "hello")
    assert (
        found(tmp_path, "sales.xlsx", out.getvalue()).problem == "is not an Excel workbook, although its name says so."
    )
    assert found(tmp_path, "sales.xlsx", b"PK\x03\x04" + b"\x00" * 40).problem == DAMAGED
    assert found(tmp_path, "offer.docx", workbook({"A": [[1]]})).problem == (
        "is not a Word document, although its name says so."
    )

    # A small file that unpacks to something huge is not unpacked at all.
    monkeypatch.setattr(reader, "UNPACKED_MAX", 100)
    assert found(tmp_path, "sales.xlsx", workbook({"A": [["x" * 50] for _ in range(50)]})).problem == (
        "is too large when it is unpacked. Split it into smaller files."
    )


def test_a_word_document_gives_its_paragraphs_and_tables(tmp_path: Path) -> None:
    got = found(
        tmp_path,
        "offer.docx",
        document(["Offer for Northstar", "", "Valid for 30 days."], [["Item", "Rate"], ["Cartons", "₹42"]]),
    )

    assert (got.problem, got.pages) == (None, None)
    assert got.text == "Offer for Northstar\nValid for 30 days.\nItem | Rate\nCartons | ₹42"
    assert found(tmp_path, "empty.docx", document([])).problem == "is empty."


def test_an_email_gives_its_headers_its_words_and_the_names_of_what_came_with_it(tmp_path: Path) -> None:
    got = found(tmp_path, "mail.eml", email(attached=["SBT-2041.pdf"]))

    assert got.problem is None
    assert got.text == (
        "From: Ravi <ravi@balaji.example>\nTo: accounts@northstar.example\n"
        "Date: Wed, 02 Dec 2026 10:15:00 +0530\nSubject: Invoice SBT/2041\n\n"
        "Please find the invoice attached.\n\n[Attached to the email, not opened here: SBT-2041.pdf]"
    )


def test_an_email_written_as_a_page_is_read_as_words(tmp_path: Path) -> None:
    html = (
        "<html><head><style>p{color:red}</style><script>alert(1)</script></head>"
        "<body><p>Dear Asha,</p><p>The goods ship on <b>Friday</b>.<br>Regards</p></body></html>"
    )

    text = found(tmp_path, "mail.eml", email(html=html)).text

    assert "Dear Asha," in text
    assert "The goods ship on Friday." in text
    body = text.split("\n\n", 1)[1]
    assert not any(mark in body for mark in ("alert", "color", "<", ">"))


def test_text_is_read_whatever_wrote_it(tmp_path: Path) -> None:
    assert found(tmp_path, "a.csv", "Party,Amount\r\nShree Balaji,₹18,400\r\n".encode()).text == (
        "Party,Amount\nShree Balaji,₹18,400"
    )
    assert found(tmp_path, "a.csv", b"\xef\xbb\xbfParty,Amount\n").text == "Party,Amount"  # Excel's mark
    assert found(tmp_path, "a.csv", "Café,10\n".encode("cp1252")).text == "Café,10"
    assert found(tmp_path, "a.txt", "नमस्ते\n".encode("utf-16")).text == "नमस्ते"


def test_text_is_kept_tidy_and_not_without_end(monkeypatch: pytest.MonkeyPatch) -> None:
    assert tidy("a\x00b\r\n\r\n\r\n\r\nc  \n\n") == "ab\n\nc"
    monkeypatch.setattr(reader, "TEXT_MAX", 10)
    assert tidy("x" * 25) == f"{'x' * 10}\n{LEFT_OUT}"


# The process of its own


@pytest.mark.real_reader
async def test_a_file_is_read_in_a_process_of_its_own(tmp_path: Path) -> None:
    path = tmp_path / "upload"
    path.write_bytes(invoice_pdf())

    got = await read_apart(path, "invoice.pdf", tmp_path / "view.jpg", seconds=60)

    assert (got.problem, got.pages) == (None, 1)
    assert "Invoice No: SBT/2041" in got.text


@pytest.mark.real_reader
async def test_a_reader_that_takes_too_long_is_ended(tmp_path: Path) -> None:
    path = tmp_path / "upload"
    path.write_bytes(invoice_pdf())

    got = await read_apart(path, "invoice.pdf", tmp_path / "view.jpg", seconds=0.001)

    assert got.problem == TOO_LONG


@pytest.mark.real_reader
async def test_a_reader_that_does_not_run_is_not_the_files_fault(tmp_path: Path) -> None:
    with pytest.raises(CheckFailedError, match="No such file"):
        await read_apart(tmp_path / "nothing-here", "invoice.pdf", tmp_path / "view.jpg", seconds=60)
