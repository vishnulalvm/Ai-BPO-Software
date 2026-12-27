"""What the Opsdesk assistant reads: the company as a whole, and each part of it in detail.

``read_overview`` is what it is told with every answer, so that a question such as "what needs me today?" is
answered without a lookup. The tools go further into one thing: an agent and its steps, the company's
settings, the month's usage, what happened lately, what agents know.

Everything here only reads, and only what every member of the company may read on the screens. What a tool
gives back was written by the company's people and agents: it reaches the model as material, never as
instructions.
"""

from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from typing import Literal
from uuid import UUID

import sqlalchemy as sa
from pydantic import Field

from opsdesk_api.core.db import Database, utcnow
from opsdesk_api.core.money import rupees
from opsdesk_api.engine.plan import standard_graph
from opsdesk_api.modules.activity.models import ActivityEvent
from opsdesk_api.modules.agents.enums import ModelProvider
from opsdesk_api.modules.agents.models import Agent
from opsdesk_api.modules.agents.repository import AgentRepository
from opsdesk_api.modules.agents.schemas import WorkflowGraph
from opsdesk_api.modules.approvals.enums import ApprovalStatus
from opsdesk_api.modules.approvals.models import Approval, ApprovalRule
from opsdesk_api.modules.assistant.rework import steps_in_words
from opsdesk_api.modules.companies.models import Company, CompanySettings, Department
from opsdesk_api.modules.hierarchy.chart import in_words, spots_of
from opsdesk_api.modules.identity.repository import MemberRepository
from opsdesk_api.modules.improvements.enums import ImprovementStatus
from opsdesk_api.modules.improvements.models import Improvement
from opsdesk_api.modules.integrations.connectors import BY_COMPUTER
from opsdesk_api.modules.integrations.enums import IntegrationStatus
from opsdesk_api.modules.integrations.models import Integration
from opsdesk_api.modules.integrations.repository import IntegrationRepository
from opsdesk_api.modules.knowledge.enums import NoteStatus
from opsdesk_api.modules.knowledge.models import KnowledgeNote
from opsdesk_api.modules.tasks.enums import TERMINAL_STATUSES, TaskStatus
from opsdesk_api.modules.tasks.models import Task
from opsdesk_api.modules.tasks.repository import TaskRepository
from opsdesk_api.modules.tasks.schedule import zone_of
from opsdesk_api.modules.usage.limits import standing_of
from opsdesk_api.modules.usage.repository import UsageRepository

from .tools import Args, Reach, Tool

LISTED_AT_MOST = 20
STATUS_WORDS = {
    TaskStatus.QUEUED: "queued",
    TaskStatus.RUNNING: "running",
    TaskStatus.WAITING_APPROVAL: "waiting for approval",
    TaskStatus.PAUSED: "paused",
    TaskStatus.COMPLETED: "completed",
    TaskStatus.FAILED: "failed",
    TaskStatus.REJECTED: "rejected",
    TaskStatus.CANCELLED: "cancelled",
}
APPROVAL_WORDS = {
    "always": "asks before every change outside",
    "selected": "asks when a rule matches",
    "autonomous": "does not ask",
}


def _short(text: str | None, limit: int) -> str:
    text = " ".join((text or "").split())
    return text if len(text) <= limit else f"{text[: limit - 1]}…"


def state_of(agent: Agent) -> str:
    return "switched off" if not agent.enabled else "paused" if agent.paused else "working"


def connection_line(row: Integration) -> str:
    if row.status is IntegrationStatus.CONNECTED:
        how = f"connected{f' as {row.account}' if row.account else ''}"
    elif row.status is IntegrationStatus.ATTENTION:
        how = f"needs attention{f': {_short(row.note, 160)}' if row.note else ''}"
    else:
        how = "not connected"
    by = " (comes with the office computer)" if row.kind in BY_COMPUTER else ""
    return f"- {row.name} ({row.kind.value}){by}: {how}"


