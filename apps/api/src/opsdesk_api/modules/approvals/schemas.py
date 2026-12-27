import json
from collections.abc import Mapping
from datetime import datetime
from typing import Annotated, Any, Literal, Self
from uuid import UUID

from pydantic import Field, StringConstraints, field_validator, model_validator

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


class CallValue(ApiModel):
    name: str
    value: str


class ApprovalCall(ApiModel):
    """A call an agent wants to make at an MCP server, with everything it would send."""

    title: str
    server: str
    values: list[CallValue]

    @classmethod
    def of(cls, call: Mapping[str, Any]) -> "ApprovalCall":
        return cls(
            title=str(call.get("title") or call.get("tool") or ""),
            server=str(call.get("server") or ""),
            values=[
                CallValue(name=name, value=value if isinstance(value, str) else json.dumps(value, ensure_ascii=False))
                for name, value in (call.get("args") or {}).items()
            ],
        )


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
    # What exactly it would send, when the action is a call at an MCP server. A yes is for this and nothing else.
    call: ApprovalCall | None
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
    # It is about what a stage of a flow left: beside yes and no it can be answered with "sent_back".
    can_send_back: bool

    @field_validator("call", mode="before")
    @classmethod
    def _shown(cls, call: Any) -> Any:
        return ApprovalCall.of(call) if isinstance(call, Mapping) and "args" in call else call


class DecisionIn(ApiInput):
    # "sent_back": the work goes back to a stage of the task's flow, and is done again from there.
    decision: Literal["approved", "rejected", "sent_back"]
    # Shown in the task's log next to the decision. With "sent_back" it is needed: what must change. The agent
    # is told it, word for word.
    comment: Annotated[str, StringConstraints(max_length=500)] | None = None
    # With "sent_back": the stage it goes to (``position``), the present one or an earlier one. The present
    # one, when left out.
    stage: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def fits(self) -> Self:
        if self.stage is not None and self.decision != "sent_back":
            raise ValueError("A stage goes with sending back only.")
        if self.decision == "sent_back" and not (self.comment or "").strip():
            raise ValueError("Say what must change. The agent is told it.")
        return self
