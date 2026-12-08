"""The rules a workflow graph must meet before it is saved. The API is the judge; the builder shows what it says
next to the step it is about."""

from collections import Counter
from collections.abc import Collection
from dataclasses import dataclass
from uuid import UUID

from opsdesk_api.core.errors import AppError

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
        problems.append(
            GraphProblem("A connection leads to a step that is not there. Reload the builder and try again.")
        )

    triggers = [node for node in graph.nodes if node.kind == "trigger"]
    if not triggers:
        problems.append(GraphProblem("Add a trigger, so the workflow knows when to start."))
    problems.extend(
        GraphProblem("A workflow starts from one trigger. Remove this one.", extra.id) for extra in triggers[1:]
    )

    incoming = Counter(edge.target for edge in graph.edges if edge.source in nodes and edge.source != edge.target)
    handles = {(edge.source, edge.source_handle) for edge in graph.edges if edge.target in nodes}

    for node in graph.nodes:
        if node.kind != "trigger" and not incoming[node.id]:
            problems.append(GraphProblem("Connect this step to the one before it, or remove it.", node.id))
        if node.kind == "condition":
            branches = node.branches or []
            if len(branches) < 2:
                problems.append(GraphProblem("A condition needs at least two branches.", node.id))
            problems.extend(
                GraphProblem(f"Connect the “{branch}” branch to a step.", node.id)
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
    return problems
