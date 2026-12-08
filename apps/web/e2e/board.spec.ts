import { expect, test } from "@playwright/test";

// From the demo company the API is seeded with.
const TASK = "Post invoice from Shree Balaji Packaging";

test("the board shows the company's tasks from the API", async ({ page }) => {
  await page.goto("/#/board");

  await expect(page.getByRole("link", { name: "Northstar Distribution, go to chat" })).toBeVisible();
  await expect(page.getByRole("button", { name: TASK, exact: true }).first()).toBeVisible();
});

test("opening a task loads its log", async ({ page }) => {
  await page.goto("/#/board");
  await page.getByRole("button", { name: TASK, exact: true }).first().click();

  const drawer = page.getByRole("dialog", { name: new RegExp(TASK) });
  await expect(drawer).toBeVisible();
  // The reference people quote, not the database id.
  await expect(drawer).toHaveAccessibleName(/^Task [A-Z]{2,4}-\d+: /);

  await expect(drawer.getByText(/^[1-9]\d*\s+events?$/)).toBeVisible();
  await expect(drawer.getByText("Task created from invoice batch", { exact: false })).toBeVisible();
  await expect(drawer.getByText("Loading the log…")).toBeHidden();
});

test("an operations manager approves a pending invoice from the board", async ({ page }) => {
  await page.goto("/#/board");
  await page.getByRole("button", { name: TASK, exact: true }).first().click();

  const drawer = page.getByRole("dialog", { name: new RegExp(TASK) });
  const request = drawer.getByRole("region", { name: "Approval request" });
  await expect(request).toBeVisible();
  await request.getByRole("textbox").fill("Matches the purchase order");
  await request.getByRole("button", { name: "Approve" }).click();

  await expect(page.getByText(`Approved: ${TASK}`)).toBeVisible();
  await expect(request).toBeHidden();
  await expect(drawer.getByText(/Approved by Meera Kulkarni.*Matches the purchase order/)).toBeVisible();
});

test("every screen opens with the company's data", async ({ page }) => {
  await page.goto("/#/agents");
  await expect(page.getByRole("heading", { name: "Agents", level: 1 })).toBeVisible();
  await expect(page.getByRole("link", { name: /Accounts/ }).first()).toBeVisible();

  await page.goto("/#/settings?section=team");
  await expect(page.getByRole("list", { name: "Members" }).getByText("Meera Kulkarni")).toBeVisible();

  await page.goto("/#/settings?section=billing");
  await expect(page.getByText(/actions used/)).toBeVisible();

  await page.goto("/#/chat");
  await expect(page.getByRole("heading", { name: "What should your agents work on?" })).toBeVisible();
});

test("a failed load says what happened and recovers on the next try", async ({ page }) => {
  // The API is unreachable for the task list.
  await page.route("**/api/v1/tasks*", (route) => route.abort());
  await page.goto("/#/board");

  const alert = page.getByRole("alert");
  // The app tries 3 times before it gives up.
  await expect(alert).toContainText("We couldn't load Northstar Distribution", { timeout: 20_000 });
  await expect(alert).toContainText("We couldn't reach the server. Check your connection and try again.");

  await page.unroute("**/api/v1/tasks*");
  await page.getByRole("button", { name: "Try again" }).click();

  await expect(page.getByRole("button", { name: TASK, exact: true }).first()).toBeVisible();
});
