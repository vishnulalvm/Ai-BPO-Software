from typing import Annotated
from uuid import UUID

from pydantic import Field, StringConstraints

from opsdesk_api.core.schemas import ApiInput, ApiModel
from opsdesk_api.modules.agents.enums import AgentLevel
from opsdesk_api.modules.agents.schemas import AgentName

Key = Annotated[str, StringConstraints(min_length=1, max_length=40)]


class NewAgentOut(ApiModel):
    name: str
    department_id: UUID
    description: str


class PlaceOut(ApiModel):
    # The agent's id, or a name such as "new-1" for one that does not exist yet.
    key: str
    level: AgentLevel
    # The ``key`` of the lead or manager it reports to. Null: nobody.
    manager_key: str | None
    # Set for an agent that would be created.
    new_agent: NewAgentOut | None


class HierarchySuggestion(ApiModel):
    places: list[PlaceOut]


class NewAgentIn(ApiInput):
    name: AgentName
    department_id: UUID
    description: Annotated[str, StringConstraints(max_length=1000)] = ""


class PlaceIn(ApiInput):
    key: Key
    level: AgentLevel
    manager_key: Key | None = None
    # The agent's version when you read it. Needed for an agent that exists.
    version: int | None = None
    new_agent: NewAgentIn | None = None


class HierarchyIn(ApiInput):
    # Switched off, the places are kept and nothing is delegated: ``places`` may then be left out.
    on: bool
    # Every agent of the company, once, and the agents to create.
    places: list[PlaceIn] | None = Field(default=None, max_length=500)


class HierarchyOut(ApiModel):
    on: bool
    # The agents that were created, in the order they were sent.
    created: list[UUID]
