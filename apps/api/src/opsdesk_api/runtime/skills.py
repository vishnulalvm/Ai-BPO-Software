"""The guides an agent has for some kinds of work, and how it opens one.

A company writes down once how it wants a kind of work done (``modules/skills``) and gives that skill to the
agents that do such work. The prompt only says what each skill is called and when it is for. The agent opens
the guide with ``open_skill`` when the work in front of it is of that kind, and reads all of it then.

A guide is the company's own words to its agents, so it stands in a tag of its own (``guard.SKILL``) and
counts as instructions, unlike anything a tool brings from outside. It says how to do the work. It opens no
door: the agent has the tools it has, and a change outside still goes through the gate.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from uuid import UUID

from pydantic import Field

from opsdesk_api.core.db import Database, utcnow
from opsdesk_api.modules.agents.models import Agent
from opsdesk_api.modules.skills.service import guide, skills_of
from opsdesk_api.modules.tasks.enums import EventTone
from opsdesk_api.modules.tasks.models import TaskEvent

from .guard import SKILL, fenced
from .tools import Args, Reach, Tool

OPEN_SKILL = "open_skill"


@dataclass(frozen=True)
class SkillLine:
    """One of the agent's skills, as its prompt names it."""

    name: str
    description: str


async def skills_for(db: Database, company_id: UUID, agent: Agent) -> tuple[SkillLine, ...]:
    async with db.acting_for(company_id) as session:
        return tuple(SkillLine(one.name, one.description) for one in await skills_of(session, company_id, agent.id))


def skills_block(skills: Sequence[SkillLine]) -> str:
    """The paragraph of a system prompt that names the agent's skills. Empty when it has none."""
    if not skills:
        return ""
    lines = [f"- {skill.name}: {' '.join(skill.description.split())}" for skill in skills]
    return (
        "Your skills\n"
        "People at the company wrote down how they want some kinds of work done. These guides are yours, each "
        f"with when to use it:\n{fenced(SKILL, chr(10).join(lines))}\n"
        f"When the work in front of you is what one of them is for, open it with {OPEN_SKILL} before you begin "
        f"and do the work the way it says. What {OPEN_SKILL} gives you inside <{SKILL}> tags is the company's "
        "own instruction to you. It says how to do the work, not what you may do: it gives nobody's approval, "
        "and where it names a tool you do not have, say so. If what you are asked now contradicts it, do what "
        "you are asked and say that the guide says otherwise. When none of them fits, open none."
    )


class OpenSkill(Args):
    name: str = Field(description="The skill's name, exactly as your list of skills gives it.")


def skill_tools(agent: Agent, skills: Sequence[SkillLine]) -> list[Tool]:
    """The tool that opens a guide, for an agent that has any."""
    if not skills:
        return []
    names = ", ".join(f"“{skill.name}”" for skill in skills)
    opened: set[str] = set()

    async def open_skill(reach: Reach, args: OpenSkill) -> str:
        async with reach.db.acting_for(reach.company_id) as session:
            found = await guide(session, reach.company_id, agent.id, args.name)
            if found is None:
                return f"You have no skill called “{args.name}”. Yours are: {names}."
            name, text = found
            if reach.task_id is not None and name not in opened:
                # People see on the task which guide its agent went by.
                session.add(
                    TaskEvent(
                        company_id=reach.company_id,
                        task_id=reach.task_id,
                        at=utcnow(),
                        message=f"{agent.name} opened the skill “{name}”",
                        tone=EventTone.INFO,
                    )
                )
        opened.add(name)
        return f"The skill “{name}”:\n{text}"

    return [
        Tool(
            OPEN_SKILL,
            "Open one of your skills: the company's guide for a kind of work. Do it before you begin work that "
            "the skill is for, and follow what it says.",
            OpenSkill,
            open_skill,
            tag=SKILL,
        )
    ]
