import { expect, test, type Page } from "@playwright/test";
import { chooseAgent } from "./agents";

/**
 * An agent creates a file in a chat (the stand-in model, e2e/model.mjs, writes what the message asks for) and
 * the person opens it: each kind in its own viewer, in a real browser. A file on a task and one that goes out
 * with an email are in engine.spec.ts and connections.spec.ts.
 */

/** Asks for a file and opens the one that comes with the answer. */
async function open(page: Page, kind: string, ending: string) {
  const stamp = Date.now();
  await page.goto("/#/chat");
  await chooseAgent(page);
  await page.getByLabel("Message to your agents").fill(`Make a ${kind} file for quotation ${stamp}`);
  await page.getByRole("button", { name: "Send", exact: true }).click();
  const name = `Quotation ${stamp}.${ending}`;
  await expect(page.getByText(`Here is “${name}”.`)).toBeVisible({ timeout: 20_000 });
  await page.getByRole("button", { name: new RegExp(`^${name}`) }).click();
  const viewer = page.getByRole("dialog", { name });
  await expect(viewer).toBeVisible();
  return { viewer, name };
}

test("a PDF an agent created is drawn page by page, and can be downloaded", async ({ page }) => {
  const { viewer, name } = await open(page, "PDF", "pdf");

  await expect(viewer.getByText("Created by", { exact: false })).toBeVisible();
  const first = viewer.getByRole("group", { name: "Page 1" });
  await expect(first.getByText("Shree Balaji Traders")).toBeVisible({ timeout: 15_000 });
  // Drawn, not only its text laid over an empty page: some of the page is not white.
  await expect
    .poll(() =>
      first.locator("canvas").evaluate((canvas: HTMLCanvasElement) => {
        const { data } = canvas.getContext("2d")!.getImageData(0, 0, canvas.width, canvas.height);
        let dark = 0;
        for (let at = 0; at < data.length; at += 4) if (data[at + 3]! > 0 && data[at]! < 128) dark += 1;
        return dark;
      }),
    )
    .toBeGreaterThan(500);

  const download = page.waitForEvent("download");
  await viewer.getByRole("button", { name: "Download" }).click();
  expect((await download).suggestedFilename()).toBe(name);

  await page.keyboard.press("Escape");
  await expect(viewer).toBeHidden();
});

test("an Excel workbook an agent created is shown as sheets, with the total Opsdesk worked out", async ({ page }) => {
  const { viewer } = await open(page, "Excel", "xlsx");

  await expect(viewer.getByRole("columnheader", { name: "Amount" })).toBeVisible();
  await expect(viewer.getByText("₹1,25,000.00")).toBeVisible();
  await expect(viewer.getByText("₹1,56,000.50")).toBeVisible();
  await expect(viewer.getByText("02 Dec 2026").first()).toBeVisible();

  await viewer.getByRole("tab", { name: "Notes" }).click();
  await expect(viewer.getByText("Two bills are open.")).toBeVisible();
});

test("a Word document and a text file an agent created are shown as they read", async ({ page }) => {
  const word = await open(page, "Word", "docx");
  await expect(word.viewer.getByRole("heading", { name: "Terms" })).toBeVisible();
  await expect(word.viewer.getByRole("cell", { name: "₹31,000.00" })).toBeVisible();
  await expect(word.viewer.getByRole("listitem").first()).toHaveText("Payment within 15 days");
  await word.viewer.getByRole("button", { name: "Close file" }).click();

  const text = await open(page, "text", "txt");
  await expect(text.viewer.getByText("1. Payment within 15 days")).toBeVisible();
});
