from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import StringConstraints

from opsdesk_api.core.schemas import ApiInput, ApiModel

from .enums import NoteStatus

TITLE_MAX = 120
TEXT_MAX = 1500
Title = Annotated[str, StringConstraints(min_length=1, max_length=TITLE_MAX)]
Text = Annotated[str, StringConstraints(min_length=1, max_length=TEXT_MAX)]


class NoteOut(ApiModel):
    id: UUID
    title: str
    text: str
    status: NoteStatus
    # The one agent it is for. Null: every agent of the company.
    agent_id: UUID | None
    # Where it came from: the person who wrote it, or the agent that suggested it and the task it worked on.
    created_by: str | None
    suggested_by_id: UUID | None
    task_id: UUID | None
    task_ref: str | None
    created_at: datetime
    updated_at: datetime
    # In how many steps and chat answers an agent was given this note, and when last.
    used: int
    last_used_at: datetime | None


class NoteList(ApiModel):
    items: list[NoteOut]
    # How many approved notes a company may have.
    limit: int


class NoteCreate(ApiInput):
    title: Title
    text: Text
    agent_id: UUID | None = None


class NoteUpdate(ApiInput):
    """Only what is sent changes. ``agentId: null`` makes the note one for every agent."""

    title: Title | None = None
    text: Text | None = None
    agent_id: UUID | None = None


class NoteDecision(ApiInput):
    approve: bool
