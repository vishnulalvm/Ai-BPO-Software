import { randomUUID } from "node:crypto";
import { readFileSync } from "node:fs";
import { expect, test, type APIRequestContext, type Browser, type Page } from "@playwright/test";
import { API_URL } from "./env";
import { attach, invoice } from "./files";

/** How long a run of a few steps may take: the worker gives each working step a second (see `workerEnv`). */
const RUN = { timeout: 20_000 };

/** A window of its own, as another person at another desk has: nothing shared with the other but the server. */
async function openBoard(browser: Browser): Promise<Page> {
  const context = await browser.newContext();
  const page = await context.newPage();
  await page.goto("/#/board");
  // Up to date and listening.
  await expect(page.getByRole("banner").getByRole("status").filter({ hasText: "Live" })).toBeAttached();
  return page;
}

async function addTask(page: Page, title: string, agent: string) {
  await page.getByRole("button", { name: "New task" }).click();
  const form = page.getByRole("dialog", { name: "Add a task" });
  await form.getByLabel("What should the agent do?").fill(title);
  await form.getByLabel("Agent", { exact: true }).selectOption({ label: agent });
  await form.getByRole("button", { name: "Add task" }).click();
  await expect(page.getByText(`Task added to the queue: ${title}`)).toBeVisible();
}

async function openTask(page: Page, title: string) {
  await page.getByRole("button", { name: title, exact: true }).first().click();
  const drawer = page.getByRole("dialog", { name: new RegExp(title) });
  await expect(drawer).toBeVisible();
  return drawer;
}

const api = (path: string) => `${API_URL}/api/v1${path}`;

/**
 * An agent whose saved workflow asks a person before it saves. Agents without a workflow of their own stop
 * only when they are about to change something outside Opsdesk, and nothing is connected here.
 */
let CAREFUL = "";
let careful: { id: string; version: number } | undefined;

async function asCompany(request: APIRequestContext) {
  const me = await (await request.get(api("/me"))).json();
  return { "X-Company-ID": me.memberships[0].company.id as string };
}

test.beforeAll(async ({ request }) => {
  // A name of its own each time: a worker can come back to this file after it has left it once.
  CAREFUL = `Careful Agent ${Date.now()}`;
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
      name: CAREFUL,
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
  careful = (await created.json()).agent;
});

// The demo company has no such agent: it is switched off again, so nothing else can give it work.
test.afterAll(async ({ request }) => {
  if (!careful) return;
  const headers = await asCompany(request);
  const now = (await (await request.get(api("/agents"), { headers })).json()) as { id: string; version: number }[];
  const version = now.find((one) => one.id === careful!.id)?.version ?? careful.version;
  await request.patch(api(`/agents/${careful.id}`), { headers, data: { version, enabled: false } });
});

test("agents are at work: the page does not say otherwise", async ({ page }) => {
  await page.goto("/#/board");
  await expect(page.getByRole("banner").getByRole("status").filter({ hasText: "Live" })).toBeAttached();

  await expect(page.getByText("Agents are not working right now.")).toBeHidden();
});

test("a task runs through its agent's workflow: it stops for a person, and finishes once approved", async ({ browser }) => {
  const title = `Pay the electricity bill ${Date.now()}`;
  const [mine, theirs] = await Promise.all([openBoard(browser), openBoard(browser)]);

  // This agent's workflow has a step that asks a person.
  await addTask(mine, title, CAREFUL);
  const myDrawer = await openTask(mine, title);
  const theirDrawer = await openTask(theirs, title);

  // Nobody touches it: the agent starts it, works, and stops where its workflow asks for a person.
  await expect(myDrawer.getByText(`Started by ${CAREFUL}`)).toBeVisible(RUN);
  const request = myDrawer.getByRole("region", { name: "Approval request" });
  await expect(request).toBeVisible(RUN);
  await expect(myDrawer.getByText("Waiting for approval: Save the result")).toBeVisible();
  // The request says why the agent stopped and who decides.
  await expect(request.getByText(/workflow asks for a person here\./)).toBeVisible();
  await expect(request.getByText("A manager, admin or owner decides.")).toBeVisible();
  // What the agent's model answered is under the step, and its result is on the task.
  await expect(myDrawer.getByText("Read the task and noted what it asks for.")).toBeVisible();
  await expect(myDrawer.getByText(`The stand-in model read “${title}”.`)).toBeVisible();
  // The other window has followed, without a reload.
  await expect(theirDrawer.getByRole("region", { name: "Approval request" })).toBeVisible(RUN);

  await request.getByRole("textbox").fill("The amount matches the bill");
  await request.getByRole("button", { name: "Approve" }).click();
  await expect(mine.getByText(`Approved: ${title}`)).toBeVisible();

  // The run goes on from the approval to its end, in both windows. A step the agent could not do says so.
  await expect(myDrawer.getByText("Task completed")).toBeVisible(RUN);
  await expect(myDrawer.getByText("Not run: Nothing is connected to save the result to.")).toBeVisible();
  await expect(theirDrawer.getByText("Approved by Meera Kulkarni: “The amount matches the bill”")).toBeVisible(RUN);
  await expect(theirDrawer.getByText("Task completed")).toBeVisible(RUN);

  // And it is saved: a fresh page has it among the finished tasks.
  await mine.reload();
  await mine.getByRole("button", { name: /^Completed \d+$/ }).click();
  const again = await openTask(mine, title);
  await expect(again.getByText("Task completed")).toBeVisible();
  await expect(again.getByRole("region", { name: "Approval request" })).toBeHidden();
});

