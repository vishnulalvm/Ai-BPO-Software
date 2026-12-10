import { execFile } from "node:child_process";
import { fileURLToPath } from "node:url";
import { promisify } from "node:util";
import { expect, test, type Page } from "@playwright/test";
import { apiEnv } from "./env";

/** How long a run of a few steps may take: the worker gives each working step a second (see `workerEnv`). */
const RUN = { timeout: 20_000 };
const API = fileURLToPath(new URL("../../api", import.meta.url));
const run = promisify(execFile);

/** Sets the demo company's plan the way Opsdesk does: with the command, on the database under test. */
const plan = async (...words: string[]) =>
  (await run("uv", ["run", "python", "-m", "opsdesk_api.plan", "northstar", ...words], { cwd: API, env: { ...process.env, ...apiEnv } }))
    .stdout;

/** The plan the demo company is loaded with. */
const AS_LOADED = ["--name", "Growth", "--actions", "10000", "--at-limit", "continue"];

async function usedActions(page: Page): Promise<number> {
  const line = page.getByText(/actions used/);
  await expect(line).toContainText(/^[\d,]+ of [\d,]+ actions used$/);
  return Number((await line.innerText()).split(" ")[0]!.replaceAll(",", ""));
}

test.afterAll(async () => {
  await plan(...AS_LOADED);
});

test("a company's month is shown against its plan, and a plan that stops at its limit stops the agents", async ({ page }) => {
  await page.goto("/#/settings?section=billing");
  await expect(page.getByRole("heading", { name: "Usage and billing" })).toBeVisible();
  const terms = page.getByText(/Opsdesk sets the plan with you/);
  await expect(terms).toContainText("Growth plan. 10,000 agent actions a month. When they are used up, agents go on working.");
  await expect(page.getByRole("group", { name: /^Actions per day in / })).toBeVisible();
  const before = await usedActions(page);
  // The sample month the demo company is loaded with, and whatever the earlier tests had agents do.
  expect(before).toBeGreaterThanOrEqual(7420);

  // Opsdesk puts the company on a plan it has long used up. Every open window hears of it.
  await plan("--name", "Starter", "--actions", "100", "--at-limit", "stop");
  const stopped = page.getByRole("status").filter({ hasText: "This month's agent actions are used up." });
  await expect(stopped).toBeVisible();
  await expect(terms).toContainText("Starter plan. 100 agent actions a month. When they are used up, agents stop until the next month.");

  // A task now fails at its first step with the reason, not with a fault.
  await page.goto("/#/board");
  await expect(stopped).toBeVisible();
  const title = `Score the leads of ${Date.now()}`;
  await page.getByRole("button", { name: "New task" }).click();
  const form = page.getByRole("dialog", { name: "Add a task" });
  await form.getByLabel("What should the agent do?").fill(title);
  await form.getByLabel("Agent", { exact: true }).selectOption({ label: "Sales Operations Agent" });
  await form.getByRole("button", { name: "Add task" }).click();
  await page.getByRole("button", { name: title, exact: true }).first().click();
  const drawer = page.getByRole("dialog", { name: new RegExp(title) });
  // Said where the task failed, and under the step that did not start.
  await expect(drawer.getByText(/^This month's 100 agent actions are used up\. Agents work again from 1 /).first()).toBeVisible(RUN);

  // The plan is raised: the notice goes, and the same task runs to its end.
  await plan(...AS_LOADED);
  await expect(stopped).toBeHidden();
  await drawer.getByRole("button", { name: "Retry" }).click();
  await expect(drawer.getByText("Task completed")).toBeVisible(RUN);

  // What the task's steps used is in the month.
  await page.keyboard.press("Escape");
  await page.goto("/#/settings?section=billing");
  await expect.poll(() => usedActions(page)).toBeGreaterThan(before);
  await expect(page.getByRole("table", { name: /^Model calls in / })).toContainText("claude-sonnet-5-5");
});
