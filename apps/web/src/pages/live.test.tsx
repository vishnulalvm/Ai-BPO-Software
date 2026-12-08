import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import { toWorkspace } from "../api/adapt";
import { Header } from "../components/Header";
import { TeamPanel } from "../components/TeamPanel";
import type { Schemas } from "../lib/api";
import { useStore } from "../store/useStore";
import { ASHA, mockApi, problem, signInAs } from "../test/api";
import { renderWithQueries } from "../test/render";
import { AGENT, CHAT_DETAIL, TASK, TASK_DETAIL, replies } from "../test/replies";
import { Board } from "./Board";
import { ChatPage } from "./Chat";

const state = () => useStore.getState();
const finished = (n: number, title: string): Schemas["TaskOut"] => ({
  ...TASK,
  id: `old-${n}`,
  ref: `ACC-${n}`,
  title,
  status: "completed",
});
const tile = (name: RegExp) => screen.getByRole("button", { name });

beforeEach(() => {
  const own = signInAs("owner");
  state().hydrate(own.company.id, toWorkspace(replies(), ASHA, own));
  // jsdom has no layout: some screens ask whether the window is wide.
  window.matchMedia = (query: string) => ({ matches: true, media: query }) as MediaQueryList;
  Element.prototype.scrollIntoView = () => undefined;
});

describe("the header's connection status", () => {
  it("is a quiet dot while changes arrive, and names a lost connection", () => {
    render(<Header page="board" />);
    expect(screen.queryByRole("status")).not.toBeInTheDocument();

    act(() => state().setLive("live"));
    expect(screen.getByRole("status")).toHaveTextContent("Live");

    act(() => state().setLive("retrying"));
    expect(screen.getByRole("status")).toHaveTextContent("Reconnecting…");

    act(() => state().setLive("ended"));
    expect(screen.queryByRole("status")).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reload to see changes" })).toBeInTheDocument();
  });
});

describe("a board with more finished tasks than it loaded", () => {
  /** One open task and one finished one are loaded; the server has 240 finished ones. */
  function loadPart() {
    const own = signInAs("owner");
    state().hydrate(
      own.company.id,
      toWorkspace(
        {
          ...replies(),
          tasks: [TASK, finished(1, "File the November returns")],
          olderTasks: "page-2",
          taskCounts: [
            { agentId: AGENT.id, status: "waiting_approval", count: 1 },
            { agentId: AGENT.id, status: "completed", count: 230 },
            { agentId: AGENT.id, status: "cancelled", count: 10 },
          ],
        },
        ASHA,
        own,
      ),
    );
  }

  it("shows the server's totals and says how much is loaded", () => {
    loadPart();

    render(<Board />);

    expect(tile(/Completed/)).toHaveTextContent("230");
    expect(tile(/All tasks/)).toHaveTextContent("241");
    expect(tile(/Needs you/)).toHaveTextContent("1");
    expect(screen.getByText(/Showing the newest 1 of 240\sfinished tasks\./)).toBeInTheDocument();
  });

  it("loads older tasks when asked, and stops offering once there are no more", async () => {
    const user = userEvent.setup();
    loadPart();
    const calls = mockApi({ "GET /tasks": { body: { items: [finished(2, "Pay the October rent")], nextCursor: null } } });
    render(<Board />);

    await user.click(screen.getByRole("button", { name: "Show older tasks" }));

    await waitFor(() => expect(state().tasks.map((t) => t.id)).toEqual(["task-1", "old-1", "old-2"]));
    expect(calls[0]!.query.get("cursor")).toBe("page-2");
    expect(screen.queryByRole("button", { name: "Show older tasks" })).not.toBeInTheDocument();
    expect(screen.queryByText(/Showing the newest/)).not.toBeInTheDocument();
  });

  it("keeps the offer and says why when older tasks could not be loaded", async () => {
    const user = userEvent.setup();
    loadPart();
    mockApi({ "GET /tasks": problem(500, "internal-error", "Something went wrong on our side. Try again in a moment.") });
    render(<Board />);

    await user.click(screen.getByRole("button", { name: "Show older tasks" }));

    await waitFor(() => expect(state().toasts.at(-1)?.message).toBe("Something went wrong on our side. Try again in a moment."));
    expect(screen.getByRole("button", { name: "Show older tasks" })).toBeEnabled();
  });

  it("asks the server when the person searches, so that older tasks are found too", async () => {
    const user = userEvent.setup();
    loadPart();
    const calls = mockApi({ "GET /tasks": { body: { items: [finished(3, "Renew the bank guarantee")], nextCursor: null } } });
    render(<Board />);

    await user.type(screen.getByRole("searchbox", { name: "Search tasks on the board" }), "bank");

    expect(await screen.findByText("Renew the bank guarantee")).toBeInTheDocument();
    // One request for the word, not one for each letter.
    expect(calls.map((call) => call.query.get("q"))).toEqual(["bank"]);
  });

  it("searches what it has when every task is loaded", async () => {
    const user = userEvent.setup();
    const calls = mockApi({});
    render(<Board />);

    await user.type(screen.getByRole("searchbox", { name: "Search tasks on the board" }), "sharma");
    await new Promise((resolve) => setTimeout(resolve, 400));

    expect(screen.getAllByText("Pay Sharma Traders").length).toBeGreaterThan(0);
    expect(screen.queryByText(/Showing the newest/)).not.toBeInTheDocument();
    expect(calls).toHaveLength(0);
  });
});

