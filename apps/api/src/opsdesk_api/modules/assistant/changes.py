"""What the Opsdesk assistant can propose, and how each proposal is done once the person confirms it.

Every kind of change has two halves, and they are kept side by side here because they share the payload:

- ``draft_…`` reads what is there, checks what the assistant asked for and gives a ``Draft``: the card the
  person reads (a title and lines of before and after) and the payload. It changes nothing. What cannot be
  proposed is a ``NotProposedError`` whose words go back to the model.
- ``apply`` does a confirmed draft as the person, through the service a screen would use, so the same
  checks run, the same activity line is written and the same events go out. Where the draft says what was
  there before, ``apply`` looks again and refuses when it is no longer so (``StaleChangeError``): nobody's
  later edit is overwritten by a card that was proposed before it.

The assistant never changes anything by itself, and some things it cannot even propose: deciding an approval
request, deleting anything, a provider's key, the plan. Keep it so.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any, Literal
from uuid import UUID, uuid4
from zoneinfo import available_timezones

import sqlalchemy as sa
from pydantic import Field, ValidationError
from sqlalchemy.ext.asyncio import AsyncSession

from opsdesk_api.core.errors import ConflictError
from opsdesk_api.engine.plan import standard_graph
from opsdesk_api.modules.agents.enums import AgentLevel, ApprovalPolicy
from opsdesk_api.modules.agents.graph import check_graph
from opsdesk_api.modules.agents.models import Agent, AgentTool
from opsdesk_api.modules.agents.repository import AgentRepository
from opsdesk_api.modules.agents.schemas import JOB_DESCRIPTION_MAX, AgentCreate, AgentUpdate, WorkflowGraph
from opsdesk_api.modules.agents.service import AgentService
from opsdesk_api.modules.companies.repository import CompanyRepository
from opsdesk_api.modules.companies.schemas import CompanyUpdate
from opsdesk_api.modules.companies.service import WorkspaceService
from opsdesk_api.modules.files.enums import FileStatus
from opsdesk_api.modules.files.models import File
from opsdesk_api.modules.hierarchy.chart import Spot, UnworkableChartError, arrange, in_words, spots_of
from opsdesk_api.modules.hierarchy.schemas import NewAgentIn, PlaceIn
from opsdesk_api.modules.hierarchy.service import HierarchyService
from opsdesk_api.modules.identity.context import CompanyContext
from opsdesk_api.modules.identity.permissions import Permission
from opsdesk_api.modules.integrations.connectors import BY_COMPUTER
from opsdesk_api.modules.integrations.enums import IntegrationStatus
from opsdesk_api.modules.integrations.models import Integration
from opsdesk_api.modules.integrations.repository import IntegrationRepository
from opsdesk_api.modules.integrations.service import Connections
from opsdesk_api.modules.knowledge.enums import NoteStatus
from opsdesk_api.modules.knowledge.models import KnowledgeNote
from opsdesk_api.modules.knowledge.schemas import TEXT_MAX, TITLE_MAX, NoteCreate, NoteUpdate
from opsdesk_api.modules.knowledge.service import KnowledgeService
from opsdesk_api.modules.tasks.enums import Priority, TaskStatus
from opsdesk_api.modules.tasks.models import Task
from opsdesk_api.modules.tasks.service import NewTask, TaskService
from opsdesk_api.modules.tasks.state import Command, transition
from opsdesk_api.modules.teams.schemas import JOB_MAX, MAX_STEPS, ProposedAgent
from opsdesk_api.modules.teams.service import HUES, graph_of, icon_for
from opsdesk_api.runtime.tools import Args

from .enums import ChangeKind
from .rework import StepChange, UnworkableError, rework

# What a person's role must allow for a change to be proposed to them, and to be done when they confirm:
# the permission the screen for the same change asks for.
NEEDS: dict[ChangeKind, Permission] = {
    ChangeKind.AGENT_CREATE: Permission.AGENTS_EDIT,
    ChangeKind.AGENT_UPDATE: Permission.AGENTS_EDIT,
    ChangeKind.AGENT_WORKFLOW: Permission.AGENTS_EDIT,
    ChangeKind.HIERARCHY_SAVE: Permission.AGENTS_EDIT,
    ChangeKind.COMPANY_UPDATE: Permission.SETTINGS_EDIT,
    ChangeKind.CONNECTION_CONNECT: Permission.INTEGRATIONS_MANAGE,
    ChangeKind.CONNECTION_DISCONNECT: Permission.INTEGRATIONS_MANAGE,
    ChangeKind.TASK_CREATE: Permission.TASKS_CREATE,
    ChangeKind.TASK_ACT: Permission.TASKS_MANAGE,
    ChangeKind.TASK_AGAIN: Permission.TASKS_MANAGE,
    ChangeKind.NOTE_CREATE: Permission.AGENTS_EDIT,
    ChangeKind.NOTE_UPDATE: Permission.AGENTS_EDIT,
    ChangeKind.NOTE_DECIDE: Permission.AGENTS_EDIT,
}

APPROVAL_WORDS = {
    ApprovalPolicy.ALWAYS: "Asks a person before it changes anything outside Opsdesk",
    ApprovalPolicy.SELECTED: "Asks a person when one of the company's approval rules matches",
    ApprovalPolicy.AUTONOMOUS: "Does not ask a person",
}
STATE_WORDS = {"working": "Working", "paused": "Paused", "off": "Switched off"}
STATUS_WORDS = {
    TaskStatus.QUEUED: "Queued",
    TaskStatus.RUNNING: "Running",
    TaskStatus.WAITING_APPROVAL: "Waiting for approval",
    TaskStatus.PAUSED: "Paused",
    TaskStatus.COMPLETED: "Completed",
    TaskStatus.FAILED: "Failed",
    TaskStatus.REJECTED: "Rejected",
    TaskStatus.CANCELLED: "Cancelled",
}
TASK_TITLE_MAX = 80


@dataclass(frozen=True)
class Draft:
    """A change as it is proposed: what the person reads, and what confirming it will do."""

    kind: ChangeKind
    title: str
    lines: list[dict[str, str]]
    payload: dict[str, Any]
    # What it is about, when that exists already: ("agent", its id).
    target: tuple[str, UUID] | None = None


@dataclass(frozen=True)
class Done:
    # What was done, in a sentence for the card.
    result: str
    target: tuple[str, UUID] | None = None


class NotProposedError(Exception):
    """The change cannot be proposed. ``str()`` is for the model: why, and what to tell the person."""


class StaleChangeError(ConflictError):
    """What the change is about is no longer as it was when the change was proposed."""

    code = "stale-change"

    def __init__(self, what: str) -> None:
        super().__init__(f"{what} changed after this was proposed. Ask the assistant again.")


def line(label: str, before: object, after: object) -> dict[str, str]:
    return {"label": label, "before": str(before), "after": str(after)}


def _short(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else f"{text[: limit - 1]}…"


def _problems(error: ValidationError) -> str:
    found = []
    for problem in error.errors()[:5]:
        where = " ".join(str(part) for part in problem["loc"])
        text = str(problem["msg"]).removeprefix("Value error, ")
        found.append(f"{where}: {text}" if where else text)
    return " ".join(f"{part.rstrip('.')}." for part in found)


# Finding what the assistant names


def _pick[T](rows: Sequence[T], named: str, name_of: Any, what: str) -> T:
    """The one row the model means: its exact name, or the only one whose name holds these words."""
    wanted = named.strip().strip("“”\"'").casefold()
    same = [row for row in rows if name_of(row).casefold() == wanted]
    if len(same) != 1 and wanted:
        same = [row for row in rows if wanted in name_of(row).casefold()]
    if len(same) == 1:
        return same[0]
    have = ", ".join(name_of(row) for row in rows) or "none"
    if same:
        raise NotProposedError(f"Several {what}s match “{named}”. Use the whole name. They are: {have}.")
    raise NotProposedError(f"There is no {what} called “{named}”. The {what}s are: {have}.")


async def _agent(session: AsyncSession, company_id: UUID, named: str) -> Agent:
    return _pick(await AgentRepository(session).list(company_id), named, lambda agent: agent.name, "agent")


async def _apps(session: AsyncSession, company_id: UUID, named: Sequence[str]) -> list[Integration]:
    integrations = await IntegrationRepository(session).list(company_id)
    found: list[Integration] = []
    for name in dict.fromkeys(part.strip() for part in named if part.strip()):
        by_kind = [row for row in integrations if row.kind.value == name.casefold()]
        app = by_kind[0] if by_kind else _pick(integrations, name, lambda row: row.name, "app")
        if app not in found:
            found.append(app)
    return found


async def _note(session: AsyncSession, company_id: UUID, named: str) -> KnowledgeNote:
    rows = (
        await session.scalars(
            sa.select(KnowledgeNote)
            .where(KnowledgeNote.company_id == company_id, KnowledgeNote.status != NoteStatus.REJECTED)
            .order_by(KnowledgeNote.created_at)
        )
    ).all()
    return _pick(rows, named, lambda note: note.title, "note")


def _state(agent: Agent) -> str:
    return "off" if not agent.enabled else "paused" if agent.paused else "working"


# Agents


class StepArg(Args):
    title: str = Field(description="A few words that begin with a verb, such as “Check the invoice against the order”.")
    instruction: str = Field(description="What the agent does at this step, in a sentence or two.")


class AddAgent(Args):
    name: str = Field(description="The agent's name, such as “Accounts Payable Agent”. 2 to 60 characters.")
    department: str = Field(description="One of the company's departments, by its name.")
    job: str = Field(
        description=f"What the agent is for and how it works, written to the agent (“You handle …”). Up to "
        f"{JOB_MAX} characters."
    )
    approval: Literal["always", "selected", "autonomous"] = Field(
        description="How much it may do by itself. “always” unless the person said otherwise."
    )
    apps: list[str] = Field(description="The apps it may use, by kind or name, such as “gmail”. Empty when none.")
    steps: list[StepArg] = Field(description=f"What it does for each task, in order. 1 to {MAX_STEPS} steps.")
    passes_to: str = Field(
        description="The name of an agent the company has that a finished task goes on to. Empty when none."
    )


async def draft_agent(session: AsyncSession, context: CompanyContext, args: AddAgent) -> Draft:
    company_id = context.company_id
    departments = await CompanyRepository(session).list_departments(company_id)
    try:
        department = _pick(departments, args.department, lambda row: row.name, "department")
    except NotProposedError as error:
        raise NotProposedError(f"{error} A new department is added under Settings, Company profile.") from None
    apps = await _apps(session, company_id, args.apps)
    try:
        proposed = ProposedAgent.model_validate(
            {
                "name": args.name,
                "department": department.name,
                "job": args.job,
                "approval": args.approval,
                "connections": list(dict.fromkeys(app.kind.value for app in apps)),
                "steps": [step.model_dump() for step in args.steps],
            }
        )
    except ValidationError as error:
        raise NotProposedError(f"The agent was not proposed. {_problems(error)}") from None
    if await AgentRepository(session).name_taken(company_id, proposed.name):
        raise NotProposedError(f"Another agent is already called {proposed.name}. Choose a different name.")
    passes_to = await _agent(session, company_id, args.passes_to) if args.passes_to.strip() else None
    lines = [
        line("Department", "", department.name),
        line("Job", "", proposed.job),
        line("Steps", "", "\n".join(f"{number}. {step.title}" for number, step in enumerate(proposed.steps, start=1))),
        line("Before it changes something outside", "", APPROVAL_WORDS[proposed.approval]),
    ]
    if apps:
        lines.append(line("Apps", "", ", ".join(app.name for app in apps)))
    if passes_to is not None:
        lines.append(line("Passes finished tasks to", "", passes_to.name))
    return Draft(
        ChangeKind.AGENT_CREATE,
        f"Add the agent {proposed.name}",
        lines,
        {
            "agent": proposed.model_dump(mode="json"),
            "department_id": str(department.id),
            "tools": [str(app.id) for app in apps],
            "passes_to_id": str(passes_to.id) if passes_to else None,
        },
    )


async def _add_agent(session: AsyncSession, context: CompanyContext, payload: dict[str, Any]) -> Done:
    proposed = ProposedAgent.model_validate(payload["agent"])
    settings = await CompanyRepository(session).get_settings(context.company_id)
    assert settings is not None  # created together with the company
    agents = AgentService(session, context)
    taken = await session.scalar(
        sa.select(sa.func.count()).select_from(Agent).where(Agent.company_id == context.company_id)
    )
    change = await agents.create(
        AgentCreate(
            name=proposed.name,
            description=proposed.job,
            department_id=UUID(payload["department_id"]),
            provider=settings.default_provider,
            approval_policy=proposed.approval,
            tools=[UUID(tool) for tool in payload["tools"]],
            icon=icon_for(proposed),
            hue=HUES[(taken or 0) % len(HUES)],
        )
    )
    # An agent that was removed meanwhile is not passed to: the work then ends with this agent's report.
    to = payload.get("passes_to_id")
    hand_to = await AgentRepository(session).get(context.company_id, UUID(to)) if to else None
    await agents.draw(change.agent, graph_of(proposed, hand_to.id if hand_to else None))
    return Done(f"Added {change.agent.name}. It is on the board and takes tasks.", ("agent", change.agent.id))


class ChangeAgent(Args):
    agent: str = Field(description="The agent's name.")
    name: str | None = Field(description="Its new name. null: it keeps its name.")
    job: str | None = Field(
        description="Its whole new job description, written to the agent, as Markdown when it is long, up to "
        f"{JOB_DESCRIPTION_MAX} characters. It replaces the one it has: give all of it, not only what is new. null: "
        "it keeps its description."
    )
    department: str | None = Field(description="The department it moves to, by name. null: it stays.")
    approval: Literal["always", "selected", "autonomous"] | None = Field(
        description="How much it may do by itself: “always” asks a person before every change outside Opsdesk, "
        "“selected” when an approval rule matches, “autonomous” never. null: as it is."
    )
    state: Literal["working", "paused", "off"] | None = Field(
        description="“paused”: it starts no task until it is resumed. “working”: resumed and switched on. “off”: "
        "switched off, it takes no tasks and answers no chat. null: as it is."
    )
    add_apps: list[str] = Field(
        description="Apps it should be able to use from now on, by kind or name. Usually empty."
    )
    remove_apps: list[str] = Field(description="Apps it should no longer use, by kind or name. Usually empty.")


async def draft_agent_change(session: AsyncSession, context: CompanyContext, args: ChangeAgent) -> Draft:
    company_id = context.company_id
    agent = await _agent(session, company_id, args.agent)
    change: dict[str, Any] = {}
    was: dict[str, Any] = {}
    lines: list[dict[str, str]] = []

    if args.name is not None and args.name != agent.name:
        if not 2 <= len(args.name) <= 60:
            raise NotProposedError("An agent's name has 2 to 60 characters.")
        if await AgentRepository(session).name_taken(company_id, args.name, except_id=agent.id):
            raise NotProposedError(f"Another agent is already called {args.name}. Choose a different name.")
        change["name"], was["name"] = args.name, agent.name
        lines.append(line("Name", agent.name, args.name))
    if args.job is not None and args.job != agent.description:
        if not args.job or len(args.job) > JOB_DESCRIPTION_MAX:
            raise NotProposedError(f"A job description has 1 to {JOB_DESCRIPTION_MAX} characters. Shorten it.")
        change["description"], was["description"] = args.job, agent.description
        lines.append(line("Job description", agent.description, args.job))
    if args.department is not None:
        departments = await CompanyRepository(session).list_departments(company_id)
        department = _pick(departments, args.department, lambda row: row.name, "department")
        if department.id != agent.department_id:
            now = next((row.name for row in departments if row.id == agent.department_id), "")
            change["department_id"], was["department_id"] = str(department.id), str(agent.department_id)
            lines.append(line("Department", now, department.name))
    if args.approval is not None and args.approval != agent.approval_policy.value:
        change["approval_policy"], was["approval_policy"] = args.approval, agent.approval_policy.value
        lines.append(
            line(
                "Before it changes something outside",
                APPROVAL_WORDS[agent.approval_policy],
                APPROVAL_WORDS[ApprovalPolicy(args.approval)],
            )
        )
    if args.state is not None and args.state != _state(agent):
        change["state"], was["state"] = args.state, _state(agent)
        lines.append(line("State", STATE_WORDS[_state(agent)], STATE_WORDS[args.state]))
    add = await _apps(session, company_id, args.add_apps)
    remove = await _apps(session, company_id, args.remove_apps)
    has = [tool.id for tool in agent.tools]
    tools = [tool for tool in has if tool not in {app.id for app in remove}]
    tools += [app.id for app in add if app.id not in tools]
    if set(tools) != set(has):
        names = {app.id: app.name for app in [*agent.tools, *add]}
        change["tools"], was["tools"] = sorted(map(str, tools)), sorted(map(str, has))
        lines.append(
            line(
                "Apps",
                ", ".join(names[tool] for tool in has) or "None",
                ", ".join(names[tool] for tool in tools) or "None",
            )
        )
    if not change:
        raise NotProposedError(f"{agent.name} is already like that. Nothing would change.")
    return Draft(
        ChangeKind.AGENT_UPDATE,
        f"Change {agent.name}",
        lines,
        {"agent_id": str(agent.id), "set": change, "was": was},
        ("agent", agent.id),
    )


async def _locked_agent(session: AsyncSession, context: CompanyContext, agent_id: str) -> Agent:
    agent = await AgentRepository(session).lock(context.company_id, UUID(agent_id))
    if agent is None:
        raise ConflictError("This agent no longer exists.")
    return agent


async def _change_agent(session: AsyncSession, context: CompanyContext, payload: dict[str, Any]) -> Done:
    agent = await _locked_agent(session, context, payload["agent_id"])
    change, was = payload["set"], payload["was"]
    now = {
        "name": agent.name,
        "description": agent.description,
        "department_id": str(agent.department_id),
        "approval_policy": agent.approval_policy.value,
        "state": _state(agent),
        "tools": sorted(str(tool.id) for tool in agent.tools),
    }
    if any(now[name] != value for name, value in was.items()):
        raise StaleChangeError(agent.name)
    fields: dict[str, Any] = {name: change[name] for name in ("name", "approval_policy") if name in change}
    if "description" in change:
        # The builder saves an agent's description as its purpose too: the agent is told both.
        fields["description"] = fields["purpose"] = change["description"]
    if "department_id" in change:
        fields["department_id"] = UUID(change["department_id"])
    if "state" in change:
        fields["enabled"], fields["paused"] = change["state"] != "off", change["state"] == "paused"
    if "tools" in change:
        fields["tools"] = [UUID(tool) for tool in change["tools"]]
    changed = await AgentService(session, context).update(agent.id, AgentUpdate(version=agent.version, **fields))
    return Done(f"Changed {changed.agent.name}.", ("agent", agent.id))


class StepChangeArg(Args):
    do: Literal["add", "edit", "remove"] = Field(description="Add a step, change a step's words, or take a step out.")
    step: str = Field(
        description="The step it is about, by its id or its title as read_agent shows them. For “add”: the step "
        "the new one comes after. To add several in a row, put each after the one before, by its title."
    )
    title: str = Field(description="For “add”: the new step's title. For “edit”: its new title, or empty to keep it.")
    instruction: str = Field(
        description="For “add” and “edit”: what the agent does at the step, in a sentence or two. For an "
        "approval step: what the person is asked to approve. Empty to keep it, or when there is nothing to say."
    )
    kind: Literal["work", "approval"] = Field(
        description="For “add”: “work” is a step the agent does, “approval” one where the task waits until a "
        "person says yes. “work” otherwise."
    )


class ChangeSteps(Args):
    agent: str = Field(description="The agent's name.")
    changes: list[StepChangeArg] = Field(description="The changes, in the order they are made. 1 to 12.")


async def _graph(session: AsyncSession, agent: Agent) -> tuple[WorkflowGraph, int | None]:
    """The workflow the agent runs: the saved one and its version, or the one every agent starts with."""
    workflow = await AgentRepository(session).get_active_workflow(agent.company_id, agent.id)
    if workflow is None:
        return WorkflowGraph.model_validate(standard_graph()), None
    return WorkflowGraph.model_validate(workflow.graph), workflow.version


async def draft_steps(session: AsyncSession, context: CompanyContext, args: ChangeSteps) -> Draft:
    agent = await _agent(session, context.company_id, args.agent)
    if not 1 <= len(args.changes) <= 12:
        raise NotProposedError("Name 1 to 12 changes. Propose the rest as a change of its own.")
    graph, version = await _graph(session, agent)
    try:
        after, lines = rework(
            graph, [StepChange(**change.model_dump()) for change in args.changes], lambda: f"step-{uuid4().hex[:8]}"
        )
    except UnworkableError as error:
        raise NotProposedError(str(error)) from None
    agent_ids = {other.id for other in await AgentRepository(session).list(context.company_id)}
    problems = check_graph(after, agent_ids=agent_ids, own_id=agent.id)
    if problems:
        said = " ".join(problem.message for problem in problems[:4])
        raise NotProposedError(f"With these changes the workflow could not be saved. {said}")
    return Draft(
        ChangeKind.AGENT_WORKFLOW,
        f"Change the steps of {agent.name}",
        lines,
        {
            "agent_id": str(agent.id),
            "workflow_version": version,
            "graph": after.model_dump(mode="json", by_alias=True, exclude_none=True),
        },
        ("agent", agent.id),
    )


async def _change_steps(session: AsyncSession, context: CompanyContext, payload: dict[str, Any]) -> Done:
    agent = await _locked_agent(session, context, payload["agent_id"])
    _, version = await _graph(session, agent)
    if version != payload["workflow_version"]:
        raise StaleChangeError(f"{agent.name}'s workflow")
    graph = WorkflowGraph.model_validate(payload["graph"])
    changed = await AgentService(session, context).update(agent.id, AgentUpdate(version=agent.version, workflow=graph))
    return Done(
        f"Saved the new steps of {changed.agent.name}. Tasks that are running keep the steps they began with.",
        ("agent", agent.id),
    )


# The company


# The agent hierarchy

# A company with more agents to create than this describes them to the team designer.
MAX_NEW_IN_CHART = 6


class NewInChartArg(Args):
    name: str = Field(description="Its name, such as “Accounts Lead”. 2 to 60 characters.")
    department: str = Field(description="One of the company's departments, by its name.")
    job: str = Field(
        description="What it answers for, who does what below it and what it checks in their reports, written to "
        f"the agent (“You lead …”). Up to {JOB_MAX} characters."
    )


class PlaceArg(Args):
    agent: str = Field(description="The name of an agent the company has, or of one in new_agents.")
    reports_to: str = Field(description="The name of the lead or manager it reports to. Empty: it reports to nobody.")
    level: Literal["manager", "lead", "agent"] | None = Field(
        description="Its level. null: what its place makes it (who has reports is a lead, who has leads a manager)."
    )


class ArrangeAgents(Args):
    hierarchy: Literal["on", "off"] = Field(
        description="“on” to arrange agents. “off” to switch the hierarchy off: every agent then works alone again, "
        "the chart is kept, and the two lists are empty."
    )
    new_agents: list[NewInChartArg] = Field(
        description=f"Leads or managers that are missing, to be created with the chart. {MAX_NEW_IN_CHART} at most. "
        "Empty when the company's own agents are enough."
    )
    places: list[PlaceArg] = Field(
        description="Every agent whose place should change, and every one of new_agents. Who is not named stays."
    )


def _as_payload(spots: Sequence[Spot]) -> list[dict[str, Any]]:
    return [{"key": spot.key, "level": spot.level.value, "boss": spot.boss} for spot in spots]


async def draft_hierarchy(session: AsyncSession, context: CompanyContext, args: ArrangeAgents) -> Draft:
    company_id = context.company_id
    settings = await CompanyRepository(session).get_settings(company_id)
    assert settings is not None  # created together with the company
    target = ("hierarchy", company_id)
    if args.hierarchy == "off":
        if not settings.hierarchy:
            raise NotProposedError("The agent hierarchy is already switched off.")
        off = line("Agent hierarchy", "Switched on", "Switched off: every agent works alone. The chart is kept.")
        return Draft(ChangeKind.HIERARCHY_SAVE, "Switch off the agent hierarchy", [off], {"on": False}, target)

    before = spots_of(await AgentRepository(session).list(company_id))
    if len(args.new_agents) > MAX_NEW_IN_CHART:
        raise NotProposedError(
            f"One proposal creates {MAX_NEW_IN_CHART} agents at most. Propose fewer, or send the person to the team "
            "designer for a whole new team."
        )
    departments = await CompanyRepository(session).list_departments(company_id)
    new: dict[str, dict[str, str]] = {}
    lines: list[dict[str, str]] = []
    for number, wanted in enumerate(args.new_agents, start=1):
        department = _pick(departments, wanted.department, lambda row: row.name, "department")
        try:
            agent = NewAgentIn(name=wanted.name, department_id=department.id, description=wanted.job)
        except ValidationError as error:
            raise NotProposedError(f"The hierarchy was not proposed. {_problems(error)}") from None
        if not agent.description or len(agent.description) > JOB_MAX:
            raise NotProposedError(f"The job of {agent.name} has 1 to {JOB_MAX} characters.")
        names = [spot.name.casefold() for spot in before] + [one["name"].casefold() for one in new.values()]
        if agent.name.casefold() in names:
            raise NotProposedError(f"Another agent is already called {agent.name}. Choose a different name.")
        new[f"new-{number}"] = agent.model_dump(mode="json")
        lines.append(line(f"New agent: {agent.name} ({department.name})", "", agent.description))

    everyone = [*before, *(Spot(key, agent["name"], new=True) for key, agent in new.items())]
    bosses: dict[str, str | None] = {}
    levels: dict[str, AgentLevel] = {}
    for place in args.places:
        spot = _pick(everyone, place.agent, lambda one: one.name, "agent")
        boss = _pick(everyone, place.reports_to, lambda one: one.name, "agent") if place.reports_to.strip() else None
        bosses[spot.key] = boss.key if boss else None
        if place.level is not None:
            levels[spot.key] = AgentLevel(place.level)
    try:
        after = arrange(everyone, bosses, levels)
    except UnworkableChartError as error:
        raise NotProposedError(str(error)) from None
    if not any(spot.boss for spot in after):
        raise NotProposedError("Nobody would report to anybody. Put at least one agent under a lead or a manager.")
    idle = next((s.name for s in after if s.new and s.boss is None and not any(o.boss == s.key for o in after)), None)
    if idle:
        raise NotProposedError(f"{idle} has no place in the chart. Name it in places, or leave it out.")
    if settings.hierarchy and after == before:
        raise NotProposedError("The hierarchy is already like that. Nothing would change.")
    if not settings.hierarchy:
        lines.append(line("Agent hierarchy", "Switched off", "Switched on: a lead splits its tasks among its agents"))
    # Where there was a chart already, each move by itself: two whole charts are hard to compare.
    if any(spot.boss for spot in before):
        name = {spot.key: spot.name for spot in after}
        bossed = {spot.key: spot.boss for spot in before}
        for spot in after:
            was = bossed.get(spot.key)
            if spot.boss != was:
                now = name[spot.boss] if spot.boss else "Nobody"
                lines.append(line(f"{spot.name} reports to", "" if spot.new else name[was] if was else "Nobody", now))
    lines.append(line("Who reports to whom", "", in_words(after)))
    return Draft(
        ChangeKind.HIERARCHY_SAVE,
        "Change the agent hierarchy" if settings.hierarchy else "Set up the agent hierarchy",
        lines,
        {"on": True, "new": new, "places": _as_payload(after), "was": _as_payload(before)},
        target,
    )


async def _save_hierarchy(session: AsyncSession, context: CompanyContext, payload: dict[str, Any]) -> Done:
    service, target = HierarchyService(session, context), ("hierarchy", context.company_id)
    if not payload["on"]:
        await service.save(False, None)
        return Done("Switched off the agent hierarchy. Every agent works alone.", target)
    agents = {str(agent.id): agent for agent in await AgentRepository(session).lock_all(context.company_id)}
    was = {place["key"]: place for place in payload["was"]}
    if was != {place["key"]: place for place in _as_payload(spots_of(list(agents.values())))}:
        raise StaleChangeError("The agents or who they report to")
    new = payload["new"]
    created = await service.save(
        True,
        [
            PlaceIn(
                key=place["key"],
                level=place["level"],
                manager_key=place["boss"],
                version=agents[place["key"]].version if place["key"] in agents else None,
                new_agent=NewAgentIn.model_validate(new[place["key"]]) if place["key"] in new else None,
            )
            for place in payload["places"]
        ],
    )
    also = f" Created {', '.join(agent.name for agent in created)}." if created else ""
    return Done(f"Saved the agent hierarchy.{also} Give a lead or manager a task to see it work.", target)


class ChangeCompany(Args):
    name: str | None = Field(description="The company's new name. null: it keeps its name.")
    industry: str | None = Field(description="What the company does, such as “Spice wholesale”. null: as it is.")
    location: str | None = Field(description="Where it is, such as “Kochi, Kerala”. null: as it is.")
    timezone: str | None = Field(description="Its time zone as an IANA name, such as “Asia/Kolkata”. null: as it is.")


COMPANY_FIELDS = (("name", "Name"), ("industry", "Industry"), ("location", "Location"), ("timezone", "Time zone"))


async def draft_company(session: AsyncSession, context: CompanyContext, args: ChangeCompany) -> Draft:
    company = await CompanyRepository(session).get(context.company_id)
    assert company is not None  # the chat's company
    change: dict[str, str] = {}
    was: dict[str, str] = {}
    lines = []
    for name, label in COMPANY_FIELDS:
        value, now = getattr(args, name), getattr(company, name)
        if value is None or value == now:
            continue
        change[name], was[name] = value, now
        lines.append(line(label, now, value))
    if not change:
        raise NotProposedError("The company profile already says that. Nothing would change.")
    if "timezone" in change and change["timezone"] not in available_timezones():
        raise NotProposedError('That is not a time zone Opsdesk knows. Use an IANA name, such as "Asia/Kolkata".')
    try:
        CompanyUpdate(version=company.version, **change)
    except ValidationError as error:
        raise NotProposedError(f"The change was not proposed. {_problems(error)}") from None
    return Draft(
        ChangeKind.COMPANY_UPDATE,
        "Change the company profile",
        lines,
        {"set": change, "was": was},
        ("company", company.id),
    )


async def _change_company(session: AsyncSession, context: CompanyContext, payload: dict[str, Any]) -> Done:
    company = await CompanyRepository(session).lock(context.company_id)
    assert company is not None
    if any(getattr(company, name) != value for name, value in payload["was"].items()):
        raise StaleChangeError("The company profile")
    await WorkspaceService(session, context).update_company(CompanyUpdate(version=company.version, **payload["set"]))
    return Done("Changed the company profile.", ("company", company.id))


# Connections


class AppArg(Args):
    app: str = Field(description="The app, by its kind or name, such as “gmail” or “Google Sheets”.")


async def _app(session: AsyncSession, company_id: UUID, named: str) -> Integration:
    apps = await _apps(session, company_id, [named])
    if not apps:
        raise NotProposedError("Name the app.")
    return apps[0]


async def draft_connect(session: AsyncSession, context: CompanyContext, args: AppArg) -> Draft:
    app = await _app(session, context.company_id, args.app)
    if app.kind in BY_COMPUTER:
        raise NotProposedError(
            f"{app.name} comes with the company's office computer, where Opsdesk Connector runs. It is set up "
            "under Settings, Integrations. Tell the person."
        )
    if app.status is IntegrationStatus.CONNECTED:
        raise NotProposedError(f"{app.name} is already connected{f' as {app.account}' if app.account else ''}.")
    now = "Needs attention" if app.status is IntegrationStatus.ATTENTION else "Not connected"
    return Draft(
        ChangeKind.CONNECTION_CONNECT,
        f"Connect {app.name}",
        [line(app.name, now, "Connected, once you have signed in there and allowed Opsdesk")],
        {"integration_id": str(app.id)},
        ("integration", app.id),
    )


async def draft_disconnect(session: AsyncSession, context: CompanyContext, args: AppArg) -> Draft:
    app = await _app(session, context.company_id, args.app)
    if app.kind in BY_COMPUTER:
        raise NotProposedError(
            f"{app.name} comes with the company's office computer. It ends when the computer is removed under "
            "Settings, Integrations. Tell the person."
        )
    if app.status is IntegrationStatus.NOT_CONNECTED:
        raise NotProposedError(f"{app.name} is not connected. There is nothing to disconnect.")
    users = (
        await session.scalars(
            sa.select(Agent.name)
            .join(AgentTool, AgentTool.agent_id == Agent.id)
            .where(Agent.company_id == context.company_id, AgentTool.integration_id == app.id)
            .order_by(Agent.name)
        )
    ).all()
    lines = [line(app.name, f"Connected as {app.account}" if app.account else "Connected", "Not connected")]
    if users:
        lines.append(line("Agents that use it", ", ".join(users), "They say so at their next step that needs it"))
    return Draft(
        ChangeKind.CONNECTION_DISCONNECT,
        f"Disconnect {app.name}",
        lines,
        {"integration_id": str(app.id)},
        ("integration", app.id),
    )


# Tasks


class GiveTask(Args):
    agent: str = Field(description="The agent that should do it, by name.")
    title: str = Field(
        description="What is to be done, in a few words, as it should stand on the board. At most 80 characters."
    )
    description: str = Field(
        description="Everything the task needs so it can be done without this chat: what the person asked for, "
        "with the names, numbers and dates they gave. Add no facts they did not give."
    )
    priority: Priority = Field(description="medium, unless the person said how urgent it is.")
    files: list[str] = Field(
        description="The names of the files from this chat that the task needs, exactly as they are listed. "
        "Empty when the work needs no file."
    )


async def draft_task(
    session: AsyncSession, context: CompanyContext, args: GiveTask, files: Sequence[File] = ()
) -> Draft:
    """``files``: the chat's files that ``args.files`` names, found by the caller."""
    agent = await _agent(session, context.company_id, args.agent)
    if not agent.enabled:
        raise NotProposedError(f"{agent.name} is switched off. It takes no tasks until someone switches it on.")
    title = _short(args.title, TASK_TITLE_MAX)
    if not title:
        raise NotProposedError("Give the task a title.")
    gone = next((file for file in files if file.status is not FileStatus.READY), None)
    if gone is not None:
        raise NotProposedError(f"“{gone.name}” is no longer kept. Ask the person to attach it again, or leave it out.")
    lines = [line("Agent", "", agent.name), line("Task", "", title)]
    if args.description.strip():
        lines.append(line("Details", "", args.description.strip()))
    if args.priority is not Priority.MEDIUM:
        lines.append(line("Priority", "", args.priority.value.capitalize()))
    if files:
        lines.append(line("Files", "", ", ".join(file.name for file in files)))
    if agent.paused:
        lines.append(line("Starts", "", f"When someone resumes {agent.name}: it is paused"))
    return Draft(
        ChangeKind.TASK_CREATE,
        f"Give {agent.name} a task",
        lines,
        {
            "agent_id": str(agent.id),
            "title": title,
            "description": args.description.strip(),
            "priority": args.priority.value,
            "files": [str(file.id) for file in dict.fromkeys(files)],
        },
        ("agent", agent.id),
    )


