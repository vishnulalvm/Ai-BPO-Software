"""What an agent reaches outside Opsdesk: the tools each of its connections brings.

An agent is given connections in the builder ("Tools it can use"). A connection brings tools when three
things hold: Opsdesk has a connector for its kind (``CONNECTORS``), the company has connected it, and it
works. For every other connection the agent is told plainly that it cannot use it and why, so a step that
needs it says so instead of pretending.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, replace
from uuid import UUID

from opsdesk_api.core.config import Settings
from opsdesk_api.core.db import Database
from opsdesk_api.core.secrets import Vault
from opsdesk_api.modules.agents.models import Agent
from opsdesk_api.modules.devices.service import Office
from opsdesk_api.modules.files.keeper import Keeper
from opsdesk_api.modules.files.scanner import scanner_from
from opsdesk_api.modules.files.service import Intake
from opsdesk_api.modules.files.storage import Storage
from opsdesk_api.modules.integrations.calls import Outside
from opsdesk_api.modules.integrations.connectors import BY_COMPUTER
from opsdesk_api.modules.integrations.enums import IntegrationKind, IntegrationStatus
from opsdesk_api.modules.integrations.excel import Excel
from opsdesk_api.modules.integrations.gmail import Gmail
from opsdesk_api.modules.integrations.models import Integration
from opsdesk_api.modules.integrations.service import Connections
from opsdesk_api.modules.integrations.sheets import Sheets
from opsdesk_api.modules.mcp.service import Servers

from .books import book_tools, undo_voucher
from .mail import mail_tools
from .office import folder_tools, undo_file
from .outside import Undo, take_back_tool
from .servers import ServerLink, server_words
from .sheets import sheet_tools, undo_sheet
from .tools import Tool
from .workbooks import undo_workbook, workbook_tools


@dataclass(frozen=True)
class Hands:
    """What the connector tools work with. One per process."""

    connections: Connections
    gmail: Gmail
    sheets: Sheets
    excel: Excel
    keeper: Keeper
    # The company's office computer: Tally and the shared folders.
    office: Office
    # The MCP servers companies added.
    servers: Servers

    @classmethod
    def of(
        cls,
        db: Database,
        settings: Settings,
        storage: Storage,
        *,
        connections: Connections | None = None,
        intake: Intake | None = None,
        office: Office | None = None,
        servers: Servers | None = None,
    ) -> "Hands":
        connections = connections or Connections(db, settings, Vault.from_settings(settings))
        outside = Outside(connections)
        intake = intake or Intake(db, storage, scanner_from(settings), check_seconds=settings.files_check_seconds)
        return cls(
            connections=connections,
            gmail=Gmail(outside, settings),
            sheets=Sheets(outside, settings),
            excel=Excel(outside, settings),
            keeper=Keeper(db, storage, intake, max_bytes=settings.files_max_bytes),
            office=office or Office(db, settings),
            servers=servers or Servers(db, settings, Vault.from_settings(settings)),
        )

    async def close(self) -> None:
        await self.connections.close()


@dataclass(frozen=True)
class Link:
    """One of an agent's connections, as the agent is told about it."""

    id: UUID
    kind: IntegrationKind
    name: str
    account: str | None
    # Why its tools are not offered. Empty: they are.
    idle: str = ""


def _gmail(hands: Hands, link: Link, agent: Agent, in_task: bool) -> Sequence[Tool]:
    return mail_tools(hands.gmail, hands.keeper, account=link.account, agent=agent.name, in_task=in_task)


def _sheets(hands: Hands, link: Link, agent: Agent, in_task: bool) -> Sequence[Tool]:
    return sheet_tools(hands.sheets, account=link.account, agent=agent.name, in_task=in_task)


def _excel(hands: Hands, link: Link, agent: Agent, in_task: bool) -> Sequence[Tool]:
    return workbook_tools(hands.excel, account=link.account, agent=agent.name, in_task=in_task)


def _tally(hands: Hands, link: Link, agent: Agent, in_task: bool) -> Sequence[Tool]:
    return book_tools(hands.office, account=link.account, agent=agent.name, in_task=in_task)


def _folders(hands: Hands, link: Link, agent: Agent, in_task: bool) -> Sequence[Tool]:
    return folder_tools(hands.office, hands.keeper, account=link.account, agent=agent.name, in_task=in_task)


# The tools each kind of connection brings. A kind that is not here has no connector yet.
CONNECTORS: Mapping[IntegrationKind, Callable[[Hands, Link, Agent, bool], Sequence[Tool]]] = {
    IntegrationKind.GMAIL: _gmail,
    IntegrationKind.SHEETS: _sheets,
    IntegrationKind.EXCEL: _excel,
    IntegrationKind.FOLDERS: _folders,
    IntegrationKind.TALLY: _tally,
}

# How what a task put outside is taken back, by the name of the app as it is kept with it.
UNDO: Mapping[IntegrationKind, Callable[[Hands, Agent], tuple[str, Undo]]] = {
    IntegrationKind.SHEETS: lambda hands, agent: ("Google Sheets", undo_sheet(hands.sheets, agent.name)),
    IntegrationKind.EXCEL: lambda hands, agent: ("Excel", undo_workbook(hands.excel, agent.name)),
    IntegrationKind.TALLY: lambda hands, agent: ("Tally", undo_voucher(hands.office, agent.name)),
    IntegrationKind.FOLDERS: lambda hands, agent: ("Local folders", undo_file(hands.office, agent.name)),
}

