import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { toWorkspace } from "../api/adapt";
import type { Schemas } from "../lib/api";
import { useStore } from "../store/useStore";
import { ASHA, mockApi, problem, signInAs } from "../test/api";
import { renderWithQueries } from "../test/render";
import { AGENT, CHAT, TASK, answered, file, replies, said } from "../test/replies";
import { ChatPage } from "./Chat";

const state = () => useStore.getState();
const answer = () => state().chats[0]!.messages.find((m) => m.id === "m2")!;

/** Opens the chat with one message and the agent's answer to it. Gives the requests that were made. */
async function open(reply: Partial<Schemas["ChatMessageOut"]>, routes: Parameters<typeof mockApi>[0] = {}) {
  const messages = [
    said("m1", "Is the rent paid?", { files: [file("f1", "rent-receipt.pdf")] }),
    answered("m2", "", { replyTo: "m1", ...reply }),
  ];
  const calls = mockApi({ "GET /chats/chat-1": { body: { ...CHAT, messages } }, ...routes });
  renderWithQueries(<ChatPage chatId="chat-1" />);
  await screen.findByText("Is the rent paid?");
  return calls;
}

beforeEach(() => {
  const own = signInAs("owner");
  state().hydrate(own.company.id, toWorkspace(replies(), ASHA, own));
  // jsdom has no layout: the page asks whether the window is wide, and scrolls to the newest message.
  window.matchMedia = (query: string) => ({ matches: true, media: query }) as MediaQueryList;
  Element.prototype.scrollIntoView = () => undefined;
});

