import { describe, expect, it } from "vitest";
import type { Workflow } from "../types";
import {
  defaultWorkflow,
  fieldNote,
  LEAVE_IT_OUT,
  NODE_KINDS,
  NODE_SPECS,
  scrollThumb,
  starterWorkflow,
  stepsFrom,
  stepSummary,
  STOP_AND_ASK,
} from "./workflow";

const build = (tools = ["gmail", "tally"]) => defaultWorkflow({ tools });

/** Every edge must connect two nodes that exist. */
const assertConnected = (wf: Workflow) => {
  const ids = new Set(wf.nodes.map((n) => n.id));
  for (const e of wf.edges) {
    expect(ids.has(e.source)).toBe(true);
    expect(ids.has(e.target)).toBe(true);
  }
};

describe("defaultWorkflow", () => {
  it("is a straight line with no approval step: the rules stop an action, not the workflow", () => {
    const wf = build();
    expect(wf.nodes.map((n) => n.kind)).toEqual(["trigger", "action", "notification"]);
    expect(wf.nodes.map((n) => n.title)).toEqual(["New email arrives", "Do the work", "Report back"]);
    expect(wf.edges).toHaveLength(2);
    assertConnected(wf);
  });

  it("picks the trigger from the first tool", () => {
    expect(build(["gmail"]).nodes[0]!.title).toBe("New email arrives");
    expect(build([]).nodes[0]!.title).toBe("Started by hand");
    // Tally starts nothing by itself: such an agent's work is added by hand or as a repeating task.
    expect(build(["tally"]).nodes[0]!.title).toBe("Started by hand");
  });

  it("does not copy the job description into a step: the agent is told it with every step", () => {
    const work = build().nodes.find((n) => n.title === "Do the work")!;
    expect(work.description).toBe("");
    expect(work.config).toEqual({ tool: "gmail", instruction: "" });
  });

  it("has no step that only saves the result: a step that cannot be done stops the task", () => {
    // An agent with nothing to save in would stop at it every time. Whatever it saves, it saves in "Do the work".
    for (const tools of [[], ["gmail"], ["gmail", "tally"]]) {
      expect(build(tools).nodes.filter((n) => n.kind === "action")).toHaveLength(1);
    }
  });
});

describe("starterWorkflow", () => {
  it("gives a new agent a flow that works: it starts by hand, does the task and reports back", () => {
    const wf = starterWorkflow();
    expect(wf.nodes.map((n) => [n.kind, n.title])).toEqual([
      ["trigger", "Started by hand"],
      ["action", "Do the work"],
      ["notification", "Report back"],
    ]);
    // Nothing outside is connected in a new company, so nothing outside starts it or is used.
    expect(wf.nodes[0]!.config).toEqual({ source: "Started by hand", detail: "" });
    expect(wf.nodes[1]!.config).toEqual({ tool: "", instruction: "" });
    expect(wf.edges).toHaveLength(2);
    assertConnected(wf);
  });
});

describe("NODE_KINDS", () => {
  it("offers only steps that do something: a loop step is drawn when saved, and not offered", () => {
    expect(NODE_KINDS).not.toContain("loop");
    expect(NODE_KINDS).toContain("handoff");
    expect(NODE_SPECS.loop.label).toBe("Loop");
  });
});

describe("NODE_SPECS", () => {
  it("says of every kind of step what it does, and what becomes of the step's own text", () => {
    for (const [kind, spec] of Object.entries(NODE_SPECS)) {
      expect(spec.about, kind).toMatch(/\.$/);
      expect(spec.note.label, kind).toBeTruthy();
      expect(spec.note.hint, kind).toMatch(/\.$/);
    }
    // The server gives a step's text to the model for these, so the screen asks for it by what it is for.
    expect(NODE_SPECS.message.note).toMatchObject({ label: "What the email is for", place: "first" });
    expect(NODE_SPECS.notification.note).toMatchObject({ label: "What to tell them", place: "inline" });
    expect(NODE_SPECS.action.note.hint).toMatch(/The agent reads this/);
    // For these no agent reads it.
    for (const kind of ["trigger", "approval", "delay", "handoff"] as const) {
      expect(NODE_SPECS[kind].note, kind).toMatchObject({ label: "Note for your team", place: "more" });
    }
  });

  it("asks a work step first what the agent should do, then which app it is for", () => {
    expect(NODE_SPECS.action.fields.map((field) => [field.key, field.label])).toEqual([
      ["instruction", "What the agent should do"],
      ["tool", "App to use"],
      ["otherwise", "If this step cannot be done"],
    ]);
  });

  it("stops the task at a step that cannot be done, unless the step says to go on without it", () => {
    const having = Object.entries(NODE_SPECS).filter(([, spec]) => spec.fields.some((field) => field.key === "otherwise"));
    // What follows a decision or an approval depends on it, so neither can be left out by itself.
    expect(having.map(([kind]) => kind).sort()).toEqual(["action", "handoff", "message", "notification"]);
    for (const [kind, spec] of having) {
      const field = spec.fields.find((one) => one.key === "otherwise")!;
      // Folded away, and the first choice is what a workflow without a word about it does.
      expect(field, kind).toMatchObject({ more: true, options: [STOP_AND_ASK, LEAVE_IT_OUT] });
      expect(spec.defaults, kind).not.toHaveProperty("otherwise");
    }
    expect(fieldNote("action", "otherwise", {}).hint).toMatch(/^The task waits/);
    expect(fieldNote("action", "otherwise", { otherwise: LEAVE_IT_OUT }).hint).toMatch(/^The task goes on/);
    // The server's words for it (`LEAVE_IT_OUT` in `engine/plan.py`).
    expect(LEAVE_IT_OUT).toBe("Leave it out and go on");
  });
});

