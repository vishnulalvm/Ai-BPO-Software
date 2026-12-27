import { beforeEach, describe, expect, it, vi } from "vitest";
import { toApproval, toChatMessages, toFile, toWorkspace } from "../api/adapt";
import type { Schemas } from "../lib/api";
import { ASHA, mockApi, problem, signInAs } from "../test/api";
import { AGENT, APPROVAL, CHAT, COMPANY, PROVIDERS, SETTINGS, TASK_DETAIL, WORKFLOW, answered, file, replies, said } from "../test/replies";
import { useSession } from "./useSession";
import { saving, savesSettled, useStore } from "./useStore";

const AT = "2026-12-08T06:00:00Z";
const state = () => useStore.getState();
const task = (id = "task-1") => state().tasks.find((t) => t.id === id)!;
const approval = () => state().approvals.find((a) => a.id === "approval-1")!;
const agent = () => state().agents.find((a) => a.id === AGENT.id)!;
const lastToast = () => state().toasts.at(-1);

/** The task as the server would send it back after a change, with new lines at the end of its log. */
const stored = (changes: Partial<Schemas["TaskDetail"]>, ...lines: string[]): Schemas["TaskDetail"] => ({
  ...TASK_DETAIL,
  updatedAt: AT,
  ...changes,
  events: [...TASK_DETAIL.events, ...lines.map((message, i) => ({ id: `new-${i}`, at: AT, message, tone: "info" as const }))],
});

const decided = (status: "approved" | "rejected", comment: string | null = null): Schemas["ApprovalOut"] => ({
  ...APPROVAL,
  status,
  decidedAt: AT,
  decidedBy: "user-asha",
  comment,
});

const DOWN = problem(500, "internal-error", "Something went wrong on our side. Try again in a moment.");

beforeEach(() => {
  const own = signInAs("owner");
  state().hydrate(own.company.id, toWorkspace(replies(), ASHA, own));
});

describe("decideApproval", () => {
  it("shows the decision at once, then what the server stored", async () => {
    const calls = mockApi({
      "POST /approvals/approval-1/decision": {
        body: {
          task: stored({ status: "running", progress: 100 }, "Approved by Asha Menon: “looks right”"),
          approvals: [decided("approved", "looks right")],
        },
      },
    });

    const saving = state().decideApproval("approval-1", "approved", "  looks right  ");

    // Before the server answers.
    expect(approval()).toMatchObject({ status: "approved", comment: "looks right" });
    expect(task().status).toBe("running");

    await saving;

    expect(calls).toHaveLength(1);
    expect(calls[0]!.body).toEqual({ decision: "approved", comment: "looks right" });
    expect(calls[0]!.headers.get("Idempotency-Key")).toMatch(/^[0-9a-f-]{36}$/);
    expect(task()).toMatchObject({ status: "running", progress: 100, logLoaded: true });
    expect(task().log.at(-1)?.message).toBe("Approved by Asha Menon: “looks right”");
    expect(approval().decidedAt).toBe(AT);
    expect(lastToast()).toMatchObject({ tone: "success", message: "Approved: Pay Sharma Traders" });
  });

  it("leaves a request that needs two people open after the first yes", async () => {
    const two: Schemas["ApprovalOut"] = { ...APPROVAL, approver: "admin", needed: 2 };
    const mine = { userId: "user-asha", name: "Asha Menon", approved: true, comment: null, decidedAt: AT };
    state().receiveApprovals([toApproval(two)]);
    mockApi({
      "POST /approvals/approval-1/decision": {
        body: { task: stored({}, "Approved by Asha Menon. 1 more approval needed"), approvals: [{ ...two, decisions: [mine] }] },
      },
    });
    const waiting = task().status;

    const saving = state().decideApproval("approval-1", "approved");

    // Nothing is shown as decided, before or after the server answers.
    expect(approval().status).toBe("pending");
    expect(task().status).toBe(waiting);
    await saving;
    expect(approval()).toMatchObject({ status: "pending", needed: 2, decisions: [{ name: "Asha Menon", approved: true }] });
    expect(task().status).toBe(waiting);
    expect(lastToast()).toMatchObject({ tone: "info", message: "Approved: Pay Sharma Traders. It needs a second person." });
  });

  it("puts everything back and says why when the server fails", async () => {
    mockApi({ "POST /approvals/approval-1/decision": DOWN });
    const before = { approval: approval(), task: task() };

    const saving = state().decideApproval("approval-1", "rejected");
    expect(approval().status).toBe("rejected");
    expect(task().status).toBe("rejected");
    await saving;

    expect(approval()).toEqual(before.approval);
    expect(task()).toEqual(before.task);
    expect(lastToast()).toMatchObject({ tone: "failure", message: "Something went wrong on our side. Try again in a moment." });
    expect(state().reloads).toBe(0);
  });

  it("loads the company again when someone else decided first", async () => {
    mockApi({
      "POST /approvals/approval-1/decision": problem(409, "already-decided", "This request was already approved. Nothing was changed."),
    });

    await state().decideApproval("approval-1", "rejected");

    expect(approval().status).toBe("pending");
    expect(lastToast()?.message).toBe("This request was already approved. Nothing was changed.");
    expect(state().reloads).toBe(1);
  });

  it("ignores a request that is already decided", async () => {
    const calls = mockApi({});
    useStore.setState({ approvals: [{ ...approval(), status: "approved" }] });

    await state().decideApproval("approval-1", "rejected");

    expect(calls).toHaveLength(0);
  });

  it("sends a decision again with the same key when the connection dropped", async () => {
    let attempts = 0;
    const calls = mockApi({
      "POST /approvals/approval-1/decision": () => {
        attempts += 1;
        if (attempts === 1) throw new TypeError("Failed to fetch");
        return { body: { task: stored({ status: "running" }), approvals: [decided("approved")] } };
      },
    });

    await state().decideApproval("approval-1", "approved");

    expect(calls).toHaveLength(2);
    expect(calls[1]!.headers.get("Idempotency-Key")).toBe(calls[0]!.headers.get("Idempotency-Key"));
    expect(approval().status).toBe("approved");
  });
});

