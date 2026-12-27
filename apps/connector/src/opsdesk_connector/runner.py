"""The connector at work.

Two things go on side by side:

- **Commands.** Ask Opsdesk for work, do it, send the answer, ask again. The request for work stays open
  while there is none, so a command arrives the moment it is given. One command at a time: Tally does one
  thing at a time too.
- **Folders.** Look into the shared folders that Opsdesk says someone waits on, and send each new file
  once it has stopped changing.

When Opsdesk cannot be reached, both wait and try again, a little longer each time. An answer that could
not be delivered is kept and delivered first when the connection is back. A file stays in its folder and
is sent then.
"""

import logging
import os
import platform
import threading
import time
from collections.abc import Callable
from pathlib import Path
from typing import Any, Protocol

from . import __version__
from .cloud import Cloud, CloudError, OfflineError, UnpairedError
from .config import Config
from .folders import MAX_BYTES, READABLE, Folders, Found, RefusedError, mark_of
from .store import Store

log = logging.getLogger("opsdesk.connector")

# How long a request for work stays open.
WAIT_SECONDS = 20.0
# How often the watched folders are looked into.
SCAN_SECONDS = 10.0
# Tally is asked how it is this often, not with every request for work.
PROBE_SECONDS = 30.0
RETRY_FIRST, RETRY_MOST = 2.0, 60.0
ERROR_CHARS = 1500


class Books(Protocol):
    """The part that talks to Tally (``tally.Tally``)."""

    def health(self) -> dict[str, Any]: ...

    def run(self, command: str, payload: dict[str, Any], key: str) -> dict[str, Any]: ...


def scan_seconds() -> float:
    """How often the watched folders are looked into. ``OPSDESK_CONNECTOR_SCAN_SECONDS`` changes it, for a
    test that cannot wait or an office that wants its files taken sooner."""
    try:
        return min(max(float(os.environ.get("OPSDESK_CONNECTOR_SCAN_SECONDS") or SCAN_SECONDS), 0.2), 3600.0)
    except ValueError:
        return SCAN_SECONDS


def system() -> str:
    return f"{platform.system()} {platform.release()}".strip()[:120]


