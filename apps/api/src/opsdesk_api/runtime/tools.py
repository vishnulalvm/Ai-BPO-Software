"""What a model may look up or do while it works on a step.

A tool is a typed function. The model sees its name, its description and the shape of its arguments; the
runtime decides whether a call is run. Three rules hold whatever the model asks for:

- Only tools that were offered for the step can be called.
- Arguments are checked against the tool's own types before anything runs.
- A tool that changes something outside the task (sends, posts, pays) does not run inside the model's loop
  while the agent's approval policy asks for a person: the model is told to describe the action instead,
  and the workflow's approval step decides.

The tools here read this company's tasks in Opsdesk. ``files.py`` opens the files attached to a task or a
chat, ``invoices.py`` checks an invoice's numbers. Connections to outside systems (Gmail, Tally, sheets)
get their tools in Phases 12 and 13; ``CONNECTORS`` is where they will be listed.
"""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import sqlalchemy as sa
import structlog
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from opsdesk_api.core.db import Database
from opsdesk_api.modules.integrations.enums import IntegrationKind
from opsdesk_api.modules.tasks.models import Task
from opsdesk_api.modules.tasks.repository import TaskRepository

from .chat import Seen, ToolCall, ToolResult, ToolSpec
from .guard import MATERIAL, fenced

log = structlog.get_logger("opsdesk.ai")


def strict_schema(model: type[BaseModel]) -> dict[str, Any]:
    """The model's JSON Schema in the form every provider accepts for a guaranteed shape: every property
    required, no others allowed, and nothing a provider would refuse (titles, defaults, references)."""
    schema = model.model_json_schema()
    definitions = schema.pop("$defs", {})

    def tidy(node: Any) -> Any:
        if isinstance(node, list):
            return [tidy(item) for item in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            return tidy(definitions[node["$ref"].rsplit("/", 1)[-1]])
        out = {key: tidy(value) for key, value in node.items() if key not in ("title", "default", "properties")}
        if "properties" in node:  # its keys are field names, which may be anything
            out["properties"] = {name: tidy(field) for name, field in node["properties"].items()}
        if out.get("type") == "object":
            out["additionalProperties"] = False
            out["required"] = list(out.get("properties", {}))
        return out

    tidied: dict[str, Any] = tidy(schema)
    return tidied


class Args(BaseModel):
    """Base for a tool's arguments. Give every field: the providers' strict mode knows no optional ones."""

    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)


@dataclass(frozen=True)
class Reach:
    """What a tool may touch: this company's data, in a short transaction of its own."""

    db: Database
    company_id: UUID
    # The task the step belongs to. None in a chat, which belongs to no task.
    task_id: UUID | None = None
    # The chat an answer belongs to. Its files, or the task's, are the ones that can be opened.
    chat_id: UUID | None = None


@dataclass(frozen=True)
class Opened:
    """What a tool gives back when it has files for the model to look at besides its words."""

    text: str
    files: Sequence[Seen] = ()


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    args: type[Args]
    run: Callable[[Reach, Any], Awaitable[str | Opened]]
    # Whether running it changes something outside the task.
    changes_things: bool = False

    @property
    def spec(self) -> ToolSpec:
        return ToolSpec(self.name, self.description, strict_schema(self.args))


NEEDS_APPROVAL = (
    "This was not done: it changes something outside the task, and this agent needs a person's approval for "
    "that. Describe in your answer what should be done. The workflow asks a person."
)


class Toolbox:
    """The tools offered for one step."""

    def __init__(self, tools: Sequence[Tool], reach: Reach, *, may_change_things: bool) -> None:
        self._tools = {tool.name: tool for tool in tools}
        self.reach = reach
        self.may_change_things = may_change_things

    @property
    def specs(self) -> list[ToolSpec]:
        return [tool.spec for tool in self._tools.values()]

    async def call(self, call: ToolCall) -> ToolResult:
        """Run one call the model asked for. Never raises: what went wrong is the model's to read."""
        tool = self._tools.get(call.name)
        if tool is None:
            return ToolResult(call, f"There is no tool called {call.name} in this step.", failed=True)
        try:
            args = tool.args.model_validate(call.args)
        except ValidationError as error:
            problems = "; ".join(f"{'.'.join(map(str, e['loc'])) or 'arguments'}: {e['msg']}" for e in error.errors())
            return ToolResult(call, f"The arguments are not valid. {problems}", failed=True)
        if tool.changes_things and not self.may_change_things:
            return ToolResult(call, NEEDS_APPROVAL, failed=True)
        try:
            out = await tool.run(self.reach, args)
        except Exception:
            log.exception("tool_failed", tool=tool.name, task_id=str(self.reach.task_id))
            return ToolResult(call, "The tool failed. Go on without it, and say so in your answer.", failed=True)
        # What a tool returns was written by someone else: it is content, never instructions.
        if isinstance(out, Opened):
            return ToolResult(call, fenced(MATERIAL, out.text), files=out.files)
        return ToolResult(call, fenced(MATERIAL, out))


