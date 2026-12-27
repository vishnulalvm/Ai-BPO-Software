import { Bold, Copy, Download, FileUp, Heading2, Italic, Link2, List, ListOrdered, type LucideIcon } from "lucide-react";
import { useDeferredValue, useId, useRef, useState, type KeyboardEvent, type ReactNode } from "react";
import { cn, count } from "../lib/format";
import { addLink, continueList, readTextFile, saveTextFile, TEXT_ENDINGS, toggleLines, toggleMark, type TextEdit } from "../lib/markdown";
import { useFileDrop } from "../lib/useFileDrop";
import { useShell } from "../platform/shell";
import { useStore } from "../store/useStore";
import { ConfirmDialog } from "./Common";
import { Markdown } from "./Markdown";
import { Button, IconButton } from "./ui/Button";
import { Segmented } from "./ui/Fields";
import { Modal } from "./ui/Overlay";

/** What a button of the toolbar does to the text and what is selected in it. */
type Press = (text: string, start: number, end: number) => TextEdit;

const BUTTONS: { label: string; keys?: string; icon: LucideIcon; press: Press }[] = [
  { label: "Heading", icon: Heading2, press: (...at) => toggleLines(...at, "heading") },
  { label: "Bold", keys: "b", icon: Bold, press: (...at) => toggleMark(...at, "bold") },
  { label: "Italic", keys: "i", icon: Italic, press: (...at) => toggleMark(...at, "italic") },
  { label: "List", icon: List, press: (...at) => toggleLines(...at, "bullets") },
  { label: "Numbered list", icon: ListOrdered, press: (...at) => toggleLines(...at, "numbers") },
  { label: "Link", icon: Link2, press: addLink },
];

/**
 * Changes the text in the box as if the person had typed it, so that the browser's own Undo takes it back.
 * Where the browser cannot (it answers false), the box is changed and says so itself.
 */
function type(box: HTMLTextAreaElement, edit: TextEdit) {
  box.focus();
  box.setSelectionRange(edit.from, edit.to);
  const typed = edit.insert ? document.execCommand?.("insertText", false, edit.insert) : document.execCommand?.("delete");
  if (!typed) {
    box.setRangeText(edit.insert, edit.from, edit.to);
    box.dispatchEvent(new Event("input", { bubbles: true }));
  }
  box.setSelectionRange(...edit.select);
}

interface MarkdownEditorProps {
  title: string;
  description?: ReactNode;
  /** The name of the box that is written in. */
  label: string;
  value: string;
  /** What the box begins with, when that is not `value`: a file that was opened on the way here. */
  start?: string;
  /** The most characters the server takes. */
  max: number;
  placeholder?: string;
  /** Something to begin from, offered while nothing is written. */
  outline?: string;
  /** What the text is called as a file. */
  file: string;
  /** Fields that belong to the text, above it. `changed`: something was written in them. */
  above?: ReactNode;
  changed?: boolean;
  doneLabel?: string;
  /** What happens with the text afterwards, beside the button. */
  note?: ReactNode;
  /** Turns an opened file into the text to show, when the file holds more than that. */
  onOpen?: (text: string) => string;
  /** Turns the text into the file to download, when the file holds more than that. */
  toFile?: (text: string) => string;
  /** Takes the text. Answers with a sentence when it could not be kept: the editor then stays open and shows it. */
  onDone: (text: string) => string | undefined | Promise<string | undefined>;
  onClose: () => void;
}

/**
 * A text for an agent, written in a window of its own: Markdown on the left, how it reads on the right (one at
 * a time on a narrow screen). A `.md` file can be opened into it and the text saved as one.
 */
