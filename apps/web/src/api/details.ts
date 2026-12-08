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

/** Fetches a task's log the first time the task is shown. Tasks made in this browser already have theirs. */
export function useTaskLog(task: Task): DetailState {
  const companyId = useSession((s) => s.companyId) ?? "";
  const setTaskLog = useStore((s) => s.setTaskLog);
  const needed = task.logLoaded === false;
  const { data, error, isFetching, refetch } = useQuery({ ...taskLogQuery(companyId, task.id), enabled: needed && Boolean(companyId) });

  useEffect(() => {
    if (data) setTaskLog(task.id, toTaskLog(data.events));
  }, [data, setTaskLog, task.id]);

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
    if (data) setChatMessages(chat.id, toChatMessages(data.messages));
  }, [data, setChatMessages, chat.id]);

  const failed = needed && Boolean(error) && !isFetching;
  return { loading: needed && !failed, error: failed ? errorMessage(error) : null, retry: () => void refetch() };
}