describe("an agent's answer", () => {
  it("shows that the agent is replying, then the text as it arrives, with its formatting", async () => {
    await open({ state: "writing" });

    expect(screen.getByRole("status", { name: `${AGENT.name} is replying` })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: `Stop ${AGENT.name}'s answer` })).toBeInTheDocument();
    // The file is kept with the message, and opens from there.
    expect(screen.getByRole("button", { name: /rent-receipt\.pdf.*2\spages, 184 KB/ })).toBeInTheDocument();

    const first = "The rent is **paid**:\n\n- ₹45,000 on 2 December\n- nothing";
    act(() => void state().receiveChatDelta("chat-1", "m2", 0, first));
    act(() => void state().receiveChatDelta("chat-1", "m2", first.length, " else is open"));

    expect(screen.queryByRole("status", { name: `${AGENT.name} is replying` })).not.toBeInTheDocument();
    expect(screen.getByText("paid").tagName).toBe("STRONG");
    expect(screen.getAllByRole("listitem").map((item) => item.textContent)).toEqual(
      expect.arrayContaining(["₹45,000 on 2 December", "nothing else is open"]),
    );
    // It is still being written, so it can still be stopped, and there is nothing to ask again for.
    expect(screen.getByRole("button", { name: `Stop ${AGENT.name}'s answer` })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: `Ask ${AGENT.name} again` })).not.toBeInTheDocument();
  });

  it("shows the files it created under its text, and what it did to make them", async () => {
    const user = userEvent.setup();
    const dues = file("f2", "dues.xlsx", { kind: "sheet", pages: 1, made: true, agentId: AGENT.id });
    const step = { kind: "tool" as const, ms: 900, tokensIn: 0, tokensOut: 0 };
    await open({
      state: "done",
      text: "Here is the list.",
      files: [dues],
      doneAt: "2026-12-01T06:00:09Z",
      steps: [
        { ...step, name: "create_spreadsheet" },
        { ...step, name: "create_document" },
      ],
    });

    const card = screen.getByRole("button", { name: /^dues\.xlsx/ });
    expect(card).toHaveTextContent(`Created by ${AGENT.name}`);
    expect(screen.getByText("Here is the list.").compareDocumentPosition(card)).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(screen.getByText("Created an Excel file")).toBeInTheDocument();
    expect(screen.getByText("Created a file")).toBeInTheDocument();

    await user.click(card);
    expect(state().viewing?.name).toBe("dues.xlsx");
  });

  it("shows formatting, and nothing a text could use to do harm", async () => {
    const text = [
      "# Summary",
      "See [the guide](https://example.com/guide) and [this](javascript:alert(1)).",
      '<img src="x" onerror="alert(1)"> <script>alert(1)</script>',
      "![a picture](https://example.com/track.png)",
      "Run `tally sync` first.",
    ].join("\n\n");
    await open({ text });

    const guide = screen.getByRole("link", { name: "the guide" });
    expect(guide).toHaveAttribute("href", "https://example.com/guide");
    expect(guide).toHaveAttribute("target", "_blank");
    expect(guide).toHaveAttribute("rel", "noreferrer noopener");
    // An address that would run code is not an address any more.
    expect(screen.getByText("this")).not.toHaveAttribute("href", expect.stringContaining("javascript"));
    expect(document.querySelector("img, script")).toBeNull();
    expect(screen.queryByRole("heading", { name: "Summary" })).not.toBeInTheDocument();
    expect(screen.getByText("Summary")).toBeInTheDocument();
    expect(screen.getByText("tally sync").tagName).toBe("CODE");
  });

  it("stops when the person asks, and can then be asked for again", async () => {
    const user = userEvent.setup();
    const calls = await open(
      { state: "writing", text: "The rent" },
      {
        "POST /chats/chat-1/messages/m2/stop": { body: answered("m2", "The rent", { state: "stopped", replyTo: "m1" }) },
        "POST /chats/chat-1/messages/m2/retry": { body: answered("m2", "", { state: "writing", replyTo: "m1" }) },
      },
    );

    await user.click(await screen.findByRole("button", { name: `Stop ${AGENT.name}'s answer` }));

    expect(await screen.findByText("You stopped this answer.")).toBeInTheDocument();
    expect(screen.getByText("The rent")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: `Stop ${AGENT.name}'s answer` })).not.toBeInTheDocument();
    await waitFor(() => expect(calls.some((call) => call.path === "/chats/chat-1/messages/m2/stop")).toBe(true));

    await user.click(screen.getByRole("button", { name: `Ask ${AGENT.name} again` }));

    expect(await screen.findByRole("status", { name: `${AGENT.name} is replying` })).toBeInTheDocument();
    expect(screen.queryByText("You stopped this answer.")).not.toBeInTheDocument();
    expect(answer()).toMatchObject({ state: "writing", text: "" });
  });

  it("says why no answer came, and asks again on request", async () => {
    const user = userEvent.setup();
    const reason = "Claude is busy or cannot be reached right now. Try again in a few minutes.";
    let refuse = true;
    await open(
      { state: "failed", text: reason },
      {
        "POST /chats/chat-1/messages/m2/retry": () =>
          refuse
            ? problem(422, "invalid", "This agent no longer exists or is switched off. Send your message to another agent.")
            : { body: answered("m2", "", { state: "writing", replyTo: "m1" }) },
      },
    );

    expect(await screen.findByText(reason)).toBeInTheDocument();
    const again = screen.getByRole("button", { name: `Ask ${AGENT.name} again` });

    await user.click(again);
    // The reason is a toast (the app's frame shows those), and the answer stays as it was.
    await waitFor(() =>
      expect(state().toasts.at(-1)).toMatchObject({
        tone: "failure",
        message: "This agent no longer exists or is switched off. Send your message to another agent.",
      }),
    );
    expect(screen.getByText(reason)).toBeInTheDocument();

    refuse = false;
    await user.click(again);
    expect(await screen.findByRole("status", { name: `${AGENT.name} is replying` })).toBeInTheDocument();
    expect(screen.queryByText(reason)).not.toBeInTheDocument();
  });

  it("is not offered again when it has already created a task", async () => {
    await open({ state: "stopped", text: "I created the task and", taskId: TASK.id });

    expect(await screen.findByText("You stopped this answer.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: new RegExp(TASK.title) })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: `Ask ${AGENT.name} again` })).not.toBeInTheDocument();
  });
});

/** The button that says who a message is for, and opens the list to choose. */
const picker = () => screen.getAllByRole("button").find((button) => button.getAttribute("aria-haspopup") === "listbox")!;
/** An agent in the open list. */
const agentOption = (name: string) =>
  within(screen.getByRole("listbox", { name: "Agents" })).getByRole("option", { name: new RegExp(name) });
