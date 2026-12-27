import { describe, expect, it } from "vitest";
import { toAgent, toFlow, toIntegration, toTask, toWorkflow } from "../api/adapt";
import type { Schemas } from "./api";
import { AGENT, CHECKED_FLOW, FLOW, GMAIL, MAIL_AGENT, MAIL_STARTS, flowTask } from "../test/replies";
import {
  arrivesFor,
  backToOf,
  byUrgency,
  cellOf,
  checkWords,
  draftsOf,
  flowToShow,
  handoffWords,
  lanesOf,
  lasting,
  moveStage,
  moveWords,
  offWords,
  onceMoreTo,
  problemsOf,
  shownFlows,
  stagesOf,
  stageWords,
  startWords,
  type StageDraft,
} from "./flows";

const flow = toFlow(FLOW);
const agents = [toAgent(AGENT), toAgent(MAIL_AGENT)];
const task = (id: string, at: number, more: Partial<Schemas["TaskOut"]> = {}) => toTask(flowTask(id, at, more));
const cell = (one: ReturnType<typeof task>, position: number, who = agents) => cellOf(one, one.stages![position]!, who);

describe("where a task is", () => {
  it("says which stage it is in, and nothing once it is through", () => {
    expect(stageWords(task("a", 1))).toBe("Stage 2 of 3: Write to the supplier");
    expect(stageWords(task("a", 3, { status: "completed" }))).toBe("");
  });

  it("says of each stage what is done, what goes on and what has not begun", () => {
    const one = task("a", 1);
    expect(cell(one, 0)).toMatchObject({ kind: "done", detail: "What “Check the bill” left." });
    expect(cell(one, 1)).toMatchObject({ kind: "working", words: "Working", detail: "Wait for approval" });
    expect(cell(one, 2)).toEqual({ kind: "waiting", words: "Not begun" });
  });

  it("says what the agent does this moment, when it says so", () => {
    const steps = [
      { id: "s1", label: "Read", detail: null, state: "current" as const, at: null, doing: "Reading “bill.pdf”", choices: null },
    ];
    expect(cell(task("a", 0, { steps }), 0).detail).toBe("Reading “bill.pdf”");
  });

  it("tells a person who is needed from an error, and names the round", () => {
    expect(cell(task("a", 0, { status: "waiting_approval", output: "The total is wrong." }), 0)).toMatchObject({
      kind: "you",
      detail: "The total is wrong.",
    });
    expect(cell(task("a", 1, { status: "failed", stopped: "missing", failure: "There is no address." }), 1)).toMatchObject({ kind: "you" });
    expect(cell(task("a", 1, { status: "failed", failure: "Claude did not answer." }), 1)).toMatchObject({ kind: "stopped" });
    const again = task("a", 0);
    again.stages![0]!.round = 2;
    again.stages![1]!.round = 1;
    expect(cell(again, 0).round).toBe(2);
    expect(cell(again, 1).words).toBe("To be done again");
  });

  it("says what a check found, how often it sent the work back, and what a person may do after the third time", () => {
    const sent = task("a", 0);
    Object.assign(sent.stages![2]!, { round: 1, sentBack: 1, wrong: "The amount is ₹1,18,000.", checks: { backTo: 0, after: "again" } });
    expect(cell(sent, 2)).toMatchObject({ kind: "waiting", words: "Sent it back, 1 of 3", detail: "The amount is ₹1,18,000." });
    expect(onceMoreTo(sent)).toBeUndefined();

    const stuck = task("b", 2, { status: "failed", stopped: "rounds", failure: "Still not right after 3 corrections." });
    // A lead whose agents could not get their parts right stops a task the same way. There the step is done again.
    expect(onceMoreTo(stuck)).toBeUndefined();
    Object.assign(stuck.stages![2]!, { sentBack: 3, wrong: "The amount is ₹1,18,000.", checks: { backTo: 0, after: "again" } });
    expect(cell(stuck, 2)).toMatchObject({ kind: "you", words: "Needs you", detail: "Still not right after 3 corrections." });
    expect(onceMoreTo(stuck)?.name).toBe("Check the bill");
  });

  it("says why a stage that should have begun has not", () => {
    const waits = task("a", 1, { status: "queued" });
    expect(cell(waits, 1).words).toBe("In the queue");
    expect(cell(waits, 1, [agents[0]!, { ...agents[1]!, enabled: false }]).words).toBe("Waits: the agent is switched off");
    expect(cell(waits, 1, [agents[0]!, { ...agents[1]!, paused: true }]).words).toBe("Waits: the agent is paused");
  });

  it("says how long something goes on", () => {
    const since = "2026-12-01T06:00:00Z";
    const after = (minutes: number) => lasting(since, Date.parse(since) + minutes * 60_000);
    expect([0.4, 4, 60, 130, 60 * 24, 60 * 72].map(after)).toEqual(["less than a minute", "4 min", "1 h", "2 h 10 min", "1 day", "3 days"]);
  });
});

