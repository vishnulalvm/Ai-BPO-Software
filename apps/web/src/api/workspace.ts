/** Reads from the API: one function per resource, and the query that loads a company's whole workspace. */
import { queryOptions } from "@tanstack/react-query";
import { client, unwrap } from "../lib/api";
import { CLOSED_STATUSES, OPEN_STATUSES } from "../lib/selectors";
import type { WorkspaceReplies } from "./adapt";

const PAGE_SIZE = 100;
/** A ceiling on what one browser loads of one list: 2,000 rows. */
const MAX_PAGES = 20;
/** How many notifications the bell loads at a time. */
const NOTIFICATIONS_SHOWN = 30;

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

/** Every task that still needs work or a decision: the board shows them all. */
export const fetchOpenTasks = (signal?: AbortSignal) =>
  allPages((cursor) =>
    unwrap(client.GET("/api/v1/tasks", { params: { query: { status: OPEN_STATUSES, cursor, limit: PAGE_SIZE } }, signal })),
  );

/** One page of finished tasks, the last changed first. Without a cursor: the newest. */
export const fetchClosedTasks = (cursor?: string, signal?: AbortSignal) =>
  unwrap(client.GET("/api/v1/tasks", { params: { query: { status: CLOSED_STATUSES, cursor, limit: PAGE_SIZE } }, signal }));

/** Tasks with this text in the title or the reference, in any status, the last changed first. */
export const searchTasks = async (text: string, signal?: AbortSignal) =>
  (await unwrap(client.GET("/api/v1/tasks", { params: { query: { q: text, limit: PAGE_SIZE } }, signal }))).items;

export const fetchTaskCounts = async (signal?: AbortSignal) => (await unwrap(client.GET("/api/v1/tasks/summary", { signal }))).counts;

/** The requests that wait for a decision. Decided ones load with the task they belong to. */
export const fetchPendingApprovals = (signal?: AbortSignal) =>
  allPages((cursor) =>
    unwrap(client.GET("/api/v1/approvals", { params: { query: { status: "pending", cursor, limit: PAGE_SIZE } }, signal })),
  );

/** Every request one task has made, decided or not. */
export const fetchTaskApprovals = (taskId: string, signal?: AbortSignal) =>
  allPages((cursor) => unwrap(client.GET("/api/v1/approvals", { params: { query: { taskId, cursor, limit: PAGE_SIZE } }, signal })));

/** A task with its log and the approval requests it has made. */
export async function fetchTaskWhole(taskId: string, signal?: AbortSignal) {
  const [task, approvals] = await Promise.all([fetchTask(taskId, signal), fetchTaskApprovals(taskId, signal)]);
  return { task, approvals };
}

/** The feed shows recent events only, so one page is enough. */
export const fetchActivity = async (signal?: AbortSignal) =>
  (await unwrap(client.GET("/api/v1/activity", { params: { query: { limit: PAGE_SIZE } }, signal }))).items;

/** One page of what the signed-in person was told, the newest first, with how many they have not read. */
export const fetchNotifications = (cursor?: string, signal?: AbortSignal) =>
  unwrap(client.GET("/api/v1/notifications", { params: { query: { cursor, limit: NOTIFICATIONS_SHOWN } }, signal }));

export const fetchTask = (taskId: string, signal?: AbortSignal) =>
  unwrap(client.GET("/api/v1/tasks/{task_id}", { params: { path: { task_id: taskId } }, signal }));

export const fetchApproval = (approvalId: string) =>
  unwrap(client.GET("/api/v1/approvals/{approval_id}", { params: { path: { approval_id: approvalId } } }));

export const fetchChat = (chatId: string, signal?: AbortSignal) =>
  unwrap(client.GET("/api/v1/chats/{chat_id}", { params: { path: { chat_id: chatId } }, signal }));

/** Whether anything is running the tasks right now. */
export const fetchEngine = (signal?: AbortSignal) => unwrap(client.GET("/api/v1/engine", { signal }));