/** The team designer in the open list. */
const designerChoice = () => screen.getByRole("button", { name: /Proposes new agents/ });

describe("the team designer", () => {
  const start = () => {
    mockApi({});
    renderWithQueries(<ChatPage />);
  };

  it("is written to on its own, and its message names no agent", async () => {
    const user = userEvent.setup();
    const sent: Schemas["ChatSentOut"] = {
      chat: { ...CHAT, id: "chat-2", title: "Help me set up agents" },
      messages: [
        said("m10", "We sell packaging.", { agentIds: [], designer: true }),
        answered("m11", "", { agentId: null, designer: true, state: "writing", replyTo: "m10" }),
      ],
    };
    const calls = mockApi({
      "POST /chats": { status: 201, body: sent },
      "GET /chats/chat-2": { body: { ...sent.chat, messages: sent.messages } },
    });
    renderWithQueries(<ChatPage />);
    await user.click(picker());
    await user.click(within(agentOption(AGENT.name)).getByRole("button"));
    await user.click(designerChoice());

    // Choosing the designer lets the agent go.
    expect(agentOption(AGENT.name)).toHaveAttribute("aria-selected", "false");
    expect(designerChoice()).toHaveAttribute("aria-pressed", "true");
    expect(picker()).toHaveTextContent("Team designer");
    expect(screen.getByText("The team designer proposes agents. Nothing is created until you approve it.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Help me set up agents for my company." })).toBeInTheDocument();
    await user.type(screen.getByRole("textbox", { name: "Message to the team designer" }), "We sell packaging.");
    await user.click(screen.getByRole("button", { name: "Send" }));

    await waitFor(() =>
      expect(calls.find((call) => call.method === "POST")?.body).toEqual({
        text: "We sell packaging.",
        agentIds: [],
        files: [],
        mode: "each",
        designer: true,
      }),
    );
  });

  it("lets the designer go when an agent is chosen", async () => {
    const user = userEvent.setup();
    start();
    await user.click(picker());
    await user.click(designerChoice());
    await user.click(within(agentOption(AGENT.name)).getByRole("button"));

    expect(designerChoice()).toHaveAttribute("aria-pressed", "false");
    expect(picker()).toHaveTextContent(AGENT.name);
    expect(screen.getByRole("textbox", { name: "Message to your agents" })).toBeInTheDocument();
  });

  it("is not offered to someone who may not add agents", async () => {
    const user = userEvent.setup();
    const own = signInAs("operator");
    state().hydrate(own.company.id, toWorkspace(replies(), ASHA, own));
    start();
    await user.click(picker());

    expect(agentOption(AGENT.name)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Proposes new agents/ })).not.toBeInTheDocument();
  });

  it("is who an owner starts with when the company has no agent", () => {
    const own = signInAs("owner");
    state().hydrate(own.company.id, toWorkspace({ ...replies(), agents: [] }, ASHA, own));
    start();

    expect(screen.getByRole("heading", { name: "Which agents does your company need?" })).toBeInTheDocument();
    expect(screen.getByRole("textbox", { name: "Message to the team designer" })).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Create an agent" })).not.toBeInTheDocument();
  });

  it("shows its answer under its own name, with the team it proposed", async () => {
    const messages = [
      said("m1", "Propose a team.", { agentIds: [], designer: true }),
      answered("m2", "I propose two agents.", { agentId: null, designer: true, replyTo: "m1", planId: "plan-1" }),
    ];
    mockApi({ "GET /chats/chat-1": { body: { ...CHAT, messages } } });
    renderWithQueries(<ChatPage chatId="chat-1" />);

    expect(await screen.findByText("I propose two agents.")).toBeInTheDocument();
    expect(screen.getAllByText("Team designer").length).toBeGreaterThan(1);
    expect(screen.queryByText("Removed agent")).not.toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Review the proposed team/ })).toHaveAttribute("href", "#/agents/team?plan=plan-1");
    // A follow-up in this chat goes to the designer again.
    expect(await screen.findByRole("textbox", { name: "Message to the team designer" })).toBeInTheDocument();
  });
});