test("a paused task waits, and goes on when it is resumed", async ({ browser }) => {
  const title = `Score this week's leads ${Date.now()}`;
  const page = await openBoard(browser);

  // The Sales Operations Agent works alone: nothing in its workflow waits for a person.
  await addTask(page, title, "Sales Operations Agent");
  const drawer = await openTask(page, title);
  await expect(drawer.getByText("Started by Sales Operations Agent")).toBeVisible(RUN);

  await drawer.getByRole("button", { name: "Pause task" }).click();
  await expect(drawer.getByText(/Paused by Meera Kulkarni/)).toBeVisible();
  // Longer than the rest of the run would take.
  await page.waitForTimeout(4000);
  await expect(drawer.getByText("Task completed")).toBeHidden();

  await drawer.getByRole("button", { name: "Resume task" }).click();
  await expect(drawer.getByText("Task completed")).toBeVisible(RUN);
});

test("work asked for in chat becomes a task: the agent says so, and the board in another window shows it", async ({ browser }) => {
  // The stand-in model takes a message that begins with "Please" as work (e2e/model.mjs).
  const text = `Please score the new leads ${Date.now()}`;
  const theirs = await openBoard(browser);
  const mine = await (await browser.newContext()).newPage();
  await mine.goto("/#/chat");

  await mine.getByRole("group", { name: "Send to" }).getByRole("button", { name: "Sales Operations Agent" }).click();
  await mine.getByLabel("Message to your agents").fill(text);
  await mine.getByRole("button", { name: "Send", exact: true }).click();

  // The other window's board has the task, without a reload.
  await expect(theirs.getByRole("button", { name: text, exact: true }).first()).toBeVisible(RUN);
  // The agent says which task it created, and the task is under its answer.
  await expect(mine.getByText(/I created task [A-Z]+-\d+ for this\./)).toBeVisible(RUN);
  // (The chat's own buttons in the list carry its title too, after "Rename chat" and "Delete chat".)
  const link = mine.getByRole("button", { name: new RegExp(`^${text}`) });
  await expect(link).toBeVisible();

  // From the chat the task opens. It was created as the person who asked, and it runs like any other.
  await link.click();
  const drawer = mine.getByRole("dialog", { name: new RegExp(text) });
  await expect(drawer.getByText(/Task created by Meera/)).toBeVisible();
  await expect(drawer.getByText("Task completed")).toBeVisible(RUN);
});

test("an invoice sent in chat becomes a task with the file, and the task shows what the agent read in it", async ({ page }) => {
  const sent = invoice(Date.now());
  const text = `Please post this invoice ${sent.number}`;
  await page.goto("/#/chat");
  await page.getByRole("group", { name: "Send to" }).getByRole("button", { name: "Sales Operations Agent" }).click();

  await attach(page.locator('input[type="file"]'), sent.file);
  await page.getByLabel("Message to your agents").fill(text);
  await page.getByRole("button", { name: "Send", exact: true }).click();

  // The stand-in model creates the task with the message's file (e2e/model.mjs).
  await expect(page.getByText(/I created task [A-Z]+-\d+ for this\./)).toBeVisible(RUN);
  await page.getByRole("button", { name: new RegExp(`^${text}`) }).click();
  const drawer = page.getByRole("dialog", { name: new RegExp(text) });

  // The task has the file, and the agent opened it: what it read is on the task.
  await expect(drawer.getByRole("button", { name: new RegExp(`^${sent.file.name}`) })).toBeVisible();
  await expect(drawer.getByText(`Opened “${sent.file.name}” and read invoice ${sent.number}.`)).toBeVisible(RUN);
  await expect(drawer.getByText("Invoice number")).toBeVisible();
  await expect(drawer.getByText(sent.number, { exact: true })).toBeVisible();
  await expect(drawer.getByText(sent.total, { exact: true })).toBeVisible();
  await expect(drawer.getByText("Task completed")).toBeVisible(RUN);

  // Saved: a fresh page has the task with its file, and the file comes back as it was sent.
  await page.goto("/#/board");
  await page.reload();
  await page.getByRole("button", { name: /^Completed \d+$/ }).click();
  const again = await openTask(page, text);
  const download = page.waitForEvent("download");
  await again.getByRole("button", { name: `Download ${sent.file.name}` }).click();
  const path = await (await download).path();
  expect(readFileSync(path).equals(sent.file.buffer)).toBe(true);
});

test("a file attached to a new task is on the task, and can be taken off again", async ({ browser }) => {
  const sent = invoice(Date.now());
  const title = `Check this invoice ${sent.number}`;
  const page = await openBoard(browser);

  await page.getByRole("button", { name: "New task" }).click();
  const form = page.getByRole("dialog", { name: "Add a task" });
  await form.getByLabel("What should the agent do?").fill(title);
  // This agent stops for a person, so the task is still open when the file is taken off.
  await form.getByLabel("Agent", { exact: true }).selectOption({ label: CAREFUL });
  await attach(form.getByLabel("Files for the task"), sent.file, form);
  await form.getByRole("button", { name: "Add task" }).click();
  await expect(page.getByText(`Task added to the queue: ${title}`)).toBeVisible();

  const drawer = await openTask(page, title);
  await expect(drawer.getByRole("button", { name: new RegExp(`^${sent.file.name}`) })).toBeVisible();
  await expect(drawer.getByText(`Opened “${sent.file.name}” and read invoice ${sent.number}.`)).toBeVisible(RUN);
  await expect(drawer.getByRole("region", { name: "Approval request" })).toBeVisible(RUN);

  await drawer.getByRole("button", { name: `Remove ${sent.file.name}` }).click();

  await expect(drawer.getByRole("button", { name: new RegExp(`^${sent.file.name}`) })).toBeHidden();
  await expect(drawer.getByText(`Meera Kulkarni removed “${sent.file.name}”`)).toBeVisible();
});