async def _give_task(session: AsyncSession, context: CompanyContext, payload: dict[str, Any]) -> Done:
    task = await TaskService(session, context).create(
        NewTask(
            title=payload["title"],
            description=payload["description"],
            agent_id=UUID(payload["agent_id"]),
            priority=Priority(payload["priority"]),
            files=[UUID(file) for file in payload["files"]],
            channel="Chat",
        )
    )
    return Done(f"Created task {task.ref}. It is in its agent's queue and starts by itself.", ("task", task.id))


class ChangeTask(Args):
    reference: str = Field(description="The task's reference, such as ACC-7842.")
    action: Literal["pause", "resume", "retry", "cancel", "run_again"] = Field(
        description="pause: a running task stops until it is resumed. resume: a paused task goes on. retry: a "
        "failed task goes on from the step that failed. cancel: an unfinished task ends, and nothing more is "
        "done. run_again: a completed or rejected task is done again from the top."
    )
    note: str = Field(
        description="For run_again: what the person wants done differently this time, in their words. The agent "
        "is told it. Empty otherwise."
    )


AFTER = {
    "pause": TaskStatus.PAUSED,
    "resume": TaskStatus.RUNNING,
    "retry": TaskStatus.RUNNING,
    "cancel": TaskStatus.CANCELLED,
    "run_again": TaskStatus.QUEUED,
}
ACT_WORDS = {"pause": "Pause", "resume": "Resume", "retry": "Retry", "cancel": "Cancel", "run_again": "Run"}


