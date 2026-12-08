from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import Field, StringConstraints, model_validator

from opsdesk_api.core.schemas import ApiInput, ApiModel
from opsdesk_api.modules.tasks.schemas import TaskDetail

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


class ChatSend(ApiInput):
    text: Annotated[str, StringConstraints(max_length=4000)] = ""
    # The agents the message is for. Each gets a task.
    agent_ids: list[UUID] = Field(min_length=1, max_length=8)
    # Names of the attached files. The files themselves are not stored yet.
    attachments: list[Annotated[str, StringConstraints(min_length=1, max_length=255)]] = Field(
        default_factory=list, max_length=10
    )
    # "each": every agent gets its own task. "relay": one task that the agents work on in turn.
    mode: Literal["each", "relay"] = "each"

    @model_validator(mode="after")
    def says_something(self) -> Self:
        if not self.text and not self.attachments:
            raise ValueError("Write a message or attach a file.")
        return self


class ChatSentOut(ApiModel):
    chat: ChatOut
    # What this request added: the person's message, then the agents' replies.
    messages: list[ChatMessageOut]
    # The tasks the message created.
    tasks: list[TaskDetail]
