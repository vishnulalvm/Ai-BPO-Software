import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { toWorkspace } from "../api/adapt";
import { NewTaskModal } from "../components/NewTaskModal";
import type { Role } from "../lib/permissions";
import { useStore } from "../store/useStore";
import { ASHA, mockApi, problem, signInAs } from "../test/api";
import { renderWithQueries } from "../test/render";
import { AGENT, CHAT_DETAIL, COMPANY, PROVIDERS, SETTINGS, TASK_DETAIL, USAGE, WORKFLOW, replies } from "../test/replies";
import { AgentBuilder } from "./AgentBuilder";
import { ChatPage } from "./Chat";
import { Settings } from "./Settings";

const state = () => useStore.getState();
const DOWN = problem(500, "internal-error", "Something went wrong on our side. Try again in a moment.");

function load(role: Role = "owner", change: (data: ReturnType<typeof replies>) => void = () => undefined) {
  const own = signInAs(role);
  const data = replies();
  change(data);
  state().hydrate(own.company.id, toWorkspace(data, ASHA, own));
}

beforeEach(() => {
  load();
  // jsdom has no layout: some screens ask whether the window is wide.
  window.matchMedia = (query: string) => ({ matches: true, media: query }) as MediaQueryList;
  Element.prototype.scrollIntoView = () => undefined;
  // The workflow canvas measures itself.
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
});

