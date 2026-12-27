from datetime import datetime
from typing import Annotated, Self
from uuid import UUID

from pydantic import Field, StringConstraints, model_validator

from opsdesk_api.core.schemas import ApiInput, ApiModel
from opsdesk_api.modules.approvals.enums import Approver

# One stage is an agent with a task. More than ten is not read on one screen any more.
MIN_STAGES, MAX_STAGES = 2, 10
FlowName = Annotated[str, StringConstraints(min_length=1, max_length=80)]


class StageIn(ApiInput):
    # What the stage is called: "Check the bill". Each stage of a flow has a name of its own.
    name: FlowName
    # Any agent of the company. The same agent may have more than one stage.
    agent_id: UUID
    # What must be there when it is done, in a sentence or two. The agent is told it.
    leaves: Annotated[str, StringConstraints(min_length=1, max_length=500)]
    # A person looks at what the stage left before the task goes on: the least role that may. Null: nobody
    # does, and the task goes on by itself.
    looks: Approver | None = None


class FlowIn(ApiInput):
    name: FlowName
    # What it is for, in one sentence.
    purpose: Annotated[str, StringConstraints(max_length=300)] = ""
    stages: list[StageIn] = Field(min_length=MIN_STAGES, max_length=MAX_STAGES)

    @model_validator(mode="after")
    def names_differ(self) -> Self:
        names: set[str] = set()
        for stage in self.stages:
            if stage.name.casefold() in names:
                raise ValueError(f"Two stages are called “{stage.name}”. Give each one a name of its own.")
            names.add(stage.name.casefold())
        return self


class FlowUpdate(FlowIn):
    # The version you read. 409 when someone saved the flow since.
    version: int


class StageOut(ApiModel):
    name: str
    agent_id: UUID
    leaves: str
    looks: Approver | None


class FlowOut(ApiModel):
    id: UUID
    name: str
    purpose: str
    stages: list[StageOut]
    version: int
    created_at: datetime
    updated_at: datetime
    # How many of its tasks were completed in the last 7 days.
    finished_this_week: int
