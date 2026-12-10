/** The audit log, read when someone opens it. It is not part of the working copy: every visit asks the server. */
import { infiniteQueryOptions, queryOptions } from "@tanstack/react-query";
import { client, unwrap } from "../lib/api";
import { toAuditEntry } from "./adapt";

/** Which entries to show. An empty part narrows nothing. */
export interface AuditFilter {
  actor: string;
  /** A family of actions ("approval") or one action. */
  action: string;
  /** Days as the date fields give them: "2026-12-01". The last day is included. */
  from: string;
  to: string;
  words: string;
}

export const NO_FILTER: AuditFilter = { actor: "", action: "", from: "", to: "", words: "" };

const PAGE = 50;

/** The start of a day, in the browser's time zone. `after`: the start of the next day. */
function dayStart(day: string, after = false): string | undefined {
  if (!day) return undefined;
  const at = new Date(`${day}T00:00:00`);
  if (Number.isNaN(at.getTime())) return undefined;
  if (after) at.setDate(at.getDate() + 1);
  return at.toISOString();
}

function asQuery(filter: AuditFilter) {
  return {
    actor: filter.actor || undefined,
    action: filter.action || undefined,
    from: dayStart(filter.from),
    to: dayStart(filter.to, true),
    q: filter.words.trim() || undefined,
  };
}

export const auditQuery = (companyId: string, filter: AuditFilter) =>
  infiniteQueryOptions({
    queryKey: ["company", companyId, "audit", filter],
    queryFn: async ({ pageParam, signal }) => {
      const query = { ...asQuery(filter), cursor: pageParam ?? undefined, limit: PAGE };
      const page = await unwrap(client.GET("/api/v1/audit", { params: { query }, signal }));
      return { entries: page.items.map(toAuditEntry), next: page.nextCursor ?? null };
    },
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next,
    staleTime: 0,
    gcTime: 0,
  });

export const auditActorsQuery = (companyId: string) =>
  queryOptions({
    queryKey: ["company", companyId, "audit-actors"],
    queryFn: ({ signal }) => unwrap(client.GET("/api/v1/audit/actors", { signal })),
    staleTime: 0,
    gcTime: 0,
  });

/** Goes through the whole log on the server. `brokenAt`: the number of the first entry that does not fit. */
export const checkAudit = () => unwrap(client.GET("/api/v1/audit/check"));

/** The chosen entries as a file. The server writes into the log that it was exported. */
export async function exportAudit(format: "csv" | "json", filter: AuditFilter): Promise<Blob> {
  const query = { ...asQuery(filter), format };
  const file = await unwrap(client.GET("/api/v1/audit/export", { params: { query }, parseAs: "blob" }));
  return file as unknown as Blob;
}
