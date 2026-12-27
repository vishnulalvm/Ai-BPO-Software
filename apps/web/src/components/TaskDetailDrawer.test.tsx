import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import { toWorkspace } from "../api/adapt";
import type { Schemas } from "../lib/api";
import type { Role } from "../lib/permissions";
import { useStore } from "../store/useStore";
import { ASHA, mockApi, signInAs } from "../test/api";
import { renderWithQueries } from "../test/render";
import { AGENT, GMAIL, TASK, TASK_DETAIL, file, replies } from "../test/replies";
import { showTab } from "../test/task";
import { TaskDetailDrawer } from "./TaskDetailDrawer";

const state = () => useStore.getState();

/** Opens the demo task, changed as the test needs it, as someone of this role sees it. */
function open(role: Role, task: Partial<Schemas["TaskOut"]> = {}, change: (data: ReturnType<typeof replies>) => void = () => undefined) {
  const own = signInAs(role);
  const data = replies();
  data.tasks = [{ ...TASK, ...task }];
  change(data);
  state().hydrate(own.company.id, toWorkspace(data, ASHA, own));
  const calls = mockApi({
    "GET /tasks/task-1": { body: { ...TASK_DETAIL, ...task } },
    // The requests of an opened task are read with its log. The one that waits is in the store already.
    "GET /approvals": { body: { items: [], nextCursor: null } },
  });
  state().openTask(TASK.id);
  renderWithQueries(<TaskDetailDrawer />);
  return calls;
}

const drawer = () => within(screen.getByRole("dialog", { name: `Task ${TASK.ref}: ${TASK.title}` }));
const tabs = () => screen.getAllByRole("tab").map((tab) => tab.textContent);

