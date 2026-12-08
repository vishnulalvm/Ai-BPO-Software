from datetime import datetime
from uuid import UUID

from opsdesk_api.core.schemas import ApiModel

from .enums import ChatRole


class ChatMessageOut(ApiModel):
    id: UUID
    at: datetime
    role: ChatRole
    text: str
    # User messages: the agents it was sent to.
    agent_ids: list[UUID]
    # Agent replies: who replied, and the task created from the request.
    agent_id: UUID | None
    task_id: UUID | None


class ChatOut(ApiModel):
    id: UUID
    title: str
    created_at: datetime
    updated_at: datetime


class ChatDetail(ChatOut):
    # Oldest first.
    messages: list[ChatMessageOut]
