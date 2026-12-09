"""Files for tests, made here: a PDF with words on it, a scan, images, a workbook, a document, an email.

``upload`` sends one through the API the way the browser does: reserve, PUT the bytes, complete.
"""

import io
from collections.abc import Sequence
from email.message import EmailMessage
from typing import Any

from .conftest import Member


def _escaped(line: str) -> str:
    return line.replace("\\", r"\\").replace("(", r"\(").replace(")", r"\)")


def pdf(*pages: str | Sequence[str]) -> bytes:
    """A PDF with these pages. A page is its lines of text; an empty page is what a scan looks like to a
    reader of text."""
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        f"<< /Type /Pages /Kids [{' '.join(f'{4 + 2 * i} 0 R' for i in range(len(pages)))}] "
        f"/Count {len(pages)} >>".encode(),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]
    for index, page in enumerate(pages):
        lines = [page] if isinstance(page, str) else list(page)
        shown = " ".join(f"({_escaped(line)}) Tj T*" for line in lines if line)
        stream = f"BT /F1 12 Tf 72 720 Td 16 TL {shown} ET".encode("latin-1")
        objects.append(
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
            f"/Resources << /Font << /F1 3 0 R >> >> /Contents {5 + 2 * index} 0 R >>".encode()
        )
        objects.append(f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream")
    out = b"%PDF-1.4\n"
    offsets = []
    for number, body in enumerate(objects, start=1):
        offsets.append(len(out))
        out += f"{number} 0 obj\n".encode() + body + b"\nendobj\n"
    xref = len(out)
    out += f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode()
    out += b"".join(f"{offset:010d} 00000 n \n".encode() for offset in offsets)
    out += f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\nstartxref\n{xref}\n%%EOF\n".encode()
    return out


INVOICE_LINES = (
    "TAX INVOICE",
    "Shree Balaji Traders, Pune",
    "GSTIN: 27AAPFU0939F1ZV",
    "Invoice No: SBT/2041",
    "Date: 02-12-2026",
    "Taxable value: 1,00,000.00",
    "CGST 9%: 9,000.00   SGST 9%: 9,000.00",
    "Total: 1,18,000.00",
    "Rupees One Lakh Eighteen Thousand Only",
)


def invoice_pdf() -> bytes:
    return pdf(INVOICE_LINES)


def locked_pdf(password: str = "secret") -> bytes:  # noqa: S107 (a test file's password)
    from pypdf import PdfReader, PdfWriter

    writer = PdfWriter(clone_from=PdfReader(io.BytesIO(pdf("Bank statement"))))
    writer.encrypt(password)
    out = io.BytesIO()
    writer.write(out)
    return out.getvalue()


def image(kind: str = "PNG", size: tuple[int, int] = (640, 480), mode: str = "RGB", **save: Any) -> bytes:
    """A picture in the given format: PNG, JPEG, WEBP or HEIF."""
    import pillow_heif
    from PIL import Image

    pillow_heif.register_heif_opener()
    picture = Image.new(mode, size, (200, 30, 30, 128) if mode == "RGBA" else (200, 30, 30))
    out = io.BytesIO()
    picture.save(out, kind, **save)
    return out.getvalue()


def workbook(sheets: dict[str, Sequence[Sequence[Any]]], hidden: Sequence[str] = ()) -> bytes:
    from openpyxl import Workbook

    book = Workbook()
    book.remove(book.active)  # type: ignore[arg-type]
    for name, rows in sheets.items():
        sheet = book.create_sheet(name)
        for row in rows:
            sheet.append(list(row))
        if name in hidden:
            sheet.sheet_state = "hidden"
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def document(paragraphs: Sequence[str], table: Sequence[Sequence[str]] = ()) -> bytes:
    import docx

    file = docx.Document()
    for paragraph in paragraphs:
        file.add_paragraph(paragraph)
    if table:
        made = file.add_table(rows=len(table), cols=len(table[0]))
        for row, cells in zip(made.rows, table, strict=True):
            for cell, text in zip(row.cells, cells, strict=True):
                cell.text = text
    out = io.BytesIO()
    file.save(out)
    return out.getvalue()


def email(
    body: str = "Please find the invoice attached.", *, html: str | None = None, attached: Sequence[str] = ()
) -> bytes:
    message = EmailMessage()
    message["From"] = "Ravi <ravi@balaji.example>"
    message["To"] = "accounts@northstar.example"
    message["Date"] = "Wed, 02 Dec 2026 10:15:00 +0530"
    message["Subject"] = "Invoice SBT/2041"
    if html is None:
        message.set_content(body)
    else:
        message.set_content(html, subtype="html")
    for name in attached:
        message.add_attachment(b"%PDF-1.4", maintype="application", subtype="pdf", filename=name)
    return message.as_bytes()


async def start(member: Member, name: str, data: bytes) -> dict[str, Any]:
    """Reserve the file and send its bytes. The result of ``POST /files``."""
    started: dict[str, Any] = await member.post("/files", {"name": name, "size": len(data)}, expect=201)
    sent = await member.client.put(started["upload"]["url"], content=data, headers=started["upload"]["headers"])
    assert sent.status_code == 204, sent.text
    return started


async def upload(member: Member, name: str = "invoice.pdf", data: bytes | None = None) -> dict[str, Any]:
    """Upload the file as the browser does. The file as it is after its check: ready, or rejected."""
    started = await start(member, name, invoice_pdf() if data is None else data)
    file: dict[str, Any] = await member.post(f"/files/{started['file']['id']}/complete")
    return file
