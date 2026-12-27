from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import ConfigDict, Field, StringConstraints
from pydantic.alias_generators import to_camel

from opsdesk_api.core.schemas import ApiInput, ApiModel
from opsdesk_api.modules.files.schemas import FileOut

from .enums import AgentLevel, AgentStatus, ApprovalPolicy, ModelProvider


class AgentStats(ApiModel):
    # Days are the company's days: "today" starts at midnight in its time zone.
    completed_today: int
    succeeded_7d: int = Field(alias="succeeded7d")
    failed_7d: int = Field(alias="failed7d")
    # Tasks that still need work or a decision.
    open_tasks: int


class AgentOut(ApiModel):
    id: UUID
    name: str
    department_id: UUID
    description: str
    purpose: str
    # Display tokens. The web app owns the lists of icons and colours.
    icon: str
    hue: str
    enabled: bool
    paused: bool
    provider: ModelProvider
    approval_policy: ApprovalPolicy
    # Start of this agent's task references: "ACC" gives ACC-7842.
    task_prefix: str
    # Ids of the integrations the agent may use.
    tools: list[UUID]
    # Ids of the company's skills it has, and of the MCP servers whose tools it may use.
    skills: list[UUID]
    servers: list[UUID]
    # Files that stay with it. It can open them in every task and chat.
    files: list[FileOut]
    last_activity_at: datetime | None
    status: AgentStatus
    stats: AgentStats
    # Its place in the hierarchy (``POST /hierarchy``). It counts only while the company's hierarchy is on.
    level: AgentLevel
    manager_id: UUID | None
    # Goes up with every saved edit. Send it back with PATCH /agents/{id}.
    version: int


NodeKind = Literal["trigger", "action", "condition", "approval", "message", "notification", "delay", "loop", "handoff"]


class GraphModel(ApiModel):
    # Graphs are stored as the builder sends them. Ignore what this version of the API does not know.
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, extra="ignore")


class WorkflowNodeOut(GraphModel):
    id: str
    kind: NodeKind
    x: float
    y: float
    title: str = ""
    description: str = ""
    # Kind-specific settings, keyed by field name.
    config: dict[str, str] = Field(default_factory=dict)
    # Condition nodes only: one outgoing path per branch.
    branches: list[str] | None = None
    show_on_node: bool | None = None


class WorkflowEdgeOut(GraphModel):
    id: str
    source: str
    target: str
    # Branch index for edges leaving a condition node: "b0", "b1"...
    source_handle: str | None = None


class WorkflowGraph(GraphModel):
    nodes: list[WorkflowNodeOut] = Field(default_factory=list)
    edges: list[WorkflowEdgeOut] = Field(default_factory=list)


class WorkflowOut(ApiModel):
    id: UUID
    agent_id: UUID
    version: int
    graph: WorkflowGraph
    created_at: datetime


# Requests

# An agent chooses among its skills and tools at every step. With very many it chooses worse.
SKILLS_AT_MOST = 20
SERVERS_AT_MOST = 5
# Every file that stays with an agent is named to it at every step.
AGENT_FILES_AT_MOST = 20
# The job description is told to the agent at every step and in every chat answer: about 5,000 tokens at most.
# A guide that is needed only for some of the work belongs in a skill, which the agent opens when it needs it.
JOB_DESCRIPTION_MAX = 20_000

AgentName = Annotated[str, StringConstraints(min_length=2, max_length=60)]
Token = Annotated[str, StringConstraints(min_length=1, max_length=40, pattern=r"^[a-z0-9-]+$")]
# What the agent does and the rules it follows, as Markdown.
JobDescription = Annotated[str, StringConstraints(max_length=JOB_DESCRIPTION_MAX)]


class AgentCreate(ApiInput):
    name: AgentName
    description: JobDescription = ""
    department_id: UUID
    enabled: bool = True
    provider: ModelProvider
    approval_policy: ApprovalPolicy
    # Ids of the integrations the agent may use.
    tools: list[UUID] = Field(default_factory=list, max_length=50)
    # Ids of the company's skills it has, and of the MCP servers whose tools it may use.
    skills: list[UUID] = Field(default_factory=list, max_length=SKILLS_AT_MOST)
    servers: list[UUID] = Field(default_factory=list, max_length=SERVERS_AT_MOST)
    # Ids of files the person uploaded (`POST /files`) that stay with the agent.
    files: list[UUID] = Field(default_factory=list, max_length=AGENT_FILES_AT_MOST)
    icon: Token
    hue: Token
    # The workflow from the builder. Saved as version 1.
    workflow: WorkflowGraph | None = None


class AgentUpdate(ApiInput):
    """Only the fields sent are changed."""

    # The agent's version when you read it. 409 when someone saved an edit since.
    version: int
    name: AgentName | None = None
    description: JobDescription | None = None
    purpose: JobDescription | None = None
    department_id: UUID | None = None
    enabled: bool | None = None
    paused: bool | None = None
    provider: ModelProvider | None = None
    approval_policy: ApprovalPolicy | None = None
    tools: list[UUID] | None = Field(default=None, max_length=50)
    skills: list[UUID] | None = Field(default=None, max_length=SKILLS_AT_MOST)
    servers: list[UUID] | None = Field(default=None, max_length=SERVERS_AT_MOST)
    # Every file that is to stay with the agent: the ones it keeps and new ones the person uploaded.
    files: list[UUID] | None = Field(default=None, max_length=AGENT_FILES_AT_MOST)
    icon: Token | None = None
    hue: Token | None = None
    # Saved as the agent's next workflow version, in the same step as the other fields.
    workflow: WorkflowGraph | None = None


class AgentChangeOut(ApiModel):
    agent: AgentOut
    # The workflow the agent runs now. Null until one is saved.
    workflow: WorkflowOut | None


class AgentOrder(ApiInput):
    # Every agent of the company, in the order the board should show them.
    agent_ids: list[UUID] = Field(max_length=500)