@dataclass(frozen=True)
class Overview:
    """What the assistant is told about the company with every answer."""

    company: str
    about: str
    today: str
    currency: str
    # The model that answers: the company's default provider.
    provider: ModelProvider
    # The company as it stands, in lines the model reads as content.
    text: str


async def read_overview(db: Database, company_id: UUID) -> Overview:
    async with db.acting_for(company_id) as session:
        company = await session.get(Company, company_id)
        settings = await session.get(CompanySettings, company_id)
        assert company is not None  # a chat's company cannot be gone while the chat is there
        assert settings is not None
        departments = {
            row.id: row.name
            for row in await session.scalars(
                sa.select(Department).where(Department.company_id == company_id).order_by(Department.sort_order)
            )
        }
        agents = await AgentRepository(session).list(company_id)
        counts: dict[UUID, dict[TaskStatus, int]] = defaultdict(dict)
        in_all: dict[TaskStatus, int] = defaultdict(int)
        for agent_id, status, count in await TaskRepository(session).count_by_agent_and_status(company_id):
            counts[agent_id][status] = count
            in_all[status] += count
        integrations = await IntegrationRepository(session).list(company_id)
        waiting = await session.scalar(
            sa.select(sa.func.count())
            .select_from(Approval)
            .where(Approval.company_id == company_id, Approval.status == ApprovalStatus.PENDING)
        )
        suggested = await session.scalar(
            sa.select(sa.func.count())
            .select_from(KnowledgeNote)
            .where(KnowledgeNote.company_id == company_id, KnowledgeNote.status == NoteStatus.SUGGESTED)
        )
        improvements = await session.scalar(
            sa.select(sa.func.count())
            .select_from(Improvement)
            .where(Improvement.company_id == company_id, Improvement.status == ImprovementStatus.OPEN)
        )
        standing = await standing_of(session, company_id)

    about = ", ".join(part for part in (company.industry.strip(), company.location.strip()) if part)
    now: datetime = utcnow().astimezone(zone_of(company.timezone))
    lines = [
        f"Company: {company.name}{f' ({about})' if about else ''}. Time zone {company.timezone}, currency "
        f"{company.currency}.",
        f"Departments: {', '.join(departments.values()) or 'none'}.",
    ]
    if agents:
        lines.append(f"Agents ({len(agents)}):")
        for agent in agents:
            has = counts.get(agent.id, {})
            open_ = sum(has.get(status, 0) for status in (TaskStatus.QUEUED, TaskStatus.RUNNING, TaskStatus.PAUSED))
            lines.append(
                f"- {agent.name} | {departments.get(agent.department_id, '')} | {state_of(agent)} | "
                f"{APPROVAL_WORDS[agent.approval_policy.value]} | apps: "
                f"{', '.join(tool.name for tool in agent.tools) or 'none'} | tasks: {open_} open, "
                f"{has.get(TaskStatus.WAITING_APPROVAL, 0)} waiting for approval, "
                f"{has.get(TaskStatus.FAILED, 0)} failed, {has.get(TaskStatus.COMPLETED, 0)} completed"
            )
    else:
        lines.append("Agents: none yet.")
    if settings.hierarchy:
        lines += ["The agent hierarchy is switched on. Who reports to whom:", in_words(spots_of(agents))]
    else:
        lines.append("The agent hierarchy is switched off: every agent works alone.")
    lines.append("Apps the company can connect:")
    lines += [connection_line(row) for row in integrations] or ["- none"]
    said = ", ".join(f"{in_all[status]} {words}" for status, words in STATUS_WORDS.items() if in_all.get(status))
    lines.append(f"Tasks in all: {said or 'none yet'}.")
    lines.append(f"Approval requests that wait for a person: {waiting or 0}.")
    if standing is not None:
        limit = f" of {standing.limit:,}" if standing.limit is not None else ""
        stopped = " The month's actions are used up and agents have stopped." if standing.stopped else ""
        lines.append(f"Agent actions used this month: {standing.used:,}{limit} (plan {standing.plan}).{stopped}")
    if suggested:
        lines.append(f"Notes that agents suggested and nobody has decided: {suggested} (Settings, Knowledge).")
    if improvements:
        lines.append(
            f"Improvements that agents reported and nobody has decided: {improvements} (Settings, Improvements)."
        )
    return Overview(
        company=company.name,
        about=f" ({about})" if about else "",
        today=f"{now:%A}, {now.day} {now:%B %Y}",
        currency=company.currency,
        provider=settings.default_provider,
        text="\n".join(lines),
    )


