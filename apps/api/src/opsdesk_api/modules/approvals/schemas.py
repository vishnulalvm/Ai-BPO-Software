from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import StringConstraints

from opsdesk_api.core.schemas import ApiInput, ApiModel

from .enums import ActionKind, ApprovalStatus, Approver


class DecisionOut(ApiModel):
    """One person's answer to a request."""

    # Null when the person's account is gone. The name stays.
    user_id: UUID | None
    name: str
    approved: bool
    comment: str | None
    decided_at: datetime


class ApprovalOut(ApiModel):
    id: UUID
    # The reference people read and quote, e.g. "APR-311".
    ref: str
    task_id: UUID
    agent_id: UUID
    # What the agent wants to do, and why it needs a person: one sentence per cause. `reason` is the first.
    action: str
    reason: str
    reasons: list[str]
    # What kind of action it is and who the other side is, when the request is about one action. Null for a
    # request that an approval step of the workflow made.
    kind: ActionKind | None
    counterparty: str | None
    # The least role that may decide, and how many people must approve. One rejection rejects.
    approver: Approver
    needed: int
    # Who has answered so far, oldest first.
    decisions: list[DecisionOut]
    # When nobody answered in time and the request went one level up.
    escalated_at: datetime | None
    # In the currency's minor unit (paise). Null when the action has no amount.
    amount_minor: int | None
    requested_at: datetime
    status: ApprovalStatus
    decided_at: datetime | None
    decided_by: UUID | None
    comment: str | None


class DecisionIn(ApiInput):
    decision: Literal["approved", "rejected"]
    # Shown in the task's log next to the decision.
    comment: Annotated[str, StringConstraints(max_length=500)] | None = None
