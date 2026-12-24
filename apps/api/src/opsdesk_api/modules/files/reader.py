"""Opening a file somebody uploaded: is it what its name says, and what does it hold?

A file from outside is opened by parsers that were not written for hostile input, and a damaged or crafted
file can keep one busy for minutes or make it use all the memory there is. So the file is never opened in
the API or the worker: ``read_apart`` starts a process of its own for it (``python -m …files.reader``),
with a limit on its time, and takes the result as JSON. ``read`` is what that process runs.

The result (``Found``) is either a ``problem``, a sentence for the person who attached the file, or what
agents need: the text, the number of pages, and for an image a JPEG of a size every model takes.
"""

import asyncio
import contextlib
import hashlib
import json
import sys
import zipfile
from dataclasses import asdict, dataclass
from datetime import date, datetime, time
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from .kinds import OLE, Format, format_of, matches

# The most text kept from one file, in characters. Agents read it in parts (``runtime/files.py``).
TEXT_MAX = 400_000
LEFT_OUT = "[The rest of the file was not read: it is longer than Opsdesk reads.]"
PDF_PAGES_READ = 300
SHEETS_READ = 20
ROWS_READ = 5_000
# A workbook or a document is a zip. One that unpacks to more than this is not opened.
UNPACKED_MAX = 300 * 1024 * 1024
# An image is made this small for the models, on its longer side, and no image may be larger than this.
VIEW_EDGE = 2000
PIXELS_MAX = 80_000_000

DAMAGED = "could not be opened. It may be damaged. Save or export it again, then attach it again."


@dataclass
class Found:
    # Why the file is refused, written to follow its name: "… is protected with a password."
    problem: str | None = None
    pages: int | None = None
    text: str = ""
    sha256: str = ""
    # Whether a JPEG for the models was written (an image).
    view: bool = False


class Refused(Exception):  # noqa: N818 (it is a verdict on the file, not a fault of the program)
    """The file cannot be taken. ``str()`` is the problem, for the person."""