async def draft_task_change(session: AsyncSession, context: CompanyContext, args: ChangeTask) -> Draft:
    task = await session.scalar(
        sa.select(Task).where(
            Task.company_id == context.company_id, sa.func.upper(Task.ref) == args.reference.strip().upper()
        )
    )
    if task is None:
        raise NotProposedError(f"There is no task with the reference {args.reference}.")
    again = args.action == "run_again"
    command = Command.REDO if again else Command(args.action)
    try:
        transition(task.status, command)
    except ConflictError as error:
        raise NotProposedError(f"{error.detail} Tell the person.") from None
    lines = [
        line(f"{task.ref} “{_short(task.title, 100)}”", STATUS_WORDS[task.status], STATUS_WORDS[AFTER[args.action]])
    ]
    note = args.note.strip() if again else ""
    if note:
        lines.append(line("What to do differently", "", note))
    if args.action == "cancel":
        lines.append(line("Cancelling", "", "Cannot be undone. Nothing more is done on this task."))
    return Draft(
        ChangeKind.TASK_AGAIN if again else ChangeKind.TASK_ACT,
        f"{ACT_WORDS[args.action]} task {task.ref}{' again' if again else ''}",
        lines,
        {"task_id": str(task.id), "command": command.value, "note": note},
        ("task", task.id),
    )


