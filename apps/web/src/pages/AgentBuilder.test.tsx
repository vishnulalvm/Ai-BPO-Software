import { act, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { toWorkspace } from "../api/adapt";
import type { Schemas } from "../lib/api";
import type { Role } from "../lib/permissions";
import { useStore } from "../store/useStore";
import { ASHA, mockApi, signInAs } from "../test/api";
import { renderWithQueries } from "../test/render";
import { AGENT, WORKFLOW, replies } from "../test/replies";
import { AgentBuilder } from "./AgentBuilder";

/** Start, then three pieces of work in a line. */
const LINE: Schemas["WorkflowOut"] = {
  ...WORKFLOW,
  graph: {
    nodes: [
      { id: "start", kind: "trigger", x: 0, y: 120, title: "Started by hand", description: "", config: { source: "Started by hand" } },
      {
        id: "read",
        kind: "action",
        x: 320,
        y: 120,
        title: "Read the bill",
        description: "",
        config: { tool: "", instruction: "Read it." },
      },
      { id: "book", kind: "action", x: 640, y: 120, title: "Book the bill", description: "", config: { tool: "", instruction: "" } },
      { id: "tell", kind: "notification", x: 960, y: 120, title: "Report back", description: "", config: {} },
    ],
    edges: [
      { id: "e1", source: "start", target: "read", sourceHandle: null },
      { id: "e2", source: "read", target: "book", sourceHandle: null },
      { id: "e3", source: "book", target: "tell", sourceHandle: null },
    ],
  },
};

type Step = { id: string; kind: string; x: number; y: number; title: string; branches?: string[] };
type Line = { source: string; target: string; sourceHandle: string | null };
type Sent = { tools: string[]; workflow: { nodes: Step[]; edges: Line[] } };

function load(role: Role = "owner", change: (data: ReturnType<typeof replies>) => void = () => undefined) {
  const own = signInAs(role);
  const data = replies();
  data.workflows = [LINE];
  change(data);
  useStore.getState().hydrate(own.company.id, toWorkspace(data, ASHA, own));
}

const saved = { body: { agent: { ...AGENT, version: 2 }, workflow: LINE } };
const steps = () => screen.getByRole("complementary", { name: "Steps to add" });
const panel = () => screen.getByRole("complementary", { name: "Step settings" });
/** What the parts of the agent's settings read themselves: a company with no skills, MCP servers or notes. */
const NOTHING = {
  "GET /skills": { body: { items: [], limit: 100 } },
  "GET /mcp-servers": { body: { items: [], limit: 20, toolsLimit: 40 } },
  "GET /knowledge": { body: { items: [], limit: 200 } },
};
/** Opens the agent's settings, at one of their parts. */
async function settings(user: ReturnType<typeof userEvent.setup>, part = "Job description") {
  if (!screen.queryByRole("dialog", { name: "Agent settings" })) await user.click(screen.getByRole("button", { name: "Agent settings" }));
  const dialog = within(screen.getByRole("dialog", { name: "Agent settings" }));
  await user.click(dialog.getByRole("tab", { name: new RegExp(`^${part}`) }));
  return dialog;
}
/** jsdom has no layout, so the canvas keeps its cards hidden: a card is found by its name and clicked as an element. */
const select = (title: string) => fireEvent.click(screen.getByText(title).closest(".react-flow__node")!);

/** Saves, and gives what the server was sent. */
async function save(user: ReturnType<typeof userEvent.setup>, calls: ReturnType<typeof mockApi>): Promise<Sent> {
  await user.click(screen.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(screen.queryByText("Unsaved")).not.toBeInTheDocument());
  return calls.at(-1)!.body as Sent;
}

const lines = (sent: Sent) => sent.workflow.edges.map((e) => `${e.source}${e.sourceHandle ? `:${e.sourceHandle}` : ""} > ${e.target}`);

beforeEach(() => {
  window.localStorage.clear();
  load();
  window.matchMedia = (query: string) => ({ matches: true, media: query }) as MediaQueryList;
  Element.prototype.scrollIntoView = () => undefined;
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
});

describe("adding steps", () => {
  it("puts a clicked step after the last one and draws its line", async () => {
    const user = userEvent.setup();
    const calls = mockApi({ "PATCH /agents/agent-accounts": saved });
    renderWithQueries(<AgentBuilder agentId={AGENT.id} />);

    expect(within(steps()).getByText("Click one to add it at the end. Or drag it to where you want it.")).toBeInTheDocument();
    await user.click(within(steps()).getByRole("button", { name: /^Wait/ }));

    const sent = await save(user, calls);
    const added = sent.workflow.nodes.at(-1)!;
    expect(added).toMatchObject({ kind: "delay", title: "Wait", x: 1280, y: 120 });
    expect(lines(sent)).toEqual(["start > read", "read > book", "book > tell", `tell > ${added.id}`]);
  });

  it("puts a step into the line after the selected one, and moves the later steps along", async () => {
    const user = userEvent.setup();
    const calls = mockApi({ "PATCH /agents/agent-accounts": saved });
    renderWithQueries(<AgentBuilder agentId={AGENT.id} />);

    select("Read the bill");
    expect(within(steps()).getByText(/^Click one to put it after “Read the bill”\./)).toBeInTheDocument();
    await user.click(within(steps()).getByRole("button", { name: /^Approval/ }));

    const sent = await save(user, calls);
    const added = sent.workflow.nodes.at(-1)!;
    expect(added).toMatchObject({ kind: "approval", x: 640, y: 120 });
    expect(lines(sent)).toEqual(["start > read", "book > tell", `read > ${added.id}`, `${added.id} > book`]);
    // What came after makes room; what came before stays.
    expect(sent.workflow.nodes.map((n) => [n.id, n.x]).slice(0, 4)).toEqual([
      ["start", 0],
      ["read", 320],
      ["book", 960],
      ["tell", 1280],
    ]);
  });

  it("joins a decision put into a line by its first answer, and a step added after a decision to the first free answer", async () => {
    const user = userEvent.setup();
    const calls = mockApi({ "PATCH /agents/agent-accounts": saved });
    renderWithQueries(<AgentBuilder agentId={AGENT.id} />);

    select("Book the bill");
    await user.click(within(steps()).getByRole("button", { name: /^Decision/ }));
    // The new decision is selected: the next step goes on its second answer, under the first.
    await user.click(within(steps()).getByRole("button", { name: /^Hand off/ }));

    const sent = await save(user, calls);
    const [decision, handoff] = sent.workflow.nodes.slice(-2) as [Step, Step];
    expect(decision).toMatchObject({ kind: "condition", branches: ["Yes", "No"], x: 960, y: 120 });
    expect(handoff).toMatchObject({ kind: "handoff", x: 1280, y: 280 });
    expect(lines(sent)).toEqual([
      "start > read",
      "read > book",
      `book > ${decision.id}`,
      `${decision.id}:b0 > tell`,
      `${decision.id}:b1 > ${handoff.id}`,
    ]);
  });

  it("offers no second start: a workflow starts from one place", () => {
    renderWithQueries(<AgentBuilder agentId={AGENT.id} />);

    const start = within(steps()).getByRole("button", { name: /^Start/ });
    expect(start).toBeDisabled();
    expect(start).toHaveTextContent("This workflow already has its start");
  });

  it("says on the card what a step will do, and that no line leads to a step", async () => {
    const user = userEvent.setup();
    renderWithQueries(<AgentBuilder agentId={AGENT.id} />);

    const card = (title: string) => within(screen.getByText(title).closest(".react-flow__node") as HTMLElement);
    expect(card("Read the bill").getByText("Read it.")).toBeInTheDocument();
    expect(card("Book the bill").getByText("Goes by the agent's job description and what the task asks")).toBeInTheDocument();
    expect(card("Report back").getByText("Tells whoever started the task")).toBeInTheDocument();
    expect(screen.queryByText(/^No line leads here/)).not.toBeInTheDocument();

    select("Book the bill");
    await user.click(within(panel()).getByRole("button", { name: "Step options" }));
    await user.click(screen.getByRole("menuitem", { name: "Duplicate step" }));

    expect(screen.getByText(/^No line leads here, so a task never reaches this step\./)).toBeInTheDocument();
  });
});

describe("on the diagram itself", () => {
  /** A card of the canvas. jsdom keeps them hidden, and a hidden button has no name: one is found by its label. */
  const card = (title: string) =>
    [...document.querySelectorAll<HTMLElement>(".react-flow__node")].find((node) => node.textContent.includes(title))!;
  const menu = (name: string) => within(screen.getByRole("menu", { name }));

  it("adds the next step from the plus after a step, into the line that was there", async () => {
    const user = userEvent.setup();
    const calls = mockApi({ "PATCH /agents/agent-accounts": saved });
    renderWithQueries(<AgentBuilder agentId={AGENT.id} />);

    fireEvent.click(within(card("Read the bill")).getByLabelText("Add a step after “Read the bill”"));
    const choices = menu("Steps to add here");
    expect(choices.getByText("After “Read the bill”")).toBeInTheDocument();
    // The workflow has its start, so no second one is offered.
    expect(choices.getAllByRole("menuitem").map((item) => item.textContent)).toEqual([
      "WorkThe agent does one part of the job",
      "DecisionTake one path or another",
      "ApprovalWait for a person to say yes",
      "EmailThe agent writes an email",
      "NotificationTell people where the work stands",
      "WaitPause before the next step",
      "Hand offPass the task to another agent",
    ]);
    await user.click(choices.getByRole("menuitem", { name: /^Wait/ }));

    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    const sent = await save(user, calls);
    const added = sent.workflow.nodes.at(-1)!;
    expect(added).toMatchObject({ kind: "delay", x: 640, y: 120 });
    expect(lines(sent)).toEqual(["start > read", "book > tell", `read > ${added.id}`, `${added.id} > book`]);
  });

  it("offers a plus for each answer of a decision, and none after a hand-off", async () => {
    const user = userEvent.setup();
    const calls = mockApi({ "PATCH /agents/agent-accounts": saved });
    renderWithQueries(<AgentBuilder agentId={AGENT.id} />);

    await user.click(within(steps()).getByRole("button", { name: /^Decision/ }));
    fireEvent.click(within(card("Decision")).getByLabelText("Add a step after the answer “No” of “Decision”"));
    await user.click(menu("Steps to add here").getByRole("menuitem", { name: /^Hand off/ }));

    expect(within(card("Hand off")).queryByLabelText(/^Add a step after/)).not.toBeInTheDocument();
    const sent = await save(user, calls);
    const [decision, handoff] = sent.workflow.nodes.slice(-2) as [Step, Step];
    expect(lines(sent).slice(-2)).toEqual([`tell > ${decision.id}`, `${decision.id}:b1 > ${handoff.id}`]);
    // The second answer's step stands under where the first one's would.
    expect(handoff).toMatchObject({ kind: "handoff", x: decision.x + 320, y: decision.y + 160 });
  });

  it("opens a menu on a right click on a step: edit, add after, duplicate, delete", async () => {
    const user = userEvent.setup();
    const calls = mockApi({ "PATCH /agents/agent-accounts": saved });
    renderWithQueries(<AgentBuilder agentId={AGENT.id} />);

    fireEvent.contextMenu(card("Book the bill"));
    expect(
      menu("“Book the bill”")
        .getAllByRole("menuitem")
        .map((item) => item.textContent),
    ).toEqual(["Edit", "Add a step after", "Duplicate", "Delete"]);
    await user.click(menu("“Book the bill”").getByRole("menuitem", { name: "Edit" }));
    // The step's settings open, whatever was selected before.
    expect(within(panel()).getByLabelText("Step name")).toHaveValue("Book the bill");

    fireEvent.contextMenu(card("Book the bill"));
    await user.click(menu("“Book the bill”").getByRole("menuitem", { name: "Duplicate" }));
    expect(screen.getAllByText("Book the bill", { selector: ".react-flow__node *" })).toHaveLength(2);

    fireEvent.contextMenu(card("Read the bill"));
    await user.click(menu("“Read the bill”").getByRole("menuitem", { name: "Delete" }));
    expect(screen.queryByText("Read the bill")).not.toBeInTheDocument();

    // Each of them can be undone.
    await user.click(screen.getByRole("button", { name: "Undo" }));
    await user.click(screen.getByRole("button", { name: "Undo" }));
    const sent = await save(user, calls);
    expect(sent.workflow.nodes.map((n) => n.id)).toEqual(["start", "read", "book", "tell"]);
    expect(lines(sent)).toEqual(["start > read", "read > book", "book > tell"]);
  });

  it("closes a menu on Escape and changes nothing", async () => {
    const user = userEvent.setup();
    renderWithQueries(<AgentBuilder agentId={AGENT.id} />);

    fireEvent.contextMenu(card("Book the bill"));
    expect(screen.getByRole("menuitem", { name: "Edit" })).toHaveFocus();
    await user.keyboard("{ArrowDown}");
    expect(screen.getByRole("menuitem", { name: "Add a step after" })).toHaveFocus();
    await user.keyboard("{Escape}");

    expect(screen.queryByRole("menu")).not.toBeInTheDocument();
    expect(screen.queryByText("Unsaved")).not.toBeInTheDocument();
  });
});

describe("the side panels", () => {
  it("hides the list of steps and a step's settings, and brings each back", async () => {
    const user = userEvent.setup();
    renderWithQueries(<AgentBuilder agentId={AGENT.id} />);

    await user.click(screen.getByRole("button", { name: "Hide the list of steps" }));
    expect(screen.queryByRole("complementary", { name: "Steps to add" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Add a step" }));
    expect(steps()).toBeInTheDocument();

    // Nothing stands on the right until a step is clicked. Its settings come then, and go with their Hide.
    expect(screen.queryByRole("complementary", { name: "Step settings" })).not.toBeInTheDocument();
    select("Read the bill");
    await user.click(within(panel()).getByRole("button", { name: "Hide this panel" }));
    expect(screen.queryByRole("complementary", { name: "Step settings" })).not.toBeInTheDocument();
    select("Read the bill");
    expect(panel()).toBeInTheDocument();
  });
});

describe("a step's settings", () => {
  it("asks first what the step should do, then its name, and folds the rest away", async () => {
    const user = userEvent.setup();
    renderWithQueries(<AgentBuilder agentId={AGENT.id} />);

    select("Read the bill");
    const step = within(panel());
    expect(step.getByText("Work step")).toBeInTheDocument();
    expect(step.getByLabelText("What the agent should do")).toHaveValue("Read it.");
    expect(step.getByLabelText("Step name")).toHaveValue("Read the bill");
    // A step's own note is rarely needed: it is under "More options" until something is written there.
    expect(step.queryByLabelText(/^Anything else it should know/)).not.toBeInTheDocument();
    await user.click(step.getByRole("button", { name: "More options" }));
    expect(step.getByLabelText(/^Anything else it should know/)).toBeInTheDocument();
  });

  it("stops the task at a step that cannot be done, and lets a person mark one the task can do without", async () => {
    const user = userEvent.setup();
    const calls = mockApi({ "PATCH /agents/agent-accounts": saved });
    renderWithQueries(<AgentBuilder agentId={AGENT.id} />);

    select("Read the bill");
    const step = within(panel());
    await user.click(step.getByRole("button", { name: "More options" }));
    const otherwise = step.getByLabelText(/^If this step cannot be done/);
    // What happens when nobody chose anything.
    expect(otherwise).toHaveValue("Stop and ask a person");
    expect(step.getByText(/^The task waits, and says what is missing\./)).toBeInTheDocument();

    await user.selectOptions(otherwise, "Leave it out and go on");
    expect(step.getByText(/^The task goes on with the next step/)).toBeInTheDocument();
    const sent = await save(user, calls);
    expect(sent.workflow.nodes.find((n) => n.id === "read")).toMatchObject({ config: { otherwise: "Leave it out and go on" } });
    expect(sent.workflow.nodes.find((n) => n.id === "book")).not.toHaveProperty("config.otherwise");

    // A choice that was made is not hidden the next time.
    select("Book the bill");
    expect(step.queryByLabelText(/^If this step cannot be done/)).not.toBeInTheDocument();
    select("Read the bill");
    expect(step.getByLabelText(/^If this step cannot be done/)).toHaveValue("Leave it out and go on");
  });

  it("ticks an app for the agent when a step names it, because a step can use no other", async () => {
    const user = userEvent.setup();
    const calls = mockApi({ "PATCH /agents/agent-accounts": saved });
    renderWithQueries(<AgentBuilder agentId={AGENT.id} />);

    select("Read the bill");
    const step = within(panel());
    expect(step.getByText(/^In every step the agent can use all the apps ticked under Agent settings\./)).toBeInTheDocument();
    await user.selectOptions(step.getByLabelText(/^App to use/), "Gmail (not connected)");

    expect(step.getByText("Gmail is not connected yet, so the agent cannot reach it.")).toBeInTheDocument();
    const sent = await save(user, calls);
    expect(sent.tools).toEqual(["int-tally", "int-gmail"]);
    expect(sent.workflow.nodes.find((n) => n.id === "read")).toMatchObject({ config: { tool: "int-gmail" } });
  });

  it("says so when a step names an app that is not ticked for the agent, and ticks it when asked", async () => {
    const user = userEvent.setup();
    load("owner", (data) => {
      data.workflows = [
        {
          ...LINE,
          graph: { ...LINE.graph, nodes: LINE.graph.nodes!.map((n) => (n.id === "read" ? { ...n, config: { tool: "int-gmail" } } : n)) },
        },
      ];
    });
    renderWithQueries(<AgentBuilder agentId={AGENT.id} />);

    select("Read the bill");
    const step = within(panel());
    expect(step.getByText(/^Gmail is not ticked for this agent, so this step cannot use it\./)).toBeInTheDocument();
    await user.click(step.getByRole("button", { name: "Tick Gmail for this agent" }));

    expect(step.queryByText(/^Gmail is not ticked for this agent/)).not.toBeInTheDocument();
    expect(screen.getByText("Unsaved")).toBeInTheDocument();
  });
});

describe("the agent's settings", () => {
  it("opens in a window of its own, with the name and the job first, and leaves the step's settings beside the canvas", async () => {
    const user = userEvent.setup();
    mockApi(NOTHING);
    renderWithQueries(<AgentBuilder agentId={AGENT.id} />);

    select("Read the bill");
    const agent = await settings(user);
    expect(agent.getByLabelText("Name")).toHaveValue(AGENT.name);
    expect(agent.getByText("accounts-agent.md")).toBeInTheDocument();
    expect(agent.getByRole("region", { name: "Job description" })).toHaveTextContent(AGENT.description);
    expect(agent.getAllByRole("tab").map((tab) => tab.getAttribute("aria-label"))).toEqual([
      "Job description",
      "Tools and MCP 1, an app is not connected",
      "Skills",
      "Context",
      "Approvals",
      "More",
    ]);
    await settings(user, "More");
    expect(agent.getByLabelText("Department")).toBeInTheDocument();
    expect(agent.getByLabelText("AI provider")).toBeInTheDocument();

    await user.click(agent.getByRole("button", { name: "Close" }));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(within(panel()).getByLabelText("Step name")).toHaveValue("Read the bill");
  });

  it("begins with them for a new agent, and saves it from there", async () => {
    const user = userEvent.setup();
    const calls = mockApi({
      "POST /agents": { status: 201, body: { agent: { ...AGENT, id: "agent-returns", name: "Returns" }, workflow: LINE } },
    });
    renderWithQueries(<AgentBuilder />);

    const agent = within(screen.getByRole("dialog", { name: "Agent settings" }));
    expect(agent.getByLabelText("Name")).toHaveFocus();
    // It cannot be made without a name, and the reason stands where the name is asked for.
    await user.click(agent.getByRole("button", { name: "Create agent" }));
    expect(agent.getByText("Give the agent a name, for example “Returns Agent”.")).toBeInTheDocument();
    await user.type(agent.getByLabelText("Name"), "Returns");
    await user.click(agent.getByRole("button", { name: "Create agent" }));

    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(calls[0]!.body).toMatchObject({ name: "Returns", description: "", tools: [], skills: [], servers: [], files: [] });
  });

  it("opens at the part the address asks for", async () => {
    mockApi(NOTHING);
    renderWithQueries(<AgentBuilder agentId={AGENT.id} settings="tools" />);

    const agent = within(screen.getByRole("dialog", { name: "Agent settings" }));
    expect(agent.getByRole("tab", { name: /^Tools and MCP/ })).toHaveAttribute("aria-selected", "true");
    expect(await agent.findByText("No MCP servers yet")).toBeInTheDocument();
  });

  it("opens at the department when the agent has none, because it cannot be saved without one", async () => {
    const user = userEvent.setup();
    load("owner", (data) => {
      data.agents = [{ ...AGENT, departmentId: "dep-gone" }];
    });
    renderWithQueries(<AgentBuilder agentId={AGENT.id} />);

    const agent = await settings(user);
    expect(agent.getByRole("tab", { name: "More, needs a department" })).toBeInTheDocument();
    await user.type(agent.getByLabelText("Name"), " two");
    await user.click(agent.getByRole("button", { name: "Save agent" }));

    expect(agent.getByLabelText("Department")).toHaveValue("");
    expect(agent.getByRole("alert")).toHaveTextContent(
      "Choose a department for this agent under Agent settings, More: an agent belongs to one.",
    );
  });

  it("says when the agent asks a person, as three choices with what each means", async () => {
    const user = userEvent.setup();
    const calls = mockApi({ "PATCH /agents/agent-accounts": saved });
    renderWithQueries(<AgentBuilder agentId={AGENT.id} />);

    const agent = await settings(user, "Approvals");
    expect(agent.getByRole("radio", { name: "Ask when a rule matches" })).toBeChecked();
    await user.click(agent.getByRole("radio", { name: "Ask before every change" }));
    await user.click(agent.getByRole("button", { name: "Save agent" }));

    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(calls.at(-1)!.body).toMatchObject({ approvalPolicy: "always" });
  });

  it("shows how each app stands, and the way to connect one the agent is to use", async () => {
    const user = userEvent.setup();
    const assign = vi.fn();
    vi.stubGlobal("location", { ...window.location, hash: window.location.hash, assign });
    const connect = { "POST /integrations/int-gmail/connect": { body: { url: "https://accounts.google.test/consent?state=sealed" } } };
    mockApi({ ...NOTHING, ...connect });
    renderWithQueries(<AgentBuilder agentId={AGENT.id} />);

    const agent = await settings(user, "Tools");
    // Tally is ticked and comes through the office computer: pairing one starts here.
    expect(agent.getByRole("checkbox", { name: /^Tally/ })).toBeChecked();
    expect(agent.getByRole("button", { name: "Set up Tally" })).toBeInTheDocument();
    // Gmail is not ticked, so nothing asks to connect it.
    expect(agent.getByRole("checkbox", { name: /^Gmail/ })).not.toBeChecked();
    expect(agent.queryByRole("button", { name: "Connect Gmail" })).not.toBeInTheDocument();

    await user.click(agent.getByRole("checkbox", { name: /^Gmail/ }));
    await user.click(agent.getByRole("button", { name: "Connect Gmail" }));

    // Connecting leaves the page, and the agent has a change: it is saved first, and the person is told so.
    const dialog = within(await screen.findByRole("dialog", { name: "Save this agent and connect Gmail?" }));
    expect(assign).not.toHaveBeenCalled();
    mockApi({ ...NOTHING, ...connect, "PATCH /agents/agent-accounts": saved });
    await user.click(dialog.getByRole("button", { name: "Save and connect" }));

    await waitFor(() => expect(assign).toHaveBeenCalledWith("https://accounts.google.test/consent?state=sealed"));
  });

  it("pairs the office computer for Tally without leaving the builder, then says what is left to do there", async () => {
    const user = userEvent.setup();
    mockApi({
      ...NOTHING,
      "POST /devices/pairing-code": { body: { code: "KXTM-4821", expiresAt: new Date(Date.now() + 600_000).toISOString() } },
    });
    renderWithQueries(<AgentBuilder agentId={AGENT.id} />);

    const agent = await settings(user, "Tools");
    await user.click(agent.getByRole("button", { name: "Set up Tally" }));
    const dialog = within(await screen.findByRole("dialog", { name: "Pair the office computer" }));
    expect(await dialog.findByTestId("pairing-code")).toHaveTextContent("KXTM-4821");
    // Nothing was changed in the agent, and the builder is still there.
    expect(screen.queryByText("Unsaved")).not.toBeInTheDocument();

    // The computer pairs: this browser learns it from the live updates.
    act(() =>
      useStore.getState().receiveOffice({ id: "pc-1", name: "FRONT-DESK", online: true, pairedAt: new Date().toISOString(), folders: [] }),
    );
    expect(dialog.getByText("FRONT-DESK is paired.")).toBeInTheDocument();
    await user.click(dialog.getByRole("button", { name: "Done" }));

    // Only the dialog on top was closed.
    expect(agent.getByText("Tally is not set up on FRONT-DESK yet. Run this at that computer:")).toBeInTheDocument();
    expect(agent.getByText("opsdesk-connector tally")).toBeInTheDocument();
    expect(agent.queryByRole("button", { name: "Set up Tally" })).not.toBeInTheDocument();
  });

  it("gives someone who may not connect apps the reason instead of a button", async () => {
    const user = userEvent.setup();
    load("manager");
    mockApi(NOTHING);
    renderWithQueries(<AgentBuilder agentId={AGENT.id} />);

    const agent = await settings(user, "Tools");
    expect(agent.queryByRole("button", { name: "Set up Tally" })).not.toBeInTheDocument();
    expect(agent.getByText("Ask an admin or an owner to connect it.")).toBeInTheDocument();
    expect(agent.getByText("Only admins and owners can change agents.")).toBeInTheDocument();
  });
});

describe("undo and redo", () => {
  const undo = () => screen.getByRole("button", { name: "Undo" });
  const redo = () => screen.getByRole("button", { name: "Redo" });

  it("takes back the last change and brings it again", async () => {
    const user = userEvent.setup();
    const calls = mockApi({ "PATCH /agents/agent-accounts": saved });
    renderWithQueries(<AgentBuilder agentId={AGENT.id} />);

    expect(undo()).toBeDisabled();
    expect(redo()).toBeDisabled();

    select("Read the bill");
    await user.click(within(steps()).getByRole("button", { name: /^Approval/ }));
    expect(screen.getAllByText("Approval step")).toHaveLength(1);

    // The step is gone, the line it was put into is back, and the steps after it are where they were.
    await user.click(undo());
    expect(screen.queryByText("Approval step")).not.toBeInTheDocument();
    expect(undo()).toBeDisabled();
    let sent = await save(user, calls);
    expect(sent.workflow.nodes.map((n) => [n.id, n.x])).toEqual([
      ["start", 0],
      ["read", 320],
      ["book", 640],
      ["tell", 960],
    ]);
    expect(lines(sent)).toEqual(["start > read", "read > book", "book > tell"]);

    await user.click(redo());
    expect(redo()).toBeDisabled();
    sent = await save(user, calls);
    expect(sent.workflow.nodes).toHaveLength(5);
    expect(sent.workflow.nodes.at(-1)).toMatchObject({ kind: "approval", x: 640 });
    expect(lines(sent)).toHaveLength(4);
  });

  it("takes back what was typed in one box at once, and each other change by itself", async () => {
    const user = userEvent.setup();
    mockApi(NOTHING);
    renderWithQueries(<AgentBuilder agentId={AGENT.id} />);

    const name = () => screen.getByRole("heading", { level: 1 });
    let agent = await settings(user);
    await user.type(agent.getByLabelText("Name"), " two");
    await settings(user, "Tools");
    await user.click(agent.getByRole("checkbox", { name: /^Gmail/ }));
    await user.click(agent.getByRole("button", { name: "Close" }));

    await user.click(undo());
    agent = await settings(user, "Tools");
    expect(agent.getByRole("checkbox", { name: /^Gmail/ })).not.toBeChecked();
    expect(name()).toHaveTextContent(`${AGENT.name} two`);
    await user.click(agent.getByRole("button", { name: "Close" }));
    await user.click(undo());
    expect(name()).toHaveTextContent(AGENT.name);
    expect(undo()).toBeDisabled();

    // A new change ends what could be brought again.
    await user.click(redo());
    expect(name()).toHaveTextContent(`${AGENT.name} two`);
    agent = await settings(user, "Tools");
    await user.click(agent.getByRole("checkbox", { name: /^Tally/ }));
    expect(redo()).toBeDisabled();
  });

  it("goes back with Ctrl and Z, and leaves the keys alone in a box that is typed in", async () => {
    const user = userEvent.setup();
    renderWithQueries(<AgentBuilder agentId={AGENT.id} />);

    const cards = () => document.querySelectorAll(".react-flow__node").length;
    select("Read the bill");
    await user.click(within(steps()).getByRole("button", { name: /^Approval/ }));
    await user.click(within(panel()).getByLabelText("Step name"));
    await user.keyboard("{Control>}z{/Control}");
    expect(cards()).toBe(5);

    await user.click(screen.getByRole("heading", { name: AGENT.name }));
    await user.keyboard("{Control>}z{/Control}");
    expect(cards()).toBe(4);
    await user.keyboard("{Control>}{Shift>}z{/Shift}{/Control}");
    expect(cards()).toBe(5);
  });
});

describe("how it works", () => {
  it("explains steps and lines until the person closes it, and comes back when asked", async () => {
    const user = userEvent.setup();
    const { unmount } = renderWithQueries(<AgentBuilder agentId={AGENT.id} />);

    const help = within(screen.getByRole("region", { name: "How a workflow works" }));
    expect(help.getByText(/drag from the dot on the right of one step to the dot on the left of the next/)).toBeInTheDocument();
    await user.click(help.getByRole("button", { name: "Got it" }));
    expect(screen.queryByRole("region", { name: "How a workflow works" })).not.toBeInTheDocument();

    // It stays closed the next time the builder opens.
    unmount();
    renderWithQueries(<AgentBuilder agentId={AGENT.id} />);
    expect(screen.queryByRole("region", { name: "How a workflow works" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "How it works" }));
    expect(screen.getByRole("region", { name: "How a workflow works" })).toBeInTheDocument();
  });
});
