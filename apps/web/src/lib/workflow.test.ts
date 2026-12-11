import { describe, expect, it } from "vitest";
import type { Workflow } from "../types";
import { defaultWorkflow, fieldNote, NODE_SPECS } from "./workflow";

const build = (tools = ["gmail", "tally"]) => defaultWorkflow({ description: "Post invoices", tools });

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
    expect(wf.nodes.map((n) => n.kind)).toEqual(["trigger", "action", "action", "notification"]);
    expect(wf.nodes.map((n) => n.title)).toEqual(["New email arrives", "Do the work", "Save the result", "Report back"]);
    expect(wf.edges).toHaveLength(3);
    assertConnected(wf);
  });

  it("picks the trigger from the first tool", () => {
    expect(build(["gmail"]).nodes[0]!.title).toBe("New email arrives");
    expect(build([]).nodes[0]!.title).toBe("Started by hand");
  });

  it("saves to the accounting or sheet tool when the agent has one", () => {
    const save = build(["gmail", "tally"]).nodes.find((n) => n.title === "Save the result")!;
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
    expect(fieldNote("notification", "via", { via: "WhatsApp" }).hint).toMatch(/cannot send WhatsApp messages yet/);
    expect(fieldNote("notification", "via", { via: "Email" }).hint).toMatch(/address each person signs in with/);
    expect(build().nodes.at(-1)!.config).toEqual({ to: "Whoever started the task", via: "In-app" });
  });

  it("says what each way of sending does", () => {
    const sending = NODE_SPECS.message.fields.find((field) => field.key === "send")!.options!;
    for (const send of sending) {
      expect(fieldNote("message", "send", { channel: "Email", send }).hint, send).toBeTruthy();
    }
    expect(fieldNote("message", "send", { channel: "Email", send: "Send right away" }).hint).toMatch(/waits for approval/);
    expect(fieldNote("message", "send", { channel: "Chat", send: "Send right away" }).hint).toMatch(/cannot send chat messages yet/);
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
