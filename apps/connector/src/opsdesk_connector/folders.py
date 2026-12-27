"""The shared folders: the only places on this computer that Opsdesk may read from and write to.

A folder is shared here, under a name (``opsdesk-connector folder add``). Opsdesk and its agents know the
name and never the path. Every file name that comes from Opsdesk is checked before it is used: it names a
file directly in a shared folder, or nothing.

Only the files directly in a folder count, not those in folders inside it.
"""

import contextlib
import hashlib
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .config import Config

# The largest file that is sent or read: what Opsdesk keeps.
MAX_BYTES = 25 * 1024 * 1024
# What Opsdesk can read. A file of another kind is not sent, and none of another kind is written.
READABLE = (".pdf", ".jpg", ".jpeg", ".png", ".heic", ".webp", ".xlsx", ".csv", ".docx", ".txt", ".eml")
WRITABLE = (".csv", ".txt", ".json", ".xml", ".md")
SAVE_CHARS = 1_000_000
LISTED_AT_MOST = 200
# Files that a program is still writing, or that are not documents at all.
PASSED_OVER = ("~$", ".", "~")
UNFINISHED = (".tmp", ".part", ".partial", ".crdownload", ".download")
RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{n}" for n in range(1, 10)), *(f"LPT{n}" for n in range(1, 10))}


class RefusedError(Exception):
    """The connector will not, or cannot, do this. ``str()`` is a sentence for whoever asked."""


@dataclass(frozen=True)
class Found:
    name: str
    size: int
    modified: float


def is_document(name: str) -> bool:
    return not name.startswith(PASSED_OVER) and not name.lower().endswith(UNFINISHED)


def safe_name(name: str) -> str:
    """A file name as it may be used in a shared folder. Raises ``RefusedError`` for anything that is not
    the plain name of one file."""
    name = name.strip()
    bad = (
        not name
        or len(name) > 200
        or name in (".", "..")
        or any(letter in name for letter in '/\\:*?"<>|')
        or not name.isprintable()
        or name.endswith((" ", "."))
        or name.split(".")[0].upper() in RESERVED
    )
    if bad:
        raise RefusedError(f"“{name[:80]}” is not a file name that can be used in a shared folder.")
    return name


