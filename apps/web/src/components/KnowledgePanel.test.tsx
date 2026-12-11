import { act, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";
import type { Schemas } from "../lib/api";
import { useStore } from "../store/useStore";
import { mockApi, problem, signInAs } from "../test/api";
import { loadDemo } from "../test/workspace";
import { KnowledgePanel } from "./KnowledgePanel";

const AT = "2026-12-10T06:00:00Z";

const note = (id: string, title: string, more: Partial<Schemas["NoteOut"]> = {}): Schemas["NoteOut"] => ({
  id,
  title,
  text: "Shree Packaging is paid within 30 days, never earlier.",
  status: "approved",
  agentId: null,
  createdBy: "Asha Menon",
  suggestedById: null,
  taskId: null,
  taskRef: null,
  createdAt: AT,
  updatedAt: AT,
  used: 0,
  lastUsedAt: null,
  ...more,
});

const list = (...items: Schemas["NoteOut"][]) => ({ body: { items, limit: 200 } });
const lastToast = () => useStore.getState().toasts.at(-1)?.message;
const row = (title: string) => {
  const item = screen.getByText(title).closest("li");
  if (!item) throw new Error(`No row for ${title}`);
  return within(item);
};
const accounts = () => {
  const agent = useStore.getState().agents.find((a) => a.name === "Accounts Agent");
  if (!agent) throw new Error("The demo company needs its Accounts Agent");
  return agent;
};

beforeEach(loadDemo);

describe("KnowledgePanel", () => {
  it("says what the notes are for when there are none, and offers to add one", async () => {
    signInAs("admin");
    mockApi({ "GET /knowledge": list() });

    render(<KnowledgePanel />);

    expect(await screen.findByText("No notes yet")).toBeInTheDocument();
    expect(screen.getByText(/Write down what agents should know for every task/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Add note" })).toBeEnabled();
    expect(screen.queryByText("Suggested by agents")).not.toBeInTheDocument();
  });

  it("lists the notes with who they are for, where they came from and how much they were used", async () => {
    signInAs("admin");
    const used = new Date(Date.now() - 5 * 60_000).toISOString();
    mockApi({
      "GET /knowledge": list(
        note("n1", "Paying Shree Packaging", { used: 12, lastUsedAt: used }),
        note("n2", "Rounding", { agentId: accounts().id, createdBy: null, suggestedById: accounts().id }),
      ),
    });

    render(<KnowledgePanel />);

    await screen.findByRole("list", { name: "Notes" });
    expect(
      row("Paying Shree Packaging").getByText("Every agent. Written by Asha Menon. Given to agents 12 times, last 5 min ago."),
    ).toBeVisible();
    expect(row("Rounding").getByText("Accounts Agent only. Suggested by Accounts Agent. Not given to an agent yet.")).toBeVisible();
    expect(screen.getByText("2 of 200")).toBeInTheDocument();
  });

  it("adds a note for one agent", async () => {
    const user = userEvent.setup();
    signInAs("admin");
    const calls = mockApi({ "GET /knowledge": list(), "POST /knowledge": { status: 201, body: note("n1", "Rounding") } });
    render(<KnowledgePanel />);

    await user.click(await screen.findByRole("button", { name: "Add note" }));
    const dialog = screen.getByRole("dialog", { name: "Add a note" });
    await user.click(within(dialog).getByRole("button", { name: "Add note" }));
    expect(within(dialog).getByRole("alert")).toHaveTextContent("Give the note a title.");
    await user.type(within(dialog).getByLabelText("Title"), "Rounding");
    await user.type(within(dialog).getByLabelText("Note"), "Round to whole rupees.");
    expect(within(dialog).getByText(/22 of 1500 characters/)).toBeInTheDocument();
    await user.selectOptions(within(dialog).getByLabelText("Given to"), "Accounts Agent only");
    await user.click(within(dialog).getByRole("button", { name: "Add note" }));

    expect(calls.find((c) => c.method === "POST")?.body).toEqual({
      title: "Rounding",
      text: "Round to whole rupees.",
      agentId: accounts().id,
    });
    expect(lastToast()).toBe("Note added. Agents are given it from their next step on.");
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
    expect(calls.filter((c) => c.method === "GET" && c.path === "/knowledge")).toHaveLength(2);
  });

  it("keeps the dialog and what was typed when the server refuses", async () => {
    const user = userEvent.setup();
    signInAs("admin");
    mockApi({
      "GET /knowledge": list(note("n1", "Rounding")),
      "PATCH /knowledge/n1": problem(404, "not-found", "This note does not exist."),
    });
    render(<KnowledgePanel />);

    await user.click(await screen.findByRole("button", { name: "Edit “Rounding”" }));
    const dialog = screen.getByRole("dialog", { name: "Edit note" });
    await user.clear(within(dialog).getByLabelText("Title"));
    await user.type(within(dialog).getByLabelText("Title"), "Rounding amounts");
    await user.click(within(dialog).getByRole("button", { name: "Save note" }));

    expect(await within(dialog).findByRole("alert")).toHaveTextContent("This note does not exist.");
    expect(within(dialog).getByLabelText("Title")).toHaveValue("Rounding amounts");
  });

  it("changes a note back to one for every agent, and removes one after confirmation", async () => {
    const user = userEvent.setup();
    signInAs("admin");
    const calls = mockApi({
      "GET /knowledge": list(note("n1", "Rounding", { agentId: accounts().id })),
      "PATCH /knowledge/n1": { body: note("n1", "Rounding") },
      "DELETE /knowledge/n1": { status: 204 },
    });
    render(<KnowledgePanel />);

    await user.click(await screen.findByRole("button", { name: "Edit “Rounding”" }));
    await user.selectOptions(screen.getByLabelText("Given to"), "Every agent");
    await user.click(screen.getByRole("button", { name: "Save note" }));

    expect(calls.find((c) => c.method === "PATCH")?.body).toMatchObject({ agentId: null });
    expect(lastToast()).toBe("Note saved");

    await user.click(await screen.findByRole("button", { name: "Edit “Rounding”" }));
    await user.click(screen.getByRole("button", { name: "Remove note" }));
    const confirm = screen.getByRole("dialog", { name: "Remove the note “Rounding”?" });
    expect(calls.some((c) => c.method === "DELETE")).toBe(false);
    await user.click(within(confirm).getByRole("button", { name: "Remove note" }));

    expect(calls.some((c) => c.method === "DELETE" && c.path === "/knowledge/n1")).toBe(true);
    expect(lastToast()).toBe("Note removed");
  });

  it("shows what agents suggested, and approves or rejects it", async () => {
    const user = userEvent.setup();
    signInAs("admin");
    const suggested = (id: string, title: string, taskRef: string | null) =>
      note(id, title, { status: "suggested", createdBy: null, suggestedById: accounts().id, taskRef, taskId: taskRef && "task-1" });
    const calls = mockApi({
      "GET /knowledge": list(
        suggested("s1", "Who approves payments", "ACC-7842"),
        suggested("s2", "Office hours", null),
        note("n1", "Rounding"),
      ),
      "POST /knowledge/s1/decision": { body: note("s1", "Who approves payments") },
      "POST /knowledge/s2/decision": { body: null },
    });
    render(<KnowledgePanel />);

    const waiting = await screen.findByRole("list", { name: "Suggested notes" });
    expect(within(waiting).getAllByRole("listitem")).toHaveLength(2);
    expect(screen.getByText(/No agent is given one until you approve it/)).toBeInTheDocument();
    expect(row("Who approves payments").getByText(/^Accounts Agent while working on ACC-7842, .*For every agent\.$/)).toBeVisible();
    expect(row("Office hours").getByText(/^Accounts Agent in a chat, /)).toBeVisible();
    // A suggestion is not one of the notes agents are given.
    expect(screen.getByText("1 of 200")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Approve “Who approves payments”" }));
    expect(calls.find((c) => c.path === "/knowledge/s1/decision")?.body).toEqual({ approve: true });
    expect(lastToast()).toBe("Note approved. Agents are given it from their next step on.");

    await user.click(await screen.findByRole("button", { name: "Reject “Office hours”" }));
    expect(calls.find((c) => c.path === "/knowledge/s2/decision")?.body).toEqual({ approve: false });
    expect(lastToast()).toBe("Suggestion rejected");
  });

  it("says why a suggestion could not be approved, and reads the list again", async () => {
    const user = userEvent.setup();
    signInAs("admin");
    const calls = mockApi({
      "GET /knowledge": list(note("s1", "Office hours", { status: "suggested", createdBy: null })),
      "POST /knowledge/s1/decision": problem(409, "conflict", "This note is already approved."),
    });
    render(<KnowledgePanel />);

    await user.click(await screen.findByRole("button", { name: "Approve “Office hours”" }));

    await expect.poll(lastToast).toBe("This note is already approved.");
    expect(calls.filter((c) => c.method === "GET" && c.path === "/knowledge")).toHaveLength(2);
  });

  it("is read only for people who may not change what agents know", async () => {
    signInAs("manager");
    mockApi({
      "GET /knowledge": list(note("s1", "Office hours", { status: "suggested", createdBy: null }), note("n1", "Rounding")),
    });

    render(<KnowledgePanel />);

    await screen.findByRole("list", { name: "Notes" });
    expect(screen.getByText(/No agent is given one until an admin approves it/)).toBeInTheDocument();
    for (const name of ["Add note", "Approve “Office hours”", "Reject “Office hours”", "Edit “Rounding”"]) {
      expect(screen.queryByRole("button", { name })).not.toBeInTheDocument();
    }
  });

  it("stops adding when the company has as many notes as it may", async () => {
    signInAs("admin");
    mockApi({ "GET /knowledge": { body: { items: [note("n1", "Rounding"), note("s1", "Hours", { status: "suggested" })], limit: 1 } } });

    render(<KnowledgePanel />);

    expect(await screen.findByText("1 of 1. Remove one before you add another.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Add note" })).toBeDisabled();
    expect(screen.getByRole("button", { name: "Approve “Hours”" })).toBeDisabled();
  });

  it("reads the list again when the notes changed elsewhere, and offers to try again when it cannot be read", async () => {
    const user = userEvent.setup();
    signInAs("admin");
    let failing = true;
    const calls = mockApi({
      "GET /knowledge": () => (failing ? problem(500, "server", "Opsdesk could not answer.") : list(note("n1", "Rounding"))),
    });
    render(<KnowledgePanel />);

    expect(await screen.findByRole("alert")).toHaveTextContent("We couldn't load the notes. Opsdesk could not answer.");
    failing = false;
    await user.click(screen.getByRole("button", { name: "Try again" }));
    await screen.findByText("Rounding");
    const reads = () => calls.filter((c) => c.path === "/knowledge").length;
    const before = reads();

    act(() => useStore.getState().knowledgeChanged());

    await expect.poll(reads).toBe(before + 1);
  });
});
