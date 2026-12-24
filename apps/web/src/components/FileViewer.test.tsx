import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { toFile, toWorkspace } from "../api/adapt";
import type { Schemas } from "../lib/api";
import { useStore } from "../store/useStore";
import { ASHA, mockApi, problem, signInAs, type Call } from "../test/api";
import { renderWithQueries } from "../test/render";
import { AGENT, file, replies } from "../test/replies";
import FileViewer from "./FileViewer";
import { openPdf, type PdfPage } from "./viewers/pdfjs";

// pdf.js itself needs a browser that draws. What is around it is tested here.
vi.mock("./viewers/pdfjs", () => ({ openPdf: vi.fn() }));

type Preview = Schemas["FilePreview"];
const state = () => useStore.getState();

const preview = (more: Partial<Preview>): Preview => ({ kind: "text", sheets: [], blocks: [], text: null, more: false, ...more });
const sheet = (more: Partial<Schemas["SheetPreview"]> = {}): Schemas["SheetPreview"] => ({
  name: "Dues",
  rows: [
    ["Customer", "Amount"],
    ["Sharma Traders", "₹1,25,000.00"],
    ["Gupta & Sons", "₹40,000.00"],
    ["Total", "₹1,65,000.00"],
  ],
  header: 1,
  numeric: [1],
  total: true,
  more: false,
  ...more,
});
const block = (
  kind: Schemas["BlockPreview"]["kind"],
  text: string,
  more: Partial<Schemas["BlockPreview"]> = {},
): Schemas["BlockPreview"] => ({
  kind,
  level: 0,
  ordered: false,
  runs: text ? [{ text, bold: false, italic: false }] : [],
  rows: [],
  ...more,
});

/** Opens a file in the viewer, as the app does. */
function open(name: string, more: Partial<Schemas["FileOut"]>, routes: Parameters<typeof mockApi>[0] = {}) {
  const calls = mockApi(routes);
  const opened = toFile(file("f1", name, more));
  state().viewFile(opened);
  return { calls, ...renderWithQueries(<FileViewer file={opened} />) };
}

const read = (body: Preview) => ({ "GET /files/f1/preview": { body } });

/** The file's bytes at the address the API gives. */
const bytes = (type: string) => ({
  "GET /files/f1/link": { body: { url: "/api/v1/storage/token-1", expiresAt: "2026-12-24T10:05:00Z" } },
  "GET /storage/token-1": () => new Response("the bytes", { headers: { "Content-Type": type } }),
});

beforeEach(() => {
  const own = signInAs("viewer");
  state().hydrate(own.company.id, toWorkspace(replies(), ASHA, own));
  vi.mocked(openPdf).mockReset();
});

