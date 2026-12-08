from datetime import datetime
from uuid import UUID

from opsdesk_api.core.schemas import ApiModel


class AgentUsageOut(ApiModel):
    # Null: usage that belongs to no agent.
    agent_id: UUID | None
    actions: int
    cost_minor: int


class UsageOut(ApiModel):
    """Usage in the current calendar month, in the company's time zone."""

    period_start: datetime
    # The first moment of next month: the period is start <= at < end.
    period_end: datetime
    actions_used: int
    # Actions included per month. Null: no limit.
    actions_limit: int | None
    # In the currency's minor unit (paise).
    cost_minor: int
    # Busiest agent first.
    by_agent: list[AgentUsageOut]
