import { useInfiniteQuery, useQuery } from "@tanstack/react-query";
import { ChevronDown, Download, ShieldCheck, ShieldAlert } from "lucide-react";
import { Fragment, useState } from "react";
import { auditActorsQuery, auditQuery, checkAudit, exportAudit, NO_FILTER, type AuditFilter } from "../api/audit";
import { errorMessage } from "../lib/api";
import { cn, fullTime, pluralize } from "../lib/format";
import { useSession } from "../store/useSession";
import type { AuditEntry } from "../types";
import { Button } from "./ui/Button";
import { Field, SearchInput, Select, TextInput } from "./ui/Fields";

/** The kinds of action the log holds, by the first part of the server's name for them. */
const KINDS: { value: string; label: string }[] = [
  { value: "", label: "Everything" },
  { value: "approval", label: "Approvals" },
  { value: "task", label: "Tasks" },
  { value: "agent", label: "Agents" },
  { value: "settings", label: "Settings and rules" },
  { value: "member", label: "Team members" },
  { value: "invitation", label: "Invitations" },
  { value: "integration", label: "Connections" },
  { value: "device", label: "Office computer" },
  { value: "schedule", label: "Repeating tasks" },
  { value: "company", label: "Company profile" },
  { value: "department", label: "Departments" },
  { value: "audit", label: "Exports of this log" },
];

type Checked =
  | { state: "idle" }
  | { state: "checking" }
  | { state: "done"; entries: number; brokenAt: number | null }
  | { state: "failed"; message: string };

