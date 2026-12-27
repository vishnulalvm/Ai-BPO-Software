"""A workflow graph in the form the engine runs, and where a run stands in it.

Pure: no database, no clock, no Temporal. The workflow imports this module, and workflow code must give the
same answer every time it is replayed. The API uses the same functions to list a task's steps.

A plan never fails to be made. Whatever was saved in the builder runs: a step runs once at most, a step with
several next steps runs them one after the other from top to bottom, and a path that leads nowhere ends.
"""

import itertools
import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

TRIGGER, ACTION, CONDITION, APPROVAL = "trigger", "action", "condition", "approval"
MESSAGE, NOTIFICATION, DELAY, LOOP, HANDOFF = "message", "notification", "delay", "loop", "handoff"
# A step of a task that was listed before the engine existed: it has a label and nothing else.
STEP = "step"
# What Opsdesk adds after an agent's own steps in a stage of a flow that checks the work of the stages before it.
# The builder does not offer it.
CHECK = "check"

# What a step with no name of its own is called in a task's list of steps: the builder's word for its kind
# (`NODE_SPECS` in `apps/web/src/lib/workflow.ts`).
KIND_LABEL = {
    TRIGGER: "Task received",
    ACTION: "Work",
    CONDITION: "Decision",
    APPROVAL: "Approval",
    MESSAGE: "Email",
    NOTIFICATION: "Notification",
    DELAY: "Wait",
    LOOP: "Loop",
    HANDOFF: "Hand off",
    STEP: "Step",
}

# Steps that take real time when they do real work. The workflow waits a moment before each of them
# (``Begun.pace``), so a run can be followed on screen even where no AI provider is set up.
PACED = frozenset({ACTION, STEP, MESSAGE, NOTIFICATION, LOOP, CHECK})

# What a trigger's "Starts when" says, for the two that the engine watches for itself.
WHEN_MAIL_ARRIVES = "New email arrives"
WHEN_ROW_IS_ADDED = "New row in a sheet"
WHEN_FILE_ARRIVES = "New file in folder"
ARRIVALS = frozenset({WHEN_MAIL_ARRIVES, WHEN_ROW_IS_ADDED, WHEN_FILE_ARRIVES})
SAVE_AS_DRAFT = "Save as draft"
SEND_AFTER_APPROVAL = "Send after approval"
SEND_RIGHT_AWAY = "Send right away"
# What the builder's "If this step cannot be done" says. Anything else, and nothing: the task stops there.
LEAVE_IT_OUT = "Leave it out and go on"
MAY_BE_LEFT_OUT = frozenset({ACTION, MESSAGE, NOTIFICATION, HANDOFF})
UNIT_SECONDS = {"minutes": 60.0, "hours": 3600.0, "days": 86400.0}
MAX_DELAY_SECONDS = 365 * 86400.0
# The builder's choices for an approval nobody answers: what happens, and after how long.
PATIENCE = {
    "Remind after 4 hours": ("remind", 4 * 3600.0),
    "Pass it up after 1 day": ("escalate", 86400.0),
    "Reject after 1 day": ("reject", 86400.0),
}
# Who an approval step says may decide, as the request stores it. Anything else: whoever may approve.
APPROVERS = {"An admin or the owner": "admin", "The owner": "owner"}
# The steps Opsdesk adds after an agent's own when the task is in a flow, by id: the check of the stages before
# this one, and a person who looks.
CHECKING = "flow-check"
LOOK = "flow-look"


