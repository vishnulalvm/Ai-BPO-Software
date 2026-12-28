import { expect, test } from "@playwright/test";
import { shown } from "./task";

/**
 * The agent hierarchy: an owner takes the chart Opsdesk suggests, switches it on and gives the manager a task.
 * The stand-in model (e2e/model.mjs) splits a task whose title begins with "Split" between two of the agents
 * that report to it, the second after the first, sends the first back once, and puts their reports together.
 * Change both together.
 */

test.describe.configure({ mode: "serial" });

/** The manager, its two parts and the reports: several runs, one after the other. */
const RUN = { timeout: 60_000 };
const MANAGER = "Operations Manager";

test("agents are arranged in a hierarchy, and work on a task in order: one waits, one is corrected, the manager puts it together", async ({
  page,
}) => {
  test.setTimeout(180_000);
  // Agents work together through the hierarchy: a company that has no flow is not shown that there are any.
  await page.goto("/#/agents");
  await expect(page.getByRole("button", { name: "Set up hierarchy" })).toBeVisible();
  await expect(page.getByRole("button", { name: "Flows" })).toHaveCount(0);
  await page.getByRole("button", { name: "Set up hierarchy" }).click();

  // Suggested is not created.
  await expect(page.getByText(/This is a suggestion/)).toBeVisible();
  const manager = page.getByRole("group", { name: `${MANAGER}, Manager` });
  await expect(manager).toContainText("New, created when you save");

  // A card dropped on another one reports to it, which makes that one a lead.
  const from = (await page.getByRole("group", { name: "Dispatch Agent, Agent" }).boundingBox())!;
  const to = (await page.getByRole("group", { name: "Inventory Agent, Agent" }).boundingBox())!;
  await page.mouse.move(from.x + from.width / 2, from.y + 12);
  await page.mouse.down();
  await page.mouse.move(to.x + to.width / 2, to.y + 20, { steps: 12 });
  await page.mouse.up();
  await expect(page.getByRole("group", { name: "Inventory Agent, Lead" })).toContainText(/1\sreport/);
  await page.waitForTimeout(400);
  await page.screenshot({ path: "test-results/hierarchy-dragged.png" });
  await page.getByRole("button", { name: "Save and switch on" }).click();
  await expect(page.getByText("Hierarchy switched on")).toBeVisible();
  await expect(manager).toContainText(/\d\sreports/);
  await expect(page.getByRole("button", { name: "Save changes" })).toHaveCount(0);

  const title = `Split the month end ${Date.now()}`;
  await page.goto("/#/board");
  await page.getByRole("button", { name: "New task" }).click();
  const form = page.getByRole("dialog", { name: "Add a task" });
  await form.getByLabel("What should the agent do?").fill(title);
  await form.getByLabel("Agent", { exact: true }).selectOption({ label: MANAGER });
  await form.getByRole("button", { name: "Add task" }).click();

  // On the board: both parts are there, and the second waits for the agent that does the first.
  const second = page.locator("article").filter({ has: page.getByRole("button", { name: `Part 2 of ${title}`, exact: true }) });
  await expect(second).toContainText(/Waits for \S/, RUN);
  await second.scrollIntoViewIfNeeded();
  await page.waitForTimeout(400); // the card has come in
  await page.screenshot({ path: "test-results/hierarchy-waits.png" });
  await page.getByRole("button", { name: title, exact: true }).first().click();

  const drawer = page.getByRole("dialog", { name: new RegExp(title) });
  await expect(drawer.getByText("2 of 2 reported")).toBeVisible(RUN);
  await expect(drawer.getByText(/The stand-in model put 2 reports together/)).toBeVisible(RUN);
  await shown(drawer, "Task completed", { ...RUN });

  // The first part was sent back once, and the one that builds on it was then done again by itself.
  await drawer.getByRole("tab", { name: /^Overview/ }).click();
  const first = drawer.getByRole("button", { name: new RegExp(`Part 1 of ${title}.*sent back once`) });
  await expect(first).toBeVisible();
  await drawer.getByRole("heading", { name: "Parts given to the team" }).scrollIntoViewIfNeeded();
  await page.screenshot({ path: "test-results/hierarchy-parts.png" });
  await drawer.getByRole("button", { name: new RegExp(`Part 2 of ${title}.* after \\S+`) }).click();
  const last = page.getByRole("dialog", { name: new RegExp(`Part 2 of ${title}`) });
  await shown(last, "Done again, because what it builds on is corrected");

  // A part is a task of its own, and leads back.
  await last.getByRole("tab", { name: /^Overview/ }).click();
  await last.getByRole("button", { name: /Part 1 of .* its result is used here/ }).click();
  const part = page.getByRole("dialog", { name: new RegExp(`Part 1 of ${title}`) });
  await expect(part.getByRole("button", { name: /gets the report/ })).toBeVisible();

  await page.keyboard.press("Escape");
  // Off again, for the tests that follow: every agent works alone, and the chart is kept.
  await page.goto("/#/agents?view=hierarchy");
  await page.getByRole("button", { name: "Hierarchy options" }).click();
  await page.getByRole("menuitem", { name: /^Switch off the hierarchy/ }).click();
  await expect(page.getByText("Hierarchy switched off")).toBeVisible();
  await expect(page.getByRole("button", { name: "Set up hierarchy" })).toBeVisible();
});

