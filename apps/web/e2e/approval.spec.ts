import { expect, test } from "@playwright/test";

const TASK = "Post invoice from Shree Balaji Packaging";

test("an operations manager approves a pending invoice from the board", async ({ page }) => {
  await page.goto("/#/board");

  await page.getByRole("button", { name: TASK, exact: true }).first().click();

  const drawer = page.getByRole("dialog", { name: new RegExp(TASK) });
  await expect(drawer).toBeVisible();

  const request = drawer.getByRole("region", { name: "Approval request" });
  await expect(request).toBeVisible();
  await request.getByRole("textbox").fill("Matches the purchase order");
  await request.getByRole("button", { name: "Approve" }).click();

  await expect(page.getByText(`Approved: ${TASK}`)).toBeVisible();
  await expect(request).toBeHidden();
  await expect(drawer.getByText(/Approved by .*Matches the purchase order/)).toBeVisible();

  // The decision is saved in the browser and survives a reload.
  await page.reload();
  await page.getByRole("button", { name: TASK, exact: true }).first().click();
  await expect(page.getByRole("dialog", { name: new RegExp(TASK) }).getByRole("region", { name: "Approval request" })).toBeHidden();
});