async def _act_on_task(session: AsyncSession, context: CompanyContext, payload: dict[str, Any]) -> Done:
    tasks, task_id = TaskService(session, context), UUID(payload["task_id"])
    command = Command(payload["command"])
    if command is Command.REDO:
        task = await tasks.again(task_id, payload.get("note") or None)
        return Done(f"Task {task.ref} is in the queue again.", ("task", task.id))
    task = (await tasks.act(task_id, command)).task
    return Done(f"Task {task.ref} is now {STATUS_WORDS[task.status].lower()}.", ("task", task.id))


# What agents know


class WriteNote(Args):
    title: str = Field(description=f"What the note is about, in a few words. Up to {TITLE_MAX} characters.")
    text: str = Field(
        description=f"What agents should know, as the person said it: a rule, a preference, a fact about the "
        f"company. Up to {TEXT_MAX} characters."
    )
    agent: str = Field(description="The one agent the note is for, by name. Empty: every agent of the company.")


async def draft_note(session: AsyncSession, context: CompanyContext, args: WriteNote) -> Draft:
    agent = await _agent(session, context.company_id, args.agent) if args.agent.strip() else None
    try:
        note = NoteCreate(title=args.title, text=args.text, agent_id=agent.id if agent else None)
    except ValidationError as error:
        raise NotProposedError(f"The note was not proposed. {_problems(error)}") from None
    return Draft(
        ChangeKind.NOTE_CREATE,
        "Add a note to what agents know",
        [line("For", "", agent.name if agent else "Every agent"), line(note.title, "", note.text)],
        {"title": note.title, "text": note.text, "agent_id": str(agent.id) if agent else None},
    )


