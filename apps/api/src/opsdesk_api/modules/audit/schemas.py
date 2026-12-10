from datetime import datetime
from typing import Any
from uuid import UUID

from opsdesk_api.core.schemas import ApiModel


class AuditEntryOut(ApiModel):
    id: UUID
    # The entry's number in the company's log, counted from 1 without gaps.
    seq: int | None
    at: datetime
    # "user": a signed-in person. "agent": the workflow engine, acting for an agent.
    actor_kind: str
    actor_id: UUID | None
    actor_name: str
    actor_email: str | None
    # What happened, as the live updates name it: "approval.decided", "settings.updated".
    action: str
    summary: str
    outcome: str
    entity_id: UUID | None
    task_id: UUID | None
    agent_id: UUID | None
    # What the person was shown when they decided, or what a setting was before and after. Null: nothing kept.
    data: dict[str, Any] | None
    ip: str | None
    user_agent: str | None
    # Covers this entry and the hash of the entry before it.
    hash: str | None


class AuditActorOut(ApiModel):
    id: UUID
    name: str


class AuditCheckOut(ApiModel):
    # How many entries fit the chain, counted from the first.
    entries: int
    # The number of the first entry that does not fit: it was changed, or one before it is missing. Null:
    # every entry is as it was written.
    broken_at: int | None