describe("a chat message about a task that is not on the board", () => {
  beforeEach(() => useStore.setState({ tasks: [], approvals: [] }));

  it("loads the task, with the requests it made, and links to it", async () => {
    const user = userEvent.setup();
    const done = { ...TASK_DETAIL, status: "completed" as const };
    const approved = { ...replies().approvals[0]!, status: "approved" as const };
    const calls = mockApi({
      "GET /chats/chat-1": { body: CHAT_DETAIL },
      "GET /tasks/task-1": { body: done },
      "GET /approvals": { body: { items: [approved], nextCursor: null } },
    });

    renderWithQueries(<ChatPage chatId="chat-1" />);

    const link = await screen.findByRole("button", { name: /Pay Sharma Traders/ });
    expect(calls.find((call) => call.path === "/approvals")?.query.get("taskId")).toBe("task-1");
    expect(state().approvals.map((a) => a.status)).toEqual(["approved"]);

    await user.click(link);
    expect(state().drawerTaskId).toBe("task-1");
    expect(state().tasks[0]).toMatchObject({ status: "completed", logLoaded: true });
  });

  it("says so when the task was removed", async () => {
    mockApi({
      "GET /chats/chat-1": { body: CHAT_DETAIL },
      "GET /tasks/task-1": problem(404, "not-found", "This task does not exist."),
      "GET /approvals": { body: { items: [], nextCursor: null } },
    });

    renderWithQueries(<ChatPage chatId="chat-1" />);

    expect(await screen.findByText("This task was removed.")).toBeInTheDocument();
  });

  it("says why when the task could not be loaded", async () => {
    mockApi({
      "GET /chats/chat-1": { body: CHAT_DETAIL },
      "GET /tasks/task-1": problem(403, "forbidden", "Your role does not allow this."),
      "GET /approvals": { body: { items: [], nextCursor: null } },
    });

    renderWithQueries(<ChatPage chatId="chat-1" />);

    expect(await screen.findByText("Your role does not allow this.")).toBeInTheDocument();
  });
});

describe("the team list", () => {
  it("loads again when the team changed elsewhere", async () => {
    signInAs("admin");
    const member = (userId: string, name: string) => ({
      userId,
      name,
      email: `${userId}@northstar.example`,
      role: "operator",
      title: "",
      joinedAt: "2026-03-04T06:00:00Z",
    });
    const members = [member(ASHA.id, ASHA.name)];
    mockApi({ "GET /members": () => ({ body: [...members] }), "GET /invitations": { body: [] } });
    render(<TeamPanel />);
    const list = await screen.findByRole("list", { name: "Members" });
    expect(within(list).getAllByRole("listitem")).toHaveLength(1);

    members.push(member("user-meera", "Meera Iyer"));
    act(() => state().teamChanged());

    expect(await screen.findByText("Meera Iyer")).toBeInTheDocument();
  });
});
