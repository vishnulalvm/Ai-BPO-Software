"""An agent's workflow in words, and small changes to it: a step more, a step less, other words for a step.

Pure: no database. The Opsdesk assistant reads a workflow as ``steps_in_words`` gives it and proposes changes
as a list of ``StepChange``; ``rework`` makes the graph they lead to, or says in a sentence why one of them
cannot be made here. A change that needs the canvas (a decision and its answers, when the agent starts, an
email's fields) is left to the builder: the assistant is told so and tells the person.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Literal

from opsdesk_api.engine.plan import ACTION, APPROVAL, CONDITION, HANDOFF, KIND_LABEL, TRIGGER
from opsdesk_api.modules.agents.schemas import WorkflowGraph

# How far apart the builder puts two steps of a line.
STEP_WIDTH = 320
TITLE_MAX = 60
INSTRUCTION_MAX = 600
IN_THE_BUILDER = "That is done in the agent's builder, on the canvas: tell the person to open it."

Graph = dict[str, Any]


@dataclass(frozen=True)
class StepChange:
    do: Literal["add", "edit", "remove"]
    # The step it is about, by its id or its title. For "add": the step the new one comes after.
    step: str
    title: str = ""
    instruction: str = ""
    # For "add": a step of work, or one that waits for a person's yes.
    kind: Literal["work", "approval"] = "work"


class UnworkableError(Exception):
    """A change that cannot be made. ``str()`` is for the model: what is wrong and what to do instead."""


def _short(text: str, limit: int = 200) -> str:
    text = " ".join(text.split())
    return text if len(text) <= limit else f"{text[: limit - 1]}…"


def _in_order(graph: Graph) -> list[dict[str, Any]]:
    """The steps as a run meets them: from the start along the lines, then whatever no line leads to."""
    nodes = {node["id"]: node for node in graph["nodes"]}
    following: dict[str, list[str]] = {node_id: [] for node_id in nodes}
    for edge in sorted(graph["edges"], key=lambda edge: str(edge.get("sourceHandle") or "")):
        if edge["source"] in nodes and edge["target"] in nodes:
            following[edge["source"]].append(edge["target"])
    found: list[str] = []
    waiting = [node["id"] for node in graph["nodes"] if node["kind"] == TRIGGER]
    while waiting:
        node_id = waiting.pop(0)
        if node_id in found:
            continue
        found.append(node_id)
        waiting = [*following[node_id], *waiting]
    found += [node_id for node_id in nodes if node_id not in found]
    return [nodes[node_id] for node_id in found]


def _title(node: Mapping[str, Any]) -> str:
    return str(node.get("title") or "").strip() or KIND_LABEL.get(node["kind"], "Step")


def steps_in_words(graph: WorkflowGraph, agent_names: Mapping[str, str]) -> list[str]:
    """One line per step: its id, what kind it is, its title, what it says, and what comes next.

    ``agent_names``: the company's agents by id, for a step that hands the task to one.
    """
    stored: Graph = graph.model_dump(mode="json", by_alias=True, exclude_none=True)
    titles = {node["id"]: _title(node) for node in stored["nodes"]}
    lines = []
    for node in _in_order(stored):
        config: dict[str, str] = dict(node.get("config") or {})
        if node["kind"] == HANDOFF and config.get("agent"):
            config["agent"] = agent_names.get(config["agent"], "an agent that no longer exists")
        says = "; ".join(f"{key}: {_short(value)}" for key, value in config.items() if str(value).strip())
        if str(node.get("description") or "").strip():
            says = "; ".join(part for part in (says, f"note: {_short(node['description'])}") if part)
        leaving = [edge for edge in stored["edges"] if edge["source"] == node["id"] and edge["target"] in titles]
        if node["kind"] == CONDITION:
            branches = list(node.get("branches") or [])
            ways = []
            for index, branch in enumerate(branches):
                to = [titles[edge["target"]] for edge in leaving if edge.get("sourceHandle") == f"b{index}"]
                ways.append(f"{branch} → {', '.join(to) if to else 'nothing'}")
            then = "; ".join(ways) or "nothing"
        else:
            then = ", ".join(titles[edge["target"]] for edge in leaving) or "the workflow ends here"
        lines.append(
            f"{node['id']} | {KIND_LABEL.get(node['kind'], 'Step')} | “{_title(node)}” | {says or 'nothing set'} "
            f"| then: {then}"
        )
    return lines


def _find(graph: Graph, named: str) -> dict[str, Any]:
    wanted = named.strip()
    for node in graph["nodes"]:
        if node["id"] == wanted:
            return node  # type: ignore[no-any-return]
    same = [node for node in graph["nodes"] if _title(node).casefold() == wanted.casefold()]
    if len(same) == 1:
        return same[0]  # type: ignore[no-any-return]
    have = "; ".join(f"{node['id']} “{_title(node)}”" for node in _in_order(graph))
    if same:
        raise UnworkableError(f"Several steps are called “{wanted}”. Name the step by its id. The steps are: {have}.")
    raise UnworkableError(f"There is no step “{wanted}”. The steps are: {have}.")


def _downstream(graph: Graph, start: Sequence[str]) -> set[str]:
    found: set[str] = set()
    waiting = list(start)
    while waiting:
        node_id = waiting.pop()
        if node_id in found:
            continue
        found.add(node_id)
        waiting += [edge["target"] for edge in graph["edges"] if edge["source"] == node_id]
    return found


def _add(graph: Graph, change: StepChange, new_id: Callable[[], str]) -> dict[str, str]:
    after = _find(graph, change.step)
    if after["kind"] == CONDITION:
        raise UnworkableError(
            f"A step after the decision “{_title(after)}” belongs to one of its answers. {IN_THE_BUILDER}"
        )
    if after["kind"] == HANDOFF:
        raise UnworkableError(
            f"Nothing comes after “{_title(after)}”: the task goes to the other agent there. Add the step before it."
        )
    title = change.title.strip()
    if not 2 <= len(title) <= TITLE_MAX:
        raise UnworkableError(f"Give the new step a title of 2 to {TITLE_MAX} characters.")
    if any(_title(node).casefold() == title.casefold() for node in graph["nodes"]):
        raise UnworkableError(f"A step is already called “{title}”. Give the new step another title.")
    instruction = change.instruction.strip()[:INSTRUCTION_MAX]
    node: dict[str, Any] = {"id": new_id(), "x": after["x"] + STEP_WIDTH, "y": after["y"], "title": title}
    if change.kind == "approval":
        # The builder's choices for an approval step (``NODE_SPECS.approval``), and its note for people.
        node |= {
            "kind": APPROVAL,
            "description": instruction,
            "config": {"approver": "Anyone who may approve", "timeout": "Remind after 4 hours"},
        }
    else:
        node |= {"kind": ACTION, "description": "", "config": {"tool": "", "instruction": instruction}}
    moved = [edge for edge in graph["edges"] if edge["source"] == after["id"]]
    # What followed makes room for the new step.
    later = _downstream(graph, [edge["target"] for edge in moved]) - {after["id"]}
    for other in graph["nodes"]:
        if other["id"] in later:
            other["x"] += STEP_WIDTH
    for edge in moved:
        edge["source"], edge["id"] = node["id"], f"{node['id']}-{edge['target']}"
    graph["nodes"].append(node)
    graph["edges"].append({"id": f"{after['id']}-{node['id']}", "source": after["id"], "target": node["id"]})
    what = "Waits for a person to approve" if change.kind == "approval" else instruction
    return {
        "label": f"New step after “{_title(after)}”",
        "before": "",
        "after": f"{title}: {what}" if what else title,
    }


def _edit(graph: Graph, change: StepChange) -> dict[str, str]:
    node = _find(graph, change.step)
    if node["kind"] == TRIGGER:
        raise UnworkableError(f"The start of a workflow says when the agent begins. {IN_THE_BUILDER}")
    was_title = _title(node)
    title, instruction = change.title.strip(), change.instruction.strip()[:INSTRUCTION_MAX]
    before: list[str] = []
    after: list[str] = []
    if title and title != was_title:
        if len(title) > TITLE_MAX:
            raise UnworkableError(f"A step's title has {TITLE_MAX} characters at most.")
        before.append(was_title)
        after.append(title)
        node["title"] = title
    if instruction:
        config = dict(node.get("config") or {})
        if node["kind"] == ACTION:
            was, config["instruction"] = config.get("instruction", ""), instruction
        elif node["kind"] == CONDITION:
            was, config["rule"] = config.get("rule", ""), instruction
        elif node["kind"] == APPROVAL:
            was, node["description"] = str(node.get("description") or ""), instruction
        else:
            kind = KIND_LABEL.get(node["kind"], "step")
            raise UnworkableError(
                f"“{was_title}” is a step of the kind {kind}: only its title can be changed here. What it does is "
                f"set in the builder. {IN_THE_BUILDER}"
            )
        node["config"] = config
        if was.strip() != instruction:
            before.append(was.strip() or "(nothing)")
            after.append(instruction)
    if not after:
        raise UnworkableError(f"“{was_title}” already says that. Nothing would change.")
    return {"label": f"Step “{was_title}”", "before": "\n".join(before), "after": "\n".join(after)}


def _remove(graph: Graph, change: StepChange) -> dict[str, str]:
    node = _find(graph, change.step)
    if node["kind"] == TRIGGER:
        raise UnworkableError("A workflow needs its start. It cannot be removed.")
    if node["kind"] == CONDITION:
        raise UnworkableError(f"“{_title(node)}” is a decision with several answers. {IN_THE_BUILDER}")
    targets = list(dict.fromkeys(edge["target"] for edge in graph["edges"] if edge["source"] == node["id"]))
    targets = [target for target in targets if target != node["id"]]
    if len(targets) > 1:
        raise UnworkableError(f"Several steps follow “{_title(node)}”. {IN_THE_BUILDER}")
    kept: list[dict[str, Any]] = []
    for edge in graph["edges"]:
        if edge["source"] == node["id"]:
            continue
        if edge["target"] == node["id"]:
            if not targets or edge["source"] == targets[0]:
                continue
            edge = edge | {
                "target": targets[0],
                "id": f"{edge['source']}-{targets[0]}-{edge.get('sourceHandle') or ''}",
            }
        same = (edge["source"], edge.get("sourceHandle"), edge["target"])
        if any((other["source"], other.get("sourceHandle"), other["target"]) == same for other in kept):
            continue
        kept.append(edge)
    graph["edges"] = kept
    graph["nodes"] = [other for other in graph["nodes"] if other["id"] != node["id"]]
    return {"label": "Remove step", "before": _title(node), "after": ""}


def rework(
    graph: WorkflowGraph, changes: Sequence[StepChange], new_id: Callable[[], str]
) -> tuple[WorkflowGraph, list[dict[str, str]]]:
    """The graph after the changes, made in order, and one line per change for the person who confirms.

    Raises ``UnworkableError`` at the first change that cannot be made. The graph that is given stays as it is.
    """
    if not changes:
        raise UnworkableError("Name at least one change.")
    stored: Graph = graph.model_dump(mode="json", by_alias=True, exclude_none=True)
    lines = []
    for change in changes:
        if change.do == "add":
            lines.append(_add(stored, change, new_id))
        elif change.do == "edit":
            lines.append(_edit(stored, change))
        else:
            lines.append(_remove(stored, change))
    return WorkflowGraph.model_validate(stored), lines
