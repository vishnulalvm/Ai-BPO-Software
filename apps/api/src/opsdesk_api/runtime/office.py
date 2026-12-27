"""An agent's tools for the folders the company shares from its office computer.

Three tools: see what is in a folder, bring one of its files to the task, and save a text file there, or
write one the task saved before anew. Saving changes something outside Opsdesk (``changes_things``): the
toolbox runs it only for an agent that works on its own, or at a step a person has approved, and it is
offered in tasks only.

The office computer does the work (``modules.devices``). It decides what a folder's name means: a tool
names a shared folder and a file in it, never a path.
"""

import hashlib
from collections.abc import Awaitable, Callable, Sequence
from datetime import UTC, datetime
from functools import wraps
from uuid import UUID

import structlog
from pydantic import Field

from opsdesk_api.modules.approvals.enums import ActionKind
from opsdesk_api.modules.approvals.rules import Risk
from opsdesk_api.modules.devices.service import Office, OfficeError, RefusedError, UnansweredError
from opsdesk_api.modules.files.keeper import Keeper, NotKeptError
from opsdesk_api.modules.files.kinds import size_words
from opsdesk_api.modules.integrations.enums import WriteKind

from .grids import did_it
from .mail import short
from .outside import REPLACES, Place, Put, Undo, begin, digest_of, gone, placing, settle, times_used, undone
from .tools import Args, Plan, Reach, Tool, planned

log = structlog.get_logger("opsdesk.runtime")

LISTED = 100
SAVE_CHARS = 200_000
FOLDER = "The folder's name, as it is shared from the office computer."


def maybe_done(error: OfficeError) -> bool:
    """Whether the work may have been done all the same: the computer took it and did not answer, or Tally
    did not answer the computer, whose words then say that it "is not known"."""
    return isinstance(error, UnansweredError) or "is not known" in error.reason


def through_office[A, R](run: Callable[[Reach, A], Awaitable[R]]) -> Callable[[Reach, A], Awaitable[R | str]]:
    """What goes wrong on the way to the office computer becomes words the model can pass on, not a failed
    step: what happened, and whether anything was done."""

    @wraps(run)
    async def wrapped(reach: Reach, args: A) -> R | str:
        try:
            return await run(reach, args)
        except RefusedError as error:
            log.info("office_refused", tool=run.__name__, reason=error.reason[:300])
            return f"Not done. The office computer says: {short(error.reason, 1500)}"
        except UnansweredError as error:
            return (
                f"Not known: {error.reason} Do not try it another way. Say in your answer that it is not "
                "known whether this was done, and that the task can be tried again later."
            )
        except OfficeError as error:
            return f"Not done: {error.reason} Say so in your answer. The task can be tried again."

    return wrapped


class ListFolder(Args):
    folder: str = Field(description=FOLDER)


class FetchFile(Args):
    folder: str = Field(description=FOLDER)
    name: str = Field(description="The file's name, exactly as list_folder lists it.")


class SaveToFolder(Args):
    folder: str = Field(description=FOLDER)
    name: str = Field(description="The file's name, ending in .csv, .txt, .json, .xml or .md.")
    text: str = Field(description="What the file holds, whole.")
    replaces: str = Field("", description=REPLACES)


def mark_of(name: str, text: str) -> str:
    """What tells the saved file from another: the digest of its bytes, as the connector writes them (a CSV
    file begins with the mark that makes Excel read it as UTF-8)."""
    return hashlib.sha256(text.encode("utf-8-sig" if name.lower().endswith(".csv") else "utf-8")).hexdigest()


async def take_file(office: Office, reach: Reach, put: Put) -> None:
    """Take a file the task saved out of its folder again. One somebody changed is left, and that is raised."""
    place = put.place
    await office.ask(
        reach.company_id,
        "folders",
        "remove",
        {"folder": place["folder"], "name": place["name"], "was": place["mark"]},
        key=f"{place['first']}:{place.get('fixes') or 0}:remove",
    )


