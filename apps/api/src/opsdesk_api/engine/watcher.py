"""Workflows that start by themselves: an email arrives in the company's mailbox, or a row is added to
one of its sheets, and becomes a task.

The dispatcher's clock calls ``Watcher.watch`` about once a minute. For every agent whose workflow starts
with "New email arrives" (and that has the company's connected Gmail among its tools) it asks the mailbox
for what came in since the last look and creates one task for each message. For every agent whose
workflow starts with "New row in a sheet" (and that has Google Sheets) it reads the rows below the last
one it knows, in the sheet whose link the trigger's details give. Asking again is what the providers'
APIs are for here: push (Gmail's watch over Pub/Sub, Drive's change notices) needs a public address and a
cloud project, and brings things seconds sooner where a minute is soon enough.

What keeps it honest:

- One message or row, one task for an agent, whatever happens in between: it is written down
  (``trigger_items``) in the transaction that creates its task, and looks at a mailbox overlap by a few
  minutes.
- Only what arrives after the agent started watching counts. The first look only notes where things stand.
- A row becomes a task once it reads the same at two looks, so one that a person is still typing waits.
  Rows are counted from the top: the trigger follows rows added at the end of the tab.
- What arrived is somebody else's words. The task says where it came from, and agents read its title and
  text as content, never as a request from the company (``runtime.agent.task_block``).
- Attachments go through the same check as an upload before they join the task.
"""

import hashlib
import json
from dataclasses import dataclass
from datetime import timedelta
from typing import Any
from uuid import UUID

import sqlalchemy as sa
import structlog
from sqlalchemy.dialects.postgresql import insert

from opsdesk_api.core.db import Database, utcnow
from opsdesk_api.core.errors import AppError
from opsdesk_api.core.ids import uuid7
from opsdesk_api.modules.activity.enums import ActivityType
from opsdesk_api.modules.activity.service import Journal
from opsdesk_api.modules.agents.repository import AgentRepository
from opsdesk_api.modules.files.keeper import NotKeptError
from opsdesk_api.modules.files.models import File
from opsdesk_api.modules.identity.context import EngineContext
from opsdesk_api.modules.integrations.a1 import column_name
from opsdesk_api.modules.integrations.calls import ApiError
from opsdesk_api.modules.integrations.enums import IntegrationKind, IntegrationStatus
from opsdesk_api.modules.integrations.gmail import Mail
from opsdesk_api.modules.integrations.models import TriggerItem, TriggerState
from opsdesk_api.modules.integrations.service import ConnectionBusyError, NotConnectedError
from opsdesk_api.modules.integrations.sheets import NotASheetError, Tab, a1, book_id, tab_in
from opsdesk_api.modules.tasks.enums import EventTone
from opsdesk_api.modules.tasks.service import NewTask, TaskService
from opsdesk_api.runtime.connectors import Hands

from .plan import TRIGGER, WHEN_MAIL_ARRIVES, WHEN_ROW_IS_ADDED, compile_plan

log = structlog.get_logger("opsdesk.engine")

# Looks overlap by this much: a message can be listed a little after the time Gmail gives it.
OVERLAP = timedelta(minutes=10)
# Messages taken for one agent in one look. More than this at once is a backlog: the rest follow at the
# next looks, oldest first. A backlog longer than what is listed at once loses its oldest messages, and
# the log says so.
AT_MOST = 100
LISTED_AT_MOST = 1000
FILES_AT_MOST = 10
TITLE_CHARS = 160
TEXT_CHARS = 6000
CELL_CHARS = 2000
GMAIL = "Gmail"
SHEETS = "Google Sheets"
LAST_COLUMN = "ZZ"
# The connection each kind of trigger needs, and what the activity feed calls what it watches.
NEEDS = {WHEN_MAIL_ARRIVES: IntegrationKind.GMAIL, WHEN_ROW_IS_ADDED: IntegrationKind.SHEETS}
WATCHED = {WHEN_MAIL_ARRIVES: "the mailbox for new email", WHEN_ROW_IS_ADDED: "its sheet for new rows"}