describe("the viewer", () => {
  it("is a dialog named after the file, says what it is, and closes", async () => {
    const user = userEvent.setup();
    open("notes.txt", { kind: "document", pages: null, made: true, agentId: AGENT.id }, read(preview({ text: "Call the bank." })));

    const dialog = screen.getByRole("dialog", { name: "notes.txt" });
    expect(dialog).toHaveFocus();
    expect(within(dialog).getByText(`Created by ${AGENT.name} · Text file, 184 KB`)).toBeInTheDocument();
    expect(within(dialog).getByRole("status")).toHaveTextContent("Opening the file…");
    expect(await within(dialog).findByText("Call the bank.")).toBeInTheDocument();
    // The arrow keys scroll the text at once.
    expect(within(dialog).getByRole("region", { name: "notes.txt" })).toHaveFocus();
    // To look at only: there is nowhere to write.
    expect(within(dialog).queryByRole("textbox")).not.toBeInTheDocument();

    await user.click(within(dialog).getByRole("button", { name: "Close file" }));
    expect(state().viewing).toBeNull();
  });

  it("downloads the file", async () => {
    const user = userEvent.setup();
    const assign = vi.fn();
    vi.stubGlobal("location", { ...window.location, assign });
    const { calls } = open(
      "notes.txt",
      { kind: "document" },
      { ...read(preview({ text: "Call the bank." })), "GET /files/f1/link": { body: { url: "https://files.example/f1", expiresAt: "" } } },
    );
    await user.click(screen.getByRole("button", { name: "Download" }));

    await waitFor(() => expect(assign).toHaveBeenCalledWith("https://files.example/f1"));
    expect(calls.find((call) => call.path === "/files/f1/link")!.query.get("view")).toBe("false");
    expect(state().viewing).not.toBeNull();
  });

  it("says why a file cannot be shown, and tries again", async () => {
    const user = userEvent.setup();
    let answers = 0;
    open(
      "ledger.xlsx",
      { kind: "sheet" },
      {
        "GET /files/f1/preview": () =>
          (answers += 1) === 1
            ? problem(503, "unavailable", "“ledger.xlsx” cannot be read right now.")
            : { body: preview({ text: "Here" }) },
      },
    );

    const alert = await screen.findByRole("alert");
    expect(alert).toHaveTextContent("“ledger.xlsx” cannot be read right now.");
    expect(within(alert).getByRole("button", { name: "Download instead" })).toBeInTheDocument();
    await user.click(within(alert).getByRole("button", { name: "Try again" }));

    expect(await screen.findByText("Here")).toBeInTheDocument();
    // The button is gone; the keyboard is still in the viewer, so Escape closes it.
    expect(screen.getByRole("dialog")).toContainElement(document.activeElement as HTMLElement);
    await user.keyboard("{Escape}");
    expect(state().viewing).toBeNull();
  });

  it("offers nothing for a file that is no longer kept", async () => {
    const { calls, unmount } = open("old.pdf", { status: "removed" });
    expect(screen.getByRole("alert")).toHaveTextContent("This file is no longer kept, so it can't be opened.");
    expect(screen.getAllByRole("button").map((button) => button.getAttribute("aria-label"))).toEqual(["Close file"]);
    expect(calls).toHaveLength(0);
    unmount();

    // Deleted since the list was read: the server says so.
    open("old.xlsx", { kind: "sheet" }, { "GET /files/f1/preview": problem(409, "conflict", "“old.xlsx” is no longer kept.") });
    expect(await screen.findByText("“old.xlsx” is no longer kept.")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Download|Try again/ })).not.toBeInTheDocument();
  });

  it("gives the request up when it is closed", async () => {
    let asked: Call | undefined;
    const { unmount } = open(
      "ledger.xlsx",
      { kind: "sheet" },
      {
        "GET /files/f1/preview": (call) => {
          asked = call;
          return new Promise(() => undefined);
        },
      },
    );
    await waitFor(() => expect(asked).toBeDefined());
    unmount();
    expect(asked!.signal!.aborted).toBe(true);
  });
});

