import { act, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import type { Schemas } from "../lib/api";
import { useStore } from "../store/useStore";
import { mockApi, problem, signInAs } from "../test/api";
import { loadDemo } from "../test/workspace";
import { TeamPlanPage } from "./TeamPlan";

type Plan = Schemas["TeamPlanOut"];
type Proposed = Schemas["ProposedAgent"];

const agent = (name: string, more: Partial<Proposed> = {}): Proposed => ({
  name,
  department: "Finance",
  job: `You are the ${name}.`,
  approval: "always",
  connections: [],
  steps: [{ title: "Check the request", instruction: "Read it." }],
  passesTo: null,
  level: "agent",
  reportsTo: null,
  include: true,
  ...more,
});

const plan = (
  more: Partial<Plan> = {},
  agents: Proposed[] = [agent("Intake Agent", { passesTo: "Payment Agent" }), agent("Payment Agent")],
): Plan => ({
  id: "plan-1",
  status: "draft",
  version: 1,
  chatId: "chat-1",
  createdAt: "2026-12-11T06:00:00Z",
  updatedAt: "2026-12-11T06:00:00Z",
  created: [],
  flowId: null,
  proposal: {
    summary: "Supplier invoices arrive by email and are paid after approval.",
    assumptions: ["Payments above ₹50,000 are approved by an owner."],
    questions: ["Which bank is used for payments?"],
    agents,
  },
  ...more,
});

const state = () => useStore.getState();
const lastToast = () => state().toasts.at(-1)?.message;
const card = (name: string) => {
  const item = screen.getByRole("heading", { name }).closest("li");
  if (!item) throw new Error(`No card for ${name}`);
  return within(item);
};
const show = () => render(<TeamPlanPage planId="plan-1" />);

beforeEach(() => {
  loadDemo();
  signInAs("owner");
});

describe("a proposed team", () => {
  it("shows what the designer understood and the agents it proposed", async () => {
    mockApi({ "GET /team-plans/plan-1": { body: plan() } });
    show();

    expect(await screen.findByRole("heading", { name: "Proposed team" })).toBeInTheDocument();
    expect(screen.getByText(/The team designer proposed 2\sagents\./)).toBeInTheDocument();
    const understood = within(screen.getByRole("region", { name: "What the team designer understood" }));
    expect(understood.getByText("Supplier invoices arrive by email and are paid after approval.")).toBeInTheDocument();
    expect(understood.getByText("Payments above ₹50,000 are approved by an owner.")).toBeInTheDocument();
    expect(understood.getByText("Which bank is used for payments?")).toBeInTheDocument();
    expect(card("Intake Agent").getByLabelText("When it is done")).toHaveDisplayValue("Pass the task to Payment Agent");
    expect(card("Payment Agent").getByLabelText("Approvals")).toHaveDisplayValue("Ask before every change");
    expect(screen.getByRole("link", { name: "Back to the chat" })).toHaveAttribute("href", "#/chat/chat-1");
    // Nothing was changed, so there is nothing to save.
    expect(screen.getByRole("button", { name: "Save changes" })).toBeDisabled();
    expect(screen.getByRole("button", { name: /Create 2\sagents/ })).toBeEnabled();
  });

  it("saves what a person changed, with the version they read", async () => {
    const user = userEvent.setup();
    const calls = mockApi({
      "GET /team-plans/plan-1": { body: plan() },
      "PATCH /team-plans/plan-1": (call) => ({ body: plan({ version: 2, proposal: (call.body as Schemas["TeamPlanUpdate"]).proposal }) }),
    });
    show();
    await screen.findByRole("heading", { name: "Proposed team" });

    const name = card("Payment Agent").getByLabelText("Name");
    await user.clear(name);
    await user.type(name, "Payables Agent");
    await user.click(card("Payables Agent").getByRole("button", { name: "Add a step to Payables Agent" }));
    await user.type(card("Payables Agent").getByRole("textbox", { name: "Step 2 of Payables Agent" }), "File the papers");
    await user.click(card("Payables Agent").getByRole("checkbox", { name: /Gmail/ }));
    await user.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() => expect(lastToast()).toBe("Changes saved"));
    const body = calls.find((call) => call.method === "PATCH")?.body as Schemas["TeamPlanUpdate"];
    expect(body.version).toBe(1);
    const [intake, payables] = body.proposal.agents;
    // The agent that passed its work to the renamed one follows the new name.
    expect(intake).toMatchObject({ name: "Intake Agent", passesTo: "Payables Agent" });
    expect(payables).toMatchObject({
      name: "Payables Agent",
      connections: ["gmail"],
      steps: [
        { title: "Check the request", instruction: "Read it." },
        { title: "File the papers", instruction: "" },
      ],
    });
    expect(body.proposal.summary).toBe("Supplier invoices arrive by email and are paid after approval.");
    expect(screen.getByRole("button", { name: "Save changes" })).toBeDisabled();
  });

  it("says what is missing before it saves", async () => {
    const user = userEvent.setup();
    const calls = mockApi({ "GET /team-plans/plan-1": { body: plan() } });
    show();
    await screen.findByRole("heading", { name: "Proposed team" });

    await user.clear(card("Payment Agent").getByRole("textbox", { name: "Step 1 of Payment Agent" }));
    await user.click(screen.getByRole("button", { name: /Create 2\sagents/ }));

    expect(screen.getByRole("alert")).toHaveTextContent("Give every step of Payment Agent a title.");
    expect(calls.filter((call) => call.method !== "GET")).toEqual([]);
  });

  it("creates the agents a person kept, after saving their changes", async () => {
    const user = userEvent.setup();
    const created = [{ name: "Intake Agent", agentId: "agent-9" }];
    const calls = mockApi({
      "GET /team-plans/plan-1": { body: plan() },
      "PATCH /team-plans/plan-1": (call) => ({ body: plan({ version: 2, proposal: (call.body as Schemas["TeamPlanUpdate"]).proposal }) }),
      "POST /team-plans/plan-1/create": { body: plan({ version: 3, status: "created", created }) },
    });
    show();
    await screen.findByRole("heading", { name: "Proposed team" });
    const reloads = state().reloads;

    await user.click(card("Payment Agent").getByRole("switch", { name: "Create Payment Agent" }));
    expect(card("Payment Agent").getByText("Left out")).toBeInTheDocument();
    // An agent that is left out is no longer one to pass work to.
    expect(card("Intake Agent").queryByRole("option", { name: "Pass the task to Payment Agent" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /Create 1\sagent$/ }));

    expect(await screen.findByRole("heading", { name: /1\sagent created from this team/ })).toBeInTheDocument();
    const [save, create] = calls.filter((call) => call.method !== "GET");
    expect((save?.body as Schemas["TeamPlanUpdate"]).proposal.agents.map((a) => a.include)).toEqual([true, false]);
    // The version that was just saved is the one that is approved.
    expect(create?.body).toEqual({ version: 2 });
    expect(create?.headers.get("Idempotency-Key")).toBeTruthy();
    expect(screen.getByRole("link", { name: /Intake Agent/ })).toHaveAttribute("href", "#/agents/agent-9");
    expect(lastToast()).toMatch(/^1\sagent created$/);
    // The company's agents are read again.
    expect(state().reloads).toBe(reloads + 1);
  });

  it("shows the flow through the agents, changes it, and makes it with them", async () => {
    const user = userEvent.setup();
    const flow: NonNullable<Schemas["Proposal"]["flow"]> = {
      name: "Supplier invoices",
      purpose: "From an invoice to a payment.",
      stages: [
        { name: "Check the invoice", agent: "Intake Agent", leaves: "Number and amount.", looks: "manager" },
        { name: "Prepare the payment", agent: "payment agent", leaves: "What is paid.", looks: null },
      ],
      include: true,
    };
    const proposed = plan({ proposal: { ...plan().proposal, flow } });
    const calls = mockApi({
      "GET /team-plans/plan-1": { body: proposed },
      "PATCH /team-plans/plan-1": (call) => ({ body: plan({ version: 2, proposal: (call.body as Schemas["TeamPlanUpdate"]).proposal }) }),
      "POST /team-plans/plan-1/create": {
        body: { ...proposed, version: 3, status: "created", created: [{ name: "Intake Agent", agentId: "agent-9" }], flowId: "flow-9" },
      },
    });
    show();
    expect(await screen.findByText(/The team designer proposed 2\sagents and a flow through them\./)).toBeInTheDocument();
    const section = within(screen.getByRole("region", { name: "The flow" }));
    const stage = (number: number) => within(section.getByRole("listitem", { name: `Stage ${number}` }));
    expect(stage(1).getByLabelText("Then")).toHaveDisplayValue("A manager, admin or owner looks first");
    expect(stage(2).getByLabelText("Then")).toHaveDisplayValue("The task is finished");
    // The flow says who is next, so the agent is not asked.
    expect(card("Intake Agent").getByLabelText("When it is done")).toBeDisabled();
    expect(card("Intake Agent").getByLabelText("When it is done")).toHaveDisplayValue("The flow Supplier invoices says who is next");

    // The stage follows its agent's new name.
    const name = card("Payment Agent").getByLabelText("Name");
    await user.type(name, " for bills");
    expect(stage(2).getByLabelText("Who does it")).toHaveValue("Payment Agent for bills");

    // Without its agent a stage goes, and one stage is no flow.
    await user.click(screen.getByRole("switch", { name: "Create Payment Agent for bills" }));
    expect(stage(2).getByText("This agent is left out, so the stage is left out too.")).toBeInTheDocument();
    expect(section.getByText(/Only the agents will be created\.$/)).toBeInTheDocument();
    expect(card("Intake Agent").getByLabelText("When it is done")).toBeEnabled();
    expect(screen.getByRole("button", { name: /Create 1\sagent$/ })).toBeInTheDocument();
    await user.click(screen.getByRole("switch", { name: "Create Payment Agent for bills" }));

    await user.clear(stage(1).getByLabelText("What must be there when it is done"));
    await user.click(screen.getByRole("button", { name: /Create 2\sagents and the flow$/ }));
    expect(screen.getByRole("alert")).toHaveTextContent("Say what must be there when “Check the invoice” is done.");
    await user.type(stage(1).getByLabelText("What must be there when it is done"), "The amount.");
    await user.click(screen.getByRole("button", { name: /Create 2\sagents and the flow$/ }));

    expect(await screen.findByText(/The flow “Supplier invoices” takes a task through them\./)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open the flows" })).toHaveAttribute("href", "#/agents?view=flows");
    const saved = (calls.find((call) => call.method === "PATCH")!.body as Schemas["TeamPlanUpdate"]).proposal.flow;
    expect(saved).toEqual({
      ...flow,
      stages: [
        { ...flow.stages[0], leaves: "The amount." },
        { ...flow.stages[1], agent: "Payment Agent for bills" },
      ],
    });
  });

  it("makes only the agents when the flow is left out", async () => {
    const user = userEvent.setup();
    const stages = ["Intake Agent", "Payment Agent"].map((name) => ({ name: `Work of ${name}`, agent: name, leaves: "It.", looks: null }));
    mockApi({
      "GET /team-plans/plan-1": {
        body: plan({ proposal: { ...plan().proposal, flow: { name: "Invoices", purpose: "", stages, include: true } } }),
      },
    });
    show();
    const flow = within(await screen.findByRole("region", { name: "The flow" }));

    await user.click(flow.getByRole("switch", { name: "Make the flow" }));

    expect(flow.getByText("Left out")).toBeInTheDocument();
    expect(flow.queryByLabelText("Name of the flow")).not.toBeInTheDocument();
    expect(card("Intake Agent").getByLabelText("When it is done")).toHaveDisplayValue("Pass the task to Payment Agent");
    expect(screen.getByRole("button", { name: /Create 2\sagents$/ })).toBeEnabled();
  });

  it("does not create a team with no agent in it", async () => {
    const user = userEvent.setup();
    mockApi({ "GET /team-plans/plan-1": { body: plan({}, [agent("Intake Agent")]) } });
    show();
    await screen.findByRole("heading", { name: "Proposed team" });

    await user.click(screen.getByRole("switch", { name: "Create Intake Agent" }));

    expect(screen.getByText("Choose at least one agent to create.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Create 0\sagents/ })).toBeDisabled();
  });

  it("keeps what was typed and says why when the server refuses", async () => {
    const user = userEvent.setup();
    mockApi({
      "GET /team-plans/plan-1": { body: plan() },
      "POST /team-plans/plan-1/create": problem(422, "invalid", "Another agent is already called Intake Agent. Choose a different name."),
    });
    show();
    await screen.findByRole("heading", { name: "Proposed team" });

    await user.click(screen.getByRole("button", { name: /Create 2\sagents/ }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Another agent is already called Intake Agent. Choose a different name.");
    expect(card("Intake Agent").getByLabelText("Name")).toHaveValue("Intake Agent");
  });

  it("follows the designer when it proposes again, and asks before dropping a person's changes", async () => {
    const user = userEvent.setup();
    let stored = plan();
    mockApi({ "GET /team-plans/plan-1": () => ({ body: stored }) });
    show();
    await screen.findByRole("heading", { name: "Proposed team" });

    // Nothing was being edited: the new proposal is shown.
    stored = plan({ version: 2 }, [agent("Intake Agent"), agent("Payment Agent"), agent("Filing Agent")]);
    act(() => state().teamPlanChanged());
    expect(await screen.findByRole("heading", { name: "Filing Agent" })).toBeInTheDocument();

    // In the middle of an edit, the person's words stay until they choose.
    await user.type(card("Filing Agent").getByLabelText("What it is for"), " Keep the papers.");
    stored = plan({ version: 3 }, [agent("Records Agent")]);
    act(() => state().teamPlanChanged());

    expect(await screen.findByRole("alert")).toHaveTextContent("This proposal was changed while you were editing.");
    expect(screen.getByRole("heading", { name: "Filing Agent" })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Create 3\sagents/ })).toBeDisabled();
    await user.click(screen.getByRole("button", { name: "Load the newest version" }));
    expect(screen.getByRole("heading", { name: "Records Agent" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Filing Agent" })).not.toBeInTheDocument();
  });

  it("says so when the plan is gone or could not be read", async () => {
    mockApi({ "GET /team-plans/plan-1": problem(404, "not-found", "This proposed team does not exist.") });
    const { unmount } = show();
    expect(await screen.findByText("This proposed team no longer exists")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Ask the team designer" })).toHaveAttribute("href", "#/chat?to=designer");
    unmount();

    let down = true;
    mockApi({
      "GET /team-plans/plan-1": () =>
        down ? problem(503, "unavailable", "Opsdesk is starting. Try again in a moment.") : { body: plan() },
    });
    show();
    expect(await screen.findByRole("alert")).toHaveTextContent(
      "We couldn't load the proposed team. Opsdesk is starting. Try again in a moment.",
    );
    down = false;
    await userEvent.setup().click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByRole("heading", { name: "Proposed team" })).toBeInTheDocument();
  });

  it("is for people who may add agents", () => {
    signInAs("manager");
    const calls = mockApi({});
    show();

    expect(screen.getByText("Only admins and owners can open a proposed team")).toBeInTheDocument();
    expect(calls).toEqual([]);
  });
});

describe("a proposed team with a lead", () => {
  const team = [agent("Accounts Lead", { level: "lead" }), agent("Bills Agent", { reportsTo: "Accounts Lead" }), agent("Tax Agent")];
  const chart = () => within(screen.getByRole("region", { name: "Who reports to whom" }));

  it("shows who reports to whom, and follows what a person changes", async () => {
    const user = userEvent.setup();
    const calls = mockApi({
      "GET /team-plans/plan-1": { body: plan({}, team) },
      "PATCH /team-plans/plan-1": (call) => ({ body: plan({ version: 2, proposal: (call.body as Schemas["TeamPlanUpdate"]).proposal }) }),
    });
    show();
    await screen.findByRole("heading", { name: "Proposed team" });

    expect(
      chart()
        .getAllByRole("listitem")
        .map((item) => item.textContent),
    ).toEqual(["Accounts LeadLead", "Bills AgentAgent"]);
    expect(chart().getByText("Works alone: Tax Agent")).toBeInTheDocument();
    expect(chart().getByText(/switches the agent hierarchy on/)).toBeInTheDocument();

    await user.selectOptions(card("Tax Agent").getByLabelText("Reports to"), "Accounts Lead");
    expect(chart().getAllByRole("listitem")).toHaveLength(3);

    // The lead's new name is followed by those who report to it.
    const name = card("Accounts Lead").getByLabelText("Name");
    await user.clear(name);
    await user.type(name, "Finance Lead");
    expect(card("Bills Agent").getByLabelText("Reports to")).toHaveDisplayValue("Finance Lead");
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(lastToast()).toBe("Changes saved"));
    const sent = calls.find((call) => call.method === "PATCH")!.body as Schemas["TeamPlanUpdate"];
    expect(sent.proposal.agents.map((one) => [one.level, one.reportsTo])).toEqual([
      ["lead", null],
      ["agent", "Finance Lead"],
      ["agent", "Finance Lead"],
    ]);
  });

  it("does not save a circle, and says why", async () => {
    const user = userEvent.setup();
    const calls = mockApi({ "GET /team-plans/plan-1": { body: plan({}, team) } });
    show();
    await screen.findByRole("heading", { name: "Proposed team" });

    await user.selectOptions(card("Accounts Lead").getByLabelText("Reports to"), "Bills Agent");
    await user.click(screen.getByRole("button", { name: "Save changes" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("no circles");
    expect(calls.some((call) => call.method === "PATCH")).toBe(false);
  });

  it("shows no chart for a team in which nobody reports to anybody", async () => {
    mockApi({ "GET /team-plans/plan-1": { body: plan() } });
    show();
    await screen.findByRole("heading", { name: "Proposed team" });
    expect(screen.queryByRole("region", { name: "Who reports to whom" })).not.toBeInTheDocument();
  });
});
