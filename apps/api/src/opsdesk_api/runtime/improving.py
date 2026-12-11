"""How an agent says that something should change.

An agent works with the instructions, the steps and the connections people gave it. When those are the
reason work goes wrong again and again, it can say so with ``suggest_improvement``: a report for a person,
kept in ``modules.improvements``. The call changes nothing. A person accepts or rejects the report, and only
that can change the agent.
"""

from typing import Literal

from pydantic import Field

from opsdesk_api.modules.agents.models import Agent
from opsdesk_api.modules.improvements.enums import ImprovementKind
from opsdesk_api.modules.improvements.schemas import INSTRUCTIONS_MAX, TEXT_MAX, TITLE_MAX
from opsdesk_api.modules.improvements.service import suggest

from .tools import Args, Reach, Tool

# For the system message of every prompt that carries the tool.
IMPROVING = (
    "When an obstacle would come back with later work, and only a person can remove it, report it with "
    "suggest_improvement: your instructions are wrong, unclear or silent about something that keeps coming up; "
    "your steps lack one or are in the wrong order; the company has no rule for a case you keep meeting; or "
    "Opsdesk cannot do something the work needs. Not for a problem with one task (say that in your answer), "
    "not for a fact about the company (that is a note), and not instead of doing the work. Name the task. "
    "Never put a password, a person's private details or a whole document in it."
)


class SuggestImprovement(Args):
    kind: Literal["instructions", "workflow", "procedure", "product"] = Field(
        description="What should change: “instructions” (your own instructions), “workflow” (your steps), "
        "“procedure” (the company has no rule for a case, or an unclear one), “product” (Opsdesk itself cannot "
        "do something or does it wrong, for example reach a system the work needs)."
    )
    title: str = Field(description="A few words that name it, such as “No rule for invoices without an order number”.")
    problem: str = Field(
        description="What you ran into: what was expected, what happened instead, and in which task. Facts only."
    )
    suggestion: str = Field(description="What you would change, in a few plain sentences.")
    new_instructions: str = Field(
        description="Only for “instructions”: your complete instructions as they should read from now on. They "
        f"take the place of the ones you have, so keep what should stay. Up to {INSTRUCTIONS_MAX} characters. "
        "Empty for every other kind."
    )


def improvement_tools(agent: Agent) -> list[Tool]:
    """The tool with which ``agent`` says what should change, for one step or one chat answer: once each."""
    suggested = False

    async def suggest_improvement(reach: Reach, args: SuggestImprovement) -> str:
        nonlocal suggested
        if suggested:
            return "You already suggested an improvement here. One is enough: go on with the work."
        kind = ImprovementKind(args.kind)
        title = " ".join(args.title.split())[:TITLE_MAX]
        problem, suggestion, instructions = args.problem.strip(), args.suggestion.strip(), args.new_instructions.strip()
        if not title or not problem or not suggestion:
            return "Give the suggestion a title, what you ran into and what you would change."
        if len(problem) > TEXT_MAX or len(suggestion) > TEXT_MAX:
            return f"Too long: each part has {TEXT_MAX} characters at most. Say it more briefly."
        if kind is ImprovementKind.INSTRUCTIONS:
            if not instructions:
                return "For “instructions”, give your complete instructions as they should read in new_instructions."
            if len(instructions) > INSTRUCTIONS_MAX:
                return f"Too long: instructions have {INSTRUCTIONS_MAX} characters at most. Say them more briefly."
            if " ".join(instructions.split()) == " ".join(agent.description.split()):
                return "These are the instructions you have now. Say what should read differently."
        async with reach.db.acting_for(reach.company_id) as session:
            said = await suggest(
                session,
                agent,
                kind=kind,
                title=title,
                problem=problem,
                suggestion=suggestion,
                instructions=instructions or None,
                task_id=reach.task_id,
            )
        suggested = True
        return said

    return [
        Tool(
            "suggest_improvement",
            "Report something that should change so that an obstacle does not come back: your instructions, your "
            "steps, a missing rule of the company, or something Opsdesk cannot do. It is kept for a person at the "
            "company to accept or reject. It changes nothing by itself, so do not rely on it. At most one per step.",
            SuggestImprovement,
            suggest_improvement,
        )
    ]
