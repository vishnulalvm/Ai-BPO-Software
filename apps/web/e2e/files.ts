import { expect, type Locator } from "@playwright/test";

/**
 * A PDF of one page with these lines on it, for a test to upload. Plain letters only.
 *
 * Its text is not packed, so the stand-in model (e2e/model.mjs) can find a line in the file as it is handed
 * over. The API under test reads it with its own PDF reader, like any other upload.
 */
export function pdf(lines: string[]): Buffer {
  const escaped = (line: string) => line.replace(/[\\()]/g, (mark) => `\\${mark}`);
  const text = lines.map((line, n) => `BT /F1 12 Tf 72 ${770 - n * 18} Td (${escaped(line)}) Tj ET`).join("\n");
  const objects = [
    "<< /Type /Catalog /Pages 2 0 R >>",
    "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
    "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Contents 4 0 R /Resources << /Font << /F1 5 0 R >> >> >>",
    `<< /Length ${text.length} >>\nstream\n${text}\nendstream`,
    "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
  ];
  let file = "%PDF-1.4\n";
  const starts = objects.map((object, n) => {
    const start = file.length;
    file += `${n + 1} 0 obj\n${object}\nendobj\n`;
    return start;
  });
  const table = file.length;
  file += `xref\n0 ${objects.length + 1}\n0000000000 65535 f \n`;
  file += starts.map((start) => `${String(start).padStart(10, "0")} 00000 n \n`).join("");
  file += `trailer\n<< /Size ${objects.length + 1} /Root 1 0 R >>\nstartxref\n${table}\n%%EOF\n`;
  return Buffer.from(file, "latin1");
}

/** An invoice as a PDF, and what a test expects an agent to find in it. */
export function invoice(stamp: number | string) {
  const number = `INV-${stamp}`;
  const total = "Rs 11,800.00";
  return {
    number,
    total,
    file: {
      name: `invoice-${stamp}.pdf`,
      mimeType: "application/pdf",
      buffer: pdf([
        "Sharma Traders",
        "Tax Invoice",
        `Invoice No: ${number}`,
        "Taxable value: Rs 10,000.00",
        "IGST 18%: Rs 1,800.00",
        `Total: ${total}`,
      ]),
    },
  };
}

/**
 * Picks a file for a form's file field, and waits until the server has checked it: a form does not send
 * while a file is on its way. `chips` is where the form lists its files.
 */
export async function attach(
  input: Locator,
  file: { name: string; mimeType: string; buffer: Buffer },
  chips: Locator = input.page().locator("body"),
) {
  const checked = input
    .page()
    .waitForResponse((response) => response.request().method() === "POST" && response.url().endsWith("/complete"));
  await input.setInputFiles(file);
  expect((await checked).status()).toBe(200);
  // Ready: the file's chip says its size, and no longer how far it is.
  const chip = chips.getByRole("listitem").filter({ hasText: file.name });
  await expect(chip.getByRole("button", { name: `Remove ${file.name}` })).toBeVisible();
  await expect(chip.getByRole("status")).toHaveCount(0);
}