@dataclass(frozen=True)
class Node:
    id: str
    kind: str
    title: str = ""
    config: dict[str, str] = field(default_factory=dict)
    # Condition steps only: the name of each way out.
    branches: list[str] = field(default_factory=list)
    # The steps that follow, in the order they run: one list, or one per branch of a condition.
    exits: list[list[str]] = field(default_factory=list)
    # What the builder's "Description" box says about the step. The agent reads it with the step.
    description: str = ""

    @property
    def label(self) -> str:
        """What the step is called in a task's list of steps."""
        if self.kind == TRIGGER:
            return KIND_LABEL[TRIGGER]  # the builder's title says when the workflow starts, not what happened
        return self.title.strip() or KIND_LABEL.get(self.kind, KIND_LABEL[STEP])

    @property
    def gated(self) -> bool:
        """Whether the workflow itself says that a person must say yes before this step is done. The
        company's approval rules may ask for one at other steps too: that is decided when the step runs."""
        return self.kind == APPROVAL or (self.kind == MESSAGE and self.config.get("send") == SEND_AFTER_APPROVAL)

    @property
    def may_be_left_out(self) -> bool:
        """Whether the run goes on by itself when this step cannot be done. A decision and an approval always
        wait for a person: what follows depends on them."""
        return self.kind in MAY_BE_LEFT_OUT and self.config.get("otherwise") == LEAVE_IT_OUT

    @property
    def approver(self) -> str:
        return APPROVERS.get(self.config.get("approver", "").strip(), "manager")


@dataclass(frozen=True)
class Plan:
    start: str | None
    nodes: dict[str, Node] = field(default_factory=dict)
    # Steps that come last, whichever way the run took: when nothing else is left, in this order.
    closing: list[str] = field(default_factory=list)


def with_check(plan: Plan) -> Plan:
    """The plan with a check of the stages before this one at the end. What is not right goes back to one of them
    (``Outcome.back``)."""
    check = Node(CHECKING, CHECK, "Check the work", exits=[[]])
    return Plan(plan.start or CHECKING, {**plan.nodes, CHECKING: check}, [*plan.closing, CHECKING])


def with_look(plan: Plan, approver: str, asks: str) -> Plan:
    """The plan with a person who looks at the end. ``approver``: the least role that may decide ("manager",
    "admin", "owner"). ``asks``: what the request says is waiting.

    It is an ordinary approval step, so waiting, reminding and deciding work as they do at any other.
    """
    words = next((words for words, role in APPROVERS.items() if role == approver), "")
    config = {"approver": words, "timeout": "Remind after 4 hours", "asks": asks}
    look = Node(LOOK, APPROVAL, "A person looks", config, exits=[[]])
    return Plan(plan.start or LOOK, {**plan.nodes, LOOK: look}, [*plan.closing, LOOK])


def delay_seconds(amount: str, unit: str) -> float | None:
    """How long a delay step waits. None when the amount is not a number the engine can wait for."""
    try:
        number = float(amount.strip().replace(",", "."))
    except ValueError:
        return None
    seconds = number * UNIT_SECONDS.get(unit.strip().lower(), UNIT_SECONDS["hours"])
    if not math.isfinite(seconds) or seconds < 0 or seconds > MAX_DELAY_SECONDS:
        return None
    return seconds


def wait_of(node: Node) -> float:
    """Seconds a delay step waits. A delay that was saved without a usable time does not wait."""
    return delay_seconds(node.config.get("amount", ""), node.config.get("unit", "")) or 0.0


def patience_of(node: Node) -> tuple[str, float]:
    """What an approval step does when nobody answers: ("wait", 0), ("remind", seconds), ("escalate",
    seconds) or ("reject", seconds)."""
    return PATIENCE.get(node.config.get("timeout", ""), ("wait", 0.0))


