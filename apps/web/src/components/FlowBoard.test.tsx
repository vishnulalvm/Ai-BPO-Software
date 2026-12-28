import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import { toWorkspace } from "../api/adapt";
import type { Role } from "../lib/permissions";
import { Board } from "../pages/Board";
import { useStore } from "../store/useStore";
import { ASHA, mockApi, signInAs } from "../test/api";
import { renderWithQueries } from "../test/render";
import { AGENT, APPROVAL, FLOW, MAIL_AGENT, flowTask, replies } from "../test/replies";

const state = () => useStore.getState();
const LOOK = { ...APPROVAL, taskId: "a", action: "Go on with “Write to the supplier”", canSendBack: true };

function load(role: Role, change: (data: ReturnType<typeof replies>) => void = () => undefined) {
  const own = signInAs(role);
  const data = replies();
  data.agents = [AGENT, MAIL_AGENT];
  data.flows = [FLOW];
  data.tasks = [
    flowTask("a", 0, { status: "waiting_approval", output: "The total is ₹500 too high." }),
    flowTask("b", 1),
    flowTask("c", 3, { status: "completed" }),
  ];
  data.approvals = [LOOK];
  change(data);
  state().hydrate(own.company.id, toWorkspace(data, ASHA, own));
}

const table = (at = 0) => within(screen.getAllByRole("table", { name: "Tasks in Supplier bills" })[at]!);
const row = (name: string) => within(table().getByRole("row", { name: new RegExp(`^${name}`) }));
const cells = (name: string) =>
  row(name)
    .getAllByRole("cell")
    .slice(0, FLOW.stages.length)
    .map((cell) => cell.textContent);

beforeEach(() => {
  window.localStorage.clear();
  window.location.hash = "";
  window.matchMedia = (query: string) => ({ matches: true, media: query }) as MediaQueryList;
  Element.prototype.scrollIntoView = () => undefined;
});