describe("an open task", () => {
  it("starts with what the person wants first: the request to approve, then the result, and keeps the rest in tabs", async () => {
    open("owner", { output: "Pay it on Friday.", fields: [{ label: "Amount to pay", value: "₹1,84,500.50", mono: true, emphasis: true }] });

    expect(tabs()).toEqual(["Overview", "Steps", "Files", "Activity", "Chat"]);
    expect(screen.getByRole("tab", { name: "Overview" })).toHaveAttribute("aria-selected", "true");
    const overview = within(screen.getByRole("tabpanel", { name: "Overview" }));
    const order = overview.getAllByRole("heading").map((heading) => heading.textContent);
    expect(overview.getByRole("region", { name: "Approval request" })).toBeInTheDocument();
    expect(order).toEqual(["Progress", "Result", "What the agent noted", "Request", "Apps this agent uses"]);
    expect(overview.getByText("Pay it on Friday.")).toBeInTheDocument();
    expect(overview.getByText("Bill ST/24/118 is due on Friday.")).toBeInTheDocument();

    // The steps and the log are a tab away, and one tab is read at a time.
    expect(drawer().queryByText("Read the bill")).not.toBeVisible();
    showTab("Steps");
    expect(drawer().getByText("Read the bill")).toBeVisible();
    // The request still waits, and the tab that holds it says so while another one is read.
    expect(screen.getByRole("tab", { name: "Overview, waits for a decision" })).toHaveAttribute("aria-selected", "false");
    expect(screen.queryByRole("tabpanel", { name: /^Overview/ })).not.toBeInTheDocument();
    showTab("Activity");
    expect(await drawer().findByText("Approval requested")).toBeVisible();
  });

  it("shows the files agents created with the result, and all files under Files", () => {
    const given = file("f1", "bill.pdf");
    const created = file("f2", "dues.xlsx", { kind: "sheet", pages: 1, made: true, agentId: AGENT.id });
    open("owner", { status: "completed", progress: 100, output: "The list is attached.", files: [given, created] });

    const overview = within(screen.getByRole("tabpanel", { name: "Overview" }));
    const card = overview.getByRole("button", { name: /^dues\.xlsx/ });
    // Above the words, right under "Result".
    expect(card.compareDocumentPosition(overview.getByText("The list is attached."))).toBe(Node.DOCUMENT_POSITION_FOLLOWING);
    expect(overview.queryByRole("button", { name: /^bill\.pdf/ })).not.toBeInTheDocument();
    // With the result it is there to read, not to take away.
    expect(overview.queryByRole("button", { name: "Remove dues.xlsx" })).not.toBeInTheDocument();

    showTab("Files");
    const files = within(screen.getByRole("tabpanel", { name: /^Files/ }));
    expect(files.getByRole("button", { name: /^bill\.pdf/ })).toBeInTheDocument();
    expect(files.getByRole("button", { name: /^dues\.xlsx/ })).toBeInTheDocument();
  });

  it("moves between the tabs with the arrow keys", async () => {
    const user = userEvent.setup();
    open("owner");

    screen.getByRole("tab", { name: "Overview" }).focus();
    await user.keyboard("{ArrowRight}");
    expect(screen.getByRole("tab", { name: "Steps" })).toHaveFocus();
    expect(screen.getByRole("tabpanel", { name: "Steps" })).toBeInTheDocument();
    await user.keyboard("{ArrowLeft}{ArrowLeft}");
    expect(screen.getByRole("tab", { name: "Chat" })).toHaveAttribute("aria-selected", "true");
  });

  it("folds a long result and a long list of notes, and opens them when asked", async () => {
    const user = userEvent.setup();
    const lines = Array.from({ length: 30 }, (_, n) => `Line ${n + 1} of the briefing.`).join("\n");
    const fields = Array.from({ length: 9 }, (_, n) => ({ label: `Note ${n + 1}`, value: `${n + 1}`, mono: false, emphasis: false }));
    open("owner", { status: "completed", progress: 100, output: lines, fields });

    // Over, so there is no bar to watch.
    expect(drawer().queryByRole("heading", { name: "Progress" })).not.toBeInTheDocument();
    expect(drawer().getByText("Note 6")).toBeInTheDocument();
    expect(drawer().queryByText("Note 7")).not.toBeInTheDocument();
    await user.click(drawer().getByRole("button", { name: "Show all 9" }));
    expect(drawer().getByText("Note 9")).toBeInTheDocument();

    const more = drawer().getByRole("button", { name: "Show all of it" });
    expect(more).toHaveAttribute("aria-expanded", "false");
    await user.click(more);
    expect(drawer().getByRole("button", { name: "Show less" })).toHaveAttribute("aria-expanded", "true");
  });

  it("offers no action while the task waits for a decision: the decision is in the request itself", () => {
    open("owner");

    expect(screen.queryByRole("contentinfo")).not.toBeInTheDocument();
    expect(drawer().getByRole("button", { name: "Approve" })).toBeInTheDocument();
  });

  it.each([
    ["running", ["Pause task", "Hand off", "Cancel task"]],
    ["paused", ["Resume task", "Hand off", "Cancel task"]],
    ["failed", ["Retry", "Hand off", "Cancel task"]],
    ["completed", ["Hand off"]],
  ] as const)("offers only what can be done with a %s task", (status, expected) => {
    open("owner", { status }, (data) => {
      data.approvals = [];
    });

    expect(
      within(screen.getByRole("contentinfo"))
        .getAllByRole("button")
        .map((button) => button.textContent),
    ).toEqual(expected);
  });
});

