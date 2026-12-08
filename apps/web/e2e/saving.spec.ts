import { expect, test, type Page } from "@playwright/test";

// Tasks of the demo company that wait for approval. A retry of a test that already decided one takes the next.
const WAITING = ["Post invoice from Shree Balaji Packaging", "Prepare vendor payment run", "Create purchase order for reorder items"];
// Never decided by a test: its request is used to show what happens when a save fails.
const LEFT_WAITING = "Approve 3 leave requests";

async function openTask(page: Page, title: string) {
  await page.getByRole("button", { name: title, exact: true }).first().click();
  const drawer = page.getByRole("dialog", { name: new RegExp(title) });
  await expect(drawer).toBeVisible();
  return { drawer, request: drawer.getByRole("region", { name: "Approval request" }) };
}

test("an approval is saved: it is still decided after the page loads again", async ({ page }, testInfo) => {
  const title = WAITING[testInfo.retry % WAITING.length]!;
  await page.goto("/#/board");

  const { drawer, request } = await openTask(page, title);
  await expect(request).toBeVisible();
  await request.getByRole("textbox").fill("Matches the purchase order");
  await request.getByRole("button", { name: "Approve" }).click();

  await expect(page.getByText(`Approved: ${title}`)).toBeVisible();
  await expect(request).toBeHidden();
  await expect(drawer.getByText(/Approved by Meera Kulkarni.*Matches the purchase order/)).toBeVisible();
  // Approved, the agent goes on with the task and finishes it: wait for that, so the task is in one known place.
  await expect(drawer.getByText("Task completed")).toBeVisible({ timeout: 20_000 });

  await page.reload();

  await page.getByRole("button", { name: /^Completed \d+$/ }).click();
  const again = await openTask(page, title);
  // The log comes from the server now, and it holds the decision.
  await expect(again.drawer.getByText(/Approved by Meera Kulkarni.*Matches the purchase order/)).toBeVisible();
  await expect(again.request).toBeHidden();
});

test("a new task is saved: it is on the board after the page loads again", async ({ page }) => {
  const title = `Reconcile petty cash ${Date.now()}`;
  await page.goto("/#/board");

  await page.getByRole("button", { name: "New task" }).click();
  const form = page.getByRole("dialog", { name: "Add a task" });
  await form.getByLabel("What should the agent do?").fill(title);
  await form.getByRole("button", { name: "Add task" }).click();

  await expect(page.getByText(`Task added to the queue: ${title}`)).toBeVisible();
  await expect(form).toBeHidden();

  await page.reload();

  const { drawer } = await openTask(page, title);
  // The server gave it a reference and wrote the first line of its log.
  await expect(drawer).toHaveAccessibleName(/^Task [A-Z]{2,4}-\d+: /);
  await expect(drawer.getByText("Task created by Meera Kulkarni")).toBeVisible();
});

test("a decision that could not be saved is put back, with the reason", async ({ page }) => {
  await page.route("**/api/v1/approvals/*/decision", (route) =>
    route.fulfill({
      status: 500,
      contentType: "application/problem+json",
      body: JSON.stringify({
        type: "/problems/internal-error",
        title: "Internal error",
        status: 500,
        detail: "Something went wrong on our side. Try again in a moment.",
      }),
    }),
  );
  await page.goto("/#/board");

  const { request } = await openTask(page, LEFT_WAITING);
  await request.getByRole("button", { name: "Approve" }).click();

  await expect(page.getByText("Something went wrong on our side. Try again in a moment.")).toBeVisible();
  // The request is open again, so the person can try once more.
  await expect(request.getByRole("button", { name: "Approve" })).toBeVisible();
});

test("a chat message is saved with the agent's reply: both are there after the page loads again", async ({ page }) => {
  const text = `Chase the overdue invoices ${Date.now()}`;
  await page.goto("/#/chat");

  await page.getByRole("group", { name: "Send to" }).getByRole("button").first().click();
  await page.getByLabel("Message to your agents").fill(text);
  await page.getByRole("button", { name: "Send", exact: true }).click();

  // The new chat opens, with what the server stored.
  await expect(page).toHaveURL(/#\/chat\/.+/);
  await expect(page.getByText(text).first()).toBeVisible();
  await expect(page.getByText("Got it. I've added this to my queue.")).toBeVisible();

  await page.reload();

  await expect(page.getByText("Got it. I've added this to my queue.")).toBeVisible();
  await expect(page.getByText(text).first()).toBeVisible();
});