describe("the Opsdesk assistant", () => {
  type Change = Schemas["ChatChangeOut"];
  const change = (more: Partial<Change> = {}): Change => ({
    id: "change-1",
    kind: "company.update",
    status: "proposed",
    title: "Change the company profile",
    lines: [{ label: "Location", before: "Pune, Maharashtra", after: "Kochi, Kerala" }],
    targetKind: "company",
    targetId: null,
    result: null,
    createdAt: "2026-01-01T10:00:00.000Z",
    decidedAt: null,
    ...more,
  });
  /** A chat in which the assistant proposed these changes. */
  const proposed = async (changes: Change[], routes: Parameters<typeof mockApi>[0] = {}) => {
    const messages = [
      said("m1", "Move us to Kochi.", { agentIds: [], assistant: true }),
      answered("m2", "I propose to change the location.", { agentId: null, assistant: true, replyTo: "m1", changes }),
    ];
    const calls = mockApi({ "GET /chats/chat-1": { body: { ...CHAT, messages } }, ...routes });
    renderWithQueries(<ChatPage chatId="chat-1" />);
    await screen.findByText("I propose to change the location.");
    return calls;
  };
  const card = (title = "Change the company profile") => within(screen.getByRole("article", { name: title }));

  it("is who a message is for when no agent is chosen", async () => {
    const user = userEvent.setup();
    const sent: Schemas["ChatSentOut"] = {
      chat: { ...CHAT, id: "chat-2", title: "What is waiting?" },
      messages: [
        said("m10", "What is waiting?", { agentIds: [], assistant: true }),
        answered("m11", "", { agentId: null, assistant: true, state: "writing", replyTo: "m10" }),
      ],
    };
    const calls = mockApi({ "POST /chats": { status: 201, body: sent } });
    renderWithQueries(<ChatPage />);

    expect(screen.getByRole("heading", { name: "How can Opsdesk help?" })).toBeInTheDocument();
    expect(picker()).toHaveTextContent("Opsdesk assistant");
    expect(screen.getByRole("button", { name: "Give me an overview of how the company is doing." })).toBeInTheDocument();
    await user.type(screen.getByRole("textbox", { name: "Message to the Opsdesk assistant" }), "What is waiting?{Enter}");

    await waitFor(() =>
      expect(calls.find((call) => call.method === "POST")?.body).toEqual({
        text: "What is waiting?",
        agentIds: [],
        files: [],
        mode: "each",
        designer: false,
      }),
    );
  });

  it("is let go when an agent is chosen, and chosen again from the list", async () => {
    const user = userEvent.setup();
    mockApi({});
    renderWithQueries(<ChatPage />);
    await user.click(picker());
    const assistant = () => screen.getByRole("button", { name: /Knows and can change the company/ });
    expect(assistant()).toHaveAttribute("aria-pressed", "true");

    await user.click(within(agentOption(AGENT.name)).getByRole("button"));
    expect(assistant()).toHaveAttribute("aria-pressed", "false");
    expect(screen.getByRole("textbox", { name: "Message to your agents" })).toBeInTheDocument();

    await user.click(assistant());
    expect(agentOption(AGENT.name)).toHaveAttribute("aria-selected", "false");
    expect(screen.getByRole("textbox", { name: "Message to the Opsdesk assistant" })).toBeInTheDocument();
    expect(
      screen.getByText("The Opsdesk assistant answers for the whole company. Nothing changes until you confirm it."),
    ).toBeInTheDocument();
  });

  it("shows what it proposes, and the change is done when the person confirms", async () => {
    const user = userEvent.setup();
    const done = change({ status: "done", result: "Changed the company profile.", decidedAt: "2026-01-01T10:01:00.000Z" });
    const calls = await proposed([change()], { "POST /chats/chat-1/changes/change-1/confirm": { body: done } });

    // Its answer is under its own name, and a follow-up goes to it again.
    expect(screen.getAllByText("Opsdesk assistant").length).toBeGreaterThan(1);
    expect(screen.queryByText("Removed agent")).not.toBeInTheDocument();
    expect(await screen.findByRole("textbox", { name: "Message to the Opsdesk assistant" })).toBeInTheDocument();
    // The card says what is so now and what it would become. Nothing was asked of the server yet.
    expect(card().getByText("Location")).toBeInTheDocument();
    expect(card().getByText("Pune, Maharashtra").closest("del")).not.toBeNull();
    expect(card().getByText("Kochi, Kerala").closest("ins")).not.toBeNull();
    expect(card().getByText("Nothing changes until you confirm.")).toBeInTheDocument();
    expect(calls.some((call) => call.method === "POST")).toBe(false);

    await user.click(card().getByRole("button", { name: "Confirm" }));

    expect(await card().findByText("Changed the company profile.")).toBeInTheDocument();
    expect(card().queryByRole("button", { name: "Confirm" })).not.toBeInTheDocument();
    expect(card().queryByRole("button", { name: "Dismiss" })).not.toBeInTheDocument();
    expect(card().getByRole("link", { name: "Open the company profile" })).toHaveAttribute("href", "#/settings?section=company");
    expect(answer().changes?.[0]).toMatchObject({ status: "done", result: "Changed the company profile." });
  });

  it("says why a change was not done, and leaves the chat as it is", async () => {
    const user = userEvent.setup();
    const reason = "The company profile changed after this was proposed. Ask the assistant again.";
    await proposed([change()], { "POST /chats/chat-1/changes/change-1/confirm": problem(409, "stale-change", reason) });
    const reloads = state().reloads;

    await user.click(card().getByRole("button", { name: "Confirm" }));

    expect(await card().findByRole("alert")).toHaveTextContent(`Not done. ${reason}`);
    // It can be dismissed or tried again, and the chat was not read anew: its messages are still there.
    expect(card().getByRole("button", { name: "Confirm" })).toBeEnabled();
    expect(state().reloads).toBe(reloads);
    expect(state().toasts).toEqual([]);
    expect(screen.getByText("I propose to change the location.")).toBeInTheDocument();
  });

  it("drops a change the person dismisses", async () => {
    const user = userEvent.setup();
    const gone = change({ status: "dismissed", decidedAt: "2026-01-01T10:01:00.000Z" });
    await proposed([change()], { "POST /chats/chat-1/changes/change-1/dismiss": { body: gone } });

    await user.click(card().getByRole("button", { name: "Dismiss" }));

    expect(await card().findByText("Dismissed. Nothing was changed.")).toBeInTheDocument();
    expect(card().queryByRole("button", { name: "Confirm" })).not.toBeInTheDocument();
  });

  it("links a task it created, and shows no cards while the answer is written", async () => {
    const user = userEvent.setup();
    const made = change({
      kind: "task.create",
      title: "Give Accounts agent a task",
      status: "done",
      result: "Created task ACC-7843. It is in its agent's queue and starts by itself.",
      targetKind: "task",
      targetId: TASK.id,
    });
    await proposed([made]);

    await user.click(card("Give Accounts agent a task").getByRole("button", { name: "Open the task" }));
    expect(state().drawerTaskId).toBe(TASK.id);

    act(() =>
      useStore.setState((s) => ({ chats: s.chats.map((c) => ({ ...c, messages: c.messages.map((m) => ({ ...m, state: "writing" })) })) })),
    );
    expect(screen.queryByRole("list", { name: "Proposed changes" })).not.toBeInTheDocument();
  });

  it("starts the person's own sign-in for an app, and says when it is connected", async () => {
    const user = userEvent.setup();
    const assign = vi.fn();
    vi.stubGlobal("location", { ...window.location, hash: window.location.hash, assign });
    const connect = change({
      kind: "connection.connect",
      title: "Connect Gmail",
      lines: [{ label: "Gmail", before: "Not connected", after: "Connected, once you have signed in there and allowed Opsdesk" }],
      targetKind: "integration",
      targetId: "int-gmail",
    });
    const calls = await proposed([connect], {
      "POST /integrations/int-gmail/connect": { body: { url: "https://accounts.google.test/consent?state=sealed" } },
    });

    // No Confirm: nothing on the server connects for a person.
    expect(card("Connect Gmail").queryByRole("button", { name: "Confirm" })).not.toBeInTheDocument();
    await user.click(card("Connect Gmail").getByRole("button", { name: "Connect Gmail" }));

    await waitFor(() => expect(assign).toHaveBeenCalledWith("https://accounts.google.test/consent?state=sealed"));
    expect(calls.some((call) => call.path.includes("/changes/"))).toBe(false);

    // Back from the provider, the app is connected and the card says so.
    act(() =>
      useStore.setState((s) => ({
        integrations: s.integrations.map((one) =>
          one.id === "int-gmail" ? { ...one, status: "connected", account: "accounts@northstar.example" } : one,
        ),
      })),
    );
    expect(card("Connect Gmail").getByRole("status")).toHaveTextContent("Connected as accounts@northstar.example.");
    expect(card("Connect Gmail").queryByRole("button", { name: "Connect Gmail" })).not.toBeInTheDocument();
    vi.unstubAllGlobals();
  });
});

