import { expect, test, type Page } from "@playwright/test";

/**
 * Improvements: an agent reports that its description should read differently, nothing changes until a person
 * accepts that in Settings, and then the agent works by the new description. The agents answer through the
 * stand-in model (e2e/model.mjs): a message that begins with "Your description should say" makes it report an
 * improvement with the rest of the message as its new description, and one that begins with "What is your
 * job" is answered with the job it was told. Change both together.
 */

/** Starts a chat with the first agent in the list. */
async function ask(page: Page, text: string) {
  await page.goto("/#/chat");
  await page.getByRole("group", { name: "Send to" }).getByRole("button").first().click();
  await page.getByLabel("Message to your agents").fill(text);
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await expect(page).toHaveURL(/#\/chat\/.+/);
}

test("an agent reports that its description should change, and it changes once a person accepts", async ({ page }) => {
  const better = `Check every invoice against its order ${Date.now()}.`;

  await ask(page, `Your description should say ${better}`);
  await expect(page.getByText("I reported that. Someone decides about it under Settings, Improvements.")).toBeVisible();

  // A report is not a change: the agent's job is what it was.
  await ask(page, "What is your job for now?");
  await expect(page.getByText(/^Your job: /)).toBeVisible();
  await expect(page.getByText(new RegExp(`^Your job: .*${better}`))).toBeHidden();

  // It waits in Settings, with the description the agent has now beside the one it suggests.
  await page.goto("/#/settings?section=improvements");
  const waiting = page.getByRole("list", { name: "Suggestions that wait" }).getByRole("listitem").filter({ hasText: better });
  await expect(waiting.getByText("Agent's description")).toBeVisible();
  await expect(waiting.getByText("Description now", { exact: true })).toBeVisible();
  await expect(waiting.getByText("Suggested description", { exact: true })).toBeVisible();
  await waiting.getByLabel("Comment (optional)").fill("Agreed.");
  await waiting.getByRole("button", { name: /^Accept/ }).click();

  const decided = page.getByRole("list", { name: "Decided suggestions" }).getByRole("listitem").filter({ hasText: better });
  await expect(decided.getByText(/Accepted by .*description was changed\. “Agreed\.”/)).toBeVisible();

  // Accepted, the agent is told its new description with its next answer.
  await ask(page, "What is your job at last?");
  await expect(page.getByText(new RegExp(`^Your job: .*${better}`))).toBeVisible();
});
