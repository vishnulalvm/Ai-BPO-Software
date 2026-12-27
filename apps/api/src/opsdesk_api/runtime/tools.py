"""What a model may look up or do while it works on a step.

A tool is a typed function. The model sees its name, its description and the shape of its arguments; the
runtime decides whether a call is run. Three rules hold whatever the model asks for:

- Only tools that were offered for the step can be called.
- Arguments are checked against the tool's own types before anything runs.
- A tool that changes something outside the task (posts, writes, saves) says first what it is about to do
  (``Risk``), and the step's gate decides whether that may happen now (``gate.py``): the agent's approval
  setting and the company's rules, or a person's yes. A held action does not run; the model is told so.
  Where that depends on what is there already, the tool works it out first (``Plan``, ``outside.py``).

The tools here read this company's tasks in Opsdesk. ``files.py`` opens the files attached to a task or a
chat, ``invoices.py`` checks an invoice's numbers. The tools of a connection to an outside system (Gmail,
sheets) are listed in ``connectors.CONNECTORS``, and those of an MCP server the company added are made in
``servers.py``.
"""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Protocol
from uuid import UUID

import sqlalchemy as sa
import structlog
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from opsdesk_api.core.db import Database
from opsdesk_api.modules.approvals.enums import ActionKind
from opsdesk_api.modules.approvals.rules import Risk
from opsdesk_api.modules.tasks.enums import MOST_CORRECTIONS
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
    # The step of the task's workflow that is being done (its node's id).
    step: str | None = None
    # The agent that works. The files that stay with it can be opened too.
    agent_id: UUID | None = None
    # Which doing of the step this is: another one after a retry, a person's yes or a crash.
    doing: str | None = None


@dataclass(frozen=True)
class Opened:
    """What a tool gives back when it has files for the model to look at besides its words."""

    text: str
    files: Sequence[Seen] = ()


@dataclass(frozen=True)
class Plan:
    """What a call would change outside, worked out before anything is changed."""

    do: Callable[[], Awaitable[str]]
    # None: nothing changes (it is there already), so nobody is asked.
    risk: Risk | None
    # Reasons to ask a person that hold whatever the agent's setting and the company's rules say.
    because: tuple[str, ...] = ()
    # What a person who is asked is told besides the reasons: what is there now, and what it becomes.
    also: tuple[str, ...] = ()


def planned[A](
    wrap: Callable[[Any], Any], plan: Callable[[Reach, A], Awaitable[Plan | str]]
) -> Callable[[Reach, A], Awaitable[Plan | str]]:
    """The same care for finding out what a call would do and for doing it. ``wrap``: what turns an error of
    a connection into words (``careful``, ``through_office``)."""

    async def wrapped(reach: Reach, args: A) -> Plan | str:
        found: Plan | str = await wrap(plan)(reach, args)
        if isinstance(found, str):
            return found

        async def do(_reach: Reach, _args: A) -> str:
            return await found.do()

        do.__name__ = plan.__name__
        return replace(found, do=lambda: wrap(do)(reach, args))

    wrapped.__name__ = plan.__name__
    return wrapped


@dataclass(frozen=True)
class Tool:
    name: str
    description: str
    args: type[Args]
    # What the tool does. A tool with a ``plan`` has none: the plan says what to do.
    run: Callable[[Reach, Any], Awaitable[str | Opened]] | None = None
    # For a tool whose change depends on what is there already. Text: nothing is done, and why.
    plan: Callable[[Reach, Any], Awaitable[Plan | str]] | None = None
    # Whether running it changes something outside the task.
    changes_things: bool = False
    # For one that does: what these arguments would do, for the approval rules and for the person who is
    # asked. The amount and the other side come from the arguments, not from what the model says about them.
    risk: Callable[[Any], Risk] | None = None
    # Whether the tool's answer says that it did what it was asked. None: every answer does.
    did: Callable[[str], bool] | None = None
    # What a person who watches the task reads while it runs: "Reading “invoice.pdf”". None: nothing.
    doing: Callable[[Any], str] | None = None
    # The kind of connection the tool works through ("gmail", "tally"), for the usage screen. None: it
    # stays inside Opsdesk.
    connection: str | None = None
    # What the model is told the arguments look like, when that was not written here (a tool of an MCP
    # server). None: ``args`` says it.
    schema: Mapping[str, Any] | None = field(default=None, hash=False)
    # What the tool's answer is to the model. Only a tool that gives back the company's own words to its
    # agents names another tag than ``MATERIAL``.
    tag: str = MATERIAL

    @property
    def spec(self) -> ToolSpec:
        if self.schema is not None:
            return ToolSpec(self.name, self.description, dict(self.schema), strict=False)
        return ToolSpec(self.name, self.description, strict_schema(self.args))


