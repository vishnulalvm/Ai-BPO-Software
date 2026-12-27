import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { onDesktop } from "../test/shell";
import { MarkdownEditor } from "./MarkdownEditor";

const onDone = vi.fn<(text: string) => string | undefined>();
const onClose = vi.fn();

function open(props: Partial<Parameters<typeof MarkdownEditor>[0]> = {}) {
  render(
    <MarkdownEditor
      title="Job description"
      label="Job"
      value=""
      max={40}
      file="returns-agent.md"
      outline={"# Job\n- One"}
      onDone={onDone}
      onClose={onClose}
      {...props}
    />,
  );
}

const box = () => screen.getByRole<HTMLTextAreaElement>("textbox", { name: "Job" });
const preview = () => within(screen.getByRole("region", { name: "Preview" }));
const picker = () => screen.getByLabelText("A .md file from this computer");
const md = (text: string, name = "job.md") => new File([text], name, { type: "text/markdown" });

beforeEach(() => {
  onDone.mockReset();
  onClose.mockReset();
});

describe("MarkdownEditor", () => {
  it("shows how the text reads beside it, and gives it back when the person is done", async () => {
    const user = userEvent.setup();
    open();

    await user.type(box(), "# Returns{enter}- Check the date{enter}Be polite");
    // Enter goes on with the list.
    expect(box()).toHaveValue("# Returns\n- Check the date\n- Be polite");
    expect(preview().getByRole("heading", { name: "Returns" })).toBeInTheDocument();
    expect(
      preview()
        .getAllByRole("listitem")
        .map((item) => item.textContent),
    ).toEqual(["Check the date", "Be polite"]);
    expect(screen.getByText("38 of 40 characters")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Done" }));
    expect(onDone).toHaveBeenCalledWith("# Returns\n- Check the date\n- Be polite");
    expect(onClose).toHaveBeenCalled();
  });

  it("formats the selected words from the toolbar and with the keys", async () => {
    const user = userEvent.setup();
    open({ value: "Never promise it" });

    box().setSelectionRange(6, 13);
    await user.click(screen.getByRole("button", { name: "Bold" }));
    expect(box()).toHaveValue("Never **promise** it");
    // The words stay selected, so the next button is about them too.
    fireEvent.keyDown(box(), { key: "b", ctrlKey: true });
    expect(box()).toHaveValue("Never promise it");
    await user.click(screen.getByRole("button", { name: "Heading" }));
    expect(box()).toHaveValue("## Never promise it");
  });

  it("draws a table in the view of how it reads, and never the HTML or an image of the text", () => {
    open({ value: "| Kind | Ledger |\n|---|---|\n| Freight | Indirect |\n\n<b>HTML</b> ![a](https://x.test/a.png)" });

    const table = within(screen.getByRole("table"));
    expect(table.getAllByRole("columnheader").map((cell) => cell.textContent)).toEqual(["Kind", "Ledger"]);
    expect(table.getByRole("cell", { name: "Indirect" })).toBeInTheDocument();
    expect(screen.queryByRole("img", { name: "a" })).not.toBeInTheDocument();
    expect(document.querySelector("b")).toBeNull();
  });

  it("will not take a text that is longer than an agent can have, and says by how much", async () => {
    const user = userEvent.setup();
    open({ value: "a".repeat(38) });

    box().setSelectionRange(38, 38);
    await user.type(box(), "bcde", { skipClick: true });
    expect(screen.getByText("42 of 40 characters. Shorten it by 2.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Done" })).toBeDisabled();
  });

  it("opens a .md file, and asks before it takes the place of what is written", async () => {
    const user = userEvent.setup();
    open();

    await user.upload(picker(), md("# From a file\n"));
    await waitFor(() => expect(box()).toHaveValue("# From a file\n"));

    await user.upload(picker(), md("# Another\n", "other.md"));
    const question = within(await screen.findByRole("dialog", { name: "Replace the text with “other.md”?" }));
    await user.click(question.getByRole("button", { name: "Cancel" }));
    expect(box()).toHaveValue("# From a file\n");

    await user.upload(picker(), md("# Another\n", "other.md"));
    await user.click(await screen.findByRole("button", { name: "Replace the text" }));
    expect(box()).toHaveValue("# Another\n");
  });

  it("says why a file cannot be opened, and keeps the text", async () => {
    const user = userEvent.setup({ applyAccept: false });
    open({ value: "Mine" });

    await user.upload(picker(), md("%PDF", "job.pdf"));

    expect(await screen.findByRole("alert")).toHaveTextContent("“job.pdf” was not opened. Choose a .md or .txt file.");
    expect(box()).toHaveValue("Mine");
  });

  it("opens a file that is dropped on it", async () => {
    open();
    fireEvent.drop(box(), { dataTransfer: { types: ["Files"], files: [md("Dropped")] } });
    await waitFor(() => expect(box()).toHaveValue("Dropped"));
  });

  it("asks before it throws away what was written", async () => {
    const user = userEvent.setup();
    open({ value: "Mine" });

    await user.type(box(), " and more");
    await user.click(screen.getByRole("button", { name: "Cancel" }));
    expect(onClose).not.toHaveBeenCalled();
    await user.click(screen.getByRole("button", { name: "Discard changes" }));
    expect(onClose).toHaveBeenCalled();
    expect(onDone).not.toHaveBeenCalled();
  });

  it("stays open with the reason when the text could not be kept", async () => {
    const user = userEvent.setup();
    onDone.mockReturnValue("Give the skill a name.");
    open({ value: "Mine" });

    await user.click(screen.getByRole("button", { name: "Done" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("Give the skill a name.");
    expect(onClose).not.toHaveBeenCalled();
  });

  it("offers an outline while nothing is written", async () => {
    const user = userEvent.setup();
    open();

    await user.click(screen.getByRole("button", { name: "Start from an outline" }));
    expect(box()).toHaveValue("# Job\n- One");
  });

  it("downloads the text as a file named after what it is about", async () => {
    const user = userEvent.setup();
    const saved = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    vi.stubGlobal("URL", Object.assign(URL, { createObjectURL: () => "blob:job", revokeObjectURL: () => undefined }));
    open({ value: "Mine" });

    await user.click(screen.getByRole("button", { name: "Download" }));
    expect((saved.mock.contexts[0] as HTMLAnchorElement).download).toBe("returns-agent.md");
    saved.mockRestore();
  });

  it("copies the text in the desktop app, whose window saves no files", async () => {
    const user = userEvent.setup();
    onDesktop();
    open({ value: "Mine" });

    expect(screen.queryByRole("button", { name: "Download" })).not.toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Copy" }));
    expect(await navigator.clipboard.readText()).toBe("Mine");
  });
});
