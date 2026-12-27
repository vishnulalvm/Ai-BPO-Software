"""The plan a workflow graph is turned into, and a run's walk through it. No database, no Temporal."""

from typing import Any

import pytest

from opsdesk_api.engine.plan import (
    ACTION,
    APPROVAL,
    CHECKING,
    CONDITION,
    LOOK,
    STEP,
    Node,
    Plan,
    Walk,
    compile_plan,
    delay_seconds,
    linear_plan,
    patience_of,
    standard_graph,
    wait_of,
    with_check,
    with_look,
)


def node(node_id: str, kind: str = "action", y: int = 0, x: int = 0, **more: Any) -> dict[str, Any]:
    return {"id": node_id, "kind": kind, "x": x, "y": y, "title": node_id.upper()} | more


def edge(source: str, target: str, handle: str | None = None) -> dict[str, Any]:
    return {"source": source, "target": target, "sourceHandle": handle}


def plan_of(nodes: list[dict[str, Any]], *edges: tuple[str, ...]) -> Plan:
    return compile_plan({"nodes": nodes, "edges": [edge(*joined) for joined in edges]})


def order(plan: Plan, *branches: int) -> list[str]:
    """The steps in the order a run does them. At each condition it takes the next of ``branches``."""
    walk, steps, ways = Walk(plan), [], list(branches)
    while walk.node is not None:
        steps.append(walk.node.id)
        walk.finish(ways.pop(0) if walk.node.kind == CONDITION and ways else 0)
    return steps


LINE = plan_of([node("t", "trigger"), node("a"), node("b")], ("t", "a"), ("a", "b"))
BRANCHED = plan_of(
    [
        node("t", "trigger"),
        node("c", "condition", branches=["Yes", "No"]),
        node("yes"),
        node("more"),
        node("no"),
        node("end"),
    ],
    ("t", "c"),
    ("c", "yes", "b0"),
    ("c", "no", "b1"),
    ("yes", "more"),
    ("more", "end"),
    ("no", "end"),
)


# Making a plan


def test_a_plan_starts_at_the_trigger_wherever_it_was_drawn() -> None:
    plan = plan_of([node("a"), node("b"), node("t", "trigger")], ("t", "a"), ("a", "b"))

    assert plan.start == "t"
    assert order(plan) == ["t", "a", "b"]
    assert [plan.nodes[step].label for step in order(plan)] == ["Task received", "A", "B"]


def test_a_plan_without_a_trigger_starts_at_the_first_step_nothing_leads_to() -> None:
    assert plan_of([node("b"), node("a")], ("a", "b")).start == "a"
    assert plan_of([node("a"), node("b")], ("a", "b"), ("b", "a")).start == "a"  # a circle: the first one drawn
    assert compile_plan(None) == Plan(None)
    assert compile_plan({"nodes": [], "edges": []}) == Plan(None)
    assert order(Plan(None)) == []


def test_several_next_steps_run_from_top_to_bottom_each_with_what_follows_it() -> None:
    plan = plan_of(
        [node("t", "trigger"), node("low", y=300), node("high", y=100), node("left", y=200), node("end", y=200, x=50)],
        ("t", "low"),
        ("t", "high"),
        ("t", "left"),
        ("high", "end"),
        ("low", "end"),
    )

    assert plan.nodes["t"].exits == [["high", "left", "low"]]
    assert order(plan) == ["t", "high", "end", "left", "low"]  # "end" runs once, after the first step that leads to it


def test_connections_that_lead_nowhere_are_left_out() -> None:
    graph = {
        "nodes": [node("t", "trigger"), node("a"), {"kind": "action"}, {"id": 7, "kind": "action"}],
        "edges": [edge("t", "a"), edge("t", "a"), edge("a", "a"), edge("a", "gone"), edge("gone", "t")],
    }

    plan = compile_plan(graph)

    assert list(plan.nodes) == ["t", "a"]
    assert (plan.nodes["t"].exits, plan.nodes["a"].exits) == ([["a"]], [[]])


def test_a_condition_keeps_one_way_out_for_each_branch() -> None:
    condition = BRANCHED.nodes["c"]

    assert (condition.branches, condition.exits) == (["Yes", "No"], [["yes"], ["no"]])
    assert order(BRANCHED, 0) == ["t", "c", "yes", "more", "end"]
    assert order(BRANCHED, 1) == ["t", "c", "no", "end"]
    assert order(BRANCHED, 9) == ["t", "c", "no", "end"]  # a branch that is not there: the last one


def test_a_circle_stops_where_it_would_start_again() -> None:
    plan = plan_of([node("t", "trigger"), node("a"), node("b")], ("t", "a"), ("a", "b"), ("b", "a"))

    assert order(plan) == ["t", "a", "b"]
    assert Walk(plan).remaining() == 3


