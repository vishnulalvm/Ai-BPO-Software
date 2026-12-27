from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import StringConstraints

from opsdesk_api.core.schemas import ApiInput, ApiModel
from opsdesk_api.modules.agents.schemas import JOB_DESCRIPTION_MAX

from .enums import ImprovementKind, ImprovementStatus

TITLE_MAX = 120
TEXT_MAX = 1500
# An agent's instructions are its job description.
INSTRUCTIONS_MAX = JOB_DESCRIPTION_MAX


class ImprovementOut(ApiModel):
    id: UUID
    kind: ImprovementKind
    status: ImprovementStatus
    title: str
    # What the agent ran into, and what it would change. An agent's words: show them as text.
    problem: str
    suggestion: str
    # Kind ``instructions``: the agent's whole instructions as it would have them. Accepting puts them in
    # place of the ones the agent has now.
    instructions: str | None
    # The agent's instructions before they were replaced: this suggestion was accepted and changed them.
    replaced: str | None
    # Who suggested it (null: the agent was removed), and the task it was working on (null: in a chat).
    agent_id: UUID | None
    task_id: UUID | None
    task_ref: str | None
    created_at: datetime
    comment: str
    decided_by: str | None
    decided_at: datetime | None


class ImprovementList(ApiModel):
    # What waits for a decision, oldest first, then what was decided, newest first.
    items: list[ImprovementOut]


class ImprovementDecision(ApiInput):
    accept: bool
    comment: Annotated[str, StringConstraints(max_length=500)] = ""
    # Accepting a suggestion that changes an agent's instructions: the agent's version as it was read, so
    # that the instructions that are replaced are the ones the person saw. 409 when it changed since.
    agent_version: int | None = None
