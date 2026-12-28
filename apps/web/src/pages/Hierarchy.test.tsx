import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { toWorkspace } from "../api/adapt";
import { TaskDetailDrawer } from "../components/TaskDetailDrawer";
import type { Schemas } from "../lib/api";
import type { Role } from "../lib/permissions";
import { useStore } from "../store/useStore";
import { ASHA, mockApi, problem, signInAs } from "../test/api";
import { renderWithQueries } from "../test/render";
import { AGENT, MAIL_AGENT, replies, TASK, TASK_DETAIL } from "../test/replies";
import { Agents } from "./Agents";
import { Board } from "./Board";
import { Hierarchy } from "./Hierarchy";

const agent = (id: string, name: string, more: Partial<Schemas["AgentOut"]> = {}): Schemas["AgentOut"] => ({ ...AGENT, id, name, ...more });
const TEAM = [
  agent("lead", "Accounts Lead", { level: "lead", version: 3 }),
  agent("bills", "Bills agent", { managerId: "lead" }),
  agent("stock", "Stock agent"),
];

function load(role: Role, { on = true, agents = TEAM }: { on?: boolean; agents?: Schemas["AgentOut"][] } = {}) {
  const own = signInAs(role);
  const data = replies();
  data.agents = agents;
  data.settings = { ...data.settings, hierarchy: on };
  useStore.getState().hydrate(own.company.id, toWorkspace(data, ASHA, own));
}

const card = (name: string) => screen.getByRole("group", { name: new RegExp(`^${name}, `) });

beforeEach(() => {
  window.localStorage.clear();
  window.location.hash = "";
  window.matchMedia = (query: string) => ({ matches: true, media: query }) as MediaQueryList;
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
});

describe("the Agents page", () => {
  it("offers to set up a hierarchy while it is off, and its view when it is on", () => {
    load("owner", { on: false });
    const { unmount } = renderWithQueries(<Agents />);
    expect(screen.getByRole("button", { name: "Set up hierarchy" })).toBeInTheDocument();
    const views = () => within(screen.getByRole("group", { name: "Show agents as" }));
    // One way to show them, and this company has no flow: there is nothing to choose.
    expect(screen.queryByRole("group", { name: "Show agents as" })).not.toBeInTheDocument();
    unmount();

    load("viewer");
    renderWithQueries(<Agents />);
    expect(screen.queryByRole("button", { name: "Set up hierarchy" })).not.toBeInTheDocument();
    expect(views().getByRole("button", { name: "Hierarchy" })).toBeInTheDocument();
  });
});

describe("setting it up", () => {
  it("shows what Opsdesk suggests and creates nothing until it is saved", async () => {
    const user = userEvent.setup();
    load("owner", { on: false, agents: [agent("bills", "Bills agent", { version: 4 }), agent("pay", "Payments agent")] });
    const newAgent = { name: "Accounts Lead", departmentId: AGENT.departmentId, description: "Leads accounts." };
    const calls = mockApi({
      "GET /hierarchy/suggestion": {
        body: {
          places: [
            { key: "new-1", level: "lead", managerKey: null, newAgent },
            { key: "bills", level: "agent", managerKey: "new-1", newAgent: null },
            { key: "pay", level: "agent", managerKey: "new-1", newAgent: null },
          ],
        },
      },
      "POST /hierarchy": { body: { on: true, created: ["agent-new"] } },
    });
    renderWithQueries(<Hierarchy />);

    await screen.findByText(/This is a suggestion/);
    // The canvas draws its cards a moment after the page says so.
    await waitFor(() => expect(card("Accounts Lead")).toHaveTextContent("New, created when you save"));
    expect(screen.getByText(/Saving creates 1 new agent/)).toBeInTheDocument();
    expect(calls.some((call) => call.method === "POST")).toBe(false);

    await user.click(screen.getByRole("button", { name: "Save and switch on" }));
    await waitFor(() => expect(calls.some((call) => call.method === "POST")).toBe(true));
    expect(calls.find((call) => call.method === "POST")!.body).toEqual({
      on: true,
      places: [
        { key: "new-1", level: "lead", managerKey: null, version: null, newAgent },
        { key: "bills", level: "agent", managerKey: "new-1", version: 4, newAgent: null },
        { key: "pay", level: "agent", managerKey: "new-1", version: 1, newAgent: null },
      ],
    });
  });
});

