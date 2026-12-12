import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import { toWorkspace } from "../api/adapt";
import type { Schemas } from "../lib/api";
import type { Role } from "../lib/permissions";
import { Agents } from "../pages/Agents";
import { useStore } from "../store/useStore";
import { ASHA, mockApi, signInAs } from "../test/api";
import { renderWithQueries } from "../test/render";
import { AGENT, CHAT, TASK, WORKFLOW, answered, replies, said } from "../test/replies";
import { showTab } from "../test/task";
import { AgentChatDrawer, AssistantChatDrawer } from "./AgentChatDrawer";
import { Header } from "./Header";
import { TaskDetailDrawer } from "./TaskDetailDrawer";

const state = () => useStore.getState();

/** The company as someone of this role sees it. */
function enter(role: Role, change: (data: ReturnType<typeof replies>) => void = () => undefined) {
  const own = signInAs(role);
  const data = replies();
  change(data);
  state().hydrate(own.company.id, toWorkspace(data, ASHA, own));
  return own;
}

/** What the server answers to a message: the message as it is stored, and an answer that is still to be written. */
const sent = (chatId: string, text: string, more: Partial<Schemas["ChatMessageOut"]> = {}): Schemas["ChatSentOut"] => ({
  chat: { ...CHAT, id: chatId, title: text },
  messages: [said(`${chatId}-q`, text, more), answered(`${chatId}-a`, "", { state: "writing", replyTo: `${chatId}-q` })],
});

const drawer = () => within(screen.getByRole("dialog", { name: `Chat with ${AGENT.name}` }));
const menu = async (user: ReturnType<typeof userEvent.setup>) => {
  await user.click(screen.getByRole("button", { name: `${AGENT.name} actions` }));
  return within(screen.getByRole("menu"));
};

beforeEach(() => {
  enter("owner");
  // jsdom has no layout: the thread scrolls to its newest message.
  Element.prototype.scrollIntoView = () => undefined;
});

