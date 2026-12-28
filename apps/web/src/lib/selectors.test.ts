import { describe, expect, it } from "vitest";
import type { Agent, LinkedTask, StepState, Task, TaskStatus } from "../types";
import { agentStatus, byBoardOrder, isOpen, needsHelp, needsPerson, stepsOf, stepsWords, taskWords, waitWords } from "./selectors";

const agent = (patch: Partial<Agent> = {}): Agent => ({ id: "acc", enabled: true, paused: false, ...patch }) as Agent;

const task = (status: TaskStatus, patch: Partial<Task> = {}): Task =>
  ({ id: `t-${status}`, agentId: "acc", status, updatedAt: "2026-01-01T00:00:00Z", ...patch }) as Task;

describe("agentStatus", () => {
  it("is disabled before anything else", () => {
    expect(agentStatus(agent({ enabled: false, paused: true }), [task("failed")])).toBe("disabled");
  });

  it("is paused when paused, even with failures", () => {
    expect(agentStatus(agent({ paused: true }), [task("failed")])).toBe("paused");
  });

  it("needs attention when one of its tasks failed", () => {
    expect(agentStatus(agent(), [task("running"), task("failed")])).toBe("attention");
  });

  it("is working while a task runs", () => {
    expect(agentStatus(agent(), [task("running"), task("queued")])).toBe("working");
  });

  it("is ready with queued or waiting work", () => {
    expect(agentStatus(agent(), [task("waiting_approval")])).toBe("ready");
  });

  it("is idle with only finished work", () => {
    expect(agentStatus(agent(), [task("completed"), task("cancelled")])).toBe("idle");
  });

  it("ignores other agents' tasks", () => {
    expect(agentStatus(agent(), [task("failed", { agentId: "other" })])).toBe("idle");
  });
});

describe("isOpen", () => {
  it.each<[TaskStatus, boolean]>([
    ["queued", true],
    ["running", true],
    ["waiting_approval", true],
    ["paused", true],
    ["failed", true],
    ["completed", false],
    ["rejected", false],
    ["cancelled", false],
  ])("%s → %s", (status, open) => {
    expect(isOpen(task(status))).toBe(open);
  });
});

describe("a task that stopped", () => {
  it("needs a person when something is missing, and is told apart from an error", () => {
    expect(needsHelp(task("failed", { stopped: "missing" }))).toBe(true);
    expect(needsHelp(task("failed", { stopped: "rounds" }))).toBe(true);
    expect(needsHelp(task("failed"))).toBe(false);
    expect(needsPerson(task("failed", { stopped: "missing" }))).toBe(true);
    expect(needsPerson(task("waiting_approval"))).toBe(true);
    expect(needsPerson(task("running"))).toBe(false);
  });
});

describe("a part that waits for others", () => {
  const crew = [agent({ id: "des", name: "Designer" }), agent({ id: "api", name: "Back end" })];
  const on = (agentId: string, status: TaskStatus): LinkedTask => ({
    id: agentId,
    ref: `${agentId}-1`,
    title: "Part",
    agentId,
    status,
    sentBack: 0,
  });
  const part = (status: TaskStatus, ...buildsOn: LinkedTask[]) => task(status, { buildsOn });

  it("names the agents whose results it needs, until they have reported", () => {
    expect(waitWords(part("queued", on("des", "running")), [], crew)).toBe("Waits for Designer");
    expect(waitWords(part("queued", on("des", "queued"), on("api", "running")), [], crew)).toBe("Waits for Designer and Back end");
    expect(waitWords(part("queued", on("des", "completed"), on("api", "running")), [], crew)).toBe("Waits for Back end");
    expect(waitWords(part("queued", on("des", "completed")), [], crew)).toBe("");
    expect(waitWords(part("running", on("des", "running")), [], crew)).toBe("");
    expect(waitWords(task("queued"), [], crew)).toBe("");
  });

  it("says when one of them stopped, as the board has it", () => {
    const waiting = part("queued", on("des", "running"), on("api", "running"));
    expect(waitWords(waiting, [task("failed", { id: "api" })], crew)).toBe("Waits for Designer and Back end. Back end stopped");
    expect(waitWords(waiting, [task("completed", { id: "des" })], crew)).toBe("Waits for Back end");
  });
});

describe("how far a task is", () => {
  const having = (status: TaskStatus, ...states: StepState[]) =>
    task(status, { steps: states.map((state, id) => ({ id: `s${id}`, label: "Step", state })) });

  it("does not count a step that was left out as done", () => {
    const done = having("completed", "done", "skipped", "done");
    expect(stepsOf(done)).toEqual({ done: 2, leftOut: 1, total: 3, percent: 100 });
    expect(stepsWords(done)).toBe("2 of 3 steps, 1 left out");
    expect(stepsWords(having("completed", "done", "done"))).toBe("All steps done");
    expect(stepsOf(having("running", "done", "skipped", "current", "pending"))).toMatchObject({ done: 1, percent: 50 });
    expect(stepsWords(having("running", "done", "current"))).toBe("1 of 2 steps");
  });
});

describe("byBoardOrder", () => {
  it("puts tasks that need a person first, then newest first", () => {
    const tasks = [
      task("completed", { id: "a" }),
      task("running", { id: "b", updatedAt: "2026-01-01T00:00:00Z" }),
      task("running", { id: "c", updatedAt: "2026-01-02T00:00:00Z" }),
      task("waiting_approval", { id: "d" }),
      task("failed", { id: "e" }),
    ];
    expect(tasks.sort(byBoardOrder).map((t) => t.id)).toEqual(["d", "e", "c", "b", "a"]);
  });
});

describe("taskWords", () => {
  it("takes a short line as the name and leaves the details empty", () => {
    expect(taskWords("  Reconcile petty cash ")).toEqual({ title: "Reconcile petty cash", description: "" });
  });

  it("takes the first line as the name and the rest as the details", () => {
    expect(taskWords("Reconcile petty cash\n\nFor November.\nAsk before posting.")).toEqual({
      title: "Reconcile petty cash",
      description: "For November.\nAsk before posting.",
    });
  });

  it("names a long paragraph by its first sentence and keeps every word for the agent", () => {
    const text =
      "Check this bill against our order 5.2 and the goods received note. Tell me whether to pay it, how much, when, and who has to approve.";
    expect(taskWords(text)).toEqual({ title: "Check this bill against our order 5.2 and the goods received note", description: text });
  });

  it("cuts a long first sentence at a word", () => {
    const text = `Check the bill from Wayanad Hill Produce against the order, ${"the note and the register ".repeat(6)}today`;
    const { title, description } = taskWords(text);
    expect(title.length).toBeLessThanOrEqual(91);
    expect(title.endsWith("…")).toBe(true);
    expect(text.startsWith(title.slice(0, -1))).toBe(true);
    expect(description).toBe(text);
  });

  it("uses the name a person gave", () => {
    expect(taskWords("Check the bill.\nPay it if it is right.", " Wayanad bill ")).toEqual({
      title: "Wayanad bill",
      description: "Check the bill.\nPay it if it is right.",
    });
  });
});