async def _write_note(session: AsyncSession, context: CompanyContext, payload: dict[str, Any]) -> Done:
    agent_id = UUID(payload["agent_id"]) if payload.get("agent_id") else None
    note = await KnowledgeService(session, context).create(
        NoteCreate(title=payload["title"], text=payload["text"], agent_id=agent_id)
    )
    return Done(f"Added the note “{note.title}”. Agents are given it from now on.", ("note", note.id))


class ChangeNote(Args):
    note: str = Field(description="The note, by its title as list_notes shows it.")
    title: str | None = Field(description="Its new title. null: it keeps its title.")
    text: str | None = Field(description="Its whole new text. It replaces the one it has. null: it keeps its text.")


async def draft_note_change(session: AsyncSession, context: CompanyContext, args: ChangeNote) -> Draft:
    note = await _note(session, context.company_id, args.note)
    change: dict[str, str] = {}
    was: dict[str, str] = {}
    lines = []
    if args.title is not None and args.title != note.title:
        change["title"], was["title"] = args.title, note.title
        lines.append(line("Title", note.title, args.title))
    if args.text is not None and args.text != note.text:
        change["text"], was["text"] = args.text, note.text
        lines.append(line("Text", note.text, args.text))
    if not change:
        raise NotProposedError(f"The note “{note.title}” already says that. Nothing would change.")
    try:
        NoteUpdate(**change)
    except ValidationError as error:
        raise NotProposedError(f"The change was not proposed. {_problems(error)}") from None
    return Draft(
        ChangeKind.NOTE_UPDATE,
        f"Change the note “{_short(note.title, 60)}”",
        lines,
        {"note_id": str(note.id), "set": change, "was": was},
        ("note", note.id),
    )


