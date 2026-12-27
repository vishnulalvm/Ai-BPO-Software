import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it } from "vitest";
import { toWorkspace } from "../api/adapt";
import type { Role } from "../lib/permissions";
import type { Schemas } from "../lib/api";
import { useStore } from "../store/useStore";
import { ASHA, mockApi, signInAs, type Call } from "../test/api";
import { renderWithQueries } from "../test/render";
import { AGENT, APPROVAL, FLOW, MAIL_AGENT, file, flowTask, replies } from "../test/replies";
import { showTab } from "../test/task";
import { HandoffModal } from "./HandoffModal";
import { TaskDetailDrawer } from "./TaskDetailDrawer";

const state = () => useStore.getState();
const AT = "2026-12-08T06:00:00Z";
/** What was asked of the server, without what the open task reads by itself. */
const changes = (calls: Call[]) => calls.filter((call) => call.method !== "GET");

const CHECK_STEP = { id: "s9", label: "Check the work", detail: null, state: "failed", at: null, doing: null, choices: null } as const;

/** A task in the flow whose last stage checks the work. `check`: how that stage stands. */
function checkedTask(at: number, check: Partial<Schemas["TaskStageOut"]>, more: Partial<Schemas["TaskOut"]> = {}) {
  const task = flowTask("a", at, more);
  task.stages[2] = { ...task.stages[2]!, checks: { backTo: 0, after: "again" }, ...check };
  return task;
}

/** Opens a task that goes through the flow, with the request that waits when `looks` is given. */
function open(role: Role, task: Schemas["TaskOut"], looks?: Partial<Schemas["ApprovalOut"]>) {
  const own = signInAs(role);
  const data = replies();
  data.agents = [AGENT, MAIL_AGENT];
  data.flows = [FLOW];
  data.tasks = [task];
  data.approvals = looks ? [{ ...APPROVAL, taskId: task.id, canSendBack: true, amountMinor: null, counterparty: null, ...looks }] : [];
  state().hydrate(own.company.id, toWorkspace(data, ASHA, own));
  mockApi({
    [`GET /tasks/${task.id}`]: { body: { ...task, events: [] } },
    "GET /approvals": { body: { items: data.approvals, nextCursor: null } },
  });
  state().openTask(task.id);
  renderWithQueries(
    <>
      <TaskDetailDrawer />
      <HandoffModal />
    </>,
  );
}

const overview = () => within(screen.getByRole("tabpanel", { name: "Overview" }));
const stages = () => within(overview().getByRole("list", { name: "Stages" })).getAllByRole("listitem");
const request = () => within(screen.getByRole("region", { name: "Approval request" }));

