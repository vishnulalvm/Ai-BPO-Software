import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import { toFlow, toWorkspace } from "../api/adapt";
import type { Role } from "../lib/permissions";
import { useStore } from "../store/useStore";
import { ASHA, mockApi, problem, signInAs } from "../test/api";
import { renderWithQueries } from "../test/render";
import { AGENT, CHECKED_FLOW, FLOW, GMAIL, MAIL_AGENT, MAIL_STARTS, flowTask, replies } from "../test/replies";
import { SchedulesModal } from "../components/SchedulesModal";
import { Flows } from "./Flows";

const state = () => useStore.getState();

function load(role: Role, change: (data: ReturnType<typeof replies>) => void = () => undefined) {
  const own = signInAs(role);
  const data = replies();
  data.agents = [AGENT, MAIL_AGENT];
  data.flows = [FLOW];
  data.tasks = [flowTask("a", 0, { status: "waiting_approval" }), flowTask("b", 1)];
  change(data);
  state().hydrate(own.company.id, toWorkspace(data, ASHA, own));
}

/** The first agent of the flow starts when an email arrives, and Gmail is connected. */
function withMail(data: ReturnType<typeof replies>) {
  data.agents = [{ ...AGENT, tools: [GMAIL.id] }, MAIL_AGENT];
  data.workflows = [MAIL_STARTS];
  data.integrations = [{ ...GMAIL, status: "connected" }];
}

const stages = () => within(screen.getByRole("list")).getAllByRole("listitem");
const stage = (name: string) => within(screen.getByRole("listitem", { name }));

beforeEach(() => {
  window.location.hash = "";
});

