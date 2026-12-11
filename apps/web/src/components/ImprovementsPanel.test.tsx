import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import type { Schemas } from "../lib/api";
import { useStore } from "../store/useStore";
import { mockApi, problem, signInAs } from "../test/api";
import { loadDemo } from "../test/workspace";
import { ImprovementsPanel } from "./ImprovementsPanel";

const BETTER = "Check every invoice against its purchase order. An invoice without an order number goes to Meera.";

const accounts = () => {
  const agent = useStore.getState().agents.find((a) => a.name === "Accounts Agent");
  if (!agent) throw new Error("The demo company needs its Accounts Agent");
  return agent;
};

const improvement = (id: string, title: string, more: Partial<Schemas["ImprovementOut"]> = {}): Schemas["ImprovementOut"] => ({
  id,
  kind: "product",
  status: "open",
  title,
  problem: "The task asks me to match payments, but I cannot reach the bank's statements.",
  suggestion: "Connect the bank, or have a person upload the statement with each task.",
  instructions: null,
  replaced: null,
  agentId: accounts().id,
  taskId: null,
  taskRef: null,
  createdAt: new Date(Date.now() - 5 * 60_000).toISOString(),
  comment: "",
  decidedBy: null,
  decidedAt: null,
  ...more,
});

const unclear = (more: Partial<Schemas["ImprovementOut"]> = {}) =>
  improvement("i1", "Invoices without an order number", { kind: "instructions", instructions: BETTER, ...more });

const list = (...items: Schemas["ImprovementOut"][]) => ({ body: { items } });
const lastToast = () => useStore.getState().toasts.at(-1)?.message;
const row = (title: string) => {
  const item = screen.getByText(title).closest("li");
  if (!item) throw new Error(`No row for ${title}`);
  return within(item);
};

beforeEach(loadDemo);

