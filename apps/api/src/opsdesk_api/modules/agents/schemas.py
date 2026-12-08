from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import ConfigDict, Field
from pydantic.alias_generators import to_camel

from opsdesk_api.core.schemas import ApiModel

from .enums import AgentStatus, ApprovalPolicy, ModelProvider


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
    last_activity_at: datetime | None
    status: AgentStatus
    stats: AgentStats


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