describe("the chat beside the work", () => {
  it("opens from an agent's menu and goes on in one chat", async () => {
    const user = userEvent.setup();
    const calls = mockApi({
      "POST /chats": { status: 201, body: sent("chat-9", "Is the rent paid?") },
      "POST /chats/chat-9/messages": { status: 201, body: sent("chat-9", "And the deposit?") },
    });
    renderWithQueries(
      <>
        <Agents />
        <AgentChatDrawer />
      </>,
    );

    await user.click((await menu(user)).getByRole("menuitem", { name: "Chat with agent" }));

    // The page behind is still the list of agents. The message can only go to this agent.
    expect(screen.getByRole("heading", { name: "Agents" })).toBeInTheDocument();
    expect(drawer().getByText(/Ask Accounts agent a question, or describe work for it\./)).toBeInTheDocument();
    expect(drawer().queryByRole("button", { name: /Opsdesk assistant/ })).not.toBeInTheDocument();
    await user.type(drawer().getByRole("textbox", { name: `Message to ${AGENT.name}` }), "Is the rent paid?{Enter}");

    expect(await drawer().findByRole("status", { name: `${AGENT.name} is replying` })).toBeInTheDocument();
    expect(calls.at(-1)).toMatchObject({ method: "POST", path: "/chats" });
    expect(calls.at(-1)!.body).toEqual({ text: "Is the rent paid?", agentIds: [AGENT.id], files: [], mode: "each", designer: false });
    // The answer arrives in the drawer as it is written.
    act(() => void state().receiveChatDelta("chat-9", "chat-9-a", 0, "Yes, on 2 December."));
    expect(drawer().getByText("Yes, on 2 December.")).toBeInTheDocument();

    // The next message goes into the same chat, also after the drawer was closed in between.
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await user.click((await menu(user)).getByRole("menuitem", { name: "Chat with agent" }));
    expect(drawer().getByText("Is the rent paid?")).toBeInTheDocument();
    await user.type(drawer().getByRole("textbox", { name: `Message to ${AGENT.name}` }), "And the deposit?{Enter}");
    await waitFor(() => expect(calls.at(-1)).toMatchObject({ method: "POST", path: "/chats/chat-9/messages" }));

    // A new chat on request: the thread is empty again, and the old one stays in the list of chats.
    await user.click(drawer().getByRole("button", { name: "Start a new chat" }));
    expect(drawer().queryByText("Is the rent paid?")).not.toBeInTheDocument();
    expect(state().chats.some((chat) => chat.id === "chat-9")).toBe(true);
    expect(state().agentChatIds).toEqual({});
  });

  it("is a tab of an open task, about that task unless the person says otherwise", async () => {
    const user = userEvent.setup();
    const calls = mockApi({
      "POST /chats": { status: 201, body: sent("chat-9", "Why does this wait?", { aboutTaskId: TASK.id }) },
      "POST /chats/chat-9/messages": { status: 201, body: sent("chat-9", "Anything else waiting?") },
    });
    state().openTask(TASK.id);
    renderWithQueries(<TaskDetailDrawer />);
    const task = () => within(screen.getByRole("dialog", { name: `Task ${TASK.ref}: ${TASK.title}` }));

    // The chat is made when its tab is first opened.
    expect(task().queryByRole("textbox", { name: `Message to ${AGENT.name}` })).not.toBeInTheDocument();
    showTab("Chat");

    const about = task().getByRole("checkbox", { name: `Ask about ${TASK.ref}: ${TASK.title}` });
    expect(about).toBeChecked();
    await user.type(task().getByRole("textbox", { name: `Message to ${AGENT.name}` }), "Why does this wait?{Enter}");
    await waitFor(() => expect(calls.at(-1)!.body).toMatchObject({ text: "Why does this wait?", taskId: TASK.id }));
    // The message says which task it is about.
    expect(await task().findByRole("button", { name: `About ${TASK.ref} ${TASK.title}` })).toBeInTheDocument();

    // Unticked, a message is about no task.
    await user.click(about);
    await user.type(task().getByRole("textbox", { name: `Message to ${AGENT.name}` }), "Anything else waiting?{Enter}");
    await waitFor(() => expect(calls.at(-1)!.path).toBe("/chats/chat-9/messages"));
    expect(calls.at(-1)!.body).not.toHaveProperty("taskId");

    // The task has a chat of its own: the agent's drawer, opened from the board, starts another.
    expect(state().agentChatIds).toEqual({ [`${AGENT.id}:${TASK.id}`]: "chat-9" });
    // Reading another tab and coming back, the conversation is still there.
    showTab("Overview");
    expect(task().queryByRole("textbox", { name: `Message to ${AGENT.name}` })).not.toBeInTheDocument();
    showTab("Chat");
    expect(task().getByText("Anything else waiting?")).toBeVisible();
  });

  it("is not about a task when it is opened from an agent", async () => {
    const user = userEvent.setup();
    mockApi({});
    renderWithQueries(
      <>
        <Agents />
        <AgentChatDrawer />
      </>,
    );

    await user.click((await menu(user)).getByRole("menuitem", { name: "Chat with agent" }));

    expect(drawer().queryByRole("checkbox")).not.toBeInTheDocument();
  });

  it("offers each person what they may do with an agent", async () => {
    const user = userEvent.setup();
    mockApi({});
    const items = async () => (await menu(user)).getAllByRole("menuitem").map((item) => item.textContent);

    const { unmount } = renderWithQueries(<Agents />);
    expect(await items()).toEqual(["Chat with agent", "Edit agent", expect.stringMatching(/^Pause agent/)]);
    unmount();

    enter("operator");
    const second = renderWithQueries(<Agents />);
    expect(await items()).toEqual(["Chat with agent", "View agent"]);
    second.unmount();

    // A viewer may not chat, and the task drawer does not offer it either.
    enter("viewer");
    state().openTask(TASK.id);
    renderWithQueries(
      <>
        <Agents />
        <TaskDetailDrawer />
      </>,
    );
    expect(await screen.findByRole("dialog", { name: `Task ${TASK.ref}: ${TASK.title}` })).toBeInTheDocument();
    expect(screen.getByRole("tab", { name: "Overview" })).toBeInTheDocument();
    expect(screen.queryByRole("tab", { name: "Chat" })).not.toBeInTheDocument();
    act(() => state().openTask(null));
    expect(await items()).toEqual(["View agent"]);
  });

  it("is not offered for an agent that is switched off", async () => {
    const user = userEvent.setup();
    enter("owner", (data) => (data.agents[0]!.enabled = false));
    mockApi({});
    renderWithQueries(<Agents />);

    expect((await menu(user)).getAllByRole("menuitem").map((item) => item.textContent)).toEqual(["Edit agent"]);
  });

  it("pauses and resumes an agent from its menu", async () => {
    const user = userEvent.setup();
    const calls = mockApi({
      [`PATCH /agents/${AGENT.id}`]: { body: { agent: { ...AGENT, paused: true, version: 2 }, workflow: WORKFLOW } },
    });
    renderWithQueries(<Agents />);

    await user.click((await menu(user)).getByRole("menuitem", { name: /^Pause agent/ }));

    await waitFor(() => expect(calls.at(-1)!.body).toMatchObject({ paused: true }));
    expect(state().toasts.at(-1)?.message).toBe(`${AGENT.name} paused`);
    expect((await menu(user)).getByRole("menuitem", { name: /^Resume agent/ })).toBeInTheDocument();
  });

  it("closes when the person goes to another company", async () => {
    mockApi({});
    renderWithQueries(<AgentChatDrawer />);
    act(() => state().openAgentChat(AGENT.id));
    expect(screen.getByRole("dialog", { name: `Chat with ${AGENT.name}` })).toBeInTheDocument();
    act(() => state().setAgentChat(AGENT.id, CHAT.id));

    act(() => state().hydrate("another-company", toWorkspace(replies(), ASHA, signInAs("owner"))));

    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(state().agentChatIds).toEqual({});
  });
});

