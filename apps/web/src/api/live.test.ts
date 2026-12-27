import { waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { useSession } from "../store/useSession";
import { useStore } from "../store/useStore";
import { ASHA, eventStream, membership, mockApi, problem, signInAs } from "../test/api";
import {
  AGENT,
  answered,
  APPROVAL,
  CHAT,
  CHAT_DETAIL,
  COMPANY,
  FLOW,
  flowTask,
  OFFICE,
  PROVIDERS,
  replies,
  said,
  SETTINGS,
  TASK_DETAIL,
  WORKFLOW,
} from "../test/replies";
import { toWorkspace } from "./adapt";
import { followCompany } from "./live";

type Routes = Parameters<typeof mockApi>[0];

const state = () => useStore.getState();
const task = () => state().tasks.find((t) => t.id === "task-1")!;
const COUNTS = { body: { counts: [{ agentId: AGENT.id, status: "running", count: 1 }] } };
/** Long enough for an event to be acted on, when the point is that nothing happens. */
const pause = () => new Promise((resolve) => setTimeout(resolve, 120));

let stop = () => {};

/** Follows the loaded company. Returns the stream to send events on and the requests made. */
function follow(routes: Routes = {}) {
  const stream = eventStream();
  const calls = mockApi({ "GET /stream": stream.reply, ...routes });
  stop = followCompany(0);
  const reads = (path: string) => calls.filter((call) => call.method === "GET" && call.path === path).length;
  return { stream, calls, reads };
}

beforeEach(() => {
  const own = signInAs("owner");
  state().hydrate(own.company.id, toWorkspace(replies(), ASHA, own));
});

afterEach(() => stop());

describe("live updates", () => {
  it("shows that the screen is up to date, and stops saying so when it is closed", async () => {
    const { stream } = follow();

    await waitFor(() => expect(state().live).toBe("live"));
    expect(stream.open).toBe(1);

    stop();

    expect(state().live).toBe("off");
    expect(stream.open).toBe(0);
  });

  it("reads a task again when someone else changed it, with its log and the new totals", async () => {
    const { stream, reads } = follow({
      "GET /tasks/task-1": { body: { ...TASK_DETAIL, status: "running", progress: 60 } },
      "GET /tasks/summary": COUNTS,
    });
    await waitFor(() => expect(state().live).toBe("live"));

    stream.send("task.updated", { id: "task-1", actor: "user-vikram" });

    await waitFor(() => expect(task()).toMatchObject({ status: "running", progress: 60, logLoaded: true }));
    expect(task().log).toHaveLength(2);
    await waitFor(() => expect(state().taskCounts).toEqual(COUNTS.body.counts));
    expect(reads("/tasks/task-1")).toBe(1);
  });

  it("shows what an agent is doing at a step as it says so, without reading the task", async () => {
    const at = (state: "current" | "done") => ({
      ...TASK_DETAIL,
      status: "running" as const,
      steps: TASK_DETAIL.steps.map((step) => (step.id === "s2" ? { ...step, state } : step)),
    });
    let now = at("current");
    const { stream, reads } = follow({ "GET /tasks/task-1": () => ({ body: now }), "GET /tasks/summary": COUNTS });
    stream.send("task.updated", { id: "task-1" });
    await waitFor(() => expect(task().status).toBe("running"));

    stream.send("task.doing", { id: "task-1", step: "s2", text: "Reading “bill.pdf”" });
    await waitFor(() => expect(task().steps[1]!.doing).toBe("Reading “bill.pdf”"));
    // Not for a step that is over, one that is not known here, or a task that is not.
    stream.send("task.doing", { id: "task-1", step: "s1", text: "Late" });
    stream.send("task.doing", { id: "task-1", step: "s9", text: "Late" });
    stream.send("task.doing", { id: "task-9", step: "s2", text: "Late" });
    await pause();
    expect(task().steps.map((step) => step.doing)).toEqual([undefined, "Reading “bill.pdf”"]);
    expect(reads("/tasks/task-1")).toBe(1);

    // When the step is done, the task is read again and the line goes with it.
    now = at("done");
    stream.send("task.updated", { id: "task-1" });
    await waitFor(() => expect(task().steps[1]).toMatchObject({ state: "done", doing: undefined }));
  });

  it("adds a task that was created elsewhere", async () => {
    const made = { ...TASK_DETAIL, id: "task-2", ref: "ACC-7843", title: "Call the bank", status: "queued" as const };
    const { stream } = follow({ "GET /tasks/task-2": { body: made }, "GET /tasks/summary": COUNTS });

    stream.send("task.created", { id: "task-2" });

    await waitFor(() => expect(state().tasks.map((t) => t.id)).toEqual(["task-2", "task-1"]));
  });

  it("reads once for several events about the same thing", async () => {
    const { stream, reads } = follow({ "GET /tasks/task-1": { body: TASK_DETAIL }, "GET /tasks/summary": COUNTS });
    await waitFor(() => expect(state().live).toBe("live"));

    stream.send("task.updated", { id: "task-1" });
    stream.send("task.updated", { id: "task-1" });
    stream.send("task.updated", { id: "task-1" });
    await waitFor(() => expect(task().logLoaded).toBe(true));
    await pause();

    expect(reads("/tasks/task-1")).toBe(1);
    expect(reads("/tasks/summary")).toBe(1);
  });

  it("reads again when another event comes while the first read is on its way", async () => {
    let release = () => {};
    const held = new Promise<void>((resolve) => (release = resolve));
    let asked = 0;
    const { stream } = follow({
      "GET /tasks/task-1": async () => {
        asked += 1;
        if (asked === 1) await held;
        return { body: { ...TASK_DETAIL, progress: asked === 1 ? 10 : 90 } };
      },
      "GET /tasks/summary": COUNTS,
    });

    stream.send("task.updated", { id: "task-1" });
    await waitFor(() => expect(asked).toBe(1));
    stream.send("task.updated", { id: "task-1" });
    await pause();
    expect(asked).toBe(1);
    release();

    await waitFor(() => expect(task().progress).toBe(90));
    expect(asked).toBe(2);
  });

  it("waits for a save from this browser before it reads the same task", async () => {
    let release = () => {};
    const held = new Promise<void>((resolve) => (release = resolve));
    const paused = { ...TASK_DETAIL, status: "paused" as const };
    const { stream, reads } = follow({
      "POST /tasks/task-1/actions": async () => {
        await held;
        return { body: { task: paused, approvals: [] } };
      },
      "GET /tasks/task-1": { body: { ...paused, progress: 45 } },
      "GET /tasks/summary": COUNTS,
    });
    useStore.setState((s) => ({ tasks: s.tasks.map((t) => ({ ...t, status: "running" as const })) }));

    const saving = state().runTaskAction("task-1", "pause");
    stream.send("task.updated", { id: "task-1" });
    await pause();

    // What the person just did stays on screen, and nothing is read that the save would overwrite.
    expect(task().status).toBe("paused");
    expect(reads("/tasks/task-1")).toBe(0);

    release();
    await saving;

    await waitFor(() => expect(task().progress).toBe(45));
    expect(reads("/tasks/task-1")).toBe(1);
  });

  it("drops what it read when another company was opened meanwhile", async () => {
    let release = () => {};
    const held = new Promise<void>((resolve) => (release = resolve));
    const { stream, reads } = follow({
      "GET /tasks/task-1": async () => {
        await held;
        return { body: { ...TASK_DETAIL, status: "running" } };
      },
      "GET /tasks/summary": COUNTS,
    });
    stream.send("task.updated", { id: "task-1" });
    await waitFor(() => expect(reads("/tasks/task-1")).toBe(1));

    stop();
    const acme = membership("owner", "Acme Traders", "company-acme");
    state().hydrate(acme.company.id, toWorkspace({ ...replies(), tasks: [], approvals: [] }, ASHA, acme));
    release();
    await pause();

    expect(state().tasks).toEqual([]);
  });

  it("shows a decision that someone else made", async () => {
    const { stream } = follow({
      "GET /approvals/approval-1": {
        body: { ...APPROVAL, status: "approved", decidedBy: "user-vikram", decidedAt: "2026-12-08T06:30:00Z" },
      },
    });

    stream.send("approval.decided", { id: "approval-1", taskId: "task-1" });

    await waitFor(() => expect(state().approvals[0]).toMatchObject({ status: "approved", decidedAt: "2026-12-08T06:30:00Z" }));
  });

  it("reads the agents again, with their counters, when a task was finished elsewhere", async () => {
    const { stream } = follow({
      "GET /tasks/task-1": { body: { ...TASK_DETAIL, status: "completed", progress: 100 } },
      "GET /tasks/summary": COUNTS,
      "GET /agents": { body: [{ ...AGENT, stats: { ...AGENT.stats, completedToday: 4 } }] },
      "GET /workflows": { body: [WORKFLOW] },
    });
    stream.send("task.updated", { id: "task-1" });

    await waitFor(() => expect(state().agents[0]!.stats.completedToday).toBe(4));
    expect(task().status).toBe("completed");
  });

  it("reads the flows again when one was saved elsewhere, and when one of their tasks finished", async () => {
    const { stream } = follow({
      "GET /flows": { body: [{ ...FLOW, name: "Bills from suppliers", version: 4 }] },
    });
    stream.send("flow.updated", { id: FLOW.id });
    await waitFor(() => expect(state().flows).toEqual([expect.objectContaining({ name: "Bills from suppliers", version: 4 })]));
  });

  it("counts a flow's finished tasks again when one of them finishes", async () => {
    const done = { ...flowTask("task-1", 3), status: "completed" as const, events: [] };
    const { stream } = follow({
      "GET /tasks/task-1": { body: done },
      "GET /tasks/summary": COUNTS,
      "GET /agents": { body: [AGENT] },
      "GET /workflows": { body: [WORKFLOW] },
      "GET /flows": { body: [{ ...FLOW, finishedThisWeek: 5 }] },
    });
    stream.send("task.updated", { id: "task-1" });
    await waitFor(() => expect(state().flows[0]?.finishedThisWeek).toBe(5));
  });

  it("reads the list a changed thing belongs to: agents, repeating tasks, settings, the company", async () => {
    const schedule = replies().schedules[0]!;
    const { stream } = follow({
      "GET /agents": { body: [{ ...AGENT, name: "Books", version: AGENT.version + 1 }] },
      "GET /workflows": { body: [WORKFLOW] },
      "GET /schedules": { body: [{ ...schedule, paused: true }] },
      "GET /settings": { body: { ...SETTINGS, version: SETTINGS.version + 1, defaultProvider: "openai" } },
      // Someone saved a key: that is a change to the settings too.
      "GET /providers": { body: [{ ...PROVIDERS[0]!, hasKey: true, keyHint: "7Qx4", keySavedAt: "2026-12-08T06:30:00Z" }] },
      "GET /company": { body: { ...COMPANY, name: "Northstar Wholesale" } },
      "GET /integrations": { body: [] },
      "GET /devices": { body: [OFFICE] },
    });

    stream.send("agent.updated", { id: AGENT.id });
    stream.send("agents.reordered", {});
    stream.send("schedule.updated", { id: schedule.id });
    stream.send("settings.updated", {});
    stream.send("department.created", { id: "dep-9" });
    stream.send("integration.connected", { id: "int-tally" });
    stream.send("device.paired", { id: OFFICE.id });

    await waitFor(() => expect(state().agents[0]!.name).toBe("Books"));
    await waitFor(() => expect(state().schedules[0]!.paused).toBe(true));
    await waitFor(() => expect(state().settings.defaultProvider).toBe("openai"));
    await waitFor(() =>
      expect(state().providers).toEqual([expect.objectContaining({ provider: "claude", hasKey: true, keyHint: "7Qx4" })]),
    );
    await waitFor(() => expect(state().company.name).toBe("Northstar Wholesale"));
    await waitFor(() => expect(state().integrations).toEqual([]));
    await waitFor(() =>
      expect(state().office).toMatchObject({ name: "OFFICE-PC", online: true, folders: [{ name: "Invoices" }, { name: "Statements" }] }),
    );
    // The person's own name and role, which the company's reply does not carry, stay.
    expect(state().company.user).toMatchObject({ email: ASHA.email });
  });

  it("puts a new line on top of the feed without asking the server", async () => {
    const { stream, calls } = follow();
    const line = {
      id: "act-2",
      at: "2026-12-08T06:30:00Z",
      type: "task",
      agentId: AGENT.id,
      taskId: "task-1",
      message: "Paused by Vikram",
      outcome: "info",
    };

    stream.send("activity.created", { id: "act-2", activity: line });
    stream.send("activity.created", { id: "act-2", activity: line });

    await waitFor(() => expect(state().activity.map((e) => e.id)).toEqual(["act-2", "act-1"]));
    expect(state().activity[0]).toMatchObject({ message: "Paused by Vikram", agentId: AGENT.id });
    expect(calls.filter((call) => call.path !== "/stream")).toEqual([]);
  });

  it("shows a chat message sent from another window, and removes a chat deleted there", async () => {
    const { stream } = follow({ "GET /chats/chat-1": { body: CHAT_DETAIL } });

    stream.send("chat.message", { id: "chat-1" });

    await waitFor(() => expect(state().chats[0]).toMatchObject({ id: "chat-1", messagesLoaded: true }));
    expect(state().chats[0]!.messages.map((m) => m.id)).toEqual(["m1", "m2"]);

    stream.send("chat.deleted", { id: "chat-1" });

    await waitFor(() => expect(state().chats).toEqual([]));
  });

  it("writes an answer as its pieces arrive, without reading the chat", async () => {
    const writing = { ...CHAT, messages: [said("m1", "Is the rent paid?"), answered("m2", "", { state: "writing", replyTo: "m1" })] };
    const { stream, reads } = follow({ "GET /chats/chat-1": { body: writing } });
    stream.send("chat.message", { id: "chat-1" });
    await waitFor(() => expect(state().chats[0]!.messages).toHaveLength(2));

    stream.send("chat.delta", { id: "chat-1", message: "m2", at: 0, text: "The rent" });
    stream.send("chat.delta", { id: "chat-1", message: "m2", at: 8, text: " is paid." });

    await waitFor(() => expect(state().chats[0]!.messages[1]).toMatchObject({ text: "The rent is paid.", state: "writing" }));
    await pause();
    expect(reads("/chats/chat-1")).toBe(1);
  });

  it("reads the chat again when pieces of an answer were missed", async () => {
    let saved = "";
    const { stream, reads } = follow({
      "GET /chats/chat-1": () => ({
        body: { ...CHAT, messages: [said("m1", "Is the rent paid?"), answered("m2", saved, { state: "writing", replyTo: "m1" })] },
      }),
    });
    stream.send("chat.message", { id: "chat-1" });
    await waitFor(() => expect(state().chats[0]!.messages).toHaveLength(2));

    // The connection was away for the first pieces. The server has saved the text so far.
    saved = "The rent is";
    stream.send("chat.delta", { id: "chat-1", message: "m2", at: 11, text: " paid." });

    await waitFor(() => expect(state().chats[0]!.messages[1]!.text).toBe("The rent is"));
    expect(reads("/chats/chat-1")).toBe(2);

    // A piece that says nothing this page understands changes nothing.
    stream.send("chat.delta", { id: "chat-1", message: "m2" });
    stream.send("chat.delta", { id: "chat-1", message: "m2", at: 11, text: " paid." });
    await waitFor(() => expect(state().chats[0]!.messages[1]!.text).toBe("The rent is paid."));
    expect(reads("/chats/chat-1")).toBe(2);
  });

  it("removes a chat that is gone by the time it is read", async () => {
    const { stream } = follow({ "GET /chats/chat-1": problem(404, "not-found", "This chat does not exist.") });

    stream.send("chat.message", { id: "chat-1" });

    await waitFor(() => expect(state().chats).toEqual([]));
    expect(state().reloads).toBe(0);
  });

  it("tells the team list to load again, and reads the person's own account when the change is about them", async () => {
    const admin = { ...membership("admin"), title: "Accounts lead" };
    const { stream, reads } = follow({
      "GET /me": { body: { user: ASHA, memberships: [admin] } },
      "GET /company": { body: COMPANY },
    });

    stream.send("invitation.created", {});
    await waitFor(() => expect(state().teamChanges).toBe(1));
    stream.send("member.updated", { id: "user-vikram" });
    await waitFor(() => expect(state().teamChanges).toBe(2));
    await pause();
    expect(reads("/me")).toBe(0);

    stream.send("member.updated", { id: ASHA.id });

    await waitFor(() => expect(useSession.getState().memberships[0]?.role).toBe("admin"));
    expect(useSession.getState().memberships[0]?.permissions).not.toContain("billing.manage");
    await waitFor(() => expect(state().company.user.role).toBe("Accounts lead"));
  });

  it("tells the knowledge list to load again", async () => {
    const { stream } = follow();

    stream.send("knowledge.suggested", { id: "note-1" });

    await waitFor(() => expect(state().knowledgeChanges).toBe(1));
  });

  it("tells the improvements list to load again", async () => {
    const { stream } = follow();

    stream.send("improvement.suggested", { id: "improvement-1" });

    await waitFor(() => expect(state().improvementChanges).toBe(1));
  });

  it("tells the lists of skills and MCP servers to load again, and reads which agents still have them", async () => {
    const { stream, reads } = follow({
      "GET /agents": { body: [{ ...AGENT, skills: ["skill-1"] }] },
      "GET /workflows": { body: [WORKFLOW] },
    });

    stream.send("skill.deleted", { id: "skill-2" });
    await waitFor(() => expect(state().skillChanges).toBe(1));
    await waitFor(() => expect(state().agents[0]?.skills).toEqual(["skill-1"]));
    expect(state().serverChanges).toBe(0);

    stream.send("server.updated", { id: "server-1" });
    await waitFor(() => expect(state().serverChanges).toBe(1));
    await waitFor(() => expect(reads("/agents")).toBe(2));
  });

  it("tells the page of a proposed team to load again", async () => {
    const { stream } = follow();

    stream.send("team.updated", { id: "plan-1" });

    await waitFor(() => expect(state().teamPlanChanges).toBe(1));
  });

  it("ignores an event it does not know", async () => {
    const { stream, calls } = follow();
    await waitFor(() => expect(state().live).toBe("live"));

    stream.send("report.ready", { id: "report-1" });
    stream.send("task.updated", {});
    await pause();

    expect(calls.filter((call) => call.path !== "/stream")).toEqual([]);
  });

  it("loads everything again once it is connected, when a read failed in between", async () => {
    const { stream } = follow({
      "GET /tasks/task-1": problem(500, "internal-error", "Something went wrong on our side."),
      "GET /tasks/summary": COUNTS,
    });
    await waitFor(() => expect(state().live).toBe("live"));

    stream.send("task.updated", { id: "task-1" });
    await pause();
    expect(state().reloads).toBe(0);
    stream.end();

    await waitFor(() => expect(state().reloads).toBe(1), { timeout: 2000 });
    expect(state().toasts).toEqual([]);
  });

  it("loads everything again when the server no longer has the events it missed", async () => {
    const { stream } = follow();
    await waitFor(() => expect(state().live).toBe("live"));

    stream.reset();

    await waitFor(() => expect(state().reloads).toBe(1));
  });

  it("reads the account again when the server refuses the stream", async () => {
    const acme = membership("owner", "Acme Traders", "company-acme");
    const calls = mockApi({
      "GET /stream": problem(403, "forbidden", "You are not a member of this company."),
      // Removed from the company this screen shows.
      "GET /me": { body: { user: ASHA, memberships: [acme] } },
    });

    stop = followCompany(0);

    await waitFor(() => expect(useSession.getState().companyId).toBe("company-acme"));
    expect(state().live).toBe("ended");
    expect(calls.map((call) => call.path)).toEqual(["/stream", "/me"]);
  });
});
