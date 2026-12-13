from datetime import datetime
from typing import Annotated, Literal, Self
from uuid import UUID

from pydantic import Field, StringConstraints, model_validator

from opsdesk_api.core.schemas import ApiInput, ApiModel
from opsdesk_api.modules.assistant.schemas import ChatChangeOut
from opsdesk_api.modules.files.schemas import FileOut

from .enums import ChatRole, ChatState


class ChatStepOut(ApiModel):
    # preparing: reading the company's notes and connections; thinking: the model worked without saying
    # anything (it asked for tools); writing: the model wrote part of the answer; tool: a tool ran (``name``).
    kind: Literal["preparing", "thinking", "writing", "tool"]
    name: str
    ms: int
    # What a call of the model (thinking, writing) used, as the provider counted it: everything it read, what
    # came from its cache included, and everything it wrote, its thinking included. 0 for the other steps, for
    # a call that failed, and for answers written before this was kept.
    tokens_in: int = 0
    tokens_out: int = 0


class ChatMessageOut(ApiModel):
    id: UUID
    at: datetime
    role: ChatRole
    # An answer that is being written holds what has been written so far. One that failed says why.
    text: str = Field(validation_alias="shown_text")
    # Where an agent's answer is: done, writing, stopped (by the person) or failed. A person's message is done.
    state: ChatState = Field(validation_alias="shown_state")
    # User messages: the agents it was sent to, and the files it came with.
    agent_ids: list[UUID]
    files: list[FileOut]
    # Agent replies: who replied, the message it answers, and the task the agent created for the request.
    agent_id: UUID | None
    reply_to: UUID | None
    task_id: UUID | None
    # The team designer: a message written to it, or its answer. And the team it proposed with that answer
    # (GET /team-plans/{id}).
    designer: bool
    plan_id: UUID | None
    # The Opsdesk assistant: a message written to no agent, or its answer. And the changes it proposed with
    # that answer, for the person to confirm (POST /chats/{id}/changes/{id}/confirm) or dismiss.
    assistant: bool
    changes: list[ChatChangeOut]
    # A person's message: the task they chose to write about.
    about_task_id: UUID | None
    # Agent replies: when the person began to wait for it, when it ended (None while it is written, and for
    # answers written before Opsdesk kept it), and what the agent did meanwhile, each with how long it took.
    began_at: datetime
    done_at: datetime | None
    steps: list[ChatStepOut]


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
    # The agents the message is for. Each answers for itself. None, and not for the team designer: the
    # Opsdesk assistant answers, which knows the whole company and proposes changes for you to confirm.
    agent_ids: list[UUID] = Field(default_factory=list, max_length=8)
    # True: the message is for the team designer, which proposes a team of agents from what it is told about
    # the company. It is written to on its own, by people who may add agents.
    designer: bool = False
    # The task the message is about: one the person was looking at and chose to attach. The agents are told
    # which task it is and read it themselves.
    task_id: UUID | None = None
    # Files the message comes with: ids from POST /files, uploaded by you and ready. The agents can read them.
    files: list[UUID] = Field(default_factory=list, max_length=10)
    # "each": every agent answers, and takes on its own task if the message asks for work. "relay": the first
    # agent answers, and a task it creates goes on to the others in turn.
    mode: Literal["each", "relay"] = "each"

    @model_validator(mode="after")
    def says_something(self) -> Self:
        if not self.text and not self.files:
            raise ValueError("Write a message or attach a file.")
        if self.designer and self.agent_ids:
            raise ValueError("Write to the team designer on its own, without other agents.")
        if self.designer and self.task_id:
            raise ValueError("The team designer is not asked about a task. Write to the task's agent.")
        return self

    @property
    def assistant(self) -> bool:
        """Whether the message is for the Opsdesk assistant: it names no agent and is not for the designer."""
        return not self.designer and not self.agent_ids


class ChatSentOut(ApiModel):
    chat: ChatOut
    # What this request added: the person's message, then one answer per agent, still empty and "writing".
    # The answers arrive over the event stream (chat.delta, then chat.message when one is finished).
    messages: list[ChatMessageOut]


class ChatRename(ApiInput):
    title: Annotated[str, StringConstraints(min_length=1, max_length=80)]