export const fetchCompany = (signal?: AbortSignal) => unwrap(client.GET("/api/v1/company", { signal }));
export const fetchSettings = (signal?: AbortSignal) => unwrap(client.GET("/api/v1/settings", { signal }));
export const fetchIntegrations = (signal?: AbortSignal) => unwrap(client.GET("/api/v1/integrations", { signal }));
/** The company's office computer, in a list of one or none. */
export const fetchDevices = (signal?: AbortSignal) => unwrap(client.GET("/api/v1/devices", { signal }));
/** The AI providers, and whether this company's agents can use each one now. */
export const fetchProviders = (signal?: AbortSignal) => unwrap(client.GET("/api/v1/providers", { signal }));
/** A month's usage. `month` as "2026-12"; without one, the month that is running. */
export const fetchUsage = (month?: string, signal?: AbortSignal) =>
  unwrap(client.GET("/api/v1/usage", { params: { query: { month } }, signal }));
export const fetchSchedules = (signal?: AbortSignal) => unwrap(client.GET("/api/v1/schedules", { signal }));

/** The company's flows, by name. */
export const fetchFlows = (signal?: AbortSignal) => unwrap(client.GET("/api/v1/flows", { signal }));

/** Agents in the company's order, and the workflow of each agent that has one. */
export async function fetchAgents(signal?: AbortSignal) {
  const [agents, workflows] = await Promise.all([
    unwrap(client.GET("/api/v1/agents", { signal })),
    unwrap(client.GET("/api/v1/workflows", { signal })),
  ]);
  return { agents, workflows };
}

export async function fetchWorkspace(signal?: AbortSignal): Promise<WorkspaceReplies> {
  // First, and not alongside the rest: the stream is opened from this position, so a change made while
  // the data below loads is sent again by the stream and cannot fall between the two.
  const { position } = await unwrap(client.GET("/api/v1/stream/position", { signal }));
  const [
    company,
    settings,
    { agents, workflows },
    open,
    closed,
    taskCounts,
    approvals,
    activity,
    integrations,
    devices,
    providers,
    usage,
    chats,
    schedules,
    flows,
    notifications,
  ] = await Promise.all([
    fetchCompany(signal),
    fetchSettings(signal),
    fetchAgents(signal),
    fetchOpenTasks(signal),
    fetchClosedTasks(undefined, signal),
    fetchTaskCounts(signal),
    fetchPendingApprovals(signal),
    fetchActivity(signal),
    fetchIntegrations(signal),
    fetchDevices(signal),
    fetchProviders(signal),
    fetchUsage(undefined, signal),
    unwrap(client.GET("/api/v1/chats", { signal })),
    fetchSchedules(signal),
    fetchFlows(signal),
    fetchNotifications(undefined, signal),
  ]);
  return {
    position,
    company,
    settings,
    agents,
    workflows,
    // A task that finished between the two reads is in both lists. (One that is in neither comes with the
    // stream: its event is after `position`.)
    tasks: [...open, ...closed.items.filter((task) => !open.some((other) => other.id === task.id))],
    olderTasks: closed.nextCursor,
    taskCounts,
    approvals,
    activity,
    integrations,
    devices,
    providers,
    usage,
    chats,
    schedules,
    flows,
    notifications,
  };
}

/**
 * Query keys start with the company, so one company's data is never shown for another.
 *
 * What is loaded becomes the store's copy. Every action keeps that copy in step with the server's reply, and
 * live updates (`live.ts`) bring in what changes elsewhere, one thing at a time. So these queries never
 * refetch by themselves: the data loads again only when the store asks (`reload`, after the server says a row
 * is not what the screen shows, or the event stream fell too far behind). Leaving a company drops its copy:
 * coming back loads it fresh.
 */
const WORKING_COPY = { staleTime: Infinity, gcTime: 0 } as const;

export const workspaceQuery = (companyId: string) =>
  queryOptions({ queryKey: ["company", companyId, "workspace"], queryFn: ({ signal }) => fetchWorkspace(signal), ...WORKING_COPY });

export const taskQuery = (companyId: string, taskId: string) =>
  queryOptions({
    queryKey: ["company", companyId, "task", taskId],
    queryFn: ({ signal }) => fetchTaskWhole(taskId, signal),
    ...WORKING_COPY,
  });

export const chatMessagesQuery = (companyId: string, chatId: string) =>
  queryOptions({ queryKey: ["company", companyId, "chat", chatId], queryFn: ({ signal }) => fetchChat(chatId, signal), ...WORKING_COPY });

/**
 * Not part of the working copy: asked again every 20 seconds while the page is in view. The server calls the
 * engine stopped half a minute after it last heard from a worker.
 */
export const engineQuery = (companyId: string) =>
  queryOptions({ queryKey: ["engine", companyId], queryFn: ({ signal }) => fetchEngine(signal), refetchInterval: 20_000 });
