import { expect, test, type Locator } from "@playwright/test";
import { shown } from "./task";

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

  await shown(drawer, /^[1-9]\d*\s+events?$/);
  await shown(drawer, "Task created from invoice batch");
  await expect(drawer.getByText("Loading the log…")).toBeHidden();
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
  await expect(page.getByRole("heading", { name: "How can Opsdesk help?" })).toBeVisible();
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

test("a page moves in when it is opened for the first time, and is simply there after that", async ({ page }) => {
  await page.addInitScript(() => {
    const played: string[] = [];
    Object.assign(window, { played });
    document.addEventListener("animationstart", (e) => played.push(e.animationName), true);
  });
  /** How many things have moved in since this was last asked, once nothing is moving in any more. */
  const movedIn = async () => {
    await expect(page.locator("[data-entering]")).toHaveCount(0);
    return page.evaluate(() => {
      const { played } = window as unknown as { played: string[] };
      return played.splice(0).filter((name) => name === "rise-in" || name === "fade-in").length;
    });
  };
  const tabs = page.getByRole("navigation", { name: "Main" });
  const open = async (tab: string, shows: Locator) => {
    await tabs.getByRole("link", { name: tab }).click();
    await expect(shows).toBeVisible();
  };
  const board = page.getByRole("button", { name: /^All tasks/ });
  const agents = page.getByRole("heading", { name: "Agents", level: 1 });

  await page.goto("/#/board");
  await expect(board).toBeVisible();
  expect(await movedIn()).toBeGreaterThan(0);
  await open("Agents", agents);
  expect(await movedIn()).toBeGreaterThan(0);

  await open("Board", board);
  await open("Agents", agents);
  expect(await movedIn()).toBe(0);
});