describe("a task that stopped", () => {
  const steps = (last: Partial<Schemas["TaskOut"]["steps"][number]>) => [
    TASK.steps[0]!,
    { ...TASK.steps[1]!, label: "Enter the bill", ...last },
  ];
  const STOPPED: Partial<Schemas["TaskOut"]> = {
    status: "failed",
    stopped: "missing",
    failure: "The bill is not attached.",
    steps: steps({ state: "failed", detail: "The bill is not attached." }),
  };
  const why = () => within(screen.getByRole("region", { name: "Why this task stopped" }));
  const buttons = () =>
    why()
      .queryAllByRole("button")
      .map((button) => button.textContent);
  /** Presses a button of the panel, and gives what the server was sent. */
  async function press(name: string, note?: string) {
    const user = userEvent.setup();
    const calls = mockApi({ "POST /tasks/task-1/actions": { body: { task: { ...TASK_DETAIL, status: "running" }, approvals: [] } } });
    if (note) await user.type(why().getByLabelText(/^Note for the agent/), note);
    await user.click(why().getByRole("button", { name }));
    await waitFor(() => expect(calls.find((call) => call.method === "POST")).toBeDefined());
    return calls.find((call) => call.method === "POST")!.body;
  }

  it("says what is missing and at which step, and tries again with what the person adds", async () => {
    open("operator", STOPPED);

    expect(why().getByText("This task needs you at “Enter the bill”")).toBeInTheDocument();
    expect(why().getByText("The bill is not attached.")).toBeInTheDocument();
    expect(buttons()).toEqual(["Retry", "Go on without it"]);
    expect(await press("Retry", "It is in the shared folder.")).toEqual({ action: "retry", note: "It is in the shared folder." });
  });

  it("goes on without the step when a person says so", async () => {
    open("operator", STOPPED);

    expect(await press("Go on without it")).toEqual({ action: "skip" });
  });

  it("asks for the answer the agent could not give, because the next step depends on it", async () => {
    open("operator", { ...STOPPED, steps: steps({ state: "failed", label: "Above the limit?", choices: ["Yes", "No"] }) });

    expect(buttons()).toEqual(["Retry", "Go on with “Yes”", "Go on with “No”"]);
    expect(await press("Go on with “No”", "Tax is not counted.")).toEqual({ action: "skip", answer: "No", note: "Tax is not counted." });
  });

  it("leaves work that agents could not get right to someone who may approve", () => {
    const wornOut = { ...STOPPED, stopped: "rounds" as const, failure: "The amounts are still wrong." };
    open("operator", wornOut);
    expect(why().getByText("The agents could not get this right at “Enter the bill”")).toBeInTheDocument();
    expect(buttons()).toEqual(["Retry"]);
    expect(why().getByText("A manager, an admin or the owner can let the task go on as it is.")).toBeInTheDocument();
  });

  it("offers a manager to let it pass", () => {
    open("manager", { ...STOPPED, stopped: "rounds" });
    expect(buttons()).toEqual(["Retry", "Go on without it"]);
  });

  it("tells an error apart from something that is missing, and gives a viewer only the reason", () => {
    open("viewer", { ...STOPPED, stopped: null, failure: "Claude is busy." });
    expect(why().getByText("This task stopped at “Enter the bill”")).toBeInTheDocument();
    expect(why().getByText("Claude is busy.")).toBeInTheDocument();
    expect(buttons()).toEqual([]);
  });

  it("says before the result which steps were left out, and by whom", () => {
    const detail = "Left out by Vikram: “We have it on paper.”";
    open("owner", { status: "completed", progress: 100, output: "Paid.", steps: steps({ state: "skipped", detail }) });

    const overview = within(screen.getByRole("tabpanel", { name: "Overview" }));
    expect(overview.getByText("One step was left out")).toBeInTheDocument();
    expect(overview.getByText(/Left out by Vikram/)).toHaveTextContent(`Enter the bill: ${detail}`);
  });

  it("shows what the agent is doing while it works", () => {
    open("owner", { status: "running", steps: steps({ state: "current", doing: "Reading “bill.pdf”" }) });

    expect(within(screen.getByRole("tabpanel", { name: "Overview" })).getByText("Reading “bill.pdf”")).toBeInTheDocument();
  });
});