describe("the Flows view of the board", () => {
  it("shows where each task is, what came out and what needs a person, and is still chosen next time", async () => {
    const user = userEvent.setup();
    load("owner");
    mockApi({});
    const { unmount } = renderWithQueries(<Board />);
    await user.click(screen.getByRole("button", { name: "Flows" }));

    // The numbers of all agents make room for those of this flow.
    expect(screen.queryByRole("button", { name: /^All tasks/ })).not.toBeInTheDocument();
    expect(screen.getByRole("list", { name: "How Supplier bills stands" })).toHaveTextContent("1 needs you1 working4 finished this week");
    expect(
      table()
        .getAllByRole("columnheader")
        .map((head) => head.textContent),
    ).toEqual(["Task", "1. Check the billAccounts agent", "2. Write to the supplierMail agent", "3. Update the booksAccounts agent"]);
    // What needs a person is the first row.
    expect(
      table()
        .getAllByRole("rowheader")
        .map((head) => within(head).getByRole("button").textContent),
    ).toEqual(["Bill a", "Bill b"]);
    expect(cells("Bill a")[0]).toContain("Waits for you");
    expect(cells("Bill a")[0]).toContain("The total is ₹500 too high.");
    expect(cells("Bill a")[1]).toContain("Not begun");
    expect(cells("Bill b")[0]).toContain("What “Check the bill” left.");
    expect(cells("Bill b")[1]).toMatch(/Workingfor .*Wait for approval/);

    // The finished ones are there when they are asked for.
    await user.click(screen.getByRole("button", { name: /^1.finished task$/ }));
    expect(table().getByRole("button", { name: "Bill c" })).toBeInTheDocument();

    await user.click(row("Bill a").getByRole("button", { name: "Look and decide" }));
    expect(state().drawerTaskId).toBe("a");

    unmount();
    renderWithQueries(<Board />);
    expect(screen.getByRole("button", { name: "Flows" })).toHaveAttribute("aria-pressed", "true");
  });

  it("does not offer a decision that is not this person's", () => {
    load("manager", (data) => {
      data.approvals = [{ ...LOOK, approver: "owner" }];
    });
    mockApi({});
    renderWithQueries(<Board flow={FLOW.id} />);
    expect(cells("Bill a")[0]).toContain("Waiting for a decision");
    expect(row("Bill a").getByRole("button", { name: "Open" })).toBeInTheDocument();
  });

  it("gives the flow on screen a task, and finds a task by its words", async () => {
    const user = userEvent.setup();
    load("owner");
    mockApi({});
    renderWithQueries(<Board flow={FLOW.id} />);

    await user.click(screen.getByRole("button", { name: "New task" }));
    expect(within(screen.getByRole("dialog")).getByRole("combobox", { name: "Flow or agent" })).toHaveDisplayValue("Supplier bills");
    await user.click(screen.getByRole("button", { name: "Cancel" }));

    await user.type(screen.getByRole("searchbox"), "bill b");
    expect(table().getAllByRole("rowheader")).toHaveLength(1);
    await user.type(screen.getByRole("searchbox"), " nothing");
    expect(screen.getByText("No task in this flow matches “bill b nothing”.")).toBeInTheDocument();
  });

  it("offers a task when nothing is on its way, and has the task's menu under a right click", async () => {
    const user = userEvent.setup();
    load("owner");
    mockApi({});
    const { unmount } = renderWithQueries(<Board flow={FLOW.id} />);
    fireEvent.contextMenu(row("Bill b").getAllByRole("cell")[2]!);
    await user.click(within(screen.getByRole("menu", { name: "Options for Bill b" })).getByRole("menuitem", { name: "Open task" }));
    expect(state().drawerTaskId).toBe("b");
    unmount();

    load("owner", (data) => {
      data.tasks = [];
    });
    renderWithQueries(<Board flow={FLOW.id} />);
    expect(table().getByText("Nothing is on its way through this flow.")).toBeInTheDocument();
    await user.click(table().getByRole("button", { name: "Give it a task" }));
    expect(screen.getByRole("dialog", { name: "Add a task" })).toBeInTheDocument();
  });

  it("switches between flows, and keeps the tasks of a changed or removed one under the stages they have", async () => {
    const user = userEvent.setup();
    const other = { ...FLOW, id: "flow-old", name: "Old flow", stages: FLOW.stages.slice(0, 2) };
    load("owner", (data) => {
      data.flows = [{ ...FLOW, stages: FLOW.stages.slice(1) }];
      data.tasks = [...data.tasks, flowTask("d", 0, { flow: { id: other.id, name: other.name } })];
    });
    mockApi({});
    renderWithQueries(<Board flow={FLOW.id} />);

    expect(screen.getAllByRole("table")).toHaveLength(2);
    expect(table(0).getByText("Nothing is on its way through this flow.")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: /^Started before the flow was changed/ })).toBeInTheDocument();
    expect(table(1).getAllByRole("columnheader")).toHaveLength(4);

    await user.click(within(screen.getByRole("group", { name: "Flow" })).getByRole("button", { name: "Old flow" }));
    expect(screen.getByRole("heading", { name: "Old flow" })).toBeInTheDocument();
    expect(screen.getByText(/^This flow was removed\./)).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Edit flow" })).not.toBeInTheDocument();
  });

  it("names the agent of a stage that a person gave to another one", () => {
    const task = flowTask("a", 1);
    task.stages[1] = { ...task.stages[1]!, agentId: AGENT.id };
    load("owner", (data) => {
      data.tasks = [task];
      data.approvals = [];
    });
    mockApi({});
    renderWithQueries(<Board flow={FLOW.id} />);
    expect(cells("Bill a")[1]).toContain("Accounts agent");
    expect(cells("Bill a")[0]).not.toContain("Accounts agent");
  });

  it("is not there for a company that has no flow, also when it was the view that was chosen last", () => {
    window.localStorage.setItem("opsdesk-board-view", "flows");
    load("owner", (data) => {
      data.flows = [];
      data.tasks = [];
    });
    mockApi({});
    renderWithQueries(<Board />);
    const views = within(screen.getByRole("group", { name: "View" })).getAllByRole("button");
    expect(views.map((view) => view.textContent)).toEqual(["Board", "List"]);
    expect(views[0]).toHaveAttribute("aria-pressed", "true");
    expect(screen.queryByText(/flow/i)).not.toBeInTheDocument();
  });
});

describe("the task's card on the board", () => {
  it("names the flow and the stage, and sends a person to the open task to decide", async () => {
    const user = userEvent.setup();
    load("owner");
    mockApi({});
    renderWithQueries(<Board />);
    const card = within(screen.getByRole("button", { name: "Bill a" }).closest("article")!);

    expect(card.getByText("Supplier bills · Stage 1 of 3: Check the bill")).toBeInTheDocument();
    expect(card.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
    await user.click(card.getByRole("button", { name: "Look and decide" }));
    await waitFor(() => expect(state().drawerTaskId).toBe("a"));
  });
});
