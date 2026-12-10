from datetime import date, datetime
from uuid import UUID

from opsdesk_api.core.schemas import ApiModel
from opsdesk_api.modules.companies.enums import AtLimit


class PlanOut(ApiModel):
    """The plan Opsdesk agreed with the company. The company cannot change it itself."""

    name: str
    # Actions included per month. Null: no limit.
    actions_included: int | None
    # What happens when they are used up: agents stop until the next month, or go on.
    at_limit: AtLimit


class AgentUsageOut(ApiModel):
    # Null: usage that belongs to no agent.
    agent_id: UUID | None
    actions: int
    tokens_in: int
    tokens_out: int
    cost_minor: int


class DayUsageOut(ApiModel):
    # A day where the company is. Days without usage are left out.
    day: date
    actions: int
    cost_minor: int


class ModelUsageOut(ApiModel):
    provider: str
    model: str
    # Whose account the calls were made on: "platform" (Opsdesk's) or "company" (the company's own key).
    key_source: str
    # Calls that got an answer, and tries that failed (they cost nothing).
    calls: int
    failed: int
    # Input tokens, those read from the provider's cache and written to it included.
    tokens_in: int
    tokens_out: int
    cost_minor: int


class ConnectionUsageOut(ApiModel):
    # The kind of connection: "gmail", "sheets", "excel", "tally", "folders".
    kind: str
    # How often agents read from it or wrote to it.
    calls: int


class UsageOut(ApiModel):
    """Usage in one calendar month, in the company's time zone."""

    period_start: datetime
    # The first moment of the next month: the period is start <= at < end.
    period_end: datetime
    # Whether this is the month that is running now.
    current: bool
    # The months that have usage, newest first, as `month` takes them: "2026-12".
    months: list[str]
    plan: PlanOut
    actions_used: int
    # The same as `plan.actionsIncluded`.
    actions_limit: int | None
    # The plan stops agents at its limit and the limit is reached. Only ever true for the running month.
    stopped: bool
    tokens_in: int
    tokens_out: int
    # What the model calls cost at the providers' list prices, in the currency's minor unit (paise).
    cost_minor: int
    # The part of it made on the company's own keys: the company pays its providers for that itself.
    own_key_cost_minor: int
    # Busiest agent first.
    by_agent: list[AgentUsageOut]
    # Oldest day first.
    by_day: list[DayUsageOut]
    # Costliest first. Empty for sample data, which has no model calls behind it.
    by_model: list[ModelUsageOut]
    # Most used first.
    by_connection: list[ConnectionUsageOut]