describe("runTaskAction", () => {
  beforeEach(() => useStore.setState({ tasks: [{ ...task(), status: "running" }], approvals: [] }));

  it("pauses a task", async () => {
    const calls = mockApi({
      "POST /tasks/task-1/actions": { body: { task: stored({ status: "paused" }, "Paused by Asha Menon"), approvals: [] } },
    });

    const saving = state().runTaskAction("task-1", "pause");
    expect(task().status).toBe("paused");
    await saving;

    expect(calls[0]!.body).toEqual({ action: "pause" });
    expect(task().log.at(-1)?.message).toBe("Paused by Asha Menon");
    expect(lastToast()?.message).toBe("Task paused");
  });

  it("goes back to the status the task had when the server refuses", async () => {
    mockApi({ "POST /tasks/task-1/actions": problem(409, "illegal-transition", "This task is completed, so it cannot be paused.") });

    await state().runTaskAction("task-1", "pause");

    expect(task().status).toBe("running");
    expect(lastToast()).toMatchObject({ tone: "failure", message: "This task is completed, so it cannot be paused." });
    expect(state().reloads).toBe(1);
  });

  it("sends quick changes one at a time, in order, and ends on the last reply", async () => {
    const order: string[] = [];
    mockApi({
      "POST /tasks/task-1/actions": (call) => {
        const { action } = call.body as { action: string };
        order.push(action);
        return { body: { task: stored({ status: action === "pause" ? "paused" : "running" }, action), approvals: [] } };
      },
    });

    const first = state().runTaskAction("task-1", "pause");
    const second = state().runTaskAction("task-1", "resume");
    expect(task().status).toBe("running"); // both shown already
    await Promise.all([first, second]);

    expect(order).toEqual(["pause", "resume"]);
    expect(task().status).toBe("running");
    expect(task().log.at(-1)?.message).toBe("resume");
  });

  it("goes back to what the server last confirmed when the second of two changes fails", async () => {
    mockApi({
      "POST /tasks/task-1/actions": (call) =>
        (call.body as { action: string }).action === "pause" ? { body: { task: stored({ status: "paused" }), approvals: [] } } : DOWN,
    });

    await Promise.all([state().runTaskAction("task-1", "pause"), state().runTaskAction("task-1", "resume")]);

    expect(task().status).toBe("paused");
  });

  it("closes the approval request of a task that is cancelled while it waits", async () => {
    useStore.setState({
      tasks: [{ ...task(), status: "waiting_approval" }],
      approvals: [toWorkspace(replies(), ASHA, signInAs("owner")).approvals[0]!],
    });
    mockApi({
      "POST /tasks/task-1/actions": {
        body: { task: stored({ status: "cancelled" }), approvals: [decided("rejected", "The task was cancelled by Asha Menon.")] },
      },
    });

    const saving = state().runTaskAction("task-1", "cancel");
    expect(approval().status).toBe("rejected");
    await saving;

    expect(task().status).toBe("cancelled");
    expect(approval().comment).toBe("The task was cancelled by Asha Menon.");
  });

  it("reopens the request when the cancel did not go through", async () => {
    useStore.setState({
      tasks: [{ ...task(), status: "waiting_approval" }],
      approvals: [toWorkspace(replies(), ASHA, signInAs("owner")).approvals[0]!],
    });
    mockApi({ "POST /tasks/task-1/actions": DOWN });

    await state().runTaskAction("task-1", "cancel");

    expect(approval().status).toBe("pending");
    expect(task().status).toBe("waiting_approval");
  });
});

describe("setTaskPriority and handoffTask", () => {
  it("saves a new priority and skips one that is not new", async () => {
    const calls = mockApi({ "PATCH /tasks/task-1": { body: stored({ priority: "urgent" }, "Priority set to Urgent by Asha Menon") } });

    await state().setTaskPriority("task-1", "high"); // already high
    await state().setTaskPriority("task-1", "urgent");

    expect(calls).toHaveLength(1);
    expect(calls[0]!.body).toEqual({ priority: "urgent" });
    expect(task().priority).toBe("urgent");
    expect(lastToast()?.message).toBe("Priority set to Urgent");
  });

  it("hands a task to another agent", async () => {
    const other = { ...agent(), id: "agent-purchase", name: "Purchase agent" };
    useStore.setState({ agents: [agent(), other], tasks: [{ ...task(), status: "running" }] });
    const calls = mockApi({ "POST /tasks/task-1/handoff": { body: stored({ agentId: other.id, status: "queued", progress: 0 }) } });

    const saving = state().handoffTask("task-1", other.id, { note: "  Vendor must reship.  " });
    expect(task()).toMatchObject({ agentId: other.id, status: "queued", progress: 0 });
    await saving;

    expect(calls[0]!.body).toEqual({ toAgentId: other.id, note: "Vendor must reship." });
    expect(lastToast()?.message).toBe("Handed to Purchase agent");
  });

  it("does not hand off a task that waits for approval", async () => {
    const other = { ...agent(), id: "agent-purchase", name: "Purchase agent" };
    useStore.setState({ agents: [agent(), other] });
    const calls = mockApi({});

    await state().handoffTask("task-1", other.id);

    expect(calls).toHaveLength(0);
    expect(lastToast()?.message).toBe("Approve or reject the pending request before handing this task off");
  });
});

describe("addTask", () => {
  const input = { title: "Reconcile November", description: "", agentId: AGENT.id, priority: "high" as const };

  it("adds the task the server made, at the top, with its log", async () => {
    const made = stored({ id: "task-2", ref: "ACC-7843", title: "Reconcile November", status: "queued" }, "Task created by Asha Menon");
    const calls = mockApi({ "POST /tasks": { status: 201, body: made } });

    const saved = await state().addTask({
      ...input,
      route: ["agent-purchase"],
      files: [toFile(file("f1", "nov.xlsx"))],
    });

    expect(saved).toEqual({ ok: true, value: "task-2" });
    expect(calls[0]!.body).toEqual({ ...input, route: ["agent-purchase"], files: ["f1"] });
    expect(state().tasks.map((t) => t.id)).toEqual(["task-2", "task-1"]);
    expect(state().tasks[0]).toMatchObject({ ref: "ACC-7843", logLoaded: true });
    expect(lastToast()?.message).toBe("Task added to the queue: Reconcile November");
  });

  it("adds nothing and hands back the reason when the server refuses", async () => {
    mockApi({ "POST /tasks": problem(422, "invalid", "Accounts agent is switched off. Switch it on, or pick another agent.") });

    const saved = await state().addTask(input);

    expect(saved).toMatchObject({ ok: false, message: "Accounts agent is switched off. Switch it on, or pick another agent." });
    expect(state().tasks).toHaveLength(1);
    expect(state().toasts).toHaveLength(0); // the form shows it
  });
});

