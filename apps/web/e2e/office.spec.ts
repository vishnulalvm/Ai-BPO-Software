import { spawn, execFile, type ChildProcess } from "node:child_process";
import { randomUUID } from "node:crypto";
import { mkdirSync, mkdtempSync, rmSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";
import { expect, test, type APIRequestContext } from "@playwright/test";
import { API_URL, TALLY_URL } from "./env";
import { invoice } from "./files";
import { showTab, shown } from "./task";

/** How long the connector and the worker may take: the folder is looked into every second, a step takes one. */
const RUN = { timeout: 45_000 };
const api = (path: string) => `${API_URL}/api/v1${path}`;
const CONNECTOR = fileURLToPath(new URL("../../connector", import.meta.url));

// The office computer of the test: the real Opsdesk Connector, with a folder of its own for its settings
// and a folder that it shares.
const home = mkdtempSync(join(tmpdir(), "opsdesk-e2e-office-"));
const shared = join(home, "Invoices");
const env = { ...process.env, OPSDESK_CONNECTOR_HOME: join(home, "connector"), OPSDESK_CONNECTOR_SCAN_SECONDS: "1" };
const run = promisify(execFile);
/** Types a command of the connector, as the person at the office computer would. Gives what it said. */
const connector = async (...words: string[]) =>
  (await run("uv", ["run", "python", "-m", "opsdesk_connector", ...words], { cwd: CONNECTOR, env })).stdout.trim();

async function asCompany(request: APIRequestContext) {
  const me = await (await request.get(api("/me"))).json();
  return { "X-Company-ID": me.memberships[0].company.id as string };
}

interface Voucher {
  type: string;
  number: string;
  party: string;
  reference: string;
  narration: string;
  lines: [string, string][];
}
const vouchers = async (request: APIRequestContext, reference: string) =>
  ((await (await request.get(`${TALLY_URL}/e2e/vouchers`)).json()) as Voucher[]).filter((one) => one.reference === reference);

let agent: { id: string; version: number } | undefined;
let working: ChildProcess | undefined;

/** The demo company's rule about amounts, and the amount it starts with (in paise). */
const AMOUNT_RULE = "Entries and payments above an amount";
const AMOUNT_AT_START = 10_000_000;

// The demo company has no office computer and no agent that waits for files. Put that back whatever the
// test did, and stop the connector.
test.afterAll(async ({ request }) => {
  working?.kill();
  const headers = await asCompany(request);
  if (agent) await request.patch(api(`/agents/${agent.id}`), { headers, data: { version: agent.version, enabled: false } });
  for (const device of (await (await request.get(api("/devices"), { headers })).json()) as { id: string }[]) {
    await request.delete(api(`/devices/${device.id}`), { headers });
  }
  const settings = await (await request.get(api("/settings"), { headers })).json();
  const rule = (settings.approvalRules as { id: string; label: string }[]).find((one) => one.label === AMOUNT_RULE);
  if (rule) {
    const data = { version: settings.version, approvalRules: [{ id: rule.id, thresholdMinor: AMOUNT_AT_START }] };
    await request.patch(api("/settings"), { headers, data });
  }
  rmSync(home, { recursive: true, force: true });
});

test("a company pairs its office computer, and an invoice put in a folder is posted in Tally once, after approval", async ({
  page,
  request,
}) => {
  test.setTimeout(180_000);
  const stamp = Date.now();
  const bill = invoice(stamp);
  mkdirSync(shared, { recursive: true });
  const headers = await asCompany(request);
  const kinds = (await (await request.get(api("/integrations"), { headers })).json()) as { id: string; kind: string; status: string }[];
  const tally = kinds.find((one) => one.kind === "tally")!;
  const folders = kinds.find((one) => one.kind === "folders")!;
  expect([tally.status, folders.status]).toEqual(["not_connected", "not_connected"]);

  // The company's rule: an entry in the books above ₹10,000 waits for a person. An admin sets the amount.
  await page.goto("/#/settings?section=rules");
  await page.getByRole("button", { name: `Edit the rule “${AMOUNT_RULE}”` }).click();
  const editor = page.getByRole("dialog", { name: "Edit approval rule" });
  await editor.getByLabel(/^Only above this amount, in rupees/).fill("10000");
  await editor.getByRole("button", { name: "Save rule" }).click();
  await expect(editor).toBeHidden();
  await expect(page.getByText("Entries in the books, Payments above ₹10,000")).toBeVisible();

  // An agent that waits for files in the folder, reads each one and posts it in Tally. Nothing in its workflow
  // asks for a person: the rule does, when the agent is about to post.
  const company = await (await request.get(api("/company"), { headers })).json();
  const node = (id: string, kind: string, title: string, x: number, config: Record<string, string>) => ({
    id,
    kind,
    title,
    description: "",
    x,
    y: 120,
    config,
  });
  const created = await request.post(api("/agents"), {
    headers: { ...headers, "Idempotency-Key": randomUUID() },
    data: {
      name: `Invoice Desk ${stamp}`,
      description: "Posts supplier invoices that are scanned into the office's folder.",
      departmentId: company.departments[0].id,
      provider: "claude",
      approvalPolicy: "selected",
      icon: "receipt",
      hue: "amber",
      tools: [folders.id, tally.id],
      workflow: {
        nodes: [
          node("start", "trigger", "New file in folder", 0, { source: "New file in folder", detail: "Invoices" }),
          node("read", "action", "Read the invoice", 320, { tool: folders.id, instruction: "" }),
          node("post", "action", "Post the voucher in Tally", 640, { tool: tally.id, instruction: "" }),
        ],
        edges: [
          { id: "e1", source: "start", target: "read", sourceHandle: null },
          { id: "e2", source: "read", target: "post", sourceHandle: null },
        ],
      },
    },
  });
  expect(created.status(), await created.text()).toBe(201);
  agent = (await created.json()).agent;

  // The person asks for a code on the Integrations screen and types it into the connector at the office.
  await page.goto("/#/settings?section=integrations");
  const office = page.getByRole("region", { name: "Office computer" });
  await office.getByRole("button", { name: "Pair a computer" }).click();
  const dialog = page.getByRole("dialog", { name: "Pair the office computer" });
  const code = (await dialog.getByTestId("pairing-code").innerText()).trim();
  expect(code).toMatch(/^[A-Z2-9]{4}-[A-Z2-9]{4}$/);
  expect(await connector("pair", code, "--server", API_URL, "--name", "OFFICE-PC")).toContain("This computer (OFFICE-PC) now works for");

  // The screen says so by itself.
  await expect(dialog.getByText("OFFICE-PC is paired.")).toBeVisible(RUN);
  await dialog.getByRole("button", { name: "Done" }).click();

  // At the computer: Tally, the folder to share, and the connector is started.
  expect(await connector("tally", "--url", TALLY_URL)).toContain("Opsdesk works in “Northstar Distribution”");
  expect(await connector("folder", "add", "Invoices", shared)).toContain("“Invoices” is shared");
  working = spawn("uv", ["run", "python", "-m", "opsdesk_connector", "run"], { cwd: CONNECTOR, env, stdio: ["ignore", "ignore", "pipe"] });
  let said = "";
  working.stderr!.on("data", (chunk: Buffer) => (said += chunk.toString()));

  await expect(office.getByText("Online")).toBeVisible(RUN);
  await expect(office.getByText("Northstar Distribution", { exact: true })).toBeVisible(RUN);
  const row = (name: string) => page.getByRole("listitem").filter({ has: page.getByRole("heading", { name, exact: true }) });
  await expect(row("Tally").getByText("Connected", { exact: true })).toBeVisible(RUN);
  await expect(row("Tally").getByText("Northstar Distribution on OFFICE-PC")).toBeVisible();
  await expect(row("Local folders").getByText("Invoices on OFFICE-PC")).toBeVisible(RUN);

  // The connector has looked into the folder once: what was there is not new. Then someone scans an invoice into it.
  await expect.poll(() => said, RUN).toContain("Looking into “Invoices” for new files.");
  writeFileSync(join(shared, bill.file.name), bill.file.buffer);

  // The file is a task of the agent, without anybody adding it.
  await page.goto("/#/board");
  const card = page.getByRole("button", { name: bill.file.name, exact: true }).first();
  await expect(card).toBeVisible(RUN);
  await card.click();
  const drawer = page.getByRole("dialog", { name: new RegExp(bill.file.name) });
  await shown(drawer, "Task created by a file in the folder “Invoices” on OFFICE-PC");

  // The agent read the invoice and was stopped when it went to post: the request says what it wants to do
  // and which rule stopped it. Nothing is in Tally yet.
  await showTab(drawer, "Overview");
  const approval = drawer.getByRole("region", { name: "Approval request" });
  await expect(approval).toBeVisible(RUN);
  await expect(approval.getByText("Post a Purchase voucher of ₹11,800 for Sharma Traders in Tally")).toBeVisible();
  await expect(approval.getByText(`Rule “${AMOUNT_RULE}”: the amount, ₹11,800, is above ₹10,000.`)).toBeVisible();
  await expect(approval.getByText("A manager, admin or owner decides.")).toBeVisible();
  await shown(drawer, `Opened “${bill.file.name}” and read invoice ${bill.number}.`);
  expect(await vouchers(request, bill.number)).toEqual([]);

  await showTab(drawer, "Overview");
  await approval.getByRole("textbox").fill("Matches the purchase order");
  await approval.getByRole("button", { name: "Approve" }).click();

  // Approved: one purchase voucher, for the invoice's total, and the task says which.
  await shown(drawer, "Task completed", { ...RUN });
  await shown(drawer, /posted Purchase voucher \d+ of .* for ₹11800\.00 in Tally \(Northstar Distribution\)/);
  const posted = await vouchers(request, bill.number);
  expect(posted).toHaveLength(1);
  expect(posted[0]).toMatchObject({ type: "Purchase", party: "Sharma Traders" });
  expect(posted[0]!.lines).toEqual([
    ["Sharma Traders", "11800.00"],
    ["Purchase Account", "-11800.00"],
  ]);
  expect(posted[0]!.narration).toContain(`Invoice ${bill.number} from Sharma Traders [Opsdesk `);

  // The person sees that the amount is wrong and asks for the task again. The books must not hold it twice: the agent
  // corrects the voucher that is there, which is a change in the books like any other, so the rule asks first.
  await showTab(drawer, "Overview");
  await drawer.getByRole("button", { name: "Run again" }).click();
  const again = page.getByRole("dialog", { name: "Run this task again" });
  await again.getByLabel("What should be different?").fill("Read it again: the total is Rs 12,500.00.");
  await again.getByRole("button", { name: "Run again" }).click();
  await expect(approval.getByText(/^Correct in Tally: Purchase voucher \d+ .*It becomes ₹12,500 for Sharma Traders/)).toBeVisible(RUN);
  expect(await vouchers(request, bill.number)).toEqual(posted);
  await approval.getByRole("button", { name: "Approve" }).click();
  await expect(drawer.getByText("Task completed")).toHaveCount(2, RUN);
  const corrected = await vouchers(request, bill.number);
  expect(corrected).toHaveLength(1);
  expect(corrected[0]!.lines).toEqual([
    ["Sharma Traders", "12500.00"],
    ["Purchase Account", "-12500.00"],
  ]);
  await shown(drawer, /corrected Purchase voucher \d+ of .* for ₹11800\.00/);

  // The decision is in the audit log with what the person was shown, and the log is as it was written.
  await drawer.getByRole("button", { name: "Close task details" }).click();
  await page.goto("/#/settings?section=audit");
  await page.getByLabel("Kind of action").selectOption({ label: "Approvals" });
  await page.getByLabel("Search the audit log").fill(bill.file.name);
  const decisions = page
    .getByRole("row")
    .filter({ hasText: "Meera Kulkarni" })
    .filter({ hasText: /approved/i });
  // The yes to the voucher, and before it in the list, which begins with the newest, the yes to its correction.
  await expect(decisions).toHaveCount(2, RUN);
  const decided = decisions.last();
  await decided.getByRole("button", { name: /^Details of entry/ }).click();
  await expect(page.getByText(/"comment": "Matches the purchase order"/)).toBeVisible();
  await expect(page.getByText(/Post a Purchase voucher of ₹11,800 for Sharma Traders in Tally/).first()).toBeVisible();
  await page.getByRole("button", { name: "Check the log" }).click();
  await expect(page.getByText(/^All \d+\sentries are as they were written\.$/)).toBeVisible(RUN);

  // The person removes the computer: Tally reads not connected again.
  await page.goto("/#/settings?section=integrations");
  await office.getByRole("button", { name: "Remove computer" }).click();
  await page.getByRole("dialog", { name: "Remove OFFICE-PC?" }).getByRole("button", { name: "Remove computer" }).click();
  await expect(office.getByRole("button", { name: "Pair a computer" })).toBeVisible();
  await expect(row("Tally").getByText("Not connected")).toBeVisible();
});
