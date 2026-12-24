import { randomUUID } from "node:crypto";
import { expect, test, type APIRequestContext } from "@playwright/test";
import { API_URL, GOOGLE_URL } from "./env";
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

let agent: { id: string; version: number } | undefined;

// The demo company has no mailbox connected and no agent that waits for mail. Put that back whatever the
// test did: a later run of the other tests on the same servers must not find agents answering email.
test.afterAll(async ({ request }) => {
  const headers = await asCompany(request);
  if (agent) await request.patch(api(`/agents/${agent.id}`), { headers, data: { version: agent.version, enabled: false } });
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
      name: `Mail Desk ${stamp}`,
      description: "Answers customers who write about an order.",
      departmentId: company.departments[0].id,
      provider: "claude",
      approvalPolicy: "selected",
      icon: "mail",
      hue: "sky",
      tools: [gmail.id],
      workflow: {
        nodes: [
          node("start", "trigger", "New email arrives", 0, { source: "New email arrives", detail: `subject:${stamp}` }),
          node("read", "action", "Read the email", 320, { tool: gmail.id, instruction: "" }),
          node("answer", "message", "Answer the sender", 640, { channel: "Email", send: "Send after approval" }),
        ],
        edges: [
          { id: "e1", source: "start", target: "read", sourceHandle: null },
          { id: "e2", source: "read", target: "answer", sourceHandle: null },
        ],
      },
    },
  });
  expect(created.status(), await created.text()).toBe(201);
  agent = (await created.json()).agent;

  // The person connects the mailbox: Opsdesk sends them to Google, they agree there and come back.
  await page.goto("/#/settings?section=integrations");
  await page.getByRole("button", { name: "Connect Gmail", exact: true }).click();
  await expect(page.getByRole("heading", { name: `Opsdesk wants access to ${ACCOUNT}` })).toBeVisible();
  await expect(page.getByText("https://www.googleapis.com/auth/gmail.compose")).toBeVisible();
  await page.getByRole("link", { name: "Allow" }).click();
  await expect(page.getByText("Gmail is connected.", { exact: false })).toBeVisible();
  await expect(page.getByText(ACCOUNT).first()).toBeVisible();

  // The worker has begun to look into the mailbox for this agent. Then a customer writes.
  await expect.poll(async () => (await mailbox(request)).searches.some((words) => words.includes(`subject:${stamp}`)), RUN).toBe(true);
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