describe("stepSummary", () => {
  const names = { agent: (id: string) => (id === "agent-pay" ? "Payments Agent" : undefined) };
  const says = (kind: keyof typeof NODE_SPECS, config: Record<string, string>) => stepSummary({ kind, config }, names);

  it("says in one line what each kind of step will do", () => {
    expect(says("trigger", { source: "Started by hand" })).toBe("When someone gives it a task");
    expect(says("trigger", { source: "New email arrives" })).toBe("When a new email arrives");
    expect(says("action", { instruction: " Read the invoice. " })).toBe("Read the invoice.");
    expect(says("condition", { rule: "Is the amount above ₹50,000?" })).toBe("Is the amount above ₹50,000?");
    expect(says("approval", { approver: "The owner" })).toBe("Waits for the owner to approve");
    expect(says("message", { channel: "Email", send: "Send after approval" })).toBe("Writes an email. Send after approval.");
    expect(says("notification", { to: "Admins and owners", via: "Email" })).toBe("Tells admins and owners, by email too");
    expect(says("delay", { amount: "1", unit: "Hours" })).toBe("Waits 1 hour");
    expect(says("delay", { amount: "3", unit: "Days" })).toBe("Waits 3 days");
    expect(says("handoff", { agent: "agent-pay" })).toBe("Passes the task to Payments Agent");
    expect(says("loop", { over: "" })).toBe("Stops here: Opsdesk cannot repeat steps yet");
  });

  it("says what happens where nothing was filled in, and keeps what an older workflow says", () => {
    // An empty instruction is not an empty step: the agent goes by its description and by the task.
    expect(says("action", { instruction: "" })).toBe("Goes by the agent's job description and what the task asks");
    expect(says("condition", {})).toBe("No question yet");
    expect(says("approval", { approver: "Finance head" })).toBe("Waits for a manager, an admin or the owner to approve");
    expect(says("notification", {})).toBe("Tells whoever started the task");
    // A name that was typed keeps its capital.
    expect(says("notification", { to: "Operations manager" })).toBe("Tells Operations manager");
    expect(says("delay", { amount: "" })).toBe("No waiting time yet");
    expect(says("handoff", { agent: "" })).toBe("Passes the task to an agent you have not chosen yet");
    expect(says("trigger", { source: "On a schedule" })).toBe("On a schedule");
    expect(says("message", { channel: "Chat", send: "Send right away" })).toBe("Writes a draft into the task's result");
  });
});

describe("stepsFrom", () => {
  const edges = [
    { source: "a", target: "b" },
    { source: "b", target: "c" },
    { source: "b", target: "d" },
    { source: "x", target: "y" },
  ];

  it("gives a step and everything that comes after it along the lines", () => {
    expect([...stepsFrom(edges, "b")].sort()).toEqual(["b", "c", "d"]);
    expect([...stepsFrom(edges, "c")]).toEqual(["c"]);
  });

  it("ends where a line leads back, and never includes the step that is named as the exception", () => {
    const round = [...edges, { source: "d", target: "a" }];
    expect([...stepsFrom(round, "b")].sort()).toEqual(["a", "b", "c", "d"]);
    expect([...stepsFrom(round, "b", "a")].sort()).toEqual(["b", "c", "d"]);
  });
});

describe("scrollThumb", () => {
  it("is not there while every step is on screen", () => {
    expect(scrollThumb([0, 800], [-100, 900])).toBeNull();
    expect(scrollThumb([0, 800], [0, 800])).toBeNull();
    // A canvas that has no size yet.
    expect(scrollThumb([0, 800], [0, 0])).toBeNull();
  });

  it("stands where the part on screen lies among the steps, and is as long as that part", () => {
    expect(scrollThumb([0, 2000], [0, 500])).toEqual({ at: 0, size: 0.25, low: 0, high: 2000 });
    expect(scrollThumb([0, 2000], [1500, 2000])).toEqual({ at: 0.75, size: 0.25, low: 0, high: 2000 });
  });

  it("reaches as far as the part on screen when that lies beyond the steps", () => {
    expect(scrollThumb([0, 1000], [-1000, -500])).toEqual({ at: 0, size: 0.25, low: -1000, high: 1000 });
    expect(scrollThumb([0, 1000], [1500, 2000])).toEqual({ at: 0.75, size: 0.25, low: 0, high: 2000 });
  });
});