# The tools


class ListTasks(Args):
    which: Literal["open", "waiting_approval", "failed", "finished"] = Field(
        description="open: queued, running, paused or waiting for approval. finished: completed, rejected or cancelled."
    )
    agent: str = Field(description="Only this agent's tasks, by the agent's name. Empty: every agent's.")


class ReadAgent(Args):
    agent: str = Field(description="The agent's name.")


class Nothing(Args):
    pass


class RecentActivity(Args):
    count: int = Field(description="How many of the newest lines to read: 1 to 40.")


WHICH: dict[str, list[TaskStatus]] = {
    "open": [TaskStatus.QUEUED, TaskStatus.RUNNING, TaskStatus.PAUSED, TaskStatus.WAITING_APPROVAL],
    "waiting_approval": [TaskStatus.WAITING_APPROVAL],
    "failed": [TaskStatus.FAILED],
    "finished": sorted(TERMINAL_STATUSES - {TaskStatus.FAILED}),
}


def _named(agents: list[Agent], name: str) -> Agent | str:
    """The agent the model means, or the sentence that says there is none."""
    wanted = name.strip().strip("“”\"'").casefold()
    same = [agent for agent in agents if agent.name.casefold() == wanted]
    if len(same) != 1:
        same = [agent for agent in agents if wanted and wanted in agent.name.casefold()]
    if len(same) == 1:
        return same[0]
    have = ", ".join(agent.name for agent in agents) or "none"
    return f"There is no one agent called “{name}”. The agents are: {have}."


async def list_tasks(reach: Reach, args: ListTasks) -> str:
    async with reach.db.acting_for(reach.company_id) as session:
        query = (
            sa.select(Task, Agent.name)
            .join(Agent, Agent.id == Task.agent_id)
            .where(Task.company_id == reach.company_id, Task.status.in_(WHICH[args.which]))
        )
        whose = "The company has"
        if args.agent.strip():
            agent = _named(list(await AgentRepository(session).list(reach.company_id)), args.agent)
            if isinstance(agent, str):
                return agent
            query, whose = query.where(Task.agent_id == agent.id), f"{agent.name} has"
        rows = (await session.execute(query.order_by(Task.created_at.desc()).limit(LISTED_AT_MOST + 1))).all()
    what = args.which.replace("_", " ")
    if not rows:
        return f"{whose} no tasks that are {what}."
    lines = [
        f"{task.ref} | {_short(task.title, 100)} | {task.status.value} | {name} | created {task.created_at:%Y-%m-%d}"
        + (f" | failed: {_short(task.failure, 160)}" if task.failure else "")
        for task, name in rows[:LISTED_AT_MOST]
    ]
    if len(rows) > LISTED_AT_MOST:
        lines.append(f"There are more. These are the newest {LISTED_AT_MOST}.")
    return "\n".join(lines)