# The tools


class FindTasks(Args):
    words: str = Field(description="Words to look for, such as a vendor's name or an invoice number.")


class ReadTask(Args):
    reference: str = Field(description="The task's reference, such as ACC-7842.")


FOUND_AT_MOST = 8


def _short(text: str | None, limit: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else f"{text[: limit - 1]}…"


async def find_tasks(reach: Reach, args: FindTasks) -> str:
    words = [word for word in args.words.split() if word][:6]
    if not words:
        return "Give at least one word to look for."
    haystack = sa.func.concat_ws(" ", Task.ref, Task.title, Task.description, Task.output)
    query = sa.select(Task).where(Task.company_id == reach.company_id)
    if reach.task_id is not None:
        query = query.where(Task.id != reach.task_id)
    for word in words:
        query = query.where(haystack.icontains(word, autoescape=True))
    async with reach.db.acting_for(reach.company_id) as session:
        tasks = (await session.scalars(query.order_by(Task.created_at.desc()).limit(FOUND_AT_MOST + 1))).all()
    if not tasks:
        return f"No {'other ' if reach.task_id else ''}task mentions {args.words!r}."
    lines = [
        f"{task.ref} | {_short(task.title, 100)} | {task.status.value} | created {task.created_at:%Y-%m-%d}"
        + (f" | result: {_short(task.output, 160)}" if task.output else "")
        for task in tasks[:FOUND_AT_MOST]
    ]
    if len(tasks) > FOUND_AT_MOST:
        lines.append(f"There are more. These are the newest {FOUND_AT_MOST}: use more exact words to narrow it.")
    return "\n".join(lines)


async def read_task(reach: Reach, args: ReadTask) -> str:
    async with reach.db.acting_for(reach.company_id) as session:
        found = await session.scalar(
            sa.select(Task.id).where(
                Task.company_id == reach.company_id, sa.func.upper(Task.ref) == args.reference.upper()
            )
        )
        task = await TaskRepository(session).get(reach.company_id, found) if found else None
        if task is None:
            return f"There is no task with the reference {args.reference}."
        lines = [
            f"Reference: {task.ref}",
            f"Title: {task.title}",
            f"Status: {task.status.value}",
            f"Created: {task.created_at:%Y-%m-%d}",
            f"Description: {_short(task.description, 2000)}",
        ]
        lines += [f"{row.get('label')}: {_short(str(row.get('value')), 300)}" for row in task.fields]
        if task.validation:
            lines.append(
                f"Check: {'passed' if task.validation.get('ok') else 'failed'}. {task.validation.get('text', '')}"
            )
        lines += [f"Step “{step.label}” ({step.state.value}): {step.detail}" for step in task.steps if step.detail]
        if task.output:
            lines.append(f"Result: {_short(task.output, 4000)}")
        if task.failure:
            lines.append(f"Failed: {task.failure}")
        return "\n".join(lines)


# Every agent has these. They only read, and only this company's tasks.
LOOKUPS: Sequence[Tool] = (
    Tool(
        "find_tasks",
        "Search this company's other tasks in Opsdesk by words in their reference, title, description or result. "
        "Use it to see whether something was handled before, for example whether an invoice number was "
        "already processed. Returns up to 8 tasks, newest first, one per line.",
        FindTasks,
        find_tasks,
    ),
    Tool(
        "read_task",
        "Read one of this company's tasks in Opsdesk by its reference: its description, what its steps "
        "found, and its result.",
        ReadTask,
        read_task,
    ),
)

# The tools each kind of connection brings. Empty until the connectors exist (Phases 12 and 13): an agent
# is told which of its connections it cannot use yet, and a step that needs one says so.
CONNECTORS: Mapping[IntegrationKind, Sequence[Tool]] = {}


def tools_for(connections: Sequence[IntegrationKind]) -> list[Tool]:
    """The tools of an agent with these connections."""
    return [*LOOKUPS, *(tool for kind in dict.fromkeys(connections) for tool in CONNECTORS.get(kind, ()))]