def undo_file(office: Office, agent: str) -> Undo:
    async def undo(reach: Reach, put: Put, reason: str) -> str:
        async def remove(reach: Reach, _reason: str) -> str:
            await take_file(office, reach, put)
            await gone(reach, put, f"{agent} took {put.summary} away again")
            return f"Taken back: {put.summary} is not there any more ({put.name})."

        return await through_office(remove)(reach, reason)

    return undo


def when(seconds: object) -> str:
    try:
        return f"{datetime.fromtimestamp(float(str(seconds)), UTC):%Y-%m-%d %H:%M} UTC"
    except (ValueError, OverflowError, OSError):
        return "time unknown"


def folder_tools(office: Office, keeper: Keeper, *, account: str | None, agent: str, in_task: bool) -> Sequence[Tool]:
    """The folder tools of one agent. ``in_task``: fetching and saving are offered in tasks only."""
    where = f"the office computer's shared folders ({account})" if account else "the office computer's shared folders"

    async def list_folder(reach: Reach, args: ListFolder) -> str:
        found = await office.ask(reach.company_id, "folders", "list", {"folder": args.folder})
        files = [file for file in found.get("files") or [] if isinstance(file, dict)]
        name = short(str(found.get("folder") or args.folder), 80)
        if not files:
            return f"The folder “{name}” holds no files."
        lines = [f"The folder “{name}”, newest first, each file as “name | size | changed”:"]
        for file in files[:LISTED]:
            size = size_words(int(file.get("size") or 0))
            lines.append(f"{short(str(file.get('name')), 200)} | {size} | {when(file.get('modified'))}")
        more = len(files) - LISTED + int(found.get("more") or 0)
        if more > 0:
            lines.append(f"[{more} older files are not listed.]")
        return "\n".join(lines)

    async def fetch_folder_file(reach: Reach, args: FetchFile) -> str:
        assert reach.task_id is not None  # offered in tasks only
        refusal = keeper.refusal(args.name, 1)
        if refusal is not None:
            return f"Not fetched. {refusal}"
        got = await office.ask(reach.company_id, "folders", "fetch", {"folder": args.folder, "name": args.name})
        try:
            file = await keeper.brought(reach.company_id, UUID(str(got.get("file"))))
        except ValueError:
            file = None
        if file is None:
            return f"Not fetched: “{args.name}” did not arrive. The task can be tried again."
        try:
            file = await keeper.put(
                reach.company_id, reach.task_id, file, who=agent, source=f"the folder “{short(args.folder, 80)}”"
            )
        except NotKeptError as error:
            return f"Not fetched. {error}"
        return f"“{file.name}” is now with the task's files. Open it with read_file before you say what it holds."

    async def save_to_folder(reach: Reach, args: SaveToFolder) -> Plan | str:
        assert reach.task_id is not None  # offered in tasks only
        if not args.text:
            return "Not saved. The file would be empty."
        if len(args.text) > SAVE_CHARS:
            return f"Not saved. One call saves at most {SAVE_CHARS} characters."
        # The same file from the same step of the same task is saved once, however often the step runs.
        digest = digest_of("folders.save", args.folder.casefold(), args.name, args.text)

        async def look(put: Put) -> Place | None:
            found = await office.ask(reach.company_id, "folders", "list", {"folder": put.place["folder"]})
            names = {str(file.get("name")) for file in found.get("files") or [] if isinstance(file, dict)}
            return put.place if put.place["name"] in names else None

        found = await placing(reach, WriteKind.FILE, digest, args.replaces, look=look, repeats=True)
        if isinstance(found, str):
            return found
        put = found.put
        if found.how == "there" and put is not None:
            told = f"Already saved: {put.summary}. This task saved it before; nothing was saved again.{found.still}"

            async def say() -> str:
                return told

            return Plan(say, None)
        where = f"“{args.name}” in the shared folder “{args.folder}” on the office computer"
        if found.how == "correct" and put is not None:
            return Plan(
                lambda: correct(reach, args, digest, put),
                Risk(ActionKind.FILE, f"Save {where} anew, in place of {put.summary}"),
            )
        further = found.how == "further"
        tried = put if found.how == "again" else None
        return Plan(
            lambda: save(reach, args, digest, tried),
            Risk(ActionKind.FILE, f"Save {'another file, ' if further else ''}{where}", exact=further),
            because=found.because,
        )

    def holding(args: SaveToFolder, first: str, fixes: int = 0) -> dict[str, object]:
        return {
            "app": "Local folders",
            "action": ActionKind.FILE.value,
            "folder": args.folder,
            "name": args.name,
            "mark": mark_of(args.name, args.text),
            "first": first,
            "fixes": fixes,
        }

    def in_words(args: SaveToFolder) -> str:
        return f"“{args.name}” in the folder “{short(args.folder, 80)}”"

    async def save(reach: Reach, args: SaveToFolder, digest: str, tried: Put | None) -> str:
        base = f"{reach.task_id}:{reach.step or ''}:{digest[:32]}"
        if tried is None:
            used = await times_used(reach, base)
            first = f"{base}:{used}" if used else base
            tried = await begin(reach, WriteKind.FILE, digest, in_words(args), holding(args, first))
        try:
            await office.ask(
                reach.company_id,
                "folders",
                "save",
                {"folder": args.folder, "name": args.name, "text": args.text},
                key=str(tried.place["first"]),
            )
        except OfficeError as error:
            if not maybe_done(error):
                await undone(reach, tried)
            raise
        await settle(reach, tried, place=tried.place, line=f"{agent} saved {in_words(args)} on the office computer")
        return f"Saved {in_words(args)}. Its name is {tried.name}."

    async def correct(reach: Reach, args: SaveToFolder, digest: str, put: Put) -> str:
        place = put.place
        same = place["name"] == args.name and str(place["folder"]).casefold() == args.folder.casefold()
        if not same:
            # Another name: the right file is saved first, and the wrong one goes after that.
            said = await save(reach, args, digest, None)
            try:
                await take_file(office, reach, put)
            except OfficeError as error:
                return (
                    f"{said} But {put.name} ({put.summary}) was not taken away. {error.reason} Say so in your answer."
                )
            await gone(reach, put, f"{agent} took {put.summary} away again")
            return f"{said} It takes the place of {put.name}, which is not there any more."
        fixes = int(place.get("fixes") or 0) + 1
        await office.ask(
            reach.company_id,
            "folders",
            "replace",
            {"folder": place["folder"], "name": args.name, "text": args.text, "was": place["mark"]},
            key=f"{place['first']}:{fixes}:{digest[:16]}",
        )
        await settle(
            reach,
            put,
            key=digest,
            place=holding(args, str(place["first"]), fixes),
            line=f"{agent} saved {in_words(args)} on the office computer anew",
        )
        return f"Corrected: {put.name}, {in_words(args)}, holds the new text now."

    tools = [
        Tool(
            "list_folder",
            f"List the files in one of {where}: name, size and when each was last changed. Only files directly "
            "in the folder are listed.",
            ListFolder,
            through_office(list_folder),
            doing=lambda args: f"Looking in the folder “{args.folder}”",
        )
    ]
    if in_task:
        tools += [
            Tool(
                "fetch_folder_file",
                "Bring a file from a shared folder to this task's files, where read_file opens it. The file in "
                "the folder is not changed.",
                FetchFile,
                through_office(fetch_folder_file),
                doing=lambda args: f"Fetching “{args.name}” from the folder “{args.folder}”",
            ),
            Tool(
                "save_to_folder",
                "Save a new text file (CSV, TXT, JSON, XML or MD) in a shared folder on the office computer, or "
                "save one this task saved before anew (replaces). No other file is ever written over: choose a "
                "name that is not taken. This changes the company's folder.",
                SaveToFolder,
                plan=planned(through_office, save_to_folder),
                changes_things=True,
                did=did_it,
                doing=lambda args: f"Saving “{args.name}” in the folder “{args.folder}”",
            ),
        ]
    return tools