describe("fieldNote", () => {
  const sources = NODE_SPECS.trigger.fields.find((field) => field.key === "source")!.options!;

  it("says for every way to start what the details are for, or that it does not work yet", () => {
    for (const source of sources) {
      expect(fieldNote("trigger", "detail", { source }).hint, source).toBeTruthy();
    }
    expect(fieldNote("trigger", "detail", { source: "New email arrives" }).label).toBe("Only email that matches");
    expect(fieldNote("trigger", "detail", { source: "New row in a sheet" }).label).toBe("Sheet link");
    expect(fieldNote("trigger", "detail", { source: "New file in folder" })).toMatchObject({
      label: "Folder name",
      hint: expect.stringMatching(/shared under on the office computer.*Needs Local folders connected/),
    });
    // No longer offered: nothing reads a schedule from a workflow. One that was saved with it says so.
    expect(sources).not.toContain("On a schedule");
    expect(fieldNote("trigger", "detail", { source: "On a schedule" }).hint).toMatch(/does not read a schedule from here/);
    expect(fieldNote("trigger", "source", { source: "New email arrives" })).toEqual({});
  });

  it("says whom a notification step tells and how it reaches them", () => {
    const [to, via] = NODE_SPECS.notification.fields;
    expect(to!.options).toEqual([
      "Whoever started the task",
      "Managers, admins and owners",
      "Admins and owners",
      "Owners",
      "Everyone in the company",
    ]);
    for (const choice of to!.options!) expect(fieldNote("notification", "to", { to: choice }).hint, choice).toBeTruthy();
    for (const choice of via!.options!) expect(fieldNote("notification", "via", { via: choice }).hint, choice).toBeTruthy();
    expect(fieldNote("notification", "to", { to: "Whoever started the task" }).hint).toMatch(/started by itself.*tells nobody/);
    // A workflow saved before there were choices names a job title. An empty one means the first choice.
    expect(fieldNote("notification", "to", { to: "Operations manager" }).hint).toMatch(/job title, name or email address/);
    expect(fieldNote("notification", "to", { to: "" }).hint).toBe(fieldNote("notification", "to", { to: "Whoever started the task" }).hint);
    expect(via!.options).toEqual(["In-app", "Email"]);
    expect(fieldNote("notification", "via", { via: "WhatsApp" }).hint).toMatch(/cannot send WhatsApp messages/);
    expect(fieldNote("notification", "via", { via: "Email" }).hint).toMatch(/address each person signs in with/);
    expect(build().nodes.at(-1)!.config).toEqual({ to: "Whoever started the task", via: "In-app" });
  });

  it("says what each way of sending does", () => {
    const sending = NODE_SPECS.message.fields.find((field) => field.key === "send")!.options!;
    for (const send of sending) {
      expect(fieldNote("message", "send", { channel: "Email", send }).hint, send).toBeTruthy();
    }
    expect(fieldNote("message", "send", { channel: "Email", send: "Send right away" }).hint).toMatch(/waits for approval/);
    // Email is the only channel, so the step has no choice of one. It still names it for the server.
    expect(NODE_SPECS.message.fields.map((field) => field.key)).toEqual(["send", "otherwise"]);
    expect(NODE_SPECS.message.defaults.channel).toBe("Email");
    expect(fieldNote("message", "send", { channel: "Chat", send: "Send right away" }).hint).toMatch(/chat, which Opsdesk cannot send/);
  });

  it("says who decides at an approval step and what happens when nobody does", () => {
    const [approver, timeout] = NODE_SPECS.approval.fields;
    expect(approver!.options).toEqual(["Anyone who may approve", "An admin or the owner", "The owner"]);
    for (const who of approver!.options!) expect(fieldNote("approval", "approver", { approver: who }).hint, who).toBeTruthy();
    for (const wait of timeout!.options!) expect(fieldNote("approval", "timeout", { timeout: wait }).hint, wait).toBeTruthy();
    expect(fieldNote("approval", "timeout", { timeout: "Pass it up after 1 day" }).hint).toMatch(/an admin instead of a manager/);
    // A workflow from before names a job title, which the server takes as anyone who may approve.
    expect(fieldNote("approval", "approver", { approver: "Finance head" }).hint).toBe("A manager, an admin or the owner decides.");
    expect(NODE_SPECS.approval.defaults).toEqual({ approver: "Anyone who may approve", timeout: "Remind after 4 hours" });
  });
});
