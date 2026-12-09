import { readFileSync } from "node:fs";
import { expect, test, type Browser, type Page } from "@playwright/test";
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

test("agents are at work: the page does not say otherwise", async ({ page }) => {
  await page.goto("/#/board");
  await expect(page.getByRole("banner").getByRole("status").filter({ hasText: "Live" })).toBeAttached();

  await expect(page.getByText("Agents are not working right now.")).toBeHidden();
});

test("a task runs through its agent's workflow: it stops for a person, and finishes once approved", async ({ browser }) => {
  const title = `Pay the electricity bill ${Date.now()}`;
  const [mine, theirs] = await Promise.all([openBoard(browser), openBoard(browser)]);

  // The Accounts Agent asks before it changes anything outside.
  await addTask(mine, title, "Accounts Agent");
  const myDrawer = await openTask(mine, title);
  const theirDrawer = await openTask(theirs, title);

  // Nobody touches it: the agent starts it, works, and stops where its workflow asks for a person.
  await expect(myDrawer.getByText("Started by Accounts Agent")).toBeVisible(RUN);
  const request = myDrawer.getByRole("region", { name: "Approval request" });
  await expect(request).toBeVisible(RUN);
  await expect(myDrawer.getByText("Waiting for approval: Save the result")).toBeVisible();
  // What the agent's model answered is under the step, and its result is on the task.
  await expect(myDrawer.getByText("Read the task and noted what it asks for.")).toBeVisible();
  await expect(myDrawer.getByText("Took “Yes”: The stand-in model sends every task to a person.")).toBeVisible();
  await expect(myDrawer.getByText(`The stand-in model read “${title}”.`)).toBeVisible();
  // The other window has followed, without a reload.
  await expect(theirDrawer.getByRole("region", { name: "Approval request" })).toBeVisible(RUN);

  await request.getByRole("textbox").fill("The amount matches the bill");
  await request.getByRole("button", { name: "Approve" }).click();
  await expect(mine.getByText(`Approved: ${title}`)).toBeVisible();

  // The run goes on from the approval to its end, in both windows. A step the agent could not do says so.
  await expect(myDrawer.getByText("Task completed")).toBeVisible(RUN);
  await expect(myDrawer.getByText("Not run: Nothing is connected to save the result to.")).toBeVisible();
  await expect(theirDrawer.getByText(/Approved by Meera Kulkarni.*The amount matches the bill/)).toBeVisible(RUN);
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
  // The Accounts Agent stops for a person, so the task is still open when the file is taken off.
  await form.getByLabel("Agent", { exact: true }).selectOption({ label: "Accounts Agent" });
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