describe("ImprovementsPanel", () => {
  it("says what will show up when agents have reported nothing", async () => {
    signInAs("admin");
    mockApi({ "GET /improvements": list() });

    render(<ImprovementsPanel />);

    expect(await screen.findByText("No suggestions yet")).toBeInTheDocument();
    expect(screen.getByText(/When an agent keeps meeting the same obstacle/)).toBeInTheDocument();
  });

  it("shows what an agent reported, out of which work, and what accepting would do", async () => {
    const user = userEvent.setup();
    signInAs("admin");
    const task = useStore.getState().tasks[0];
    if (!task) throw new Error("The demo company needs a task");
    mockApi({
      "GET /improvements": list(unclear({ taskId: task.id, taskRef: "ACC-104" }), improvement("i2", "No way to read the bank statement")),
    });

    render(<ImprovementsPanel />);

    await screen.findByRole("list", { name: "Suggestions that wait" });
    const first = row("Invoices without an order number");
    expect(first.getByText("Agent's description")).toBeVisible();
    expect(first.getByRole("button", { name: "Open task ACC-104" }).parentElement).toHaveTextContent(
      "Accounts Agent while working on ACC-104, 5 min ago",
    );
    expect(first.getByText("Description now").nextElementSibling).toHaveTextContent(accounts().description);
    expect(first.getByText("Suggested description").nextElementSibling).toHaveTextContent(BETTER);
    expect(first.getByText(/Accepting puts the suggested description in place/)).toBeVisible();
    expect(first.getByRole("button", { name: "Accept “Invoices without an order number”" })).toHaveTextContent(
      "Accept and change description",
    );
    const second = row("No way to read the bank statement");
    expect(second.getByText("Accounts Agent in a chat, 5 min ago")).toBeVisible();
    expect(second.getByText(/Unless you reject it, the people who build Opsdesk can read this report/)).toBeVisible();
    expect(second.queryByText("Suggested description")).not.toBeInTheDocument();

    await user.click(first.getByRole("button", { name: "Open task ACC-104" }));
    expect(useStore.getState().drawerTaskId).toBe(task.id);
  });

  it("accepts new instructions for the agent as it was read", async () => {
    const user = userEvent.setup();
    signInAs("admin");
    const before = useStore.getState().reloads;
    const calls = mockApi({
      "GET /improvements": list(unclear()),
      "POST /improvements/i1/decision": { body: unclear({ status: "accepted" }) },
    });
    render(<ImprovementsPanel />);

    await user.type(await screen.findByLabelText("Comment (optional)"), "Good catch.");
    await user.click(screen.getByRole("button", { name: "Accept “Invoices without an order number”" }));

    expect(calls.find((c) => c.method === "POST")?.body).toEqual({
      accept: true,
      comment: "Good catch.",
      agentVersion: accounts().version,
    });
    expect(lastToast()).toBe("Suggestion accepted. Accounts Agent works by the new description from its next step on.");
    // The agent changed: the company is read again, and so is the list.
    expect(useStore.getState().reloads).toBe(before + 1);
    expect(calls.filter((c) => c.method === "GET" && c.path === "/improvements")).toHaveLength(2);
  });

  it("rejects a suggestion, and accepts one that changes nothing without naming a version", async () => {
    const user = userEvent.setup();
    signInAs("owner");
    const before = useStore.getState().reloads;
    const calls = mockApi({
      "GET /improvements": list(unclear(), improvement("i2", "No way to read the bank statement")),
      "POST /improvements/i1/decision": { body: unclear({ status: "rejected" }) },
      "POST /improvements/i2/decision": { body: improvement("i2", "No way to read the bank statement", { status: "accepted" }) },
    });
    render(<ImprovementsPanel />);

    await user.click(await screen.findByRole("button", { name: "Reject “Invoices without an order number”" }));
    expect(calls.find((c) => c.path === "/improvements/i1/decision")?.body).toEqual({ accept: false, comment: "" });
    expect(lastToast()).toBe("Suggestion rejected");

    await user.click(await screen.findByRole("button", { name: "Accept “No way to read the bank statement”" }));
    expect(calls.find((c) => c.path === "/improvements/i2/decision")?.body).toEqual({ accept: true, comment: "" });
    expect(lastToast()).toBe("Suggestion accepted");
    expect(useStore.getState().reloads).toBe(before);
  });

  it("says why when the agent changed since it was read, and reads everything again", async () => {
    const user = userEvent.setup();
    signInAs("admin");
    const before = useStore.getState().reloads;
    mockApi({
      "GET /improvements": list(unclear()),
      "POST /improvements/i1/decision": problem(409, "stale-version", "This agent was changed by someone else. Reload and try again."),
    });
    render(<ImprovementsPanel />);

    await user.click(await screen.findByRole("button", { name: "Accept “Invoices without an order number”" }));

    expect(lastToast()).toBe("This agent was changed by someone else. Reload and try again.");
    expect(useStore.getState().reloads).toBe(before + 1);
    expect(await screen.findByRole("button", { name: "Accept “Invoices without an order number”" })).toBeEnabled();
  });

  it("shows people who may not decide the suggestions without the buttons", async () => {
    signInAs("manager");
    mockApi({ "GET /improvements": list(unclear()) });

    render(<ImprovementsPanel />);

    expect(await screen.findByText("An admin or owner decides about these.")).toBeVisible();
    expect(screen.getByText("Invoices without an order number")).toBeVisible();
    expect(screen.queryByRole("button", { name: /Accept|Reject/ })).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Comment (optional)")).not.toBeInTheDocument();
  });

  it("lists what was decided, by whom, and what it changed", async () => {
    signInAs("admin");
    const at = new Date(Date.now() - 2 * 3_600_000).toISOString();
    mockApi({
      "GET /improvements": list(
        unclear({ status: "accepted", replaced: "Checks invoices.", decidedBy: "Asha Menon", decidedAt: at, comment: "Good catch." }),
        improvement("i2", "No way to read the bank statement", {
          status: "rejected",
          decidedBy: "Asha Menon",
          decidedAt: at,
          agentId: null,
        }),
      ),
    });

    render(<ImprovementsPanel />);

    await screen.findByRole("list", { name: "Decided suggestions" });
    expect(screen.getByText("Nothing waits. New suggestions from your agents show up here.")).toBeVisible();
    expect(
      row("Invoices without an order number").getByText(
        "Accepted by Asha Menon, 2 hr ago. Accounts Agent's description was changed. “Good catch.”",
      ),
    ).toBeVisible();
    expect(row("No way to read the bank statement").getByText("Rejected by Asha Menon, 2 hr ago.")).toBeVisible();
  });

  it("does not offer to change an agent that was removed", async () => {
    signInAs("admin");
    mockApi({ "GET /improvements": list(unclear({ agentId: null })) });

    render(<ImprovementsPanel />);

    expect(await screen.findByText(/^An agent that was removed in a chat/)).toBeVisible();
    expect(screen.getByText(/The agent was removed, so there is nothing to change. Reject the suggestion./)).toBeVisible();
    expect(screen.getByRole("button", { name: "Accept “Invoices without an order number”" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Reject “Invoices without an order number”" })).toBeEnabled();
  });

  it("reads the list again when an agent reports something", async () => {
    signInAs("admin");
    const calls = mockApi({ "GET /improvements": list() });
    render(<ImprovementsPanel />);
    await screen.findByText("No suggestions yet");

    act(() => useStore.getState().improvementChanged());

    await screen.findByText("No suggestions yet");
    expect(calls.filter((c) => c.path === "/improvements")).toHaveLength(2);
  });
});
