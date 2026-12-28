"""An agent that leads others: it splits work into parts, and makes one result of the reports.

While the company's hierarchy is on (``modules/hierarchy``), an action step of an agent that others report
to is offered ``delegate``. What the model gives away becomes tasks of those agents (``RunService.delegate``),
the step waits for as long as they take, and then the same step runs again: this time it is told the
reports, and may send each back (``send_back``, ``MOST_CORRECTIONS`` times at most), give out more parts, or
write the result. The tools only note what the model wants; the engine does it, in one transaction, when the
step's answer is in.

Parts work at the same time, unless one builds on another (``Piece.after``, ``task_waits``): it then starts
when that one has reported, with its report and its files, and is done again when that one is corrected. So a
lead plans what it can foresee, sees what comes of it, and decides what follows.

A task gets ``MOST_PARTS`` parts at most each time it is done from the top, and is split twice at most on the
way down (a manager's part may be split by a lead, whose parts are not split any more). A part is told what the
lead writes for it, has the task's files and what it builds on, and nothing else of the task. Nothing here
approves anything: a part that wants to change something outside asks a person, like any task.
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import Any, Literal
from uuid import UUID

import sqlalchemy as sa
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from opsdesk_api.engine.executors import Job
from opsdesk_api.modules.agents.models import Agent
from opsdesk_api.modules.companies.models import CompanySettings
from opsdesk_api.modules.tasks.enums import MOST_CORRECTIONS, REPORTED_STATUSES, StepState, TaskStatus
from opsdesk_api.modules.tasks.models import Task, TaskWait

from .guard import MATERIAL, fenced
from .tools import Args, Reach, Tool

# How many parts a lead gives out at once, and in all while a task is done once from the top.
MAX_PARTS = 6
MOST_PARTS = 12
# How often a task is split on its way down: a manager's task, and the parts a lead gets of it.
MAX_SPLITS = 2
TITLE_MAX, WORDS_MAX, NOTE_MAX = 120, 3000, 500
REPORT_MAX = 6000
# A report the lead read at an earlier step already: enough to judge by, and ``read_task`` has the whole.
AGAIN_MAX = 2000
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
    # The parts it builds on, by their references.
    after: tuple[str, ...] = ()


@dataclass(frozen=True)
class Team:
    # Who can be given parts at this step. Empty: this agent does what is left alone.
    members: tuple[Member, ...] = ()
    # What the parts given out so far reported, at this step or at an earlier one. At the step they are all in.
    reports: tuple[Report, ...] = ()
    # How many more parts the task can get.
    room: int = MOST_PARTS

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

    # Each with its ``agent``, ``name``, ``title``, ``instructions`` and ``difficulty``, and what it builds on:
    # ``with``, the places of others in this list, and ``after``, the ids of parts that were given out before.
    pieces: list[dict[str, Any]] = field(default_factory=list)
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


def report_text(task: Task, limit: int = REPORT_MAX) -> str:
    """What a part found, for the agent that leads or builds on it. Its result, or what its steps say when it has
    none."""
    lines = [f"{row.get('label')}: {row.get('value')}" for row in task.fields]
    if task.validation:
        lines.append(f"Check: {'passed' if task.validation.get('ok') else 'failed'}. {task.validation.get('text', '')}")
    if task.output:
        lines.append(task.output)
    else:
        lines += [f"{step.label}: {step.detail}" for step in task.steps if step.state is StepState.DONE and step.detail]
    lines += left_out(task)
    text = "\n".join(lines).strip() or "It reported nothing."
    return text if len(text) <= limit else f"{text[:limit]}… (cut off here: read the whole with read_task)"


async def read_ground(session: AsyncSession, task: Task) -> tuple[Report, ...]:
    """What the parts that this one builds on reported."""
    if not task.waits:
        return ()
    query = sa.select(Task, Agent.name).join(Agent, Agent.id == Task.agent_id).join(TaskWait, TaskWait.on_id == Task.id)
    query = query.where(Task.company_id == task.company_id, TaskWait.task_id == task.id)
    rows = await session.execute(query.order_by(Task.created_at, Task.id).options(selectinload(Task.steps)))
    return tuple(
        Report(part.id, part.ref, part.title, name, part.description, part.status, report_text(part), part.sent_back)
        for part, name in rows.all()
    )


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
        query = query.order_by(Task.created_at, Task.id).options(selectinload(Task.steps), selectinload(Task.waits))
        parts = (await session.scalars(query)).all()
        reports: tuple[Report, ...] = ()
        if parts:
            named = sa.select(Agent.id, Agent.name).where(Agent.company_id == task.company_id)
            names = {row.id: row.name for row in (await session.execute(named)).all()}
            refs = {part.id: part.ref for part in parts}
            reports = tuple(
                Report(
                    part.id,
                    part.ref,
                    part.title,
                    names[part.agent_id],
                    part.description,
                    part.status,
                    report_text(part, REPORT_MAX if part.parent_step == here else AGAIN_MAX),
                    part.sent_back,
                    tuple(refs[on] for on in part.after if on in refs),
                )
                for part in parts
            )
        room = max(MOST_PARTS - len(parts), 0)
        on = await session.scalar(
            sa.select(CompanySettings.hierarchy).where(CompanySettings.company_id == task.company_id)
        )
        if here is None or not on or not room or await _depth(session, task) >= MAX_SPLITS:
            return Team(reports=reports, room=room)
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
            ),
            reports=reports,
            room=room,
        )


async def read_standing(session: AsyncSession, agent: Agent) -> tuple[str, bool]:
    """One or two sentences about where the agent stands, for its instructions, and whether it leads others.
    Empty: there is no hierarchy, or the agent has no place in it."""
    if not await session.scalar(
        sa.select(CompanySettings.hierarchy).where(CompanySettings.company_id == agent.company_id)
    ):
        return "", False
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
    return " ".join(part for part in said if part), bool(below)


# What the model is told

# For an agent that leads others, in a chat. Its team works in tasks only.
LEADS_IN_CHAT = (
    "Your team\n"
    "The agents who report to you work in tasks only, never in this chat. When the person asks for your team or names "
    "one of its agents, or when the work is the job of several of them, create a task for it: also when you could do "
    "it here yourself, and also when it ends in a file. Put into the task everything the person wrote that the work "
    "needs, every number, name, date and instruction. When it runs you split it among them, decide who goes first and "
    "who waits, check what they report and give the person one result. Never do their work here in their place."
)


def _members(team: Team) -> list[str]:
    lines = ["Agents who report to you and can be given parts of this task:"]
    for member in team.members:
        apps = f" Works in: {', '.join(member.apps)}." if member.apps else ""
        lines.append(f"- {member.name}: {_line(member.job, 300) or 'no description'}{apps}")
    return lines


IN_ORDER = (
    "Parts work at the same time and do not see each other's work, unless you name in a part's after what it builds "
    "on: a build waits for its design, a test for what it tests. It then starts by itself when that is done, gets its "
    "report and files, and is done again when that is corrected later."
)


def team_block(team: Team) -> str:
    return "\n".join(
        [
            *_members(team),
            "Read the whole task first. When it asks for your team, or for some of these agents by name, give them "
            "their parts, however small these are. Else do the step yourself when it is small or nobody's job fits, "
            "and when parts of it are the job of agents above, call delegate once with those parts.",
            IN_ORDER,
            "Give out only what you can already describe well. When what comes next depends on how something turns "
            "out, leave it for later: you get the reports at this same step, and can then give out more, send work "
            "back or write the result.",
        ]
    )


ENDED = {
    TaskStatus.REJECTED: "a person rejected what it asked for, so it was not finished",
    TaskStatus.CANCELLED: "a person cancelled it",
}


def sent_back_words(times: int) -> str:
    if not times:
        return ""
    return f", after you sent it back {'once' if times == 1 else f'{times} times'}"


def _ended(report: Report) -> str:
    if report.status in REPORTED_STATUSES:
        return ENDED.get(report.status, "finished")
    return "a person asked for it again, and it is not done yet: this is how it stands"


def reports_block(team: Team) -> str:
    lines = ["You split this task into parts. What each was asked and what it reported:"]
    for report in team.reports:
        after = f", builds on {', '.join(report.after)}" if report.after else ""
        lines += [
            "",
            f"{report.ref} ({_ended(report)}{sent_back_words(report.again)}{after}):",
            fenced(
                MATERIAL,
                f"Agent: {report.agent}\nPart: {report.title}\nAsked: {_line(report.asked, 1000)}\n"
                f"Report:\n{report.text}",
            ),
        ]
    lines += [
        "",
        "Check every report against what you asked for, and against the others. When one is wrong or leaves something "
        f"out, call send_back with its reference and what must change. Each part can be sent back {MOST_CORRECTIONS} "
        "times at most, so name everything that is wrong with it at once. When a report finds a fault in the work of "
        "another part, as a test does, send back the part that has the fault, not the one that found it. What builds "
        "on a part that goes back is done again after it by itself: do not send that back too.",
    ]
    if team.members:
        lines += [
            "",
            *_members(team),
            "When something is still to be done that is their job, because it is the next piece of the work or because "
            f"a report shows it, call delegate with the new parts ({team.room} more at most). Do not give out again "
            f"what was done. {IN_ORDER} A part that was reported on can be named there too, by its reference.",
        ]
    lines += [
        "",
        "If nothing has to go back or be given out, do this step now. Where it is to give the result, write it in your "
        "own words, so that a person need not read the parts. Say plainly which parts were cancelled, rejected or not "
        "done. If a part that was sent back is still not usable, and the step cannot be done without it, do not give "
        "the same work out anew: answer with done false and say what is wrong. A person then looks at it.",
    ]
    return "\n".join(lines)


def ground_block(ground: Sequence[Report]) -> str:
    """What a part builds on, for the agent that does it."""
    if not ground:
        return ""
    lines = ["What this part builds on. Other agents did it before you, and the files they made are on this task:"]
    for report in ground:
        lines += [
            "",
            f"{report.ref} ({_ended(report)}):",
            fenced(MATERIAL, f"Agent: {report.agent}\nPart: {report.title}\nReport:\n{report.text}"),
        ]
    return "\n".join(lines)


# The tools


class Piece(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    agent: str = Field(description="The name of the agent that gets this part, exactly as it is listed.")
    title: str = Field(description="What the part is, in a few words.")
    instructions: str = Field(
        description="Everything the agent needs to do it: what to do, the facts, names, numbers and dates from the "
        "task, and what to report. The agent sees only this, the task's files and what the part builds on."
    )
    after: list[str] = Field(
        default_factory=list,
        description="What must be done before this part starts, because it builds on it: the titles of other parts of "
        "this call, exactly as you write them there, or the references of parts that were given out before. Empty when "
        "it can start at once.",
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


def _in_a_circle(pieces: Sequence[dict[str, Any]]) -> bool:
    """Whether parts of one call wait for each other."""
    waiting = {place: set(piece["with"]) for place, piece in enumerate(pieces)}
    while waiting:
        free = {place for place, on in waiting.items() if not on}
        if not free:
            return True
        waiting = {place: on - free for place, on in waiting.items() if place not in free}
    return False


def leading_tools(team: Team, split: Split) -> list[Tool]:
    """``delegate`` while the agent has others who can take a part, ``send_back`` once there are reports,
    nothing for an agent without a team."""
    members = {member.name.casefold(): member for member in team.members}
    reports = {report.ref.upper(): report for report in team.reports}
    by_title = {report.title.casefold(): report for report in team.reports}

    async def delegate(reach: Reach, args: Delegate) -> str:
        if split.pieces:
            return "You already gave out the parts of this step. Give your answer now."
        if not args.parts:
            return "Give at least one part, or do the step yourself."
        if len(args.parts) > MAX_PARTS:
            return f"Too many: a step has {MAX_PARTS} parts at most. Put some together."
        if len(args.parts) > team.room:
            return f"Too many: this task can get {team.room} more parts. Put some together, or do the rest yourself."
        titles = [_line(part.title, TITLE_MAX).casefold() for part in args.parts]
        if len(set(titles)) < len(titles):
            return "Two parts have the same title. Nothing was given out: give each a title of its own."
        pieces: list[dict[str, Any]] = []
        for place, part in enumerate(args.parts):
            member = members.get(part.agent.casefold())
            if member is None:
                return f"{part.agent!r} does not report to you. Nothing was given out: use the names as listed."
            if not part.title or not part.instructions:
                return "Every part needs a title and instructions. Nothing was given out."
            if len(part.instructions) > WORDS_MAX:
                return (
                    f"Too long: the instructions of a part have {WORDS_MAX} characters at most. Nothing was given out."
                )
            beside, before = [], []
            for name in part.after:
                on = _line(name, TITLE_MAX)
                if on.casefold() in titles and titles.index(on.casefold()) != place:
                    beside.append(titles.index(on.casefold()))
                elif (report := reports.get(on.upper()) or by_title.get(on.casefold())) is not None:
                    before.append(str(report.task_id))
                else:
                    return (
                        f"“{on}” is no other part of this call and no part that was given out before. Nothing "
                        "was given out: name in after a title or a reference as it is written, or leave it empty."
                    )
            pieces.append(
                {
                    "agent": str(member.id),
                    "name": member.name,
                    "title": _line(part.title, TITLE_MAX),
                    "instructions": part.instructions,
                    "difficulty": part.difficulty,
                    "with": beside,
                    "after": before,
                }
            )
        if _in_a_circle(pieces):
            return "These parts wait for each other, so none could ever start. Nothing was given out."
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
            "the others that need it, give out what else is to be done, then answer: done true, a summary of what you "
            "sent back, no result."
        )

    tools: list[Tool] = []
    if team.members:
        tools.append(
            Tool(
                "delegate",
                "Give parts of this task to agents who report to you. Each part becomes a task of that agent. Call "
                "it once, with all parts that can be given out now.",
                Delegate,
                delegate,
            )
        )
    if any(report.status is TaskStatus.COMPLETED and report.again < MOST_CORRECTIONS for report in team.reports):
        tools.append(
            Tool(
                "send_back",
                "Send one part back to its agent because the report is wrong or incomplete. "
                f"{MOST_CORRECTIONS} times per part at most.",
                SendBack,
                send_back,
            )
        )
    return tools