async def _locked_note(session: AsyncSession, context: CompanyContext, note_id: str) -> KnowledgeNote:
    query = sa.select(KnowledgeNote).where(
        KnowledgeNote.company_id == context.company_id, KnowledgeNote.id == UUID(note_id)
    )
    note = await session.scalar(query.with_for_update())
    if note is None or note.status is NoteStatus.REJECTED:
        raise ConflictError("This note no longer exists.")
    return note


async def _change_note(session: AsyncSession, context: CompanyContext, payload: dict[str, Any]) -> Done:
    note = await _locked_note(session, context, payload["note_id"])
    if any(getattr(note, name) != value for name, value in payload["was"].items()):
        raise StaleChangeError("This note")
    changed = await KnowledgeService(session, context).update(note.id, NoteUpdate(**payload["set"]))
    return Done(f"Changed the note “{changed.title}”.", ("note", note.id))


class DecideNote(Args):
    note: str = Field(description="The note an agent suggested, by its title as list_notes shows it.")
    approve: bool = Field(description="true: agents are given it from now on. false: it is turned down.")


async def draft_note_decision(session: AsyncSession, context: CompanyContext, args: DecideNote) -> Draft:
    note = await _note(session, context.company_id, args.note)
    if note.status is not NoteStatus.SUGGESTED:
        raise NotProposedError(f"The note “{note.title}” is already approved. Only a suggested note is decided.")
    after = "Approved: agents are given it" if args.approve else "Turned down: no agent is given it"
    return Draft(
        ChangeKind.NOTE_DECIDE,
        f"{'Approve' if args.approve else 'Turn down'} the suggested note “{_short(note.title, 60)}”",
        [line(note.title, note.text, after)],
        {"note_id": str(note.id), "approve": args.approve},
        ("note", note.id),
    )