describe("sendChat", () => {
  const reply = (chat: Schemas["ChatOut"]): Schemas["ChatSentOut"] => ({
    chat: { ...chat, updatedAt: AT },
    // The answer is still to be written.
    messages: [said("m10", "Pay rent", { files: [file("f1", "rent.pdf")] }), answered("m11", "", { state: "writing", replyTo: "m10" })],
  });
  const message = { text: " Pay rent ", agentIds: [AGENT.id], files: [] };

  it("starts a chat with the message and an answer that is still to be written", async () => {
    const calls = mockApi({
      "POST /chats": { status: 201, body: reply({ id: "chat-2", title: "Pay rent", createdAt: AT, updatedAt: AT }) },
    });

    const saved = await state().sendChat(null, message);

    expect(saved).toEqual({ ok: true, value: "chat-2" });
    expect(calls[0]!.body).toEqual({ text: "Pay rent", agentIds: [AGENT.id], files: [], mode: "each", designer: false });
    expect(state().chats.map((c) => c.id)).toEqual(["chat-2", "chat-1"]);
    expect(state().chats[0]).toMatchObject({ messagesLoaded: true });
    expect(state().chats[0]!.messages.map((m) => [m.id, m.state, m.text])).toEqual([
      ["m10", "done", "Pay rent"],
      ["m11", "writing", ""],
    ]);
    // A message is not a task: the agent creates one when it is asked to do something.
    expect(state().tasks.map((t) => t.id)).toEqual(["task-1"]);
  });

  it("shows a message in an open chat at once, then replaces it with the stored one", async () => {
    useStore.setState({ chats: [{ ...state().chats[0]!, messages: [], messagesLoaded: true }] });
    const calls = mockApi({ "POST /chats/chat-1/messages": { status: 201, body: reply(CHAT) } });
    const rent = toFile(file("f1", "rent.pdf"));

    const saving = state().sendChat("chat-1", { ...message, files: [rent] });

    expect(state().chats[0]!.messages).toMatchObject([{ text: "Pay rent", pending: true, state: "done", attachments: [rent] }]);
    await saving;

    expect(calls[0]!.body).toMatchObject({ files: ["f1"] });
    expect(state().chats[0]!.messages.map((m) => m.id)).toEqual(["m10", "m11"]);
    expect(state().chats[0]!.messages[0]).toMatchObject({ attachments: [rent] });
    expect(state().chats[0]!.messages[0]!.pending).toBeUndefined();
  });

  it("takes the message out again and hands back the reason when it was not sent", async () => {
    useStore.setState({ chats: [{ ...state().chats[0]!, messages: [], messagesLoaded: true }] });
    mockApi({ "POST /chats/chat-1/messages": DOWN });

    const saved = await state().sendChat("chat-1", message);

    expect(saved).toMatchObject({ ok: false, message: "Something went wrong on our side. Try again in a moment." });
    expect(state().chats[0]!.messages).toEqual([]);
    expect(state().toasts).toHaveLength(0); // the composer shows it
  });

  it("does not list a message twice when the chat's earlier messages arrive after it was sent", async () => {
    mockApi({ "POST /chats/chat-1/messages": { status: 201, body: reply(CHAT) } });
    await state().sendChat("chat-1", message);

    state().setChatMessages("chat-1", toChatMessages([said("m1", "Earlier"), said("m10", "Pay rent"), answered("m11", "On it.")]));

    expect(state().chats[0]!.messages.map((m) => m.id)).toEqual(["m1", "m10", "m11"]);
  });

  it("renames a chat at once, and puts the old title back when the server refuses", async () => {
    const calls = mockApi({ "PATCH /chats/chat-1": { body: { ...CHAT, title: "Rent, December" } } });

    const saving = state().renameChat("chat-1", "  Rent, December  ");
    expect(state().chats[0]!.title).toBe("Rent, December");
    await saving;

    expect(calls[0]!.body).toEqual({ title: "Rent, December" });
    expect(state().chats[0]!.title).toBe("Rent, December");

    // The same title, or none, asks the server nothing.
    await state().renameChat("chat-1", "Rent, December");
    await state().renameChat("chat-1", "   ");
    expect(calls).toHaveLength(1);

    mockApi({ "PATCH /chats/chat-1": DOWN });
    await state().renameChat("chat-1", "Deposit");
    expect(state().chats[0]!.title).toBe("Rent, December");
    expect(lastToast()?.tone).toBe("failure");
  });

  it("deletes a chat, and brings it back when the server refuses", async () => {
    mockApi({ "DELETE /chats/chat-1": { status: 204 } });
    await state().deleteChat("chat-1");
    expect(state().chats).toEqual([]);

    const own = signInAs("owner");
    state().hydrate(own.company.id, toWorkspace(replies(), ASHA, own));
    mockApi({ "DELETE /chats/chat-1": DOWN });
    await state().deleteChat("chat-1");
    expect(state().chats.map((c) => c.id)).toEqual(["chat-1"]);
    expect(lastToast()?.tone).toBe("failure");
  });
});