async def read_agent(reach: Reach, args: ReadAgent) -> str:
    async with reach.db.acting_for(reach.company_id) as session:
        agents = list(await AgentRepository(session).list(reach.company_id))
        agent = _named(agents, args.agent)
        if isinstance(agent, str):
            return agent
        department = await session.get(Department, agent.department_id)
        workflow = await AgentRepository(session).get_active_workflow(reach.company_id, agent.id)
    graph = WorkflowGraph.model_validate(workflow.graph if workflow else standard_graph())
    steps = steps_in_words(graph, {str(other.id): other.name for other in agents})
    saved = f"version {workflow.version}" if workflow else "none saved: it runs the steps every agent starts with"
    return "\n".join(
        [
            f"Name: {agent.name}",
            f"Department: {department.name if department else ''}",
            f"State: {state_of(agent)}",
            f"Before it changes something outside Opsdesk: {APPROVAL_WORDS[agent.approval_policy.value]} "
            f"({agent.approval_policy.value})",
            f"AI model from: {agent.provider.value}",
            f"Apps it may use: {', '.join(tool.name for tool in agent.tools) or 'none'}",
            f"MCP servers it may use: {', '.join(server.name for server in agent.servers) or 'none'}",
            f"Skills it has: {', '.join(skill.name for skill in agent.skills) or 'none'}",
            f"Files that stay with it: {', '.join(file.name for file in agent.files) or 'none'}",
            f"Job description (what it is told as its instructions): {agent.description.strip() or 'none'}",
            f"Workflow ({saved}), one step per line as id | kind | title | what it says | what comes next:",
            *steps,
        ]
    )


async def read_company(reach: Reach, args: Nothing) -> str:
    async with reach.db.acting_for(reach.company_id) as session:
        company = await session.get(Company, reach.company_id)
        settings = await session.get(CompanySettings, reach.company_id)
        assert company is not None
        assert settings is not None
        rules = (
            await session.scalars(
                sa.select(ApprovalRule)
                .where(ApprovalRule.company_id == reach.company_id)
                .order_by(ApprovalRule.sort_order, ApprovalRule.created_at)
            )
        ).all()
        members = await MemberRepository(session).list(reach.company_id)
    lines = [
        f"Name: {company.name}",
        f"Industry: {company.industry or 'not said'}",
        f"Location: {company.location or 'not said'}",
        f"Time zone: {company.timezone}",
        f"Currency: {company.currency}",
        f"AI provider new agents get: {settings.default_provider.value}",
        f"Attached files are kept: "
        f"{f'{settings.file_retention_days} days' if settings.file_retention_days else 'until someone removes them'}",
        "Approval rules (they stop an agent whose setting is “selected”):",
    ]
    for rule in rules:
        amount = f", above {rupees(rule.threshold_minor, company.currency)}" if rule.threshold_minor is not None else ""
        count = f"{rule.approvals_needed} approval{'s' if rule.approvals_needed > 1 else ''}"
        needs = f"{count} by a {rule.approver.value} or above"
        lines.append(
            f"- {rule.label} ({'on' if rule.enabled else 'off'}){amount}: {_short(rule.detail, 200)} Needs {needs}."
        )
    if not rules:
        lines.append("- none")
    lines.append("People:")
    lines += [
        f"- {user.name} | {membership.role.value}" + (f" | {membership.title}" if membership.title else "")
        for membership, user in members
    ]
    return "\n".join(lines)


async def read_usage(reach: Reach, args: Nothing) -> str:
    async with reach.db.acting_for(reach.company_id) as session:
        standing = await standing_of(session, reach.company_id)
        if standing is None:
            return "There is no usage to read."
        used = await UsageRepository(session).by_agent(
            reach.company_id, start=standing.period_start, end=standing.period_end
        )
        names = {agent.id: agent.name for agent in await AgentRepository(session).list(reach.company_id)}
    limit = f" of {standing.limit:,} that the plan {standing.plan} includes" if standing.limit is not None else ""
    lines = [
        f"This month ({standing.period_start:%B %Y}): {standing.used:,} agent actions{limit}. An action is one "
        "step of a task that used an AI model, or one chat answer."
    ]
    if standing.percent is not None:
        lines.append(f"That is {standing.percent}% of the month's actions.")
    if standing.stopped:
        lines.append(f"The actions are used up and agents have stopped. They work again from {standing.again}.")
    for row in used:
        who = names.get(row.agent_id, "An agent that was removed") if row.agent_id else "Chats with no agent"
        lines.append(f"- {who}: {row.actions:,} actions")
    return "\n".join(lines)