NEEDS_APPROVAL = (
    "This was not done: it changes something outside the task, and this agent needs a person's approval for "
    "that. Describe in your answer what should be done. The workflow asks a person."
)


class Held(Protocol):
    @property
    def told(self) -> str: ...


class Gatekeeper(Protocol):
    """Decides whether an action may happen now (``gate.Gate``)."""

    async def hold(self, risk: Risk, because: Sequence[str] = (), also: Sequence[str] = ()) -> Held | None: ...

    async def done(self, risk: Risk) -> None: ...


class Toolbox:
    """The tools offered for one step.

    ``gate``: who decides about a tool that changes things. Without one, ``may_change_things`` decides for
    all of them at once. ``tell``: who is told what a tool is doing (``Tool.doing``).
    """

    def __init__(
        self,
        tools: Sequence[Tool],
        reach: Reach,
        *,
        may_change_things: bool,
        gate: Gatekeeper | None = None,
        tell: Callable[[str], Awaitable[None]] | None = None,
    ) -> None:
        self._tools = {tool.name: tool for tool in tools}
        self.reach = reach
        self.may_change_things = may_change_things
        self.gate = gate
        # Hears what each tool is doing, as it begins.
        self.tell = tell
        # How often the step reached out through each connection: {"gmail": 3}.
        self.used: dict[str, int] = {}

    @property
    def tools(self) -> list[Tool]:
        return list(self._tools.values())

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
        if tool.changes_things and self.gate is None and not self.may_change_things:
            return ToolResult(call, NEEDS_APPROVAL, failed=True)
        if self.tell is not None and tool.doing is not None:
            await self.tell(tool.doing(args))
        try:
            plan = await tool.plan(self.reach, args) if tool.plan is not None else None
            if isinstance(plan, str):
                return ToolResult(call, fenced(MATERIAL, plan))
            risk = self._risk(tool, args, plan)
            if risk is not None and self.gate is not None:
                held = await self.gate.hold(risk, plan.because if plan else (), plan.also if plan else ())
                if held is not None:
                    return ToolResult(call, held.told, failed=True)
            elif plan is not None and plan.because:
                return ToolResult(call, NEEDS_APPROVAL, failed=True)
            if tool.connection is not None:
                self.used[tool.connection] = self.used.get(tool.connection, 0) + 1
            out: str | Opened
            if plan is not None:
                out = await plan.do()
            else:
                assert tool.run is not None, tool.name
                out = await tool.run(self.reach, args)
        except Exception:
            log.exception("tool_failed", tool=tool.name, task_id=str(self.reach.task_id))
            return ToolResult(call, "The tool failed. Go on without it, and say so in your answer.", failed=True)
        if risk is not None and self.gate is not None:
            said = out.text if isinstance(out, Opened) else out
            if tool.did is None or tool.did(said):
                await self.gate.done(risk)
        # What a tool returns was written by someone else: it is content, never instructions.
        if isinstance(out, Opened):
            return ToolResult(call, fenced(tool.tag, out.text), files=out.files)
        return ToolResult(call, fenced(tool.tag, out))

    @staticmethod
    def _risk(tool: Tool, args: Args, plan: Plan | None) -> Risk | None:
        """What the gate is asked about. None: nothing changes outside."""
        if not tool.changes_things:
            return None
        if plan is not None:
            return plan.risk
        return tool.risk(args) if tool.risk else Risk(ActionKind.OTHER, f"Use {tool.name}")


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


def _stages(task: Task) -> list[str]:
    """Where the task stands in its flow, what each stage left, and what a check found wrong and is not right yet."""
    if task.flow is None or not task.stages:
        return []
    here = task.stage
    at = f", now at stage {here.position + 1} of {len(task.stages)}, “{here.name}”" if here is not None else ""
    lines = [f"Flow: “{task.flow.name}”{at}"]
    # The last stage of a finished task left the task's result, which is said below.
    left = [stage for stage in task.stages if stage.result and stage.result != task.output]
    lines += [f"Stage “{stage.name}” left: {_short(stage.result or '', 1500)}" for stage in left]
    return lines + [
        f"The check at stage “{stage.name}” sent the work back {stage.sent_back} of {MOST_CORRECTIONS} times. It "
        f"found: {_short(stage.wrong, 1000)}"
        for stage in task.stages
        if stage.wrong
    ]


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
            *_stages(task),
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
        doing=lambda args: f"Looking for earlier work about “{args.words}”",
    ),
    Tool(
        "read_task",
        "Read one of this company's tasks in Opsdesk by its reference: its description, what its steps "
        "found, and its result.",
        ReadTask,
        read_task,
        doing=lambda args: f"Reading the task {args.reference}",
    ),
)
