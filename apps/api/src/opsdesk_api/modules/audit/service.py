"""The audit log: who did what in a company, when, and what they saw or changed.

``Journal.record`` writes an entry for every saved action, in the action's transaction, so nothing that
shows in the activity feed can be missing here. The database seals each entry when the transaction commits
(see migration ``0015``): the application can add entries and read them, and nothing else.
"""

import csv
import io
import json
from collections.abc import AsyncIterator, Sequence
from dataclasses import dataclass
from datetime import datetime
from typing import Any
from uuid import UUID

import sqlalchemy as sa
from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.core.db import utcnow
from opsdesk_api.core.ids import uuid7
from opsdesk_api.core.middleware import ORIGIN
from opsdesk_api.core.pagination import InvalidCursorError
from opsdesk_api.modules.identity.context import Acting, CompanyContext

from .models import AuditEntry

# An export holds this many entries at most, newest first. A longer period is exported in parts.
EXPORT_AT_MOST = 50_000
EXPORT_BATCH = 500
COLUMNS = (
    "seq",
    "at",
    "actor",
    "actorEmail",
    "actorKind",
    "action",
    "summary",
    "outcome",
    "entityId",
    "taskId",
    "agentId",
    "ip",
    "userAgent",
    "data",
    "hash",
)


def write(
    session: AsyncSession,
    context: Acting,
    action: str,
    summary: str,
    *,
    outcome: str = "info",
    entity_id: UUID | None = None,
    task_id: UUID | None = None,
    agent_id: UUID | None = None,
    data: dict[str, Any] | None = None,
    at: datetime | None = None,
) -> AuditEntry:
    """Add an entry to the company's log. It is saved with the transaction it is written in."""
    person = context.user if isinstance(context, CompanyContext) else None
    origin = ORIGIN.get() if person is not None else None
    entry = AuditEntry(
        id=uuid7(),
        company_id=context.company_id,
        at=at or utcnow(),
        actor_kind="user" if person is not None else "agent",
        actor_id=person.id if person is not None else None,
        actor_name=(person.name or person.email) if person is not None else context.name,  # type: ignore[union-attr]
        actor_email=person.email if person is not None else None,
        action=action,
        entity_id=entity_id,
        task_id=task_id,
        agent_id=agent_id,
        summary=summary,
        outcome=outcome,
        data=data,
        ip=origin.ip if origin else None,
        user_agent=origin.user_agent if origin else None,
    )
    session.add(entry)
    return entry


@dataclass(frozen=True)
class Filter:
    """Which entries to read. Each part that is given narrows the list."""

    actor: UUID | None = None
    # A family of actions ("approval") or one action ("approval.decided").
    action: str | None = None
    task_id: UUID | None = None
    since: datetime | None = None
    until: datetime | None = None
    words: str | None = None


@dataclass(frozen=True)
class Checked:
    entries: int
    # The number of the first entry that does not fit the chain. None: the chain holds.
    broken_at: int | None