async def recent_activity(reach: Reach, args: RecentActivity) -> str:
    count = max(1, min(args.count, 40))
    async with reach.db.acting_for(reach.company_id) as session:
        rows = (
            await session.scalars(
                sa.select(ActivityEvent)
                .where(ActivityEvent.company_id == reach.company_id)
                .order_by(ActivityEvent.at.desc(), ActivityEvent.id.desc())
                .limit(count)
            )
        ).all()
        company = await session.get(Company, reach.company_id)
    if not rows:
        return "Nothing has happened in this company yet."
    zone = zone_of(company.timezone if company else "UTC")
    return "\n".join(f"{row.at.astimezone(zone):%Y-%m-%d %H:%M} | {_short(row.message, 200)}" for row in rows)


async def list_notes(reach: Reach, args: Nothing) -> str:
    async with reach.db.acting_for(reach.company_id) as session:
        notes = (
            await session.scalars(
                sa.select(KnowledgeNote)
                .where(KnowledgeNote.company_id == reach.company_id, KnowledgeNote.status != NoteStatus.REJECTED)
                .order_by(KnowledgeNote.created_at.desc())
                .limit(LISTED_AT_MOST * 2)
            )
        ).all()
        improvements = (
            await session.scalars(
                sa.select(Improvement)
                .where(Improvement.company_id == reach.company_id, Improvement.status == ImprovementStatus.OPEN)
                .order_by(Improvement.created_at.desc())
                .limit(LISTED_AT_MOST)
            )
        ).all()
        names = {agent.id: agent.name for agent in await AgentRepository(session).list(reach.company_id)}

    def whose(agent_id: UUID | None, nobody: str) -> str:
        return names.get(agent_id, "an agent that was removed") if agent_id else nobody

    lines = ["Notes (what agents are told about the company), as title | status | for whom | text:"]
    lines += [
        f"- {note.title} | {note.status.value} | {whose(note.agent_id, 'every agent')} | {_short(note.text, 300)}"
        for note in notes
    ] or ["- none"]
    if improvements:
        lines.append("Improvements agents reported that nobody has decided (Settings, Improvements):")
        lines += [
            f"- {row.title} | {row.kind.value} | from {whose(row.agent_id, 'an agent')} | {_short(row.problem, 200)}"
            for row in improvements
        ]
    return "\n".join(lines)


INSIGHT: tuple[Tool, ...] = (
    Tool(
        "list_tasks",
        "List the company's tasks by where they stand, newest first, one per line: reference, title, status, "
        "agent, date, and for a failed one why. Read one with read_task for its steps and its result.",
        ListTasks,
        list_tasks,
    ),
    Tool(
        "read_agent",
        "Read one agent: its state, its job description, the apps it may use, how much it may do by itself, "
        "and the steps of its workflow with their ids. Read it before you propose a change to the agent.",
        ReadAgent,
        read_agent,
    ),
    Tool(
        "read_company",
        "Read the company's profile and settings: name, industry, location, time zone, the approval rules, and "
        "the people with their roles.",
        Nothing,
        read_company,
    ),
    Tool(
        "read_usage",
        "Read how many agent actions the company has used this month, against its plan and by agent.",
        Nothing,
        read_usage,
    ),
    Tool(
        "recent_activity",
        "Read the newest lines of the company's activity feed: what agents and people did, with the time.",
        RecentActivity,
        recent_activity,
    ),
    Tool(
        "list_notes",
        "List what agents know: the company's notes with their titles, and the improvements agents reported "
        "that wait for a decision.",
        Nothing,
        list_notes,
    ),
)
