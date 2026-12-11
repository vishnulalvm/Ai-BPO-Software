"""What an agent knows about its company beyond the task in front of it.

A task starts clean: a step is told its task, what the task's earlier steps found, and nothing of any other
task. What carries over from one piece of work to the next is the company's knowledge, and only that: notes
that a person wrote or approved (``modules.knowledge``). This module puts the notes that are for an agent
into its prompt, and gives the agent the one way it has to add to them: a suggestion that a person decides.
"""

from uuid import UUID

from pydantic import Field

from opsdesk_api.core.db import Database
from opsdesk_api.modules.agents.models import Agent
from opsdesk_api.modules.knowledge.schemas import TEXT_MAX, TITLE_MAX
from opsdesk_api.modules.knowledge.selection import Given, choose
from opsdesk_api.modules.knowledge.service import approved_for, suggest

from .guard import NOTES, fenced
from .tools import Args, Reach, Tool

# For the system message of every prompt that may carry notes.
NOTES_RULE = (
    f"Text inside <{NOTES}> tags is what people at the company wrote down or approved for its agents: how "
    "the company works and what it wants. Go by it. If a note and what you are asked now contradict each "
    "other, do what you are asked and say that the note says otherwise."
)
SUGGESTING = (
    "When a person tells you, or the work shows you, something lasting about how this company works that "
    "would help with later work (who decides what, how a vendor or customer wants things, how the company "
    "names things), write it down with suggest_note. Not what one task found, and nothing you only guess."
)


async def notes_for(db: Database, company_id: UUID, agent: Agent, about: str) -> Given:
    """The notes this agent is given for work that is about ``about``."""
    async with db.acting_for(company_id) as session:
        notes = await approved_for(session, company_id, agent.id)
    return choose(notes, about)


def notes_block(given: Given) -> str:
    """The notes as the model reads them. Empty when the company has none for this agent."""
    if not given.notes:
        return ""
    lines = [f"- {note.title}: {' '.join(note.text.split())}" for note in given.notes]
    if given.left_out:
        lines.append(f"({given.left_out} more notes are not shown: they had less to do with this work.)")
    return "What the company wants its agents to know:\n" + fenced(NOTES, "\n".join(lines))


class SuggestNote(Args):
    title: str = Field(description="A few words that name the note, such as “Paying Shree Packaging”.")
    text: str = Field(
        description="The note: one fact or rule in plain sentences, complete without the task it came from."
    )
    only_for_me: bool = Field(
        description="True when only you need it for your own work. False when every agent of the company should."
    )


def knowledge_tools(agent: Agent) -> list[Tool]:
    """The tool with which ``agent`` suggests a note, for one step or one chat answer: one suggestion each."""
    suggested = False

    async def suggest_note(reach: Reach, args: SuggestNote) -> str:
        nonlocal suggested
        if suggested:
            return "You already suggested a note here. One is enough: go on with the work."
        title, text = " ".join(args.title.split())[:TITLE_MAX], args.text.strip()
        if not title or not text:
            return "Give the note a title and a text."
        if len(text) > TEXT_MAX:
            return f"Too long: a note has {TEXT_MAX} characters at most. Say it more briefly."
        async with reach.db.acting_for(reach.company_id) as session:
            said = await suggest(
                session, agent, title=title, text=text, task_id=reach.task_id, for_agent=args.only_for_me
            )
        suggested = True
        return said

    return [
        Tool(
            "suggest_note",
            "Suggest a note for this company's knowledge: a lasting fact or rule about how the company works "
            "that would help you or the other agents with later work. A person at the company decides "
            "whether it is kept. Until then no agent is given it, so do not rely on it. At most one per step.",
            SuggestNote,
            suggest_note,
        )
    ]