class Runner:
    def __init__(
        self,
        config: Config,
        store: Store,
        cloud: Cloud,
        *,
        books: Books | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self.config = config
        self.store = store
        self.cloud = cloud
        self.books = books
        self.folders = Folders(config)
        self.stop = threading.Event()
        self._sleep = sleep
        # The folders Opsdesk last said someone waits on. None: not told yet.
        self._watch: list[str] | None = None
        self._tally: dict[str, Any] | None = None
        self._probed = 0.0
        # A file is sent when it reads the same at two looks in a row: one that is still being copied waits.
        self._settling: dict[tuple[str, str], tuple[int, float]] = {}

    # How this computer is

    def health(self, *, fresh: bool = False) -> dict[str, Any]:
        if self.books is not None and (fresh or time.monotonic() - self._probed >= PROBE_SECONDS):
            self._tally, self._probed = self.books.health(), time.monotonic()
        return {
            "version": __version__,
            "platform": system(),
            "tally": self._tally if self.books is not None else None,
            "folders": self.folders.health(),
        }

    # Commands

    def execute(self, command: dict[str, Any]) -> dict[str, Any] | None:
        """Do one command. Raises ``RefusedError`` with the reason when it cannot be done. None: the
        command was to fetch a file, and sending the file was its answer."""
        adapter, name = str(command.get("adapter")), str(command.get("command"))
        payload = command.get("payload") if isinstance(command.get("payload"), dict) else {}
        key = str(command.get("key") or "")
        assert isinstance(payload, dict)
        if adapter == "tally":
            if self.books is None:
                raise RefusedError(
                    "Tally is not set up on this computer. Run “opsdesk-connector tally” there to set it up."
                )
            return self.books.run(name, payload, key)
        if adapter == "folders":
            folder, file = str(payload.get("folder") or ""), str(payload.get("name") or "")
            if name == "list":
                return self.folders.list(folder)
            if name == "fetch":
                data = self.folders.read(folder, file)
                try:
                    self.cloud.fetched(str(command["id"]), file, data)
                except CloudError as error:
                    if isinstance(error, UnpairedError):
                        raise
                    raise RefusedError(error.detail) from error
                return None
            if name in ("save", "replace", "remove"):
                # What changes a folder is done once for a key: asked again, the answer comes from the record.
                before = self.store.done(key)
                if before is not None:
                    return before
                text, was = str(payload.get("text") or ""), str(payload.get("was") or "")
                if name == "save":
                    saved = self.folders.save(folder, file, text)
                elif name == "replace":
                    saved = self.folders.replace(folder, file, text, was)
                else:
                    saved = self.folders.remove(folder, file, was)
                self.store.remember(key, saved)
                return saved
        raise RefusedError(
            f"This version of Opsdesk Connector ({__version__}) does not know how to do “{adapter} {name}”. "
            "It needs to be updated."
        )

    def _answer(self, command: dict[str, Any]) -> dict[str, Any] | None:
        try:
            result = self.execute(command)
            return None if result is None else {"ok": True, "result": result}
        except (OfflineError, UnpairedError):
            raise  # Opsdesk is away: the command is handed out again when it is back
        except RefusedError as error:
            return {"ok": False, "error": str(error)[:ERROR_CHARS]}
        except Exception as error:
            # Whatever went wrong, Opsdesk gets an answer, and the connector goes on.
            log.exception("A command failed: %s %s", command.get("adapter"), command.get("command"))
            return {"ok": False, "error": f"Opsdesk Connector could not do this ({type(error).__name__})."}

    def _deliver(self) -> None:
        """Send the answers that are waiting, oldest first."""
        for command, body in self.store.answers():
            self.cloud.answer(command, body)
            self.store.delivered(command)

    def work_once(self, *, wait: float = WAIT_SECONDS) -> int:
        """Ask for work once and do what comes. Returns how many commands were done."""
        self._deliver()
        # The first time it does not wait for work: the answer says which folders to look into, and files
        # must not go unnoticed for as long as a quiet request stays open.
        work = self.cloud.poll(self.health(), wait=0 if self._watch is None else wait)
        watch = work.get("watch")
        self._watch = [str(name) for name in watch] if isinstance(watch, list) else []
        commands = work.get("commands") or []
        for command in commands:
            body = self._answer(command)
            if body is not None:
                # Kept first, sent second: an answer survives a connection that drops in between.
                self.store.keep_answer(str(command["id"]), body)
                self._deliver()
        return len(commands)

    # Folders

    def scan_once(self) -> int:
        """Look into the watched folders once. Returns how many files were sent."""
        if self._watch is None:
            return 0
        wanted = {name.casefold(): name for name in self._watch if self.config.folder(name) is not None}
        watching = self.store.watching()
        for gone in watching - set(wanted):
            self.store.unwatch(gone)
        sent = 0
        for key, name in wanted.items():
            try:
                found = self.folders.scan(name)
            except RefusedError as error:
                log.warning("%s", error)
                continue
            if key not in watching:
                # Someone begins to wait on this folder now. What is in it already is not new.
                for file in found:
                    self.store.mark_sent(key, file.name, file.size, file.modified, "was there before")
                self.store.watch(key)
                log.info("Looking into “%s” for new files. The %d in it now start nothing.", name, len(found))
                continue
            self.store.forget_missing(key, {file.name for file in found})
            for file in found:
                sent += 1 if self._consider(key, name, file) else 0
        return sent

    def _consider(self, key: str, folder: str, file: Found) -> bool:
        """Send the file if it is new and has stopped changing. True when it was sent."""
        if self.store.sent(key, file.name) == (file.size, file.modified):
            return False
        seen = (file.size, file.modified)
        if self._settling.get((key, file.name)) != seen:
            self._settling[key, file.name] = seen
            return False
        if not file.name.lower().endswith(READABLE):
            self._done(key, file, "not a kind of file Opsdesk reads")
            return False
        if file.size > MAX_BYTES:
            self._done(key, file, "larger than 25 MB")
            return False
        try:
            data = (self.folders.path(folder)[1] / file.name).read_bytes()
        except OSError:
            return False  # still held by the program that writes it: looked at again next time
        except RefusedError:
            return False
        if len(data) != file.size:
            return False
        try:
            said = self.cloud.file(folder, file.name, mark_of(data), data)
        except CloudError as error:
            if isinstance(error, UnpairedError):
                raise
            log.warning("“%s” in “%s” was not taken: %s", file.name, folder, error.detail)
            self._done(key, file, f"refused: {error.detail}"[:300])
            return False
        refusal = said.get("refusal")
        if refusal:
            log.warning("“%s” in “%s” was not taken: %s", file.name, folder, refusal)
        else:
            log.info("Sent “%s” from “%s”: %s task(s) started.", file.name, folder, said.get("tasks", 0))
        self._done(key, file, str(refusal or "sent")[:300])
        return not refusal

    def _done(self, key: str, file: Found, outcome: str) -> None:
        self.store.mark_sent(key, file.name, file.size, file.modified, outcome)
        self._settling.pop((key, file.name), None)

    # Running

    def _loop(self, step: Callable[[], object], *, every: float, what: str) -> None:
        retry = RETRY_FIRST
        while not self.stop.is_set():
            try:
                step()
                retry = RETRY_FIRST
                pause = every
            except UnpairedError as error:
                log.error("%s", error.detail)
                log.error("This computer must be paired again: opsdesk-connector pair CODE")
                self.stop.set()
                return
            except OfflineError as error:
                log.warning("Opsdesk cannot be reached (%s). Trying again in %.0f seconds.", error, retry)
                pause, retry = retry, min(retry * 2, RETRY_MOST)
            except CloudError as error:
                log.warning("Opsdesk refused a request (%s). Trying again in %.0f seconds.", error.detail, retry)
                pause, retry = retry, min(retry * 2, RETRY_MOST)
            except Exception:
                log.exception("Something went wrong while %s. Trying again in %.0f seconds.", what, retry)
                pause, retry = retry, min(retry * 2, RETRY_MOST)
            if pause:
                self.stop.wait(pause)

    def run(self) -> None:
        """Work until stopped."""
        log.info(
            "Opsdesk Connector %s for %s, on %s. Working with %s.",
            __version__,
            self.config.company or "your company",
            self.config.name,
            self.config.server,
        )
        watcher = threading.Thread(
            target=self._loop,
            args=(self.scan_once,),
            kwargs={"every": scan_seconds(), "what": "looking into the folders"},
        )
        watcher.daemon = True
        watcher.start()
        self._loop(self.work_once, every=0.0, what="working")
        watcher.join(timeout=5)


def record_path(directory: Path) -> Path:
    return directory / "state.db"
