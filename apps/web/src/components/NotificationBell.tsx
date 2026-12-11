import { Bell, CircleAlert, CircleCheck, Info } from "lucide-react";
import { useState } from "react";
import { cn, relative } from "../lib/format";
import { pageFor, unreadWords } from "../lib/notifications";
import { href, navigate } from "../lib/route";
import { useMembership } from "../store/useSession";
import { useStore } from "../store/useStore";
import type { Notification } from "../types";
import { EmptyState } from "./Common";
import { Button } from "./ui/Button";
import { useDismiss } from "./ui/Menu";

const ICON = {
  success: <CircleCheck className="size-4 text-ok" />,
  info: <Info className="size-4 text-accent" />,
  warning: <CircleAlert className="size-4 text-warn" />,
  failure: <CircleAlert className="size-4 text-bad" />,
};

function Item({ notification, onOpen }: { notification: Notification; onOpen: () => void }) {
  const unread = !notification.readAt;
  return (
    <li>
      <button
        type="button"
        onClick={onOpen}
        className="flex w-full items-start gap-2.5 rounded-md px-2.5 py-2.5 text-start transition-colors hover:bg-paper-2"
      >
        <span aria-hidden="true" className="mt-0.5 shrink-0">
          {ICON[notification.tone]}
        </span>
        <span className="min-w-0 flex-1">
          <span className={cn("block text-label break-words", unread ? "text-ink" : "font-normal text-ink-2")}>{notification.title}</span>
          {notification.body && <span className="mt-0.5 line-clamp-2 block text-caption text-ink-2">{notification.body}</span>}
          <span className="mt-1 block text-caption text-ink-3">{relative(notification.createdAt)}</span>
        </span>
        {unread && (
          <span className="mt-1.5 flex shrink-0 items-center">
            <span aria-hidden="true" className="size-2 rounded-full bg-accent" />
            <span className="sr-only">Not read</span>
          </span>
        )}
      </button>
    </li>
  );
}

/**
 * What the signed-in person was told in this company: a request that waits for them, a task that failed, a
 * connection that stopped. It opens what a line is about and remembers what was read.
 */
export function NotificationBell() {
  const companyId = useMembership()?.company.id ?? "";
  // While another company's data loads, the store still holds the last one's.
  const loaded = useStore((s) => s.workspaceId) === companyId && Boolean(companyId);
  const notifications = useStore((s) => s.notifications);
  const unread = useStore((s) => s.unread);
  const more = useStore((s) => s.olderNotifications !== null);
  const read = useStore((s) => s.readNotifications);
  const loadOlder = useStore((s) => s.loadOlderNotifications);
  const openTask = useStore((s) => s.openTask);
  const [open, setOpen] = useState(false);
  const [loading, setLoading] = useState(false);
  const ref = useDismiss(open, () => setOpen(false));

  if (!loaded) return null;

  const show = (notification: Notification) => {
    setOpen(false);
    void read([notification.id]);
    const page = pageFor(notification);
    if (notification.taskId) openTask(notification.taskId);
    else if (page) navigate(page);
  };

  const older = async () => {
    setLoading(true);
    await loadOlder();
    setLoading(false);
  };

  return (
    <div ref={ref} className="relative">
      <button
        type="button"
        aria-label={`Notifications, ${unreadWords(unread)}`}
        title="Notifications"
        aria-expanded={open}
        aria-haspopup="dialog"
        onClick={() => setOpen((shown) => !shown)}
        className={cn(
          "relative flex size-9 shrink-0 items-center justify-center rounded-xl border transition-colors",
          open ? "border-accent/30 bg-accent-soft text-accent" : "border-line text-ink-2 hover:bg-paper hover:text-ink",
        )}
      >
        <Bell className="size-4.5" />
        {unread > 0 && (
          <span
            aria-hidden="true"
            className="num absolute -end-1.5 -top-1.5 flex h-4.5 min-w-4.5 items-center justify-center rounded-full bg-bad px-1 text-[0.6875rem] leading-none font-semibold text-white ring-2 ring-surface"
          >
            {unread > 99 ? "99+" : unread}
          </span>
        )}
      </button>

      {open && (
        <div
          role="dialog"
          aria-label="Notifications"
          className="z-(--z-dropdown) flex max-h-[min(32rem,calc(100dvh-5rem))] animate-pop-in flex-col rounded-lg border border-line bg-surface shadow-pop max-sm:fixed max-sm:inset-x-3 max-sm:top-16 sm:absolute sm:end-0 sm:top-full sm:mt-1 sm:w-96"
        >
          <div className="flex shrink-0 items-center justify-between gap-3 border-b border-line py-2 ps-4 pe-2">
            <h2 className="text-heading">Notifications</h2>
            <Button size="sm" variant="ghost" disabled={unread === 0} onClick={() => void read()}>
              Mark all as read
            </Button>
          </div>

          {notifications.length === 0 ? (
            <EmptyState
              compact
              icon={<Bell />}
              title="Nothing yet"
              body="When a request waits for your decision or a task fails, you are told here."
            />
          ) : (
            <ul className="quiet-scroll min-h-0 flex-1 overflow-y-auto p-1.5">
              {notifications.map((notification) => (
                <Item key={notification.id} notification={notification} onOpen={() => show(notification)} />
              ))}
              {more && (
                <li className="px-2.5 py-2">
                  <Button size="sm" disabled={loading} onClick={() => void older()}>
                    {loading ? "Loading…" : "Show older"}
                  </Button>
                </li>
              )}
            </ul>
          )}

          <div className="shrink-0 border-t border-line px-4 py-2.5">
            <a
              href={href("/settings?section=notifications")}
              onClick={() => setOpen(false)}
              className="rounded-sm text-caption font-medium text-accent hover:underline"
            >
              Choose what you are told
            </a>
          </div>
        </div>
      )}
    </div>
  );
}
