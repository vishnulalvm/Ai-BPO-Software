/** A column's letters, as a workbook names them: 0 is A, 25 is Z, 26 is AA. */
export function columnLetters(index: number): string {
  let letters = "";
  for (let n = index; n >= 0; n = Math.floor(n / 26) - 1) letters = String.fromCharCode(65 + (n % 26)) + letters;
  return letters;
}

const NUMBER = /^[-(]?\s*(?:₹|Rs\.?|INR|\$|€|£)?\s*-?\d[\d,]*(?:\.\d+)?\s*[%)]?$/i;

/**
 * Whether a table's column holds only numbers, and so stands to the right. A column of codes ("0904") does
 * not: a number does not begin with a zero. The server's writers decide the same way (`numeric_columns`).
 */
export function holdsNumbers(cells: (string | undefined)[]): boolean {
  const held = cells.map((cell) => cell?.trim() ?? "").filter((cell) => cell && cell !== "-" && cell !== "–");
  return held.length > 0 && held.every((cell) => NUMBER.test(cell) && !/^0\d/.test(cell));
}
