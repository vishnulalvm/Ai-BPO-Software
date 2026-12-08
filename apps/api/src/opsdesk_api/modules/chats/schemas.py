from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import Field, StringConstraints, model_validator

from opsdesk_api.core.schemas import ApiInput, ApiModel

from .enums import ChatRole, ChatState


class ChatMessageOut(ApiModel):
    id: UUID
    at: datetime
    role: ChatRole
    # An answer that is being written holds what has been written so far. One that failed says why.
    text: str = Field(validation_alias="shown_text")
    # Where an agent's answer is: done, writing, stopped (by the person) or failed. A person's message is done.
    state: ChatState = Field(validation_alias="shown_state")
    # User messages: the agents it was sent to, and the names of the files it came with.
    agent_ids: list[UUID]
    attachments: list[str] = Field(validation_alias="documents")
    # Agent replies: who replied, the message it answers, and the task the agent created for the request.
    agent_id: UUID | None
    reply_to: UUID | None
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
    # The agents the message is for. Each answers for itself.
    agent_ids: list[UUID] = Field(min_length=1, max_length=8)
    # Names of the attached files. The files themselves are not stored yet.
    attachments: list[Annotated[str, StringConstraints(min_length=1, max_length=255)]] = Field(
        default_factory=list, max_length=10
    )
    # "each": every agent answers, and takes on its own task if the message asks for work. "relay": the first
    # agent answers, and a task it creates goes on to the others in turn.
    mode: Literal["each", "relay"] = "each"

    @model_validator(mode="after")
    def says_something(self) -> Self:
        if not self.text and not self.attachments:
            raise ValueError("Write a message or attach a file.")
        return self


class ChatSentOut(ApiModel):
    chat: ChatOut
    # What this request added: the person's message, then one answer per agent, still empty and "writing".
    # The answers arrive over the event stream (chat.delta, then chat.message when one is finished).
    messages: list[ChatMessageOut]


class ChatRename(ApiInput):
    title: Annotated[str, StringConstraints(min_length=1, max_length=80)]