def tidy(text: str) -> str:
    """Text as it is kept: no characters a database refuses, no runs of empty lines, not longer than is read."""
    text = "".join(ch for ch in text if ch in "\n\t" or (ch.isprintable() and ch != "\x00"))
    lines = [line.rstrip() for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    kept: list[str] = []
    for line in lines:
        if line or (kept and kept[-1]):
            kept.append(line)
    text = "\n".join(kept).strip()
    if len(text) > TEXT_MAX:
        text = f"{text[:TEXT_MAX].rstrip()}\n{LEFT_OUT}"
    return text


def decoded(data: bytes) -> str:
    if data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        return data.decode("utf-16", errors="replace")
    try:
        return data.decode("utf-8-sig")
    except UnicodeDecodeError:
        return data.decode("cp1252", errors="replace")  # what Excel on Windows writes


# One reader per format. Each returns (text, pages) or raises Refused.


def read_pdf(path: Path) -> tuple[str, int | None]:
    from pypdf import PdfReader
    from pypdf.errors import PyPdfError

    try:
        reader = PdfReader(path)
        if reader.is_encrypted and not reader.decrypt(""):
            raise Refused("is protected with a password. Remove the password, then attach it again.")
        pages = len(reader.pages)
        if pages == 0:
            raise Refused("has no pages.")
        parts: list[str] = []
        size = 0
        for number, page in enumerate(reader.pages[:PDF_PAGES_READ], start=1):
            text = (page.extract_text() or "").strip()
            if text:
                parts.append(f"[Page {number}]\n{text}")
                size += len(text)
            if size > TEXT_MAX:
                break
        return "\n\n".join(parts), pages
    except Refused:
        raise
    except (PyPdfError, ValueError, KeyError, TypeError, IndexError, AttributeError, RecursionError) as error:
        raise Refused(DAMAGED) from error


def read_image(path: Path, format_: Format, view: Path | None) -> tuple[str, int | None]:
    import warnings

    import pillow_heif
    from PIL import Image, ImageOps, UnidentifiedImageError

    pillow_heif.register_heif_opener()
    Image.MAX_IMAGE_PIXELS = PIXELS_MAX
    expected = {"jpeg": {"JPEG", "MPO"}, "png": {"PNG"}, "webp": {"WEBP"}, "heic": {"HEIF"}}[format_.key]
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(path) as image:
                if image.format not in expected:
                    raise Refused(f"is not {format_.a}, although its name says so.")
                image.load()
                upright = ImageOps.exif_transpose(image)
                if upright.mode in ("RGBA", "LA", "P"):
                    # Seen on white, as a document is.
                    layered = upright.convert("RGBA")
                    flat = Image.new("RGB", layered.size, "white")
                    flat.paste(layered, mask=layered.getchannel("A"))
                    upright = flat
                else:
                    upright = upright.convert("RGB")
                upright.thumbnail((VIEW_EDGE, VIEW_EDGE), Image.Resampling.LANCZOS)
                if view is not None:
                    upright.save(view, "JPEG", quality=85, optimize=True)
    except Refused:
        raise
    except (Image.DecompressionBombError, Image.DecompressionBombWarning) as error:
        raise Refused("is too large as a picture. Make it smaller, then attach it again.") from error
    except (UnidentifiedImageError, OSError, ValueError, SyntaxError) as error:
        raise Refused(DAMAGED) from error
    return "", 1


def unpacked(path: Path, member: str, format_: Format) -> None:
    """Refuse a zip that is not the document its name says, or that unpacks to far more than it should."""
    try:
        with zipfile.ZipFile(path) as archive:
            entries = archive.infolist()
    except (zipfile.BadZipFile, OSError) as error:
        raise Refused(DAMAGED) from error
    if member not in {entry.filename for entry in entries}:
        raise Refused(f"is not {format_.a}, although its name says so.")
    if sum(entry.file_size for entry in entries) > UNPACKED_MAX:
        raise Refused("is too large when it is unpacked. Split it into smaller files.")


def cell(value: Any) -> str:
    if value is None:
        return ""
    if isinstance(value, datetime):
        return value.date().isoformat() if value.time() == time(0) else value.isoformat(sep=" ", timespec="minutes")
    if isinstance(value, date | time):
        return value.isoformat()
    if isinstance(value, float):
        return str(int(value)) if value.is_integer() else f"{value:.10g}"
    return " ".join(str(value).split())


def read_xlsx(path: Path, format_: Format) -> tuple[str, int | None]:
    unpacked(path, "xl/workbook.xml", format_)
    from openpyxl import load_workbook

    # Given the open file and not its path: the library refuses a path that does not end in .xlsx, and a
    # file fetched from a bucket has no such name.
    file = path.open("rb")
    try:
        book = load_workbook(file, read_only=True, data_only=True)
    except Exception as error:  # the library raises many kinds for a damaged workbook
        file.close()
        raise Refused(DAMAGED) from error
    try:
        parts: list[str] = []
        size = 0
        sheets = [sheet for sheet in book.worksheets if sheet.sheet_state == "visible"]
        for sheet in sheets[:SHEETS_READ]:
            rows: list[str] = []
            more = False
            for values in sheet.iter_rows(values_only=True):
                cells = [cell(value) for value in values]
                while cells and not cells[-1]:
                    cells.pop()
                if not cells:
                    continue
                if len(rows) == ROWS_READ or size > TEXT_MAX:
                    more = True
                    break
                rows.append(" | ".join(cells))
                size += len(rows[-1])
            if more:
                rows.append("[More rows follow that were not read.]")
            parts.append(f"[Sheet “{sheet.title}”]\n" + ("\n".join(rows) if rows else "(empty)"))
        if len(sheets) > SHEETS_READ:
            parts.append(f"[{len(sheets) - SHEETS_READ} more sheets were not read.]")
        if not size:
            raise Refused("is empty.")
        return "\n\n".join(parts), len(sheets)
    except Refused:
        raise
    except Exception as error:
        raise Refused(DAMAGED) from error
    finally:
        book.close()
        file.close()


def read_docx(path: Path, format_: Format) -> tuple[str, int | None]:
    unpacked(path, "word/document.xml", format_)
    import docx
    from docx.table import Table

    try:
        document = docx.Document(str(path))
        parts: list[str] = []
        for block in document.iter_inner_content():
            if isinstance(block, Table):
                for row in block.rows:
                    cells: list[str] = []
                    for one in row.cells:
                        text = " ".join(one.text.split())
                        if not cells or text != cells[-1]:  # a merged cell is given once per column it spans
                            cells.append(text)
                    parts.append(" | ".join(cells))
            elif block.text.strip():
                parts.append(block.text.strip())
    except Exception as error:
        raise Refused(DAMAGED) from error
    if not parts:
        raise Refused("is empty.")
    return "\n".join(parts), None


class _Words(HTMLParser):
    """The words of an HTML email, without its markup."""

    SKIPPED = frozenset({"script", "style", "head", "title"})
    BREAKS = frozenset({"p", "br", "div", "tr", "li", "h1", "h2", "h3", "h4", "table"})

    def __init__(self) -> None:
        super().__init__()
        self.parts: list[str] = []
        self._skipping = 0

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        if tag in self.SKIPPED:
            self._skipping += 1
        elif tag in self.BREAKS:
            self.parts.append("\n")

    def handle_endtag(self, tag: str) -> None:
        if tag in self.SKIPPED and self._skipping:
            self._skipping -= 1
        elif tag in ("td", "th"):
            self.parts.append(" | ")

    def handle_data(self, data: str) -> None:
        if not self._skipping:
            self.parts.append(data)


def plain(html: str) -> str:
    words = _Words()
    words.feed(html)
    return "".join(words.parts)


def read_eml(path: Path) -> tuple[str, int | None]:
    from email import message_from_binary_file, policy

    with path.open("rb") as file:
        message = message_from_binary_file(file, policy=policy.default)
    headers = [(name, message.get(name)) for name in ("From", "To", "Cc", "Date", "Subject")]
    if not any(value for _, value in headers) and message.get("Received") is None:
        raise Refused("is not an email, although its name says so.")
    lines = [f"{name}: {' '.join(str(value).split())}" for name, value in headers if value]
    body = message.get_body(preferencelist=("plain", "html"))
    if body is not None:
        try:
            content = body.get_content()
        except (LookupError, UnicodeError, ValueError):
            content = decoded(body.get_payload(decode=True) or b"")  # type: ignore[arg-type]
        lines += ["", plain(content) if body.get_content_subtype() == "html" else content]
    attached = [part.get_filename() for part in message.iter_attachments()]
    names = [name for name in attached if name]
    if names:
        lines += ["", f"[Attached to the email, not opened here: {', '.join(names)}]"]
    return "\n".join(lines), None


def read_text(path: Path) -> tuple[str, int | None]:
    text = decoded(path.read_bytes())
    if not text.strip():
        raise Refused("is empty.")
    return text, None


def checksum(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as file:
        while chunk := file.read(1024 * 1024):
            digest.update(chunk)
    return digest.hexdigest()


def read(path: Path, name: str, view: Path | None = None) -> Found:
    """Look at the file at ``path`` that was uploaded as ``name``. An image's JPEG is written to ``view``."""
    format_ = format_of(name)
    if format_ is None:  # the API refuses such a name before anything is uploaded
        return Found(problem="is of a kind Opsdesk does not read.")
    with path.open("rb") as file:
        head = file.read(2048)
    if not head:
        return Found(problem="is empty.")
    found = Found(sha256=checksum(path))
    try:
        if not matches(format_, head):
            if format_.key in ("xlsx", "docx") and head.startswith(OLE):
                raise Refused(
                    "is protected with a password, or is in an old Office format. "
                    f"Save it as {format_.extensions[0]} without a password, then attach it again."
                )
            raise Refused(f"is not {format_.a}, although its name says so.")
        if format_.key == "pdf":
            text, pages = read_pdf(path)
        elif format_.kind.value == "image":
            text, pages = read_image(path, format_, view)
            found.view = view is not None
        elif format_.key == "xlsx":
            text, pages = read_xlsx(path, format_)
        elif format_.key == "docx":
            text, pages = read_docx(path, format_)
        elif format_.key == "eml":
            text, pages = read_eml(path)
        else:
            text, pages = read_text(path)
    except Refused as refused:
        found.problem = str(refused)
        return found
    found.text, found.pages = tidy(text), pages
    return found


# The process of its own


class CheckFailedError(Exception):
    """The file could not be looked at: the reader did not run or did not answer. Not the file's fault."""


TOO_LONG = "took too long to read. If it is very large, split it into smaller files."


async def apart(module: str, *args: str, seconds: float) -> bytes | None:
    """What a module of ours prints, run on a file in a process of its own. None: it took longer than
    ``seconds`` or needed more than it may have, and was ended. Raises ``CheckFailedError``."""
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        module,
        *args,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        async with asyncio.timeout(seconds):
            out, err = await process.communicate()
    except TimeoutError:
        return None
    finally:
        if process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                process.kill()
            await process.wait()
    code = process.returncode or 0
    if code < 0:  # ended by a signal: out of processor time or memory
        return None
    if code != 0:
        raise CheckFailedError(err.decode(errors="replace")[-2000:])
    return out


def held_back() -> None:  # pragma: no cover (runs in the process of its own)
    """Limits for a process that opens a file: a parser that goes in circles is ended by the system,
    whatever the caller's clock says."""
    import resource

    resource.setrlimit(resource.RLIMIT_CPU, (120, 120))
    if sys.platform == "linux":
        resource.setrlimit(resource.RLIMIT_AS, (2 * 1024**3, 2 * 1024**3))
    sys.setrecursionlimit(2000)


async def read_apart(path: Path, name: str, view: Path, *, seconds: float) -> Found:
    """``read`` in a process of its own, ended when it takes longer than ``seconds``."""
    out = await apart(__name__, str(path), name, str(view), seconds=seconds)
    if out is None:
        return Found(problem=TOO_LONG)
    try:
        return Found(**json.loads(out))
    except (ValueError, TypeError) as error:
        raise CheckFailedError("the reader gave no usable answer") from error


def main(argv: list[str]) -> int:  # pragma: no cover (runs in the reader's own process; ``read`` is tested)
    path, name, view = Path(argv[1]), argv[2], Path(argv[3])
    held_back()
    found = read(path, name, view)
    json.dump(asdict(found), sys.stdout)
    return 0


if __name__ == "__main__":  # pragma: no cover
    raise SystemExit(main(sys.argv))
