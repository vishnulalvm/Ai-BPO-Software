import { expect, test, type Browser, type Page } from "@playwright/test";
import { shown } from "./task";

/** How soon a change must show in another window after the server has saved it. */
const SOON = { timeout: 1000 };

// Tasks of the demo company that wait for approval, in the reverse of the order `saving.spec.ts` takes them:
// the two files run at the same time and must not decide the same request.
const WAITING = ["Create purchase order for reorder items", "Prepare vendor payment run", "Post invoice from Shree Balaji Packaging"];

/** A window of its own, as another person at another desk has: nothing shared with the other but the server. */
async function openBoard(browser: Browser): Promise<Page> {
  const context = await browser.newContext();
  const page = await context.newPage();
  await page.goto("/#/board");
  // Up to date and listening.
  await expect(page.getByRole("banner").getByRole("status").filter({ hasText: "Live" })).toBeAttached();
  return page;
}

/** Makes the page believe its tab was hidden or shown. A hidden tab holds no connection. */
const setHidden = (page: Page, hidden: boolean) =>
  page.evaluate((value) => {
    Object.defineProperty(document, "hidden", { configurable: true, get: () => value });
    document.dispatchEvent(new Event("visibilitychange"));
  }, hidden);

async function addTask(page: Page, title: string) {
  await page.getByRole("button", { name: "New task" }).click();
  const form = page.getByRole("dialog", { name: "Add a task" });
  await form.getByLabel("What should the agent do?").fill(title);
  await form.getByRole("button", { name: "Add task" }).click();
  // The server has saved it.
  await expect(page.getByText(`Task added to the queue: ${title}`)).toBeVisible();
}

const card = (page: Page, title: string) => page.getByRole("button", { name: title, exact: true }).first();

test("a task added in one window shows in another without a reload, and so does what happens to it there", async ({ browser }) => {
  const title = `Count the stock in bay 4 ${Date.now()}`;
  const [mine, theirs] = await Promise.all([openBoard(browser), openBoard(browser)]);

  await addTask(mine, title);

  await expect(card(theirs, title)).toBeVisible(SOON);

  // The other way round, with the task open in the first window.
  await card(mine, title).click();
  const myDrawer = mine.getByRole("dialog", { name: new RegExp(title) });
  await expect(myDrawer).toBeVisible();
  await card(theirs, title).click();
  const theirDrawer = theirs.getByRole("dialog", { name: new RegExp(title) });
  await theirDrawer.getByRole("button", { name: "Cancel task" }).click();
  await shown(theirDrawer, /Cancelled by Meera Kulkarni/);

  await shown(myDrawer, /Cancelled by Meera Kulkarni/, { ...SOON });
  // Nothing is left to cancel, so the button is gone.
  await expect(myDrawer.getByRole("button", { name: "Cancel task" })).toBeHidden();
});

test("an approval given in one window closes the request in another", async ({ browser }) => {
  const [mine, theirs] = await Promise.all([openBoard(browser), openBoard(browser)]);

  // The first request that still waits (a retry of this test finds the one before decided).
  let title = "";
  for (const candidate of WAITING) {
    await card(mine, candidate).click();
    const waits = await mine
      .getByRole("dialog", { name: new RegExp(candidate) })
      .getByRole("region", { name: "Approval request" })
      .isVisible();
    if (waits) {
      title = candidate;
      break;
    }
    await mine.keyboard.press("Escape");
  }
  expect(title, "a seeded task that still waits for approval").not.toBe("");

  await card(theirs, title).click();
  const theirDrawer = theirs.getByRole("dialog", { name: new RegExp(title) });
  const theirRequest = theirDrawer.getByRole("region", { name: "Approval request" });
  await expect(theirRequest).toBeVisible();
  const waitingBefore = Number.parseInt((await theirs.getByRole("link", { name: /waiting for you/ }).innerText()).trim(), 10);

  const myRequest = mine.getByRole("dialog", { name: new RegExp(title) }).getByRole("region", { name: "Approval request" });
  await myRequest.getByRole("textbox").fill("Checked against the order");
  await myRequest.getByRole("button", { name: "Approve" }).click();
  await expect(mine.getByText(`Approved: ${title}`)).toBeVisible();

  await expect(theirRequest).toBeHidden(SOON);
  await shown(theirDrawer, "Approved by Meera Kulkarni: “Checked against the order”", { ...SOON });
  // The header counts one request fewer. With one left it would still say so; with none the link is gone.
  const waitingLink = theirs.getByRole("link", { name: /waiting for you/ });
  if (waitingBefore > 1) await expect(waitingLink).toHaveText(new RegExp(`^${waitingBefore - 1} waiting for you$`), SOON);
  else await expect(waitingLink).toBeHidden(SOON);
});

test("a window that lost its connection says so, and catches up when it is back", async ({ browser }) => {
  const title = `Renew the fire licence ${Date.now()}`;
  const [mine, theirs] = await Promise.all([openBoard(browser), openBoard(browser)]);

  // The stream cannot be opened any more, and the one that is open closes (as it does when a tab is hidden).
  await theirs.route("**/api/v1/stream", (route) => route.abort());
  await setHidden(theirs, true);
  await setHidden(theirs, false);
  await expect(theirs.getByRole("banner").getByRole("status").filter({ hasText: "Reconnecting…" })).toBeVisible();
  await addTask(mine, title);
  await expect(card(theirs, title)).toBeHidden();

  await theirs.unroute("**/api/v1/stream");

  // The next try comes within a few seconds; what was missed arrives with it.
  await expect(card(theirs, title)).toBeVisible({ timeout: 40_000 });
  await expect(theirs.getByRole("banner").getByRole("status").filter({ hasText: "Live" })).toBeAttached();
});