describe("the flows on the board", () => {
  const waiting = task("waiting", 0, { status: "waiting_approval" });
  const working = task("working", 1);
  const queued = task("queued", 0, { status: "queued" });

  it("puts what needs a person first", () => {
    expect([queued, working, waiting].sort(byUrgency).map((one) => one.id)).toEqual(["waiting", "working", "queued"]);
  });

  it("keeps tasks that started before the flow was changed under the stages they have", () => {
    const changed = { ...flow, stages: flow.stages.slice(0, 2) };
    const lanes = lanesOf(changed, [working]);
    expect(lanes.map((lane) => [lane.before, lane.stages.length, lane.tasks.length])).toEqual([
      [false, 2, 0],
      [true, 3, 1],
    ]);
  });

  it("counts what is open, and keeps showing a removed flow while it has tasks on their way", () => {
    expect(shownFlows([flow], [waiting, working, queued])).toEqual([
      expect.objectContaining({ id: flow.id, needYou: 1, working: 1, open: 3, flow }),
    ]);
    expect(shownFlows([], [working])).toEqual([{ id: flow.id, name: "Supplier bills", needYou: 0, working: 1, open: 1 }]);
    expect(shownFlows([], [task("done", 3, { status: "completed" })])).toEqual([]);
  });

  it("opens on the flow that was there, unless it needs nobody and another one does", () => {
    const shown = (id: string, needYou: number) => ({ id, name: id, needYou, working: 0, open: needYou });
    expect(flowToShow([shown("a", 0), shown("b", 2)])).toBe("b");
    expect(flowToShow([shown("a", 0), shown("b", 2)], "a")).toBe("b");
    expect(flowToShow([shown("a", 1), shown("b", 2)], "a")).toBe("a");
    expect(flowToShow([shown("a", 0), shown("b", 0)], "b")).toBe("b");
    expect(flowToShow([shown("a", 0)], "gone")).toBe("a");
    expect(flowToShow([])).toBeNull();
  });
});

it("says how a task moved from stage to stage", () => {
  const move = (id: string, from: string, to: string, by: "agent" | "flow" | "person", stage: number | null) => ({
    id,
    fromAgentId: from,
    toAgentId: to,
    at: AGENT.lastActivityAt!,
    by,
    note: null,
    stage,
  });
  const moved = task("a", 1, {
    handoffs: [
      move("1", AGENT.id, MAIL_AGENT.id, "flow", 1),
      move("2", MAIL_AGENT.id, AGENT.id, "person", 0),
      move("3", AGENT.id, MAIL_AGENT.id, "person", 0),
      move("4", MAIL_AGENT.id, AGENT.id, "person", null),
      move("5", AGENT.id, MAIL_AGENT.id, "flow", 1),
      move("6", MAIL_AGENT.id, AGENT.id, "agent", 0),
      move("7", AGENT.id, MAIL_AGENT.id, "agent", null),
    ],
  });
  expect([0, 1, 2, 3, 4, 5, 6].map((at) => moveWords(moved, at))).toEqual([
    "The flow went on with “Write to the supplier”",
    "A person had “Check the bill” done again",
    "A person gave it the stage “Check the bill”",
    "Moved by a person",
    "The flow went on with “Write to the supplier”",
    "“Write to the supplier” sent it back to “Check the bill”",
    "Passed on by the agent",
  ]);
});