describe("the result of a task", () => {
  const DONE: Partial<Schemas["TaskOut"]> = {
    status: "completed",
    progress: 100,
    output: "Pay ₹1,84,500.50 on Friday.",
    fields: [{ label: "Vendor", value: "Sharma Traders", mono: false, emphasis: false }],
  };
  const result = () => within(screen.getByRole("heading", { name: "Result" }).closest("section")!);
  const noRequest = (data: ReturnType<typeof replies>) => {
    data.approvals = [];
  };

  it("is copied with what the agent noted", async () => {
    const user = userEvent.setup();
    const writeText = vi.fn().mockResolvedValue(undefined);
    vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } });
    open("owner", DONE, noRequest);

    await user.click(result().getByRole("button", { name: "Copy" }));

    expect(writeText).toHaveBeenCalledWith("Pay ₹1,84,500.50 on Friday.\n\nVendor: Sharma Traders");
    expect(state().toasts.at(-1)!.message).toBe("Result copied");
  });

  it("opens the chat about the task, ready to write in", async () => {
    const user = userEvent.setup();
    open("owner", DONE, noRequest);

    await user.click(result().getByRole("button", { name: "Chat about it" }));

    expect(screen.getByRole("tab", { name: "Chat" })).toHaveAttribute("aria-selected", "true");
    const chat = within(screen.getByRole("tabpanel", { name: "Chat" }));
    await waitFor(() => expect(chat.getByRole("textbox")).toHaveFocus());
    // What is written there is about this task, unless the person unticks it.
    expect(chat.getByRole("checkbox", { name: `Ask about ${TASK.ref}: ${TASK.title}` })).toBeChecked();
  });

  it("is asked for again with what should be different", async () => {
    const user = userEvent.setup();
    open("owner", DONE, noRequest);
    const calls = mockApi({ "POST /tasks/task-1/again": { body: { ...TASK_DETAIL, ...DONE, status: "queued", progress: 0 } } });

    await user.click(result().getByRole("button", { name: "Run again" }));
    const dialog = within(screen.getByRole("dialog", { name: "Run this task again" }));
    // One agent worked on it: there is nobody to choose.
    expect(dialog.queryByRole("radiogroup")).not.toBeInTheDocument();
    expect(dialog.getByLabelText(/^What should be different\?/)).toHaveFocus();
    await user.keyboard("The due date is wrong.");
    await user.click(dialog.getByRole("button", { name: "Run again" }));

    await waitFor(() => expect(state().toasts.at(-1)!.message).toBe(`${AGENT.name} is doing it again`));
    const sent = calls.find((call) => call.method === "POST")!;
    expect(sent.body).toEqual({ note: "The due date is wrong.", agentId: null });
    expect(screen.queryByRole("dialog", { name: "Run this task again" })).not.toBeInTheDocument();
    expect(state().tasks[0]!.status).toBe("queued");
    // In the queue again: nothing to ask for until it has finished.
    expect(result().queryByRole("button", { name: "Run again" })).not.toBeInTheDocument();
  });

  it("can be asked of the agent that had the task first", async () => {
    const user = userEvent.setup();
    const first = { ...AGENT, id: "agent-bills", name: "Vendor bills agent" };
    const passed = {
      id: "h1",
      fromAgentId: first.id,
      toAgentId: AGENT.id,
      at: TASK.updatedAt,
      by: "agent",
      note: null,
      stage: null,
    } as const;
    open("owner", { ...DONE, handoffs: [passed] }, (data) => {
      noRequest(data);
      data.agents = [AGENT, first];
    });
    const calls = mockApi({
      "POST /tasks/task-1/again": { body: { ...TASK_DETAIL, ...DONE, agentId: first.id, status: "queued", progress: 0 } },
    });

    await user.click(result().getByRole("button", { name: "Run again" }));
    const dialog = within(screen.getByRole("dialog", { name: "Run this task again" }));
    const choices = within(dialog.getByRole("radiogroup", { name: "Who does it again" })).getAllByRole("radio");
    expect(choices.map((one) => [one.textContent, one.getAttribute("aria-checked")])).toEqual([
      [`${AGENT.name}Wrote this result`, "true"],
      ["Vendor bills agentWorked on it before", "false"],
    ]);
    await user.click(choices[1]!);
    await user.click(dialog.getByRole("button", { name: "Run again" }));

    await waitFor(() => expect(state().toasts.at(-1)!.message).toBe("Vendor bills agent is doing it again"));
    expect(calls.find((call) => call.method === "POST")!.body).toEqual({ note: null, agentId: "agent-bills" });
  });

  it("is not asked for again while the task runs, nor by someone who may not manage tasks", () => {
    open("owner", { ...DONE, status: "running" }, noRequest);
    expect(result().queryByRole("button", { name: "Run again" })).not.toBeInTheDocument();
    expect(result().getByRole("button", { name: "Copy" })).toBeInTheDocument();
  });

  it("offers a viewer the copy only", () => {
    open("viewer", DONE, noRequest);

    expect(
      result()
        .getAllByRole("button")
        .map((button) => button.textContent),
    ).toEqual(["Copy"]);
  });

  it("can be asked for again when the task ended with nothing written", () => {
    open("owner", { status: "rejected", output: null, fields: [] }, noRequest);

    expect(
      result()
        .getAllByRole("button")
        .map((button) => button.textContent),
    ).toEqual(["Run again"]);
  });
});

