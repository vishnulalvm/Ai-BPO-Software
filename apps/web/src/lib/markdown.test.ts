import { describe, expect, it } from "vitest";
import {
  addLink,
  continueList,
  fileName,
  plainLine,
  readSkillFile,
  readTextFile,
  skillFile,
  toggleLines,
  toggleMark,
  type TextEdit,
} from "./markdown";

/** The text after an edit, with what is selected in square brackets: how a person sees it. */
const after = (text: string, edit: TextEdit) => {
  const next = text.slice(0, edit.from) + edit.insert + text.slice(edit.to);
  return `${next.slice(0, edit.select[0])}⟦${next.slice(...edit.select)}⟧${next.slice(edit.select[1])}`;
};

/** Runs a button on a text whose selection is written in the same brackets. */
const press = (marked: string, button: (text: string, start: number, end: number) => TextEdit) => {
  const start = marked.indexOf("⟦");
  const end = marked.indexOf("⟧") - 1;
  const text = marked.replace(/[⟦⟧]/g, "");
  return after(text, button(text, start, end));
};

const bold = (text: string, start: number, end: number) => toggleMark(text, start, end, "bold");
const italic = (text: string, start: number, end: number) => toggleMark(text, start, end, "italic");
const heading = (text: string, start: number, end: number) => toggleLines(text, start, end, "heading");
const bullets = (text: string, start: number, end: number) => toggleLines(text, start, end, "bullets");
const numbers = (text: string, start: number, end: number) => toggleLines(text, start, end, "numbers");

describe("the editor's buttons", () => {
  it("makes the selected words bold, and plain again", () => {
    expect(press("Never ⟦promise⟧ a refund", bold)).toBe("Never **⟦promise⟧** a refund");
    expect(press("Never **⟦promise⟧** a refund", bold)).toBe("Never ⟦promise⟧ a refund");
    expect(press("Never ⟦**promise**⟧ a refund", bold)).toBe("Never ⟦promise⟧ a refund");
  });

  it("leaves the space a double click takes outside the mark", () => {
    expect(press("Never ⟦promise ⟧a refund", bold)).toBe("Never **⟦promise⟧** a refund");
  });

  it("puts words to write over where nothing is selected", () => {
    expect(press("Be ⟦⟧", italic)).toBe("Be _⟦italic text⟧_");
    expect(press("⟦⟧", heading)).toBe("## ⟦Heading⟧");
    expect(press("Rules\n⟦⟧", bullets)).toBe("Rules\n- ⟦First point⟧");
  });

  it("makes a list of the lines the selection touches, and plain lines again", () => {
    expect(press("Check the ⟦order\n\nCheck⟧ the date", bullets)).toBe("⟦- Check the order\n\n- Check the date⟧");
    expect(press("⟦- Check the order\n- Check the date⟧", bullets)).toBe("⟦Check the order\nCheck the date⟧");
  });

  it("turns one kind of line into another, and numbers them", () => {
    expect(press("⟦- One\n- Two\n⟧Three", numbers)).toBe("⟦1. One\n2. Two⟧\nThree");
    expect(press("1. Ru⟦⟧les", heading)).toBe("## Rules⟦⟧");
    expect(press("## Ru⟦⟧les", heading)).toBe("Rules⟦⟧");
  });

  it("goes on with a list on Enter, and ends it on a point that says nothing", () => {
    const enter = (text: string) => {
      const edit = continueList(text.replace("⟦⟧", ""), text.indexOf("⟦"));
      return edit && after(text.replace("⟦⟧", ""), edit);
    };
    expect(enter("- Check the order⟦⟧")).toBe("- Check the order\n- ⟦⟧");
    expect(enter("9. Check the date⟦⟧\nEnd")).toBe("9. Check the date\n10. ⟦⟧\nEnd");
    expect(enter("- Check the order\n- ⟦⟧")).toBe("- Check the order\n⟦⟧");
    expect(enter("Check the order⟦⟧")).toBeNull();
  });

  it("makes a link of the selected words, or around a selected address", () => {
    expect(press("See ⟦the price list⟧.", addLink)).toBe("See [the price list](⟦https://⟧).");
    expect(press("See ⟦https://example.com/a⟧", addLink)).toBe("See [⟦link text⟧](https://example.com/a)");
  });
});

describe("one line of a long text", () => {
  it("leaves out the marks and the headings", () => {
    const job =
      "# Returns\n\nYou handle **customer returns**.\n\n## Rules\n- Never promise more than `₹5,000`\n- See [the policy](https://example.com)";
    expect(plainLine(job)).toBe("You handle customer returns. Never promise more than ₹5,000 See the policy");
  });

  it("keeps signs that are not marks, and a text that is only a heading", () => {
    expect(plainLine("Use int_tally * 2 and file_name_here")).toBe("Use int_tally * 2 and file_name_here");
    expect(plainLine("# Returns")).toBe("Returns");
    expect(plainLine("")).toBe("");
  });
});

describe("files", () => {
  const file = (name: string, content: BlobPart) => new File([content], name);

  it("opens a Markdown file, whatever computer it was written on", async () => {
    expect(await readTextFile(file("job.md", "\uFEFF# Job\r\nCheck it.\r\n"))).toEqual({ text: "# Job\nCheck it.\n" });
  });

  it("says why a file cannot be opened", async () => {
    expect(await readTextFile(file("job.docx", "x"))).toEqual({ problem: "“job.docx” was not opened. Choose a .md or .txt file." });
    expect(await readTextFile(file("job.md", new Uint8Array([0xff, 0xfe, 0x41])))).toEqual({
      problem: "“job.md” was not opened: it is not a text file, or not saved as UTF-8.",
    });
    expect(await readTextFile(file("job.txt", "  \n"))).toEqual({ problem: "“job.txt” is empty." });
    expect(await readTextFile(file("job.md", "a".repeat(500_001)))).toEqual({ problem: "“job.md” was not opened: it is too long." });
  });

  it("names a file after what it is about", () => {
    expect(fileName("Returns & Refunds Agent", "job")).toBe("returns-refunds-agent.md");
    expect(fileName("  ", "job")).toBe("job.md");
  });
});

describe("a skill's file", () => {
  it("is read back as it was written", () => {
    const skill = {
      name: "GST: check a bill",
      description: 'When a bill says "GST".\nAlso for credit notes.',
      body: "# Steps\n\n1. Read it.",
    };
    expect(readSkillFile(skillFile(skill))).toEqual({ ...skill, description: 'When a bill says "GST". Also for credit notes.' });
  });

  it("reads the top other tools write, bare or over several lines", () => {
    const text = "---\nname: check-gst\ndescription: >\n  When a bill comes in\n  from a vendor.\nlicense: MIT\n---\n\nRead the bill.\n";
    expect(readSkillFile(text)).toEqual({ name: "check-gst", description: "When a bill comes in from a vendor.", body: "Read the bill." });
  });

  it("takes a file without a top as the guide", () => {
    expect(readSkillFile("Read the bill.\n\n---\n\nThen book it.\n")).toEqual({ body: "Read the bill.\n\n---\n\nThen book it." });
  });
});
