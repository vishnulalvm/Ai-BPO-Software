import { describe, expect, it } from "vitest";
import { pieces, type Block, type List } from "./blocks";
import { columnLetters, holdsNumbers } from "./columns";
import { GAP, fitted, inView, sharpness, zoomed } from "./pages";

describe("a workbook's columns", () => {
  it("are named as a workbook names them", () => {
    expect([0, 1, 25, 26, 49, 51, 52, 701, 702].map(columnLetters)).toEqual(["A", "B", "Z", "AA", "AX", "AZ", "BA", "ZZ", "AAA"]);
  });
});

describe("a document's lists", () => {
  const item = (text: string, level = 0, ordered = false): Block => ({
    kind: "item",
    level,
    ordered,
    runs: [{ text, bold: false, italic: false }],
    rows: [],
  });
  const paragraph: Block = { kind: "paragraph", level: 0, ordered: false, runs: [], rows: [] };
  /** A list as text: numbered in round brackets, bulleted in square ones. */
  const shape = (list: List): string => {
    const inside = list.items.map((one) => one.block.runs[0]!.text + one.lists.map(shape).join("")).join(" ");
    return list.ordered ? `(${inside})` : `[${inside}]`;
  };
  const shapes = (blocks: Block[]) => pieces(blocks).map((piece) => (piece.kind === "list" ? shape(piece.list) : "-"));

  it("stand under the item they belong to", () => {
    expect(shapes([item("a"), item("b", 1), item("c", 2), item("d", 1), item("e")])).toEqual(["[a[b[c] d] e]"]);
  });

  it("end at a paragraph, and where bullets turn into numbers", () => {
    expect(shapes([item("a"), paragraph, item("b"), item("c", 0, true)])).toEqual(["[a]", "-", "[b]", "(c)"]);
    expect(shapes([item("a"), item("b", 1), item("c", 1, true)])).toEqual(["[a[b](c)]"]);
  });

  it("are put together when a list begins deep, or comes back to a depth it never had", () => {
    expect(shapes([item("a", 2), item("b", 1), item("c")])).toEqual(["[a]", "[b]", "[c]"]);
    expect(shapes([item("a"), item("b", 3), item("c", 1)])).toEqual(["[a[b][c]]"]);
  });
});

describe("a PDF's pages", () => {
  const pages = Array.from({ length: 5 }, () => ({ width: 800, height: 1000 }));

  it("are zoomed step by step, also from between two steps", () => {
    expect([zoomed(1, 1), zoomed(1, -1), zoomed(1.37, 1), zoomed(1.37, -1)]).toEqual([1.25, 0.75, 1.5, 1.25]);
    // Shown as 100%, it counts as 100%.
    expect(zoomed(1.004, -1)).toBe(0.75);
    expect([zoomed(4, 1), zoomed(0.25, -1), zoomed(0.1, -1)]).toEqual([4, 0.25, 0.25]);
  });

  it("are fitted by the widest one", () => {
    expect(fitted([...pages, { width: 1600, height: 500 }], 800 + 2 * GAP)).toBe(0.5);
    expect(fitted(pages, 0)).toBe(1);
  });

  it("know which of them are on the screen, and which one is read", () => {
    expect(inView(pages, 1, 0, 600)).toEqual({ first: 0, last: 0, current: 0 });
    // The first page's end and most of the second.
    expect(inView(pages, 1, 900, 600)).toEqual({ first: 0, last: 1, current: 1 });
    expect(inView(pages, 0.5, 1040, 600)).toEqual({ first: 2, last: 3, current: 2 });
    // At the end the last page is read, also when it is too short to reach the reading line.
    const short = [...pages.slice(1), { width: 800, height: 100 }];
    const all = GAP + 4 * (1000 + GAP) + 100 + GAP;
    expect(inView(short, 1, all - 600, 600).current).toBe(4);
  });

  it("are drawn as sharp as the screen, up to what a phone can keep", () => {
    expect(sharpness({ width: 800, height: 1000 }, 2)).toBe(2);
    expect(sharpness({ width: 800, height: 1000 }, 0.8)).toBe(1);
    const sharp = sharpness({ width: 3200, height: 4000 }, 3);
    expect(3200 * sharp * 4000 * sharp).toBeCloseTo(16_000_000);
  });
});

it("a column of amounts stands to the right, and a column of codes does not", () => {
  expect(holdsNumbers(["₹31,000.00", "", "-500", "(1,200)"])).toBe(true);
  expect(holdsNumbers(["18%", "Rs. 5"])).toBe(true);
  expect(holdsNumbers(["0904", "1207"])).toBe(false);
  expect(holdsNumbers(["12", "12 bags"])).toBe(false);
  expect(holdsNumbers(["", undefined])).toBe(false);
});