describe("adding a task", () => {
  it("keeps the form as typed and says why when the server refuses, then closes once the task is saved", async () => {
    const user = userEvent.setup();
    const onClose = vi.fn();
    let refuse = true;
    const calls = mockApi({
      "POST /tasks": () =>
        refuse
          ? problem(422, "invalid", "Accounts agent is switched off. Switch it on, or pick another agent.")
          : { status: 201, body: { ...TASK_DETAIL, id: "task-2", ref: "ACC-7843", title: "Reconcile petty cash" } },
    });
    renderWithQueries(<NewTaskModal onClose={onClose} />);

    // One box: its first line is the task's name, the rest its details.
    await user.type(screen.getByLabelText("What should the agent do?"), "Reconcile petty cash{Enter}For November.");
    await user.click(screen.getByRole("button", { name: "Add task" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Accounts agent is switched off. Switch it on, or pick another agent.");
    expect(screen.getByLabelText("What should the agent do?")).toHaveValue("Reconcile petty cash\nFor November.");
    expect(onClose).not.toHaveBeenCalled();
    expect(state().tasks).toHaveLength(1);

    refuse = false;
    await user.click(screen.getByRole("button", { name: "Add task" }));

    await waitFor(() => expect(onClose).toHaveBeenCalledOnce());
    expect(calls).toHaveLength(2);
    expect(calls[1]!.body).toMatchObject({
      title: "Reconcile petty cash",
      description: "For November.",
      agentId: AGENT.id,
      priority: "medium",
    });
    // A second try is a new request, not a repeat of the first.
    expect(calls[1]!.headers.get("Idempotency-Key")).not.toBe(calls[0]!.headers.get("Idempotency-Key"));
    expect(state().tasks.map((task) => task.id)).toEqual(["task-2", "task-1"]);
  });

  it("does not ask the server for a task without a title", async () => {
    const user = userEvent.setup();
    const calls = mockApi({});
    renderWithQueries(<NewTaskModal onClose={() => undefined} />);

    await user.click(screen.getByRole("button", { name: "Add task" }));

    expect(screen.getByText(/^Say what the agent should do/)).toBeInTheDocument();
    expect(calls).toHaveLength(0);
  });
});

describe("sending a chat message", () => {
  it("puts the message back in the box and says why when it was not sent", async () => {
    const user = userEvent.setup();
    mockApi({ "GET /chats/chat-1": { body: CHAT_DETAIL }, "POST /chats/chat-1/messages": DOWN });
    renderWithQueries(<ChatPage chatId="chat-1" />);
    await screen.findByText("I made a task for it.");
    // The follow-up goes to the agent of the last message.
    expect(screen.getByRole("button", { name: AGENT.name, expanded: false })).toHaveAttribute("aria-haspopup", "listbox");

    const box = screen.getByLabelText("Message to your agents");
    await user.type(box, "Pay the rent{Enter}");

    expect(
      await screen.findByText("Your message was not sent. Something went wrong on our side. Try again in a moment."),
    ).toBeInTheDocument();
    expect(box).toHaveValue("Pay the rent");
    // The message is not left in the thread as if it had been sent.
    expect(screen.queryByText("Pay the rent", { selector: "p" })).not.toBeInTheDocument();
    expect(state().chats[0]!.messages.every((message) => !message.pending)).toBe(true);
  });
});

describe("settings", () => {
  const nameField = () => screen.getByLabelText("Company name");

  it("saves a field when the person leaves it, and not before", async () => {
    const user = userEvent.setup();
    const calls = mockApi({ "PATCH /company": { body: { ...COMPANY, name: "Northstar Traders", version: 2 } } });
    renderWithQueries(<Settings section="company" />);

    await user.clear(nameField());
    await user.type(nameField(), "Northstar Traders");
    expect(calls).toHaveLength(0);
    await user.tab();

    await waitFor(() => expect(state().company.version).toBe(2));
    expect(calls).toHaveLength(1);
    expect(calls[0]!.body).toEqual({ name: "Northstar Traders", version: 1 });
    expect(nameField()).toHaveValue("Northstar Traders");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("keeps what was typed and shows the server's reason under the field when the save is refused", async () => {
    const user = userEvent.setup();
    mockApi({ "PATCH /company": DOWN });
    renderWithQueries(<Settings section="company" />);

    await user.clear(nameField());
    await user.type(nameField(), "Northstar Traders{Enter}");

    expect(await screen.findByRole("alert")).toHaveTextContent("Something went wrong on our side. Try again in a moment.");
    expect(nameField()).toHaveValue("Northstar Traders");
    expect(nameField()).toHaveAccessibleDescription("Something went wrong on our side. Try again in a moment.");
    expect(state().company.name).toBe(COMPANY.name);
    expect(state().toasts).toHaveLength(0);

    await user.click(nameField());
    await user.keyboard("{Escape}");
    expect(nameField()).toHaveValue(COMPANY.name);
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
  });

  it("checks a value before it is sent", async () => {
    const user = userEvent.setup();
    const calls = mockApi({});
    renderWithQueries(<Settings section="company" />);

    await user.clear(screen.getByLabelText("Time zone"));
    await user.type(screen.getByLabelText("Time zone"), "India{Enter}");

    expect(screen.getByRole("alert")).toHaveTextContent("Enter a time zone such as Asia/Kolkata.");
    expect(calls).toHaveLength(0);
  });

  it("adds a department and keeps the name in the box when the server refuses it", async () => {
    const user = userEvent.setup();
    let refuse = true;
    mockApi({
      "POST /departments": () =>
        refuse
          ? problem(422, "invalid", "There is already a department named Quality.")
          : { status: 201, body: { id: "dep-quality", name: "Quality" } },
    });
    renderWithQueries(<Settings section="departments" />);

    const box = screen.getByLabelText("New department");
    await user.type(box, "Quality{Enter}");
    expect(await screen.findByRole("alert")).toHaveTextContent("There is already a department named Quality.");
    expect(box).toHaveValue("Quality");

    refuse = false;
    await user.type(box, "{Enter}");
    expect(await screen.findByLabelText("Name of the Quality department")).toHaveValue("Quality");
    expect(box).toHaveValue("");
  });

  it("lets only someone who manages billing change the billing mode", async () => {
    const user = userEvent.setup();
    const calls = mockApi({
      "GET /usage": { body: USAGE },
      "PATCH /settings": { body: { ...SETTINGS, billingMode: "byok", version: 2 } },
    });

    load("admin");
    const { unmount } = renderWithQueries(<Settings section="billing" />);
    expect(screen.getByRole("radio", { name: /Bring your own key/ })).toBeDisabled();
    expect(screen.getByText("Only an owner can change the billing mode.")).toBeInTheDocument();
    unmount();

    load("owner");
    renderWithQueries(<Settings section="billing" />);
    await user.click(screen.getByRole("radio", { name: /Bring your own key/ }));

    await waitFor(() => expect(state().settings.version).toBe(2));
    expect(calls.find((call) => call.method === "PATCH")!.body).toMatchObject({ billingMode: "byok", version: 1 });
    expect(screen.queryByText("Only an owner can change the billing mode.")).not.toBeInTheDocument();
  });
});

describe("open models on the person's own computer", () => {
  afterEach(() => vi.unstubAllGlobals());

  it("are announced, not offered, and this computer can be checked", async () => {
    const user = userEvent.setup();
    vi.stubGlobal("navigator", {
      ...navigator,
      deviceMemory: 8,
      hardwareConcurrency: 4,
      gpu: { requestAdapter: () => Promise.resolve({}) },
    });
    load("owner");
    renderWithQueries(<Settings section="providers" />);

    const card = within(screen.getByRole("region", { name: "Open models on your own computer" }));
    expect(card.getByText("Coming soon")).toBeInTheDocument();
    expect(card.getByText(/It is not available yet/)).toBeInTheDocument();
    // Nothing to switch on, nothing to download.
    expect(card.queryByRole("switch")).not.toBeInTheDocument();
    expect(card.queryByRole("button", { name: /download/i })).not.toBeInTheDocument();

    await user.click(card.getByRole("button", { name: "Check this computer" }));

    const report = within(await card.findByRole("status"));
    expect(report.getByText("This computer could run a small open model, slowly.")).toBeInTheDocument();
    expect(report.getByText("8 GB or more", { exact: false })).toBeInTheDocument();
    expect(report.getByText("4 cores", { exact: false })).toBeInTheDocument();
    expect(report.getByText(/You are in a browser/)).toBeInTheDocument();
    expect(card.getByRole("button", { name: "Check again" })).toBeInTheDocument();
  });

  it("says which model does which work", () => {
    load("owner");
    renderWithQueries(<Settings section="providers" />);

    expect(screen.getByText(/The smaller model answers questions in a chat/)).toBeInTheDocument();
  });
});

describe("AI providers", () => {
  const KEY = "sk-ant-api03-not-a-real-key-7Qx4";
  const withKey = [{ ...PROVIDERS[0]!, hasKey: true, keyHint: "7Qx4", keySavedAt: "2026-12-08T06:30:00Z" }, PROVIDERS[1]!, PROVIDERS[2]!];
  const NAME = { claude: "Claude", openai: "OpenAI", gemini: "Gemini" };
  const row = (name: string) => screen.getByText(name, { selector: "p" }).closest("li")!;

  /** The company pays its providers itself, and has no key for Claude yet. */
  const payingDirectly = (role: Role = "owner", providers = PROVIDERS) =>
    load(role, (data) => {
      data.settings = { ...SETTINGS, billingMode: "byok" };
      data.providers = providers.map((provider) =>
        provider.hasKey ? provider : { ...provider, ready: false, problem: `Add your ${NAME[provider.provider]} API key.` },
      );
    });

  it("says which providers agents can use, and what is missing for one that they cannot", () => {
    load("owner", (data) => {
      data.settings = { ...SETTINGS, enabledProviders: { claude: true, openai: true, gemini: false } };
      data.providers = [
        PROVIDERS[0]!,
        { ...PROVIDERS[1]!, problem: "Opsdesk has no OpenAI account on this server yet." },
        { ...PROVIDERS[2]!, problem: "Opsdesk has no Gemini account on this server yet." },
      ];
    });
    renderWithQueries(<Settings section="providers" />);

    expect(within(row("Claude")).getByText("Ready for agents.")).toBeInTheDocument();
    expect(
      within(row("OpenAI")).getByText(/^Not ready\. Opsdesk has no OpenAI account on this server yet\. To use your own account/),
    ).toBeInTheDocument();
    // A provider that is switched off says nothing about being ready.
    expect(within(row("Gemini")).queryByText(/ready/i)).not.toBeInTheDocument();
    // Opsdesk pays: no key is asked for.
    expect(screen.queryByLabelText(/API key$/)).not.toBeInTheDocument();
    expect(screen.getByText(/Opsdesk pays the providers and bills you per action/)).toBeInTheDocument();
  });

  it("saves a key, shows only its last characters and keeps the key nowhere", async () => {
    const user = userEvent.setup();
    payingDirectly();
    const calls = mockApi({ "PUT /providers/claude/key": { body: withKey } });
    renderWithQueries(<Settings section="providers" />);
    const field = within(row("Claude")).getByLabelText("Claude API key");

    expect(field).toHaveAttribute("type", "password");
    expect(within(row("Claude")).getByText("Not ready. Add your Claude API key.")).toBeInTheDocument();
    await user.type(field, `  ${KEY} `);
    await user.click(within(row("Claude")).getByRole("button", { name: "Save key" }));

    expect(await within(row("Claude")).findByText(/^Your key ends in/)).toHaveTextContent("Your key ends in 7Qx4, saved 8 Dec.");
    expect(calls[0]!.body).toEqual({ key: KEY });
    expect(within(row("Claude")).queryByLabelText("Claude API key")).not.toBeInTheDocument();
    expect(within(row("Claude")).getByText("Ready for agents.")).toBeInTheDocument();
    expect(JSON.stringify(state())).not.toContain(KEY);
    expect(document.body.innerHTML).not.toContain(KEY);
    expect(state().toasts.at(-1)?.message).toBe("Claude API key saved");
  });

  it("checks a key before it is sent, and keeps it in the field when the server refuses it", async () => {
    const user = userEvent.setup();
    payingDirectly();
    const calls = mockApi({ "PUT /providers/openai/key": DOWN });
    renderWithQueries(<Settings section="providers" />);
    const field = within(row("OpenAI")).getByLabelText("OpenAI API key");
    const save = within(row("OpenAI")).getByRole("button", { name: "Save key" });

    expect(save).toBeDisabled();
    await user.type(field, "sk-proj with a space");
    await user.click(save);
    expect(within(row("OpenAI")).getByRole("alert")).toHaveTextContent(
      "Paste the key as OpenAI shows it: one run of characters, without spaces.",
    );
    expect(calls).toHaveLength(0);

    await user.clear(field);
    await user.type(field, "sk-proj-not-a-real-key{Enter}");
    expect(await within(row("OpenAI")).findByRole("alert")).toHaveTextContent("Something went wrong on our side. Try again in a moment.");
    expect(field).toHaveValue("sk-proj-not-a-real-key");
    expect(state().toasts).toHaveLength(0);
  });

  it("replaces a key, or leaves it when the person changes their mind", async () => {
    const user = userEvent.setup();
    payingDirectly("owner", withKey);
    const calls = mockApi({ "PUT /providers/claude/key": { body: [{ ...withKey[0]!, keyHint: "Zz99" }, withKey[1]!, withKey[2]!] } });
    renderWithQueries(<Settings section="providers" />);
    const claude = () => within(row("Claude"));

    await user.click(claude().getByRole("button", { name: "Replace the Claude API key" }));
    await user.type(claude().getByLabelText("Claude API key"), "sk-ant-half-typed");
    await user.click(claude().getByRole("button", { name: "Cancel" }));
    expect(claude().getByText(/^Your key ends in/)).toHaveTextContent("7Qx4");
    expect(calls).toHaveLength(0);

    await user.click(claude().getByRole("button", { name: "Replace the Claude API key" }));
    expect(claude().getByLabelText("Claude API key")).toHaveValue(""); // what was half typed is gone
    await user.type(claude().getByLabelText("Claude API key"), "sk-ant-the-new-key-Zz99{Enter}");

    expect(await claude().findByText(/^Your key ends in/)).toHaveTextContent("Zz99");
  });

  it("asks before it removes a key, and says what stops working", async () => {
    const user = userEvent.setup();
    payingDirectly("owner", withKey);
    const calls = mockApi({ "DELETE /providers/claude/key": { body: PROVIDERS } });
    renderWithQueries(<Settings section="providers" />);

    await user.click(within(row("Claude")).getByRole("button", { name: "Remove the Claude API key" }));
    const dialog = screen.getByRole("dialog", { name: "Remove the Claude API key?" });
    expect(dialog).toHaveTextContent("Agents that use Claude will leave their steps undone until you save a key again.");
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(calls).toHaveLength(0);

    await user.click(within(row("Claude")).getByRole("button", { name: "Remove the Claude API key" }));
    await user.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Remove key" }));

    expect(await within(row("Claude")).findByLabelText("Claude API key")).toBeInTheDocument();
    expect(calls.map((call) => `${call.method} ${call.path}`)).toEqual(["DELETE /providers/claude/key"]);
    expect(state().toasts.at(-1)?.message).toBe("Claude API key removed");
  });

  it("shows a saved key that is not in use, and lets it be removed", () => {
    load("owner", (data) => {
      data.providers = withKey;
    });
    renderWithQueries(<Settings section="providers" />);

    expect(within(row("Claude")).getByText(/^Your key ends in/)).toHaveTextContent("It is not used while Opsdesk pays the providers.");
    expect(within(row("Claude")).getByRole("button", { name: "Remove the Claude API key" })).toBeEnabled();
    expect(within(row("OpenAI")).queryByLabelText("OpenAI API key")).not.toBeInTheDocument();
  });

  it("lets only people who may change settings touch a key", () => {
    payingDirectly("manager", withKey);
    renderWithQueries(<Settings section="providers" />);

    expect(within(row("Claude")).getByRole("button", { name: "Replace the Claude API key" })).toBeDisabled();
    expect(within(row("Claude")).getByRole("button", { name: "Remove the Claude API key" })).toBeDisabled();
    expect(within(row("OpenAI")).getByLabelText("OpenAI API key")).toBeDisabled();
  });
});

describe("agent builder", () => {
  const refusal = {
    status: 422,
    body: {
      type: "/problems/invalid-workflow",
      title: "Workflow is not valid",
      status: 422,
      detail: "This workflow cannot be saved yet: 2 things need fixing.",
      errors: [
        { nodeId: "n2", message: "Connect the “No” branch to a step, or remove the branch." },
        { nodeId: null, message: "Add a step that ends the workflow." },
      ],
    },
  };

  it("shows what the server found wrong with the workflow and keeps the draft", async () => {
    const user = userEvent.setup();
    const calls = mockApi({ "PATCH /agents/agent-accounts": refusal });
    renderWithQueries(<AgentBuilder agentId={AGENT.id} />);

    await user.click(screen.getByRole("button", { name: "Agent settings" }));
    const settings = screen.getByRole("dialog", { name: "Agent settings" });
    await user.type(within(settings).getByLabelText("Name"), " two");
    await user.click(screen.getByRole("button", { name: "Save" }));

    const alerts = await screen.findAllByRole("alert");
    const said = alerts.map((alert) => alert.textContent).join(" ");
    expect(said).toContain("This workflow cannot be saved yet: 2 things need fixing.");
    expect(said).toContain("Add a step that ends the workflow.");
    // The message about one step is on that step's card. jsdom has no layout, so the canvas keeps its cards hidden.
    const card = screen.getByText("Above the limit?").closest(".react-flow__node") as HTMLElement;
    expect(within(card).getByRole("alert", { hidden: true })).toHaveTextContent("Connect the “No” branch to a step, or remove the branch.");
    expect(calls[0]!.body).toMatchObject({ name: `${AGENT.name} two`, version: 1, workflow: { nodes: [{ id: "n1" }, { id: "n2" }] } });
    expect(within(settings).getByLabelText("Name")).toHaveValue(`${AGENT.name} two`);
    expect(screen.getByText("Unsaved")).toBeInTheDocument();
    expect(state().agents[0]!.name).toBe(AGENT.name);
  });

  it("puts a refused name next to the name field", async () => {
    const user = userEvent.setup();
    mockApi({
      "PATCH /agents/agent-accounts": {
        status: 422,
        body: {
          type: "/problems/invalid",
          title: "Invalid",
          status: 422,
          detail: "Another agent is already named Sales agent.",
          field: "name",
        },
      },
    });
    renderWithQueries(<AgentBuilder agentId={AGENT.id} />);

    await user.click(screen.getByRole("button", { name: "Agent settings" }));
    const settings = screen.getByRole("dialog", { name: "Agent settings" });
    await user.clear(within(settings).getByLabelText("Name"));
    await user.type(within(settings).getByLabelText("Name"), "Sales agent");
    await user.click(screen.getByRole("button", { name: "Save" }));

    expect(await within(settings).findByText("Another agent is already named Sales agent.")).toBeInTheDocument();
  });

  it("clears the unsaved mark once the agent is saved", async () => {
    const user = userEvent.setup();
    mockApi({
      "PATCH /agents/agent-accounts": { body: { agent: { ...AGENT, name: `${AGENT.name} two`, version: 2 }, workflow: WORKFLOW } },
    });
    renderWithQueries(<AgentBuilder agentId={AGENT.id} />);

    await user.click(screen.getByRole("button", { name: "Agent settings" }));
    await user.type(within(screen.getByRole("dialog", { name: "Agent settings" })).getByLabelText("Name"), " two");
    await user.click(screen.getByRole("button", { name: "Save agent" }));

    await waitFor(() => expect(screen.queryByText("Unsaved")).not.toBeInTheDocument());
    expect(state().agents[0]).toMatchObject({ name: `${AGENT.name} two`, version: 2 });
  });
});
