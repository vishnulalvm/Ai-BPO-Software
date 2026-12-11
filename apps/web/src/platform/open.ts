import { pageFor } from "../lib/notifications";
import { navigate } from "../lib/route";
import { useStore } from "../store/useStore";
import type { Notification } from "../types";

/** Shows what a notification is about, and marks it as read: its task, or the settings page it names. */
export function openNotification(notification: Pick<Notification, "id" | "kind" | "taskId">) {
  const store = useStore.getState();
  void store.readNotifications([notification.id]);
  const page = pageFor(notification);
  if (notification.taskId) store.openTask(notification.taskId);
  else if (page) navigate(page);
}
