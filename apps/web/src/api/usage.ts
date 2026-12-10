/** A month's usage in full, read when someone opens the usage screen and while they look at it. */
import { keepPreviousData, queryOptions } from "@tanstack/react-query";
import { client, unwrap } from "../lib/api";
import { toUsage } from "./adapt";
import { fetchUsage } from "./workspace";

/** While the running month is on screen it is read again this often: every step an agent does adds to it. */
const FOLLOW_MS = 30_000;

/** `month` as "2026-12". Null: the month that is running. */
export const usageQuery = (companyId: string, month: string | null) =>
  queryOptions({
    queryKey: ["company", companyId, "usage", month],
    queryFn: async ({ signal }) => toUsage(await fetchUsage(month ?? undefined, signal)),
    // Another month shows the one before it, dimmed, until it has arrived: no jump.
    placeholderData: keepPreviousData,
    refetchInterval: month === null ? FOLLOW_MS : false,
    staleTime: 0,
    gcTime: 0,
  });

/**
 * The month's model calls as a CSV file: per day, model and account, with the tokens as the provider bills
 * them. For laying beside the provider's own usage export.
 */
export async function exportUsage(month: string): Promise<Blob> {
  const file = await unwrap(client.GET("/api/v1/usage/export", { params: { query: { month } }, parseAs: "blob" }));
  return file as unknown as Blob;
}
