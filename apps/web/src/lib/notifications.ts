import type { Notification, NotificationGroup, Settings } from "../types";

/**
 * What each kind of news is called and when it comes. The server decides who gets which
 * (`apps/api/src/opsdesk_api/modules/notifications/routing.py`): change the two together.
 */
export const GROUP_WORDS: Record<NotificationGroup, { label: string; detail: string }> = {
  approvals: {
    label: "Approval requests",
    detail: "An agent stopped and needs a decision you can make, or a request is still waiting.",
  },
  failures: {
    label: "Stopped tasks",
    detail: "A task stopped because something is missing or went wrong, and waits for a person.",
  },
  integration_alerts: {
    label: "Integration alerts",
    detail: "A connected account has to be connected again, or an agent cannot watch it.",
  },
  usage: {
    label: "Usage",
    detail: "The company has used 80% of the month's agent actions, or all of them.",
  },
  daily_digest: {
    label: "Daily summary",
    detail: "What was finished, what stopped and what still waits. Not sent on a day when nothing happened.",
  },
};

/** The company's switch that holds for people who have not chosen a kind of news by email themselves. */
export const COMPANY_SWITCH: Record<NotificationGroup, keyof Settings["notifications"]> = {
  approvals: "approvals",
  failures: "failures",
  integration_alerts: "integrationAlerts",
  usage: "usage",
  daily_digest: "dailyDigest",
};

/** In the order the settings list them. */
export const GROUPS = Object.keys(GROUP_WORDS) as NotificationGroup[];

/** An hour of the day as a clock reads it: 18 → "6:00 PM". */
export function hourLabel(hour: number): string {
  const half = hour % 12 === 0 ? 12 : hour % 12;
  return `${half}:00 ${hour < 12 ? "AM" : "PM"}`;
}

/** The settings page that shows what a notification without a task is about. */
export function pageFor(notification: Pick<Notification, "kind">): string | null {
  if (notification.kind === "integration_attention") return "/settings?section=integrations";
  if (notification.kind === "usage") return "/settings?section=billing";
  return null;
}

/** "3 not read", for the bell's name. */
export const unreadWords = (unread: number) => (unread > 0 ? `${unread > 99 ? "99+" : unread} not read` : "all read");
