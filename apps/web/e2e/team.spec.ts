import { expect, test } from "@playwright/test";
import { shown } from "./task";

/**
 * The team designer: a person asks for a team in a chat, reads what was proposed, changes it and creates
 * the agents, and a task then runs through them. The designer answers through the stand-in model
 * (e2e/model.mjs): a message with "propose" in it makes it propose two agents, named after the number in
 * the message, of which the first passes its work to the second. Change both together.
 */

/** How long a run of a few steps may take: the worker gives each working step a second (see `workerEnv`). */
const RUN = { timeout: 30_000 };

test("the team designer proposes a team, a person changes and creates it, and a task runs through it", async ({ page }) => {
  const stamp = Date.now();
  const intake = `Invoice Intake Agent ${stamp}`;
  const payment = `Payment Agent ${stamp}`;
  const payables = `Payables Agent ${stamp}`;

  // From the list of agents to the designer, which asks before it proposes.
  await page.goto("/#/agents");
  await page.getByRole("button", { name: "Design a team" }).click();
  const message = page.getByLabel("Message to the team designer");
  await message.fill("We are a wholesaler of packaging.");
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await expect(page).toHaveURL(/#\/chat\/.+/);
  await expect(page.getByText("Which work repeats every week in your company?")).toBeVisible();

  // A follow-up in the same chat goes to the designer again.
  await message.fill(`Supplier invoices. Propose a team ${stamp}.`);
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await expect(page.getByText(/I propose two agents/)).toBeVisible();

  // Proposed is not created: the company has neither agent yet.
  await page.getByRole("link", { name: /Review the proposed team/ }).click();
  await expect(page.getByRole("heading", { name: "Proposed team" })).toBeVisible();
  await expect(page.getByText("An owner approves every payment.")).toBeVisible();
  await expect(page.getByRole("heading", { name: intake })).toBeVisible();

  // A person changes what does not fit. The agent that passes its work on follows the new name.
  const second = page.getByRole("listitem").filter({ has: page.getByRole("heading", { name: payment }) });
  await second.getByLabel("Name").fill(payables);
  const first = page.getByRole("listitem").filter({ has: page.getByRole("heading", { name: intake }) });
  await expect(first.getByLabel("When it is done")).toHaveValue(payables);
  await page.getByRole("button", { name: "Save changes" }).click();
  await expect(page.getByText("Changes saved")).toBeVisible();

  await page.getByRole("button", { name: /^Create 2\sagents$/ }).click();
  await expect(page.getByRole("heading", { name: /2\sagents created from this team/ })).toBeVisible();
  await expect(page.getByRole("link", { name: new RegExp(payables) })).toBeVisible();

  // They are agents like any other, in the list and on the board.
  await page.goto("/#/agents");
  await expect(page.getByRole("link", { name: intake })).toBeVisible();
  await expect(page.getByRole("link", { name: payables })).toBeVisible();

  // A task given to the first one is passed on to the second, which finishes it.
  const title = `Pay Shree Packaging ${stamp}`;
  await page.goto("/#/board");
  await page.getByRole("button", { name: "New task" }).click();
  const form = page.getByRole("dialog", { name: "Add a task" });
  await form.getByLabel("What should the agent do?").fill(title);
  await form.getByLabel("Agent", { exact: true }).selectOption({ label: intake });
  await form.getByRole("button", { name: "Add task" }).click();
  await page.getByRole("button", { name: title, exact: true }).first().click();
  const drawer = page.getByRole("dialog", { name: new RegExp(title) });
  await shown(drawer, `Started by ${payables}`, { ...RUN });
  await shown(drawer, "Task completed", { ...RUN });
});
