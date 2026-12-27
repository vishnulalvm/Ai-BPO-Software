import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { toApproval, toWorkspace } from "../api/adapt";
import { ApprovalActions } from "../components/ApprovalActions";
import { TaskDetailDrawer } from "../components/TaskDetailDrawer";
import type { Schemas } from "../lib/api";
import type { Role } from "../lib/permissions";
import { useStore } from "../store/useStore";
import { ASHA, mockApi, problem, signInAs } from "../test/api";
import { renderWithQueries } from "../test/render";
import { AGENT, APPROVAL, SETTINGS, TASK_DETAIL, replies } from "../test/replies";
import { Settings } from "./Settings";

const state = () => useStore.getState();
const AT = "2026-12-08T05:30:00Z";

function load(role: Role = "owner", approval: Schemas["ApprovalOut"] = APPROVAL) {
  const own = signInAs(role);
  const data = replies();
  data.approvals = [approval];
  state().hydrate(own.company.id, toWorkspace(data, ASHA, own));
}

beforeEach(() => {
  load();
  window.matchMedia = (query: string) => ({ matches: true, media: query }) as MediaQueryList;
  Element.prototype.scrollIntoView = () => undefined;
});

const VERA = { userId: "user-vera", name: "Vera Nair", approved: true, comment: "The bill matches the order.", decidedAt: AT };
const TWO: Schemas["ApprovalOut"] = {
  ...APPROVAL,
  reasons: ["The amount, ₹1,84,500.50, is above ₹50,000.", "Sharma Traders is new: nothing was paid or posted for them before."],
  approver: "admin",
  needed: 2,
  decisions: [VERA],
};

describe("an approval request in the drawer", () => {
  it("says why the agent stopped, who decides and how many have approved", async () => {
    load("admin", TWO);
    mockApi({ "GET /tasks/task-1": { body: TASK_DETAIL }, "GET /approvals": { body: { items: [TWO], nextCursor: null } } });
    state().openTask("task-1");

    renderWithQueries(<TaskDetailDrawer />);

    const request = await screen.findByRole("region", { name: "Approval request" });
    expect(within(request).getByText("Pay Sharma Traders")).toBeInTheDocument();
    expect(within(request).getByText("For Sharma Traders")).toBeInTheDocument();
    expect(within(request).getByText("The amount, ₹1,84,500.50, is above ₹50,000.")).toBeInTheDocument();
    expect(within(request).getByText("Sharma Traders is new: nothing was paid or posted for them before.")).toBeInTheDocument();
    expect(
      within(request).getByText(/An admin or the owner decides\. Two people must approve: 1 of 2 approvals so far\./),
    ).toBeInTheDocument();
    expect(within(request).getByText("Vera Nair").closest("li")).toHaveTextContent(/Vera Nair approved .*: “The bill matches the order\.”/);
    expect(within(request).getByRole("button", { name: "Approve" })).toBeInTheDocument();
  });

  it("does not show an old yes once the task is run again", async () => {
    const decided = { ...APPROVAL, status: "approved" as const, decidedAt: AT, decisions: [VERA], requestedAt: "2026-12-08T05:00:00Z" };
    const passed = { id: "h1", fromAgentId: AGENT.id, toAgentId: AGENT.id, by: "person" as const, note: null, stage: null };
    const show = (at: string) => {
      const task = { ...TASK_DETAIL, status: "running" as const, handoffs: [{ ...passed, at }] };
      const own = signInAs("owner");
      const data = replies();
      data.approvals = [decided];
      data.tasks = [task];
      state().hydrate(own.company.id, toWorkspace(data, ASHA, own));
      mockApi({ "GET /tasks/task-1": { body: task }, "GET /approvals": { body: { items: [decided], nextCursor: null } } });
      state().openTask("task-1");
      return renderWithQueries(<TaskDetailDrawer />);
    };

    // Approved in the round the task is in.
    const first = show("2026-12-08T04:00:00Z");
    expect(await screen.findByText(/by Vera Nair/)).toHaveTextContent("Approved by Vera Nair");
    first.unmount();

    // Run again after that.
    show("2026-12-08T09:00:00Z");
    await screen.findByRole("tab", { name: "Overview" });
    expect(screen.queryByText(/by Vera Nair/)).not.toBeInTheDocument();
  });
});

describe("approval buttons", () => {
  it("are replaced by who can approve when the request asks for a higher role", () => {
    load("manager", TWO);

    renderWithQueries(<ApprovalActions approval={toApproval(TWO)} />);

    expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Reject" })).not.toBeInTheDocument();
    expect(screen.getByText("An admin or the owner can approve this.")).toBeInTheDocument();
  });

  it("leave only Reject to the person who approved first", () => {
    load("owner");
    const mine = { ...TWO, decisions: [{ ...VERA, userId: ASHA.id, name: ASHA.name }] };

    renderWithQueries(<ApprovalActions approval={toApproval(mine)} />);

    expect(screen.getByText("You approved this. It needs a second person.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Reject" })).toBeInTheDocument();
  });
});

