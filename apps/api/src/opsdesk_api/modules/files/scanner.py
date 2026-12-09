"""The virus scanner in front of every file: ClamAV's daemon, asked over its own protocol.

``INSTREAM``: the file is sent to ``clamd`` in pieces, each with its length in front, and one line comes
back: ``stream: OK``, ``stream: <what was found> FOUND`` or an error. Nothing is installed here: the
address of a running ``clamd`` is a setting (``OPSDESK_CLAMAV_ADDRESS``). Without it no file is scanned,
and each file's row says so (``files.scanned``).
"""

import asyncio
import contextlib
from pathlib import Path
from typing import Protocol

from opsdesk_api.core.config import Settings

CHUNK = 64 * 1024


class ScannerDownError(Exception):
    """The scanner could not be asked, or did not give a verdict. The file is not let through."""


class Scanner(Protocol):
    async def scan(self, path: Path) -> str | None:
        """What was found in the file, by the scanner's name for it. None: nothing."""
        ...


class ClamAV:
    def __init__(self, host: str, port: int, *, seconds: float = 60.0) -> None:
        self.host, self.port, self.seconds = host, port, seconds

    async def scan(self, path: Path) -> str | None:
        try:
            async with asyncio.timeout(self.seconds):
                return await self._scan(path)
        except (OSError, TimeoutError, asyncio.IncompleteReadError) as error:
            raise ScannerDownError(str(error) or type(error).__name__) from error

    async def _scan(self, path: Path) -> str | None:
        reader, writer = await asyncio.open_connection(self.host, self.port)
        try:
            writer.write(b"zINSTREAM\0")
            with path.open("rb") as file:
                while chunk := await asyncio.to_thread(file.read, CHUNK):
                    writer.write(len(chunk).to_bytes(4, "big") + chunk)
                    await writer.drain()
            writer.write((0).to_bytes(4, "big"))
            await writer.drain()
            answer = (await reader.readuntil(b"\0"))[:-1].decode(errors="replace").strip()
        finally:
            writer.close()
            with contextlib.suppress(OSError):
                await writer.wait_closed()
        verdict = answer.removeprefix("stream:").strip()
        if verdict == "OK":
            return None
        if verdict.endswith("FOUND"):
            return verdict.removesuffix("FOUND").strip() or "malware"
        raise ScannerDownError(answer)  # for example: the file is larger than clamd's StreamMaxLength


def scanner_from(settings: Settings) -> Scanner | None:
    if not settings.clamav_address:
        return None
    host, _, port = settings.clamav_address.rpartition(":")
    return ClamAV(host, int(port), seconds=settings.files_check_seconds)