describe("a workbook", () => {
  it("is a grid with letters, numbers, headings and a total", async () => {
    open("dues.xlsx", { kind: "sheet", pages: 1 }, read(preview({ kind: "sheet", sheets: [sheet()] })));

    const grid = await screen.findByRole("table", { name: "Dues" });
    expect(screen.getByText("Excel workbook, 1 sheet, 184 KB")).toBeInTheDocument();
    expect(
      within(grid)
        .getAllByRole("columnheader")
        .map((cell) => cell.textContent),
    ).toEqual(["A", "B", "Customer", "Amount"]);
    expect(
      within(grid)
        .getAllByRole("rowheader")
        .map((cell) => cell.textContent),
    ).toEqual(["1", "2", "3", "4"]);
    // Money stands to the right, words to the left. The total stands out.
    expect(within(grid).getByRole("cell", { name: "₹1,25,000.00" })).toHaveClass("text-end");
    expect(within(grid).getByRole("cell", { name: "Sharma Traders" })).toHaveClass("text-start");
    expect(within(grid).getByRole("cell", { name: "₹1,65,000.00" })).toHaveClass("font-semibold");
    expect(within(grid).getByRole("cell", { name: "₹40,000.00" })).not.toHaveClass("font-semibold");
    // One sheet needs no tabs.
    expect(screen.queryByRole("tab")).not.toBeInTheDocument();
    expect(screen.queryByText(/More rows or columns/)).not.toBeInTheDocument();
  });

  it("has its sheets as tabs, and says when a sheet holds more", async () => {
    const user = userEvent.setup();
    const long = sheet({
      name: "Payments",
      rows: Array.from({ length: 300 }, (_, i) => [`Payment ${i + 1}`]),
      header: 0,
      numeric: [],
      total: false,
      more: true,
    });
    open(
      "dues.xlsx",
      { kind: "sheet", pages: 3 },
      read(preview({ kind: "sheet", sheets: [sheet(), long, sheet({ name: "Notes", rows: [] })], more: true })),
    );

    const tab = await screen.findByRole("tab", { name: "Dues" });
    expect(tab).toHaveAttribute("aria-selected", "true");
    expect(screen.getByRole("tabpanel", { name: "Dues" })).toContainElement(screen.getByRole("table"));

    await user.click(screen.getByRole("tab", { name: "Payments" }));
    expect(screen.getByRole("tabpanel", { name: "Payments" })).toBeInTheDocument();
    // Every row is there, also those that were not drawn at first.
    expect(await screen.findByRole("cell", { name: "Payment 300" })).toBeInTheDocument();
    expect(screen.getByText("More rows or columns are in the file. Download it to see all of them.")).toBeInTheDocument();

    await user.keyboard("{ArrowRight}");
    expect(screen.getByRole("tab", { name: "Notes" })).toHaveFocus();
    expect(screen.getByText("This sheet is empty.")).toBeInTheDocument();
  });
});

describe("a document", () => {
  it("is a page with headings, lists, tables and emphasis", async () => {
    open(
      "offer.docx",
      { kind: "document", pages: null },
      read(
        preview({
          kind: "document",
          more: true,
          blocks: [
            block("heading", "Offer", { level: 1 }),
            block("paragraph", "", {
              runs: [
                { text: "Valid for ", bold: false, italic: false },
                { text: "30 days", bold: true, italic: false },
                { text: " only", bold: false, italic: true },
              ],
            }),
            block("item", "Steel", { ordered: true }),
            block("item", "Rods", { level: 1 }),
            block("table", "", { rows: [["Item", "Price"], ["Rod", "₹90"], ["Freight"]] }),
          ],
        }),
      ),
    );

    // Under the viewer's own title, which is the second level.
    expect(await screen.findByRole("heading", { name: "Offer", level: 3 })).toBeInTheDocument();
    expect(screen.getByText("30 days").tagName).toBe("STRONG");
    expect(screen.getByText("only").tagName).toBe("EM");
    const [numbered, bulleted] = screen.getAllByRole("list");
    expect(numbered!.tagName).toBe("OL");
    expect(numbered).toContainElement(bulleted!);
    expect(bulleted!.tagName).toBe("UL");
    const table = screen.getByRole("table");
    expect(within(table).getByRole("columnheader", { name: "Price" })).toBeInTheDocument();
    // A short row has its empty cells.
    expect(within(table).getAllByRole("cell")).toHaveLength(4);
    expect(screen.getByText("Word document, 184 KB")).toBeInTheDocument();
    expect(screen.getByText("The document goes on. Download it to read all of it.")).toBeInTheDocument();
  });
});

