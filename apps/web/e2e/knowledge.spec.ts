import { expect, test, type Page } from "@playwright/test";

/**
 * The company's knowledge: a note a person writes reaches the agents, and a note an agent suggests reaches
 * nobody until a person approves it. The agents answer through the stand-in model (e2e/model.mjs): a message
 * that begins with "What do you know" is answered with the notes the model was given, and one that begins
 * with "Remember" makes it suggest a note. Change both together.
 */

/** Starts a chat with the first agent in the list. */
async function ask(page: Page, text: string) {
  await page.goto("/#/chat");
  await page.getByRole("group", { name: "Send to" }).getByRole("button").first().click();
  await page.getByLabel("Message to your agents").fill(text);
  await page.getByRole("button", { name: "Send", exact: true }).click();
  await expect(page).toHaveURL(/#\/chat\/.+/);
}

const row = (page: Page, title: string) => page.getByRole("listitem").filter({ hasText: title });

async function remove(page: Page, title: string) {
  await page.getByRole("button", { name: `Edit “${title}”` }).click();
  await page.getByRole("button", { name: "Remove note" }).click();
  await page.getByRole("dialog").getByRole("button", { name: "Remove note" }).click();
  await expect(page.getByRole("button", { name: `Edit “${title}”` })).toBeHidden();
}

test("a note a person writes is given to the agents, and one an agent suggests waits for approval", async ({ page }) => {
  const stamp = Date.now();
  const title = `Paying vendors ${stamp}`;
  const rule = `Vendors are paid within 30 days of invoice ${stamp}.`;
  const learned = `Meera approves payments above 50,000 rupees ${stamp}.`;

  await page.goto("/#/settings?section=knowledge");
  await page.getByRole("button", { name: "Add note" }).click();
  const dialog = page.getByRole("dialog", { name: "Add a note" });
  await dialog.getByLabel("Title").fill(title);
  await dialog.getByLabel("Note").fill(rule);
  await dialog.getByRole("button", { name: "Add note" }).click();
  await expect(row(page, title).getByText(/Every agent\. Written by .*Not given to an agent yet\./)).toBeVisible();

  // The agent has the note with its next answer.
  await ask(page, `What do you know about paying vendors ${stamp}?`);
  await expect(page.getByText(`${title}: ${rule}`)).toBeVisible();

  // What the agent is told to remember is only a suggestion: the next answer does not have it.
  await ask(page, `Remember that ${learned}`);
  await expect(page.getByText("I suggested a note for that. It counts once it is approved.")).toBeVisible();
  await ask(page, `What do you know now ${stamp}?`);
  await expect(page.getByText(`${title}: ${rule}`)).toBeVisible();
  await expect(page.getByText(new RegExp(`: ${learned}`))).toBeHidden();

  // The suggestion waits in Settings, with where it came from. The note has been used meanwhile.
  await page.goto("/#/settings?section=knowledge");
  const waiting = page.getByRole("list", { name: "Suggested notes" }).getByRole("listitem").filter({ hasText: learned });
  await expect(waiting.getByText(/in a chat, .*For every agent\./)).toBeVisible();
  await expect(row(page, title).getByText(/Given to agents \d+\stimes?, last/)).toBeVisible();

  await waiting.getByRole("button", { name: /^Approve/ }).click();
  const approved = page.getByRole("list", { name: "Notes" }).getByRole("listitem").filter({ hasText: learned });
  await expect(approved.getByText(/Every agent\. Suggested by /)).toBeVisible();

  // Approved, it reaches the agents like any other note.
  await ask(page, `What do you know at last ${stamp}?`);
  await expect(page.getByText(new RegExp(`: ${learned}`))).toBeVisible();

  // Left as it was found: the other tests' agents are told nothing of these.
  await page.goto("/#/settings?section=knowledge");
  await remove(page, learned.slice(0, 60));
  await remove(page, title);
});