describe("an answer that is being written", () => {
  const answer = () => state().chats[0]!.messages.find((m) => m.id === "m2")!;
  /** The chat is open, and the agent has begun to answer. */
  const open = (more: Partial<Schemas["ChatMessageOut"]> = {}) =>
    useStore.setState({
      chats: [
        {
          ...state().chats[0]!,
          messagesLoaded: true,
          messages: toChatMessages([
            said("m1", "Is the rent paid?"),
            answered("m2", "The rent", { state: "writing", replyTo: "m1", ...more }),
          ]),
        },
      ],
    });

  it("grows by the pieces that arrive", () => {
    open({ text: "" });

    expect(state().receiveChatDelta("chat-1", "m2", 0, "The rent")).toBe(true);
    expect(state().receiveChatDelta("chat-1", "m2", 8, " is paid.")).toBe(true);

    expect(answer()).toMatchObject({ text: "The rent is paid.", state: "writing" });
  });

  it("takes back what a failed try had written", () => {
    open({ text: "The rent was paid on the" });

    // The model was asked again: the answer starts over from where the two tries agree.
    state().receiveChatDelta("chat-1", "m2", 9, "is not paid yet.");

    expect(answer().text).toBe("The rent is not paid yet.");
  });

  it("counts characters the way the server does", () => {
    open({ text: "Paid 🧾" });

    // An emoji is one character on the server and two units of a string here.
    state().receiveChatDelta("chat-1", "m2", 6, " on 2 December");

    expect(answer().text).toBe("Paid 🧾 on 2 December");
  });

  it("says so when pieces were missed, and leaves the text alone", () => {
    open();

    expect(state().receiveChatDelta("chat-1", "m2", 20, " paid.")).toBe(false);
    expect(state().receiveChatDelta("chat-1", "m9", 0, "Hello")).toBe(false); // an answer this window has not seen

    expect(answer().text).toBe("The rent");
  });

  it("leaves out pieces for an answer that is not being written here, or for a chat that is not open", () => {
    open({ state: "stopped" });
    expect(state().receiveChatDelta("chat-1", "m2", 8, " is paid.")).toBe(true);
    expect(answer().text).toBe("The rent");

    useStore.setState({ chats: [{ ...state().chats[0]!, messages: [], messagesLoaded: false }] });
    expect(state().receiveChatDelta("chat-1", "m2", 0, "The")).toBe(true);
    expect(state().receiveChatDelta("chat-9", "m2", 0, "The")).toBe(true);
    expect(state().chats[0]!.messages).toEqual([]);
  });

  it("keeps the pieces that are ahead of a chat read a moment ago, until the answer is finished", () => {
    open({ text: "The rent is paid" });
    const read = (text: string, state_: Schemas["ChatState"]) =>
      state().receiveChat({
        ...state().chats[0]!,
        messages: toChatMessages([said("m1", "Is the rent paid?"), answered("m2", text, { state: state_, replyTo: "m1" })]),
      });

    read("The rent", "writing");
    expect(answer().text).toBe("The rent is paid");

    read("The rent is paid in full.", "writing");
    expect(answer().text).toBe("The rent is paid in full.");

    // What is finished is as the server has it, also when it is shorter.
    read("The rent is paid.", "done");
    expect(answer()).toMatchObject({ text: "The rent is paid.", state: "done" });
  });

  it("stops at once, and takes the text from the server when it has saved the last of it", async () => {
    open();
    const calls = mockApi({
      "POST /chats/chat-1/messages/m2/stop": { body: answered("m2", "The", { state: "stopped", replyTo: "m1" }) },
    });

    const stopping = state().stopAnswer("chat-1", "m2");
    expect(answer().state).toBe("stopped");
    await stopping;

    expect(calls).toHaveLength(1);
    // The reply can be behind what this window has shown. The whole text follows with the chat (chat.message).
    expect(answer()).toMatchObject({ state: "stopped", text: "The rent" });

    // Nothing to stop: the server is not asked.
    await state().stopAnswer("chat-1", "m2");
    await state().stopAnswer("chat-1", "m1");
    expect(calls).toHaveLength(1);
  });

  it("shows the answer as it ended when it was finished before the stop arrived", async () => {
    open();
    mockApi({ "POST /chats/chat-1/messages/m2/stop": { body: answered("m2", "The rent is paid.", { replyTo: "m1" }) } });

    await state().stopAnswer("chat-1", "m2");

    expect(answer()).toMatchObject({ state: "done", text: "The rent is paid." });
  });

  it("goes on writing when the stop did not reach the server", async () => {
    open();
    mockApi({ "POST /chats/chat-1/messages/m2/stop": DOWN });

    await state().stopAnswer("chat-1", "m2");

    expect(answer().state).toBe("writing");
    expect(lastToast()).toMatchObject({ tone: "failure" });
  });

  it("asks again for an answer that failed, and says why when that is refused", async () => {
    open({ state: "failed", text: "Claude is busy or cannot be reached right now. Try again in a few minutes." });
    mockApi({ "POST /chats/chat-1/messages/m2/retry": { body: answered("m2", "", { state: "writing", replyTo: "m1" }) } });

    await state().retryAnswer("chat-1", "m2");

    expect(answer()).toMatchObject({ state: "writing", text: "" });

    open({ state: "failed", text: "Claude is busy." });
    mockApi({
      "POST /chats/chat-1/messages/m2/retry": problem(422, "invalid", "This agent no longer exists or is switched off."),
    });
    await state().retryAnswer("chat-1", "m2");
    expect(answer().state).toBe("failed");
    expect(lastToast()).toMatchObject({ tone: "failure", message: "This agent no longer exists or is switched off." });
  });
});

describe("schedules", () => {
  const schedule = (changes: Partial<Schemas["ScheduleOut"]> = {}): Schemas["ScheduleOut"] => ({ ...replies().schedules[0]!, ...changes });

  it("adds a repeating task, with the task of its first run", async () => {
    const made = schedule({
      id: "sch-2",
      title: "Daily cash report",
      repeat: { every: "day", time: "09:00", weekday: null, monthDay: null },
    });
    const calls = mockApi({
      "POST /schedules": { status: 201, body: { schedules: [made], tasks: [stored({ id: "task-2", scheduleId: "sch-2" })] } },
    });

    const saved = await state().addSchedule({
      title: "Daily cash report",
      description: "",
      agentId: AGENT.id,
      priority: "medium",
      // The form always holds a weekday and a day of the month. Only what the rule uses is sent.
      repeat: { every: "day", time: "09:00", weekday: 2, monthDay: 8 },
      runNow: true,
    });

    expect(saved).toEqual({ ok: true, value: "sch-2" });
    expect(calls[0]!.body).toMatchObject({ repeat: { every: "day", time: "09:00", weekday: null, monthDay: null }, runNow: true });
    expect(
      state()
        .schedules.map((s) => s.id)
        .sort(),
    ).toEqual(["sch-1", "sch-2"]);
    expect(state().tasks[0]).toMatchObject({ id: "task-2", scheduleId: "sch-2" });
  });

  it("pauses a schedule and undoes it when the server refuses", async () => {
    const calls = mockApi({ "PATCH /schedules/sch-1": { body: schedule({ paused: true }) } });
    await state().updateSchedule("sch-1", { paused: true });
    expect(calls[0]!.body).toEqual({ paused: true, priority: null, repeat: null });
    expect(state().schedules[0]!.paused).toBe(true);

    mockApi({ "PATCH /schedules/sch-1": DOWN });
    const saving = state().updateSchedule("sch-1", { paused: false });
    expect(state().schedules[0]!.paused).toBe(false);
    await saving;
    expect(state().schedules[0]!.paused).toBe(true);
  });

  it("deletes a schedule, and brings it back when the server refuses", async () => {
    mockApi({ "DELETE /schedules/sch-1": DOWN });
    await state().deleteSchedule("sch-1");
    expect(state().schedules).toHaveLength(1);

    mockApi({ "DELETE /schedules/sch-1": { status: 204 } });
    await state().deleteSchedule("sch-1");
    expect(state().schedules).toEqual([]);
  });

  it("runs a schedule now", async () => {
    mockApi({
      "POST /schedules/sch-1/run": {
        body: {
          schedules: [schedule({ runCount: 1, lastRunAt: AT })],
          tasks: [stored({ id: "task-2", title: "Send the weekly cash report" })],
        },
      },
    });

    await state().runScheduleNow("sch-1");

    expect(state().schedules[0]).toMatchObject({ runCount: 1, lastRunAt: AT });
    expect(state().tasks[0]!.id).toBe("task-2");
    expect(lastToast()?.message).toBe("Added “Send the weekly cash report” to Accounts agent's queue");
  });
});