class AuditLog:
    def __init__(self, session: AsyncSession, company_id: UUID) -> None:
        self.session = session
        self.company_id = company_id

    def _query(self, only: Filter) -> "sa.Select[Any]":
        query = sa.select(AuditEntry).where(AuditEntry.company_id == self.company_id)
        if only.actor is not None:
            query = query.where(AuditEntry.actor_id == only.actor)
        if only.action:
            family = only.action.rstrip(".")
            query = query.where(
                sa.or_(AuditEntry.action == family, AuditEntry.action.startswith(f"{family}.", autoescape=True))
            )
        if only.task_id is not None:
            query = query.where(AuditEntry.task_id == only.task_id)
        if only.since is not None:
            query = query.where(AuditEntry.at >= only.since)
        if only.until is not None:
            query = query.where(AuditEntry.at < only.until)
        for word in (only.words or "").split()[:6]:
            text = sa.func.concat_ws(" ", AuditEntry.summary, AuditEntry.actor_name, AuditEntry.actor_email)
            query = query.where(text.icontains(word, autoescape=True))
        return query

    async def page(
        self, only: Filter, *, cursor: str | None = None, limit: int = 50
    ) -> tuple[Sequence[AuditEntry], str | None]:
        """One page, newest first, and the cursor for the next.

        In the order of the chain (``seq``), not of the clock: an action that took long is numbered when it
        is saved, after ones that began later. A reader who sees 12, 11, 10 can see that nothing is missing.
        """
        query = self._query(only)
        if cursor is not None:
            if not cursor.isascii() or not cursor.isdigit():
                raise InvalidCursorError("This cursor is not valid. Start again from the first page.")
            query = query.where(AuditEntry.seq < int(cursor))
        # One row more than asked for tells whether another page exists.
        rows = list((await self.session.scalars(query.order_by(AuditEntry.seq.desc()).limit(limit + 1))).all())
        if len(rows) <= limit:
            return rows, None
        return rows[:limit], str(rows[limit - 1].seq)

    async def actors(self) -> Sequence[tuple[UUID, str]]:
        """The people who appear in the log, for the screen's filter: id and the name they last had."""
        latest = (
            sa.select(AuditEntry.actor_id, AuditEntry.actor_name)
            .where(AuditEntry.company_id == self.company_id, AuditEntry.actor_id.is_not(None))
            .distinct(AuditEntry.actor_id)
            .order_by(AuditEntry.actor_id, AuditEntry.at.desc())
        )
        rows = (await self.session.execute(latest)).all()
        return sorted(((UUID(str(row[0])), str(row[1])) for row in rows), key=lambda row: row[1].casefold())

    async def check(self) -> Checked:
        """Go through the whole chain. The database does the work (``audit_check``)."""
        row = (
            await self.session.execute(
                sa.text("SELECT entries, broken_at FROM audit_check(:company)").bindparams(company=self.company_id)
            )
        ).one()
        return Checked(int(row.entries), int(row.broken_at) if row.broken_at is not None else None)

    async def batches(self, only: Filter) -> AsyncIterator[Sequence[AuditEntry]]:
        """The entries of an export, newest first, a batch at a time."""
        cursor: str | None = None
        sent = 0
        while sent < EXPORT_AT_MOST:
            entries, cursor = await self.page(only, cursor=cursor, limit=min(EXPORT_BATCH, EXPORT_AT_MOST - sent))
            if entries:
                yield entries
            sent += len(entries)
            if cursor is None:
                return


def as_row(entry: AuditEntry) -> dict[str, Any]:
    """An entry as an export holds it."""
    return {
        "seq": entry.seq,
        "at": entry.at.isoformat(),
        "actor": entry.actor_name,
        "actorEmail": entry.actor_email,
        "actorKind": entry.actor_kind,
        "action": entry.action,
        "summary": entry.summary,
        "outcome": entry.outcome,
        "entityId": str(entry.entity_id) if entry.entity_id else None,
        "taskId": str(entry.task_id) if entry.task_id else None,
        "agentId": str(entry.agent_id) if entry.agent_id else None,
        "ip": entry.ip,
        "userAgent": entry.user_agent,
        "data": entry.data,
        "hash": entry.hash,
    }


def safe_cell(value: Any) -> str:
    """A value as a CSV cell. A spreadsheet runs a cell that begins with =, +, - or @ as a formula: such a
    cell gets an apostrophe in front, so what an agent or a person wrote stays text."""
    if value is None:
        return ""
    text = json.dumps(value, ensure_ascii=False, sort_keys=True) if isinstance(value, dict | list) else str(value)
    return f"'{text}" if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


def csv_lines(entries: Sequence[AuditEntry], *, head: bool) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    if head:
        writer.writerow(COLUMNS)
    for entry in entries:
        row = as_row(entry)
        writer.writerow([safe_cell(row[column]) for column in COLUMNS])
    return out.getvalue()
