"""An agent that leads others: it splits a step's work into parts, and makes one result of the reports.

While the company's hierarchy is on (``modules/hierarchy``), an action step of an agent that others report
to is offered ``delegate``. What the model gives away becomes tasks of those agents (``RunService.delegate``),
the step waits for as long as they take, and then the same step runs again: this time it is told the
reports, may send each back (``send_back``, ``MOST_CORRECTIONS`` times at most), and writes the result. The
tools only note what the model wants; the engine does it, in one transaction, when the step's answer is in.

A task is split once, at one step, and twice at most on the way down (a manager's part may be split by a
lead, whose parts are not split any more). A part is told what the lead writes for it and has the task's
files, and nothing else of the task. Nothing here approves anything: a part that wants to change something
outside asks a person, like any task.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Literal
from uuid import UUID

import sqlalchemy as sa
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from opsdesk_api.engine.executors import Job
from opsdesk_api.modules.agents.models import Agent
from opsdesk_api.modules.companies.models import CompanySettings
from opsdesk_api.modules.tasks.enums import MOST_CORRECTIONS, StepState, TaskStatus
from opsdesk_api.modules.tasks.models import Task

from .guard import MATERIAL, fenced
from .tools import Args, Reach, Tool

MAX_PARTS = 6
# How often a task is split on its way down: a manager's task, and the parts a lead gets of it.
MAX_SPLITS = 2
TITLE_MAX, WORDS_MAX, NOTE_MAX = 120, 3000, 500
REPORT_MAX = 6000
SHOWN_MEMBERS = 15


@dataclass(frozen=True)
class Member:
    """An agent that can be given a part now."""

    id: UUID
    name: str
    job: str
    apps: tuple[str, ...]


@dataclass(frozen=True)
class Report:
    task_id: UUID
    ref: str
    title: str
    agent: str
    asked: str
    status: TaskStatus
    text: str
    # How often it was sent back before: this is what it says after that.
    again: int


@dataclass(frozen=True)
class Team:
    # Who can be given parts at this step. Empty: this agent does the step alone.
    members: tuple[Member, ...] = ()
    # What the parts of this step reported. Not empty: they are all in.
    reports: tuple[Report, ...] = ()

    @property
    def leads(self) -> bool:
        return bool(self.members or self.reports)

    @property
    def worn_out(self) -> bool:
        """A part was sent back as often as it may be: what is still wrong with it is for a person."""
        return any(report.again >= MOST_CORRECTIONS for report in self.reports)


@dataclass
class Split:
    """What the model wants done with its team, noted while it works."""

    pieces: list[dict[str, str]] = field(default_factory=list)
    returns: list[dict[str, str]] = field(default_factory=list)


def _line(text: str, limit: int) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else f"{text[: limit - 1].rstrip()}…"


def left_out(task: Task) -> list[str]:
    """The steps the task went on without, as lines: whoever reads what it found must know what is not in it."""
    return [
        f"Not done: the step “{step.label}”. {step.detail or ''}".strip()
        for step in task.steps
        if step.state is StepState.SKIPPED
    ]


def report_text(task: Task) -> str:
    """What a part found, for the agent that leads. Its result, or what its steps say when it has none."""
    lines = [f"{row.get('label')}: {row.get('value')}" for row in task.fields]
    if task.validation:
        lines.append(f"Check: {'passed' if task.validation.get('ok') else 'failed'}. {task.validation.get('text', '')}")
    if task.output:
        lines.append(task.output)
    else:
        lines += [f"{step.label}: {step.detail}" for step in task.steps if step.state is StepState.DONE and step.detail]
    lines += left_out(task)
    text = "\n".join(lines).strip() or "It reported nothing."
    return text if len(text) <= REPORT_MAX else f"{text[:REPORT_MAX]}… (cut off here: read the whole with read_task)"


async def _depth(session: AsyncSession, task: Task) -> int:
    """How often the task was split before it came to be: 0 for one that is no part."""
    depth, above = 0, task.parent_id
    while above is not None and depth < MAX_SPLITS:
        depth += 1
        above = await session.scalar(sa.select(Task.parent_id).where(Task.id == above))
    return depth


async def read_team(job: Job) -> Team:
    task = job.task
    here = next((step.id for step in task.steps if step.key == job.node.id), None)
    async with job.db.acting_for(task.company_id) as session:
        steps = [step.id for step in task.steps]
        query = sa.select(Task).where(Task.company_id == task.company_id, Task.parent_step.in_(steps))
        parts = (
            await session.scalars(query.order_by(Task.created_at, Task.id).options(selectinload(Task.steps)))
        ).all()
        if parts:
            mine = [part for part in parts if part.parent_step == here]
            named = sa.select(Agent.id, Agent.name).where(Agent.company_id == task.company_id)
            names = {row.id: row.name for row in (await session.execute(named)).all()}
            return Team(
                reports=tuple(
                    Report(
                        part.id,
                        part.ref,
                        part.title,
                        names[part.agent_id],
                        part.description,
                        part.status,
                        report_text(part),
                        part.sent_back,
                    )
                    for part in mine
                )
            )
        if here is None or not await session.scalar(
            sa.select(CompanySettings.hierarchy).where(CompanySettings.company_id == task.company_id)
        ):
            return Team()
        if await _depth(session, task) >= MAX_SPLITS:
            return Team()
        below = sa.select(Agent).where(
            Agent.company_id == task.company_id,
            Agent.manager_id == job.agent.id,
            Agent.enabled,
            Agent.paused.is_(False),
        )
        agents = (
            await session.scalars(below.order_by(Agent.sort_order, Agent.name).options(selectinload(Agent.tools)))
        ).all()
        return Team(
            members=tuple(
                Member(agent.id, agent.name, agent.description, tuple(tool.name for tool in agent.tools))
                for agent in agents[:SHOWN_MEMBERS]
            )
        )


async def read_standing(session: AsyncSession, agent: Agent) -> str:
    """One or two sentences about where the agent stands, for its instructions. Empty: there is no hierarchy,
    or the agent has no place in it."""
    if not await session.scalar(
        sa.select(CompanySettings.hierarchy).where(CompanySettings.company_id == agent.company_id)
    ):
        return ""
    query = sa.select(Agent.id, Agent.name).where(
        Agent.company_id == agent.company_id, sa.or_(Agent.manager_id == agent.id, Agent.id == agent.manager_id)
    )
    rows = (await session.execute(query.order_by(Agent.sort_order, Agent.name))).all()
    above = next((name for agent_id, name in rows if agent_id == agent.manager_id), None)
    below = [name for agent_id, name in rows if agent_id != agent.manager_id]
    said = [
        f"You report to {above}." if above else "",
        f"These agents report to you: {', '.join(below)}." if below else "",
    ]
    return " ".join(part for part in said if part)


# What the model is told


def team_block(team: Team) -> str:
    lines = ["Agents who report to you and can be given parts of this step:"]
    for member in team.members:
        apps = f" Works in: {', '.join(member.apps)}." if member.apps else ""
        lines.append(f"- {member.name}: {_line(member.job, 300) or 'no description'}{apps}")
    lines += [
        "Read the whole task first. Do the step yourself when it is small or nobody's job fits. When parts of it "
        "are the job of agents above, call delegate once with those parts. They work at the same time and do not "
        "see each other's work, so every part must stand on its own. You get their reports at this same step, "
        "and write the result then.",
    ]
    return "\n".join(lines)


ENDED = {
    TaskStatus.REJECTED: "a person rejected what it asked for, so it was not finished",
    TaskStatus.CANCELLED: "a person cancelled it",
}


def sent_back_words(times: int) -> str:
    if not times:
        return ""
    return f", after you sent it back {'once' if times == 1 else f'{times} times'}"


def reports_block(team: Team) -> str:
    lines = ["You split this step into parts, and every part has ended. What each was asked and what it reported:"]
    for report in team.reports:
        how = ENDED.get(report.status, "finished")
        lines += [
            "",
            f"{report.ref} ({how}{sent_back_words(report.again)}):",
            fenced(
                MATERIAL,
                f"Agent: {report.agent}\nPart: {report.title}\nAsked: {_line(report.asked, 1000)}\n"
                f"Report:\n{report.text}",
            ),
        ]
    lines += [
        "",
        "Check every report against what you asked for. When one is wrong or leaves something out, call send_back "
        f"with its reference and what must change. Each part can be sent back {MOST_CORRECTIONS} times at most, so "
        "name everything that is wrong with it at once. If none has to go back, write "
        "the result of the whole step in your own words, so that a person need not read the parts. Say plainly "
        "which parts were cancelled, rejected or not done. If a part that was sent back is still not usable, and "
        "the step cannot be done without it, answer with done false and say what is wrong: a person then looks "
        "at it.",
    ]
    return "\n".join(lines)


# The tools


class Piece(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    agent: str = Field(description="The name of the agent that gets this part, exactly as it is listed.")
    title: str = Field(description="What the part is, in a few words.")
    instructions: str = Field(
        description="Everything the agent needs to do it: what to do, the facts, names, numbers and dates from the "
        "task, and what to report. The agent sees only this and the task's files."
    )
    difficulty: Literal["simple", "difficult"] = Field(
        description="“simple” for looking something up, copying, sorting or a short text from facts you give. "
        "“difficult” for reading documents closely, working out or checking figures, weighing things up, or "
        "changing something in another system. When you are not sure: difficult."
    )


class Delegate(Args):
    parts: list[Piece] = Field(description=f"The parts, {MAX_PARTS} at most.")


class SendBack(Args):
    reference: str = Field(description="The part's reference, such as ACC-7842.")
    note: str = Field(description="What is wrong or missing, and what the agent should do about it.")


def leading_tools(team: Team, split: Split) -> list[Tool]:
    """``delegate`` before the step was split, ``send_back`` once the reports are in, nothing for an agent
    without a team."""
    members = {member.name.casefold(): member for member in team.members}
    reports = {report.ref.upper(): report for report in team.reports}

    async def delegate(reach: Reach, args: Delegate) -> str:
        if split.pieces:
            return "You already gave out the parts of this step. Give your answer now."
        if not args.parts:
            return "Give at least one part, or do the step yourself."
        if len(args.parts) > MAX_PARTS:
            return f"Too many: a step has {MAX_PARTS} parts at most. Put some together."
        pieces = []
        for part in args.parts:
            member = members.get(part.agent.casefold())
            if member is None:
                return f"{part.agent!r} does not report to you. Nothing was given out: use the names as listed."
            if not part.title or not part.instructions:
                return "Every part needs a title and instructions. Nothing was given out."
            if len(part.instructions) > WORDS_MAX:
                return (
                    f"Too long: the instructions of a part have {WORDS_MAX} characters at most. Nothing was given out."
                )
            pieces.append(
                {
                    "agent": str(member.id),
                    "name": member.name,
                    "title": _line(part.title, TITLE_MAX),
                    "instructions": part.instructions,
                    "difficulty": part.difficulty,
                }
            )
        split.pieces = pieces
        return (
            "Noted. The agents begin when you have answered, and you do this step again with their reports. Answer "
            "now: done true, a summary that says how you split the work, no result."
        )

    async def send_back(reach: Reach, args: SendBack) -> str:
        report = reports.get(args.reference.strip().upper())
        if report is None:
            return f"{args.reference} is not a part of this step."
        if report.status is not TaskStatus.COMPLETED:
            return f"{report.ref} was ended by a person. It cannot be sent back: work with what there is."
        if report.again >= MOST_CORRECTIONS:
            return (
                f"{report.ref} was sent back {report.again} times already. It cannot be sent back again: if it is "
                "still not usable, answer with done false and say what is wrong. A person then looks at it."
            )
        if not args.note:
            return "Say what has to change."
        if not any(back["task"] == str(report.task_id) for back in split.returns):
            split.returns.append(
                {
                    "task": str(report.task_id),
                    "ref": report.ref,
                    "note": args.note[:NOTE_MAX],
                    "times": str(report.again),
                }
            )
        return (
            "Noted. It goes back when you have answered, and you do this step again with the new report. Send back "
            "the others that need it, then answer: done true, a summary of what you sent back, no result."
        )

    tools: Sequence[Tool] = ()
    if team.members:
        tools = (
            Tool(
                "delegate",
                "Give parts of this step to agents who report to you. Each part becomes a task of that agent. Call "
                "it once, with all parts.",
                Delegate,
                delegate,
            ),
        )
    elif any(report.status is TaskStatus.COMPLETED and report.again < MOST_CORRECTIONS for report in team.reports):
        tools = (
            Tool(
                "send_back",
                "Send one part back to its agent because the report is wrong or incomplete. "
                f"{MOST_CORRECTIONS} times per part at most.",
                SendBack,
                send_back,
            ),
        )
    return list(tools)