describe("a new chat", () => {
  it("shows the send button once there is something to send, and keeps the welcome", async () => {
    const user = userEvent.setup();
    mockApi({});
    renderWithQueries(<ChatPage />);
    await user.click(picker());

    // Each agent in the list says in a line what it is for.
    expect(agentOption(AGENT.name)).toHaveTextContent(AGENT.description.split(".")[0]!);
    await user.click(within(agentOption(AGENT.name)).getByRole("button"));
    // The agent is named once, in the picker.
    expect(picker()).toHaveTextContent(AGENT.name);
    expect(screen.getByRole("heading", { name: "How can Opsdesk help?" })).toBeInTheDocument();
    // Nothing to send yet, so there is no send button.
    expect(screen.queryByRole("button", { name: "Send" })).not.toBeInTheDocument();

    await user.type(screen.getByRole("textbox", { name: "Message to your agents" }), "Is the rent paid?");

    expect(screen.getByRole("button", { name: "Send" })).toBeInTheDocument();
    // The welcome and the suggestions stay while the person writes.
    expect(screen.getByRole("heading", { name: "How can Opsdesk help?" })).toBeInTheDocument();
    expect(screen.getByRole("list", { name: "Suggestions" })).toBeInTheDocument();

    // Emptied again, there is nothing to send.
    await user.clear(screen.getByRole("textbox", { name: "Message to your agents" }));
    expect(screen.queryByRole("button", { name: "Send" })).not.toBeInTheDocument();
  });
});

