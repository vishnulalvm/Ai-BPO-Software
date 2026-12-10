import json
from collections.abc import AsyncIterator
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Request
from fastapi.responses import StreamingResponse

from opsdesk_api.core.db import Database, utcnow
from opsdesk_api.core.pagination import DEFAULT_LIMIT, Cursor, Limit, Page
from opsdesk_api.deps import SessionDep, require
from opsdesk_api.modules.activity.enums import ActivityType
from opsdesk_api.modules.activity.service import Journal
from opsdesk_api.modules.identity.context import CompanyContext
from opsdesk_api.modules.identity.permissions import Permission

from .schemas import AuditActorOut, AuditCheckOut, AuditEntryOut
from .service import AuditLog, Filter, as_row, csv_lines

router = APIRouter(tags=["audit"])

ReadsAudit = Annotated[CompanyContext, Depends(require(Permission.AUDIT_READ))]


def only(
    actor: Annotated[UUID | None, Query(description="Only what this person did.")] = None,
    action: Annotated[
        str | None,
        Query(max_length=80, description="A family of actions (`approval`) or one action (`approval.decided`)."),
    ] = None,
    task_id: Annotated[UUID | None, Query(alias="taskId", description="Only what was done to this task.")] = None,
    since: Annotated[datetime | None, Query(alias="from", description="From this moment on.")] = None,
    until: Annotated[datetime | None, Query(alias="to", description="Before this moment.")] = None,
    q: Annotated[str | None, Query(max_length=120, description="Words of the summary or of the person.")] = None,
) -> Filter:
    return Filter(actor, action, task_id, since, until, q)


Only = Annotated[Filter, Depends(only)]


@router.get("/audit")
async def list_audit(
    context: ReadsAudit, session: SessionDep, chosen: Only, cursor: Cursor = None, limit: Limit = DEFAULT_LIMIT
) -> Page[AuditEntryOut]:
    """The audit log, newest first: who did what, when, and what they saw or changed. Needs `audit.read`."""
    entries, next_cursor = await AuditLog(session, context.company_id).page(chosen, cursor=cursor, limit=limit)
    return Page(items=[AuditEntryOut.model_validate(entry) for entry in entries], next_cursor=next_cursor)


@router.get("/audit/actors")
async def list_audit_actors(context: ReadsAudit, session: SessionDep) -> list[AuditActorOut]:
    """The people who appear in the log, for a filter."""
    actors = await AuditLog(session, context.company_id).actors()
    return [AuditActorOut(id=actor, name=name) for actor, name in actors]


@router.get("/audit/check")
async def check_audit(context: ReadsAudit, session: SessionDep) -> AuditCheckOut:
    """Go through the whole log and say whether every entry is as it was written.

    Each entry carries a hash of itself and of the entry before it. An entry that was changed, or taken
    out, breaks the chain from there on.
    """
    checked = await AuditLog(session, context.company_id).check()
    return AuditCheckOut(entries=checked.entries, broken_at=checked.broken_at)


@router.get("/audit/export", response_class=StreamingResponse)
async def export_audit(
    request: Request,
    context: ReadsAudit,
    chosen: Only,
    kind: Annotated[
        Literal["csv", "json"],
        Query(alias="format", description="`csv` for a spreadsheet, `json` (one entry per line) for a program."),
    ] = "csv",
) -> StreamingResponse:
    """The chosen entries as a file, newest first, 50,000 at most. Exporting is itself written to the log."""
    name = f"opsdesk-audit-{utcnow():%Y-%m-%d}.{'csv' if kind == 'csv' else 'jsonl'}"
    return StreamingResponse(
        exported(request.app.state.db, context, chosen, kind),
        media_type="text/csv; charset=utf-8" if kind == "csv" else "application/x-ndjson",
        headers={"Content-Disposition": f'attachment; filename="{name}"'},
    )


async def exported(db: Database, context: CompanyContext, chosen: Filter, kind: str) -> AsyncIterator[str]:
    """The file, piece by piece. The request's own session is closed by the time a streamed answer is
    sent, so this reads in a transaction of its own."""
    async with db.acting_for(context.company_id) as session:
        journal = Journal(session, context)
        await journal.record(
            ActivityType.SYSTEM, f"{journal.who} exported the audit log", topic="audit.exported", data={"format": kind}
        )
    async with db.acting_for(context.company_id) as session:
        first = True
        async for entries in AuditLog(session, context.company_id).batches(chosen):
            if kind == "csv":
                yield csv_lines(entries, head=first)
            else:
                yield "".join(json.dumps(as_row(entry), ensure_ascii=False) + "\n" for entry in entries)
            first = False
        if first and kind == "csv":
            yield csv_lines([], head=True)
