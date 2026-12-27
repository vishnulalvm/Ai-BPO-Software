"""Which model a piece of work gets: a provider's smaller model for simple work, its larger one for the rest.

The smaller model costs a fraction of the larger one (``runtime/registry.py``), so what it can do well it
does. What counts as simple is decided here, by rules a person can be told, never by guessing from the words
of a request:

- **A workflow's decision** (which branch a condition takes) has always gone to the smaller model
  (``AgentRuntime.judge``).
- **An action step of an agent with no apps, MCP servers, skills or files of its own, on a task with no files**
  (``step_tier``): such a step reads only Opsdesk's own tasks and writes words. A step that can reach
  anything outside, or has a guide or a document to go by, is the larger model's, and so is every message
  step: its words go to people.
- **An action step of a part that a lead gave out as simple** (``runtime/leading.py``), whatever its agent
  can reach: the company's owner decided that the lead chooses. A changing tool still goes through the gate.
- **A check of other stages' work** in a flow (``AgentRuntime.check``) is always the larger model's: it is what
  keeps a mistake from going on.
- **A question in a chat.** The smaller model reads the person's message first, with the tools that look
  things up and one more, ``hand_over``. It answers a question itself. Anything that is work (something to
  create, change, remember or report, a file, figures to work out) it hands over, and the larger model then
  answers in its place with every tool. So nothing is ever created, proposed or read from a document by the
  smaller model in a chat: it does not have the tools.

``OPSDESK_AI_ECONOMY=false`` sends everything but the decisions to the larger model again.
"""

from collections.abc import Sequence

from opsdesk_api.modules.agents.models import Agent
from opsdesk_api.modules.tasks.enums import Difficulty
from opsdesk_api.modules.tasks.models import Task

from .conversation_tools import Made
from .registry import Tier
from .tools import Args, Reach, Tool

HAND_OVER = "hand_over"

# The tools of a chat that do something or open a document. The model that reads first does not get them.
WORK = frozenset(
    {
        "create_task",
        "read_file",
        "check_invoice",
        "create_document",
        "create_spreadsheet",
        "suggest_note",
        "suggest_improvement",
        # A guide says how work is done, so whatever needs one is work.
        "open_skill",
    }
)

FIRST_READER = (
    "How this answer works\n"
    "You are the first to read the person's message, and here you can only look things up. Answer the message "
    "yourself when it is a question you can answer well from what you were told above and what your tools "
    f"show. In every other case call {HAND_OVER} and write nothing. Hand over when the person asks for "
    "anything to be done, created, changed, connected, remembered or reported, or agrees to something that "
    "was offered to them; when the message came with a file or is about what a file says, one of yours "
    "included; when figures have to be worked out or checked; when one of your skills is for what is asked; and "
    "when you are not sure. A colleague with every tool then answers in your place, and the person sees only "
    "that answer.\n"
    "Tools that are named above and that you do not have are that colleague's. Never say that you did, "
    "created, proposed or noted something, and never promise that it will be done: hand over instead."
)


class HandOver(Args):
    pass


def hand_over_tool(made: Made) -> Tool:
    """The tool with which the model that reads first gives the answer to the larger one."""

    async def hand_over(reach: Reach, args: HandOver) -> str:
        made.handed = True
        return "Handed over. Write nothing more."

    return Tool(
        HAND_OVER,
        "Give this message to the colleague who has every tool, in place of answering it yourself. Use it for "
        "everything that is not a question you can answer from what you know and what your tools show.",
        HandOver,
        hand_over,
    )


def first_reader(tools: Sequence[Tool], made: Made, besides: Sequence[Tool] = ()) -> list[Tool]:
    """The tools of the model that reads a chat message first: those of ``tools`` that only look something
    up, and ``hand_over``. ``besides``: more tools that are the larger model's alone."""
    kept_back = WORK | {tool.name for tool in besides}
    return [tool for tool in tools if tool.name not in kept_back and not tool.changes_things] + [hand_over_tool(made)]


def step_tier(agent: Agent, task: Task, *, leads: bool = False) -> Tier:
    """The model for an action step: the smaller one when the step can reach nothing outside Opsdesk and
    has no document to read.

    ``leads``: the agent may split this step, or reads the reports of its parts. That is planning and
    checking, and the larger model's. A part goes to the model its lead chose for it, whatever it can reach:
    the lead read the whole task. A part that was sent back is always difficult.
    """
    if leads:
        return Tier.STANDARD
    if task.difficulty is not None:
        return Tier.FAST if task.difficulty is Difficulty.SIMPLE else Tier.STANDARD
    reaches = agent.tools or agent.servers or agent.skills or agent.files
    return Tier.FAST if not reaches and not task.files else Tier.STANDARD
