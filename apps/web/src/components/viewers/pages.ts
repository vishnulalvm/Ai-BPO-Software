/** Where a PDF's pages stand below one another, in the browser's pixels. Arithmetic only: `PdfViewer` draws. */

/** Between two pages, and around them. */
export const GAP = 16;

export interface Size {
  width: number;
  height: number;
}

/** Which pages are on the screen (from 0), and the one a person is reading. */
export interface View {
  first: number;
  last: number;
  current: number;
}

const STEPS = [0.25, 0.5, 0.75, 1, 1.25, 1.5, 2, 3, 4];
export const LEAST = STEPS[0]!;
export const MOST = STEPS.at(-1)!;

/** The next step of the zoom from where it is, which can be between two steps when the page is fitted. */
export function zoomed(scale: number, by: 1 | -1): number {
  // A hundredth of leeway: 1.004 reads "100%", so the next step down from it is 75%.
  if (by === 1) return STEPS.find((step) => step > scale + 0.01) ?? MOST;
  return STEPS.filter((step) => step < scale - 0.01).at(-1) ?? LEAST;
}

/** The zoom at which the widest page is as wide as the window. A window of no width (not laid out yet) says 1. */
export function fitted(pages: Size[], width: number): number {
  const widest = Math.max(...pages.map((page) => page.width));
  const room = width - 2 * GAP;
  if (room <= 0 || !(widest > 0)) return 1;
  return Math.min(room / widest, MOST);
}

/** What is on the screen when the pages are scrolled to `top` in a window of this height. */
export function inView(pages: Size[], scale: number, top: number, height: number): View {
  // The page being read is the one a third of the way down the window.
  const reading = top + height / 3;
  const view = { first: pages.length - 1, last: 0, current: 0 };
  let y = GAP;
  pages.forEach((page, i) => {
    const end = y + page.height * scale;
    if (end >= top) view.first = Math.min(view.first, i);
    if (y <= top + height) view.last = i;
    if (y - GAP <= reading) view.current = i;
    y = end + GAP;
  });
  // At the very end the last page is the one being read, however short it is.
  if (height > 0 && top > 0 && top + height >= y - 1) view.current = pages.length - 1;
  return view;
}

/** The largest drawing a phone's browser keeps, in pixels, with some room. */
const MOST_PIXELS = 16_000_000;

/** Pixels drawn for each pixel of the page: as sharp as the screen, unless the drawing would be too large. */
export function sharpness(size: Size, screen: number): number {
  const most = Math.sqrt(MOST_PIXELS / Math.max(1, size.width * size.height));
  return Math.min(Math.max(screen, 1), most);
}
