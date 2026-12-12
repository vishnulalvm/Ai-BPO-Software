"""The rules a workflow graph must meet before it is saved. The API is the judge; the builder shows what it says
next to the step it is about."""

from collections import Counter
from collections.abc import Collection
from dataclasses import dataclass
from uuid import UUID

from opsdesk_api.core.errors import AppError
from opsdesk_api.engine.plan import delay_seconds

from .schemas import WorkflowGraph

MAX_NODES = 200


@dataclass(frozen=True)
class GraphProblem:
    message: str
    # The step the message is about. None: about the workflow as a whole.
    node_id: str | None = None


class InvalidWorkflowError(AppError):
    status, code, title = 422, "invalid-workflow", "Workflow is not valid"

    def __init__(self, problems: list[GraphProblem]) -> None:
        count = "1 thing needs" if len(problems) == 1 else f"{len(problems)} things need"
        super().__init__(
            f"This workflow cannot be saved yet: {count} fixing.",
            errors=[{"nodeId": problem.node_id, "message": problem.message} for problem in problems],
        )
        self.problems = problems


def check_graph(graph: WorkflowGraph, *, agent_ids: Collection[UUID], own_id: UUID | None = None) -> list[GraphProblem]:
    """Everything wrong with the graph, in the order of its steps. Empty: it can be saved.

    ``agent_ids``: the company's agents, for handoff steps. ``own_id``: the agent the workflow belongs to.
    """
    problems: list[GraphProblem] = []
    nodes = {node.id: node for node in graph.nodes}

    if len(graph.nodes) > MAX_NODES:
        problems.append(GraphProblem(f"A workflow can have up to {MAX_NODES} steps. Remove some and save again."))
    if len(nodes) != len(graph.nodes):
        problems.append(GraphProblem("Two steps share the same id. Reload the builder and try again."))
    if any(edge.source not in nodes or edge.target not in nodes for edge in graph.edges):
        problems.append(GraphProblem("A line leads to a step that is not there. Reload the builder and try again."))

    triggers = [node for node in graph.nodes if node.kind == "trigger"]
    if not triggers:
        problems.append(GraphProblem("Add a Start step, so the agent knows when to begin."))
    problems.extend(
        GraphProblem("A workflow starts from one place. Remove this Start step.", extra.id) for extra in triggers[1:]
    )
    if len(triggers) == 1 and len(graph.nodes) == 1:
        # Saved like this, every task of the agent would end at once with nothing done.
        problems.append(
            GraphProblem(
                "This workflow only starts: the agent would do nothing. Add a step after the start, such as Work.",
                triggers[0].id,
            )
        )

    loops_back = _steps_that_loop_back(graph)
    incoming = Counter(edge.target for edge in graph.edges if edge.source in nodes and edge.source != edge.target)
    handles = {(edge.source, edge.source_handle) for edge in graph.edges if edge.target in nodes}

    for node in graph.nodes:
        if node.kind != "trigger" and not incoming[node.id]:
            problems.append(
                GraphProblem("No line leads to this step. Join it to the step before it, or remove it.", node.id)
            )
        if node.kind == "condition":
            branches = node.branches or []
            if len(branches) < 2:
                problems.append(GraphProblem("A decision needs at least two answers.", node.id))
            problems.extend(
                GraphProblem(f"Draw a line from the answer “{branch}” to the step that comes next.", node.id)
                for index, branch in enumerate(branches)
                if (node.id, f"b{index}") not in handles
            )
        if node.kind == "handoff":
            chosen = node.config.get("agent", "").strip()
            try:
                target = UUID(chosen) if chosen else None
            except ValueError:
                target = UUID(int=0)  # not an id at all: the same answer as an agent that does not exist
            if target is None:
                problems.append(GraphProblem("Choose the agent to hand off to.", node.id))
            elif target == own_id:
                problems.append(GraphProblem("An agent cannot hand off to itself. Choose another agent.", node.id))
            elif target not in agent_ids:
                problems.append(GraphProblem("Choose an agent that exists in this company.", node.id))
        if node.kind == "delay" and delay_seconds(node.config.get("amount", ""), node.config.get("unit", "")) is None:
            problems.append(
                GraphProblem("Enter how long to wait as a number, like 2. The longest wait is 365 days.", node.id)
            )
        if node.id in loops_back:
            problems.append(
                GraphProblem(
                    "This step leads back to an earlier one. A workflow runs each step once: remove that line.",
                    node.id,
                )
            )
    return problems


def _steps_that_loop_back(graph: WorkflowGraph) -> set[str]:
    """The steps with a connection that closes a circle. A step connected to itself is reported elsewhere."""
    following: dict[str, list[str]] = {node.id: [] for node in graph.nodes}
    for edge in graph.edges:
        if edge.source in following and edge.target in following and edge.source != edge.target:
            following[edge.source].append(edge.target)
    found: set[str] = set()
    finished: set[str] = set()
    for start in following:
        # Depth first, without recursion: a workflow may be 200 steps in a line.
        path, on_path = [(start, iter(following[start]))], {start}
        if start in finished:
            continue
        while path:
            node_id, targets = path[-1]
            target = next(targets, None)
            if target is None:
                path.pop()
                on_path.discard(node_id)
                finished.add(node_id)
            elif target in on_path:
                found.add(node_id)
            elif target not in finished:
                path.append((target, iter(following[target])))
                on_path.add(target)
    return found