/** Who did what in the company: read, narrowed, checked and exported. Shown to people who may read it. */
export function AuditPanel() {
  const companyId = useSession((s) => s.companyId) ?? "";
  const [filter, setFilter] = useState<AuditFilter>(NO_FILTER);
  const [open, setOpen] = useState<string | null>(null);
  const [checked, setChecked] = useState<Checked>({ state: "idle" });
  const [exportError, setExportError] = useState("");
  const [exporting, setExporting] = useState(false);
  const log = useInfiniteQuery({ ...auditQuery(companyId, filter), enabled: Boolean(companyId) });
  const actors = useQuery({ ...auditActorsQuery(companyId), enabled: Boolean(companyId) });
  const entries = log.data?.pages.flatMap((page) => page.entries) ?? [];
  const narrowed = Object.values(filter).some(Boolean);
  const set = (patch: Partial<AuditFilter>) => setFilter((f) => ({ ...f, ...patch }));

  const check = async () => {
    setChecked({ state: "checking" });
    try {
      const result = await checkAudit();
      setChecked({ state: "done", entries: result.entries, brokenAt: result.brokenAt ?? null });
    } catch (error) {
      setChecked({ state: "failed", message: errorMessage(error) });
    }
  };

  const save = async (format: "csv" | "json") => {
    setExporting(true);
    setExportError("");
    try {
      const file = await exportAudit(format, filter);
      const link = document.createElement("a");
      link.href = URL.createObjectURL(file);
      link.download = `opsdesk-audit-${new Date().toISOString().slice(0, 10)}.${format === "csv" ? "csv" : "jsonl"}`;
      link.click();
      URL.revokeObjectURL(link.href);
      // The export is a new line in the log.
      void log.refetch();
    } catch (error) {
      setExportError(errorMessage(error));
    } finally {
      setExporting(false);
    }
  };

  return (
    <div className="space-y-5">
      <div className="flex flex-wrap items-start justify-between gap-3 rounded-md bg-paper px-3 py-2.5">
        <CheckResult checked={checked} />
        <Button size="sm" icon={<ShieldCheck className="size-3.5" />} disabled={checked.state === "checking"} onClick={() => void check()}>
          Check the log
        </Button>
      </div>

      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Field label="Person">
          {(id) => (
            <Select id={id} value={filter.actor} onChange={(e) => set({ actor: e.target.value })}>
              <option value="">Everyone</option>
              {(actors.data ?? []).map((actor) => (
                <option key={actor.id} value={actor.id}>
                  {actor.name}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <Field label="Kind of action">
          {(id) => (
            <Select id={id} value={filter.action} onChange={(e) => set({ action: e.target.value })}>
              {KINDS.map((kind) => (
                <option key={kind.value} value={kind.value}>
                  {kind.label}
                </option>
              ))}
            </Select>
          )}
        </Field>
        <Field label="From">
          {(id) => (
            <TextInput
              id={id}
              type="date"
              value={filter.from}
              max={filter.to || undefined}
              onChange={(e) => set({ from: e.target.value })}
            />
          )}
        </Field>
        <Field label="To">
          {(id) => (
            <TextInput id={id} type="date" value={filter.to} min={filter.from || undefined} onChange={(e) => set({ to: e.target.value })} />
          )}
        </Field>
      </div>
      <div className="flex flex-wrap items-center justify-between gap-3">
        <SearchInput
          value={filter.words}
          onChange={(words) => set({ words })}
          placeholder="Search what happened"
          label="Search the audit log"
          className="sm:w-72"
        />
        <div className="flex flex-wrap items-center gap-2">
          {narrowed && (
            <Button size="sm" variant="ghost" onClick={() => setFilter(NO_FILTER)}>
              Clear filters
            </Button>
          )}
          <Button size="sm" icon={<Download className="size-3.5" />} disabled={exporting} onClick={() => void save("csv")}>
            Export CSV
          </Button>
          <Button size="sm" icon={<Download className="size-3.5" />} disabled={exporting} onClick={() => void save("json")}>
            Export JSON
          </Button>
        </div>
      </div>
      {exportError && (
        <p role="alert" className="text-caption text-bad">
          The log was not exported. {exportError}
        </p>
      )}

      {log.isError ? (
        <div role="alert" className="rounded-md border border-bad/25 bg-bad-soft/60 px-4 py-3 text-label font-normal text-ink">
          The audit log did not load. {errorMessage(log.error)}{" "}
          <button type="button" className="font-medium text-accent hover:underline" onClick={() => void log.refetch()}>
            Try again
          </button>
        </div>
      ) : log.isPending ? (
        <p role="status" className="text-body text-ink-2">
          Loading the audit log…
        </p>
      ) : entries.length === 0 ? (
        <p className="text-body text-ink-2">{narrowed ? "No entry matches these filters." : "Nothing has been written to the log yet."}</p>
      ) : (
        <div className="quiet-scroll overflow-x-auto rounded-md border border-line">
          <table className="w-full min-w-160 border-collapse text-start">
            <thead>
              <tr className="border-b border-line bg-paper text-caption text-ink-2">
                <th scope="col" className="w-14 px-3 py-2 text-start font-medium">
                  No.
                </th>
                <th scope="col" className="w-44 px-3 py-2 text-start font-medium">
                  When
                </th>
                <th scope="col" className="w-40 px-3 py-2 text-start font-medium">
                  Who
                </th>
                <th scope="col" className="px-3 py-2 text-start font-medium">
                  What happened
                </th>
                <th scope="col" className="w-10 px-3 py-2">
                  <span className="sr-only">Details</span>
                </th>
              </tr>
            </thead>
            <tbody className="divide-y divide-line">
              {entries.map((entry) => (
                <Fragment key={entry.id}>
                  <tr className="align-top text-label font-normal">
                    <td className="num px-3 py-2.5 text-ink-2">{entry.seq ?? ""}</td>
                    <td className="num px-3 py-2.5 whitespace-nowrap text-ink-2">{fullTime(entry.at)}</td>
                    <td className="px-3 py-2.5 text-ink">
                      {entry.actorName}
                      {entry.actorKind === "agent" && <span className="block text-caption text-ink-2">Agent</span>}
                    </td>
                    <td className="px-3 py-2.5 text-ink">{entry.summary}</td>
                    <td className="px-3 py-1.5">
                      <button
                        type="button"
                        aria-expanded={open === entry.id}
                        aria-label={`Details of entry ${entry.seq ?? ""}: ${entry.summary}`}
                        onClick={() => setOpen(open === entry.id ? null : entry.id)}
                        className="flex size-8 items-center justify-center rounded-md text-ink-2 hover:bg-paper-2 hover:text-ink focus-visible:outline-2 focus-visible:outline-accent"
                      >
                        <ChevronDown className={cn("size-4 transition-transform", open === entry.id && "rotate-180")} aria-hidden="true" />
                      </button>
                    </td>
                  </tr>
                  {open === entry.id && (
                    <tr>
                      <td colSpan={5} className="bg-paper px-3 py-3">
                        <EntryDetails entry={entry} />
                      </td>
                    </tr>
                  )}
                </Fragment>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {log.hasNextPage && (
        <div className="flex justify-center">
          <Button disabled={log.isFetchingNextPage} onClick={() => void log.fetchNextPage()}>
            {log.isFetchingNextPage ? "Loading…" : "Show older entries"}
          </Button>
        </div>
      )}
    </div>
  );
}

function CheckResult({ checked }: { checked: Checked }) {
  if (checked.state === "checking") {
    return (
      <p role="status" className="text-caption text-ink-2">
        Checking every entry…
      </p>
    );
  }
  if (checked.state === "failed") {
    return (
      <p role="alert" className="text-caption text-bad">
        The log was not checked. {checked.message}
      </p>
    );
  }
  if (checked.state === "done" && checked.brokenAt === null) {
    return (
      <p role="status" className="flex items-center gap-1.5 text-caption text-ok">
        <ShieldCheck className="size-4 shrink-0" aria-hidden="true" />
        {checked.entries === 0 ? "The log is empty." : `All ${pluralize(checked.entries, "entry", "entries")} are as they were written.`}
      </p>
    );
  }
  if (checked.state === "done") {
    return (
      <p role="alert" className="flex items-start gap-1.5 text-caption text-bad">
        <ShieldAlert className="mt-px size-4 shrink-0" aria-hidden="true" />
        <span>
          Entry {checked.brokenAt} does not fit the chain: it was changed, or an entry before it is missing.{" "}
          {checked.entries === 0
            ? "There is no entry before it."
            : `The ${pluralize(checked.entries, "entry", "entries")} before it ${checked.entries === 1 ? "is" : "are"} intact.`}{" "}
          Tell whoever runs your Opsdesk server.
        </span>
      </p>
    );
  }
  return (
    <p className="max-w-[65ch] text-caption text-ink-2">
      Entries can be added and never changed. Each one is sealed together with the one before it, so a change made behind the log’s back
      shows when you check it.
    </p>
  );
}

function EntryDetails({ entry }: { entry: AuditEntry }) {
  const facts: [string, string | undefined][] = [
    ["Action", entry.action],
    ["Email", entry.actorEmail],
    ["From address", entry.ip],
    ["Browser", entry.userAgent],
    ["Seal", entry.hash],
  ];
  return (
    <div className="space-y-3">
      <dl className="grid gap-x-6 gap-y-1.5 text-caption sm:grid-cols-[8rem_minmax(0,1fr)]">
        {facts
          .filter(([, value]) => value)
          .map(([label, value]) => (
            <Fragment key={label}>
              <dt className="text-ink-2">{label}</dt>
              <dd className={cn("min-w-0 break-words text-ink", label === "Seal" && "mono break-all")}>{value}</dd>
            </Fragment>
          ))}
      </dl>
      {entry.data && (
        <div>
          <p className="text-caption font-medium text-ink">What was shown or changed</p>
          <pre className="mono quiet-scroll mt-1 max-h-72 overflow-auto rounded-md border border-line bg-surface p-3 text-caption whitespace-pre-wrap text-ink">
            {JSON.stringify(entry.data, null, 2)}
          </pre>
        </div>
      )}
    </div>
  );
}
