from datetime import datetime
from typing import Annotated, Self
from uuid import UUID

from pydantic import Field, StringConstraints, model_validator

from opsdesk_api.core.schemas import ApiInput, ApiModel
from opsdesk_api.modules.agents.enums import AgentLevel, ApprovalPolicy
from opsdesk_api.modules.agents.schemas import AgentName
from opsdesk_api.modules.approvals.enums import Approver
from opsdesk_api.modules.flows.schemas import MAX_STAGES, MIN_STAGES, FlowName, FlowPurpose, Leaves, names_differ
from opsdesk_api.modules.integrations.enums import IntegrationKind

from .enums import PlanStatus

MAX_AGENTS = 8
MAX_STEPS = 6
JOB_MAX = 1000

Sentence = Annotated[str, StringConstraints(min_length=1, max_length=300)]
StepTitle = Annotated[str, StringConstraints(min_length=2, max_length=60)]
DepartmentName = Annotated[str, StringConstraints(min_length=1, max_length=60)]


class ProposedStep(ApiInput):
    title: StepTitle
    # What the agent does at this step. Empty: it goes by its job and by what the task asks.
    instruction: Annotated[str, StringConstraints(max_length=600)] = ""


class ProposedAgent(ApiInput):
    name: AgentName
    # A department of the company by name. One that does not exist is added when the agents are created.
    department: DepartmentName
    # What the agent is for and how it works: it becomes the agent's description, which the agent is told.
    job: Annotated[str, StringConstraints(min_length=1, max_length=JOB_MAX)]
    approval: ApprovalPolicy = ApprovalPolicy.ALWAYS
    # The kinds of connection it may use. Only the company's own count; the others are left out.
    connections: list[IntegrationKind] = Field(default_factory=list, max_length=7)
    steps: list[ProposedStep] = Field(min_length=1, max_length=MAX_STEPS)
    # The agent of this plan that the finished task goes on to. None: the work ends with this agent.
    passes_to: str | None = None
    # In a hierarchy: what it is meant to be, and the lead or manager it reports to, by name: an agent of this
    # plan or one the company has. Its level follows from its place when the two do not fit (``chart.arrange``).
    level: AgentLevel = AgentLevel.AGENT
    reports_to: str | None = None
    # Whether to create it. A person leaves out the ones they do not want.
    include: bool = True


class ProposedStage(ApiInput):
    name: FlowName
    # The agent of this plan that does it, by name.
    agent: str
    leaves: Leaves
    # The least role that looks at what it left before the task goes on. Null: nobody does.
    looks: Approver | None = None


class ProposedFlow(ApiInput):
    """The order in which one task goes through agents of the plan. It is made together with them. Then these
    agents pass nothing on by themselves (``passes_to``): the flow says who is next."""

    name: FlowName
    purpose: FlowPurpose = ""
    stages: list[ProposedStage] = Field(min_length=MIN_STAGES, max_length=MAX_STAGES)
    # Whether to make it. A person may want the agents without it.
    include: bool = True


class Proposal(ApiInput):
    # How the company works, as the designer understood it.
    summary: Annotated[str, StringConstraints(max_length=1500)] = ""
    # What it took for granted, and what it still does not know.
    assumptions: list[Sentence] = Field(default_factory=list, max_length=10)
    questions: list[Sentence] = Field(default_factory=list, max_length=10)
    agents: list[ProposedAgent] = Field(min_length=1, max_length=MAX_AGENTS)
    # Null: no task goes from one agent to the next.
    flow: ProposedFlow | None = None

    @model_validator(mode="after")
    def fits_together(self) -> Self:
        names = [agent.name.casefold() for agent in self.agents]
        twice = next((agent.name for agent in self.agents if names.count(agent.name.casefold()) > 1), None)
        if twice:
            raise ValueError(f"Two agents are called {twice}. Give each agent its own name.")
        for agent in self.agents:
            if agent.passes_to is None:
                continue
            to = agent.passes_to.casefold()
            if to == agent.name.casefold():
                raise ValueError(f"{agent.name} cannot pass its work to itself.")
            if to not in names:
                raise ValueError(f"{agent.name} passes its work to {agent.passes_to}, which is not in this team.")
        return self

    @model_validator(mode="after")
    def flow_fits(self) -> Self:
        if self.flow is None:
            return self
        names_differ(stage.name for stage in self.flow.stages)
        names = {agent.name.casefold() for agent in self.agents}
        for stage in self.flow.stages:
            if stage.agent.casefold() not in names:
                raise ValueError(f"“{stage.name}” is done by {stage.agent}, which is not in this team.")
        return self

    def stages(self) -> list[ProposedStage]:
        """The stages of the flow that is made with the agents: those whose agent is not left out. Empty when
        the flow is left out, or when too few stages remain for one."""
        if self.flow is None or not self.flow.include:
            return []
        wanted = {agent.name.casefold() for agent in self.agents if agent.include}
        stages = [stage for stage in self.flow.stages if stage.agent.casefold() in wanted]
        return stages if len(stages) >= MIN_STAGES else []


class CreatedAgent(ApiModel):
    name: str
    agent_id: UUID


class TeamPlanOut(ApiModel):
    id: UUID
    status: PlanStatus
    proposal: Proposal
    # Goes up with every change, the designer's and a person's. Send it back to change or approve the plan.
    version: int
    chat_id: UUID | None
    created_at: datetime
    updated_at: datetime
    # The agents that were created from it. Empty while it is a draft.
    created: list[CreatedAgent]
    # The flow that was made with them. Null: the plan had none.
    flow_id: UUID | None


class TeamPlanUpdate(ApiInput):
    version: int
    proposal: Proposal


class TeamPlanApprove(ApiInput):
    """The version the person read. Its agents are created only if nothing changed since."""

    version: int