describe("the list of flows", () => {
  it("shows a flow with its stages, who looks, and how it stands", () => {
    load("owner");
    renderWithQueries(<Flows flowId={null} />);

    const chain = within(screen.getByRole("list", { name: "The stages of Supplier bills" })).getAllByRole("listitem");
    expect(chain.map((one) => one.textContent)).toEqual([
      "Check the bill, done by Accounts agentA person looks",
      "Write to the supplier, done by Mail agent",
      "Update the books, done by Accounts agent",
    ]);
    expect(screen.getByText(/2 open tasks/)).toHaveTextContent("2 open tasks, 1 needs you · 4 finished this week");
  });

  it("says which stage checks, and where wrong work goes", () => {
    load("viewer", (data) => {
      data.flows = [CHECKED_FLOW];
    });
    renderWithQueries(<Flows flowId={null} />);
    const last = within(screen.getByRole("list", { name: "The stages of Supplier bills" })).getAllByRole("listitem")[2];
    expect(last).toHaveTextContent("Checks, wrong work goes back to Check the bill");
  });

  it("gives it a task with the flow chosen, and shows its tasks on the board", async () => {
    const user = userEvent.setup();
    load("operator");
    const calls = mockApi({ "POST /tasks": { status: 201, body: { ...flowTask("c", 0), events: [] } } });
    renderWithQueries(<Flows flowId={null} />);

    await user.click(screen.getByRole("button", { name: "Give it a task" }));
    const form = within(screen.getByRole("dialog"));
    expect(form.getByRole("combobox", { name: "Flow or agent" })).toHaveDisplayValue("Supplier bills");
    // The flow says who does what, so nothing is asked about it.
    await user.click(form.getByRole("button", { name: /^More options/ }));
    expect(form.queryByText("Then hand off to")).not.toBeInTheDocument();
    await user.type(form.getByRole("textbox", { name: "What should be done?" }), "Check bill 118");
    await user.click(form.getByRole("button", { name: "Add task" }));

    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(calls[0]!.body).toEqual({ title: "Check bill 118", description: "", flowId: FLOW.id, priority: "medium", files: [] });

    await user.click(screen.getByRole("button", { name: "See its tasks" }));
    expect(window.location.hash).toBe(`#/board?flow=${FLOW.id}`);
  });

  it("repeats a task for a flow, and lists it by the flow's name", async () => {
    const user = userEvent.setup();
    load("operator");
    const made = { ...replies().schedules[0]!, id: "sch-2", title: "Check yesterday's bills", agentId: null, flowId: FLOW.id };
    const calls = mockApi({ "POST /schedules": { status: 201, body: { schedules: [made], tasks: [] } } });
    const { unmount } = renderWithQueries(<Flows flowId={null} />);

    await user.click(screen.getByRole("button", { name: "Give it a task" }));
    const form = within(screen.getByRole("dialog"));
    await user.click(form.getByRole("button", { name: /^More options/ }));
    await user.click(form.getByRole("radio", { name: "Daily" }));
    await user.type(form.getByRole("textbox", { name: "What should be done?" }), "Check yesterday's bills");
    expect(screen.getByRole("dialog")).toHaveTextContent("The flow gets a fresh copy of this task on every run.");
    await user.click(form.getByRole("button", { name: "Schedule task" }));

    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(calls[0]!.body).toMatchObject({ title: "Check yesterday's bills", flowId: FLOW.id, repeat: { every: "day" }, runNow: true });
    expect(calls[0]!.body).not.toHaveProperty("agentId");
    expect(screen.getByText(/repeats for it/)).toHaveTextContent(/^1\stask repeats for it$/);
    unmount();

    renderWithQueries(<SchedulesModal onNew={() => undefined} onClose={() => undefined} />);
    expect(screen.getByText("Check yesterday's bills").closest("li")).toHaveTextContent("Supplier bills");
  });

  it("says what starts it by itself, or why nothing does", () => {
    load("owner", (data) => {
      withMail(data);
      data.flows = [{ ...FLOW, takesArrivals: true }];
    });
    const { unmount } = renderWithQueries(<Flows flowId={null} />);
    expect(screen.getByText("Starts by itself when a new email arrives for Accounts agent")).toBeInTheDocument();
    unmount();

    load("owner", (data) => {
      withMail(data);
      data.integrations = [GMAIL];
      data.flows = [{ ...FLOW, takesArrivals: true }];
    });
    renderWithQueries(<Flows flowId={null} />);
    expect(screen.getByText("Nothing starts it by itself now: Gmail is not connected.")).toBeInTheDocument();
    expect(screen.queryByText(/^Starts by itself/)).not.toBeInTheDocument();
  });

  it("says before a flow is removed what stops with it", async () => {
    const user = userEvent.setup();
    load("owner", (data) => {
      withMail(data);
      data.flows = [{ ...FLOW, takesArrivals: true }];
      data.schedules = [{ ...data.schedules[0]!, id: "sch-2", agentId: null, flowId: FLOW.id }, data.schedules[0]!];
    });
    mockApi({ [`DELETE /flows/${FLOW.id}`]: { status: 204 } });
    renderWithQueries(<Flows flowId={null} />);

    await user.click(screen.getByRole("button", { name: "Supplier bills actions" }));
    await user.click(screen.getByRole("menuitem", { name: "Remove flow" }));
    expect(screen.getByRole("dialog")).toHaveTextContent("The task that repeats for it will stop.");
    expect(screen.getByRole("dialog")).toHaveTextContent("What arrives for Accounts agent becomes a task of that agent alone again.");
    await user.click(screen.getByRole("button", { name: "Remove flow" }));

    await waitFor(() => expect(state().schedules.map((schedule) => schedule.id)).toEqual(["sch-1"]));
    expect(state().flows).toEqual([]);
  });

  it("offers no change to someone who may not make one, and says who can when there is none", () => {
    load("manager");
    const { unmount } = renderWithQueries(<Flows flowId={FLOW.id} />);
    // The address of the form leads them to the list.
    expect(screen.getByRole("heading", { name: "Supplier bills" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Supplier bills actions" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New flow" })).not.toBeInTheDocument();
    unmount();

    load("viewer", (data) => {
      data.flows = [];
    });
    renderWithQueries(<Flows flowId={null} />);
    expect(screen.getByText("An admin or the owner can make one.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Make a flow" })).not.toBeInTheDocument();
  });

  it("says when its tasks wait for an agent that is switched off", () => {
    load("owner", (data) => {
      data.agents = [AGENT, { ...MAIL_AGENT, enabled: false }];
    });
    renderWithQueries(<Flows flowId={null} />);
    expect(screen.getByText("Tasks wait at “Write to the supplier”: Mail agent is switched off.")).toBeInTheDocument();
  });

  it("removes a flow after asking, and brings it back when the server refuses", async () => {
    const user = userEvent.setup();
    load("admin");
    const calls = mockApi({ [`DELETE /flows/${FLOW.id}`]: problem(500, "internal-error", "Something went wrong on our side.") });
    renderWithQueries(<Flows flowId={null} />);

    await user.click(screen.getByRole("button", { name: "Supplier bills actions" }));
    await user.click(screen.getByRole("menuitem", { name: "Remove flow" }));
    expect(screen.getByRole("dialog")).toHaveTextContent("Tasks that are on their way go on to their end");
    expect(calls).toHaveLength(0);
    await user.click(screen.getByRole("button", { name: "Remove flow" }));

    await waitFor(() => expect(state().toasts.at(-1)?.message).toBe("Something went wrong on our side."));
    expect(calls).toHaveLength(1);
    expect(screen.getByRole("heading", { name: "Supplier bills" })).toBeInTheDocument();
  });
});