def compile_plan(graph: Mapping[str, Any] | None) -> Plan:
    """The plan for a graph as the builder stores it: ``{"nodes": [...], "edges": [...]}``."""
    raw = [node for node in (graph or {}).get("nodes", []) if isinstance(node.get("id"), str)]
    # Top to bottom, then left to right, then the order they were drawn in.
    place = {
        node["id"]: (float(node.get("y") or 0), float(node.get("x") or 0), index) for index, node in enumerate(raw)
    }
    by_handle: dict[str, dict[str | None, list[str]]] = {node_id: {} for node_id in place}
    incoming: set[str] = set()
    for edge in (graph or {}).get("edges", []):
        source, target = edge.get("source"), edge.get("target")
        if source not in place or target not in place or source == target:
            continue
        targets = by_handle[source].setdefault(edge.get("sourceHandle") or None, [])
        if target not in targets:
            targets.append(target)
        incoming.add(target)

    nodes: dict[str, Node] = {}
    for node in raw:
        node_id, kind = node["id"], str(node.get("kind") or ACTION)
        ways = by_handle[node_id]
        branches = [str(branch) for branch in node.get("branches") or []] if kind == CONDITION else []
        if kind == CONDITION:
            exits = [sorted(ways.get(f"b{index}", []), key=place.__getitem__) for index in range(len(branches))]
        else:
            exits = [sorted({target for targets in ways.values() for target in targets}, key=place.__getitem__)]
        config = {str(key): str(value) for key, value in (node.get("config") or {}).items()}
        nodes[node_id] = Node(
            node_id, kind, str(node.get("title") or ""), config, branches, exits, str(node.get("description") or "")
        )

    triggers = [node["id"] for node in raw if node.get("kind") == TRIGGER]
    loose = [node["id"] for node in raw if node["id"] not in incoming]
    start = (triggers or loose or [node["id"] for node in raw] or [None])[0]
    return Plan(start, nodes)


def arrival_of(graph: Mapping[str, Any] | None) -> str | None:
    """What starts this workflow by itself: an email, a row or a file that arrives. None: only a person or a
    repeating task does."""
    plan = compile_plan(graph)
    start = plan.nodes.get(plan.start or "")
    source = start.config.get("source") if start is not None and start.kind == TRIGGER else None
    return source if source in ARRIVALS else None


def linear_plan(steps: Sequence[tuple[str, str, bool]]) -> Plan:
    """A plan that goes through the given steps in order. Each is (key, label, whether it waits for approval)."""
    nodes = {
        key: Node(
            key, APPROVAL if gated else STEP, label, exits=[[steps[index + 1][0]] if index + 1 < len(steps) else []]
        )
        for index, (key, label, gated) in enumerate(steps)
    }
    return Plan(steps[0][0] if steps else None, nodes)


def standard_graph(*, saving: bool = False) -> dict[str, Any]:
    """The workflow of an agent that has none saved.

    The same flow as the builder draws for such an agent (``defaultWorkflow`` in ``apps/web/src/lib/workflow.ts``):
    keep the two in step. The ids are fixed, so a task's steps still match after a restart.

    The step that does the work has no instruction of its own: the agent goes by its job description, which it is
    told at every step, and by what the task asks.

    It has no approval step. Whether something waits for a person is decided where it is about to happen:
    by the agent's approval setting and the company's rules, when a step is about to change something outside.

    ``saving``: with the step "Save the result", which it had until steps had to be done. Tasks that were
    started then still list it.
    """

    def node(node_id: str, kind: str, title: str, x: int, **config: str) -> dict[str, Any]:
        return {"id": node_id, "kind": kind, "x": x, "y": 120, "title": title, "description": "", "config": config}

    def edge(source: str, target: str) -> dict[str, Any]:
        return {"id": f"{source}-{target}", "source": source, "target": target, "sourceHandle": None}

    save = [node("save", ACTION, "Save the result", 640, tool="", instruction="")] if saving else []
    nodes = [
        node("start", TRIGGER, "Started by hand", 0, source="Started by hand", detail=""),
        node("work", ACTION, "Do the work", 320, tool="", instruction=""),
        *save,
        node("report", NOTIFICATION, "Report back", 320 * (2 + len(save)), to="Whoever started the task", via="In-app"),
    ]
    return {"nodes": nodes, "edges": [edge(a["id"], b["id"]) for a, b in itertools.pairwise(nodes)]}


