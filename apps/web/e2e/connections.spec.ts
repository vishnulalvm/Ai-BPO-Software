import { randomUUID } from "node:crypto";
import { expect, test, type APIRequestContext, type Page } from "@playwright/test";
import { API_URL, GOOGLE_URL } from "./env";
import { invoice } from "./files";
import { showTab, shown } from "./task";

/** How long the worker may take: it looks into the mailbox every two seconds, and a working step takes one. */
const RUN = { timeout: 30_000 };
const ACCOUNT = "accounts@northstar.example";
const api = (path: string) => `${API_URL}/api/v1${path}`;

async function asCompany(request: APIRequestContext) {
  const me = await (await request.get(api("/me"))).json();
  return { "X-Company-ID": me.memberships[0].company.id as string };
}

async function gmailOf(request: APIRequestContext, headers: Record<string, string>) {
  const all = (await (await request.get(api("/integrations"), { headers })).json()) as { id: string; kind: string; status: string }[];
  return all.find((one) => one.kind === "gmail")!;
}

interface Mailbox {
  searches: string[];
  drafts: { to: string; subject: string; text: string }[];
  sent: { to: string; subject: string; text: string; files: string[]; inReplyTo: string; thread: string }[];
}
const mailbox = async (request: APIRequestContext) => (await (await request.get(`${GOOGLE_URL}/e2e/state`)).json()) as Mailbox;

const made: { id: string; version: number }[] = [];

/** An agent that may use the company's Gmail, with the steps given after its start. */
async function agent(request: APIRequestContext, name: string, steps: { kind: string; title: string; config: Record<string, string> }[]) {
  const headers = await asCompany(request);
  const company = await (await request.get(api("/company"), { headers })).json();
  const nodes = steps.map((step, i) => ({ ...step, id: `n${i}`, description: "", x: i * 320, y: 120 }));
  const created = await request.post(api("/agents"), {
    headers: { ...headers, "Idempotency-Key": randomUUID() },
    data: {
      name,
      description: "Handles what arrives in the mailbox.",
      departmentId: company.departments[0].id,
      provider: "claude",
      approvalPolicy: "selected",
      icon: "mail",
      hue: "sky",
      tools: [(await gmailOf(request, headers)).id],
      workflow: {
        nodes,
        edges: nodes.slice(1).map((node, i) => ({ id: `e${i}`, source: nodes[i]!.id, target: node.id, sourceHandle: null })),
      },
    },
  });
  expect(created.status(), await created.text()).toBe(201);
  made.push((await created.json()).agent);
}

/** The person connects the mailbox: Opsdesk sends them to Google, they agree there and come back. */
async function connectGmail(page: Page) {
  await page.goto("/#/settings?section=integrations");
  await page.getByRole("button", { name: "Connect Gmail", exact: true }).click();
  await expect(page.getByRole("heading", { name: `Opsdesk wants access to ${ACCOUNT}` })).toBeVisible();
  await expect(page.getByText("https://www.googleapis.com/auth/gmail.compose")).toBeVisible();
  await page.getByRole("link", { name: "Allow" }).click();
  await expect(page.getByText("Gmail is connected.", { exact: false })).toBeVisible();
  await expect(page.getByText(ACCOUNT).first()).toBeVisible();
}

/** The worker has begun to look into the mailbox for email with this number in its subject. */
const looksFor = (request: APIRequestContext, stamp: number) =>
  expect.poll(async () => (await mailbox(request)).searches.some((words) => words.includes(`subject:${stamp}`)), RUN).toBe(true);

// One after the other: they share the company's one mailbox, and the second goes on with what the first connected.
test.describe.configure({ mode: "default" });

// The demo company has no mailbox connected, no flow and no agent that waits for mail. Put that back whatever the
// test did: a later run of the other tests on the same servers must not find agents answering email.
test.afterAll(async ({ request }) => {
  const headers = await asCompany(request);
  for (const flow of (await (await request.get(api("/flows"), { headers })).json()) as { id: string }[])
    await request.delete(api(`/flows/${flow.id}`), { headers });
  for (const one of made) await request.patch(api(`/agents/${one.id}`), { headers, data: { version: one.version, enabled: false } });
  await request.post(api(`/integrations/${(await gmailOf(request, headers)).id}/disconnect`), { headers });
});