describe("the form for a flow", () => {
  it("makes one, after saying what is still missing", async () => {
    const user = userEvent.setup();
    load("owner", (data) => {
      data.flows = [];
    });
    const calls = mockApi({ "POST /flows": { status: 201, body: FLOW } });
    renderWithQueries(<Flows flowId="new" />);

    expect(stages()).toHaveLength(2);
    // Nothing is called wrong before saving is tried.
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Create flow" }));
    expect(calls).toHaveLength(0);
    expect(screen.getByText(/^Give the flow a name/)).toBeInTheDocument();
    expect(screen.getAllByText(/^Give this stage a name/)).toHaveLength(2);

    await user.type(screen.getByRole("textbox", { name: "Name" }), "Supplier bills ");
    const [first, second] = stages() as [HTMLElement, HTMLElement];
    await user.type(within(first).getByRole("textbox", { name: "Stage" }), "Check the bill");
    await user.selectOptions(within(first).getByRole("combobox", { name: "Who does it" }), "Accounts agent");
    await user.type(within(first).getByRole("textbox", { name: "What must be there when it is done" }), "What is wrong.");
    await user.selectOptions(within(first).getByRole("combobox", { name: "Then" }), "The owner looks first");
    await user.type(within(second).getByRole("textbox", { name: "Stage" }), "Write to the supplier");
    await user.selectOptions(within(second).getByRole("combobox", { name: "Who does it" }), "Mail agent");
    await user.type(within(second).getByRole("textbox", { name: "What must be there when it is done" }), "The email.");
    expect(within(second).getByRole("combobox", { name: "Then" })).toHaveDisplayValue("The task is finished");
    await user.click(screen.getByRole("button", { name: "Create flow" }));

    await waitFor(() => expect(window.location.hash).toBe("#/agents?view=flows"));
    expect(calls[0]!.body).toEqual({
      name: "Supplier bills",
      purpose: "",
      takesArrivals: false,
      stages: [
        { name: "Check the bill", agentId: AGENT.id, leaves: "What is wrong.", looks: "owner", checks: null },
        { name: "Write to the supplier", agentId: MAIL_AGENT.id, leaves: "The email.", looks: null, checks: null },
      ],
    });
    expect(state().flows.map((flow) => flow.name)).toEqual(["Supplier bills"]);
  });

  it("lets a stage check the work before it, and asks what happens after the fix only when stages lie between", async () => {
    const user = userEvent.setup();
    load("owner");
    const calls = mockApi({ [`PUT /flows/${FLOW.id}`]: { body: { ...CHECKED_FLOW, version: 4 } } });
    renderWithQueries(<Flows flowId={FLOW.id} />);
    const box = (name: string, field: string) => stage(name).queryByRole("combobox", { name: field });

    // Nothing stands before the first stage.
    expect(box("Check the bill", "Checks the work before it")).not.toBeInTheDocument();
    const checks = box("Update the books", "Checks the work before it")!;
    expect(
      within(checks)
        .getAllByRole("option")
        .map((one) => one.textContent),
    ).toEqual(["No", "Yes, back to 1. Check the bill", "Yes, back to 2. Write to the supplier"]);
    await user.selectOptions(checks, "Yes, back to 2. Write to the supplier");
    expect(box("Update the books", "After the fix")).not.toBeInTheDocument();
    expect(stage("Update the books").getByText(/After 3 corrections a person decides\.$/)).toBeInTheDocument();
    await user.selectOptions(checks, "Yes, back to 1. Check the bill");
    expect(box("Update the books", "After the fix")).toHaveDisplayValue("The stages in between are done again");
    await user.selectOptions(box("Update the books", "After the fix")!, "It comes straight back to this check");

    // The stage it names is taken away: the form asks for another one before it saves.
    await user.click(screen.getByRole("button", { name: "Add a stage" }));
    await user.click(screen.getByRole("button", { name: "Stage 4 options" }));
    await user.click(screen.getByRole("menuitem", { name: "Remove stage" }));
    await user.click(screen.getByRole("button", { name: "Check the bill options" }));
    await user.click(screen.getByRole("menuitem", { name: "Remove stage" }));
    expect(box("Update the books", "Checks the work before it")).toHaveDisplayValue("Choose the stage that wrong work goes back to");
    await user.click(screen.getByRole("button", { name: "Save flow" }));
    expect(calls).toHaveLength(0);
    expect(stage("Update the books").getByRole("alert")).toHaveTextContent("Choose the stage that wrong work goes back to.");

    await user.selectOptions(box("Update the books", "Checks the work before it")!, "Yes, back to 1. Write to the supplier");
    await user.click(screen.getByRole("button", { name: "Save flow" }));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0]!.body).toMatchObject({
      stages: [
        { name: "Write to the supplier", checks: null },
        { name: "Update the books", checks: { backTo: 0, after: "again" } },
      ],
    });
  });

  it("lets what arrives for the first agent start it", async () => {
    const user = userEvent.setup();
    load("owner", withMail);
    const calls = mockApi({ [`PUT /flows/${FLOW.id}`]: { body: { ...FLOW, takesArrivals: true, version: 4 } } });
    renderWithQueries(<Flows flowId={FLOW.id} />);

    const starts = screen.getByRole("combobox", { name: "When it starts" });
    expect(starts).toHaveDisplayValue("When it is given a task");
    await user.selectOptions(starts, "Also when a new email arrives for Accounts agent");
    expect(starts).toHaveAccessibleDescription("What arrives then becomes a task of this flow, and not of Accounts agent alone.");

    // Another agent does the first stage now, and nothing arrives for that one: the form does not save it so.
    await user.selectOptions(stage("Check the bill").getByRole("combobox", { name: "Who does it" }), "Mail agent");
    expect(starts).toHaveAccessibleDescription(/^Mail agent does not start when something arrives\./);
    await user.click(screen.getByRole("button", { name: "Save flow" }));
    expect(calls).toHaveLength(0);

    await user.selectOptions(stage("Check the bill").getByRole("combobox", { name: "Who does it" }), "Accounts agent");
    await user.click(screen.getByRole("button", { name: "Save flow" }));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0]!.body).toMatchObject({ takesArrivals: true });
  });

  it("says how a flow could start by itself when nothing arrives for its first agent", () => {
    load("owner");
    renderWithQueries(<Flows flowId={FLOW.id} />);
    const starts = screen.getByRole("combobox", { name: "When it starts" });
    expect(within(starts).getByRole("option", { name: "Also when something arrives for its first agent" })).toBeDisabled();
    expect(starts).toHaveAccessibleDescription(/^To start it by itself, open Accounts agent under Agents/);
  });

  it("moves, adds and removes stages, and keeps at least two", async () => {
    const user = userEvent.setup();
    load("owner");
    const calls = mockApi({ [`PUT /flows/${FLOW.id}`]: { body: { ...FLOW, version: 4 } } });
    renderWithQueries(<Flows flowId={FLOW.id} />);

    const names = () => screen.getAllByRole("textbox", { name: "Stage" }).map((box) => (box as HTMLInputElement).value);
    await user.click(screen.getByRole("button", { name: "Update the books options" }));
    expect(screen.getByRole("menuitem", { name: "Move down" })).toBeDisabled();
    await user.click(screen.getByRole("menuitem", { name: "Move up" }));
    expect(names()).toEqual(["Check the bill", "Update the books", "Write to the supplier"]);

    await user.click(screen.getByRole("button", { name: "Add a stage" }));
    expect(names()).toHaveLength(4);
    for (const name of ["Stage 4", "Check the bill"]) {
      await user.click(screen.getByRole("button", { name: `${name} options` }));
      await user.click(screen.getByRole("menuitem", { name: "Remove stage" }));
    }
    await user.click(screen.getByRole("button", { name: "Update the books options" }));
    expect(screen.getByRole("menuitem", { name: /^Remove stage/ })).toBeDisabled();
    await user.keyboard("{Escape}");

    await user.click(screen.getByRole("button", { name: "Save flow" }));
    await waitFor(() => expect(calls).toHaveLength(1));
    expect(calls[0]!.body).toMatchObject({ version: 3, stages: [{ name: "Update the books" }, { name: "Write to the supplier" }] });
  });

  it("shows the server's reason and keeps what was typed", async () => {
    const user = userEvent.setup();
    load("owner");
    mockApi({ [`PUT /flows/${FLOW.id}`]: problem(422, "invalid", "Another flow is already called Payments. Choose a different name.") });
    renderWithQueries(<Flows flowId={FLOW.id} />);

    const name = screen.getByRole("textbox", { name: "Name" });
    await user.clear(name);
    await user.type(name, "Payments");
    await user.click(screen.getByRole("button", { name: "Save flow" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Another flow is already called Payments.");
    expect(name).toHaveValue("Payments");
  });

  it("does not write over what someone else saved meanwhile", async () => {
    const user = userEvent.setup();
    load("owner");
    mockApi({});
    renderWithQueries(<Flows flowId={FLOW.id} />);
    const theirs = toFlow({ ...FLOW, name: "Bills", version: 4 });

    // Untouched, the form follows what is saved.
    act(() => state().receiveFlows([theirs]));
    expect(screen.getByRole("textbox", { name: "Name" })).toHaveValue("Bills");

    await user.type(screen.getByRole("textbox", { name: "Name" }), " of mine");
    act(() => state().receiveFlows([{ ...theirs, name: "Bills again", version: 5 }]));
    expect(screen.getByRole("textbox", { name: "Name" })).toHaveValue("Bills of mine");
    expect(screen.getByRole("alert")).toHaveTextContent("Someone else saved this flow while you were changing it.");
    expect(screen.getByRole("button", { name: "Save flow" })).toBeDisabled();

    await user.click(screen.getByRole("button", { name: "Drop my changes and show theirs" }));
    expect(screen.getByRole("textbox", { name: "Name" })).toHaveValue("Bills again");
    expect(screen.queryByRole("alert")).not.toBeInTheDocument();

    act(() => state().receiveFlows([]));
    expect(screen.getByRole("alert")).toHaveTextContent("This flow was removed.");
    expect(screen.getByRole("button", { name: "Save flow" })).toBeDisabled();
  });

  it("asks before it leaves changes behind", async () => {
    const user = userEvent.setup();
    load("owner");
    mockApi({});
    window.location.hash = `#/agents?view=flows&flow=${FLOW.id}`;
    renderWithQueries(<Flows flowId={FLOW.id} />);

    await user.type(stage("Check the bill").getByRole("textbox", { name: "Stage" }), " twice");
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    const asked = within(screen.getByRole("dialog", { name: "Leave without saving?" }));
    await user.click(asked.getByRole("button", { name: "Cancel" }));
    expect(window.location.hash).toBe(`#/agents?view=flows&flow=${FLOW.id}`);

    await user.click(screen.getByRole("button", { name: "Flows" }));
    await user.click(screen.getByRole("button", { name: "Leave" }));
    expect(window.location.hash).toBe("#/agents?view=flows");
  });
});