async def _decide_note(session: AsyncSession, context: CompanyContext, payload: dict[str, Any]) -> Done:
    note = await _locked_note(session, context, payload["note_id"])
    title = note.title
    await KnowledgeService(session, context).decide(note.id, approve=payload["approve"])
    if payload["approve"]:
        return Done(f"Approved the note “{title}”. Agents are given it from now on.", ("note", note.id))
    return Done(f"Turned down the note “{title}”.")


# Doing a confirmed change


async def apply(
    session: AsyncSession,
    context: CompanyContext,
    kind: ChangeKind,
    payload: dict[str, Any],
    connections: Connections,
) -> Done:
    """Do the change as ``context.user``. The caller has checked that their role allows it (``NEEDS``).

    Raises what the service behind it raises (an ``AppError`` with a sentence for the person), and then
    nothing was changed.
    """
    if kind is ChangeKind.AGENT_CREATE:
        return await _add_agent(session, context, payload)
    if kind is ChangeKind.AGENT_UPDATE:
        return await _change_agent(session, context, payload)
    if kind is ChangeKind.AGENT_WORKFLOW:
        return await _change_steps(session, context, payload)
    if kind is ChangeKind.HIERARCHY_SAVE:
        return await _save_hierarchy(session, context, payload)
    if kind is ChangeKind.COMPANY_UPDATE:
        return await _change_company(session, context, payload)
    if kind is ChangeKind.CONNECTION_DISCONNECT:
        app = await connections.disconnect(session, context, UUID(payload["integration_id"]))
        return Done(f"Disconnected {app.name}.", ("integration", app.id))
    if kind is ChangeKind.TASK_CREATE:
        return await _give_task(session, context, payload)
    if kind in (ChangeKind.TASK_ACT, ChangeKind.TASK_AGAIN):
        return await _act_on_task(session, context, payload)
    if kind is ChangeKind.NOTE_CREATE:
        return await _write_note(session, context, payload)
    if kind is ChangeKind.NOTE_UPDATE:
        return await _change_note(session, context, payload)
    if kind is ChangeKind.NOTE_DECIDE:
        return await _decide_note(session, context, payload)
    # Connecting is the person's own sign-in at the provider. Nothing here can do it for them.
    raise ConflictError("Use the Connect button: connecting needs your own sign-in at the provider.")
