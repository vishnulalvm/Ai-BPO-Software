import { MoreLine, Pane, Paper } from "./parts";

/** A text file or an email: its text as it is, with its line breaks. */
export function TextViewer({ name, text, more }: { name: string; text: string; more: boolean }) {
  return (
    <>
      <Pane label={name}>
        <Paper>
          {text.trim() ? <p className="break-words whitespace-pre-wrap">{text}</p> : <p className="text-ink-2">This file is empty.</p>}
        </Paper>
      </Pane>
      {more && <MoreLine>The text goes on. Download the file to read all of it.</MoreLine>}
    </>
  );
}
