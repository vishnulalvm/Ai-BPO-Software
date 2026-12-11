import type { Page } from "@playwright/test";

/**
 * Chooses who a new message is for in the composer's list of agents: the agent with this name, or the first one.
 * Gives the name of the agent chosen. The list stays open; sending closes it.
 */
export async function chooseAgent(page: Page, name?: string): Promise<string> {
  await page.locator('[aria-haspopup="listbox"]').click();
  const list = page.getByRole("listbox", { name: "Agents" });
  const option = name ? list.getByRole("option", { name: new RegExp(`^${name}`) }) : list.getByRole("option").first();
  // An option is the agent's name and a line about it: the name comes first.
  const chosen = (await option.locator(".truncate").first().innerText()).trim();
  await option.click();
  return chosen;
}