describe("the Opsdesk assistant beside the work", () => {
  const side = () => within(screen.getByRole("dialog", { name: "Chat with the Opsdesk assistant" }));

  it("opens from the header on any page, and goes on in one chat", async () => {
    const user = userEvent.setup();
    const toAssistant = { agentIds: [], assistant: true };
    const calls = mockApi({
      "POST /chats": {
        status: 201,
        body: {
          chat: { ...CHAT, id: "chat-9", title: "What failed?" },
          messages: [
            said("chat-9-q", "What failed?", toAssistant),
            answered("chat-9-a", "", { agentId: null, assistant: true, state: "writing", replyTo: "chat-9-q" }),
          ],
        },
      },
    });
    renderWithQueries(
      <>
        <Header page="agents" />
        <Agents />
        <AssistantChatDrawer />
      </>,
    );

    await user.click(screen.getByRole("button", { name: "Ask Opsdesk" }));

    // The page behind stays. A message is for the assistant unless the person chooses agents.
    expect(screen.getByRole("heading", { name: "Agents" })).toBeInTheDocument();
    expect(side().getByText(/nothing happens until you confirm/)).toBeInTheDocument();
    await user.type(side().getByRole("textbox", { name: "Message to the Opsdesk assistant" }), "What failed?{Enter}");

    expect(await side().findByRole("status", { name: "Opsdesk assistant is replying" })).toBeInTheDocument();
    expect(calls.at(-1)!.body).toEqual({ text: "What failed?", agentIds: [], files: [], mode: "each", designer: false });
    expect(state().agentChatIds).toEqual({ assistant: "chat-9" });

    // Closed and opened again, the conversation is still there.
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Ask Opsdesk" }));
    expect(side().getByText("What failed?")).toBeInTheDocument();
  });

  it("is not offered on the Chat page, nor to someone who may not chat", () => {
    const { unmount } = renderWithQueries(<Header page="chat" />);
    expect(screen.queryByRole("button", { name: "Ask Opsdesk" })).not.toBeInTheDocument();
    unmount();

    enter("viewer");
    renderWithQueries(<Header page="board" />);
    expect(screen.queryByRole("button", { name: "Ask Opsdesk" })).not.toBeInTheDocument();
  });
});
