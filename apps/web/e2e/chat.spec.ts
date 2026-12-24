import { expect, test, type Page } from "@playwright/test";
import { attach, invoice } from "./files";
import { chooseAgent } from "./agents";
import { showTab } from "./task";

/**
 * Agents answer through the stand-in model (e2e/model.mjs), which the API reaches the way it reaches Claude.
 * What it says follows from the message: change both together. A message that asks for work creates a task
 * that agents then run, so that test is in engine.spec.ts.
 */

/** Starts a chat with the first agent in the list and gives the name of that agent. */
async function ask(page: Page, text: string): Promise<string> {
  await page.goto("/#/chat");
  const agent = await chooseAgent(page);
  await page.getByLabel("Message to your agents").fill(text);
  await page.getByRole("button", { name: "Send", exact: true }).click();
  // The new chat opens, with what the server stored.
  await expect(page).toHaveURL(/#\/chat\/.+/);
  await expect(page.getByText(text).first()).toBeVisible();
  return agent;
}

test("an agent answers a question, and the answer is still there after the page loads again", async ({ page }) => {
  const text = `Is the rent paid ${Date.now()}?`;
  await ask(page, text);

  const answer = page.getByText(`You wrote: “${text}”`);
  await expect(answer).toBeVisible();
  // The answer's formatting is shown, not its marks.
  await expect(answer.locator("strong")).toHaveText("stand-in model");
  // A question is answered: nobody made a task of it.
  await expect(page.getByRole("button", { name: /Ask .* again/ })).toBeHidden();

  // Under the answer: how long it took and the tokens it used, as the stand-in counted them (1,200 read, 150 written).
  await expect(page.getByRole("button", { name: /^Took .+ and 1,350.tokens$/ })).toBeVisible();

  await page.reload();

  await expect(page.getByText(`You wrote: “${text}”`)).toBeVisible();
  await expect(page.getByText(text).first()).toBeVisible();
  await expect(page.getByRole("button", { name: /^Took .+ and 1,350.tokens$/ })).toBeVisible();
});

test("an answer can be stopped while it is written, and asked for again", async ({ page }) => {
  const agent = await ask(page, `Count slowly ${Date.now()}`);

  // The answer arrives a word at a time.
  await expect(page.getByText(/^One two three/)).toBeVisible();
  await page.getByRole("button", { name: `Stop ${agent}'s answer` }).click();

  await expect(page.getByText("You stopped this answer.")).toBeVisible();
  await expect(page.getByText(/nineteen twenty/)).toBeHidden();

  // What was written stays, also for the server.
  await page.reload();
  await expect(page.getByText("You stopped this answer.")).toBeVisible();
  await expect(page.getByText(/^One two three/)).toBeVisible();

  await page.getByRole("button", { name: `Ask ${agent} again` }).click();

  await expect(page.getByText(/nineteen twenty$/)).toBeVisible({ timeout: 15_000 });
  await expect(page.getByText("You stopped this answer.")).toBeHidden();
});

test("a file is uploaded with a message, the agent opens it, and it can be downloaded again", async ({ page }) => {
  const sent = invoice(Date.now());
  await page.goto("/#/chat");
  await chooseAgent(page);

  // The file goes to the server as soon as it is picked.
  await attach(page.locator('input[type="file"]'), sent.file);
  await page.getByLabel("Message to your agents").fill("Which invoice is this?");
  await page.getByRole("button", { name: "Send", exact: true }).click();

  // The stand-in model opens the file, and says what the API handed it: the PDF itself.
  await expect(page.getByText(`It is invoice ${sent.number}, with a total of ${sent.total}.`)).toBeVisible({ timeout: 15_000 });

  // The message keeps its file, also for the server.
  await page.reload();
  await expect(page.getByRole("button", { name: new RegExp(`^${sent.file.name}`) })).toBeVisible();
  const download = page.waitForEvent("download");
  await page.getByRole("button", { name: `Download ${sent.file.name}` }).click();
  expect((await download).suggestedFilename()).toBe(sent.file.name);
});

test("a file that is not what its name says is not attached, and the reason is given", async ({ page }) => {
  await page.goto("/#/chat");

  await page
    .locator('input[type="file"]')
    .setInputFiles({ name: "statement.pdf", mimeType: "application/pdf", buffer: Buffer.from("Not a PDF at all.") });

  // The server looked inside it.
  await expect(page.getByRole("alert").getByText("“statement.pdf” is not a PDF, although its name says so.")).toBeVisible();
  await page.getByRole("button", { name: "Dismiss statement.pdf" }).click();
  await expect(page.getByRole("alert")).toBeHidden();
});

test("a chat can be renamed in the list", async ({ page }) => {
  const title = `Stock levels ${Date.now()}`;
  const renamed = `Stock, renamed ${Date.now()}`;
  await ask(page, title);
  const list = page.getByRole("complementary", { name: "Chats" });

  await list.getByRole("link", { name: title }).hover();
  await list.getByRole("button", { name: `Rename chat ${title}` }).click();
  await list.getByLabel(`New title for ${title}`).fill(renamed);
  const saved = page.waitForResponse((response) => response.request().method() === "PATCH" && response.url().includes("/chats/"));
  await list.getByLabel(`New title for ${title}`).press("Enter");

  // The new title shows at once. It is saved a moment later: loading the page again before that would drop it.
  await expect(list.getByRole("link", { name: renamed })).toBeVisible();
  expect((await saved).status()).toBe(200);

  await page.reload();
  await expect(page.getByRole("complementary", { name: "Chats" }).getByRole("link", { name: renamed })).toBeVisible();
});

test("a task's Chat tab: the agent is told which task and reads it", async ({ page }) => {
  // A task of the demo company that waits for a person, and that no other test decides (see saving.spec.ts).
  const title = "Approve 3 leave requests";
  const text = `Why does this wait ${Date.now()}?`;
  await page.goto("/#/board");
  await page.getByRole("button", { name: title, exact: true }).first().click();
  const task = page.getByRole("dialog", { name: new RegExp(title) });

  // The task's own Chat tab. The task is offered as what to ask about, and the person may untick it.
  await showTab(task, "Chat");
  await expect(task.getByRole("checkbox", { name: new RegExp(`^Ask about \\S+: ${title}`) })).toBeChecked();
  await task.getByRole("textbox", { name: /^Message to / }).fill(text);
  await task.getByRole("button", { name: "Send", exact: true }).click();

  // The stand-in model reads the task it was pointed to and says which one it is (e2e/model.mjs).
  await expect(task.getByText(new RegExp(`I read task \\S+: “${title}”\\. Its status is waiting_approval\\.`))).toBeVisible();
  await expect(task.getByRole("button", { name: new RegExp(`^About \\S+ ${title}`) })).toBeVisible();

  // The rest of the task is a tab away, as it was, and the chat is in the list on the Chat page.
  await showTab(task, "Overview");
  await expect(task.getByRole("region", { name: "Approval request" })).toBeVisible();
  await page.goto("/#/chat");
  await expect(page.getByRole("link", { name: text }).first()).toBeVisible();
});

test("a long message has the whole width of the box, and a short one stays on one line with the buttons", async ({ page }) => {
  await page.goto("/#/chat");
  const box = page.getByRole("textbox", { name: /^Message to/ });
  const attachFiles = page.getByRole("button", { name: "Attach files" });
  const place = async () => ({ box: (await box.boundingBox())!, attach: (await attachFiles.boundingBox())! });

  await box.fill("Is the rent paid?");
  const short = await place();
  expect(short.box.height).toBeLessThan(48);
  expect(short.box.x).toBeGreaterThan(short.attach.x);

  await box.fill(Array.from({ length: 40 }, (_, i) => `${i + 1}. A line of a long request, with what the agent should do.`).join("\n"));
  const long = await place();
  expect(long.box.width).toBeGreaterThan(short.box.width + 100);
  // The buttons are under the text, and it scrolls before it takes more than half of the window.
  expect(long.attach.y).toBeGreaterThanOrEqual(long.box.y + long.box.height);
  expect(long.box.height).toBeLessThanOrEqual(page.viewportSize()!.height / 2 + 1);

  await box.fill("");
  expect((await place()).box.height).toBeLessThan(48);
});
