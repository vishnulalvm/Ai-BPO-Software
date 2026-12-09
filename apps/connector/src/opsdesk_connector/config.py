"""What this computer knows: which Opsdesk it belongs to, where Tally is, which folders are shared.

One JSON file in the connector's own folder. The token in it is what proves this computer to Opsdesk:
the file is written for its owner only, and nothing prints it.
"""

import contextlib
import json
import os
import sys
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path
from urllib.parse import urlsplit

APP = "Opsdesk Connector"
TALLY_URL = "http://localhost:9000"
# Opsdesk may be reached without TLS only on this computer itself: a developer's machine.
LOCAL = ("localhost", "127.0.0.1", "::1")


class ConfigError(Exception):
    """Something a person must put right. ``str()`` says what, and how."""


def home() -> Path:
    """Where the connector keeps its file, its record and its log."""
    given = os.environ.get("OPSDESK_CONNECTOR_HOME")
    if given:
        return Path(given)
    if sys.platform == "win32":
        return Path(os.environ.get("PROGRAMDATA", r"C:\ProgramData")) / APP
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support" / APP
    return Path(os.environ.get("XDG_CONFIG_HOME", Path.home() / ".config")) / "opsdesk-connector"


def server_address(typed: str) -> str:
    """The address of the company's Opsdesk, as it is kept: no path, no slash at the end."""
    typed = typed.strip().rstrip("/")
    if "://" not in typed:
        typed = f"https://{typed}"
    parts = urlsplit(typed)
    if not parts.hostname or parts.scheme not in ("http", "https"):
        raise ConfigError(f"“{typed}” is not an address. It looks like https://app.example.com.")
    if parts.scheme == "http" and parts.hostname not in LOCAL:
        raise ConfigError("The address must begin with https://. Without it the connection could be read on the way.")
    return f"{parts.scheme}://{parts.netloc}"


def folder_name(typed: str) -> str:
    """A name a folder is shared under: what Opsdesk and its agents call it."""
    name = " ".join(typed.split())
    if not name or len(name) > 60 or any(letter in name for letter in '/\\:*?"<>|') or not name.isprintable():
        raise ConfigError("A folder's name is 1 to 60 characters, without / \\ : * ? \" < > |.")
    return name


@dataclass
class Tally:
    url: str = TALLY_URL
    # The company whose books Opsdesk works in. None: the only one that is open in Tally.
    company: str | None = None


@dataclass
class Config:
    server: str = ""
    token: str = ""
    device_id: str = ""
    name: str = ""
    company: str = ""
    # None: Tally is not used on this computer.
    tally: Tally | None = None
    # The shared folders: the name Opsdesk knows each by, and where it is here.
    folders: dict[str, str] = field(default_factory=dict)

    @property
    def paired(self) -> bool:
        return bool(self.server and self.token)

    def folder(self, name: str) -> tuple[str, Path] | None:
        """The shared folder of this name, whatever its capitals."""
        for known, path in self.folders.items():
            if known.casefold() == name.casefold():
                return known, Path(path)
        return None


def path_of(directory: Path | None = None) -> Path:
    return (directory or home()) / "config.json"


def load(directory: Path | None = None) -> Config:
    try:
        raw = json.loads(path_of(directory).read_text(encoding="utf-8"))
    except FileNotFoundError:
        return Config()
    except (OSError, ValueError) as error:
        raise ConfigError(f"{path_of(directory)} cannot be read ({error}). Delete it and pair again.") from error
    if not isinstance(raw, dict):
        raise ConfigError(f"{path_of(directory)} is not a connector's file. Delete it and pair again.")
    tally = raw.get("tally")
    folders = raw.get("folders")
    return Config(
        server=str(raw.get("server") or ""),
        token=str(raw.get("token") or ""),
        device_id=str(raw.get("device_id") or ""),
        name=str(raw.get("name") or ""),
        company=str(raw.get("company") or ""),
        tally=Tally(str(tally.get("url") or TALLY_URL), tally.get("company") or None)
        if isinstance(tally, dict)
        else None,
        folders={str(name): str(path) for name, path in folders.items()} if isinstance(folders, dict) else {},
    )


def save(config: Config, directory: Path | None = None) -> None:
    """Write the file whole or not at all, readable by its owner only."""
    target = path_of(directory)
    target.parent.mkdir(parents=True, exist_ok=True)
    handle, temporary = tempfile.mkstemp(dir=target.parent, prefix="config-", suffix=".tmp")
    try:
        with os.fdopen(handle, "w", encoding="utf-8") as file:
            json.dump(asdict(config), file, indent=2, ensure_ascii=False)
        with contextlib.suppress(OSError):  # Windows keeps its own permissions: the folder's
            os.chmod(temporary, 0o600)
        os.replace(temporary, target)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(temporary)
        raise
