import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import { TaskDetailDrawer } from "../components/TaskDetailDrawer";
import { ChatPage } from "../pages/Chat";
import { useStore } from "../store/useStore";
import { ASHA, mockApi, problem, signInAs } from "../test/api";
import { renderWithQueries } from "../test/render";
import { CHAT_DETAIL, TASK_DETAIL, replies } from "../test/replies";
import { showTab } from "../test/task";
import { toWorkspace } from "./adapt";

const state = () => useStore.getState();
const NO_APPROVALS = { body: { items: [], nextCursor: null } };

beforeEach(() => {
  const own = signInAs("manager");
  state().hydrate(own.company.id, toWorkspace(replies(), ASHA, own));
  // jsdom has no layout: the chat page asks whether the window is wide.
  window.matchMedia = (query: string) => ({ matches: true, media: query }) as MediaQueryList;
  Element.prototype.scrollIntoView = () => undefined;
});

describe("task log", () => {
  it("loads when the task is opened and shows the task by its reference", async () => {
    const calls = mockApi({ "GET /tasks/task-1": { body: TASK_DETAIL }, "GET /approvals": NO_APPROVALS });
    state().openTask("task-1");

    renderWithQueries(<TaskDetailDrawer />);

    const drawer = screen.getByRole("dialog", { name: "Task ACC-7842: Pay Sharma Traders" });
    showTab("Activity");
    expect(within(drawer).getByRole("status")).toHaveTextContent("Loading the log…");
    expect(await within(drawer).findByText("Task created from an email")).toBeInTheDocument();
    expect(within(drawer).getByText(/^2\s+events$/)).toBeInTheDocument();
    expect(within(drawer).queryByRole("status")).not.toBeInTheDocument();
    expect(calls.map((call) => call.path).sort()).toEqual(["/approvals", "/tasks/task-1"]);
  });

  it("is not fetched for a task that an action just brought back whole", async () => {
    const line = { id: "e3", at: "2026-12-08T06:00:00Z", message: "Approved by Asha Menon", tone: "success" as const };
    const calls = mockApi({
      "POST /approvals/approval-1/decision": {
        body: {
          task: { ...TASK_DETAIL, status: "running", events: [...TASK_DETAIL.events, line] },
          approvals: [{ ...replies().approvals[0]!, status: "approved" }],
        },
      },
    });
    await state().decideApproval("approval-1", "approved");
    state().openTask("task-1");

    renderWithQueries(<TaskDetailDrawer />);

    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(screen.getByText("Approved by Asha Menon")).toBeInTheDocument();
    expect(screen.getByText(/^3\s+events$/)).toBeInTheDocument();
    expect(calls.map((call) => call.method)).toEqual(["POST"]);
  });

  it("is not fetched for a task that was just created", async () => {
    const made = {
      ...TASK_DETAIL,
      id: "task-2",
      ref: "ACC-7843",
      title: "Call the bank",
      status: "queued" as const,
      events: [{ id: "e9", at: "2026-12-08T06:00:00Z", message: "Task created by Asha Menon", tone: "info" as const }],
    };
    const calls = mockApi({ "POST /tasks": { status: 201, body: made } });
    const saved = await state().addTask({ title: "Call the bank", description: "", agentId: "agent-accounts", priority: "low" });

    state().openTask(saved.ok ? saved.value : "");
    renderWithQueries(<TaskDetailDrawer />);

    expect(screen.getByRole("dialog", { name: "Task ACC-7843: Call the bank" })).toBeInTheDocument();
    expect(screen.getByText("Task created by Asha Menon")).toBeInTheDocument();
    expect(calls.map((call) => call.method)).toEqual(["POST"]);
  });

  it("says when the log could not be loaded and loads it on the next try", async () => {
    const user = userEvent.setup();
    let down = true;
    mockApi({
      "GET /tasks/task-1": () =>
        down ? problem(404, "not-found", "We couldn't find that. It may have been removed.") : { body: TASK_DETAIL },
      "GET /approvals": NO_APPROVALS,
    });
    state().openTask("task-1");

    renderWithQueries(<TaskDetailDrawer />);
    showTab("Activity");

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("We couldn't load the log. We couldn't find that. It may have been removed.");
    // The rest of the task is still there.
    expect(screen.getByRole("heading", { name: "Pay Sharma Traders" })).toBeInTheDocument();

    down = false;
    await user.click(within(alert).getByRole("button", { name: "Try again" }));

    expect(await screen.findByText("Approval requested")).toBeInTheDocument();
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });
});

describe("chat messages", () => {
  it("load when the chat is opened", async () => {
    const calls = mockApi({ "GET /chats/chat-1": { body: CHAT_DETAIL } });

    renderWithQueries(<ChatPage chatId="chat-1" />);

    expect(screen.getByRole("status")).toHaveTextContent("Loading messages…");
    expect(await screen.findByText("Chase the overdue invoices")).toBeInTheDocument();
    expect(screen.getByText("I made a task for it.")).toBeInTheDocument();
    // The reply links to its task by reference.
    expect(screen.getByText("ACC-7842")).toBeInTheDocument();
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(calls).toHaveLength(1);
  });

  it("says when they could not be loaded and loads them on the next try", async () => {
    const user = userEvent.setup();
    let down = true;
    mockApi({
      "GET /chats/chat-1": () =>
        down ? problem(500, "internal-error", "The server had a problem. Try again in a moment.") : { body: CHAT_DETAIL },
    });

    renderWithQueries(<ChatPage chatId="chat-1" />);

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("We couldn't load this chat's messages. The server had a problem. Try again in a moment.");

    down = false;
    await user.click(within(alert).getByRole("button", { name: "Try again" }));

    expect(await screen.findByText("I made a task for it.")).toBeInTheDocument();
  });
});