# What the agent is told it can do with a connection that works. ``in_task`` picks the sentence.
WORDS: Mapping[IntegrationKind, tuple[str, str]] = {
    IntegrationKind.GMAIL: (
        "search it with search_mail and read a message with read_mail before you state anything it says. "
        "save_mail_attachment puts an attachment with the task's files, where read_file opens it. draft_mail "
        "saves a draft for a person to send. You have no tool that sends mail: a message is sent only by a "
        "message step of the workflow.",
        "search it with search_mail and read a message with read_mail before you state anything it says. "
        "Attachments are opened and replies are drafted in a task, not here.",
    ),
    IntegrationKind.SHEETS: (
        "read_sheet reads a spreadsheet the account can open, named by its link or id: read before you state "
        "what a sheet holds. append_rows adds rows and update_cells changes cells: use them only where the step "
        "asks for it, and say in your answer exactly what you wrote and where. You cannot list the account's "
        "spreadsheets: when no link or id is given, say that one is needed.",
        "read_sheet reads a spreadsheet the account can open, named by its link or id: read before you state "
        "what a sheet holds. Sheets are changed in a task, not here.",
    ),
    IntegrationKind.EXCEL: (
        "find_workbooks finds a workbook in the account's OneDrive and read_workbook reads it: read before "
        "you state what a workbook holds. append_workbook_rows adds rows and update_workbook_cells changes "
        "cells: use them only where the step asks for it, and say in your answer exactly what you wrote and "
        "where.",
        "find_workbooks finds a workbook in the account's OneDrive and read_workbook reads it: read before "
        "you state what a workbook holds. Workbooks are changed in a task, not here.",
    ),
    IntegrationKind.TALLY: (
        "find_ledgers, find_stock_items and find_vouchers read the company's books in Tally: read before you "
        "state what the books hold. post_voucher posts one voucher there: use it only where the step asks for "
        "it, take every ledger's exact name from find_ledgers, check with find_vouchers that it is not posted "
        "already, and say in your answer what you posted, with its number. A voucher this task posted can be "
        "corrected with post_voucher, and cancelled with take_back. You cannot change any other voucher, and "
        "you cannot create a ledger: when one is missing, say which.",
        "find_ledgers, find_stock_items and find_vouchers read the company's books in Tally: read before you "
        "state what the books hold. Vouchers are posted in a task, not here.",
    ),
    IntegrationKind.FOLDERS: (
        "list_folder lists the files of a shared folder on the office computer, and fetch_folder_file brings "
        "one to this task's files, where read_file opens it. save_to_folder saves a new text file there: use "
        "it only where the step asks for it, and say in your answer what you saved and where. You cannot "
        "change, move or delete a file that this task did not save, and you reach no folder that is not shared.",
        "list_folder lists the files of a shared folder on the office computer. Files are fetched and saved "
        "in a task, not here.",
    ),
}


def links(agent: Agent, hands: Hands | None) -> list[Link]:
    """The agent's connections, each with whether it can be used right now."""
    found: dict[IntegrationKind, Link] = {}
    for integration in agent.tools:
        link = Link(integration.id, integration.kind, integration.name, integration.account, _idle(integration, hands))
        found.setdefault(integration.kind, link)
    # In one order every time: a prompt that begins the same way is cheaper to read again.
    return sorted(found.values(), key=lambda link: link.name)


def _idle(integration: Integration, hands: Hands | None) -> str:
    if hands is None or integration.kind not in CONNECTORS:
        return "agents cannot work in it from Opsdesk yet"
    if integration.status is IntegrationStatus.NOT_CONNECTED:
        return "it is not connected"
    if integration.status is IntegrationStatus.ATTENTION and integration.kind in BY_COMPUTER:
        # The office computer is off or offline, or Tally is closed: someone at the office puts it right.
        return f"it cannot be reached right now: {integration.note or 'the office computer does not answer'}"
    if integration.status is IntegrationStatus.ATTENTION:
        return "it needs to be connected again"
    return ""


def tools_for(hands: Hands | None, agent: Agent, *, in_task: bool) -> list[Tool]:
    """The tools of the agent's connections that work."""
    if hands is None:
        return []
    usable = [link for link in links(agent, hands) if not link.idle]
    tools = [
        replace(tool, connection=link.kind.value)
        for link in usable
        for tool in CONNECTORS[link.kind](hands, link, agent, in_task)
    ]
    undo = dict(UNDO[link.kind](hands, agent) for link in usable if link.kind in UNDO)
    return [*tools, take_back_tool(undo)] if in_task and undo else tools


def reach_words(found: Sequence[Link], servers: Sequence[ServerLink] = (), *, in_task: bool) -> str:
    """The sentences of a prompt that say what the agent reaches outside Opsdesk, and what it does not."""
    here = "attached to the task" if in_task else "attached here"
    sentences: list[str] = []
    for link in found:
        if not link.idle:
            account = f" ({link.account})" if link.account else ""
            sentences.append(
                f"The company's {link.name}{account} is connected for you: {WORDS[link.kind][0 if in_task else 1]}"
            )
    idle = [link for link in found if link.idle]
    if idle:
        sentences.append(
            "Named for you but not usable now: "
            + "; ".join(f"{link.name} ({link.idle})" for link in idle)
            + ". A step that needs one of them cannot be done: say so, and say which."
        )
    if servers:
        sentences.append(server_words(servers, in_task=in_task))
    if not found and not servers:
        sentences.append("Nothing outside Opsdesk is connected for you.")
    usable = [link.name for link in found if not link.idle] + [link.name for link in servers if not link.idle]
    if usable:
        sentences.append(
            f"Beyond what these tools do, you cannot open the books or any document that is not {here}, and you "
            "cannot send, post, pay or change anything outside Opsdesk. Never say that you did something "
            "your tools did not do."
        )
    else:
        sentences.append(
            f"You cannot open a mailbox, the books, or any document that is not {here}, and you cannot send, "
            "post, pay or change anything outside Opsdesk. Never say that you did."
        )
    return " ".join(sentences)
