import { expect, type Locator } from "@playwright/test";

type Tab = "Overview" | "Steps" | "Files" | "Activity" | "Chat";

/** Opens one tab of the open task. It starts on "Overview": the request to approve, the result and the apps. */
export async function showTab(drawer: Locator, name: Tab) {
  await drawer.getByRole("tab", { name: new RegExp(`^${name}`) }).click();
}

/**
 * Waits until the open task says these words, on whichever tab they are (a step's line is under "Steps", a
 * line of the log under "Activity"), and opens that tab. Words that must not be there are checked with
 * `showTab` and `toBeHidden`, on the tab where they would be.
 */
export async function shown(drawer: Locator, words: string | RegExp, { timeout, exact }: { timeout?: number; exact?: boolean } = {}) {
  const found = drawer.getByText(words, { exact }).first();
  await found.waitFor({ state: "attached", timeout });
  const panel = found.locator("xpath=ancestor::*[@role='tabpanel'][1]");
  if ((await panel.count()) && !(await panel.isVisible())) {
    await drawer.locator(`[id="${await panel.getAttribute("aria-labelledby")}"]`).click();
  }
  await expect(found).toBeVisible();
}