class Walk:
    """Where a run stands in its plan: the steps that are done, the one that runs now, and those in line."""

    def __init__(self, plan: Plan) -> None:
        self.plan = plan
        self.done: list[str] = []
        self.cursor: str | None = plan.start if plan.start in plan.nodes else None
        self._line: list[str] = []  # steps that wait their turn; the next one is last

    @classmethod
    def resume(cls, plan: Plan, done: Sequence[str], cursor: str | None) -> "Walk":
        """The walk of a run that is under way, from what the task's list of steps says.

        Goes through the plan again along the finished steps. At a condition it takes the branch that leads
        to a step the run reached.
        """
        walk = cls(plan)
        reached = {*done, cursor}
        while walk.cursor is not None and walk.cursor != cursor and walk.cursor in reached:
            node = plan.nodes[walk.cursor]
            took = next((index for index, way in enumerate(node.exits) if reached.intersection(way)), None)
            # A handoff the run went past was skipped: with None the walk would end there.
            walk.finish(took if node.kind in (CONDITION, HANDOFF) else None)
        if walk.cursor != cursor:
            # The list of steps does not follow the plan (the plan changed, or rows were edited by hand).
            # The list is what people see: go on from the step it names.
            walk.done = [step for step in done if step in plan.nodes]
            walk.cursor = cursor if cursor in plan.nodes else None
        return walk

    @property
    def node(self) -> Node | None:
        return self.plan.nodes[self.cursor] if self.cursor is not None else None

    def copy(self) -> "Walk":
        other = Walk(self.plan)
        other.done, other.cursor, other._line = list(self.done), self.cursor, list(self._line)
        return other

    def finish(self, branch: int | None = None) -> str | None:
        """The current step is done: move to the next one and return it. None: nothing is left to run."""
        node = self.node
        if node is None:
            return None
        self.done.append(node.id)
        if node.kind == CONDITION:
            way = node.exits[min(max(branch or 0, 0), len(node.exits) - 1)] if node.exits else []
        elif node.kind == HANDOFF and branch is None:
            way = []  # the task went to another agent: this agent's part ends here. 0: the handoff was skipped
        else:
            way = node.exits[0] if node.exits else []
        self._line.extend(reversed(way))
        self.cursor = None
        finished = set(self.done)
        if not any(step in self.plan.nodes and step not in finished for step in self._line):
            self._line = list(reversed(self.plan.closing))
        while self._line:
            candidate = self._line.pop()
            if candidate in self.plan.nodes and candidate not in finished:
                self.cursor = candidate
                break
        return self.cursor

    def ahead(self) -> list[str]:
        """The steps that are sure to come after the current one, in order.

        Stops after the first condition or handoff: what follows depends on how that step turns out.
        """
        walk = self.copy()
        steps: list[str] = []
        while walk.node is not None and walk.node.kind not in (CONDITION, HANDOFF):
            following = walk.finish()
            if following is None:
                break
            steps.append(following)
        return steps

    def remaining(self) -> int:
        """About how many steps are still to run, the current one included. At a condition: its longest branch."""
        nodes = self.plan.nodes
        found: dict[str, frozenset[str]] = {}

        def reach(node_id: str, path: frozenset[str]) -> frozenset[str]:
            if node_id in found:
                return found[node_id]
            node = nodes.get(node_id)
            if node is None or node_id in path:
                return frozenset()
            inner = path | {node_id}
            ways = [frozenset[str]().union(*(reach(target, inner) for target in way)) for way in node.exits]
            if node.kind == HANDOFF or not ways:
                beyond: frozenset[str] = frozenset()
            elif node.kind == CONDITION:
                beyond = max(ways, key=len)
            else:
                beyond = ways[0]
            found[node_id] = frozenset({node_id}) | beyond
            return found[node_id]

        waiting = [*self._line, *([self.cursor] if self.cursor is not None else [])]
        waiting += self.plan.closing if waiting else []
        left = frozenset[str]().union(*(reach(node_id, frozenset()) for node_id in waiting))
        return len(left - set(self.done))

    def progress(self) -> int:
        """0 to 100: the share of this run's steps that are done."""
        total = len(self.done) + self.remaining()
        return round(len(self.done) / total * 100) if total else 100