test("a hierarchy is described in the chat: a team with its lead, and a change to who reports to whom", async ({ page }) => {
  test.setTimeout(45_000);
  const stamp = Date.now();
  const lead = `Store Lead ${stamp}`;
  const shelf = `Shelf Agent ${stamp}`;

  // The team designer proposes the agents and their lead.
  await page.goto("/#/chat?to=designer");
  await page.getByLabel("Message to the team designer").fill(`Propose a team with a lead for our store ${stamp}.`);
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await expect(page.getByText(/I propose a lead and two agents that report to it/)).toBeVisible();
  await page.getByRole("link", { name: /Review the proposed team/ }).click();
  const chart = page.getByRole("region", { name: "Who reports to whom" });
  await expect(chart.getByRole("listitem")).toHaveCount(3);
  await expect(chart).toContainText("switches the agent hierarchy on");
  await page.getByRole("button", { name: /^Create 3\sagents$/ }).click();
  await page.getByRole("link", { name: "See who reports to whom" }).click();
  await expect(page.getByRole("group", { name: `${lead}, Lead` })).toContainText(/2\sreports/);

  // The assistant, asked beside the chart, proposes a change. The chart follows once it is confirmed.
  await page.getByRole("button", { name: "Describe it in chat" }).click();
  const side = page.getByRole("dialog", { name: "Chat with the Opsdesk assistant" });
  await side.getByLabel("Message to the Opsdesk assistant").fill(`Put the Dispatch Agent under the ${lead}`);
  await side.getByRole("button", { name: "Send", exact: true }).click();
  const card = side.getByRole("article", { name: "Change the agent hierarchy" });
  await expect(card.locator("ins").last()).toContainText("Dispatch Agent");
  await expect(page.getByRole("group", { name: `${lead}, Lead`, includeHidden: true })).toContainText(/2\sreports/);
  await card.getByRole("button", { name: "Confirm" }).click();
  await expect(card.getByText(/^Saved the agent hierarchy\./)).toBeVisible();
  await expect(page.getByRole("group", { name: `${lead}, Lead`, includeHidden: true })).toContainText(/3\sreports/);
  await expect(page.getByRole("group", { name: `${shelf}, Agent`, includeHidden: true })).toBeVisible();

  await side.getByRole("button", { name: /^Close/ }).click();
  await page.getByRole("button", { name: "Hierarchy options" }).click();
  await page.getByRole("menuitem", { name: /^Switch off the hierarchy/ }).click();
  await expect(page.getByText("Hierarchy switched off")).toBeVisible();
});