describe("agents", () => {
  const changed = (changes: Partial<Schemas["AgentOut"]>): Schemas["AgentChangeOut"] => ({
    agent: { ...AGENT, ...changes },
    workflow: WORKFLOW,
  });

  it("flips a switch with the version it read, and keeps the next version", async () => {
    const calls = mockApi({
      "PATCH /agents/agent-accounts": (call) => {
        const body = call.body as Schemas["AgentUpdate"];
        return { body: changed({ paused: Boolean(body.paused), enabled: body.enabled ?? true, version: body.version + 1 }) };
      },
    });

    await state().updateAgent(AGENT.id, { paused: true });
    await state().updateAgent(AGENT.id, { enabled: false });

    expect(calls.map((call) => call.body)).toEqual([
      { paused: true, version: 1 },
      { enabled: false, version: 2 },
    ]);
    expect(agent()).toMatchObject({ enabled: false, version: 3 });
    expect(agent().workflow?.nodes).toHaveLength(2); // the workflow comes back with every reply
  });

  it("sends the right versions for two switches flipped before the first answer", async () => {
    const calls = mockApi({
      "PATCH /agents/agent-accounts": (call) => {
        const body = call.body as Schemas["AgentUpdate"];
        return { body: changed({ paused: body.paused ?? true, enabled: body.enabled ?? true, version: body.version + 1 }) };
      },
    });

    const first = state().updateAgent(AGENT.id, { paused: true });
    const second = state().updateAgent(AGENT.id, { enabled: false });
    expect(agent()).toMatchObject({ paused: true, enabled: false });
    await Promise.all([first, second]);

    expect(calls.map((call) => (call.body as Schemas["AgentUpdate"]).version)).toEqual([1, 2]);
    expect(agent()).toMatchObject({ paused: true, enabled: false, version: 3 });
  });

  it("keeps a switch that is flipped while the save of another is on its way", async () => {
    const calls = mockApi({
      "PATCH /agents/agent-accounts": (call) => {
        const body = call.body as Schemas["AgentUpdate"];
        // Each reply holds only what its own request changed on top of the version it named.
        return {
          body: changed({ paused: body.version > 1 || Boolean(body.paused), enabled: body.enabled ?? true, version: body.version + 1 }),
        };
      },
    });

    const first = state().updateAgent(AGENT.id, { paused: true });
    await vi.waitFor(() => expect(calls).toHaveLength(1));
    const second = state().updateAgent(AGENT.id, { enabled: false });
    await first;
    // The first reply does not know about the second switch. It must not flip it back on screen.
    expect(agent()).toMatchObject({ paused: true, enabled: false });
    await second;

    expect(calls.map((call) => (call.body as Schemas["AgentUpdate"]).version)).toEqual([1, 2]);
    expect(agent()).toMatchObject({ paused: true, enabled: false, version: 3 });
  });

  it("undoes the switch and loads again when someone else edited the agent", async () => {
    mockApi({
      "PATCH /agents/agent-accounts": problem(
        409,
        "stale-version",
        "This agent changed after you opened it. Reload to see the changes, then make yours again.",
      ),
    });

    await state().updateAgent(AGENT.id, { paused: true });

    expect(agent().paused).toBe(false);
    expect(lastToast()?.message).toMatch(/^This agent changed after you opened it/);
    expect(state().reloads).toBe(1);
  });

  const draft = {
    name: "Returns agent",
    description: "Handles returns.",
    departmentId: "dep-accounts",
    enabled: true,
    provider: "claude" as const,
    approvalPolicy: "selected" as const,
    tools: ["int-tally"],
    skills: ["skill-1"],
    servers: ["server-1"],
    files: [{ id: "file-1", name: "prices.pdf", size: 1200, status: "ready" as const }],
    icon: "package" as const,
    hue: "green" as const,
    workflow: { nodes: [{ id: "n1", kind: "trigger" as const, x: 0, y: 0, title: "Start", description: "", config: {} }], edges: [] },
  };

  it("creates an agent from the builder's draft", async () => {
    const calls = mockApi({
      "POST /agents": { status: 201, body: { agent: { ...AGENT, id: "agent-returns", name: "Returns agent" }, workflow: null } },
    });

    const saved = await state().saveAgent(null, draft);

    expect(saved).toEqual({ ok: true, value: "agent-returns" });
    expect(calls[0]!.body).toMatchObject({
      name: "Returns agent",
      tools: ["int-tally"],
      skills: ["skill-1"],
      servers: ["server-1"],
      files: ["file-1"],
      workflow: { nodes: [{ id: "n1", kind: "trigger", branches: null, showOnNode: null }], edges: [] },
    });
    expect(state().agents.map((a) => a.id)).toEqual([AGENT.id, "agent-returns"]);
    expect(lastToast()?.message).toBe("Returns agent added");
  });

  it("saves an edit with the workflow, and keeps the agent as it was when the workflow has mistakes", async () => {
    const calls = mockApi({ "PATCH /agents/agent-accounts": { body: changed({ name: "Returns agent", version: 2 }) } });
    expect(await state().saveAgent(AGENT.id, draft)).toEqual({ ok: true, value: AGENT.id });
    expect(calls[0]!.body).toMatchObject({ version: 1, name: "Returns agent", purpose: "Handles returns." });
    expect(agent()).toMatchObject({ name: "Returns agent", version: 2 });

    const refusal = {
      status: 422,
      body: {
        type: "/problems/invalid-workflow",
        title: "Workflow is not valid",
        status: 422,
        detail: "This workflow cannot be saved yet: 1 thing needs fixing.",
        errors: [{ nodeId: "n2", message: "Connect this step to the one before it, or remove it." }],
      },
    };
    mockApi({ "PATCH /agents/agent-accounts": refusal });

    const saved = await state().saveAgent(AGENT.id, { ...draft, name: "Other name" });

    expect(saved).toMatchObject({ ok: false, message: "This workflow cannot be saved yet: 1 thing needs fixing." });
    expect(saved.ok === false && (saved.error as { problem: { errors: unknown } }).problem.errors).toEqual(refusal.body.errors);
    expect(agent().name).toBe("Returns agent");
    expect(lastToast()?.message).toBe("Returns agent saved"); // no toast for the refusal: the builder shows it
  });

  describe("order", () => {
    const three = () => ["a", "b", "c"].map((id) => ({ ...agent(), id, name: id }));
    const ids = () => state().agents.map((a) => a.id);

    it("moves an agent to the target's position and saves the whole order", async () => {
      useStore.setState({ agents: three() });
      const calls = mockApi({ "PUT /agents/order": { status: 204 } });

      const saving = state().reorderAgent("a", "c");
      expect(ids()).toEqual(["b", "c", "a"]);
      await saving;
      await state().moveAgent("a", -1);

      expect(calls.map((call) => call.body)).toEqual([{ agentIds: ["b", "c", "a"] }, { agentIds: ["b", "a", "c"] }]);
    });

    it("does nothing for an unknown agent or a move off the end", async () => {
      useStore.setState({ agents: three() });
      const calls = mockApi({});
      const before = state().agents;

      await state().reorderAgent("nope", "a");
      await state().moveAgent("a", -1);
      await state().moveAgent("c", 1);

      expect(state().agents).toBe(before);
      expect(calls).toHaveLength(0);
    });

    it("loads the saved order again when the save fails", async () => {
      useStore.setState({ agents: three() });
      mockApi({ "PUT /agents/order": DOWN });

      await state().reorderAgent("a", "c");

      expect(lastToast()?.tone).toBe("failure");
      expect(state().reloads).toBe(1);
    });
  });
});

