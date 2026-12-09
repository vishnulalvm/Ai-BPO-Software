"""The connector's own record, in a small database file next to its settings.

It remembers two things that must outlast a restart:

- **What it has done.** Work that changes something (a voucher posted, a file saved) is written down under
  the key Opsdesk gave it. Asked again with the same key, the connector answers from here and does not do
  it twice.
- **Which files it has sent.** A file in a watched folder is sent to Opsdesk once.
"""

import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS done (
    key TEXT PRIMARY KEY,
    result TEXT NOT NULL,
    at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS answers (
    command TEXT PRIMARY KEY,
    body TEXT NOT NULL,
    at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS watched (
    folder TEXT PRIMARY KEY,
    since REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS sent (
    folder TEXT NOT NULL,
    name TEXT NOT NULL,
    size INTEGER NOT NULL,
    modified REAL NOT NULL,
    outcome TEXT NOT NULL,
    at REAL NOT NULL,
    PRIMARY KEY (folder, name)
);
"""
# What was done is remembered this long. Opsdesk keeps its own record of it for good.
KEEP_DONE_SECONDS = 90 * 24 * 3600.0


class Store:
    """Safe to use from the connector's two threads: every call takes the one lock."""

    def __init__(self, path: Path | str) -> None:
        if path != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        self._db = sqlite3.connect(str(path), check_same_thread=False, isolation_level=None)
        self._lock = threading.Lock()
        with self._lock:
            self._db.executescript(SCHEMA)

    def close(self) -> None:
        with self._lock:
            self._db.close()

    def _run(self, sql: str, *values: Any) -> list[tuple[Any, ...]]:
        with self._lock:
            return self._db.execute(sql, values).fetchall()

    # What was done

    def done(self, key: str) -> dict[str, Any] | None:
        """The answer this work got when it was done before. None: it was not."""
        rows = self._run("SELECT result FROM done WHERE key = ?", key)
        return json.loads(rows[0][0]) if rows else None

    def remember(self, key: str, result: dict[str, Any]) -> None:
        self._run(
            "INSERT OR REPLACE INTO done (key, result, at) VALUES (?, ?, ?)", key, json.dumps(result), time.time()
        )

    def forget_old(self) -> None:
        self._run("DELETE FROM done WHERE at < ?", time.time() - KEEP_DONE_SECONDS)

    # Answers that could not be delivered yet (Opsdesk was not reachable)

    def keep_answer(self, command: str, body: dict[str, Any]) -> None:
        self._run(
            "INSERT OR REPLACE INTO answers (command, body, at) VALUES (?, ?, ?)",
            command,
            json.dumps(body),
            time.time(),
        )

    def answers(self) -> list[tuple[str, dict[str, Any]]]:
        return [
            (command, json.loads(body)) for command, body in self._run("SELECT command, body FROM answers ORDER BY at")
        ]

    def delivered(self, command: str) -> None:
        self._run("DELETE FROM answers WHERE command = ?", command)

    # Watched folders

    def watching(self) -> set[str]:
        return {folder for (folder,) in self._run("SELECT folder FROM watched")}

    def watch(self, folder: str) -> None:
        self._run("INSERT OR IGNORE INTO watched (folder, since) VALUES (?, ?)", folder, time.time())

    def unwatch(self, folder: str) -> None:
        """Nobody waits on this folder any more. Watched again, it starts with what arrives from then on."""
        self._run("DELETE FROM watched WHERE folder = ?", folder)
        self._run("DELETE FROM sent WHERE folder = ?", folder)

    def sent(self, folder: str, name: str) -> tuple[int, float] | None:
        """The size and time of the file of this name as it was when it was sent, or passed over."""
        rows = self._run("SELECT size, modified FROM sent WHERE folder = ? AND name = ?", folder, name)
        return (int(rows[0][0]), float(rows[0][1])) if rows else None

    def mark_sent(self, folder: str, name: str, size: int, modified: float, outcome: str) -> None:
        self._run(
            "INSERT OR REPLACE INTO sent (folder, name, size, modified, outcome, at) VALUES (?, ?, ?, ?, ?, ?)",
            folder,
            name,
            size,
            modified,
            outcome,
            time.time(),
        )

    def forget_missing(self, folder: str, names: set[str]) -> None:
        """Files that are gone from the folder are forgotten: one of the same name that comes later is new."""
        for (name,) in self._run("SELECT name FROM sent WHERE folder = ?", folder):
            if name not in names:
                self._run("DELETE FROM sent WHERE folder = ? AND name = ?", folder, name)
