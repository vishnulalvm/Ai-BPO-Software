/**
 * Text a person writes for an agent, as Markdown: a job description, a skill's guide.
 *
 * Pure functions: what the editor's buttons do to the text, how a `.md` file is read and named, and the one
 * line a card shows of a long text. Drawing Markdown is `components/Markdown.tsx`.
 */

/** The server's limits (`modules/agents/schemas.py`, `modules/skills/schemas.py`). */
export const JOB_MAX = 20_000;
export const SKILL_NAME_MAX = 60;
export const SKILL_WHEN_MAX = 500;
export const SKILL_BODY_MAX = 20_000;

/* ---------- The editor's buttons ---------- */

/** A change to a text: `insert` goes in place of `from` to `to`, and then `select` is what is selected. */
export interface TextEdit {
  from: number;
  to: number;
  insert: string;
  select: [number, number];
}

export type Mark = "bold" | "italic";
export type LineMark = "heading" | "bullets" | "numbers";

const MARKS: Record<Mark, { sign: string; example: string }> = {
  bold: { sign: "**", example: "bold text" },
  italic: { sign: "_", example: "italic text" },
};

/** Puts a mark around the selected words, or takes it away when they have it. */
export function toggleMark(text: string, start: number, end: number, mark: Mark): TextEdit {
  const { sign, example } = MARKS[mark];
  // The spaces a double click selects too stay outside: "**word **" is not bold.
  while (start < end && /\s/.test(text[start]!)) start++;
  while (end > start && /\s/.test(text[end - 1]!)) end--;
  const words = text.slice(start, end);
  const length = sign.length;
  if (words && text.slice(start - length, start) === sign && text.slice(end, end + length) === sign) {
    return { from: start - length, to: end + length, insert: words, select: [start - length, end - length] };
  }
  if (words.length > 2 * length && words.startsWith(sign) && words.endsWith(sign)) {
    const bare = words.slice(length, -length);
    return { from: start, to: end, insert: bare, select: [start, start + bare.length] };
  }
  const inner = words || example;
  return { from: start, to: end, insert: `${sign}${inner}${sign}`, select: [start + length, start + length + inner.length] };
}