describe("company and settings", () => {
  it("saves the profile and renames the company in the header's switcher", async () => {
    const calls = mockApi({ "PATCH /company": { body: { ...COMPANY, name: "Northstar Traders", version: 2 } } });

    const saving = state().updateCompany({ name: "Northstar Traders" });
    expect(state().company.name).toBe("Northstar Traders");
    expect(await saving).toEqual({ ok: true, value: undefined });

    expect(calls[0]!.body).toEqual({ name: "Northstar Traders", version: 1 });
    expect(state().company).toMatchObject({ name: "Northstar Traders", version: 2, user: { name: "Asha Menon" } });
    expect(useSession.getState().memberships[0]!.company.name).toBe("Northstar Traders");
  });

  it("puts the old value back and stays quiet when asked to", async () => {
    mockApi({ "PATCH /company": problem(422, "invalid", 'Choose a time zone from the list, such as "Asia/Kolkata".') });

    const saved = await state().updateCompany({ timezone: "India" }, { quiet: true });

    expect(saved).toMatchObject({ ok: false, message: 'Choose a time zone from the list, such as "Asia/Kolkata".' });
    expect(state().company.timezone).toBe("Asia/Kolkata");
    expect(state().toasts).toHaveLength(0);
  });

  it("adds, renames and removes departments", async () => {
    mockApi({
      "POST /departments": { status: 201, body: { id: "dep-quality", name: "Quality" } },
      "PATCH /departments/dep-quality": { body: { id: "dep-quality", name: "Quality control" } },
      "DELETE /departments/dep-quality": { status: 204 },
      "DELETE /departments/dep-accounts": problem(
        409,
        "department-in-use",
        "1 agent is in Accounts. Move them to another department first.",
      ),
    });
    const names = () => state().company.departments.map((d) => d.name);

    expect(await state().addDepartment("Quality")).toEqual({ ok: true, value: "dep-quality" });
    expect(names()).toEqual(["Accounts", "Quality"]);

    expect((await state().renameDepartment("dep-quality", "Quality control")).ok).toBe(true);
    expect(names()).toEqual(["Accounts", "Quality control"]);

    await state().removeDepartment("dep-quality");
    expect(names()).toEqual(["Accounts"]);

    await state().removeDepartment("dep-accounts");
    expect(names()).toEqual(["Accounts"]);
    expect(lastToast()?.message).toBe("1 agent is in Accounts. Move them to another department first.");
  });

  it("sends only the settings that changed, with amounts in paise", async () => {
    const calls = mockApi({
      "PATCH /settings": (call) => ({ body: { ...SETTINGS, version: (call.body as Schemas["SettingsUpdate"]).version + 1 } }),
    });
    const settings = state().settings;

    await state().updateSettings({ statusLabels: { ...settings.statusLabels, queued: "Waiting" } });
    await state().updateSettings({
      approvalRules: settings.approvalRules.map((rule) => (rule.id === "rule-1" ? { ...rule, threshold: 75_000.5 } : rule)),
    });
    await state().updateSettings({ notifications: { ...settings.notifications, dailyDigest: true } });

    const empty = {
      statusLabels: null,
      notifications: null,
      defaultProvider: null,
      enabledProviders: null,
      billingMode: null,
      approvalRules: null,
    };
    expect(calls.map((call) => call.body)).toEqual([
      { ...empty, version: 1, statusLabels: { queued: "Waiting" } },
      { ...empty, version: 2, approvalRules: [{ id: "rule-1", thresholdMinor: 7_500_050 }] },
      { ...empty, version: 3, notifications: { ...settings.notifications, dailyDigest: true } },
    ]);
    expect(state().settings.version).toBe(4);
  });

  it("puts a setting back when the server refuses it", async () => {
    mockApi({ "PATCH /settings": problem(403, "forbidden", "Only an owner can change how AI usage is billed.") });

    const saving = state().updateSettings({ billingMode: "byok" });
    expect(state().settings.billingMode).toBe("byok");
    await saving;

    expect(state().settings.billingMode).toBe("managed");
    expect(lastToast()?.message).toBe("Only an owner can change how AI usage is billed.");
  });

  it("sends only the parts of a rule that changed, and null to take its amount out", async () => {
    const calls = mockApi({
      "PATCH /settings": (call) => ({ body: { ...SETTINGS, version: (call.body as Schemas["SettingsUpdate"]).version + 1 } }),
    });
    const rules = state().settings.approvalRules;
    const edited = rules.map((rule) =>
      rule.id === "rule-1"
        ? {
            ...rule,
            label: "Large payments",
            actions: ["payment" as const],
            threshold: undefined,
            approver: "owner" as const,
            approvalsNeeded: 2 as const,
          }
        : rule.id === "rule-2"
          ? { ...rule, parties: "unlisted" as const, partyNames: ["customer.example"] }
          : rule,
    );

    await state().updateSettings({ approvalRules: edited });
    // The same rules again: nothing differs from what is shown, so no rule is sent.
    await state().updateSettings({ approvalRules: state().settings.approvalRules });

    expect((calls[0]!.body as Schemas["SettingsUpdate"]).approvalRules).toEqual([
      { id: "rule-1", label: "Large payments", actions: ["payment"], thresholdMinor: null, approver: "owner", approvalsNeeded: 2 },
      { id: "rule-2", parties: "unlisted", partyNames: ["customer.example"] },
    ]);
    expect((calls[1]!.body as Schemas["SettingsUpdate"]).approvalRules).toBeNull();
  });

  it("adds a rule and removes one, with the version the settings have", async () => {
    const added: Schemas["ApprovalRuleOut"] = {
      id: "rule-3",
      key: "custom-1",
      label: "Emails outside our customers",
      detail: "",
      enabled: true,
      actions: ["email"],
      thresholdMinor: 2_500_000,
      parties: "unlisted",
      partyNames: ["customer.example"],
      approver: "admin",
      approvalsNeeded: 1,
    };
    const calls = mockApi({
      "POST /settings/approval-rules": {
        status: 201,
        body: { ...SETTINGS, approvalRules: [...SETTINGS.approvalRules, added], version: 2 },
      },
      "DELETE /settings/approval-rules/rule-3": { body: { ...SETTINGS, version: 3 } },
      "DELETE /settings/approval-rules/rule-1": problem(409, "stale-version", "The settings changed after you opened them."),
      "GET /settings": { body: { ...SETTINGS, version: 3 } },
      "GET /providers": { body: PROVIDERS },
    });

    const saved = await state().addApprovalRule({
      label: "Emails outside our customers",
      detail: "",
      enabled: true,
      actions: ["email"],
      threshold: 25_000,
      parties: "unlisted",
      partyNames: ["customer.example"],
      approver: "admin",
      approvalsNeeded: 1,
    });

    expect(saved).toEqual({ ok: true, value: "rule-3" });
    expect(calls[0]!.body).toEqual({
      version: 1,
      label: "Emails outside our customers",
      detail: "",
      enabled: true,
      actions: ["email"],
      thresholdMinor: 2_500_000,
      parties: "unlisted",
      partyNames: ["customer.example"],
      approver: "admin",
      approvalsNeeded: 1,
    });
    expect(calls[0]!.headers.get("Idempotency-Key")).toMatch(/^[0-9a-f-]{36}$/);
    expect(state().settings).toMatchObject({ version: 2 });
    expect(state().settings.approvalRules.at(-1)).toMatchObject({ id: "rule-3", threshold: 25_000, approver: "admin" });

    const removing = state().removeApprovalRule("rule-3");
    expect(state().settings.approvalRules.map((rule) => rule.id)).toEqual(["rule-1", "rule-2"]);
    expect(await removing).toMatchObject({ ok: true });
    expect(calls[1]!.query.get("version")).toBe("2");
    expect(lastToast()).toMatchObject({ message: "Removed the rule “Emails outside our customers”" });

    // A refusal puts the rule back.
    expect(await state().removeApprovalRule("rule-1")).toMatchObject({ ok: false });
    expect(state().settings.approvalRules.map((rule) => rule.id)).toEqual(["rule-1", "rule-2"]);
  });
});