test("a company connects its Gmail, and an email is answered once a person approved the reply", async ({ page, request }) => {
  test.slow(); // two emails, each worked on from its arrival to the answer
  const stamp = Date.now();
  const subject = `Where is order ${stamp}`;
  await request.post(`${GOOGLE_URL}/e2e/reset`);
  const headers = await asCompany(request);
  const gmail = await gmailOf(request, headers);
  expect(gmail.status).toBe("not_connected");

  // An agent that waits for mail about this order, and answers it after a person said yes.
  await agent(request, `Mail Desk ${stamp}`, [
    { kind: "trigger", title: "New email arrives", config: { source: "New email arrives", detail: `subject:${stamp}` } },
    { kind: "action", title: "Read the email", config: { tool: gmail.id, instruction: "" } },
    { kind: "message", title: "Answer the sender", config: { channel: "Email", send: "Send after approval" } },
  ]);
  await connectGmail(page);

  // The worker looks into the mailbox for this agent. Then a customer writes.
  await looksFor(request, stamp);
  await request.post(`${GOOGLE_URL}/e2e/mail`, {
    data: { from: "Meera Nair <meera@customer.example>", subject, text: "Hello,\n\nORD-5521 has not arrived yet.\n\nMeera" },
  });

  // The email is a task of the agent, without anybody adding it.
  await page.goto("/#/board");
  const card = page.getByRole("button", { name: subject, exact: true }).first();
  await expect(card).toBeVisible(RUN);
  await card.click();
  const drawer = page.getByRole("dialog", { name: new RegExp(subject) });
  await shown(drawer, `Task created by an email in Gmail (${ACCOUNT})`);

  // The reply is written and saved in the mailbox's drafts. Nothing is sent: a person is asked first.
  await showTab(drawer, "Overview");
  const approval = drawer.getByRole("region", { name: "Approval request" });
  await expect(approval).toBeVisible(RUN);
  await expect(approval.getByText("Send “Answer the sender” to meera@customer.example")).toBeVisible();
  await shown(drawer, `Draft saved in Gmail (${ACCOUNT}), to meera@customer.example. It is sent when a person approves.`);
  await shown(drawer, "This draft was written by the stand-in model of the tests.");
  const before = await mailbox(request);
  expect(before.drafts.map((draft) => draft.to)).toEqual(["meera@customer.example"]);
  expect(before.sent).toEqual([]);

  await showTab(drawer, "Overview");
  await approval.getByRole("button", { name: "Approve" }).click();

  // Approved: the same words leave the mailbox, in the conversation the customer started.
  await shown(drawer, `Sent to meera@customer.example from ${ACCOUNT}.`, { ...RUN });
  await shown(drawer, "Task completed", { ...RUN });
  const after = await mailbox(request);
  expect(after.drafts).toEqual([]);
  expect(after.sent).toHaveLength(1);
  expect(after.sent[0]).toMatchObject({ to: "meera@customer.example", inReplyTo: "<e2emsg1@mail.example>", thread: "e2ethread1" });
  expect(after.sent[0]!.text).toContain("This draft was written by the stand-in model of the tests.");
  expect(after.sent[0]!.files).toEqual([]);

  // Another customer asks for a file. The agent creates it, and the request says that it goes with the reply.
  const wanted = `Quote ${stamp} as a PDF file`;
  await request.post(`${GOOGLE_URL}/e2e/mail`, {
    data: { from: "Ravi <ravi@customer.example>", subject: wanted, text: "Please send me the quotation." },
  });
  await page.keyboard.press("Escape");
  await expect(drawer).toBeHidden();
  const second = page.getByRole("button", { name: wanted, exact: true }).first();
  await expect(second).toBeVisible(RUN);
  await second.click();
  const reply = page.getByRole("dialog", { name: new RegExp(wanted) });
  const ask = reply.getByRole("region", { name: "Approval request" });
  await expect(ask).toBeVisible(RUN);
  await expect(ask.getByText(`Send “Answer the sender” to ravi@customer.example, with “Quotation ${stamp}.pdf”`)).toBeVisible();
  // The person reads the file before saying yes.
  await reply
    .getByRole("button", { name: new RegExp(`^Quotation ${stamp}.pdf`) })
    .first()
    .click();
  const viewer = page.getByRole("dialog", { name: `Quotation ${stamp}.pdf` });
  await expect(viewer.getByText("Shree Balaji Traders")).toBeVisible({ timeout: 15_000 });
  await viewer.getByRole("button", { name: "Close file" }).click();
  await ask.getByRole("button", { name: "Approve" }).click();
  await shown(reply, "Task completed", { ...RUN });
  const last = (await mailbox(request)).sent.at(-1)!;
  expect(last).toMatchObject({ to: "ravi@customer.example", files: [`Quotation ${stamp}.pdf`] });
});

