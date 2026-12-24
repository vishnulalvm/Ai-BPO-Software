/**
 * pdf.js, which reads a PDF and draws its pages. This file is loaded when the first PDF is opened, never
 * before, and it is the only one that knows the library.
 *
 * Everything it needs is served by Opsdesk itself, and nothing here needs more than the desktop app's content
 * security policy gives: its worker is started from its own address (pdf.js would start it through a `blob:`
 * one there), and images in the rarer formats are read by plain JavaScript instead of WebAssembly.
 */
import { getDocument, PDFWorker, TextLayer, VerbosityLevel, type PDFPageProxy } from "pdfjs-dist/legacy/build/pdf.mjs";
// The build for browsers that are a few years old. The other one needs this year's.
import workerUrl from "pdfjs-dist/legacy/build/pdf.worker.min.mjs?url";
import "./pdf.css";
import { sharpness, type Size } from "./pages";

/** A page of an open PDF. Its size is the one at 100%. */
export interface PdfPage extends Size {
  /**
   * Draws the page at a zoom. Answers with what to put on the screen: the drawing, and over it the page's
   * text, unseen, to be selected, copied and read aloud.
   */
  draw(scale: number, signal: AbortSignal): Promise<HTMLElement[]>;
}

/** A PDF counts in points, 72 to an inch; a browser counts 96 pixels to an inch. */
const PIXELS_PER_POINT = 96 / 72;

// pdf.js asks for these by the folder they are in and their own names, which the build keeps
// (`vite.config.ts`): two readers for images that scanners make, and the fonts a PDF may leave out.
const EXTRAS: Record<string, string> = import.meta.glob(
  ["../../../node_modules/pdfjs-dist/wasm/*_nowasm_fallback.js", "../../../node_modules/pdfjs-dist/standard_fonts/*.{pfb,ttf}"],
  { query: "?url", import: "default", eager: true },
);
const folderOf = (part: string) => {
  const address = Object.values(EXTRAS).find((one) => one.includes(part));
  return address?.slice(0, address.lastIndexOf("/") + 1);
};

/** Opens a PDF. It stays open until `signal` is aborted. */
export async function openPdf(bytes: Blob, signal: AbortSignal): Promise<PdfPage[]> {
  const data = new Uint8Array(await bytes.arrayBuffer());
  signal.throwIfAborted();

  const port = new Worker(workerUrl, { type: "module" });
  const lost = new Promise<never>((_, reject) => {
    port.addEventListener("error", () => reject(new Error("The PDF reader did not start.")), { once: true });
  });
  const worker = new PDFWorker({ port: port as never });
  const opening = getDocument({
    data,
    worker,
    useWasm: false,
    wasmUrl: folderOf("_nowasm_fallback"),
    standardFontDataUrl: folderOf("Foxit"),
    verbosity: VerbosityLevel.ERRORS,
  });
  const close = () => {
    void opening
      .destroy()
      .catch(() => {})
      .finally(() => {
        worker.destroy();
        port.terminate();
      });
  };
  signal.addEventListener("abort", close, { once: true });

  try {
    const pdf = await Promise.race([opening.promise, lost]);
    const found = await Promise.all(Array.from({ length: pdf.numPages }, (_, i) => pdf.getPage(i + 1).catch(() => null)));
    const sizes = found.map((page) => {
      const { width, height } = page?.getViewport({ scale: PIXELS_PER_POINT }) ?? { width: 0, height: 0 };
      return { width, height };
    });
    // A page that cannot be read still has its place, as large as the others.
    const usual = sizes.find((size) => size.width > 0) ?? { width: 794, height: 1123 };
    return found.map((page, i) => ({
      ...(sizes[i]!.width > 0 ? sizes[i]! : usual),
      draw: (scale, stop) => (page ? drawPage(page, scale, stop) : Promise.reject(new Error("The page cannot be read."))),
    }));
  } catch (error) {
    signal.removeEventListener("abort", close);
    close();
    throw error;
  }
}

async function drawPage(page: PDFPageProxy, scale: number, signal: AbortSignal): Promise<HTMLElement[]> {
  const viewport = page.getViewport({ scale: scale * PIXELS_PER_POINT });
  const sharp = sharpness(viewport, window.devicePixelRatio);
  const canvas = document.createElement("canvas");
  canvas.width = Math.floor(viewport.width * sharp);
  canvas.height = Math.floor(viewport.height * sharp);
  canvas.setAttribute("aria-hidden", "true");
  const drawing = page.render({ canvas, viewport, transform: sharp === 1 ? undefined : [sharp, 0, 0, sharp, 0, 0] });

  const text = document.createElement("div");
  text.className = "pdf-text";
  text.style.setProperty("--total-scale-factor", String(viewport.scale * viewport.userUnit));
  const layer = new TextLayer({ textContentSource: page.streamTextContent(), container: text, viewport });

  signal.addEventListener(
    "abort",
    () => {
      drawing.cancel();
      layer.cancel();
    },
    { once: true },
  );
  // The text is an addition: a page whose text cannot be read is still shown.
  const written = layer.render().catch(() => undefined);
  await drawing.promise;
  await written;
  return [canvas, text];
}
