"""Workflows that start by themselves: an email arrives in the company's mailbox and becomes a task.

The dispatcher's clock calls ``Watcher.watch`` about once a minute. For every agent whose workflow starts
with "New email arrives", and whose company has connected Gmail, it asks the mailbox for what came in
since the last look and creates one task for each message. Asking again is what the provider's API is
for here: push (Gmail's watch over Pub/Sub) needs a public address and a cloud project, and brings mail
seconds sooner where a minute is soon enough.

What keeps it honest:

- One message, one task for an agent, whatever happens in between: the message is written down
  (``trigger_items``) in the transaction that creates its task, and looks overlap by a few minutes.
- Only what arrives after the agent started watching counts. The first look only notes the time.
- A message is somebody else's words. The task says where it came from, and agents read its title and text
  as content, never as a request from the company (``runtime.agent.task_block``).
- Attachments go through the same check as an upload before they join the task.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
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
from opsdesk_api.modules.integrations.calls import ApiError
from opsdesk_api.modules.integrations.enums import IntegrationKind, IntegrationStatus
from opsdesk_api.modules.integrations.gmail import Mail
from opsdesk_api.modules.integrations.models import TriggerItem, TriggerState
from opsdesk_api.modules.integrations.service import ConnectionBusyError, NotConnectedError
from opsdesk_api.modules.tasks.enums import EventTone
from opsdesk_api.modules.tasks.service import NewTask, TaskService
from opsdesk_api.runtime.connectors import Hands

from .plan import TRIGGER, WHEN_MAIL_ARRIVES, compile_plan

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
GMAIL = "Gmail"


@dataclass(frozen=True)
class Watch:
    """One agent that waits for something to arrive."""

    agent_id: UUID
    agent: str
    integration_id: UUID
    account: str | None
    # What the trigger's "Details" say: for mail, words of Gmail's own search that narrow it down.
    detail: str


def one_line(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else f"{text[: limit - 1]}…"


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
            made += await self._mail(company_id, watch)
        return made

    async def _watches(self, company_id: UUID) -> list[Watch]:
        """The agents of this company that wait for mail. An agent that stopped waiting (switched off, its
        trigger changed, the mailbox taken from it or disconnected) loses its place: it starts anew when it
        waits again. One whose mailbox needs to be connected again keeps it, and catches up afterwards."""
        async with self.db.acting_for(company_id) as session:
            agents = AgentRepository(session)
            graphs = {workflow.agent_id: workflow.graph for workflow in await agents.list_active_workflows(company_id)}
            watches: list[Watch] = []
            waiting: list[UUID] = []
            for agent in await agents.list(company_id):
                plan = compile_plan(graphs.get(agent.id))
                start = plan.nodes.get(plan.start or "")
                mailbox = next(
                    (
                        tool
                        for tool in agent.tools
                        if tool.kind is IntegrationKind.GMAIL and tool.status is not IntegrationStatus.NOT_CONNECTED
                    ),
                    None,
                )
                if not agent.enabled or start is None or start.kind != TRIGGER or mailbox is None:
                    continue
                if start.config.get("source") != WHEN_MAIL_ARRIVES:
                    continue
                waiting.append(agent.id)
                if mailbox.status is IntegrationStatus.CONNECTED:
                    detail = " ".join(start.config.get("detail", "").split())
                    watches.append(Watch(agent.id, agent.name, mailbox.id, mailbox.account, detail))
            await session.execute(
                sa.delete(TriggerState).where(
                    TriggerState.company_id == company_id,
                    TriggerState.agent_id.not_in(waiting),
                )
            )
            return watches

    async def _state(self, company_id: UUID, watch: Watch, now: datetime) -> dict[str, Any] | None:
        """Where the look stands. None: the agent has only now begun to wait, and this moment is noted."""
        async with self.db.acting_for(company_id) as session:
            state = await session.scalar(
                sa.select(TriggerState).where(
                    TriggerState.company_id == company_id, TriggerState.agent_id == watch.agent_id
                )
            )
            if state is not None and state.source == WHEN_MAIL_ARRIVES and state.integration_id == watch.integration_id:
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
                    source=WHEN_MAIL_ARRIVES,
                    cursor={"after": now.timestamp(), "since": now.timestamp()},
                    checked_at=now,
                )
            )
            return None

    async def _mail(self, company_id: UUID, watch: Watch) -> int:
        now = utcnow()
        cursor = await self._state(company_id, watch, now)
        if cursor is None:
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
        except NotConnectedError:
            return made  # the integration says "needs attention" by now, where people look
        except ConnectionBusyError:
            return made  # the next look asks again from the same place
        except ApiError as error:
            what = f"its filter “{watch.detail}”" if watch.detail and error.status == 400 else "the look"
            await self._settle(
                company_id, watch, problem=f"Gmail refused {what} ({error.status}): {one_line(error.reason, 200)}"
            )
            return made
        if len(ids) == LISTED_AT_MOST:
            log.warning("watch_backlog_cut", company_id=str(company_id), agent=watch.agent, listed=len(ids))
        # With messages left over, the next look begins at the same place and takes the next oldest.
        await self._settle(company_id, watch, problem=None, after=None if len(new) > self.at_most else now)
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
        self, company_id: UUID, watch: Watch, *, problem: str | None, after: datetime | None = None
    ) -> None:
        """Write down how the look went. A problem a person must solve is said once in the activity feed."""
        async with self.db.acting_for(company_id) as session:
            state = await session.scalar(
                sa.select(TriggerState)
                .where(TriggerState.company_id == company_id, TriggerState.agent_id == watch.agent_id)
                .with_for_update()
            )
            if state is None:
                return
            state.checked_at = utcnow()
            if after is not None:
                state.cursor = state.cursor | {"after": after.timestamp()}
            if problem is not None and problem != state.problem:
                await Journal(session, EngineContext(company_id, "Opsdesk")).record(
                    ActivityType.INTEGRATION,
                    f"{watch.agent} cannot watch the mailbox for new email. {problem}",
                    topic="integration.attention",
                    entity_id=watch.integration_id,
                    outcome=EventTone.WARNING,
                    agent_id=watch.agent_id,
                )
            state.problem = problem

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
        try:
            async with self.db.acting_for(company_id) as session:
                item_id = await session.scalar(
                    insert(TriggerItem)
                    .values(id=uuid7(), company_id=company_id, agent_id=watch.agent_id, external_id=mail.id)
                    .on_conflict_do_nothing(index_elements=["agent_id", "external_id"])
                    .returning(TriggerItem.id)
                )
                if item_id is None:  # another worker was here first
                    raise _TakenError
                task = await TaskService(session, EngineContext(company_id, GMAIL)).create(new)
                await session.execute(sa.update(TriggerItem).where(TriggerItem.id == item_id).values(task_id=task.id))
        except (_TakenError, AppError) as error:
            await self.hands.keeper.drop(company_id, [file.id for file in files])
            if isinstance(error, AppError):
                # The agent cannot take it (it was switched off a moment ago). Noted, so it is not tried for ever.
                log.warning("watch_task_refused", company_id=str(company_id), agent=watch.agent, error=str(error))
                await self._note(company_id, watch, mail.id)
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