def test_what_a_step_is_called() -> None:
    assert Node("t", "trigger", "New email arrives").label == "Task received"
    assert Node("a", "action", "  Post the invoice ").label == "Post the invoice"
    assert Node("a", "delay").label == "Wait"
    assert Node("a", "something new").label == "Step"
    assert compile_plan({"nodes": [{"id": "a"}]}).nodes["a"].kind == ACTION  # a step saved without its kind


def test_which_steps_wait_for_a_person() -> None:
    assert Node("a", "approval").gated
    assert Node("m", "message", config={"send": "Send after approval"}).gated
    assert not Node("m", "message", config={"send": "Send right away"}).gated
    # The plan says what the workflow says. Whether the company's rules hold an action or a message back
    # is decided when it is about to happen, not here.
    drawn = {"nodes": [{"id": "m", "kind": "message", "config": {"send": "Send right away"}}], "edges": []}
    assert not compile_plan(drawn).nodes["m"].gated
    assert not Node("a", "action").gated


def test_who_an_approval_step_asks_and_how_long_it_waits() -> None:
    assert Node("a", "approval").approver == "manager"
    assert Node("a", "approval", config={"approver": "Anyone who may approve"}).approver == "manager"
    assert Node("a", "approval", config={"approver": " An admin or the owner "}).approver == "admin"
    assert Node("a", "approval", config={"approver": "The owner"}).approver == "owner"
    assert Node("a", "approval", config={"approver": "Finance head"}).approver == "manager"  # from an older builder
    assert patience_of(Node("a", "approval")) == ("wait", 0.0)
    assert patience_of(Node("a", "approval", config={"timeout": "Remind after 4 hours"})) == ("remind", 14400.0)
    assert patience_of(Node("a", "approval", config={"timeout": "Pass it up after 1 day"})) == ("escalate", 86400.0)
    assert patience_of(Node("a", "approval", config={"timeout": "Reject after 1 day"})) == ("reject", 86400.0)


@pytest.mark.parametrize(
    ("amount", "unit", "seconds"),
    [
        ("2", "Hours", 7200.0),
        ("30", "Minutes", 1800.0),
        (" 1,5 ", "minutes", 90.0),
        ("1", "Days", 86400.0),
        ("0", "Hours", 0.0),
        ("3", "fortnights", 10800.0),  # a unit nobody knows: hours
        ("365", "Days", 365 * 86400.0),
        ("366", "Days", None),
        ("-1", "Hours", None),
        ("", "Hours", None),
        ("soon", "Hours", None),
        ("inf", "Hours", None),
        ("nan", "Hours", None),
    ],
)
def test_how_long_a_delay_waits(amount: str, unit: str, seconds: float | None) -> None:
    assert delay_seconds(amount, unit) == seconds


def test_a_delay_without_a_usable_time_does_not_wait() -> None:
    assert wait_of(Node("d", "delay", config={"amount": "2", "unit": "Hours"})) == 7200.0
    assert wait_of(Node("d", "delay")) == 0.0


def test_what_an_approval_does_when_nobody_answers() -> None:
    assert patience_of(Node("a", "approval", config={"timeout": "Remind after 4 hours"})) == ("remind", 14400.0)
    assert patience_of(Node("a", "approval", config={"timeout": "Reject after 1 day"})) == ("reject", 86400.0)
    assert patience_of(Node("a", "approval", config={"timeout": "Wait"})) == ("wait", 0.0)
    assert patience_of(Node("a", "approval")) == ("wait", 0.0)


def test_a_list_of_steps_becomes_a_plan_that_goes_down_it() -> None:
    plan = linear_plan([("1", "Read the bill", False), ("2", "Manager signs off", True), ("3", "Pay", False)])

    assert order(plan) == ["1", "2", "3"]
    assert [plan.nodes[key].kind for key in order(plan)] == [STEP, APPROVAL, STEP]
    assert plan.nodes["2"].label == "Manager signs off"
    assert linear_plan([]) == Plan(None)


# The workflow of an agent that has none saved


def test_an_agent_without_a_workflow_of_its_own_does_its_work_and_reports() -> None:
    # The same steps whatever the agent's approval setting: the rules stop an action, not the workflow.
    plan = compile_plan(standard_graph())

    assert order(plan) == ["start", "work", "report"]
    # The agent is told its job description at every step anyway, so the step does not repeat it.
    assert plan.nodes["work"].config["instruction"] == ""
    assert [plan.nodes[step].label for step in Walk(plan).ahead()] == ["Do the work", "Report back"]
    assert not any(node.gated for node in plan.nodes.values())
    # A task that was started when there was a step more still finds it.
    assert order(compile_plan(standard_graph(saving=True))) == ["start", "work", "save", "report"]