describe("making a flow", () => {
  const stage = (key: string, more: Partial<StageDraft> = {}): StageDraft => ({
    key,
    name: key,
    agentId: AGENT.id,
    leaves: "The answer.",
    ...more,
  });

  it("says what is missing, stage by stage", () => {
    expect(problemsOf("Bills", [stage("Check"), stage("Write")])).toEqual({ stages: {} });
    const problems = problemsOf(" ", [
      stage("a", { name: " " }),
      stage("b", { name: "Check" }),
      stage("c", { name: "check " }),
      stage("d", { agentId: "" }),
      stage("e", { leaves: " " }),
    ]);
    expect(problems.name).toMatch(/^Give the flow a name/);
    expect(Object.keys(problems.stages)).toEqual(["a", "c", "d", "e"]);
    expect(problems.stages.c).toMatch(/^Another stage has this name/);
  });

  it("keeps the stage that wrong work goes back to when the order changes, and asks again when it is no longer before the check", () => {
    const saved = toFlow(CHECKED_FLOW).stages;
    expect(checkWords(saved[2]!, saved)).toBe("Checks the work before it. What is wrong goes back to “Check the bill”.");
    expect(checkWords(saved[1]!, saved)).toBe("");
    const drafts = draftsOf(saved);
    expect(stagesOf(drafts)).toEqual(saved);

    // Write, Check, Update: still "Check the bill", which is the second stage now and right before the check.
    const straight = drafts.map((one) => (one.checks ? { ...one, checks: { ...one.checks, after: "straight" as const } } : one));
    expect(stagesOf(straight)[2]!.checks).toEqual({ backTo: 0, after: "straight" });
    expect(stagesOf(moveStage(straight, "saved-0", "saved-1"))[2]!.checks).toEqual({ backTo: 1, after: "again" });

    const without = drafts.slice(1);
    expect(backToOf(without, 1)).toBe(-1);
    expect(problemsOf("Bills", without).stages).toEqual({ "saved-2": "Choose the stage that wrong work goes back to." });
    // The first stage has nothing before it. The form does not ask there, so nothing is wrong and nothing is saved.
    const first = moveStage(drafts, "saved-2", "saved-0");
    expect(problemsOf("Bills", first).stages).toEqual({});
    expect(stagesOf(first).map((one) => one.checks)).toEqual([undefined, undefined, undefined]);
  });

  it("moves a stage to the place of another", () => {
    const stages = ["a", "b", "c"].map((key) => ({ key }));
    expect(moveStage(stages, "a", "c").map((one) => one.key)).toEqual(["b", "c", "a"]);
    expect(moveStage(stages, "c", "a").map((one) => one.key)).toEqual(["c", "a", "b"]);
    expect(moveStage(stages, "a", "none")).toBe(stages);
  });

  it("says where its tasks would wait for an agent that is switched off", () => {
    const [books, mail] = agents as [(typeof agents)[0], (typeof agents)[0]];
    expect(offWords(flow.stages, agents)).toBe("");
    expect(offWords(flow.stages, [books, { ...mail, enabled: false }])).toBe(
      "Tasks wait at “Write to the supplier”: Mail agent is switched off.",
    );
    expect(offWords(flow.stages, [{ ...books, enabled: false }, mail])).toBe(
      "Accounts agent is switched off, so this flow takes no new tasks.",
    );
  });

  it("says that it starts by itself only when something can reach it", () => {
    const [books, mail] = agents as [(typeof agents)[0], (typeof agents)[0]];
    const gmail = toIntegration({ ...GMAIL, status: "connected" });
    const reader = { ...books, tools: [gmail.id], workflow: toWorkflow(MAIL_STARTS) };
    const itself = { ...flow, takesArrivals: true };
    expect(arrivesFor(reader)).toBe("a new email arrives");
    expect(arrivesFor(books)).toBeUndefined();

    expect(startWords(flow, [reader, mail], [gmail])).toBeNull();
    expect(startWords(itself, [reader, mail], [gmail])).toEqual({
      words: "Starts by itself when a new email arrives for Accounts agent",
      trouble: false,
    });
    const why = (who: typeof reader, app = gmail) => startWords(itself, [who, mail], [app])?.words;
    expect(why({ ...reader, workflow: { nodes: [], edges: [] } })).toBe(
      "Nothing starts it by itself now: Accounts agent no longer starts when something arrives.",
    );
    expect(why({ ...reader, tools: [] })).toBe("Nothing starts it by itself now: Gmail is not among the apps of Accounts agent.");
    expect(why(reader, { ...gmail, status: "not_connected" })).toBe("Nothing starts it by itself now: Gmail is not connected.");
    expect(why(reader, { ...gmail, status: "attention" })).toBe("Nothing starts it by itself now: Gmail must be connected again.");
  });

  it("says that an agent's own hand-off is left out", () => {
    const handoff = { id: "h", kind: "handoff" as const, x: 0, y: 0, title: "Pass on", description: "", config: {} };
    expect(handoffWords(agents[0])).toBe("");
    expect(handoffWords({ ...agents[0]!, workflow: { nodes: [handoff], edges: [] } })).toMatch(/^Accounts agent hands its work/);
  });
});
