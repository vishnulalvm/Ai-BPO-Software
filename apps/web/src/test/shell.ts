import { onTestFinished } from "vitest";
import { installShell, type Shell } from "../platform/shell";
import type { Notification } from "../types";

/**
 * Puts the app in the desktop app's window for one test: a shell that keeps what it was asked. The
 * behaviour of the real one is tested in `platform/desktop.test.ts`.
 */
export function onDesktop({ startsAtLogin = false, noticesAllowed = false, allows = true, broken = false } = {}) {
  const computer = { announced: [] as Notification[], opened: [] as string[], startsAtLogin, noticesAllowed };
  const fake: Shell = {
    desktop: true,
    announce: (notification) => void computer.announced.push(notification),
    open: async (url) => void computer.opened.push(url),
    startAtLogin: {
      on: async () => computer.startsAtLogin,
      set: async (on) => {
        if (broken) throw new Error("The computer refused.");
        return (computer.startsAtLogin = on);
      },
    },
    notices: {
      on: async () => computer.noticesAllowed,
      set: async () => (computer.noticesAllowed = computer.noticesAllowed || allows),
    },
  };
  onTestFinished(installShell(fake));
  return computer;
}
