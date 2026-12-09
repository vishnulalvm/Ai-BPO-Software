"""The connector's commands, for the person who sets it up on the office computer.

opsdesk-connector pair CODE --server https://app.example.com
opsdesk-connector tally [--company NAME] [--url http://localhost:9000] | --off
opsdesk-connector folder add NAME PATH | remove NAME | list
opsdesk-connector status
opsdesk-connector run
opsdesk-connector unpair
"""

import argparse
import contextlib
import logging
import logging.handlers
import platform
import signal
import socket
import sys
from collections.abc import Callable, Sequence
from pathlib import Path

from . import __version__
from .cloud import Cloud, CloudError, OfflineError
from .config import Config, ConfigError, Tally, folder_name, home, load, save, server_address
from .runner import Runner, record_path, system
from .store import Store
from .tally import TallyBooks, TallyError

type Say = Callable[[str], None]


def _pair(args: argparse.Namespace, config: Config, directory: Path, say: Say) -> int:
    server = server_address(args.server or config.server or "")
    name = (args.name or config.name or socket.gethostname() or "Office computer")[:60]
    try:
        paired = Cloud(server).pair(args.code, name=name, platform=system())
    except CloudError as error:
        say(error.detail)
        return 1
    except OfflineError as error:
        say(f"Opsdesk could not be reached at {server} ({error}). Check the address and the connection.")
        return 1
    config.server, config.token = server, str(paired["token"])
    config.device_id, config.name, config.company = str(paired["deviceId"]), str(paired["name"]), str(paired["company"])
    save(config, directory)
    say(f"This computer ({config.name}) now works for {config.company}.")
    say("Next: “opsdesk-connector tally” to set up Tally, “opsdesk-connector folder add NAME PATH” to share a folder,")
    say("then “opsdesk-connector run”.")
    return 0


def _tally(args: argparse.Namespace, config: Config, directory: Path, say: Say) -> int:
    if args.off:
        config.tally = None
        save(config, directory)
        say("Tally is not used on this computer any more.")
        return 0
    tally = Tally(args.url or (config.tally.url if config.tally else Tally().url), args.company or None)
    if not args.company and config.tally and config.tally.company and not args.any:
        tally.company = config.tally.company
    books = TallyBooks(tally, Store(":memory:"))
    try:
        open_now = books.companies()
    except TallyError as error:
        say(str(error))
        return 1
    if not open_now:
        say("Tally answers, but no company is open in it. Open the company's books in Tally and run this again.")
        return 1
    if tally.company is None and len(open_now) > 1:
        say("Several companies are open in Tally. Say which one Opsdesk works in:")
        for name in open_now:
            say(f'  opsdesk-connector tally --company "{name}"')
        return 1
    if tally.company is not None and tally.company.casefold() not in {name.casefold() for name in open_now}:
        say(f"“{tally.company}” is not open in Tally. Open now: {', '.join(open_now)}.")
        return 1
    if tally.company is not None:
        tally.company = next(name for name in open_now if name.casefold() == tally.company.casefold())
    config.tally = tally
    save(config, directory)
    chosen = tally.company or open_now[0]
    say(
        f"Tally answers at {tally.url}. Opsdesk works in “{chosen}”"
        + ("." if tally.company else ", the one that is open.")
    )
    return 0


def _folder(args: argparse.Namespace, config: Config, directory: Path, say: Say) -> int:
    if args.what == "list":
        if not config.folders:
            say("No folder is shared. Share one with: opsdesk-connector folder add NAME PATH")
        for name, path in config.folders.items():
            say(f"{name}: {path}" + ("" if Path(path).is_dir() else "  (not there)"))
        return 0
    name = folder_name(args.name or "")
    known = config.folder(name)
    if args.what == "remove":
        if known is None:
            say(f"No folder is shared as “{name}”.")
            return 1
        del config.folders[known[0]]
        save(config, directory)
        say(f"“{known[0]}” is not shared any more. Its files stay where they are.")
        return 0
    where = Path(args.path or "").expanduser()
    if not args.path or not where.is_dir():
        say(f"“{args.path or ''}” is not a folder on this computer.")
        return 1
    if known is not None:
        del config.folders[known[0]]
    config.folders[name] = str(where.resolve())
    save(config, directory)
    say(f"“{name}” is shared: {config.folders[name]}")
    say("Opsdesk may read the files directly in it and save new files there. It changes and deletes nothing.")
    return 0


