/** Parts of a task and a chat that load when the person opens them, not with the list. */
import { useQuery } from "@tanstack/react-query";
import { useEffect } from "react";
import { errorMessage } from "../lib/api";
import { useSession } from "../store/useSession";
import { useStore } from "../store/useStore";
import type { Chat, Task } from "../types";
import { toChatMessages, toTaskLog } from "./adapt";
import { chatMessagesQuery, taskLogQuery } from "./workspace";

export interface DetailState {
  loading: boolean;
  /** What to tell the person when the load failed. */
  error: string | null;
  retry: () => void;
}

/** Fetches a task's log the first time the task is shown. A task that was just changed arrived with its log. */
export function useTaskLog(task: Task): DetailState {
  const companyId = useSession((s) => s.companyId) ?? "";
  const setTaskLog = useStore((s) => s.setTaskLog);
  const needed = task.logLoaded === false;
  const { data, error, isFetching, refetch } = useQuery({ ...taskLogQuery(companyId, task.id), enabled: needed && Boolean(companyId) });

  // Not while a fetch is running: after the company's data loads again, the copy held here is the old log.
  useEffect(() => {
    if (data && needed && !isFetching) setTaskLog(task.id, toTaskLog(data.events));
  }, [data, needed, isFetching, setTaskLog, task.id]);

  const failed = needed && Boolean(error) && !isFetching;
  return { loading: needed && !failed, error: failed ? errorMessage(error) : null, retry: () => void refetch() };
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
