from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, StringConstraints

from opsdesk_api.core.schemas import ApiInput, ApiModel
from opsdesk_api.modules.agents.enums import ModelProvider
from opsdesk_api.modules.approvals.enums import ActionKind, Approver, PartyMatch
from opsdesk_api.modules.tasks.enums import TaskStatus

from .enums import BillingMode


class CompanyOut(ApiModel):
    id: UUID
    slug: str
    name: str
    industry: str
    location: str
    timezone: str
    currency: str
    locale: str


class DepartmentOut(ApiModel):
    id: UUID
    name: str


class CompanyDetail(CompanyOut):
    departments: list[DepartmentOut]
    # Goes up with every saved edit of the profile. Send it back with PATCH /company.
    version: int


class ApprovalRuleOut(ApiModel):
    id: UUID
    # Stable name of the rule, for code that looks one up ("amount", "new-vendor").
    key: str
    label: str
    detail: str
    enabled: bool
    # The kinds of action the rule is about. Empty: every kind.
    actions: list[ActionKind]
    # Amount in the currency's minor unit (paise) above which the rule applies. Null: the amount is not asked.
    threshold_minor: int | None
    # Which other side it is about, and for "listed" and "unlisted" the names (or email addresses and domains).
    parties: PartyMatch
    party_names: list[str]
    # The least role that may decide a request this rule makes, and how many people must approve it.
    approver: Approver
    approvals_needed: int


class NotificationSettings(ApiModel):
    """What goes out by email to people who have not chosen for themselves (``notifications.routing``)."""

    approvals: bool = True
    failures: bool = True
    daily_digest: bool = False
    integration_alerts: bool = True
    # A share of the month's agent actions is used.
    usage: bool = True


class SettingsOut(ApiModel):
    # What each task status is called in this company.
    status_labels: dict[TaskStatus, str]
    approval_rules: list[ApprovalRuleOut]
    notifications: NotificationSettings
    default_provider: ModelProvider
    enabled_providers: dict[ModelProvider, bool]
    billing_mode: BillingMode
    # Agent actions included per month. Null: no limit.
    monthly_action_limit: int | None
    # Days an attached file is kept after it was uploaded. Null: until somebody removes it.
    file_retention_days: int | None
    # Whether agents work as a hierarchy. Changed with POST /hierarchy.
    hierarchy: bool
    # Goes up with every saved edit, approval rules included. Send it back with PATCH /settings.
    version: int


class CompanyCreate(ApiModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=120)]


# Requests

CompanyName = Annotated[str, StringConstraints(min_length=2, max_length=120)]
ShortText = Annotated[str, StringConstraints(max_length=120)]
DepartmentName = Annotated[str, StringConstraints(min_length=1, max_length=60)]
StatusLabel = Annotated[str, StringConstraints(min_length=1, max_length=40)]
# Ten lakh crore rupees, in paise. Far above any real limit, and safely inside a 64-bit column.
MAX_THRESHOLD_MINOR = 10**15


class CompanyUpdate(ApiInput):
    """Only the fields sent are changed."""

    version: int
    name: CompanyName | None = None
    industry: ShortText | None = None
    location: ShortText | None = None
    # An IANA name, such as "Asia/Kolkata". Repeating tasks keep their clock time in the new zone.
    timezone: Annotated[str, StringConstraints(min_length=1, max_length=64)] | None = None


class CompanyDelete(ApiInput):
    # The company's name as the person typed it, to show they mean this company.
    name: Annotated[str, StringConstraints(max_length=200)]


class DepartmentIn(ApiInput):
    name: DepartmentName


RuleLabel = Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=80)]
RuleDetail = Annotated[str, StringConstraints(strip_whitespace=True, max_length=200)]
PartyName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]


class ApprovalRuleUpdate(ApiInput):
    """Only the fields sent are changed. ``thresholdMinor: null`` takes the amount out of the rule."""

    id: UUID
    label: RuleLabel | None = None
    detail: RuleDetail | None = None
    enabled: bool | None = None
    actions: list[ActionKind] | None = Field(default=None, max_length=10)
    # In the currency's minor unit (paise).
    threshold_minor: int | None = Field(default=None, ge=0, le=MAX_THRESHOLD_MINOR)
    parties: PartyMatch | None = None
    party_names: list[PartyName] | None = Field(default=None, max_length=200)
    approver: Approver | None = None
    approvals_needed: Literal[1, 2] | None = None


class ApprovalRuleCreate(ApiInput):
    # The settings' version, as for every edit of them.
    version: int
    label: RuleLabel
    detail: RuleDetail = ""
    enabled: bool = True
    actions: list[ActionKind] = Field(default_factory=list, max_length=10)
    threshold_minor: int | None = Field(default=None, ge=0, le=MAX_THRESHOLD_MINOR)
    parties: PartyMatch = PartyMatch.ANY
    party_names: list[PartyName] = Field(default_factory=list, max_length=200)
    approver: Approver = Approver.MANAGER
    approvals_needed: Literal[1, 2] = 1


class NotificationUpdate(ApiInput):
    approvals: bool | None = None
    failures: bool | None = None
    daily_digest: bool | None = None
    integration_alerts: bool | None = None
    usage: bool | None = None


class SettingsUpdate(ApiInput):
    """Only what is sent changes: one status label, one notification switch, one rule."""

    version: int
    status_labels: dict[TaskStatus, StatusLabel] | None = None
    notifications: NotificationUpdate | None = None
    default_provider: ModelProvider | None = None
    enabled_providers: dict[ModelProvider, bool] | None = None
    # Changing this needs the `billing.manage` permission.
    billing_mode: BillingMode | None = None
    approval_rules: list[ApprovalRuleUpdate] | None = Field(default=None, max_length=50)
    # 30 to 3650 days, or null to keep files until somebody removes them. Left out: no change.
    file_retention_days: int | None = Field(default=None, ge=30, le=3650)
