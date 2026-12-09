import { describe, expect, it } from "vitest";
import type { ApprovalPolicy, Workflow } from "../types";
import { defaultWorkflow, fieldNote, NODE_SPECS } from "./workflow";

const build = (approvalPolicy: ApprovalPolicy, tools = ["gmail", "tally"]) =>
  defaultWorkflow({ description: "Post invoices", tools, approvalPolicy });

/** Every edge must connect two nodes that exist. */
const assertConnected = (wf: Workflow) => {
  const ids = new Set(wf.nodes.map((n) => n.id));
  for (const e of wf.edges) {
    expect(ids.has(e.source)).toBe(true);
    expect(ids.has(e.target)).toBe(true);
  }
};

describe("defaultWorkflow", () => {
  it("is a straight line without approval for autonomous agents", () => {
    const wf = build("autonomous");
    expect(wf.nodes.map((n) => n.kind)).toEqual(["trigger", "action", "action", "notification"]);
    expect(wf.edges).toHaveLength(3);
    assertConnected(wf);
  });

  it.each<ApprovalPolicy>(["always", "selected"])("routes through a condition and an approval for %s", (policy) => {
    const wf = build(policy);
    expect(wf.nodes.map((n) => n.kind)).toEqual(["trigger", "action", "condition", "approval", "action", "notification"]);
    const condition = wf.nodes.find((n) => n.kind === "condition")!;
    const approval = wf.nodes.find((n) => n.kind === "approval")!;
    const branches = wf.edges.filter((e) => e.source === condition.id);
    expect(branches.map((e) => e.sourceHandle).sort()).toEqual(["b0", "b1"]);
    expect(branches.find((e) => e.sourceHandle === "b0")!.target).toBe(approval.id);
    assertConnected(wf);
  });

  it("picks the trigger from the first tool", () => {
    expect(build("autonomous", ["gmail"]).nodes[0]!.title).toBe("New email arrives");
    expect(build("autonomous", []).nodes[0]!.title).toBe("Started by hand");
  });

  it("saves to the accounting or sheet tool when the agent has one", () => {
    const save = build("autonomous", ["gmail", "tally"]).nodes.find((n) => n.title === "Save the result")!;
    expect(save.config.tool).toBe("tally");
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
    expect(fieldNote("trigger", "detail", { source: "On a schedule" }).hint).toMatch(/does not read a schedule from here yet/);
    expect(fieldNote("trigger", "source", { source: "New email arrives" })).toEqual({});
  });

  it("says what each way of sending does", () => {
    const sending = NODE_SPECS.message.fields.find((field) => field.key === "send")!.options!;
    for (const send of sending) {
      expect(fieldNote("message", "send", { channel: "Email", send }).hint, send).toBeTruthy();
    }
    expect(fieldNote("message", "send", { channel: "Email", send: "Send right away" }).hint).toMatch(/waits for approval/);
    expect(fieldNote("message", "send", { channel: "Chat", send: "Send right away" }).hint).toMatch(/cannot send chat messages yet/);
  });
});
