import { randomUUID } from "node:crypto";
import { expect, test, type APIRequestContext } from "@playwright/test";
import { API_URL, MAILBOX_URL, WEB_PORT } from "./env";

/** How long a run of a few steps may take, and an email after it: the worker sends what is owed every second. */
const RUN = { timeout: 30_000 };
const ME = "meera@northstar.example";
const api = (path: string) => `${API_URL}/api/v1${path}`;

async function asCompany(request: APIRequestContext) {
  const me = await (await request.get(api("/me"))).json();
  return { "X-Company-ID": me.memberships[0].company.id as string };
}

interface Mail {
  to: string;
  subject: string;
  text: string;
}

/** The emails the worker has sent so far, as the stand-in mail server took them. */
const inbox = async (request: APIRequestContext) => (await (await request.get(MAILBOX_URL)).json()) as Mail[];

/** An agent whose saved workflow asks a person before it saves: its tasks make an approval request. */
let ASKING = "";
let asking: { id: string; version: number } | undefined;

test.beforeAll(async ({ request }) => {
  ASKING = `Asking Agent ${Date.now()}`;
  const headers = await asCompany(request);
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
      name: ASKING,
      description: "Asks a person before it saves anything.",
      departmentId: company.departments[0].id,
      provider: "claude",
      approvalPolicy: "selected",
      icon: "receipt",
      hue: "amber",
      tools: [],
      workflow: {
        nodes: [
          node("start", "trigger", "Task received", 0, { source: "Manual", detail: "" }),
          node("work", "action", "Do the work", 320, { tool: "", instruction: "" }),
          node("ask", "approval", "Ask before saving", 640, { approver: "Anyone who may approve", timeout: "Keep waiting" }),
          node("save", "action", "Save the result", 960, { tool: "", instruction: "" }),
        ],
        edges: [
          { id: "e1", source: "start", target: "work", sourceHandle: null },
          { id: "e2", source: "work", target: "ask", sourceHandle: null },
          { id: "e3", source: "ask", target: "save", sourceHandle: null },
        ],
      },
    },
  });
  expect(created.status(), await created.text()).toBe(201);
  asking = (await created.json()).agent;
});

// The demo company has no such agent: it is switched off again, so nothing else can give it work.
test.afterAll(async ({ request }) => {
  if (!asking) return;
  const headers = await asCompany(request);
  const now = (await (await request.get(api("/agents"), { headers })).json()) as { id: string; version: number }[];
  const version = now.find((one) => one.id === asking!.id)?.version ?? asking.version;
  await request.patch(api(`/agents/${asking.id}`), { headers, data: { version, enabled: false } });
});

test("a request that waits is under the bell and in the inbox, and the email opens it in Opsdesk", async ({ page, request }) => {
  const title = `Renew the shop licence ${Date.now()}`;
  const told = `${ASKING} asks for approval: “${title}”`;
  await page.goto("/#/chat");
  await expect(page.getByRole("banner").getByRole("status").filter({ hasText: "Live" })).toBeAttached();
  const bell = page.getByRole("button", { name: /^Notifications,/ });
  await expect(bell).toBeVisible();

  // Someone else adds the task: this window only hears of it.
  const headers = await asCompany(request);
  const added = await request.post(api("/tasks"), {
    headers: { ...headers, "Idempotency-Key": randomUUID() },
    data: { title, agentId: asking!.id },
  });
  expect(added.status(), await added.text()).toBe(201);

  // The agent works and stops for a person. The person is told at once, wherever they are in Opsdesk.
  await expect(page.getByText(told)).toBeVisible(RUN);
  await expect(bell).toHaveAccessibleName(/\d+ not read/);
  await bell.click();
  const panel = page.getByRole("dialog", { name: "Notifications" });
  const line = panel.getByRole("button", { name: new RegExp(title) });
  await expect(line).toContainText("Not read");
  await expect(line).toContainText("workflow asks for a person here.");
  await page.keyboard.press("Escape");
  await expect(panel).toBeHidden();

  // The same reaches their inbox. Its link leads to the request, not to a decision: nothing is decided by email.
  let mail: Mail | undefined;
  await expect
    .poll(async () => {
      mail = (await inbox(request)).find((one) => one.to.includes(ME) && one.text.includes(title));
      return mail !== undefined;
    }, RUN)
    .toBe(true);
  const after = mail!.text.slice(mail!.text.indexOf(title));
  const link = /Open the request: (\S+)/.exec(after)?.[1] ?? "";
  expect(link).toContain(`http://localhost:${WEB_PORT}/#/board?company=${headers["X-Company-ID"]}&task=`);
  expect(mail!.text).toContain("Choose what Opsdesk emails you: ");
  expect(mail!.text).not.toMatch(/approve|reject/i);

  // Following it opens the request in Opsdesk, where the person decides.
  await page.goto(link);
  const drawer = page.getByRole("dialog", { name: new RegExp(title) });
  await expect(drawer).toBeVisible();
  await expect(page).toHaveURL(/#\/board$/);
  await drawer.getByRole("region", { name: "Approval request" }).getByRole("button", { name: "Approve" }).click();
  await expect(page.getByText(`Approved: ${title}`)).toBeVisible();

  // Decided: nobody needs to read about it any more.
  await drawer.getByRole("button", { name: "Close task details" }).click();
  await bell.click();
  await expect(line).toBeVisible();
  await expect(line).not.toContainText("Not read");
});

test("a person chooses what they are emailed, and the choice is kept", async ({ page }) => {
  await page.goto("/#/settings?section=notifications");
  const choices = page.getByRole("table", { name: "What you are told, in Opsdesk and by email" });
  await expect(choices).toBeVisible();
  // The server under test has a mail server, so nothing says that email cannot be sent.
  await expect(page.getByText(/cannot send email yet/)).toBeHidden();
  await expect(page.getByText(`Email goes to ${ME}`)).toBeVisible();

  const summary = page.getByRole("switch", { name: "Daily summary, by email" });
  const before = await summary.getAttribute("aria-checked");
  const other = before === "true" ? "false" : "true";
  const saved = () =>
    page.waitForResponse((reply) => reply.url().endsWith("/notifications/preferences") && reply.request().method() === "PUT");
  let done = saved();
  await summary.click();
  await expect(summary).toHaveAttribute("aria-checked", other);
  expect((await done).status()).toBe(200);

  await page.reload();
  await expect(summary).toHaveAttribute("aria-checked", other);

  // Back to what it was: a later run on the same servers starts from the same choice.
  done = saved();
  await summary.click();
  expect((await done).status()).toBe(200);
  await page.reload();
  await expect(summary).toHaveAttribute("aria-checked", before!);
});