describe("the chart", () => {
  it("puts an agent under a lead from the plus button, and keeps the change when saving is refused", async () => {
    const user = userEvent.setup();
    load("admin");
    mockApi({ "POST /hierarchy": problem(409, "stale-version", "Somebody changed Stock agent meanwhile.") });
    renderWithQueries(<Hierarchy />);
    expect(card("Stock agent")).toHaveTextContent("Works alone");
    expect(screen.queryByRole("button", { name: "Save changes" })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Add an agent under Accounts Lead" }));
    await user.click(screen.getByRole("menuitem", { name: "Stock agent" }));
    expect(card("Accounts Lead")).toHaveTextContent("2 reports");
    expect(card("Stock agent")).not.toHaveTextContent("Works alone");

    await user.click(screen.getByRole("button", { name: "Save changes" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Somebody changed Stock agent meanwhile.");
    expect(card("Accounts Lead")).toHaveTextContent("2 reports");
  });

  it("adds a new agent, and changes a place without dragging", async () => {
    const user = userEvent.setup();
    load("owner");
    mockApi({});
    renderWithQueries(<Hierarchy />);

    await user.click(screen.getByRole("button", { name: "Add an agent under Accounts Lead" }));
    await user.click(screen.getByRole("menuitem", { name: "New agent…" }));
    const form = screen.getByRole("dialog", { name: "New agent" });
    await user.type(within(form).getByLabelText("Name"), "bills agent");
    await user.click(within(form).getByRole("button", { name: "Add to the chart" }));
    expect(within(form).getByRole("alert")).toHaveTextContent("already called");
    await user.clear(within(form).getByLabelText("Name"));
    await user.type(within(form).getByLabelText("Name"), "Tax agent");
    await user.click(within(form).getByRole("button", { name: "Add to the chart" }));
    expect(card("Tax agent")).toHaveTextContent("New, created when you save");

    await user.click(within(card("Bills agent")).getByRole("button", { name: /place in the hierarchy/ }));
    await user.click(screen.getByRole("menuitem", { name: /^Change its place/ }));
    const place = screen.getByRole("dialog", { name: "Place of Bills agent" });
    await user.selectOptions(within(place).getByLabelText("Reports to"), "Nobody");
    await user.click(within(place).getByRole("button", { name: "Done" }));
    expect(card("Bills agent")).toHaveTextContent("Works alone");
  });

  it("is to be read, not changed, by someone who may not edit agents", () => {
    load("viewer");
    mockApi({});
    renderWithQueries(<Hierarchy />);
    expect(card("Bills agent")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Add an agent under/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /place in the hierarchy/ })).not.toBeInTheDocument();
  });

  it("is switched off and kept", async () => {
    const user = userEvent.setup();
    load("owner");
    const calls = mockApi({ "POST /hierarchy": { body: { on: false, created: [] } } });
    renderWithQueries(<Hierarchy />);
    await user.click(screen.getByRole("button", { name: "Hierarchy options" }));
    await user.click(screen.getByRole("menuitem", { name: /^Switch off the hierarchy/ }));
    await waitFor(() => expect(calls[0]?.body).toEqual({ on: false, places: null }));
  });
});

describe("a task that was split", () => {
  it("shows its parts and opens one", async () => {
    const user = userEvent.setup();
    const part = { id: "part-1", ref: "ACC-1", title: "Check the GST", agentId: AGENT.id, difficulty: "simple" as const, sentBack: 0 };
    const own = signInAs("owner");
    const data = replies();
    const parts = [
      { ...part, status: "completed" as const, after: [] },
      { ...part, id: "part-2", ref: "ACC-2", title: "Match the payments", status: "running" as const, sentBack: 1, after: ["part-1"] },
    ];
    data.tasks = [
      { ...TASK, parts },
      {
        ...TASK,
        id: "part-1",
        title: "Check the GST",
        parent: { ...part, id: TASK.id, ref: TASK.ref, title: TASK.title, difficulty: null, status: "running" },
      },
    ];
    useStore.getState().hydrate(own.company.id, toWorkspace(data, ASHA, own));
    useStore.getState().openTask(TASK.id);
    mockApi({ "GET /tasks/task-1": { body: { task: { ...TASK_DETAIL, parts }, approvals: [] } } });
    renderWithQueries(<TaskDetailDrawer />);

    const drawer = screen.getByRole("dialog");
    expect(within(drawer).getByText("1 of 2 reported")).toBeInTheDocument();
    expect(within(drawer).getByRole("button", { name: /Match the payments.*ACC-2 · after ACC-1 · sent back once/ })).toBeInTheDocument();
    await user.click(within(drawer).getByRole("button", { name: /Check the GST/ }));
    expect(useStore.getState().drawerTaskId).toBe("part-1");
    expect(await screen.findByRole("button", { name: new RegExp(`${TASK.title}.*gets the report`) })).toBeInTheDocument();
  });

  it("says on the board and in the open task which agent a part waits for", async () => {
    const user = userEvent.setup();
    const own = signInAs("owner");
    const data = replies();
    const line = { agentId: MAIL_AGENT.id, difficulty: null, sentBack: 0 };
    const design = { ...line, id: "part-1", ref: "DES-1", title: "Design the screens", status: "running" as const };
    const parent = { ...line, id: TASK.id, ref: TASK.ref, title: TASK.title, agentId: AGENT.id, status: "running" as const };
    const build = {
      ...TASK,
      id: "part-2",
      ref: "DEV-1",
      title: "Build the screens",
      status: "queued" as const,
      steps: TASK.steps.map((step) => ({ ...step, state: "pending" as const })),
      parent,
      buildsOn: [design],
    };
    data.agents = [AGENT, { ...MAIL_AGENT, name: "Designer" }];
    data.tasks = [{ ...TASK, id: "part-1", ref: "DES-1", title: design.title, agentId: MAIL_AGENT.id, status: "running", parent }, build];
    data.approvals = [];
    useStore.getState().hydrate(own.company.id, toWorkspace(data, ASHA, own));
    mockApi({ "GET /tasks/part-2": { body: { task: { ...TASK_DETAIL, ...build }, approvals: [] } } });
    renderWithQueries(
      <>
        <Board />
        <TaskDetailDrawer />
      </>,
    );
    const waiting = () => within(screen.getByRole("button", { name: "Build the screens" }).closest("article")!);
    expect(waiting().getByText("Waits for Designer")).toBeInTheDocument();

    // It stopped: the board knows it before the part that waits is read again.
    act(() => useStore.setState((s) => ({ tasks: s.tasks.map((one) => (one.id === "part-1" ? { ...one, status: "failed" } : one)) })));
    expect(waiting().getByText("Waits for Designer, which stopped")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Build the screens" }));
    const drawer = within(await screen.findByRole("dialog"));
    expect(drawer.getByText(/^Waits for Designer, which stopped\. It begins by itself/)).toBeInTheDocument();
    await user.click(drawer.getByRole("button", { name: /Design the screens.*DES-1 · its result is needed first/ }));
    expect(useStore.getState().drawerTaskId).toBe("part-1");
  });
});