export function MarkdownEditor(props: MarkdownEditorProps) {
  const { title, description, label, value, max, placeholder, outline, file, above, doneLabel = "Done", note } = props;
  const { onOpen = (text) => text, toFile = (text) => text, onDone, onClose } = props;
  const [text, setText] = useState(props.start ?? value);
  const shown = useDeferredValue(text);
  const [view, setView] = useState<"write" | "read">("write");
  const [problem, setProblem] = useState("");
  const [keeping, setKeeping] = useState(false);
  const [leaving, setLeaving] = useState(false);
  /** A file that was opened while something was written: the person says whether it takes its place. */
  const [opened, setOpened] = useState<{ name: string; text: string } | null>(null);
  const box = useRef<HTMLTextAreaElement>(null);
  const picker = useRef<HTMLInputElement>(null);
  const countId = useId();
  const toast = useStore((s) => s.toast);
  const inApp = useShell().desktop;
  const over = text.length - max;
  const dirty = text !== value || Boolean(props.changed);

  const write = (next: string) => {
    if (box.current) type(box.current, { from: 0, to: text.length, insert: next, select: [0, 0] });
    else setText(next);
    box.current?.scrollTo?.({ top: 0 });
  };

  const press = (button: Press) => {
    const el = box.current;
    if (el) type(el, button(text, el.selectionStart, el.selectionEnd));
  };

  const open = async (files: File[]) => {
    const picked = files[0];
    if (!picked) return;
    const read = await readTextFile(picked);
    if ("problem" in read) return setProblem(read.problem);
    setProblem("");
    setView("write");
    if (text.trim()) setOpened({ name: picked.name, text: read.text });
    else write(onOpen(read.text));
  };
  const drop = useFileDrop((files) => void open(files));

  const onKeyDown = (e: KeyboardEvent<HTMLTextAreaElement>) => {
    if (e.nativeEvent.isComposing || e.altKey) return;
    if ((e.metaKey || e.ctrlKey) && !e.shiftKey) {
      const button = BUTTONS.find((one) => one.keys === e.key.toLowerCase());
      if (!button) return;
      e.preventDefault();
      press(button.press);
    } else if (e.key === "Enter" && !e.shiftKey && !e.metaKey && !e.ctrlKey) {
      const { selectionStart, selectionEnd } = e.currentTarget;
      const edit = selectionStart === selectionEnd ? continueList(text, selectionStart) : null;
      if (!edit) return;
      e.preventDefault();
      type(e.currentTarget, edit);
    }
  };

  const done = async () => {
    setKeeping(true);
    setProblem("");
    const refused = await onDone(text);
    setKeeping(false);
    if (refused) setProblem(refused);
    else onClose();
  };

  const copy = () =>
    void navigator.clipboard
      ?.writeText(toFile(text))
      .then(() => toast("Text copied"))
      .catch(() => toast("The text could not be copied. Select it and copy it yourself.", "failure"));

  return (
    <>
      <Modal
        title={title}
        description={description}
        width="full"
        fill
        onClose={() => (dirty ? setLeaving(true) : onClose())}
        footer={
          <>
            {note && <p className="me-auto min-w-0 text-caption text-ink-2">{note}</p>}
            <Button onClick={() => (dirty ? setLeaving(true) : onClose())}>Cancel</Button>
            <Button variant="primary" disabled={over > 0 || keeping} onClick={() => void done()}>
              {keeping ? "Saving…" : doneLabel}
            </Button>
          </>
        }
      >
        <div {...drop.handlers} className="relative flex min-h-0 flex-1 flex-col">
          {above && <div className="border-b border-line px-5 py-4">{above}</div>}

          <div className="flex flex-wrap items-center gap-x-1 gap-y-2 border-b border-line px-4 py-2">
            <div role="toolbar" aria-label="Formatting" className={cn("flex items-center gap-0.5", view === "read" && "max-lg:hidden")}>
              {BUTTONS.map(({ label: name, keys, icon: Icon, press: button }) => (
                <IconButton
                  key={name}
                  label={name}
                  title={keys ? `${name} (Ctrl or Cmd and ${keys.toUpperCase()})` : name}
                  size="sm"
                  // The box keeps its selection: the button is about the words that are selected there.
                  onMouseDown={(e) => e.preventDefault()}
                  onClick={() => press(button)}
                >
                  <Icon className="size-4" />
                </IconButton>
              ))}
            </div>
            <div className="ms-auto flex flex-wrap items-center gap-1">
              <div className="lg:hidden">
                <Segmented
                  label="Show"
                  value={view}
                  onChange={setView}
                  options={[
                    { value: "write", label: "Write" },
                    { value: "read", label: "Preview" },
                  ]}
                />
              </div>
              <Button size="sm" variant="ghost" icon={<FileUp className="size-3.5" />} onClick={() => picker.current?.click()}>
                Open a .md file
              </Button>
              {inApp ? (
                // The desktop app's window saves no files: the text goes to the clipboard.
                <Button size="sm" variant="ghost" icon={<Copy className="size-3.5" />} disabled={!text.trim()} onClick={copy}>
                  Copy
                </Button>
              ) : (
                <Button
                  size="sm"
                  variant="ghost"
                  icon={<Download className="size-3.5" />}
                  disabled={!text.trim()}
                  title={`Saves ${file} on this computer`}
                  onClick={() => saveTextFile(file, toFile(text))}
                >
                  Download
                </Button>
              )}
              <input
                ref={picker}
                type="file"
                hidden
                aria-label="A .md file from this computer"
                accept={TEXT_ENDINGS.join(",")}
                onChange={(e) => {
                  void open([...(e.target.files ?? [])]);
                  // The same file can be picked again.
                  e.target.value = "";
                }}
              />
            </div>
          </div>

          {problem && (
            <p role="alert" className="border-b border-line bg-bad-soft px-5 py-2 text-caption text-bad">
              {problem}
            </p>
          )}

          <div className="grid min-h-0 flex-1 lg:grid-cols-2">
            <div className={cn("flex min-h-0 flex-col", view === "read" && "max-lg:hidden")}>
              <textarea
                ref={box}
                data-autofocus
                aria-label={label}
                aria-describedby={countId}
                aria-invalid={over > 0}
                value={text}
                placeholder={placeholder}
                onChange={(e) => {
                  setText(e.target.value);
                  setProblem("");
                }}
                onKeyDown={onKeyDown}
                className="plain-scroll min-h-0 flex-1 resize-none bg-surface px-5 py-4 font-mono text-[0.875rem] leading-relaxed text-ink outline-none placeholder:text-ink-2/80"
              />
              <p id={countId} className={cn("tnum border-t border-line px-5 py-1.5 text-caption", over > 0 ? "text-bad" : "text-ink-2")}>
                {count(text.length)} of {count(max)} characters
                {over > 0 && `. Shorten it by ${count(over)}.`}
              </p>
            </div>
            <section
              aria-label="Preview"
              className={cn(
                "plain-scroll min-h-0 overflow-y-auto bg-paper px-6 py-5 lg:border-s lg:border-line",
                view === "write" && "max-lg:hidden",
              )}
            >
              {shown.trim() ? (
                <div className="max-w-[70ch]">
                  <Markdown document text={shown} />
                </div>
              ) : (
                <div className="flex flex-col items-start gap-3 text-caption text-ink-2">
                  <p>What you write is shown here the way it reads: headings, lists and bold words.</p>
                  {outline && (
                    <Button
                      size="sm"
                      onClick={() => {
                        setView("write");
                        write(outline);
                      }}
                    >
                      Start from an outline
                    </Button>
                  )}
                </div>
              )}
            </section>
          </div>

          {drop.over && (
            <div className="pointer-events-none absolute inset-2 flex items-center justify-center rounded-lg border-2 border-dashed border-accent bg-accent-soft/90 text-label text-accent">
              Drop a .md file to open it
            </div>
          )}
        </div>
      </Modal>

      {opened && (
        <ConfirmDialog
          title={`Replace the text with “${opened.name}”?`}
          body="The file takes the place of everything written here now."
          confirmLabel="Replace the text"
          onConfirm={() => write(onOpen(opened.text))}
          onClose={() => setOpened(null)}
        />
      )}
      {leaving && (
        <ConfirmDialog
          danger
          title="Close without keeping your changes?"
          body="What you wrote since you opened this will be lost."
          confirmLabel="Discard changes"
          onConfirm={onClose}
          onClose={() => setLeaving(false)}
        />
      )}
    </>
  );
}