describe("an open task that goes through a flow", () => {
  it("shows its stages in place of the progress bar: who, how it stands, what it left", () => {
    open("owner", flowTask("a", 1));

    expect(overview().getByRole("heading", { name: "Supplier bills" })).toBeInTheDocument();
    expect(overview().getByText("Stage 2 of 3")).toBeInTheDocument();
    expect(overview().queryByRole("heading", { name: "Progress" })).not.toBeInTheDocument();
    const [checked, writes, books] = stages() as [HTMLElement, HTMLElement, HTMLElement];
    expect(checked).toHaveTextContent(/1\. Check the billDone.*Accounts agentWhat “Check the bill” left\./);
    expect(writes).toHaveAttribute("aria-current", "step");
    expect(writes).toHaveTextContent(/Working.*Mail agentWait for approvalMust leave: The email, as a draft\./);
    expect(books).toHaveTextContent(/Not begunAccounts agentMust leave: The bill in the sheet\./);
  });

  it("asks a person about what the stage left, and shows it there and not a second time", async () => {
    const user = userEvent.setup();
    const made = file("f1", "check.pdf", { made: true, agentId: AGENT.id });
    open("manager", flowTask("a", 0, { status: "waiting_approval", output: "The total is ₹500 too high.", files: [made] }), {});

    expect(request().getByText("Is “Check the bill” done right?")).toBeInTheDocument();
    expect(request().getByText("The total is ₹500 too high.")).toBeInTheDocument();
    expect(request().getByRole("button", { name: /^check\.pdf/ })).toBeInTheDocument();
    expect(overview().getAllByText("The total is ₹500 too high.")).toHaveLength(1);
    expect(overview().queryByRole("heading", { name: "Result" })).not.toBeInTheDocument();
    // This stage may have sent or posted something, after an approval of its own.
    expect(request().queryByText("Nothing is posted, paid or sent yet.")).not.toBeInTheDocument();
    expect(request().getByText("Approve, and “Write to the supplier” begins. Reject ends the task here.")).toBeInTheDocument();

    const next = flowTask("a", 1);
    const calls = mockApi({
      "POST /approvals/approval-1/decision": {
        body: { task: { ...next, events: [] }, approvals: [{ ...APPROVAL, taskId: "a", status: "approved", decidedAt: AT }] },
      },
    });
    await user.click(request().getByRole("button", { name: "Approve" }));
    await waitFor(() => expect(overview().getByText("Stage 2 of 3")).toBeInTheDocument());
    expect(changes(calls)[0]!.body).toEqual({ decision: "approved", comment: null });
  });

  it("sends the work back with what must change, to the stage a person picks", async () => {
    const user = userEvent.setup();
    const task = flowTask("a", 1, { status: "waiting_approval", output: "Dear Sharma Traders, …" });
    open("owner", task, {});
    const back = flowTask("a", 0, { status: "queued" });
    back.stages[0] = { ...back.stages[0]!, round: 2 };
    back.handoffs = [
      { id: "h1", fromAgentId: MAIL_AGENT.id, toAgentId: AGENT.id, at: AT, by: "person", note: "The freight is missing.", stage: 0 },
    ];
    const calls = mockApi({
      "POST /approvals/approval-1/decision": {
        body: { task: { ...back, events: [] }, approvals: [{ ...APPROVAL, taskId: "a", status: "sent_back", decidedAt: AT }] },
      },
    });

    await user.click(request().getByRole("button", { name: "Send back" }));
    // The agent works from the words, so there must be some.
    await user.click(request().getByRole("button", { name: "Send back to “Write to the supplier”" }));
    expect(request().getByRole("alert")).toHaveTextContent("Say what must change.");
    expect(changes(calls)).toHaveLength(0);

    await user.type(request().getByRole("textbox", { name: "What must change?" }), "The freight is missing.");
    const which = request().getByRole("combobox", { name: "Which stage does it again?" });
    expect(within(which).getAllByRole("option")).toHaveLength(2);
    await user.selectOptions(which, "1. Check the bill");
    await user.click(request().getByRole("button", { name: "Send back to “Check the bill”" }));

    await waitFor(() => expect(stages()[0]).toHaveTextContent(/In the queueRound 2.*“The freight is missing\.”/));
    expect(changes(calls)[0]!.body).toEqual({ decision: "sent_back", comment: "The freight is missing.", stage: 0 });
    expect(state().toasts.at(-1)?.message).toBe("Sent back: Bill a");
  });

  it("shows what a check found while it is corrected", () => {
    const task = checkedTask(0, { round: 1, sentBack: 1, wrong: "The amount is ₹1,18,000, not ₹11,800." });
    task.stages[0]!.round = 2;
    open("viewer", task);
    const [checks, , books] = stages() as [HTMLElement, HTMLElement, HTMLElement];
    expect(checks).toHaveTextContent(/Working.*Round 2/);
    expect(books).toHaveTextContent(/Sent it back, 1 of 3.*The amount is ₹1,18,000, not ₹11,800\./);
    expect(books).toHaveTextContent("Checks the work before it. What is wrong goes back to “Check the bill”.");
  });

  it("asks a person after the third correction: one more round, or go on anyway", async () => {
    const user = userEvent.setup();
    const wrong = "The amount is ₹1,18,000, not ₹11,800.";
    const stuck = checkedTask(
      2,
      { sentBack: 3, wrong },
      { status: "failed", stopped: "rounds", failure: `Still not right after 3 corrections. ${wrong}`, steps: [CHECK_STEP] },
    );
    open("manager", stuck);
    const panel = within(screen.getByRole("region", { name: "Why this task stopped" }));
    expect(panel.getByText("The agents could not get this right at “Check the work”")).toBeInTheDocument();
    expect(panel.getByText(/^One more round sends it back to “Check the bill”\./)).toBeInTheDocument();
    expect(panel.getByRole("button", { name: "Go on anyway" })).toBeInTheDocument();
    expect(panel.queryByRole("button", { name: "Retry" })).not.toBeInTheDocument();

    const calls = mockApi({
      "POST /tasks/a/actions": { body: { task: { ...checkedTask(0, { sentBack: 3, wrong }), events: [] }, approvals: [] } },
    });
    await user.type(panel.getByRole("textbox"), "It has two pages.");
    await user.click(panel.getByRole("button", { name: "One more round" }));
    await waitFor(() => expect(overview().getByText("Stage 1 of 3")).toBeInTheDocument());
    expect(changes(calls)[0]!.body).toMatchObject({ action: "retry", note: "It has two pages." });
  });

  it("lets only a manager and above pass work that its check found wrong", () => {
    open(
      "operator",
      checkedTask(2, { sentBack: 3, wrong: "Wrong." }, { status: "failed", stopped: "rounds", failure: "Wrong.", steps: [CHECK_STEP] }),
    );
    const panel = within(screen.getByRole("region", { name: "Why this task stopped" }));
    expect(panel.getByRole("button", { name: "One more round" })).toBeInTheDocument();
    expect(panel.queryByRole("button", { name: "Go on anyway" })).not.toBeInTheDocument();
    expect(panel.getByText(/A manager, an admin or the owner can let the task go on as it is\.$/)).toBeInTheDocument();
  });

  it("tells who decides to someone who may not", () => {
    open("manager", flowTask("a", 0, { status: "waiting_approval" }), { approver: "owner" });
    expect(request().getByText("The owner can approve this.")).toBeInTheDocument();
    expect(request().queryByRole("button", { name: "Send back" })).not.toBeInTheDocument();
  });

  it("shows the last stage's answer as the result, once, and begins again at the stage a person picks", async () => {
    const user = userEvent.setup();
    const done = flowTask("a", 3, { status: "completed", progress: 100, output: "What “Update the books” left." });
    open("owner", done);
    expect(overview().getByText("3 stages")).toBeInTheDocument();
    expect(overview().getAllByText("What “Update the books” left.")).toHaveLength(1);

    const calls = mockApi({ "POST /tasks/a/again": { body: { ...flowTask("a", 1, { status: "queued" }), events: [] } } });
    await user.click(overview().getByRole("button", { name: "Run again" }));
    const form = within(screen.getByRole("dialog", { name: "Run this task again" }));
    const choices = form.getAllByRole("radio");
    expect(choices.map((choice) => choice.textContent)).toEqual([
      "1. Check the billAccounts agent",
      "2. Write to the supplierMail agent",
      "3. Update the booksAccounts agent",
    ]);
    expect(choices[0]).toBeChecked();
    await user.click(choices[1]!);
    await user.type(form.getByRole("textbox"), "Write it in Hindi.");
    await user.click(form.getByRole("button", { name: "Run again" }));

    await waitFor(() => expect(changes(calls)).toHaveLength(1));
    expect(changes(calls)[0]!.body).toEqual({ note: "Write it in Hindi.", stage: 1 });
  });

  it("gives the stage to another agent, and tells its moves in the words of a flow", async () => {
    const user = userEvent.setup();
    const task = flowTask("a", 1, {
      handoffs: [{ id: "h1", fromAgentId: AGENT.id, toAgentId: MAIL_AGENT.id, at: AT, by: "flow", note: null, stage: 1 }],
    });
    open("owner", task);
    showTab("Steps");
    expect(screen.getByText("The flow went on with “Write to the supplier”")).toBeVisible();

    await user.click(screen.getByRole("button", { name: "Hand off" }));
    expect(screen.getByRole("dialog", { name: "Give “Write to the supplier” to another agent" })).toHaveTextContent(
      "does this stage of “Bill a” in place of Mail agent",
    );
  });
});
