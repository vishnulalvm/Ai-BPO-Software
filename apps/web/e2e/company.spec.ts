import { expect, test } from "@playwright/test";
import { API_URL } from "./env";

/**
 * Deleting a company: an owner types its name in Settings, the company is gone, and the person is in their
 * other company. The test deletes a company it creates itself. Its name begins with "Zz", so that it comes
 * after the demo company in every list: the other tests open the first company they are given.
 */

const api = (path: string) => `${API_URL}/api/v1${path}`;

test("an owner deletes a company by typing its name, and is taken to the company they have left", async ({ page, request }) => {
  const name = `Zz Closing Traders ${Date.now()}`;
  const made = await request.post(api("/companies"), { data: { name } });
  expect(made.status()).toBe(201);
  const id = (await made.json()).company.id as string;
  // Open the app in the new company, as if it had been chosen in the company switcher.
  await page.addInitScript((company) => {
    if (!window.sessionStorage.getItem("chosen")) window.localStorage.setItem("opsdesk-company", company);
    window.sessionStorage.setItem("chosen", "yes");
  }, id);

  await page.goto("/#/settings?section=company");
  await expect(page.getByLabel("Company name")).toHaveValue(name);
  await page.getByRole("button", { name: "Delete company" }).click();
  const dialog = page.getByRole("dialog", { name: `Delete ${name}?` });
  const confirm = dialog.getByRole("button", { name: "Delete company" });
  await expect(confirm).toBeDisabled();
  await dialog.getByLabel("Type the company's name to confirm").fill(name);
  await confirm.click();

  // The person is in the company they have left, and the deleted one is in no list.
  await expect(page.getByText(`${name} was deleted`)).toBeVisible();
  await expect(page.getByLabel("Company name")).toHaveValue("Northstar Distribution");
  const me = await (await request.get(api("/me"))).json();
  expect(me.memberships.map((membership: { company: { id: string } }) => membership.company.id)).not.toContain(id);
  expect((await request.get(api("/company"), { headers: { "X-Company-ID": id } })).status()).toBe(403);
});