class Folders:
    def __init__(self, config: Config) -> None:
        self.config = config

    def health(self) -> list[dict[str, Any]]:
        """Every shared folder, and what is wrong with it if something is."""
        said = []
        for name, path in self.config.folders.items():
            problem = None
            if not Path(path).is_dir():
                problem = f"The folder “{name}” ({path}) is not there, or cannot be opened from this computer."
            said.append({"name": name, "problem": problem})
        return said

    def path(self, folder: str) -> tuple[str, Path]:
        found = self.config.folder(folder)
        if found is None:
            shared = ", ".join(f"“{name}”" for name in self.config.folders) or "none"
            raise RefusedError(f"No folder is shared as “{folder[:80]}” on this computer. Shared: {shared}.")
        name, path = found
        if not path.is_dir():
            raise RefusedError(f"The folder “{name}” is not there, or cannot be opened from this computer.")
        return name, path

    def file(self, folder: str, name: str) -> Path:
        """Where a file of this name is, or would be, in the shared folder. Never anywhere else."""
        _, directory = self.path(folder)
        target = directory / safe_name(name)
        if target.is_symlink() or target.resolve().parent != directory.resolve():
            raise RefusedError(f"“{name[:80]}” is not a file in the folder “{folder}”.")
        return target

    def scan(self, folder: str) -> list[Found]:
        """The documents directly in the folder."""
        _, directory = self.path(folder)
        found = []
        try:
            entries = list(os.scandir(directory))
        except OSError as error:
            raise RefusedError(f"The folder “{folder}” cannot be read ({error.strerror or error}).") from error
        for entry in entries:
            try:
                if not entry.is_file(follow_symlinks=False) or not is_document(entry.name):
                    continue
                about = entry.stat(follow_symlinks=False)
            except OSError:
                continue  # gone, or locked, between the listing and the look
            found.append(Found(entry.name, about.st_size, about.st_mtime))
        return found

    # Commands

    def list(self, folder: str) -> dict[str, Any]:
        name, _ = self.path(folder)
        files = sorted(self.scan(folder), key=lambda file: file.modified, reverse=True)
        return {
            "folder": name,
            "files": [
                {"name": file.name, "size": file.size, "modified": int(file.modified)}
                for file in files[:LISTED_AT_MOST]
            ],
            "more": max(len(files) - LISTED_AT_MOST, 0),
        }

    def read(self, folder: str, name: str) -> bytes:
        target = self.file(folder, name)
        if not name.lower().endswith(READABLE):
            raise RefusedError(f"“{name}” is not a kind of file Opsdesk reads.")
        try:
            if target.stat().st_size > MAX_BYTES:
                raise RefusedError(f"“{name}” is larger than 25 MB, the largest file Opsdesk keeps.")
            return target.read_bytes()
        except FileNotFoundError as error:
            raise RefusedError(f"There is no file “{name}” in the folder “{folder}”.") from error
        except OSError as error:
            raise RefusedError(f"“{name}” cannot be read ({error.strerror or error}).") from error

    def save(self, folder: str, name: str, text: str) -> dict[str, Any]:
        """Write a new text file. One that is there is never written over."""
        target = self.file(folder, name)
        data = self._written(name, text)
        if target.exists():
            raise RefusedError(f"“{name}” was not saved: the folder “{folder}” already has a file of that name.")
        handle, temporary = tempfile.mkstemp(dir=target.parent, prefix=".opsdesk-", suffix=".tmp")
        try:
            with os.fdopen(handle, "wb") as file:
                file.write(data)
            # Fails when a file of that name appeared meanwhile, where the system can tell (not on Windows,
            # where the check above is all there is).
            os.link(temporary, target) if hasattr(os, "link") and os.name != "nt" else os.replace(temporary, target)
        except FileExistsError as error:
            raise RefusedError(f"“{name}” was not saved: the folder already has a file of that name.") from error
        except OSError as error:
            raise RefusedError(f"“{name}” could not be saved ({error.strerror or error}).") from error
        finally:
            with contextlib.suppress(OSError):
                os.unlink(temporary)
        return self._saved(folder, name, data)

    def replace(self, folder: str, name: str, text: str, was: str) -> dict[str, Any]:
        """Write a file over the one Opsdesk saved under this name. ``was``: its mark when it was saved. A
        file someone changed since is left alone."""
        target = self.file(folder, name)
        data = self._written(name, text)
        if self._as_saved(folder, name, target, was, or_as=mark_of(data)):
            handle, temporary = tempfile.mkstemp(dir=target.parent, prefix=".opsdesk-", suffix=".tmp")
            try:
                with os.fdopen(handle, "wb") as file:
                    file.write(data)
                os.replace(temporary, target)
            except OSError as error:
                raise RefusedError(
                    f"“{name}” could not be replaced ({error.strerror or error}). Is it open in a program?"
                ) from error
            finally:
                with contextlib.suppress(OSError):
                    os.unlink(temporary)
        return self._saved(folder, name, data)

    def remove(self, folder: str, name: str, was: str) -> dict[str, Any]:
        """Take away a file Opsdesk saved, unless someone changed it since. One that is gone stays gone."""
        target = self.file(folder, name)
        if target.exists():
            self._as_saved(folder, name, target, was)
            try:
                target.unlink(missing_ok=True)
            except OSError as error:
                raise RefusedError(
                    f"“{name}” could not be taken away ({error.strerror or error}). Is it open in a program?"
                ) from error
        return {"folder": self.path(folder)[0], "name": name}

    def _written(self, name: str, text: str) -> bytes:
        """The bytes of a text file that may be written here."""
        if not name.lower().endswith(WRITABLE):
            kinds = ", ".join(WRITABLE)
            raise RefusedError(f"“{name}” was not saved: only text files are written here ({kinds}).")
        if len(text) > SAVE_CHARS:
            raise RefusedError(f"“{name}” was not saved: it is longer than {SAVE_CHARS:,} characters.")
        # Excel opens a CSV file as UTF-8 only when it begins with the mark that says so.
        return text.encode("utf-8-sig" if name.lower().endswith(".csv") else "utf-8")

    def _saved(self, folder: str, name: str, data: bytes) -> dict[str, Any]:
        return {"folder": self.path(folder)[0], "name": name, "size": len(data), "mark": mark_of(data)}

    @staticmethod
    def _as_saved(folder: str, name: str, target: Path, was: str, *, or_as: str = "") -> bool:
        """True: the file is as Opsdesk saved it. False: it already is ``or_as``. Raises when it is neither."""
        try:
            if target.stat().st_size > MAX_BYTES:
                raise RefusedError(f"“{name}” is not as Opsdesk saved it: someone changed it since. It was left alone.")
            now = mark_of(target.read_bytes())
        except FileNotFoundError as error:
            raise RefusedError(
                f"“{name}” is not in the folder “{folder}” any more: someone moved or deleted it. Nothing was changed."
            ) from error
        except OSError as error:
            raise RefusedError(f"“{name}” cannot be read ({error.strerror or error}).") from error
        if or_as and now == or_as:
            return False
        if not was or now != was:
            raise RefusedError(f"“{name}” is not as Opsdesk saved it: someone changed it since. It was left alone.")
        return True


def mark_of(data: bytes) -> str:
    """What tells one version of a file from another."""
    return hashlib.sha256(data).hexdigest()
