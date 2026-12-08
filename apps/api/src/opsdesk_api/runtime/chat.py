"""One way to talk to any provider's model: what a request holds, what comes back, and what can go wrong.

The adapters in ``providers`` turn this into each provider's own API. Nothing above them knows which
provider it talks to.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol

from opsdesk_api.modules.agents.enums import ModelProvider

from .registry import Spent


@dataclass(frozen=True)
class ToolSpec:
    name: str
    description: str
    # JSON Schema of the arguments: an object with every property required and no others allowed.
    schema: dict[str, Any]


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    args: dict[str, Any]


@dataclass(frozen=True)
class ToolResult:
    call: ToolCall
    text: str
    failed: bool = False


@dataclass(frozen=True)
class Turn:
    """One message of the conversation: what we said, what the model said, or what its tool calls gave."""

    role: Literal["user", "assistant", "tools"]
    text: str = ""
    calls: Sequence[ToolCall] = ()
    results: Sequence[ToolResult] = ()
    # An assistant turn in the provider's own form. It is sent back as it came: models sign their thinking,
    # and a turn that was rebuilt from its text would be refused or would lose it.
    native: Any = field(default=None, repr=False, compare=False)


Effort = Literal["low", "medium", "high"]


@dataclass(frozen=True)
class ChatRequest:
    system: str
    turns: Sequence[Turn]
    tools: Sequence[ToolSpec] = ()
    # JSON Schema the final answer must match. None: free text.
    answer: dict[str, Any] | None = None
    answer_name: str = "answer"
    model: str = ""  # filled in by the router
    max_tokens: int = 16000
    effort: Effort = "medium"


Stop = Literal["end", "tools", "length", "refused"]


@dataclass(frozen=True)
class ChatReply:
    text: str
    calls: Sequence[ToolCall]
    stop: Stop
    spent: Spent
    model: str
    request_id: str | None = None
    native: Any = field(default=None, repr=False, compare=False)

    def turn(self) -> Turn:
        return Turn("assistant", self.text, self.calls, native=self.native)


# Called with each piece of the answer's text as the model writes it. The pieces together are the reply's text.
Hear = Callable[[str], None]


class Listener(Protocol):
    """Follows an answer while it is written, across the router's tries."""

    def piece(self, text: str) -> None: ...

    def restart(self) -> None:
        """The try that was being heard gave no answer: what it said so far does not count."""


class ChatModel(Protocol):
    async def complete(self, request: ChatRequest, hear: Hear | None = None) -> ChatReply:
        """The model's reply. With ``hear``, the provider streams and the text is passed on as it comes;
        the reply that is returned is the same either way."""
        ...

    async def close(self) -> None: ...


class ModelError(Exception):
    """A model call did not give an answer. ``str()`` is for logs and the call record, never for people."""

    def __init__(self, provider: ModelProvider, detail: str) -> None:
        super().__init__(detail)
        self.provider = provider


class BusyError(ModelError):
    """The provider is overloaded, limits our rate, timed out or cannot be reached: trying again can help."""

    def __init__(self, provider: ModelProvider, detail: str, retry_after: float | None = None) -> None:
        super().__init__(provider, detail)
        self.retry_after = retry_after


class ModelUnavailableError(ModelError):
    """The provider does not know this model, or the account may not use it: another model can help."""


class KeyRejectedError(ModelError):
    """The provider did not accept the key, or the account behind it cannot pay: a person must act."""


class BadRequestError(ModelError):
    """The provider refused the request as we wrote it: the same request would be refused again."""


class RefusedError(ModelError):
    """Every model that was tried declined to answer."""
