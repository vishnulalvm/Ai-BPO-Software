import { expect, test, type Page } from "@playwright/test";
import { attach, invoice } from "./files";

/**
 * Agents answer through the stand-in model (e2e/model.mjs), which the API reaches the way it reaches Claude.
 * What it says follows from the message: change both together. A message that asks for work creates a task
 * that agents then run, so that test is in engine.spec.ts.
 */

/** Starts a chat with the first agent in the list and gives the name of that agent. */
async function ask(page: Page, text: string): Promise<string> {
  await page.goto("/#/chat");
  const first = page.getByRole("group", { name: "Send to" }).getByRole("button").first();
  const agent = (await first.innerText()).trim();
  await first.click();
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

  await page.reload();

  await expect(page.getByText(`You wrote: “${text}”`)).toBeVisible();
  await expect(page.getByText(text).first()).toBeVisible();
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
  await page.getByRole("group", { name: "Send to" }).getByRole("button").first().click();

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
