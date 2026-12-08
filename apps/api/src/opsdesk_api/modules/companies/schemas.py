from typing import Annotated
from uuid import UUID

from pydantic import StringConstraints

from opsdesk_api.core.schemas import ApiModel
from opsdesk_api.modules.agents.enums import ModelProvider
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


class ApprovalRuleOut(ApiModel):
    id: UUID
    # Stable name of the rule, for code that looks one up ("amount", "new-vendor").
    key: str
    label: str
    detail: str
    enabled: bool
    # Amount in the currency's minor unit (paise) above which the rule applies. Null: the rule has no amount.
    threshold_minor: int | None


class NotificationSettings(ApiModel):
    approvals: bool = True
    failures: bool = True
    daily_digest: bool = False
    integration_alerts: bool = True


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


class CompanyCreate(ApiModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=2, max_length=120)]
