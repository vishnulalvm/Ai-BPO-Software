import { useDeferredValue, useId, useMemo, useState, type KeyboardEvent } from "react";
import type { Schemas } from "../../lib/api";
import { cn } from "../../lib/format";
import { columnLetters } from "./columns";
import { MoreLine, Pane } from "./parts";

type Sheet = Schemas["SheetPreview"];

/** Rows drawn at once when a sheet opens. The rest follow without holding up the page. */
const ROWS_AT_ONCE = 100;
/** Heading rows that stay in view at most: more of them would leave no room for the rows below. */
const HEADINGS_HELD = 4;

const CELL = "max-w-80 min-w-18 border-e border-b border-line px-2.5 py-1.5 align-top";
/** The letters above and the numbers beside the cells. */
const RULER = "border-e border-b border-line bg-paper-2 px-2 py-1 text-center text-caption font-normal text-ink-2";

function Row({ row, at, sheet, columns, numeric }: { row: string[]; at: number; sheet: Sheet; columns: number[]; numeric: Set<number> }) {
  const heading = at < sheet.header;
  const total = sheet.total && at === sheet.rows.length - 1;
  const Tag = heading ? "th" : "td";
  return (
    <tr>
      <th scope="row" className={cn(RULER, "tnum sticky start-0 z-1 min-w-10 align-top")}>
        {at + 1}
      </th>
      {columns.map((c) => (
        <Tag
          key={c}
          scope={heading ? "col" : undefined}
          className={cn(
            CELL,
            numeric.has(c) ? "tnum text-end whitespace-nowrap" : "text-start break-words whitespace-pre-wrap",
            heading && "bg-paper font-semibold",
            total ? "border-t-2 border-t-line-2 bg-paper font-semibold" : !heading && "bg-surface",
          )}
        >
          {row[c]}
        </Tag>
      ))}
    </tr>
  );
}

function Grid({ sheet }: { sheet: Sheet }) {
  const first = useMemo(() => sheet.rows.slice(0, ROWS_AT_ONCE), [sheet]);
  const rows = useDeferredValue(sheet.rows, first);
  const columns = useMemo(() => {
    const widest = sheet.rows.reduce((most, row) => Math.max(most, row.length), 0);
    return Array.from({ length: widest }, (_, i) => i);
  }, [sheet]);
  const numeric = useMemo(() => new Set(sheet.numeric), [sheet]);
  const held = Math.min(sheet.header, HEADINGS_HELD);
  const drawn = (from: number, to?: number) =>
    rows.slice(from, to).map((row, i) => <Row key={from + i} row={row} at={from + i} sheet={sheet} columns={columns} numeric={numeric} />);

  if (columns.length === 0) return <p className="p-6 text-body text-ink-2">This sheet is empty.</p>;
  return (
    <table className="border-separate border-spacing-0 text-label font-normal text-ink">
      <caption className="sr-only">{sheet.name}</caption>
      <thead className="sticky top-0 z-2">
        <tr>
          <td className={cn(RULER, "sticky start-0 z-1")} />
          {columns.map((c) => (
            <th key={c} scope="col" className={RULER}>
              {columnLetters(c)}
            </th>
          ))}
        </tr>
        {drawn(0, held)}
      </thead>
      <tbody>{drawn(held)}</tbody>
    </table>
  );
}

/** A workbook or a CSV file: one sheet at a time, as a grid to read. */
export function SheetViewer({ name, sheets, more }: { name: string; sheets: Sheet[]; more: boolean }) {
  const id = useId();
  const [at, setAt] = useState(0);
  const sheet = sheets[at];
  if (!sheet)
    return (
      <Pane label={name}>
        <p className="p-6 text-body text-ink-2">This workbook has no sheets.</p>
      </Pane>
    );

  const tabbed = sheets.length > 1;
  /** Left and right move between the sheets, as in every tab bar. */
  const onTabKey = (e: KeyboardEvent<HTMLDivElement>) => {
    const step = e.key === "ArrowRight" ? 1 : e.key === "ArrowLeft" ? -1 : 0;
    if (!step) return;
    e.preventDefault();
    const next = (at + step + sheets.length) % sheets.length;
    setAt(next);
    document.getElementById(`${id}-${next}`)?.focus();
  };

  return (
    <>
      <div
        className="flex min-h-0 flex-1 flex-col"
        {...(tabbed && { role: "tabpanel", id: `${id}-panel`, "aria-labelledby": `${id}-${at}` })}
      >
        {/* Its own for each sheet: another sheet opens at its top. */}
        <Pane key={at} label={sheet.name || name}>
          <Grid sheet={sheet} />
        </Pane>
        {sheet.more ? (
          <MoreLine>More rows or columns are in the file. Download it to see all of them.</MoreLine>
        ) : (
          more &&
          !sheets.some((one) => one.more) && <MoreLine>The file holds more than is shown here. Download it to see all of it.</MoreLine>
        )}
      </div>
      {tabbed && (
        <div
          role="tablist"
          aria-label="Sheets"
          onKeyDown={onTabKey}
          className="quiet-scroll flex shrink-0 gap-1 overflow-x-auto border-t border-line bg-surface px-3"
        >
          {sheets.map((one, i) => (
            <button
              key={i}
              type="button"
              role="tab"
              id={`${id}-${i}`}
              aria-selected={i === at}
              aria-controls={`${id}-panel`}
              tabIndex={i === at ? 0 : -1}
              onClick={() => setAt(i)}
              className={cn(
                "h-10 max-w-60 shrink-0 truncate border-t-2 px-3 text-label transition-colors focus-visible:-outline-offset-2",
                i === at ? "border-accent text-ink" : "border-transparent font-normal text-ink-2 hover:text-ink",
              )}
            >
              {one.name}
            </button>
          ))}
        </div>
      )}
    </>
  );
}
