from collections.abc import Iterable
from datetime import datetime
from typing import Annotated, Self
from uuid import UUID

from pydantic import Field, StringConstraints, model_validator

from opsdesk_api.core.schemas import ApiInput, ApiModel
from opsdesk_api.modules.approvals.enums import Approver

from .enums import AfterFix

# One stage is an agent with a task. More than ten is not read on one screen any more.
MIN_STAGES, MAX_STAGES = 2, 10
FlowName = Annotated[str, StringConstraints(min_length=1, max_length=80)]
# What a flow is for, in one sentence.
FlowPurpose = Annotated[str, StringConstraints(max_length=300)]
# What must be there when a stage is done, in a sentence or two.
Leaves = Annotated[str, StringConstraints(min_length=1, max_length=500)]


def names_differ(names: Iterable[str]) -> None:
    """Raises when two stages have the same name, in whatever capitals."""
    seen: set[str] = set()
    for name in names:
        if name.casefold() in seen:
            raise ValueError(f"Two stages are called “{name}”. Give each one a name of its own.")
        seen.add(name.casefold())


class CheckIn(ApiInput):
    """The stage's agent checks the work of the stages before it, and may send it back."""

    # Where work that is not right goes: the place of an earlier stage in the flow, from 0.
    back_to: int = Field(ge=0, lt=MAX_STAGES)
    # When stages lie in between: whether they are done again, or the work comes straight back to this check.
    after: AfterFix = AfterFix.AGAIN


class StageIn(ApiInput):
    # What the stage is called: "Check the bill". Each stage of a flow has a name of its own.
    name: FlowName
    # Any agent of the company. The same agent may have more than one stage.
    agent_id: UUID
    # What must be there when it is done. The agent is told it.
    leaves: Leaves
    # A person looks at what the stage left before the task goes on: the least role that may. Null: nobody
    # does, and the task goes on by itself.
    looks: Approver | None = None
    # Before that: its agent checks what the stages before it left. Null: it does not.
    checks: CheckIn | None = None


class FlowIn(ApiInput):
    name: FlowName
    purpose: FlowPurpose = ""
    stages: list[StageIn] = Field(min_length=MIN_STAGES, max_length=MAX_STAGES)
    # It also starts by itself: what arrives for the agent of the first stage (an email, a row, a file)
    # becomes a task of the flow. That agent's workflow must begin with such an arrival.
    takes_arrivals: bool = False

    @model_validator(mode="after")
    def stages_differ(self) -> Self:
        names_differ(stage.name for stage in self.stages)
        return self

    @model_validator(mode="after")
    def work_goes_back(self) -> Self:
        for position, stage in enumerate(self.stages):
            if stage.checks is not None and stage.checks.back_to >= position:
                raise ValueError(f"“{stage.name}” can send work back only to a stage before it.")
        return self


class FlowUpdate(FlowIn):
    # The version you read. 409 when someone saved the flow since.
    version: int


class CheckOut(ApiModel):
    back_to: int
    after: AfterFix


class StageOut(ApiModel):
    name: str
    agent_id: UUID
    leaves: str
    looks: Approver | None
    checks: CheckOut | None = None


class FlowOut(ApiModel):
    id: UUID
    name: str
    purpose: str
    stages: list[StageOut]
    # Whether what arrives for its first agent starts it. False: a person or a repeating task does.
    takes_arrivals: bool
    version: int
    created_at: datetime
    updated_at: datetime
    # How many of its tasks were completed in the last 7 days.
    finished_this_week: int
