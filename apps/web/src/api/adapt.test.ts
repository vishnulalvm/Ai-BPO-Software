import { describe, expect, it } from "vitest";
import { ASHA, membership } from "../test/api";
import { AGENT, CHAT_DETAIL, TASK_DETAIL, USAGE, answered, emptyReplies, file, replies, said } from "../test/replies";
import { toAgent, toChatMessages, toTaskLog, toUsage, toWorkspace } from "./adapt";

const workspace = () => toWorkspace(replies(), ASHA, membership("manager"));

describe("toWorkspace", () => {
  it("counts money in rupees", () => {
    const { approvals, settings, usage } = workspace();

    expect(approvals[0]?.amount).toBe(184_500.5);
    expect(settings.approvalRules.map((rule) => rule.threshold)).toEqual([50_000, undefined]);
    expect(usage.cost).toBe(3180);
  });

  it("gives each agent its workflow and leaves the others without one", () => {
    const data = replies();
    data.agents.push({ ...AGENT, id: "agent-sales", name: "Sales agent" });

    const { agents } = toWorkspace(data, ASHA, membership("manager"));

    expect(agents[0]?.workflow?.nodes.map((node) => node.title)).toEqual(["A bill arrives", "Above the limit?"]);
    expect(agents[0]?.workflow?.nodes[1]).toMatchObject({ branches: ["Yes", "No"], config: {} });
    expect(agents[0]?.workflow?.nodes[1]).not.toHaveProperty("showOnNode", null);
    expect(agents[1]?.workflow).toBeUndefined();
  });

  it("lists tasks with their steps and hand-offs, and leaves the log for later", () => {
    const task = workspace().tasks[0];

    expect(task).toMatchObject({ id: "task-1", ref: "ACC-7842", log: [], logLoaded: false });
    expect(task?.steps.map((step) => step.state)).toEqual(["done", "current"]);
    expect(task?.handoffs).toEqual([{ id: "h1", from: "agent-purchase", to: "agent-accounts", at: "2026-12-01T06:00:00Z", by: "agent" }]);
    // Empty lists and nulls are left out, as the screens expect.
    expect(task).not.toHaveProperty("route", []);
    expect(task?.failure).toBeUndefined();
  });

  it("says how each AI provider stands, without the nulls", () => {
    const data = replies();
    data.providers[1] = {
      ...data.providers[1]!,
      hasKey: true,
      keyHint: "7Qx4",
      keySavedAt: "2026-12-08T06:30:00Z",
      problem: "Add your key.",
    };

    const { providers } = toWorkspace(data, ASHA, membership("owner"));

    expect(providers[0]).toEqual({ provider: "claude", hasKey: false, ready: true });
    expect(providers[1]).toEqual({
      provider: "openai",
      hasKey: true,
      keyHint: "7Qx4",
      keySavedAt: "2026-12-08T06:30:00Z",
      ready: false,
      problem: "Add your key.",
    });
  });

  it("lists chats without their messages", () => {
    expect(workspace().chats[0]).toMatchObject({ title: "Chase overdue invoices", messages: [], messagesLoaded: false });
  });

  it("names the signed-in person and their role in this company", () => {
    expect(workspace().company.user).toEqual({ name: "Asha Menon", email: "asha@northstar.example", role: "Manager" });
    expect(toWorkspace(replies(), ASHA, { ...membership("owner"), title: "Finance head" }).company.user.role).toBe("Finance head");
  });

  it("handles a company with nothing in it", () => {
    const empty = toWorkspace(emptyReplies(), ASHA, membership("owner"));

    expect(empty).toMatchObject({ agents: [], tasks: [], approvals: [], chats: [], schedules: [] });
    expect(empty.usage).toMatchObject({ actionsUsed: 0, actionsLimit: null, byAgent: [] });
  });
});

describe("toAgent", () => {
  it("falls back to a plain icon and colour for ones this build does not know", () => {
    expect(toAgent({ ...AGENT, icon: "rocket", hue: "ultraviolet" })).toMatchObject({ icon: "file", hue: "slate" });
  });

  it("keeps the reference prefix and has an empty time when the agent has done nothing yet", () => {
    expect(toAgent({ ...AGENT, lastActivityAt: null })).toMatchObject({ taskPrefix: "ACC", lastActivityAt: "" });
  });
});

describe("toUsage", () => {
  it("names the month in the company's time zone", () => {
    // 30 November 18:30 UTC is the first minute of December in India.
    expect(toUsage(USAGE, "Asia/Kolkata").periodLabel).toBe("December 2026");
  });

  it("still names a month when the time zone is not a real one", () => {
    expect(toUsage(USAGE, "Mars/Olympus").periodLabel).toMatch(/2026$/);
  });

  it("leaves out actions that belong to no agent", () => {
    const usage = toUsage({ ...USAGE, byAgent: [...USAGE.byAgent, { agentId: null, actions: 5, costMinor: 100 }] }, "Asia/Kolkata");

    expect(usage.byAgent).toEqual([{ agentId: "agent-accounts", actions: 1240 }]);
  });
});

describe("details", () => {
  it("maps a task's log", () => {
    expect(toTaskLog(TASK_DETAIL.events).map((event) => event.message)).toEqual(["Task created from an email", "Approval requested"]);
  });

  it("maps a chat's messages and drops empty fields", () => {
    const [mine, reply] = toChatMessages(CHAT_DETAIL.messages);

    expect(mine).toEqual({
      id: "m1",
      at: "2026-12-01T06:00:00Z",
      role: "user",
      text: "Chase the overdue invoices",
      state: "done",
      agentIds: ["agent-accounts"],
    });
    expect(reply).toMatchObject({ role: "agent", agentId: "agent-accounts", taskId: "task-1", state: "done" });
    expect(reply).not.toHaveProperty("agentIds", expect.anything());
  });

  it("keeps where an answer is, and a message's files", () => {
    const [mine, reply] = toChatMessages([
      said("m1", "", { files: [file("f1", "invoice.pdf"), file("f2", "old.png", { status: "removed", kind: "image", pages: null })] }),
      answered("m2", "Claude is busy.", { state: "failed", replyTo: "m1" }),
    ]);

    expect(mine!.attachments).toEqual([
      { id: "f1", name: "invoice.pdf", size: 184_320, status: "ready", kind: "pdf", pages: 2 },
      { id: "f2", name: "old.png", size: 184_320, status: "removed", kind: "image" },
    ]);
    expect(reply).toMatchObject({ state: "failed", text: "Claude is busy." });
    expect(reply!.attachments).toBeUndefined();
    expect(reply).not.toHaveProperty("agentIds", []);
  });
});