describe("a message's actions", () => {
  it("copies an answer's words", async () => {
    const user = userEvent.setup();
    await open({ text: "The rent is paid." });

    const answerBox = screen.getByText("The rent is paid.").closest(".group\\/message") as HTMLElement;
    await user.click(within(answerBox).getByRole("button", { name: "Copy message" }));

    expect(await navigator.clipboard.readText()).toBe("The rent is paid.");
    expect(within(answerBox).getByRole("button", { name: "Copied" })).toBeInTheDocument();
  });

  it("puts a sent message back in the box to change and send again", async () => {
    const user = userEvent.setup();
    await open({ text: "Yes." });

    await user.click(screen.getByRole("button", { name: "Edit message" }));

    const box = screen.getByRole("textbox", { name: "Message to your agents" });
    expect(box).toHaveValue("Is the rent paid?");
    await waitFor(() => expect(box).toHaveFocus());
    // It goes to the agent the message went to.
    expect(screen.getByRole("button", { name: "Send" })).toBeInTheDocument();
  });

  it("is stopped from the send button while an answer is written, not from under the answer", async () => {
    await open({ state: "writing" });

    const stop = screen.getByRole("button", { name: `Stop ${AGENT.name}'s answer` });
    expect(stop.closest(".group\\/message")).toBeNull();
    expect(screen.queryByRole("button", { name: "Send" })).not.toBeInTheDocument();
  });
});

