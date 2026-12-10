"""Shape of ``northstar.json``: the web app's demo data as exported by ``apps/web/src/data/seed-export.test.ts``.

Field names follow the frontend's ``types.ts`` (camelCase). Unknown fields are rejected, so demo data that the
loader does not store yet fails loudly instead of being dropped without notice.
"""

from typing import Any

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field
from pydantic.alias_generators import to_camel

from opsdesk_api.modules.activity.enums import ActivityType
from opsdesk_api.modules.agents.enums import ApprovalPolicy, ModelProvider
from opsdesk_api.modules.approvals.enums import ActionKind, ApprovalStatus, Approver, PartyMatch
from opsdesk_api.modules.companies.enums import BillingMode
from opsdesk_api.modules.integrations.enums import IntegrationKind, IntegrationStatus
from opsdesk_api.modules.tasks.enums import EventTone, Priority, StepState, TaskStatus


class SeedModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, extra="forbid", frozen=True)


class SeedDepartment(SeedModel):
    id: str
    name: str


class SeedUser(SeedModel):
    name: str
    role: str  # a job title, not a permission role
    email: str


class SeedCompany(SeedModel):
    id: str  # becomes the company's slug
    name: str
    industry: str
    location: str
    timezone: str
    currency: str
    departments: list[SeedDepartment]
    user: SeedUser


class SeedApprovalRule(SeedModel):
    id: str
    label: str
    detail: str
    enabled: bool
    threshold: int | None = None  # rupees
    actions: list[ActionKind] = []
    parties: PartyMatch = PartyMatch.ANY
    party_names: list[str] = []
    approver: Approver = Approver.MANAGER
    approvals_needed: int = 1


class SeedSettings(SeedModel):
    status_labels: dict[TaskStatus, str]
    approval_rules: list[SeedApprovalRule]
    notifications: dict[str, bool]
    default_provider: ModelProvider
    enabled_providers: dict[ModelProvider, bool]
    billing_mode: BillingMode


class SeedAgentUsage(SeedModel):
    agent_id: str
    actions: int


class SeedUsage(SeedModel):
    actions_used: int
    actions_limit: int
    cost: int  # rupees
    by_agent: list[SeedAgentUsage]


class SeedIntegration(SeedModel):
    id: str
    kind: IntegrationKind
    name: str
    description: str
    status: IntegrationStatus
    account: str | None = None
    last_sync_at: AwareDatetime | None = None
    note: str | None = None
    permissions: list[str]


class SeedAgentStats(SeedModel):
    completed_today: int
    succeeded_7d: int = Field(alias="succeeded7d")
    failed_7d: int = Field(alias="failed7d")


class SeedAgent(SeedModel):
    id: str
    name: str
    department_id: str
    description: str
    purpose: str
    icon: str
    hue: str
    enabled: bool
    paused: bool
    provider: ModelProvider
    approval_policy: ApprovalPolicy
    tools: list[str]
    last_activity_at: AwareDatetime
    # Not stored: statistics are derived from tasks.
    stats: SeedAgentStats


class SeedStep(SeedModel):
    id: str
    label: str
    detail: str | None = None
    state: StepState
    at: AwareDatetime | None = None


class SeedEvent(SeedModel):
    id: str
    at: AwareDatetime
    message: str
    tone: EventTone


class SeedTask(SeedModel):
    id: str  # becomes the task's ref
    title: str
    description: str
    category: str
    agent_id: str
    status: TaskStatus
    priority: Priority
    created_at: AwareDatetime
    updated_at: AwareDatetime
    progress: int
    eta_minutes: int | None = None
    steps: list[SeedStep]
    log: list[SeedEvent]
    source: dict[str, str] | None = None
    fields: list[dict[str, Any]] = []
    validation: dict[str, Any] | None = None
    output: str | None = None
    failure: str | None = None


class SeedApproval(SeedModel):
    id: str  # becomes the approval's ref
    task_id: str
    agent_id: str
    action: str
    reason: str
    amount: int | None = None  # rupees
    requested_at: AwareDatetime
    status: ApprovalStatus
    decided_at: AwareDatetime | None = None
    comment: str | None = None


class SeedActivity(SeedModel):
    id: str
    at: AwareDatetime
    type: ActivityType
    agent_id: str | None = None
    task_id: str | None = None
    message: str
    outcome: EventTone


class SeedFile(SeedModel):
    # Every timestamp in the file is relative to this moment; the loader moves it to the time of seeding.
    anchor: AwareDatetime
    company: SeedCompany
    settings: SeedSettings
    usage: SeedUsage
    integrations: list[SeedIntegration]
    agents: list[SeedAgent]
    tasks: list[SeedTask]
    approvals: list[SeedApproval]
    activity: list[SeedActivity]
