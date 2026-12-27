import { expect, test, type Page } from "@playwright/test";
import { API_URL } from "./env";
import { shown } from "./task";

/** How long a run of a few steps may take: the worker gives each working step a second (see `workerEnv`). */
const RUN = { timeout: 20_000 };
/** Not a real key. The stand-in model (e2e/model.mjs) accepts keys that begin like this one. */
const KEY = "sk-e2e-a-key-of-the-companys-own-7Qx4";

async function addTask(page: Page, title: string) {
  await page.goto("/#/board");
  await page.getByRole("button", { name: "New task" }).click();
  const form = page.getByRole("dialog", { name: "Add a task" });
  await form.getByLabel("What should the agent do?").fill(title);
  // Works alone: nothing in its workflow waits for a person.
  await form.getByLabel("Agent", { exact: true }).selectOption({ label: "Sales Operations Agent" });
  await form.getByRole("button", { name: "Add task" }).click();
  await expect(page.getByText(`Task added to the queue: ${title}`)).toBeVisible();
  await page.getByRole("button", { name: title, exact: true }).first().click();
  const drawer = page.getByRole("dialog", { name: new RegExp(title) });
  await expect(drawer).toBeVisible();
  return drawer;
}

const claudeRow = (page: Page) => page.getByRole("listitem").filter({ has: page.getByText("Claude", { exact: true }) });

// The demo company lets Opsdesk pay its providers. Put that back whatever the test did: a later run of the
// other tests on the same servers needs agents that can work.
test.afterAll(async ({ request }) => {
  const me = await (await request.get(`${API_URL}/api/v1/me`)).json();
  const headers = { "X-Company-ID": me.memberships[0].company.id as string };
  await request.delete(`${API_URL}/api/v1/providers/claude/key`, { headers });
  const settings = await (await request.get(`${API_URL}/api/v1/settings`, { headers })).json();
  await request.patch(`${API_URL}/api/v1/settings`, { headers, data: { version: settings.version, billingMode: "managed" } });
});

test("a company that pays its provider itself saves its key once, and its agents work with it", async ({ page }) => {
  const stamp = Date.now();

  await page.goto("/#/settings?section=billing");
  await page.getByRole("radio", { name: /Bring your own key/ }).check();
  await page.getByRole("button", { name: "AI providers" }).click();
  const claude = claudeRow(page);
  await expect(claude.getByText("Not ready. Add your Claude API key.")).toBeVisible();

  // Without a key, an agent that uses Claude cannot do its steps. The task stops at the first one and says why.
  const waiting = `Score the leads without a key ${stamp}`;
  const without = await addTask(page, waiting);
  const why = without.getByRole("region", { name: "Why this task stopped" });
  await expect(why.getByText("This company has no Claude API key. Add one in Settings, AI providers.")).toBeVisible(RUN);

  await page.goto("/#/settings?section=providers");
  await page.reload();
  await claude.getByLabel("Claude API key", { exact: true }).fill(KEY);
  await claude.getByRole("button", { name: "Save key" }).click();
  await expect(claude.getByText(/Your key ends in 7Qx4/)).toBeVisible();
  await expect(claude.getByText("Ready for agents.")).toBeVisible();
  await expect(claude.getByLabel("Claude API key", { exact: true })).toBeHidden();

  // It is saved, and the server does not give it back: only its last characters.
  const sent: string[] = [];
  page.on("response", async (response) => {
    if (response.url().includes("/api/v1/")) sent.push(await response.text().catch(() => ""));
  });
  await page.reload();
  await expect(claude.getByText(/Your key ends in 7Qx4/)).toBeVisible();
  expect(await page.content()).not.toContain(KEY);
  expect(sent.join("\n")).not.toContain(KEY);

  // With the key, the agent's model does the work.
  const withKey = await addTask(page, `Score the leads with a key ${stamp}`);
  await shown(withKey, "Read the task and noted what it asks for.", { ...RUN });
  await shown(withKey, "Task completed", { ...RUN });

  // The one that stopped goes on from the step it stopped at, once a person says so.
  await withKey.getByRole("button", { name: "Close task details" }).click();
  await page.getByRole("button", { name: waiting, exact: true }).first().click();
  await why.getByRole("button", { name: "Retry" }).click();
  await shown(without, "Task completed", { ...RUN });

  await page.goto("/#/settings?section=providers");
  await page.reload();
  await claude.getByRole("button", { name: "Remove the Claude API key" }).click();
  await page.getByRole("dialog", { name: "Remove the Claude API key?" }).getByRole("button", { name: "Remove key" }).click();
  await expect(claude.getByLabel("Claude API key", { exact: true })).toBeVisible();
  await expect(claude.getByText("Not ready. Add your Claude API key.")).toBeVisible();
});