const HAS: Record<LineMark, RegExp> = { heading: /^#{1,6}\s+/, bullets: /^[-*+]\s+/, numbers: /^\d+[.)]\s+/ };
const ANY = /^(#{1,6}|[-*+]|\d+[.)])\s+/;
const EXAMPLE: Record<LineMark, string> = { heading: "Heading", bullets: "First point", numbers: "First step" };

/** Makes the lines the selection touches a heading, a list or a numbered list, or plain lines again. */
export function toggleLines(text: string, start: number, end: number, mark: LineMark): TextEdit {
  const from = text.lastIndexOf("\n", start - 1) + 1;
  // A selection that ends at the start of a line does not take that line with it.
  const last = end > start && text[end - 1] === "\n" ? end - 1 : end;
  const stop = text.indexOf("\n", last);
  const to = stop < 0 ? text.length : stop;
  const lines = text.slice(from, to).split("\n");
  const written = lines.filter((line) => line.trim());
  const sign = (index: number) => (mark === "heading" ? "## " : mark === "bullets" ? "- " : `${index + 1}. `);
  if (!written.length) {
    const insert = sign(0) + EXAMPLE[mark];
    return { from, to, insert, select: [from + sign(0).length, from + insert.length] };
  }
  const off = written.every((line) => HAS[mark].test(line));
  let index = 0;
  const insert = lines
    .map((line) => {
      if (!line.trim()) return line;
      const bare = line.replace(ANY, "");
      return off ? bare : sign(index++) + bare;
    })
    .join("\n");
  const one = lines.length === 1;
  // On one line the cursor stays after the words; several lines stay selected, for the next button.
  return { from, to, insert, select: one ? [from + insert.length, from + insert.length] : [from, from + insert.length] };
}

/**
 * Enter at the end of a line of a list: the next line begins as another point, with the next number. On a
 * point that says nothing it ends the list. Null: an Enter like any other.
 */
export function continueList(text: string, at: number): TextEdit | null {
  const from = text.lastIndexOf("\n", at - 1) + 1;
  const line = /^(\s*)([-*+]|(\d+)([.)]))\s+(.*)$/.exec(text.slice(from, at));
  if (!line) return null;
  const [, indent = "", sign = "", number, dot = "", words = ""] = line;
  if (!words.trim()) return { from, to: at, insert: "", select: [from, from] };
  const insert = `\n${indent}${number ? `${Number(number) + 1}${dot}` : sign} `;
  return { from: at, to: at, insert, select: [at + insert.length, at + insert.length] };
}

/** A link around the selected words, with the place for its address selected. */
export function addLink(text: string, start: number, end: number): TextEdit {
  const words = text.slice(start, end).trim();
  if (/^https?:\/\/\S+$/.test(words)) {
    return { from: start, to: end, insert: `[link text](${words})`, select: [start + 1, start + 10] };
  }
  const name = words || "link text";
  const address = start + name.length + 3;
  return { from: start, to: end, insert: `[${name}](https://)`, select: [address, address + 8] };
}

/* ---------- One line of a long text ---------- */

/** The words of a text without its Markdown, on one line: what a card has room for. Headings are left out when there is more. */
export function plainLine(markdown: string): string {
  const lines = markdown.split("\n").map((line) => line.trim());
  const written = lines.filter((line) => line && !/^(```|~~~|---+$|\*\*\*+$|___+$)/.test(line));
  const body = written.filter((line) => !HAS.heading.test(line));
  return (body.length ? body : written)
    .map((line) =>
      line
        .replace(/^>\s*/, "")
        .replace(ANY, "")
        .replace(/!?\[([^\]]*)\]\([^)]*\)/g, "$1")
        .replace(/(\*\*|__)(?=\S)(.+?)(?<=\S)\1/g, "$2")
        .replace(/(^|[^\w*])([*_])(?=\S)(.+?)(?<=\S)\2(?![\w*])/g, "$1$3")
        .replace(/`([^`]+)`/g, "$1"),
    )
    .join(" ")
    .replace(/\s+/g, " ")
    .trim();
}

/* ---------- Files ---------- */

/** What the editor opens. A `.txt` file is Markdown without marks. */
export const TEXT_ENDINGS = [".md", ".markdown", ".txt"];
/** Longer than any text the server takes, and short enough to show, so that a person can cut it down. */
const FILE_MAX_BYTES = 500_000;

/** The text of a file from the person's computer, or a sentence that says why it cannot be opened. */
export async function readTextFile(file: File): Promise<{ text: string } | { problem: string }> {
  const name = `“${file.name}”`;
  if (!TEXT_ENDINGS.some((ending) => file.name.toLowerCase().endsWith(ending))) {
    return { problem: `${name} was not opened. Choose a .md or .txt file.` };
  }
  if (file.size > FILE_MAX_BYTES) return { problem: `${name} was not opened: it is too long.` };
  let text: string;
  try {
    text = new TextDecoder("utf-8", { fatal: true }).decode(await file.arrayBuffer());
  } catch {
    return { problem: `${name} was not opened: it is not a text file, or not saved as UTF-8.` };
  }
  if (text.includes("\0")) return { problem: `${name} was not opened: it is not a text file.` };
  text = text.replace(/\r\n?/g, "\n");
  if (!text.trim()) return { problem: `${name} is empty.` };
  return { text };
}

/** A name for the file, made from what it is about: "Returns Agent" gives "returns-agent.md". */
export function fileName(about: string, otherwise: string): string {
  const words = about
    .toLowerCase()
    .normalize("NFKD")
    .replace(/[^\p{L}\p{N}]+/gu, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 60);
  return `${words || otherwise}.md`;
}

/** Gives the person the text as a file. For a browser tab: the desktop app's window saves no files. */
export function saveTextFile(name: string, text: string) {
  const url = URL.createObjectURL(new Blob([text.endsWith("\n") ? text : `${text}\n`], { type: "text/markdown;charset=utf-8" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  link.click();
  // The browser has to have begun reading it.
  setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

/* ---------- A skill as a file ---------- */

/** What a skill's file says: its name and when to use it stand at the top, between two lines of dashes. */
export interface SkillFile {
  name?: string;
  description?: string;
  body: string;
}

/** A value as it may be written there: bare, or in quotes. */
function bareValue(value: string): string {
  const text = value.trim();
  if (text.length > 1 && text.startsWith('"') && text.endsWith('"')) {
    try {
      return String(JSON.parse(text));
    } catch {
      return text.slice(1, -1);
    }
  }
  if (text.length > 1 && text.startsWith("'") && text.endsWith("'")) return text.slice(1, -1).replaceAll("''", "'");
  return text;
}

/** Reads a skill's file. A file without that top is all guide. */
export function readSkillFile(text: string): SkillFile {
  const top = /^\s*---[ \t]*\n([\s\S]*?)\n---[ \t]*(?:\n|$)/.exec(text);
  if (!top) return { body: text.trim() };
  const values = new Map<string, string>();
  let key = "";
  for (const line of top[1]!.split("\n")) {
    const pair = /^([A-Za-z][\w-]*):(.*)$/.exec(line);
    if (pair) {
      key = pair[1]!.toLowerCase();
      // ">" and "|" say that the value is on the lines below.
      values.set(key, /^\s*[>|][+-]?\s*$/.test(pair[2]!) ? "" : pair[2]!.trim());
    } else if (key && /^\s+\S/.test(line)) values.set(key, `${values.get(key)} ${line.trim()}`.trim());
  }
  const value = (name: string) => bareValue(values.get(name) ?? "") || undefined;
  return { name: value("name"), description: value("description"), body: text.slice(top[0].length).trim() };
}

/** The file of a skill, which `readSkillFile` reads back. */
export const skillFile = (skill: { name: string; description: string; body: string }) =>
  `---\nname: ${JSON.stringify(skill.name)}\ndescription: ${JSON.stringify(skill.description.replace(/\s+/g, " ").trim())}\n---\n\n${skill.body}\n`;
