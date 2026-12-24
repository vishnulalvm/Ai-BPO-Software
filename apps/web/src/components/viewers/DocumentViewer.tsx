import { useMemo } from "react";
import { cn } from "../../lib/format";
import { pieces, type Block, type List } from "./blocks";
import { holdsNumbers } from "./columns";
import { MoreLine, Pane, Paper } from "./parts";

function Runs({ block }: { block: Block }) {
  return block.runs.map((run, i) => {
    const text = run.italic ? <em>{run.text}</em> : run.text;
    return run.bold ? <strong key={i}>{text}</strong> : <span key={i}>{text}</span>;
  });
}

const HEADING = [
  "mt-8 text-[1.5rem] leading-tight font-semibold",
  "mt-7 text-[1.25rem] leading-snug font-semibold",
  "mt-6 text-[1.0625rem] leading-snug font-semibold",
  "mt-5 font-semibold",
];

function Heading({ block }: { block: Block }) {
  // The viewer's own title is the page's second level: the document's headings come under it.
  const Tag = (["h3", "h4", "h5", "h6"] as const)[Math.min(Math.max(block.level, 1), 4) - 1]!;
  return (
    <Tag className={cn("mb-2 break-words first:mt-0", HEADING[Math.min(Math.max(block.level, 1), HEADING.length) - 1])}>
      <Runs block={block} />
    </Tag>
  );
}

function ItemList({ list }: { list: List }) {
  const Tag = list.ordered ? "ol" : "ul";
  return (
    <Tag className={cn("my-2 space-y-1 ps-6", list.ordered ? "list-decimal" : "list-disc")}>
      {list.items.map((item, i) => (
        <li key={i} className="break-words whitespace-pre-line">
          <Runs block={item.block} />
          {item.lists.map((inner, n) => (
            <ItemList key={n} list={inner} />
          ))}
        </li>
      ))}
    </Tag>
  );
}

function DocumentTable({ rows }: { rows: string[][] }) {
  const [head, ...body] = rows;
  if (!head) return null;
  const columns = Array.from({ length: Math.max(...rows.map((row) => row.length)) }, (_, i) => i);
  const side = columns.map((c) => (holdsNumbers(body.map((row) => row[c])) ? "tnum text-end whitespace-nowrap" : "text-start"));
  return (
    // A table wider than the page scrolls by itself: the text around it stays where it is.
    <div className="quiet-scroll my-4 overflow-x-auto">
      <table className="min-w-full border-collapse text-body">
        <thead>
          <tr>
            {columns.map((c) => (
              <th key={c} scope="col" className={cn("border border-line-2 bg-paper px-3 py-1.5 align-top font-semibold", side[c])}>
                {head[c]}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {body.map((row, r) => (
            <tr key={r}>
              {columns.map((c) => (
                <td key={c} className={cn("border border-line-2 px-3 py-1.5 align-top whitespace-pre-line", side[c])}>
                  {row[c]}
                </td>
              ))}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}

/** A Word document as a page to read: its headings, paragraphs, lists and tables. Not its fonts and margins. */
export function DocumentViewer({ name, blocks, more }: { name: string; blocks: Block[]; more: boolean }) {
  const parts = useMemo(() => pieces(blocks), [blocks]);
  return (
    <>
      <Pane label={name}>
        <Paper>
          {parts.length === 0 && <p className="text-ink-2">This document has no text.</p>}
          {parts.map((part, i) => {
            if (part.kind === "list") return <ItemList key={i} list={part.list} />;
            const { block } = part;
            if (block.kind === "table") return <DocumentTable key={i} rows={block.rows} />;
            if (block.kind === "heading") return <Heading key={i} block={block} />;
            return (
              <p key={i} className="my-3 break-words whitespace-pre-line first:mt-0">
                <Runs block={block} />
              </p>
            );
          })}
        </Paper>
      </Pane>
      {more && <MoreLine>The document goes on. Download it to read all of it.</MoreLine>}
    </>
  );
}