def _status(config: Config, say: Say) -> int:
    say(f"Opsdesk Connector {__version__} on {platform.node() or 'this computer'}")
    if not config.paired:
        say("Not paired. Get a code in Opsdesk (Settings, Integrations), then run:")
        say("  opsdesk-connector pair CODE --server ADDRESS")
        return 1
    say(f"Paired with {config.company} at {config.server}, as {config.name}.")
    runner = Runner(config, Store(":memory:"), Cloud(config.server, config.token), books=_books(config, None))
    health = runner.health(fresh=True)
    tally = health["tally"]
    if tally is None:
        say("Tally: not set up.")
    else:
        say(f"Tally: {tally.get('problem') or 'answers, company “' + str(tally.get('company')) + '”'}")
    for folder in health["folders"]:
        say(f"Folder “{folder['name']}”: {folder['problem'] or 'shared'}")
    if not health["folders"]:
        say("Folders: none shared.")
    try:
        runner.cloud.poll(health, wait=0)
    except CloudError as error:
        say(f"Opsdesk: {error.detail}")
        return 1
    except OfflineError as error:
        say(f"Opsdesk: cannot be reached ({error}).")
        return 1
    say("Opsdesk: reachable.")
    return 0


def _books(config: Config, store: Store | None) -> TallyBooks | None:
    return TallyBooks(config.tally, store or Store(":memory:")) if config.tally is not None else None


def _run(config: Config, directory: Path, say: Say) -> int:
    if not config.paired:
        say("This computer is not paired yet: opsdesk-connector pair CODE --server ADDRESS")
        return 1
    logs = directory / "logs"
    logs.mkdir(parents=True, exist_ok=True)
    handlers: list[logging.Handler] = [
        logging.StreamHandler(),
        logging.handlers.RotatingFileHandler(
            logs / "connector.log", maxBytes=2_000_000, backupCount=3, encoding="utf-8"
        ),
    ]
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", handlers=handlers)
    store = Store(record_path(directory))
    store.forget_old()
    runner = Runner(config, store, Cloud(config.server, config.token), books=_books(config, store))
    for stop in (signal.SIGINT, signal.SIGTERM):
        signal.signal(stop, lambda *_: runner.stop.set())
    runner.run()
    store.close()
    return 0


def parser() -> argparse.ArgumentParser:
    top = argparse.ArgumentParser(
        prog="opsdesk-connector",
        description="Lets your company's Opsdesk work in Tally and in the folders you share, from this computer.",
    )
    top.add_argument("--version", action="version", version=f"opsdesk-connector {__version__}")
    commands = top.add_subparsers(dest="command", required=True)
    pair = commands.add_parser("pair", help="Pair this computer with your company's Opsdesk")
    pair.add_argument("code", help="The code from Opsdesk: Settings, Integrations")
    pair.add_argument("--server", help="The address of your Opsdesk, such as https://app.example.com")
    pair.add_argument("--name", help="What to call this computer in Opsdesk. Default: its own name")
    tally = commands.add_parser("tally", help="Set up Tally, and choose the company Opsdesk works in")
    tally.add_argument("--url", help="Where Tally answers. Default: http://localhost:9000")
    tally.add_argument("--company", help="The company in Tally, when several are open")
    tally.add_argument("--any", action="store_true", help="Work in whichever single company is open")
    tally.add_argument("--off", action="store_true", help="Stop using Tally on this computer")
    folder = commands.add_parser("folder", help="Share a folder with Opsdesk, or stop sharing one")
    folder.add_argument("what", choices=["add", "remove", "list"])
    folder.add_argument("name", nargs="?", help="The name Opsdesk knows the folder by")
    folder.add_argument("path", nargs="?", help="Where the folder is on this computer")
    commands.add_parser("status", help="Show how this computer is set up and whether everything answers")
    commands.add_parser("run", help="Work until stopped")
    commands.add_parser("unpair", help="Forget the pairing on this computer")
    return top


def _write_what_the_console_can() -> None:
    """An office computer's console may not have the quotation marks and the rupee sign this program
    writes. There such a letter becomes a question mark: it must never stop the program."""
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            with contextlib.suppress(OSError, ValueError):
                reconfigure(errors="replace")


def main(argv: Sequence[str] | None = None, *, directory: Path | None = None, say: Say = print) -> int:
    _write_what_the_console_can()
    args = parser().parse_args(argv)
    directory = directory or home()
    try:
        config = load(directory)
        if args.command == "pair":
            return _pair(args, config, directory, say)
        if args.command == "tally":
            return _tally(args, config, directory, say)
        if args.command == "folder":
            return _folder(args, config, directory, say)
        if args.command == "status":
            return _status(config, say)
        if args.command == "run":
            return _run(config, directory, say)
        config.token = config.device_id = ""
        save(config, directory)
        say("This computer is no longer paired. Remove it in Opsdesk too: Settings, Integrations.")
        return 0
    except ConfigError as error:
        say(str(error))
        return 1


if __name__ == "__main__":
    sys.exit(main())
