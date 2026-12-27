"""The kinds of file Opsdesk takes, and how to tell what a file really is.

A file's name says what it claims to be; its first bytes say what it is. Both must agree before anything
opens it (``reader``). Only the standard library is used here: the API imports this module, the parsers
are loaded in a process of their own.
"""

from dataclasses import dataclass

from .enums import FileKind


@dataclass(frozen=True)
class Format:
    key: str
    kind: FileKind
    media_type: str
    # How a message names it: "a PDF", "an Excel workbook".
    a: str
    extensions: tuple[str, ...]


XLSX_TYPE = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
DOCX_TYPE = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"

FORMATS: tuple[Format, ...] = (
    Format("pdf", FileKind.PDF, "application/pdf", "a PDF", (".pdf",)),
    Format("jpeg", FileKind.IMAGE, "image/jpeg", "a JPEG image", (".jpg", ".jpeg")),
    Format("png", FileKind.IMAGE, "image/png", "a PNG image", (".png",)),
    Format("heic", FileKind.IMAGE, "image/heic", "a HEIC image", (".heic", ".heif")),
    Format("webp", FileKind.IMAGE, "image/webp", "a WebP image", (".webp",)),
    Format("xlsx", FileKind.SHEET, XLSX_TYPE, "an Excel workbook", (".xlsx",)),
    Format("csv", FileKind.SHEET, "text/csv", "a CSV file", (".csv",)),
    Format("docx", FileKind.DOCUMENT, DOCX_TYPE, "a Word document", (".docx",)),
    Format("txt", FileKind.DOCUMENT, "text/plain", "a text file", (".txt", ".md")),
    Format("eml", FileKind.EMAIL, "message/rfc822", "an email", (".eml",)),
)
BY_EXTENSION = {extension: format_ for format_ in FORMATS for extension in format_.extensions}
ACCEPTED = "PDF, JPG, PNG, HEIC, WebP, XLSX, CSV, DOCX, TXT, MD or EML"

# What a browser may show in a tab of its own. Everything else is only ever downloaded.
SHOWN_INLINE = frozenset({"application/pdf", "image/jpeg"})

NAME_MAX = 255
# HEIC and its relatives: the brands an ISO media file names right after "ftyp".
HEIC_BRANDS = frozenset({b"heic", b"heix", b"hevc", b"hevx", b"heim", b"heis", b"mif1", b"msf1"})
OLE = b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1"  # old Office files, and new ones that carry a password
ZIP = b"PK\x03\x04"


def extension_of(name: str) -> str:
    dot = name.rfind(".")
    return name[dot:].lower() if dot > 0 else ""


def format_of(name: str) -> Format | None:
    """What the file claims to be, by the end of its name. None: a kind Opsdesk does not take."""
    return BY_EXTENSION.get(extension_of(name))


def clean_name(name: str) -> str:
    """A file's name as it is kept and shown: no folders, no control characters, not longer than a name may be."""
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(ch for ch in name if ch.isprintable()).strip().strip(".") if name.strip(". ") else ""
    if len(name) > NAME_MAX:
        extension = extension_of(name)
        name = name[: NAME_MAX - len(extension)] + extension
    return name


def safe_name(name: str) -> str:
    """The name as part of a storage key: plain letters, digits, dots and dashes, whatever it was called."""
    extension = extension_of(name)
    stem = name[: len(name) - len(extension)] if extension else name
    plain = "".join(ch if ch.isascii() and (ch.isalnum() or ch in "-_") else "-" for ch in stem).strip("-")
    return f"{plain[:80] or 'file'}{extension if extension in BY_EXTENSION else ''}"


def looks_like_text(head: bytes) -> bool:
    return b"\x00" not in head or head[:2] in (b"\xff\xfe", b"\xfe\xff")  # UTF-16 has zero bytes, and says so


def matches(format_: Format, head: bytes) -> bool:
    """Whether a file that begins with ``head`` can be what its name says."""
    key = format_.key
    if key == "pdf":
        return b"%PDF-" in head[:1024]  # readers accept a little junk before the header, and so do we
    if key == "jpeg":
        return head.startswith(b"\xff\xd8\xff")
    if key == "png":
        return head.startswith(b"\x89PNG\r\n\x1a\n")
    if key == "webp":
        return head[:4] == b"RIFF" and head[8:12] == b"WEBP"
    if key == "heic":
        return head[4:8] == b"ftyp" and head[8:12] in HEIC_BRANDS
    if key in ("xlsx", "docx"):
        return head.startswith(ZIP)
    return looks_like_text(head)


def size_words(size: int) -> str:
    if size < 1000:
        return f"{size} bytes"
    if size < 1_000_000:
        return f"{size / 1000:.0f} KB"
    return f"{size / 1_000_000:.1f} MB"