describe("a text or an email", () => {
  it("keeps its line breaks and shows its words as words", async () => {
    const text = "Dear Asha,\n\n<b>Pay</b> by Friday.";
    open("mail.eml", { kind: "email", pages: null }, read(preview({ text, more: true })));

    const shown = await screen.findByText(/Dear Asha/);
    expect(shown.textContent).toBe(text);
    expect(shown).toHaveClass("whitespace-pre-wrap");
    expect(screen.getByText("Email, 184 KB")).toBeInTheDocument();
    expect(screen.getByText("The text goes on. Download the file to read all of it.")).toBeInTheDocument();
  });

  it("says when there is nothing in it", async () => {
    open("empty.txt", { kind: "document" }, read(preview({ text: " \n" })));
    expect(await screen.findByText("This file is empty.")).toBeInTheDocument();
  });
});

describe("an image", () => {
  const revoke = vi.fn();
  beforeEach(() => {
    revoke.mockClear();
    URL.createObjectURL = vi.fn(() => "blob:http://localhost/picture");
    URL.revokeObjectURL = revoke;
  });

  it("is shown from memory, fitted, and at its own size on a tap", async () => {
    const user = userEvent.setup();
    const { calls, unmount } = open("shop.heic", { kind: "image", pages: null }, bytes("image/jpeg"));

    const fitted = await screen.findByRole("button", { name: "shop.heic, fitted to the window. Show it at its own size" });
    const image = fitted.querySelector("img")!;
    expect(image.src).toBe("blob:http://localhost/picture");
    expect(calls[0]!.query.get("view")).toBe("true");

    await user.click(fitted);
    const own = screen.getByRole("button", { name: "shop.heic, at its own size. Fit it to the window" });
    expect(own.querySelector("img")).toBe(image);
    expect(image).toHaveClass("max-w-none");
    expect(revoke).not.toHaveBeenCalled();

    unmount();
    expect(revoke).toHaveBeenCalledWith("blob:http://localhost/picture");
  });

  it("says so when the browser cannot show it, or its bytes do not arrive", async () => {
    const { unmount } = open("shop.webp", { kind: "image" }, bytes("image/webp"));
    fireEvent.error((await screen.findByRole("button", { name: /fitted/ })).querySelector("img")!);
    expect(screen.getByRole("alert")).toHaveTextContent("This image can't be shown here. Download it to look at it.");
    unmount();

    open("shop.webp", { kind: "image" }, { ...bytes("image/webp"), "GET /storage/token-1": { status: 403 } });
    expect(await screen.findByRole("alert")).toHaveTextContent("The file did not arrive. Check your connection and try again.");
  });
});