describe("a request to use a tool of an MCP server", () => {
  const CALL: Schemas["ApprovalOut"] = {
    ...APPROVAL,
    action: "Use “Close a ticket” on Ticket desk",
    amountMinor: null,
    counterparty: null,
    call: {
      server: "Ticket desk",
      title: "Close a ticket",
      values: [
        { name: "ticket", value: "TD-118" },
        { name: "message", value: "Paid today.\n**Thank you.**" },
      ],
    },
  };

  it("shows everything that would be sent, as it would be sent", async () => {
    load("owner", CALL);
    mockApi({ "GET /tasks/task-1": { body: TASK_DETAIL }, "GET /approvals": { body: { items: [], nextCursor: null } } });
    state().openTask(CALL.taskId);
    renderWithQueries(<TaskDetailDrawer />);

    const sent = within(await screen.findByRole("region", { name: "What it would send" }));
    expect(sent.getByText("What it would send to Ticket desk, with “Close a ticket”")).toBeInTheDocument();
    expect(sent.getAllByRole("term").map((term) => term.textContent)).toEqual(["ticket", "message"]);
    expect(sent.getAllByRole("definition").map((value) => value.textContent)).toEqual(["TD-118", "Paid today.\n**Thank you.**"]);
    expect(screen.getByRole("button", { name: "Approve" })).toBeInTheDocument();
  });

  it("is read before it is decided: a card offers to open it, not to approve it", async () => {
    const user = userEvent.setup();
    const read = vi.fn();
    load("owner", CALL);
    renderWithQueries(<ApprovalActions approval={toApproval(CALL)} onRead={read} />);

    expect(screen.queryByRole("button", { name: "Approve" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Read it and decide" }));
    expect(read).toHaveBeenCalledOnce();
  });
});

describe("approval rules in Settings", () => {
  it("says in one line what each rule asks for", () => {
    renderWithQueries(<Settings section="rules" />);

    expect(screen.getByText("Entries in the books, Payments above ₹50,000")).toBeInTheDocument();
    expect(screen.getByText("Emails that are sent")).toBeInTheDocument();
  });

  it("changes a rule in its dialog and sends only what changed", async () => {
    const user = userEvent.setup();
    const calls = mockApi({ "PATCH /settings": { body: { ...SETTINGS, version: 2 } } });
    renderWithQueries(<Settings section="rules" />);

    await user.click(screen.getByRole("button", { name: "Edit the rule “Payments above a limit”" }));
    const dialog = screen.getByRole("dialog", { name: "Edit approval rule" });
    const amount = within(dialog).getByLabelText(/^Only above this amount, in rupees/);
    expect(amount).toHaveValue(50_000);
    await user.clear(amount);
    await user.type(amount, "100000");
    await user.selectOptions(within(dialog).getByLabelText("Who decides"), "The owner");
    await user.click(within(dialog).getByLabelText(/^Two people must approve/));
    await user.click(within(dialog).getByRole("button", { name: "Save rule" }));

    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect((calls[0]!.body as Schemas["SettingsUpdate"]).approvalRules).toEqual([
      { id: "rule-1", thresholdMinor: 10_000_000, approver: "owner", approvalsNeeded: 2 },
    ]);
  });

  it("adds a rule with a list of names, and asks for a name before it saves", async () => {
    const user = userEvent.setup();
    const added: Schemas["ApprovalRuleOut"] = {
      id: "rule-3",
      key: "custom-1",
      label: "Emails outside our customers",
      detail: "",
      enabled: true,
      actions: ["email"],
      thresholdMinor: null,
      parties: "unlisted",
      partyNames: ["customer.example", "orders@partner.example"],
      approver: "manager",
      approvalsNeeded: 1,
    };
    const calls = mockApi({
      "POST /settings/approval-rules": {
        status: 201,
        body: { ...SETTINGS, approvalRules: [...SETTINGS.approvalRules, added], version: 2 },
      },
    });
    renderWithQueries(<Settings section="rules" />);

    await user.click(screen.getByRole("button", { name: "Add rule" }));
    const dialog = screen.getByRole("dialog", { name: "Add an approval rule" });
    await user.type(within(dialog).getByLabelText("Name"), "Emails outside our customers");
    await user.click(within(dialog).getByLabelText("Emails that are sent"));
    await user.selectOptions(within(dialog).getByLabelText("Who is on the other side"), "Anyone who is not on this list");
    await user.click(within(dialog).getByRole("button", { name: "Add rule" }));

    expect(within(dialog).getByRole("alert")).toHaveTextContent("Add at least one name to the list.");
    expect(calls).toHaveLength(0);

    await user.type(within(dialog).getByLabelText("Names on the list"), "customer.example\n\n  orders@partner.example  ");
    await user.click(within(dialog).getByRole("button", { name: "Add rule" }));

    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(calls[0]!.body).toMatchObject({
      version: 1,
      label: "Emails outside our customers",
      actions: ["email"],
      thresholdMinor: null,
      parties: "unlisted",
      partyNames: ["customer.example", "orders@partner.example"],
      approver: "manager",
      approvalsNeeded: 1,
    });
    expect(screen.getByText("Emails that are sent · for anyone but the 2 names on its list")).toBeInTheDocument();
  });

  it("keeps the dialog open with the server's reason when a rule is not saved", async () => {
    const user = userEvent.setup();
    mockApi({ "POST /settings/approval-rules": problem(422, "invalid", "A company can have 50 approval rules. Remove one first.") });
    renderWithQueries(<Settings section="rules" />);

    await user.click(screen.getByRole("button", { name: "Add rule" }));
    const dialog = screen.getByRole("dialog", { name: "Add an approval rule" });
    await user.type(within(dialog).getByLabelText("Name"), "One more");
    await user.click(within(dialog).getByRole("button", { name: "Add rule" }));

    expect(await within(dialog).findByRole("alert")).toHaveTextContent("A company can have 50 approval rules. Remove one first.");
    expect(within(dialog).getByLabelText("Name")).toHaveValue("One more");
  });

  it("removes a rule after asking", async () => {
    const user = userEvent.setup();
    const calls = mockApi({
      "DELETE /settings/approval-rules/rule-2": { body: { ...SETTINGS, approvalRules: [SETTINGS.approvalRules[0]!], version: 2 } },
    });
    renderWithQueries(<Settings section="rules" />);

    await user.click(screen.getByRole("button", { name: "Edit the rule “Emails to customers”" }));
    await user.click(within(screen.getByRole("dialog", { name: "Edit approval rule" })).getByRole("button", { name: "Remove rule" }));
    const asking = screen.getByRole("dialog", { name: "Remove the rule “Emails to customers”?" });
    await user.click(within(asking).getByRole("button", { name: "Remove rule" }));

    await waitFor(() => expect(screen.queryByText("Emails to customers")).not.toBeInTheDocument());
    expect(calls[0]!.query.get("version")).toBe("1");
  });

  it("offers no way to add or edit a rule below admin", () => {
    load("manager");

    renderWithQueries(<Settings section="rules" />);

    expect(screen.getByText("Payments above a limit")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Add rule" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Edit the rule/ })).not.toBeInTheDocument();
  });
});

const entry = (seq: number, more: Partial<Schemas["AuditEntryOut"]> = {}): Schemas["AuditEntryOut"] => ({
  id: `entry-${seq}`,
  seq,
  at: AT,
  actorKind: "user",
  actorId: "user-asha",
  actorName: "Asha Menon",
  actorEmail: "asha@northstar.example",
  action: "approval.decided",
  summary: "Asha Menon approved “Pay Sharma Traders”",
  outcome: "success",
  entityId: "approval-1",
  taskId: "task-1",
  agentId: null,
  ip: "203.0.113.7",
  userAgent: "Firefox on macOS",
  data: { decision: "approved", request: { action: "Pay Sharma Traders", amountMinor: 18_450_050 } },
  hash: "9f2c41aa",
  ...more,
});

/** What an agent did: no person, no address, no browser. */
const WAITING: Partial<Schemas["AuditEntryOut"]> = {
  actorKind: "agent",
  actorId: null,
  actorName: "Accounts Agent",
  actorEmail: null,
  action: "approval.requested",
  summary: "Accounts Agent asked for approval: Pay Sharma Traders",
  ip: null,
  userAgent: null,
  data: null,
};

describe("the audit log", () => {
  const routes = (more: Parameters<typeof mockApi>[0] = {}) =>
    mockApi({
      "GET /audit": ({ query }) =>
        query.get("cursor")
          ? {
              body: {
                items: [entry(1, { action: "task.created", summary: "Asha Menon added the task ACC-7842", data: null })],
                nextCursor: null,
              },
            }
          : query.get("action") === "agent"
            ? { body: { items: [], nextCursor: null } }
            : { body: { items: [entry(3), entry(2, WAITING)], nextCursor: "older" } },
      "GET /audit/actors": { body: [{ id: "user-asha", name: "Asha Menon" }] },
      ...more,
    });

  it("is not listed for people who may not read it", () => {
    load("manager");
    routes();

    renderWithQueries(<Settings section="audit" />);

    expect(screen.queryByRole("link", { name: "Audit log" })).not.toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Audit log" })).not.toBeInTheDocument();
  });

  it("lists who did what, opens an entry and loads older ones", async () => {
    const user = userEvent.setup();
    load("admin");
    const calls = routes();

    renderWithQueries(<Settings section="audit" />);

    const row = (await screen.findByText("Asha Menon approved “Pay Sharma Traders”")).closest("tr")!;
    expect(within(row).getByText("3")).toBeInTheDocument();
    expect(screen.getByText("Accounts Agent").closest("td")).toHaveTextContent("Agent");

    await user.click(within(row).getByRole("button", { name: /^Details of entry 3/ }));
    expect(screen.getByText("203.0.113.7")).toBeInTheDocument();
    expect(screen.getByText("Firefox on macOS")).toBeInTheDocument();
    expect(screen.getByText(/"decision": "approved"/)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Show older entries" }));
    expect(await screen.findByText("Asha Menon added the task ACC-7842")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Show older entries" })).not.toBeInTheDocument();
    expect(
      calls
        .filter((call) => call.path === "/audit")
        .at(-1)!
        .query.get("cursor"),
    ).toBe("older");
  });

  it("narrows by kind of action, person and day", async () => {
    const user = userEvent.setup();
    load("admin");
    const calls = routes();
    renderWithQueries(<Settings section="audit" />);
    await screen.findByText("Asha Menon approved “Pay Sharma Traders”");

    await user.selectOptions(screen.getByLabelText("Kind of action"), "Agents");

    expect(await screen.findByText("No entry matches these filters.")).toBeInTheDocument();
    await user.selectOptions(screen.getByLabelText("Person"), "Asha Menon");
    await user.type(screen.getByLabelText("To"), "2026-12-08");
    await waitFor(() => expect(calls.at(-1)!.query.get("to")).not.toBeNull());
    const last = calls.at(-1)!.query;
    expect(last.get("action")).toBe("agent");
    expect(last.get("actor")).toBe("user-asha");
    // The last day is included: the server is asked for everything before the next day starts.
    expect(new Date(last.get("to")!).getTime()).toBe(new Date("2026-12-09T00:00:00").getTime());

    await user.click(screen.getByRole("button", { name: "Clear filters" }));
    expect(await screen.findByText("Asha Menon approved “Pay Sharma Traders”")).toBeInTheDocument();
  });

  it("checks the log and says where it is broken", async () => {
    const user = userEvent.setup();
    load("owner");
    let brokenAt: number | null = null;
    routes({ "GET /audit/check": () => ({ body: { entries: brokenAt === null ? 3 : 1, brokenAt } }) });
    renderWithQueries(<Settings section="audit" />);

    await user.click(screen.getByRole("button", { name: "Check the log" }));
    expect(await screen.findByText(/^All 3\sentries are as they were written\.$/)).toBeInTheDocument();

    brokenAt = 2;
    await user.click(screen.getByRole("button", { name: "Check the log" }));
    expect(await screen.findByRole("alert")).toHaveTextContent(
      /Entry 2 does not fit the chain: it was changed, or an entry before it is missing\. The 1\sentry before it is intact\. Tell whoever runs your Opsdesk server\./,
    );
  });

  it("exports what the filters show as a file, and says so when it cannot", async () => {
    const user = userEvent.setup();
    load("admin");
    let refuse = false;
    const calls = routes({
      "GET /audit/export": () =>
        refuse
          ? problem(403, "forbidden", "Your role does not allow this.")
          : new Response("seq,at\n3,2026-12-08\n", { headers: { "Content-Type": "text/csv" } }),
    });
    const saved: string[] = [];
    URL.createObjectURL = vi.fn(() => "blob:audit");
    URL.revokeObjectURL = vi.fn();
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(function (this: HTMLAnchorElement) {
      saved.push(this.download);
    });
    renderWithQueries(<Settings section="audit" />);
    await screen.findByText("Asha Menon approved “Pay Sharma Traders”");
    await user.selectOptions(screen.getByLabelText("Person"), "Asha Menon");

    await user.click(screen.getByRole("button", { name: "Export CSV" }));

    await waitFor(() => expect(saved).toHaveLength(1));
    expect(saved[0]).toMatch(/^opsdesk-audit-\d{4}-\d{2}-\d{2}\.csv$/);
    const sent = calls.find((call) => call.path === "/audit/export")!.query;
    expect([sent.get("format"), sent.get("actor")]).toEqual(["csv", "user-asha"]);

    refuse = true;
    await user.click(screen.getByRole("button", { name: "Export JSON" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("The log was not exported. Your role does not allow this.");
    expect(saved).toHaveLength(1);
  });
});