describe("how long an answer took", () => {
  it("shows the total beside the time, and each step when pointed at", async () => {
    const user = userEvent.setup();
    await open({
      text: "The rent is paid.",
      beganAt: "2026-01-01T10:00:00.000Z",
      doneAt: "2026-01-01T10:00:14.000Z",
      steps: [
        { kind: "preparing", name: "", ms: 400, tokensIn: 0, tokensOut: 0 },
        { kind: "thinking", name: "", ms: 2100, tokensIn: 0, tokensOut: 0 },
        { kind: "tool", name: "read_task", ms: 300, tokensIn: 0, tokensOut: 0 },
        { kind: "writing", name: "", ms: 11_000, tokensIn: 0, tokensOut: 0 },
      ],
    });

    const total = screen.getByRole("button", { name: "Took 14s" });
    await user.hover(total);

    const tip = screen.getByRole("tooltip");
    expect(tip).toHaveTextContent("How the 14s went");
    expect(tip).toHaveTextContent("Waiting to start0.2s");
    expect(tip).toHaveTextContent("Getting ready0.4s");
    expect(tip).toHaveTextContent("Thinking2.1s");
    expect(tip).toHaveTextContent("Read a task0.3s");
    expect(tip).toHaveTextContent("Writing11s");
  });

  it("shows the tokens the answer used beside the time, and what was read and written when pointed at", async () => {
    const user = userEvent.setup();
    await open({
      text: "The rent is paid.",
      beganAt: "2026-01-01T10:00:00.000Z",
      doneAt: "2026-01-01T10:00:14.000Z",
      steps: [
        { kind: "preparing", name: "", ms: 400, tokensIn: 0, tokensOut: 0 },
        { kind: "thinking", name: "", ms: 2100, tokensIn: 11_200, tokensOut: 90 },
        { kind: "tool", name: "read_task", ms: 300, tokensIn: 0, tokensOut: 0 },
        { kind: "writing", name: "", ms: 11_000, tokensIn: 11_950, tokensOut: 310 },
      ],
    });

    const total = screen.getByRole("button", { name: /^Took 14s and 23,550.tokens$/ });
    expect(total).toHaveTextContent(/14s·24k.tokens/);
    await user.hover(total);

    const tip = screen.getByRole("tooltip");
    expect(tip).toHaveTextContent("Tokens read23,150");
    expect(tip).toHaveTextContent("Tokens written400");
  });

  it("says nothing of tokens for an answer written before Opsdesk kept them", async () => {
    await open({
      text: "The rent is paid.",
      beganAt: "2026-01-01T10:00:00.000Z",
      doneAt: "2026-01-01T10:00:14.000Z",
      steps: [{ kind: "writing", name: "", ms: 11_000, tokensIn: 0, tokensOut: 0 }],
    });

    expect(screen.getByRole("button", { name: "Took 14s" })).not.toHaveTextContent(/token/);
  });

  it("shows no time for an answer written before Opsdesk kept it", async () => {
    await open({ text: "The rent is paid." });

    expect(screen.queryByRole("button", { name: /^Took/ })).not.toBeInTheDocument();
  });
});

describe("the list of chats", () => {
  it("renames a chat in place", async () => {
    const user = userEvent.setup();
    const calls = await open({ text: "Yes." }, { "PATCH /chats/chat-1": { body: { ...CHAT, title: "Rent, December" } } });
    const list = within(screen.getByRole("complementary", { name: "Chats" }));

    await user.click(list.getByRole("button", { name: `Rename chat ${CHAT.title}` }));
    const box = list.getByLabelText(`New title for ${CHAT.title}`);
    expect(box).toHaveValue(CHAT.title);
    await user.clear(box);
    await user.type(box, "Rent, December{Enter}");

    expect(await list.findByRole("link", { name: "Rent, December" })).toBeInTheDocument();
    expect(calls.find((call) => call.method === "PATCH")?.body).toEqual({ title: "Rent, December" });

    // Escape leaves the title as it is.
    await user.click(list.getByRole("button", { name: "Rename chat Rent, December" }));
    await user.type(list.getByLabelText("New title for Rent, December"), " and more{Escape}");
    expect(list.getByRole("link", { name: "Rent, December" })).toBeInTheDocument();
    expect(calls.filter((call) => call.method === "PATCH")).toHaveLength(1);
  });
});
