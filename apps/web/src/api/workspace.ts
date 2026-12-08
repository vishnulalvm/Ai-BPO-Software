/** Reads from the API: one function per resource, and the query that loads a company's whole workspace. */
import { queryOptions } from "@tanstack/react-query";
import { client, unwrap } from "../lib/api";
import type { WorkspaceReplies } from "./adapt";

const PAGE_SIZE = 100;
/** A ceiling on what one browser loads up front: 2,000 rows per list. Live updates (Phase 07) bring paged reads. */
const MAX_PAGES = 20;

interface Page<T> {
  items: T[];
  nextCursor: string | null;
}

/** Follows `nextCursor` until the list ends or the ceiling is reached. */
export async function allPages<T>(fetchPage: (cursor: string | undefined) => Promise<Page<T>>): Promise<T[]> {
  const items: T[] = [];
  let cursor: string | undefined;
  for (let page = 0; page < MAX_PAGES; page += 1) {
    const reply = await fetchPage(cursor);
    items.push(...reply.items);
    if (reply.nextCursor === null) break;
    cursor = reply.nextCursor;
  }
  return items;
}

export const fetchTasks = (signal?: AbortSignal) =>
  allPages((cursor) => unwrap(client.GET("/api/v1/tasks", { params: { query: { cursor, limit: PAGE_SIZE } }, signal })));

export const fetchApprovals = (signal?: AbortSignal) =>
  allPages((cursor) => unwrap(client.GET("/api/v1/approvals", { params: { query: { cursor, limit: PAGE_SIZE } }, signal })));

/** The feed shows recent events only, so one page is enough. */
export const fetchActivity = async (signal?: AbortSignal) =>
  (await unwrap(client.GET("/api/v1/activity", { params: { query: { limit: PAGE_SIZE } }, signal }))).items;

export const fetchTask = (taskId: string, signal?: AbortSignal) =>
  unwrap(client.GET("/api/v1/tasks/{task_id}", { params: { path: { task_id: taskId } }, signal }));

export const fetchChat = (chatId: string, signal?: AbortSignal) =>
  unwrap(client.GET("/api/v1/chats/{chat_id}", { params: { path: { chat_id: chatId } }, signal }));

export async function fetchWorkspace(signal?: AbortSignal): Promise<WorkspaceReplies> {
  const [company, settings, agents, workflows, tasks, approvals, activity, integrations, usage, chats, schedules] = await Promise.all([
    unwrap(client.GET("/api/v1/company", { signal })),
    unwrap(client.GET("/api/v1/settings", { signal })),
    unwrap(client.GET("/api/v1/agents", { signal })),
    unwrap(client.GET("/api/v1/workflows", { signal })),
    fetchTasks(signal),
    fetchApprovals(signal),
    fetchActivity(signal),
    unwrap(client.GET("/api/v1/integrations", { signal })),
    unwrap(client.GET("/api/v1/usage", { signal })),
    unwrap(client.GET("/api/v1/chats", { signal })),
    unwrap(client.GET("/api/v1/schedules", { signal })),
  ]);
  return { company, settings, agents, workflows, tasks, approvals, activity, integrations, usage, chats, schedules };
}

/**
 * Query keys start with the company, so one company's data is never shown for another.
 *
 * What is loaded becomes the store's copy, and every action keeps that copy in step with the server's reply.
 * So nothing refetches behind the user's back: the data loads again only when the store asks (`reload`,
 * after the server says a row is not what the screen shows). Leaving a company drops its copy: coming back
 * loads it fresh.
 */
const WORKING_COPY = { staleTime: Infinity, gcTime: 0 } as const;

export const workspaceQuery = (companyId: string) =>
  queryOptions({ queryKey: ["company", companyId, "workspace"], queryFn: ({ signal }) => fetchWorkspace(signal), ...WORKING_COPY });

export const taskLogQuery = (companyId: string, taskId: string) =>
  queryOptions({ queryKey: ["company", companyId, "task", taskId], queryFn: ({ signal }) => fetchTask(taskId, signal), ...WORKING_COPY });

export const chatMessagesQuery = (companyId: string, chatId: string) =>
  queryOptions({ queryKey: ["company", companyId, "chat", chatId], queryFn: ({ signal }) => fetchChat(chatId, signal), ...WORKING_COPY });