describe("what live updates bring in", () => {
  it("replaces a task that is listed and puts a new one first", () => {
    const changed = { ...task(), status: "running" as const };
    const made = { ...task(), id: "task-2", ref: "ACC-7843" };

    state().receiveTasks([made, changed]);

    expect(state().tasks.map((t) => [t.id, t.status])).toEqual([
      ["task-2", "waiting_approval"],
      ["task-1", "running"],
    ]);
  });

  it("keeps the newest 100 lines of the feed, each once", () => {
    const line = (n: number) => ({ id: `line-${n}`, at: AT, type: "task" as const, message: `Line ${n}`, outcome: "info" as const });

    for (let n = 1; n <= 120; n += 1) state().receiveActivity(line(n));
    state().receiveActivity(line(120));

    expect(state().activity).toHaveLength(100);
    expect(
      state()
        .activity.slice(0, 2)
        .map((e) => e.id),
    ).toEqual(["line-120", "line-119"]);
  });

  it("keeps a message's files and a message that is being sent when the chat is read again", () => {
    const rent = toFile(file("f1", "rent.pdf"));
    const other = { id: "chat-2", title: "Other", createdAt: AT, updatedAt: AT, messages: [], messagesLoaded: false };
    useStore.setState({
      chats: [
        other,
        {
          ...state().chats[0]!,
          messagesLoaded: true,
          messages: [
            { id: "m1", at: AT, role: "user", text: "Pay rent", state: "done", attachments: [rent] },
            { id: "local-1", at: AT, role: "user", text: "And the deposit", state: "done", pending: true },
          ],
        },
      ],
    });

    state().receiveChat({
      ...state().chats[1]!,
      // Kept longer than the company keeps files: the server says so, and that is what is shown.
      messages: toChatMessages([
        said("m1", "Pay rent", { files: [file("f1", "rent.pdf", { status: "removed" })] }),
        answered("m2", "Done."),
      ]),
    });

    // The chat with the newest message is listed first.
    expect(state().chats.map((c) => c.id)).toEqual(["chat-1", "chat-2"]);
    expect(state().chats[0]!.messages.map((m) => m.id)).toEqual(["m1", "m2", "local-1"]);
    expect(state().chats[0]!.messages[0]!.attachments).toEqual([{ ...rent, status: "removed" }]);

    state().forgetChat("chat-1");
    expect(state().chats.map((c) => c.id)).toEqual(["chat-2"]);
  });

  it("knows when a save is on its way, and when all of them are through", async () => {
    let release = () => {};
    const held = new Promise<void>((resolve) => (release = resolve));
    mockApi({
      "PATCH /tasks/task-1": async () => {
        await held;
        return { body: stored({ priority: "urgent" }) };
      },
    });
    expect(saving("task:task-1")).toBe(false);

    const first = state().setTaskPriority("task-1", "low");
    const second = state().setTaskPriority("task-1", "urgent");
    let settled = false;
    const through = savesSettled("task:").then(() => (settled = true));

    expect(saving("task:task-1")).toBe(true);
    expect(saving("task:")).toBe(true);
    expect(saving("agent:", "settings")).toBe(false);
    await Promise.resolve();
    expect(settled).toBe(false);

    release();
    await Promise.all([first, second, through]);

    expect(settled).toBe(true);
    expect(saving("task:task-1")).toBe(false);
    expect(task().priority).toBe("urgent");
  });

  it("sends messages to one chat in the order they were written", async () => {
    useStore.setState({ chats: [{ ...state().chats[0]!, messages: [], messagesLoaded: true }] });
    const sent = (id: string, text: string): Schemas["ChatSentOut"] => ({
      chat: { ...CHAT, updatedAt: AT },
      messages: [said(id, text)],
    });
    let release = () => {};
    const held = new Promise<void>((resolve) => (release = resolve));
    const calls = mockApi({
      "POST /chats/chat-1/messages": async ({ body }) => {
        const { text } = body as { text: string };
        if (text === "One") await held;
        return { status: 201, body: sent(text === "One" ? "m10" : "m11", text) };
      },
    });

    const one = state().sendChat("chat-1", { text: "One", agentIds: [AGENT.id], files: [] });
    const two = state().sendChat("chat-1", { text: "Two", agentIds: [AGENT.id], files: [] });
    await vi.waitFor(() => expect(calls).toHaveLength(1));
    await new Promise((resolve) => setTimeout(resolve, 20));

    // The second waits for the first.
    expect(saving("chat:chat-1")).toBe(true);
    expect(calls).toHaveLength(1);
    release();
    await Promise.all([one, two]);

    expect(calls.map((call) => (call.body as { text: string }).text)).toEqual(["One", "Two"]);
    expect(state().chats[0]!.messages.map((m) => m.id)).toEqual(["m10", "m11"]);
    expect(saving("chat:chat-1")).toBe(false);
  });
});

