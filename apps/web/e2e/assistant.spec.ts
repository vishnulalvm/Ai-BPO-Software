import { expect, test, type Page } from "@playwright/test";

/**
 * The Opsdesk assistant: a person writes in the chat without choosing an agent, and Opsdesk itself answers.
 * It reads the whole company, and a change it proposes is done only when the person confirms the card under
 * its answer. It answers through the stand-in model (e2e/model.mjs): "Move the company to <place>" makes it
 * propose that location, and a message with "overview" in it is answered with what it was told about the
 * company. Change both together.
 */

const box = (page: Page) => page.getByLabel("Message to the Opsdesk assistant");
const send = (page: Page) => page.getByRole("button", { name: "Send", exact: true }).click();
const location = (page: Page) => page.getByLabel("Location", { exact: true });

/** Asks the assistant, on the Chat page, to move the company, and gives the card of the change it proposes. */
async function proposeMove(page: Page, place: string) {
  await page.goto("/#/chat");
  await box(page).fill(`Move the company to ${place}`);
  await send(page);
  await expect(page).toHaveURL(/#\/chat\/.+/);
  await expect(page.getByText("I propose that change. Nothing happens until you confirm it below.")).toBeVisible();
  const card = page.getByRole("article", { name: "Change the company profile" });
  await expect(card.locator("ins")).toContainText(place);
  return card;
}

test("the assistant is asked from any page, and answers from what the company holds", async ({ page }) => {
  await page.goto("/#/board");
  await page.getByRole("button", { name: "Ask Opsdesk" }).click();
  const side = page.getByRole("dialog", { name: "Chat with the Opsdesk assistant" });

  await side.getByLabel("Message to the Opsdesk assistant").fill("Give me an overview.");
  await side.getByRole("button", { name: "Send", exact: true }).click();

  // The page behind is still the board, and the answer names the company it was told about.
  await expect(side.getByText(/^Company: Northstar Distribution/)).toBeVisible();
  await expect(side.getByText(/^Tasks in all: \d+/)).toBeVisible();
  await expect(page).toHaveURL(/#\/board/);
});

test("a change the assistant proposes is done when the person confirms it, and not before", async ({ page }) => {
  await page.goto("/#/settings?section=company");
  const before = await location(page).inputValue();
  const place = `Kochi ${Date.now()}`;

  const card = await proposeMove(page, place);
  await expect(card.getByText("Nothing changes until you confirm.")).toBeVisible();

  // Proposed is not done: the profile says what it said.
  await page.goto("/#/settings?section=company");
  await expect(location(page)).toHaveValue(before);

  await page.goBack();
  await card.getByRole("button", { name: "Confirm" }).click();
  await expect(card.getByText("Changed the company profile.")).toBeVisible();
  await expect(card.getByRole("button", { name: "Confirm" })).toBeHidden();
  await card.getByRole("link", { name: "Open the company profile" }).click();
  await expect(location(page)).toHaveValue(place);

  // A change that is dismissed is never done. Then the company is put back where it was.
  const second = await proposeMove(page, `Mysuru ${Date.now()}`);
  await second.getByRole("button", { name: "Dismiss" }).click();
  await expect(second.getByText("Dismissed. Nothing was changed.")).toBeVisible();
  const back = await proposeMove(page, before);
  await back.getByRole("button", { name: "Confirm" }).click();
  await expect(back.getByText("Changed the company profile.")).toBeVisible();
  await page.goto("/#/settings?section=company");
  await expect(location(page)).toHaveValue(before);
});
