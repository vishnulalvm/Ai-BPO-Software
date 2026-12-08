import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { toWorkspace } from "../api/adapt";
import { NewTaskModal } from "../components/NewTaskModal";
import type { Role } from "../lib/permissions";
import { useStore } from "../store/useStore";
import { ASHA, mockApi, problem, signInAs } from "../test/api";
import { renderWithQueries } from "../test/render";
import { AGENT, CHAT_DETAIL, COMPANY, SETTINGS, TASK_DETAIL, WORKFLOW, replies } from "../test/replies";
import { AgentBuilder } from "./AgentBuilder";
import { ChatPage } from "./Chat";
import { Settings } from "./Settings";

const state = () => useStore.getState();
const DOWN = problem(500, "internal-error", "Something went wrong on our side. Try again in a moment.");

function load(role: Role = "owner") {
  const own = signInAs(role);
  state().hydrate(own.company.id, toWorkspace(replies(), ASHA, own));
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

    await user.type(screen.getByLabelText("What should the agent do?"), "Reconcile petty cash");
    await user.type(screen.getByLabelText(/^Details/), "For November.");
    await user.click(screen.getByRole("button", { name: "Add task" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Accounts agent is switched off. Switch it on, or pick another agent.");
    expect(screen.getByLabelText("What should the agent do?")).toHaveValue("Reconcile petty cash");
    expect(screen.getByLabelText(/^Details/)).toHaveValue("For November.");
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
    expect(screen.getByRole("button", { name: `Remove ${AGENT.name}` })).toBeInTheDocument();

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
    const calls = mockApi({ "PATCH /settings": { body: { ...SETTINGS, billingMode: "byok", version: 2 } } });

    load("admin");
    const { unmount } = renderWithQueries(<Settings section="billing" />);
    expect(screen.getByRole("radio", { name: /Bring your own key/ })).toBeDisabled();
    expect(screen.getByText("Only an owner can change the billing mode.")).toBeInTheDocument();
    unmount();

    load("owner");
    renderWithQueries(<Settings section="billing" />);
    await user.click(screen.getByRole("radio", { name: /Bring your own key/ }));

    await waitFor(() => expect(state().settings.version).toBe(2));
    expect(calls[0]!.body).toMatchObject({ billingMode: "byok", version: 1 });
    expect(screen.queryByText("Only an owner can change the billing mode.")).not.toBeInTheDocument();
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

    const settings = screen.getByRole("complementary", { name: "Agent settings" });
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

    const settings = screen.getByRole("complementary", { name: "Agent settings" });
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

    await user.type(within(screen.getByRole("complementary", { name: "Agent settings" })).getByLabelText("Name"), " two");
    await user.click(screen.getByRole("button", { name: "Save" }));

    await waitFor(() => expect(screen.queryByText("Unsaved")).not.toBeInTheDocument());
    expect(state().agents[0]).toMatchObject({ name: `${AGENT.name} two`, version: 2 });
  });
});