describe("older tasks", () => {
  const old = (n: number): Schemas["TaskOut"] => ({ ...TASK_DETAIL, id: `old-${n}`, ref: `ACC-${n}`, status: "completed" });

  it("adds the next page of finished tasks and leaves what is on screen as it is", async () => {
    useStore.setState({ olderTasks: "page-2" });
    const calls = mockApi({
      // The page was read a moment ago: its copy of a task that is on screen may be the older one.
      "GET /tasks": { body: { items: [{ ...TASK_DETAIL, status: "completed" }, old(1), old(2)], nextCursor: "page-3" } },
    });

    const saved = await state().loadOlderTasks();

    expect(saved.ok).toBe(true);
    expect(state().tasks.map((t) => [t.id, t.status])).toEqual([
      ["task-1", "waiting_approval"],
      ["old-1", "completed"],
      ["old-2", "completed"],
    ]);
    expect(state().olderTasks).toBe("page-3");
    expect(calls[0]!.query.get("cursor")).toBe("page-2");
    expect(calls[0]!.query.getAll("status")).toEqual(["completed", "rejected", "cancelled"]);
  });

  it("says why when the page could not be loaded, and can be asked again", async () => {
    useStore.setState({ olderTasks: "page-2" });
    let down = true;
    mockApi({ "GET /tasks": () => (down ? DOWN : { body: { items: [old(1)], nextCursor: null } }) });

    expect(await state().loadOlderTasks()).toMatchObject({ ok: false });
    expect(lastToast()?.message).toBe("Something went wrong on our side. Try again in a moment.");
    expect(state().olderTasks).toBe("page-2");

    down = false;
    await state().loadOlderTasks();

    expect(state().tasks.map((t) => t.id)).toEqual(["task-1", "old-1"]);
    expect(state().olderTasks).toBeNull();
  });

  it("asks for nothing when every finished task is loaded", async () => {
    const calls = mockApi({});

    expect(await state().loadOlderTasks()).toEqual({ ok: true, value: undefined });
    expect(calls).toHaveLength(0);
  });

  it("drops a page that arrives after the company's data was loaded again", async () => {
    useStore.setState({ olderTasks: "page-2" });
    mockApi({
      "GET /tasks": () => {
        useStore.setState({ olderTasks: "fresh" });
        return { body: { items: [old(1)], nextCursor: "page-3" } };
      },
    });

    await state().loadOlderTasks();

    expect(state().tasks.map((t) => t.id)).toEqual(["task-1"]);
    expect(state().olderTasks).toBe("fresh");
  });

  it("adds what the server finds for a search", async () => {
    const calls = mockApi({ "GET /tasks": { body: { items: [old(7)], nextCursor: null } } });

    await state().findTasks("ACC-7", new AbortController().signal);

    expect(calls[0]!.query.get("q")).toBe("ACC-7");
    expect(calls[0]!.query.getAll("status")).toEqual([]);
    expect(state().tasks.map((t) => t.id)).toEqual(["task-1", "old-7"]);
  });

  it("says why when a search failed, and stays quiet about one that was given up", async () => {
    mockApi({ "GET /tasks": DOWN });
    const given = new AbortController();

    const search = state().findTasks("ACC", given.signal);
    given.abort();
    await search;
    expect(state().toasts).toHaveLength(0);

    await state().findTasks("ACC", new AbortController().signal);
    expect(lastToast()?.message).toBe("Something went wrong on our side. Try again in a moment.");
  });
});

describe("hydrate", () => {
  it("keeps the open task when the same company loads again, and closes it for another company", () => {
    const own = signInAs("owner");
    state().openTask("task-1");

    state().hydrate(own.company.id, toWorkspace(replies(), ASHA, own));
    expect(state().drawerTaskId).toBe("task-1");

    state().hydrate("another-company", toWorkspace(replies(), ASHA, own));
    expect(state().drawerTaskId).toBeNull();
  });
});
