from datetime import datetime
from typing import Literal
from uuid import UUID

from opsdesk_api.core.schemas import ApiModel

from .enums import ChangeKind, ChangeStatus


class ChangeLine(ApiModel):
    # What changes ("Location"), what it is now and what it would be. Either side may be empty: something
    # new has no "before", something that goes has no "after".
    label: str
    before: str
    after: str


class ChatChangeOut(ApiModel):
    """A change the Opsdesk assistant proposed with an answer. Nothing has changed while it is ``proposed``."""

    id: UUID
    kind: ChangeKind
    status: ChangeStatus
    title: str
    lines: list[ChangeLine]
    # What it is about: an agent, a task, an integration, a note, the hierarchy or the company. Null when it
    # does not exist yet (a new agent before it is confirmed).
    target_kind: Literal["agent", "task", "integration", "note", "company", "hierarchy"] | None
    target_id: UUID | None
    # Once done: what was done.
    result: str | None
    created_at: datetime
    decided_at: datetime | None