describe("the apps a task's agent uses", () => {
  const withApps = (data: ReturnType<typeof replies>) => {
    data.agents = [{ ...AGENT, tools: ["int-tally", "int-gmail"] }];
  };
  const app = (name: string) => within(screen.getByText(name, { selector: "p" }).closest("li")!);

  it("says which are connected and starts the sign-in for one that is not", async () => {
    const user = userEvent.setup();
    const assign = vi.fn();
    vi.stubGlobal("location", { ...window.location, hash: window.location.hash, assign });
    const calls = open("owner", {}, withApps);
    calls.length = 0;
    mockApi({ "POST /integrations/int-gmail/connect": { body: { url: "https://accounts.google.test/consent?state=sealed" } } });

    expect(drawer().getByText("2 not connected")).toBeInTheDocument();
    expect(app("Gmail").getByText("Not connected")).toBeInTheDocument();
    // Tally comes with the office computer: it is set up under Settings, not by signing in.
    expect(app("Tally").getByText("Connects through the office computer. Pair one first.")).toBeInTheDocument();
    expect(app("Tally").getByRole("button", { name: "Set up Tally in Settings" })).toBeInTheDocument();

    await user.click(app("Gmail").getByRole("button", { name: "Connect Gmail" }));

    await waitFor(() => expect(assign).toHaveBeenCalledWith("https://accounts.google.test/consent?state=sealed"));
  });

  it("says why an app cannot be connected here, and offers no button that would do nothing", () => {
    const setup = "Opsdesk is not registered with Google on this server yet, so Gmail cannot be connected.";
    open("owner", {}, (data) => {
      withApps(data);
      data.integrations = data.integrations.map((one) => (one.id === GMAIL.id ? { ...GMAIL, connectable: false, setup } : one));
    });

    expect(app("Gmail").getByText(setup)).toBeInTheDocument();
    expect(app("Gmail").queryByRole("button")).not.toBeInTheDocument();
  });

  it("tells someone who may not connect apps whom to ask", () => {
    open("operator", {}, withApps);

    expect(app("Gmail").getByText("Ask an admin or an owner to connect it.")).toBeInTheDocument();
    expect(app("Gmail").queryByRole("button")).not.toBeInTheDocument();
  });

  it("says so when the agent uses no app", () => {
    open("owner", {}, (data) => {
      data.agents = [{ ...AGENT, tools: [] }];
    });

    expect(drawer().getByText(`None. ${AGENT.name} works from the task and its files only.`)).toBeInTheDocument();
  });
});

describe("files dropped on a task", () => {
  it("are attached, and the Files tab opens to show them", async () => {
    const own = signInAs("owner");
    state().hydrate(own.company.id, toWorkspace(replies(), ASHA, own));
    const stored = file("f1", "po.pdf", { size: 2048, pages: 1 });
    const calls = mockApi({
      "GET /tasks/task-1": { body: TASK_DETAIL },
      "POST /files": {
        status: 201,
        body: {
          file: { ...stored, status: "uploading", kind: null, pages: null },
          upload: { url: "http://localhost/api/v1/storage/token-f1", headers: { "Content-Type": "application/pdf" } },
        },
      },
      "POST /files/f1/complete": { body: stored },
      "POST /tasks/task-1/files": { body: { ...TASK_DETAIL, files: [stored] } },
    });
    state().openTask(TASK.id);
    renderWithQueries(<TaskDetailDrawer />);
    const dropped = new File([new Uint8Array(2048)], "po.pdf", { type: "application/pdf" });
    const carried = { dataTransfer: { files: [dropped], types: ["Files"] } };

    const task = screen.getByRole("dialog", { name: `Task ${TASK.ref}: ${TASK.title}` });
    fireEvent.dragEnter(task, carried);
    expect(within(task).getByText("Drop the files to attach them to this task")).toBeInTheDocument();
    fireEvent.drop(task, carried);

    expect(screen.getByRole("tab", { name: /^Files/ })).toHaveAttribute("aria-selected", "true");
    expect(await within(task).findByRole("button", { name: /po\.pdf.*1\spage, 2 KB/ })).toBeInTheDocument();
    expect(calls.find((call) => call.path === "/tasks/task-1/files")!.body).toEqual({ fileIds: ["f1"] });
    expect(screen.getByRole("tab", { name: "Files 1" })).toBeInTheDocument();
  });

  it("are not taken by a task that is over", () => {
    open("owner", { status: "completed" });
    const task = screen.getByRole("dialog", { name: `Task ${TASK.ref}: ${TASK.title}` });

    fireEvent.dragEnter(task, { dataTransfer: { files: [], types: ["Files"] } });

    expect(within(task).queryByText("Drop the files to attach them to this task")).not.toBeInTheDocument();
  });
});