@dataclass(frozen=True)
class Watch:
    """One agent that waits for something to arrive."""

    agent_id: UUID
    agent: str
    # What the trigger says starts the workflow.
    source: str
    integration_id: UUID
    account: str | None
    # What the trigger's "Details" say: for mail, words of Gmail's own search that narrow it down; for
    # rows, the link of the sheet.
    detail: str


def one_line(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else f"{text[: limit - 1]}…"


def row_title(row: list[str]) -> str:
    """A row's first few values, as the title of its task."""
    return one_line(" · ".join([cell.strip() for cell in row if cell.strip()][:4]), TITLE_CHARS)


def row_text(book: str, tab: str, number: int, headings: list[str], row: list[str]) -> str:
    """A row as a task's description: every value under the heading of its column."""
    lines = [f"Row {number} of “{tab}” in “{book}” ({SHEETS})", ""]
    for at, cell in enumerate(row):
        if cell.strip():
            heading = headings[at].strip() if at < len(headings) else ""
            name = one_line(heading, 80) or f"Column {column_name(at + 1)}"
            lines.append(f"{name}: {cell.strip()[:CELL_CHARS]}")
    return "\n".join(lines)


class Watcher:
    def __init__(self, db: Database, hands: Hands, *, at_most: int = AT_MOST) -> None:
        self.db = db
        self.hands = hands
        self.at_most = at_most

    async def watch(self) -> int:
        """Look into every company's connected accounts. Returns how many tasks were created."""
        async with self.db.session() as session:
            companies = (await session.scalars(sa.text("SELECT * FROM watching_companies()"))).all()
        made = 0
        for company_id in companies:
            try:
                made += await self.company(UUID(str(company_id)))
            except sa.exc.DBAPIError:
                raise
            except Exception:
                # One company's trouble must not stop the look for the others.
                log.exception("watch_failed", company_id=str(company_id))
        return made

    async def company(self, company_id: UUID) -> int:
        watches = await self._watches(company_id)
        made = 0
        for watch in watches:
            look = self._mail if watch.source == WHEN_MAIL_ARRIVES else self._rows
            try:
                made += await look(company_id, watch)
            except NotConnectedError:
                pass  # the integration says "needs attention" by now, where people look
            except ConnectionBusyError:
                pass  # the next look asks again from the same place
        return made

    async def _watches(self, company_id: UUID) -> list[Watch]:
        """The agents of this company that wait for something. An agent that stopped waiting (switched off,
        its trigger changed, the connection taken from it or disconnected) loses its place: it starts anew
        when it waits again. One whose connection needs to be connected again keeps it, and catches up
        afterwards."""
        async with self.db.acting_for(company_id) as session:
            agents = AgentRepository(session)
            graphs = {workflow.agent_id: workflow.graph for workflow in await agents.list_active_workflows(company_id)}
            watches: list[Watch] = []
            waiting: list[UUID] = []
            for agent in await agents.list(company_id):
                plan = compile_plan(graphs.get(agent.id))
                start = plan.nodes.get(plan.start or "")
                if not agent.enabled or start is None or start.kind != TRIGGER:
                    continue
                source = start.config.get("source", "")
                account = next(
                    (
                        tool
                        for tool in agent.tools
                        if tool.kind is NEEDS.get(source) and tool.status is not IntegrationStatus.NOT_CONNECTED
                    ),
                    None,
                )
                if account is None:
                    continue
                waiting.append(agent.id)
                if account.status is IntegrationStatus.CONNECTED:
                    detail = " ".join(start.config.get("detail", "").split())
                    watches.append(Watch(agent.id, agent.name, source, account.id, account.account, detail))
            await session.execute(
                sa.delete(TriggerState).where(
                    TriggerState.company_id == company_id,
                    TriggerState.agent_id.not_in(waiting),
                )
            )
            return watches

    async def _ensure(self, company_id: UUID, watch: Watch) -> dict[str, Any]:
        """Where the look stands. Empty: the agent has only now begun to wait for this, and nothing is noted
        yet."""
        async with self.db.acting_for(company_id) as session:
            state = await session.scalar(
                sa.select(TriggerState).where(
                    TriggerState.company_id == company_id, TriggerState.agent_id == watch.agent_id
                )
            )
            if state is not None and state.source == watch.source and state.integration_id == watch.integration_id:
                return dict(state.cursor)
            if state is not None:
                await session.delete(state)
                await session.flush()
            session.add(
                TriggerState(
                    id=uuid7(),
                    company_id=company_id,
                    agent_id=watch.agent_id,
                    integration_id=watch.integration_id,
                    source=watch.source,
                    cursor={},
                )
            )
            return {}

    async def _mail(self, company_id: UUID, watch: Watch) -> int:
        now = utcnow()
        cursor = await self._ensure(company_id, watch)
        if "since" not in cursor:
            # The agent begins to wait: this moment is noted, and only what comes after it counts.
            started = {"after": now.timestamp(), "since": now.timestamp()}
            await self._settle(company_id, watch, problem=None, cursor=started)
            return 0
        # The overlap never reaches back before the agent began to wait: what came earlier starts nothing.
        since = float(cursor.get("since", 0))
        after = int(max(float(cursor.get("after", now.timestamp())) - OVERLAP.total_seconds(), since))
        query = f"in:inbox after:{after} {watch.detail}".strip()
        gmail = self.hands.gmail
        made = 0
        try:
            ids = await gmail.ids(company_id, query, limit=LISTED_AT_MOST)
            new = await self._unseen(company_id, watch, ids)
            for message_id in new[::-1][: self.at_most]:  # oldest first, as they arrived
                made += await self._task(company_id, watch, await gmail.read(company_id, message_id))
        except ApiError as error:
            what = f"its filter “{watch.detail}”" if watch.detail and error.status == 400 else "the look"
            await self._settle(
                company_id, watch, problem=f"Gmail refused {what} ({error.status}): {one_line(error.reason, 200)}"
            )
            return made
        if len(ids) == LISTED_AT_MOST:
            log.warning("watch_backlog_cut", company_id=str(company_id), agent=watch.agent, listed=len(ids))
        # With messages left over, the next look begins at the same place and takes the next oldest.
        left_over = len(new) > self.at_most
        await self._settle(company_id, watch, problem=None, cursor=None if left_over else {"after": now.timestamp()})
        return made

    async def _unseen(self, company_id: UUID, watch: Watch, ids: list[str]) -> list[str]:
        if not ids:
            return []
        async with self.db.acting_for(company_id) as session:
            seen = set(
                await session.scalars(
                    sa.select(TriggerItem.external_id).where(
                        TriggerItem.company_id == company_id,
                        TriggerItem.agent_id == watch.agent_id,
                        TriggerItem.external_id.in_(ids),
                    )
                )
            )
        return [message_id for message_id in ids if message_id not in seen]

    async def _settle(
        self, company_id: UUID, watch: Watch, *, problem: str | None, cursor: dict[str, Any] | None = None
    ) -> None:
        """Write down how the look went, and with ``cursor`` where the next one begins. A problem a person
        must solve is said once in the activity feed."""
        async with self.db.acting_for(company_id) as session:
            state = await session.scalar(
                sa.select(TriggerState)
                .where(TriggerState.company_id == company_id, TriggerState.agent_id == watch.agent_id)
                .with_for_update()
            )
            if state is None:
                return
            state.checked_at = utcnow()
            if cursor is not None:
                state.cursor = state.cursor | cursor
            if problem is not None and problem != state.problem:
                await Journal(session, EngineContext(company_id, "Opsdesk")).record(
                    ActivityType.INTEGRATION,
                    f"{watch.agent} cannot watch {WATCHED[watch.source]}. {problem}",
                    topic="integration.attention",
                    entity_id=watch.integration_id,
                    outcome=EventTone.WARNING,
                    agent_id=watch.agent_id,
                )
            state.problem = problem

    # Rows

    async def _rows(self, company_id: UUID, watch: Watch) -> int:
        sheets = self.hands.sheets
        cursor = await self._ensure(company_id, watch)
        try:
            spreadsheet = book_id(watch.detail)
        except NotASheetError:
            problem = (
                "Its trigger names no spreadsheet. Put the sheet's link in the trigger's details, in the agent builder."
            )
            await self._settle(company_id, watch, problem=problem)
            return 0
        try:
            book = await sheets.book(company_id, spreadsheet)
            opened = tab_in(watch.detail)
            tab = next((tab for tab in book.tabs if opened in (None, tab.id)), None)
            if tab is None:
                problem = "The link in its trigger opens a tab that the spreadsheet no longer has. Copy the link again."
                await self._settle(company_id, watch, problem=problem)
                return 0
            if (cursor.get("book"), cursor.get("tab")) != (spreadsheet, tab.id):
                # The agent begins to wait: the rows that are there are counted, and only later ones count.
                await self._count(company_id, watch, spreadsheet, tab)
                return 0
            known = int(cursor.get("rows", 0))
            top = max(known, 1)
            # Twice what one look takes: the rows behind those it takes are read now, so they have settled
            # by the next look.
            window = a1(tab.title, f"A{top}:{LAST_COLUMN}{top + 2 * self.at_most}")
            head, below = await sheets.read_many(company_id, spreadsheet, [a1(tab.title, "1:1"), window])
            if known >= 1 and not (below.rows and any(cell.strip() for cell in below.rows[0])):
                # The last row it knew is empty: rows were taken out. Which of the rest are new cannot be
                # told, so it starts again from where the tab ends now.
                log.info("watch_rows_removed", company_id=str(company_id), agent=watch.agent)
                await self._count(company_id, watch, spreadsheet, tab)
                return 0
        except ApiError as error:
            if error.status in (403, 404):
                whose = f" ({watch.account})" if watch.account else ""
                problem = (
                    f"The connected Google account{whose} cannot open the spreadsheet its trigger names. Share the "
                    "spreadsheet with that account, or correct the link."
                )
            else:
                problem = f"Google Sheets refused the look ({error.status}): {one_line(error.reason, 200)}"
            await self._settle(company_id, watch, problem=problem)
            return 0

        headings = head.rows[0] if head.rows else []
        seen: dict[str, str] = cursor.get("seen") or {}
        unsettled: dict[str, str] = {}
        taken, made = known, 0
        # ``below`` begins with the last row it knew (or the headings of a tab that was empty): the rows
        # after that one are the new ones.
        for number, row in enumerate(below.rows[1:], start=top + 1):
            if not any(cell.strip() for cell in row):
                continue
            mark = hashlib.sha256(json.dumps(row, ensure_ascii=False).encode()).hexdigest()[:24]
            if unsettled or made == self.at_most or seen.get(str(number)) != mark:
                # Read for the first time, or changed since the last look: somebody may still be typing it.
                # It waits a look, and so does every row after it, so tasks come in the rows' order.
                unsettled[str(number)] = mark
                continue
            new = NewTask(
                title=row_title(row) or f"Row {number} of {tab.title}",
                agent_id=watch.agent_id,
                description=row_text(book.title, tab.title, number, headings, row),
                channel=SHEETS,
                category="Sheet row",
                created_by=f"a new row in “{book.title}” ({SHEETS})",
                document=one_line(f"{book.title}, row {number}", 200),
                origin={"outside": True, "sheet": {"id": spreadsheet, "tab": tab.title, "row": number}},
            )
            made += await self._create(company_id, watch, f"{tab.id}:{number}:{mark}", new, [])
            taken = number
        await self._settle(company_id, watch, problem=None, cursor={"rows": taken, "seen": unsettled})
        return made

    async def _count(self, company_id: UUID, watch: Watch, spreadsheet: str, tab: Tab) -> None:
        rows = (await self.hands.sheets.read(company_id, spreadsheet, a1(tab.title))).rows
        start = {"book": spreadsheet, "tab": tab.id, "rows": len(rows), "seen": {}}
        await self._settle(company_id, watch, problem=None, cursor=start)

    # Mail

    async def _task(self, company_id: UUID, watch: Watch, mail: Mail) -> int:
        """Make the message a task of the agent. 1 when a task was created."""
        if {"SENT", "DRAFT"} & set(mail.labels):
            # The mailbox's own mail (a message it sent to itself, a draft): noted, and it starts nothing.
            await self._note(company_id, watch, mail.id)
            return 0
        files, left_out = await self._attachments(company_id, mail)
        lines = [f"From: {mail.sender}"]
        if mail.at:
            lines.append(f"Received: {mail.at:%Y-%m-%d %H:%M} UTC")
        lines += [f"Subject: {mail.subject}", ""]
        text = mail.text.strip()
        if not text:
            lines.append("[The message has no text.]")
        elif len(text) > TEXT_CHARS:
            lines += [text[:TEXT_CHARS], "[The message goes on. Read it with read_mail.]"]
        else:
            lines.append(text)
        if left_out:
            lines += ["", *(f"[Not attached: {reason}]" for reason in left_out)]
        box = f"{GMAIL} ({watch.account})" if watch.account else GMAIL
        new = NewTask(
            title=one_line(mail.subject, TITLE_CHARS) or one_line(f"Email from {mail.sender}", TITLE_CHARS),
            agent_id=watch.agent_id,
            description="\n".join(lines),
            channel=GMAIL,
            category="Email",
            created_by=f"an email in {box}",
            found=files,
            document=one_line(mail.subject, 200) or "Email",
            origin={
                "outside": True,
                "mail": {
                    "id": mail.id,
                    "thread": mail.thread,
                    "from": one_line(mail.sender, 200),
                    "automatic": mail.automatic,
                },
            },
        )
        return await self._create(company_id, watch, mail.id, new, files)

    async def _create(self, company_id: UUID, watch: Watch, external_id: str, new: NewTask, files: list[File]) -> int:
        """Create the task of something that arrived, once. 1 when a task was created."""
        try:
            async with self.db.acting_for(company_id) as session:
                item_id = await session.scalar(
                    insert(TriggerItem)
                    .values(id=uuid7(), company_id=company_id, agent_id=watch.agent_id, external_id=external_id)
                    .on_conflict_do_nothing(index_elements=["agent_id", "external_id"])
                    .returning(TriggerItem.id)
                )
                if item_id is None:  # it has its task: another worker was here first
                    raise _TakenError
                task = await TaskService(session, EngineContext(company_id, new.channel)).create(new)
                await session.execute(sa.update(TriggerItem).where(TriggerItem.id == item_id).values(task_id=task.id))
        except (_TakenError, AppError) as error:
            await self.hands.keeper.drop(company_id, [file.id for file in files])
            if isinstance(error, AppError):
                # The agent cannot take it (it was switched off a moment ago). Noted, so it is not tried for ever.
                log.warning("watch_task_refused", company_id=str(company_id), agent=watch.agent, error=str(error))
                await self._note(company_id, watch, external_id)
            return 0
        return 1

    async def _note(self, company_id: UUID, watch: Watch, external_id: str) -> None:
        async with self.db.acting_for(company_id) as session:
            await session.execute(
                insert(TriggerItem)
                .values(id=uuid7(), company_id=company_id, agent_id=watch.agent_id, external_id=external_id)
                .on_conflict_do_nothing(index_elements=["agent_id", "external_id"])
            )

    async def _attachments(self, company_id: UUID, mail: Mail) -> tuple[list[File], list[str]]:
        """The message's attachments as files, checked. With them: why each of the others was left out."""
        keeper = self.hands.keeper
        files: list[File] = []
        left_out: list[str] = []
        for attached in mail.attachments:
            if len(files) == FILES_AT_MOST:
                left_out.append(f"“{attached.name}”: a task takes the first {FILES_AT_MOST} attachments of an email.")
                continue
            refusal = keeper.refusal(attached.name, attached.size)
            if refusal is not None:
                left_out.append(refusal)
                continue
            try:
                data = await self.hands.gmail.attachment(company_id, mail.id, attached)
                files.append(await keeper.bring(company_id, attached.name, data))
            except NotKeptError as error:
                left_out.append(str(error))
            except ApiError as error:
                left_out.append(f"“{attached.name}” could not be fetched from Gmail ({error.status}).")
            except (ConnectionBusyError, NotConnectedError):
                # The whole message is tried again at the next look: what was fetched so far is let go.
                await keeper.drop(company_id, [file.id for file in files])
                raise
        return files, left_out


class _TakenError(Exception):
    """The message already has its task."""