describe("a PDF", () => {
  const drawn: { page: number; scale: number; signal: AbortSignal }[] = [];
  const pdf = (count: number): PdfPage[] =>
    Array.from({ length: count }, (_, i) => ({
      width: 800,
      height: 1000,
      draw: async (scale, signal) => {
        drawn.push({ page: i + 1, scale, signal });
        const text = document.createElement("div");
        text.textContent = `Text of page ${i + 1}`;
        return [document.createElement("canvas"), text];
      },
    }));

  beforeEach(() => {
    drawn.length = 0;
    // jsdom has no layout: a window as wide as a page at 100% with the space around it, and 600 high.
    vi.spyOn(Element.prototype, "clientWidth", "get").mockReturnValue(832);
    vi.spyOn(Element.prototype, "clientHeight", "get").mockReturnValue(600);
    vi.stubGlobal(
      "ResizeObserver",
      class {
        measured: () => void;
        constructor(measured: () => void) {
          this.measured = measured;
        }
        observe() {
          this.measured();
        }
        disconnect() {}
      },
    );
  });

  it("draws the pages near the screen, and more as the person scrolls", async () => {
    vi.mocked(openPdf).mockResolvedValue(pdf(20));
    const { calls, unmount } = open("terms.pdf", { pages: 20 }, bytes("application/pdf"));

    expect(await screen.findByText("Page 1 of 20")).toBeInTheDocument();
    expect(calls.map((call) => call.path)).toEqual(["/files/f1/link", "/storage/token-1"]);
    expect(await vi.mocked(openPdf).mock.calls[0]![0].text()).toBe("the bytes");
    // All pages have their place; only the first ones are drawn.
    expect(screen.getAllByRole("group")).toHaveLength(20);
    expect(await screen.findByText("Text of page 1")).toBeInTheDocument();
    expect(new Set(drawn.map((one) => one.page))).toEqual(new Set([1, 2]));

    const pane = screen.getByRole("region", { name: "terms.pdf" });
    pane.scrollTop = 9 * 1016;
    fireEvent.scroll(pane);

    expect(await screen.findByText("Text of page 10")).toBeInTheDocument();
    expect(screen.getByText("Page 10 of 20")).toBeInTheDocument();
    expect(screen.queryByText("Text of page 1")).not.toBeInTheDocument();

    unmount();
    // Closed with the viewer: the reader and what it was drawing.
    expect(vi.mocked(openPdf).mock.calls[0]![1].aborted).toBe(true);
    expect(drawn.every((one) => one.signal.aborted)).toBe(true);
  });

  it("zooms in and out and fits the width again", async () => {
    const user = userEvent.setup();
    vi.mocked(openPdf).mockResolvedValue(pdf(1));
    open("terms.pdf", { pages: 1 }, bytes("application/pdf"));
    expect(await screen.findByText("100%")).toBeInTheDocument();
    const fit = screen.getByRole("button", { name: "Fit width" });
    expect(fit).toHaveAttribute("aria-pressed", "true");

    await user.click(screen.getByRole("button", { name: "Zoom in" }));
    expect(screen.getByText("125%")).toBeInTheDocument();
    expect(screen.getByRole("group", { name: "Page 1" })).toHaveStyle({ width: "1000px", height: "1250px" });
    expect(fit).toHaveAttribute("aria-pressed", "false");
    expect(drawn.map((one) => one.scale)).toEqual([1, 1.25]);

    await user.click(screen.getByRole("button", { name: "Zoom out" }));
    await user.click(screen.getByRole("button", { name: "Zoom out" }));
    expect(screen.getByText("75%")).toBeInTheDocument();
    await user.click(fit);
    expect(screen.getByText("100%")).toBeInTheDocument();
  });

  it("says when it cannot be read, and tries again", async () => {
    const user = userEvent.setup();
    vi.spyOn(console, "error").mockImplementation(() => undefined);
    vi.mocked(openPdf).mockRejectedValueOnce(new Error("Invalid PDF structure.")).mockResolvedValueOnce(pdf(1));
    open("terms.pdf", {}, bytes("application/pdf"));

    expect(await screen.findByRole("alert")).toHaveTextContent("This PDF can't be shown here.");
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("Page 1 of 1")).toBeInTheDocument();
  });

  it("shows the other pages when one cannot be drawn", async () => {
    const [good, bad] = pdf(2);
    vi.mocked(openPdf).mockResolvedValue([good!, { ...bad!, draw: () => Promise.reject(new Error("Broken.")) }]);
    open("terms.pdf", {}, bytes("application/pdf"));

    expect(await screen.findByText("This page can't be shown. Download the file to read it.")).toBeInTheDocument();
    expect(screen.getByText("Text of page 1")).toBeInTheDocument();
  });
});

describe("the file in the store", () => {
  it("is closed when another company is opened, and stays when the same one loads again", () => {
    mockApi({});
    const own = signInAs("viewer");
    const data = toWorkspace(replies(), ASHA, own);
    const Watch = () => <p>{useStore((s) => s.viewing?.name ?? "nothing")}</p>;
    render(<Watch />);

    act(() => state().viewFile(toFile(file("f1", "terms.pdf"))));
    act(() => state().hydrate(own.company.id, data));
    expect(screen.getByText("terms.pdf")).toBeInTheDocument();
    act(() => state().hydrate("company-other", data));
    expect(screen.getByText("nothing")).toBeInTheDocument();
  });
});
