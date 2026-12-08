from datetime import datetime
from uuid import UUID

from opsdesk_api.core.schemas import ApiModel

from .enums import ApprovalStatus


class ApprovalOut(ApiModel):
    id: UUID
    # The reference people read and quote, e.g. "APR-311".
    ref: str
    task_id: UUID
    agent_id: UUID
    # What the agent wants to do, and why it needs a person.
    action: str
    reason: str
    # In the currency's minor unit (paise). Null when the action has no amount.
    amount_minor: int | None
    requested_at: datetime
    status: ApprovalStatus
    decided_at: datetime | None
    decided_by: UUID | None
    comment: str | None
