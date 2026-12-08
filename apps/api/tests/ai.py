"""Chat models for tests. They answer from a script, so a test decides what the model "said" and can read
what it was asked. No test reaches a real provider."""

import dataclasses
import json
from collections.abc import Callable
from typing import Any

from opsdesk_api.core.config import Settings
from opsdesk_api.core.db import Database
from opsdesk_api.modules.agents.enums import ModelProvider
from opsdesk_api.runtime.chat import ChatModel, ChatReply, ChatRequest, ModelError, Stop, ToolCall
from opsdesk_api.runtime.registry import Spent
from opsdesk_api.runtime.router import ModelRouter

Line = ChatReply | ModelError | Callable[[ChatRequest], "ChatReply | ModelError"]


def says(answer: object, *, stop: Stop = "end", spent: Spent | None = None, model: str = "") -> ChatReply:
    """The model's final answer: a text, or an object that is sent as JSON."""
    text = answer if isinstance(answer, str) else json.dumps(answer)
    return ChatReply(text, (), stop, spent or Spent(tokens_in=1000, tokens_out=200), model, request_id="req_test")


def asks(*calls: tuple[str, dict[str, Any]], spent: Spent | None = None) -> ChatReply:
    """The model asks for tools."""
    made = [ToolCall(f"call-{number}", name, args) for number, (name, args) in enumerate(calls, start=1)]
    return ChatReply("", made, "tools", spent or Spent(tokens_in=1000, tokens_out=50), "")


def did(summary: str = "Read the task and wrote the summary.", **more: Any) -> ChatReply:
    """An action that was done."""
    return says({"done": True, "summary": summary, "result": None, "fields": [], "check": None} | more)


class Scripted:
    """Answers with the next line of its script. The last line is repeated for every call after it."""

    def __init__(self, *script: Line) -> None:
        assert script, "Give the model something to say"
        self.script = list(script)
        self.asked: list[ChatRequest] = []
        self.closed = False

    async def complete(self, request: ChatRequest) -> ChatReply:
        self.asked.append(request)
        line = self.script.pop(0) if len(self.script) > 1 else self.script[0]
        if callable(line):
            line = line(request)
        if isinstance(line, ModelError):
            raise line
        return dataclasses.replace(line, model=line.model or request.model)

    async def close(self) -> None:
        self.closed = True

    @property
    def models(self) -> list[str]:
        return [request.model for request in self.asked]


def assistant(request: ChatRequest) -> ChatReply:
    """A model that does whatever kind of step it is asked for, in the plainest way."""
    if request.answer_name == "Decision":
        assert request.answer is not None
        choice = request.answer["properties"]["answer"]["enum"][-1]
        return says({"answer": choice, "reason": "Nothing in the task matches a rule."})
    if request.answer_name == "MessageAnswer":
        return says(
            {
                "ready": True,
                "to": "Meera Nair",
                "subject": "Your order",
                "body": "Dear Meera,\n\nYour order leaves our warehouse tomorrow.\n\nRegards",
                "note": "Tells the customer when the order ships.",
            }
        )
    return did()


class Naps:
    """Stands in for sleeping between tries: nothing waits, and the test reads how long it would have."""

    def __init__(self) -> None:
        self.taken: list[float] = []

    async def __call__(self, seconds: float) -> None:
        self.taken.append(seconds)


def no_model(provider: ModelProvider, key: str, *, timeout: float, base_url: str | None = None) -> ChatModel:
    raise AssertionError(f"This test would have called {provider.value} for real. Give it a model.")


def router_with(db: Database, settings: Settings, model: ChatModel | None, naps: Naps | None = None) -> ModelRouter:
    """A router whose every provider is the given model."""

    def make(provider: ModelProvider, key: str, *, timeout: float, base_url: str | None = None) -> ChatModel:
        assert model is not None
        return model

    return ModelRouter(db, settings, make=make if model else no_model, sleep=naps or Naps())


class Mine:
    """A model that follows a script for the test's own task, by its title, and answers plainly for every
    other task: the demo company's own queued tasks run through the same engine."""

    def __init__(self, title: str, *script: Line) -> None:
        self.title = title
        self.mine = Scripted(*script)
        self.others = Scripted(assistant)

    async def complete(self, request: ChatRequest) -> ChatReply:
        mine = any(f"Title: {self.title}\n" in turn.text for turn in request.turns)
        return await (self.mine if mine else self.others).complete(request)

    async def close(self) -> None: ...

    @property
    def asked(self) -> list[ChatRequest]:
        return self.mine.asked
