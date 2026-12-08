/** Parts of a task and a chat that load when the person opens them, not with the list. */
import { useQuery } from "@tanstack/react-query";
import { useEffect } from "react";
import { errorMessage } from "../lib/api";
import { useSession } from "../store/useSession";
import { useStore } from "../store/useStore";
import type { Chat, Task } from "../types";
import { ApiError } from "../lib/api";
import { toApproval, toChatMessages, toTaskDetail, toTaskLog } from "./adapt";
import { chatMessagesQuery, taskQuery } from "./workspace";

export interface DetailState {
  loading: boolean;
  /** What to tell the person when the load failed. */
  error: string | null;
  retry: () => void;
}

/**
 * Fetches a task's log, and the approval requests it has made, the first time the task is shown. A task that
 * was just changed arrived with both.
 */
export function useTaskLog(task: Task): DetailState {
  const companyId = useSession((s) => s.companyId) ?? "";
  const setTaskLog = useStore((s) => s.setTaskLog);
  const addApprovals = useStore((s) => s.addApprovals);
  const needed = task.logLoaded === false;
  const { data, error, isFetching, refetch } = useQuery({ ...taskQuery(companyId, task.id), enabled: needed && Boolean(companyId) });

  // Not while a fetch is running: after the company's data loads again, the copy held here is the old log.
  useEffect(() => {
    if (!data || !needed || isFetching) return;
    addApprovals(data.approvals.map(toApproval));
    setTaskLog(task.id, toTaskLog(data.task.events));
  }, [data, needed, isFetching, setTaskLog, addApprovals, task.id]);

  const failed = needed && Boolean(error) && !isFetching;
  return { loading: needed && !failed, error: failed ? errorMessage(error) : null, retry: () => void refetch() };
}

export interface FoundTask {
  task: Task | undefined;
  loading: boolean;
  /** The task is not there: it was removed, or it belongs to another company. */
  gone: boolean;
  /** What to tell the person when the load failed for another reason. */
  error: string | null;
}

/**
 * A task by its id. Most are already on the board; one that finished long ago is not, and is fetched here
 * the first time something points at it (a chat message, a link).
 */
export function useTask(taskId: string): FoundTask {
  const companyId = useSession((s) => s.companyId) ?? "";
  const task = useStore((s) => s.tasks.find((t) => t.id === taskId));
  const addTasks = useStore((s) => s.addTasks);
  const addApprovals = useStore((s) => s.addApprovals);
  const needed = task === undefined;
  const { data, error, isFetching } = useQuery({ ...taskQuery(companyId, taskId), enabled: needed && Boolean(companyId) });

  useEffect(() => {
    if (!data || !needed || isFetching) return;
    addApprovals(data.approvals.map(toApproval));
    addTasks([toTaskDetail(data.task)]);
  }, [data, needed, isFetching, addTasks, addApprovals]);

  const failed = needed && Boolean(error) && !isFetching;
  const gone = failed && error instanceof ApiError && error.status === 404;
  return { task, loading: needed && !failed, gone, error: failed && !gone ? errorMessage(error) : null };
}

/** Fetches a chat's messages the first time the chat is shown. */
export function useChatMessages(chat: Chat): DetailState {
  const companyId = useSession((s) => s.companyId) ?? "";
  const setChatMessages = useStore((s) => s.setChatMessages);
  const needed = chat.messagesLoaded === false;
  const { data, error, isFetching, refetch } = useQuery({
    ...chatMessagesQuery(companyId, chat.id),
    enabled: needed && Boolean(companyId),
  });

  useEffect(() => {
    if (data && needed && !isFetching) setChatMessages(chat.id, toChatMessages(data.messages));
  }, [data, needed, isFetching, setChatMessages, chat.id]);

  const failed = needed && Boolean(error) && !isFetching;
  return { loading: needed && !failed, error: failed ? errorMessage(error) : null, retry: () => void refetch() };
}