test("a bill that arrives by email starts the flow, and its answer is sent once a person said yes", async ({ page, request }) => {
  test.setTimeout(120_000);
  const stamp = Date.now();
  const [reader, writer, keeper] = [`Bill Reader ${stamp}`, `Supplier Mail ${stamp}`, `Book Keeper ${stamp}`];
  await agent(request, reader, [
    { kind: "trigger", title: "New email arrives", config: { source: "New email arrives", detail: `subject:${stamp}` } },
    { kind: "action", title: "Check the bill", config: { tool: "", instruction: "" } },
  ]);
  await agent(request, writer, [
    { kind: "trigger", title: "Started by hand", config: { source: "Started by hand", detail: "" } },
    { kind: "message", title: "Write to the supplier", config: { channel: "Email", send: "Send after approval" } },
  ]);
  await agent(request, keeper, [
    { kind: "trigger", title: "Started by hand", config: { source: "Started by hand", detail: "" } },
    { kind: "action", title: "Enter the bill as an Excel file", config: { tool: "", instruction: "" } },
  ]);
  const headers = await asCompany(request);
  // Connected already by the test before, unless this one runs alone.
  if ((await gmailOf(request, headers)).status !== "connected") {
    await request.post(`${GOOGLE_URL}/e2e/reset`);
    await connectGmail(page);
  }

  // The flow is told to start by itself: with what its first agent waits for.
  await page.goto("/#/agents?view=flows&flow=new");
  await page.getByLabel("Name", { exact: true }).fill("Bills by email");
  await page.getByRole("button", { name: "Add a stage" }).click();
  const names = ["Check the bill", "Write to the supplier", "Update the books"];
  for (const [at, who] of [reader, writer, keeper].entries()) {
    const stage = page.getByRole("main").locator("form ol > li").nth(at);
    await stage.getByLabel("Stage", { exact: true }).fill(names[at]!);
    await stage.getByLabel("Who does it").selectOption({ label: who });
    await stage.getByLabel("What must be there when it is done").fill(`What “${names[at]}” is for.`);
  }
  await page.getByLabel("When it starts").selectOption({ label: `Also when a new email arrives for ${reader}` });
  await page.getByRole("heading", { name: "New flow" }).scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/flow-start-form.png" });
  await page.getByRole("button", { name: "Create flow" }).click();
  await expect(page.getByText(`Starts by itself when a new email arrives for ${reader}`)).toBeVisible();
  await page.screenshot({ path: "test-results/flow-start-list.png" });

  // A supplier writes, with the bill. Nobody adds a task.
  await looksFor(request, stamp);
  const bill = invoice(stamp);
  const subject = `Bill ${stamp} for November`;
  const { name, mimeType, buffer } = bill.file;
  const files = [{ name, type: mimeType, data: buffer.toString("base64") }];
  await request.post(`${GOOGLE_URL}/e2e/mail`, {
    data: { from: "Sharma Traders <billing@sharma.example>", subject, text: "Please find our bill attached.", files },
  });
  await page.getByRole("button", { name: "See its tasks" }).click();
  const row = page.getByRole("row", { name: new RegExp(subject) });
  await expect(row).toBeVisible(RUN);

  // The first stage read the bill, the second wrote the email, and that waits for a person.
  const cell = (at: number) => row.getByRole("cell").nth(at);
  await expect(cell(0)).toContainText(bill.number, RUN);
  await expect(cell(1)).toContainText("Waits for you", RUN);
  await page.screenshot({ path: "test-results/flow-start-board.png" });
  expect((await mailbox(request)).sent.filter((mail) => mail.to === "billing@sharma.example")).toEqual([]);
  await row.getByRole("button", { name: "Look and decide" }).click();
  const drawer = page.getByRole("dialog", { name: new RegExp(subject) });
  const approval = drawer.getByRole("region", { name: "Approval request" });
  await expect(approval.getByText("Send “Write to the supplier” to billing@sharma.example")).toBeVisible();
  await page.waitForTimeout(400); // the panel has slid in
  await page.screenshot({ path: "test-results/flow-start-task.png" });
  await approval.getByRole("button", { name: "Approve" }).click();

  // Sent to the supplier in the same conversation, and the bill is in the books.
  await expect.poll(async () => (await mailbox(request)).sent.filter((mail) => mail.to === "billing@sharma.example").length, RUN).toBe(1);
  await expect(page.getByRole("list", { name: "How Bills by email stands" })).toContainText(/1\s*finished this week/, RUN);
});
