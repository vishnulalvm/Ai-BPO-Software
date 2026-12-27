from datetime import datetime
from typing import Annotated
from uuid import UUID

from pydantic import StringConstraints

from opsdesk_api.core.schemas import ApiInput, ApiModel

NAME_MAX = 60
DESCRIPTION_MAX = 500
BODY_MAX = 20_000
Name = Annotated[str, StringConstraints(min_length=2, max_length=NAME_MAX)]
Description = Annotated[str, StringConstraints(min_length=1, max_length=DESCRIPTION_MAX)]
Body = Annotated[str, StringConstraints(min_length=1, max_length=BODY_MAX)]


class SkillOut(ApiModel):
    id: UUID
    name: str
    # When agents should use it.
    description: str
    # How long the guide is, in characters. The guide itself comes with GET /skills/{id}.
    length: int
    # The agents that have it.
    agent_ids: list[UUID]
    updated_at: datetime
    # Goes up with every saved edit. Send it back with PATCH /skills/{id}.
    version: int


class SkillDetail(SkillOut):
    # What to do, as the agent reads it.
    body: str


class SkillList(ApiModel):
    items: list[SkillOut]
    # How many skills a company may have.
    limit: int


class SkillCreate(ApiInput):
    name: Name
    description: Description
    body: Body


class SkillUpdate(ApiInput):
    """Only what is sent changes."""

    # The skill's version when you read it. 409 when someone saved an edit since.
    version: int
    name: Name | None = None
    description: Description | None = None
    body: Body | None = None
