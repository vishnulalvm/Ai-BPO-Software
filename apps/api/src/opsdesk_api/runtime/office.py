"""An agent's tools for the folders the company shares from its office computer.

Three tools: see what is in a folder, bring one of its files to the task, and save a new text file there.
Saving changes something outside Opsdesk (``changes_things``): the toolbox runs it only for an agent that
works on its own, or at a step a person has approved, and it is offered in tasks only.

The office computer does the work (``modules.devices``). It decides what a folder's name means: a tool
names a shared folder and a file in it, never a path.
"""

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

from .grids import added_before, did_it, digest_of, note
from .mail import short
from .tools import Args, Reach, Tool

log = structlog.get_logger("opsdesk.runtime")

LISTED = 100
SAVE_CHARS = 200_000
FOLDER = "The folder's name, as it is shared from the office computer."


def through_office[A](run: Callable[[Reach, A], Awaitable[str]]) -> Callable[[Reach, A], Awaitable[str]]:
    """What goes wrong on the way to the office computer becomes words the model can pass on, not a failed
    step: what happened, and whether anything was done."""

    @wraps(run)
    async def wrapped(reach: Reach, args: A) -> str:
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
    name: str = Field(description="The new file's name, ending in .csv, .txt, .json, .xml or .md.")
    text: str = Field(description="What the file holds, whole.")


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

    async def save_to_folder(reach: Reach, args: SaveToFolder) -> str:
        assert reach.task_id is not None  # offered in tasks only
        if not args.text:
            return "Not saved. The file would be empty."
        if len(args.text) > SAVE_CHARS:
            return f"Not saved. One call saves at most {SAVE_CHARS} characters."
        # The same file from the same step of the same task is saved once, however often the step runs.
        digest = digest_of("folders.save", args.folder.casefold(), args.name, args.text)
        before = await added_before(reach, digest)
        if before is not None:
            return f"“{args.name}” is already saved ({before}): this step saved it when it ran before."
        saved = await office.ask(
            reach.company_id,
            "folders",
            "save",
            {"folder": args.folder, "name": args.name, "text": args.text},
            key=f"{reach.task_id}:{reach.step or ''}:{digest[:32]}",
        )
        put = f"the folder “{short(str(saved.get('folder') or args.folder), 80)}”"
        await note(reach, f"{agent} saved “{args.name}” in {put} on the office computer", added=(digest, put))
        return f"Saved “{args.name}” in {put}."

    tools = [
        Tool(
            "list_folder",
            f"List the files in one of {where}: name, size and when each was last changed. Only files directly "
            "in the folder are listed.",
            ListFolder,
            through_office(list_folder),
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
            ),
            Tool(
                "save_to_folder",
                "Save a new text file (CSV, TXT, JSON, XML or MD) in a shared folder on the office computer. A "
                "file that is there is never written over: choose a name that is not taken. This changes the "
                "company's folder.",
                SaveToFolder,
                through_office(save_to_folder),
                changes_things=True,
                risk=lambda args: Risk(
                    ActionKind.FILE, f"Save “{args.name}” in the shared folder “{args.folder}” on the office computer"
                ),
                did=did_it,
            ),
        ]
    return tools