# A run's walk


def test_progress_counts_the_longest_way_until_the_run_has_chosen() -> None:
    walk = Walk(BRANCHED)
    assert (walk.remaining(), walk.progress()) == (5, 0)  # t, c, then yes, more, end

    walk.finish()
    walk.finish(1)  # "No": the short way

    assert (walk.cursor, walk.done, walk.remaining(), walk.progress()) == ("no", ["t", "c"], 2, 50)
    assert walk.ahead() == ["end"]
    walk.finish()
    assert walk.finish() is None
    assert (walk.remaining(), walk.progress()) == (0, 100)
    assert walk.finish() is None  # nothing left: finishing again changes nothing
    assert Walk(Plan(None)).progress() == 100


def test_a_copy_goes_its_own_way() -> None:
    walk = Walk(LINE)
    other = walk.copy()

    other.finish()

    assert (walk.cursor, walk.done) == ("t", [])
    assert (other.cursor, other.done) == ("a", ["t"])


def test_a_handoff_ends_this_agents_part_unless_it_was_skipped() -> None:
    plan = plan_of([node("t", "trigger"), node("h", "handoff"), node("a")], ("t", "h"), ("h", "a"))
    handed, skipped = Walk(plan), Walk(plan)
    handed.finish()
    skipped.finish()

    assert Walk(plan).ahead() == ["h"]  # what follows depends on whether the other agent takes the task
    assert Walk(plan).remaining() == 2
    assert handed.finish() is None
    assert skipped.finish(0) == "a"


def test_a_run_that_is_under_way_is_found_again_from_its_list_of_steps() -> None:
    took_no = Walk.resume(BRANCHED, ["t", "c"], "no")
    took_yes = Walk.resume(BRANCHED, ["t", "c", "yes"], "more")
    over = Walk.resume(LINE, ["t", "a", "b"], None)

    assert (took_no.cursor, [*took_no.done], took_no.finish()) == ("no", ["t", "c"], "end")
    assert (took_yes.cursor, took_yes.done, took_yes.ahead()) == ("more", ["t", "c", "yes"], ["end"])
    assert (over.cursor, over.node, over.progress()) == (None, None, 100)
    assert Walk.resume(LINE, [], "t").cursor == "t"


def test_a_run_goes_on_past_a_handoff_that_was_skipped() -> None:
    plan = plan_of([node("t", "trigger"), node("h", "handoff"), node("a")], ("t", "h"), ("h", "a"))

    walk = Walk.resume(plan, ["t", "h"], "a")

    assert (walk.cursor, [*walk.done], walk.finish()) == ("a", ["t", "h"], None)


def test_a_list_that_does_not_follow_the_plan_is_taken_as_it_stands() -> None:
    skipped = Walk.resume(LINE, ["t", "old step"], "b")  # "a" was never done, and one step is not in the plan
    unknown = Walk.resume(LINE, ["t"], "gone")

    assert (skipped.cursor, [*skipped.done], skipped.finish()) == ("b", ["t"], None)
    assert (unknown.cursor, unknown.node) == (None, None)


# The end of a stage of a flow


def test_a_person_looks_last_whichever_way_the_run_took() -> None:
    looked = with_look(BRANCHED, "admin", "Go on with “Pay”")

    assert order(looked, 0) == [*order(BRANCHED, 0), LOOK]
    assert order(looked, 1) == [*order(BRANCHED, 1), LOOK]
    assert LOOK not in order(BRANCHED, 0)
    look = looked.nodes[LOOK]
    assert (look.kind, look.config["approver"], look.config["asks"]) == (
        APPROVAL,
        "An admin or the owner",
        "Go on with “Pay”",
    )


def test_the_look_is_counted_among_the_steps_that_are_left_once() -> None:
    walk = Walk(with_look(LINE, "manager", "Go on"))
    left = []
    while walk.node is not None:
        left.append(walk.remaining())
        walk.finish()

    assert left == [4, 3, 2, 1]


def test_the_check_comes_before_the_person_who_looks() -> None:
    both = with_look(with_check(BRANCHED), "manager", "Go on")

    for way in (0, 1):
        assert order(both, way) == [*order(BRANCHED, way), CHECKING, LOOK]
    # A run that is taken up again at the check goes on to the look.
    done = order(BRANCHED, 1)
    walk = Walk.resume(both, done, CHECKING)
    assert (walk.cursor, walk.ahead(), walk.remaining()) == (CHECKING, [LOOK], 2)


def test_a_plan_with_no_steps_is_only_the_look() -> None:
    assert order(with_look(Plan(None), "manager", "Go on")) == [LOOK]
